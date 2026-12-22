"""
Structure checks on what a fact and the header HOLD, against the Filing Manual's own wording.

Pipeline position:
    CanonicalReturn  ->  check_structure / check_advisories  ->  findings

Why this exists: each case below passed the structure check and was written to
a file the Bank of England's XBRL Filing Manual (v1.0.1) rejects, or to one
that says something the return does not. ``test_structure.py`` pins which cell a
fact may sit in; these pin what may be in it.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from pack_builders import build_pack, build_return
from rwa_filer.model import DECIMALS_EXACT, FACT_SCHEMA
from rwa_filer.rules.catalogue import SEVERITY_WARNING
from rwa_filer.taxonomy.pack import TaxonomyPack
from rwa_filer.validate.returns import validate_return
from rwa_filer.validate.structure import (
    FINDING_CHOICE_NOT_LISTED,
    FINDING_DUPLICATE_FACT,
    FINDING_HEADER_INVALID,
    FINDING_MONETARY_ACCURACY,
    FINDING_OPEN_KEY_INVALID,
    FINDING_PERCENTAGE_SCALE,
    FINDING_VALUE_TYPE,
    check_advisories,
    check_structure,
    resolve_datapoints,
)

FRN_URI = "http://www.fca.org.uk/register"

#: Where the sample pack takes each type of value, as ``(table, row, column)``.
AMOUNT = ("T01.00.01.01", "0010", "0010")
RATIO = ("T01.00.01.01", "0010", "0020")
COMMENT = ("T01.00.01.01", "0010", "0030")
FLAG = ("T06.00.01.01", "0010", "0010")
DATE = ("T06.00.01.01", "0010", "0020")
CHOICE = ("T06.00.01.01", "0010", "0030")


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path)


def fact(
    at: tuple[str, str, str],
    value: float | None = None,
    text: str | None = None,
    decimals: int | None = None,
) -> tuple[object, ...]:
    table, row, column = at
    return (table, None, None, row, column, value, text, decimals)


def frame(*rows: tuple[object, ...]) -> pl.DataFrame:
    return pl.DataFrame(list(rows), schema=FACT_SCHEMA, orient="row")


def codes(ret_frame: pl.DataFrame, pack: TaxonomyPack, **header: object) -> list[str]:
    return [finding.code for finding in check_structure(build_return(ret_frame, **header), pack)]


# ---------------------------------------------------------------------------
# Text and dates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("written", ["20270331", "2027-W13-3", "2027-3-31", "2027-03-31T00:00:00"])
def test_a_date_is_year_month_day_with_dashes_and_nothing_else(
    pack: TaxonomyPack, written: str
) -> None:
    """``xs:date`` is one spelling; Python's ISO 8601 reader takes several."""
    assert codes(frame(fact(DATE, text=written)), pack) == [FINDING_VALUE_TYPE]


@pytest.mark.parametrize("character", ["\x00", "\x0b", "\x1f", "\ufffe", "\ufffd"])
def test_text_that_cannot_be_written_in_xml_or_was_unreadable_is_reported(
    pack: TaxonomyPack, character: str
) -> None:
    """The first four make the file malformed; the last stands for a byte the source lost."""
    # Act
    (finding,) = check_structure(
        build_return(frame(fact(COMMENT, text=f"Caf{character} Ltd"))), pack
    )

    # Assert
    assert finding.code == FINDING_VALUE_TYPE
    assert "character" in finding.positions[0].detail


def test_text_in_any_script_over_several_lines_is_accepted(pack: TaxonomyPack) -> None:
    assert codes(frame(fact(COMMENT, text="Café £5\tline\nπ 株式会社 😀")), pack) == []


@pytest.mark.parametrize("at", [AMOUNT, COMMENT], ids=["number-cell", "text-cell"])
def test_a_fact_holding_both_a_number_and_text_is_reported(
    pack: TaxonomyPack, at: tuple[str, str, str]
) -> None:
    """Only one of the two can be written, and the other would be lost without a word."""
    # Act
    (finding,) = check_structure(build_return(frame(fact(at, 5.0, "see note"))), pack)

    # Assert
    assert finding.code == FINDING_VALUE_TYPE
    assert "both a number and text" in finding.positions[0].detail


# ---------------------------------------------------------------------------
# Stated accuracy (rule 2.18)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("at", "value", "decimals", "accepted"),
    [
        (RATIO, 0.12, 2, False),
        (RATIO, 0.1234, 4, True),
        (RATIO, 0.1234, DECIMALS_EXACT, True),
        (AMOUNT, 1000.0, -4, False),
        (AMOUNT, 1000.0, -3, True),
    ],
)
def test_a_figure_states_at_least_the_accuracy_its_type_requires(
    pack: TaxonomyPack, at: tuple[str, str, str], value: float, decimals: int, accepted: bool
) -> None:
    # Act
    found = codes(frame(fact(at, value, decimals=decimals)), pack)

    # Assert
    assert found == ([] if accepted else [FINDING_MONETARY_ACCURACY])


@pytest.mark.parametrize(("decimals", "accepted"), [(-3, False), (0, True), (2, True), (99, True)])
def test_a_count_is_exact_to_the_unit(pack: TaxonomyPack, decimals: int, accepted: bool) -> None:
    # Arrange — T04's column 0020 takes a whole number.
    counted = frame(
        ("T04.00.01.01", None, None, "a", "0005", 1.0, None, None),
        ("T04.00.01.01", None, None, "a", "0020", 2000.0, None, decimals),
    )

    # Act / Assert
    assert codes(counted, pack) == ([] if accepted else [FINDING_MONETARY_ACCURACY])


# ---------------------------------------------------------------------------
# A percentage reported as 45 rather than 0.45 (rule 3.2)
# ---------------------------------------------------------------------------


def test_a_percentage_that_looks_multiplied_by_a_hundred_is_a_warning(pack: TaxonomyPack) -> None:
    # Arrange — 45 is 4,500%; 12.5 is the 1,250% risk weight, the largest there is.
    ret = build_return(
        frame(fact(RATIO, 45.0), ("T01.00.01.01", None, None, "0020", "0020", 12.5, None, None))
    )

    # Act
    (finding,) = check_advisories(ret, pack)
    validation = validate_return(ret, pack)

    # Assert
    assert (finding.code, finding.severity) == (FINDING_PERCENTAGE_SCALE, SEVERITY_WARNING)
    assert [position.row for position in finding.positions] == ["0010"]
    assert validation.structure == ()
    assert finding in validation.findings and finding not in validation.blocking


def test_a_choice_the_cell_does_not_list_is_a_warning(pack: TaxonomyPack) -> None:
    """A name of the taxonomy can be written, and an XBRL processor may still refuse it there."""
    # Arrange
    ret = build_return(frame(fact(CHOICE, text="tst_ZZ:x9")))

    # Act
    (finding,) = check_advisories(ret, pack)
    validation = validate_return(ret, pack)

    # Assert
    assert (finding.code, finding.severity) == (FINDING_CHOICE_NOT_LISTED, SEVERITY_WARNING)
    assert finding.positions[0].detail == (
        "'tst_ZZ:x9' is not on the list: the cell takes one of the 2 members of tst_ZZ:ZZ1: x1, x2"
    )
    assert validation.structure == ()


@pytest.mark.parametrize("choice", ["x1", "tst_ZZ:x2", " tst_ZZ:x2 "])
def test_a_listed_choice_is_no_warning(pack: TaxonomyPack, choice: str) -> None:
    assert check_advisories(build_return(frame(fact(CHOICE, text=choice))), pack) == []


# ---------------------------------------------------------------------------
# The header (rules 2.8 and 3.1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("identifier", "accepted"),
    [("123456", True), ("1234567", True), ("", False), ("12345", False), ("not an frn", False)],
)
def test_a_firm_reference_number_is_six_or_seven_digits(
    pack: TaxonomyPack, identifier: str, accepted: bool
) -> None:
    # Act
    found = check_structure(
        build_return(frame(fact(AMOUNT, 1.0)), entity_identifier=identifier, entity_scheme=FRN_URI),
        pack,
    )

    # Assert
    expected = [] if accepted else [(FINDING_HEADER_INVALID, "entity_identifier")]
    assert [(finding.code, finding.subject) for finding in found] == expected


@pytest.mark.parametrize("currency", ["ZZZ", "XXX", "UKP", "gbp"])
def test_a_reporting_currency_must_be_one_iso_4217_lists(pack: TaxonomyPack, currency: str) -> None:
    assert codes(frame(fact(AMOUNT, 1.0)), pack, currency=currency) == [FINDING_HEADER_INVALID]


# ---------------------------------------------------------------------------
# One member, two spellings
# ---------------------------------------------------------------------------


def test_an_open_sheet_named_by_its_code_and_by_its_qname_is_one_sheet(pack: TaxonomyPack) -> None:
    # Arrange
    twice = frame(
        ("T03.00.01.01", None, "GB", "0010", "0010", 70.0, None, None),
        ("T03.00.01.01", None, "eba_GA:GB", "0010", "0010", 71.0, None, None),
    )

    # Act / Assert
    assert codes(twice, pack) == [FINDING_DUPLICATE_FACT, "STR007"]
    assert resolve_datapoints(build_return(twice), pack)["open_key"].to_list() == ["GB", "GB"]


def test_a_text_key_that_cannot_be_written_in_xml_is_reported(tmp_path: Path) -> None:
    # Arrange — PRA001's OF 08.05.01.02 is keyed by text.
    from rwa_filer.taxonomy.pack import load_packaged

    packaged = load_packaged("mrl003-4.1.1")
    keyed = frame(
        ("BR01.00.01.01", None, None, "1", "999", None, "XS\x01", None),
        ("BR01.00.01.01", None, None, "1", "010", None, "Issuer", None),
    )

    # Act / Assert
    assert codes(keyed, packaged, module="MRL003") == [FINDING_OPEN_KEY_INVALID]
