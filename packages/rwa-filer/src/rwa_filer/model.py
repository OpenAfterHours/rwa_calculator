"""
The canonical return — one header plus one long fact table, in the supervisor's coordinates.

Pipeline position:
    readers (Parquet / CSV / Excel) | a host application's adapter
        ->  CanonicalReturn(header, facts)
        ->  validate.structure  ->  validate (published rules)  ->  xbrl writer

Key responsibilities:
- Define the ONE shape every source of figures produces and every check and
  writer consumes. Supporting a new input format means writing a reader that
  yields this shape; nothing downstream changes.
- Address every figure the way the regulator does: table code, row code, column
  code and sheet — never by a source's own names for them.
- Normalise what a source hands over (column order, integer-looking codes, a
  missing optional column) into the exact schema, and refuse — loudly, as a
  programming error — a frame that cannot be a fact table at all.

The coordinates
- ``table``: the publisher's table code, e.g. ``OF07.00.01.01``.
- ``sheet``: the code of a FIXED sheet (z) axis, e.g. ``0008``; null when the
  table has none.
- ``open_key``: the member chosen on an OPEN sheet axis — a country, say —
  written as the member's local name (``GB``); null when the table has none.
- ``row`` / ``column``: the publisher's row and column codes. In an open-row
  table there is no published row code: ``row`` is any identifier that is
  unique within the table and sheet, and the row's key values are themselves
  facts, in the key columns.
- ``value`` carries a number; ``text_value`` carries anything else (a string,
  an enumeration member, an ISO date, ``true`` / ``false``). Exactly one of the
  two is set on every fact.
- ``decimals`` is the accuracy a NUMBER is stated to, as XBRL writes it: ``-3``
  is accurate to thousands, ``2`` to pence, ``INF`` exact. Optional — null
  means "the default for the value's type" — and it is what the regulator's
  interval arithmetic reads, so a source that knows its figures are rounded
  should say so. One that cannot be read is refused: ignored, the file would
  claim an accuracy nobody stated.

Units: a monetary value is in units of the reporting currency, never thousands
or millions. A percentage or ratio is a decimal fraction — 9.31% is ``0.0931``.

Filing indicators say which templates the return reports. Left unset, every
template with a fact is reported and no other is. Set, they are taken as given:
a template may be reported with no facts at all (every cell is then zero to the
regulator's checks), or declared not reported.

What a fact is NOT: a cell that is not reported has NO row here. There is no
"null fact" — an unreported figure and a reported zero are different things,
and only the second one is a fact.

References:
- BoE XBRL Filing Manual v1.0.1 — entity identifier scheme (rule 2.8: the LEI,
  or the FRN where there is none), single reference date, single reporting
  currency
- Bank of England Banking Taxonomy — the table / row / column / sheet codes
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Final

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

# =============================================================================
# Constants
# =============================================================================

#: The identifier scheme for a Legal Entity Identifier (ISO 17442) — the scheme
#: the BoE Filing Manual requires where the reporting entity has an LEI. An
#: identifier, not a URL that is fetched: hence the line-end marker for
#: python:S5332, held to that by test_identifier_literals.py.
LEI_SCHEME: Final = "http://standards.iso.org/iso/17442"  # NOSONAR

#: The identifier scheme for a Firm Reference Number on the FCA register — the
#: national scheme the BoE Filing Manual allows where the reporting entity has
#: no LEI. An identifier like ``LEI_SCHEME``, with ``www.`` and ``http://``:
#: any other spelling is another name, and the gateway rejects it.
FRN_SCHEME: Final = "http://www.fca.org.uk/register"  # NOSONAR

#: The schemes a bank may identify itself by, each with the name a person knows
#: it by (Filing Manual rule 2.8(a)). The LEI comes first: it is required where
#: the entity has one.
ENTITY_SCHEMES: Final[tuple[tuple[str, str], ...]] = ((LEI_SCHEME, "LEI"), (FRN_SCHEME, "FRN"))

#: Both spellings of the LEI scheme the Filing Manual accepts: the URI, and the
#: plain string ``LEI``. A file may state either; this package writes the URI.
LEI_SCHEMES: Final = frozenset({LEI_SCHEME, "LEI"})

#: Every scheme the gateway accepts for a bank (rule 2.8(a),
#: inappropriateSchemeOrIdentifier); any other is rejected with the whole file.
#: The Lloyd's syndicate code the rule also names is the Insurance taxonomy's alone.
ACCEPTED_SCHEMES: Final = LEI_SCHEMES | {FRN_SCHEME}

#: The fact table, in column order.
FACT_SCHEMA: Final = pl.Schema(
    {
        "table": pl.String,
        "sheet": pl.String,
        "open_key": pl.String,
        "row": pl.String,
        "column": pl.String,
        "value": pl.Float64,
        "text_value": pl.String,
        "decimals": pl.Int32,
    }
)

#: Columns a source MUST supply. ``sheet``, ``open_key`` and ``text_value`` are
#: optional: a return with single-sheet numeric tables has none of them. So is
#: ``decimals``.
REQUIRED_FACT_COLUMNS: Final[tuple[str, ...]] = ("table", "row", "column", "value")

#: The coordinate columns — what identifies a cell.
COORDINATE_COLUMNS: Final[tuple[str, ...]] = ("table", "sheet", "open_key", "row", "column")

#: Width the publisher writes row, column and sheet codes at.
CODE_WIDTH: Final = 4

#: The ``decimals`` of a figure stated to be exact — XBRL's ``decimals="INF"``.
DECIMALS_EXACT: Final = 99

#: Text that is one number: digits with an optional decimal point and exponent.
_PLAIN_NUMBER: Final = r"^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$"
#: Text that is one number with its thousands grouped by commas. A comma
#: anywhere else (``1234,56``, ``0,125``) is a decimal comma to whoever wrote
#: it: such text is not guessed at, because the wrong guess is a figure filed a
#: hundred or a thousand times too large.
_GROUPED_NUMBER: Final = r"^[+-]?[1-9][0-9]{0,2}(,[0-9]{3})+(\.[0-9]*)?$"
#: A ``decimals`` written as a whole number, including the ``2.0`` a whole
#: number becomes in a column with a gap in it.
_WHOLE_NUMBER: Final = r"^[+-]?[0-9]+(\.0*)?$"
#: ``decimals`` that cannot be read, quoted in the refusal. The count is always
#: the full number.
_MAX_QUOTED: Final = 3

#: Working column: ``decimals`` as the source wrote it.
_WRITTEN_DECIMALS: Final = "_written_decimals"

# Header field labels, as written to and read from a metadata sheet or file.
_FIELD_ENTITY: Final = "Entity identifier"
_FIELD_SCHEME: Final = "Entity identifier scheme"
_FIELD_NAME: Final = "Entity name"
_FIELD_DATE: Final = "Reference date"
_FIELD_MODULE: Final = "Module"
_FIELD_CURRENCY: Final = "Currency"
_FIELD_BASIS: Final = "Consolidation basis"


# =============================================================================
# Header
# =============================================================================


@dataclass(frozen=True)
class ReturnHeader:
    """Who is reporting, for which date, on which module, in which currency.

    Attributes:
        entity_identifier: The reporting entity's identifier — its LEI where it
            has one.
        reference_date: The single date the return reports as at.
        module: The reporting module (taxonomy entry point), e.g. ``"PRA001"``.
        currency: The single ISO 4217 reporting currency.
        entity_scheme: The identifier scheme; the LEI scheme by default.
        entity_name: A display name. Informational — it is not submitted.
        consolidation_basis: Individual / consolidated. Informational.
    """

    entity_identifier: str
    reference_date: date
    module: str
    currency: str = "GBP"
    entity_scheme: str = LEI_SCHEME
    entity_name: str | None = None
    consolidation_basis: str | None = None

    @property
    def scheme_name(self) -> str:
        """The name a person knows ``entity_scheme`` by — ``LEI`` or ``FRN`` —
        or the scheme itself when it is neither."""
        return dict(ENTITY_SCHEMES).get(self.entity_scheme, self.entity_scheme)

    def as_fields(self) -> dict[str, str]:
        """Ordered ``{label: value}`` pairs, for a metadata sheet or file.

        Optional fields are emitted only when set, so a header round-trips to
        exactly what was supplied.
        """
        fields = {
            _FIELD_ENTITY: self.entity_identifier,
            _FIELD_SCHEME: self.entity_scheme,
            _FIELD_DATE: self.reference_date.isoformat(),
            _FIELD_MODULE: self.module,
            _FIELD_CURRENCY: self.currency,
        }
        if self.entity_name is not None:
            fields[_FIELD_NAME] = self.entity_name
        if self.consolidation_basis is not None:
            fields[_FIELD_BASIS] = self.consolidation_basis
        return fields

    @classmethod
    def from_fields(cls, fields: Mapping[str, str]) -> ReturnHeader:
        """Rebuild a header from ``as_fields`` output (labels are case-insensitive).

        Raises:
            ValueError: a required field is missing or the date is not ISO.
        """
        folded = {key.strip().lower(): str(value).strip() for key, value in fields.items()}

        def required(label: str) -> str:
            value = folded.get(label.lower())
            if not value:
                raise ValueError(f"Return header is missing {label!r}")
            return value

        def optional(label: str) -> str | None:
            return folded.get(label.lower()) or None

        return cls(
            entity_identifier=required(_FIELD_ENTITY),
            reference_date=date.fromisoformat(required(_FIELD_DATE)[:10]),
            module=required(_FIELD_MODULE),
            currency=optional(_FIELD_CURRENCY) or "GBP",
            entity_scheme=optional(_FIELD_SCHEME) or LEI_SCHEME,
            entity_name=optional(_FIELD_NAME),
            consolidation_basis=optional(_FIELD_BASIS),
        )


# =============================================================================
# The return
# =============================================================================


@dataclass(frozen=True)
class CanonicalReturn:
    """A return: its header and its facts (``FACT_SCHEMA``).

    Build one with ``CanonicalReturn.from_frame``, which normalises a source's
    frame onto the schema. The constructor itself trusts what it is given.
    """

    header: ReturnHeader
    facts: pl.DataFrame
    indicators: Mapping[str, bool] | None = None
    """Filing indicators as declared — ``{code: filed}`` — or ``None`` to have
    every template with a fact reported and no other."""

    @classmethod
    def from_frame(
        cls,
        header: ReturnHeader,
        frame: pl.DataFrame,
        indicators: Mapping[str, bool] | None = None,
    ) -> CanonicalReturn:
        """Normalise ``frame`` onto ``FACT_SCHEMA`` and wrap it with ``header``.

        What is normalised:
        - optional columns a source omitted are added as null;
        - codes read as integers (``10`` from a CSV) are restored to the
          publisher's zero-padded form (``0010``) — a spreadsheet or CSV round
          trip is the usual way a leading zero is lost;
        - blank strings become null, so "empty cell" has one representation;
        - a ``value`` column that arrived as text is read as numbers, and text
          that is not plainly one number is moved to ``text_value``
          (``numbers_from_text``), so the structure check reports it;
        - an infinite value is moved to ``text_value`` for the same reason: it
          is a figure whose calculation failed, not a cell left unreported;
        - NaN is a data frame library's missing marker, so it is a null;
        - rows carrying neither a value nor a text value are removed: an
          unreported cell is not a fact.

        Columns outside the schema are ignored.

        Raises:
            ValueError: a required column is missing (a frame without a table
                or a value column is not a fact table), or a ``decimals`` is
                neither a whole number nor ``INF``: there is no fact to hold it
                for the structure check to report, and to ignore it would state
                the default accuracy in its place.
        """
        return cls(header=header, facts=normalise_facts(frame), indicators=indicators)

    @property
    def tables(self) -> tuple[str, ...]:
        """The table codes the return carries facts for, sorted."""
        return tuple(sorted(self.facts["table"].drop_nulls().unique().to_list()))

    def table_facts(self, table: str) -> pl.DataFrame:
        """The facts of one table."""
        return self.facts.filter(pl.col("table") == table)


def filed_decimals(stated: int | None, data_type: str, *, monetary: int, percentage: int) -> int:
    """The ``decimals`` a number is filed with. THE one rule.

    The XBRL writer states it and the rule engine allows for rounding by it, so
    the verdict on a return is the verdict on its file. A number's own
    ``decimals`` wins over the run's for its type (``monetary``,
    ``percentage``). A count is filed exact to the unit (Filing Manual rule
    2.18), or as exact where it says so; one that says it is rounded is a
    structure finding, and is not claimed here to be better than it says.
    """
    if data_type == "integer":
        return stated if stated is not None and not 0 <= stated < DECIMALS_EXACT else 0
    if stated is not None:
        return stated
    return monetary if data_type == "monetary" else percentage


def rounding_allowance(decimals: int) -> Decimal:
    """How far a number stated to ``decimals`` may be from its true value.

    ``10^(-decimals) / 2`` (Filing Manual rule 2.18) — zero for a figure stated
    to be exact. The rule engine compares by it, and the structure check decides
    by it whether two cells of one data point give the same figure.
    """
    if decimals >= DECIMALS_EXACT:
        return Decimal(0)
    return Decimal((0, (5,), -decimals - 1))


# =============================================================================
# Normalising a source's frame
# =============================================================================


def normalise_facts(
    frame: pl.DataFrame, *, keep: Sequence[str] = (), blank_rows: bool = False
) -> pl.DataFrame:
    """``frame`` normalised onto ``FACT_SCHEMA``, as ``CanonicalReturn.from_frame`` takes it.

    ``keep`` names columns outside the schema to carry along, each as trimmed
    text with blank folded to null: the breakdown and line-reference columns of
    a detail file (``rwa_filer.readers.detail``), which must be normalised the
    same way as the facts they are summed into, row for row. ``blank_rows``
    keeps the rows that hold neither a number nor text, which are no fact.

    Raises:
        ValueError: a required column is missing, ``keep`` names a column of
            the schema or one the frame does not have, or a ``decimals``
            cannot be read.
    """
    missing = [name for name in REQUIRED_FACT_COLUMNS if name not in frame.columns]
    if missing:
        raise ValueError(
            f"Fact table is missing required column(s) {', '.join(missing)}; "
            f"expected at least {', '.join(REQUIRED_FACT_COLUMNS)}"
        )
    clashing = [name for name in keep if name in FACT_SCHEMA or name not in frame.columns]
    if clashing:
        raise ValueError(f"cannot keep column(s) {', '.join(clashing)} beside the facts")

    frame = numbers_from_text(frame)
    present = [name for name in FACT_SCHEMA.names() if name in frame.columns]
    absent = [name for name in FACT_SCHEMA.names() if name not in frame.columns]
    number = pl.col("value").cast(pl.Float64, strict=False)
    normalised = (
        frame.select(*present, *keep)
        .with_columns(pl.lit(None, dtype=FACT_SCHEMA[name]).alias(name) for name in absent)
        .with_columns(
            _text(pl.col("table")).alias("table"),
            _code(pl.col("sheet"), frame.schema.get("sheet")).alias("sheet"),
            _text(pl.col("open_key")).alias("open_key"),
            _code(pl.col("row"), frame.schema.get("row")).alias("row"),
            _code(pl.col("column"), frame.schema.get("column")).alias("column"),
            pl.when(number.is_finite()).then(number).otherwise(None).alias("value"),
            pl.coalesce(
                _text(pl.col("text_value")),
                pl.when(number.is_infinite()).then(number.cast(pl.String)),
            ).alias("text_value"),
            _text(pl.col("decimals")).alias(_WRITTEN_DECIMALS),
            *(_text(pl.col(name)).alias(name) for name in keep),
        )
        .filter(
            pl.lit(blank_rows) | pl.col("value").is_not_null() | pl.col("text_value").is_not_null()
        )
        .with_columns(_decimals(pl.col(_WRITTEN_DECIMALS)).alias("decimals"))
    )
    _refuse_unreadable_decimals(normalised)
    return normalised.select(*FACT_SCHEMA.names(), *keep).cast(
        {**dict(FACT_SCHEMA.items()), **dict.fromkeys(keep, pl.String)}
    )


def numbers_from_text(frame: pl.DataFrame) -> pl.DataFrame:
    """``frame`` with a text ``value`` column read as numbers.

    Text that is not plainly one number is moved to ``text_value``, where the
    row has none of its own, rather than nulled: a number-typed cell carrying
    text is reported by the structure check, and a null would be a figure that
    quietly disappeared. A comma is read as a thousands separator only where it
    groups the digits in threes. A ``value`` column that is already numeric, or
    is absent, is left alone.
    """
    if "value" not in frame.columns or frame.schema["value"] != pl.String:
        return frame
    raw = _text(pl.col("value"))
    number = (
        pl.when(raw.str.contains(_PLAIN_NUMBER))
        .then(raw)
        .when(raw.str.contains(_GROUPED_NUMBER))
        .then(raw.str.replace_all(",", "", literal=True))
        .otherwise(None)
        .cast(pl.Float64, strict=False)
    )
    given = _text(pl.col("text_value")) if "text_value" in frame.columns else pl.lit(None)
    return frame.with_columns(
        number.alias("value"),
        pl.when(number.is_null())
        .then(pl.coalesce(given, raw))
        .otherwise(given)
        .alias("text_value"),
    )


# =============================================================================
# Private helpers
# =============================================================================


def _text(expr: pl.Expr) -> pl.Expr:
    """A trimmed string, with blank folded to null."""
    text = expr.cast(pl.String).str.strip_chars()
    return pl.when(text.str.len_chars() > 0).then(text).otherwise(None)


def _code(expr: pl.Expr, dtype: pl.DataType | type[pl.DataType] | None) -> pl.Expr:
    """A row / column / sheet code as the publisher writes it.

    Only a column that arrived as a NUMBER is padded: its leading zeros were
    lost in transit and ``10`` can only have been ``0010``. A column that is
    already text is left exactly as given — an open-row identifier is free
    text, and silently rewriting a filer's code would hide a real mistake from
    the structure check whose job is to report it. A fraction is no code at
    all, so it too is left as given: cut to its whole part, ``15.5`` would put
    its figure in row ``0015``.
    """
    if dtype is None or not dtype.is_numeric():
        return _text(expr)
    whole = expr.cast(pl.Int64, strict=False)
    padded = whole.cast(pl.String).str.zfill(CODE_WIDTH)
    if not dtype.is_float():
        return padded
    return pl.when(whole == expr).then(padded).when(expr.is_not_nan()).then(expr.cast(pl.String))


def _decimals(written: pl.Expr) -> pl.Expr:
    """``decimals`` as a source writes it, as the whole number the schema holds.

    ``INF`` is ``DECIMALS_EXACT``; what cannot be read is null, which
    ``_refuse_unreadable_decimals`` tells from a ``decimals`` nobody gave.
    """
    folded = written.str.to_lowercase().str.strip_prefix("+")
    return (
        pl.when(folded == "inf")
        .then(pl.lit(DECIMALS_EXACT, dtype=pl.Int32))
        .when(folded.str.contains(_WHOLE_NUMBER))
        .then(folded.str.replace(r"\..*$", "").cast(pl.Int32, strict=False))
        .otherwise(None)
    )


def _refuse_unreadable_decimals(facts: pl.DataFrame) -> None:
    """Refuse facts whose ``decimals`` was given and could not be read.

    Raises:
        ValueError: there are any; it names the first few with their cells.
    """
    unreadable = facts.filter(
        pl.col(_WRITTEN_DECIMALS).is_not_null()
        & (pl.col(_WRITTEN_DECIMALS).str.to_lowercase() != "nan")
        & pl.col("decimals").is_null()
    )
    if unreadable.is_empty():
        return
    quoted = "; ".join(
        f"{written!r} at {table}[r{row}][c{column}]"
        for written, table, row, column in unreadable.select(
            _WRITTEN_DECIMALS, "table", "row", "column"
        )
        .head(_MAX_QUOTED)
        .iter_rows()
    )
    more = f" (first {_MAX_QUOTED})" if unreadable.height > _MAX_QUOTED else ""
    raise ValueError(
        f"The decimals of {unreadable.height} fact(s) are neither a whole number nor INF: "
        f"{quoted}{more}. Give each the number of decimal places its figure is accurate to "
        "(-3 for thousands, 2 for pence), INF for an exact figure, or nothing for the default."
    )
