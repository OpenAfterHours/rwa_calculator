"""
Canonical return — our generated COREP estate, in the supervisor's own coordinates.

Pipeline position:
    COREPTemplateBundle  ->  build_canonical_return
        ->  CanonicalMapping(canonical return, what could not be placed)
        ->  rwa_filer (structure checks, rules, XBRL)

Key responsibilities:
- Choose where an estate is filed (``filing_target``): a Basel 3.1 estate on the
  Bank of England's PRA001 (taxonomy v4.1.1); a CRR estate on the EBA's
  reporting framework 3.0 own-funds module (taxonomy 3.0.1) for its
  consolidation basis — COREP_OF_IND for an individual return, COREP_OF_CON for
  a consolidated or sub-consolidated one. The PRA collected COREP on the EBA's
  3.0 taxonomy from 1 January 2022 until PRA001 replaces it on 1 January 2027.
- Re-address every figure we generate from OUR coordinates (bundle member,
  class-named sheet, row and column reference) to the taxonomy's: the published
  table code, the published sheet (z) code, and the row and column codes — the
  shape ``rwa_filer.model.CanonicalReturn`` holds and a submission is written
  from.
- Decide, for each cell, whether the taxonomy has a place for it, by looking it
  up in the taxonomy pack — never by assuming our template layout matches the
  regulator's.
- Account for EVERY cell that has no place. Nothing is dropped silently: each
  unplaced cell is returned with the reason, so a figure we compute and the
  regulator has no cell for is a visible finding, not a quiet omission.
- File ONE value for a data point that several of our cells show. The taxonomy
  makes some cells of different templates one data point (the SA total is
  OF 02.00 rows 0050 and 0060 and the OF 07.00 Total sheet); each template adds
  the same exposures up in its own order, and two orders of addition are not
  reliably the same float. Where the cells agree to rounding the return carries
  one value; where they do not, both are kept and the structure check refuses
  the return (``STR007``) — a real disagreement is never smoothed over.
- File an exposure-weighted average maturity in the whole units the taxonomy
  types it in. Annex II asks for it in days on OF 08.01 / OF 08.02 column 0250
  (p.111, p.118) and in years on OF 08.03 column 0080 (p.121); PRA001 files
  those cells on ``eba_met:ii163`` and ``eba_met:ii791``, both
  ``xbrli:integerItemType``, so a fraction there is not valid XBRL. The figure
  is rounded to nearest, ties to even, as the Bank's XBRL Filing Manual v1.0.1
  rule 2.18 requires of any rounded fact ("[IEEE-754] 4.3.1 ...
  roundTiesToEven"; an integer is filed with decimals 0). Only the filed fact
  is rounded: the generated templates, the ledger and Pillar 3 keep the exact
  average.

Why a cell can have no place
- ``sheet_coarser_than_published_axis``: several published sheet codes map onto
  ONE of our sheets (our IRB sheets are per exposure class; the published axis
  also splits by approach, and by SME / non-SME). A figure on such a sheet
  cannot be assigned to any single published sheet.
- ``sheet_has_no_published_code``: our sheet key appears in no published code.
- ``open_key_not_a_member``: a per-sheet key (a country, a lending type) that is
  not a member the table's open axis accepts.
- ``open_rows_not_mapped``: the published table has no fixed rows — its rows are
  keyed by a typed dimension — and we do not yet key ours that way.
- ``row_not_in_taxonomy`` / ``column_not_in_taxonomy``: a row or column code the
  published table does not have.
- ``cell_not_reportable``: the row and column both exist, but the taxonomy does
  not accept a figure at their intersection on that sheet (a greyed cell).

A ZERO in a cell the taxonomy has no place for loses nothing — there is nothing
to report there. A NON-ZERO figure with no place is a real gap between what we
generate and what can be filed; ``CanonicalMapping.unplaced_figures`` counts
exactly those, and ``scripts/filing_mapping_report.py`` ratchets it. A required
period source that cannot supply a figure is listed separately in ``missing_sources``.

Where the EBA lays a CRR template out on an OPEN axis and we key it by sheet,
the sheet becomes a member of that axis (``_CRR_AXIS_MEMBERS``): C 08.05 by
exposure class and approach (``eba_dim:EAP``), C 08.06 by specialised-lending
type (``eba_dim:TSL``). C 09 is keyed by country on both sides.

Scope: the Basel 3.1 estate (module PRA001) and the CRR estate (COREP_OF_IND /
COREP_OF_CON). Only numeric cells are mapped; label cells (a PD-band caption,
say) carry no figure.

References:
- Bank of England Banking Taxonomy v4.1.1 (PRA001) — the cells that exist
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON) —
  the cells a CRR return can file
- PRA PS1/26 Annex II — the OF templates this estate generates
- Bank of England XBRL Filing Manual v1.0.1, rule 2.18 — how a rounded fact is
  rounded, and the decimals an integer is filed with
- docs/development/workspace.md — the adapter boundary
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

import polars as pl

from rwa_calc.reporting.filing.bindings import build_template_index
from rwa_filer.model import FACT_SCHEMA, CanonicalReturn
from rwa_filer.release import resolve_release
from rwa_filer.rules.catalogue import FRAMEWORK_BASEL_3_1, FRAMEWORK_CRR
from rwa_filer.validate.evaluate import GEOGRAPHY_TOTAL_SHEET
from rwa_filer.validate.index import SINGLE_SHEET
from rwa_filer.validate.structure import local_name

if TYPE_CHECKING:
    from rwa_calc.reporting.corep.generator import COREPTemplateBundle
    from rwa_filer.model import ReturnHeader
    from rwa_filer.taxonomy.pack import Table, TaxonomyPack
    from rwa_filer.validate.index import SheetCode, TableBinding

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: The reporting module our Basel 3.1 COREP estate is filed under.
FILING_MODULE: Final = "PRA001"
#: The taxonomy release our generated estate is laid out for. The sheet maps,
#: bindings and published-cell declarations are written against this release's
#: coordinates, so it is named rather than left to rwa-filer's default: a later
#: release going live must not move our figures before our layout follows it.
FILING_TAXONOMY: Final = "4.1.1"

#: The taxonomy release our CRR estate is filed on: the EBA's reporting
#: framework 3.0 (the PRA's COR001 own-funds return until PRA001 replaces it on
#: 1 January 2027). Named for the same reason as ``FILING_TAXONOMY``.
CRR_FILING_TAXONOMY: Final = "3.0.1"
#: The EBA 3.0 own-funds module of each consolidation basis
#: (``ReportingBasis`` values). A sub-consolidated return is a consolidated
#: return of the sub-group.
CRR_FILING_MODULES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "individual": "COREP_OF_IND",
        "sub_consolidated": "COREP_OF_CON",
        "consolidated": "COREP_OF_CON",
    }
)

REASON_SHEET_COARSER: Final = "sheet_coarser_than_published_axis"
REASON_SHEET_UNPUBLISHED: Final = "sheet_has_no_published_code"
REASON_OPEN_KEY: Final = "open_key_not_a_member"
REASON_OPEN_ROWS: Final = "open_rows_not_mapped"
REASON_ROW: Final = "row_not_in_taxonomy"
REASON_COLUMN: Final = "column_not_in_taxonomy"
REASON_CELL: Final = "cell_not_reportable"

#: The open-axis member that is the all-geographies total — keyed
#: ``GEOGRAPHY_TOTAL_SHEET`` in our per-country bundles.
_GEOGRAPHY_TOTAL_MEMBER: Final = "x1"

#: Where the EBA lays a CRR template out on an OPEN axis that our generator keys
#: by sheet: the member each sheet is. For a sheet-mapped template the key is the
#: published sheet code the sheet map gives; otherwise it is our sheet key.
#:
#: C 08.05 is filed on ``eba_dim:EAP``, whose seventeen members are the C 08.01
#: sheet axis in the same order and under the same labels: x755 "Total with own
#: estimates of LGD and/or conversion factors" is sheet 0001, through x771
#: "Retail - Other non-SME - with own estimates of LGD or conversion factors",
#: sheet 0017 (EBA dictionary 3.0.1, domain PL).
#:
#: C 08.06 is filed on ``eba_dim:TSL`` (domain TA): x129 project finance, x130
#: "Income-producing real estate and high volatility commercial real estate",
#: x131 object finance, x132 commodities finance. Our CRR IPRE sheet carries
#: HVCRE (``corep/c08_06_cells.py``), so it is the one member x130.
_CRR_AXIS_MEMBERS: Final[Mapping[str, Mapping[str, str]]] = MappingProxyType(
    {
        "c08_05": MappingProxyType({f"{code:04d}": f"x{754 + code}" for code in range(1, 18)}),
        "c08_06": MappingProxyType(
            {
                "project_finance": "x129",
                "ipre": "x130",
                "object_finance": "x131",
                "commodities_finance": "x132",
            }
        ),
    }
)

#: The DPM data type of a yes/no metric.
_TYPE_BOOLEAN: Final = "boolean"

#: The integer metrics that hold an AVERAGE: "Maturity value (days)" and
#: "Maturity value (years)", the exposure-weighted average maturity of OF 08.01 /
#: OF 08.02 c0250 and OF 08.03 c0080. Their fraction is the right figure in a
#: unit the taxonomy makes whole, so it is rounded. Every other integer metric of
#: the pack is a count (or a length of an exit period), where a fraction is a
#: defect that the structure check (``STR006``) must keep refusing — so the
#: rounding is keyed to these two metrics, never to the integer data type.
_WHOLE_UNIT_AVERAGE_METRICS: Final = frozenset({"eba_met:ii163", "eba_met:ii791"})
#: Float dust is snapped at this many decimal places before an average is
#: rounded to its unit, so a tie reached through the order of summation
#: (2.5000000000000004 from two loans at 2.5 years) files as the exact tie.
_TIE_SNAP_DECIMALS: Final = 9

#: Two cells of one data point are the SAME figure when they agree to eleven
#: significant figures — summation-order rounding is of the order of 1e-13 of a
#: total even over a million exposures, and a penny on a 50m figure is 2e-10,
#: so a penny is a disagreement and rounding is not — or when they differ by a
#: millionth of a unit, for a sum that cancels to zero in one order and leaves
#: a residue in another. Anything larger is the two templates disagreeing.
_SAME_FIGURE_RELATIVE: Final = 1e-11
_SAME_FIGURE_ABSOLUTE: Final = 1e-6

#: Frame columns that are labels, not reportable cells.
_LABEL_COLUMNS: Final[frozenset[str]] = frozenset({"row_ref", "row_name", "row_label", "label"})

#: The unplaced-cell table, in column order. ``template`` is OUR bundle member
#: and ``sheet`` OUR sheet key: an unplaced cell has no published address.
UNPLACED_SCHEMA: Final = pl.Schema(
    {
        "template": pl.String,
        "sheet": pl.String,
        "row": pl.String,
        "column": pl.String,
        "value": pl.Float64,
        "reason": pl.String,
    }
)

_LONG_SCHEMA: Final = pl.Schema({"row": pl.String, "column": pl.String, "value": pl.Float64})

#: The columns this adapter fills. ``decimals`` is left to the canonical model's
#: default: the figures are computed, and are stated to the accuracy the filing
#: options choose.
_PLACED_SCHEMA: Final = pl.Schema(
    {name: FACT_SCHEMA[name] for name in FACT_SCHEMA.names() if name != "decimals"}
)


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class CanonicalMapping:
    """Our estate in canonical form, with a full account of what did not fit.

    Attributes:
        canonical: The placed figures, as a canonical return.
        unplaced: Every reported cell the taxonomy has no place for
            (``UNPLACED_SCHEMA``), in OUR coordinates, with the reason.
        perimeter_findings: What stands between the placed figures and the
            firm's signed reporting perimeter and filing decisions.
        perimeter_register: Each filing indicator of the module, whether the
            return has facts for it, and the firm's signed decision.
        taxonomy: The taxonomy release the figures were placed in — the one
            the return must be validated and written against.
    """

    canonical: CanonicalReturn
    unplaced: pl.DataFrame
    perimeter_findings: tuple[str, ...] = ()
    perimeter_register: pl.DataFrame | None = None
    taxonomy: str | None = None

    @property
    def placed_cells(self) -> int:
        """How many of our cells were placed."""
        return self.canonical.facts.height

    @property
    def unplaced_figures(self) -> pl.DataFrame:
        """The unplaced cells that carry a NON-ZERO figure — the real gap."""
        return self.unplaced.filter(pl.col("value") != 0)

    @property
    def missing_sources(self) -> pl.DataFrame:
        """Mandatory return inputs for which no figure can be stated."""
        return self.unplaced.filter(pl.col("value").is_null())

    def unplaced_by_reason(self) -> dict[tuple[str, str], int]:
        """Non-zero unplaced figures per ``(template, reason)``, sorted."""
        counts = (
            self.unplaced_figures.group_by("template", "reason").len().sort("template", "reason")
        )
        return {(template, reason): count for template, reason, count in counts.iter_rows()}


def build_canonical_return(
    corep: COREPTemplateBundle,
    header: ReturnHeader,
    *,
    pack: TaxonomyPack | None = None,
) -> CanonicalMapping:
    """Re-address a generated COREP bundle to the taxonomy's coordinates.

    Args:
        corep: The generated COREP bundle, Basel 3.1 or CRR.
        header: Who is reporting and for which date. Its module must be one the
            bundle's framework is filed under: ``PRA001`` for Basel 3.1;
            ``COREP_OF_IND`` or ``COREP_OF_CON`` for CRR, agreeing with
            ``header.consolidation_basis`` where that is given.
        pack: The taxonomy to place the figures in. Defaults to the module's
            pack in the release the estate is laid out for (``FILING_TAXONOMY``
            for Basel 3.1, ``CRR_FILING_TAXONOMY`` for CRR).

    Returns:
        The canonical return of every figure that has a place, and the table of
        every cell that does not. Never raises for a condition in the data.

    Raises:
        ValueError: ``header.module`` is not a module the bundle's framework is
            filed under, or contradicts the header's consolidation basis.
        ReleaseNotFoundError: no ``pack`` was given and rwa-filer does not
            ship the release.
    """
    target = _target_of(corep.framework, header)
    pack = pack or resolve_release(target.module, target.taxonomy).pack
    index = build_template_index(corep, None, target.framework)
    axis_members = _CRR_AXIS_MEMBERS if target.framework == FRAMEWORK_CRR else {}
    flags = [
        number
        for number, point in enumerate(pack.datapoints)
        if point.metric in pack.metrics and pack.metrics[point.metric].data_type == _TYPE_BOOLEAN
    ]
    averages = [
        number
        for number, point in enumerate(pack.datapoints)
        if point.metric in _WHOLE_UNIT_AVERAGE_METRICS
    ]

    tables_of: dict[str, list[str]] = {}
    for table, binding in index.bindings.items():
        if table in pack.tables:
            tables_of.setdefault(binding.attribute, []).append(table)

    issues: list[str] = []
    placed: list[pl.DataFrame] = []
    unplaced: list[pl.DataFrame] = []
    for template, sheets in index.frames.items():
        tables = tables_of.get(template, [])
        binding = next(b for b in index.bindings.values() if b.attribute == template)
        for sheet_key, frame in sheets.items():
            if template in ("c08_05_ranges", "c08_05_agencies"):
                try:
                    placed.append(_mapped_backtest_facts(frame, sheet_key, pack.tables[tables[0]]))
                except ValueError as exc:
                    issues.append(f"OF 08.05.1: {exc}")
                continue
            figures = _figures(frame)
            if figures.is_empty():
                continue
            if template == "c08_04":
                gap = _movement_gap(figures, template, sheet_key)
                if gap is not None:
                    unplaced.append(gap)
            facts, leftover = _place_sheet(
                figures,
                template=template,
                sheet_key=sheet_key,
                tables=tables,
                binding=binding,
                sheet_map=index.sheet_maps.get(binding.sheet_map or ""),
                pack=pack,
                flags=flags,
                averages=averages,
                members=axis_members.get(template),
            )
            if template == "c34_03":
                currency = _ccr_currency_facts(frame, facts, pack)
                if not currency.is_empty():
                    placed.append(currency)
            placed.append(facts)
            unplaced.append(leftover)

    facts = pl.concat(placed, how="vertical") if placed else _empty_facts()
    facts = _one_value_per_data_point(facts, pack)
    leftover = (
        pl.concat(unplaced, how="vertical") if unplaced else pl.DataFrame(schema=UNPLACED_SCHEMA)
    )
    signed = corep.reporting_evidence
    decisions = None
    unsupported_indicators = set()
    used = {pack.tables[code].filing_indicator for code in facts["table"].unique()}
    declared = sorted(pack.filing_indicators)
    register = pl.DataFrame(
        {"indicator": declared, "has_facts": [code in used for code in declared]}
    )
    if signed is not None and signed.decisions is not None:
        try:
            decisions = signed.indicator_decisions()
        except (ValueError, pl.exceptions.PolarsError) as exc:
            issues.append(f"{target.module}: invalid filing decisions: {exc}")
    if signed is None:
        issues.append(
            f"{target.module}: firm reporting perimeter and signed filing decisions unavailable"
        )
    else:
        if (
            header.reference_date != signed.reference_date
            or header.currency != signed.currency
            or (signed.filing_identifier and header.entity_identifier != signed.filing_identifier)
            or (header.consolidation_basis and header.consolidation_basis != signed.basis)
        ):
            issues.append(
                f"{target.module}: filing header differs from the signed reporting perimeter"
            )
        if not signed.filing_identifier and header.entity_identifier != signed.entity:
            issues.append(
                f"{target.module}: no approved link between internal reporting entity "
                "and filing identifier"
            )
        expected = {table.filing_indicator for table in pack.tables.values()}
        supplied = set(decisions or {})
        if missing := sorted(expected - supplied):
            issues.append("Unsigned filing indicators: " + ", ".join(missing))
        if unknown := sorted(supplied - expected):
            issues.append("Unrecognised filing indicators: " + ", ".join(unknown))
        if decisions is not None and signed.decisions is not None:
            current = signed.decisions.filter(
                pl.lit(signed.reference_date).is_between("effective_from", "effective_to")
            ).unique()
            register = register.join(
                current, on="indicator", how="full", coalesce=True, validate="1:1"
            )
        signed_nils = (
            set(register.filter(pl.col("nil_return").fill_null(False))["indicator"])
            if "nil_return" in register.columns
            else set()
        )
        substantive = {
            pack.tables[code].filing_indicator
            for code in facts.filter(
                (pl.col("value").fill_null(0) != 0) | (pl.col("text_value").fill_null("") != "")
            )
            .get_column("table")
            .unique()
        }
        for code, filed in (decisions or {}).items():
            if code in signed_nils:
                if code in substantive:
                    unsupported_indicators.add(code)
                    issues.append(
                        f"{code}: signed nil return conflicts with reported nonzero or nonblank facts"
                    )
            elif filed != (code in used):
                if filed:
                    unsupported_indicators.add(code)
                issues.append(
                    f"{code}: approved filing decision {filed} conflicts with available facts"
                )
        issues.extend(
            message
            for message in corep.errors
            if message.startswith(("OF 02:", "OF 08.05", "OF 09:"))
        )
    mapping = CanonicalMapping(
        canonical=CanonicalReturn.from_frame(
            header,
            facts,
            indicators=None
            if decisions is None
            else {
                code: filed
                for code, filed in decisions.items()
                if code not in unsupported_indicators
            },
        ),
        perimeter_findings=tuple(issues),
        perimeter_register=register
        if "filed" in register.columns
        else register.with_columns(pl.lit(None, pl.Boolean).alias("filed")),
        unplaced=leftover.sort("template", "sheet", "row", "column"),
        taxonomy=pack.info.version,
    )
    logger.info(
        "canonical return (%s %s): %d cells placed, %d unplaced (%d non-zero)",
        pack.info.module,
        pack.info.version,
        mapping.placed_cells,
        mapping.unplaced.height,
        mapping.unplaced_figures.height,
    )
    return mapping


@dataclass(frozen=True)
class FilingTarget:
    """Where an estate is filed: its framework, reporting module and taxonomy release.

    Attributes:
        framework: ``"BASEL_3_1"`` or ``"CRR"``.
        module: The reporting module (``PRA001``, ``COREP_OF_IND``, ``COREP_OF_CON``).
        taxonomy: The taxonomy release the estate is laid out for.
    """

    framework: str
    module: str
    taxonomy: str


def filing_target(framework: str, basis: str | None = None) -> FilingTarget:
    """The module and taxonomy release an estate of ``framework`` is filed on.

    A Basel 3.1 return is PRA001 on the Bank of England's taxonomy v4.1.1,
    whatever its consolidation basis. A CRR return is filed on the EBA's
    reporting framework 3.0 own-funds module of its basis: COREP_OF_IND for an
    individual return, COREP_OF_CON for a consolidated or sub-consolidated one.

    Args:
        framework: ``"BASEL_3_1"`` or ``"CRR"``.
        basis: The consolidation basis, a ``ReportingBasis`` value. Required
            for CRR, where it chooses the module.

    Returns:
        The ``FilingTarget``.

    Raises:
        ValueError: the framework has no return here, or a CRR basis is
            missing or unknown.
    """
    if framework == FRAMEWORK_BASEL_3_1:
        return FilingTarget(framework, FILING_MODULE, FILING_TAXONOMY)
    if framework != FRAMEWORK_CRR:
        raise ValueError(f"No COREP return is filed for framework {framework!r}")
    if basis is None:
        raise ValueError(
            "A CRR return is filed on COREP_OF_IND or COREP_OF_CON: say whether it is "
            "individual or consolidated"
        )
    module = CRR_FILING_MODULES.get(str(basis))
    if module is None:
        raise ValueError(
            f"Unknown consolidation basis {basis!r}: expected one of "
            f"{', '.join(CRR_FILING_MODULES)}"
        )
    return FilingTarget(framework, module, CRR_FILING_TAXONOMY)


# =============================================================================
# Private helpers
# =============================================================================


def _target_of(framework: str, header: ReturnHeader) -> FilingTarget:
    """The filing target a header names for a bundle of ``framework``; refuse a mismatch."""
    module = header.module.upper()
    if framework == FRAMEWORK_CRR:
        modules = sorted(set(CRR_FILING_MODULES.values()))
        if module not in modules:
            raise ValueError(
                f"The CRR COREP estate is filed under {' or '.join(modules)}, not {header.module!r}"
            )
        basis = header.consolidation_basis
        expected = CRR_FILING_MODULES.get(basis) if basis is not None else None
        if expected is not None and expected != module:
            raise ValueError(f"A {basis} return is filed under {expected}, not {module}")
        return FilingTarget(framework, module, CRR_FILING_TAXONOMY)
    target = filing_target(framework)
    if module != target.module:
        raise ValueError(
            f"The Basel 3.1 COREP estate is filed under {target.module}, not {header.module!r}"
        )
    return target


def _mapped_backtest_facts(frame: pl.DataFrame, sheet_key: str, table: Table) -> pl.DataFrame:
    """The typed PD-range key and, in the second variant, a separate ECAI Z member."""
    from rwa_calc.reporting.corep.irb_sheets import B31_SHEET_KEYS

    key, _, agency = sheet_key.partition("|")
    sheet = next((code for code, name in B31_SHEET_KEYS.items() if name == key), None)
    if sheet not in table.sheet_codes or (agency and not _accepts(table, agency)):
        raise ValueError(f"{table.code}: invalid class or ECAI member {sheet_key}")
    facts = []
    for number, record in enumerate(frame.sort("0005").iter_rows(named=True), 1):
        for col in dict.fromkeys((*table.key_codes, *table.column_codes)):
            value = record.get(col)
            if value is None:
                continue
            facts.append(
                {
                    "table": table.code,
                    "sheet": sheet,
                    "open_key": agency or None,
                    "row": str(number),
                    "column": col,
                    "value": None if isinstance(value, str) else value,
                    "text_value": value if isinstance(value, str) else None,
                }
            )
    return pl.from_dicts(facts, schema=_PLACED_SCHEMA)


def _ccr_currency_facts(
    frame: pl.DataFrame, numeric: pl.DataFrame, pack: TaxonomyPack
) -> pl.DataFrame:
    """Place ISO currency codes in the ranked SA-CCR rows as taxonomy enumeration members."""
    columns = [c for c in ("0010", "0020") if frame.schema.get(c) == pl.String]
    if not columns:
        return _empty_facts()
    text = (
        frame.select(pl.col("row_ref").alias("row"), *columns)
        .unpivot(index="row", variable_name="column", value_name="currency")
        .drop_nulls("currency")
    )
    if text.is_empty():
        return _empty_facts()
    locations = numeric.select("table", "sheet").unique()
    if locations.height != 1:
        raise ValueError("C 34.03 currency ranks have no unique published sheet")
    table, sheet = locations.row(0)
    cells = pack.cells.filter((pl.col("table") == table) & (pl.col("sheet") == sheet)).select(
        "row", "column", "datapoint"
    )
    located = text.join(cells, on=["row", "column"], how="left")
    if located["datapoint"].null_count():
        raise ValueError("A C 34.03 currency rank is outside the published template cells")
    # The reporting pack's enumeration validator checks the qualified member.
    return located.select(
        pl.lit(table).alias("table"),
        pl.lit(sheet).alias("sheet"),
        pl.lit(None, pl.String).alias("open_key"),
        "row",
        "column",
        pl.lit(None, pl.Float64).alias("value"),
        pl.concat_str(pl.lit("eba_CU:"), "currency").alias("text_value"),
    )


def _movement_gap(figures: pl.DataFrame, template: str, sheet_key: str) -> pl.DataFrame | None:
    """Identify a missing stock, unsupported net-zero period, or unreconciled movement."""
    values = dict(figures.filter(pl.col("column") == "0010").select("row", "value").iter_rows())
    opening, closing = values.pop("0010", None), values.pop("0090", None)
    value = None
    if opening is None:
        row, reason = "0010", "missing_irb_opening_balance"
    elif closing is None:
        row, reason = "0090", "missing_irb_closing_balance"
    else:
        residual = closing - opening - sum(values.values())
        if abs(residual) > 0.01:
            row, reason, value = "movement_reconciliation", "unattributed_irb_movement", residual
        elif not values:
            row, reason = "movement_reconciliation", "missing_irb_movement_ledger"
        else:
            return None
    gap = pl.DataFrame({"row": [row], "column": ["0010"], "value": [value]})
    return _unplaced(gap, template, sheet_key, pl.lit(reason))


def _figures(frame: pl.DataFrame) -> pl.DataFrame:
    """One template frame as long ``(row, column, value)`` rows of reported figures.

    Only numeric columns are read, and only cells that carry a value: a null
    cell reports nothing, and a non-finite one is not a reportable figure.
    """
    if "row_ref" not in frame.columns:
        return pl.DataFrame(schema=_LONG_SCHEMA)
    numeric = [
        name
        for name in frame.columns
        if name not in _LABEL_COLUMNS and frame.schema[name].is_numeric()
    ]
    if not numeric:
        return pl.DataFrame(schema=_LONG_SCHEMA)
    return (
        frame.select(pl.col("row_ref").cast(pl.String).alias("row"), *numeric)
        .unpivot(index="row", on=numeric, variable_name="column", value_name="value")
        .cast(_LONG_SCHEMA)
        .filter(pl.col("value").is_finite())
    )


def _place_sheet(
    figures: pl.DataFrame,
    *,
    template: str,
    sheet_key: str,
    tables: list[str],
    binding: TableBinding,
    sheet_map: Mapping[str, SheetCode] | None,
    pack: TaxonomyPack,
    flags: list[int],
    averages: list[int],
    members: Mapping[str, str] | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Place one of our sheets' figures; return ``(facts, unplaced)``.

    ``members`` is set where the published table files our sheets on an OPEN
    axis (``_CRR_AXIS_MEMBERS``): the sheet's published code, or our own key
    for a template with no sheet map, names the member it is filed under.

    ``flags`` are the data points whose metric is a boolean. Our frames are
    numeric throughout and carry a yes/no cell as 1 / 0; the taxonomy takes it
    as ``true`` / ``false``. Any other number in such a cell is left as it is,
    for the structure check to report.

    ``averages`` are the data points of an averaged maturity
    (``_WHOLE_UNIT_AVERAGE_METRICS``), filed in whole days or years. Unlike a
    flag, EVERY value of theirs is converted: a 0.5 in a yes/no cell is wrong,
    whereas 912.5 days is the right average and only its unit is fixed by the
    taxonomy. It is snapped (``_TIE_SNAP_DECIMALS``) and then rounded to nearest
    with ties to even (Filing Manual rule 2.18).
    """

    def none_placed(reason: str) -> tuple[pl.DataFrame, pl.DataFrame]:
        return _empty_facts(), _unplaced(figures, template, sheet_key, pl.lit(reason))

    if not tables:
        return none_placed(REASON_SHEET_UNPUBLISHED)

    sheet_code: str | None = None
    open_key: str | None = None
    if sheet_key != SINGLE_SHEET:
        if sheet_map is not None:
            codes = [code for code, entry in sheet_map.items() if sheet_key in entry.bundle_keys]
            if not codes:
                return none_placed(REASON_SHEET_UNPUBLISHED)
            if len(codes) > 1:
                return none_placed(REASON_SHEET_COARSER)
            sheet_code = codes[0]
            if members is not None:
                open_key, sheet_code = members.get(sheet_code), None
                if open_key is None:
                    return none_placed(REASON_SHEET_UNPUBLISHED)
        elif binding.per_sheet:
            open_key = (
                _GEOGRAPHY_TOTAL_MEMBER
                if sheet_key == GEOGRAPHY_TOTAL_SHEET
                else (members or {}).get(sheet_key, sheet_key)
            )

    candidates = [pack.tables[table] for table in tables]
    typed_grade = (
        template == "c08_02"
        and len(candidates) == 1
        and any(
            key.code == "0005" and key.dimension == "eba_dim:OGR" for key in candidates[0].open_keys
        )
    )
    if typed_grade:
        key_value = pl.col("value")
        keys = (
            figures.filter(
                (pl.col("column") == "0005")
                & key_value.is_finite()
                & (key_value >= 1)
                & (key_value == key_value.floor())
            )
            .filter(key_value.is_unique() & pl.col("row").is_unique())
            .select("row", key_value.cast(pl.Int64, strict=False).cast(pl.String).alias("_grade"))
            .drop_nulls("_grade")
        )
        unidentified = figures.join(keys, on="row", how="anti")
        figures = figures.join(keys, on="row").drop("row").rename({"_grade": "row"})
    if not typed_grade and all(table.open_rows for table in candidates):
        return none_placed(REASON_OPEN_ROWS)
    if open_key is not None and not any(_accepts(table, open_key) for table in candidates):
        return none_placed(REASON_OPEN_KEY)

    closed = [table.code for table in candidates if typed_grade or not table.open_rows]
    cells = pack.cells.filter(pl.col("table").is_in(closed)).select(
        "table", "row", "column", "sheet", "datapoint"
    )
    if typed_grade:
        # Open-row data points in the pack have a wildcard row. The key itself
        # is a pseudo-cell which the writer uses for the XBRL typed dimension.
        cells = cells.drop("row")
        grade_cell = pl.DataFrame(
            {
                "table": [candidates[0].code],
                "column": ["0005"],
                "sheet": [sheet_code],
                "datapoint": [None],
            },
            schema=cells.schema,
        )
        cells = pl.concat([cells, grade_cell]).join(figures.select("row").unique(), how="cross")
    joined = figures.with_columns(pl.lit(sheet_code, pl.String).alias("sheet")).join(
        cells, on=["row", "column", "sheet"], how="left", nulls_equal=True
    )
    is_flag = pl.col("datapoint").is_in(flags) & pl.col("value").is_in([0.0, 1.0])
    whole_unit = (
        pl.col("value").round(_TIE_SNAP_DECIMALS, mode="half_to_even").round(0, mode="half_to_even")
    )
    facts = joined.filter(pl.col("table").is_not_null()).select(
        "table",
        "sheet",
        pl.lit(open_key, pl.String).alias("open_key"),
        "row",
        "column",
        pl.when(is_flag)
        .then(None)
        .when(pl.col("datapoint").is_in(averages))
        .then(whole_unit)
        .otherwise(pl.col("value"))
        .alias("value"),
        # A flag is exactly 0 or 1 here, so its boolean reads "false" or "true".
        pl.when(is_flag)
        .then(pl.col("value").cast(pl.Boolean).cast(pl.String))
        .otherwise(None)
        .alias("text_value"),
    )
    known_rows = cells["row"].unique().to_list()
    known_columns = cells["column"].unique().to_list()
    reason = (
        pl.when(~pl.col("row").is_in(known_rows))
        .then(pl.lit(REASON_ROW))
        .when(~pl.col("column").is_in(known_columns))
        .then(pl.lit(REASON_COLUMN))
        .otherwise(pl.lit(REASON_CELL))
    )
    leftover = _unplaced(joined.filter(pl.col("table").is_null()), template, sheet_key, reason)
    if typed_grade:
        leftover = pl.concat(
            [
                leftover,
                _unplaced(
                    unidentified, template, sheet_key, pl.lit("missing_internal_grade_or_pd")
                ),
            ]
        )
    return facts, leftover


def _one_value_per_data_point(facts: pl.DataFrame, pack: TaxonomyPack) -> pl.DataFrame:
    """Give the cells of one data point one value, where they agree to rounding.

    One data point shown in several cells is one fact in the submission. Each
    cell is its own template's sum, so the values can differ in the last binary
    place; the fact takes the value of the first cell in table, sheet, row,
    column order, and every cell of the data point then carries it.

    ONLY rounding is reconciled (``_SAME_FIGURE_RELATIVE`` /
    ``_SAME_FIGURE_ABSOLUTE``). Cells further apart than that are left exactly
    as generated, so ``rwa_filer``'s structure check still sees two values and
    refuses the return.

    Open-row tables are left alone, as the structure check leaves them: their
    rows share a template cell and are told apart by their key.
    """
    open_tables = [code for code, table in pack.tables.items() if table.open_rows]
    keyed = facts.join(
        pack.cells.select("table", "sheet", "row", "column", "datapoint"),
        on=["table", "sheet", "row", "column"],
        how="left",
        nulls_equal=True,
        maintain_order="left",
    )
    shown_twice = (
        pl.col("datapoint").is_not_null()
        & pl.col("value").is_not_null()
        & ~pl.col("table").is_in(open_tables)
    )
    spread = pl.col("_high") - pl.col("_low")
    allowed = pl.max_horizontal(
        pl.lit(_SAME_FIGURE_ABSOLUTE),
        _SAME_FIGURE_RELATIVE * pl.max_horizontal(pl.col("_low").abs(), pl.col("_high").abs()),
    )
    agreeing = (
        keyed.filter(shown_twice)
        .sort("table", "sheet", "row", "column", nulls_last=False)
        .group_by("datapoint", "open_key", maintain_order=True)
        .agg(
            pl.col("value").first().alias("_filed"),
            pl.col("value").min().alias("_low"),
            pl.col("value").max().alias("_high"),
        )
        .filter((spread > 0) & (spread <= allowed))
        .select("datapoint", "open_key", "_filed")
    )
    if agreeing.is_empty():
        return facts
    logger.info(
        "canonical return: %d data point(s) shown in more than one cell agreed to rounding "
        "and are filed with one value",
        agreeing.height,
    )
    return (
        keyed.join(
            agreeing,
            on=["datapoint", "open_key"],
            how="left",
            nulls_equal=True,
            maintain_order="left",
        )
        .with_columns(
            pl.when(shown_twice & pl.col("_filed").is_not_null())
            .then(pl.col("_filed"))
            .otherwise(pl.col("value"))
            .alias("value")
        )
        .select(facts.columns)
    )


def _accepts(table: Table, open_key: str) -> bool:
    """Whether a table's open axis accepts ``open_key`` as a member."""
    axis = table.open_axis
    return axis is not None and any(local_name(member) == open_key for member in axis.members)


def _unplaced(
    figures: pl.DataFrame, template: str, sheet_key: str, reason: pl.Expr
) -> pl.DataFrame:
    """Figures that found no place, in OUR coordinates, with the reason."""
    return figures.select(
        pl.lit(template).alias("template"),
        pl.lit(None if sheet_key == SINGLE_SHEET else sheet_key, pl.String).alias("sheet"),
        "row",
        "column",
        "value",
        reason.alias("reason"),
    ).cast(UNPLACED_SCHEMA)


def _empty_facts() -> pl.DataFrame:
    """An empty fact frame, in the columns this adapter fills."""
    return pl.DataFrame(schema=_PLACED_SCHEMA)
