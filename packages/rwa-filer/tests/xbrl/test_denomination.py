"""
Amounts in their currency of denomination (Filing Manual rule 3.1), written and read.

Pipeline position:
    CanonicalReturn  ->  structure  ->  writer: unit of each monetary fact
    instance         ->  reader: reporting currency, and each fact's unit checked

Why this exists: rule 3.1(a) puts every monetary fact in ONE currency, except
the facts whose context carries the ``CA:x1`` member of the currency conversion
approach dimension, which rule 3.1(b) puts in the currency the instrument is
denominated in. MRL003 (BR01, MREL debt) reports two such amounts per
instrument beside the same instrument's amounts in the reporting currency, and
names the instrument's currency in the same row. The writer put all of them in
the reporting currency, so a USD 100m bond was filed as GBP 100m; the reader
took the file's reporting currency to be whichever came first in the alphabet.

The return below is one MREL instrument. Column 150 is its original currency,
160 and 165 its amounts in that currency, 170 the amount in the reporting one.
"""

from __future__ import annotations

from datetime import date
from xml.etree import ElementTree

import polars as pl
import pytest

from pack_builders import VALID_LEI
from rwa_filer.model import FACT_SCHEMA, CanonicalReturn, ReturnHeader
from rwa_filer.taxonomy.pack import TaxonomyPack, load_packaged
from rwa_filer.validate.structure import FINDING_DENOMINATION_CURRENCY, check_structure
from rwa_filer.xbrl.filing_rules import FINDING_FILING_RULE
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import (
    NS_XBRLI,
    InstanceOptions,
    UnwritableReturnError,
    _write_expressible,
    write_instance,
)

TABLE = "BR01.00.01.01"
KEY, CURRENCY, ORIGINAL, OUTSTANDING, REPORTED = "999", "150", "160", "165", "170"


@pytest.fixture(scope="module")
def pack() -> TaxonomyPack:
    return load_packaged("mrl003-4.1.1")


def instruments(*rows: tuple[str, str | None], reporting: str = "GBP") -> CanonicalReturn:
    """One row per ``(identifier, original currency)``, with its three amounts."""
    cells: list[tuple[object, ...]] = []
    for name, currency in rows:
        cells.append((TABLE, None, None, name, KEY, None, name, None))
        if currency is not None:
            cells.append((TABLE, None, None, name, CURRENCY, None, currency, None))
        for column, value in ((ORIGINAL, 100.0), (OUTSTANDING, 90.0), (REPORTED, 72.0)):
            cells.append((TABLE, None, None, name, column, value, None, 0))
    header = ReturnHeader(VALID_LEI, date(2026, 6, 30), "MRL003", reporting)
    return CanonicalReturn.from_frame(header, pl.DataFrame(cells, schema=FACT_SCHEMA, orient="row"))


def units_by_value(content: bytes) -> dict[str, set[str]]:
    """``{value as written: the currencies it is stated in}``."""
    root = ElementTree.fromstring(content)
    measures = {
        unit.get("id"): (unit.findtext(f"{{{NS_XBRLI}}}measure") or "").rpartition(":")[2]
        for unit in root.iter(f"{{{NS_XBRLI}}}unit")
    }
    found: dict[str, set[str]] = {}
    for fact in root:
        if fact.get("unitRef") is not None:
            found.setdefault(fact.text or "", set()).add(measures[fact.get("unitRef")])
    return found


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("written", ["USD", "eba_CU:USD"])
def test_an_amount_in_its_currency_of_denomination_is_written_in_that_currency(
    pack: TaxonomyPack, written: str
) -> None:
    # Act
    content = write_instance(instruments(("A", written), ("B", "EUR")), pack).content

    # Assert — the reporting-currency amounts stay in the reporting currency.
    assert units_by_value(content) == {
        "100": {"USD", "EUR"},
        "90": {"USD", "EUR"},
        "72": {"GBP"},
    }


@pytest.mark.parametrize("currency", [None, "eba_CU:x0", "XXX"])
def test_an_amount_whose_currency_the_row_does_not_give_is_reported(
    pack: TaxonomyPack, currency: str | None
) -> None:
    """There is no true unit to write it in, and the reporting currency would be a false one."""
    # Act
    ret = instruments(("A", currency), ("B", "EUR"))
    (finding,) = check_structure(ret, pack)

    # Assert
    assert (finding.code, finding.is_blocking) == (FINDING_DENOMINATION_CURRENCY, True)
    assert [(p.row, p.column) for p in finding.positions] == [("A", ORIGINAL), ("A", OUTSTANDING)]
    assert "column 150" in finding.message
    with pytest.raises(UnwritableReturnError, match=FINDING_DENOMINATION_CURRENCY):
        write_instance(ret, pack)


def test_a_file_written_regardless_leaves_such_an_amount_out(pack: TaxonomyPack) -> None:
    # Arrange
    ret = instruments(("A", None))

    # Act
    instance = _write_expressible(ret, pack, InstanceOptions(), check_structure(ret, pack))

    # Assert
    assert units_by_value(instance.content) == {"72": {"GBP"}}
    assert [left.code for left in instance.left_out] == [FINDING_DENOMINATION_CURRENCY] * 2


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def test_the_reporting_currency_is_that_of_the_amounts_in_the_reporting_currency(
    pack: TaxonomyPack,
) -> None:
    """EUR and AUD both come before GBP in the alphabet, and neither is the reporting currency."""
    # Arrange
    ret = instruments(("A", "EUR"), ("B", "AUD"))

    # Act
    reading = read_instance(write_instance(ret, pack).content, pack=pack)

    # Assert
    assert reading.findings == ()
    assert reading.ret.header == ret.header
    assert write_instance(reading.ret, pack).content == write_instance(ret, pack).content


def test_an_amount_filed_in_another_currency_than_its_row_names_is_reported(
    pack: TaxonomyPack,
) -> None:
    # Arrange — the instrument says USD; its amounts are re-pointed at a GBP unit.
    content = write_instance(instruments(("A", "USD")), pack).content
    mislabelled = content.replace(b'unitRef="uUSD"', b'unitRef="uGBP"')

    # Act
    reading = read_instance(mislabelled, pack=pack)

    # Assert
    (finding,) = [f for f in reading.findings if f.subject == "3.1"]
    assert finding.code == FINDING_FILING_RULE and finding.is_blocking
    assert len(finding.positions) == 2
    assert "GBP" in finding.positions[0].detail and "USD" in finding.positions[0].detail


def test_two_reporting_currencies_are_reported(pack: TaxonomyPack) -> None:
    # Arrange — one instrument's reporting-currency amount is moved to its own currency.
    content = write_instance(instruments(("A", "USD"), ("B", "USD"), ("C", "USD")), pack).content
    first = content.index(b'unitRef="uGBP"')
    mixed = content[:first] + b'unitRef="uUSD"' + content[first + len(b'unitRef="uGBP"') :]

    # Act
    reading = read_instance(mixed, pack=pack)

    # Assert
    assert reading.ret.header.currency == "GBP"
    (finding,) = [f for f in reading.findings if f.subject == "3.1"]
    assert finding.actual == "1 breach(es)"
