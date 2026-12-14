"""
The filing package for a CRR estate: an XBRL instance on the EBA's 3.0 taxonomy.

Pipeline position:
    COREPTemplateBundle (CRR) -> filing.build_filing_package
        -> FilingOutcome(mapping, rwa-filer FilingPackage on COREP_OF_IND)

What is pinned here is what changes for CRR. The structure check runs as for
PRA001, and so do the publisher's rules — the EBA's, from the 3.0.1 release's
rule book. The estate has no C 00.01 (the nature of the report), which the EBA
requires of every return, so the return breaks those two rules and the file is
written only when the caller accepts it (``allow_rule_breaks``). Such a file is
never called submittable. The instance is filed on the release the estate is
laid out for, whatever the reference date.

References:
- src/rwa_calc/reporting/filing/package.py — the adapter under test
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND)
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from rwa_calc.reporting.filing import FilingOutcome, build_filing_package
from rwa_filer.boe.engine import STATUS_FAIL, STATUS_PASS
from rwa_filer.model import ReturnHeader
from rwa_filer.xbrl.reader import read_instance

from ._builders import build_corep, build_frame
from .test_canonical_crr import LEI, REFERENCE_DATE, eba_perimeter

if TYPE_CHECKING:
    from pathlib import Path

HEADER = ReturnHeader(LEI, REFERENCE_DATE, "COREP_OF_IND")
ENTRY_POINT = (
    "http://www.eba.europa.eu/eu/fr/xbrl/crr/fws/corep/its-005-2020/2020-11-15/mod/corep_of_ind.xsd"
)

#: C 07.00, corporates: original exposure and value adjustments.
FIGURES = {"0010": {"0010": 1_000_000.0, "0030": -5_000.0}}
#: "C 00.01 states the accounting standard" and "... the reporting level": run
#: on every return, and broken by one with no C 00.01.
NATURE_OF_REPORT_RULES = {"e4428_e", "e4431_e"}


def build(tmp_path: Path, header: ReturnHeader = HEADER, **options: bool) -> FilingOutcome:
    corep = build_corep(
        "CRR",
        c07_00={"corporate": build_frame(FIGURES)},
        reporting_evidence=eba_perimeter(filed=("C_07.00",)),
    )
    return build_filing_package(corep, header, tmp_path / "out", **options)


def test_a_crr_return_is_held_to_the_ebas_rules_and_is_not_written_while_one_is_broken(
    tmp_path: Path,
) -> None:
    # Act
    outcome = build(tmp_path)

    # Assert — the EBA's rules ran (some hold), and the ones a return with no
    # C 00.01 must break are among the broken.
    assert outcome.is_complete and not outcome.written
    assert outcome.blocked_by == "rules"
    assert outcome.package is not None
    results = outcome.package.validation.report.results
    assert any(result.status == STATUS_PASS for result in results)
    assert {result.rule_id for result in results if result.status == STATUS_FAIL} >= (
        NATURE_OF_REPORT_RULES
    )
    assert "VAL003" not in {finding.code for finding in outcome.package.validation.rules}


def test_a_crr_return_is_written_on_the_eba_taxonomy_when_the_caller_accepts_it(
    tmp_path: Path,
) -> None:
    # Act
    outcome = build(tmp_path, allow_rule_breaks=True)
    assert outcome.package is not None and outcome.package.instance_path is not None
    back = read_instance(outcome.package.instance_path)

    # Assert
    assert outcome.written and not outcome.is_submittable
    # The EBA's own file naming: the module code without its underscores.
    assert outcome.package.instance_path.name == f"{LEI}_COREPOFIND_2026-03-31.xbrl"
    assert ENTRY_POINT in outcome.package.instance_path.read_text(encoding="utf-8")
    assert back.findings == ()
    assert back.ret.facts.select("table", "sheet", "row", "column", "value").sort(
        "column"
    ).rows() == [
        ("C 07.00.a", "0008", "0010", "0010", 1_000_000.0),
        ("C 07.00.a", "0008", "0010", "0030", -5_000.0),
    ]


def test_a_crr_return_is_filed_on_the_release_it_is_laid_out_for(tmp_path: Path) -> None:
    """Dated after the EBA release's last day, it is still filed on 3.0.1 — and said so."""
    # Arrange
    header = ReturnHeader(LEI, date(2027, 3, 31), "COREP_OF_IND")

    # Act
    outcome = build(tmp_path, header, allow_rule_breaks=True, allow_incomplete=True)

    # Assert
    assert outcome.package is not None
    assert outcome.package.validation.release.version == "3.0.1"
