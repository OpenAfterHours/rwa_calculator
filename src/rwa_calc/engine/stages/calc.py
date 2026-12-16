"""
Calculator stage adapter — split-once with shared branch collect.

Pipeline position:
    re_splitter -> calculators -> equity_calculator -> aggregator

Key responsibilities:
- Compute CRR Art. 501 E* (SME tier threshold input) across the full
  unified frame so SA / IRB / slotting siblings in the same group of
  connected clients all contribute, the groups resolved from the run's
  ``lending_mappings`` as the hierarchy stage resolved them (no-op when
  supporting factors are disabled — Basel 3.1).
- Basel 3.1 output floor: run ``calculate_unified`` for the SA-equivalent
  RW on all rows pre-split. In-memory CPU runs share that result through
  ``calc_unified_sa`` before building the three branch plans.
- Split once by approach and run each branch calculator on its subset
  (all still lazy).
- Collect all branches via ``materialise_sealed_branches`` (conform each
  to its edge contract before the shared collect_all, brand after).
- Accumulate calculator data-quality warnings (SA004/SA005/SF001, EL
  diagnostics) on the BRANCH_ERRORS channel with their ORIGINAL codes.

References:
- CRR Art. 501 (SME supporting factor E*); CRR Art. 92(3a)/PS1/26 (output
  floor S-TREA)
- docs/plans/target-architecture-migration.md (Phase 4)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.contracts.edges import CALC_BRANCH_EDGES
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.domain.enums import RiskType
from rwa_calc.engine.aggregator._schemas import SA_CCR_APPROACH
from rwa_calc.engine.branch_split import (
    is_irb_approach,
    is_sa_branch_approach,
    is_slotting_approach,
)
from rwa_calc.engine.materialise import materialise_edge, materialise_sealed_branches
from rwa_calc.engine.orchestrator import (
    BRANCH_ERRORS,
    COMPONENTS,
    CRM_ADJUSTED,
    GROUP_OBLIGOR_INCREMENTS,
    IRB_RESULTS,
    RAW_DATA,
    SA_RESULTS,
    SLOTTING_RESULTS,
)
from rwa_calc.engine.supporting_factors import compute_e_star_group_drawn

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.context import PipelineContext
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook import RulepackV0

logger = logging.getLogger(__name__)

# SA-CCR floor-tagging needs ``risk_type`` to be present on the SA branch even
# for portfolios with no derivatives book. Declared optional (default null) so
# ``ensure_columns`` injects it as a no-op when absent — the SA-CCR ``when``
# predicate then evaluates to False for ordinary SA rows.
_SA_CCR_TAG_SCHEMA: dict[str, ColumnSpec] = {
    "risk_type": ColumnSpec(dtype=pl.String, default=None, required=False),
}


def run(
    ctx: PipelineContext,
    rulepack: RulepackV0,
    run_config: CalculationConfig,
) -> PipelineContext:
    """Run the split-once branch calculation with a shared collect."""
    crm_adjusted = ctx.get(CRM_ADJUSTED)
    components = ctx.get(COMPONENTS)

    # Start from the re_split_exit edge, before the approach filters.
    exposures = crm_adjusted.exposures

    # Branch-path error channel: calculator data-quality warnings merge
    # into the result bundle with their ORIGINAL codes — the PipelineError
    # channel would rewrite them to PIPELINE_*.
    branch_errors: list[CalculationError] = []

    # Compute Art. 501 E* across the full unified frame so SA / IRB /
    # slotting siblings in the same lending group all contribute. Without
    # this, each branch's apply_factors would compute the window sum on
    # its own subset and under-count E* whenever a group spans multiple
    # approaches. No-op when supporting factors are disabled (Basel 3.1).
    # On a solo / sub-consolidated run the hierarchy stage's group increments
    # add what the obligor owes the reporting group's OTHER entities (Art.
    # 501(1) "owed to the institution, its subsidiaries, its parent
    # undertakings and other subsidiaries of those parent undertakings").
    # The groups are resolved from the run's ``lending_mappings`` by the same
    # function the hierarchy stage used for the retail threshold, so E* and the
    # threshold test one definition of the group of connected clients (a
    # member of two groups counts in both; CRR Art. 4(1)(39)).
    exposures = compute_e_star_group_drawn(
        exposures,
        run_config,
        errors=branch_errors,
        pack=rulepack.pack,
        group_increments=ctx.get_or(GROUP_OBLIGOR_INCREMENTS, None),
        lending_mappings=ctx.get(RAW_DATA).lending_mappings,
    )

    # For Basel 3.1 output floor: SA-equivalent RW needed on all rows
    if rulepack.pack.feature("output_floor"):
        exposures = components.sa_calculator.calculate_unified(
            exposures, run_config, errors=branch_errors, pack=rulepack.pack
        )
        # Each branch resolves the full SA schema several times before
        # collect_all can share any execution. Flatten that plan once, after
        # computing the floor inputs for every approach. Spill and legacy
        # streaming keep their existing sequential branch sinks to avoid
        # writing and rereading another full-width parquet file.
        if run_config.collect_engine == "cpu" and not run_config.spill_edges:
            exposures = materialise_edge(exposures, run_config, "calc_unified_sa")

    # Split once by approach. The three predicates come from
    # ``engine/branch_split.py`` so that ``calculate_unified`` — which decides
    # which rows it computes ``rwa_pre_factor`` for, and which is the only
    # arithmetic the SA branch gets under the output floor — selects the same
    # population this filter routes here (P1.317).
    sa_branch = exposures.filter(is_sa_branch_approach())
    irb_branch = exposures.filter(is_irb_approach())
    slotting_branch = exposures.filter(is_slotting_approach())

    # Process each branch (all still lazy)
    if rulepack.pack.feature("output_floor"):
        # SA already calculated by calculate_unified above — add
        # aggregator columns that calculate_branch normally provides.
        #
        # Counterparty-credit-risk rows (synthetic netting-set rows) are
        # risk-weighted via the SA but, unlike ordinary SA exposures, must
        # enter the output-floor S-TREA / U-TREA numerators (PS1/26 Art. 92(3A):
        # CCR exposures are NOT on the S-TREA exclusion list). Two families
        # qualify:
        #   - SA-CCR OTC derivatives (risk_type == "CCR_DERIVATIVE"), and
        #   - FCCM SFTs (risk_type == "CCR_SFT"; SFTs are likewise absent from
        #     the Art. 92(3A) exclusion list — both are CCR exposures whose EAD
        #     is computed under Part Three, Title II, Chapter 6).
        # Both carry the distinct ``SA_CCR_APPROACH`` label so the aggregator's
        # single ``approach_applied`` discriminator routes them into
        # FLOOR_ELIGIBLE_APPROACHES (floor numerator) and out of SA_APPROACHES
        # (plain-SA total) — moving the RWA into the floor buckets without
        # double-counting. The underlying ``approach`` column is left untouched,
        # so SA risk-weight routing is unaffected. Only applies under the
        # output-floor (Basel 3.1) path.
        #
        # This relabel IS load-bearing for reporting, and must not be reverted:
        # ``approach_applied`` is the column the sealed reporting ledger projects
        # (as ``reporting_approach_origin``), so under Basel 3.1 a CCR leg does
        # NOT carry the plain ``standardised`` label downstream. Two consumers
        # compensate, deliberately and locally:
        #   - ``reporting/corep/c02.py::_SA_APPROACHES`` admits ``standardised_ccr``
        #     into C 02.00's SA row 0060 and its Art. 112 class rows, so the
        #     template foots (Annex II row 0050 covers counterparty credit risk).
        #   - ``reporting/corep/c07.py::_CCR_RISK_TYPES`` admits the CCR rows by
        #     ``risk_type``, never by the approach label — the label differs by
        #     regime, ``risk_type`` does not.
        # See docs/plans/c07-ccr-derivatives.md.
        sa_result = ensure_columns(sa_branch, _SA_CCR_TAG_SCHEMA).with_columns(
            pl.when(
                pl.col("risk_type").is_in([RiskType.CCR_DERIVATIVE.value, RiskType.CCR_SFT.value])
            )
            .then(pl.lit(SA_CCR_APPROACH))
            .otherwise(pl.col("approach"))
            .alias("approach_applied"),
            pl.col("rwa_post_factor").alias("rwa_final"),
        )
    else:
        sa_result = components.sa_calculator.calculate_branch(
            sa_branch, run_config, errors=branch_errors, pack=rulepack.pack
        )

    irb_result = components.irb_calculator.calculate_branch(
        irb_branch, run_config, errors=branch_errors, pack=rulepack.pack
    )
    slotting_result = components.slotting_calculator.calculate_branch(
        slotting_branch, run_config, errors=branch_errors, pack=rulepack.pack
    )

    # Collect all branches. In cpu mode, uses collect_all with CSE so
    # shared upstream computes once. In spill mode, sinks each branch to
    # disk sequentially (peak memory = 1 branch at a time). Each branch is
    # conformed to its edge contract before the shared collect and branded
    # after (Phase 3 branch-exit seal).
    sa_df, irb_df, slotting_df = materialise_sealed_branches(
        [sa_result, irb_result, slotting_result],
        run_config,
        [
            CALC_BRANCH_EDGES["sa_branch"],
            CALC_BRANCH_EDGES["irb_branch"],
            CALC_BRANCH_EDGES["slotting_branch"],
        ],
    )
    sa_rows = sa_df.height
    irb_rows = irb_df.height
    slotting_rows = slotting_df.height
    logger.info(
        "calculators materialised %d rows (sa=%d, irb=%d, slotting=%d)",
        sa_rows + irb_rows + slotting_rows,
        sa_rows,
        irb_rows,
        slotting_rows,
        extra={
            "stage": "calculators",
            "row_count": sa_rows + irb_rows + slotting_rows,
        },
    )

    return (
        ctx.put(SA_RESULTS, sa_df)
        .put(IRB_RESULTS, irb_df)
        .put(SLOTTING_RESULTS, slotting_df)
        .put(BRANCH_ERRORS, tuple(branch_errors))
    )
