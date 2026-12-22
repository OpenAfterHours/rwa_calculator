"""
Output Aggregator for RWA Calculations.

Pipeline position:
    SA/IRB/Slotting/Equity Calculators -> OutputAggregator -> AggregatedResultBundle

Key responsibilities:
- Combining per-approach calculator results into a unified view
- Computing portfolio-level EL summary with T2 credit cap
- Computing OF-ADJ from EL summary and capital-tier inputs
- Applying output floor (Basel 3.1) with OF-ADJ
- Generating supporting factor impact (CRR)
- Generating summaries by exposure class and approach
- Generating pre/post-CRM regulatory reporting views

References:
- PRA PS1/26 Art. 92 para 2A: TREA = max(U-TREA, x * S-TREA + OF-ADJ)
- CRE99.1-8: Output floor (Basel 3.1)
- PS1/26 Ch.12: PRA output floor implementation
- CRR Art. 501/501a: SME and infrastructure supporting factors
- CRR Art. 62(d): T2 credit cap (0.6% of IRB RWA)
- CRR Art. 158-159: EL shortfall/excess treatment
"""

from __future__ import annotations

import logging
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

import polars as pl
import polars.selectors as cs
from watchfire import cites

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.edges import (
    AGGREGATOR_EXIT_EDGE,
    FLOOR_IMPACT_EDGE,
    REPORTING_CLASS_PRE_DEFAULT_COL,
    SUMMARY_BY_APPROACH_EDGE,
    SUMMARY_BY_CLASS_EDGE,
    SUMMARY_BY_CLASS_METHOD_EDGE,
    SUPPORTING_FACTOR_IMPACT_EDGE,
    seal,
)
from rwa_calc.contracts.errors import non_finite_input_warning, non_finite_output_error
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.aggregator._el_summary import compute_el_portfolio_summary
from rwa_calc.engine.aggregator._equity_prep import prepare_equity_results
from rwa_calc.engine.aggregator._facility_share import (
    drop_losing_candidates,
    resolvable_candidate,
    resolve_facility_shares,
)
from rwa_calc.engine.aggregator._floor import (
    apply_floor_with_impact,
    compute_of_adj,
    gcra_cap_base,
)
from rwa_calc.engine.aggregator._lgd_floor_check import check_retail_re_portfolio_lgd_floors
from rwa_calc.engine.aggregator._securitisation import (
    apply_residual_multiplier,
    generate_securitisation_audit,
    generate_securitisation_summary,
    retained_position_ledger,
)
from rwa_calc.engine.aggregator._summaries import (
    generate_summary_by_approach,
    generate_summary_by_class,
    generate_summary_by_class_method,
    method_label_expr,
)
from rwa_calc.engine.aggregator._supporting_factors import generate_supporting_factor_impact
from rwa_calc.engine.aggregator._utils import collect_views, resolve_own_approach_rwa_col
from rwa_calc.engine.sa.re_class import is_commercial_re_class
from rwa_calc.engine.sa.subordinated_debt import is_b31_subordinated_debt
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date
    from decimal import Decimal

    from rwa_calc.contracts.bundles import ELPortfolioSummary, EquityResultBundle
    from rwa_calc.contracts.config import CalculationConfig, OutputFloorConfig
    from rwa_calc.contracts.errors import CalculationError
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


class OutputAggregator:
    """
    Aggregate per-approach calculator results into final output.

    Implements OutputAggregatorProtocol. Combines SA, IRB, Slotting,
    and Equity results, applies regulatory adjustments (output floor,
    supporting factors), and produces all summary and reporting views.
    """

    @cites("PS1/26, paragraph 92")
    def aggregate(
        self,
        sa_results: pl.LazyFrame,
        irb_results: pl.LazyFrame,
        slotting_results: pl.LazyFrame,
        equity_bundle: EquityResultBundle | None,
        config: CalculationConfig,
        securitisation_audit: pl.LazyFrame | None = None,
        *,
        securitisation_positions: pl.LazyFrame | None = None,
        pack: ResolvedRulepack | None = None,
        cva_rwa: float = 0.0,
        reporting_context: pl.LazyFrame | None = None,
    ) -> AggregatedResultBundle:
        """
        Aggregate calculator outputs into final result bundle.

        Args:
            sa_results: SA branch results (already collected and re-lazied).
            irb_results: IRB branch results.
            slotting_results: Slotting branch results.
            equity_bundle: Equity result bundle (optional, separate path).
            config: Calculation configuration.
            securitisation_audit: Resolved securitisation lookup from the
                allocator stage (one row per securitised exposure carrying
                residual_pct + pool_allocations + audit_status). None when
                no allocations were supplied.
            pack: Resolved rulepack for the run's regime/date (Phase 5 — sources
                the ``output_floor`` / ``supporting_factors`` regime gates).
                Production threads the orchestrator's pack; direct callers may
                omit it, in which case one is resolved from ``config``.
            reporting_context: One row of portfolio-level permissions and CVA values to
                broadcast to the reporting ledger.
            cva_rwa: The portfolio BA-CVA RWEA (PS1/26 Art. 92(3)(d) x 12.5),
                computed by the aggregation stage before this call. It enters
                BOTH legs of the Basel 3.1 output floor's max and nothing else:
                it is never folded into ``rwa_final``. 0.0 when there is no CVA
                charge, and ignored where the floor does not apply.

        Returns:
            AggregatedResultBundle with all summaries and adjustments. Every
            frame field is eager-backed: the summary views are collected once
            here (in two ``collect_views`` batches, pre- and post-floor) and
            wrapped back with ``.lazy()``, so a downstream collect call is a
            near-free shallow collect rather than a plan re-execution.
        """
        resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack

        # Combine for summaries (data already materialised — cheap concat).
        # ``combined_unmultiplied`` retains the full ead_final / rwa_final
        # values so the per-pool securitisation summary can multiply by each
        # pool's allocation_pct against the un-multiplied parent total. The
        # main ``combined`` then gets the residual multiplier applied so the
        # existing summaries (by class, by approach, floor, EL, supporting
        # factors) naturally reflect the on-balance-sheet residual only --
        # ``ead_final × (1 - securitisation_pct)`` in the user's words.
        combined_unmultiplied = pl.concat(
            [sa_results, irb_results, slotting_results], how="diagonal_relaxed"
        )

        retained = None
        if securitisation_positions is not None and securitisation_audit is not None:
            retained = retained_position_ledger(
                securitisation_positions, securitisation_audit, config.reporting_date
            )
            combined_unmultiplied = pl.concat(
                [combined_unmultiplied, retained], how="diagonal_relaxed"
            )

        # Concat equity if present
        equity_results = None
        if equity_bundle and equity_bundle.results is not None:
            # ``include_sa_equivalent`` mirrors the SA calculator's ``output_floor``
            # gate on ``sa_rwa``: under Basel 3.1 equity is standardised-only
            # (Art. 147A), so its sa_rwa = its own pre-floor RWA and must reach the
            # disclosed S-TREA (OF 02.01 / C 02.00 / CMS). Equity sits in both
            # legs of the floor's max at its own RWEA (Art. 92(3) / 92(3A)); it is
            # not floor-eligible, so it never carries a share of the shortfall and
            # its rwa_final is unaffected.
            equity_prepared = prepare_equity_results(
                equity_bundle.results,
                include_sa_equivalent=resolved_pack.feature("output_floor"),
            )
            combined_unmultiplied = pl.concat(
                [combined_unmultiplied, equity_prepared], how="diagonal_relaxed"
            )
            equity_results = equity_bundle.results

        # --- Facility-share candidate resolution (firm policy) --------------
        # A shared facility's undrawn commitment arrives here as one PRICED
        # CANDIDATE row per member (``engine/hierarchy/facility_undrawn.py``),
        # each carrying the full headroom under its own member's class, model
        # permission, PD/LGD and CRM. Exactly one survives.
        #
        # The choice has to be made HERE — ahead of the applied-class overlay,
        # the securitisation views, the residual multiplier, the expected-loss
        # summary and the output floor — because
        # ``compute_el_portfolio_summary`` reads the BRANCH frames directly and
        # ``apply_floor_with_impact`` sums every row into U-TREA and S-TREA.
        # A drop applied to the combined frame later is green on ``rwa_final``
        # and wrong on OF-ADJ, hence on the floor threshold.
        #
        # ``floor_applicable`` composes the regime Feature with the entity-scope
        # gate (never a ``config.is_basel_3_1`` branch — arch_check check 17);
        # the same pair drives the floor itself below.
        floor_applicable = (
            resolved_pack.feature("output_floor") and config.output_floor.is_entity_in_scope()
        )
        floor_pct = (
            float(_output_floor_pct(resolved_pack, config.output_floor, config.reporting_date))
            if floor_applicable
            else 0.0
        )
        facility_share_resolution: pl.LazyFrame | None = None
        facility_share_summary = None
        # One probe, two facts: whether the book holds anything to resolve, and
        # the concatenated frame's column names (a filtered-to-empty frame keeps
        # its schema), which is what resolves the pre-floor RWA carrier without a
        # second schema read. The predicate is the resolver's OWN, so the probe
        # and the resolution cannot disagree about what counts as a candidate.
        share_candidates = collect_views(
            {"facility_share_candidates": combined_unmultiplied.filter(resolvable_candidate())}
        )["facility_share_candidates"]
        combined_names = set(share_candidates.columns)
        own_rwa_col = resolve_own_approach_rwa_col(combined_names)
        if share_candidates.height and own_rwa_col is not None:
            facility_share_resolution, facility_share_summary = resolve_facility_shares(
                combined_unmultiplied,
                own_rwa_col=own_rwa_col,
                evaluate_trea=partial(
                    _facility_share_trea,
                    candidate_references=frozenset(
                        share_candidates.get_column("exposure_reference").to_list()
                    ),
                    combined=combined_unmultiplied,
                    irb_results=irb_results,
                    slotting_results=slotting_results,
                    column_names=combined_names,
                    config=config,
                    resolved_pack=resolved_pack,
                    floor_pct=floor_pct,
                    cva_rwa=cva_rwa,
                ),
                floor_applicable=floor_applicable,
                floor_pct=floor_pct,
                metric=config.facility_share_metric,
            )
            # One shared drop, on all FOUR frames a candidate can appear on:
            # ``compute_el_portfolio_summary`` reads the BRANCH frames directly,
            # so a drop applied to the combined frame alone is green on
            # ``rwa_final`` and wrong on the CET1 deduction.
            #
            # The three branch frames are left as plans over their own eager
            # backing rather than re-materialised. The eager-backed contract in
            # this module's return docstring covers the frames ``aggregate``
            # BUILDS; the sa/irb/slotting fields are the caller's passthroughs
            # (tests/unit/test_aggregator_eager_views.py says so in as many
            # words, and excludes them). Re-materialising them measured +39.3 ms
            # on the 20k benchmark book for no observable gain.
            combined_unmultiplied = drop_losing_candidates(
                combined_unmultiplied, facility_share_summary
            )
            sa_results = drop_losing_candidates(sa_results, facility_share_summary)
            irb_results = drop_losing_candidates(irb_results, facility_share_summary)
            slotting_results = drop_losing_candidates(slotting_results, facility_share_summary)

        # Applied reporting class (recon + COREP class dimension). Pure function
        # of columns already present on every branch exit, so it is added once
        # here and flows through the residual multiplier, output floor, post-CRM
        # views and the sealed results frame. ``exposure_class_post_crm`` is its
        # post-guarantee twin (guaranteed slice under the guarantor's class) that
        # the reconciliation ties out on; ``approach_post_crm`` is the matching
        # post-guarantee approach, so the two partition the same money the same way.
        combined_unmultiplied = _add_exposure_class_applied(
            combined_unmultiplied,
            report_subordinated_debt=resolved_pack.feature("sa_revised_risk_weight_overrides"),
        )
        combined_unmultiplied = _add_post_crm_reporting_class(combined_unmultiplied)
        combined_unmultiplied = _add_post_crm_reporting_approach(combined_unmultiplied)

        # Build the per-pool summary and the per-exposure reconciliation
        # BEFORE applying the residual multiplier -- the pool slice needs
        # the un-multiplied parent EAD.
        securitisation_summary = generate_securitisation_summary(combined_unmultiplied)
        if retained is not None and securitisation_summary is not None:
            retained_totals = retained.group_by("retained_position_pool").agg(
                pl.col("ead_final").sum().alias("retained_exposure_value"),
                pl.col("rwa_final").sum().alias("retained_own_rwea"),
                pl.col("sa_rwa").sum().alias("retained_standardised_rwea"),
                pl.col("retained_position_cet1_deduction").sum().alias("retained_cet1_deduction"),
            )
            securitisation_summary = securitisation_summary.join(
                retained_totals,
                left_on="pool_reference",
                right_on="retained_position_pool",
                how="left",
            )
        sec_audit_view = generate_securitisation_audit(combined_unmultiplied, securitisation_audit)

        # Apply the residual multiplier in-place so every downstream
        # summary, floor calc, and EL roll-up reflects only the on-balance-
        # sheet portion. When no allocations are present, the multiplier
        # column is a uniform 1.0 and this is a no-op.
        combined = apply_residual_multiplier(combined_unmultiplied)

        # Materialise the pre-floor views ONCE.  The calculator branches are
        # already eager (collected by materialise_branches at the calculator
        # edge), so these are plans over in-memory data; one pl.collect_all
        # shares the common subplan (concat + residual multiplier) across the
        # views.  Each frame is wrapped back with ``.lazy()`` so the bundle
        # fields stay LazyFrame-typed (migration Phase 1 — no bundle type
        # changes until the Phase 3 producer seal).  The by-class / by-approach
        # summaries are deferred until AFTER the output floor is applied below,
        # so they reflect the floored per-row RWA (P1.130).
        pre_floor_views: dict[str, pl.LazyFrame] = {
            "combined": combined,
        }
        if securitisation_summary is not None:
            pre_floor_views["securitisation_summary"] = securitisation_summary
        if sec_audit_view is not None:
            pre_floor_views["securitisation_audit"] = sec_audit_view
        pre_floor_dfs = collect_views(pre_floor_views)

        combined_df = pre_floor_dfs["combined"]
        combined = combined_df.lazy()

        # CCR Art. 308/309 default-fund-contribution roll-up: sum rwa_final over
        # the synthetic ``CCR_DEFAULT_FUND`` rows. Guarded for the column's
        # absence on CCR-free portfolios (risk_type is null/absent there).
        rwa_ccr_default_fund: float | None = None
        if {"risk_type", "rwa_final"} <= set(combined_df.columns):
            dfc_total = float(
                combined_df.filter(pl.col("risk_type") == "CCR_DEFAULT_FUND")
                .select(pl.col("rwa_final").fill_null(0.0).sum())
                .item()
            )
            if dfc_total > 0.0:
                rwa_ccr_default_fund = dfc_total

        # P8.52 CCR reporting roll-ups (COREP / Pillar-III scalars). Each is a
        # filtered sum over the already-materialised ``combined_df``; column-
        # presence-guarded so a CCR-free portfolio yields ``None`` not a raise.
        #
        # ead_ccr_total — CRR Art. 274(2): sum of ead_final over the synthetic
        # ``ccr__``-prefixed CCR derivative / SFT rows.
        ead_ccr_total: float | None = None
        if {"exposure_reference", "ead_final"} <= set(combined_df.columns):
            ead_total = float(
                combined_df.filter(pl.col("exposure_reference").str.starts_with("ccr__"))
                .select(pl.col("ead_final").sum())
                .item()
            )
            if ead_total > 0.0:
                ead_ccr_total = ead_total

        # rwa_ccr_default / rwa_ccr_qccp_trade — partition of the ``ccr__`` row
        # set by the QCCP trade-leg discriminator (cp_entity_type == "ccp" AND
        # cp_is_qccp.fill_null(True), mirroring the SA QCCP override). Default
        # is the complement (bilateral and non-QCCP rows); qccp_trade is the
        # QCCP partition (CRR Art. 306(1)/(4)).
        rwa_ccr_default: float | None = None
        rwa_ccr_qccp_trade: float | None = None
        if {
            "exposure_reference",
            "rwa_final",
            "cp_entity_type",
            "cp_is_qccp",
        } <= set(combined_df.columns):
            ccr_rows = combined_df.filter(pl.col("exposure_reference").str.starts_with("ccr__"))
            is_qccp_trade = (pl.col("cp_entity_type") == "ccp") & pl.col("cp_is_qccp").fill_null(
                True
            )
            default_total = float(
                ccr_rows.filter(~is_qccp_trade).select(pl.col("rwa_final").sum()).item()
            )
            if default_total > 0.0:
                rwa_ccr_default = default_total
            qccp_total = float(
                ccr_rows.filter(is_qccp_trade).select(pl.col("rwa_final").sum()).item()
            )
            if qccp_total > 0.0:
                rwa_ccr_qccp_trade = qccp_total

        # failed_trades_rwa — CRR Art. 378-380 / Art. 92(3)(ca): sum of
        # rwa_final over the synthetic ``SETTLEMENT_FAILED_TRADE`` rows.
        failed_trades_rwa: float | None = None
        if {"risk_type", "rwa_final"} <= set(combined_df.columns):
            ft_total = float(
                combined_df.filter(pl.col("risk_type") == "SETTLEMENT_FAILED_TRADE")
                .select(pl.col("rwa_final").sum())
                .item()
            )
            if ft_total > 0.0:
                failed_trades_rwa = ft_total

        if securitisation_summary is not None:
            securitisation_summary = pre_floor_dfs["securitisation_summary"].lazy()
        if sec_audit_view is not None:
            sec_audit_view = pre_floor_dfs["securitisation_audit"].lazy()

        # EL portfolio summary (T2 credit cap, CET1/T2 deductions)
        # Computed BEFORE the output floor because OF-ADJ depends on EL summary
        # results (IRB T2 credit and IRB CET1 deduction).
        #
        # IMPORTANT: The T2 credit cap (Art. 62(d)) uses un-floored IRB RWA,
        # not post-floor TREA.  Art. 62(d) references "risk-weighted exposure
        # amounts calculated under Chapter 3 of Title II of Part Three" — the
        # IRB chapter — not the portfolio-level floor from Art. 92(2A).
        # We intentionally pass the original irb_results / slotting_results
        # (which are unaffected by the floor applied to `combined` above),
        # NOT the floored `combined` LazyFrame.  Using post-floor TREA would
        # also create a circular dependency with the OF-ADJ formula.
        #
        # Securitisation: feed the residual-multiplied views so EL / PoolB /
        # T2 cap arithmetic reflects only the on-balance-sheet portion. The
        # IRB EL formula scales linearly with EAD, so this is equivalent to
        # multiplying the final EL summary by the residual fraction. The EL the
        # summary nets is the post-PS1/26 Art. 158(6A) ``el_after_adjustment``
        # where carried, including the complete OF 08 pre-/post-adjustment bridge.
        el_summary = compute_el_portfolio_summary(
            apply_residual_multiplier(irb_results),
            apply_residual_multiplier(slotting_results),
        )

        # CRR Art. 164(4)/(5) portfolio-level A-IRB retail-RE LGD-floor backstop.
        # CRR-only monitoring WARNING (never an RWA/LGD adjustment); Basel 3.1
        # disables the Feature — its per-exposure airb_lgd_floor supersedes it.
        # Reads the already-materialised ``combined_df`` (no extra collect).
        retail_re_lgd_floor_warnings: list[CalculationError] = []
        if resolved_pack.feature("crr_retail_re_portfolio_lgd_floor"):
            retail_re_lgd_floor_warnings = check_retail_re_portfolio_lgd_floors(
                combined_df, resolved_pack
            )

        # Apply portfolio-level output floor if applicable (Art. 92 para 2A)
        # Floor only applies to specific (institution_type, reporting_basis)
        # combinations — exempt entities use U-TREA with no floor add-on.
        floor_impact = None
        output_floor_summary = None
        if floor_applicable:
            # Compute OF-ADJ from EL summary + capital-tier config inputs
            # OF-ADJ = 12.5 * (IRB_T2 - IRB_CET1 - GCRA + SA_T2)
            # ELPortfolioSummary stores Decimal; convert to float for floor arithmetic.
            irb_t2, irb_cet1 = _capital_tier_inputs(el_summary, config.output_floor)
            sa_t2 = config.output_floor.sa_t2_credit

            of_adj_val, gcra_capped = compute_of_adj(
                irb_t2,
                irb_cet1,
                config.output_floor.gcra_amount,
                sa_t2,
                gcra_cap_base(combined, set(combined_df.columns)),
                pack=resolved_pack,
            )

            combined, floor_impact, output_floor_summary = apply_floor_with_impact(
                combined,
                combined,  # SA-equivalent RW already joined by SA calculator
                floor_pct,
                of_adj=of_adj_val,
                irb_t2_credit=irb_t2,
                irb_cet1_deduction=irb_cet1,
                gcra_amount=gcra_capped,
                sa_t2_credit=sa_t2,
                cva_rwa=cva_rwa,
            )
            if facility_share_summary is not None:
                # Which assignment decided the allocation, and what the other one
                # came to. Recorded on the summary so a flip is never inferred
                # from a moved obligor-level COREP row. Under CRR there is no
                # summary object at all, and the audit frame's per-candidate
                # ``metric_used`` is the only observable.
                output_floor_summary = replace(
                    output_floor_summary,
                    facility_share_metric_used=facility_share_summary.metric_used,
                    facility_share_trea_alternative=facility_share_summary.trea_alternative,
                )

        # Canonical reporting projection (Phase 7 S2): name the per-leg
        # substitution ledger on the frame that gets sealed. Applied AFTER the
        # residual multiplier and the output floor so the ``reporting_ead`` /
        # ``reporting_rw`` aliases mirror the sealed final values. No consumer
        # reads these columns yet (S4+ retarget the summaries/recon/reporting),
        # so this is provably cell-neutral.
        combined = _add_reporting_projection(combined)

        # Generate the persisted summaries as pure group-bys of the sealed
        # per-leg reporting ledger (Phase 7 S4) — the SINGLE by-class /
        # by-approach source. ``combined`` carries the reporting projection
        # and, when the floor bound, the per-row ``floor_impact_rwa`` add-on,
        # which ``total_rwa`` folds in so the reported totals reconcile with
        # ``output_floor_summary.total_rwa_post_floor`` (P1.130).
        # All four summary builders below read the SAME ``combined`` object,
        # and ``collect_schema()`` is O(plan NODES) — so its columns are
        # resolved once here and threaded rather than walked four times.
        combined_columns = frozenset(combined.collect_schema().names())
        summary_by_class = generate_summary_by_class(combined, combined_columns)
        summary_by_approach = generate_summary_by_approach(combined, combined_columns)
        summary_by_class_method = generate_summary_by_class_method(combined, combined_columns)

        # Supporting factor impact. The regime gate is pack Feature-sourced; the
        # pack is threaded into aggregate() (S11d), so this reads the run's
        # resolved pack directly rather than re-deriving one from config.
        supporting_factor_impact = None
        if resolved_pack.feature("supporting_factors"):
            supporting_factor_impact = generate_supporting_factor_impact(combined, combined_columns)

        # Materialise the post-floor views ONCE (same single-collect pattern
        # as the pre-floor batch).  ``None`` fields stay None — only frames
        # that were actually built are collected.
        post_floor_views: dict[str, pl.LazyFrame] = {
            "results": combined,
            "summary_by_class": summary_by_class,
            "summary_by_approach": summary_by_approach,
            "summary_by_class_method": summary_by_class_method,
        }
        if floor_impact is not None:
            post_floor_views["floor_impact"] = floor_impact
        if supporting_factor_impact is not None:
            post_floor_views["supporting_factor_impact"] = supporting_factor_impact
        if reporting_context is not None:
            post_floor_views["reporting_context"] = reporting_context
        post_floor_dfs = collect_views(post_floor_views)
        results = post_floor_dfs["results"].lazy()
        if reporting_context is not None:
            # Portfolio scalars are collected above, independently of ledger projection.
            # Broadcast only their values so permission rows cannot multiply exposures.
            results = results.with_columns(
                pl.lit(col.item(), dtype=col.dtype).alias(col.name)
                for col in post_floor_dfs["reporting_context"].get_columns()
            )

        return AggregatedResultBundle(
            # Producer seal (Phase 3): the aggregator's combined results
            # frame is the reporting input contract — pure plan ops over
            # the eager-backed wrap.
            results=seal(results, AGGREGATOR_EXIT_EDGE),
            sa_results=sa_results,
            irb_results=irb_results,
            slotting_results=slotting_results,
            equity_results=equity_results,
            # Producer seals for the consumer-read summary / floor / factor
            # frames (SEALED_FRAME_FIELDS-registered), same eager-backed wrap as
            # ``results``: the UI cards / results cache / analyses receive a
            # brand-validated frame, never a reshaped or partially-built one.
            floor_impact=(
                seal(post_floor_dfs["floor_impact"].lazy(), FLOOR_IMPACT_EDGE)
                if floor_impact is not None
                else None
            ),
            output_floor_summary=output_floor_summary,
            supporting_factor_impact=(
                seal(
                    post_floor_dfs["supporting_factor_impact"].lazy(), SUPPORTING_FACTOR_IMPACT_EDGE
                )
                if supporting_factor_impact is not None
                else None
            ),
            summary_by_class=seal(post_floor_dfs["summary_by_class"].lazy(), SUMMARY_BY_CLASS_EDGE),
            summary_by_approach=seal(
                post_floor_dfs["summary_by_approach"].lazy(), SUMMARY_BY_APPROACH_EDGE
            ),
            summary_by_class_method=seal(
                post_floor_dfs["summary_by_class_method"].lazy(), SUMMARY_BY_CLASS_METHOD_EDGE
            ),
            el_summary=el_summary,
            securitisation_summary=securitisation_summary,
            securitisation_audit=sec_audit_view,
            rwa_ccr_default_fund=rwa_ccr_default_fund,
            ead_ccr_total=ead_ccr_total,
            rwa_ccr_default=rwa_ccr_default,
            rwa_ccr_qccp_trade=rwa_ccr_qccp_trade,
            failed_trades_rwa=failed_trades_rwa,
            facility_share_resolution=facility_share_resolution,
            errors=(
                _detect_non_finite_errors(post_floor_dfs["results"])
                + retail_re_lgd_floor_warnings
                + (facility_share_summary.errors if facility_share_summary else [])
            ),
        )


# =============================================================================
# Private helpers
# =============================================================================


def _capital_tier_inputs(
    el_summary: ELPortfolioSummary | None, output_floor: OutputFloorConfig
) -> tuple[float, float]:
    """The two OF-ADJ capital-tier inputs, as floats.

    ``ELPortfolioSummary`` stores Decimal; the floor arithmetic is float. One
    definition, because the facility-share trial evaluation recomputes the
    expected-loss summary per assignment and must convert it the same way — the
    winning member's own expected loss is what moves the CET1 deduction, hence
    OF-ADJ, hence the floor threshold.

    References:
        PRA PS1/26 Art. 62(d) (IRB T2 credit), Art. 36(1)(d) / Art. 40 (CET1).
    """
    irb_t2 = float(el_summary.t2_credit) if el_summary else 0.0
    irb_cet1 = (
        float(el_summary.cet1_deduction) if el_summary else 0.0
    ) + output_floor.art_40_deductions
    return irb_t2, irb_cet1


def _facility_share_trea(
    surviving: Sequence[str],
    *,
    candidate_references: frozenset[str],
    combined: pl.LazyFrame,
    irb_results: pl.LazyFrame,
    slotting_results: pl.LazyFrame,
    column_names: set[str],
    config: CalculationConfig,
    resolved_pack: ResolvedRulepack,
    floor_pct: float,
    cva_rwa: float,
) -> float:
    """``TREA`` for ONE facility-share assignment, end to end.

    The closure the resolver calls twice under the floor-aware metric. It runs
    the aggregator's OWN arithmetic on the restricted book — the expected-loss
    summary off the branch frames, OF-ADJ through :func:`compute_of_adj`, the
    ``max`` through :func:`apply_floor_with_impact` — rather than a second copy
    of it, which is the whole reason the resolver takes a callable instead of a
    pair of scalars.

    That is what makes P2 exact for the two assignments it evaluates: OF-ADJ's
    expected-loss channel moves with the winning member, so the floored branch
    is not additive across groups and the assignments cannot be compared on
    per-member marginals.

    Only CANDIDATE rows are ever excluded, so the filter is built from the small
    complement of ``surviving`` within the candidate universe rather than from
    ``surviving`` itself, which is the whole surviving book.
    """
    excluded = list(candidate_references.difference(surviving))
    kept = ~pl.col("exposure_reference").is_in(excluded)
    trial_combined = apply_residual_multiplier(combined.filter(kept))
    trial_el_summary = compute_el_portfolio_summary(
        apply_residual_multiplier(irb_results.filter(kept)),
        apply_residual_multiplier(slotting_results.filter(kept)),
    )
    irb_t2, irb_cet1 = _capital_tier_inputs(trial_el_summary, config.output_floor)
    sa_t2 = config.output_floor.sa_t2_credit
    of_adj_val, gcra_capped = compute_of_adj(
        irb_t2,
        irb_cet1,
        config.output_floor.gcra_amount,
        sa_t2,
        gcra_cap_base(trial_combined, column_names),
        pack=resolved_pack,
    )
    _floored, _impact, summary = apply_floor_with_impact(
        trial_combined,
        trial_combined,
        floor_pct,
        of_adj=of_adj_val,
        irb_t2_credit=irb_t2,
        irb_cet1_deduction=irb_cet1,
        gcra_amount=gcra_capped,
        sa_t2_credit=sa_t2,
        cva_rwa=cva_rwa,
    )
    return summary.total_rwa_post_floor


@cites("CRR Art. 112")
@cites("CRR Art. 123")
@cites("CRR Art. 126")
@cites("PS1/26, paragraph 112")
def _add_exposure_class_applied(
    lf: pl.LazyFrame, *, report_subordinated_debt: bool = False
) -> pl.LazyFrame:
    """Add ``exposure_class_applied`` — the approach-agnostic applied class — and
    ``reporting_class_pre_default``, the class it would be were it not in default.

    The routing ``exposure_class`` records origination + guarantee substitution
    but omits three SA-only applied-treatment movements, so the reconciliation and
    COREP class dimensions previously mis-bucketed those rows (the RWA is correct
    in every case — only the class label was wrong):

    - **SME managed as retail** (CRR Art. 123 / PS1/26 Art. 123A) — a
      corporate-SME row that took the 75% retail risk weight logically belongs
      to the retail class: Art. 122 corporate has no 75% band, so a 75%-weighted
      SME entails retail. The predicate mirrors the SA risk-weight branch exactly
      (``engine/sa/risk_weights.py``) so the reported class tracks the applied RW.
    - **Defaulted** (CRR Art. 112(1)(j) / Art. 127) — a defaulted SA exposure
      belongs to the "Exposures in default" class, which wins over origination
      (PS1/26 Table A2 priority 5). High-risk (Art. 128, Basel 3.1) still outranks
      default (priority 4), so a defaulted high-risk row keeps its class.
    - **Secured by a mortgage on commercial immovable property** (CRR
      Art. 112(1)(i) / Art. 126; PS1/26 Art. 112(1)(i) / Art. 124H-124I) — an
      exposure whose SA risk weight is set by the commercial real-estate branch
      belongs to Art. 112(1)(i), not to the counterparty's class. It reuses the
      dispatcher's own :func:`is_commercial_re_class` predicate, whose
      ``property_type == "commercial"`` limb is precisely what lets a
      ``corporate``-routed exposure take the Art. 126 50% (or Art. 124I
      income-producing) risk weight; sharing one expression is what stops the
      reported class and the applied risk weight from drifting apart again.

    Both frameworks rank the real-estate class the same way and both make the
    protection — not the counterparty — the classifying fact. PS1/26 Art. 112(2)
    Table A2 is explicit ("Where an exposure meets the criteria for more than one
    exposure class it shall be assigned to the exposure class that has the highest
    position in Table A2"): real estate is row (7), retail row (14), corporates
    row (15). COREP Annex II ¶62 gives the CRR twin ranking — "Exposures secured
    by mortgages on immovable property" is rank 6, corporates and retail rank 9 —
    and ¶58 notes class (i) is the one class where "a protection effect is
    intrinsically part of the definition of an exposure class". So the limb sits
    BELOW default/high-risk (which outrank real estate in both rankings) and ABOVE
    the retail limb. Rows already in a real-estate class are left alone: they are
    in Art. 112(1)(i) already, and re-labelling them would only shuffle the
    C 09.01 "of which" sub-rows without changing the class total.

    ¶60 is what makes this a reporting-side overlay rather than a classifier
    change: the prioritisation governs "the assignment of the Original exposure
    pre-conversion factor by exposure classes, without prejudice to the specific
    treatment (risk weight) that each specific exposure shall receive within the
    assigned exposure class". The routing ``exposure_class`` keeps driving
    approach selection, CRM and the risk-weight tables; only the reported class
    moves, so no RWA changes.

    Only SA rows (``approach_applied == "standardised"``) are re-mapped: IRB
    already reclassifies corporate→retail on ``exposure_class`` and reports
    default via a PD override (not a class), slotting keeps SPECIALISED_LENDING,
    and equity keeps EQUITY — so every non-SA approach keeps ``exposure_class``.

    This is a PRE-substitution (obligor-side) class and is applied to guaranteed
    exposures too. A guaranteed exposure is physically split into ``__G_`` /
    ``__REM`` legs (``engine/crm/guarantees.py``) that BOTH carry the obligor's
    origination ``exposure_class`` — the guarantor's class lives only in
    ``post_crm_exposure_class_guaranteed``, which drives the COREP C 07.00
    substitution inflow/outflow. So the guaranteed leg of a defaulted (or
    SME-managed-as-retail) obligor correctly takes the same applied class as its
    remainder: in C 07.00 the whole exposure originates in the obligor's sheet
    ("Exposures in default" / Retail) and the guaranteed portion leaves as an
    outflow. Gating the overlay on ``~is_guaranteed`` would wrongly drop the
    guaranteed portion out of that class and understate it.

    Under Basel 3.1, Art. 112(2) Table A2 assigns subordinated debt instruments
    in this population to class (p) before the default or obligor class.

    THE CLASS BEFORE DEFAULT. ``reporting_class_pre_default`` is the same overlay
    with the default limb left out, and ``exposure_class_applied`` is derived from
    it, so the two cannot drift: they differ only on a defaulted SA row that is not
    high-risk, where the applied class is "Exposures in default" and the new column
    keeps what that row would otherwise have been — including the real-estate and
    SME-as-retail movements the default limb would have overwritten. PS1/26 Annex
    II memorandum rows 0300 / 0320 report exposures in default by exactly that
    class: "Exposures shall be reported in these rows where the obligors would have
    been reported in the exposure classes [...] if those exposures were not
    assigned to the exposure classes 'in default'" (¶54); the Bank's taxonomy names
    the dimension "Exposure class before reassignment".
    """
    is_sa = pl.col("approach_applied") == ApproachType.SA.value
    upper_class = pl.col("exposure_class").str.to_uppercase()
    is_high_risk = pl.col("exposure_class") == ExposureClass.HIGH_RISK.value
    sme_managed_as_retail = (
        upper_class.str.contains("SME", literal=True)
        & (pl.col("cp_is_managed_as_retail") == True)  # noqa: E712
        & (pl.col("qualifies_as_retail") == True)  # noqa: E712
    )
    # Classes that outrank real estate in BOTH rankings and so keep their own
    # class even when property-secured. PS1/26 Table A2 rows (1)-(6) are
    # securitisation, CIU, subordinated-debt/equity, items of particularly high
    # risk, default and covered bonds (COREP Annex II para 62 ranks 1-5);
    # securitisation has no ``ExposureClass`` member, so the list below is the
    # other five. Defaulted is already handled by the limb above.
    outranks_real_estate = pl.col("exposure_class").is_in(
        [
            ExposureClass.HIGH_RISK.value,
            ExposureClass.CIU.value,
            ExposureClass.EQUITY.value,
            ExposureClass.COVERED_BOND.value,
            ExposureClass.DEFAULTED.value,
        ]
    )
    already_real_estate = pl.col("exposure_class").is_in(
        [
            ExposureClass.RETAIL_MORTGAGE.value,
            ExposureClass.RESIDENTIAL_MORTGAGE.value,
            ExposureClass.COMMERCIAL_MORTGAGE.value,
        ]
    )
    commercial_real_estate = (
        is_commercial_re_class(upper_class) & ~outranks_real_estate & ~already_real_estate
    )
    # Table A2 places class (p) above both default and the obligor class.
    subordinated = (
        is_b31_subordinated_debt(upper_class) if report_subordinated_debt else pl.lit(False)
    )
    pre_default = (
        pl.when(~is_sa)
        .then(pl.col("exposure_class"))
        .when(subordinated)
        .then(pl.lit(ExposureClass.EQUITY.value))
        # Art. 112(1)(i) outranks corporates and retail in both frameworks, so
        # this limb must precede the retail one below.
        .when(commercial_real_estate)
        .then(pl.lit(ExposureClass.COMMERCIAL_MORTGAGE.value))
        .when(sme_managed_as_retail)
        .then(pl.lit(ExposureClass.RETAIL_OTHER.value))
        .otherwise(pl.col("exposure_class"))
    )
    return lf.with_columns(pre_default.alias(REPORTING_CLASS_PRE_DEFAULT_COL)).with_columns(
        pl.when(~is_sa)
        .then(pl.col(REPORTING_CLASS_PRE_DEFAULT_COL))
        # A null is_defaulted falls through the when() (treated as not defaulted),
        # so no fill_null is needed — keep the applied class off origination.
        .when(pl.col("is_defaulted") & ~is_high_risk & ~subordinated)
        .then(pl.lit(ExposureClass.DEFAULTED.value))
        .otherwise(pl.col(REPORTING_CLASS_PRE_DEFAULT_COL))
        .alias("exposure_class_applied")
    )


# The CRM decline flag (``engine/sa/rw_adjustments.py`` / ``engine/irb/guarantee.py``).
# CONDITIONAL on the edge (``inject=False``), unlike ``is_guaranteed``, so every
# read of it is presence-tolerant.
_BENEFICIAL_COL = "is_guarantee_beneficial"
_GUARANTOR_CLASS_COL = "post_crm_exposure_class_guaranteed"

# The guarantor's country of incorporation, joined by ``guarantor_reference``
# (``engine/crm/guarantees.py::_join_guarantor_counterparty``). Present only once
# the CRM guarantee sub-step has run, so it is read through the same
# absence-tolerant selector as ``_BENEFICIAL_COL``.
_GUARANTOR_COUNTRY_COL = "guarantor_country_code"


def _optional_string(column: str) -> pl.Expr:
    """``column`` where the frame has it, a typed null String where it does not.

    The value-column counterpart of :func:`_beneficial_gate`'s selector: a
    ``require_all=False`` name selector expands to nothing on a frame without the
    column, and the trailing literal keeps ``coalesce`` well-formed in that case.
    Expressing absence this way instead of a ``collect_schema()``-guarded branch
    keeps the country twins and the Art. 147 class read fully lazy and their input
    contract narrow.
    """
    return pl.coalesce(cs.by_name(column, require_all=False), pl.lit(None, dtype=pl.String))


def _optional_amount(column: str) -> pl.Expr:
    """``column`` where the frame has it, a typed null Float64 where it does not.

    The amount-column twin of :func:`_optional_string`, and for the same
    reason: ``_add_reporting_projection`` is exercised directly on MINIMAL
    frames (``tests/contracts/test_r1_gross_carrier_edge.py``), so reading a
    declared-but-absent carrier as a bare ``pl.col`` would widen the
    projection's input contract to every column it names. A present-but-null
    value stays null — the selector only covers absence.
    """
    return pl.coalesce(cs.by_name(column, require_all=False), pl.lit(None, dtype=pl.Float64))


def _beneficial_gate() -> pl.Expr:
    """True where a guarantee actually substituted; null/False where it did NOT.

    A guarantee the engine DECLINES — ``guarantor_rw >= borrower RW``, so applying
    it would raise capital, which CRR Art. 193(1) forbids — leaves the RWA on the
    borrower basis: ``apply_guarantee_substitution`` takes its ``.otherwise()`` and
    ``rwa == rwa_irb_original``. The leg nonetheless keeps a positive
    ``guaranteed_portion`` and a resolved ``post_crm_exposure_class_guaranteed``,
    so the post-CRM class/approach twins used to migrate it anyway and publish the
    BORROWER's risk weight on the GUARANTOR's sheet. Reproduced end to end: a
    10,000,000 project-finance "strong" slotting loan (RW 0.70) fully guaranteed
    by an unrated non-GB sovereign (SA RW 1.00, so the guarantee is DECLINED)
    kept ``risk_weight`` 0.70 and 7,000,000 of RWA, yet reported
    ``reporting_class=central_govt_central_bank`` /
    ``reporting_approach=standardised`` — materialising a C 07.00 sovereign sheet
    for a firm with no SA book at all (breaching the live ``v8643_n``,
    ``{C 07.00.a} = empty``) and banding 10,000,000 on its 70% row 0210, a weight
    no SA sovereign row can carry under either framework. Capital was identical
    with and without the gate, which is exactly why nothing else caught it: this
    is a pure disclosure defect.

    TWO FURTHER REPRODUCTIONS ON THE SA PATH, at the opposite end of the weight
    scale, kept SEPARATELY ATTRIBUTED because they land differently and a merged
    retelling of them was wrong in both directions:

    (a) CROSS-SHEET. A 1,000,000 guarantee from ``SAC-CP-CORP`` (a ``financial``
        counterparty carrying an external rating, guarantor RW 1.00) over
        ``SAC-LN-RGLA-UK`` (UK RGLA, SA RW 0.00) in the
        ``reporting_sa_classes`` portfolio is DECLINED, yet migrates: the
        ``rgla`` sheet books a -1,000,000 outflow (cols 0050/0090, col 0010
        6,500,000) while the ``corporate`` sheet books a +1,000,000 inflow at
        col 0100, its col 0110 rising 9,000,000 -> 10,000,000 — 1,000,000
        published on the corporate sheet still carrying the BORROWER's 0%
        weight. Total portfolio RWEA 14,600,000 with and without the declined
        guarantee. ``sum(0040) == sum(0110) == 34,000,000`` held throughout,
        which is why conservation checks never flagged it.

    (b) SAME-CLASS. A purpose-built two-counterparty bundle — a 1,000,000 UK
        RGLA loan fully covered by an unrated corporate guarantor (RW 1.00,
        DECLINED) — resolves no guarantor class, so the covered part is deducted
        from the obligor's class and added straight back: the ``rgla`` sheet
        alone books -1,000,000 at cols 0050/0090 against +1,000,000 at col 0100,
        banded on the 0% row 0140. Portfolio RWEA 0 either way. Note row 0070
        (on-balance-sheet) takes the outflow but receives NO inflow, so its cols
        0110/0150 read 0 while row 0010 reads 1,000,000 — the inflow reaches only
        the Total and risk-weight-band rows, so the on/off-balance-sheet
        decomposition stops footing against its own total.

    The three cases bracket the defect: one carries a 70% slotting weight onto a
    sovereign sheet, one a 0% weight onto a corporate sheet, one churns a 0%
    weight within a single sheet — and one gate has to stop all three.

    WHAT THIS GATE IS DOWNSTREAM OF, AND WHY THAT MATTERS HERE. This gate moves
    no RWA, so the capital-neutrality recorded above is unconditional and holds
    whatever the calculators do. What it DOES depend on is that the calculators
    DECLINE rather than apply-and-cap. Art. 193(1) mandates the OUTCOME — no
    exposure with CRM may produce a higher RWEA or EL than the identical
    unprotected exposure — not the mechanism, and applying Art. 235(1) then
    capping the RWEA at the unmitigated amount complies just as well. Under that
    reading Art. 235 HAS fired and the covered part HAS been assigned to the
    guarantor's class, so the outflow and inflow WOULD be booked and this gate
    would be wrong. It is correct BECAUSE we decline. That election, its
    CRR-conditional capital-neutrality, why the basis is Art. 193 and not
    Art. 213, the strict-``<`` election and the unverified PS1/26 position are
    all recorded on
    ``engine/sa/rw_adjustments.py::apply_guarantee_substitution``.

    THE THREE-WAY PRESENCE/NULL/VALUE READING IS THE SELECTOR'S, NOT A SCHEMA
    BRANCH. ``all_horizontal`` over a ``require_all=False`` name selector yields
    the column where the frame has it, and the vacuous ``True`` where it does not
    — so an ABSENT flag (the CRM guarantee sub-step never ran, hence nothing to
    decline, and ``is_guaranteed`` is null on every row anyway) leaves the twins
    exactly as they were, while a NULL flag makes the predicate null, which
    ``pl.when`` routes to ``otherwise``. That is the required null-safe reading:
    an unknown benefit is NOT a substitution, and it must never be filled the
    other way. Expressing it as an expression rather than a
    ``collect_schema()``-guarded branch also keeps the twins fully lazy.
    """
    return pl.all_horizontal(cs.by_name(_BENEFICIAL_COL, require_all=False))


@cites("CRR Art. 235")
def _add_post_crm_reporting_class(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Add ``exposure_class_post_crm`` — the post-guarantee (post-substitution) class.

    The reconciliation ties out on a post-guarantee basis, so the guaranteed slice
    must be reported under the GUARANTOR's class (CRR Art. 235 substitution) while
    everything else keeps its obligor applied class. A guaranteed exposure is
    physically split into a ``__G_`` guaranteed leg and a ``__REM`` retained leg
    (``engine/crm/guarantees.py``); only the guaranteed leg carries
    ``is_guaranteed=True`` and the guarantor's class in
    ``post_crm_exposure_class_guaranteed``, so:

    - guaranteed leg -> ``post_crm_exposure_class_guaranteed`` (guarantor class)
    - retained leg / unguaranteed exposure -> ``exposure_class_applied``

    ``exposure_class_applied`` stays the PRE-substitution class that COREP C 07.00
    keys its sheet + substitution flows on; this is its post-substitution twin,
    consumed by the reconciliation's by-class allocation so our totals per class
    tie to a post-guarantee legacy extract. A guaranteed leg whose guarantor class
    is unresolved (null / empty) falls back to the applied class.

    THE GATE IS ``is_guaranteed AND BENEFICIAL``, not ``is_guaranteed`` alone.
    ``is_guaranteed`` means protection EXISTS (``guaranteed_portion > 0``); what
    MOVES an exposure into the guarantor's class is Art. 235 risk-weight
    substitution actually being applied. Where the calculators decline it
    (Art. 193(1) bars a guarantee from RAISING the RWEA, and Art. 193(3) makes
    amending the calculation an election rather than a duty) there is no covered
    part to move, so the leg keeps the obligor's applied class. See
    :func:`_beneficial_gate` for the reproduction, the null/absence convention
    and the decline-vs-apply-and-cap election this gate depends on.
    """
    guarantor_class = pl.col(_GUARANTOR_CLASS_COL)
    return lf.with_columns(
        pl.when(_class_substituted(guarantor_class))
        .then(guarantor_class)
        .otherwise(pl.col("exposure_class_applied"))
        .alias("exposure_class_post_crm")
    )


def _class_substituted(guarantor_class: pl.Expr) -> pl.Expr:
    """True where a leg's post-substitution class is its GUARANTOR's, not its own.

    The one predicate behind :func:`_add_post_crm_reporting_class`, shared with
    the post twin of :func:`_art147_reporting_class` so the two cannot disagree
    about which legs moved: a beneficially guaranteed leg whose guarantor class is
    resolved. Null where the benefit is unknown, which ``pl.when`` routes to
    ``otherwise`` — an unknown benefit is not a substitution.
    """
    return (
        (pl.col("is_guaranteed") == True)  # noqa: E712
        & _beneficial_gate()
        & guarantor_class.is_not_null()
        & (guarantor_class != "")
    )


@cites("CRR Art. 235")
def _add_post_crm_reporting_approach(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Add ``approach_post_crm`` — the post-guarantee (post-substitution) approach.

    The approach twin of :func:`_add_post_crm_reporting_class`. Where the guaranteed
    slice is reported under the GUARANTOR's class, it must also be reported under the
    approach the guarantor exposure is treated with, so the class and the approach
    partition the same post-guarantee money consistently:

    - guaranteed leg, SA guarantor -> ``standardised`` (Art. 235 risk-weight
      substitution treats the protected portion as a direct SA exposure to the
      guarantor)
    - guaranteed leg, IRB guarantor -> the obligor's ``approach_applied`` (Art. 161 /
      CRE22.70-85 parameter substitution keeps the exposure under IRB)
    - retained leg / unguaranteed exposure -> ``approach_applied``

    ``approach_applied`` stays the approach the row's RWA was computed under (the
    branch it ran through); this is its post-substitution twin, consumed by the
    reconciliation's post-guarantee by-class x method allocation and by the post-CRM
    detailed reporting view.

    References:
        CRR Art. 235: SA risk-weight substitution on the protected portion.
        CRR Art. 161 / CRE22.70-85: IRB parameter substitution.
    """
    return lf.with_columns(_post_crm_approach_expr().alias("approach_post_crm"))


def _post_crm_approach_expr() -> pl.Expr:
    """The post-guarantee (post-substitution) approach for one exposure row.

    Single source of the rule (relocated from the retired ``_crm_reporting``
    module in Phase 7 S4):

    - a guaranteed leg with an SA guarantor is a direct SA exposure to the guarantor
      (CRR Art. 235 risk-weight substitution) -> ``standardised``
    - a guaranteed leg with an IRB guarantor stays under the obligor's IRB approach
      (CRR Art. 161 / CRE22.70-85 parameter substitution) -> ``approach_applied``
    - everything else keeps ``approach_applied``

    Requires ``is_guaranteed``, ``guarantor_approach`` and ``approach_applied`` —
    all sealed on every calculator branch exit. A null ``is_guaranteed`` makes the
    predicate null, which ``when`` routes to ``otherwise`` (the obligor's approach),
    so no fill is needed — mirroring ``_add_post_crm_reporting_class``.

    It carries the SAME beneficial gate as its class twin, and must: the two have
    to partition the same money the same way, so an approach that migrates while
    the class does not (or the reverse) would key a leg onto a sheet/template pair
    that never existed. A declined guarantee applies neither Art. 235 nor
    Art. 161, so the leg keeps the approach its RWA was computed under. See
    :func:`_beneficial_gate`.
    """
    return (
        pl.when(
            (pl.col("is_guaranteed") == True)  # noqa: E712
            & _beneficial_gate()
            & (pl.col("guarantor_approach") == "sa")
        )
        .then(pl.lit(ApproachType.SA.value))
        .otherwise(pl.col("approach_applied"))
    )


@cites("CRR Art. 235")
@cites("CRR Art. 112")
def _add_reporting_projection(lf: pl.LazyFrame) -> pl.LazyFrame:
    """Add the canonical per-leg reporting projection (Phase 7 S2).

    The results frame IS the two-leg substitution ledger — CRM physically splits
    each guaranteed exposure into ``__G_<guarantor>`` guaranteed legs and one
    ``__REM`` retained leg (``engine/crm/guarantees.py``). This projection names
    that ledger once, on the sealed exit, so no downstream consumer re-derives
    class/approach/method or sniffs reference suffixes (COREP, Pillar 3,
    reconciliation, and the UI all read these columns instead of re-picking among
    the raw twins):

    - ``reporting_class`` — post-substitution class the RWA is bucketed under
      (Art. 235: guarantor class on guaranteed legs) = ``exposure_class_post_crm``,
      save for the Art. 147 relabel below.
    - ``reporting_class_origin`` — obligor applied class, uniform across a
      guaranteed exposure's legs (Art. 112/123) = ``exposure_class_applied``,
      save for the Art. 147 relabel below.
    - THE ART. 147 RELABEL (P1.366). The IRB templates are laid out on the
      Art. 147(2) classes, not the Art. 112(1) ones (COREP Annex II §3.3.2; C 09.02
      row 0020 "Institutions — Point (b) of Article 147(2) CRR"), and CRR
      Art. 147(4)(c) puts "exposures to multilateral development banks which are
      not assigned a 0 % risk weight under Article 117" in the INSTITUTIONS class.
      The engine keeps such a leg's ``exposure_class`` at the SA label ``mdb`` on
      its IRB leg (``engine/classify/approach.py::_align_irb_exposure_class``
      leaves it unaligned because no IRB parameter differs), so each twin is
      relabelled ``institution`` here where its class is ``mdb``, its OWN approach
      twin is F-IRB / A-IRB, the classifier's IRB class is ``institution`` (the
      non-named limb) and, on the post twin, the leg was not substituted to a
      guarantor. See :func:`_art147_reporting_class` for why each condition is
      needed and which legs it must leave alone.
    - ``reporting_approach`` / ``reporting_approach_origin`` — the post- and
      pre-substitution approach twins (``approach_post_crm`` / ``approach_applied``).
    - ``reporting_country`` / ``reporting_country_origin`` — the post- and
      pre-substitution COUNTRY twins, the geographical mirror of the class pair.
      PS1/26 Annex II §3.4 ¶86 says outright that "CRM techniques with
      substitution effects can change the allocation of an exposure to a
      country", and ¶87 splits the geographical breakdown by column: "original
      exposure pre-conversion factors" reports at the country of residence of
      the IMMEDIATE obligor, "exposure value" and "risk-weighted exposure
      amounts" at the country of residence of the ULTIMATE obligor. So the
      origin twin is the obligor's own ``cp_country_code`` on every leg, and the
      post twin is the guarantor's country on a BENEFICIALLY guaranteed leg —
      gated identically to ``reporting_class`` (see
      :func:`_add_post_crm_reporting_class`), because a guarantee the engine
      DECLINES moves neither the class nor the country. Degrades to the
      obligor's country wherever the guarantor's is unknown, so a run with no
      CRM guarantee sub-step reports one country on both twins.
    - ``reporting_method`` — the STD/FIRB/AIRB/SLOTTING/EQUITY methodology label
      of the post-substitution approach (``method_label_expr`` materialised).
    - ``reporting_leg_role`` — ``guaranteed`` (the ``__G_`` leg,
      ``is_guaranteed=True``), ``retained`` (the ``__REM`` remainder), or
      ``whole``. COREP C 07.00 substitution
      outflow/inflow reconstruct as two sums over the ``guaranteed`` legs
      grouped by origin vs post-substitution class.
    - ``reporting_on_balance_sheet`` — declared at source from
      ``exposure_type`` (loan/equity -> on; facility/contingent -> off; anything
      else null = excluded from both on- and off-BS template cells). Mirrors the
      production rule in ``reporting/kernel/filters.py`` (``bs_type`` never
      reaches the aggregator, so the exposure-type rule IS today's behaviour).
      ``equity`` joins the on-side rather than staying null, unlike
      ``facility_undrawn``: that row is genuinely two-sided (CR4/CR5 patch it to
      off-balance-sheet locally, CR6/CR10 make their own call), whereas an equity
      holding is unambiguously an on-balance-sheet asset under CRR Art. 133(3) and
      no template would place it anywhere else.
    - ``reporting_subclass`` / ``reporting_ead`` / ``reporting_rw`` — aliases of
      ``exposure_subclass`` / ``ead_final`` / ``risk_weight``.
    - ``reporting_gross_drawn`` / ``_interest`` / ``_nominal`` / ``_undrawn`` —
      the raw gross carriers (``drawn_amount`` / ``interest`` /
      ``nominal_amount`` / ``undrawn_amount``) clipped at 0. A negative
      drawn/interest is the on-balance netting convention (a deposit under a
      ``netting_agreement_reference``); the raw carriers seal negative, so
      gross-exposure template cells sum these floored twins instead (CRR
      Art. 111 SA / Art. 166 IRB). Nulls stay null. Computed after the CRM
      guarantee split so the floored amounts are leg-consistent.
    - ``reporting_gross_on_bs`` / ``reporting_gross_off_bs`` — the per-side
      floored gross carriers a template's on/off-balance-sheet gross cells sum
      DIRECTLY, independent of ``reporting_on_balance_sheet`` (which stays a
      strict loan/facility/contingent ladder — the unified pipeline emits
      ``facility_undrawn`` for undrawn commitment headroom, a value that ladder
      leaves null, silently dropping the leg from both gross sides while its EAD
      stays in the EAD/RWEA cells). The side rule keys on ``exposure_type``:
      an on-balance credit type (loan/contingent/facility_undrawn/equity) with an
      unknown drawn AND interest stays null (unknown stays unknown), else its
      on-side is the floored drawn + interest (a null component counts as 0);
      the off-side is a contingent's floored nominal, a facility_undrawn's
      floored undrawn (counted exactly ONCE — the two carriers alias the same
      headroom), a loan's or equity holding's true 0.0, else null. ``equity``
      earns its rung because ``_equity_prep.py`` seals ``drawn_amount =
      ead_final`` on the holding (CRR Art. 133(3): the accounting value, wholly
      drawn, no conversion factor); without it the Art. 112(1)(p) leg falls out of
      BOTH gross sides while its exposure value and RWEA stay in the EAD/RWEA
      cells — the ``facility_undrawn`` defect above in a new class. The legacy
      ``"facility"`` alias
      (never emitted by the pipeline but recognised by the on/off-BS
      discriminators and R11-era fixtures) joins the on-side credit types and
      takes the aliased-pair ``max_horizontal(nominal, undrawn)`` off-side, so a
      type the discriminators put on a side always has that side's carrier
      populated. CCR / settlement legs are outside the on/off-BS credit-risk
      gross scope, so both sides are null there (their EAD/RWEA still report).
      CRR Art. 111 SA / Art. 166 IRB.
    - ``reporting_crm_lgd_financial`` / ``_real_estate`` / ``_other_physical`` /
      ``_receivables`` (W5) — the four "CRM techniques taken into account in LGD
      estimates" amounts (COREP C 08.01/02 cols 0180/0190/0200/0210), with the
      METHOD-DEPENDENT basis resolved here, once, so no template re-derives it:
      an AIRB leg reports the ESTIMATED MARKET VALUE, every other leg the
      ADJUSTED value C_i (PS1/26 Annex II p.108 "where exposures are subject to
      the Foundation Collateral Method … the adjusted value of collateral Ci …
      where exposures are subject to the AIRB approach … the estimated market
      value"; CRR Annex II p.101 keys the same split on "where own estimates of
      LGD are (not) used" — CRR Art. 181(1)(e)-(f)). The discriminator is
      ``approach_applied``, NOT the post-substitution twin, because the C 08
      sheets themselves key on ``reporting_approach_origin``: resolving the
      basis on the post twin would report a market-value figure on a sheet
      selected by the origin approach. The financial carrier folds cash on
      deposit in (defect D4): ``collateral_category_expr`` routes cash/deposit
      to its own category ahead of financial, but Art. 197(1)(a) makes it
      eligible financial collateral and col 0180 is where it belongs — the
      Art. 231 waterfall already groups the two together. The fold mirrors
      ``reporting_gross_on_bs``'s two-component convention: a null component
      counts as 0, but BOTH null stays null.
    - ``reporting_ofcp_lgd_cash_deposit`` / ``_life_insurance`` /
      ``reporting_ofcp_substitution`` (RD-8) — plain aliases of the three
      Art. 200(1) "other funded credit protection" amounts the CRM stage has
      ALREADY routed. Whether a leg's protection reports as an Art. 232
      guarantee (col 0060) or under the AIRB LGD Modelling Collateral Method
      (cols 0171/0172) turns on the run-level ``AIRBCollateralMethod``
      election, which never reaches a template — so ``engine/crm/``, holding
      the config and the pack, decides once and the projection adds no logic
      here. The three are mutually exclusive by construction, which is what
      makes the ``{c0170} = {c0171}+{c0172}+{c0173}`` identity and the
      0060/0171-0172 exclusivity structural rather than conventional.
    - ``reporting_specific_provision`` / ``reporting_general_provision`` /
      ``reporting_own_funds_reductions`` — the credit risk adjustments held against
      the leg by type (C 09.01/02 cols 0055/0050) and its additional value adjustments
      and other own funds reductions (C 09.01 col 0061), i.e. the three parts of the
      amount CRR / PS1/26 Art. 159 compares with expected loss. The two provision
      parts sum to ``provision_allocated``; a leg with no split counts as specific,
      as ``engine/crm/provisions.py`` and the EL summary read it.
    - ``guarantee_rwa_benefit`` (Phase 7 decision F8, recorded) — the additive
      per-leg Art. 235/236 substitution relief:
      ``ead_final x guarantee_benefit_rw`` = leg EAD x (borrower-basis RW -
      substituted RW). PRE-supporting-factor and PRE-floor by definition (the
      branch snapshots the delta before Art. 501/501a and the portfolio
      floor), isolating the substitution effect; the applied delta already
      folds the double-default override (Art. 153(3)) and the Art. 160(4)
      no-better-than-direct floor, so the benefit ties exactly to the relief
      the engine granted. 0.0 on retained/whole/non-beneficial legs; NULL
      where the substitution machinery never ran (unguaranteed runs, where
      the branch delta column is absent). Slotting legs substitute via
      RWSM (Art. 235(1), fixed 2026-07-12) and carry real benefits on the
      slotting borrower basis.

    Called after the residual multiplier and the output floor so the aliases
    mirror the sealed final values. Per-row post-floor RWA is deliberately NOT
    projected here — the floor is a portfolio-level max and its per-row
    allocation is a recorded-decision slice of its own (Phase 7 plan S5).
    """
    is_retained_leg = pl.col("exposure_reference").str.ends_with("__REM")
    leg_role = (
        pl.when(pl.col("is_guaranteed") == True)  # noqa: E712
        .then(pl.lit("guaranteed"))
        .when(is_retained_leg)
        .then(pl.lit("retained"))
        .otherwise(pl.lit("whole"))
    )
    on_balance_sheet = (
        pl.when(pl.col("exposure_type").is_in(["loan", "equity"]))
        .then(pl.lit(True))
        .when(pl.col("exposure_type").is_in(["facility", "contingent"]))
        .then(pl.lit(False))
        .otherwise(pl.lit(None, dtype=pl.Boolean))
    )
    if "guarantee_benefit_rw" in lf.collect_schema().names():
        # Every branch (SA/IRB/slotting) produces the delta on guaranteed
        # runs; non-beneficial legs are clamped to 0.0 at the branch.
        rwa_benefit = pl.col("ead_final") * pl.col("guarantee_benefit_rw")
    else:
        rwa_benefit = pl.lit(None, dtype=pl.Float64)
    # The ¶87 ULTIMATE-obligor country. Read through the same absence-tolerant
    # selector ``_beneficial_gate`` uses rather than a schema branch: an
    # unguaranteed run never joined a guarantor counterparty, so
    # ``guarantor_country_code`` is simply not there and the coalesce yields the
    # typed null the gate then routes to ``otherwise``. An empty string is
    # treated as unknown for the same reason the class twin does it — a joined
    # counterparty row with a blank country is not a country.
    guarantor_country = _optional_string(_GUARANTOR_COUNTRY_COL)
    # The obligor's own country is read through the same selector, not as a bare
    # column: it is a required aggregator-exit column, but the projection is also
    # exercised directly on minimal frames, and a hard read would make the
    # function's input contract wider than the two twins actually need.
    obligor_country = _optional_string("cp_country_code")
    country_post = (
        pl.when(
            (pl.col("is_guaranteed") == True)  # noqa: E712
            & _beneficial_gate()
            & guarantor_country.is_not_null()
            & (guarantor_country != "")
        )
        .then(guarantor_country)
        .otherwise(obligor_country)
    )
    # Per-side floored gross carriers (CRR Art. 111 SA / Art. 166 IRB). See the
    # docstring: on-side = floored drawn + interest for the on-balance credit
    # types (unknown drawn AND interest -> null); off-side = a contingent's
    # nominal, a facility_undrawn's undrawn (once), a loan's true 0.0. CCR /
    # settlement legs fall outside the credit-risk gross scope -> null both
    # sides. sum_horizontal treats a null component as 0 (never fill_null in
    # engine/), and the is_null guard keeps a wholly-unknown on-side null.
    # "facility" is a LEGACY OFF-BS ALIAS (Wave 3 amendment): the production
    # pipeline never emits it, but reporting_on_balance_sheet / filter_off_bs /
    # the c07_bs+c08_bs ladders all put it off-BS, and R11-era unit fixtures use
    # it (off-BS gross in undrawn_amount). A type the discriminators put on a
    # side MUST have that side's carrier populated, so "facility" joins the
    # credit-type list on-side and takes the aliased-pair off-side rule below.
    on_bs_carrier = (
        pl.when(
            pl.col("exposure_type").is_in(
                ["loan", "contingent", "facility_undrawn", "facility", "equity"]
            )
        )
        .then(
            pl.when(pl.col("drawn_amount").is_null() & pl.col("interest").is_null())
            .then(pl.lit(None, dtype=pl.Float64))
            .otherwise(
                pl.sum_horizontal(
                    pl.col("drawn_amount").clip(lower_bound=0.0),
                    pl.col("interest").clip(lower_bound=0.0),
                )
            )
        )
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )
    # The method-dependent CRM-in-LGD basis (COREP C 08.01/02 cols 0180-0210).
    # See the docstring: AIRB legs report the estimated market value, every
    # other leg the adjusted value C_i, keyed on the ORIGIN approach because
    # that is the approach the C 08 sheets themselves are selected by.
    crm_lgd_financial, crm_lgd_re, crm_lgd_other_physical, crm_lgd_receivables = _crm_lgd_carriers()
    off_bs_carrier = (
        pl.when(pl.col("exposure_type") == "contingent")
        .then(pl.col("nominal_amount").clip(lower_bound=0.0))
        .when(pl.col("exposure_type") == "facility_undrawn")
        .then(pl.col("undrawn_amount").clip(lower_bound=0.0))
        # A loan and an equity holding are both wholly on-balance-sheet, so their
        # off-side is a TRUE 0.0 rather than an unknown (equity: CRR Art. 133(3) —
        # no commitment, no conversion factor).
        .when(pl.col("exposure_type").is_in(["loan", "equity"]))
        .then(pl.lit(0.0))
        # Legacy "facility" alias: its off-BS carrier home is ambiguous
        # (nominal or undrawn), which pipeline facility_undrawn rows alias, so
        # max_horizontal counts the pair exactly once. All-null -> null.
        .when(pl.col("exposure_type") == "facility")
        .then(
            pl.max_horizontal(
                pl.col("nominal_amount").clip(lower_bound=0.0),
                pl.col("undrawn_amount").clip(lower_bound=0.0),
            )
        )
        .otherwise(pl.lit(None, dtype=pl.Float64))
    )
    provision = _optional_amount("provision_allocated")
    specific_provision = pl.coalesce(_optional_amount("provision_specific_allocated"), provision)
    value_adjustment = _optional_amount("ava_amount")
    other_reduction = _optional_amount("other_own_funds_reductions")
    own_funds_reductions = pl.when(
        value_adjustment.is_not_null() | other_reduction.is_not_null()
    ).then(pl.sum_horizontal(value_adjustment, other_reduction))
    return lf.with_columns(
        _art147_reporting_class(
            "exposure_class_post_crm", "approach_post_crm", post_basis=True
        ).alias("reporting_class"),
        _art147_reporting_class(
            "exposure_class_applied", "approach_applied", post_basis=False
        ).alias("reporting_class_origin"),
        pl.col("approach_post_crm").alias("reporting_approach"),
        pl.col("approach_applied").alias("reporting_approach_origin"),
        country_post.alias("reporting_country"),
        obligor_country.alias("reporting_country_origin"),
        method_label_expr("approach_post_crm").alias("reporting_method"),
        leg_role.alias("reporting_leg_role"),
        on_balance_sheet.alias("reporting_on_balance_sheet"),
        pl.col("exposure_subclass").alias("reporting_subclass"),
        pl.col("ead_final").alias("reporting_ead"),
        pl.col("risk_weight").alias("reporting_rw"),
        rwa_benefit.alias("guarantee_rwa_benefit"),
        # Floored gross-exposure carriers (CRR Art. 111 SA / Art. 166 IRB).
        # A negative drawn/interest is the on-balance netting convention (a
        # deposit under a netting_agreement_reference); the EAD path already
        # floors it, but the RAW carriers seal negative and would make a
        # gross-exposure template cell (COREP C 07/C 08, Pillar 3 CR4/5/6/10)
        # report a negative figure. Clip at 0 so gross cells never go negative;
        # nulls stay null (never fill Float nulls to 0.0 — anti-conservative).
        # Computed here, after the CRM guarantee split, so they are leg-consistent.
        pl.col("drawn_amount").clip(lower_bound=0.0).alias("reporting_gross_drawn"),
        pl.col("interest").clip(lower_bound=0.0).alias("reporting_gross_interest"),
        pl.col("nominal_amount").clip(lower_bound=0.0).alias("reporting_gross_nominal"),
        pl.col("undrawn_amount").clip(lower_bound=0.0).alias("reporting_gross_undrawn"),
        on_bs_carrier.alias("reporting_gross_on_bs"),
        off_bs_carrier.alias("reporting_gross_off_bs"),
        # CRM techniques taken into account in LGD estimates, on the
        # method-resolved basis (COREP C 08.01/02 cols 0180/0190/0200/0210).
        crm_lgd_financial.alias("reporting_crm_lgd_financial"),
        crm_lgd_re.alias("reporting_crm_lgd_real_estate"),
        crm_lgd_other_physical.alias("reporting_crm_lgd_other_physical"),
        crm_lgd_receivables.alias("reporting_crm_lgd_receivables"),
        # RD-8: plain aliases of the three already-routed Art. 200(1) amounts.
        _optional_amount("ofcp_lgd_cash_deposit").alias("reporting_ofcp_lgd_cash_deposit"),
        _optional_amount("ofcp_lgd_life_insurance").alias("reporting_ofcp_lgd_life_insurance"),
        _optional_amount("ofcp_substitution_amount").alias("reporting_ofcp_substitution"),
        specific_provision.alias("reporting_specific_provision"),
        (provision - specific_provision).alias("reporting_general_provision"),
        own_funds_reductions.alias("reporting_own_funds_reductions"),
    )


@cites("CRR Art. 147(4)")
def _art147_reporting_class(class_col: str, approach_col: str, *, post_basis: bool) -> pl.Expr:
    """``class_col``, relabelled to the Art. 147(4)(c) INSTITUTIONS class on an IRB
    leg of a non-named multilateral development bank — see
    :func:`_add_reporting_projection`.

    Called once per twin, each with its own class and approach carriers
    (``exposure_class_applied`` / ``approach_applied`` for the origin twin,
    ``exposure_class_post_crm`` / ``approach_post_crm`` with ``post_basis`` for
    the post twin). Every condition is load-bearing:

    - ``class_col == "mdb"``: the Art. 112(1)(d) label is what the IRB templates
      have no sheet or row for. On the post twin it also keeps a slice
      substituted to an IRB guarantor of another class (Art. 161 / 236 parameter
      substitution leaves it on IRB) in that GUARANTOR's class.
    - ``approach_col`` F-IRB / A-IRB, read on the twin's OWN approach: on SA,
      ``mdb`` is the correct Art. 112(1)(d) class (C 07.00, C 09.01 row 0040), and
      a covered slice that moved to an SA guarantor keeps its SA class on the
      post twin while its origin twin, still the obligor's IRB exposure,
      relabels. Slotting is absent: an ``mdb`` leg is never specialised lending.
    - ``exposure_class_irb == "institution"``: the class the classifier derived
      for a NON-named MDB OBLIGOR under CRR (the
      ``crr_non_named_mdb_institution_irb_class`` pack Feature). A NAMED
      (Art. 117(2)) MDB has IRB class ``central_govt_central_bank`` there
      (Art. 147(3)(b)), and its IRB leg already carries that class on
      ``exposure_class`` (the classifier aligns it, P1.303), so it is left as it
      is. Under Basel 3.1 every MDB is Standardised (PS1/26 Art. 147(3)(f),
      147A(1)(a)) with IRB class ``central_govt_central_bank``, so the relabel
      cannot fire there: the predicate reads sealed data, not the regime.
    - post twin only, the leg is NOT substituted (:func:`_class_substituted`):
      ``exposure_class_irb`` describes the OBLIGOR, so it may decide the class
      only while the post class is still the obligor's own. A slice substituted
      to an IRB-treated MDB GUARANTOR also reads ``mdb`` with an IRB approach,
      and the obligor's IRB class says nothing about whether that guarantor is
      named; it keeps the guarantor's class.

    The IRB class and the guarantor class are read absence-tolerantly
    (:func:`_optional_string`): the projection is also exercised on minimal
    frames, where a frame sealing no ``exposure_class_irb`` keeps the plain alias.
    Moves no RWA — the projection runs after the output floor and no calculator
    reads ``reporting_class*``.
    """
    relabel = (
        (pl.col(class_col) == ExposureClass.MDB.value)
        & pl.col(approach_col).is_in([ApproachType.FIRB.value, ApproachType.AIRB.value])
        & (_optional_string("exposure_class_irb") == ExposureClass.INSTITUTION.value)
    )
    if post_basis:
        relabel = (
            pl.when(_class_substituted(_optional_string(_GUARANTOR_CLASS_COL)))
            .then(pl.lit(value=False))
            .otherwise(relabel)
        )
    return (
        pl.when(relabel).then(pl.lit(ExposureClass.INSTITUTION.value)).otherwise(pl.col(class_col))
    )


def _crm_lgd_carriers() -> tuple[pl.Expr, pl.Expr, pl.Expr, pl.Expr]:
    """The four method-resolved CRM-in-LGD amounts (financial, RE, other
    physical, receivables) — see :func:`_add_reporting_projection`.

    An AIRB leg reports the estimated market value, every other leg the
    adjusted value C_i (CRR Art. 181(1)(e)-(f); PS1/26 Annex II p.108). The
    financial amount folds cash on deposit in — Art. 197(1)(a) eligible
    financial collateral, defect D4.
    """
    is_airb = pl.col("approach_applied") == ApproachType.AIRB.value

    def basis(adjusted: str, market: str) -> pl.Expr:
        # Annex II OF08.01 c0180–0210 excludes protection already recognised in the exposure value.
        return pl.when(_optional_amount("slotting_fccm_cvam").is_null()).then(
            pl.when(is_airb).then(_optional_amount(market)).otherwise(_optional_amount(adjusted))
        )

    financial = basis("collateral_financial_value", "collateral_financial_market_value")
    cash = basis("collateral_cash_value", "collateral_cash_market_value")
    # Two-component fold, mirroring ``reporting_gross_on_bs``: sum_horizontal
    # counts a null component as 0, and the both-null guard keeps a leg whose
    # collateral was never computed null (never fill Float nulls to 0.0 —
    # anti-conservative).
    financial_with_cash = (
        pl.when(financial.is_null() & cash.is_null())
        .then(pl.lit(None, dtype=pl.Float64))
        .otherwise(pl.sum_horizontal(financial, cash))
    )
    return (
        financial_with_cash,
        basis("collateral_re_value", "collateral_re_market_value"),
        basis("collateral_other_physical_value", "collateral_other_physical_market_value"),
        basis("collateral_receivables_value", "collateral_receivables_market_value"),
    )


def _non_finite_refs(df: pl.DataFrame, col: str) -> list[str]:
    """Distinct ``exposure_reference`` values with a non-finite (NaN/inf) ``col``.

    Returns ``[]`` when the column is absent, non-float, or fully finite. A null
    is NOT non-finite (``is_finite()`` is null on a null, filled to False here), so
    only genuine NaN/inf rows are flagged. References are de-duplicated because the
    post-CRM reporting frame splits one exposure across several rows.
    """
    cols = set(df.columns)
    if col not in cols or df.schema[col] not in (pl.Float32, pl.Float64):
        return []
    mask = (~df.get_column(col).is_finite()).fill_null(value=False)  # noqa: FBT003
    if not bool(mask.any()):
        return []
    if "exposure_reference" not in cols:
        return ["<unknown>"] * int(mask.sum())
    refs = df.filter(mask).get_column("exposure_reference").cast(pl.String).to_list()
    return list(dict.fromkeys(refs))


def _detect_non_finite_errors(results_df: pl.DataFrame) -> list[CalculationError]:
    """Surface NaN/inf in the per-row outputs (AGG001) and IRB inputs (AGG002).

    Polars float ``.sum()`` propagates a NaN (it is not skipped like a null), so a
    single non-finite value would blank the portfolio totals and the summary
    charts. Rather than silently degrade, the aggregator records:

    - **AGG001 (error)** for the final output columns the cards/charts/summaries
      consume — ``rwa_final`` / ``ead_final`` / ``risk_weight``. The sealed
      ``reporting_ead`` / ``reporting_rw`` the by-class/by-approach summaries
      aggregate are per-leg aliases of ``ead_final`` / ``risk_weight`` (Phase 7
      S2), so this scan covers them by construction — the retired
      ``post_crm_detailed`` re-split, which could mint NEW values, no longer
      exists. ``ErrorSeverity.ERROR`` (not critical) keeps the run successful
      so the unaffected rows still report.
    - **AGG002 (warning)** for a non-finite raw IRB input (``pd`` / ``lgd``) that
      the floors raised to the regulatory minimum — a finite result that never
      trips AGG001, so without this it would be absorbed silently.
    """
    errors: list[CalculationError] = []

    flagged: set[str] = set()
    for col in ("rwa_final", "ead_final", "risk_weight"):
        refs = [r for r in _non_finite_refs(results_df, col) if r not in flagged]
        if refs:
            errors.append(non_finite_output_error(column=col, count=len(refs), references=refs[:5]))
            flagged.update(refs)

    for col in ("pd", "lgd"):
        refs = _non_finite_refs(results_df, col)
        if refs:
            errors.append(
                non_finite_input_warning(column=col, count=len(refs), references=refs[:5])
            )

    return errors


def _output_floor_pct(pack: ResolvedRulepack, output_floor: OutputFloorConfig, on: date) -> Decimal:
    """Output-floor percentage for ``on`` from the rulepack (Phase 5 S11e-v1).

    Pack twin of the value computation in
    ``OutputFloorConfig.get_floor_percentage``: the Art. 92(5) transitional
    phase-in (``output_floor_pct`` Schedule) and the fully-phased-in 72.5%
    (``output_floor_pct_full`` scalar) are pack data; the ``skip_transitional``
    ELECTION stays on the config. Called only when the ``output_floor`` Feature
    is on (the caller gates), so the disabled / before-start cases reduce to the
    Schedule's ``before_first`` (0.0) — byte-identical with the config method.
    """
    if output_floor.skip_transitional:
        return pack.scalar("output_floor_pct_full")
    return pack.schedule("output_floor_pct").resolve(on)
