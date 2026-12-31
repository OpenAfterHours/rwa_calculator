"""
What a file says of itself, read before anyone asks for it to be validated.

Pipeline position:
    a file a person chose  ->  read_heading  ->  Heading
        ->  the open form, which shows what it says and asks for the rest

Key responsibilities:
- Read the header a workbook or an XBRL instance states (entity, reference
  date, module, currency), so a person checks it rather than typing it.
- Say what a fact table has instead of a header: the columns that are not the
  fact table's own, any of which could name the reporting unit of each row.
- Pick out the column and the code that are plainly the reporting unit and the
  group, by their names alone. A name that is not plain is left to the person.
- Refuse at once a file that could not be opened whatever was typed beside it.
- Read no more than that takes: no figure is placed, summed or checked here.

References:
- rwa_filer.readers.open_source — the reading that counts, done when it is opened
- readers.detail — what a breakdown column and a group code do
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer.readers import INSTANCE_SUFFIXES, SUPPORTED_SUFFIXES, HeaderFields
from rwa_filer.readers.detail import breakdown_options

if TYPE_CHECKING:
    from pathlib import Path

    from rwa_filer.model import ReturnHeader

#: What each kind of file is, as a person would say it.
KINDS: Final = {
    ".xbrl": "XBRL instance",
    ".zip": "Zipped XBRL instance",
    ".xlsx": "Excel workbook",
    ".csv": "CSV fact table",
    ".parquet": "Parquet fact table",
}
#: The column names that can only mean the reporting unit, and the code that can
#: only mean the group, with their case and separators taken out.
_UNIT_COLUMN: Final = "reportingunit"
_GROUP_CODE: Final = "group"


@dataclass(frozen=True)
class Heading:
    """What a file says of itself.

    Attributes:
        kind: What kind of file it is, in words.
        header: The header it states; every field empty for a fact table, and
            for a workbook without a readable ``Return`` worksheet.
        figures: How many facts (an instance) or rows (a fact table) it holds;
            ``None`` where that takes reading the whole file.
        columns: A fact table's columns beyond its own.
        unit: The one of ``columns`` that is plainly the reporting unit, or ``None``.
        codes: The codes ``unit`` holds.
        group: The one of ``codes`` that is plainly the group's, or ``None``.
    """

    kind: str
    header: HeaderFields = HeaderFields()
    figures: int | None = None
    columns: tuple[str, ...] = ()
    unit: str | None = None
    codes: tuple[str, ...] = ()
    group: str | None = None


def read_heading(path: Path) -> Heading:
    """What the file at ``path`` says of itself.

    Raises:
        ValueError: the file is missing, of an unsupported type, or not
            readable as what its suffix says it is.
        MissingExtraError: it is a workbook, and nothing here can read one.
    """
    if not path.is_file():
        raise ValueError(f"file not found: {path}")
    suffix = path.suffix.lower()
    if suffix in INSTANCE_SUFFIXES:
        from rwa_filer.xbrl.reader import read_instance_header

        stated, facts = read_instance_header(path)
        return Heading(KINDS[suffix], _fields(stated), figures=facts)
    if suffix == ".xlsx":
        from rwa_filer.readers.excel import read_workbook_header

        written = read_workbook_header(path)
        return Heading(KINDS[suffix], _fields(written) if written else HeaderFields())
    if suffix not in SUPPORTED_SUFFIXES:
        accepted = ", ".join((*SUPPORTED_SUFFIXES, *INSTANCE_SUFFIXES))
        raise ValueError(f"unsupported file type {path.suffix!r}; expected one of {accepted}")
    return _fact_table(path, suffix)


# =============================================================================
# Private helpers
# =============================================================================


def _fact_table(path: Path, suffix: str) -> Heading:
    """A fact table's rows, and the columns that could say where each came from."""
    try:
        columns = breakdown_options(path, suffix, "")["columns"]
        unit = next((name for name in columns if _plain(name) == _UNIT_COLUMN), None)
        codes = breakdown_options(path, suffix, unit)["codes"] if unit else []
        table = (
            pl.scan_parquet(path, glob=False)
            if suffix == ".parquet"
            else pl.scan_csv(path, infer_schema=False, encoding="utf8-lossy", glob=False)
        )
        rows = table.select(pl.len()).collect().item()
    except pl.exceptions.PolarsError as exc:
        raise ValueError(f"{path.name} is not readable as a {KINDS[suffix]}: {exc}") from exc
    return Heading(
        KINDS[suffix],
        figures=rows,
        columns=tuple(columns),
        unit=unit,
        codes=tuple(codes),
        group=next((code for code in codes if _plain(code) == _GROUP_CODE), None),
    )


def _fields(header: ReturnHeader) -> HeaderFields:
    return HeaderFields(
        entity=header.entity_identifier,
        reference_date=header.reference_date,
        module=header.module,
        currency=header.currency,
        entity_scheme=header.entity_scheme,
    )


def _plain(name: str) -> str:
    """``name`` as its letters and digits alone: ``Reporting Unit`` is ``reporting_unit``."""
    return "".join(character for character in name.lower() if character.isalnum())
