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
- Emit SA-equivalent RWA (``sa_rwa``) on unified frames for the output floor
- Warn on equity-class rows routed through the main SA table (SA005)
- Count Art. 123B-scope rows with no borrower income currency (SA010, Basel 3.1)
- Translate bundle errors into ``CalculationError`` instances

References:
- CRR Art. 112-134: SA risk weights
- CRR Art. 127: Defaulted exposure risk weights
- CRR Art. 501: SME supporting factor
- CRR Art. 501a: Infrastructure supporting factor
- PRA PS1/26 (Basel 3.1): CRE20 revised SA framework
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl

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

        # Risk weights + CRM substitution + guarantee + mismatch + due diligence.
        # Runs unconditionally — also provides SA-equivalent RW for the
        # IRB output floor.
        exposures = (
            exposures.pipe(apply_risk_weights, config, pack=pack)
            # Which of an SA exposure's funded protection and guarantees covers
            # first (P1.493), then the Art. 222 / Art. 232 funded blends.
            .pipe(apply_funded_protection, config, pack=pack, present=names)
            # A multi-guarantor redistribution re-sizes SA-branch legs only: an
            # IRB / slotting leg keeps the EAD its own branch weights (and its
            # own benefit test), and its SA-side factor scales ``sa_rwa`` below.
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
        # redistribution was left unapplied to the leg's carriers; its factor
        # sizes the SA-equivalent here, then is dropped.
        schema = exposures.collect_schema()
        ead_col = "ead_final" if "ead_final" in schema.names() else "ead"
        has_unapplied_scale = UNAPPLIED_REDISTRIBUTION_SCALE in schema.names()
        if resolved_pack.feature("output_floor"):
            sa_size = (
                pl.col(ead_col) * pl.col(UNAPPLIED_REDISTRIBUTION_SCALE)
                if has_unapplied_scale
                else pl.col(ead_col)
            )
            exposures = exposures.with_columns(
                (sa_size * pl.col("risk_weight")).alias("sa_rwa"),
            )
        if has_unapplied_scale:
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
