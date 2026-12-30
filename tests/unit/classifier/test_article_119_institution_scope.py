"""CLS021: a ``financial_institution`` is weighted as a bank only while the rules say so.

CRR Art. 119(5) weights an exposure to a financial institution that is authorised
and supervised on prudential requirements comparable to an institution's as an
exposure to an institution. PRA2026/19 (made with PS16/26) leaves that paragraph
blank from 1 January 2027 and scopes the Standardised institution class to
"Article 119 institutions": UK credit institutions, UK designated investment
firms, UK investment firms under Part 9C rules and the overseas firms the
Overseas Prudential Requirements Regime designates.

The engine cannot tell from ``entity_type = "financial_institution"`` whether the
obligor is one of those, so Basel 3.1 keeps the institution weight and names the
population it could be wrong for. The CRR run says nothing: Art. 119(5) is in
force there.

References:
- CRR Art. 119(5)
- PS1/26, paragraph 119 (as amended by PRA2026/19)
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import ResolvedHierarchyBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import (
    ERROR_FINANCIAL_INSTITUTION_SCOPE,
    CalculationError,
    ErrorSeverity,
)
from rwa_calc.domain.enums import ExposureClass
from rwa_calc.engine.classify import ExposureClassifier
from tests.fixtures.resolved_bundle import make_counterparty_lookup
from tests.fixtures.sme_assets_fallback.sme_assets_fallback import make_null_both_bundle

_B31 = CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))
_CRR = CalculationConfig.crr(reporting_date=date(2026, 12, 31))


def _bundle(entity_type: str) -> ResolvedHierarchyBundle:
    """The one-loan bundle with its obligor re-typed."""
    bundle = make_null_both_bundle()
    lookup = bundle.counterparty_lookup
    counterparties = lookup.counterparties.with_columns(pl.lit(entity_type).alias("entity_type"))
    return replace(
        bundle,
        counterparty_lookup=make_counterparty_lookup(
            counterparties=counterparties, rating_inheritance=lookup.rating_inheritance
        ),
    )


def _scope_warnings(errors: list[CalculationError]) -> list[CalculationError]:
    return [error for error in errors if error.code == ERROR_FINANCIAL_INSTITUTION_SCOPE]


@pytest.mark.parametrize("entity_type", ["financial_institution", "Financial_Institution"])
def test_basel_3_1_warns_that_a_financial_institution_may_not_be_an_institution(
    entity_type: str,
) -> None:
    result = ExposureClassifier().classify(_bundle(entity_type), _B31)

    (warning,) = _scope_warnings(result.classification_errors)
    assert warning.severity is ErrorSeverity.WARNING
    assert warning.field_name == "entity_type"
    assert warning.message.startswith("1 counterparty row(s)")
    assert "PRA2026/19" in (warning.regulatory_reference or "")


def test_the_warning_leaves_the_exposure_class_alone() -> None:
    result = ExposureClassifier().classify(_bundle("financial_institution"), _B31)

    row = result.all_exposures.select("exposure_class_sa").collect()
    assert row["exposure_class_sa"].to_list() == [ExposureClass.INSTITUTION.value]


@pytest.mark.parametrize("entity_type", ["bank", "institution", "corporate"])
def test_other_entity_types_are_not_questioned(entity_type: str) -> None:
    result = ExposureClassifier().classify(_bundle(entity_type), _B31)

    assert _scope_warnings(result.classification_errors) == []


def test_crr_still_has_article_119_5_so_nothing_is_said() -> None:
    result = ExposureClassifier().classify(_bundle("financial_institution"), _CRR)

    assert _scope_warnings(result.classification_errors) == []
