"""
COREP C 07.00 / OF 07.00 — what other exposures bring to a sheet (column 0100).

Pipeline position:
    ``c07`` -> the "Total inflows" of each destination class, on the three row axes

Key responsibilities:
- The part of an IRB exposure that a Standardised protection provider covers
  (``sa_inflows``), measured on the cap of the template that reported it leaving
- The covered part of this template's own exposures (``add_sa_origin_inflows``): a
  guarantee or credit derivative arrives in the guarantor's class, a pledged life policy
  in the insurer's and a deposit with a third-party institution in that institution's

Each amount is the capped one the col 0090 outflow reports, so what leaves one sheet
arrives on another.

References:
- COREP Annex II C 07.00; PRA PS1/26 Annex II OF 07.00, cols 0090-0110
- CRR / PS1/26 Art. 200(1), Art. 232, Art. 235
"""

from __future__ import annotations

from typing import NamedTuple

import polars as pl

from rwa_calc.domain.enums import ExposureClass
from rwa_calc.reporting.corep.c07_rw_bands import RW_BAND_COL, rw_band_expr
from rwa_calc.reporting.corep.crm_substitution import irb_origin_inflows
from rwa_calc.reporting.corep.templates import C07_00_SA_SHEET_MAP
from rwa_calc.reporting.kernel import TwoBasis
from rwa_calc.reporting.kernel.bases import ORIGIN_APPROACH_SOURCE

# The two-basis discriminators (see the ``c07`` module docstring). The mechanism —
# derived boolean columns rather than ``RowPredicate`` fields, and why that is
# the only shape the post basis can DEGRADE in — lives in
# ``reporting/kernel/bases.py``, shared with C 08.01.
C07_BASIS: TwoBasis = TwoBasis("c07")

# The ``c07_bs`` labels rows 0070 / 0080 filter on, and the keys the col 0100
# inflow is split by when it lands on them.
ON_BS: str = "on"
OFF_BS: str = "off"

# The capped unfunded limb (cols 0050 + 0060 per row) that col 0100's inflow is
# measured on — see ``c07._protection_exprs``.
UNFUNDED_COL: str = "c07_prot_unfunded"

# The guarantor's exposure class (the col 0100 destination key) and the origin
# approaches whose inflow half ``crm_substitution.irb_origin_inflows`` owns.
_POST_CRM_CLASS_COL: str = "post_crm_exposure_class_guaranteed"
IRB_ORIGINS: tuple[str, ...] = ("foundation_irb", "advanced_irb", "slotting")

# The class other funded protection arrives in. Annex II col 0090: "In the case of
# collateral of a type set out in Article 200(1)(b) ... the covered part shall be
# considered as an inflow into the exposure class relating to the undertaking providing
# the life insurance" (an insurer is a corporate); an Art. 200(1)(a) deposit is held by a
# "third party institution". The covered part's exposure value and RWEA stay on the
# obligor's sheet until it is a leg of its own (P1.347).
_OFCP_PROVIDER_CLASS: dict[str, str] = {
    "life_ins_collateral_value": ExposureClass.CORPORATE.value,
    "third_party_deposit_value": ExposureClass.INSTITUTION.value,
}

# One arriving amount and the raw class it arrives in (``add_sa_origin_inflows``).
_DESTINATION: str = "c07_inflow_class"
_ARRIVING: str = "c07_inflow"


class Inflows(NamedTuple):
    """The col 0100 inflow per destination class, on the three row axes C 07.00
    decomposes it over.

    ``total`` lands on the Total row 0010; ``by_side`` on the balance-sheet rows
    0070 / 0080 (keyed by the ``c07_bs`` label those rows filter on); ``by_rw_band``
    on the section-2 risk-weight rows. Each axis re-counts the SAME money — a
    native exposure appears once in each decomposition, so a substituted-in amount
    must too.

    THE BALANCE-SHEET AXIS BECAME LOAD-BEARING WITH THE TWO-BASIS SPLIT. It was
    once correctly absent: the recorded reasoning was that C 07.00's own row sum
    ``boe_b0717`` is scoped to cols 0200/0220, "neither of which the inflow
    touches", so rows 0070/0080 imposed no constraint on col 0100. Col 0200 is
    now on the POST basis, so it DOES report the arriving legs — and it reports
    them on row 0070/0080 as well as on row 0010, because the arriving leg's own
    balance-sheet side is in the frame. Leaving those two rows' col 0150 without
    the inflow left them declaring an exposure value larger than the fully
    adjusted exposure it came from, breaching ``boe_b0556`` / ``v8726_m``
    ({c0200} <= {c0150}) on precisely the sheets the substitution reached.

    IT IS NOT ``boe_b0717`` THAT FORCES THIS, AND THE DIFFERENCE IS INSTRUCTIVE —
    two reviewers predicted that rule as the casualty, and it was MEASURED not to
    be (it passes with the split, without it, and before the two-basis change:
    6 evaluated, 5 passing; its EBA twin ``v0310_m`` likewise). Its row
    decomposition is scoped to cols 0200/0220 ONLY, and those columns read the
    arriving LEGS THEMSELVES off the post-basis frame — each carries its own
    ``c07_bs``, so rows 0070/0080 pick it up with no out-of-frame scalar at all
    and the sum foots by construction. ``boe_b0556`` breaks because it STRADDLES
    the two mechanisms: col 0200 gets the arriving legs from the frame while col
    0150 gets the arriving amount only from the ``SideContext`` scalar, which
    landed on row 0010 and the band rows but not on 0070/0080. A rule confined to
    either mechanism alone is safe; the ones to check are the ones spanning both.
    (The CCR rows in ``boe_b0717``'s list — 0090/0110/0130 — take no inflow at
    all: they key ``risk_type``, which ``_inflow_key_for`` does not recognise, and
    0130 is inert. Verified, not assumed.)
    """

    total: dict[str, float]
    by_side: dict[str, dict[str, float]]
    by_rw_band: dict[str, dict[str, float]]


def sa_inflows(results: pl.LazyFrame, cols: set[str], framework: str) -> Inflows:
    """The SA-destined substitution inflows, keyed the way C 07.00 keys sheets.

    TWO HALVES, because the inflow must be measured with the cap of the template
    that REPORTED the matching outflow and the two templates cap on different
    bases (this one nets provisions off the basis — ``_block_cap_scale`` — under
    the Art. 111(2) drawn-first deduction; the IRB basis does not):

    - IRB-origin legs guaranteed by an SA protection provider. Their outflow is
      reported on C 08.01, so ``crm_substitution.irb_origin_inflows`` measures
      them on the IRB capped carrier. This is the cross-template half, and
      dropping it was the defect that left a sovereign-guaranteed IRB corporate
      loan's covered part reported as an outflow and as an inflow nowhere.
    - SA-origin legs, added here from this template's OWN prepared frame so they
      carry THIS cap. ``_post_crm_approach_expr`` gives an SA-origin leg an SA
      destination under both of its branches, so no SA-origin leg can be missing
      from C 08.01 by being counted here.

    Keys are raw guarantor exposure classes, so the Art. 112 Table A2 merge this
    template applies to its sheet axis (specialised lending is a corporate
    sub-type under SA) is applied to them too: otherwise an inflow into an SL
    guarantor would key a sheet C 07.00 does not have.
    """
    merged: dict[str, float] = {}
    sides: dict[str, dict[str, float]] = {}
    bands: dict[str, dict[str, float]] = {}
    # The graded/slotting split is NOT read: C 07.00 has no IRB-treatment row
    # axis. The other two are — ``v0312_m`` / ``boe_b0719`` decompose row 0010
    # over the band rows and ``boe_b0717`` over rows 0070/0080, on columns the
    # inflow now reaches (col 0150 through 0110, and col 0200 through the post
    # basis). ``risk_weight`` is absent on a frame too thin to band; the router
    # then returns no split and the band rows keep their ordinary empty policy.
    band_expr = rw_band_expr(framework, cols) if "risk_weight" in cols else None
    for exposure_class, inflow in irb_origin_inflows(
        results, cols, destination="standardised", band_expr=band_expr
    ).items():
        _accumulate(merged, exposure_class, inflow.total)
        _accumulate_split(sides, exposure_class, ON_BS, inflow.on_bs)
        _accumulate_split(sides, exposure_class, OFF_BS, inflow.off_bs)
        for band, amount in inflow.by_rw_band.items():
            _accumulate_split(bands, exposure_class, band, amount)
    return Inflows(merged, sides, bands)


def add_sa_origin_inflows(inflows: Inflows, sa_df: pl.DataFrame) -> Inflows:
    """Add the SA-origin half of col 0100, off this template's own capped frame.

    ``sa_df`` is post-``_prepare``, so it carries ``UNFUNDED_COL`` — the same
    capped magnitude cols 0050/0060 report and col 0090 subtotals. Summing that
    (rather than the raw covered carrier) is what makes the inflow equal and
    opposite to the outflow when the Annex II block cap bites.

    IRB-origin rows are excluded here because ``irb_origin_inflows`` already
    counted them on the IRB cap. The exclusion is not redundant: ``c07_population``
    takes the POST-substitution book too, so an IRB-origin leg guaranteed by an SA
    provider sits in this frame and would otherwise be counted twice. So does an
    IRB-treated CCR row's SA-guaranteed part: ``c07_population`` admits it on the
    post basis only, and the origin-population and IRB-origin filters below keep it
    out of this half.

    DECLINED GUARANTEES ARE EXCLUDED TOO, and without a filter of their own:
    ``_protection_exprs`` has already zeroed ``UNFUNDED_COL`` on a leg whose
    guarantee the calculator declined, so the ``> 0`` filter below drops it. It is
    Art. 235 substitution ACTUALLY BEING APPLIED that entitles the covered part to
    the guarantor's sheet; a positive covered carrier only says protection was
    attached. Art. 193(1) bars a guarantee from raising the RWEA and Art. 193(3)
    makes amending the calculation an election, so the SA calculator DECLINES a
    guarantee whose guarantor weight does not beat the obligor's
    (``is_guarantee_beneficial=False``) and leaves the RWA on the borrower basis.
    Booking that as an inflow moved the covered part onto the guarantor's sheet
    banded — via ``c07_rw_band`` — at the BORROWER's own risk weight, reproduced
    as a full 10,000,000 phantom inflow onto ``central_govt_central_bank`` at
    100%. Sharing the carrier with the col 0090 outflow is what keeps both sides
    off the SAME decision, so a declined guarantee can neither leave nor arrive.

    OTHER FUNDED PROTECTION ARRIVES TOO (``_OFCP_PROVIDER_CLASS``), on the leg's own
    balance-sheet side and risk-weight band. Until 2026-12-22 it only left: a 400,000
    policy on a 1,000,000 loan was a 400,000 outflow and no inflow.
    """
    cols = set(sa_df.columns)
    if C07_BASIS.pop_origin not in cols:
        return inflows
    # The ORIGIN population only: this half speaks for legs whose OUTFLOW this
    # template reported, and only an origin-basis leg has one here. Post-basis-
    # only legs are IRB-origin by construction (they are in the post population
    # and not the origin one), so they arrive from ``irb_origin_inflows`` already
    # measured on the IRB cap — counting them again would create money.
    origin = sa_df.filter(pl.col(C07_BASIS.pop_origin))
    if ORIGIN_APPROACH_SOURCE in cols:
        origin = origin.filter(~pl.col(ORIGIN_APPROACH_SOURCE).is_in(list(IRB_ORIGINS)))
    routes = [
        (f"c07_prot_{carrier}", pl.lit(provider_class))
        for carrier, provider_class in _OFCP_PROVIDER_CLASS.items()
    ]
    if _POST_CRM_CLASS_COL in cols:
        routes.append((UNFUNDED_COL, pl.col(_POST_CRM_CLASS_COL)))
    arrivals = [
        origin.with_columns(destination.alias(_DESTINATION), pl.col(amount).alias(_ARRIVING))
        for amount, destination in routes
        if amount in cols
    ]
    if not arrivals:
        return inflows
    frame = pl.concat(arrivals).filter((pl.col(_ARRIVING) > 0) & pl.col(_DESTINATION).is_not_null())
    grouped = frame.group_by(_DESTINATION).agg(pl.col(_ARRIVING).sum())
    merged = dict(inflows.total)
    for row in grouped.iter_rows(named=True):
        _accumulate(merged, row[_DESTINATION], float(row[_ARRIVING]))
    # The two split axes, each a group_by on the SAME frame. A leg the frame
    # cannot place on a balance-sheet side (null ``c07_bs``) joins the ON side,
    # matching ``crm_substitution._off_bs``'s convention — that is what keeps
    # on + off == total, and therefore keeps ``boe_b0717`` footing.
    merged_sides = _add_split(inflows.by_side, frame, _side_label(cols))
    merged_bands = _add_split(
        inflows.by_rw_band, frame, pl.col(RW_BAND_COL) if RW_BAND_COL in cols else None
    )
    return Inflows(merged, merged_sides, merged_bands)


def _side_label(cols: set[str]) -> pl.Expr:
    """The ``c07_bs`` label rows 0070/0080 filter on, defaulting to the ON side."""
    if "c07_bs" not in cols:
        return pl.lit(ON_BS)
    return pl.when(pl.col("c07_bs") == OFF_BS).then(pl.lit(OFF_BS)).otherwise(pl.lit(ON_BS))


def _add_split(
    existing: dict[str, dict[str, float]], frame: pl.DataFrame, label: pl.Expr | None
) -> dict[str, dict[str, float]]:
    """Accumulate one inflow split axis over the SA-origin frame into a copy of
    ``existing`` (the cross-template half). ``None`` label = axis unavailable on
    this frame; its rows then keep their ordinary empty policy."""
    merged = {key: dict(value) for key, value in existing.items()}
    if label is None:
        return merged
    grouped = (
        frame.with_columns(label.alias("_axis"))
        .group_by(_DESTINATION, "_axis")
        .agg(pl.col(_ARRIVING).sum())
    )
    for row in grouped.iter_rows(named=True):
        _accumulate_split(merged, row[_DESTINATION], row["_axis"], float(row[_ARRIVING]))
    return merged


def _accumulate_split(
    split: dict[str, dict[str, float]], exposure_class: str, axis: str, amount: float
) -> None:
    """Add one destination-class/axis amount under this template's sheet key."""
    per_class = split.setdefault(_art112_sheet_key(exposure_class), {})
    per_class[axis] = per_class.get(axis, 0.0) + amount


def _accumulate(merged: dict[str, float], exposure_class: str, amount: float) -> None:
    """Add one destination-class amount under this template's sheet key."""
    key = _art112_sheet_key(exposure_class)
    merged[key] = merged.get(key, 0.0) + amount


def _art112_sheet_key(exposure_class: str) -> str:
    """A raw guarantor class as this template's Art. 112(1) sheet key — the same
    ``C07_00_SA_SHEET_MAP`` the axis applies (``art112_sheet_key_expr``), so an
    inflow into a guarantor cannot key a sheet C 07.00 does not have. An
    unmapped class passes through rather than vanishing."""
    return C07_00_SA_SHEET_MAP.get(exposure_class, exposure_class)
