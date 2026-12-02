"""
Standardised Approach (SA) Calculator for RWA.

Thin orchestrator over the plain typed SA transforms. All pipeline stages
(risk-weight lookup, CRM substitution, guarantee substitution, currency
mismatch, due diligence, defaulted treatment, supporting factors, audit)
live in ``engine/sa/risk_weights.py`` / ``rw_adjustments.py`` /
``factors_output.py``; ``SACalculator`` composes them via ``LazyFrame.pipe``
in regulatory order and layers caller-specific gating on top (e.g. the
``is_sa`` guard on the unified frame and the ``sa_rwa`` snapshot used by
the IRB output floor).

Pipeline position:
    CRMProcessor -> SACalculator -> Aggregation

Key responsibilities:
- Compose the SA transform functions via ``.pipe`` in the correct regulatory order
- Emit SA-equivalent RWA (``sa_rwa``) on unified frames for the output floor,
  priced on each row's SA exposure value (``ead_sa_equivalent``: PS1/26 Art.
  92(3A)(b)(ii) / Art. 111), with SA funded CRM reaching IRB / slotting rows only
  under the firm's Art. 108(1) / 191A election
- Warn on equity-class rows routed through the main SA table (SA005)
- Count Art. 123B-scope rows with no borrower income currency (SA010, Basel 3.1)
- Translate bundle errors into ``CalculationError`` instances

References:
- CRR Art. 112-134: SA risk weights
- CRR Art. 127: Defaulted exposure risk weights
- CRR Art. 501: SME supporting factor
- CRR Art. 501a: Infrastructure supporting factor
- PRA PS1/26 (Basel 3.1): CRE20 revised SA framework
- PRA PS1/26 Art. 92(3A), 111: the S-TREA leg's SA exposure value
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    ERROR_EQUITY_IN_MAIN_TABLE,
    CalculationError,
    ErrorCategory,
    ErrorSeverity,
)
from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.branch_split import is_sa_branch_approach
from rwa_calc.engine.crm.funded_first import attach_funded_first_transfer
from rwa_calc.engine.crm.guarantees import UNAPPLIED_REDISTRIBUTION_SCALE
from rwa_calc.engine.crm.sa_equivalent import SA_EQUIVALENT_EAD, recognises_sa_funded_crm
from rwa_calc.engine.sa.factors_output import apply_supporting_factors, calculate_rwa
from rwa_calc.engine.sa.risk_weights import apply_risk_weights
from rwa_calc.engine.sa.rw_adjustments import (
    apply_currency_mismatch_multiplier,
    apply_due_diligence_override,
    apply_funded_protection,
    apply_guarantee_substitution,
    apply_intragroup_zero_rw,
    due_diligence_census_exprs,
    due_diligence_not_performed_warnings,
    income_currency_unknown_census_exprs,
    income_currency_unknown_warnings,
    with_due_diligence_census_columns,
    with_income_currency_census_columns,
)
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from collections.abc import Collection

    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack


logger = logging.getLogger(__name__)


class SACalculator:
    """
    Calculate RWA using Standardised Approach.

    Implements SACalculatorProtocol. The class is a thin orchestrator — the
    per-stage logic lives in the SA transform modules (``risk_weights`` /
    ``rw_adjustments`` / ``factors_output``). Both ``calculate_unified`` and
    ``calculate_branch`` read as a ``.pipe`` chain of transform calls.

    Usage:
        calculator = SACalculator()
        result = calculator.calculate_branch(sa_exposures, config)
    """

    def calculate_unified(
        self,
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        *,
        errors: list[CalculationError] | None = None,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """
        Apply SA risk weights to SA rows on a unified frame.

        Operates on the full unified frame (SA + IRB + slotting rows together).
        Only modifies the RWA column for the rows ``engine/stages/calc.py``
        routes onto the SA branch — approach 'standardised' or 'equity'; the
        risk-weight pipeline itself runs unconditionally so that all rows
        carry an SA-equivalent RW used by the IRB output floor.

        Args:
            exposures: Unified frame with all approaches
            config: Calculation configuration
            errors: Optional error accumulator for data quality warnings
                (SA004 due diligence, SF001 SME aggregation, SA005 equity,
                SA010 Art. 123B(3) income currency unknown)

        Returns:
            Unified frame with SA columns populated for SA rows
        """
        resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

        # Gate on SA-bound membership, not on the SA label alone: equity-class
        # rows from the main exposure tables are weighted from the SA tables
        # too, and ``engine/stages/calc.py`` routes them onto the SA branch.
        # Under the output-floor path that branch does no arithmetic of its
        # own — it only aliases ``rwa_post_factor -> rwa_final`` — so a row
        # skipped by the product below reaches the submission with a null
        # RWEA (P1.317). The predicate comes from ``engine/branch_split.py``,
        # the single home shared with the ``filter`` in ``stages/calc.py``, so
        # the population this computes for and the population routed here
        # cannot disagree by construction.
        is_sa_branch = is_sa_branch_approach()

        if errors is not None:
            self._collect_entry_warnings(exposures, config, errors, pack=resolved_pack)
        names = exposures.collect_schema().names()
        # What the funded-first order of an exposure's protection would move
        # between its legs, joined on before the risk weights (P1.493).
        exposures, names = attach_funded_first_transfer(exposures, present=names)

        schema = exposures.collect_schema()
        ead_col = "ead_final" if "ead_final" in schema.names() else "ead"

        # PS1/26 Art. 92(3A)(b)(ii) (P1.474): under the output floor every row's
        # S-TREA leg is priced on its SA exposure value — ``ead_final`` on an
        # SA-branch row, the CRM stage's Art. 111 ``ead_sa_equivalent`` on an IRB
        # or slotting row — and the funded-CRM substitutions reach an IRB / slotting
        # row only where the firm recognises SA funded CRM in S-TREA (Art. 108(1),
        # 191A). ``None`` keeps the historical ``ead_final`` / every-row defaults.
        floor_basis = resolved_pack.feature("output_floor")
        exposure_value: pl.Expr | None = None
        funded_crm: pl.Expr | None = None
        if floor_basis:
            exposures = _with_sa_equivalent_exposure_value(
                exposures, ead_col, is_sa_branch, present=schema.names()
            )
            # Read when each funded blend runs, not here: the protection order
            # (P1.493) re-sizes an SA leg's ``ead_final`` first, and an SA row's
            # funded share must be taken of that re-sized value.
            exposure_value = (
                pl.when(is_sa_branch).then(pl.col(ead_col)).otherwise(pl.col(SA_EQUIVALENT_EAD))
            )
            funded_crm = is_sa_branch | pl.lit(recognises_sa_funded_crm(config))

        # Risk weights + CRM substitution + guarantee + mismatch + due diligence.
        # Runs unconditionally — also provides SA-equivalent RW for the
        # IRB output floor.
        funded = {"exposure_value": exposure_value, "applies": funded_crm}
        exposures = (
            exposures.pipe(apply_risk_weights, config, pack=pack)
            # Which of an SA exposure's funded protection and guarantees covers
            # first (P1.493), then the Art. 222 / Art. 232 funded blends — each
            # weighting its funded value against the row's S-TREA exposure value
            # and reaching an IRB / slotting row only under the election (P1.474).
            .pipe(apply_funded_protection, config, pack=pack, present=names, **funded)
            # A multi-guarantor redistribution re-sizes SA-branch legs only: an
            # IRB / slotting leg keeps the EAD its own branch weights (and its
            # own benefit test), and its SA-side factor scales its S-TREA
            # exposure value below.
            .pipe(
                apply_guarantee_substitution,
                config,
                pack=pack,
                redistribution_scope=is_sa_branch,
            )
            .pipe(apply_currency_mismatch_multiplier, config, pack=pack)
            .pipe(apply_due_diligence_override, config, pack=pack)
            # CRR Art. 113(6): final 0% override for eligible core-UK-group
            # intragroup rows — runs last so the SA-equivalent RW captured for
            # the output floor below (and rwa_pre_factor) reflects the 0%.
            .pipe(apply_intragroup_zero_rw, config, pack=pack)
        )

        # Store SA-equivalent RWA for ALL rows before the IRB calculator
        # overwrites risk_weight. The output floor needs: floor_rwa = floor_pct × sa_rwa.
        # On an IRB / slotting leg of a multi-guarantor exposure the SA-side
        # redistribution was left unapplied to the leg's carriers (P1.458); its
        # factor sizes the leg's S-TREA exposure value here, then is dropped. An
        # SA-branch leg's exposure value is its own, already re-sized, ead_final.
        # The scoped guarantee pass always leaves the factor column (1.0 where it
        # redistributed nothing), so no second schema resolution is needed.
        if floor_basis:
            exposures = _with_unapplied_redistribution(
                exposures, ead_col, is_sa_branch
            ).with_columns(
                (pl.col(SA_EQUIVALENT_EAD) * pl.col("risk_weight")).alias("sa_rwa"),
            )
        exposures = exposures.drop(UNAPPLIED_REDISTRIBUTION_SCALE)

        # Pre-factor RWA — SA-branch rows only. IRB / slotting rows keep
        # their existing rwa_pre_factor (or null if absent).
        exposures = exposures.with_columns(
            [
                pl.when(is_sa_branch)
                .then(pl.col(ead_col) * pl.col("risk_weight"))
                .otherwise(
                    pl.col("rwa_pre_factor")
                    if "rwa_pre_factor" in schema.names()
                    else pl.lit(None).cast(pl.Float64)
                )
                .alias("rwa_pre_factor"),
            ]
        )

        # Supporting factors (SA rows only).
        exposures = exposures.pipe(apply_supporting_factors, config, errors=errors, pack=pack)

        return exposures

    def calculate_branch(
        self,
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        *,
        errors: list[CalculationError] | None = None,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """
        Calculate SA RWA on pre-filtered SA-only rows.

        Unlike calculate_unified(), expects only SA rows — no approach guards
        needed for RWA calculation. Risk weight join runs on ~55K SA rows
        instead of the full 100K unified frame.

        Args:
            exposures: Pre-filtered SA rows only
            config: Calculation configuration
            errors: Optional error accumulator for data quality warnings
                (SA004 due diligence, SF001 SME aggregation, SA005 equity,
                SA010 Art. 123B(3) income currency unknown)

        Returns:
            LazyFrame with SA RWA columns populated
        """
        if errors is not None:
            self._collect_entry_warnings(exposures, config, errors, pack=pack)
        names = exposures.collect_schema().names()
        exposures, names = attach_funded_first_transfer(exposures, present=names)

        exposures = (
            exposures.pipe(apply_risk_weights, config, pack=pack)
            .pipe(apply_funded_protection, config, pack=pack, present=names)
            .pipe(apply_guarantee_substitution, config, pack=pack)
            .pipe(apply_currency_mismatch_multiplier, config, pack=pack)
            .pipe(apply_due_diligence_override, config, pack=pack)
            # CRR Art. 113(6): final 0% override for eligible core-UK-group
            # intragroup rows (before RWA is computed from risk_weight).
            .pipe(apply_intragroup_zero_rw, config, pack=pack)
            .pipe(calculate_rwa)
            .pipe(apply_supporting_factors, config, errors=errors, pack=pack)
        )

        # Standardise output for aggregator.
        schema = exposures.collect_schema()
        approach_expr = (
            pl.col("approach") if "approach" in schema.names() else pl.lit(ApproachType.SA.value)
        )
        exposures = exposures.with_columns(
            approach_expr.alias("approach_applied"),
            pl.col("rwa_post_factor").alias("rwa_final"),
        )

        return exposures

    @staticmethod
    def _collect_entry_warnings(
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        errors: list[CalculationError],
        *,
        pack: ResolvedRulepack | None = None,
    ) -> None:
        """Emit SA004, SA005 and SA010 from ONE collect over the calculator's input.

        SA010 (PS1/26 Art. 123B(3), RE-05) counts the Art. 123B-scope rows with
        no borrower income currency; its aggregates come from
        ``rw_adjustments.income_currency_unknown_census_exprs`` and are empty
        under CRR. SA004 (PS1/26 Art. 110A) counts the in-scope SA rows whose
        ``due_diligence_performed`` is False
        (``rw_adjustments.due_diligence_census_exprs``), also empty under CRR.
        Folding both into the SA005 check's collect keeps the pipeline's fixed
        collect budget unchanged.

        SA005 — equity-class rows may be in the main exposure table.

        Equity exposures in the main loan/contingent tables receive correct SA
        equity risk weights (250% Basel 3.1, 100% CRR) but miss full equity
        treatment available via the dedicated equity_exposures input table:
        CIU look-through/mandate-based approaches, the PS1/26 General Provisions
        rules 4.2 / 4.3 transitional weights (2027-2029), type-specific weights
        (central_bank 0%, subordinated_debt 150%, higher-risk 400%), and IRB
        Simple method (CRR).

        The check is based on the approach column containing equity values,
        which is set by the classifier for equity-class rows.
        """
        schema = exposures.collect_schema()
        census = income_currency_unknown_census_exprs(config, schema.names(), pack=pack)
        # Approach == "equity" is only set for equity-class rows from the main
        # tables; a frame with no ``approach`` column (hand-built) skips SA005.
        checks_equity = "approach" in schema.names()  # arch-exempt: SA005 needs the approach
        equity = (
            [(pl.col("approach") == ApproachType.EQUITY.value).any().alias("_has_equity")]
            if checks_equity
            else []
        )
        due_diligence = due_diligence_census_exprs(config, pack=pack)
        if not census and not equity and not due_diligence:
            return
        if census:
            exposures = with_income_currency_census_columns(exposures, schema.names())
        if due_diligence:
            exposures = with_due_diligence_census_columns(exposures, schema.names())
        # The calculator's input is eager-backed (re_split_exit edge), so this
        # one aggregate collect is cheap.
        counts = exposures.select(*equity, *census, *due_diligence).collect()
        if census:
            errors.extend(income_currency_unknown_warnings(counts))
        if due_diligence:
            errors.extend(due_diligence_not_performed_warnings(counts))
        if checks_equity and counts["_has_equity"].item():
            errors.append(
                CalculationError(
                    code=ERROR_EQUITY_IN_MAIN_TABLE,
                    message=(
                        "Equity-class exposures detected in main exposure table. "
                        "These receive default SA equity risk weights (250% Basel 3.1 "
                        "Art. 133(3), 100% CRR Art. 133(2)). For type-specific weights "
                        "(central_bank 0%, subordinated_debt 150%, higher-risk 400%), "
                        "CIU approaches, the rules 4.2 / 4.3 transitional weights "
                        "(2027-2029), or IRB Simple, "
                        "use the dedicated equity_exposures input table."
                    ),
                    severity=ErrorSeverity.WARNING,
                    category=ErrorCategory.DATA_QUALITY,
                    regulatory_reference="CRR Art. 133 / PRA PS1/26 Art. 133",
                    field_name="exposure_class",
                )
            )


def create_sa_calculator() -> SACalculator:
    """
    Create an SA calculator instance.

    Returns:
        SACalculator ready for use
    """
    return SACalculator()


@cites("PS1/26, paragraph 92")
def _with_sa_equivalent_exposure_value(
    exposures: pl.LazyFrame,
    ead_col: str,
    is_sa_branch: pl.Expr,
    *,
    present: Collection[str],
) -> pl.LazyFrame:
    """Give every row its S-TREA exposure value in ``ead_sa_equivalent``.

    An SA-branch row's SA exposure value is its own ``ead_final``; an IRB or
    slotting row's is the Art. 111 value the CRM stage wrote
    (``engine/crm/sa_equivalent.py``). A frame that never passed the CRM stage —
    a direct caller's — carries no such column. Its IRB / slotting rows then fall
    back to their own ``ead_final`` (the pre-P1.474 basis) with a WARNING, so their
    S-TREA leg is never a null that the floor would count as zero.
    """
    if SA_EQUIVALENT_EAD not in present:
        logger.warning(
            "%s absent from the unified frame (it did not pass the CRM stage): "
            "IRB and slotting rows price their S-TREA leg on %s, not the PS1/26 "
            "Art. 111 exposure value",
            SA_EQUIVALENT_EAD,
            ead_col,
        )
        return exposures.with_columns(pl.col(ead_col).alias(SA_EQUIVALENT_EAD))
    return exposures.with_columns(
        pl.when(is_sa_branch)
        .then(pl.col(ead_col))
        .otherwise(pl.col(SA_EQUIVALENT_EAD))
        .alias(SA_EQUIVALENT_EAD),
    )


def _with_unapplied_redistribution(
    exposures: pl.LazyFrame,
    ead_col: str,
    is_sa_branch: pl.Expr,
) -> pl.LazyFrame:
    """Size ``ead_sa_equivalent`` after the multi-guarantor redistribution (P1.458).

    ``apply_guarantee_substitution`` re-sizes an SA-branch leg's ``ead_final``, so
    that leg's S-TREA exposure value is re-read from it. An IRB or slotting leg
    keeps its carriers and carries the SA-side factor in
    ``UNAPPLIED_REDISTRIBUTION_SCALE`` instead; its Art. 111 value is scaled by it,
    so ``sa_rwa = ead_sa_equivalent x factor x risk_weight`` and OF 08.01 col 0275
    holds the same exposure value col 0276 is priced on.
    """
    return exposures.with_columns(
        pl.when(is_sa_branch)
        .then(pl.col(ead_col))
        .otherwise(pl.col(SA_EQUIVALENT_EAD) * pl.col(UNAPPLIED_REDISTRIBUTION_SCALE))
        .alias(SA_EQUIVALENT_EAD),
    )
