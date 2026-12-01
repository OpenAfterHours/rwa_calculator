"""
Shared CR4/CR5 population and balance-sheet scope for the SA disclosure.

Pipeline position:
    sealed aggregator-exit ledger -> sa_credit_risk_population()
        -> {build_cr4_spec, build_cr5_spec}.execute() -> CR4 / CR5 DataFrame

CR4 and CR5 are the Pillar 3 standardised-approach CREDIT-risk disclosures
(CRR Art. 444(e)). They cover the SA credit-risk book EXCLUDING counterparty
credit risk and settlement risk — both are disclosed in the CCR-series
templates (CCR1-CCR8, Art. 439) / the settlement-risk own-funds line and are
NOT part of the CR4/CR5 population. This is the deliberate mirror-image of
COREP C 07.00, which INCLUDES CCR by ``risk_type`` (Annex II rows 0090-0130):
each template owns its own recorded basis, and a shared risk-type constant is
how one template's scope would leak into another
(docs/plans/c07-ccr-derivatives.md §4 D4) — so this scope stays LOCAL to the
Pillar 3 SA templates and must NOT be reused by C 07.00.

Two symmetric jobs, one discriminator (``exposure_type``), so that every CR4
row computes every column over the SAME population (and CR5 likewise):

- EXCLUDE the non-credit-risk synthetic legs entirely (all columns — class
  rows, RW bands, totals, RWEA): SA-CCR derivative netting sets and FCCM SFT
  rows (both ``ccr_netting_set``), CCP default-fund contributions
  (``ccr_default_fund``, Art. 307-309) and settlement failed trades
  (``ccr_failed_trade``, Art. 378-380). Under CRR these carry
  ``approach_applied == "standardised"`` and so passed the CR4/CR5 origin
  filter — they leaked into the class-total / RWEA columns while being absent
  from the on/off-balance-sheet split columns (which key the sealed
  ``reporting_on_balance_sheet``, null for these types), so the template did
  not internally reconcile. Under Basel 3.1 the CCR legs already carry the
  ``standardised_ccr`` output-floor relabel and never reach the population;
  this exposure_type filter makes the exclusion regime-independent (and is a
  no-op there).

- CLASSIFY the genuine credit-risk commitment leg the sealed discriminator
  leaves null: the synthetic ``facility_undrawn`` undrawn-headroom row is an
  off-balance-sheet commitment (CRR Art. 111 / PS1/26 Art. 111 Table A1), so
  its gross feeds CR4 col b / CR5 col bb and its post-CCF EAD feeds cols c/d.
  The sealed ``reporting_on_balance_sheet`` contract keeps it null ("belongs
  to neither side; must NOT be filled to a side") because that column is also
  read by templates (CR6/CR10) that make their own scope decisions; CR4/CR5
  patch it locally to off-balance-sheet so it lands on exactly one side here.

References:
- CRR Art. 444(e) (SA credit-risk disclosure); Art. 439 (CCR1-CCR8 CCR
  disclosures); Art. 378-380 (settlement risk); Art. 307-309 (CCP
  default-fund contributions); Art. 111 (SA off-balance-sheet CCF items)
- COREP Annex II C 07.00 (the CCR-INCLUSIVE COREP counterpart)
- docs/plans/phase7-declarative-reporting.md §6 (decision F3)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.cellspec import RowPredicate
from rwa_calc.reporting.corep.re_limbs import re_limb_exprs
from rwa_calc.reporting.corep.templates import EQUITY_IRB_METHODS
from rwa_calc.reporting.kernel.bases import substituted_leg

if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

# exposure_type values whose EAD/RWA is NOT a Part Three, Title II, Chapter 2
# SA credit-risk requirement, so they leave the CR4/CR5 population entirely
# (disclosed instead in CCR1-CCR8 / the settlement-risk line). Kept LOCAL to
# the Pillar 3 SA templates — see the module docstring: reusing this in
# C 07.00 would wrongly strip the CCR rows Annex II requires there.
_EXCLUDED_EXPOSURE_TYPES: tuple[str, ...] = (
    "ccr_netting_set",  # SA-CCR derivatives (CCR_DERIVATIVE) + FCCM SFTs (CCR_SFT)
    "ccr_default_fund",  # CCP default-fund contributions (Art. 307-309)
    "ccr_failed_trade",  # settlement failed trades (Art. 378-380)
)


def sa_credit_risk_population(
    results: pl.LazyFrame, cols: AbstractSet[str], framework: str
) -> pl.LazyFrame:
    """Narrow the sealed ledger to the CR4/CR5 SA credit-risk population.

    Drops the non-credit-risk synthetic legs (CCR + settlement) and reclassifies
    the ``facility_undrawn`` commitment leg to off-balance-sheet, so CR4 and CR5
    compute every column over the SAME population.

    Presence-tolerant: with no ``exposure_type`` carrier (a synthetic unit frame
    that omits it) the frame is returned unchanged — the sealed ledger always
    carries it. A null ``exposure_type`` is never excluded (only an explicit
    match against the non-credit-risk set removes a row).
    """
    if framework == "BASEL_3_1":
        if {"reporting_approach_origin", "equity_method"} <= cols:
            is_irb_equity = (pl.col("reporting_approach_origin") == "equity") & pl.col(
                "equity_method"
            ).is_in(EQUITY_IRB_METHODS)
            results = results.filter(~is_irb_equity.fill_null(False))
        results = _net_of_specific_adjustments(results, cols)
        results = _with_property_rows(results, cols)
    if "exposure_type" not in cols:
        return results
    exposure_type = pl.col("exposure_type")
    is_excluded = exposure_type.is_in(_EXCLUDED_EXPOSURE_TYPES).fill_null(value=False)
    results = results.filter(~is_excluded)
    if "reporting_on_balance_sheet" not in cols:
        return results
    return results.with_columns(
        pl.when(exposure_type == "facility_undrawn")
        .then(pl.lit(value=False))
        .otherwise(pl.col("reporting_on_balance_sheet"))
        .alias("reporting_on_balance_sheet")
    )


def property_membership(classes: tuple[str, ...], *, origin: bool = False) -> RowPredicate:
    """Include residuals whose mortgage class is certain but whose property type is unknown."""
    classified = RowPredicate(classes_origin=classes) if origin else RowPredicate(classes=classes)
    flag = "ukb_untyped_property_origin" if origin else "ukb_untyped_property_post"
    return RowPredicate(any_of=(classified, RowPredicate(equals=((flag, True),))))


def _net_of_specific_adjustments(results: pl.LazyFrame, cols: AbstractSet[str]) -> pl.LazyFrame:
    """Annex XX: the pre-CRM/CF amounts are after the specific adjustment.

    Use the actual, capped deduction. The original drawn/nominal breakdown
    supplies the split between sides; the deduction on the sealed leg already
    includes any guarantee or property allocation.
    """
    required = {
        "reporting_gross_on_bs",
        "reporting_gross_off_bs",
        "provision_deducted",
        "provision_on_drawn",
        "provision_on_nominal",
    }
    if not required <= cols:
        return results
    original = pl.sum_horizontal("provision_on_drawn", "provision_on_nominal")
    deducted = pl.coalesce("provision_deducted", pl.lit(0.0))
    return results.with_columns(
        (
            pl.col(gross)
            - pl.when(original > 0).then(deducted * pl.col(side) / original).otherwise(0.0)
        )
        .clip(lower_bound=0.0)
        .alias(gross)
        for gross, side in (
            ("reporting_gross_on_bs", "provision_on_drawn"),
            ("reporting_gross_off_bs", "provision_on_nominal"),
        )
    )


def _with_property_rows(results: pl.LazyFrame, cols: AbstractSet[str]) -> pl.LazyFrame:
    """Assign the Annex XX property categories and retain the property class of a residual.

    The engine prices a physical residual at its counterparty weight under Art.
    124L. Both parts of a regulatory mortgage are disclosed in the same Art. 112
    class. A guaranteed part still reports against the guarantor after substitution.
    For mixed security Art. 124(4) apportions the loan by the two property values.
    """
    limbs = re_limb_exprs(set(cols), prefix="ukb")
    if limbs:
        results = results.with_columns(limbs)
    classified = {"re_split_role", "reporting_class_origin", "reporting_class"} <= cols
    valued = {"re_split_residential_value", "re_split_commercial_value"} <= cols
    if classified and limbs and valued:
        results = _physical_property_parts(results, cols)
    elif classified:
        # An older ledger can identify a physical residual even when it did
        # not record a property type or value. Preserve only that known class.
        residual = pl.col("re_split_role") == "residual"
        substituted = substituted_leg(set(cols))
        post = residual if substituted is None else residual & ~substituted
        results = results.with_columns(
            residual.alias("ukb_untyped_property_origin"),
            post.alias("ukb_untyped_property_post"),
            pl.when(residual)
            .then(pl.lit(None, dtype=pl.String))
            .otherwise(pl.col("reporting_class_origin"))
            .alias("reporting_class_origin"),
            pl.when(post)
            .then(pl.lit(None, dtype=pl.String))
            .otherwise(pl.col("reporting_class"))
            .alias("reporting_class"),
        )
    if not limbs:
        return results
    evidence = [
        name for name in ("materially_dependent_on_property", "has_income_cover") if name in cols
    ]
    dependent = pl.coalesce(evidence) if evidence else pl.lit(None, dtype=pl.Boolean)
    side = pl.col("ukb_re_property")
    return results.with_columns(
        pl.when(pl.col("ukb_re_limb") == "adc")
        .then(pl.lit("9e"))
        .when((side == "residential") & ~dependent)
        .then(pl.lit("9a"))
        .when((side == "residential") & dependent)
        .then(pl.lit("9b"))
        .when((side == "commercial") & ~dependent)
        .then(pl.lit("9c"))
        .when((side == "commercial") & dependent)
        .then(pl.lit("9d"))
        .alias("ukb_re_subrow")
    )


def _physical_property_parts(results: pl.LazyFrame, cols: AbstractSet[str]) -> pl.LazyFrame:
    """Preserve the 124F/H class and component on the counterparty-weighted residual."""
    residential = pl.coalesce("re_split_residential_value", pl.lit(0.0))
    commercial = pl.coalesce("re_split_commercial_value", pl.lit(0.0))
    residual = (pl.col("re_split_role") == "residual") & ((residential + commercial) > 0)
    mixed = residual & (residential > 0) & (commercial > 0)
    results = results.with_columns(
        pl.when(mixed).then(pl.lit([True, False])).otherwise(pl.lit([True])).alias("_ukb_first")
    ).explode("_ukb_first")
    first = pl.col("_ukb_first")
    rre = (residential > 0) & first
    share = (
        pl.when(mixed)
        .then(pl.when(first).then(residential).otherwise(commercial) / (residential + commercial))
        .otherwise(1.0)
    )
    cls = pl.when(rre).then(pl.lit("residential_mortgage")).otherwise(pl.lit("commercial_mortgage"))
    guaranteed = substituted_leg(set(cols))
    post = residual if guaranteed is None else residual & ~guaranteed
    amounts = ("reporting_ead", "reporting_gross_on_bs", "reporting_gross_off_bs", "rwa_final")
    return results.with_columns(
        *[(pl.col(name) * share).alias(name) for name in amounts if name in cols],
        pl.when(residual)
        .then(cls)
        .otherwise(pl.col("reporting_class_origin"))
        .alias("reporting_class_origin"),
        pl.when(post).then(cls).otherwise(pl.col("reporting_class")).alias("reporting_class"),
        pl.when(residual)
        .then(pl.when(rre).then(pl.lit("residential")).otherwise(pl.lit("commercial")))
        .otherwise(pl.col("ukb_re_property"))
        .alias("ukb_re_property"),
        pl.when(residual)
        .then(pl.lit("regulatory"))
        .otherwise(pl.col("ukb_re_limb"))
        .alias("ukb_re_limb"),
    ).drop("_ukb_first")
