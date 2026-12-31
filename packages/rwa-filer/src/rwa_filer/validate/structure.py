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
- Tell a rounding difference from a disagreement. Two cells of one data point may
  differ by what their stated accuracy allows, and no more: the file then holds
  one of the two values, a Warning says which, and the rules are run on it
  (``settled_datapoints``).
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

Every finding of ``check_structure`` is Error severity. These are not judgments
about the figures; they are facts the regulator's schema validation rejects on
upload. What only looks wrong is a WARNING of ``check_advisories`` or
``check_reference_date``, and blocks nothing.

References:
- BoE XBRL Filing Manual v1.0.1 — no facts outside the reported tables, no
  duplicate or inconsistent facts, one entity identifier, one currency; rule
  2.8(a), the entity identifier schemes a bank may use; 2.18, the accuracy each
  type of number states; 3.1, currencies; 3.2(b), percentages as fractions
- Bank of England Banking Taxonomy — hypercubes define the reportable cells
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from decimal import Context, Decimal, localcontext
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_filer.model import (
    ACCEPTED_SCHEMES,
    COORDINATE_COLUMNS,
    FRN_SCHEME,
    LEI_SCHEME,
    LEI_SCHEMES,
    filed_decimals,
    rounding_allowance,
)
from rwa_filer.rules.catalogue import SEVERITY_ERROR, SEVERITY_WARNING
from rwa_filer.taxonomy.pack import DIMENSION_EXPLICIT, Table
from rwa_filer.validate.checker import FactPosition, Finding
from rwa_filer.validate.currency import (
    ISO_4217_CODES,
    ROW_ID_COLUMNS,
    denominated_cells,
    row_currencies,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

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
#: One data point is reported in two cells with values further apart than their
#: rounding allows.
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
#: A numeric fact claims less accuracy than the Banking Filing Manual permits its
#: type: a monetary one, a percentage, or a count.
FINDING_MONETARY_ACCURACY: Final = "STR012"
#: An amount in its currency of denomination, in a row that does not name one.
FINDING_DENOMINATION_CURRENCY: Final = "STR013"
#: A percentage that looks like it was multiplied by 100. A WARNING: nothing in
#: the taxonomy caps a ratio, so it is for the preparer to say.
FINDING_PERCENTAGE_SCALE: Final = "STR014"
#: A choice that is a name of the taxonomy and not on its cell's list. A WARNING:
#: the list is the publisher's workbook's, which on a few cells is not the
#: taxonomy's own.
FINDING_CHOICE_NOT_LISTED: Final = "STR015"
#: One data point is reported in two cells with values that differ by rounding
#: alone. A WARNING: the file holds one of them, and the finding says which.
FINDING_ROUNDED_DATAPOINT: Final = "STR016"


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
    FINDING_DENOMINATION_CURRENCY: "its row does not say which currency the amount is in",
}

#: Separates the key values in the name an open row goes by in a return read
#: from XBRL (``align_return``).
ROW_KEY_SEPARATOR: Final = "|"

STRUCTURE_REFERENCE: Final = (
    "BoE XBRL Filing Manual; Bank of England Banking Taxonomy (reportable cells)"
)

#: Cells quoted on a finding. The count is always the full number.
MAX_EXAMPLES: Final = 5
#: Members of a list of choices quoted where a value is not one of them.
MAX_CHOICES: Final = 8

#: Working column that identifies one input fact through the joins.
_FACT_INDEX: Final = "_fact"
#: Working columns on the cells of a data point settled on one value
#: (``_shared_points``): the value and ``decimals`` filed, the cell they are of,
#: and how far this cell's own value is from the one filed.
_FILED_VALUE: Final = "_filed_value"
_FILED_DECIMALS: Final = "_filed_decimals"
_FILED_FROM: Final = "_filed_from"
_DIFFERENCE: Final = "_difference"
#: A library caller's thread-local decimal settings must not change a verdict.
_ROUNDING_CONTEXT: Final = Context(prec=28)
_KEY_TEXT: Final = "_key_text"

#: Column ``resolve_datapoints`` adds: the fact is a key of an open-row table.
IS_KEY: Final = "is_key"

_LEI = re.compile(r"[A-Z0-9]{18}[0-9]{2}")
_FRN = re.compile(r"[0-9]{6,7}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_BOOLEANS: Final[frozenset[str]] = frozenset({"true", "false"})

#: Characters XML 1.0 has no way to write, and U+FFFD, which stands where a byte
#: of the source could not be read.
_UNWRITABLE_CHARACTERS: Final = r"[\x{0}-\x{8}\x{B}\x{C}\x{E}-\x{1F}\x{FFFD}\x{FFFE}\x{FFFF}]"

#: The least ``decimals`` the Filing Manual accepts on a percentage and on a
#: count (rule 2.18). The least on an amount depends on the module.
MIN_PERCENTAGE_DECIMALS: Final = 4
MIN_INTEGER_DECIMALS: Final = 0

#: A fraction above this is taken to have been multiplied by 100: 12.5 is the
#: 1,250% risk weight, the largest percentage the framework sets.
LARGEST_LIKELY_FRACTION: Final = 12.5

#: What the working column ``_detail`` says is wrong with a fact.
_DETAIL: Final = "_detail"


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
    findings.extend(_denomination_findings(resolved, pack))
    findings.extend(_inconsistent_datapoints(resolved, pack, monetary_decimals))
    findings.extend(_indicator_findings(ret, known, pack))
    logger.info(
        "structure check (%s %s): %d facts, %d finding(s)",
        pack.info.module,
        pack.info.version,
        facts.height,
        len(findings),
    )
    return findings


def check_advisories(
    ret: CanonicalReturn, pack: TaxonomyPack, *, monetary_decimals: int = -3
) -> list[Finding]:
    """What looks wrong in ``ret`` and may not be: warnings, which block nothing.

    Kept apart from ``check_structure`` for the reason ``check_reference_date``
    is: the return can be written and filed as it stands. ``validate_return``
    reports them. ``monetary_decimals`` is the accuracy of the amounts that state
    none, as in ``check_structure``.
    """
    resolved = resolve_datapoints(ret, pack)
    typed = resolved.filter(pl.col("datapoint").is_not_null()).join(
        _frames(pack).data_types, on="datapoint", how="left"
    )
    percentages = _roll_up(
        typed.filter(
            (pl.col("data_type") == "percentage")
            & (pl.col("value").abs() > LARGEST_LIKELY_FRACTION)
        ),
        FINDING_PERCENTAGE_SCALE,
        lambda table, count: (
            f"{count} percentage(s) of {table} are over {LARGEST_LIKELY_FRACTION:.0%}. A "
            "percentage is reported as a fraction (9.31% is 0.0931, Filing Manual rule 3.2): "
            "check they were not multiplied by 100."
        ),
        expected="a decimal fraction",
        detail=lambda row: f"{row['value']:g} is {row['value']:,.0%}",
        severity=SEVERITY_WARNING,
    )
    rounded = _rounded_datapoints(resolved, pack, monetary_decimals)
    return percentages + _unlisted_choices(typed, pack) + rounded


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


def settled_datapoints(
    resolved: pl.DataFrame, pack: TaxonomyPack, *, monetary_decimals: int
) -> pl.DataFrame:
    """``resolved`` with one value in all the cells of a data point that differ by rounding.

    The XBRL writer and the rule engine both read a return through this, so the
    rules are run on the value the file holds. The cells take the value of the
    one stated most accurately (the first in the template's order, among equals)
    and the ``decimals`` of the least accurate, which is true of them all. Values
    further apart are left as they are: that is ``STR007``.

    Args:
        resolved: The return's facts, as ``resolve_datapoints`` gives them.
        pack: The taxonomy pack they were resolved against.
        monetary_decimals: The accuracy of the amounts that state none.
    """
    rounded = _shared_points(resolved, pack, monetary_decimals).rounded
    if rounded.is_empty():
        return resolved
    settled = pl.col(_FILED_VALUE).is_not_null()
    return (
        resolved.join(
            rounded.select(*COORDINATE_COLUMNS, _FILED_VALUE, _FILED_DECIMALS),
            on=list(COORDINATE_COLUMNS),
            how="left",
            nulls_equal=True,
            maintain_order="left",
        )
        .with_columns(
            pl.when(settled).then(_FILED_VALUE).otherwise("value").alias("value"),
            pl.when(settled).then(_FILED_DECIMALS).otherwise("decimals").alias("decimals"),
        )
        .drop(_FILED_VALUE, _FILED_DECIMALS)
    )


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
    if not _LEI.fullmatch(identifier):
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
    accepted = _accepted_choices(enumeration, pack)
    prefix, qualified, _name = held.partition(":")
    if qualified:
        return (
            f"{held!r} is in a namespace the taxonomy does not declare (prefix {prefix!r}); "
            f"{accepted}"
        )
    return f"{held!r} is not on the list: {accepted}"


def _accepted_choices(enumeration: str | None, pack: TaxonomyPack) -> str:
    members = pack.enumerations.get(enumeration or "", ())
    if not members:
        return "the taxonomy pack lists no choices for the cell"
    names = ", ".join(local_name(member) for member in members[:MAX_CHOICES])
    more = f" … ({len(members) - MAX_CHOICES} more)" if len(members) > MAX_CHOICES else ""
    return f"the cell takes one of the {len(members)} members of {enumeration}: {names}{more}"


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


def align_return(ret: CanonicalReturn, pack: TaxonomyPack) -> CanonicalReturn:
    """``ret`` with each cell at the one address the XBRL reader gives it.

    Codes are written as their table writes them, members by their code, and a
    row of an open-row table is named by its keys. A row whose keys are not all
    given, or are another row's as well, keeps the name it has. For putting two
    returns side by side: what either holds is unchanged.
    """
    facts = _align_codes(ret.facts, pack)
    named: list[tuple[str, str | None, str | None, str | None, str]] = []
    for table in facts["table"].unique().to_list():
        if table not in _frames(pack).open_tables:
            continue
        codes = [key.code for key in pack.tables[table].open_keys]
        rows: dict[tuple[str | None, ...], dict[str, str | None]] = {}
        for sheet, member, row, column, text in (
            facts.filter((pl.col("table") == table) & pl.col("column").is_in(codes))
            .select("sheet", "open_key", "row", "column", "text_value")
            .iter_rows()
        ):
            rows.setdefault((sheet, member, row), {})[column] = text
        names = {
            place: ROW_KEY_SEPARATOR.join(str(keys[code]) for code in codes)
            for place, keys in rows.items()
            if all(keys.get(code) for code in codes)
        }
        repeated = Counter((sheet, member, name) for (sheet, member, _), name in names.items())
        named.extend(
            (table, sheet, member, row, name)
            for (sheet, member, row), name in names.items()
            if repeated[(sheet, member, name)] == 1
        )
    if named:
        places = ["table", "sheet", "open_key", "row"]
        lookup = pl.DataFrame(
            named, schema=dict.fromkeys([*places, "_name"], pl.String), orient="row"
        )
        facts = (
            facts.join(lookup, on=places, how="left", nulls_equal=True, maintain_order="left")
            .with_columns(pl.coalesce("_name", "row").alias("row"))
            .drop("_name")
        )
    return replace(ret, facts=facts.select(ret.facts.columns))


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
    facts = _align_members(facts, pack)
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


def _align_members(facts: pl.DataFrame, pack: TaxonomyPack) -> pl.DataFrame:
    """Write each member a fact names by its code, however the source spells it.

    An open sheet, or a row key chosen from a list, may be given as the
    member's QName (``eba_GA:GB``) or as its code (``GB``), which is how the
    canonical schema writes it. The two are one sheet, or one row: left as
    given, a cell reported under both would not be seen to be reported twice.
    A code two members share stays a QName, as only the QName tells them apart.
    """
    codes = _frames(pack).member_codes
    given = facts["table"].unique().to_list()
    sheets = [
        (table, member, code)
        for table in given
        for member, code in codes.get((table, None), {}).items()
    ]
    keys = [
        (table, column, member, code)
        for (table, column), members in codes.items()
        if column is not None and table in given
        for member, code in members.items()
    ]
    if sheets and facts["open_key"].str.contains(":", literal=True).any():
        lookup = pl.DataFrame(sheets, schema=["table", "open_key", "_code"], orient="row")
        facts = (
            facts.join(lookup, on=["table", "open_key"], how="left")
            .with_columns(pl.coalesce("_code", "open_key").alias("open_key"))
            .drop("_code")
        )
    if keys and facts["text_value"].str.contains(":", literal=True).any():
        lookup = pl.DataFrame(keys, schema=["table", "column", "text_value", "_code"], orient="row")
        facts = (
            facts.join(lookup, on=["table", "column", "text_value"], how="left")
            .with_columns(pl.coalesce("_code", "text_value").alias("text_value"))
            .drop("_code")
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
    #: By table and key column (``None`` for the open sheet axis): the code each
    #: member's QName is written as in a return (``_align_members``).
    member_codes: Mapping[tuple[str, str | None], Mapping[str, str]]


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
    member_codes: dict[tuple[str, str | None], dict[str, str]] = {}
    for code, table in pack.tables.items():
        if table.open_axis is not None:
            member_codes[(code, None)] = _codes_of(table.open_axis.members)
        for key in table.open_keys:
            if key.kind == DIMENSION_EXPLICIT:
                member_codes[(code, key.code)] = _codes_of(key.members)
    return _PackFrames(
        open_tables=open_tables,
        closed_cells=_ByTable.split(cells.filter(~in_open_table)),
        open_cells=_ByTable.split(cells.filter(in_open_table).drop("row")),
        keys=_ByTable.split(keys),
        data_types=data_types,
        choices=choices,
        member_codes=member_codes,
    )


def _codes_of(members: Sequence[str]) -> dict[str, str]:
    """``{member QName: its code}``, where the code means that member and no other.

    A code that is itself listed is that member, and one that two members share
    is the first one's: the reading the rule engine and the XBRL writer take.
    """
    first: dict[str, str] = {}
    for member in members:
        first.setdefault(member, member)
    for member in members:
        first.setdefault(local_name(member), member)
    return {member: code for code, member in first.items() if member != code}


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
    if header.entity_scheme == FRN_SCHEME and not _FRN.fullmatch(header.entity_identifier):
        findings.append(
            _finding(
                FINDING_HEADER_INVALID,
                f"Entity identifier {header.entity_identifier!r} is not a Firm Reference "
                "Number (six or seven digits, as on the FCA register).",
                subject="entity_identifier",
                expected="a Firm Reference Number of six or seven digits",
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
    if header.currency not in ISO_4217_CODES:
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
    present = (
        text.is_not_null() & (text.str.len_chars() > 0) & ~text.str.contains(_UNWRITABLE_CHARACTERS)
    )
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
    kind = pl.col("data_type")
    value, text = pl.col("value"), pl.col("text_value")
    takes = pl.format("the cell takes a {} value", kind)
    # The first that holds is what the finding says of the fact.
    problems: tuple[tuple[pl.Expr, pl.Expr], ...] = (
        (
            value.is_not_null() & text.is_not_null(),
            pl.format("it holds both a number and text, and {}", takes),
        ),
        (numeric & value.is_null(), takes),
        (~numeric & text.is_null(), takes),
        ((kind == "integer") & (value != value.round(0)), takes),
        ((kind == "boolean") & ~text.str.to_lowercase().is_in(sorted(_BOOLEANS)), takes),
        (
            (kind == "date") & ~text.map_elements(_is_iso_date, pl.Boolean),
            pl.format("{}, written YYYY-MM-DD", takes),
        ),
        (
            text.str.contains(_UNWRITABLE_CHARACTERS),
            pl.lit(
                "it holds a character that cannot be written in an XML file, or that could "
                "not be read from the source (a CSV file is read as UTF-8)"
            ),
        ),
    )
    described = typed.with_columns(
        pl.coalesce(*(pl.when(holds).then(words) for holds, words in problems)).alias(_DETAIL)
    )
    mistyped = _roll_up(
        described.filter(pl.col(_DETAIL).is_not_null()),
        FINDING_VALUE_TYPE,
        lambda table, count: (
            f"{count} fact(s) of {table} carry a value that is not of the cell's type "
            "(a number where text is expected, text where a number is expected, both at "
            "once, a non-integer count, a malformed boolean or date, or text no file can "
            "hold)."
        ),
        expected="a value of the metric's data type",
        detail=lambda row: str(row[_DETAIL]),
    )
    accuracy = _accuracy_findings(typed, pack, monetary_decimals)
    return accuracy + mistyped + _enumeration_findings(typed, pack)


def _accuracy_findings(
    typed: pl.DataFrame, pack: TaxonomyPack, monetary_decimals: int
) -> list[Finding]:
    """A number stated to fewer decimals than its type allows (rule 2.18).

    Only an amount can be too coarse by default: the run states the accuracy of
    the amounts that state none (``monetary_decimals``).
    """
    minimum = minimum_monetary_decimals(pack.info.module)
    stated = pl.col("decimals")
    kinds: tuple[tuple[str, str, int, pl.Expr], ...] = (
        (
            "monetary",
            "monetary fact(s)",
            minimum,
            (stated < minimum).fill_null(monetary_decimals < minimum),
        ),
        (
            "percentage",
            "percentage(s)",
            MIN_PERCENTAGE_DECIMALS,
            stated < MIN_PERCENTAGE_DECIMALS,
        ),
        ("integer", "count(s)", MIN_INTEGER_DECIMALS, stated < MIN_INTEGER_DECIMALS),
    )
    findings: list[Finding] = []
    for data_type, name, least, coarse in kinds:
        findings.extend(
            _roll_up(
                typed.filter((pl.col("data_type") == data_type) & coarse),
                FINDING_MONETARY_ACCURACY,
                lambda table, count, name=name, least=least: (
                    f"{count} {name} of {table} state fewer than {least} decimals."
                ),
                expected=f"{data_type} decimals of at least {least} (Filing Manual §2.18)",
                detail=lambda row: (
                    f"decimals="
                    f"{row['decimals'] if row['decimals'] is not None else monetary_decimals}"
                ),
            )
        )
    return findings


def _denomination_findings(resolved: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    """An amount in its currency of denomination, in a row that does not give one.

    Such an amount is written in the instrument's own currency, which the row
    names in a column of its own (``validate.currency``). Where it does not,
    there is no unit that would be true.
    """
    marked = denominated_cells(pack)
    amounts = resolved.filter(pl.col("datapoint").is_in(list(marked.datapoints)))
    if amounts.is_empty():
        return []
    currencies = row_currencies(resolved, pack)
    unnamed = amounts.filter(
        [identity not in currencies for identity in amounts.select(ROW_ID_COLUMNS).iter_rows()]
    )

    def described(table: str, count: int) -> str:
        column = marked.columns[table]
        where = f"column {column} of the row" if column else "the row"
        return (
            f"{count} amount(s) of {table} are reported in their currency of denomination, "
            f"and {where} does not say which currency that is (Filing Manual rule 3.1)."
        )

    return _roll_up(
        unnamed,
        FINDING_DENOMINATION_CURRENCY,
        described,
        expected="the ISO 4217 currency the amount is denominated in, in the same row",
        detail=lambda _row: WHY_UNWRITABLE[FINDING_DENOMINATION_CURRENCY],
    )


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


def _unlisted_choices(typed: pl.DataFrame, pack: TaxonomyPack) -> list[Finding]:
    """A choice that can be written, and that the regulator's validator may refuse.

    ``written_choice`` lets a qualified name through that is not on its cell's
    list. An XBRL processor does not where it is outside the metric's domain
    (``enumie:InvalidFactValue``), and the list is right about that but for a
    few members the workbook leaves out.
    """
    held = typed.filter((pl.col("data_type") == "enumeration") & pl.col("text_value").is_not_null())
    choices = _frames(pack).choices
    unlisted = [
        (enumeration, text)
        for enumeration, text in held.select("enumeration", "text_value").unique().iter_rows()
        if pack.enumerations.get(enumeration or "")
        and text.strip() not in choices.get(enumeration, {})
        and written_choice(text, enumeration, pack) is not None
    ]
    refused = pl.DataFrame(
        unlisted, schema={"enumeration": pl.String, "text_value": pl.String}, orient="row"
    )
    return _roll_up(
        held.join(refused, on=["enumeration", "text_value"], how="semi"),
        FINDING_CHOICE_NOT_LISTED,
        lambda table, count: (
            f"{count} fact(s) of {table} hold a choice that is not on the cell's list. The "
            "regulator's validator refuses a member the cell does not take: check it is the "
            "one meant."
        ),
        expected="one of the choices the cell lists",
        detail=lambda row: (
            f"{str(row['text_value']).strip()!r} is not on the list: "
            f"{_accepted_choices(_text(row['enumeration']), pack)}"
        ),
        severity=SEVERITY_WARNING,
    )


@dataclass(frozen=True)
class _SharedPoints:
    """The cells of each data point the return gives more than one value for.

    Attributes:
        apart: Those whose values are further apart than their rounding allows.
        rounded: Those whose values differ by rounding alone, with what the file
            holds for them (the ``_filed_*`` working columns).
    """

    apart: pl.DataFrame
    rounded: pl.DataFrame


def _shared_points(
    resolved: pl.DataFrame, pack: TaxonomyPack, monetary_decimals: int
) -> _SharedPoints:
    """The data points reported with more than one value, told apart by how far they differ.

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
    if offending.is_empty():
        return _SharedPoints(offending, offending)
    filed: list[tuple[object, ...]] = []
    for _point, cells in (
        offending.join(_frames(pack).data_types, on="datapoint", how="left")
        .filter(pl.col("data_type") == "monetary")
        .sort(COORDINATE_COLUMNS, nulls_last=False)
        .group_by("datapoint", "open_key", maintain_order=True)
    ):
        filed.extend(
            _settled(cells, monetary_decimals, minimum_monetary_decimals(pack.info.module))
        )
    settled = pl.DataFrame(
        filed,
        schema={
            **dict.fromkeys(COORDINATE_COLUMNS, pl.String),
            _FILED_VALUE: pl.Float64,
            _FILED_DECIMALS: pl.Int32,
            _FILED_FROM: pl.String,
            _DIFFERENCE: pl.String,
        },
        orient="row",
    )
    on = list(COORDINATE_COLUMNS)
    return _SharedPoints(
        apart=offending.join(settled, on=on, how="anti", nulls_equal=True),
        rounded=offending.join(settled, on=on, how="inner", nulls_equal=True),
    )


def _settled(cells: pl.DataFrame, monetary_decimals: int, minimum: int) -> list[tuple[object, ...]]:
    """What the file holds for ``cells``, one data point's; empty where they disagree.

    They agree when one true amount could stand behind them all: when the ranges
    their stated accuracy gives them, ``value +/- 10^(-decimals) / 2``, overlap,
    the ends included. That is what the regulator's own rules allow between two
    figures they require to be equal (Filing Manual rule 2.18; the engine's
    ``i=``). An accuracy below ``minimum`` is a finding (``STR012``) and widens
    nothing. One cell given twice is a fault in the source whatever its values
    (``STR005``), and is not settled.
    """
    values = cells["value"].to_list()
    numbers = [value for value in values if value is not None and math.isfinite(value)]
    if (
        len(numbers) < cells.height
        or cells["text_value"].null_count() < cells.height
        or cells.select(COORDINATE_COLUMNS).is_duplicated().any()
    ):
        return []
    stated = cells["decimals"].to_list()
    decimals = [
        max(filed_decimals(own, "monetary", monetary=monetary_decimals, percentage=0), minimum)
        for own in stated
    ]
    with localcontext(_ROUNDING_CONTEXT):
        amounts = [Decimal(str(number)) for number in numbers]
        ranges = [
            (amount - allowance, amount + allowance)
            for amount, allowance in zip(amounts, map(rounding_allowance, decimals), strict=True)
        ]
        if max(low for low, _high in ranges) > min(high for _low, high in ranges):
            return []
        best = decimals.index(max(decimals))
        differences = [abs(amount - amounts[best]) for amount in amounts]
    source = cell_address(cells.row(best, named=True))
    # An accuracy no cell states stays unstated: it is the run's to give.
    accuracy = None if all(own is None for own in stated) else min(decimals)
    return [
        (*coordinates, numbers[best], accuracy, source, f"{difference:f}")
        for coordinates, difference in zip(
            cells.select(COORDINATE_COLUMNS).iter_rows(), differences, strict=True
        )
    ]


def _rounded_datapoints(
    resolved: pl.DataFrame, pack: TaxonomyPack, monetary_decimals: int
) -> list[Finding]:
    """One data point reported in two cells with values that differ by rounding alone."""
    rounded = _shared_points(resolved, pack, monetary_decimals).rounded

    def described(table: str, count: int) -> str:
        rows = rounded.filter(pl.col("table") == table).iter_rows(named=True)
        furthest = max(rows, key=lambda row: Decimal(row[_DIFFERENCE]))
        filed = (
            f"The largest difference: {cell_address(furthest)} is {detail(furthest)}."
            if Decimal(furthest[_DIFFERENCE])
            else "It holds the value given here."
        )
        return (
            f"{count} fact(s) of {table} report a data point that another cell reports with a "
            "value that differs by rounding, within the accuracy the figures are stated to. "
            f"The cells are one fact in the submission, so the file holds one value. {filed}"
        )

    def detail(row: dict[str, object]) -> str:
        if cell_address(row) == row[_FILED_FROM]:
            return "this value is filed for every cell of the data point"
        return (
            f"filed as {row[_FILED_VALUE]:,}, the value of {row[_FILED_FROM]}: "
            f"a difference of {Decimal(str(row[_DIFFERENCE])):,f}"
        )

    return _roll_up(
        rounded,
        FINDING_ROUNDED_DATAPOINT,
        described,
        expected="one value per data point",
        detail=detail,
        severity=SEVERITY_WARNING,
    )


def _inconsistent_datapoints(
    resolved: pl.DataFrame, pack: TaxonomyPack, monetary_decimals: int
) -> list[Finding]:
    """One data point reported in two cells with values too far apart to be one figure."""
    return _roll_up(
        _shared_points(resolved, pack, monetary_decimals).apart,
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
    """Whether ``text`` is a date as ``xs:date`` writes one: ``2027-03-31`` only.

    ``date.fromisoformat`` also takes ISO 8601's other spellings (``20270331``,
    ``2027-W13-3``), which the regulator's schema does not.
    """
    if text is None or not _DATE.fullmatch(text):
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
    severity: str = SEVERITY_ERROR,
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
                severity=severity,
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
