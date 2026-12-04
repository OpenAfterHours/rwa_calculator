"""
P1.494 — a ``collateral_links`` row naming a third-party deposit, or naming no
item at all, no longer fails the CRM stage. End to end, both regimes.

Pipeline position:
    Loader -> HierarchyResolver -> Classifier -> CRMProcessor (Step 3.65 deposit
        split, Step 3.7 link allocation, Step 4c deposit substitution)
        -> SACalculator -> OutputAggregator

The rule: a deposit held by a third-party institution "may be treated as a
guarantee by the third party institution" (CRR Art. 232(1); PS1/26 Art. 232(1):
"may treat ... as a guarantee provided by the third party institution"), and a
firm "may choose to disregard any item of credit protection" (PS1/26 Art.
193(2A)). Owner decision 2026-11-30 (own pointer only): the deposit's OWN
beneficiary pair decides which exposure it protects, its ``collateral_links``
rows are not used, and they are reported - one CRM032 WARNING per deposit.
Honouring the links (the Art. 193(7) subdivision) would lower RWA and is left to
the owner. A link naming an item the link allocator does not hold - one with no
collateral row, or own-issue collateral the CRM stage removed first (CRM015) -
gets no slice and is reported (CRM009 WARNING, beside the input gate's CRM009
ERROR for the first); so does a link whose ``collateral_reference`` is null. A
reference stated on an own-bank row AND a deposit row (DQ004) keeps its links
for the own-bank row, as on the main tree.

Before the fix every linked variant below (and the orphan, null-reference and
own-issue links) returned an EMPTY results ledger and one ``PIPELINE_CRM_PROCESSOR`` error
("'<' not supported between instances of 'float' and 'NoneType'",
``link_allocation.py::_residual_fill``), in both regimes, whatever the deposit's
own pair said.

Book (reporting date per regime): two GBP 1,000,000 drawn senior term loans
LN_B and LN_C to one unrated large corporate; one GBP 400,000 cash deposit C1
held by a CQS 2 institution (``held_by_counterparty_reference`` set,
``issuer_type`` institution, ``issuer_cqs`` 2). Risk weights from the resolved
pack (LESSONS A4): g = CQS 2 institution (CRR Art. 120 Table 3 / PS1/26 Art.
120 Table 3 ECRA), r = unrated corporate (Art. 122(2)). The SA blend gives the
deposit-protected loan 400,000 x g + 600,000 x r:

    variant                  own pair       links          LN_B RWEA          LN_C RWEA
    control                  loan LN_B      none           CRR 800k / B31 720k  1,000,000
    pair_at_loan_link_same   loan LN_B      C1 -> LN_B     800k / 720k (once)   1,000,000
    pair_at_loan_link_other  loan LN_B      C1 -> LN_C     800k / 720k          1,000,000
    pair_null_link           (null)         C1 -> LN_B     1,000,000            1,000,000
    pair_at_cp_link          counterparty   C1 -> LN_B     1,000,000            1,000,000

Crediting the deposit twice on LN_B (own pair AND link) would give CRR 600,000 /
B31 440,000. Honouring the link to LN_C would lower LN_C below 1,000,000. The
counterparty-level pair giving no relief is today's behaviour, unchanged here
(a named residual: the deposit substitution joins its pair on exposure
references only).

References:
- CRR Art. 200(a), 212(1), 232(1); PS1/26 Art. 193(2A), 193(7), 200(1)(a),
  212(1), 232(1)
- tests/unit/crm/test_p1_494_link_to_absent_item.py (the allocator and the
  deposit-link filter on their own)
"""

from __future__ import annotations

from datetime import date
from functools import cache
from typing import TYPE_CHECKING, Any

import polars as pl
import pytest

from rwa_calc.api import CreditRiskCalc
from rwa_calc.api.export import ResultExporter
from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.config import CalculationConfig, PermissionMode
from rwa_calc.contracts.errors import CalculationError, ErrorSeverity
from rwa_calc.domain.enums import CQS
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.rulebook.resolve import resolve
from rwa_filer.xbrl.reader import read_instance
from tests.fixtures.raw_bundle import make_raw_bundle

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_calc.api.models import CalculationResponse

_REGIMES: tuple[str, ...] = ("crr", "b31")
_REPORTING_DATE: dict[str, date] = {"crr": date(2026, 6, 30), "b31": date(2027, 6, 30)}

_DRAWN = 1_000_000.0
_DEPOSIT = 400_000.0
_BORROWER = "CP_P494_CORP"
_HOLDER = "CP_P494_BANK"
_LOANS: tuple[str, ...] = ("LN_B", "LN_C")

#: The deposit-link CRM032 code and the link-allocator / input-gate CRM009 code.
_CRM032 = "CRM032"
_CRM009 = "CRM009"

_PACKS = {regime: resolve(regime, _REPORTING_DATE[regime]) for regime in _REGIMES}

#: g - the CQS 2 holder institution: CRR Art. 120 Table 3 / PS1/26 Art. 120 Table 3 (ECRA).
_HOLDER_RW: dict[str, float] = {
    "crr": float(dict(_PACKS["crr"].lookup("institution_rw_crr").entries)[CQS.CQS2]),
    "b31": float(dict(_PACKS["b31"].lookup("institution_rw_b31_ecra").entries)[CQS.CQS2]),
}
#: r - the unrated corporate obligor: CRR Art. 122(2) / PS1/26 Art. 122(2).
_OBLIGOR_RW: dict[str, float] = {
    "crr": float(dict(_PACKS["crr"].lookup("corporate_risk_weights").entries)[CQS.UNRATED]),
    "b31": float(dict(_PACKS["b31"].lookup("b31_corporate_risk_weights").entries)[None]),
}

#: variant -> (own pair (type, reference) or None, link beneficiaries of C1 or None
#: for no links table, the loan the deposit protects or None).
_VARIANTS: dict[str, tuple[tuple[str, str] | None, tuple[str, ...] | None, str | None]] = {
    "control": (("loan", "LN_B"), None, "LN_B"),
    "pair_at_loan_link_same": (("loan", "LN_B"), ("LN_B",), "LN_B"),
    "pair_at_loan_link_other": (("loan", "LN_B"), ("LN_C",), "LN_B"),
    "pair_null_link": (None, ("LN_B",), None),
    "pair_at_cp_link": (("counterparty", _BORROWER), ("LN_B",), None),
}
_LINKED_VARIANTS: tuple[str, ...] = tuple(v for v, spec in _VARIANTS.items() if spec[1])


def _counterparties() -> pl.DataFrame:
    return pl.DataFrame(
        [
            {
                "counterparty_reference": _BORROWER,
                "counterparty_name": _BORROWER,
                "entity_type": "corporate",
                "country_code": "GB",
                "is_sme": False,
                "annual_revenue": 500_000_000.0,
            },
            {
                "counterparty_reference": _HOLDER,
                "counterparty_name": _HOLDER,
                "entity_type": "institution",
                "country_code": "GB",
            },
        ]
    )


def _loans() -> pl.DataFrame:
    base: dict[str, Any] = {
        "product_type": "TERM_LOAN",
        "book_code": "BANK",
        "counterparty_reference": _BORROWER,
        "value_date": date(2025, 1, 1),
        "maturity_date": date(2031, 1, 1),
        "currency": "GBP",
        "seniority": "senior",
        "risk_type": "FR",
        "interest": 0.0,
        "drawn_amount": _DRAWN,
    }
    return pl.DataFrame([{**base, "loan_reference": loan} for loan in _LOANS])


def _collateral_row(reference: str, pair: tuple[str, str] | None, *, held: bool) -> dict:
    holder: dict[str, Any] = (
        {"held_by_counterparty_reference": _HOLDER, "issuer_type": "institution", "issuer_cqs": 2}
        if held
        else {"held_by_counterparty_reference": None, "issuer_type": None, "issuer_cqs": None}
    )
    return {
        "collateral_reference": reference,
        "beneficiary_type": pair[0] if pair else None,
        "beneficiary_reference": pair[1] if pair else None,
        "collateral_type": "cash",
        "is_eligible_financial_collateral": True,
        "market_value": _DEPOSIT,
        "currency": "GBP",
        "maturity_date": date(2035, 1, 1),
        "liquidation_period_days": 10,
        **holder,
    }


_COLLATERAL_SCHEMA = {
    "beneficiary_type": pl.String,
    "beneficiary_reference": pl.String,
    "held_by_counterparty_reference": pl.String,
    "issuer_type": pl.String,
    "issuer_cqs": pl.Int64,
}


def _links(pairs: list[tuple[str | None, str]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "collateral_reference": [c for c, _ in pairs],
            "beneficiary_type": ["loan"] * len(pairs),
            "beneficiary_reference": [b for _, b in pairs],
        },
        schema_overrides={"collateral_reference": pl.String},
    )


def _deposit_bundle(variant: str) -> RawDataBundle:
    pair, links, _protected = _VARIANTS[variant]
    collateral = pl.DataFrame(
        [_collateral_row("C1", pair, held=True)], schema_overrides=_COLLATERAL_SCHEMA
    )
    return make_raw_bundle(
        loans=_loans(),
        counterparties=_counterparties(),
        collateral=collateral,
        collateral_links=_links([("C1", b) for b in links]) if links else None,
    )


def _orphan_bundle() -> RawDataBundle:
    """Own-bank cash C2 linked to LN_B, plus a link naming C_MISSING (no row)."""
    collateral = pl.DataFrame(
        [_collateral_row("C2", ("loan", "LN_B"), held=False)],
        schema_overrides=_COLLATERAL_SCHEMA,
    )
    return make_raw_bundle(
        loans=_loans(),
        counterparties=_counterparties(),
        collateral=collateral,
        collateral_links=_links([("C2", "LN_B"), ("C_MISSING", "LN_C")]),
    )


def _null_reference_bundle() -> RawDataBundle:
    """Own-bank cash C2 linked to LN_B, plus a link whose collateral_reference is null."""
    collateral = pl.DataFrame(
        [_collateral_row("C2", ("loan", "LN_B"), held=False)],
        schema_overrides=_COLLATERAL_SCHEMA,
    )
    return make_raw_bundle(
        loans=_loans(),
        counterparties=_counterparties(),
        collateral=collateral,
        collateral_links=_links([("C2", "LN_B"), (None, "LN_C")]),
    )


def _shared_reference_bundle() -> RawDataBundle:
    """One reference X on two rows (DQ004): own-bank cash and a third-party deposit.

    The own-bank row has an empty own pair and is linked to LN_C; the deposit row's
    own pair names LN_B. The link belongs to the own-bank row, which the allocator
    still holds after the deposit leaves the frame (Step 3.65).
    """
    collateral = pl.DataFrame(
        [
            _collateral_row("X", None, held=False),
            _collateral_row("X", ("loan", "LN_B"), held=True),
        ],
        schema_overrides=_COLLATERAL_SCHEMA,
    )
    return make_raw_bundle(
        loans=_loans(),
        counterparties=_counterparties(),
        collateral=collateral,
        collateral_links=_links([("X", "LN_C")]),
    )


def _own_issue_bundle() -> RawDataBundle:
    """A bond issued by the obligor, own pair at LN_B and linked to both loans.

    The own-issue gate (CRR / PS1/26 Art. 194(4); CRM015) removes the item at CRM
    Step 3.6, before the link split - the third way an item leaves the frame the
    allocator receives.
    """
    row = _collateral_row("C_OWN", ("loan", "LN_B"), held=False)
    row.update(
        collateral_type="corporate_bond",
        issuer_type="corporate",
        issuer_cqs=2,
        issuer_counterparty_reference=_BORROWER,
        residual_maturity_years=3.0,
    )
    collateral = pl.DataFrame(
        [row],
        schema_overrides={**_COLLATERAL_SCHEMA, "issuer_counterparty_reference": pl.String},
    )
    return make_raw_bundle(
        loans=_loans(),
        counterparties=_counterparties(),
        collateral=collateral,
        collateral_links=_links([("C_OWN", "LN_B"), ("C_OWN", "LN_C")]),
    )


_SPECIAL_BUNDLES = {
    "orphan": _orphan_bundle,
    "null_reference": _null_reference_bundle,
    "shared_reference": _shared_reference_bundle,
    "own_issue": _own_issue_bundle,
}


def _config(regime: str) -> CalculationConfig:
    factory = CalculationConfig.crr if regime == "crr" else CalculationConfig.basel_3_1
    return factory(
        reporting_date=_REPORTING_DATE[regime], permission_mode=PermissionMode.STANDARDISED
    )


@cache
def _run(regime: str, variant: str) -> tuple[dict[str, float], tuple[CalculationError, ...]]:
    """(loan -> RWEA, errors) for one variant through PipelineOrchestrator."""
    special = _SPECIAL_BUNDLES.get(variant)
    bundle = special() if special else _deposit_bundle(variant)
    result = PipelineOrchestrator().run_with_data(bundle, _config(regime))
    ledger = result.results.collect()
    rwea = (
        {row["exposure_reference"]: row["rwa_final"] for row in ledger.iter_rows(named=True)}
        if ledger.height
        else {}
    )
    return rwea, tuple(result.errors)


def _pipeline_errors(errors: tuple[CalculationError, ...]) -> list[str]:
    return [f"{e.code}: {e.message}" for e in errors if e.code.startswith("PIPELINE_")]


def _expected_rwea(regime: str, variant: str) -> dict[str, float]:
    protected = _VARIANTS[variant][2]
    g, r = _HOLDER_RW[regime], _OBLIGOR_RW[regime]
    return {
        loan: (_DEPOSIT * g + (_DRAWN - _DEPOSIT) * r) if loan == protected else _DRAWN * r
        for loan in _LOANS
    }


# ---------------------------------------------------------------------------
# A third-party deposit: its own pair governs, its links are reported
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("variant", list(_VARIANTS))
@pytest.mark.parametrize("regime", _REGIMES)
def test_the_run_completes_with_no_pipeline_error(regime: str, variant: str) -> None:
    """Every variant produces both loans and no ``PIPELINE_*`` error.

    Arrange: the two-loan book with the variant's deposit and links.
    Act:     PipelineOrchestrator.run_with_data, SA.
    Assert:  both loans are in the ledger, and no stage failed.
    Pre-fix: every linked variant returned no rows and PIPELINE_CRM_PROCESSOR.
    """
    # Arrange / Act
    rwea, errors = _run(regime, variant)

    # Assert
    assert not _pipeline_errors(errors), f"{regime} {variant}: {_pipeline_errors(errors)}"
    assert set(rwea) == set(_LOANS), f"{regime} {variant}: ledger holds {sorted(rwea)}"


@pytest.mark.parametrize("variant", list(_VARIANTS))
@pytest.mark.parametrize("regime", _REGIMES)
def test_the_deposit_protects_what_its_own_pair_names_once(regime: str, variant: str) -> None:
    """Each loan's RWEA, absolute: the own pair decides, credited once, links unused.

    Arrange: the variant; g and r from the resolved pack.
    Act:     one run per regime.
    Assert:  the loan the own pair names takes 400,000 x g + 600,000 x r, every
             other loan 1,000,000 x r (CRR 800,000 / B31 720,000 against
             1,000,000).
    """
    # Arrange
    g, r = _HOLDER_RW[regime], _OBLIGOR_RW[regime]
    assert g < r, f"{regime}: the holder's weight must be beneficial or nothing is substituted"
    expected = _expected_rwea(regime, variant)

    # Act
    rwea, _errors = _run(regime, variant)

    # Assert
    for loan in _LOANS:
        assert loan in rwea, f"{regime} {variant}: {loan} is not in the ledger"
        assert rwea[loan] == pytest.approx(expected[loan], abs=1e-3), (
            f"{regime} {variant} {loan}: RWEA {rwea[loan]} != {expected[loan]}"
        )


@pytest.mark.parametrize("regime", _REGIMES)
def test_the_hand_derived_figures(regime: str) -> None:
    """The protected loan's figure, stated: CRR 800,000 / Basel 3.1 720,000.

    Guards the pack-derived expectation above against a pack that drifts with
    the engine (LESSONS B3): 400,000 x 50% + 600,000 x 100% under CRR,
    400,000 x 30% + 600,000 x 100% under Basel 3.1.
    """
    # Arrange
    stated = {"crr": 800_000.0, "b31": 720_000.0}

    # Act
    rwea, _errors = _run(regime, "pair_at_loan_link_same")

    # Assert
    assert rwea.get("LN_B") == pytest.approx(stated[regime], abs=1e-3)
    assert rwea.get("LN_C") == pytest.approx(1_000_000.0, abs=1e-3)


@pytest.mark.parametrize("variant", list(_VARIANTS))
@pytest.mark.parametrize("regime", _REGIMES)
def test_one_crm032_warning_per_linked_deposit(regime: str, variant: str) -> None:
    """A deposit named in ``collateral_links`` raises exactly one CRM032 WARNING.

    Arrange: the variant (the control has no links table).
    Act:     one run per regime.
    Assert:  linked variants carry one CRM032, a WARNING naming C1 and citing
             Art. 232(1); the control carries none.
    """
    # Arrange
    linked = variant in _LINKED_VARIANTS

    # Act
    _rwea, errors = _run(regime, variant)

    # Assert
    crm032 = [e for e in errors if e.code == _CRM032]
    assert len(crm032) == (1 if linked else 0), f"{regime} {variant}: {crm032}"
    for warning in crm032:
        assert warning.severity is ErrorSeverity.WARNING
        assert warning.actual_value == "C1"
        assert "232(1)" in (warning.regulatory_reference or "")


@pytest.mark.parametrize("regime", _REGIMES)
def test_a_linked_deposit_with_no_own_pair_keeps_the_gate_finding(regime: str) -> None:
    """The input gate's finding on the deposit's empty own pair survives the run.

    Arrange: the deposit's own pair is null, a link names LN_B.
    Act:     one run per regime.
    Assert:  the run carries a DQ001 ERROR next to the CRM032 WARNING - the
             gate (P5.52) and the CRM stage both report the deposit.
    """
    # Arrange / Act
    _rwea, errors = _run(regime, "pair_null_link")

    # Assert
    codes = {(e.code, e.severity) for e in errors}
    assert ("DQ001", ErrorSeverity.ERROR) in codes, f"{regime}: {sorted(c for c, _ in codes)}"
    assert (_CRM032, ErrorSeverity.WARNING) in codes


# ---------------------------------------------------------------------------
# A link naming no item the allocator holds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("regime", _REGIMES)
def test_an_orphan_link_is_reported_and_gives_nothing(regime: str) -> None:
    """A link to C_MISSING: the run completes, the link gives no slice, both report it.

    Arrange: own-bank cash C2 (400,000) linked to LN_B, and a link naming
             C_MISSING (no collateral row) for LN_C.
    Act:     one run per regime.
    Assert:  no PIPELINE_* error; LN_B is weighted on E* = 600,000, LN_C on its
             full 1,000,000; the input gate's CRM009 ERROR and the link
             allocator's CRM009 WARNING both name C_MISSING.
    Pre-fix: no rows and PIPELINE_CRM_PROCESSOR (the same crash).
    """
    # Arrange
    r = _OBLIGOR_RW[regime]

    # Act
    rwea, errors = _run(regime, "orphan")

    # Assert
    assert not _pipeline_errors(errors), f"{regime}: {_pipeline_errors(errors)}"
    assert rwea.get("LN_B") == pytest.approx((_DRAWN - _DEPOSIT) * r, abs=1e-3)
    assert rwea.get("LN_C") == pytest.approx(_DRAWN * r, abs=1e-3)
    crm009 = [e for e in errors if e.code == _CRM009 and "C_MISSING" in e.message]
    severities = sorted(e.severity.value for e in crm009)
    assert severities == ["error", "warning"], f"{regime}: {crm009}"


@pytest.mark.parametrize("regime", _REGIMES)
def test_a_null_reference_link_is_reported_and_gives_nothing(regime: str) -> None:
    """A link whose collateral_reference is null: the run completes, both report it.

    Arrange: own-bank cash C2 (400,000) linked to LN_B, and a link with a null
             collateral_reference for LN_C.
    Act:     one run per regime.
    Assert:  no PIPELINE_* error; LN_B is weighted on E* = 600,000, LN_C on its
             full 1,000,000; exactly two CRM009 findings - the input gate's
             ERROR and the link allocator's WARNING, which shows the null
             reference as "(null)".
    Pre-fix: no rows and PIPELINE_CRM_PROCESSOR - on the main tree the
             '<' float/NoneType crash, on the first revision the allocator's
             warning factory (``", ".join`` over a None).
    """
    # Arrange
    r = _OBLIGOR_RW[regime]

    # Act
    rwea, errors = _run(regime, "null_reference")

    # Assert
    assert not _pipeline_errors(errors), f"{regime}: {_pipeline_errors(errors)}"
    assert rwea.get("LN_B") == pytest.approx((_DRAWN - _DEPOSIT) * r, abs=1e-3)
    assert rwea.get("LN_C") == pytest.approx(_DRAWN * r, abs=1e-3)
    crm009 = [e for e in errors if e.code == _CRM009]
    assert sorted(e.severity.value for e in crm009) == ["error", "warning"], f"{regime}: {crm009}"
    allocator = next(e for e in crm009 if e.severity is ErrorSeverity.WARNING)
    assert allocator.actual_value == "(null)"


@pytest.mark.parametrize("regime", _REGIMES)
def test_a_link_to_a_shared_reference_still_splits_its_own_bank_row(regime: str) -> None:
    """A reference on an own-bank row AND a deposit row keeps its links for the former.

    Arrange: X stated twice (DQ004): own-bank cash (400,000, empty own pair)
             linked to LN_C, and a 400,000 deposit held by the CQS 2
             institution with its own pair at LN_B.
    Act:     one run per regime.
    Assert:  the deposit gives no relief to LN_B (CRM034); the own-bank row
             still splits onto LN_C by the link (E* = 600,000, so 600,000 x r).
             DQ004 reports the duplicate, and no
             CRM032 calls X an unused deposit link.
    Guards:  the first revision dropped every link naming a reference that had
             ANY deposit row, so LN_C lost the own-bank cash (1,000,000) and a
             CRM032 was raised; the main tree gives these figures (no crash).
    """
    # Arrange
    r = _OBLIGOR_RW[regime]

    # Act
    rwea, errors = _run(regime, "shared_reference")

    # Assert
    assert not _pipeline_errors(errors), f"{regime}: {_pipeline_errors(errors)}"
    assert rwea.get("LN_B") == pytest.approx(_DRAWN * r, abs=1e-3)
    assert rwea.get("LN_C") == pytest.approx((_DRAWN - _DEPOSIT) * r, abs=1e-3)
    codes = {(e.code, e.severity) for e in errors}
    assert ("DQ004", ErrorSeverity.ERROR) in codes, f"{regime}: {sorted(c for c, _ in codes)}"
    assert ("CRM034", ErrorSeverity.ERROR) in codes
    assert not [e for e in errors if e.code == _CRM032], f"{regime}: unexpected CRM032"


@pytest.mark.parametrize("regime", _REGIMES)
def test_a_linked_own_issue_item_is_reported_and_gives_nothing(regime: str) -> None:
    """A linked bond issued by the obligor: removed at Step 3.6, its links give nothing.

    Arrange: a corporate bond issued by the obligor (CRM015), own pair at LN_B,
             linked to LN_B and LN_C.
    Act:     one run per regime.
    Assert:  no PIPELINE_* error; both loans at their full 1,000,000 x r; CRM015
             and the allocator's CRM009 WARNING both name C_OWN.
    Pre-fix: no rows and PIPELINE_CRM_PROCESSOR (measured on the main tree).
    """
    # Arrange
    r = _OBLIGOR_RW[regime]

    # Act
    rwea, errors = _run(regime, "own_issue")

    # Assert
    assert not _pipeline_errors(errors), f"{regime}: {_pipeline_errors(errors)}"
    for loan in _LOANS:
        assert rwea.get(loan) == pytest.approx(_DRAWN * r, abs=1e-3), f"{regime} {loan}"
    named = {(e.code, e.severity.value) for e in errors if "C_OWN" in e.message}
    assert ("CRM015", "warning") in named, f"{regime}: {named}"
    assert (_CRM009, "warning") in named, f"{regime}: {named}"


@pytest.fixture
def calculate_deposit_book(tmp_path: Path):
    """Write production table paths and calculate through the public service."""

    def calculate(variant: str) -> CalculationResponse:
        duplicate = variant != "valid_split"
        refs = ("DEPOSIT_X", "DEPOSIT_X") if duplicate else ("PORTION_1", "PORTION_2")
        values = (400_000.0, 400_000.0) if duplicate else (250_000.0, 150_000.0)
        rows = [
            {**_collateral_row(ref, ("loan", loan), held=True), "market_value": value}
            for ref, loan, value in zip(refs, _LOANS, values, strict=True)
        ]
        if variant == "duplicate_reversed":
            rows.reverse()
        links = (
            _links([("DEPOSIT_X", loan) for loan in _LOANS])
            if variant == "duplicate_linked"
            else None
        )
        bundle = make_raw_bundle(
            loans=_loans(),
            counterparties=_counterparties(),
            collateral=pl.DataFrame(rows, schema_overrides=_COLLATERAL_SCHEMA),
            collateral_links=links,
        )
        data = tmp_path / variant
        for frame, name in (
            (bundle.facilities, "exposures/facilities"),
            (bundle.loans, "exposures/loans"),
            (bundle.counterparties, "counterparty/counterparties"),
            (bundle.facility_mappings, "exposures/facility_mapping"),
            (bundle.lending_mappings, "mapping/lending_mapping"),
            (bundle.collateral, "collateral/collateral"),
            (bundle.collateral_links, "collateral/collateral_links"),
        ):
            if frame is not None:
                path = data / f"{name}.parquet"
                path.parent.mkdir(parents=True, exist_ok=True)
                frame.sink_parquet(path)
        return CreditRiskCalc(
            data,
            "BASEL_3_1",
            _REPORTING_DATE["b31"],
            cache_dir=tmp_path / "cache" / variant,
        ).calculate()

    return calculate


@pytest.mark.parametrize("variant", ["duplicate", "duplicate_reversed", "duplicate_linked"])
def test_one_deposit_reference_cannot_reduce_two_loans(
    calculate_deposit_book, variant: str
) -> None:
    """Article 193(2), (7)(b): ambiguous duplicate supply gives neither loan protection."""
    response = calculate_deposit_book(variant)

    assert response.success
    ledger = response.collect_results().sort("exposure_reference")
    assert ledger["exposure_reference"].to_list() == list(_LOANS)
    assert ledger["rwa_final"].to_list() == pytest.approx([1_000_000, 1_000_000])
    assert ledger["third_party_deposit_value"].to_list() == pytest.approx([0, 0])
    assert [e.details["actual_value"] for e in response.errors if e.code == "DQ004"] == [
        "DEPOSIT_X"
    ]
    assert sum(e.code == _CRM032 for e in response.errors) == (variant == "duplicate_linked")


@pytest.mark.parametrize("override", [False, True])
def test_ambiguous_deposit_prevents_public_filing(
    calculate_deposit_book, tmp_path: Path, override: bool
) -> None:
    response = calculate_deposit_book("duplicate")
    output_dir = tmp_path / "duplicate-filing"

    with pytest.raises(ValueError, match="DEPOSIT_X"):
        ResultExporter().export_filing_package(
            response,
            output_dir,
            entity_identifier="5493001KJTIIGC8Y1R12",
            reference_date=_REPORTING_DATE["b31"],
            allow_incomplete=override,
            allow_rule_breaks=override,
        )

    assert not output_dir.exists()


def test_identified_deposit_portions_keep_their_value_through_public_filing(
    calculate_deposit_book, tmp_path: Path
) -> None:
    # Article 120 Table 3: 30% for an ordinary CQS 2 institution. Against
    # 100%-weighted borrowers each £1 of deposit reduces RWA by 70p.
    response = calculate_deposit_book("valid_split")
    ledger = response.collect_results().sort("exposure_reference")

    assert response.success
    assert ledger["rwa_final"].to_list() == pytest.approx([825_000, 895_000])
    assert ledger["third_party_deposit_value"].to_list() == pytest.approx([250_000, 150_000])
    assert not [e for e in response.errors if e.code == "DQ004"]
    outcome = ResultExporter().export_filing_package(
        response,
        tmp_path / "split-filing",
        entity_identifier="5493001KJTIIGC8Y1R12",
        reference_date=_REPORTING_DATE["b31"],
        # The synthetic book has no firm-level filing perimeter.
        allow_incomplete=True,
        allow_rule_breaks=True,
    )

    assert outcome.mapping.placed_cells > 0
    assert outcome.written
    assert outcome.package is not None
    assert outcome.package.instance_path is not None
    reading = read_instance(outcome.package.instance_path)
    assert not reading.findings
    corporate_total = reading.ret.facts.filter(
        (pl.col("table") == "OF07.00.01.01")
        & (pl.col("sheet") == "0008")  # Corporates.
        & (pl.col("row") == "0010")  # Total exposures.
    )
    # The Art. 232 deposit substitution is other funded protection (0080);
    # its £400k outflow (0090) leaves £1.6m (0110), and RWA is £1.72m (0220).
    expected = {"0080": -400_000, "0090": -400_000, "0110": 1_600_000, "0220": 1_720_000}
    observed = dict(
        corporate_total.filter(pl.col("column").is_in(list(expected)))
        .select("column", "value")
        .iter_rows()
    )
    assert observed == pytest.approx(expected)
