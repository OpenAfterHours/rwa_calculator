"""
Plain names — templates, cells, rules and known issues in words a preparer reads.

Pipeline position:
    TaxonomyPack / Rule / PublisherIssue  ->  names  ->  the dashboard's pages

Key responsibilities:
- Name a template in a few words. The publisher's titles run to a line and a
  half of capitals, and the first dozen words of six credit risk templates are
  the same.
- Say in a sentence what a rule checks, from the rule's own expression. A third
  of the published rules have no description beyond their own code; the rest are
  written for the workbook. The publisher's words are still what a page quotes
  under the name.
- Never decide anything. A name is wording: no rule, figure or verdict is read
  through it, and a rule whose shape is not known here keeps the publisher's
  description.

References:
- rwa_filer.boe.grammar — the expression a rule's name is read from
- rwa_filer.taxonomy.pack — the published titles and labels
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rwa_filer.boe.grammar import (
    Binary,
    Call,
    Conditional,
    Logical,
    Negate,
    Number,
    Reference,
    references,
)

if TYPE_CHECKING:
    from rwa_filer.boe.catalogue import Rule
    from rwa_filer.boe.grammar import Node
    from rwa_filer.boe.issues import PublisherIssue
    from rwa_filer.readers.detail import Cell
    from rwa_filer.taxonomy.pack import Table, TaxonomyPack

# =============================================================================
# Constants
# =============================================================================

#: The parts of a return a list of templates is grouped under, in filing order.
FAMILY_GENERAL: Final = "General"
FAMILY_OWN_FUNDS: Final = "Own funds"
FAMILY_SA: Final = "Standardised approach"
FAMILY_IRB: Final = "IRB approach"
FAMILY_GEOGRAPHY: Final = "Geography"
FAMILY_CCR: Final = "Counterparty credit risk"
FAMILY_CREDIT: Final = "Other credit risk"
FAMILY_MARKET: Final = "Market risk"
FAMILY_CVA: Final = "CVA"
FAMILY_OPERATIONAL: Final = "Operational risk"
FAMILY_VALUATION: Final = "Prudent valuation"
FAMILY_LEVERAGE: Final = "Leverage"
FAMILY_OTHER: Final = "Other"
FAMILIES: Final = (
    FAMILY_OWN_FUNDS,
    FAMILY_SA,
    FAMILY_IRB,
    FAMILY_GEOGRAPHY,
    FAMILY_CREDIT,
    FAMILY_CCR,
    FAMILY_CVA,
    FAMILY_MARKET,
    FAMILY_OPERATIONAL,
    FAMILY_VALUATION,
    FAMILY_LEVERAGE,
    FAMILY_OTHER,
    FAMILY_GENERAL,
)

#: Each template's short name and family, by its number: the capital return
#: keeps one numbering across its forms (``C 07.00``, ``OF 07.00``, ``SC 07.00``).
_TEMPLATES: Final[dict[str, tuple[str, str]]] = {
    "00.01": ("Nature of the report", FAMILY_GENERAL),
    "01.00": ("Own funds", FAMILY_OWN_FUNDS),
    "02.00": ("Own funds requirements", FAMILY_OWN_FUNDS),
    "02.01": ("Output floor", FAMILY_OWN_FUNDS),
    "03.00": ("Capital ratios", FAMILY_OWN_FUNDS),
    "04.00": ("Memorandum items", FAMILY_OWN_FUNDS),
    "05.01": ("Transitional provisions", FAMILY_OWN_FUNDS),
    "05.02": ("Grandfathered instruments", FAMILY_OWN_FUNDS),
    "06.01": ("Group solvency: total", FAMILY_OWN_FUNDS),
    "06.02": ("Group solvency: affiliates", FAMILY_OWN_FUNDS),
    "07.00": ("Credit risk: standardised", FAMILY_SA),
    "08.01": ("Credit risk: IRB", FAMILY_IRB),
    "08.02": ("IRB by obligor grade", FAMILY_IRB),
    "08.03": ("IRB by PD range", FAMILY_IRB),
    "08.04": ("RWEA flow statement", FAMILY_IRB),
    "08.05": ("PD back-testing", FAMILY_IRB),
    "08.06": ("Specialised lending slotting", FAMILY_IRB),
    "08.07": ("Scope of IRB and SA use", FAMILY_IRB),
    "09.01": ("Exposures by country: SA", FAMILY_GEOGRAPHY),
    "09.02": ("Exposures by country: IRB", FAMILY_GEOGRAPHY),
    "09.04": ("Countercyclical buffer", FAMILY_GEOGRAPHY),
    "10.01": ("Equity: IRB total", FAMILY_IRB),
    "10.02": ("Equity: IRB by grade", FAMILY_IRB),
    "11.00": ("Settlement and delivery risk", FAMILY_CREDIT),
    "13.01": ("Securitisations", FAMILY_CREDIT),
    "14.00": ("Securitisations in detail", FAMILY_CREDIT),
    "14.01": ("Securitisations by approach", FAMILY_CREDIT),
    "15.00": ("Losses on property lending", FAMILY_CREDIT),
    "16.00": ("Operational risk", FAMILY_OPERATIONAL),
    "17.01": ("Operational losses by event", FAMILY_OPERATIONAL),
    "17.02": ("Large operational losses", FAMILY_OPERATIONAL),
    "18.00": ("Traded debt instruments", FAMILY_MARKET),
    "19.00": ("Specific risk: securitisations", FAMILY_MARKET),
    "20.00": ("Specific risk: correlation trading", FAMILY_MARKET),
    "21.00": ("Position risk: equities", FAMILY_MARKET),
    "22.00": ("Foreign exchange risk", FAMILY_MARKET),
    "23.00": ("Position risk: commodities", FAMILY_MARKET),
    "24.00": ("Market risk: internal models", FAMILY_MARKET),
    "24.01": ("Internal models: IMA 1A", FAMILY_MARKET),
    "24.02": ("Internal models: IMA 1B", FAMILY_MARKET),
    "24.03": ("Internal models: back-testing", FAMILY_MARKET),
    "25.00": ("CVA risk", FAMILY_CVA),
    "25.01": ("CVA exposures by approach", FAMILY_CVA),
    "25.02": ("CVA: basic approach", FAMILY_CVA),
    "25.03": ("CVA: standardised approach", FAMILY_CVA),
    "32.01": ("Fair-valued assets and liabilities", FAMILY_VALUATION),
    "32.02": ("Prudent valuation: core approach", FAMILY_VALUATION),
    "32.03": ("Prudent valuation: model risk", FAMILY_VALUATION),
    "32.04": ("Prudent valuation: concentrated positions", FAMILY_VALUATION),
    "33.00": ("Exposures to governments", FAMILY_CREDIT),
    "34.00": ("Derivatives and SFTs", FAMILY_CCR),
    "34.01": ("Size of the derivative business", FAMILY_CCR),
    "34.02": ("CCR by approach", FAMILY_CCR),
    "34.03": ("CCR: SA-CCR", FAMILY_CCR),
    "34.04": ("CCR: original exposure method", FAMILY_CCR),
    "34.05": ("CCR: internal model method", FAMILY_CCR),
    "34.06": ("Top twenty counterparties", FAMILY_CCR),
    "34.07": ("CCR by PD scale: IRB", FAMILY_CCR),
    "34.08": ("Collateral for CCR", FAMILY_CCR),
    "34.09": ("Credit derivatives", FAMILY_CCR),
    "34.10": ("Exposures to CCPs", FAMILY_CCR),
    "34.11": ("CCR RWEA flow: IMM", FAMILY_CCR),
    "35.01": ("NPE loss coverage: deductions", FAMILY_CREDIT),
    "35.02": ("NPE loss coverage: exposures", FAMILY_CREDIT),
    "35.03": ("NPE loss coverage: forborne", FAMILY_CREDIT),
    "90.00": ("Market risk authorisations", FAMILY_MARKET),
    "91.01": ("ASA: interest rate risk", FAMILY_MARKET),
    "91.02": ("ASA: credit spread, non-securitisation", FAMILY_MARKET),
    "91.03": ("ASA: credit spread, correlation trading", FAMILY_MARKET),
    "91.04": ("ASA: credit spread, securitisation", FAMILY_MARKET),
    "91.05": ("ASA: equity risk", FAMILY_MARKET),
    "91.06": ("ASA: commodity risk", FAMILY_MARKET),
    "91.07": ("ASA: foreign exchange risk", FAMILY_MARKET),
    "91.08": ("ASA: default risk", FAMILY_MARKET),
    "91.09": ("ASA: residual risk add-on", FAMILY_MARKET),
    "91.10": ("ASA: funds", FAMILY_MARKET),
    "700.00": ("General information", FAMILY_GENERAL),
    "701.00": ("PRA supplementary data", FAMILY_GENERAL),
}
#: The forms that share that numbering; any other keeps the publisher's title.
_CAPITAL_FORMS: Final = frozenset({"C", "OF", "SC", "CP"})
_CODE: Final = re.compile(r"^([A-Z]+)_?0*?(\d{2,3})\.(\d{2})")

#: Each known issue in the words of what goes wrong. The register's own title,
#: written for the Bank, is what a page quotes beside it.
_ISSUES: Final[dict[str, str]] = {
    "PI-01": "Transitional equity does not fit the risk weight rows",
    "PI-02": "Two corporate classes are compared one at a time",
    "PI-03": "The slotting total is compared with each lending type",
    "PI-04": "Guaranteed exposures bring expected loss with them",
    "PI-05": "Risk weight rows that PS1/26 needs are not allowed",
    "PI-06": "A slotting figure is demanded of every IRB filer",
    "PI-07": "Maturities and obligor counts are added up",
    "PI-08": "The same obligor is counted more than once",
    "PI-09": "Average conversion factors are added up",
    "PI-10": "No rounding is allowed for in a sum",
    "PI-11": "Maturities and densities are added up",
    "PI-12": "Slotting has no PD band to be counted in",
    "PI-13": "Cleared exposures are counted on one side only",
    "PI-15": "Purchased receivables have no exposure on this sheet",
    "PI-16": "Slotting collateral is tied to off-balance-sheet exposure",
    "PI-17": "A volatility adjustment is capped at the collateral",
    "PI-18": "The CVA total is built from one approach only",
    "PI-19": "The check never runs",
    "PI-20": "The check never runs",
    "PI-22": "Conversion factors are applied on balance sheet",
    "PI-23": "Percentages are added down the rows",
    "PI-24": "Slotting is counted on one side only",
    "PI-25": "The output floor adjustment is multiplied too",
    "PI-26": "Defaulted LGD is held to be no more than the average",
    "PI-27": "RWEA is held to be no more than exposure value",
    "PI-28": "Defaulted exposure is held to be part of the original",
    "PI-29": "A PD is expected where slotting has none",
    "PI-31": "Maturities and obligor counts are added up",
    "PI-32": "Maturities are compared as if they were amounts",
    "PI-33": "A floor multiplier the rules do not have is accepted",
    "PI-34": "CVA totals before and after the discount are compared",
    "PI-35": "A square root is checked as a sum",
    "PI-36": "The sovereign scalar is left out of the total",
    "PI-37": "Only the latest default risk figure is read",
    "PI-38": "Single-class formulas are applied to the total",
    "PI-39": "The CVA check reads the wrong trigger",
    "PI-40": "The CVA check reads a row no longer in use",
}

#: The open axis's member that is every country together: its domain and its local name.
_ALL_COUNTRIES: Final = ("eba_GA", "x1")
#: What follows the name of an open axis in its label: ``Exposure class by approach for…``.
_AXIS_DETAIL: Final = re.compile(r" (?:by|of residence)\b", re.IGNORECASE)
#: Longest label quoted inside a rule's name.
_LABEL_LENGTH: Final = 60
#: Columns whose own label says nothing: the row is what names the figure.
_BLANK_COLUMNS: Final = frozenset({"amount", "all approaches", "total", "value", ""})
#: The heading a section's first row carries in front of its own label.
_SECTION: Final = re.compile(r"^(breakdown (?:of|by)\b[^:]+):\s*(\S.*)$", re.IGNORECASE)
#: What a label carries for the template's layout and a sentence can do without.
_DECORATION: Final = re.compile(r"^(\(\s*[-+]\s*\)\s*|of which\s*:?\s*)+", re.IGNORECASE)
_ACRONYMS: Final = {
    word.lower(): word
    for word in (
        "AIRB", "ASA", "AT1", "AVA", "BA-CVA", "CCF", "CCP", "CCPs", "CCR", "CET1", "CIU", "CIUs",
        "CRM", "CRR", "CVA", "CVAM", "ECAI", "EEPE", "EPE", "EUR", "FIRB", "FX", "GBP", "IMA",
        "IMM", "IRB", "LGD", "MREL", "NPE", "OEM", "OF-ADJ", "OTC", "P&L", "PD", "PRA", "QCCP",
        "QCCPs", "RWA", "RWAs", "RWEA", "SA", "SA-CCR", "SA-CVA", "SFT", "SFTs", "SME", "SMEs", "S-TREA",
        "T1", "T2", "TREA", "U-TREA", "USD", "VaR",
    )
}  # fmt: skip


# =============================================================================
# Public entry points
# =============================================================================


def template_code(indicator: str) -> str:
    """A template's number as people write it: ``OF07.00.01`` is ``OF 07.00``.

    Tables of one template share it. A code of another shape is kept whole.
    """
    found = _CODE.match(indicator)
    return f"{found[1]} {found[2]}.{found[3]}" if found else indicator


def template_order(code: str) -> tuple[str, str]:
    """The place of a template or a table among the others: its number, then its prefix.

    ``C 08.04`` comes after ``OF 08.03``, which sorting the codes themselves gets wrong.
    """
    number = code.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    return number, code.removesuffix(number)


def template_name(indicator: str, title: str = "") -> str:
    """A template's short name; the publisher's ``title`` where it has none here."""
    known = _known(indicator)
    return known[0] if known else sentence(title) or template_code(indicator)


def template_family(indicator: str) -> str:
    """The part of the return a template belongs to, one of ``FAMILIES``."""
    known = _known(indicator)
    if known:
        return known[1]
    return FAMILY_LEVERAGE if indicator.startswith("LV") else FAMILY_OTHER


def issue_heading(issue: PublisherIssue) -> str:
    """What a known issue does to the return, in a few words; else its own title."""
    return _ISSUES.get(issue.id, issue.title) if issue.publisher == _BANK else issue.title


def sentence(text: str) -> str:
    """``text`` in sentence case where the publisher wrote it in capitals.

    Text already in mixed case is kept as written, apart from its first letter.
    """
    text = " ".join(text.split())
    letters = [letter for letter in text if letter.isalpha()]
    if len(letters) > 3 and sum(letter.isupper() for letter in letters) > 0.8 * len(letters):
        text = " ".join(_lowered(word) for word in text.split(" "))
    return text[:1].upper() + text[1:]


def label_parts(label: str) -> tuple[str, ...]:
    """A row or column label's headings, outermost first (the packs join them with `` / ``)."""
    return tuple(sentence(part) for part in label.split(" / ") if part.strip())


def rule_name(rule: Rule, pack: TaxonomyPack) -> str:
    """What ``rule`` checks, in a sentence.

    Read from the expression where its shape is one of those worded here;
    otherwise the publisher's description, and its code where it has none.
    """
    if rule.unsupported is None and rule.parse_error is None:
        worded = _Wording(pack, rule).of(rule.tree)
        if worded:
            return worded[:1].upper() + worded[1:]
    published = publisher_label(rule)
    return shortened(sentence(published), 2 * _LABEL_LENGTH) if published else rule.rule_id


def publisher_label(rule: Rule) -> str:
    """The publisher's own description of a rule; empty where it only repeats the code.

    Every other rule of the workbook is labelled ``v4158_m: [ {t: ..`` — its
    code and its expression over again, which describes nothing.
    """
    text = (rule.label or "").rstrip("|").strip()
    return "" if re.match(rf"^{re.escape(rule.rule_id)}\b", text) else text


@dataclass(frozen=True)
class CellName:
    """A cell in words: what a page needs to say which figure it means."""

    code: str
    template: str
    sheet: str
    row: str
    column: str

    @property
    def figure(self) -> str:
        """What the figure is: its column, or its row where the column says nothing."""
        return self.row if self.column.lower() in _BLANK_COLUMNS else self.column


def cell_name(pack: TaxonomyPack, cell: Cell) -> CellName:
    """``cell`` in words; its codes stand in for any label the taxonomy lacks."""
    code, sheet, open_key, row, column = cell
    table = pack.table(code)
    if table is None:
        return CellName(code, code, sheet or "", f"Row {row}", f"Column {column}")
    return CellName(
        code=template_code(table.filing_indicator),
        template=template_name(table.filing_indicator, table.title),
        sheet=sheet_name(table, sheet, open_key),
        row=row_name(table, row),
        column=column_name(table, column),
    )


def sheet_name(table: Table, sheet: str | None, open_key: str | None) -> str:
    """A sheet's label, or its open axis's member: ``Country GB``, ``All countries``."""
    parts = []
    if sheet is not None:
        axis = table.fixed_axis
        label = next((item.label for item in axis.sheets if item.code == sheet), "") if axis else ""
        parts.append(_short_sheet(label) or f"Sheet {sheet}")
    if open_key is not None:
        axis = table.open_axis
        if (
            axis is not None
            and open_key == _ALL_COUNTRIES[1]
            and ":".join(_ALL_COUNTRIES) in (axis.members or ())
        ):
            parts.append("All countries")
        else:
            label = sentence(_AXIS_DETAIL.split(axis.label)[0]) if axis and axis.label else "Key"
            parts.append(f"{label} {open_key}")
    return ", ".join(parts)


def row_name(table: Table, row: str) -> str:
    """A row's own label, without the heading it stands under."""
    label = dict(table.rows).get(row)
    return _own_part(row_section(label)[1]) if label else f"Row {row}"


def row_section(label: str) -> tuple[str, str]:
    """A row label parted from the section it opens, or ``("", label)``.

    The packs give a section's heading to its first row: ``BREAKDOWN OF TOTAL
    EXPOSURES BY RISK WEIGHTS: 0%``.
    """
    found = _SECTION.match(label)
    return (sentence(found[1]), found[2]) if found else ("", label)


def column_name(table: Table, column: str) -> str:
    """A column's own label, without the headings it stands under."""
    label = dict(table.entry_columns).get(column)
    return _own_part(label) if label else f"Column {column}"


def shortened(text: str, length: int = _LABEL_LENGTH) -> str:
    """``text`` cut at a word, with an ellipsis, when it is longer than ``length``."""
    if len(text) <= length:
        return text
    return f"{text[:length].rsplit(' ', 1)[0].rstrip(',;:-– ')}…"


# =============================================================================
# Private helpers
# =============================================================================

_BANK: Final = "Bank of England"
_COMPARED: Final = {">=": "at least", "<=": "at most", ">": "more than", "<": "less than"}


class _Wording:
    """One rule's expression, put into words. Labels are quoted; the words around them are ours."""

    def __init__(self, pack: TaxonomyPack, rule: Rule) -> None:
        self._pack = pack
        self._only = rule.tables[0] if len(rule.tables) == 1 else None

    def of(self, node: Node) -> str:
        """``node`` as a statement, or empty when its shape is not worded here."""
        if isinstance(node, Conditional):
            stated = self.of(node.then)
            return f"{stated}, where it applies" if stated else ""
        if isinstance(node, Logical):
            # An ``and`` is worded by its first part; an ``or`` states no one thing.
            single = node.operator == "and" or len(node.operands) == 1
            return self.of(node.operands[0]) if single else ""
        if isinstance(node, Call):
            return self._call(node, holds=True)
        if isinstance(node, Binary):
            return self._comparison(node)
        return ""

    def _call(self, node: Call, *, holds: bool) -> str:
        name = node.name.lower()
        if name == "not" and len(node.arguments) == 1:
            inner = node.arguments[0]
            return self._call(inner, holds=not holds) if isinstance(inner, Call) else ""
        read = references(node)
        if name in {"isnull", "empty"} and len(read) == 1:
            return f"{self._subject(read[0])} {'left empty' if holds else 'reported'}"
        return ""

    def _comparison(self, node: Binary) -> str:
        left, right = references(node.left), references(node.right)
        if not left:
            return ""
        if node.operator == "in":
            return f"{self._subject(left[0])} one of the allowed values"
        if node.operator == "=":
            return self._equality(node, left, right)
        if node.operator in _COMPARED and len(left) == 1:
            return self._limit(node, left[0], right)
        return ""

    def _limit(self, node: Binary, left: Reference, right: tuple[Reference, ...]) -> str:
        subject, limit, word = self._subject(left), _number(node.right), _COMPARED[node.operator]
        if limit == 0 and node.operator in {">=", "<="}:
            sign = "negative" if node.operator == ">=" else "positive"
            if not self._figure(left):
                return f"No {self._template(left)} figure it reads is {sign}"
            return f"{subject} not {sign}"
        if limit is not None:
            return f"{subject} {word} {_written(limit)}"
        if len(right) != 1:
            return f"{subject} {word} the figures under it" if right else ""
        factor, other = _factor(node.right), self._other(left, right[0])
        return f"{subject} {word} {f'{_multiple(factor)} ' if factor is not None else ''}{other}"

    def _equality(
        self, node: Binary, left: tuple[Reference, ...], right: tuple[Reference, ...]
    ) -> str:
        whole, fixed = left[0], _number(node.right)
        if fixed is not None:
            return f"{self._subject(whole)} {_written(fixed)}"
        if not right:
            return ""
        factor = _factor(node.right)
        if factor is not None:
            return f"{self._subject(whole)} {_multiple(factor)} {self._other(whole, right[0])}"
        others = {self._template(item) for item in right} - {self._template(whole)}
        if others:
            figure = self._figure(whole) or "The figure"
            return f"{figure} agrees with {' and '.join(sorted(others))}"
        if not _only_adds(node.left) or not _only_adds(node.right):
            return f"{self._subject(whole)} worked out from other figures"
        if len(left) == 1 and len(right) == 1 and not right[0].sequence:
            return f"{self._subject(whole)} equal to {self._other(whole, right[0])}"
        return self._sum(whole, right)

    def _sum(self, whole: Reference, parts: tuple[Reference, ...]) -> str:
        table = self._table(whole)
        if table is None:
            return ""
        if any(part.sheets != whole.sheets for part in parts):
            return "Class sheets add up to the total sheet"
        if any(part.rows != whole.rows for part in parts):
            row = self._row(table, whole)
            return f"Rows add up to {_quoted(row)}" if row else "Rows add up to the total"
        figure = self._figure(whole)
        return f"Columns add up to {_quoted(figure)}" if figure else "The parts add up to the total"

    def _subject(self, reference: Reference) -> str:
        """What a statement is about, with its verb."""
        figure = self._figure(reference)
        if figure:
            return f"{_quoted(figure)} is"
        return f"Every {self._template(reference)} figure it reads is"

    def _other(self, one: Reference, other: Reference) -> str:
        """The second figure of a comparison, told apart from the first."""
        figure, table = self._figure(other), self._table(other)
        if self._template(one) != self._template(other):
            return f"{_quoted(figure) if figure else 'the figure'} in {self._template(other)}"
        if figure and figure != self._figure(one):
            return _quoted(figure)
        if table is not None and one.rows != other.rows:
            row = self._row(table, other)
            return f"the same column in {_quoted(row)}" if row else "the same column in other rows"
        if one.sheets != other.sheets:
            return "the same figure on another sheet"
        return "the figure beside it"

    def _figure(self, reference: Reference) -> str:
        """What a reference reads: its column's label, or its row's where that names it."""
        table = self._table(reference)
        if table is None:
            return ""
        labels = dict(table.entry_columns)
        code = table.column_code(reference.columns[0]) if len(reference.columns) == 1 else ""
        column, row = _figure_label(labels.get(code, "")), self._row(table, reference)
        if row and (column.lower() in _BLANK_COLUMNS or len(table.columns) <= 3):
            return row
        return column

    @staticmethod
    def _row(table: Table, reference: Reference) -> str:
        if len(reference.rows) != 1:
            return ""
        label = dict(table.rows).get(table.row_code(reference.rows[0]), "")
        return _figure_label(row_section(label)[1])

    def _template(self, reference: Reference) -> str:
        table = self._table(reference)
        return template_code(table.filing_indicator if table else reference.table or "")

    def _table(self, reference: Reference) -> Table | None:
        code = reference.table or self._only
        return self._pack.table(code) if code else None


def _known(indicator: str) -> tuple[str, str] | None:
    found = _CODE.match(indicator)
    if found is None or found[1] not in _CAPITAL_FORMS:
        return None
    return _TEMPLATES.get(f"{found[2]}.{found[3]}")


def _short_sheet(label: str) -> str:
    """A sheet label, its approaches named by their letters: ``(FIRB, slotting)``."""
    return re.sub(
        r"\(([^)]*\bapproach\b[^)]*)\)$",
        lambda found: f"({re.sub(r' and | or ', ', ', found[1].replace(' approach', ''))})",
        sentence(label),
    )


def _own_part(label: str) -> str:
    """The innermost heading, with the one above it where alone it says nothing."""
    parts = label_parts(label)
    if not parts:
        return ""
    if len(parts) > 1 and re.match(r"^(of which|total)\b", parts[-1], re.IGNORECASE):
        return f"{parts[-2]}: {_within(parts[-1])}"
    return parts[-1]


def _figure_label(label: str) -> str:
    """A label as a rule's name quotes it: its own words, short, without the signs around them."""
    parts = [re.sub(_DECORATION, "", part).strip(" :") for part in label_parts(label)]
    parts = [part[:1].upper() + part[1:] for part in parts if part]
    if not parts:
        return ""
    if len(parts) > 1 and re.match(
        r"^\W*(of which|total)\b", label_parts(label)[-1], re.IGNORECASE
    ):
        both = f"{parts[-2]}: {_within(parts[-1])}"
        if len(both) <= _LABEL_LENGTH:
            return both
    return shortened(parts[-1])


def _quoted(label: str) -> str:
    return f"“{label}”"


def _lowered(word: str) -> str:
    core = word.strip("(),:;.[]")
    known = _ACRONYMS.get(core.lower())
    return word.replace(core, known) if known and core else word.lower()


def _within(text: str) -> str:
    """``text`` as it reads mid-sentence: a capital that only started a label is dropped."""
    first = text.split(" ", 1)[0].strip("(),:;")
    if first.lower() in _ACRONYMS or not first[1:].islower():
        return text
    return text[:1].lower() + text[1:]


def _number(node: Node) -> float | None:
    if isinstance(node, Number):
        return node.value
    if isinstance(node, Negate) and isinstance(node.operand, Number):
        return -node.operand.value
    return None


def _factor(node: Node) -> float | None:
    """The number a single figure is multiplied by, where that is all that is done to it."""
    if not isinstance(node, Binary) or node.operator != "*":
        return None
    sides = (_number(node.left), _number(node.right))
    others = (node.right, node.left)
    for number, other in zip(sides, others, strict=True):
        if number is not None and isinstance(other, Reference):
            return number
    return None


def _multiple(factor: float) -> str:
    """``factor`` in front of the figure it multiplies: ``8% of``, ``12.5 times``."""
    if factor == 1:
        return ""
    return f"{factor * 100:.4g}% of" if abs(factor) <= 2 else f"{factor:g} times"


def _written(number: float) -> str:
    """A rule's constant: a share as a percentage, anything else as it is."""
    if 0 < abs(number) < 1:
        return f"{number * 100:.4g}%"
    return f"{number:,.0f}" if float(number).is_integer() else f"{number:g}"


def _only_adds(node: Node) -> bool:
    """Whether ``node`` only adds and subtracts figures."""
    if isinstance(node, Reference | Number):
        return True
    if isinstance(node, Negate):
        return _only_adds(node.operand)
    if isinstance(node, Binary):
        return node.operator in {"+", "-"} and _only_adds(node.left) and _only_adds(node.right)
    if isinstance(node, Call):
        return node.name.lower() in {"sum", "isum", "iabs", "abs"} and all(
            _only_adds(item) for item in node.arguments
        )
    return False
