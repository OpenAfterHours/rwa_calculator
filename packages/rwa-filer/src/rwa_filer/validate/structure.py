"""
Structure checks — is every fact something the taxonomy lets a firm report?

Pipeline position:
    CanonicalReturn + TaxonomyPack  ->  check_structure  ->  list[Finding]
        (then, on a structurally sound return)  ->  the published rules

Key responsibilities:
- Check a return against the taxonomy's own shape BEFORE any arithmetic rule
  runs: every fact must address a table the module has, a cell the regulator
  accepts, a sheet that exists, and carry a value of the metric's type.
- Report what is wrong in the filer's coordinates — table, sheet, row, column —
  rolled up to one finding per kind of problem per table, with a count and the
  first few cells, so 400 facts on a misnamed sheet are one finding, not 400.
  The finding's ``positions`` hold all 400, uncapped, each with what it holds
  and, where it differs fact by fact, what is wrong with it.
- Catch the conditions the regulator's gateway rejects a whole file for and
  that no published arithmetic rule looks at: a figure in a greyed-out cell, the
  same cell reported twice, one data point reported with two different values.
- Report here, as a finding with its cells, everything the XBRL writer would
  otherwise refuse to write. The writer runs last — on a return with a broken
  rule, only once the rule breaks are overridden — and its refusal is an
  exception, not a finding: whatever only it catches is met for the first time
  when a file is asked for regardless, and without a cell list. A choice that
  is not on its cell's list (``_enumeration_findings``) was one such.
- Say which facts a finding leaves with nothing to be written as
  (``unwritable_facts``): the cells a file written despite its structure
  findings leaves out, so that override ends in a file and a list, never in
  the writer refusing.
- Cost what the return names, not what the module has: codes are looked up
  once per (table, axis, code), facts are split by table once, and only the
  cells of the tables the return reports are joined against. What is read
  from the pack on every call is worked out once per pack and kept with it
  (``TaxonomyPack.derived``).

Why this runs first: a published rule that sums a row cannot tell a figure in
the wrong cell from a correct one — it only sees that its own cells are empty,
and is then NOT_EVALUATED. Structure errors would otherwise surface as silence.

Every finding here is Error severity. These are not judgments about the
figures; they are facts the regulator's schema validation rejects on upload.

References:
- BoE XBRL Filing Manual v1.0.1 — no facts outside the reported tables, no
  duplicate or inconsistent facts, one entity identifier, one currency; rule
  2.8(a), the entity identifier schemes a bank may use
- Bank of England Banking Taxonomy — hypercubes define the reportable cells
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer.model import (
    ACCEPTED_SCHEMES,
    COORDINATE_COLUMNS,
    FRN_SCHEME,
    LEI_SCHEME,
    LEI_SCHEMES,
)
from rwa_filer.rules.catalogue import SEVERITY_ERROR, SEVERITY_WARNING
from rwa_filer.taxonomy.pack import DIMENSION_EXPLICIT, Table
from rwa_filer.validate.checker import FactPosition, Finding

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from rwa_filer.model import CanonicalReturn
    from rwa_filer.taxonomy.pack import OpenKey, TaxonomyPack

logger = logging.getLogger(__name__)

# =============================================================================
# Finding codes
# =============================================================================

#: The return names a table the module does not have.
FINDING_UNKNOWN_TABLE: Final = "STR001"
#: A fact sits in a cell the taxonomy does not accept (unknown row/column, or a
#: greyed-out cell).
FINDING_CELL_NOT_REPORTABLE: Final = "STR002"
#: A fact names a sheet the table does not have, or omits one it needs.
FINDING_SHEET_INVALID: Final = "STR003"
#: A fact's open-axis member is not one the table accepts, or is missing/unexpected;
#: or a row of an open-row table has a key that is missing or not of the key's type.
FINDING_OPEN_KEY_INVALID: Final = "STR004"
#: The same cell is reported more than once, or two rows of an open-row table
#: carry the same key.
FINDING_DUPLICATE_FACT: Final = "STR005"
#: A fact's value is not of the metric's type, or is not one of the choices an
#: enumeration cell can be written with.
FINDING_VALUE_TYPE: Final = "STR006"
#: One data point is reported in two cells with different values.
FINDING_INCONSISTENT_DATAPOINT: Final = "STR007"
#: The header is not something the regulator accepts.
FINDING_HEADER_INVALID: Final = "STR008"
#: The return carries no facts at all.
FINDING_EMPTY_RETURN: Final = "STR009"
#: A declared filing indicator the module does not have, or a fact in a template
#: that is not declared as reported.
FINDING_INDICATOR_INVALID: Final = "STR010"
#: The return's reference date is outside the dates the chosen taxonomy release
#: gives its module. A WARNING: the user chose the release (to try a return
#: against next year's rules, say), so it does not block; the gateway accepts a
#: filing only against the release in force for its date.
FINDING_REFERENCE_DATE_OUTSIDE_RELEASE: Final = "STR011"
#: A monetary fact claims less accuracy than the Banking Filing Manual permits.
FINDING_MONETARY_ACCURACY: Final = "STR012"


#: The findings about a fact that has nothing to be written as, each with why,
#: in the words a list of cells left out of a file gives. Such a fact addresses
#: no table, cell, sheet or member the taxonomy has, holds a value its cell's
#: type cannot state, or is one of the cells that give one data point two
#: values. The other findings are about a return that CAN be written and that
#: the regulator would reject: its header, its filing indicators, an accuracy
#: below the permitted one, the same cell or key given twice (written once
#: where the copies agree; the writer leaves out the ones that do not).
WHY_UNWRITABLE: Final[Mapping[str, str]] = {
    FINDING_UNKNOWN_TABLE: "the module has no such table",
    FINDING_CELL_NOT_REPORTABLE: "the taxonomy has no reportable cell there",
    FINDING_SHEET_INVALID: "the table has no such sheet",
    FINDING_OPEN_KEY_INVALID: "its key, or its sheet's member, is missing or not one the table takes",
    FINDING_VALUE_TYPE: "its value is not of the cell's type",
    FINDING_INCONSISTENT_DATAPOINT: "another cell gives the same data point a different value",
}

STRUCTURE_REFERENCE: Final = (
    "BoE XBRL Filing Manual; Bank of England Banking Taxonomy (reportable cells)"
)

#: Cells quoted on a finding. The count is always the full number.
MAX_EXAMPLES: Final = 5
#: Members of a list of choices quoted where a value is not one of them.
MAX_CHOICES: Final = 8

#: Working column that identifies one input fact through the joins.
_FACT_INDEX: Final = "_fact"
_KEY_TEXT: Final = "_key_text"

#: Column ``resolve_datapoints`` adds: the fact is a key of an open-row table.
IS_KEY: Final = "is_key"

_LEI = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_BOOLEANS: Final[frozenset[str]] = frozenset({"true", "false"})


# =============================================================================
# Public entry point
# =============================================================================


def check_structure(
    ret: CanonicalReturn, pack: TaxonomyPack, *, monetary_decimals: int = -3
) -> list[Finding]:
    """Check ``ret`` against ``pack``'s tables, cells and types.

    Returns:
        Blocking structure findings, header problems first. Empty when the
        return is structurally something the module accepts. Never raises for a
        condition in the data.
    """
    findings = _check_header(ret, pack)
    facts = ret.facts
    if facts.is_empty():
        findings.append(
            _finding(
                FINDING_EMPTY_RETURN,
                "The return carries no facts, so there is nothing to validate or submit.",
                subject=ret.header.module,
                expected="at least one reported fact",
                actual="0 facts",
            )
        )
        return findings

    known = _align_codes(facts.filter(pl.col("table").is_in(list(pack.tables))), pack)
    findings.extend(_unknown_tables(facts, pack))
    findings.extend(_duplicates(known))

    # Each fact is reported under its ROOT cause only. A fact on a sheet the
    # table does not have is also, trivially, in no reportable cell — saying so
    # twice would send a reader to fix a row code that is correct.
    resolved = _resolve_cells(known.with_row_index(_FACT_INDEX), pack)
    by_table = _split_by_table(resolved)
    bad_sheet = _sheet_offenders(resolved, by_table, pack)
    bad_key = _open_key_offenders(resolved, by_table, pack)
    misplaced = pl.concat([bad_sheet, bad_key], how="vertical")[_FACT_INDEX].to_list()
    findings.extend(_sheet_findings(bad_sheet, pack))
    findings.extend(_open_key_findings(bad_key, pack))
    placed = resolved.filter(~pl.col(_FACT_INDEX).is_in(misplaced))
    findings.extend(_cell_findings(placed))
    findings.extend(_row_key_findings(placed, pack))
    findings.extend(_type_findings(resolved, pack, monetary_decimals))
    findings.extend(_inconsistent_datapoints(resolved, pack))
    findings.extend(_indicator_findings(ret, known, pack))
    logger.info(
        "structure check (%s %s): %d facts, %d finding(s)",
        pack.info.module,
        pack.info.version,
        facts.height,
        len(findings),
    )
    return findings


def minimum_monetary_decimals(module: str) -> int:
    """Banking monetary accuracy, Filing Manual §2.18 (Funding Plans exception)."""
    return -6 if module == "LIQ001" else -3


def resolve_datapoints(ret: CanonicalReturn, pack: TaxonomyPack) -> pl.DataFrame:
    """The return's facts with the data point each one maps to.

    Adds two columns to the fact table. ``datapoint`` is the index of the data
    point the cell reports, null where the cell is not reportable. ``is_key``
    marks a fact in a key column of an open-row table: it reports no data point
    of its own — it is the member the row's other facts are reported under.
    The XBRL writer and the coverage ratchets both read this.
    """
    known = _align_codes(ret.facts.filter(pl.col("table").is_in(list(pack.tables))), pack)
    return _resolve_cells(known, pack).select(*ret.facts.columns, "datapoint", IS_KEY)


def filing_indicators(ret: CanonicalReturn, pack: TaxonomyPack) -> dict[str, bool]:
    """Which templates the return reports: ``{filing indicator code: filed}``.

    As declared on the return where it declares them. Otherwise every template
    with a fact is reported and no other is mentioned — a template the return
    says nothing about is "unknown" to the regulator, not zero.
    """
    if ret.indicators is not None:
        return dict(sorted(ret.indicators.items()))
    return dict.fromkeys(
        sorted(
            {pack.tables[table].filing_indicator for table in ret.tables if table in pack.tables}
        ),
        True,
    )


def key_text() -> pl.Expr:
    """A key fact's value as the text it is written as.

    A key may arrive as text or — an obligor-grade number, say — as a number;
    a whole number is written without a decimal point.
    """
    whole = pl.col("value").is_not_null() & (pl.col("value") == pl.col("value").round(0))
    return (
        pl.when(pl.col("text_value").is_not_null())
        .then(pl.col("text_value").str.strip_chars())
        .when(whole)
        .then(pl.col("value").cast(pl.Int64, strict=False).cast(pl.String))
        .otherwise(pl.col("value").cast(pl.String))
    )


def is_valid_lei(identifier: str) -> bool:
    """Whether ``identifier`` is a well-formed LEI with correct check digits.

    ISO 17442: 18 alphanumerics then two check digits, valid when the whole
    string, letters mapped to 10..35, is congruent to 1 modulo 97 (ISO 7064).
    """
    if not _LEI.match(identifier):
        return False
    return int("".join(str(int(char, 36)) for char in identifier)) % 97 == 1


def local_name(qname: str) -> str:
    """The part of a QName after its prefix (``eba_GA:GB`` -> ``GB``)."""
    return qname.rsplit(":", 1)[-1]


def written_choice(text: str, enumeration: str | None, pack: TaxonomyPack) -> str | None:
    """The member QName an enumeration fact holding ``text`` is written as, or ``None``.

    The one rule for what an enumeration cell may hold, read by this module's
    check and by the XBRL writer alike, so the check cannot pass a value the
    writer then refuses:

    - a member of the metric's ``enumeration``, given as its QName or by its
      code (the QName's local name), is written as that member's QName;
    - any other QName is written as given, provided its prefix is a namespace
      the taxonomy declares. Membership of the list is not required of it: a
      list compiled from the publisher's workbooks is not proof that the
      taxonomy accepts nothing else, and a finding here keeps the fact out of
      every file, one written despite the finding included;
    - anything else has no QName to be written as: ``None``.
    """
    choice = text.strip()
    listed = _frames(pack).choices.get(enumeration or "", {}).get(choice)
    if listed is not None:
        return listed
    prefix, qualified, _name = choice.partition(":")
    return choice if qualified and prefix in pack.namespaces else None


def unwritable_choice(text: str, enumeration: str | None, pack: TaxonomyPack) -> str:
    """Why ``written_choice`` has nothing to write ``text`` as, and what the cell takes."""
    held = text.strip()
    members = pack.enumerations.get(enumeration or "", ())
    if members:
        names = ", ".join(local_name(member) for member in members[:MAX_CHOICES])
        more = f" … ({len(members) - MAX_CHOICES} more)" if len(members) > MAX_CHOICES else ""
        accepted = (
            f"the cell takes one of the {len(members)} members of {enumeration}: {names}{more}"
        )
    else:
        accepted = "the taxonomy pack lists no choices for the cell"
    prefix, qualified, _name = held.partition(":")
    if qualified:
        return (
            f"{held!r} is in a namespace the taxonomy does not declare (prefix {prefix!r}); "
            f"{accepted}"
        )
    return f"{held!r} is not on the list: {accepted}"


def cell_address(row: Mapping[str, object]) -> str:
    """A fact's address, e.g. ``OF07.00.01.01[z0008][r0010][c0090]``."""
    sheet = f"[z{row['sheet']}]" if row.get("sheet") else ""
    key = f"[{row['open_key']}]" if row.get("open_key") else ""
    return f"{row['table']}{sheet}{key}[r{row['row']}][c{row['column']}]"


def position_address(position: FactPosition) -> str:
    """``cell_address`` of the fact a finding's position is about."""
    return cell_address(
        {
            "table": position.table,
            "sheet": position.sheet,
            "open_key": position.open_key,
            "row": position.row,
            "column": position.column,
        }
    )


def unwritable_facts(findings: Iterable[Finding]) -> list[tuple[Finding, FactPosition]]:
    """The facts ``findings`` leave with nothing to be written as, each once.

    One entry per cell, under the first finding that names it (see
    ``WHY_UNWRITABLE`` for which findings do), in the findings' own order. A
    file written despite its structure findings leaves exactly these out, and
    whatever the writer then cannot write for want of them — a row whose key
    is among them, say.

    The positions carry each code as its table writes it (``_align_codes``),
    which is how ``resolve_datapoints`` hands the facts to the writer.
    """
    named: dict[tuple[str | None, ...], tuple[Finding, FactPosition]] = {}
    for finding in findings:
        if finding.code not in WHY_UNWRITABLE:
            continue
        for position in finding.positions:
            cell = (
                position.table,
                position.sheet,
                position.open_key,
                position.row,
                position.column,
            )
            named.setdefault(cell, (finding, position))
    return list(named.values())


# =============================================================================
# Private helpers — resolution
# =============================================================================


def _align_codes(facts: pl.DataFrame, pack: TaxonomyPack) -> pl.DataFrame:
    """Write each row, column and sheet code the way its own table writes it.

    Most tables write codes at four digits and some at three, and a code often
    loses its leading zeros in a spreadsheet or CSV. A code that differs from
    one of its table's only in leading zeros names that row; anything else is
    left exactly as given, for the checks below to report. The row identifier
    of an open-row table is the filer's own and is never touched.

    What a code becomes depends only on its table and its axis, so each axis
    looks up its distinct (table, code) pairs once: the number of lookups
    follows the distinct codes as written, not the number of facts or open
    rows. For codes that name something it is bounded by the codes the named
    tables publish; each distinct unknown code adds one more. Open-row tables are left out of the row axis BEFORE the pairs are
    taken, as each of their rows carries an identifier of its own.
    """
    if facts.is_empty():
        return facts
    closed_rows = facts.filter(~pl.col("table").is_in(list(_frames(pack).open_tables)))
    replacements: dict[str, dict[tuple[str, str], str]] = {
        "row": _code_fixes(closed_rows, "row", pack, Table.row_code),
        "column": _code_fixes(facts, "column", pack, Table.column_code),
        "sheet": _code_fixes(facts, "sheet", pack, Table.sheet_code),
    }
    for axis, mapping in replacements.items():
        if not mapping:
            continue
        lookup = pl.DataFrame(
            [(table, written, fixed) for (table, written), fixed in mapping.items()],
            schema={"table": pl.String, axis: pl.String, "_fixed": pl.String},
            orient="row",
        )
        facts = (
            facts.join(lookup, on=["table", axis], how="left")
            .with_columns(pl.coalesce("_fixed", axis).alias(axis))
            .drop("_fixed")
        )
    return facts


def _code_fixes(
    facts: pl.DataFrame, axis: str, pack: TaxonomyPack, align: Callable[[Table, str], str]
) -> dict[tuple[str, str], str]:
    """``{(table, code as written): code as the table writes it}`` where the two differ."""
    fixes: dict[tuple[str, str], str] = {}
    written = facts.select("table", axis).filter(pl.col(axis).is_not_null()).unique()
    for code, given in written.iter_rows():
        if (fixed := align(pack.tables[code], given)) != given:
            fixes[(code, given)] = fixed
    return fixes


def _resolve_cells(facts: pl.DataFrame, pack: TaxonomyPack) -> pl.DataFrame:
    """Join facts to the pack's reportable cells.

    A closed-row table matches on (table, row, column, sheet); an open-row
    table has no published row code, so its facts match on (table, column,
    sheet) and keep their own row identifier. ``sheet`` is null on both sides
    for a table with no fixed sheet axis, so the join treats nulls as equal.

    A fact in a KEY column of an open-row table is marked ``is_key`` and has no
    data point: the key is the dimension member the row is reported under.

    Only the cells of the tables ``facts`` name are joined against, so what a
    call costs follows the return and not the size of the module.
    """
    frames = _frames(pack)
    named = facts["table"].unique(maintain_order=True).to_list()
    open_tables = list(frames.open_tables)
    closed = (
        facts.filter(~pl.col("table").is_in(open_tables))
        .join(
            frames.closed_cells.of(named),
            on=["table", "row", "column", "sheet"],
            how="left",
            nulls_equal=True,
        )
        .with_columns(pl.lit(False).alias(IS_KEY))
    )
    opened = (
        facts.filter(pl.col("table").is_in(open_tables))
        .join(
            frames.open_cells.of(named),
            on=["table", "column", "sheet"],
            how="left",
            nulls_equal=True,
        )
        .join(frames.keys.of(named), on=["table", "column"], how="left")
        .with_columns(pl.col(IS_KEY).fill_null(False))
    )
    return pl.concat([closed, opened.select(closed.columns)], how="vertical")


def _split_by_table(frame: pl.DataFrame) -> dict[str, pl.DataFrame]:
    """``frame``'s rows, table by table, in the order the tables first appear.

    Each part holds its table's rows in the frame's own order. That order is
    load-bearing: the sort that lays out a finding's positions is not stable,
    so where facts share their coordinates, the order their positions come out
    in depends on the order they go in.
    """
    return {
        table: part
        for (table,), part in frame.partition_by("table", as_dict=True, maintain_order=True).items()
    }


@dataclass(frozen=True)
class _ByTable:
    """One of the pack's frames split by table, so a check reads only the tables it names."""

    parts: Mapping[str, pl.DataFrame]
    #: The frame's columns with no rows, for a return that names none of its tables.
    empty: pl.DataFrame

    @classmethod
    def split(cls, frame: pl.DataFrame) -> _ByTable:
        """``frame`` split by its ``table`` column."""
        return cls(parts=_split_by_table(frame), empty=frame.clear())

    def of(self, tables: Iterable[str]) -> pl.DataFrame:
        """The rows of ``tables``, one table after another."""
        chosen = [self.parts[code] for code in tables if code in self.parts]
        return pl.concat(chosen, how="vertical") if chosen else self.empty


@dataclass(frozen=True)
class _PackFrames:
    """What the structure check reads from a pack on every call, worked out once per pack.

    Kept with the pack (``TaxonomyPack.derived``), so it lasts exactly as long
    as the pack does, and a pack rebuilt with ``dataclasses.replace`` works
    out its own. Shared by every check of the pack: never changed once built.
    """

    #: The open-row tables, in the pack's order.
    open_tables: tuple[str, ...]
    #: The reportable cells of the closed-row tables.
    closed_cells: _ByTable
    #: The reportable cells of the open-row tables, without the (empty) row code.
    open_cells: _ByTable
    #: Every key column of an open-row table, marked ``is_key``.
    keys: _ByTable
    #: The data type of each data point's metric, by data point, and the
    #: ``enumeration`` an enumeration metric takes its value from.
    data_types: pl.DataFrame
    #: By enumeration: each text a member may be given as — its QName or its
    #: code — against the QName it is written as (``written_choice``). Where two
    #: members share a code, the first listed has it.
    choices: Mapping[str, Mapping[str, str]]


def _frames(pack: TaxonomyPack) -> _PackFrames:
    """``pack``'s frames: worked out on the first check of the pack, then read from it."""
    return pack.derived(_pack_frames)


def _pack_frames(pack: TaxonomyPack) -> _PackFrames:
    """Work out ``pack``'s ``_PackFrames`` (the recipe ``TaxonomyPack.derived`` keeps them by)."""
    open_tables = tuple(code for code, table in pack.tables.items() if table.open_rows)
    in_open_table = pl.col("table").is_in(list(open_tables))
    cells = pack.cells.select("table", "row", "column", "sheet", "datapoint")
    keys = pl.DataFrame(
        [(code, key, True) for code in open_tables for key in pack.tables[code].key_codes],
        schema={"table": pl.String, "column": pl.String, IS_KEY: pl.Boolean},
        orient="row",
    )
    metrics = [pack.metrics.get(point.metric) for point in pack.datapoints]
    data_types = pl.DataFrame(
        {
            "datapoint": list(range(len(pack.datapoints))),
            "data_type": [metric.data_type if metric else "unknown" for metric in metrics],
            "enumeration": [metric.enumeration if metric else None for metric in metrics],
        },
        schema={"datapoint": pl.UInt32, "data_type": pl.String, "enumeration": pl.String},
    )
    choices: dict[str, dict[str, str]] = {}
    for enumeration, members in pack.enumerations.items():
        by_text = choices.setdefault(enumeration, {})
        # Codes first and first listed wins; then every QName names itself, so a
        # member whose QName happens to equal another's code is still itself.
        for member in members:
            by_text.setdefault(local_name(member), member)
        by_text.update({member: member for member in members})
    return _PackFrames(
        open_tables=open_tables,
        closed_cells=_ByTable.split(cells.filter(~in_open_table)),
        open_cells=_ByTable.split(cells.filter(in_open_table).drop("row")),
        keys=_ByTable.split(keys),
        data_types=data_types,
        choices=choices,
    )


# =============================================================================
# Private helpers — the checks
# =============================================================================


def _check_header(ret: CanonicalReturn, pack: TaxonomyPack) -> list[Finding]:
    """Header problems the regulator rejects a file for."""
    header = ret.header
    findings: list[Finding] = []
    if header.module.upper() != pack.info.module.upper():
        findings.append(
            _finding(
                FINDING_HEADER_INVALID,
                f"The return is for module {header.module!r} but is being checked against "
                f"the {pack.info.module} taxonomy pack.",
                subject="module",
                expected=pack.info.module,
                actual=header.module,
            )
        )
    if header.entity_scheme in LEI_SCHEMES and not is_valid_lei(header.entity_identifier):
        findings.append(
            _finding(
                FINDING_HEADER_INVALID,
                f"Entity identifier {header.entity_identifier!r} is not a valid LEI "
                "(20 characters, ISO 17442 check digits).",
                subject="entity_identifier",
                expected="a valid ISO 17442 LEI",
                actual=header.entity_identifier,
            )
        )
    if header.entity_scheme not in ACCEPTED_SCHEMES:
        findings.append(
            _finding(
                FINDING_HEADER_INVALID,
                f"Entity identifier scheme {header.entity_scheme!r} is not one the Bank of "
                f"England accepts: identify the entity by its LEI, under {LEI_SCHEME}, or, "
                f"if it has none, by its FRN, under {FRN_SCHEME}. Any other spelling is "
                "another scheme, and the file is rejected.",
                subject="entity_scheme",
                expected=f'{LEI_SCHEME} (or "LEI") for an LEI; {FRN_SCHEME} for an FRN',
                actual=header.entity_scheme,
            )
        )
    if not _CURRENCY.match(header.currency):
        findings.append(
            _finding(
                FINDING_HEADER_INVALID,
                f"Reporting currency {header.currency!r} is not an ISO 4217 code.",
                subject="currency",
                expected="a three-letter ISO 4217 code",
                actual=header.currency,
            )
        )
    return findings


def _unknown_tables(facts: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    unknown = facts.filter(
        ~pl.col("table").is_in(list(pack.tables)) | pl.col("table").is_null()
    ).sort(COORDINATE_COLUMNS, nulls_last=False)
    return [
        _finding(
            FINDING_UNKNOWN_TABLE,
            f"Table {table!r} is not part of module {pack.info.module} "
            f"(taxonomy {pack.info.version}); {part.height} fact(s) address it.",
            subject=str(table),
            expected=f"a {pack.info.module} table code",
            actual=f"{part.height} fact(s)",
            positions=_positions(part),
        )
        for (table,), part in unknown.group_by("table", maintain_order=True)
    ]


def _duplicates(facts: pl.DataFrame) -> list[Finding]:
    duplicated = (
        facts.group_by(COORDINATE_COLUMNS)
        .len()
        .filter(pl.col("len") > 1)
        .sort(COORDINATE_COLUMNS, nulls_last=False)
    )
    return _roll_up(
        duplicated,
        FINDING_DUPLICATE_FACT,
        lambda table, count: (
            f"{count} cell(s) of {table} are reported more than once. A duplicate fact "
            "rejects the file even when the values agree."
        ),
        expected="each cell reported once",
        detail=lambda row: f"reported {row['len']} times",
    )


def _sheet_offenders(
    resolved: pl.DataFrame, by_table: Mapping[str, pl.DataFrame], pack: TaxonomyPack
) -> pl.DataFrame:
    """Facts naming a sheet the table does not have, or omitting one it needs.

    ``by_table`` is ``resolved`` split by table; the tables are taken in the
    pack's order, so the offenders come out in the order they always have.
    """
    rows: list[pl.DataFrame] = []
    for code, table in pack.tables.items():
        part = by_table.get(code)
        if part is None:
            continue
        valid = table.sheet_codes
        bad = (
            part.filter(pl.col("sheet").is_null() | ~pl.col("sheet").is_in(valid))
            if valid
            else part.filter(pl.col("sheet").is_not_null())
        )
        rows.append(bad)
    return pl.concat(rows, how="vertical") if rows else resolved.clear()


def _sheet_findings(offending: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    return _roll_up(
        offending,
        FINDING_SHEET_INVALID,
        lambda table, count: (
            f"{count} fact(s) of {table} name a sheet the table does not have: "
            f"{_sheet_expectation(pack.tables[table])}."
        ),
        expected="a published sheet code",
    )


def _sheet_expectation(table: Table) -> str:
    codes = table.sheet_codes
    if not codes:
        return "the table has no sheet axis, so `sheet` must be empty"
    return f"`sheet` must be one of {', '.join(codes)}"


def _open_key_offenders(
    resolved: pl.DataFrame, by_table: Mapping[str, pl.DataFrame], pack: TaxonomyPack
) -> pl.DataFrame:
    """Facts whose open-axis member the table does not accept, is missing or unexpected.

    ``by_table`` is ``resolved`` split by table, read in the pack's order.
    """
    rows: list[pl.DataFrame] = []
    for code, table in pack.tables.items():
        part = by_table.get(code)
        if part is None:
            continue
        axis = table.open_axis
        if axis is None:
            rows.append(part.filter(pl.col("open_key").is_not_null()))
            continue
        accepted = {local_name(member) for member in axis.members} | set(axis.members)
        missing = pl.col("open_key").is_null() & pl.lit(not axis.default_allowed)
        rows.append(part.filter(missing | ~pl.col("open_key").is_in(sorted(accepted))))
    return pl.concat(rows, how="vertical") if rows else resolved.clear()


def _open_key_findings(offending: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    return _roll_up(
        offending,
        FINDING_OPEN_KEY_INVALID,
        lambda table, count: (
            f"{count} fact(s) of {table} carry an `open_key` the table does not accept: "
            f"{_open_key_expectation(pack.tables[table])}."
        ),
        expected="an accepted open-axis member",
    )


def _open_key_expectation(table: Table) -> str:
    axis = table.open_axis
    if axis is None:
        return "the table has no open sheet axis, so `open_key` must be empty"
    return (
        f"`open_key` must be a member of {axis.dimension} "
        f"({len(axis.members)} accepted, e.g. {', '.join(local_name(m) for m in axis.members[:3])})"
    )


def _cell_findings(resolved: pl.DataFrame) -> list[Finding]:
    """A fact, on a valid sheet, in a cell the taxonomy does not accept."""
    offending = resolved.filter(pl.col("datapoint").is_null() & ~pl.col(IS_KEY))
    return _roll_up(
        offending,
        FINDING_CELL_NOT_REPORTABLE,
        lambda table, count: (
            f"{count} fact(s) of {table} sit in a cell the taxonomy does not accept "
            "(an unknown row or column code, or a greyed-out cell)."
        ),
        expected="a reportable cell",
    )


def _row_key_findings(resolved: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    """Open-row tables: every row has each key, of the key's type, and no key repeats.

    A row's key is what its facts are reported under — an obligor grade, a
    counterparty. A row with a figure and no key has nowhere to be written; a
    key of the wrong type is not a member the dimension accepts; and two rows
    with the same key are the same facts reported twice.
    """
    row_id = ["table", "sheet", "open_key", "row"]
    unkeyed: list[pl.DataFrame] = []
    invalid: list[pl.DataFrame] = []
    repeated: list[pl.DataFrame] = []
    open_tables = _frames(pack).open_tables
    by_table = _split_by_table(resolved.filter(pl.col("table").is_in(list(open_tables))))
    for code in open_tables:
        part = by_table.get(code)
        if part is None:
            continue
        table = pack.tables[code]
        keys = part.filter(pl.col(IS_KEY)).with_columns(key_text().alias(_KEY_TEXT))
        data = part.filter(~pl.col(IS_KEY))
        for key in table.open_keys:
            given = keys.filter(pl.col("column") == key.code)
            invalid.append(given.filter(~_key_is_valid(key)).drop(_KEY_TEXT))
            unkeyed.append(
                data.join(given.select(row_id).unique(), on=row_id, how="anti", nulls_equal=True)
            )
        signature = (
            keys.sort("column")
            .group_by(row_id, maintain_order=True)
            .agg(pl.col(_KEY_TEXT).str.join("\x1f").alias(_KEY_TEXT), pl.len().alias("keys"))
            .filter(pl.col("keys") == len(table.open_keys))
        )
        clashing = signature.filter(
            pl.len().over("table", "sheet", "open_key", _KEY_TEXT) > 1
        ).select(row_id)
        repeated.append(
            keys.drop(_KEY_TEXT).join(clashing, on=row_id, how="inner", nulls_equal=True)
        )

    def gather(frames: list[pl.DataFrame]) -> pl.DataFrame:
        return pl.concat(frames, how="vertical") if frames else resolved.clear()

    return [
        *_roll_up(
            gather(unkeyed),
            FINDING_OPEN_KEY_INVALID,
            lambda table, count: (
                f"{count} fact(s) of {table} sit in a row with no key. Every row of this "
                f"table is identified by {_key_expectation(pack.tables[table])}."
            ),
            expected="a value in every key column of the row",
        ),
        *_roll_up(
            gather(invalid),
            FINDING_OPEN_KEY_INVALID,
            lambda table, count: (
                f"{count} row key(s) of {table} are not of the key's type: "
                f"{_key_expectation(pack.tables[table])}."
            ),
            expected="a key of the key column's type",
        ),
        *_roll_up(
            gather(repeated),
            FINDING_DUPLICATE_FACT,
            lambda table, count: (
                f"{count} row key(s) of {table} repeat a key another row of the same sheet "
                "carries. Two rows with one key are the same facts reported twice."
            ),
            expected="a key that is unique within the table and sheet",
        ),
    ]


def _key_is_valid(key: OpenKey) -> pl.Expr:
    """Whether a key fact's text (``_KEY_TEXT``) is acceptable for ``key``."""
    text = pl.col(_KEY_TEXT)
    present = text.is_not_null() & (text.str.len_chars() > 0)
    if key.kind == DIMENSION_EXPLICIT:
        if not key.members:
            return present
        accepted = sorted({local_name(member) for member in key.members} | set(key.members))
        return present & text.is_in(accepted)
    if key.typed_type == "integer":
        return present & text.str.contains(r"^-?[0-9]+$")
    if key.typed_type == "date":
        return present & text.map_elements(_is_iso_date, pl.Boolean)
    return present


def _key_expectation(table: Table) -> str:
    parts = []
    for key in table.open_keys:
        if key.kind == DIMENSION_EXPLICIT:
            kind = "a member of " + key.dimension
        else:
            kind = {"integer": "a whole number", "date": "an ISO date"}.get(
                key.typed_type or "", "text"
            )
        parts.append(f"column {key.code} ({key.label}: {kind})")
    return " and ".join(parts)


def _type_findings(
    resolved: pl.DataFrame, pack: TaxonomyPack, monetary_decimals: int
) -> list[Finding]:
    """A value that is not of its metric's type."""
    mapped = resolved.filter(pl.col("datapoint").is_not_null())
    if mapped.is_empty():
        return []
    typed = mapped.join(_frames(pack).data_types, on="datapoint", how="left")
    numeric = pl.col("data_type").is_in(["monetary", "percentage", "integer", "decimal"])
    text = pl.col("text_value")
    wrong = (
        (numeric & pl.col("value").is_null())
        | (~numeric & text.is_null())
        | (
            (pl.col("data_type") == "integer")
            & pl.col("value").is_not_null()
            & (pl.col("value") != pl.col("value").round(0))
        )
        | ((pl.col("data_type") == "boolean") & ~text.str.to_lowercase().is_in(sorted(_BOOLEANS)))
        | ((pl.col("data_type") == "date") & ~text.map_elements(_is_iso_date, pl.Boolean))
    )
    minimum = minimum_monetary_decimals(pack.info.module)
    coarse = typed.filter(
        (pl.col("data_type") == "monetary")
        & (pl.col("decimals") < minimum).fill_null(monetary_decimals < minimum)
    )
    accuracy = _roll_up(
        coarse,
        FINDING_MONETARY_ACCURACY,
        lambda table, count: (
            f"{count} monetary fact(s) of {table} state fewer than {minimum} decimals."
        ),
        expected=f"monetary decimals of at least {minimum} (Filing Manual §2.18)",
        detail=lambda row: (
            f"decimals={row['decimals'] if row['decimals'] is not None else monetary_decimals}"
        ),
    )
    mistyped = _roll_up(
        typed.filter(wrong),
        FINDING_VALUE_TYPE,
        lambda table, count: (
            f"{count} fact(s) of {table} carry a value that is not of the cell's type "
            "(a number where text is expected, text where a number is expected, a "
            "non-integer count, or a malformed boolean or date)."
        ),
        expected="a value of the metric's data type",
        detail=lambda row: f"the cell takes a {row['data_type']} value",
    )
    return accuracy + mistyped + _enumeration_findings(typed, pack)


def _enumeration_findings(typed: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    """A choice an enumeration cell cannot be written with.

    An enumeration fact is written as a member's QName, so a value that names
    no member and is not itself a QName of the taxonomy has nothing to be
    written as (``written_choice``). The writer refuses it — but the writer
    runs last, and on a return with a broken rule only when the file is asked
    for regardless, so without this check the first sign of a mistyped choice
    was a build that failed at its final step.

    The rule is asked once per distinct (list, value), not once per fact: an
    open-row table repeats the same few choices down thousands of rows.
    """
    held = typed.filter((pl.col("data_type") == "enumeration") & pl.col("text_value").is_not_null())
    if held.is_empty():
        return []
    unwritable = [
        (enumeration, text)
        for enumeration, text in held.select("enumeration", "text_value").unique().iter_rows()
        if written_choice(text, enumeration, pack) is None
    ]
    if not unwritable:
        return []
    refused = pl.DataFrame(
        unwritable, schema={"enumeration": pl.String, "text_value": pl.String}, orient="row"
    )
    return _roll_up(
        held.join(refused, on=["enumeration", "text_value"], how="semi", nulls_equal=True),
        FINDING_VALUE_TYPE,
        lambda table, count: (
            f"{count} fact(s) of {table} hold a value that is not on the cell's list of "
            "choices. Such a cell takes one member of its list, given by its code or as "
            "its qualified name; anything else has nothing to be written as in an XBRL file."
        ),
        expected="one of the choices the cell lists",
        detail=lambda row: unwritable_choice(
            str(row["text_value"]), _text(row["enumeration"]), pack
        ),
    )


def _inconsistent_datapoints(resolved: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    """One data point reported in two cells with different values.

    Some figures appear in more than one table. They are ONE fact in the
    submission, so two different values for it cannot both be filed.

    Open-row tables are left out: every row of one maps to the same template
    cell, and what tells the rows apart is their key — they are different
    facts, not one fact reported twice.
    """
    open_tables = list(_frames(pack).open_tables)
    mapped = resolved.filter(
        pl.col("datapoint").is_not_null() & ~pl.col("table").is_in(open_tables)
    )
    clashing = (
        mapped.group_by("datapoint", "open_key")
        .agg(
            pl.col("value").n_unique().alias("values"),
            pl.col("text_value").n_unique().alias("texts"),
            pl.len().alias("cells"),
        )
        .filter((pl.col("cells") > 1) & ((pl.col("values") > 1) | (pl.col("texts") > 1)))
        .select("datapoint", "open_key")
    )
    offending = mapped.join(clashing, on=["datapoint", "open_key"], how="inner", nulls_equal=True)
    return _roll_up(
        offending,
        FINDING_INCONSISTENT_DATAPOINT,
        lambda table, count: (
            f"{count} fact(s) of {table} report a data point that another cell reports with "
            "a different value. The two cells are one fact in the submission."
        ),
        expected="one value per data point",
        detail=lambda row: (
            f"data point {row['datapoint']} is reported with another value elsewhere"
        ),
    )


def _indicator_findings(
    ret: CanonicalReturn, known: pl.DataFrame, pack: TaxonomyPack
) -> list[Finding]:
    """Declared filing indicators the module lacks; facts in a template not reported.

    Only a return that DECLARES its indicators can get this wrong. A fact in a
    template that is not declared as reported is rejected on upload (Filing
    Manual rule 1.7.1): the regulator cannot tell whether the figure is meant.
    """
    if ret.indicators is None:
        return []
    findings: list[Finding] = []
    unknown = sorted(set(ret.indicators) - set(pack.filing_indicators))
    if unknown:
        findings.append(
            _finding(
                FINDING_INDICATOR_INVALID,
                f"{len(unknown)} declared filing indicator(s) are not templates of "
                f"{pack.info.module}: {', '.join(unknown[:MAX_EXAMPLES])}.",
                subject=pack.info.module,
                expected="filing indicators of the module",
                actual=", ".join(unknown[:MAX_EXAMPLES]),
            )
        )
    reported = {code for code, filed in ret.indicators.items() if filed}
    silent = [code for code, table in pack.tables.items() if table.filing_indicator not in reported]
    findings.extend(
        _roll_up(
            known.filter(pl.col("table").is_in(silent)),
            FINDING_INDICATOR_INVALID,
            lambda table, count: (
                f"{count} fact(s) of {table} are in a template the return does not declare as "
                f"reported (filing indicator {pack.tables[table].filing_indicator})."
            ),
            expected="a positive filing indicator for every template with a fact",
        )
    )
    return findings


# =============================================================================
# Private helpers — reporting
# =============================================================================


def _is_iso_date(text: str | None) -> bool:
    if text is None:
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _roll_up(
    offending: pl.DataFrame,
    code: str,
    describe: Callable[[str, int], str],
    *,
    expected: str,
    detail: Callable[[dict[str, object]], str] | None = None,
) -> list[Finding]:
    """One finding per table for ``offending`` facts: the first few quoted, every one kept."""
    if offending.is_empty():
        return []
    findings: list[Finding] = []
    for (table,), part in offending.sort(COORDINATE_COLUMNS, nulls_last=False).group_by(
        "table", maintain_order=True
    ):
        examples = [cell_address(row) for row in part.head(MAX_EXAMPLES).iter_rows(named=True)]
        more = "" if part.height <= MAX_EXAMPLES else f" (first {MAX_EXAMPLES} of {part.height})"
        findings.append(
            _finding(
                code,
                f"{describe(str(table), part.height)} At {', '.join(examples)}{more}.",
                subject=str(table),
                expected=expected,
                actual=f"{part.height} fact(s)",
                positions=_positions(part, detail),
            )
        )
    return findings


def _positions(
    facts: pl.DataFrame, detail: Callable[[dict[str, object]], str] | None = None
) -> tuple[FactPosition, ...]:
    """Every fact of ``facts`` as a position, in the order given."""
    return tuple(
        FactPosition(
            table=_text(row.get("table")),
            sheet=_text(row.get("sheet")),
            open_key=_text(row.get("open_key")),
            row=_text(row.get("row")),
            column=_text(row.get("column")),
            value=value if isinstance(value := row.get("value"), float) else None,
            text_value=_text(row.get("text_value")),
            detail=detail(row) if detail is not None else "",
        )
        for row in facts.iter_rows(named=True)
    )


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def check_reference_date(ret: CanonicalReturn, pack: TaxonomyPack) -> list[Finding]:
    """``STR011`` when the return's reference date is outside the pack's dates.

    Kept apart from ``check_structure`` on purpose: it is a WARNING about the
    taxonomy release the user chose, not a reason the taxonomy cannot express
    the return, so neither writing the instance nor building the filing
    package is held up by it. ``validate_return`` reports it.
    """
    reference_date = ret.header.reference_date
    if pack.info.applies_to(reference_date):
        return []
    info = pack.info
    window = (
        f"from {info.valid_from.isoformat()} to {info.valid_to.isoformat()}"
        if info.valid_to is not None
        else f"on or after {info.valid_from.isoformat()}"
    )
    return [
        _finding(
            FINDING_REFERENCE_DATE_OUTSIDE_RELEASE,
            f"Reference date {reference_date.isoformat()} is outside the dates taxonomy "
            f"{info.version} gives {info.module} ({window}). The return was checked against "
            f"{info.version} as chosen, but the regulator accepts a filing only against the "
            "release in force on its reference date: choose that release to file it "
            "(--taxonomy VERSION; `rwa-filer taxonomy list` shows each release's dates).",
            subject="reference_date",
            expected=window,
            actual=reference_date.isoformat(),
            severity=SEVERITY_WARNING,
        )
    ]


def _finding(  # noqa: PLR0913 - a Finding's fields
    code: str,
    message: str,
    *,
    subject: str,
    expected: str,
    actual: str,
    severity: str = SEVERITY_ERROR,
    positions: tuple[FactPosition, ...] = (),
) -> Finding:
    return Finding(
        code=code,
        severity=severity,
        message=message,
        reference=STRUCTURE_REFERENCE,
        subject=subject,
        expected=expected,
        actual=actual,
        positions=positions,
    )
