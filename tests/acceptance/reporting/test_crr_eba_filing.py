"""
Every registered CRR estate, filed on the EBA's 3.0 taxonomy: placed, fileable, read back.

Pipeline position:
    RUNS (CRR) -> pipeline -> COREPGenerator -> filing.build_canonical_return
        -> rwa_filer.validate_return (structure, then the EBA's rules)
        -> build_filing -> read_instance
        -> tests/expected_outputs/reporting/crr_eba_rule_breaks.json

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
- The EBA rules its return breaks are exactly the banked ones
  (``crr_eba_rule_breaks.json``), two-way: a rule that breaks on one more
  portfolio, or in more places, fails here, and so does a banked break that
  has gone — a fix must shrink the register.

What the register is, and is not. ``rwa-filer`` runs the EBA's published 3.0
validation rules on the return, as the Bank's gateway ran them on a CRR firm's
COREP. Every entry is a rule a return built from this calculator's CRR estate
alone does not meet. The register is a measurement, re-banked and never typed
(``REGEN_CRR_EBA_BREAKS=1 uv run pytest
tests/acceptance/reporting/test_crr_eba_filing.py -n 0``); it carries no reason
per entry, and no entry has been traced further than the rule and the cells of
its first failing evaluation. Its ``_note`` says what the entries have in
common. It is the CRR counterpart of the supervisory register's
``known_gateway_breaks``, without that register's reasons and owners: the
return it measures is filed for reference dates up to 31 December 2026 only.

What is NOT held here: completeness. Our CRR IRB sheets are per exposure class
where the EBA's C 08 axis also splits by own estimates of LGD, and some of our
C 07.00 risk-weight rows carry columns the EBA greys; those figures are
unplaced, listed per reason on the outcome, and stop a filing unless the caller
writes it incomplete on purpose.

References:
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON)
- src/rwa_calc/reporting/filing/canonical.py — the re-addressing and the reasons
- tests/acceptance/reporting/test_supervisory_validations.py — ``RUNS``
"""

from __future__ import annotations

import json
import os
from datetime import date
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS
from tests.fixtures.reporting_outputs import ReportingOutputs

from rwa_calc.reporting.filing import canonical
from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_calc.reporting.filing.crr_eba import CRR_FILING_TAXONOMY
from rwa_filer.boe.engine import STATUS_FAIL
from rwa_filer.filing import build_filing
from rwa_filer.model import DECIMALS_EXACT, ReturnHeader
from rwa_filer.release import resolve_release
from rwa_filer.validate.returns import validate_return
from rwa_filer.validate.structure import check_structure
from rwa_filer.xbrl.reader import read_instance

if TYPE_CHECKING:
    from tests.acceptance.reporting.test_supervisory_validations import GateInput

    from rwa_calc.reporting.filing.canonical import CanonicalMapping
    from rwa_filer.validate.returns import ReturnValidation

LEI = "5493001KJTIIGC8Y1R12"
#: A quarter-end inside the EBA 3.0.1 release's validity.
REFERENCE_DATE = date(2026, 3, 31)

MODULE = "COREP_OF_IND"

#: The CRR portfolios of the register's matrix.
CRR_RUNS = tuple(run for run in RUNS if run.framework == "CRR")

#: The EBA rules each portfolio's return breaks, as last measured.
BREAKS_PATH = (
    Path(__file__).resolve().parents[2]
    / "expected_outputs"
    / "reporting"
    / "crr_eba_rule_breaks.json"
)
REGEN = os.environ.get("REGEN_CRR_EBA_BREAKS") == "1"
BREAKS_NOTE = (
    "The EBA 3.0 validation rules (rwa-filer release 3.0.1, module COREP_OF_IND) that the "
    "return filed from each registered CRR portfolio breaks: rule -> its severity and how many "
    "of its evaluations do not hold. Measured by tests/acceptance/reporting/"
    "test_crr_eba_filing.py and re-banked with REGEN_CRR_EBA_BREAKS=1, never typed. Two-way: a "
    "break that is not here fails the test, and so does one here that has gone. What the "
    "entries have in common, as far as the first failing evaluation of each shows: (1) "
    "e4428_e and e4431_e on every portfolio - the estate has no C 00.01 (accounting standard, "
    "reporting level), which the EBA requires of every return; (2) C 08.01 totals with none of "
    "the breakdown rows, columns or sheets a rule sums them from (v0337_m, v0338_m, v0341_m, "
    "v4769_m); (3) the C 09.02 geographical breakdown against C 08.01 and C 08.02 (v04nn_m, "
    "v75nn_m, v87nn_m); (4) C 34 totals with a part not reported (v098nn_m). None has been "
    "traced to a cause in the generators or the filing mapping: IMPLEMENTATION_PLAN.md P2.121."
)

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
    pack = resolve_release(MODULE, CRR_FILING_TAXONOMY).pack

    # Act
    mapping, validation = _filed(run.portfolio)
    package = build_filing(mapping.canonical, tmp_path, pack=pack, allow_rule_breaks=True)

    # Assert — every placed figure is a fact the EBA taxonomy accepts ...
    assert mapping.placed_cells > 0
    structure = check_structure(mapping.canonical, pack, monetary_decimals=DECIMALS_EXACT)
    assert [(f.code, f.subject, f.actual) for f in structure] == []
    # ... every figure left out says why ...
    assert set(mapping.unplaced["reason"].unique()) <= DOCUMENTED_REASONS
    # ... and the written instance is the placed return.
    assert package.written and package.instance_path is not None
    back = read_instance(package.instance_path)
    coordinates = ["table", "sheet", "open_key", "row", "column"]
    placed = mapping.canonical.facts.select(coordinates).unique()
    assert back.findings == ()
    assert placed.join(back.ret.facts, on=coordinates, how="anti", nulls_equal=True).is_empty()


def test_the_eba_rules_each_crr_estate_breaks_are_exactly_the_banked_ones() -> None:
    """The CRR break register, two-way. See the module docstring for what it is."""
    # Act
    measured = {run.portfolio: _breaks(_filed(run.portfolio)[1]) for run in CRR_RUNS}
    if REGEN:
        _bank(measured)

    # Assert
    banked = json.loads(BREAKS_PATH.read_text(encoding="utf-8"))["breaks"]
    differences = [
        f"{portfolio} / {rule}: banked {banked.get(portfolio, {}).get(rule)} -> "
        f"now {measured.get(portfolio, {}).get(rule)}"
        for portfolio in sorted(set(banked) | set(measured))
        for rule in sorted(set(banked.get(portfolio, {})) | set(measured.get(portfolio, {})))
        if banked.get(portfolio, {}).get(rule) != measured.get(portfolio, {}).get(rule)
    ]
    assert not differences, (
        f"{len(differences)} EBA rule break(s) differ from {BREAKS_PATH.name}. A new or wider "
        "break is a finding to explain; one that has gone is banked by re-measuring "
        "(REGEN_CRR_EBA_BREAKS=1), never by editing the file:\n  " + "\n  ".join(differences[:40])
    )


def test_every_crr_estate_breaks_the_two_nature_of_report_rules_and_no_rule_is_skipped() -> None:
    """Why no CRR return from this estate alone is submittable, and that rules really ran."""
    for run in CRR_RUNS:
        # Act
        validation = _filed(run.portfolio)[1]

        # Assert — C 00.01 is not generated; and the verdict came from rules that ran
        assert {"e4428_e", "e4431_e"} <= set(_breaks(validation)), run.portfolio
        assert "VAL003" not in {finding.code for finding in validation.rules}, run.portfolio
        assert not validation.is_submittable, run.portfolio


def test_the_consolidated_module_takes_the_same_estate() -> None:
    """COREP_OF_CON lays the credit-risk tables out as COREP_OF_IND does."""
    # Arrange
    corep = ReportingOutputs(CRR_RUNS[0]).corep(prior=False)
    con = resolve_release("COREP_OF_CON", CRR_FILING_TAXONOMY).pack

    # Act
    individual, consolidated = (
        build_canonical_return(corep, ReturnHeader(LEI, REFERENCE_DATE, module))
        for module in (MODULE, "COREP_OF_CON")
    )

    # Assert
    assert individual.placed_cells == consolidated.placed_cells > 0
    assert individual.unplaced.equals(consolidated.unplaced)
    assert check_structure(consolidated.canonical, con, monetary_decimals=DECIMALS_EXACT) == []


def test_the_matrix_files_crr_portfolios_at_all() -> None:
    """A filter that silently matched nothing would make every test above vacuous."""
    assert len(CRR_RUNS) >= 10


@cache
def _filed(portfolio: str) -> tuple[CanonicalMapping, ReturnValidation]:
    """One CRR portfolio's estate, re-addressed to the EBA taxonomy and validated."""
    run = next(item for item in CRR_RUNS if item.portfolio == portfolio)
    release = resolve_release(MODULE, CRR_FILING_TAXONOMY)
    corep = ReportingOutputs(run).corep(prior=False)
    header = ReturnHeader(LEI, REFERENCE_DATE, MODULE)
    mapping = build_canonical_return(corep, header, pack=release.pack)
    return mapping, validate_return(mapping.canonical, release=release)


def _breaks(validation: ReturnValidation) -> dict[str, dict[str, Any]]:
    """Rule -> severity and unsatisfied evaluations, for each rule the return breaks."""
    assert validation.report is not None, "the EBA rules were not run"
    return {
        result.rule_id: {"severity": result.severity, "unsatisfied": result.unsatisfied}
        for result in sorted(validation.report.results, key=lambda item: item.rule_id)
        if result.status == STATUS_FAIL
    }


def _bank(measured: dict[str, dict[str, dict[str, Any]]]) -> None:
    """Write the register from what was just measured."""
    payload = {
        "_note": BREAKS_NOTE,
        "taxonomy": CRR_FILING_TAXONOMY,
        "module": MODULE,
        "breaks": {portfolio: measured[portfolio] for portfolio in sorted(measured)},
    }
    BREAKS_PATH.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
