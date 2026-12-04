"""
Review CC-06 through the real pipeline: incomplete SA-CCR trade inputs are priced
conservatively AND reported, never silently zeroed — both regimes.

Pipeline position:
    RawDataBundle -> input gate (CCR021-CCR023) -> ccr_sa_ccr stage
    (map_trade_risk_categories / attach_orphan_trade_netting_sets) -> SA calculator

Key responsibilities:
- A credit trade with no credit_quality, a commodity trade with no
  commodity_type, a trade with an unrecognised asset_class and a trade whose
  netting set is missing each produce a non-zero, hand-calculated EAD and a
  row-named CCR error, under current UK CRR and under Basel 3.1.
- A casing variant of a recognised asset class is priced exactly like the
  canonical value and raises nothing (the input gate is case-insensitive).

Rule text (CRR / CCR (CRR) Part, unchanged by PS1/26):
- Art. 277(1): "Institutions shall map each transaction of a netting set to one
  of the following risk categories ... (f) other risks."
- Art. 278(1): the add-on of a risk category is included "where at least one
  transaction of the netting set has been mapped to that risk category".
- Art. 280f(2): "SF Other = ... 8%". Art. 280 Table: credit single-name
  non-rated 6%, commodity electricity 40%.
- Art. 274(1): "Where any of the conditions ... are not met, the institution
  shall treat each transaction as if it was its own netting set."

Defect pinned (measured pre-fix through PipelineOrchestrator, both regimes):
null credit_quality -> ead_ccr 0; null commodity_type -> 0; asset_class
'weather' -> 0; 'Interest_Rate' -> 0; orphan trade -> no row at all; and no
error of any kind for any of them.

Hand calculation (GBP 10m, start = reporting date, 5y maturity, MtM 0, so
RC = 0, PFE multiplier 1, MF = 1, alpha 1.4; SD(S, E) per Art. 279b(1)(a) with
S = 0, duration floored at 0.04y):
    CRR  (2026-03-31 -> 2031-03-31): SD = 4.383491243
    B31  (2027-03-31 -> 2032-03-31): SD = 4.385623410
    credit, null quality -> NON_RATED 6%:  AddOn = 0.06 × 10m × SD
        CRR 2,654,070.762 -> EAD 3,715,699.066; B31 2,655,350.062 -> EAD 3,717,490.087
    commodity, null type -> ELECTRICITY 40% (d = 100 × 100,000 = 10m):
        AddOn = 0.40 × 10m = 4,000,000 -> EAD 5,600,000 (both regimes)
    asset_class 'weather' -> other risks 8%, d = 10m × max(1, SD):
        CRR 3,538,761.015 -> EAD 4,954,265.422; B31 3,540,466.749 -> EAD 4,956,653.449
    interest rate (also 'Interest_Rate'): AddOn = 0.005 × 10m × SD
        CRR 221,172.563 -> EAD 309,641.589; B31 221,279.172 -> EAD 309,790.841
    orphan IR trade: its own netting set, same EAD as the IR line, no counterparty.

References:
    - CRR Art. 274(1), 277(1), 278(1), 279b(1)(a)/(c)/(d), 280, 280f
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import (
    CCRCollateralBundle,
    MarginAgreementBundle,
    NettingSetBundle,
    RawCCRBundle,
    RawDataBundle,
    TradeBundle,
)
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    CCR_COLLATERAL_SCHEMA,
    COUNTERPARTY_SCHEMA,
    FACILITY_MAPPING_SCHEMA,
    FACILITY_SCHEMA,
    LENDING_MAPPING_SCHEMA,
    LOAN_SCHEMA,
    RATINGS_SCHEMA,
)
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from tests.fixtures.ccr.margin_builder import create_margin_agreements
from tests.fixtures.ccr.netting_set_builder import create_netting_sets, make_netting_set
from tests.fixtures.ccr.trade_builder import create_trades, make_trade
from tests.fixtures.raw_bundle import make_raw_bundle

_NOTIONAL = 10_000_000.0

_DATES = {
    "crr": (date(2026, 3, 31), date(2031, 3, 31)),
    "b31": (date(2027, 3, 31), date(2032, 3, 31)),
}

#: (scenario, regime) -> (addon_aggregate, ead_ccr) — module docstring.
_EXPECTED = {
    ("credit_null_quality", "crr"): (2_654_070.7616, 3_715_699.0663),
    ("credit_null_quality", "b31"): (2_655_350.0620, 3_717_490.0869),
    ("commodity_null_type", "crr"): (4_000_000.0, 5_600_000.0),
    ("commodity_null_type", "b31"): (4_000_000.0, 5_600_000.0),
    ("unknown_asset_class", "crr"): (3_538_761.0155, 4_954_265.4217),
    ("unknown_asset_class", "b31"): (3_540_466.7494, 4_956_653.4491),
    ("ir_casing_variant", "crr"): (221_172.5635, 309_641.5889),
    ("ir_casing_variant", "b31"): (221_279.1718, 309_790.8406),
}

#: scenario -> (trade overrides, expected CCR error code or None)
_SCENARIOS = {
    "credit_null_quality": (
        {"asset_class": "credit", "reference_entity": "R1", "is_index": False},
        ("CCR022", "credit_quality"),
    ),
    "commodity_null_type": (
        {"asset_class": "commodity", "market_price": 100.0, "number_of_units": 100_000.0},
        ("CCR022", "commodity_type"),
    ),
    "unknown_asset_class": ({"asset_class": "weather"}, ("CCR021", "asset_class")),
    "ir_casing_variant": ({"asset_class": "Interest_Rate"}, None),
}

_CCR_CODES = {"CCR021", "CCR022", "CCR023"}


def _config(regime: str) -> CalculationConfig:
    factory = CalculationConfig.crr if regime == "crr" else CalculationConfig.basel_3_1
    return factory(reporting_date=_DATES[regime][0], permission_mode=PermissionMode.STANDARDISED)


def _bundle(regime: str, trades: list[dict]) -> RawDataBundle:
    start, maturity = _DATES[regime]
    counterparty = pl.DataFrame(
        [
            {
                "counterparty_reference": "CP-FIN",
                "counterparty_name": "Financial counterparty",
                "entity_type": "institution",
                "country_code": "GB",
                "default_status": False,
                "counterparty_type": "financial",
            }
        ],
        schema=dtypes_of(COUNTERPARTY_SCHEMA),
    )
    trade_frame = create_trades(
        [
            make_trade(
                netting_set_id=t.pop("netting_set_id", "NS1"),
                notional=_NOTIONAL,
                start_date=start,
                maturity_date=maturity,
                **t,
            )
            for t in trades
        ]
    )
    netting_sets = create_netting_sets(
        [
            make_netting_set(
                netting_set_id="NS1", counterparty_reference="CP-FIN", is_legally_enforceable=True
            )
        ]
    )
    return make_raw_bundle(
        counterparties=counterparty.lazy(),
        facilities=pl.LazyFrame(schema=dtypes_of(FACILITY_SCHEMA)),
        loans=pl.LazyFrame(schema=dtypes_of(LOAN_SCHEMA)),
        facility_mappings=pl.LazyFrame(schema=dtypes_of(FACILITY_MAPPING_SCHEMA)),
        lending_mappings=pl.LazyFrame(schema=dtypes_of(LENDING_MAPPING_SCHEMA)),
        ratings=pl.LazyFrame(schema=dtypes_of(RATINGS_SCHEMA)),
        ccr=RawCCRBundle(
            trades=TradeBundle(trades=trade_frame.lazy()),
            netting_sets=NettingSetBundle(netting_sets=netting_sets.lazy()),
            margin_agreements=MarginAgreementBundle(
                margin_agreements=create_margin_agreements([]).lazy()
            ),
            ccr_collateral=CCRCollateralBundle(
                ccr_collateral=pl.LazyFrame(schema=dtypes_of(CCR_COLLATERAL_SCHEMA))
            ),
        ),
    )


def _run(regime: str, trades: list[dict]):
    result = PipelineOrchestrator().run_with_data(_bundle(regime, trades), _config(regime))
    rows = (
        result.results.collect()
        .filter(pl.col("exposure_reference").str.starts_with("ccr__"))
        .to_dicts()
    )
    return {row["exposure_reference"]: row for row in rows}, result.errors


@pytest.mark.parametrize("regime", ["crr", "b31"])
@pytest.mark.parametrize("scenario", list(_SCENARIOS))
def test_incomplete_input_is_priced_conservatively_and_reported(scenario: str, regime: str) -> None:
    """Hand-calculated non-zero EAD, plus exactly one row-named CCR error naming the trade."""
    # Arrange
    overrides, expected_error = _SCENARIOS[scenario]
    expected_addon, expected_ead = _EXPECTED[scenario, regime]

    # Act
    rows, errors = _run(regime, [{"trade_id": "T1", **overrides}])

    # Assert — the number
    row = rows["ccr__NS1"]
    assert row["addon_aggregate"] == pytest.approx(expected_addon, rel=1e-9)
    assert row["ead_ccr"] == pytest.approx(expected_ead, rel=1e-9), (
        f"{scenario}/{regime}: ead_ccr {row['ead_ccr']:,.2f}; 0 is the pre-CC-06 silent zero"
    )
    assert row["rwa_final"] == pytest.approx(row["ead_final"] * row["risk_weight"], rel=1e-9)

    # Assert — the error (or its absence for a recognised casing variant)
    ccr_errors = [e for e in errors if e.code in _CCR_CODES]
    if expected_error is None:
        assert ccr_errors == []
        return
    code, field = expected_error
    assert [(e.code, e.field_name) for e in ccr_errors] == [(code, field)]
    assert "trade 'T1'" in ccr_errors[0].message
    assert ccr_errors[0].severity.value == "error"


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_orphan_trade_is_priced_alone_and_reported(regime: str) -> None:
    """A trade naming a missing netting set gets its own row (no counterparty) + CCR023."""
    # Arrange
    _, ir_ead = _EXPECTED["ir_casing_variant", regime]
    trades = [
        {"trade_id": "T1", "asset_class": "interest_rate"},
        {"trade_id": "T2", "asset_class": "interest_rate", "netting_set_id": "NS-MISSING"},
    ]

    # Act
    rows, errors = _run(regime, trades)

    # Assert — both trades priced; the orphan alone, with no obligor
    orphan = rows["ccr__NS-MISSING__split__T2"]
    assert rows["ccr__NS1"]["ead_ccr"] == pytest.approx(ir_ead, rel=1e-9)
    assert orphan["ead_ccr"] == pytest.approx(ir_ead, rel=1e-9)
    assert orphan["counterparty_reference"] is None
    assert orphan["alpha_applied"] == 1.4
    assert orphan["rwa_final"] == pytest.approx(orphan["ead_final"], rel=1e-9)  # 100% RW

    # Assert — reported, row-named
    ccr023 = [e for e in errors if e.code == "CCR023"]
    assert len(ccr023) == 1
    assert "trade 'T2'" in ccr023[0].message


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_null_quality_credit_equals_explicit_non_rated_leg(regime: str) -> None:
    """Relational pin: the null-quality fallback EAD equals an explicit NON_RATED trade's."""
    # Arrange
    credit = {"asset_class": "credit", "reference_entity": "R1", "is_index": False}

    # Act
    null_rows, _ = _run(regime, [{"trade_id": "T1", **credit}])
    nr_rows, nr_errors = _run(regime, [{"trade_id": "T1", **credit, "credit_quality": "NON_RATED"}])

    # Assert
    assert null_rows["ccr__NS1"]["ead_ccr"] == pytest.approx(
        nr_rows["ccr__NS1"]["ead_ccr"], rel=1e-12
    )
    assert [e for e in nr_errors if e.code in _CCR_CODES] == []


# ---------------------------------------------------------------------------
# Options on a fallback category, and a trade with no netting_set_id at all
# (skeptic review of CC-06).
# ---------------------------------------------------------------------------

#: Long at-the-money call, P = K = 100. T = (maturity - reporting date) / 365 per
#: Art. 279a(1)(a) (the trade starts on the reporting date): CRR 1826 / 365 =
#: 5.002740; B31 1827 / 365 = 5.005479. d1 = 0.5 × σ × sqrt(T); δ = Φ(d1).
#: Art. 279a(1)(a) Table 1: "Commodity | Electricity | 150%", "Other commodities
#: (excluding electricity) | 70%", "Others | All | 150%".
#:   σ = 150%: CRR δ = 0.953278640, B31 δ = 0.953323489
#:   σ =  70%: CRR δ = 0.783138928, B31 δ = 0.783201861
_ATM_CALL = {
    "option_type": "call",
    "option_strike": 100.0,
    "option_underlying_price": 100.0,
}

#: (scenario, regime) -> (addon_aggregate, ead_ccr). Before this review each was 0.
#:   other risks ('weather' -> CCR021): 0.08 × δ × 10m × SD
#:       CRR 3,373,425.288 -> EAD 4,722,795.403; B31 3,375,210.115 -> 4,725,294.161
#:   commodity, null type -> ELECTRICITY (CCR022): 0.40 × δ × 10m
#:       CRR 3,813,114.560 -> EAD 5,338,360.383; B31 3,813,293.957 -> 5,338,611.540
#:   commodity OIL_GAS (no fallback, no error): 0.18 × δ(70%) × 10m
#:       CRR 1,409,650.071 -> EAD 1,973,510.099; B31 1,409,763.350 -> 1,973,668.691
_OPTION_EXPECTED = {
    ("other_option", "crr"): (3_373_425.2878, 4_722_795.4029),
    ("other_option", "b31"): (3_375_210.1152, 4_725_294.1613),
    ("commodity_option_null_type", "crr"): (3_813_114.5596, 5_338_360.3835),
    ("commodity_option_null_type", "b31"): (3_813_293.9572, 5_338_611.5400),
    ("commodity_option_oil_gas", "crr"): (1_409_650.0706, 1_973_510.0989),
    ("commodity_option_oil_gas", "b31"): (1_409_763.3504, 1_973_668.6905),
}

_OPTION_SCENARIOS = {
    "other_option": ({"asset_class": "weather", **_ATM_CALL}, ("CCR021", "asset_class")),
    "commodity_option_null_type": (
        {
            "asset_class": "commodity",
            "market_price": 100.0,
            "number_of_units": 100_000.0,
            **_ATM_CALL,
        },
        ("CCR022", "commodity_type"),
    ),
    "commodity_option_oil_gas": (
        {
            "asset_class": "commodity",
            "commodity_type": "OIL_GAS",
            "market_price": 100.0,
            "number_of_units": 100_000.0,
            **_ATM_CALL,
        },
        None,
    ),
}


@pytest.mark.parametrize("regime", ["crr", "b31"])
@pytest.mark.parametrize("scenario", list(_OPTION_SCENARIOS))
def test_option_in_a_fallback_category_is_priced_with_its_supervisory_volatility(
    scenario: str, regime: str
) -> None:
    """An option keeps a non-zero add-on: σ comes from Art. 279a Table 1 for its category.

    Defect pinned: no supervisory volatility existed for the other-risks or the
    commodity category, so δ was null and the option's add-on 0 — while CCR021 /
    CCR022 reported the trade as priced in its fallback category.
    """
    # Arrange
    overrides, expected_error = _OPTION_SCENARIOS[scenario]
    expected_addon, expected_ead = _OPTION_EXPECTED[scenario, regime]

    # Act
    rows, errors = _run(regime, [{"trade_id": "T1", **overrides}])

    # Assert
    row = rows["ccr__NS1"]
    assert row["addon_aggregate"] == pytest.approx(expected_addon, rel=1e-6), (
        f"{scenario}/{regime}: addon {row['addon_aggregate']:,.2f}; 0 means the option's "
        "supervisory delta was null (no σ for its risk category)"
    )
    assert row["ead_ccr"] == pytest.approx(expected_ead, rel=1e-6)
    ccr_errors = [(e.code, e.field_name) for e in errors if e.code in _CCR_CODES]
    assert ccr_errors == ([] if expected_error is None else [expected_error])


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_trade_with_null_netting_set_id_is_priced_alone_and_reported(regime: str) -> None:
    """A null netting_set_id is an orphan too: its own row, no counterparty, CCR023.

    Defect pinned: the stand-in netting set was keyed on the null id, which no
    join matches, so the trade was still dropped while CCR023 reported it priced.
    """
    # Arrange
    _, ir_ead = _EXPECTED["ir_casing_variant", regime]
    trades = [
        {"trade_id": "T1", "asset_class": "interest_rate"},
        {"trade_id": "T2", "asset_class": "interest_rate", "netting_set_id": None},
    ]

    # Act
    rows, errors = _run(regime, trades)

    # Assert
    orphans = [row for ref, row in rows.items() if ref != "ccr__NS1"]
    assert rows["ccr__NS1"]["ead_ccr"] == pytest.approx(ir_ead, rel=1e-9)
    assert len(orphans) == 1, f"expected one stand-in row for T2, got {sorted(rows)}"
    assert orphans[0]["ead_ccr"] == pytest.approx(ir_ead, rel=1e-9)
    assert orphans[0]["counterparty_reference"] is None
    assert [e.code for e in errors if e.code == "CCR023"] == ["CCR023"]
