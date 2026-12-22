"""
A CRR run that holds OTC derivatives says that their CVA requirement is missing.

CRR Art. 382(1) requires own funds for CVA risk on every OTC derivative. The calculator
prices CVA for Basel 3.1 only, and until the pipeline review of 2026-12-21 a CRR run left
the amount out of its total and out of C 02.00 without a word.

References:
- CRR Art. 382(1), 384
- IMPLEMENTATION_PLAN.md P7.9 (the CRR Art. 384 method itself)
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import ERROR_CRR_CVA_NOT_CALCULATED
from rwa_calc.domain.enums import ErrorSeverity, PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting import COREPGenerator
from tests.fixtures.p8_60.cva_a1_builder import build_raw_data_bundle_cva_a1
from tests.fixtures.small_book import counterparty, loan, run_book


@pytest.fixture(scope="module")
def derivative_run() -> AggregatedResultBundle:
    """One interest-rate swap with a financial counterparty, under CRR."""
    config = CalculationConfig.crr(
        reporting_date=date(2026, 6, 30), permission_mode=PermissionMode.STANDARDISED
    )
    return PipelineOrchestrator().run_with_data(build_raw_data_bundle_cva_a1(), config)


def test_the_run_names_the_missing_requirement(derivative_run: AggregatedResultBundle) -> None:
    """One warning, with the number of counterparties, and no CVA amount."""
    (error,) = [e for e in derivative_run.errors if e.code == ERROR_CRR_CVA_NOT_CALCULATED]

    assert derivative_run.cva_rwa is None
    assert error.severity is ErrorSeverity.WARNING
    assert (error.field_name, error.actual_value) == ("cva_rwa", "1")
    assert error.regulatory_reference == "CRR Art. 382(1), 384"


def test_the_return_names_the_missing_cell(derivative_run: AggregatedResultBundle) -> None:
    """C 02.00 row 0640 stays empty and the return says whose figure goes there."""
    corep = COREPGenerator().generate_from_lazyframe(derivative_run.results, framework="CRR")
    (cell,) = corep.c_02_00.filter(pl.col("row_ref") == "0640")["0010"]

    assert not cell
    assert [note for note in corep.missing_reporting_inputs if "0640" in note]


def test_a_book_without_derivatives_is_left_alone() -> None:
    """A loan needs no CVA capital, so neither place says anything."""
    book = run_book(
        "CRR",
        irb=False,
        counterparties=[counterparty("C")],
        loans=[loan("L", "C", 1_000_000.0)],
    )
    corep = COREPGenerator().generate_from_lazyframe(book.results.lazy(), framework="CRR")

    assert ERROR_CRR_CVA_NOT_CALCULATED not in book.codes
    assert not [note for note in corep.missing_reporting_inputs if "0640" in note]
