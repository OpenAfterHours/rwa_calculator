"""
One figure shown in two templates, with values that differ by rounding alone.

Pipeline position:
    CanonicalReturn  ->  check_structure / check_advisories / the rules / the writer

Why this exists: a source that works out one figure twice, once for each template
that shows it, can round it to 52,500,000.01 in one and 52,500,000.02 in the other.
The two cells are ONE fact in the submission, so the regulator never sees the penny
— and the structure check refused the whole return for it (``STR007``), whatever
accuracy the figures were stated to. Reported on a CSV return, 31 December 2026.

What is held here:

- The two values may differ by what the regulator's own equality rule would allow
  between them: half a unit of each one's stated accuracy (Filing Manual rule 2.18).
- What is accepted is said, never silent: a Warning (``STR016``) names each cell,
  the value filed and the difference.
- The rules read the value the file holds, in every cell that shows it, so the
  verdict on the return is the verdict on its file.
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from boe_builders import ref, rule
from pack_builders import VALID_LEI, build_pack, build_return
from rwa_filer.boe.engine import STATUS_FAIL, STATUS_PASS, Accuracy, evaluate_rules
from rwa_filer.cli import main
from rwa_filer.model import DECIMALS_EXACT, FACT_SCHEMA, CanonicalReturn
from rwa_filer.rules.catalogue import SEVERITY_WARNING
from rwa_filer.taxonomy.pack import TaxonomyPack
from rwa_filer.validate.structure import (
    FINDING_DUPLICATE_FACT,
    FINDING_INCONSISTENT_DATAPOINT,
    FINDING_ROUNDED_DATAPOINT,
    check_advisories,
    check_structure,
)
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import InstanceOptions, write_instance

#: The sample pack's one data point shown in two tables.
FIRST = "T05.00.01.01"
SECOND = "T05.00.01.02"

THOUSANDS, UNITS, PENCE = -3, 0, 2


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path)


def shown_twice(
    first: float, second: float, decimals: tuple[int | None, int | None] = (None, None)
) -> CanonicalReturn:
    """The sample's shared figure, given once through each table that shows it."""
    rows = [
        (FIRST, None, None, "0010", "0010", first, None, decimals[0]),
        (SECOND, None, None, "0010", "0010", second, None, decimals[1]),
    ]
    return build_return(pl.DataFrame(rows, schema=FACT_SCHEMA, orient="row"))


def blocking(ret: CanonicalReturn, pack: TaxonomyPack, monetary_decimals: int) -> set[str]:
    findings = check_structure(ret, pack, monetary_decimals=monetary_decimals)
    return {finding.code for finding in findings}


# ---------------------------------------------------------------------------
# How far apart the two may be
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("difference", "decimals", "accepted"),
    [
        (0.01, THOUSANDS, True),
        (0.02, THOUSANDS, True),
        (1_000.0, THOUSANDS, True),
        (1_000.01, THOUSANDS, False),
        (0.02, UNITS, True),
        (1.01, UNITS, False),
        (0.01, PENCE, True),
        (0.02, PENCE, False),
        (0.01, DECIMALS_EXACT, False),
    ],
)
@pytest.mark.parametrize("stated", [True, False], ids=["stated-by-the-source", "run-default"])
def test_two_cells_of_one_figure_may_differ_by_their_rounding_and_no_more(
    pack: TaxonomyPack, difference: float, decimals: int, accepted: bool, stated: bool
) -> None:
    # Arrange — 52.5m, so a penny is far below what a float comparison would forgive
    own = decimals if stated else None
    ret = shown_twice(52_500_000.0, 52_500_000.0 + difference, (own, own))

    # Act
    found = blocking(ret, pack, THOUSANDS if stated else decimals)
    warned = check_advisories(ret, pack, monetary_decimals=THOUSANDS if stated else decimals)

    # Assert — blocked, or accepted and said; never neither
    assert found == (set() if accepted else {FINDING_INCONSISTENT_DATAPOINT})
    assert {finding.code for finding in warned} == (
        {FINDING_ROUNDED_DATAPOINT} if accepted else set()
    )


def test_a_figure_stated_exact_allows_nothing_of_its_own(pack: TaxonomyPack) -> None:
    """Only the other cell's rounding is left to explain a difference."""
    assert blocking(shown_twice(1_400.0, 1_000.0, (DECIMALS_EXACT, -3)), pack, -3) == set()
    assert blocking(shown_twice(1_600.0, 1_000.0, (DECIMALS_EXACT, -3)), pack, -3) == {
        FINDING_INCONSISTENT_DATAPOINT
    }


def test_an_accuracy_the_filing_manual_does_not_permit_widens_nothing(pack: TaxonomyPack) -> None:
    """Stated to millions, two amounts 5,000 apart are still not one amount."""
    found = blocking(shown_twice(10_000.0, 15_000.0, (-6, -6)), pack, THOUSANDS)

    assert FINDING_INCONSISTENT_DATAPOINT in found


def test_one_cell_given_twice_is_still_refused(pack: TaxonomyPack) -> None:
    """That is a fault in the source, however close the two values are."""
    row = (FIRST, None, None, "0010", "0010")
    frame = pl.DataFrame(
        [(*row, 5.01, None, None), (*row, 5.02, None, None)], schema=FACT_SCHEMA, orient="row"
    )

    assert blocking(build_return(frame), pack, THOUSANDS) == {
        FINDING_DUPLICATE_FACT,
        FINDING_INCONSISTENT_DATAPOINT,
    }


# ---------------------------------------------------------------------------
# What is said about it
# ---------------------------------------------------------------------------


def test_the_warning_names_each_cell_the_value_filed_and_the_difference(
    pack: TaxonomyPack,
) -> None:
    # Act
    findings = check_advisories(shown_twice(100.01, 100.03), pack)

    # Assert — one per table, as every other finding about a cell
    assert [(item.subject, item.severity) for item in findings] == [
        (FIRST, SEVERITY_WARNING),
        (SECOND, SEVERITY_WARNING),
    ]
    (kept,), (dropped,) = (finding.positions for finding in findings)
    assert (kept.value, dropped.value) == (100.01, 100.03)
    assert "100.01" in dropped.detail
    assert f"{FIRST}[r0010][c0010]" in dropped.detail
    assert "0.02" in dropped.detail
    assert "0.02" in findings[1].message


def test_equal_values_are_not_mentioned(pack: TaxonomyPack) -> None:
    assert check_advisories(shown_twice(100.01, 100.01), pack) == []


# ---------------------------------------------------------------------------
# The file and the rules hold one value
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("decimals", "value", "stated"),
    [
        ((None, None), 100.01, "-3"),
        ((2, 2), 100.01, "2"),
        # The more accurate value, claimed at the accuracy that is true of both.
        ((-3, 2), 100.02, "-3"),
        ((None, 2), 100.02, "-3"),
    ],
)
def test_the_file_holds_the_most_accurate_value_once(
    pack: TaxonomyPack, decimals: tuple[int | None, int | None], value: float, stated: str
) -> None:
    # Act
    instance = write_instance(shown_twice(100.01, 100.02, decimals), pack)
    text = instance.content.decode()

    # Assert
    assert (instance.facts, instance.cells) == (1, 2)
    assert f'decimals="{stated}"' in text
    assert f">{value}</" in text


def test_the_rules_give_the_return_and_its_file_one_verdict(pack: TaxonomyPack) -> None:
    """``SECOND`` must be at most 100.01, compared exactly. The return says 100.02 there,
    and the file holds 100.01: it is the file the regulator runs the rule on."""
    # Arrange
    at_most = rule("at-most", f"{ref(SECOND, '0010', '0010')} <= 100.01", tables=(SECOND,))
    built = shown_twice(100.01, 100.02)
    options = InstanceOptions(monetary_decimals=THOUSANDS)
    filed = read_instance(write_instance(built, pack, options=options).content, pack=pack).ret

    # Act
    (before,) = evaluate_rules(built, pack, [at_most], accuracy=Accuracy(THOUSANDS))
    (after,) = evaluate_rules(filed, pack, [at_most], accuracy=Accuracy(THOUSANDS))

    # Assert
    assert before.status == after.status == STATUS_PASS


def test_values_further_apart_are_left_to_the_rules_as_given(pack: TaxonomyPack) -> None:
    # Arrange
    same = rule(
        "same",
        f"{ref(FIRST, '0010', '0010')} i= {ref(SECOND, '0010', '0010')}",
        tables=(FIRST, SECOND),
    )

    # Act
    (result,) = evaluate_rules(shown_twice(100.0, 5_100.0), pack, [same], accuracy=Accuracy(-3))

    # Assert
    assert result.status == STATUS_FAIL


# ---------------------------------------------------------------------------
# The case as it was reported: a CSV on a published module
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "ends", "code"),
    [
        ("", ("", ""), FINDING_ROUNDED_DATAPOINT),
        (",decimals", (",0", ",0"), FINDING_ROUNDED_DATAPOINT),
        (",decimals", (",2", ",2"), FINDING_INCONSISTENT_DATAPOINT),
    ],
    ids=["no-decimals-column", "units", "pence"],
)
def test_a_csv_with_the_standardised_total_two_pence_apart(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    header: str,
    ends: tuple[str, str],
    code: str,
) -> None:
    """The Standardised Approach total of OF 02.00 is OF 07.00's total sheet's."""
    # Arrange
    path = tmp_path / "return.csv"
    path.write_text(
        f"table,sheet,row,column,value{header}\n"
        f"OF02.00.01.01,,0050,0010,400000.00{ends[0]}\n"
        f"OF07.00.01.01,0001,0010,0220,400000.02{ends[1]}\n"
    )

    # Act
    main(
        [
            *("validate", str(path), "--entity", VALID_LEI, "--reference-date", "2027-03-31"),
            *("--module", "PRA001", "--format", "json"),
        ]
    )

    # Assert
    findings = json.loads(capsys.readouterr().out)["findings"]
    about = {item["code"] for item in findings} & {
        FINDING_ROUNDED_DATAPOINT,
        FINDING_INCONSISTENT_DATAPOINT,
    }
    assert about == {code}
