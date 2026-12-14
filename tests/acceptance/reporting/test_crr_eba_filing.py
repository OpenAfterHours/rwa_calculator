"""
Every registered CRR estate, filed on the EBA's 3.0 taxonomy: placed, fileable, read back.

Pipeline position:
    RUNS (CRR) -> pipeline -> COREPGenerator -> filing.build_canonical_return
        -> rwa_filer.validate_return (structure) -> build_filing -> read_instance

Before 1 January 2027 a CRR firm's COREP own-funds return is filed on the EBA's
reporting framework 3.0 (module COREP_OF_IND or COREP_OF_CON, ``rwa-filer``
release 3.0.1, compiled from the EBA's own table linkbase). The unit tests pin
the adapter on synthetic frames; this file holds it on what the pipeline
actually generates, for every CRR portfolio of the supervisory register's matrix
(``RUNS``, imported and never re-declared, so a portfolio registered there is
filed here with no edit).

What is held, per portfolio:
- Every figure that is placed can be filed: the EBA taxonomy accepts each fact
  (no structure finding — a wrong type, a cell that is not a data point, two
  values for one data point).
- Every figure that is NOT placed carries a reason the adapter documents, so
  the gap between our CRR layout and the EBA's is a list, never a silence.
- The instance written from the placed figures reads back with no finding, and
  every placed cell is in it.

What is NOT held here: completeness. Our CRR IRB sheets are per exposure class
where the EBA's C 08 axis also splits by own estimates of LGD, and some of our
C 07.00 risk-weight rows carry columns the EBA greys; those figures are
unplaced, listed per reason on the outcome, and stop a filing unless the caller
writes it incomplete on purpose. No published EBA rule is run (the release
ships none): ``VAL003``.

References:
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON)
- src/rwa_calc/reporting/filing/canonical.py — the re-addressing and the reasons
- tests/acceptance/reporting/test_supervisory_validations.py — ``RUNS``
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS
from tests.fixtures.reporting_outputs import ReportingOutputs

from rwa_calc.reporting.filing import canonical
from rwa_calc.reporting.filing.canonical import CRR_FILING_TAXONOMY, build_canonical_return
from rwa_filer.filing import build_filing
from rwa_filer.model import ReturnHeader
from rwa_filer.release import resolve_release
from rwa_filer.validate.returns import validate_return
from rwa_filer.xbrl.reader import read_instance

if TYPE_CHECKING:
    from pathlib import Path

    from tests.acceptance.reporting.test_supervisory_validations import GateInput

LEI = "5493001KJTIIGC8Y1R12"
#: A quarter-end inside the EBA 3.0.1 release's validity.
REFERENCE_DATE = date(2026, 3, 31)

#: The CRR portfolios of the register's matrix.
CRR_RUNS = tuple(run for run in RUNS if run.framework == "CRR")

#: Every reason the adapter can give for a cell it does not place: its published
#: ``REASON_*`` constants, and the IRB-specific gaps it names inline.
DOCUMENTED_REASONS = frozenset(
    {value for name, value in vars(canonical).items() if name.startswith("REASON_")}
    | {
        "missing_internal_grade_or_pd",
        "missing_irb_opening_balance",
        "missing_irb_closing_balance",
        "unattributed_irb_movement",
        "missing_irb_movement_ledger",
    }
)


@pytest.mark.parametrize("run", CRR_RUNS, ids=lambda run: run.portfolio)
def test_a_registered_crr_estate_is_filed_on_the_eba_taxonomy(
    run: GateInput, tmp_path: Path
) -> None:
    # Arrange
    pack = resolve_release("COREP_OF_IND", CRR_FILING_TAXONOMY).pack
    corep = ReportingOutputs(run).corep(prior=False)
    header = ReturnHeader(LEI, REFERENCE_DATE, "COREP_OF_IND")

    # Act
    mapping = build_canonical_return(corep, header, pack=pack)
    validation = validate_return(mapping.canonical, pack)
    package = build_filing(mapping.canonical, tmp_path, pack=pack, allow_rule_breaks=True)

    # Assert — every placed figure is a fact the EBA taxonomy accepts ...
    assert mapping.placed_cells > 0
    assert [(f.code, f.subject, f.actual) for f in validation.structure] == []
    # ... every figure left out says why ...
    assert set(mapping.unplaced["reason"].unique()) <= DOCUMENTED_REASONS
    # ... and the written instance is the placed return.
    assert package.written and package.instance_path is not None
    back = read_instance(package.instance_path)
    coordinates = ["table", "sheet", "open_key", "row", "column"]
    placed = mapping.canonical.facts.select(coordinates).unique()
    assert back.findings == ()
    assert placed.join(back.ret.facts, on=coordinates, how="anti", nulls_equal=True).is_empty()


def test_the_consolidated_module_takes_the_same_estate() -> None:
    """COREP_OF_CON lays the credit-risk tables out as COREP_OF_IND does."""
    # Arrange
    corep = ReportingOutputs(CRR_RUNS[0]).corep(prior=False)
    con = resolve_release("COREP_OF_CON", CRR_FILING_TAXONOMY).pack

    # Act
    individual, consolidated = (
        build_canonical_return(corep, ReturnHeader(LEI, REFERENCE_DATE, module))
        for module in ("COREP_OF_IND", "COREP_OF_CON")
    )

    # Assert
    assert individual.placed_cells == consolidated.placed_cells > 0
    assert individual.unplaced.equals(consolidated.unplaced)
    assert validate_return(consolidated.canonical, con).structure == ()


def test_the_matrix_files_crr_portfolios_at_all() -> None:
    """A filter that silently matched nothing would make every test above vacuous."""
    assert len(CRR_RUNS) >= 10
