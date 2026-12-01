"""
Unit tests: the hierarchy stage's real-estate evidence (review RE-01, RE-02, RE-10).

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier

Key responsibilities pinned here:
- ``re_ltv.derive_missing_ltv``: a null LTV is derived as the PS1/26 Art. 124C
  amount of the loan over the linked property value — per level (direct /
  facility / counterparty), with prior charges in the numerator — and flagged
  ``ltv_derived``; a supplied LTV is never overridden.
- ``enrich.add_collateral_ltv``: a real-estate row without ``property_ltv``
  still delivers its property attributes, an LTV-bearing row wins the per-level
  keep-first whatever its input position, and the loan row's own ``ltv``
  survives a collateral file that does not link to it. ``property_type`` leaves
  it lowercased, whatever the input case (P1.362). The income flag's level
  precedence is regime-specific (P1.262, Feature
  ``re_unassessed_income_flag_defers_to_other_sources``): Basel 3.1 keeps an
  unreported flag null so it defers to a less specific level and to the loan
  row; CRR keeps the pre-P1.262 precedence, where it reads as False and masks.
  Pure commercial security reads each property instead (PS1/26 Art. 124E(6),
  Feature ``re_commercial_dependence_reads_each_property``): any True ->
  True, else any unreported -> None, else False (review round 8).
- ``enrich.enrich_with_property_coverage``: collateral ``is_adc`` /
  ``is_presold`` reach every exposure the pledge covers, any-True.

Rule text (verbatim, PS1/26 Art. 124C): "1. The loan-to-value (LTV) ... is the
amount of the loan divided by the value of the property. 2. The amount of the
loan shall include the outstanding loan amount and any undrawn committed amount
of the mortgage loan ... 3. The amount of the loan which is used for the
calculation of the LTV shall include all other loans secured with charges
ranking in priority ahead of or pari passu with the charge that the exposure is
secured by."

References:
- PS1/26 Art. 124C, 124K; CRR Art. 125(2)(d)
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.hierarchy import HierarchyResolver
from tests.fixtures.raw_bundle import make_raw_bundle

_CP: dict[str, Any] = {
    "counterparty_reference": "CP1",
    "counterparty_name": "CP1",
    "entity_type": "individual",
    "country_code": "GB",
    "default_status": False,
    "is_natural_person": True,
}


def _loan(ref: str, drawn: float, **extra: Any) -> dict[str, Any]:
    return {
        "loan_reference": ref,
        "product_type": "mortgage",
        "book_code": "B",
        "counterparty_reference": "CP1",
        "value_date": date(2024, 1, 1),
        "maturity_date": date(2045, 1, 1),
        "currency": "GBP",
        "drawn_amount": drawn,
        "interest": 0.0,
        "seniority": "senior",
        **extra,
    }


def _property(ref: str, level: str, beneficiary: str, value: float | None, **extra: Any) -> dict:
    return {
        "collateral_reference": ref,
        "collateral_type": "real_estate",
        "currency": "GBP",
        "market_value": value,
        "beneficiary_type": level,
        "beneficiary_reference": beneficiary,
        "property_type": "residential",
        "property_ltv": None,
        **extra,
    }


def _frame(rows: list[dict[str, Any]]) -> pl.DataFrame:
    keys: list[str] = []
    for row in rows:
        keys.extend(k for k in row if k not in keys)
    return pl.DataFrame({k: [row.get(k) for row in rows] for k in keys}, strict=False)


def _resolve(
    loans: list[dict[str, Any]],
    collateral: list[dict[str, Any]] | None,
    *,
    facilities: list[dict[str, Any]] | None = None,
    mappings: list[dict[str, Any]] | None = None,
    regime: str = "b31",
    contingents: list[dict[str, Any]] | None = None,
) -> pl.DataFrame:
    """Resolve the hierarchy on a tiny bundle and return the exposure frame."""
    kwargs: dict[str, Any] = {}
    if collateral is not None:
        kwargs["collateral"] = _frame(collateral)
    if facilities is not None:
        kwargs["facilities"] = _frame(facilities)
    if contingents is not None:
        kwargs["contingents"] = _frame(contingents)
    bundle = make_raw_bundle(
        counterparties=_frame([_CP]),
        loans=_frame(loans),
        facility_mappings=_frame(mappings)
        if mappings
        else pl.DataFrame(
            schema={
                "parent_facility_reference": pl.String,
                "child_reference": pl.String,
                "child_type": pl.String,
            }
        ),
        **kwargs,
    )
    config = (
        CalculationConfig.basel_3_1(reporting_date=date(2027, 3, 31))
        if regime == "b31"
        else CalculationConfig.crr(reporting_date=date(2026, 3, 31))
    )
    return HierarchyResolver().resolve(bundle, config).exposures.collect()


def _row(df: pl.DataFrame, ref: str) -> dict[str, Any]:
    rows = df.filter(pl.col("exposure_reference") == ref)
    assert rows.height == 1, f"{ref} not emitted once: {df['exposure_reference'].to_list()}"
    return rows.row(0, named=True)


class TestDeriveMissingLtv:
    """``re_ltv.derive_missing_ltv`` — PS1/26 Art. 124C(1)-(3)."""

    def test_direct_property_without_ltv_is_derived(self) -> None:
        # Act: 95,000 drawn on a 100,000 property, no property_ltv.
        df = _resolve([_loan("L1", 95_000.0)], [_property("P1", "loan", "L1", 100_000.0)])

        # Assert
        row = _row(df, "L1")
        assert row["ltv"] == pytest.approx(0.95)
        assert row["ltv_derived"] is True

    def test_accrued_interest_is_in_the_amount_of_the_loan(self) -> None:
        """Art. 124C(2): the outstanding amount — drawn plus accrued interest."""
        df = _resolve(
            [_loan("L1", 90_000.0, interest=5_000.0)],
            [_property("P1", "loan", "L1", 100_000.0)],
        )
        assert _row(df, "L1")["ltv"] == pytest.approx(0.95)

    def test_prior_charges_are_in_the_numerator(self) -> None:
        """Art. 124C(3): 40,000 own + 20,000 ahead over 100,000 -> 0.60."""
        df = _resolve(
            [_loan("L1", 40_000.0)],
            [_property("P1", "loan", "L1", 100_000.0, prior_charge_ltv=0.20)],
        )
        assert _row(df, "L1")["ltv"] == pytest.approx(0.60)

    def test_supplied_ltv_is_kept_and_not_flagged(self) -> None:
        df = _resolve(
            [_loan("L1", 95_000.0)],
            [_property("P1", "loan", "L1", 100_000.0, property_ltv=0.40)],
        )
        row = _row(df, "L1")
        assert row["ltv"] == pytest.approx(0.40)
        assert row["ltv_derived"] is False

    def test_unvalued_property_gives_no_ltv(self) -> None:
        """No market value, no LTV: nothing to divide by, and nothing fabricated."""
        df = _resolve([_loan("L1", 95_000.0)], [_property("P1", "loan", "L1", None)])
        row = _row(df, "L1")
        assert row["ltv"] is None
        assert row["ltv_derived"] is False

    def test_no_collateral_file_leaves_ltv_null(self) -> None:
        df = _resolve([_loan("L1", 95_000.0)], None)
        row = _row(df, "L1")
        assert row["ltv"] is None
        assert row["ltv_derived"] is False

    def test_counterparty_pledge_ltv_is_the_obligor_total_over_the_value(self) -> None:
        """A counterparty-level pledge secures every exposure: (60k + 40k) / 200k = 0.5."""
        # Act
        df = _resolve(
            [_loan("L1", 60_000.0), _loan("L2", 40_000.0)],
            [_property("P1", "counterparty", "CP1", 200_000.0)],
        )

        # Assert: both exposures carry the obligor-level LTV, not their own share.
        assert _row(df, "L1")["ltv"] == pytest.approx(0.5)
        assert _row(df, "L2")["ltv"] == pytest.approx(0.5)

    def test_facility_pledge_counts_drawn_and_undrawn_committed(self) -> None:
        """Art. 124C(2): a 100k committed facility, 60k drawn, on a 200k property -> 0.5.

        The undrawn headroom row (drawn 0) gets the same facility LTV: a pro-rata
        by drawn amount would have handed it no property value and no LTV.
        """
        # Arrange
        facility = {
            "facility_reference": "F1",
            "product_type": "mortgage",
            "book_code": "B",
            "counterparty_reference": "CP1",
            "value_date": date(2024, 1, 1),
            "maturity_date": date(2045, 1, 1),
            "currency": "GBP",
            "limit": 100_000.0,
            "committed": True,
            "seniority": "senior",
            "risk_type": "MR",
        }
        mapping = {"parent_facility_reference": "F1", "child_reference": "L1", "child_type": "loan"}

        # Act
        df = _resolve(
            [_loan("L1", 60_000.0)],
            [_property("P1", "facility", "F1", 200_000.0)],
            facilities=[facility],
            mappings=[mapping],
        )

        # Assert
        undrawn = df.filter(pl.col("exposure_reference") != "L1")
        assert undrawn.height == 1, "the facility headroom row is the adequacy condition"
        assert _row(df, "L1")["ltv"] == pytest.approx(0.5)
        assert undrawn["ltv"].item() == pytest.approx(0.5)

    def test_direct_pledge_wins_over_counterparty_pledge(self) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0), _loan("L2", 50_000.0)],
            [
                _property("P1", "loan", "L1", 100_000.0),
                _property("P2", "counterparty", "CP1", 1_000_000.0),
            ],
        )
        assert _row(df, "L1")["ltv"] == pytest.approx(0.5)
        assert _row(df, "L2")["ltv"] == pytest.approx(0.1)


class TestCollateralLtvAttributes:
    """``enrich.add_collateral_ltv`` keeps the property data a null-LTV row carries."""

    def test_null_ltv_row_still_delivers_its_attributes(self) -> None:
        """Pre-fix, the row was dropped whole, so a non-qualifying commercial
        property read as qualifying and residential (null -> qualifying)."""
        df = _resolve(
            [_loan("L1", 50_000.0)],
            [
                _property(
                    "P1",
                    "loan",
                    "L1",
                    100_000.0,
                    property_type="commercial",
                    is_qualifying_re=False,
                    is_income_producing=True,
                )
            ],
        )
        row = _row(df, "L1")
        assert row["property_type"] == "commercial"
        assert row["is_qualifying_re"] is False
        assert row["has_income_cover"] is True

    @pytest.mark.parametrize("ltv_row_first", [True, False])
    def test_ltv_bearing_row_wins_the_level_whatever_its_position(
        self, ltv_row_first: bool
    ) -> None:
        # Arrange: two direct pledges, only one with an LTV.
        with_ltv = _property("P_LTV", "loan", "L1", 100_000.0, property_ltv=0.30)
        without = _property("P_NULL", "loan", "L1", 100_000.0, property_type="commercial")
        rows = [with_ltv, without] if ltv_row_first else [without, with_ltv]

        # Act
        df = _resolve([_loan("L1", 50_000.0)], rows)

        # Assert: the supplied 0.30 and its residential type, in both orders.
        row = _row(df, "L1")
        assert row["ltv"] == pytest.approx(0.30)
        assert row["property_type"] == "residential"
        assert row["ltv_derived"] is False

    def test_loan_level_ltv_survives_an_unrelated_collateral_file(self) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0, ltv=0.6)],
            [
                {
                    "collateral_reference": "CASH",
                    "collateral_type": "cash",
                    "currency": "GBP",
                    "market_value": 1_000.0,
                    "beneficiary_type": "loan",
                    "beneficiary_reference": "OTHER",
                }
            ],
        )
        assert _row(df, "L1")["ltv"] == pytest.approx(0.6)

    def test_collateral_ltv_wins_over_loan_level_ltv(self) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0, ltv=0.9)],
            [_property("P1", "loan", "L1", 100_000.0, property_ltv=0.4)],
        )
        assert _row(df, "L1")["ltv"] == pytest.approx(0.4)


_UNRELATED_CASH: dict[str, Any] = {
    "collateral_reference": "CASH",
    "collateral_type": "cash",
    "currency": "GBP",
    "market_value": 1_000.0,
    "beneficiary_type": "loan",
    "beneficiary_reference": "OTHER",
}


class TestIncomeFlagLevelPrecedence:
    """P1.262: an unreported flag defers under Basel 3.1; CRR is unchanged.

    The expected values are (Basel 3.1, CRR). ``None`` under Basel 3.1 is "not
    assessed", which the classifier resolves by PS1/26 Art. 124E.
    """

    @pytest.mark.parametrize(("regime", "expected"), [("b31", True), ("crr", False)])
    def test_loan_level_null_defers_to_a_counterparty_level_true(
        self, regime: str, expected: bool
    ) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0)],
            [
                _property("P1", "loan", "L1", 100_000.0, is_income_producing=None),
                _property("P2", "counterparty", "CP1", 100_000.0, is_income_producing=True),
            ],
            regime=regime,
        )
        assert _row(df, "L1")["has_income_cover"] is expected

    @pytest.mark.parametrize(("regime", "expected"), [("b31", True), ("crr", False)])
    def test_loan_row_flag_behind_an_unreported_property_row(
        self, regime: str, expected: bool
    ) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0, has_income_cover=True)],
            [_property("P1", "loan", "L1", 100_000.0, is_income_producing=None)],
            regime=regime,
        )
        assert _row(df, "L1")["has_income_cover"] is expected

    @pytest.mark.parametrize(
        ("regime", "expected"), [("b31", ("commercial", True)), ("crr", (None, False))]
    )
    def test_loan_row_property_data_and_an_unrelated_collateral_file(
        self, regime: str, expected: tuple[str | None, bool]
    ) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0, ltv=0.5, property_type="commercial", has_income_cover=True)],
            [_UNRELATED_CASH],
            regime=regime,
        )
        row = _row(df, "L1")
        assert (row["property_type"], row["has_income_cover"]) == expected

    @pytest.mark.parametrize(("regime", "expected"), [("b31", None), ("crr", False)])
    def test_an_unreported_flag_with_nothing_behind_it(
        self, regime: str, expected: bool | None
    ) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0)],
            [_property("P1", "loan", "L1", 100_000.0, is_income_producing=None)],
            regime=regime,
        )
        assert _row(df, "L1")["has_income_cover"] is expected

    @pytest.mark.parametrize(
        ("regime", "flag", "expected"),
        [("b31", False, False), ("b31", True, True), ("crr", False, False), ("crr", True, False)],
    )
    def test_a_second_row_at_the_same_level_is_not_masked_under_basel_3_1(
        self, regime: str, flag: bool, expected: bool
    ) -> None:
        # Arrange — P1.262 review round 7: P1 carries the LTV, so it is the level's
        # keep-first row; it reports nothing, P2 beside it reports the flag.
        collateral = [
            _property("P1", "loan", "L1", 50_000.0, property_ltv=0.5, is_income_producing=None),
            _property("P2", "loan", "L1", 50_000.0, is_income_producing=flag),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert — Basel 3.1 reads P2's flag; CRR keeps P1's null read as False.
        assert _row(df, "L1")["has_income_cover"] is expected

    @pytest.mark.parametrize(
        ("regime", "flag", "expected"),
        [("b31", False, False), ("b31", True, True), ("crr", False, False), ("crr", True, False)],
    )
    def test_a_contingent_pledge_gives_its_contingent_the_flag_under_basel_3_1(
        self, regime: str, flag: bool, expected: bool
    ) -> None:
        # Arrange — P1.262 review round 7: ``contingent`` is a direct beneficiary
        # type; property coverage places the pledge at the contingent.
        contingent = {
            "contingent_reference": "C1",
            "product_type": "financial_guarantee",
            "counterparty_reference": "CP1",
            "value_date": date(2024, 1, 1),
            "maturity_date": date(2030, 1, 1),
            "currency": "GBP",
            "nominal_amount": 50_000.0,
            "risk_type": "FR",
            "seniority": "senior",
        }
        collateral = [_property("P1", "contingent", "C1", 100_000.0, is_income_producing=flag)]
        # Act
        df = _resolve([], collateral, regime=regime, contingents=[contingent])
        # Assert — the property secures the contingent in both regimes; only Basel
        # 3.1 reads its flag (CRR unchanged: dropped, read as False).
        row = _row(df, "C1")
        assert row["residential_collateral_value_uncapped"] > 0.0
        assert row["has_income_cover"] is expected


class TestMixedSecurityIncomeFlagPrecedence:
    """P1.262 review round 6: on MIXED security the most specific level speaks.

    ``settle_income_flag_by_security`` (Basel 3.1): residential + commercial
    security has no dependent route, so a True reported at a less specific level
    or on the loan row must not replace the loan-level property rows' null (it
    would send the exposure to its counterparty weight). The null stays null —
    the classifier keeps it not dependent with RE008. CRR: the pre-P1.262
    precedence (False), unchanged.
    """

    @pytest.mark.parametrize(("regime", "expected"), [("b31", None), ("crr", False)])
    def test_a_counterparty_level_true_does_not_reach_mixed_security(
        self, regime: str, expected: bool | None
    ) -> None:
        # Arrange
        collateral = [
            _property("P1", "loan", "L1", 100_000.0, is_income_producing=None),
            _property(
                "P2",
                "loan",
                "L1",
                100_000.0,
                property_type="commercial",
                is_income_producing=None,
            ),
            _property("P3", "counterparty", "CP1", 100_000.0, is_income_producing=True),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert
        assert _row(df, "L1")["has_income_cover"] is expected

    @pytest.mark.parametrize(("regime", "expected"), [("b31", None), ("crr", False)])
    def test_the_loan_row_flag_does_not_reach_mixed_security(
        self, regime: str, expected: bool | None
    ) -> None:
        # Arrange
        collateral = [
            _property("P1", "loan", "L1", 100_000.0, is_income_producing=None),
            _property(
                "P2",
                "loan",
                "L1",
                100_000.0,
                property_type="commercial",
                is_income_producing=None,
            ),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0, has_income_cover=True)], collateral, regime=regime)
        # Assert
        assert _row(df, "L1")["has_income_cover"] is expected

    @pytest.mark.parametrize("regime", ["b31", "crr"])
    def test_a_true_at_the_most_specific_level_still_applies(self, regime: str) -> None:
        # Arrange — residential at loan level (True), commercial at counterparty
        # level (unreported): mixed across levels, the loan level speaks.
        collateral = [
            _property("P1", "loan", "L1", 100_000.0, is_income_producing=True),
            _property(
                "P2",
                "counterparty",
                "CP1",
                100_000.0,
                property_type="commercial",
                is_income_producing=None,
            ),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert
        row = _row(df, "L1")
        assert row["commercial_collateral_value_uncapped"] > 0.0
        assert row["has_income_cover"] is True

    def test_pure_security_still_defers_under_basel_3_1(self) -> None:
        # Arrange — the carve-out is for mixed security only: two residential
        # properties, the loan-level one unreported, the counterparty-level True
        # (pure commercial security reads each property instead, round 8).
        collateral = [
            _property("P1", "loan", "L1", 100_000.0, is_income_producing=None),
            _property("P2", "counterparty", "CP1", 100_000.0, is_income_producing=True),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral)
        # Assert
        row = _row(df, "L1")
        assert row["commercial_collateral_value_uncapped"] == 0.0
        assert row["has_income_cover"] is True


def _cre(ref: str, level: str, beneficiary: str, flag: bool | None, **extra: Any) -> dict:
    """A commercial property row of 100,000 reporting ``flag``."""
    return _property(
        ref,
        level,
        beneficiary,
        100_000.0,
        property_type="commercial",
        is_income_producing=flag,
        **extra,
    )


class TestCommercialIncomeFlagReadsEachProperty:
    """P1.262 review round 8: PS1/26 Art. 124E(6) "each property" on commercial security.

    A commercial exposure "is materially dependent ... except where each property
    that the exposure is secured by is predominantly used by the borrower for its
    own business purpose". Under Basel 3.1 the hierarchy therefore reads every
    linked commercial property row, at every level (the loan's own, its facility's
    and its counterparty's): any True -> True; else any unreported -> None (not
    assessed, the classifier's Art. 124E(6) default) — an unreported row at a less
    specific level included, unlike the residential rule; else False. The exposure
    row's own ``has_income_cover`` fills a None. CRR keeps the
    pre-P1.262 precedence (the keep-first row of the most specific level, its null
    read as False). The expected values are (Basel 3.1, CRR).
    """

    @pytest.mark.parametrize(
        ("flags", "b31", "crr"),
        [
            ((None, False), None, False),
            ((False, None), None, False),
            ((False, True), True, False),
            ((True, False), True, True),
            ((False, False), False, False),
        ],
        ids=["null-false", "false-null", "false-true", "true-false", "false-false"],
    )
    @pytest.mark.parametrize("regime", ["b31", "crr"])
    def test_two_rows_at_the_same_level(
        self, regime: str, flags: tuple[bool | None, bool | None], b31: bool | None, crr: bool
    ) -> None:
        # Arrange — the first row carries the LTV, so it is the level's keep-first.
        collateral = [
            _cre("P1", "loan", "L1", flags[0], property_ltv=0.5),
            _cre("P2", "loan", "L1", flags[1]),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert
        row = _row(df, "L1")
        assert row["residential_collateral_value_uncapped"] == 0.0
        assert row["has_income_cover"] is {"b31": b31, "crr": crr}[regime]

    @pytest.mark.parametrize(
        ("loan_flag", "cp_flag", "b31", "crr"),
        [
            (None, False, None, False),
            (False, True, True, False),
            (False, False, False, False),
            # An unreported row at a LESS specific level still leaves the exposure
            # unassessed: a tree that read unreported rows at the loan level only
            # (the residential rule's shape) gives False.
            (False, None, None, False),
        ],
        ids=["null-cpfalse", "false-cptrue", "false-cpfalse", "false-cpnull"],
    )
    @pytest.mark.parametrize("regime", ["b31", "crr"])
    def test_rows_at_the_loan_and_the_counterparty_level(
        self,
        regime: str,
        loan_flag: bool | None,
        cp_flag: bool | None,
        b31: bool | None,
        crr: bool,
    ) -> None:
        # Arrange — both properties secure the loan (the counterparty-level one is
        # allocated to it): neither level speaks for the other.
        collateral = [
            _cre("P1", "loan", "L1", loan_flag),
            _cre("P2", "counterparty", "CP1", cp_flag),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert
        assert _row(df, "L1")["has_income_cover"] is {"b31": b31, "crr": crr}[regime]

    @pytest.mark.parametrize(
        ("facility_flag", "b31"),
        [(None, None), (True, True)],
        ids=["false-facnull", "false-factrue"],
    )
    @pytest.mark.parametrize("regime", ["b31", "crr"])
    def test_rows_at_the_loan_and_the_facility_level(
        self, regime: str, facility_flag: bool | None, b31: bool | None
    ) -> None:
        # Arrange — the loan is the one fully drawn child of a committed facility,
        # so the facility-level property secures it too. The loan-level row reports
        # False; CRR reads the most specific level's row only (False).
        facility = {
            "facility_reference": "F1",
            "product_type": "term_loan",
            "counterparty_reference": "CP1",
            "value_date": date(2024, 1, 1),
            "maturity_date": date(2045, 1, 1),
            "currency": "GBP",
            "limit": 50_000.0,
            "committed": True,
            "seniority": "senior",
            "risk_type": "FR",
        }
        mapping = {"parent_facility_reference": "F1", "child_reference": "L1", "child_type": "loan"}
        collateral = [
            _cre("P1", "loan", "L1", False),
            _cre("P2", "facility", "F1", facility_flag),
        ]
        # Act
        df = _resolve(
            [_loan("L1", 50_000.0)],
            collateral,
            facilities=[facility],
            mappings=[mapping],
            regime=regime,
        )
        # Assert
        row = _row(df, "L1")
        assert row["commercial_collateral_value_uncapped"] == pytest.approx(200_000.0)
        assert row["has_income_cover"] is {"b31": b31, "crr": False}[regime]

    @pytest.mark.parametrize(("loan_row", "expected"), [(False, False), (True, True)])
    def test_the_exposure_rows_own_flag_fills_an_unassessed_property(
        self, loan_row: bool, expected: bool
    ) -> None:
        # Arrange — Basel 3.1: the exposure row's ``has_income_cover`` is the
        # institution's assessment of the exposure as a whole; it fills a None.
        collateral = [_cre("P1", "loan", "L1", False), _cre("P2", "loan", "L1", None)]
        # Act
        df = _resolve([_loan("L1", 50_000.0, has_income_cover=loan_row)], collateral)
        # Assert
        assert _row(df, "L1")["has_income_cover"] is expected

    def test_a_property_row_true_outranks_the_exposure_rows_false(self) -> None:
        # Arrange
        collateral = [_cre("P1", "loan", "L1", None), _cre("P2", "loan", "L1", True)]
        # Act
        df = _resolve([_loan("L1", 50_000.0, has_income_cover=False)], collateral)
        # Assert
        assert _row(df, "L1")["has_income_cover"] is True

    def test_residential_security_keeps_the_first_reported_flag(self) -> None:
        # Arrange — the Art. 124E(1) exceptions turn on the obligor and the
        # exposure, not on each property: residential keeps the round-7 reading
        # (the level's first reported flag, here the keep-first row's False).
        collateral = [
            _property("P1", "loan", "L1", 50_000.0, property_ltv=0.5, is_income_producing=False),
            _property("P2", "loan", "L1", 50_000.0, is_income_producing=True),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral)
        # Assert
        row = _row(df, "L1")
        assert row["commercial_collateral_value_uncapped"] == 0.0
        assert row["has_income_cover"] is False


def _adc_typed(ref: str, level: str, beneficiary: str, flag: bool | None, **extra: Any) -> dict:
    """A property row of 100,000 typed "adc" (its ``is_adc`` unset), reporting ``flag``."""
    return _property(
        ref,
        level,
        beneficiary,
        100_000.0,
        property_type="adc",
        is_income_producing=flag,
        **extra,
    )


class TestAdcTypedPropertyKeepsThePreP1262Precedence:
    """P1.262 review round 10: a property typed "adc" is outside the Art. 124E(6) read.

    The property-value allocation counts an "adc"-typed row as commercial by value,
    so round 9 read its flag the Art. 124E(6) "each property" way (any True wins).
    An ADC exposure is not regulatory real estate (PS1/26 Art. 124A(1)) and takes
    Art. 124K, so P1.262 leaves it as before: the keep-first row of the most
    specific level that links a property speaks, in both regimes — as for mixed
    security. Each-property reading would turn these into True.
    """

    @pytest.mark.parametrize("regime", ["b31", "crr"])
    def test_two_rows_at_the_same_level(self, regime: str) -> None:
        # Arrange — the first row carries the LTV, so it is the level's keep-first.
        collateral = [
            _adc_typed("P1", "loan", "L1", False, property_ltv=0.5),
            _adc_typed("P2", "loan", "L1", True),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert
        row = _row(df, "L1")
        assert row["commercial_collateral_value_uncapped"] == pytest.approx(200_000.0)
        assert row["has_income_cover"] is False

    @pytest.mark.parametrize("regime", ["b31", "crr"])
    def test_rows_at_the_loan_and_the_counterparty_level(self, regime: str) -> None:
        # Arrange — the loan-level row is the most specific level that links one.
        collateral = [
            _adc_typed("P1", "loan", "L1", False),
            _adc_typed("P2", "counterparty", "CP1", True),
        ]
        # Act
        df = _resolve([_loan("L1", 50_000.0)], collateral, regime=regime)
        # Assert
        assert _row(df, "L1")["has_income_cover"] is False


class TestPropertyTypeLowercased:
    """P1.362: ``property_type`` leaves the hierarchy lowercased.

    The input contract accepts it case-insensitively, while every downstream
    reader (the SA real-estate routing, the CRR Art. 164(4) LGD-floor bucket,
    the COREP / Pillar 3 property-kind rows) compares it to the lowercase value.
    Lowercasing is the whole normalisation: it mirrors the contract's DQ006
    check and does not strip or correct a value that check rejects.
    """

    @pytest.mark.parametrize(
        ("spelling", "lowercased"),
        [
            ("Commercial", "commercial"),
            ("COMMERCIAL", "commercial"),
            ("Residential", "residential"),
            ("commercial", "commercial"),
        ],
    )
    def test_collateral_property_type_is_lowercased(self, spelling: str, lowercased: str) -> None:
        # Act
        df = _resolve(
            [_loan("L1", 50_000.0)],
            [_property("P1", "loan", "L1", 100_000.0, property_type=spelling, property_ltv=0.5)],
        )

        # Assert
        assert _row(df, "L1")["property_type"] == lowercased

    def test_loan_level_property_type_is_lowercased(self) -> None:
        # Act: no collateral file, so the loan row's own property data is used.
        df = _resolve([_loan("L1", 50_000.0, property_type="Commercial", ltv=0.5)], None)

        # Assert
        assert _row(df, "L1")["property_type"] == "commercial"

    def test_no_property_type_stays_null(self) -> None:
        # Act
        df = _resolve([_loan("L1", 50_000.0)], None)

        # Assert
        assert _row(df, "L1")["property_type"] is None


class TestCollateralAdcFlags:
    """``re_collateral_is_adc`` / ``re_collateral_is_presold`` — PS1/26 Art. 124K."""

    def test_flags_reach_the_pledged_exposure(self) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0)],
            [_property("P1", "loan", "L1", 100_000.0, is_adc=True, is_presold=True)],
        )
        row = _row(df, "L1")
        assert row["re_collateral_is_adc"] is True
        assert row["re_collateral_is_presold"] is True

    def test_any_true_per_beneficiary_whatever_the_order(self) -> None:
        """Two pledges, one ADC: the exposure is ADC (any-True, not keep-first)."""
        for order in ([True, False], [False, True]):
            rows = [
                _property(f"P{i}", "loan", "L1", 100_000.0, is_adc=flag)
                for i, flag in enumerate(order)
            ]
            df = _resolve([_loan("L1", 50_000.0)], rows)
            assert _row(df, "L1")["re_collateral_is_adc"] is True, f"order {order}"

    def test_counterparty_pledge_flags_every_exposure(self) -> None:
        df = _resolve(
            [_loan("L1", 50_000.0), _loan("L2", 50_000.0)],
            [_property("P1", "counterparty", "CP1", 100_000.0, is_adc=True)],
        )
        assert _row(df, "L1")["re_collateral_is_adc"] is True
        assert _row(df, "L2")["re_collateral_is_adc"] is True

    def test_flags_are_false_without_adc_collateral(self) -> None:
        df = _resolve([_loan("L1", 50_000.0)], None)
        row = _row(df, "L1")
        assert row["re_collateral_is_adc"] is False
        assert row["re_collateral_is_presold"] is False
