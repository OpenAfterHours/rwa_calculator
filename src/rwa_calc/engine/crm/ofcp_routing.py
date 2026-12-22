"""
Art. 200(1) other-funded-credit-protection reporting routing.

Pipeline position:
    life insurance -> third-party deposit -> route_other_funded_protection -> crm_exit

Key responsibilities:
- Decide, once per run, whether Art. 200(1) protection reports through the
  Art. 232 substitution block (C 08.01/02 col 0060) or through the
  LGD-estimates block (cols 0171/0172/0173)
- Emit the three mutually-exclusive-by-construction reporting carriers that
  the aggregator seals for those cells

WHY THE DECISION IS MADE HERE. PS1/26 Annex II col 0060 (p.103) makes the two
blocks mutually exclusive per leg: "Other funded credit protection that is
treated as a guarantee in accordance with Article 232 ... shall be included.
... Other funded credit protection recognised by firms applying the AIRB
approach and using the LGD Modelling Collateral Method shall be reported in
columns 0171, 0172 and 0173."

A LIFE POLICY IS NEVER TREATED AS A GUARANTEE. Art. 232(1) gives that treatment to
a third-party deposit and Art. 232(4) to an instrument repurchased on request;
Art. 232(2)(b) gives a life policy on an F-IRB exposure an LGD of 40%. So on every
IRB leg a policy reports in col 0172: PS1/26 Annex II col 0060 "protection that i[s]
not treated as a guarantee ... shall be reported in 0172" and col 0170 "For other
funded credit protection recognised by applying the FIRB approach ... in accordance
with Article 232(2), institutions shall report life insurance policies according to
the current surrender value"; CRR Annex II col 0060 "Where an adjustment is made in
the LGD, that amount shall be reported in column 170".

For the deposit, which route applies turns on the run-level
``AIRBCollateralMethod`` election, and that election never reaches the COREP
generator — ``generate_c08_01`` and siblings take only
``(results, cols, framework, errors)``. Re-deriving it in ``reporting/`` would
put a regulatory decision in the presentation layer, so the CRM stage — which
already holds the config and the pack — decides once and emits amounts that are
exclusive by construction. The ``{c0170} = {c0171}+{c0172}+{c0173}`` identity
and the 0060/0171-0172 exclusivity then hold structurally rather than by
reporting-layer convention.

SOURCE-CARRIER DEPENDENCY (recorded, deliberately not fixed here). This module
routes whatever the two producers emit; it does not widen recognition. Today
``compute_third_party_deposit_columns`` zeroes ``third_party_deposit_value`` for
BOTH F-IRB and A-IRB (``third_party_deposit.py``: ``approach.is_in([FIRB,
AIRB])``, raising CRM017), so on an A-IRB leg ``ofcp_lgd_cash_deposit`` reports
0.0. That is truthful — the engine grants such a deposit no recognition — and it
is declared rather than silent, because CRM017 already fires.

Narrowing that gate to F-IRB only is a SEPARATE, CAPITAL-AFFECTING decision and
must not be taken as part of a reporting-basis change. Populating the carrier on
an A-IRB leg feeds ``apply_third_party_deposit_rw_mapping``, which
``engine/sa/calculator.py`` runs UNCONDITIONALLY to produce the SA-equivalent
risk weight for the Basel 3.1 output floor; the blend is benefit-only capped, so
it could only lower that floor wherever it binds. It needs its own review and
its own regression evidence against the floor.

``life_ins_collateral_value`` is not gated, so col 0172 populates on both IRB
approaches and the published cols 0170-0173 rules stop passing vacuously.

References:
    CRR Art. 200(1): other funded credit protection (deposits, life policies,
        instruments repurchased on request)
    CRR Art. 232: Art. 200(1) protection treated as a guarantee (substitution)
    PRA PS1/26 Art. 169A: LGD Modelling Collateral Method election
    PS1/26 Annex II col 0060 / cols 0171-0173: the mutually exclusive routing
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.enums import AIRBCollateralMethod, ApproachType
from rwa_calc.engine.crm.collateral import airb_lgd_preserved_expr
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from collections.abc import Collection

    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


@cites("CRR Art. 232")
@cites("PS1/26, paragraph 169A")
def route_other_funded_protection(
    exposures: pl.LazyFrame,
    config: CalculationConfig,
    *,
    pack: ResolvedRulepack | None = None,
    present: Collection[str] | None = None,
) -> pl.LazyFrame:
    """Split the Art. 200(1) amounts between the substitution and LGD blocks.

    Reads the two amounts the earlier CRM sub-steps already produced —
    ``third_party_deposit_value`` (Art. 200(1)(a)) and
    ``life_ins_collateral_value`` (Art. 200(1)(b)) — and emits:

    ==============================  ====  ==================================
    carrier                         cell  content
    ==============================  ====  ==================================
    ``ofcp_lgd_cash_deposit``       0171  deposit, on the LGD-Modelling route
    ``ofcp_lgd_life_insurance``     0172  policy, on every IRB leg
    ``ofcp_substitution_amount``    0060  the rest, on the Art. 232 route
    ==============================  ====  ==================================

    One boolean per amount selects its branch, so no pound of either is in both
    blocks — the exclusivity is structural, not a convention a consumer must uphold.
    A Standardised leg keeps both amounts in ``ofcp_substitution_amount``: Art. 232(3)
    replaces the risk weight there.
    Col 0173 (Art. 200(1)(c), instruments repurchased on request) has no engine
    carrier and stays 0.0 downstream.

    The two LGD carriers are capped per exposure: PS1/26 p.107 repeats "The
    value of collateral reported shall be limited to the value of the exposure
    at the level of an individual exposure" for each of 0171/0172/0173.
    ``ofcp_substitution_amount`` is NOT capped here — the whole substitution
    block (cols 0040+0050+0060) is capped jointly at the leg's gross exposure
    downstream by ``reporting/corep/crm_substitution.py::irb_block_cap_scale``,
    which sheds the over-run proportionally across the block; capping a single
    limb first would double-count the shed.

    Both source columns are producer-sealed non-null — each sub-step emits
    either a computed value or an explicit ``0.0`` default — so no null fill is
    needed or performed here.

    ``present`` is the CRM processor's column set for the Art. 200(1) block,
    forwarded to ``ensure_columns`` so this step does not walk the CRM plan a
    second time for one membership test. It was resolved before the block ran
    and is measurably STALE here (short by the 4 ``life_ins_*`` /
    ``third_party_deposit_*`` columns the two preceding sub-steps wrote), which
    is sound only because none of them is the single name tested — safe by
    ASSERTION, not construction. ``ensure_columns`` re-derives from the frame
    before it would inject anything, so an omission cannot silently null a live
    column here; see its docstring for why that direction is the dangerous one.
    Omitted, the schema is resolved exactly as before.
    """
    resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
    # The deposit's route exists only where the firm both CAN and DID elect LGD Modelling.
    # ``airb_lgd_collateral_method_applicable`` is a Basel-3.1-only Feature, so
    # under CRR this is False and every deposit stays on the Art. 232 route.
    # Read as a Feature, never a regime bool.
    lgd_modelling_elected = (
        bool(resolved_pack.feature("airb_lgd_collateral_method_applicable"))
        and config.airb_collateral_method == AIRBCollateralMethod.LGD_MODELLING
    )

    deposit = pl.col("third_party_deposit_value")
    life_insurance = pl.col("life_ins_collateral_value")
    exposure_cap = pl.col("ead_gross")
    on_irb_leg = pl.col("approach").is_in([ApproachType.FIRB.value, ApproachType.AIRB.value])
    policy_in_lgd = (
        pl.when(on_irb_leg)
        .then(pl.min_horizontal(life_insurance, exposure_cap))
        .otherwise(pl.lit(0.0))
        .alias("ofcp_lgd_life_insurance")
    )
    substitution_total = (
        pl.when(on_irb_leg).then(deposit).otherwise(pl.sum_horizontal(deposit, life_insurance))
    )
    # PRA CRM Appendix 1, Part Two directs a slotting exposure to FCCM.
    # A third-party deposit or life policy is Other Funded Credit Protection,
    # recognised on the separate assumed-SA floor leg but not the own slotting
    # book. Preserve the underlying values for that separate calculation.
    if resolved_pack.feature("slotting_fccm_adjusts_exposure"):
        substitution_total = (
            pl.when(pl.col("approach") == ApproachType.SLOTTING.value)
            .then(0.0)
            .otherwise(substitution_total)
        )

    if not lgd_modelling_elected:
        logger.debug("Art. 200(1)(a) deposits routed wholly to the Art. 232 substitution block")
        return exposures.with_columns(
            pl.lit(0.0).alias("ofcp_lgd_cash_deposit"),
            policy_in_lgd,
            substitution_total.alias("ofcp_substitution_amount"),
        )

    # Per-row limb test. ``airb_lgd_preserved_expr`` is the SAME expression that
    # defines the A-IRB collateral pool, so the routing and the pool can never
    # drift: it is True only for an A-IRB row whose modelled LGD actually stands,
    # which excludes an Art. 169B insufficient-data row that has fallen back to
    # the supervisory formula and therefore reports on the substitution limb.
    #
    # It inspects ``schema_names`` for exactly one column, so seal that column
    # onto the frame rather than probing the schema here: ``ensure_columns``
    # injects a typed NULL when absent, which the callee's ``.fill_null(True)``
    # resolves to the same value as its column-absent branch returns. The two
    # paths are therefore behaviourally identical, and the set below is exact.
    exposures = ensure_columns(
        exposures,
        {"has_sufficient_collateral_data": ColumnSpec(pl.Boolean, required=False)},
        present=present,
    )
    on_lgd_route = airb_lgd_preserved_expr(
        config, {"has_sufficient_collateral_data"}, pack=resolved_pack
    )
    logger.debug("Art. 200(1)(a) deposits routed per-leg (LGD Modelling Collateral Method elected)")
    return exposures.with_columns(
        pl.when(on_lgd_route)
        .then(pl.min_horizontal(deposit, exposure_cap))
        .otherwise(pl.lit(0.0))
        .alias("ofcp_lgd_cash_deposit"),
        policy_in_lgd,
        pl.when(on_lgd_route)
        .then(pl.lit(0.0))
        .otherwise(substitution_total)
        .alias("ofcp_substitution_amount"),
    )
