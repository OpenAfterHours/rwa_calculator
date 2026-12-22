"""
Aggregation stage adapter.

Pipeline position:
    equity_calculator -> aggregator -> AggregatedResultBundle (terminal)

Key responsibilities:
- Run ``OutputAggregator.aggregate`` over the three collected branch
  DataFrames (re-wrapped ``.lazy()``), the equity bundle, and the
  securitisation audit pass-through. The aggregator owns the output-floor
  merge, the equity merge, and the ``aggregator_exit`` seal.
- Merge BRANCH_ERRORS into the result bundle with their original codes
  (verbatim pre-fold merge point — before the facade's loader/CCR/
  pipeline-error merge).
- BA-CVA roll-up (P8.60/P8.62/P8.63): when the firm has an SA-CCR derivatives
  book AND the ``cva_ba_cva`` pack Feature is enabled (Basel 3.1 only), name
  every derivative counterparty missing from the BA-CVA counterparty input with
  a CCR030 WARNING (CC-16), and — when that input is present — compute the
  portfolio RWEA_CVA off the SA-CCR synthetic derivative rows of the calculator
  branches and surface it on ``AggregatedResultBundle.cva_rwa`` alongside the
  descriptive ``cva_method`` (``"BA-CVA"`` for both the reduced and full
  sub-cases) and ``cva_hedges_recognised`` (``True`` when at least one eligible
  hedge fed the full-K path, ``False`` for the reduced path). The CVA RWEA is
  additive to the default-risk total (``Σ rwa_final`` over the results frame) —
  it is a standalone scalar, not folded into ``rwa_final``. No-op (all three
  fields stay None) otherwise.
- BA-CVA is computed BEFORE the aggregator runs and handed to it as
  ``cva_rwa``, because the CVA own-funds requirement x 12.5 sits inside BOTH legs
  of the Basel 3.1 output floor's max (PS1/26 Art. 92(3)(d), 92(3A), 92(4)(b) —
  no CVA approach is on the 3A exclusion list). It reads only the CCR rows'
  EAD_NS and alpha, which the floor never touches, so computing it off the
  branch frames rather than the floored results gives the same figure (P1.367).

References:
- CRR Art. 92(3a) / PRA PS1/26: output floor application at aggregation
- PRA PS1/26 Credit Valuation Adjustment Risk Part Ch.4.2-4.10 (BA-CVA reduced
  and full; CRR2 Art. 384 Basic Approach)
- PRA PS1/26 Own Funds Part 4(b): own-funds -> RWEA multiplier (x12.5)
- docs/plans/target-architecture-migration.md (Phase 4)
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.orchestrator import (
    BRANCH_ERRORS,
    COMPONENTS,
    CRM_ADJUSTED,
    EQUITY_RESULT,
    IRB_RESULTS,
    RAW_DATA,
    RESULT,
    SA_RESULTS,
    SLOTTING_RESULTS,
)

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.context import PipelineContext
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.engine.cva import BaCvaResult
    from rwa_calc.rulebook import RulepackV0

logger = logging.getLogger(__name__)

# SA-CCR synthetic rows the BA-CVA charge reads EAD_NS from carry this
# exposure_reference prefix (one per netting set; see engine/ccr).
_CCR_EXPOSURE_PREFIX: str = "ccr__"


def run(
    ctx: PipelineContext,
    rulepack: RulepackV0,
    run_config: CalculationConfig,
) -> PipelineContext:
    """Aggregate the collected branch results into the final bundle."""
    components = ctx.get(COMPONENTS)
    crm_adjusted = ctx.get(CRM_ADJUSTED)
    sa_results = ctx.get(SA_RESULTS).lazy()
    irb_results = ctx.get(IRB_RESULTS).lazy()
    slotting_results = ctx.get(SLOTTING_RESULTS).lazy()

    # BA-CVA first: its RWEA is an input to the output floor (module docstring).
    branches = pl.concat([sa_results, irb_results, slotting_results], how="diagonal_relaxed")
    cva, cva_errors = _ba_cva_roll_up(
        ctx, rulepack, branches, run_config.ccr.cva_has_imm_permission
    )
    cva_rwea = cva.rwea if cva is not None else None

    result = components.output_aggregator.aggregate(
        sa_results=sa_results,
        irb_results=irb_results,
        slotting_results=slotting_results,
        equity_bundle=ctx.get(EQUITY_RESULT),
        config=run_config,
        securitisation_audit=crm_adjusted.securitisation_audit,
        securitisation_positions=ctx.get(RAW_DATA).securitisation_positions,
        pack=rulepack.pack,
        cva_rwa=cva_rwea if cva_rwea is not None else 0.0,
        reporting_context=_reporting_context(
            run_config, ctx.get(RAW_DATA).model_permissions, cva, not cva_errors
        ),
    )

    # Merge branch-path calculator warnings, codes preserved.
    branch_errors = ctx.get_or(BRANCH_ERRORS, ())
    if branch_errors:
        result = replace(result, errors=list(result.errors) + list(branch_errors))

    if cva_errors:
        result = replace(result, errors=list(result.errors) + cva_errors)
    if cva is not None and cva_rwea is not None:
        result = replace(
            result,
            cva_rwa=cva_rwea,
            cva_method="BA-CVA",
            cva_hedges_recognised=cva.hedges_recognised,
        )

    return ctx.put(RESULT, result)


def _reporting_context(
    config: CalculationConfig,
    model_register: pl.LazyFrame | None,
    cva: BaCvaResult | None,
    cva_complete: bool,
) -> pl.LazyFrame:
    """One row of portfolio-wide permissions and CVA, collected with the reporting views."""
    modelled = {ApproachType.FIRB, ApproachType.AIRB, ApproachType.SLOTTING}
    if model_register is None:
        permissions = config.irb_permissions
        credit_model = permissions is not None and any(
            not modelled.isdisjoint(approaches) for approaches in permissions.permissions.values()
        )
        context = pl.LazyFrame({"reporting_credit_model_permission": [credit_model]})
    else:
        # An explicitly empty register overrides the configuration, and any() returns False.
        context = model_register.select(
            pl.col("approach")
            .is_in([method.value for method in modelled])
            .any()
            .alias("reporting_credit_model_permission")
        )
    any_model = pl.col("reporting_credit_model_permission") | config.uses_non_credit_internal_models
    carriers = {
        "reporting_cva_coverage_complete": pl.lit(cva_complete),
        "reporting_any_model_permission": any_model,
        "reporting_floor_applicable": any_model & config.output_floor.is_floor_applicable(),
    }
    if cva is not None and cva.rwea is not None:
        carriers["cva_rwa"] = pl.lit(cva.rwea, dtype=pl.Float64)
        carriers.update(
            {
                f"cva_{name}": pl.lit(value, dtype=pl.Float64)
                for name, value in cva._asdict().items()
                if name not in ("rwea", "hedges_recognised") and value is not None
            }
        )
    return context.with_columns(**carriers)


def _ba_cva_roll_up(
    ctx: PipelineContext,
    rulepack: RulepackV0,
    branches: pl.LazyFrame,
    has_imm_permission: bool = False,
) -> tuple[BaCvaResult | None, list[CalculationError]]:
    """Compute the portfolio BA-CVA result and its coverage warnings.

    Out of scope — ``(None, [])`` — when the firm has no derivative or SFT book.
    Where the regime disables the ``cva_ba_cva`` pack Feature (CRR; the regime gate
    is a cited pack Feature, never a ``config.is_basel_3_1`` branch) there is no
    result, and a CCR042 WARNING says that the CRR requirement is not calculated.
    A covered counterparty missing from the
    BA-CVA counterparty input is named by a CCR030 WARNING (CC-16) — including
    the case where no CVA input was supplied at all. The returned :class:`BaCvaResult` carries both the RWEA and the
    single ``hedges_recognised`` discriminator (``True`` when at least one
    eligible hedge fed the full-K path) so the roll-up never re-derives the
    full-vs-reduced condition. ``branches`` is the concatenated calculator
    branch output, read before the aggregator: the ``ccr__`` rows carry the same
    EAD_NS and alpha there as on the aggregated results frame.

    References:
        PRA PS1/26 Credit Valuation Adjustment Risk Part 1.2, 4.1, Ch.4.2-4.10;
        Own Funds Part 4(b).
    """
    data = ctx.get(RAW_DATA)
    if data.ccr is None and data.sft is None:
        return None, []
    from rwa_calc.engine.cva import (
        compute_ba_cva_rwa,
        crr_cva_not_calculated_errors,
        uncovered_cva_counterparty_errors,
    )

    ccr_rows = branches.filter(pl.col("exposure_reference").str.starts_with(_CCR_EXPOSURE_PREFIX))
    if not rulepack.pack.feature("cva_ba_cva"):
        return None, crr_cva_not_calculated_errors(ccr_rows)

    errors = uncovered_cva_counterparty_errors(ccr_rows, data.cva_counterparties)
    if errors:
        logger.warning(
            "%d covered counterparty(ies) have no BA-CVA input row - no CVA charge for them",
            len(errors),
        )
    if data.cva_counterparties is None:
        return None, errors

    from rwa_calc.engine.cva.ba_cva import CvaNettingSetInputError

    try:
        cva = compute_ba_cva_rwa(
            data.cva_counterparties,
            ccr_rows,
            rulepack.pack,
            data.cva_hedges,
            has_imm_permission=has_imm_permission,
        )
    except CvaNettingSetInputError as exc:
        return None, [*errors, *exc.errors]
    if cva.rwea is not None:
        logger.info(
            "BA-CVA RWEA computed: %.2f (hedges_recognised=%s)",
            cva.rwea,
            cva.hedges_recognised,
        )
    return cva, errors
