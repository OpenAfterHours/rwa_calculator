"""
Basic Approach to CVA risk (BA-CVA) — PRA PS1/26 CVA Part Ch.4.

Pipeline position:
    OutputAggregator -> CVA stage (engine/stages/cva.py) -> AggregatedResultBundle

Key responsibilities:
- Compute the portfolio-level CVA risk-weighted exposure amount (RWEA_CVA).

  Reduced version (no eligible CVA hedges, PS1/26 4.2-4.4):

      DF_NS     = (1 - e^(-rate.M_NS)) / (rate.M_NS)        (PS1/26 4.3, rate=0.05)
      SCVA_c    = (1/alpha) . RW_c . SUM_NS[ M_NS . EAD_NS . DF_NS ]   (PS1/26 4.3)
      K_reduced = sqrt[ (rho.SUM_c SCVA_c)^2 + (1-rho^2).SUM_c SCVA_c^2 ] (PS1/26 4.2)
      OFR_CVA   = DS_BA-CVA . K_reduced                     (PS1/26 4.2, DS=0.65)
      RWEA_CVA  = OFR_CVA . 12.5                            (PS1/26 Own Funds 4(b))

  Full version (eligible CVA hedges present, PS1/26 4.5-4.10):

      SNH_c     = SUM_{h in c}[ r_hc . RW_h . M_h . B_h . DF_h ]  (PS1/26 4.7, NO 1/alpha)
      HMA_c     = SUM_{h in c}[ (1 - r_hc^2) . (RW_h . M_h . B_h . DF_h)^2 ]  (PS1/26 4.9)
      IH        = SUM_i[ (RW_i.0.70) . M_i . B_i . DF_i ]   (PS1/26 4.8, index hedges)
      K_hedged  = sqrt[ (rho.SUM_c(SCVA_c-SNH_c) - IH)^2
                        + (1-rho^2).SUM_c(SCVA_c-SNH_c)^2 + SUM_c HMA_c ]  (PS1/26 4.6)
      K_full    = beta.K_reduced + (1-beta).K_hedged        (PS1/26 4.5, beta=0.25)
      OFR_CVA   = DS_BA-CVA . K_full                        (PS1/26 4.5, DS=0.65)
      RWEA_CVA  = OFR_CVA . 12.5                            (PS1/26 Own Funds 4(b))

- Read every supervisory parameter (DS_BA-CVA, rho, beta, the discount rate,
  alpha, the sector x credit-quality RW table, the r_hc correlation table, the
  index diversification factor, the own-funds -> RWA factor) from the resolved
  rulepack — no engine module-scope regulatory scalars or string-enum
  collections.

The CVA stage joins the BA-CVA counterparty frame onto the SA-CCR synthetic
derivative netting-set rows (``risk_type == CCR_DERIVATIVE``), one per netting
set (CC-15, 2026-11 review):

- EAD_NS is the netting set's SA-CCR exposure value ``ead_ccr`` — PS1/26 4.3:
  "calculated in the same manner in which the firm calculates exposure at
  default for determining own funds requirements for counterparty credit risk,
  in accordance with either Sections 3 to 5 of Counterparty Credit Risk (CRR)
  Part" — not the post-CRM ``ead_final``, which lending-side CRM can cut and
  guarantee substitution splits across legs. A split netting set is counted
  once (its legs share ``source_netting_set_id`` and ``ead_ccr``).
- alpha is the netting set's own ``alpha_applied`` — 4.3: "alpha = the value of
  alpha as specified in the Counterparty Credit Risk (CRR) Part", which Annex R
  Art. 274(2) sets to 1 for a non-financial or pension-scheme counterparty and
  1.4 otherwise. Dividing every netting set by 1.4 understated an NFC's SCVA_c
  by 1 - 1/1.4 = 28.6%.
- A fair-valued SFT with material CVA risk enters with its certified Section 4.3
  covered-set exposure value, independently of its FCCM credit exposure.

CVA hedges (when present) are matched to counterparties via
``counterparty_reference``. ``uncovered_cva_counterparty_errors`` (CC-16) names
every derivative counterparty with no CVA input row instead of letting the inner
join drop it silently.

CRITICAL: SNH_c (PS1/26 4.7) carries NO (1/alpha) factor, unlike SCVA_c (4.3).

References:
- PRA PS1/26 CVA Part 4.2 (reduced BA-CVA; DS_BA-CVA = 0.65; rho = 50%).
- PRA PS1/26 CVA Part 4.3 (SCVA_c; DF_NS supervisory discount factor; alpha).
- PRA PS1/26 CVA Part 4.4 (supervisory CVA risk weights, sector x IG/HY-NR).
- PRA PS1/26 CVA Part 4.5 (full BA-CVA; beta = 0.25; K_full blend; page 401).
- PRA PS1/26 CVA Part 4.6 (K_hedged formula; page 401).
- PRA PS1/26 CVA Part 4.7 (SNH_c formula — NO 1/alpha; DF_h; page 402).
- PRA PS1/26 CVA Part 4.8 (IH index-hedge term; 0.70 diversification; page 403).
- PRA PS1/26 CVA Part 4.9 (HMA_c indirect-hedge misalignment; page 403).
- PRA PS1/26 CVA Part 4.10 (r_hc single-name supervisory correlation; page 403).
- PRA PS1/26 Own Funds Part 4(b) (own-funds -> RWEA multiplier = 12.5).
- PRA PS1/26 CVA Part 1.2 ("covered transaction"); 4.1 (BA-CVA scope).
- CCR (CRR) Part Art. 274(2) as amended by PS1/26 Annex R (alpha per netting set).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, NamedTuple

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    ERROR_CRR_CVA_NOT_CALCULATED,
    ERROR_CVA_COUNTERPARTY_NOT_SUPPLIED,
    ERROR_CVA_NETTING_SET_TERMS_INVALID,
    CalculationError,
)
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import CVA_COUNTERPARTY_SCHEMA
from rwa_calc.domain.enums import ErrorCategory, ErrorSeverity, RiskType
from rwa_calc.engine.sa.ccp_exposures import qccp_trade_exposure_expr
from rwa_calc.engine.utils import partition_by_nullable
from rwa_calc.rulebook.compile import scalar_value

if TYPE_CHECKING:
    from rwa_calc.rulebook.resolve import ResolvedRulepack

import logging

logger = logging.getLogger(__name__)


class BaCvaResult(NamedTuple):
    """Outcome of a BA-CVA portfolio computation.

    Attributes:
        rwea: Portfolio RWEA_CVA, or ``None`` when there is nothing to charge.
        hedges_recognised: ``True`` when at least one eligible CVA hedge fed the
            full-K path (PS1/26 4.5), ``False`` for the reduced path. Carries the
            single discriminator used by the aggregation roll-up so the
            reduced-vs-full distinction is not re-derived in two places.
    """

    rwea: float | None
    hedges_recognised: bool
    capital: float | None = None
    k_reduced: float | None = None
    systematic: float | None = None
    idiosyncratic: float | None = None
    k_hedged: float | None = None
    hedged_systematic: float | None = None
    hedged_idiosyncratic: float | None = None
    misalignment: float | None = None
    k_full: float | None = None


def compute_ba_cva_rwa(
    cva_counterparties: pl.LazyFrame,
    ccr_exposures: pl.LazyFrame,
    pack: ResolvedRulepack,
    cva_hedges: pl.LazyFrame | None = None,
    *,
    has_imm_permission: bool = False,
) -> BaCvaResult:
    """Compute the BA-CVA portfolio RWEA_CVA (reduced or full version).

    Args:
        cva_counterparties: BA-CVA counterparty inputs
            (``CVA_COUNTERPARTY_SCHEMA``) — one row per in-scope counterparty,
            carrying ``counterparty_reference``, ``cva_rw_sector``,
            ``cva_rw_rating_band``, ``cva_effective_maturity_years`` (M_NS) and
            ``cva_in_scope``.
        ccr_exposures: The aggregated results frame restricted (by the caller)
            to the synthetic ``ccr__`` rows. Read: ``risk_type``,
            ``source_netting_set_id``, ``counterparty_reference``, ``ead_ccr``
            (EAD_NS) and ``alpha_applied`` (alpha). CCR_DERIVATIVE rows
            and expressly covered SFTs enter, once per netting set.
        pack: The run's resolved rulepack. Sources DS_BA-CVA, rho, beta, the
            discount rate, alpha, the supervisory RW table, the r_hc correlation
            table, the index diversification factor and the own-funds -> RWA
            factor.
        cva_hedges: Optional full BA-CVA hedge inputs (``CVA_HEDGE_SCHEMA``).
            When ``None`` the reduced BA-CVA charge is returned (verbatim
            no-hedge path). When eligible hedges are present the full BA-CVA
            path runs; an all-ineligible hedge frame collapses to the reduced
            result (K_hedged contributions are all zero).

    Returns:
        A :class:`BaCvaResult` carrying the portfolio RWEA_CVA (``None`` when no
        in-scope counterparty has any matching netting-set EAD) and the
        ``hedges_recognised`` flag (``True`` when at least one eligible hedge fed
        the full-K path, ``False`` for the reduced path).

    References:
        PRA PS1/26 CVA Part 4.2-4.10; Own Funds Part 4(b); CCR (CRR) Part
        Art. 274(2) as amended by PS1/26 Annex R.
    """
    ds_ba_cva = scalar_value(pack.scalar_param("ds_ba_cva"))
    rho = scalar_value(pack.scalar_param("cva_ba_supervisory_correlation"))
    discount_rate = scalar_value(pack.scalar_param("cva_ba_supervisory_discount_rate"))
    own_funds_to_rwa = scalar_value(pack.scalar_param("own_funds_to_rwa_factor"))

    rw_rows, rw_default = _supervisory_rw_rows(pack)

    # SCVA_c per counterparty from the live SA-CCR EAD (PS1/26 4.3).
    scva = _scva_per_counterparty(
        cva_counterparties,
        _covered_netting_sets(ccr_exposures),
        rw_rows,
        rw_default,
        discount_rate,
        has_imm_permission,
    )

    # Reduced path when no hedge frame is supplied OR every supplied hedge is
    # ineligible (an all-ineligible frame collapses to reduced math, PS1/26 4.5
    # "eligible BA-CVA hedges"). ``hedges_recognised`` carries this single
    # discriminator so the aggregation roll-up never re-derives it.
    hedges_recognised = cva_hedges is not None and _has_eligible_hedge(cva_hedges)

    if not hedges_recognised:
        # Reduced version — SUM SCVA_c terms only (PS1/26 4.2).
        aggregate = _collect_sums(
            scva.select(
                sum_scva=pl.col("_scva_c").sum(),
                sum_scva_sq=(pl.col("_scva_c") ** 2).sum(),
            )
        )
        if aggregate is None:
            return BaCvaResult(rwea=None, hedges_recognised=False)
        sum_scva = float(aggregate.item(0, "sum_scva") or 0.0)
        sum_scva_sq = float(aggregate.item(0, "sum_scva_sq") or 0.0)
        systematic = (rho * sum_scva) ** 2
        idiosyncratic = (1.0 - rho**2) * sum_scva_sq
        k_reduced = math.sqrt(systematic + idiosyncratic)
        return BaCvaResult(
            rwea=_rwea_or_none(ds_ba_cva * k_reduced * own_funds_to_rwa),
            hedges_recognised=False,
            capital=ds_ba_cva * k_reduced,
            k_reduced=k_reduced,
            systematic=systematic,
            idiosyncratic=idiosyncratic,
        )

    # Full version (PS1/26 4.5-4.10).
    return _full_rwea(
        scva,
        cva_hedges,
        pack,
        rw_rows,
        rw_default,
        rho,
        ds_ba_cva,
        own_funds_to_rwa,
        discount_rate,
    )


def uncovered_cva_counterparty_errors(
    ccr_exposures: pl.LazyFrame,
    cva_counterparties: pl.LazyFrame | None,
) -> list[CalculationError]:
    """Name each covered counterparty with no BA-CVA classification (PRA CVA 1.2)."""
    covered_counterparties = _covered_rows(ccr_exposures).select("counterparty_reference")
    if cva_counterparties is not None:
        covered_counterparties = covered_counterparties.join(
            cva_counterparties.select("counterparty_reference"),
            on="counterparty_reference",
            how="anti",
        )
    missing = _collect_sums(covered_counterparties.unique().sort("counterparty_reference"))
    if missing is None:
        return []
    return [
        CalculationError(
            code=ERROR_CVA_COUNTERPARTY_NOT_SUPPLIED,
            message=(
                f"Counterparty {ref!r} has covered netting sets but no row in the "
                "BA-CVA counterparty input, so no CVA own funds are calculated for it. "
                "Supply its CVA sector, credit quality and M_NS, or list it with "
                "cva_in_scope=False if its transactions are excluded. For a group "
                "counterparty that means the conditions of CVA Risk Part 3.2 are met and "
                "the PRA has been notified under 3.3."
            ),
            severity=ErrorSeverity.WARNING,
            category=ErrorCategory.DATA_QUALITY,
            counterparty_reference=ref,
            regulatory_reference="PS1/26 CVA Risk Part 1.2 (covered transaction), 3.2, 4.1",
            field_name="cva_counterparties",
        )
        for ref in missing["counterparty_reference"].to_list()
    ]


def crr_cva_not_calculated_errors(ccr_exposures: pl.LazyFrame) -> list[CalculationError]:
    """Say that a CRR run with covered transactions leaves their CVA requirement out.

    CRR Art. 382(1) requires own funds for CVA risk on all OTC derivatives. The Art. 384
    standardised method is not implemented (P7.9), so the run names the gap rather than
    report a total that reads as complete.
    """
    covered = _collect_sums(
        _covered_rows(ccr_exposures).select("counterparty_reference").unique().sort(pl.all())
    )
    if covered is None:
        return []
    count = covered.height
    return [
        CalculationError(
            code=ERROR_CRR_CVA_NOT_CALCULATED,
            message=(
                f"CVA own funds are not calculated in a CRR run. {count} counterparty(ies) "
                "have OTC derivatives, so total RWEA and C 02.00 row 0640 leave out the "
                "CRR Art. 384 requirement. Add your own figure, less any transactions "
                "Art. 382(3) and (4) exempt."
            ),
            severity=ErrorSeverity.WARNING,
            category=ErrorCategory.BUSINESS_RULE,
            regulatory_reference="CRR Art. 382(1), 384",
            field_name="cva_rwa",
            actual_value=str(count),
        )
    ]


# ---------------------------------------------------------------------------
# Supporting functions
# ---------------------------------------------------------------------------


def _supervisory_rw_rows(pack: ResolvedRulepack) -> tuple[dict[tuple[str, str], float], float]:
    """Return the (sector, rating_band) -> RW map and the default RW.

    The Decimal -> float boundary lives here (PS1/26 4.4 supervisory RW table).
    """
    rw_table = pack.decision("cva_ba_supervisory_risk_weights")
    rw_default = float(rw_table.default) if rw_table.default is not None else 0.0
    rw_rows = {(str(sector), str(band)): float(value) for (sector, band), value in rw_table.rows}
    return rw_rows, rw_default


class CvaNettingSetInputError(ValueError):
    """Incomplete covered sets make the portfolio CVA requirement indeterminate."""

    def __init__(self, missing: pl.DataFrame) -> None:
        self.errors = [
            CalculationError(
                code=ERROR_CVA_NETTING_SET_TERMS_INVALID,
                severity=ErrorSeverity.ERROR,
                category=ErrorCategory.DATA_QUALITY,
                counterparty_reference=counterparty,
                exposure_reference=reference,
                field_name=field,
                regulatory_reference="PRA CVA Risk Part 4.3",
                message=f"Covered netting set {reference!r} requires a valid {field}. No portfolio BA-CVA requirement calculated.",
            )
            for counterparty, reference, field in missing.iter_rows()
        ]
        super().__init__(self.errors[0].message)


@cites("PS1/26, paragraph 1.2")
def _covered_rows(ccr_exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Apply CVA Part 1.2 to each product before selecting its exposure basis."""
    ccr_exposures = ensure_columns(
        ccr_exposures,
        {
            "cva_sft_covered": ColumnSpec(pl.Boolean, default=False, required=False),
            "cp_entity_type": ColumnSpec(pl.String, required=False),
            "cp_is_qccp": ColumnSpec(pl.Boolean, required=False),
        },
    )
    derivative = pl.col("risk_type").eq_missing(RiskType.CCR_DERIVATIVE.value)
    sft = pl.col("risk_type").eq_missing(RiskType.CCR_SFT.value)
    return ccr_exposures.filter(
        (derivative & ~qccp_trade_exposure_expr()) | (sft & pl.col("cva_sft_covered"))
    )


def _covered_netting_sets(ccr_exposures: pl.LazyFrame) -> pl.LazyFrame:
    """One row per counterparty/product/regulatory set, regardless of CRM legs."""
    rows = ensure_columns(
        _covered_rows(ccr_exposures),
        {
            "cva_effective_maturity_years": CVA_COUNTERPARTY_SCHEMA["cva_effective_maturity_years"],
            "cva_covered_ead": ColumnSpec(pl.Float64, required=False),
        },
    )
    return rows.group_by("counterparty_reference", "risk_type", "source_netting_set_id").agg(
        pl.when(pl.first("risk_type") == RiskType.CCR_SFT.value)
        .then(pl.first("cva_covered_ead"))
        .otherwise(pl.first("ead_ccr"))
        .alias("ead_ccr"),
        pl.first("alpha_applied"),
        pl.first("cva_effective_maturity_years"),
    )


@cites("PS1/26, paragraph 4.3")
def _scva_per_counterparty(
    cva_counterparties: pl.LazyFrame,
    netting_sets: pl.LazyFrame,
    rw_rows: dict[tuple[str, str], float],
    rw_default: float,
    discount_rate: float,
    has_imm_permission: bool,
) -> pl.LazyFrame:
    """SCVA_c = RW_c . SUM_NS[ M_NS . EAD_NS . DF_NS / alpha_NS ] (PS1/26 4.3).

    The (1/alpha) factor sits inside the sum because alpha is the CCR Part's
    value for each netting set (``alpha_applied``); every netting set of one
    counterparty carries the same value, so this equals 4.3's factored form.
    """
    rw_frame = pl.LazyFrame(
        {
            "cva_rw_sector": [sector for sector, _ in rw_rows],
            "cva_rw_rating_band": [band for _, band in rw_rows],
            "_cva_rw_c": list(rw_rows.values()),
        }
    )

    m_ns = pl.col("cva_effective_maturity_years")
    df_ns = (
        pl.lit(1.0)
        if has_imm_permission
        else (1.0 - (-discount_rate * m_ns).exp()) / (discount_rate * m_ns)
    )
    per_ns_term = (m_ns * pl.col("ead_ccr") * df_ns / pl.col("alpha_applied")).alias("_cva_ns_term")

    in_scope = (
        ensure_columns(
            cva_counterparties,
            {
                "cva_effective_maturity_years": CVA_COUNTERPARTY_SCHEMA[
                    "cva_effective_maturity_years"
                ]
            },
        )
        .filter(pl.col("cva_in_scope"))
        .select(
            "counterparty_reference",
            "cva_rw_sector",
            "cva_rw_rating_band",
            pl.col("cva_effective_maturity_years").alias("_legacy_maturity"),
        )
    )

    set_count = partition_by_nullable(
        pl.len().over("counterparty_reference"), "counterparty_reference", pl.lit(0)
    )
    sets = netting_sets.join(in_scope, on="counterparty_reference", how="inner").with_columns(
        pl.coalesce(
            m_ns,
            pl.when(set_count == 1).then(pl.col("_legacy_maturity")),
        ).alias("cva_effective_maturity_years")
    )
    ead = pl.col("ead_ccr")
    alpha = pl.col("alpha_applied")
    invalid = (
        pl.when(~(m_ns.is_finite() & (m_ns > 0)).fill_null(False))
        .then(pl.lit("cva_effective_maturity_years"))
        .when(~(ead.is_finite() & (ead >= 0)).fill_null(False))
        .then(
            pl.when(pl.col("risk_type") == RiskType.CCR_SFT.value)
            .then(pl.lit("cva_covered_ead"))
            .otherwise(pl.lit("ead_ccr"))
        )
        .when(~(alpha.is_finite() & (alpha > 0)).fill_null(False))
        .then(pl.lit("alpha_applied"))
    )
    missing = _collect_sums(
        sets.select(
            "counterparty_reference", "source_netting_set_id", invalid.alias("field")
        ).drop_nulls("field")
    )
    if missing is not None:
        raise CvaNettingSetInputError(missing)
    return (
        sets.join(rw_frame, on=["cva_rw_sector", "cva_rw_rating_band"], how="left")
        .with_columns(pl.coalesce(pl.col("_cva_rw_c"), pl.lit(rw_default)).alias("_cva_rw_c"))
        .with_columns(per_ns_term)
        .group_by("counterparty_reference")
        .agg((pl.first("_cva_rw_c") * pl.col("_cva_ns_term").sum()).alias("_scva_c"))
    )


def _full_rwea(
    scva: pl.LazyFrame,
    cva_hedges: pl.LazyFrame,
    pack: ResolvedRulepack,
    rw_rows: dict[tuple[str, str], float],
    rw_default: float,
    rho: float,
    ds_ba_cva: float,
    own_funds_to_rwa: float,
    discount_rate: float,
) -> BaCvaResult:
    """RWEA_CVA = DS_BA-CVA . K_full . 12.5 with K_full = beta.K_reduced +
    (1-beta).K_hedged (PS1/26 4.5-4.10; Own Funds 4(b)).

    All portfolio sums (SCVA_c, SNH_c, HMA_c, IH) are aggregated in a single
    lazy plan and materialised once; the K_hedged / K_full arithmetic runs in
    Python on the resulting scalars.
    """
    beta = scalar_value(pack.scalar_param("cva_ba_beta"))
    index_factor = scalar_value(pack.scalar_param("cva_ba_index_diversification_factor"))
    r_hc_rows, r_hc_default = _hedge_correlation_rows(pack)

    # Common hedge metric H = RW_h . M_h . B_h . DF_h (PS1/26 4.7/4.9), only on
    # eligible hedges (PS1/26 4.5 — "eligible BA-CVA hedges").
    m_h = pl.col("cva_hedge_residual_maturity_years")
    df_h = (1.0 - (-discount_rate * m_h).exp()) / (discount_rate * m_h)
    rw_h = _hedge_rw_expr(rw_rows, rw_default)
    hedges = cva_hedges.filter(pl.col("cva_hedge_eligible")).with_columns(
        (rw_h * m_h * pl.col("cva_hedge_notional") * df_h).alias("_h_metric")
    )

    # Single-name hedges: SNH_c and HMA_c per counterparty (PS1/26 4.7/4.9).
    r_hc = _hedge_correlation_expr(r_hc_rows, r_hc_default)
    single_name = (
        hedges.filter(pl.col("cva_hedge_type") == "SINGLE_NAME")
        .with_columns(r_hc.alias("_r_hc"))
        .group_by("counterparty_reference")
        .agg(
            (pl.col("_r_hc") * pl.col("_h_metric")).sum().alias("_snh_c"),
            ((1.0 - pl.col("_r_hc") ** 2) * pl.col("_h_metric") ** 2).sum().alias("_hma_c"),
        )
    )

    # net_c = SCVA_c - SNH_c, plus HMA_c, per counterparty.
    net = (
        scva.join(single_name, on="counterparty_reference", how="left")
        .with_columns(
            (pl.col("_scva_c") - pl.coalesce(pl.col("_snh_c"), pl.lit(0.0))).alias("_net_c"),
            pl.coalesce(pl.col("_hma_c"), pl.lit(0.0)).alias("_hma_c"),
        )
        .select(
            sum_net=pl.col("_net_c").sum(),
            sum_net_sq=(pl.col("_net_c") ** 2).sum(),
            sum_hma=pl.col("_hma_c").sum(),
            sum_scva=pl.col("_scva_c").sum(),
            sum_scva_sq=(pl.col("_scva_c") ** 2).sum(),
        )
    )

    # IH = SUM_i[ (RW_i.0.70) . M_i . B_i . DF_i ] over index hedges (PS1/26 4.8).
    index_term = hedges.filter(pl.col("cva_hedge_type") == "INDEX").select(
        ih=(index_factor * pl.col("_h_metric")).sum()
    )

    # Materialise every portfolio sum in one collect.
    aggregate = _collect_sums(pl.concat([net, index_term], how="horizontal"))
    if aggregate is None:
        return BaCvaResult(None, False)

    sum_net = float(aggregate.item(0, "sum_net") or 0.0)
    sum_net_sq = float(aggregate.item(0, "sum_net_sq") or 0.0)
    sum_hma = float(aggregate.item(0, "sum_hma") or 0.0)
    sum_scva = float(aggregate.item(0, "sum_scva") or 0.0)
    sum_scva_sq = float(aggregate.item(0, "sum_scva_sq") or 0.0)
    ih = float(aggregate.item(0, "ih") or 0.0)

    # K_hedged (PS1/26 4.6) and K_reduced (PS1/26 4.2).
    hedged_systematic = (rho * sum_net - ih) ** 2
    hedged_idiosyncratic = (1.0 - rho**2) * sum_net_sq
    k_hedged = math.sqrt(hedged_systematic + hedged_idiosyncratic + sum_hma)
    systematic = (rho * sum_scva) ** 2
    idiosyncratic = (1.0 - rho**2) * sum_scva_sq
    k_reduced = math.sqrt(systematic + idiosyncratic)

    # K_full and RWEA_CVA (PS1/26 4.5; Own Funds 4(b)).
    k_full = beta * k_reduced + (1.0 - beta) * k_hedged
    capital = ds_ba_cva * k_full
    rwea = _rwea_or_none(capital * own_funds_to_rwa)
    return BaCvaResult(
        rwea=rwea,
        hedges_recognised=rwea is not None,
        capital=capital,
        k_reduced=k_reduced,
        systematic=systematic,
        idiosyncratic=idiosyncratic,
        k_hedged=k_hedged,
        hedged_systematic=hedged_systematic,
        hedged_idiosyncratic=hedged_idiosyncratic,
        misalignment=sum_hma,
        k_full=k_full,
    )


def _hedge_correlation_rows(pack: ResolvedRulepack) -> tuple[dict[str, float], float]:
    """Return the correlation-band -> r_hc map and the default r_hc (PS1/26 4.10)."""
    table = pack.decision("cva_ba_single_name_hedge_correlation")
    default = float(table.default) if table.default is not None else 0.0
    rows = {str(keys[0]): float(value) for keys, value in table.rows}
    return rows, default


def _hedge_rw_expr(rw_rows: dict[tuple[str, str], float], rw_default: float) -> pl.Expr:
    """Map (cva_hedge_rw_sector, cva_hedge_rw_rating_band) -> RW_h (PS1/26 4.4)."""
    expr = pl.lit(rw_default, dtype=pl.Float64)
    sector = pl.col("cva_hedge_rw_sector")
    band = pl.col("cva_hedge_rw_rating_band")
    for (s, b), value in rw_rows.items():
        expr = pl.when((sector == s) & (band == b)).then(pl.lit(value)).otherwise(expr)
    return expr


def _hedge_correlation_expr(rows: dict[str, float], default: float) -> pl.Expr:
    """Map cva_hedge_correlation_band -> r_hc (PS1/26 4.10)."""
    expr = pl.lit(default, dtype=pl.Float64)
    band = pl.col("cva_hedge_correlation_band")
    for key, value in rows.items():
        expr = pl.when(band == key).then(pl.lit(value)).otherwise(expr)
    return expr


def _collect_sums(plan: pl.LazyFrame) -> pl.DataFrame | None:
    """Materialise a small plan; the sole engine collect here.

    The reduced (SUM SCVA_c) and full (SUM net_c / HMA_c / IH) aggregates and the
    CC-16 uncovered-counterparty list all funnel through this one
    materialisation boundary, keeping the eager-collect surface flat. Returns
    ``None`` when the plan yields no rows (no in-scope counterparty with
    matching EAD, or no uncovered counterparty).
    """
    out = plan.collect()
    return out if out.height else None


def _rwea_or_none(value: float) -> float | None:
    """Return a strictly-positive RWEA, else ``None`` (nothing to charge)."""
    if value is None or value <= 0.0:
        return None
    return float(value)


def _has_eligible_hedge(cva_hedges: pl.LazyFrame) -> bool:
    """Whether at least one hedge row passes the eligibility filter (PS1/26 4.5).

    Mirrors the exact ``cva_hedge_eligible`` filter applied in ``_full_rwea`` so
    the full-vs-reduced discriminator is defined once. An all-ineligible frame
    collapses to the reduced path.
    """
    eligible = _collect_sums(
        cva_hedges.filter(pl.col("cva_hedge_eligible")).select(n=pl.len().cast(pl.Int64))
    )
    if eligible is None:
        return False
    return int(eligible.item(0, "n") or 0) > 0


__all__ = [
    "BaCvaResult",
    "compute_ba_cva_rwa",
    "crr_cva_not_calculated_errors",
    "uncovered_cva_counterparty_errors",
]
