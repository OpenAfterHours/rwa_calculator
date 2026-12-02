"""
P1.494 — the crash site: a ``collateral_links`` row whose item is not in the
frame the link allocator receives.

Pipeline position:
    tests/unit — direct ``CollateralLinkAllocator.allocate_links`` and
    ``third_party_deposit.drop_third_party_deposit_links`` drives.

Three kinds of link name no item the allocator holds: one whose
``collateral_reference`` is null and one naming an item with no collateral row
at all (both the input gate's CRM009), and one naming an item the CRM stage
removed before the split — a deposit held by a third-party institution
(Step 3.65) or own-issue collateral (Step 3.6, CRM015). Before the fix the
allocator's value join left such a link's ``_value`` null and the greedy fill
raised ``TypeError: '<' not supported between instances of 'float' and
'NoneType'`` (``link_allocation.py::_residual_fill``), failing the whole run.

Now the allocator gives such a link no slice and records ONE CRM009 WARNING
naming the items (a null as ``(null)``, never passed to ``sorted`` or
``str.join``); the CRM processor takes out the link rows of a reference left
with no row but a third-party deposit before the allocator runs and records ONE
CRM032 WARNING per deposit: it is read through its own beneficiary pair only
(CRR / PS1/26 Art. 232(1), with PS1/26 Art. 193(2A)), owner decision
2026-11-30. A reference also stated on an own-bank row keeps its links.

References:
- CRR Art. 230-231, 232(1); PS1/26 Art. 193(2A), 193(7), 232(1)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import CalculationError, ErrorSeverity
from rwa_calc.engine.crm.link_allocation import CollateralLinkAllocator

_CRM009 = "CRM009"
_CRM032 = "CRM032"


@pytest.fixture(params=["crr", "b31"])
def config(request: pytest.FixtureRequest) -> CalculationConfig:
    if request.param == "crr":
        return CalculationConfig.crr(reporting_date=date(2026, 6, 30))
    return CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))


def _exposures() -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "exposure_reference": ["L1", "L2"],
            "ead_for_crm": [1_000.0, 1_000.0],
            "_link_rank_metric": [1.0, 1.0],
            "parent_facility_reference": [None, None],
            "counterparty_reference": ["CP1", "CP1"],
        },
        schema_overrides={"parent_facility_reference": pl.String},
    )


def _collateral(references: list[str]) -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "collateral_reference": references,
            "collateral_type": ["cash"] * len(references),
            "market_value": [400.0] * len(references),
            "currency": ["GBP"] * len(references),
            "beneficiary_type": [None] * len(references),
            "beneficiary_reference": [None] * len(references),
        },
        schema_overrides={
            "collateral_reference": pl.String,
            "collateral_type": pl.String,
            "currency": pl.String,
            "market_value": pl.Float64,
            "beneficiary_type": pl.String,
            "beneficiary_reference": pl.String,
        },
    )


def _links(pairs: list[tuple[str | None, str]]) -> pl.LazyFrame:
    return pl.LazyFrame(
        {
            "collateral_reference": [c for c, _ in pairs],
            "beneficiary_type": ["loan"] * len(pairs),
            "beneficiary_reference": [b for _, b in pairs],
        },
        schema_overrides={
            "collateral_reference": pl.String,
            "beneficiary_type": pl.String,
            "beneficiary_reference": pl.String,
        },
    )


def _slices(collateral: pl.LazyFrame | None) -> dict[tuple[str, str], float]:
    assert collateral is not None
    df = collateral.collect()
    return {
        (row["collateral_reference"], row["beneficiary_reference"]): row["market_value"]
        for row in df.iter_rows(named=True)
    }


def _codes(errors: list[CalculationError], code: str) -> list[CalculationError]:
    return [e for e in errors if e.code == code]


class TestLinkToAnItemTheAllocatorDoesNotHold:
    def test_the_split_completes_and_the_absent_item_gets_no_slice(
        self, config: CalculationConfig
    ) -> None:
        # Arrange - C1 is held (400 to L1); C_GONE is named by a link but has no row.
        collateral = _collateral(["C1"])
        links = _links([("C1", "L1"), ("C_GONE", "L2")])

        # Act
        result = CollateralLinkAllocator().allocate_links(_exposures(), collateral, links, config)
        slices = _slices(result.collateral)

        # Assert - C1 is split as before, nothing is minted for C_GONE.
        assert slices == {("C1", "L1"): pytest.approx(400.0)}

    def test_one_crm009_warning_names_the_absent_item(self, config: CalculationConfig) -> None:
        # Arrange
        links = _links([("C1", "L1"), ("C_GONE", "L2"), ("C_GONE", "L1")])

        # Act
        result = CollateralLinkAllocator().allocate_links(
            _exposures(), _collateral(["C1"]), links, config
        )

        # Assert - one rolled-up warning, the absent item named, the held one not.
        crm009 = _codes(result.errors, _CRM009)
        assert len(crm009) == 1, result.errors
        assert crm009[0].severity is ErrorSeverity.WARNING
        assert "C_GONE" in crm009[0].message
        assert crm009[0].actual_value == "C_GONE"

    def test_an_absent_item_takes_no_demand_from_a_held_item(
        self, config: CalculationConfig
    ) -> None:
        # Arrange - the absent item's edge ranks FIRST at L1 (explicit priority);
        # a held item linked to L1 must still fill L1's whole demand.
        collateral = _collateral(["C1"])
        links = pl.LazyFrame(
            {
                "collateral_reference": ["C_GONE", "C1"],
                "beneficiary_type": ["loan", "loan"],
                "beneficiary_reference": ["L1", "L1"],
                "priority": [1, 2],
            }
        )

        # Act
        result = CollateralLinkAllocator().allocate_links(_exposures(), collateral, links, config)

        # Assert
        assert _slices(result.collateral) == {("C1", "L1"): pytest.approx(400.0)}

    def test_a_held_item_split_raises_no_crm009(self, config: CalculationConfig) -> None:
        # Arrange - the control: every linked item is held.
        links = _links([("C1", "L1"), ("C2", "L2")])

        # Act
        result = CollateralLinkAllocator().allocate_links(
            _exposures(), _collateral(["C1", "C2"]), links, config
        )

        # Assert
        assert _codes(result.errors, _CRM009) == []
        assert _slices(result.collateral) == {
            ("C1", "L1"): pytest.approx(400.0),
            ("C2", "L2"): pytest.approx(400.0),
        }


class TestALinkWithNoCollateralReference:
    """A links row whose ``collateral_reference`` is null names no item either.

    The input gate reports it as an orphan (CRM009: "do not resolve to a
    collateral item: [None]"). Before the revision the allocator's warning
    factory raised on it - ``", ".join`` over a None, or ``sorted`` over None
    beside a string - failing the CRM stage in both regimes.
    """

    def test_a_null_reference_link_gets_no_slice_and_one_crm009_warning(
        self, config: CalculationConfig
    ) -> None:
        # Arrange - C1 is held and linked to L1; the second link names no item.
        links = _links([("C1", "L1"), (None, "L2")])

        # Act
        result = CollateralLinkAllocator().allocate_links(
            _exposures(), _collateral(["C1"]), links, config
        )

        # Assert - no exception, C1 split as before, the null link reported.
        assert _slices(result.collateral) == {("C1", "L1"): pytest.approx(400.0)}
        crm009 = _codes(result.errors, _CRM009)
        assert len(crm009) == 1, result.errors
        assert crm009[0].severity is ErrorSeverity.WARNING
        assert crm009[0].actual_value == "(null)"

    def test_a_null_reference_beside_a_named_orphan_names_both(
        self, config: CalculationConfig
    ) -> None:
        # Arrange - a null reference and a string orphan in the same links table.
        links = _links([("C1", "L1"), (None, "L2"), ("C_GONE", "L2")])

        # Act
        result = CollateralLinkAllocator().allocate_links(
            _exposures(), _collateral(["C1"]), links, config
        )

        # Assert - one rolled-up warning: the named orphan first, then the null.
        assert _slices(result.collateral) == {("C1", "L1"): pytest.approx(400.0)}
        crm009 = _codes(result.errors, _CRM009)
        assert len(crm009) == 1, result.errors
        assert crm009[0].actual_value == "C_GONE, (null)"
        assert "2 linked collateral_reference value(s)" in crm009[0].message


def _deposits(rows: list[tuple[str, str | None, str | None]]) -> pl.LazyFrame:
    """Third-party deposits: (collateral_reference, beneficiary_type, beneficiary_reference)."""
    return pl.LazyFrame(
        {
            "collateral_reference": [r for r, _, _ in rows],
            "collateral_type": ["cash"] * len(rows),
            "held_by_counterparty_reference": ["BANK"] * len(rows),
            "market_value": [400.0] * len(rows),
            "beneficiary_type": [t for _, t, _ in rows],
            "beneficiary_reference": [b for _, _, b in rows],
        },
        schema_overrides={"beneficiary_type": pl.String, "beneficiary_reference": pl.String},
    )


def _drop(
    links: pl.LazyFrame,
    deposits: pl.LazyFrame | None,
    errors: list[CalculationError],
    remaining: pl.LazyFrame | None = None,
) -> pl.LazyFrame:
    """The deposit-link filter, imported here so the allocator tests run on their own.

    ``remaining`` is the collateral frame the link allocator will split (the
    collateral left after the deposits are taken out); empty by default.
    """
    from rwa_calc.engine.crm.third_party_deposit import drop_third_party_deposit_links

    kept = _collateral([]) if remaining is None else remaining
    return drop_third_party_deposit_links(links, deposits, kept, errors)


class TestThirdPartyDepositLinksAreNotUsed:
    def test_the_deposit_link_rows_are_removed(self) -> None:
        # Arrange - D1 is a third-party deposit named by two link rows; C1 is not one.
        links = _links([("D1", "L1"), ("D1", "L2"), ("C1", "L1")])
        errors: list[CalculationError] = []

        # Act
        kept = _drop(links, _deposits([("D1", "loan", "L1")]), errors)

        # Assert
        assert kept.collect()["collateral_reference"].to_list() == ["C1"]

    def test_one_crm032_warning_per_deposit_citing_art_232_1(self) -> None:
        # Arrange - D1 has two link rows, D2 one, D3 none.
        links = _links([("D1", "L1"), ("D1", "L2"), ("D2", "L1")])
        deposits = _deposits([("D1", "loan", "L1"), ("D2", None, None), ("D3", "loan", "L2")])
        errors: list[CalculationError] = []

        # Act
        _drop(links, deposits, errors)

        # Assert
        crm032 = _codes(errors, _CRM032)
        assert sorted(e.actual_value or "" for e in crm032) == ["D1", "D2"]
        for warning in crm032:
            assert warning.severity is ErrorSeverity.WARNING
            assert warning.field_name == "collateral_reference"
            assert "232(1)" in (warning.regulatory_reference or "")

    def test_the_warning_says_which_pair_decides(self) -> None:
        # Arrange
        links = _links([("D1", "L2"), ("D2", "L1")])
        deposits = _deposits([("D1", "loan", "L1"), ("D2", None, None)])
        errors: list[CalculationError] = []

        # Act
        _drop(links, deposits, errors)

        # Assert - D1 names its own pair, D2 says it protects no exposure.
        by_item = {e.actual_value: e.message for e in errors}
        assert "'L1'" in by_item["D1"]
        assert "no exposure" in by_item["D2"]

    def test_a_reference_with_a_row_left_to_split_keeps_its_links(self) -> None:
        # Arrange - X is stated twice (DQ004): an own-bank cash row the allocator
        # will split, and a third-party deposit row. Its link belongs to the
        # own-bank row, which must keep it; D1 has no other row and loses its link.
        links = _links([("X", "L2"), ("D1", "L1")])
        deposits = _deposits([("X", "loan", "L1"), ("D1", "loan", "L1")])
        errors: list[CalculationError] = []

        # Act
        kept = _drop(links, deposits, errors, remaining=_collateral(["X"]))

        # Assert - X's link stays and X is not reported as an unused deposit link.
        assert kept.collect()["collateral_reference"].to_list() == ["X"]
        assert [e.actual_value for e in _codes(errors, _CRM032)] == ["D1"]

    def test_no_deposits_leave_the_links_untouched(self) -> None:
        # Arrange
        links = _links([("C1", "L1")])
        errors: list[CalculationError] = []

        # Act
        kept = _drop(links, None, errors)

        # Assert
        assert kept.collect().equals(links.collect())
        assert errors == []
