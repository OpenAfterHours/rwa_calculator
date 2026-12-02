"""
P1.492 — a guaranteed real-estate loan is split once, against the property it has.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor (guarantee split)
        -> RealEstateSplitter -> SA guarantee substitution (whole-loan benefit test,
        redistribution) -> OutputAggregator

What this pins: the CRM guarantee split has already divided a guaranteed parent
into legs (one per guarantor plus the uncovered ``__REM`` remainder) when the RE
splitter runs. Every leg inherits the parent's property value, and the splitter
used to size each leg's property-secured part against that WHOLE value, as if each
leg alone were secured by the full property. The property's cover was counted once
per leg, so the loan's preferentially weighted part exceeded the property cap. Now
each leg takes its share of the property value in proportion to its exposure value,
so every leg carries the parent's secured fraction and the legs' secured parts sum
to what the whole loan receives (``engine/re_split/splitter.py``,
``_annotate_with_components``).

The rule (read from the text):
- CRR Art. 124(1): "The part of an exposure that is treated as fully secured by
  immovable property shall not be greater than the pledged amount of the market
  value ... of the immovable property in question." Art. 125(2)(d): "the part of
  the loan to which the 35 % risk weight is assigned does not exceed 80 % of the
  market value of the property in question".
- PS1/26 Art. 124F(1): "(a) the part of the exposure up to 55% of the value of the
  property shall be assigned a risk weight of 20%; and (b) the risk weight of the
  counterparty shall be applied to the residual part of the exposure".
- CRR / PS1/26 Art. 235(1): the guarantee divides the EXPOSURE into a covered and an
  uncovered part; PS1/26 Art. 235(1)(b) "rn = the risk weight of the exposure
  calculated as if there were no unfunded credit protection". A guarantee leg is a
  slice of that one exposure, not a second exposure with its own claim on the
  property.
- CRR Art. 193(1): "No exposure in respect of which an institution obtains credit
  risk mitigation shall produce a higher risk-weighted exposure amount ... than an
  otherwise identical exposure in respect of which an institution has no credit
  risk mitigation." (PS1/26 CRM (CRR) Part Art. 193(1) is left blank; under Basel
  3.1 the no-higher property is the engine's, held by the Art. 193(2A) decline.)

Shape (one bundle, one pipeline run per regime with guarantees and one without,
reporting date 2027-02-01). Every parent is a 1,000,000 GBP loan secured on
residential property worth 625,000; the property is qualifying (``is_qualifying_re``
True) except on ``NQ50`` and ``NQ20``, where it is attested not to be. Obligors:
``CP_RE5`` corporate CQS 5 (150%), ``CP_SA`` unrated corporate (100%), ``CP_C2``
corporate CQS 2 (50%), ``CP_L1`` corporate CQS 1 (20%) (CRR / PS1/26 Art. 122),
``CP_SOV`` the UK central government, CQS 1 (0%, Art. 114). Guarantors:
``CP_GC`` corporate CQS 1 (20%), ``CP_GA`` CQS 2 (50%), ``CP_G3`` CQS 3 (CRR 100%,
Basel 3.1 75%), ``CP_G4`` CQS 4 (100%); ``CP_GB`` and
``CP_GD`` are unrated corporates, not eligible protection providers (Art. 201), so
their guarantees are always declined.

The whole loan's split: CRR Art. 125 secures 80% x 625,000 = 500,000 at 35% and
leaves 500,000 at the obligor's weight; PS1/26 Art. 124F secures 55% x 625,000 =
343,750 at 20% and leaves 656,250. So the whole-loan rn is, for the 150% obligor,
CRR (175,000 + 750,000) / E = 92.5% and Basel 3.1 (68,750 + 984,375) / E =
105.3125%; for the 100% obligor 67.5% / 72.5%; for the 20% obligor 27.5% / 20%;
for the 0% sovereign 17.5% / 6.875%.
The Art. 235 figure is ``Eg x rg + En x rn`` with ``Eg`` the recognised cover and
``En = E - Eg``, the declined cover staying in ``En``.

Hand-calculation, per parent (before the fix -> the Art. 235 figure, CRR / Basel 3.1):
- ``U`` (no guarantee, the control): 925,000 / 1,053,125, unchanged.
- ``D400`` ``CP_RE5``, ``CP_GB`` 400,000 (declined): 465,000 -> 925,000 /
  606,250 -> 1,053,125. Before, the 400,000 guarantor leg was secured in full
  (400,000 <= 500,000 / 343,750 of it) and the 600,000 remainder leg took a whole
  500,000 / 343,750 again: the declined guarantee roughly halved the CRR RWEA.
- ``D2`` ``CP_RE5``, ``CP_GB`` 300,000 + ``CP_GD`` 200,000 (both declined): the
  unprotected 925,000 / 1,053,125. Before, three legs each claimed the property:
  CRR secured the whole 1,000,000 at 35%, 350,000; Basel 3.1 843,750 at 20% and
  156,250 at 150%, 403,125.
- ``D400_100`` ``CP_SA``, ``CP_GB`` 400,000: 415,000 -> 675,000 / 450,000 -> 725,000.
- ``L1`` ``CP_L1``, ``CP_GB`` 400,000: CRR 335,000 -> 275,000, REDUCING (the CRR
  qualifying-property limb). The 20% obligor's secured part takes 35%, more than
  its own weight, so a secured part counted twice raised the RWEA ABOVE the
  unprotected 275,000 — an Art. 193(1) breach. Basel 3.1 secures at 20% = the
  residual's weight: 200,000 either way.
- ``SOV`` ``CP_SOV``, ``CP_GB`` 400,000: CRR 315,000 -> 175,000 and Basel 3.1
  137,500 -> 68,750, REDUCING in BOTH regimes. The secured part's weight (CRR 35%,
  PS1/26 Art. 124F(1)(a) 20%) is above the sovereign's own 0%, so a secured part
  counted twice raised the RWEA above the unprotected figure in each regime: the
  400,000 leg was secured 400,000 / 343,750 and the 600,000 remainder leg
  500,000 / 343,750 again. Under Basel 3.1 this is the one shape that reddens the
  no-higher invariant; any obligor weighted below 20% reaches it.
  The absolute figures (CRR 175,000, Basel 3.1 68,750, and the unprotected control
  they equal) depend on a pre-existing classification reading this item does not
  touch: a loan to a 0%-weighted central government that is secured on property is
  RE-split at all, so its secured part takes 35% / 20% and the "unprotected" figure
  is above the sovereign's own 0%. If that reading is changed (the loan kept whole
  at 0%), these absolutes move to 0 and this row is NOT a guard against that fix;
  the two invariants below still hold. OWNER: P1.518 (premise audit first:
  PS1/26 Art. 112(2) Table A2 may make the Basel 3.1 split the literal rule).
- ``NQ50`` ``CP_C2`` (CQS 2, 50%), ``CP_GB`` 400,000, property attested
  non-qualifying: CRR 1,000,000 -> 812,500, REDUCING. CRR Art. 124(1) weights the
  part "fully secured by mortgage on immovable property" at 100% where the Art. 125
  conditions are not met, and caps it at "the pledged amount of the market value":
  the whole loan secures 625,000 at 100% and leaves 375,000 at 50%. Before the fix
  each leg claimed up to 625,000, so the whole 1,000,000 took 100%, above the
  unprotected figure (CRR Art. 193(1)). Basel 3.1: 500,000 before and after.
- ``NQ20`` the same on ``CP_L1`` (CQS 1, 20%): CRR 1,000,000 -> 700,000 (625,000 x
  100% + 375,000 x 20%), REDUCING; Basel 3.1 200,000 before and after. Under CRR
  every obligor weighted below 100% is on this limb.
  The Basel 3.1 absolutes of both ``NQ`` rows depend on P5.13 (a39fa89d): a
  non-qualifying real-estate loan now takes the obligor's own unsecured weight on
  both parts, so the over-count has no effect. Before P5.13 the secured part took
  100% and the fix also LOWERED these rows (``NQ50`` 843,750 -> 671,875, ``NQ20``
  750,000 -> 475,000).
- ``G3_GB`` ``CP_RE5``, ``CP_G3`` 3,000,000 + ``CP_GB`` 1,000,000: CRR 637,500 ->
  925,000 (100% is not below rn 92.5%: every guarantee declined); Basel 3.1 728,125
  -> 750,000 (75% < 105.3125%: ``CP_G3`` absorbs ``CP_GB``'s share, 1,000,000 x 75%).
- ``GC_GB`` ``CP_RE5``, ``CP_GC`` 600,000 + ``CP_GB`` 800,000: CRR 342,142.86 ->
  490,000 (600,000 x 20% + 400,000 x 92.5%); Basel 3.1 451,875 -> 541,250
  (120,000 + 400,000 x 105.3125%).
- ``GC_GB_100`` the same on ``CP_SA``: CRR 306,428.57 -> 390,000 (120,000 + 400,000
  x 67.5%); Basel 3.1 355,000 -> 410,000 (120,000 + 400,000 x 72.5%).
- ``S5`` ``CP_RE5``, ``CP_GC`` 400,000 (recognised below E): CRR 405,000 ->
  635,000 (400,000 x 20% + 600,000 x 92.5%); Basel 3.1 533,125 -> 711,875
  (80,000 + 600,000 x 105.3125%). The CRR figure rests on the owner's 2026-11-30
  whole-loan reading — the covered amount sits in the RE parts in proportion to
  their sizes — and is the one CRR-reading-dependent limb. The figure before the
  fix (500,000 x 35% + 100,000 x 150% + 400,000 x 20%) is what a reading putting
  the cover on the unsecured part first would give.
- ``GA400`` ``CP_RE5``, ``CP_GA`` 400,000: CRR 465,000 -> 755,000 (before, the
  over-secured legs gave an rn of 46.5%, below 50%, so the guarantee was declined;
  the true rn 92.5% recognises it: 200,000 + 555,000); Basel 3.1 653,125 ->
  831,875 (200,000 + 600,000 x 105.3125%). Both figures are on the CRR CRM spec page.
- ``EQ`` ``CP_RE5``, ``CP_G4`` 1,000,000 = E: the guarantor leg is the whole
  exposure and the remainder leg is empty, so nothing moves: CRR 925,000 (declined),
  Basel 3.1 1,000,000 (recognised). Before the fix the empty remainder leg also
  raised RE002, "zero effective secured cap", which describes nothing on a leg that
  has no exposure.

References:
- CRR Art. 124(1), 125(2)(d), 193(1), 235(1); PS1/26 Art. 124F(1), 124L, 193(2A),
  235(1)(a)-(c)
- CRR / PS1/26 Art. 114 (central governments), Art. 122 (corporate risk weights),
  Art. 201 (eligible providers); CRR Art. 124(1) (property not meeting Art. 125)
- docs/specifications/crr/credit-risk-mitigation.md (Several Guarantors, Some Declined)
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.contracts.errors import ERROR_RE_ZERO_EFFECTIVE_CAP, CalculationError
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COLLATERAL_SCHEMA,
    COUNTERPARTY_SCHEMA,
    GUARANTEE_SCHEMA,
    LOAN_SCHEMA,
    RATINGS_SCHEMA,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.raw_bundle import make_raw_bundle

_REPORTING_DATE = date(2027, 2, 1)
_VALUE_DATE = date(2027, 1, 1)
_MATURITY_DATE = date(2030, 1, 1)
_AMOUNT = 1_000_000.0
_PROPERTY_VALUE = 625_000.0
_REGIMES = ("crr", "b31")

#: (counterparty, CQS). ``CP_SA``, ``CP_GB`` and ``CP_GD`` have no rating row.
_RATED: tuple[tuple[str, int], ...] = (
    ("CP_RE5", 5),
    ("CP_L1", 1),
    ("CP_C2", 2),
    ("CP_SOV", 1),
    ("CP_GC", 1),
    ("CP_GA", 2),
    ("CP_G3", 3),
    ("CP_G4", 4),
)
_COUNTERPARTIES = (
    "CP_RE5", "CP_SA", "CP_L1", "CP_C2", "CP_SOV", "CP_GC", "CP_GA", "CP_G3", "CP_G4", "CP_GB",
    "CP_GD",
)  # fmt: skip
#: Counterparty -> entity type where it is not a corporate.
_ENTITY_TYPES = {"CP_SOV": "sovereign"}

#: Loan -> borrower.
_PARENTS: dict[str, str] = {
    "U": "CP_RE5",
    "D400": "CP_RE5",
    "D2": "CP_RE5",
    "D400_100": "CP_SA",
    "L1": "CP_L1",
    "SOV": "CP_SOV",
    "NQ50": "CP_C2",
    "NQ20": "CP_L1",
    "G3_GB": "CP_RE5",
    "GC_GB": "CP_RE5",
    "GC_GB_100": "CP_SA",
    "S5": "CP_RE5",
    "GA400": "CP_RE5",
    "EQ": "CP_RE5",
}

#: (beneficiary, guarantor, amount covered).
_GUARANTEES: tuple[tuple[str, str, float], ...] = (
    ("D400", "CP_GB", 400_000.0),
    ("D2", "CP_GB", 300_000.0),
    ("D2", "CP_GD", 200_000.0),
    ("D400_100", "CP_GB", 400_000.0),
    ("L1", "CP_GB", 400_000.0),
    ("SOV", "CP_GB", 400_000.0),
    ("NQ50", "CP_GB", 400_000.0),
    ("NQ20", "CP_GB", 400_000.0),
    ("G3_GB", "CP_G3", 3_000_000.0),
    ("G3_GB", "CP_GB", 1_000_000.0),
    ("GC_GB", "CP_GC", 600_000.0),
    ("GC_GB", "CP_GB", 800_000.0),
    ("GC_GB_100", "CP_GC", 600_000.0),
    ("GC_GB_100", "CP_GB", 800_000.0),
    ("S5", "CP_GC", 400_000.0),
    ("GA400", "CP_GA", 400_000.0),
    ("EQ", "CP_G4", 1_000_000.0),
)
_GUARANTEED = tuple(dict.fromkeys(beneficiary for beneficiary, _, _ in _GUARANTEES))
#: Parents every guarantee of which is declined in both regimes (Art. 201).
_ALL_DECLINED = ("D400", "D2", "D400_100", "L1", "SOV", "NQ50", "NQ20")
#: Parents whose property is attested NOT to meet the CRR Art. 125(2) conditions
#: (``is_qualifying_re=False``): CRR Art. 124(1) secures them up to 100% of the
#: market value, at 100%.
_NON_QUALIFYING = frozenset({"NQ50", "NQ20"})
#: Parents split into two or more legs that each have exposure value: the shape
#: the defect needs (a guarantor leg that is the whole exposure is split right).
_MULTI_LEG = (
    "D400", "D2", "D400_100", "L1", "SOV", "NQ50", "NQ20", "GC_GB", "GC_GB_100", "G3_GB", "S5",
    "GA400",
)  # fmt: skip

#: The Art. 235 whole-loan figure per parent (module docstring).
_EXPECTED_RWEA: dict[str, dict[str, float]] = {
    "U": {"crr": 925_000.0, "b31": 1_053_125.0},
    "D400": {"crr": 925_000.0, "b31": 1_053_125.0},
    "D2": {"crr": 925_000.0, "b31": 1_053_125.0},
    "D400_100": {"crr": 675_000.0, "b31": 725_000.0},
    "L1": {"crr": 275_000.0, "b31": 200_000.0},
    "SOV": {"crr": 175_000.0, "b31": 68_750.0},
    "NQ50": {"crr": 812_500.0, "b31": 500_000.0},
    "NQ20": {"crr": 700_000.0, "b31": 200_000.0},
    "G3_GB": {"crr": 925_000.0, "b31": 750_000.0},
    "GC_GB": {"crr": 490_000.0, "b31": 541_250.0},
    "GC_GB_100": {"crr": 390_000.0, "b31": 410_000.0},
    "S5": {"crr": 635_000.0, "b31": 711_875.0},
    "GA400": {"crr": 755_000.0, "b31": 831_875.0},
    "EQ": {"crr": 925_000.0, "b31": 1_000_000.0},
}
#: The whole loan's property-secured part: CRR Art. 125(2)(d) 80% and PS1/26
#: Art. 124F(1)(a) 55% of the property value.
_WHOLE_LOAN_SECURED = {"crr": 500_000.0, "b31": 343_750.0}
#: CRR Art. 124(1) for a property attested not to meet Art. 125: up to the whole
#: market value, 625,000. Basel Art. 124J assigns the non-qualifying whole loan its obligor weight.
_NON_QUALIFYING_SECURED = {"crr": _PROPERTY_VALUE, "b31": _AMOUNT}


def _frame(rows: list[dict], schema: dict) -> pl.LazyFrame:
    return pl.DataFrame(rows, schema=dtypes_of(schema)).lazy()


def _build_bundle(*, with_guarantees: bool = True) -> RawDataBundle:
    """The parents above, with (or, for the unprotected control, without) guarantees."""
    counterparties = [
        {
            "counterparty_reference": ref,
            "counterparty_name": ref,
            "entity_type": _ENTITY_TYPES.get(ref, "corporate"),
            "country_code": "GB",
            "annual_revenue": 600_000_000.0,
            "total_assets": 500_000_000.0,
            "default_status": False,
            "apply_fi_scalar": False,
        }
        for ref in _COUNTERPARTIES
    ]
    ratings = [
        {
            "rating_reference": f"RTG_{ref}",
            "counterparty_reference": ref,
            "rating_type": "external",
            "rating_agency": "S&P",
            "rating_value": "A",
            "cqs": cqs,
            "rating_date": date(2027, 1, 2),
            "is_solicited": True,
        }
        for ref, cqs in _RATED
    ]
    loans = [
        {
            "loan_reference": ref,
            "counterparty_reference": borrower,
            "currency": "GBP",
            "value_date": _VALUE_DATE,
            "maturity_date": _MATURITY_DATE,
            "drawn_amount": _AMOUNT,
            "interest": 0.0,
            "seniority": "senior",
        }
        for ref, borrower in _PARENTS.items()
    ]
    guarantees = [
        {
            "guarantee_reference": f"GTE_{beneficiary}_{guarantor}",
            "guarantee_type": "corporate_guarantee",
            "guarantor": guarantor,
            "currency": "GBP",
            "maturity_date": _MATURITY_DATE,
            "amount_covered": amount,
            "beneficiary_type": "loan",
            "beneficiary_reference": beneficiary,
        }
        for beneficiary, guarantor, amount in _GUARANTEES
    ]
    collateral = [
        {
            "collateral_reference": f"COLL_{ref}",
            "collateral_type": "real_estate",
            "currency": "GBP",
            "market_value": _PROPERTY_VALUE,
            "nominal_value": _PROPERTY_VALUE,
            "beneficiary_type": "loan",
            "beneficiary_reference": ref,
            "property_type": "residential",
            "is_income_producing": False,
            "is_adc": False,
            "is_qualifying_re": ref not in _NON_QUALIFYING,
            "valuation_date": _VALUE_DATE,
        }
        for ref in _PARENTS
    ]
    optional: dict[str, pl.LazyFrame] = {}
    if with_guarantees:
        optional["guarantees"] = _frame(guarantees, GUARANTEE_SCHEMA)
    return make_raw_bundle(
        loans=_frame(loans, LOAN_SCHEMA),
        counterparties=_frame(counterparties, COUNTERPARTY_SCHEMA),
        ratings=_frame(ratings, RATINGS_SCHEMA),
        collateral=_frame(collateral, COLLATERAL_SCHEMA),
        **optional,
    )


def _config(regime: str) -> CalculationConfig:
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=_REPORTING_DATE, permission_mode=PermissionMode.STANDARDISED
        )
    return CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE, permission_mode=PermissionMode.STANDARDISED
    )


class _Run:
    """One regime's guaranteed and unprotected results, and the guaranteed run's errors."""

    def __init__(
        self, results: pl.DataFrame, unprotected: pl.DataFrame, errors: list[CalculationError]
    ) -> None:
        self.results = results
        self.unprotected = unprotected
        self.errors = errors


@pytest.fixture(scope="module")
def runs() -> Iterator[dict[str, _Run]]:
    """Per regime: the guaranteed run and the unprotected control run."""
    out: dict[str, _Run] = {}
    for regime in _REGIMES:
        guaranteed = PipelineOrchestrator().run_with_data(_build_bundle(), _config(regime))
        control = PipelineOrchestrator().run_with_data(
            _build_bundle(with_guarantees=False), _config(regime)
        )
        assert guaranteed.results is not None and control.results is not None
        out[regime] = _Run(
            guaranteed.results.collect(), control.results.collect(), list(guaranteed.errors)
        )
    yield out


def _rows(results: pl.DataFrame, parent: str) -> pl.DataFrame:
    """Every row of ``parent``: its guarantee legs, their RE parts, or its own RE parts."""
    rows = results.filter(
        (pl.col("parent_exposure_reference") == parent)
        | (pl.col("exposure_reference") == parent)
        | (pl.col("split_parent_id") == parent)
    )
    assert rows.height >= 2, f"{parent}: no split reached the results"
    return rows


def _secured(rows: pl.DataFrame) -> pl.DataFrame:
    return rows.filter(pl.col("re_split_role") == "secured")


def _whole_loan_secured(regime: str, parent: str) -> float:
    """The property-secured part the whole (unguaranteed) loan receives."""
    if parent in _NON_QUALIFYING:
        return _NON_QUALIFYING_SECURED[regime]
    return _WHOLE_LOAN_SECURED[regime]


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _MULTI_LEG)
def test_parent_is_split_into_several_legs_with_exposure(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """Adequacy: at least two legs with exposure value each reach the RE splitter.

    A guarantor leg that is the whole exposure is split in the exposure's own
    proportions under every reading, so it cannot tell a pro-rata split from a
    whole-value-per-leg one. The splitter emits a secured part only for a leg
    with exposure value; the redistribution after it may then empty a declined
    leg (``G3_GB`` under Basel 3.1), so its EAD is not read here.
    """
    rows = _rows(runs[regime].results, parent)

    split_legs = _secured(rows)["split_parent_id"].unique()

    assert split_legs.len() >= 2, f"{regime}/{parent}: {split_legs.to_list()}"


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", list(_EXPECTED_RWEA))
def test_total_rwea_is_the_article_235_whole_loan_figure(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """Each parent's RWEA is ``Eg x rg + En x rn`` on the whole loan's one split."""
    rows = _rows(runs[regime].results, parent)

    total = rows["rwa_final"].sum()

    assert total == pytest.approx(_EXPECTED_RWEA[parent][regime], rel=1e-9), (
        f"{regime}/{parent}: total RWEA {total:,.2f}"
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _ALL_DECLINED)
def test_all_declined_guarantees_leave_exactly_the_unguaranteed_rwea(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """Invariant: a parent whose every guarantee is declined is the unprotected exposure.

    The guarantee split is undone by the decline (CRR Art. 193(1); PS1/26
    Art. 193(2A)), so every leg is at its own weight and the property may be
    claimed once. Measured against the same loan in the run with no guarantees.
    Before the fix it was red in both directions: below the unprotected figure
    (``D400`` CRR 465,000 against 925,000, Basel 3.1 606,250 against 1,053,125)
    and above it (``SOV`` CRR 315,000 against 175,000, Basel 3.1 137,500 against
    68,750; ``L1`` CRR 335,000 against 275,000; ``NQ50`` CRR 1,000,000 against
    812,500, ``NQ20`` CRR 1,000,000 against 700,000).
    """
    run = runs[regime]

    guaranteed = _rows(run.results, parent)["rwa_final"].sum()
    alone = _rows(run.unprotected, parent)["rwa_final"].sum()

    assert alone > 0, f"{parent}: the unprotected control run carried no RWEA"
    assert guaranteed == pytest.approx(alone, rel=1e-12), (
        f"{regime}/{parent}: guaranteed {guaranteed:,.2f} vs unprotected {alone:,.2f}"
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _GUARANTEED)
def test_guaranteed_rwea_never_exceeds_the_unprotected_rwea(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """CRR Art. 193(1): no higher RWEA than the identical unprotected exposure.

    Red before the fix wherever the secured part's weight is above the obligor's
    own, so that counting the secured part twice RAISED the RWEA. Under CRR the
    secured part takes 35% on a qualifying property (Art. 125): ``L1`` (20%
    obligor) 335,000 > 275,000 and ``SOV`` (0% sovereign) 315,000 > 175,000; and
    100% on a non-qualifying one (Art. 124(1)), above every obligor weighted below
    100%: ``NQ50`` (50%) 1,000,000 > 812,500, ``NQ20`` (20%) 1,000,000 > 700,000.
    Under Basel 3.1 it takes 20% (Art. 124F(1)(a)), above only an obligor weighted
    below 20%: ``SOV`` 137,500 > 68,750 is the Basel 3.1 red; for the corporate
    obligors here the over-count only lowered the RWEA or, on the non-qualifying
    ``NQ`` rows since P5.13, did nothing. Under Basel 3.1 the property is the
    engine's (Art. 193(2A); PS1/26 leaves Art. 193(1) blank).
    """
    run = runs[regime]

    guaranteed = _rows(run.results, parent)["rwa_final"].sum()
    alone = _rows(run.unprotected, parent)["rwa_final"].sum()

    assert guaranteed <= alone * (1 + 1e-12), (
        f"{regime}/{parent}: guaranteed {guaranteed:,.2f} > unprotected {alone:,.2f}"
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _MULTI_LEG)
def test_legs_secured_parts_sum_to_the_whole_loans(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """The legs' property-secured parts add up to the whole loan's: 500,000 / 343,750.

    CRR Art. 125(2)(d): "the part of the loan to which the 35 % risk weight is
    assigned does not exceed 80 % of the market value"; PS1/26 Art. 124F(1)(a):
    "the part of the exposure up to 55% of the value of the property". On a CRR
    non-qualifying property (``NQ50``, ``NQ20``) Art. 124(1) caps it at the market
    value, 625,000. Basel 3.1 applies Art. 124J to the whole non-qualifying loan. Before the fix ``D400`` secured 900,000 / 687,500, and ``NQ50``
    the whole 1,000,000 under CRR.
    """
    rows = _rows(runs[regime].results, parent)

    secured = _secured(rows)["ead_final"].sum()
    residual = rows.filter(pl.col("re_split_role") == "residual")["ead_final"].sum()

    whole = _whole_loan_secured(regime, parent)
    assert secured == pytest.approx(whole, rel=1e-9), f"{regime}/{parent}"
    assert residual == pytest.approx(_AMOUNT - whole, rel=1e-9), f"{regime}/{parent}"


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _MULTI_LEG)
def test_property_value_is_claimed_once_across_the_legs(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """Raw-carrier conservation (LESSONS C7): the secured parts carry the property once.

    ``property_collateral_value`` on a secured part is the property value the
    splitter sized it against. It is regime-invariant (no 80% / 55% basis), so
    it can fail in each regime on its own. Before the fix every leg carried the
    whole 625,000: ``D400`` 1,250,000, ``D2`` 1,875,000.
    """
    rows = _rows(runs[regime].results, parent)

    claimed = _secured(rows)["property_collateral_value"].sum()

    assert claimed == pytest.approx(_PROPERTY_VALUE, rel=1e-9), f"{regime}/{parent}: {claimed:,.2f}"


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("parent", _ALL_DECLINED)
def test_every_leg_has_the_whole_loans_secured_fraction_and_ltv(
    runs: dict[str, _Run], regime: str, parent: str
) -> None:
    """Each leg's secured part is its EAD x the parent's secured fraction, at the parent's LTV.

    Pinned where no redistribution moves EAD between legs (every guarantee
    declined). The secured fraction is 50% / 34.375% of E; the secured part's
    LTV, secured / property value, is the whole loan's 80% / 55% (CRR
    non-qualifying: 62.5% of E at 100%; Basel Other RE: all E at 160%). Before the fix ``D400``'s 400,000
    guarantor leg was secured in full at an LTV of 64%.
    """
    rows = _rows(runs[regime].results, parent)
    fraction = _whole_loan_secured(regime, parent) / _AMOUNT
    ltv = _whole_loan_secured(regime, parent) / _PROPERTY_VALUE

    for leg in rows["split_parent_id"].drop_nulls().unique().to_list():
        parts = rows.filter(pl.col("split_parent_id") == leg)
        secured = _secured(parts)

        assert secured["ead_final"].sum() == pytest.approx(
            parts["ead_final"].sum() * fraction, rel=1e-9
        ), f"{regime}/{leg}"
        assert secured["ltv"].to_list() == pytest.approx([ltv]), f"{regime}/{leg}"


@pytest.mark.parametrize("regime", _REGIMES)
def test_an_empty_remainder_leg_raises_no_zero_cap_warning(
    runs: dict[str, _Run], regime: str
) -> None:
    """RE002 ("zero effective secured cap") is not raised for a leg with no exposure.

    A guarantee covering at least E leaves the ``__REM`` leg empty (``EQ``,
    ``G3_GB``, ``GC_GB``, ``GC_GB_100``). Every leg with exposure here has a
    positive cap, so any RE002 in this run describes an empty leg.
    """
    run = runs[regime]
    empty = run.results.filter(
        pl.col("exposure_reference").str.ends_with("__REM") & (pl.col("ead_final") == 0)
    )

    re002 = [e for e in run.errors if e.code == ERROR_RE_ZERO_EFFECTIVE_CAP]

    assert empty.height >= 1, "adequacy: no empty remainder leg reached the results"
    assert re002 == [], f"{regime}: {[e.message for e in re002]}"
