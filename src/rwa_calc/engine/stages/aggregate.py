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

from rwa_calc.contracts.edges import AGGREGATOR_EXIT_EDGE, reseal_with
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
from rwa_calc.engine.utils import has_rows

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
    )

    # Merge branch-path calculator warnings, codes preserved.
    branch_errors = ctx.get_or(BRANCH_ERRORS, ())
    if branch_errors:
        result = replace(result, errors=list(result.errors) + list(branch_errors))

    if cva_errors:
        result = replace(result, errors=list(result.errors) + cva_errors)
    permissions = run_config.irb_permissions
    modelled = {ApproachType.FIRB, ApproachType.AIRB, ApproachType.SLOTTING}
    credit_model = permissions is not None and any(
        not modelled.isdisjoint(approaches) for approaches in permissions.permissions.values()
    )
    model_register = ctx.get(RAW_DATA).model_permissions
    if model_register is not None:
        # A supplied register, including an empty one, overrides config. Read
        # only the first matching method and broadcast the portfolio decision:
        # projecting ledger columns must never join exposures to permission rows.
        credit_model = has_rows(
            model_register.select("approach").filter(
                pl.col("approach").is_in([method.value for method in modelled])
            )
        )
    any_model = credit_model or run_config.uses_non_credit_internal_models
    carriers = {
        "reporting_cva_coverage_complete": pl.lit(not cva_errors),
        "reporting_credit_model_permission": pl.lit(credit_model),
        "reporting_any_model_permission": pl.lit(any_model),
        "reporting_floor_applicable": pl.lit(
            any_model and run_config.output_floor.is_floor_applicable()
        ),
    }
    if cva is not None and cva_rwea is not None:
        carriers["cva_rwa"] = pl.lit(cva_rwea, dtype=pl.Float64)
        carriers.update(
            {
                f"cva_{name}": pl.lit(value, dtype=pl.Float64)
                for name, value in cva._asdict().items()
                if name not in ("rwea", "hedges_recognised") and value is not None
            }
        )
        result = replace(
            result,
            cva_rwa=cva_rwea,
            cva_method="BA-CVA",
            cva_hedges_recognised=cva.hedges_recognised,
        )
    result = replace(result, results=reseal_with(result.results, carriers, AGGREGATOR_EXIT_EDGE))

    return ctx.put(RESULT, result)


def _ba_cva_roll_up(
    ctx: PipelineContext,
    rulepack: RulepackV0,
    branches: pl.LazyFrame,
    has_imm_permission: bool = False,
) -> tuple[BaCvaResult | None, list[CalculationError]]:
    """Compute the portfolio BA-CVA result and its coverage warnings.

    Out of scope — ``(None, [])`` — when the regime disables the ``cva_ba_cva``
    pack Feature (CRR; the regime gate is a cited pack Feature, never a
    ``config.is_basel_3_1`` branch) or the firm has no derivative or SFT book.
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
    if not rulepack.pack.feature("cva_ba_cva"):
        logger.debug("cva_ba_cva feature disabled for regime - skipping BA-CVA roll-up")
        return None, []

    from rwa_calc.engine.cva import compute_ba_cva_rwa, uncovered_cva_counterparty_errors

    ccr_rows = branches.filter(pl.col("exposure_reference").str.starts_with(_CCR_EXPOSURE_PREFIX))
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
