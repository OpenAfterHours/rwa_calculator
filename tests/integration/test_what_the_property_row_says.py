"""
A property row is read for what it says it is.

Two collateral rows were read for something they did not say:

- a row whose ``property_type`` is "adc" says that the loan finances development. The
  engine read the separate ``is_adc`` flag only, so PS1/26 Art. 124K(1)'s 150% was
  missed when the type alone was given (P1.536);
- a row whose ``collateral_type`` is not real estate says that the security is not
  property. The engine read its ``property_ltv`` anyway and priced the loan as a
  mortgage (P1.502).

ADC is a Basel 3.1 class. The engine also took a development loan out of the SME class
under the CRR, which has no ADC weight, and with it the Art. 501 supporting factor.

References:
- PS1/26 Glossary "ADC exposure": "an exposure to a corporate or special purpose entity
  financing any land acquisition for development and construction purposes, or financing
  development and construction of any residential real estate or commercial real estate"
- PS1/26 Art. 124K(1): "an institution shall assign a risk weight of 150% to an ADC
  exposure"
- CRR Art. 125-126; PS1/26 Art. 124, 124A: the real estate weights need real estate
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.small_book import (
    Regime,
    collateral,
    counterparty,
    external_rating,
    loan,
    run_book,
)

REGIMES: tuple[Regime, ...] = ("CRR", "B31")


class TestDevelopmentProperty:
    """A £400,000 loan to a CQS 1 corporate; its own weight is 20%."""

    @staticmethod
    def _risk_weight(regime: Regime, *, entity_type: str = "corporate", **tables: Any) -> float:
        book = run_book(
            regime,
            irb=False,
            counterparties=[counterparty("DEV", entity_type)],
            ratings=[external_rating("DEV", cqs=1)],
            loans=[loan("L", "DEV", 400_000.0, **tables.pop("loan_fields", {}))],
            **tables,
        )
        return book.row("L")["risk_weight"]

    @pytest.mark.parametrize("value", ["adc", "ADC"])
    def test_a_property_typed_adc_makes_the_loan_adc(self, value: str) -> None:
        property_row = collateral("L", "real_estate", 800_000.0, property_type=value)
        assert self._risk_weight("B31", collateral=[property_row]) == pytest.approx(1.5)

    def test_one_adc_property_among_several_is_enough(self) -> None:
        # Both rows qualify and neither depends on rent: without the ADC reading the
        # loan is commercial real estate at Art. 124H's 60%.
        assessed = {"is_qualifying_re": True, "is_income_producing": False}
        completed = collateral(
            "L", "real_estate", 800_000.0, property_type="commercial", property_ltv=0.5, **assessed
        )
        development = collateral("L", "real_estate", 800_000.0, property_type="adc", **assessed)
        rows = [completed, {**development, "collateral_reference": "K2"}]
        assert self._risk_weight("B31", collateral=rows) == pytest.approx(1.5)

    def test_the_type_given_on_the_loan_row_counts(self) -> None:
        fields = {"property_type": "adc", "ltv": 0.5}
        assert self._risk_weight("B31", loan_fields=fields) == pytest.approx(1.5)

    def test_a_pre_sold_residential_development_still_reaches_100_percent(self) -> None:
        # Art. 124K(2) is for residential development, so the row must say residential.
        property_row = collateral(
            "L",
            "real_estate",
            800_000.0,
            property_type="residential",
            is_adc=True,
            is_presold=True,
        )
        assert self._risk_weight("B31", collateral=[property_row]) == pytest.approx(1.0)

    def test_crr_keeps_the_corporate_weight(self) -> None:
        property_row = collateral("L", "real_estate", 800_000.0, property_type="adc")
        assert self._risk_weight("CRR", collateral=[property_row]) == pytest.approx(0.2)

    def test_a_natural_person_is_outside_the_adc_definition(self) -> None:
        property_row = collateral("L", "real_estate", 800_000.0, property_type="adc")
        weight = self._risk_weight("B31", entity_type="individual", collateral=[property_row])
        assert weight != pytest.approx(1.5)


class TestDevelopmentLoanToAnSme:
    """A £400,000 development loan to an unrated corporate with a £10m turnover."""

    @staticmethod
    def _rwa(regime: Regime, **loan_fields: Any) -> float:
        return run_book(
            regime,
            irb=False,
            counterparties=[counterparty("DEV", annual_revenue=10_000_000.0)],
            loans=[loan("L", "DEV", 400_000.0, **loan_fields)],
        ).rwa

    @pytest.mark.parametrize(
        "says_development",
        [
            {"is_under_construction": True},
            {"product_type": "development_finance"},
            {"property_type": "adc"},
        ],
        ids=["under_construction", "product", "property_type"],
    )
    def test_crr_keeps_the_sme_factor(self, says_development: dict[str, Any]) -> None:
        # 400,000 x 100% x 0.7619 (Art. 501), as for any loan to the same firm.
        assert self._rwa("CRR", **says_development) == pytest.approx(304_760.0)
        assert self._rwa("CRR") == pytest.approx(304_760.0)

    def test_basel_3_1_weights_it_as_adc_not_as_an_sme(self) -> None:
        # Art. 124K(1) 150%, against Art. 122(11)'s 85% for an ordinary SME loan.
        assert self._rwa("B31", is_under_construction=True) == pytest.approx(600_000.0)
        assert self._rwa("B31") == pytest.approx(340_000.0)


class TestSecurityThatIsNotProperty:
    """A £500,000 mortgage-product loan to an individual; 75% without property."""

    @staticmethod
    def _rwa(regime: Regime, rows: list[dict[str, Any]]) -> float:
        tables = {"collateral": rows} if rows else {}
        return run_book(
            regime,
            irb=False,
            counterparties=[counterparty("P", "individual", is_managed_as_retail=True)],
            loans=[loan("L", "P", 500_000.0, product_type="mortgage")],
            **tables,
        ).rwa

    @pytest.mark.parametrize("regime", REGIMES)
    @pytest.mark.parametrize("collateral_type", ["other_physical", "receivables"])
    def test_a_loan_to_value_on_other_security_is_not_a_mortgage(
        self, regime: Regime, collateral_type: str
    ) -> None:
        # Arrange
        item = collateral("L", collateral_type, 1_000_000.0)
        with_ltv = {**item, "property_ltv": 0.5, "property_type": "residential"}
        # Act
        rwa = self._rwa(regime, [with_ltv])
        # Assert
        assert rwa == pytest.approx(self._rwa(regime, [item])) == pytest.approx(375_000.0)

    @pytest.mark.parametrize("regime", REGIMES)
    def test_the_same_row_typed_real_estate_is_a_mortgage(self, regime: Regime) -> None:
        # The control: only the type differs, so the test above cannot pass by accident.
        item = collateral(
            "L",
            "real_estate",
            1_000_000.0,
            property_ltv=0.5,
            property_type="residential",
            is_qualifying_re=True,
        )
        assert self._rwa(regime, [item]) < 200_000.0
