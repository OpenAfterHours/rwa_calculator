"""
The writer, asked for the file despite the structure findings.

A build that is told to write anyway hands the writer the findings its
validation made (``writer._write_expressible``). These tests pin what the
writer owes in return, at the writer's own level:

- what it writes is exactly what the return WITHOUT the left-out cells writes,
  byte for byte — leaving a cell out never changes another fact;
- the filing indicators stay the return's own: a template the return reports
  is declared as reported even where every cell of it was left out, because
  which templates a return reports is the return's statement, not the file's;
- nothing makes it refuse: a fact that cannot be written is recorded as left
  out even where no finding names it, which is the case a build cannot reach
  (its findings always come from the structure check) and the one that would
  otherwise end as an exception with no file;
- a fact it turns away leaves nothing behind — no context, namespace or unit
  that no written fact uses, which the Filing Manual forbids;
- the file is well-formed whatever the header holds.

The build's side — when this path is taken, the manifest, each structure
finding in turn — is ``tests/test_filing.py``.

Mutation evidence — each was applied to ``xbrl/writer.py`` and the named test
went red:
- ``_Omissions.without_named`` returning ``resolved`` unchanged:
  ``test_what_is_written_is_the_return_without_the_cells_left_out``.
- the ``datapoint is None`` refusal removed from ``_xbrl_facts``:
  ``test_a_fact_no_finding_names_is_left_out_rather_than_refused`` (KeyError).
- ``_Document.add`` registering the context before working out the fact's
  body: ``test_a_fact_turned_away_leaves_no_context_or_namespace_behind``.
- ``_currency_code`` returning ``currency.upper()``:
  ``test_a_currency_that_is_no_code_still_gives_a_well_formed_file``.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import polars as pl
import pytest

from pack_builders import build_pack, build_return
from rwa_filer.model import CanonicalReturn
from rwa_filer.taxonomy.pack import TaxonomyPack
from rwa_filer.validate.structure import check_structure
from rwa_filer.xbrl import writer
from rwa_filer.xbrl.writer import InstanceOptions, LeftOut, UnwritableReturnError

COLUMNS = ["table", "sheet", "open_key", "row", "column", "value", "text_value"]

#: Three monetary cells of T01, which the taxonomy takes as they are.
SOUND = (
    ("T01.00.01.01", None, None, "0010", "0010", 100.0),
    ("T01.00.01.01", None, None, "0020", "0010", 60.0),
    ("T01.00.01.01", None, None, "0030", "0010", 40.0),
)

#: A date cell of T06, which the taxonomy takes.
A_DATE = ("T06.00.01.01", None, None, "0010", "0020", None, "2027-03-31")

#: The boolean cell beside it, holding neither ``true`` nor ``false``. Unlike
#: the two cells below, the writer would write this one as it stands — it is
#: text, and text is what a boolean is written as — so only the finding that
#: names it keeps it out of the file.
NOT_A_BOOLEAN = ("T06.00.01.01", None, None, "0010", "0010", None, "maybe")

#: A cell the taxonomy greys out: no data point, so nothing to be written as.
GREYED = ("T01.00.01.01", None, None, "0030", "0020", 0.5)

#: A monetary cell of T03, reported for ``GB``, which the taxonomy takes.
FOR_GB = ("T03.00.01.01", None, "GB", "0010", "0010", 5.0)

#: The same cell reported for ``FR``, holding text. Its context is its own —
#: no other fact here is reported for ``FR``.
TEXT_FOR_A_NUMBER = ("T03.00.01.01", None, "FR", "0010", "0010", None, "n/a")


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path / "pack")


def ret(*rows: tuple[object, ...], **header: str) -> CanonicalReturn:
    padded = [(*row, *([None] * (len(COLUMNS) - len(row)))) for row in rows]
    return build_return(pl.DataFrame(padded, schema=COLUMNS, orient="row"), **header)


def test_what_is_written_is_the_return_without_the_cells_left_out(pack: TaxonomyPack) -> None:
    # Arrange — the sound cells, and three the structure check names.
    whole = ret(*SOUND, FOR_GB, A_DATE, GREYED, TEXT_FOR_A_NUMBER, NOT_A_BOOLEAN)
    findings = check_structure(whole, pack)
    options = InstanceOptions()

    # Act
    despite = writer._write_expressible(whole, pack, options, findings)
    without = writer._write_checked(ret(*SOUND, FOR_GB, A_DATE), pack, options)

    # Assert — the same bytes, and the same counts, as if they had never been there.
    assert sorted((item.cell, item.code) for item in despite.left_out) == [
        ("T01.00.01.01[r0030][c0020]", "STR002"),
        ("T03.00.01.01[FR][r0010][c0010]", "STR006"),
        ("T06.00.01.01[r0010][c0010]", "STR006"),
    ]
    assert despite.content == without.content
    assert (despite.facts, despite.cells, despite.contexts) == (
        without.facts,
        without.cells,
        without.contexts,
    )


def test_a_fact_no_finding_names_is_left_out_rather_than_refused(pack: TaxonomyPack) -> None:
    # Arrange — a cell with no data point, and no finding handed over for it.
    whole = ret(*SOUND, GREYED)

    # Act
    instance = writer._write_expressible(whole, pack, InstanceOptions(), ())

    # Assert — left out by the writer itself, under no finding's code.
    assert instance.left_out == (
        LeftOut(
            cell="T01.00.01.01[r0030][c0020]",
            code=None,
            holds="0.5",
            reason="the taxonomy has no reportable cell there",
        ),
    )
    assert instance.facts == len(SOUND)


def test_a_fact_turned_away_leaves_no_context_or_namespace_behind(pack: TaxonomyPack) -> None:
    # Arrange — the only fact for ``FR``, turned away when it is written: a
    # context made for it would be one no fact in the file uses.
    whole = ret(*SOUND, FOR_GB, TEXT_FOR_A_NUMBER)
    options = InstanceOptions()

    # Act
    instance = writer._write_expressible(whole, pack, options, ())
    without = writer._write_checked(ret(*SOUND, FOR_GB), pack, options)

    # Assert — the contexts the written facts use, and no trace of ``FR``.
    assert [(item.cell, item.code) for item in instance.left_out] == [
        ("T03.00.01.01[FR][r0010][c0010]", None)
    ]
    assert instance.content == without.content
    assert instance.contexts == without.contexts
    assert b"FR" not in instance.content


def test_a_template_stays_declared_when_every_cell_of_it_was_left_out(
    pack: TaxonomyPack,
) -> None:
    # Arrange — T03's only cell is one the file cannot hold.
    whole = ret(*SOUND, TEXT_FOR_A_NUMBER)
    findings = check_structure(whole, pack)

    # Act
    instance = writer._write_expressible(whole, pack, InstanceOptions(), findings)

    # Assert — the return reports T03, and the file still says so.
    assert len(instance.left_out) == 1 and instance.facts == len(SOUND)
    assert instance.filing_indicators == tuple(
        sorted({pack.tables[code].filing_indicator for code in ("T01.00.01.01", "T03.00.01.01")})
    )


def test_the_writer_handed_a_return_as_checked_still_refuses_it(pack: TaxonomyPack) -> None:
    # Arrange
    whole = ret(*SOUND, TEXT_FOR_A_NUMBER)

    # Act / Assert — leaving out is asked for, never the default.
    with pytest.raises(UnwritableReturnError, match=r"T03\.00\.01\.01\[FR\]\[r0010\]\[c0010\]"):
        writer._write_checked(whole, pack, InstanceOptions())


@pytest.mark.parametrize(
    ("currency", "unit"),
    [
        ("GBP", "iso4217:GBP"),
        ("gbp", "iso4217:GBP"),
        ("pounds & pence", "iso4217:POUNDSPENCE"),
        ('<"£">', "iso4217:XXX"),
    ],
)
def test_a_currency_that_is_no_code_still_gives_a_well_formed_file(
    pack: TaxonomyPack, currency: str, unit: str
) -> None:
    # Arrange — the header's currency is a structure finding of its own
    # (STR008); it reaches the writer only in a file written despite it.
    whole = ret(*SOUND, currency=currency)

    # Act
    instance = writer._write_expressible(whole, pack, InstanceOptions(), ())

    # Assert — it parses, and the unit states what is left of the currency.
    root = ElementTree.fromstring(instance.content)
    measures = [element.text for element in root.iter("{http://www.xbrl.org/2003/instance}measure")]
    assert measures == [unit]
    assert instance.left_out == ()
