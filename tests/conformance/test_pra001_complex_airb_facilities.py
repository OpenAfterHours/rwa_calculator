"""Modelled EAD is a facility amount, not the amount of every availability leg.

Sources effective 1 January 2027:
- PRA2026/1 Annex E, Arts. 153(1), 158(5), 166A(2), 166D(1)(b), (3)–(5):
  https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf
- PRA Annex II §§3.3.3.1, 3.4.2 (OF08.01 and OF09.02):
  https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions

The synthetic contracts distinguish borrowers and nested sublimits, but do
not infer an approved allocation of modelled group EAD between borrowers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import polars as pl
import pytest

from rwa_calc.api.export import ResultExporter
from rwa_calc.api.formatters import ResultFormatter
from rwa_calc.api.results_cache import ResultsCache
from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.hierarchy.unify import _attach_fully_drawn_revolver_ead
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.model import ReturnHeader
from tests.conformance.test_pra001_complex_facility import _facts
from tests.conformance.test_pra001_of08_rules import _corporate_risk_weight
from tests.fixtures.raw_bundle import make_raw_bundle

DATE = date(2027, 3, 31)
START = date(2025, 3, 31)
MATURITY = date(2033, 3, 31)
LGD = 0.30
ATTRIBUTES = {"A": ("GB", 0.015), "B": ("FR", 0.030)}
STANDARD_CCF = 0.40
GROUP_LIMIT = 2_000.0
GROUP_DRAWN = 1_200.0
ROOT_ESTIMATE = 1_500.0
AIRB = "0011"
OF08 = "OF08.01.01.01"
OF09 = "OF09.02.01.01"


@dataclass(frozen=True)
class FacilityCase:
    """The declared contract, separately from the expected EAD."""

    shared_draw: bool = False
    nested: bool = False
    different_borrowers: bool = False
    own_ead: float | None = None
    revolving: bool = True
    interest: float = 0.0
    purchased_subtype: str | None = None
    root_currency: str = "GBP"
    flat_drawn: float = GROUP_LIMIT
    fx: float = 0.8


def _result(case: FacilityCase) -> AggregatedResultBundle:
    borrowers = ATTRIBUTES if case.different_borrowers else {"A": ATTRIBUTES["A"]}
    common = {"value_date": START, "maturity_date": MATURITY}
    irb = {**common, "lgd": LGD, "has_sufficient_collateral_data": True}

    def facility(ref: str, cp: str, ccy: str, limit: float, own_ead: float | None) -> dict:
        return {
            **irb,
            "facility_reference": ref,
            "counterparty_reference": cp,
            "product_type": "revolving_credit_facility" if case.revolving else "term_loan",
            "currency": ccy,
            "limit": limit,
            "risk_type": "OC",
            "committed": True,
            "is_revolving": case.revolving,
            "ead_modelled": own_ead,
        }

    def loan(ref: str, cp: str, ccy: str, drawn: float) -> dict:
        return {
            **irb,
            "loan_reference": ref,
            "counterparty_reference": cp,
            "product_type": "revolving_credit_facility" if case.revolving else "term_loan",
            "seniority": "senior",
            "currency": ccy,
            "drawn_amount": drawn,
            "interest": case.interest,
            "purchased_receivables_subtype": case.purchased_subtype,
        }

    facilities = [facility("ROOT", "A", case.root_currency, GROUP_LIMIT, case.own_ead)]
    if case.nested:
        second = "B" if case.different_borrowers else "A"
        facilities.extend(
            (
                facility("SUB-A", "A", "EUR", 1_000.0, None),
                facility("SUB-B", second, "GBP", 800.0, None),
            )
        )
        loans = [loan("DRAW-A", "A", "EUR", 625.0), loan("DRAW-B", second, "GBP", 700.0)]
        links = [
            ("ROOT", "SUB-A", "facility"),
            ("ROOT", "SUB-B", "facility"),
            ("SUB-A", "DRAW-A", "loan"),
            ("SUB-B", "DRAW-B", "loan"),
        ]
    else:
        loans = [loan("DRAW-A", "A", case.root_currency, case.flat_drawn)]
        links = [("ROOT", "DRAW-A", "loan")]

    if case.shared_draw:
        # B draws against A's flat shared limit. One source loan and one mapping.
        loans = [loan("DRAW-B", "B", "GBP", GROUP_DRAWN)]
        links = [("ROOT", "DRAW-B", "loan")]

    raw = make_raw_bundle(
        counterparties=pl.DataFrame(
            [
                {
                    "counterparty_reference": cp,
                    "entity_type": "corporate",
                    "country_code": country,
                    "annual_revenue": 100_000_000.0,
                    "default_status": False,
                }
                for cp, (country, _) in borrowers.items()
            ]
        ),
        facilities=pl.DataFrame(facilities),
        loans=pl.DataFrame(loans),
        facility_mappings=pl.DataFrame(
            [
                {"parent_facility_reference": parent, "child_reference": child, "child_type": kind}
                for parent, child, kind in links
            ]
        ),
        fx_rates=pl.DataFrame(
            {"currency_from": ["EUR"], "currency_to": ["GBP"], "rate": [case.fx]}
        ),
        ratings=pl.DataFrame(
            [
                {
                    "rating_reference": f"R-{cp}",
                    "counterparty_reference": cp,
                    "rating_type": "internal",
                    "internal_rating_grade": f"G-{cp}",
                    "pd": pd,
                    "model_id": "A-IRB",
                    "rating_date": DATE,
                }
                for cp, (_, pd) in borrowers.items()
            ]
        ),
        model_permissions=pl.DataFrame(
            {
                "model_id": ["A-IRB"],
                "exposure_class": ["corporate"],
                "approach": ["advanced_irb"],
            }
        ),
    )
    config = CalculationConfig.basel_3_1(reporting_date=DATE, permission_mode=PermissionMode.IRB)
    return PipelineOrchestrator().run_with_data(raw, config)


def _run(case: FacilityCase, *, diagnostic: bool = False) -> tuple[pl.DataFrame, pl.DataFrame]:
    result = _result(case)
    problems = [e for e in result.errors if not diagnostic or e.code != "CRM035"]
    assert not problems, problems
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework="BASEL_3_1", output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader("5493001KJTIIGC8Y1R12", DATE, "PRA001")
    ledger = result.results.collect()
    assert set(ledger["reporting_approach"]) == {"advanced_irb"}
    return ledger, build_canonical_return(corep, header).canonical.facts


def _amounts(ead: float, pd: float) -> tuple[float, float]:
    return ead * _corporate_risk_weight(pd, LGD), ead * pd * LGD


def _facility_totals(facts: pl.DataFrame, ead: float, rwa: float, el: float) -> None:
    _facts(facts, OF08, "sheet", AIRB, "0010", {"0110": ead, "0260": rwa, "0282": el})
    _facts(facts, OF09, "open_key", "x1", "0055", {"0105": ead, "0110": rwa, "0130": el})


def test_airb_shared_multicurrency_revolver_without_own_ead_prices_each_borrower() -> None:
    """Article 166D(1)(b): fallback factor, one shared GBP ceiling, two countries."""
    ledger, facts = _run(FacilityCase(nested=True, different_borrowers=True))
    # GBP 500 drawn below A's GBP 800 sublimit, GBP 700 below B's GBP 800
    # sublimit, and GBP 400 general headroom reserved to A as umbrella borrower.
    expected = {
        "GB": (500.0, 700.0, 780.0),
        "FR": (700.0, 100.0, 740.0),
    }
    assert ledger.height == 5  # two loans, two sublimit slices, one umbrella residual
    totals = [0.0, 0.0, 0.0]
    for _, (country, pd) in ATTRIBUTES.items():
        drawn, nominal, ead = expected[country]
        legs = ledger.filter(pl.col("reporting_country_origin") == country)
        assert legs["drawn_amount"].sum() == pytest.approx(drawn)
        assert legs["nominal_amount"].sum() == pytest.approx(nominal)
        assert legs["ead_final"].sum() == pytest.approx(ead)
        rwa, el = _amounts(ead, pd)
        assert legs["rwa_pre_floor"].sum() == pytest.approx(rwa, rel=3e-10)
        _facts(
            facts,
            OF09,
            "open_key",
            country,
            "0055",
            {"0010": drawn + nominal, "0105": ead, "0110": rwa, "0130": el},
        )
        for index, amount in enumerate((ead, rwa, el)):
            totals[index] += amount
    _facility_totals(facts, *totals)
    _facts(facts, OF08, "sheet", AIRB, "0001", {"0020": 800.0, "0110": 320.0})


@pytest.mark.parametrize(
    ("revolving", "own_ead"),
    [(True, 1_700.0), (False, 2_500.0)],
    ids=["floor-control", "nonrevolving-control"],
)
def test_fully_drawn_airb_controls(revolving: bool, own_ead: float) -> None:
    """A low estimate cannot reduce on-BS EAD; term lending ignores this estimate."""
    ledger, facts = _run(FacilityCase(own_ead=own_ead, revolving=revolving))
    assert ledger["exposure_type"].to_list() == ["loan"]
    assert ledger["ead_final"].to_list() == [GROUP_LIMIT]
    _facility_totals(facts, GROUP_LIMIT, *_amounts(GROUP_LIMIT, ATTRIBUTES["A"][1]))
    _facts(facts, OF08, "sheet", AIRB, "0020", {"0020": GROUP_LIMIT, "0110": GROUP_LIMIT})


def test_shared_draw_without_a_whole_facility_estimate_uses_the_ccf() -> None:
    """The ordinary 40% commitment needs no model attribution between borrowers."""
    ledger, facts = _run(FacilityCase(different_borrowers=True, shared_draw=True))
    expected = GROUP_DRAWN + (GROUP_LIMIT - GROUP_DRAWN) * STANDARD_CCF
    assert ledger["ead_final"].sum() == pytest.approx(expected)
    _facts(facts, OF08, "sheet", AIRB, "0010", {"0110": expected})
    _facts(facts, OF09, "open_key", "x1", "0055", {"0105": expected})


def test_fully_drawn_airb_floor_retains_accrued_interest() -> None:
    """The 166D(5)(c) comparator is Art. 166A(2) EAD, not merely principal."""
    expected = GROUP_LIMIT + 125.0
    ledger, facts = _run(FacilityCase(own_ead=2_050.0, interest=125.0))
    assert ledger["ead_final"].to_list() == [expected]
    _facility_totals(facts, expected, *_amounts(expected, ATTRIBUTES["A"][1]))


def test_purchased_receivable_is_not_assumed_to_be_a_fully_drawn_revolver() -> None:
    """A tagged drawn purchase is not a revolving loan merely by its parent flag."""
    ledger, _ = _run(FacilityCase(own_ead=2_500.0, purchased_subtype="senior"))
    assert ledger["ead_modelled"].to_list() == [None]
    assert ledger["ead_final"].to_list() == [GROUP_LIMIT]


def test_ambiguous_facility_reference_cannot_fanout_an_ead_estimate() -> None:
    """Test only the new lookup; duplicate source rows are invalid upstream."""
    exposures = pl.LazyFrame(
        {
            "root_facility_reference": ["ROOT"],
            "exposure_type": ["loan"],
            "is_sft": [False],
            "purchased_receivables_subtype": [None],
            "facility_hierarchy_depth": [1],
            "currency": ["GBP"],
            "counterparty_reference": ["A"],
            "drawn_amount": [GROUP_LIMIT],
            "ead_modelled": [None],
        }
    )
    facilities = pl.LazyFrame(
        {
            "facility_reference": ["ROOT", "ROOT"],
            "is_revolving": [True, True],
            "is_obs_commitment": [True, True],
            "is_purchased_receivable_commitment": [False, False],
            "currency": ["GBP", "GBP"],
            "limit": [GROUP_LIMIT, GROUP_LIMIT],
            "counterparty_reference": ["A", "A"],
            "ead_modelled": [2_500.0, None],
        }
    )
    mappings = pl.LazyFrame({"parent_facility_reference": ["ROOT"]})
    observed = _attach_fully_drawn_revolver_ead(exposures, facilities, mappings).collect()
    assert observed["ead_modelled"].to_list() == [None]


def test_fully_drawn_airb_uses_one_modelled_ead_as_on_balance_sheet() -> None:
    """Art. 166D(4) and (5)(c): GBP 2,500 estimate exceeds GBP 2,000 drawn."""
    modelled = 2_500.0
    ledger, facts = _run(FacilityCase(own_ead=modelled))
    assert ledger["exposure_type"].to_list() == ["loan"]
    assert ledger["drawn_amount"].to_list() == [GROUP_LIMIT]
    assert ledger["ead_final"].to_list() == [modelled]
    _facility_totals(facts, modelled, *_amounts(modelled, ATTRIBUTES["A"][1]))
    _facts(facts, OF08, "sheet", AIRB, "0020", {"0020": GROUP_LIMIT, "0110": modelled})
    _facts(facts, OF09, "open_key", "GB", "0055", {"0010": GROUP_LIMIT, "0105": modelled})


class FacilityEstimateDuplicated(AssertionError):
    """Only the observed ledger plus reporting duplication is parked."""


@pytest.mark.parametrize(
    "different_borrowers",
    [
        pytest.param(
            False,
            id="one-obligor",
            marks=pytest.mark.xfail(
                strict=True,
                raises=FacilityEstimateDuplicated,
                reason="OWNER: P2.117. Nested sublimits repeat the umbrella's single EAD.",
            ),
        ),
        pytest.param(
            True,
            id="two-obligors",
            marks=pytest.mark.xfail(
                strict=True,
                raises=FacilityEstimateDuplicated,
                reason="OWNER: P2.117. Shared borrower sublimits repeat the umbrella's single EAD.",
            ),
        ),
    ],
)
def test_nested_airb_facility_does_not_repeat_the_umbrella_ead(
    different_borrowers: bool,
) -> None:
    """Article 166D(3)/(5)(b): one GBP 1,500 estimate; no invented country split."""
    ledger, facts = _run(
        FacilityCase(nested=True, different_borrowers=different_borrowers, own_ead=ROOT_ESTIMATE),
        diagnostic=True,
    )
    headroom = GROUP_LIMIT - GROUP_DRAWN
    expected = max(ROOT_ESTIMATE, GROUP_DRAWN + 0.5 * STANDARD_CCF * headroom)
    residual = expected - GROUP_DRAWN
    pure_obs = ledger.filter(pl.col("exposure_type") == "facility_undrawn")
    drawn = ledger.filter(pl.col("exposure_type") == "loan")
    assert drawn["drawn_amount"].sum() == GROUP_DRAWN
    assert drawn["ead_final"].sum() == GROUP_DRAWN
    assert pure_obs["nominal_amount"].sum() == headroom
    assert ledger.height == drawn.height + pure_obs.height
    _facts(facts, OF08, "sheet", AIRB, "0035", {"0020": headroom})
    actual = ledger["ead_final"].sum()
    if actual == GROUP_DRAWN + 3 * ROOT_ESTIMATE:
        assert pure_obs["ead_final"].sort().to_list() == [ROOT_ESTIMATE] * 3
        _facts(facts, OF08, "sheet", AIRB, "0035", {"0110": 3 * ROOT_ESTIMATE})
        _facts(facts, OF08, "sheet", AIRB, "0010", {"0110": actual})
        _facts(facts, OF09, "open_key", "x1", "0055", {"0105": actual})
        raise FacilityEstimateDuplicated(
            f"Three sub/residual EADs instead of one facility estimate: {actual:g} vs {expected:g}"
        )
    assert actual == pytest.approx(expected)
    assert pure_obs["ead_final"].sum() == pytest.approx(residual)
    _facts(facts, OF08, "sheet", AIRB, "0010", {"0110": expected})
    _facts(facts, OF08, "sheet", AIRB, "0035", {"0110": residual})
    _facts(facts, OF09, "open_key", "x1", "0055", {"0105": expected})
    if not different_borrowers:
        _facility_totals(facts, expected, *_amounts(expected, ATTRIBUTES["A"][1]))


@pytest.mark.parametrize("nested", [True, False], ids=["overlapping-sublimits", "shared-line"])
def test_ambiguous_shared_airb_whole_estimate_is_never_fileable(
    tmp_path: Path, nested: bool
) -> None:
    """The duplicate allocation cannot be filed even using validation overrides."""
    result = _result(
        FacilityCase(
            nested=nested, different_borrowers=True, own_ead=ROOT_ESTIMATE, shared_draw=not nested
        )
    )
    assert [(e.code, e.severity.value, e.exposure_reference) for e in result.errors] == [
        ("CRM035", "critical", "ROOT"),
    ]
    response = ResultFormatter().format_response(
        bundle=result,
        cache=ResultsCache(tmp_path / "cache"),
        framework="BASEL_3_1",
        reporting_date=DATE,
        started_at=datetime.now(),
    )
    assert response.success is False
    output = tmp_path / "output"
    for options in ({}, {"allow_incomplete": True, "allow_rule_breaks": True}):
        with pytest.raises(ValueError, match="requires a successful calculation"):
            ResultExporter().export_filing_package(
                response,
                output,
                entity_identifier="5493001KJTIIGC8Y1R12",
                reference_date=DATE,
                **options,
            )
    assert not output.exists()


@pytest.mark.parametrize(
    ("drawn", "estimate", "fx", "ead", "off_bs"),
    [
        (1_200.0, 1_500.0, 0.80, 1_200.0, 240.0),
        (1_200.0, 1_500.0, 1.20, 1_800.0, 360.0),
        (1_200.0, 1_250.0, 0.80, 1_088.0, 128.0),
        (2_000.0, 2_500.0, 0.80, 2_000.0, 0.0),
        (2_000.0, 1_900.0, 1.20, 2_400.0, 0.0),
    ],
    ids=["partial", "reverse-rate-direction", "partial-floor", "fully-drawn", "drawn-floor"],
)
def test_euro_facility_estimate_and_floor_report_in_sterling(
    drawn: float, estimate: float, fx: float, ead: float, off_bs: float
) -> None:
    """One EUR estimate, one currency translation and one allocation to OBS."""
    ledger, facts = _run(
        FacilityCase(own_ead=estimate, root_currency="EUR", flat_drawn=drawn, fx=fx)
    )
    # In EUR the partial floor is 1,200 + 50% x 40% x 800 = 1,360.
    assert ledger["ead_final"].sum() == pytest.approx(ead)
    assert ledger.filter(pl.col("exposure_type") == "facility_undrawn")[
        "ead_final"
    ].sum() == pytest.approx(off_bs)
    _facility_totals(facts, ead, *_amounts(ead, ATTRIBUTES["A"][1]))
    _facts(facts, OF08, "sheet", AIRB, "0020", {"0110": ead - off_bs})
    if off_bs:
        _facts(facts, OF08, "sheet", AIRB, "0030", {"0110": off_bs})
        _facts(facts, "OF08.01.01.02", "sheet", AIRB, "0010", {"0120": off_bs})
    _facts(facts, OF09, "open_key", "GB", "0055", {"0105": ead})
