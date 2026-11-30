"""
Portfolio-level EL summary with T2 credit cap and the Art. 159 comparison.

Internal module — not part of the public API.

Includes both IRB and slotting expected loss in the portfolio EL summary.
Slotting is an IRB sub-approach (Art. 153(5) is in the IRB chapter, Part Three,
Title II, Chapter 3), so slotting RWA and EL feed into the T2 credit cap
(Art. 62(d)) and EL shortfall/excess treatment (Art. 158-159).

Art. 159(1) pools (PS1/26 wording; UK CRR Art. 159 states the same ring-fence):
    'A' = expected loss on non-defaulted exposures;
    'B' = (i) ALL general credit risk adjustments, (ii) specific credit risk
          adjustments on non-defaulted exposures, (iii) ALL additional value
          adjustments, (iv) ALL other own funds reductions;
    'C' = expected loss on defaulted exposures;
    'D' = specific credit risk adjustments on defaulted exposures ONLY.
    A general credit risk adjustment, an AVA or an other own funds reduction
    sitting on a defaulted exposure is therefore 'B', not 'D'. The split reads
    ``provision_specific_allocated`` (the specific-CRA carrier P1.208 added to
    ``engine/crm/provisions.py``); a frame without it, or a null on a row,
    counts the row's whole ``provision_allocated`` as specific.

Art. 159(3):
    Where 'A' > 'B' AND 'D' > 'C', report 'B' - 'A' (shortfall) and 'D' - 'C'
    (excess) separately: specific adjustments on defaulted exposures must not
    cover expected loss on other exposures. In ALL OTHER CASES report one net
    figure, ('B' + 'D') - ('A' + 'C') — a shortfall if negative, an excess if
    positive, never both.

Art. 159 expected loss:
    Under Basel 3.1 the EL netted against Pool B is the amount AFTER the PS1/26
    Art. 158(6A) post-model increase: Art. 159(1) defines 'A' and 'C' as the EL
    "calculated in accordance with Article 158(5), (6), (6A) and (10)". Each leg
    contributes ``engine.irb.adjustments.art_159_expected_loss`` -- its
    ``el_after_adjustment`` where carried, else its ``expected_loss`` (slotting
    legs carry no PMA EL carrier). Where the ``post_model_adjustments`` Feature
    is off (CRR) the two are equal by construction.

References:
- CRR Art. 62(d) / PRA Own Funds (CRR) Part Art. 62(d): T2 credit cap (0.6% of
  IRB credit risk RWA, read from each leg's pre-floor ``rwa_final``)
- CRR Art. 158(6), Table B: Expected loss rates for slotting exposures
- CRR Art. 158-159: EL shortfall/excess treatment
- PS1/26 Art. 158(6A), 159(1): 'A' and 'C' include the post-model EL increase
- PS1/26 Art. 159(1): 'B' / 'D' composition (UK CRR Art. 159)
- PS1/26 Art. 159(3): two-branch rule and the all-other-cases net
- CRR Art. 34, Art. 105: Additional value adjustments (AVAs)
"""

from __future__ import annotations

from decimal import Decimal

import polars as pl
from watchfire import cites

from rwa_calc.contracts.bundles import ELPortfolioSummary
from rwa_calc.data.column_spec import ensure_columns
from rwa_calc.data.schemas import CRM_OUTPUT_SCHEMA
from rwa_calc.engine.aggregator._schemas import T2_CREDIT_CAP_RATE
from rwa_calc.engine.aggregator._utils import resolve_own_approach_rwa_col
from rwa_calc.engine.irb.adjustments import art_159_expected_loss


def _to_decimal(value: float) -> Decimal:
    """Convert a float to Decimal via string for exact representation."""
    return Decimal(str(value))


def _merge_el_sources(
    irb_results: pl.LazyFrame | None,
    slotting_results: pl.LazyFrame | None,
) -> pl.LazyFrame | None:
    """Concatenate IRB and slotting results for joint EL summary.

    Only includes slotting results that carry EL columns (el_shortfall, el_excess).
    Falls back to IRB-only when slotting has no EL data.
    """
    frames: list[pl.LazyFrame] = []

    if irb_results is not None:
        irb_cols = set(irb_results.collect_schema().names())
        if "el_shortfall" in irb_cols and "el_excess" in irb_cols:
            frames.append(irb_results)

    if slotting_results is not None:
        sl_cols = set(slotting_results.collect_schema().names())
        if "el_shortfall" in sl_cols and "el_excess" in sl_cols:
            frames.append(slotting_results)

    if not frames:
        return None
    if len(frames) == 1:
        return frames[0]
    return pl.concat(frames, how="diagonal_relaxed")


def _aggregate_by_default_status(
    combined: pl.LazyFrame,
    rwa_col: str,
    has_el: bool,
    has_provisions: bool,
    has_ava: bool,
    has_other_ofr: bool,
) -> tuple[dict[str, float], dict[str, float]]:
    """Split EL aggregation into non-defaulted and defaulted pools.

    Returns two dicts (non_defaulted, defaulted) each with keys:
    el_shortfall, el_excess, irb_rwa, art_159_el, art_159_el_count,
    provisions_allocated, specific_provisions, ava_amount,
    other_own_funds_reductions.

    ``specific_provisions`` is the specific-CRA part of ``provisions_allocated``
    (``provision_specific_allocated``, which the caller guarantees as a column);
    on a row where it is null the whole ``provision_allocated`` counts as
    specific.

    ``art_159_el`` is the pool's Art. 159(1) EL ('A' or 'C'): the sum of each
    leg's ``art_159_expected_loss``, i.e. after any PS1/26 Art. 158(6A)
    post-model increase. ``art_159_el_count`` is the number of non-null values
    in the pool; the caller uses the portfolio total to distinguish a frame with
    real EL data (recompute the Art. 159(3) netting) from one that only carries
    an injected-null expected_loss column (fall back to the per-row sums).

    When is_defaulted column is absent, all exposures are treated as
    non-defaulted (conservative: no defaulted excess to offset shortfall).
    """
    cols = set(combined.collect_schema().names())
    has_default_flag = "is_defaulted" in cols

    # Build the default-status expression
    if has_default_flag:
        default_expr = pl.col("is_defaulted").fill_null(False)
    else:
        default_expr = pl.lit(False).alias("is_defaulted")

    # Build aggregation expressions
    agg_exprs: list[pl.Expr] = [
        pl.col("el_shortfall").sum().alias("el_shortfall"),
        pl.col("el_excess").sum().alias("el_excess"),
        pl.col(rwa_col).sum().alias("irb_rwa"),
    ]
    if has_el:
        art_159_el = art_159_expected_loss(cols)
        agg_exprs.append(art_159_el.sum().alias("art_159_el"))
        # count() ignores nulls — zero across all pools means the column was
        # injected (padded) with no real EL data, so netting must not recompute.
        agg_exprs.append(art_159_el.count().alias("art_159_el_count"))
    if has_provisions:
        specific = pl.coalesce("provision_specific_allocated", "provision_allocated")
        agg_exprs.append(pl.col("provision_allocated").sum().alias("provisions_allocated"))
        agg_exprs.append(specific.sum().alias("specific_provisions"))
    if has_ava:
        agg_exprs.append(pl.col("ava_amount").sum().alias("ava_amount"))
    if has_other_ofr:
        agg_exprs.append(
            pl.col("other_own_funds_reductions").sum().alias("other_own_funds_reductions")
        )

    # Group by default status
    grouped = (
        combined.with_columns(default_expr.alias("_is_defaulted"))
        .group_by("_is_defaulted")
        .agg(agg_exprs)
        .collect()
    )

    def _extract(df: pl.DataFrame, is_def: bool) -> dict[str, float]:
        filtered = df.filter(pl.col("_is_defaulted") == is_def)
        if filtered.height == 0:
            return {
                "el_shortfall": 0.0,
                "el_excess": 0.0,
                "irb_rwa": 0.0,
                "art_159_el": 0.0,
                "art_159_el_count": 0.0,
                "provisions_allocated": 0.0,
                "specific_provisions": 0.0,
                "ava_amount": 0.0,
                "other_own_funds_reductions": 0.0,
            }
        row = filtered.row(0, named=True)
        return {
            "el_shortfall": float(row.get("el_shortfall") or 0.0),
            "el_excess": float(row.get("el_excess") or 0.0),
            "irb_rwa": float(row.get("irb_rwa") or 0.0),
            "art_159_el": float(row.get("art_159_el", 0.0) or 0.0),
            "art_159_el_count": float(row.get("art_159_el_count", 0.0) or 0.0),
            "provisions_allocated": float(row.get("provisions_allocated", 0.0) or 0.0),
            "specific_provisions": float(row.get("specific_provisions", 0.0) or 0.0),
            "ava_amount": float(row.get("ava_amount", 0.0) or 0.0),
            "other_own_funds_reductions": float(row.get("other_own_funds_reductions", 0.0) or 0.0),
        }

    non_defaulted = _extract(grouped, False)
    defaulted = _extract(grouped, True)
    return non_defaulted, defaulted


@cites("CRR Art. 159")
@cites("PS1/26, paragraph 159")
def compute_el_portfolio_summary(
    irb_results: pl.LazyFrame | None,
    slotting_results: pl.LazyFrame | None = None,
) -> ELPortfolioSummary | None:
    """
    Compute portfolio-level EL summary with T2 credit cap and the Art. 159 comparison.

    Splits all IRB and slotting exposures by default status and compares the
    AGGREGATE pool totals — Art. 159(3) compares 'A' with 'B' and 'C' with 'D',
    not the per-row-then-summed shortfall/excess — before computing the T2
    credit cap per CRR Art. 62(d).

    The expected loss netted is the Art. 159(1) EL ('A' + 'C'): under Basel 3.1
    the amount after the PS1/26 Art. 158(6A) post-model increase
    (``art_159_expected_loss``). ``total_expected_loss`` reports that same
    figure, so ``total_el_shortfall - total_el_excess`` reconciles to
    ``total_expected_loss - total_pool_b`` outside the two-branch case. This
    summary is what drives the Art. 36(1)(d) CET1 deduction, the Art. 62(d) T2
    credit and, through them, OF-ADJ (PS1/26 Art. 92(2A)) — the per-row
    ``el_shortfall`` / ``el_excess`` carriers are only its fallback (P1.209).

    Pool composition (PS1/26 Art. 159(1); UK CRR Art. 159):
        'D' = specific credit risk adjustments on defaulted exposures only.
        'B' = every other Pool B amount: all general credit risk adjustments
        (on defaulted exposures too), specific ones on non-defaulted
        exposures, and every AVA and other own funds reduction.

    Art. 159(3):
        Where 'A' > 'B' AND 'D' > 'C', the effective shortfall is 'A' - 'B'
        and the effective excess is 'D' - 'C' — the defaulted specific
        adjustments cannot cover non-defaulted expected loss. In all other
        cases the effective figure is the single net ('B' + 'D') - ('A' + 'C'):
        a shortfall when negative, an excess when positive. The four
        ``non_defaulted_*`` / ``defaulted_*`` fields keep each pool's own
        comparison, so they stay gross.

    Slotting exposures contribute EL via Art. 158(6) Table B rates and their
    RWA is included in the T2 credit cap denominator (Art. 62(d) references
    IRB credit-risk RWA from Part Three, Title II, Chapter 3 which includes
    the slotting approach under Art. 153(5)).

    T2 credit cap base (Own Funds (CRR) Part Art. 62(d): "up to 0,6% of
    risk-weighted exposure amounts calculated under Chapter 3 of Title II of
    Part Three CRR"): the sum of each leg's pre-floor own RWEA, resolved by
    :func:`~rwa_calc.engine.aggregator._utils.resolve_own_approach_rwa_col`
    (``rwa_final`` first). The sealed Basel 3.1 IRB / slotting branches carry
    ``rwa_post_factor`` as typed nulls, so a base read from it summed to 0 and
    zeroed IRB T2, and through it the OF-ADJ IRB T2 term, on every Basel 3.1
    run (P1.385). ``total_irb_rwa`` reports this base.
    """
    # ``_merge_el_sources`` admits only frames carrying both el_shortfall and
    # el_excess, so a non-None merge always has them; no second guard needed.
    combined = _merge_el_sources(irb_results, slotting_results)
    if combined is None:
        return None

    cols = set(combined.collect_schema().names())
    # The Art. 62(d) cap base is each leg's own pre-floor Chapter 3 RWEA,
    # ``rwa_final`` on a branch frame. NOT ``rwa_post_factor``: the Basel 3.1
    # IRB and slotting branches never compute it (supporting_factors Feature
    # off) and their seal pads it with typed nulls, so a base summed on it was
    # 0 and IRB T2 / OF-ADJ with it (P1.385). Under CRR the two are equal row
    # by row (the supporting factor is folded into ``rwa_final``).
    rwa_col = resolve_own_approach_rwa_col(cols)
    if not rwa_col:
        return None

    has_el = "expected_loss" in cols
    has_provisions = "provision_allocated" in cols
    has_ava = "ava_amount" in cols
    has_other_ofr = "other_own_funds_reductions" in cols

    # The sealed IRB / slotting branches always carry the specific-CRA carrier;
    # a hand-built frame may not, and then gets a typed null (no split known:
    # the whole provision counts as specific, i.e. ring-fenced in 'D').
    combined = ensure_columns(
        combined,
        {"provision_specific_allocated": CRM_OUTPUT_SCHEMA["provision_specific_allocated"]},
        present=cols,
    )

    # Split aggregation by default status for Art. 159(3)
    non_def, def_pool = _aggregate_by_default_status(
        combined, rwa_col, has_el, has_provisions, has_ava, has_other_ofr
    )

    # Combined totals (always needed for reporting)
    total_irb_rwa = non_def["irb_rwa"] + def_pool["irb_rwa"]
    total_expected_loss = non_def["art_159_el"] + def_pool["art_159_el"]
    total_provisions = non_def["provisions_allocated"] + def_pool["provisions_allocated"]
    total_ava = non_def["ava_amount"] + def_pool["ava_amount"]
    total_other_ofr = non_def["other_own_funds_reductions"] + def_pool["other_own_funds_reductions"]
    total_pool_b = total_provisions + total_ava + total_other_ofr

    # Pool-level shortfall/excess on the AGGREGATE pool totals, EL being the
    # Art. 159(1) post-158(6A) amount (P1.209): summing the
    # per-row max(0, EL_i - pool_b_i) columns would never let one exposure's
    # excess offset a sibling's shortfall inside the same pool. Recompute only
    # when the frame carries real EL data; when expected_loss is absent — or
    # present only as an injected-null column with no values — fall back to the
    # pre-computed per-row shortfall/excess sums (audit columns), which cannot
    # be re-split by provision type.
    has_el_data = has_el and (non_def["art_159_el_count"] + def_pool["art_159_el_count"]) > 0
    if has_el_data:
        # Art. 159(1): 'D' is the defaulted SPECIFIC adjustments; the rest of
        # Pool B — defaulted general adjustments, AVAs and other own funds
        # reductions included — is 'B'.
        pool_d = def_pool["specific_provisions"]
        pool_b = total_pool_b - pool_d
        nd_shortfall = max(0.0, non_def["art_159_el"] - pool_b)
        nd_excess = max(0.0, pool_b - non_def["art_159_el"])
        d_shortfall = max(0.0, def_pool["art_159_el"] - pool_d)
        d_excess = max(0.0, pool_d - def_pool["art_159_el"])
    else:
        nd_shortfall = non_def["el_shortfall"]
        nd_excess = non_def["el_excess"]
        d_shortfall = def_pool["el_shortfall"]
        d_excess = def_pool["el_excess"]

    # Art. 159(3) two-branch condition: 'A' > 'B' (non-defaulted shortfall)
    # AND 'D' > 'C' (defaulted excess).
    art_159_3_applies = nd_shortfall > 0.0 and d_excess > 0.0

    if art_159_3_applies:
        # Art. 159(3)(a)/(b): 'B' - 'A' and 'D' - 'C', no cross-offset.
        effective_shortfall = nd_shortfall
        effective_excess = d_excess
    else:
        # Art. 159(3)(c)/(d): one net figure ('B' + 'D') - ('A' + 'C').
        net = (nd_excess - nd_shortfall) + (d_excess - d_shortfall)
        effective_shortfall = max(0.0, -net)
        effective_excess = max(0.0, net)

    # T2 credit cap: 0.6% of total IRB+slotting RWA (Own Funds (CRR) Part /
    # CRR Art. 62(d)). This MUST use un-floored IRB RWA ("calculated under
    # Chapter 3 of Title II of Part Three"), NOT post-output-floor TREA from
    # Art. 92(2A). The caller (aggregator.py) is responsible for passing the
    # pre-floor IRB/slotting BRANCH frames, whose ``rwa_final`` the floor
    # never touches (it floors the combined frame only).
    t2_credit_cap = total_irb_rwa * T2_CREDIT_CAP_RATE
    t2_credit = min(effective_excess, t2_credit_cap)

    # EL shortfall deduction: 100% from CET1 (Art. 36(1)(d), Art. 159)
    # Art. 159 computes the shortfall; Art. 36(1)(d) directs full deduction from CET1.
    cet1_deduction = effective_shortfall

    return ELPortfolioSummary(
        total_expected_loss=_to_decimal(total_expected_loss),
        total_provisions_allocated=_to_decimal(total_provisions),
        total_el_shortfall=_to_decimal(effective_shortfall),
        total_el_excess=_to_decimal(effective_excess),
        total_irb_rwa=_to_decimal(total_irb_rwa),
        t2_credit_cap=_to_decimal(t2_credit_cap),
        t2_credit=_to_decimal(t2_credit),
        cet1_deduction=_to_decimal(cet1_deduction),
        t2_deduction=Decimal("0"),
        non_defaulted_el_shortfall=_to_decimal(nd_shortfall),
        non_defaulted_el_excess=_to_decimal(nd_excess),
        defaulted_el_shortfall=_to_decimal(d_shortfall),
        defaulted_el_excess=_to_decimal(d_excess),
        art_159_3_applies=art_159_3_applies,
        total_ava_amount=_to_decimal(total_ava),
        total_other_own_funds_reductions=_to_decimal(total_other_ofr),
        total_pool_b=_to_decimal(total_pool_b),
    )
