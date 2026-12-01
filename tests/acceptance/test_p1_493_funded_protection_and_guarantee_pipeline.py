"""
P1.493 — funded protection that substitutes a risk weight is counted once beside a guarantee.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor (Simple-Method /
        Art. 232 values, guarantee split) -> SACalculator (protection order,
        substitution) -> OutputAggregator

The rule, both regimes, SA:

- CRR / PS1/26 Art. 193(5): an SA exposure covered by more than one form of
  credit risk mitigation is subdivided "into parts covered by each form", and
  each part is risk-weighted separately. PS1/26 Art. 191A(2)(d) and 193(2): the
  effect of credit protection is never double counted.
- CRR / PS1/26 Art. 222(3): the collateralised portion takes the collateral's
  weight, the remainder the obligor's. Art. 232: a life-insurance policy or a
  deposit held by a third-party institution substitutes its own weight for the
  portion it collateralises. Art. 235(1): the guarantor covers Eg = min(GA, E).
- PS1/26 Art. 193(2A): the firm may disregard any item of protection.

No provision orders the two forms where collateral C plus guarantee GA exceed the
exposure E. Owner decision 2026-11-30 (P1.493): the RWEA-minimising subdivision —
the protection with the LOWER effective weight covers first, the other covers
min(its amount, E - first), the rest takes the obligor's weight. The order is
decided per guarantee: each guarantee weighted above the funded protection covers
after it, every other one before it. A declined protection (a guarantor no better
than the obligor; Simple-Method collateral weighted above it, P1.346) is weighed at
the obligor's weight, so it covers after every protection that is not declined
(within the guarantees' own pro-rata pooling where they together exceed E, a
recorded residual).

Before the fix the guarantee split copied the whole Simple-Method / Art. 232 value
onto EVERY leg, so each leg read the collateral against its own exposure value:
the guarantor leg of a cash-secured loan took 0% and its guarantee was declined.

Main book (every loan GBP 1,000,000 drawn, senior, to one unrated large
corporate, r; every guarantee GBP 400,000 from one CQS 2 institution, g; the
funded protection is cash (Simple Method, 0%), a life-insurance policy with a 20%
insurer (Art. 232(3) mapped weight), or a deposit held by a CQS 1 institution):

    loan       funded    covered by funded   by guarantee   uncovered
    L_AT       600,000   600,000             400,000        0          (C + GA = E)
    L_PAST     800,000   800,000             200,000        0          (C + GA > E)
    L_SHORT    300,000   300,000             400,000        300,000    (C + GA < E)
    L_NOCOLL   -         0                   400,000        600,000    (control)
    L_NOGUAR   600,000   600,000             - (none)       400,000    (control)

Every funded weight here is below g in both regimes, so L_PAST is funded-first.

Order book (Simple Method, the cases the order decision turns on):

    L_GDECL   cash 800,000; guarantor a CQS 4 corporate (g = r: declined)
              -> 800,000 at 0%, 200,000 at r          (the guarantee cannot strand the cash)
    L_CDECL   obligor a CQS 1 corporate (r 20%); a CQS 3 corporate bond 800,000
              (weighted above r: declined, P1.346); a GB central-government guarantee (0%)
              -> 400,000 at 0%, 600,000 at r          (the collateral cannot strand the guarantee)
    L_GFIRST  a CQS 1 corporate bond 900,000 (20%); a GB central-government guarantee (0%)
              -> 400,000 at 0%, 600,000 at 20%        (guarantee-first: g below the bond)
    L_TWO     cash 600,000; 400,000 from the CQS 2 institution and 400,000 from the
              CQS 4 corporate (declined) -> 600,000 at 0%, 400,000 at g
    M_DECL    life policy 600,000 (insurer 100%: 70%); 600,000 from the GB central
              government (0%) and 400,000 from the CQS 4 corporate (declined)
              -> 600,000 at 0%, 400,000 at 70%        (per guarantee: one before, one after)
    M_POOL    cash 600,000; 400,000 from the GB central government (0%, a tie: before)
              and 400,000 from the CQS 2 institution (after) -> 1,000,000 at 0%

Where the fix LOWERS RWEA against HEAD (both correct: the most beneficial order,
and a double-counted protection that raised the weight removed):

    Cover book (Simple Method): the guarantee alone covers the whole loan (GA >= E),
    so the split left __REM at EAD 0; 600,000 of cash or of a life policy (20%
    insurer) beside 1,000,000 or 1,200,000 from the CQS 2 institution
              -> 600,000 at c, 400,000 at g
    Over book (both methods): obligor a CQS 1 corporate (r 20%), the CQS 2
    institution's 400,000 (declined: g > r) and a 600,000 life policy mapped ABOVE r
    (insurer 100% -> 70%, insurer 50% -> 35%) -> 400,000 at r, 600,000 at the mapped
    weight; pre-fix the guarantor leg read the policy, took its weight and then the
    guarantee's g in place of r.

F-IRB books (Basel 3.1): the same double count reached an IRB row's
SA-equivalent, so the output floor's S-TREA was wrong — understated on the cash
book, overstated on the over book; the IRB legs' own RWEA (U-TREA) does not move.

All weights come from the resolved pack (LESSONS A4).

References:
- CRR Art. 193(5), 222(3), 232, 235(1); PS1/26 Art. 191A(2)(d), 193(2), (2A),
  (5), 222(3), 232, 235(1)(a)-(b)
- tests/unit/crm/test_guarantee_funded_carrier_split.py (the split itself)
"""

from __future__ import annotations

from datetime import date
from functools import cache
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.bundles import OutputFloorSummary, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.domain.enums import CQS, CRMCollateralMethod
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.rulebook.resolve import resolve
from tests.fixtures.raw_bundle import make_raw_bundle

_REGIMES: tuple[str, ...] = ("crr", "b31")
_REPORTING_DATE: dict[str, date] = {"crr": date(2026, 6, 30), "b31": date(2027, 6, 30)}
_SIMPLE = CRMCollateralMethod.SIMPLE
_COMPREHENSIVE = CRMCollateralMethod.COMPREHENSIVE

_DRAWN = 1_000_000.0
_GUARANTEE = 400_000.0
_BORROWER = "CP_P493_CORP"
_BORROWER_A = "CP_P493_CORP_A"
_BANK = "CP_P493_BANK"
_HOLDER = "CP_P493_HOLDER"
_GOV = "CP_P493_GOV"
_CORP_GUARANTOR = "CP_P493_CORP_G"

#: Main book: loan -> funded protection pledged against it (None: none).
_MAIN_FUNDED: dict[str, float | None] = {
    "L_AT": 600_000.0,
    "L_PAST": 800_000.0,
    "L_SHORT": 300_000.0,
    "L_NOCOLL": None,
    "L_NOGUAR": 600_000.0,
}
_MAIN_GUARANTEED: tuple[str, ...] = ("L_AT", "L_PAST", "L_SHORT", "L_NOCOLL")

#: Main book: loan -> (covered by the funded protection, by the guarantee, uncovered).
_MAIN_PARTS: dict[str, tuple[float, float, float]] = {
    "L_AT": (600_000.0, 400_000.0, 0.0),
    "L_PAST": (800_000.0, 200_000.0, 0.0),
    "L_SHORT": (300_000.0, 400_000.0, 300_000.0),
    "L_NOCOLL": (0.0, 400_000.0, 600_000.0),
    "L_NOGUAR": (600_000.0, 0.0, 400_000.0),
}

_PACKS = {regime: resolve(regime, _REPORTING_DATE[regime]) for regime in _REGIMES}


def _institution_rw(regime: str, cqs: CQS) -> float:
    """CRR Art. 120 Table 3 / PS1/26 Art. 120 Table 3 (ECRA)."""
    table = "institution_rw_crr" if regime == "crr" else "institution_rw_b31_ecra"
    return float(dict(_PACKS[regime].lookup(table).entries)[cqs])


def _corporate_rw(regime: str, cqs: CQS | None) -> float:
    """CRR Art. 122 Table 6 / PS1/26 Art. 122(2) Table 6 (None / UNRATED: unrated)."""
    if regime == "crr":
        key = CQS.UNRATED if cqs is None else cqs
        return float(dict(_PACKS["crr"].lookup("corporate_risk_weights").entries)[key])
    return float(dict(_PACKS["b31"].lookup("b31_corporate_risk_weights").entries)[cqs])


#: r — the unrated corporate obligor; g — the CQS 2 institution guarantor.
_R = {regime: _corporate_rw(regime, None) for regime in _REGIMES}
_G = {regime: _institution_rw(regime, CQS.CQS2) for regime in _REGIMES}


def _life_mapped_rw(regime: str, insurer_rw: float) -> float:
    """CRR / PS1/26 Art. 232(3): the secured weight the insurer's weight maps to."""
    for upper, mapped in _PACKS[regime].banded("life_insurance_secured_rw_map").bands:
        if upper is None or insurer_rw <= float(upper):
            return float(mapped)
    raise AssertionError("the band table has no open top band")


#: Art. 232(3): a 20%-weighted insurer maps to the band holding 20%.
_LIFE_RW = _life_mapped_rw("crr", 0.20)
#: The funded weight per protection type and regime.
_FUNDED_RW: dict[str, dict[str, float]] = {
    "cash": {"crr": 0.0, "b31": 0.0},
    "life": {"crr": _LIFE_RW, "b31": _LIFE_RW},
    "tpd": {regime: _institution_rw(regime, CQS.CQS1) for regime in _REGIMES},
}

#: The carrier each protection type's value rides on, end to end.
_CARRIER: dict[str, str] = {
    "cash": "fcsm_collateral_value",
    "life": "life_ins_collateral_value",
    "tpd": "third_party_deposit_value",
}


def _counterparties() -> pl.DataFrame:
    def corporate(reference: str) -> dict[str, Any]:
        return {
            "counterparty_reference": reference,
            "counterparty_name": reference,
            "entity_type": "corporate",
            "country_code": "GB",
            "is_sme": False,
            "annual_revenue": 500_000_000.0,
        }

    def other(reference: str, entity_type: str) -> dict[str, Any]:
        return {
            "counterparty_reference": reference,
            "counterparty_name": reference,
            "entity_type": entity_type,
            "country_code": "GB",
        }

    return pl.DataFrame(
        [
            corporate(_BORROWER),
            corporate(_BORROWER_A),
            corporate(_CORP_GUARANTOR),
            other(_BANK, "institution"),
            other(_HOLDER, "institution"),
            other(_GOV, "sovereign"),
        ]
    )


def _ratings() -> pl.DataFrame:
    def external(reference: str, cqs: int) -> dict[str, Any]:
        return {
            "rating_reference": f"R_{reference}",
            "counterparty_reference": reference,
            "rating_type": "external",
            "rating_agency": "SP",
            "rating_value": "A",
            "cqs": cqs,
            "rating_date": date(2025, 6, 1),
            "is_solicited": True,
        }

    return pl.DataFrame(
        [external(_BANK, 2), external(_BORROWER_A, 1), external(_CORP_GUARANTOR, 4)]
    )


def _loans(references: list[str], counterparty: dict[str, str] | None = None) -> pl.DataFrame:
    base: dict[str, Any] = {
        "product_type": "TERM_LOAN",
        "book_code": "BANK",
        "value_date": date(2025, 1, 1),
        "maturity_date": date(2031, 1, 1),
        "currency": "GBP",
        "seniority": "senior",
        "risk_type": "FR",
        "interest": 0.0,
        "drawn_amount": _DRAWN,
    }
    owners = counterparty or {}
    return pl.DataFrame(
        [
            {**base, "loan_reference": ref, "counterparty_reference": owners.get(ref, _BORROWER)}
            for ref in references
        ]
    )


def _pledge(loan: str, value: float, kind: str, *, insurer_rw: float = 0.20) -> dict[str, Any]:
    """One funded-protection row of ``kind`` against ``loan`` (``insurer_rw``: life only)."""
    row: dict[str, Any] = {
        "collateral_reference": f"C_{loan}",
        "beneficiary_type": "loan",
        "beneficiary_reference": loan,
        "market_value": value,
        "currency": "GBP",
        "maturity_date": date(2035, 1, 1),
        "liquidation_period_days": 10,
    }
    if kind == "cash":
        return row | {"collateral_type": "cash", "is_eligible_financial_collateral": True}
    if kind == "life":
        return row | {
            "collateral_type": "life_insurance",
            "insurer_risk_weight": insurer_rw,
            "is_eligible_financial_collateral": False,
        }
    if kind == "tpd":
        return row | {
            "collateral_type": "cash",
            "is_eligible_financial_collateral": True,
            "held_by_counterparty_reference": _HOLDER,
            "issuer_type": "institution",
            "issuer_cqs": 1,
        }
    issuer_cqs = {"bond_cqs1": 1, "bond_cqs3": 3}[kind]
    return row | {
        "collateral_type": "bond",
        "issuer_type": "corporate",
        "issuer_cqs": issuer_cqs,
        "is_eligible_financial_collateral": True,
    }


def _guarantee(loan: str, guarantor: str, amount: float = _GUARANTEE) -> dict[str, Any]:
    return {
        "guarantee_reference": f"G_{loan}_{guarantor}",
        "guarantee_type": "guarantee",
        "guarantor": guarantor,
        "currency": "GBP",
        "maturity_date": date(2031, 1, 1),
        "amount_covered": amount,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan,
        "protection_type": "guarantee",
        "includes_restructuring": True,
    }


def _main_bundle(kind: str) -> RawDataBundle:
    """The five-loan main book with ``kind`` funded protection."""
    collateral = pl.DataFrame(
        [_pledge(loan, value, kind) for loan, value in _MAIN_FUNDED.items() if value is not None]
    )
    guarantees = pl.DataFrame([_guarantee(loan, _BANK) for loan in _MAIN_GUARANTEED])
    return make_raw_bundle(
        loans=_loans(list(_MAIN_FUNDED)),
        counterparties=_counterparties(),
        collateral=collateral,
        guarantees=guarantees,
        ratings=_ratings(),
    )


def _order_bundle() -> RawDataBundle:
    """The six-loan order book (Simple Method)."""
    collateral = pl.DataFrame(
        [
            _pledge("L_GDECL", 800_000.0, "cash"),
            _pledge("L_CDECL", 800_000.0, "bond_cqs3"),
            _pledge("L_GFIRST", 900_000.0, "bond_cqs1"),
            _pledge("L_TWO", 600_000.0, "cash"),
            _pledge("M_DECL", 600_000.0, "life", insurer_rw=1.0),
            _pledge("M_POOL", 600_000.0, "cash"),
        ]
    )
    guarantees = pl.DataFrame(
        [
            _guarantee("L_GDECL", _CORP_GUARANTOR),
            _guarantee("L_CDECL", _GOV),
            _guarantee("L_GFIRST", _GOV),
            _guarantee("L_TWO", _BANK),
            _guarantee("L_TWO", _CORP_GUARANTOR),
            _guarantee("M_DECL", _GOV, 600_000.0),
            _guarantee("M_DECL", _CORP_GUARANTOR),
            _guarantee("M_POOL", _GOV),
            _guarantee("M_POOL", _BANK),
        ]
    )
    return make_raw_bundle(
        loans=_loans(
            ["L_GDECL", "L_CDECL", "L_GFIRST", "L_TWO", "M_DECL", "M_POOL"],
            counterparty={"L_CDECL": _BORROWER_A},
        ),
        counterparties=_counterparties(),
        collateral=collateral,
        guarantees=guarantees,
        ratings=_ratings(),
    )


def _config(regime: str, method: CRMCollateralMethod) -> CalculationConfig:
    factory = CalculationConfig.crr if regime == "crr" else CalculationConfig.basel_3_1
    return factory(
        reporting_date=_REPORTING_DATE[regime],
        permission_mode=PermissionMode.STANDARDISED,
        crm_collateral_method=method,
    )


@cache
def _run_main(
    kind: str, method: CRMCollateralMethod, regime: str
) -> tuple[pl.DataFrame, OutputFloorSummary | None]:
    result = PipelineOrchestrator().run_with_data(_main_bundle(kind), _config(regime, method))
    return result.results.collect(), result.output_floor_summary


@cache
def _run_order(regime: str) -> pl.DataFrame:
    result = PipelineOrchestrator().run_with_data(_order_bundle(), _config(regime, _SIMPLE))
    return result.results.collect()


def _loan_rows(results: pl.DataFrame, loan: str) -> pl.DataFrame:
    rows = results.filter(pl.col("parent_exposure_reference") == loan)
    assert rows.height > 0, f"{loan}: no result rows"
    return rows


def _leg(rows: pl.DataFrame, marker: str) -> dict[str, Any]:
    picked = rows.filter(pl.col("exposure_reference").str.contains(marker, literal=True))
    assert picked.height == 1, f"expected one leg matching {marker!r}, got {picked.height}"
    return picked.row(0, named=True)


#: (protection type, collateral method) runs of the main book: cash under the Simple
#: Method; Art. 232 life insurance and third-party deposits under both methods.
_MAIN_RUNS: tuple[tuple[str, CRMCollateralMethod], ...] = (
    ("cash", _SIMPLE),
    ("life", _SIMPLE),
    ("life", _COMPREHENSIVE),
    ("tpd", _SIMPLE),
    ("tpd", _COMPREHENSIVE),
)
_MAIN_IDS = [f"{kind}-{method.value}" for kind, method in _MAIN_RUNS]


def _expected_main(kind: str, regime: str, loan: str) -> float:
    funded, guaranteed, uncovered = _MAIN_PARTS[loan]
    return funded * _FUNDED_RW[kind][regime] + guaranteed * _G[regime] + uncovered * _R[regime]


# =============================================================================
# Main book: each part counted once, at its own weight
# =============================================================================


@pytest.mark.parametrize("loan", list(_MAIN_FUNDED))
@pytest.mark.parametrize(("kind", "method"), _MAIN_RUNS, ids=_MAIN_IDS)
@pytest.mark.parametrize("regime", _REGIMES)
def test_each_part_of_the_loan_is_weighted_once(
    regime: str, kind: str, method: CRMCollateralMethod, loan: str
) -> None:
    """A loan's RWEA is funded x c + guaranteed x g + uncovered x r, absolute.

    Arrange: the main book with ``kind`` funded protection, ``method`` elected.
    Act:     PipelineOrchestrator.run_with_data, SA, per regime.
    Assert:  the loan's RWEA over all its legs equals the hand subdivision.
    Pre-fix (HEAD, measured): cash L_AT / L_PAST 0 and L_SHORT 400,000 in both
             regimes; life and deposit L_AT / L_PAST 200,000 and L_SHORT CRR
             520,000 / B31 480,000.
    """
    # Arrange
    g, r, c = _G[regime], _R[regime], _FUNDED_RW[kind][regime]
    assert c < g < r, f"{regime} {kind}: the book needs c < g < r for its order to be fixed"
    expected = _expected_main(kind, regime, loan)

    # Act
    rows = _loan_rows(_run_main(kind, method, regime)[0], loan)

    # Assert
    assert rows["rwa_final"].sum() == pytest.approx(expected, abs=1e-3), (
        f"{regime} {kind} {method.value} {loan}: RWEA is not the Art. 193(5) subdivision"
    )


@pytest.mark.parametrize("loan", list(_MAIN_GUARANTEED))
@pytest.mark.parametrize(("kind", "method"), _MAIN_RUNS, ids=_MAIN_IDS)
@pytest.mark.parametrize("regime", _REGIMES)
def test_the_guarantor_leg_covers_what_the_funded_protection_leaves(
    regime: str, kind: str, method: CRMCollateralMethod, loan: str
) -> None:
    """The guarantor leg is the guaranteed part at g; the funded value sits on __REM only.

    Arrange: the main book.
    Act:     one run per (book, method, regime).
    Assert:  the guarantor leg's exposure value is the guaranteed part, at the
             guarantor's weight, and holds none of the funded value; the __REM leg
             holds the rest of the loan and all of the funded value.
    """
    # Arrange
    funded_value = _MAIN_FUNDED[loan] or 0.0
    _covered_by_funded, guaranteed, _uncovered = _MAIN_PARTS[loan]
    carrier = _CARRIER[kind]

    # Act
    rows = _loan_rows(_run_main(kind, method, regime)[0], loan)
    guarantor_leg, remainder = _leg(rows, "__G_"), _leg(rows, "__REM")

    # Assert
    assert guarantor_leg["ead_final"] == pytest.approx(guaranteed, abs=1e-6)
    assert guarantor_leg["risk_weight"] == pytest.approx(_G[regime], abs=1e-12)
    assert remainder["ead_final"] == pytest.approx(_DRAWN - guaranteed, abs=1e-6)
    assert (guarantor_leg[carrier] or 0.0) == pytest.approx(0.0, abs=1e-9)
    assert (remainder[carrier] or 0.0) == pytest.approx(funded_value, abs=1e-6)


@pytest.mark.parametrize(("kind", "method"), _MAIN_RUNS, ids=_MAIN_IDS)
@pytest.mark.parametrize("regime", _REGIMES)
def test_book_rwea_and_output_floor_inputs(
    regime: str, kind: str, method: CRMCollateralMethod
) -> None:
    """The book's total RWEA and, under Basel 3.1, the floor's U-TREA and S-TREA with it.

    Arrange: the main book (all SA).
    Act:     one run per (book, method, regime).
    Assert:  total RWEA = the sum of the hand subdivisions; under Basel 3.1 U-TREA
             and S-TREA both equal it.
    Expected: cash CRR 2,000,000 / B31 1,720,000; life and deposit CRR 2,460,000 /
             B31 2,180,000 (each including L_NOGUAR's 400,000 + 600,000 x c).
    Pre-fix (measured on HEAD 6265ce4b): cash CRR 1,600,000 / B31 1,520,000;
             life and deposit CRR 2,240,000 / B31 2,120,000 — under Basel 3.1
             S-TREA understated by the same amount.
    """
    # Arrange
    expected = sum(_expected_main(kind, regime, loan) for loan in _MAIN_FUNDED)

    # Act
    results, floor = _run_main(kind, method, regime)

    # Assert
    assert results["rwa_final"].sum() == pytest.approx(expected, abs=1e-3)
    if regime == "b31":
        assert floor is not None, "Basel 3.1 run published no output-floor summary"
        assert floor.u_trea == pytest.approx(expected, abs=1e-3)
        assert floor.s_trea == pytest.approx(expected, abs=1e-3)


@pytest.mark.parametrize(("kind", "method"), _MAIN_RUNS, ids=_MAIN_IDS)
@pytest.mark.parametrize("regime", _REGIMES)
def test_the_funded_value_is_counted_once_across_the_legs(
    regime: str, kind: str, method: CRMCollateralMethod
) -> None:
    """The raw funded carrier sums to what was pledged, per loan (LESSONS C7).

    Arrange: the main book.
    Act:     one run per (book, method, regime).
    Assert:  for every loan, the legs' funded carrier sums to the pledged value
             (the carrier is capped at the exposure value, which every pledge here
             is within). Pre-fix every guaranteed loan carried it once per leg:
             L_AT 1,200,000 against 600,000 pledged.
    """
    # Arrange
    carrier = _CARRIER[kind]

    # Act
    results = _run_main(kind, method, regime)[0]

    # Assert
    for loan, pledged in _MAIN_FUNDED.items():
        held = _loan_rows(results, loan)[carrier].fill_null(0.0).sum()
        assert held == pytest.approx(pledged or 0.0, abs=1e-6), (
            f"{regime} {kind} {loan}: the legs carry {held}, {pledged} was pledged"
        )


# =============================================================================
# Order book: the order decision, and declines that must not strand the other form
# =============================================================================


def _order_expected(regime: str) -> dict[str, float]:
    r_rated = _corporate_rw(regime, CQS.CQS1)
    bond_cqs1 = _corporate_rw(regime, CQS.CQS1)
    return {
        # 800k cash at 0%; the declined guarantee's 200k part at r.
        "L_GDECL": 200_000.0 * _R[regime],
        # The bond is declined (weighted above r 20%); the 0% guarantee covers 400k.
        "L_CDECL": 400_000.0 * 0.0 + 600_000.0 * r_rated,
        # Guarantee-first: 400k at 0%, the bond covers the 600k left at 20%.
        "L_GFIRST": 400_000.0 * 0.0 + 600_000.0 * bond_cqs1,
        # 600k cash at 0%, the beneficial guarantor covers the 400k left.
        "L_TWO": 400_000.0 * _G[regime],
        # Per guarantee: the 0% government covers 600k before the policy (70%),
        # the declined corporate after it, so the policy covers the 400k left.
        "M_DECL": 600_000.0 * 0.0 + 400_000.0 * _life_mapped_rw(regime, 1.0),
        # The government ties with the cash (0%) and covers before it; the cash
        # covers the 600k left, so the institution (after it) covers nothing.
        "M_POOL": 0.0,
    }


@pytest.mark.parametrize("loan", ["L_GDECL", "L_CDECL", "L_GFIRST", "L_TWO", "M_DECL", "M_POOL"])
@pytest.mark.parametrize("regime", _REGIMES)
def test_the_lower_weight_covers_first_and_a_decline_strands_nothing(
    regime: str, loan: str
) -> None:
    """Each order-book loan's RWEA, absolute.

    Arrange: the order book, Simple Method.
    Act:     one run per regime.
    Assert:  the RWEA of the most beneficial subdivision. Pre-fix (HEAD, measured):
             L_GDECL 0, L_TWO 0 (the cash on every leg); L_CDECL and L_GFIRST
             already gave 120,000, the guarantor leg's inflated weight being
             overridden by its own substitution — they guard the fix's order
             choice: a funded-first-only fix measures L_CDECL 160,000 and
             L_GFIRST 180,000. M_DECL 280,000 and M_POOL 0 were also right on
             HEAD, only through the double count; they guard the per-guarantee
             order: one order for all of an exposure's guarantees measures
             M_DECL 400,000 (both regimes) and M_POOL CRR 100,000 / B31 60,000.
    """
    # Arrange
    expected = _order_expected(regime)[loan]

    # Act
    rows = _loan_rows(_run_order(regime), loan)

    # Assert
    assert rows["rwa_final"].sum() == pytest.approx(expected, abs=1e-3), (
        f"{regime} {loan}: RWEA {rows['rwa_final'].sum()} is not the most beneficial "
        f"subdivision {expected}"
    )


@pytest.mark.parametrize("regime", _REGIMES)
def test_order_book_adequacy(regime: str) -> None:
    """The order book reaches the paths it claims to (LESSONS C11).

    Arrange: the order book.
    Act:     one run per regime.
    Assert:  L_GDECL's guarantor is eligible at the obligor's weight, so the
             benefit test declines it; L_CDECL's collateral is declined
             (P1.346) while its guarantee is recognised; L_GFIRST's guarantee is
             recognised at 0% and its bond is substituted; L_TWO has two
             guarantor legs, one declined; M_DECL and M_POOL re-size only the
             guarantee placed after the funded protection.
    """
    # Arrange / Act
    results = _run_order(regime)

    # Assert
    gdecl = _leg(_loan_rows(results, "L_GDECL"), "__G_")
    assert gdecl["guarantor_rw"] == pytest.approx(_R[regime], abs=1e-12), (
        "the guarantor must be eligible and weighted at the obligor's weight"
    )
    assert gdecl["is_guarantee_beneficial"] is False

    cdecl = _loan_rows(results, "L_CDECL")
    assert _leg(cdecl, "__G_")["is_guarantee_beneficial"] is True
    assert _leg(cdecl, "__REM")["fcsm_substitution_applied"] is False

    gfirst = _loan_rows(results, "L_GFIRST")
    assert _leg(gfirst, "__G_")["guarantor_rw"] == pytest.approx(0.0, abs=1e-12)
    assert _leg(gfirst, "__REM")["fcsm_substitution_applied"] is True

    two = _loan_rows(results, "L_TWO")
    guarantor_legs = two.filter(pl.col("exposure_reference").str.contains("__G_"))
    assert guarantor_legs.height == 2
    assert sorted(guarantor_legs["is_guarantee_beneficial"].to_list()) == [False, True]

    # M_DECL: the government covers its whole 600,000 at 0%; the declined
    # corporate's leg gives everything up to __REM, where the policy sits.
    m_decl = _loan_rows(results, "M_DECL")
    assert _leg(m_decl, f"__G_{_GOV}")["ead_final"] == pytest.approx(600_000.0, abs=1e-6)
    assert _leg(m_decl, f"__G_{_CORP_GUARANTOR}")["ead_final"] == pytest.approx(0.0, abs=1e-6)
    assert _leg(m_decl, "__REM")["ead_final"] == pytest.approx(400_000.0, abs=1e-6)

    # M_POOL: the government keeps its 400,000, the institution gives all of its up.
    m_pool = _loan_rows(results, "M_POOL")
    assert _leg(m_pool, f"__G_{_GOV}")["ead_final"] == pytest.approx(400_000.0, abs=1e-6)
    assert _leg(m_pool, f"__G_{_BANK}")["ead_final"] == pytest.approx(0.0, abs=1e-6)
    assert _leg(m_pool, "__REM")["ead_final"] == pytest.approx(600_000.0, abs=1e-6)


# =============================================================================
# Where the fix lowers RWEA: a guarantee covering the whole loan beside cheaper
# funded protection, and a life policy mapped above the obligor's weight
# =============================================================================

#: Cover book: loan -> (funded protection kind, guarantee from the CQS 2 institution);
#: each with 600,000 of funded protection, so GA >= E and the split leaves __REM at 0.
_COVER_LOANS: dict[str, tuple[str, float]] = {
    "F_CASH": ("cash", 1_000_000.0),
    "F_LIFE": ("life", 1_000_000.0),
    "O_CASH": ("cash", 1_200_000.0),
    "O_LIFE": ("life", 1_200_000.0),
}
_COVER_FUNDED = 600_000.0

#: Over book: loan -> the insurer's weight of its 600,000 life policy (mapped above
#: the CQS 1 obligor's 20%); each also carries the institution's 400,000 guarantee.
_OVER_INSURER_RW: dict[str, float] = {"V_LIFE70": 1.0, "V_LIFE35": 0.5}


def _cover_bundle() -> RawDataBundle:
    collateral = pl.DataFrame(
        [_pledge(loan, _COVER_FUNDED, kind) for loan, (kind, _ga) in _COVER_LOANS.items()]
    )
    guarantees = pl.DataFrame(
        [_guarantee(loan, _BANK, amount) for loan, (_kind, amount) in _COVER_LOANS.items()]
    )
    return make_raw_bundle(
        loans=_loans(list(_COVER_LOANS)),
        counterparties=_counterparties(),
        collateral=collateral,
        guarantees=guarantees,
        ratings=_ratings(),
    )


def _over_bundle() -> RawDataBundle:
    collateral = pl.DataFrame(
        [
            _pledge(loan, 600_000.0, "life", insurer_rw=insurer)
            for loan, insurer in _OVER_INSURER_RW.items()
        ]
    )
    guarantees = pl.DataFrame([_guarantee(loan, _BANK) for loan in _OVER_INSURER_RW])
    return make_raw_bundle(
        loans=_loans(
            list(_OVER_INSURER_RW), counterparty=dict.fromkeys(_OVER_INSURER_RW, _BORROWER_A)
        ),
        counterparties=_counterparties(),
        collateral=collateral,
        guarantees=guarantees,
        ratings=_ratings(),
    )


@cache
def _run_cover(regime: str) -> pl.DataFrame:
    result = PipelineOrchestrator().run_with_data(_cover_bundle(), _config(regime, _SIMPLE))
    return result.results.collect()


@cache
def _run_over(regime: str, method: CRMCollateralMethod) -> pl.DataFrame:
    result = PipelineOrchestrator().run_with_data(_over_bundle(), _config(regime, method))
    return result.results.collect()


@pytest.mark.parametrize("loan", list(_COVER_LOANS))
@pytest.mark.parametrize("regime", _REGIMES)
def test_a_guarantee_covering_the_whole_loan_leaves_the_funded_part_to_the_collateral(
    regime: str, loan: str
) -> None:
    """GA >= E: the funded protection (cheaper than g) covers 600,000, the guarantee 400,000.

    Arrange: the cover book, Simple Method — 1,000,000 to the unrated corporate,
             600,000 of cash (0%) or of a life policy (20% insurer -> 20%), and a
             1,000,000 or 1,200,000 guarantee from the CQS 2 institution, which
             alone covers the whole loan, so the CRM split leaves __REM at EAD 0.
    Act:     PipelineOrchestrator.run_with_data, per regime.
    Assert:  RWEA = 600,000 x c + 400,000 x g, absolute (CRR cash 200,000 / life
             320,000; B31 cash 120,000 / life 240,000); the guarantor leg is
             re-sized to 400,000 and __REM grown to 600,000.
    Pre-fix (main ed77d78b, measured): CRR cash 400,000 / life 500,000; B31
             300,000 both — the guarantor leg read the whole funded value against
             its 1,000,000, and the guarantee covered the lot. The fix LOWERS
             RWEA here: the owner's most-beneficial order lets the cheaper funded
             protection cover first.
    """
    # Arrange
    kind, _amount = _COVER_LOANS[loan]
    c, g = _FUNDED_RW[kind][regime], _G[regime]
    assert c < g, f"{regime} {kind}: the funded protection must be the cheaper one"
    expected = _COVER_FUNDED * c + (_DRAWN - _COVER_FUNDED) * g

    # Act
    rows = _loan_rows(_run_cover(regime), loan)

    # Assert
    assert rows["rwa_final"].sum() == pytest.approx(expected, abs=1e-3), (
        f"{regime} {loan}: RWEA {rows['rwa_final'].sum()} is not the most beneficial {expected}"
    )
    assert _leg(rows, "__G_")["ead_final"] == pytest.approx(_DRAWN - _COVER_FUNDED, abs=1e-6)
    assert _leg(rows, "__REM")["ead_final"] == pytest.approx(_COVER_FUNDED, abs=1e-6)


@pytest.mark.parametrize("method", [_SIMPLE, _COMPREHENSIVE], ids=lambda m: m.value)
@pytest.mark.parametrize("loan", list(_OVER_INSURER_RW))
@pytest.mark.parametrize("regime", _REGIMES)
def test_a_life_policy_weighted_above_the_obligor_stays_off_the_guarantor_leg(
    regime: str, loan: str, method: CRMCollateralMethod
) -> None:
    """The guarantor leg is weighted as the obligor, not at the policy's weight.

    Arrange: the over book — 1,000,000 to the CQS 1 corporate (r 20%), the CQS 2
             institution's 400,000 (g CRR 50% / B31 30%, above r: declined) and a
             600,000 life policy whose insurer (100% / 50%) maps to 70% / 35%.
    Act:     PipelineOrchestrator.run_with_data, per regime and collateral method.
    Assert:  RWEA = 400,000 x r + 600,000 x the mapped weight, absolute
             (V_LIFE70 500,000, V_LIFE35 290,000, both regimes); the guarantor
             leg holds no policy value and is declined.
    Pre-fix (main ed77d78b, measured, both methods): CRR V_LIFE70 620,000 /
             V_LIFE35 350,000; B31 540,000 / 330,000 — the guarantor leg read the
             600,000 policy against its 400,000, took the mapped weight as its
             unprotected weight and then the guarantee's g below it. The fix
             LOWERS RWEA here: the double-counted policy raised the weight.
    """
    # Arrange
    r = _corporate_rw(regime, CQS.CQS1)
    mapped = _life_mapped_rw(regime, _OVER_INSURER_RW[loan])
    assert _G[regime] > r, f"{regime}: the guarantee must be declined (g above r)"
    assert mapped > r, f"{regime} {loan}: the policy must be weighted above the obligor"
    expected = 400_000.0 * r + 600_000.0 * mapped

    # Act
    rows = _loan_rows(_run_over(regime, method), loan)
    guarantor_leg = _leg(rows, "__G_")

    # Assert
    assert rows["rwa_final"].sum() == pytest.approx(expected, abs=1e-3), (
        f"{regime} {method.value} {loan}: RWEA {rows['rwa_final'].sum()} is not {expected}"
    )
    assert (guarantor_leg["life_ins_collateral_value"] or 0.0) == pytest.approx(0.0, abs=1e-9)
    assert guarantor_leg["is_guarantee_beneficial"] is False


# =============================================================================
# Basel 3.1 output floor: an F-IRB row's SA-equivalent (S-TREA)
# =============================================================================

#: F-IRB book: loan -> Simple-Method cash (None: none); I_AT and I_NOCOLL guaranteed.
_FIRB_CASH: dict[str, float | None] = {"I_AT": 600_000.0, "I_NOGUAR": 600_000.0, "I_NOCOLL": None}
_FIRB_GUARANTEED: tuple[str, ...] = ("I_AT", "I_NOCOLL")
_FIRB_MODEL = "M_P493_CORP"


def _firb_inputs(borrower: str, rating: str, pd: float) -> dict[str, pl.DataFrame]:
    """Counterparties, ratings and permissions putting ``borrower`` on F-IRB (PD ``pd``)."""
    counterparties = _counterparties().with_columns(
        pl.when(pl.col("counterparty_reference") == borrower)
        .then(pl.lit(600_000_000.0))
        .otherwise(pl.col("annual_revenue"))
        .alias("annual_revenue")
    )
    ratings = pl.concat(
        [
            _ratings().with_columns(
                pl.lit(None, dtype=pl.Float64).alias("pd"), pl.lit(None).alias("model_id")
            ),
            pl.DataFrame(
                [
                    {
                        "rating_reference": f"R_FIRB_{borrower}",
                        "counterparty_reference": borrower,
                        "rating_type": "internal",
                        "rating_agency": "internal",
                        "rating_value": rating,
                        "cqs": None,
                        "rating_date": date(2026, 1, 2),
                        "is_solicited": False,
                        "pd": pd,
                        "model_id": _FIRB_MODEL,
                    }
                ]
            ),
        ],
        how="diagonal_relaxed",
    )
    permissions = pl.DataFrame(
        [
            {
                "model_id": _FIRB_MODEL,
                "exposure_class": "corporate",
                "approach": "foundation_irb",
                "country_codes": None,
                "excluded_book_codes": None,
            }
        ]
    )
    return {"counterparties": counterparties, "ratings": ratings, "model_permissions": permissions}


def _firb_bundle() -> RawDataBundle:
    collateral = pl.DataFrame(
        [_pledge(loan, cash, "cash") for loan, cash in _FIRB_CASH.items() if cash is not None]
    )
    guarantees = pl.DataFrame([_guarantee(loan, _BANK) for loan in _FIRB_GUARANTEED])
    return make_raw_bundle(
        loans=_loans(list(_FIRB_CASH)),
        collateral=collateral,
        guarantees=guarantees,
        **_firb_inputs(_BORROWER, "4B", 0.01),
    )


@cache
def _run_firb() -> tuple[pl.DataFrame, OutputFloorSummary | None]:
    config = CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE["b31"],
        permission_mode=PermissionMode.IRB,
        crm_collateral_method=_SIMPLE,
    )
    result = PipelineOrchestrator().run_with_data(_firb_bundle(), config)
    return result.results.collect(), result.output_floor_summary


def test_b31_firb_sa_equivalent_counts_the_cash_once() -> None:
    """An F-IRB row's SA-equivalent weights each part once, so S-TREA rises.

    Arrange: three 1,000,000 F-IRB loans to the corporate (PD 1%), Simple Method
             elected for the SA-equivalent: I_AT 600,000 cash + the 400,000
             guarantee, I_NOGUAR 600,000 cash alone, I_NOCOLL the guarantee alone.
    Act:     PipelineOrchestrator.run_with_data, Basel 3.1, IRB permission.
    Assert:  I_AT's guarantor leg has no cash and an SA-equivalent of 400,000 x g,
             its __REM leg is all cash (0%); S-TREA = 1,240,000 =
             400,000 g + 0 + 400,000 g + 600,000 r + 600,000 x 0% + 400,000 r.
    Pre-fix (measured): I_AT's guarantor leg read the 600,000 cash against its
             400,000, SA-equivalent 0, and S-TREA was 1,120,000. The IRB legs'
             own RWEA (U-TREA) does not move: they are sized on the IRB exposure
             value and the Simple-Method value is not an IRB input.
    """
    # Arrange
    g, r = _G["b31"], _R["b31"]
    expected_s_trea = 400_000.0 * g + 400_000.0 * g + 600_000.0 * r + 400_000.0 * r

    # Act
    results, floor = _run_firb()
    legs = _loan_rows(results, "I_AT")
    guarantor_leg, remainder = _leg(legs, "__G_"), _leg(legs, "__REM")

    # Assert
    assert guarantor_leg["approach_applied"] == "foundation_irb", "the book did not reach F-IRB"
    assert (guarantor_leg["fcsm_collateral_value"] or 0.0) == pytest.approx(0.0, abs=1e-9)
    assert guarantor_leg["sa_rwa"] == pytest.approx(400_000.0 * g, abs=1e-3)
    assert remainder["sa_rwa"] == pytest.approx(0.0, abs=1e-3)
    assert floor is not None, "Basel 3.1 run published no output-floor summary"
    assert floor.s_trea == pytest.approx(expected_s_trea, abs=1e-3)


def _firb_over_bundle() -> RawDataBundle:
    """The over book's two loans, on F-IRB (the CQS 1 corporate, PD 0.1%)."""
    collateral = pl.DataFrame(
        [
            _pledge(loan, 600_000.0, "life", insurer_rw=insurer)
            for loan, insurer in _OVER_INSURER_RW.items()
        ]
    )
    guarantees = pl.DataFrame([_guarantee(loan, _BANK) for loan in _OVER_INSURER_RW])
    return make_raw_bundle(
        loans=_loans(
            list(_OVER_INSURER_RW), counterparty=dict.fromkeys(_OVER_INSURER_RW, _BORROWER_A)
        ),
        collateral=collateral,
        guarantees=guarantees,
        **_firb_inputs(_BORROWER_A, "2", 0.001),
    )


@cache
def _run_firb_over(
    method: CRMCollateralMethod,
) -> tuple[pl.DataFrame, OutputFloorSummary | None]:
    config = CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE["b31"],
        permission_mode=PermissionMode.IRB,
        crm_collateral_method=method,
    )
    result = PipelineOrchestrator().run_with_data(_firb_over_bundle(), config)
    return result.results.collect(), result.output_floor_summary


@pytest.mark.parametrize("method", [_SIMPLE, _COMPREHENSIVE], ids=lambda m: m.value)
def test_b31_firb_sa_equivalent_keeps_the_life_policy_off_the_guarantor_leg(
    method: CRMCollateralMethod,
) -> None:
    """The over book on F-IRB: S-TREA FALLS to the subdivision's SA-equivalent.

    Arrange: the over book's two loans to the CQS 1 corporate on F-IRB (PD 0.1%),
             each with the institution's 400,000 guarantee and a 600,000 life policy
             mapped to 70% / 35%.
    Act:     PipelineOrchestrator.run_with_data, Basel 3.1, IRB permission.
    Assert:  each loan's SA-equivalent is 400,000 x r + 600,000 x the mapped weight
             (500,000 + 290,000), so S-TREA = 790,000; the guarantor legs hold no
             policy value.
    Pre-fix (main ed77d78b, measured, both methods): S-TREA 870,000 (540,000 +
             330,000). U-TREA stays 634,952.48: the IRB legs are sized on the IRB
             exposure value and the policy value is not an IRB input here. The fix
             LOWERS S-TREA (the engine/sa path the floor reads, LESSONS D1).
    """
    # Arrange
    r = _corporate_rw("b31", CQS.CQS1)
    expected = {
        loan: 400_000.0 * r + 600_000.0 * _life_mapped_rw("b31", insurer)
        for loan, insurer in _OVER_INSURER_RW.items()
    }

    # Act
    results, floor = _run_firb_over(method)

    # Assert
    for loan, sa_rwa in expected.items():
        legs = _loan_rows(results, loan)
        guarantor_leg = _leg(legs, "__G_")
        assert guarantor_leg["approach_applied"] == "foundation_irb", "the book did not reach F-IRB"
        assert (guarantor_leg["life_ins_collateral_value"] or 0.0) == pytest.approx(0.0, abs=1e-9)
        assert legs["sa_rwa"].sum() == pytest.approx(sa_rwa, abs=1e-3), loan
    assert floor is not None, "Basel 3.1 run published no output-floor summary"
    assert floor.s_trea == pytest.approx(sum(expected.values()), abs=1e-3)
