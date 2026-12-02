"""
Pillar III Disclosure Template Definitions.

Template structure constants for 13 credit risk disclosure templates under
CRR Part 8 / Disclosure (CRR) Part. CRR templates use UK prefix;
Basel 3.1 templates use UKB prefix.

Templates:
    OV1    Overview of risk-weighted exposure amounts (Art. 438(d))
    CR4    SA exposure and CRM effects (Art. 444(e), 453(g-i))
    CR5    SA risk weight allocation (Art. 444(e))
    CR6    IRB exposures by exposure class and PD range (Art. 452(g))
    CR6-A  Scope of IRB and SA use (Art. 452(b))
    CR7    Credit derivatives effect on RWEA (Art. 453(j))
    CR7-A  Extent of CRM techniques for IRB (Art. 453(g))
    CR8    RWEA flow statements for IRB (Art. 438(h))
    CR9    IRB PD back-testing per exposure class (Art. 452(h)) — Basel 3.1 only
    CR9.1  IRB PD back-testing for ECAI mapping (Art. 180(1)(f)) — Basel 3.1 only
    CR10   Slotting approach exposures (Art. 438(e))
    CMS1   Output floor comparison by risk type (Art. 456(1)(a)) — Basel 3.1 only
    CMS2   Output floor comparison by asset class (Art. 456(1)(b)) — Basel 3.1 only

References:
    CRR Part 8 (Art. 438, 444, 452, 453)
    PRA PS1/26 Disclosure (CRR) Part, Art. 456, Art. 2a
    PRA PS1/26 Annex XIX (UKB CR4/CR5 published layouts), Annex XX (their instructions)
    PRA PS1/26 Annex XXII (CR9/CR9.1 back-testing instructions)
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Structural dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class P3Column:
    """A Pillar III template column definition."""

    ref: str
    name: str
    group: str = ""


@dataclass(frozen=True)
class P3Row:
    """A Pillar III template row definition.

    ``re_split_roles`` (Basel 3.1 CR5 only) tags a row whose membership also
    includes RE 55%-LTV split legs carrying a matching ``re_split_role`` value
    ("secured" / "residual"). The parent RE row uses both roles to reconcile to
    the un-split exposure; the 9f/9g "of which" sub-rows each select one role.
    """

    ref: str
    name: str
    exposure_classes: tuple[str, ...] = ()
    is_total: bool = False
    re_split_roles: tuple[str, ...] = ()


@dataclass(frozen=True)
class CR9ClassSpec:
    """Predicate descriptor for one CR9 column-`a` leaf class.

    Plain-data discriminator carrier — no Polars expressions live here (this
    module must stay import-clean). The generator resolves the descriptor into
    a ``pl.Expr`` over the results frame.

    Fields:
        exposure_classes: pipeline ``exposure_class`` values that match this leaf.
        is_sme: when set, require ``is_sme`` to equal this value (retail splits).
        property_type: when set, require ``property_type`` to equal this value
            (retail mortgage RRE/CRE split: "residential" / "commercial").
        financial_large: when set, require the financial/large-corporate flag
            (``cp_is_financial_sector_entity``) to equal this value (F-IRB only).
    """

    exposure_classes: tuple[str, ...]
    is_sme: bool | None = None
    property_type: str | None = None
    financial_large: bool | None = None


# ---------------------------------------------------------------------------
# Shared label / group constants (DRY — referenced by multiple templates)
# ---------------------------------------------------------------------------

# --- Exposure-class display labels ---
_LBL_CENTRAL_GOVT = "Central governments or central banks"
_LBL_RETAIL_RE_MORTGAGE = "Retail — Secured by immovable property"
_LBL_RETAIL_QRRE = "Retail — Qualifying revolving"
_LBL_RETAIL_OTHER = "Retail — Other"
_LBL_CORP_SPECIALISED_LENDING = "Corporates — Specialised lending"
_LBL_ROW_CORPORATES_INDENTED = "  Corporates"

# --- Common row labels ---
_LBL_CREDIT_RISK_EX_CCR = "Credit risk (excluding CCR)"

# --- Common column labels ---
_LBL_COL_RWEA_DENSITY = "RWEA density"
_LBL_COL_PD_RANGE = "PD range"
_LBL_COL_ONBS_EXPOSURES = "On-BS exposures"
_LBL_COL_EXP_VALUE_POST_CCF_CRM = "Exposure value post CCF and CRM"
_LBL_COL_EXPECTED_LOSS = "Expected loss amount"
_LBL_COL_EW_AVG_PD_POST_FLOOR = "Exposure-weighted average PD (%) — post input floor"

# --- Common group labels ---
_GRP_RISK_WEIGHT = "Risk weight"
_GRP_EXPOSURE_BREAKDOWN = "Exposure breakdown"
_GRP_FUNDED_CP = "Funded credit protection"


# ---------------------------------------------------------------------------
# SA exposure class -> pipeline value mapping (used by CR4, CR5)
# ---------------------------------------------------------------------------

SA_DISCLOSURE_CLASSES: list[tuple[str, str, tuple[str, ...]]] = [
    ("1", _LBL_CENTRAL_GOVT, ("central_govt_central_bank",)),
    ("2", "Regional governments or local authorities", ("rgla",)),
    ("3", "Public sector entities", ("pse",)),
    ("4", "Multilateral development banks", ("mdb",)),
    ("5", "International organisations", ("international_organisation",)),
    ("6", "Institutions", ("institution",)),
    ("7", "Corporates", ("corporate", "corporate_sme")),
    ("8", "Retail", ("retail_other", "retail_qrre")),
    # Art. 112(1)(i) is defined by the security, not the counterparty, so this
    # row carries the commercial and splitter-emitted residential legs too —
    # without them CR4 row 7 sheds a reclassified exposure that row 9 never
    # picks up, and the Total row stops footing.
    (
        "9",
        "Secured by mortgages on immovable property",
        ("retail_mortgage", "residential_mortgage", "commercial_mortgage"),
    ),
    ("10", "Exposures in default", ("defaulted",)),
    ("11", "Items associated with particularly high risk", ()),
    ("12", "Covered bonds", ("covered_bond",)),
    ("13", "Short-term claims on institutions and corporates", ()),
    # Art. 112(1)(o). Disjoint from row 15: (o) and (p) are told apart by the
    # article supplying the risk weight (Arts. 132-132C vs Art. 133), so a CIU
    # leaves row 15 when it becomes its own class rather than double-counting.
    ("14", "Collective investment undertakings", ("ciu",)),
    ("15", "Equity", ("equity",)),
    ("16", "Other items", ("other",)),
]

# IRB exposure class display names (used by CR6, CR6-A, CR7-A)
IRB_EXPOSURE_CLASSES: dict[str, str] = {
    "central_govt_central_bank": _LBL_CENTRAL_GOVT,
    "institution": "Institutions",
    "corporate": "Corporates",
    "corporate_sme": "Corporates — SME",
    "specialised_lending": "Specialised lending",
    "retail_mortgage": _LBL_RETAIL_RE_MORTGAGE,
    "retail_qrre": _LBL_RETAIL_QRRE,
    "retail_other": _LBL_RETAIL_OTHER,
}

# ---------------------------------------------------------------------------
# OV1 — Overview of Risk-Weighted Exposure Amounts (Art. 438(d))
# ---------------------------------------------------------------------------

OV1_COLUMNS: list[P3Column] = [
    P3Column("a", "RWEAs (T)"),
    P3Column("b", "RWEAs (T-1)"),
    P3Column("c", "Total own funds requirements"),
]

# The CCR block (rows 6 / 7 / 8 / UK 8a / 9), carried by BOTH regimes — the UKB
# OV1 has the identical block. Row 1 is "Credit risk (EXCLUDING CCR)" and its
# instructions are explicit: "RWEAs ... for CCR are excluded and disclosed in rows
# 6 and 16 of this template", so the block is where the CCR charge lands. Rows
# 7 / 8 / UK 8a / 9 are the "of which" rows of row 6 and PARTITION it — row 9 is
# defined as the explicit residual ("CCR RWEAs ... that are not disclosed under
# rows 7, 8 and UK 8a"). ``UK8a`` takes the row list's own existing convention for
# a UK-specific insert (``UK4a``): a bare token, no space.
#
# Placed immediately after row 5 (the last "of which" of row 1) — the block's
# regulatory position in the fixed-format template (CCR rows precede the equity
# rows 11-14, per the UKB OV1 layout in PS1/26 Annex II).
#
# Row 10 (CVA) is deliberately NOT added: the engine's BA-CVA charge is not a
# per-leg ``rwa_final``, so there is nothing to bind (recorded gap,
# docs/plans/c07-ccr-derivatives.md §4 D1).
_OV1_CCR_ROWS: list[P3Row] = [
    P3Row("6", "Counterparty credit risk - CCR"),
    P3Row("7", "CCR - Of which the standardised approach"),
    P3Row("8", "CCR - Of which internal model method (IMM)"),
    P3Row("UK8a", "CCR - Of which exposures to a central counterparty (CCP)"),
    P3Row("9", "CCR - Of which other CCR"),
]

CRR_OV1_ROWS: list[P3Row] = [
    P3Row("1", _LBL_CREDIT_RISK_EX_CCR),
    P3Row("2", "Of which: standardised approach"),
    P3Row("3", "Of which: foundation IRB approach"),
    P3Row("4", "Of which: slotting approach"),
    P3Row("UK4a", "Of which: equities under simple risk-weighted approach"),
    P3Row("5", "Of which: advanced IRB approach"),
    *_OV1_CCR_ROWS,
    P3Row("24", "Amounts below deduction thresholds (250% RW)"),
    P3Row("29", "Total", is_total=True),
]

# The UKB OV1 row set (PS1/26 Annex II, "Template UKB OV1 — Overview of
# risk-weighted exposure amounts. Fixed format"). The only output-floor lines
# the fixed template carries are row 26 (output floor multiplier, Art. 92(5))
# and row 27 (output floor adjustment, Art. 92); rows 25 and 28 are "Empty set
# in the UK". The pre-floor RWEA line and the pre-floor capital-ratio lines that
# earlier versions grafted here as refs 4a / 5a-7b do NOT belong to OV1 — they
# are UKB KM1 rows (KM1 4a "Total RWEAs (pre-floor)", KM1 5b/6b/7b the pre-floor
# CET1/Tier1/Total ratios); this calculator does not produce KM1. Removed in the
# R16 rectification (docs/appendix/changelog.md; PS1/26 Annex II pp. 1-9).
B31_OV1_ROWS: list[P3Row] = [
    P3Row("1", _LBL_CREDIT_RISK_EX_CCR),
    P3Row("2", "Of which: standardised approach"),
    P3Row("3", "Of which: foundation IRB approach"),
    P3Row("4", "Of which: slotting approach"),
    P3Row("5", "Of which: advanced IRB approach"),
    *_OV1_CCR_ROWS,
    P3Row("11", "Equity positions under IRB Transitional Approach"),
    P3Row("12", "Equity investments in funds — look-through approach"),
    P3Row("13", "Equity investments in funds — mandate-based approach"),
    P3Row("14", "Equity investments in funds — fall-back approach"),
    P3Row("24", "Amounts below deduction thresholds (250% RW)"),
    P3Row("26", "Output floor multiplier"),
    P3Row("27", "Output floor adjustment"),
    P3Row("29", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# CR4 — SA Exposure and CRM Effects (Art. 444(e), 453(g-i))
# ---------------------------------------------------------------------------

CRR_CR4_COLUMNS: list[P3Column] = [
    P3Column("a", "On-BS exposures before CCF and CRM", "Exposures before CCF and CRM"),
    P3Column("b", "Off-BS exposures before CCF and CRM", "Exposures before CCF and CRM"),
    P3Column("c", "On-BS amount post CCF and post CRM", "Exposures post CCF and CRM"),
    P3Column("d", "Off-BS amount post CCF and post CRM", "Exposures post CCF and CRM"),
    P3Column("e", "RWEAs"),
    P3Column("f", _LBL_COL_RWEA_DENSITY),
]

B31_CR4_COLUMNS: list[P3Column] = [
    P3Column("a", "On-BS exposures before CF and CRM", "Exposures before CF and CRM"),
    P3Column("b", "Off-BS exposures before CF and CRM", "Exposures before CF and CRM"),
    P3Column("c", "On-BS amount post CF and post CRM", "Exposures post CF and CRM"),
    P3Column("d", "Off-BS amount post CF and post CRM", "Exposures post CF and CRM"),
    P3Column("e", "RWEAs"),
    P3Column("f", _LBL_COL_RWEA_DENSITY),
]

CRR_CR4_ROWS: list[P3Row] = [
    P3Row(ref, name, classes) for ref, name, classes in SA_DISCLOSURE_CLASSES
] + [P3Row("17", "Total", is_total=True)]

B31_CR4_ROWS: list[P3Row] = []
for _ref, _name, _classes in SA_DISCLOSURE_CLASSES:
    B31_CR4_ROWS.append(P3Row(_ref, _name, _classes))
    # Add Basel 3.1 sub-rows after specific exposure classes
    if _ref == "7":
        B31_CR4_ROWS.append(
            P3Row("7a", "  Of which: specialised lending", ("specialised_lending",))
        )
    elif _ref == "9":
        B31_CR4_ROWS.extend(
            [
                P3Row("9a", "  Residential RE — not income dependent"),
                P3Row("9b", "  Residential RE — income dependent"),
                P3Row("9c", "  Commercial RE — not income dependent"),
                P3Row("9d", "  Commercial RE — income dependent"),
                P3Row("9e", "  Land acquisition, development and construction"),
            ]
        )
B31_CR4_ROWS.append(P3Row("17", "Total", is_total=True))


# ---------------------------------------------------------------------------
# CR5 — SA Risk Weight Allocation (Art. 444(e))
# ---------------------------------------------------------------------------
#
# Every CR5 column carries the letter its published template gives it, written
# out beside its weight rather than computed from a position: the Basel 3.1
# template skips a letter, so a positional letter is wrong from that point on.
# A band is (published column ref, risk weight, label).

# UK CR5 (CRR Annex XX, docs/assets/crr-annex-xx-instructions-regarding-disclosure.PDF
# page index 3): columns "a - o Risk weight" (fourteen named weights a-n plus the
# Other column o), then "p Total" and "q Of which unrated".
_CRR_CR5_BANDS: tuple[tuple[str, float, str], ...] = (
    ("a", 0.00, "0%"),
    ("b", 0.02, "2%"),
    ("c", 0.04, "4%"),
    ("d", 0.10, "10%"),
    ("e", 0.20, "20%"),
    ("f", 0.35, "35%"),
    ("g", 0.50, "50%"),
    ("h", 0.70, "70%"),
    ("i", 0.75, "75%"),
    ("j", 1.00, "100%"),
    ("k", 1.50, "150%"),
    ("l", 2.50, "250%"),
    ("m", 3.70, "370%"),
    ("n", 12.50, "1250%"),
)
_CRR_CR5_TRAILING_REFS: tuple[str, str, str] = ("o", "p", "q")

# UKB CR5 (PS1/26 Annex XIX, sheet 'UKB CR5', rows 11-12 of the published workbook,
# fetched by scripts/download_docs.py as
# docs/assets/ps1-26-annex-xix-credit-risk-sa-disclosure-templates.xlsx and linked
# from docs/assets/ps126app1.pdf para 6.50; Annex XX gives the column ranges
# "a - ac Risk weight", "ad Total", "ae Of which unrated"). The risk-weight block is
# 27 named weights plus "Others" at ac, and the template does NOT use the letter z:
# 250% is y and 400% is aa. No PS1/26 rule assigns 300%, so there is no 300% column;
# a leg at a weight the template does not name is reported in "Others" (ac).
_B31_CR5_BANDS: tuple[tuple[str, float, str], ...] = (
    ("a", 0.00, "0%"),
    ("b", 0.02, "2%"),
    ("c", 0.04, "4%"),
    ("d", 0.10, "10%"),
    ("e", 0.15, "15%"),
    ("f", 0.20, "20%"),
    ("g", 0.25, "25%"),
    ("h", 0.30, "30%"),
    ("i", 0.35, "35%"),
    ("j", 0.40, "40%"),
    ("k", 0.45, "45%"),
    ("l", 0.50, "50%"),
    ("m", 0.60, "60%"),
    ("n", 0.65, "65%"),
    ("o", 0.70, "70%"),
    ("p", 0.75, "75%"),
    ("q", 0.80, "80%"),
    ("r", 0.85, "85%"),
    ("s", 1.00, "100%"),
    ("t", 1.05, "105%"),
    ("u", 1.10, "110%"),
    ("v", 1.30, "130%"),
    ("w", 1.35, "135%"),
    ("x", 1.50, "150%"),
    ("y", 2.50, "250%"),
    # z: not a column of the published template.
    ("aa", 4.00, "400%"),
    ("ab", 12.50, "1250%"),
)
_B31_CR5_TRAILING_REFS: tuple[str, str, str] = ("ac", "ad", "ae")

CRR_CR5_RISK_WEIGHTS: list[tuple[float, str]] = [
    (rate, label) for _ref, rate, label in _CRR_CR5_BANDS
]
B31_CR5_RISK_WEIGHTS: list[tuple[float, str]] = [
    (rate, label) for _ref, rate, label in _B31_CR5_BANDS
]


def _build_cr5_columns(
    bands: tuple[tuple[str, float, str], ...],
    trailing_refs: tuple[str, str, str],
    *,
    is_b31: bool,
) -> list[P3Column]:
    """Build the CR5 columns at their published refs.

    Order is the bands, then Other, Total and Of which unrated (``trailing_refs``),
    then (Basel 3.1 only) the ba-bd exposure breakdown. ``cr5.build_cr5_spec``
    pairs the band columns with the band list by position, so this order is a
    contract; the refs themselves are the published letters, never derived.
    """
    other_ref, total_ref, unrated_ref = trailing_refs
    cols = [P3Column(ref, label, _GRP_RISK_WEIGHT) for ref, _rate, label in bands]
    cols.append(P3Column(other_ref, "Other/Deducted", _GRP_RISK_WEIGHT))
    cols.append(P3Column(total_ref, "Total"))
    cols.append(P3Column(unrated_ref, "Of which: unrated"))
    if is_b31:
        cols.extend(
            [
                P3Column("ba", "On-BS exposure amount", _GRP_EXPOSURE_BREAKDOWN),
                P3Column("bb", "Off-BS exposure amount", _GRP_EXPOSURE_BREAKDOWN),
                P3Column("bc", "Weighted average CF", _GRP_EXPOSURE_BREAKDOWN),
                P3Column("bd", "Total post CF and CRM", _GRP_EXPOSURE_BREAKDOWN),
            ]
        )
    return cols


CRR_CR5_COLUMNS: list[P3Column] = _build_cr5_columns(
    _CRR_CR5_BANDS, _CRR_CR5_TRAILING_REFS, is_b31=False
)
B31_CR5_COLUMNS: list[P3Column] = _build_cr5_columns(
    _B31_CR5_BANDS, _B31_CR5_TRAILING_REFS, is_b31=True
)

# CR5 rows are the same as CR4 rows under CRR (byte-identical).
CRR_CR5_ROWS: list[P3Row] = CRR_CR4_ROWS

# Basel 3.1 CR5 rows extend the shared CR4 row set with two RE-loan-split
# "of which" sub-rows (9f/9g) for not-materially-dependent RE that straddles
# the 55%-LTV split (Art. 124F secured leg / Art. 124L residual leg). These are
# CR5-only — building a dedicated list (rather than aliasing B31_CR4_ROWS) keeps
# CR4 unchanged. The parent RE row (9) gains ``re_split_roles`` so it also sums
# both tagged split legs and reconciles to the un-split exposure; the sub-rows
# are memo rows not added to the grand Total (row 17).
_B31_CR5_RE_SPLIT_SUBROWS: list[P3Row] = [
    P3Row("9f", "  Of which: RE — secured up to 55% LTV", re_split_roles=("secured",)),
    P3Row("9g", "  Of which: RE — above 55% LTV (residual)", re_split_roles=("residual",)),
]


def _build_b31_cr5_rows() -> list[P3Row]:
    """Build the Basel 3.1 CR5 row set from the shared CR4 rows.

    Widens the RE parent row (9) to also match the tagged split legs and inserts
    the 9f/9g "of which" sub-rows after the existing RE sub-row block (9e).
    """
    rows: list[P3Row] = []
    for row in B31_CR4_ROWS:
        if row.ref == "9":
            rows.append(
                P3Row(
                    row.ref,
                    row.name,
                    exposure_classes=row.exposure_classes,
                    is_total=row.is_total,
                    re_split_roles=("secured", "residual"),
                )
            )
        else:
            rows.append(row)
        if row.ref == "9e":
            rows.extend(_B31_CR5_RE_SPLIT_SUBROWS)
    return rows


B31_CR5_ROWS: list[P3Row] = _build_b31_cr5_rows()


# ---------------------------------------------------------------------------
# CR6 — IRB Exposures by Exposure Class and PD Range (Art. 452(g))
# ---------------------------------------------------------------------------

CRR_CR6_COLUMNS: list[P3Column] = [
    P3Column("a", _LBL_COL_PD_RANGE),
    P3Column("b", _LBL_COL_ONBS_EXPOSURES),
    P3Column("c", "Off-BS exposures pre-CCF"),
    P3Column("d", "Exposure-weighted average CCF"),
    P3Column("e", _LBL_COL_EXP_VALUE_POST_CCF_CRM),
    P3Column("f", "Exposure-weighted average PD (%)"),
    P3Column("g", "Number of obligors"),
    P3Column("h", "Exposure-weighted average LGD (%)"),
    P3Column("i", "Exposure-weighted average maturity (years)"),
    P3Column("j", "RWEAs"),
    P3Column("k", _LBL_COL_RWEA_DENSITY),
    P3Column("l", _LBL_COL_EXPECTED_LOSS),
    P3Column("m", "Value adjustments and provisions"),
]

B31_CR6_COLUMNS: list[P3Column] = [
    P3Column("a", _LBL_COL_PD_RANGE),
    P3Column("b", _LBL_COL_ONBS_EXPOSURES),
    P3Column("c", "Off-BS exposures pre-CCF"),
    P3Column("d", "Exposure-weighted average CCF"),
    P3Column("e", _LBL_COL_EXP_VALUE_POST_CCF_CRM),
    P3Column("f", _LBL_COL_EW_AVG_PD_POST_FLOOR),
    P3Column("g", "Number of obligors"),
    P3Column("h", "Exposure-weighted average LGD (%) — including input floors"),
    P3Column("i", "Exposure-weighted average maturity (years)"),
    P3Column("j", "RWEAs"),
    P3Column("k", _LBL_COL_RWEA_DENSITY),
    P3Column("l", _LBL_COL_EXPECTED_LOSS),
    P3Column("m", "Value adjustments and provisions"),
]

# The fixed regulatory PD scale ("This is a fixed PD range which shall not be
# altered" — PS1/26 Annex XXII / CRR Annex XX, template CR6 row instructions).
#
# The scale is HIERARCHICAL, not flat: eight top-level bands partition [0, inf),
# and four of them (0.00-0.15, 0.75-2.50, 2.50-10.00, 10.00-100.00) each repeat
# themselves as a finer sub-breakdown on the rows immediately below. A parent row
# therefore OVERLAPS its own children by construction and equals their sum — do
# not read the 17 entries as a partition.
#
# Bounds are decimal PD (0.0015 = 0.15%). Labels are reproduced verbatim from the
# published template, including its inconsistent decimal formatting ("2.50 to
# <10.00" alongside "2.5 to <5"), because the row axis is fixed by the regulator.
#
# Pillar 3 keeps the coarser "0.00 to <0.10" / "0.10 to <0.15" split in BOTH
# regimes. COREP OF 08.03 diverges under Basel 3.1 by splitting the first child
# again at 0.05% — see ``corep.templates.B31_C08_03_PD_RANGES``.
#
# References:
# - PS1/26 Annex XXI, templates UKB CR6 and UK CR9 (Basel 3.1)
# - CRR Annex XXI, templates EU CR6 / EU CR9 (as onshored)
# Each tuple: (lower_bound_inclusive, upper_bound_exclusive, row_ref, label)
CR6_PD_RANGES: list[tuple[float, float, str, str]] = [
    (0.0000, 0.0015, "1", "0.00 to <0.15"),
    (0.0000, 0.0010, "2", "0.00 to <0.10"),
    (0.0010, 0.0015, "3", "0.10 to <0.15"),
    (0.0015, 0.0025, "4", "0.15 to <0.25"),
    (0.0025, 0.0050, "5", "0.25 to <0.50"),
    (0.0050, 0.0075, "6", "0.50 to <0.75"),
    (0.0075, 0.0250, "7", "0.75 to <2.50"),
    (0.0075, 0.0175, "8", "0.75 to <1.75"),
    (0.0175, 0.0250, "9", "1.75 to <2.5"),
    (0.0250, 0.1000, "10", "2.50 to <10.00"),
    (0.0250, 0.0500, "11", "2.5 to <5"),
    (0.0500, 0.1000, "12", "5 to <10"),
    (0.1000, 1.0000, "13", "10.00 to <100.00"),
    (0.1000, 0.2000, "14", "10 to <20"),
    (0.2000, 0.3000, "15", "20 to <30"),
    (0.3000, 1.0000, "16", "30.00 to <100.00"),
    (1.0000, float("inf"), "17", "100.00 (Default)"),
]

# ---------------------------------------------------------------------------
# CR6-A — Scope of IRB and SA Use (Art. 452(b))
# ---------------------------------------------------------------------------

CR6A_COLUMNS: list[P3Column] = [
    P3Column("a", "Exposure value for IRB exposures"),
    P3Column("b", "Total exposure value"),
    P3Column("c", "% subject to permanent partial use of SA"),
    P3Column("d", "% subject to IRB approach"),
    P3Column("e", "% subject to roll-out plan"),
]

CRR_CR6A_ROWS: list[P3Row] = [
    P3Row("1", _LBL_CENTRAL_GOVT, ("central_govt_central_bank",)),
    P3Row("2", "Institutions", ("institution",)),
    P3Row("3", "Corporates", ("corporate", "corporate_sme", "specialised_lending")),
    P3Row("4", _LBL_RETAIL_RE_MORTGAGE, ("retail_mortgage",)),
    P3Row("5", _LBL_RETAIL_QRRE, ("retail_qrre",)),
    P3Row("6", _LBL_RETAIL_OTHER, ("retail_other",)),
    P3Row("7", "Equity", ("equity",)),
    P3Row("8", "Total", is_total=True),
]

B31_CR6A_ROWS: list[P3Row] = [
    P3Row("1", _LBL_CENTRAL_GOVT, ("central_govt_central_bank",)),
    P3Row("2", "Institutions", ("institution",)),
    P3Row("3", "Corporates", ("corporate", "corporate_sme", "specialised_lending")),
    P3Row("4", _LBL_RETAIL_RE_MORTGAGE, ("retail_mortgage",)),
    P3Row("5", _LBL_RETAIL_QRRE, ("retail_qrre",)),
    P3Row("6", _LBL_RETAIL_OTHER, ("retail_other",)),
    P3Row("7", "Total", is_total=True),
]

# ---------------------------------------------------------------------------
# CR7 — Credit Derivatives Effect on RWEA (Art. 453(j))
# ---------------------------------------------------------------------------

CR7_COLUMNS: list[P3Column] = [
    P3Column("a", "Pre-credit derivatives RWEA"),
    P3Column("b", "Actual/post-credit derivatives RWEA"),
]

CRR_CR7_ROWS: list[P3Row] = [
    P3Row("1", "F-IRB subtotal"),
    P3Row("2", "  Central governments and central banks"),
    P3Row("3", "  Institutions"),
    P3Row("4", "  Corporates — SME"),
    P3Row("5", "  Corporates — Other"),
    P3Row("6", "A-IRB subtotal"),
    P3Row("7", _LBL_ROW_CORPORATES_INDENTED),
    P3Row("8", "  Retail — Secured by immovable property"),
    P3Row("9", "  Retail — Other"),
    P3Row("10", "Total", is_total=True),
]

B31_CR7_ROWS: list[P3Row] = [
    P3Row("1", "F-IRB subtotal"),
    P3Row("2", "  Institutions"),
    P3Row("3", _LBL_ROW_CORPORATES_INDENTED),
    P3Row("4", "A-IRB subtotal"),
    P3Row("5", _LBL_ROW_CORPORATES_INDENTED),
    P3Row("6", "  Retail"),
    P3Row("7", "Slotting subtotal"),
    P3Row("8", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# CR7-A — Extent of CRM Techniques for IRB (Art. 453(g))
# ---------------------------------------------------------------------------

CRR_CR7A_COLUMNS: list[P3Column] = [
    P3Column("a", "Total exposures", "Total"),
    P3Column("b", "FCP: Financial collateral (%)", _GRP_FUNDED_CP),
    P3Column("c", "FCP: Other eligible collateral (%)", _GRP_FUNDED_CP),
    P3Column("d", "FCP: Immovable property (%)", _GRP_FUNDED_CP),
    P3Column("e", "FCP: Receivables (%)", _GRP_FUNDED_CP),
    P3Column("f", "FCP: Other physical collateral (%)", _GRP_FUNDED_CP),
    P3Column("g", "FCP: Other funded CP (%)", _GRP_FUNDED_CP),
    P3Column("h", "FCP: Cash on deposit (%)", _GRP_FUNDED_CP),
    P3Column("i", "FCP: Life insurance policies (%)", _GRP_FUNDED_CP),
    P3Column("j", "FCP: Instruments held by third party (%)", _GRP_FUNDED_CP),
    P3Column("k", "UFCP: Guarantees (%)", "Unfunded credit protection"),
    P3Column("l", "UFCP: Credit derivatives (%)", "Unfunded credit protection"),
    P3Column("m", "RWEA post all CRM (obligor class)"),
    P3Column("n", "RWEA with substitution effects"),
]

B31_CR7A_COLUMNS: list[P3Column] = [
    *CRR_CR7A_COLUMNS,
    P3Column("o", "FCP for slotting (%)", "Slotting"),
    P3Column("p", "UFCP for slotting (%)", "Slotting"),
]

# CR7-A rows per approach: F-IRB, A-IRB (separate disclosure tables)
CR7A_FIRB_ROWS: list[P3Row] = [
    P3Row("1", _LBL_CENTRAL_GOVT, ("central_govt_central_bank",)),
    P3Row("2", "Institutions", ("institution",)),
    P3Row("3", _LBL_CORP_SPECIALISED_LENDING, ("specialised_lending",)),
    P3Row("4", "Corporates — Other", ("corporate", "corporate_sme")),
    P3Row("5", "Total", is_total=True),
]

CR7A_AIRB_ROWS: list[P3Row] = [
    P3Row("1", _LBL_CORP_SPECIALISED_LENDING, ("specialised_lending",)),
    P3Row("2", "Corporates — Other", ("corporate", "corporate_sme")),
    P3Row("3", _LBL_RETAIL_RE_MORTGAGE, ("retail_mortgage",)),
    P3Row("4", _LBL_RETAIL_QRRE, ("retail_qrre",)),
    P3Row("5", _LBL_RETAIL_OTHER, ("retail_other",)),
    P3Row("6", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# CR8 — RWEA Flow Statements for IRB (Art. 438(h))
# ---------------------------------------------------------------------------

CR8_COLUMNS: list[P3Column] = [
    P3Column("a", "RWEA"),
]

CR8_ROWS: list[P3Row] = [
    P3Row("1", "RWEA at end of previous period"),
    P3Row("2", "Asset size"),
    P3Row("3", "Asset quality"),
    P3Row("4", "Model updates"),
    P3Row("5", "Methodology and policy"),
    P3Row("6", "Acquisitions and disposals"),
    P3Row("7", "Foreign exchange movements"),
    P3Row("8", "Other"),
    P3Row("9", "RWEA at end of disclosure period"),
]

# ---------------------------------------------------------------------------
# CR10 — Slotting Approach Exposures (Art. 438(e))
# ---------------------------------------------------------------------------

CRR_CR10_COLUMNS: list[P3Column] = [
    P3Column("a", _LBL_COL_ONBS_EXPOSURES),
    P3Column("b", "Off-BS exposures"),
    P3Column("c", _GRP_RISK_WEIGHT),
    P3Column("d", "Exposure value"),
    P3Column("e", "RWEA"),
    P3Column("f", _LBL_COL_EXPECTED_LOSS),
]

B31_CR10_COLUMNS: list[P3Column] = [
    P3Column("a", _LBL_COL_ONBS_EXPOSURES),
    P3Column("b", "Off-BS exposures"),
    P3Column("c", _GRP_RISK_WEIGHT),
    P3Column("d", _LBL_COL_EXP_VALUE_POST_CCF_CRM),
    P3Column("e", "RWEA"),
    P3Column("f", _LBL_COL_EXPECTED_LOSS),
]

CRR_CR10_SUBTEMPLATES: dict[str, str] = {
    "project_finance": "CR10.1 — Project finance",
    "ipre": "CR10.2 — Income-producing RE and HVCRE",
    "object_finance": "CR10.3 — Object finance",
    "commodities_finance": "CR10.4 — Commodities finance",
    "equity": "CR10.5 — Equity under simple RW approach",
}

B31_CR10_SUBTEMPLATES: dict[str, str] = {
    "project_finance": "CR10.1 — Project finance",
    "ipre": "CR10.2 — Income-producing real estate",
    "object_finance": "CR10.3 — Object finance",
    "commodities_finance": "CR10.4 — Commodities finance",
    "hvcre": "CR10.5 — High volatility commercial RE",
}

# CR10.1-CR10.4 slotting rows. Each of the five Art. 153(5) Table A supervisory
# categories splits into two remaining-maturity bands (< 2.5 years / >= 2.5
# years): column c ("This is a fixed column. It shall not be altered") is
# maturity-dependent for Strong (50%/70%) and Good (70%/90%) and flat for
# Satisfactory/Weak/Default, so a single category row cannot carry one fixed
# weight when it mixes maturities. Two maturity-split Total rows close the sheet.
# This mirrors COREP C 08.06 / OF 08.06 (the same Art. 153(5) Table A split), so
# the COREP and Pillar 3 slotting disclosures stay row-consistent.
#
# Each tuple: (row_ref, slotting_category pipeline value | None for a Total row,
# is_short_maturity, display label). is_short True = remaining maturity < 2.5
# years, False = >= 2.5 years. The generator stamps the displayed column-c
# weight per row from SLOTTING_RISK_WEIGHTS / _SHORT (HVCRE variants for CR10.5).
CR10_SLOTTING_ROWS: list[tuple[str, str | None, bool, str]] = [
    ("1", "strong", True, "Category 1 (Strong) — remaining maturity < 2.5 years"),
    ("2", "strong", False, "Category 1 (Strong) — remaining maturity >= 2.5 years"),
    ("3", "good", True, "Category 2 (Good) — remaining maturity < 2.5 years"),
    ("4", "good", False, "Category 2 (Good) — remaining maturity >= 2.5 years"),
    ("5", "satisfactory", True, "Category 3 (Satisfactory) — remaining maturity < 2.5 years"),
    ("6", "satisfactory", False, "Category 3 (Satisfactory) — remaining maturity >= 2.5 years"),
    ("7", "weak", True, "Category 4 (Weak) — remaining maturity < 2.5 years"),
    ("8", "weak", False, "Category 4 (Weak) — remaining maturity >= 2.5 years"),
    ("9", "default", True, "Category 5 (Default) — remaining maturity < 2.5 years"),
    ("10", "default", False, "Category 5 (Default) — remaining maturity >= 2.5 years"),
    ("11", None, True, "Total — remaining maturity < 2.5 years"),
    ("12", None, False, "Total — remaining maturity >= 2.5 years"),
]

# Pipeline slotting_category values (display name -> pipeline value). Retained as
# public reference data; the CR10 row tuples above carry the pipeline value
# directly.
CR10_CATEGORY_MAP: dict[str, str] = {
    "Strong": "strong",
    "Good": "good",
    "Satisfactory": "satisfactory",
    "Weak": "weak",
    "Default": "default",
}

# Fixed CR10 column-c risk weights per supervisory category (Art. 153(5) Table A
# / Table 1). The weight is remaining-maturity dependent for Strong/Good and flat
# for Satisfactory/Weak/Default; column c ("This is a fixed column. It shall not
# be altered") therefore needs the correct band's weight per maturity-split row.
# These mirror the engine's pack values (rulebook/packs slotting_rw_base / _short
# / _hvcre / _hvcre_short) — the pack-homing of these DISPLAY constants is a
# recorded follow-up (cr10.py docstring; plan §7). "_SHORT" = remaining maturity
# < 2.5 years; the base maps = remaining maturity >= 2.5 years.

# Non-HVCRE, remaining maturity >= 2.5 years.
SLOTTING_RISK_WEIGHTS: dict[str, float] = {
    "strong": 0.70,
    "good": 0.90,
    "satisfactory": 1.15,
    "weak": 2.50,
    "default": 0.00,
}

# Non-HVCRE, remaining maturity < 2.5 years (Strong/Good take the preferential
# weights — CRR/PS1/26 Art. 153(5): Strong 50%, Good 70%).
SLOTTING_RISK_WEIGHTS_SHORT: dict[str, float] = {
    "strong": 0.50,
    "good": 0.70,
    "satisfactory": 1.15,
    "weak": 2.50,
    "default": 0.00,
}

# HVCRE (Basel 3.1 CR10.5 only — UK CRR has no HVCRE table), maturity >= 2.5y.
HVCRE_RISK_WEIGHTS: dict[str, float] = {
    "strong": 0.95,
    "good": 1.20,
    "satisfactory": 1.40,
    "weak": 2.50,
    "default": 0.00,
}

# HVCRE, remaining maturity < 2.5 years (Strong 70%, Good 95%).
HVCRE_RISK_WEIGHTS_SHORT: dict[str, float] = {
    "strong": 0.70,
    "good": 0.95,
    "satisfactory": 1.40,
    "weak": 2.50,
    "default": 0.00,
}

# CR10.5 — Equity exposures under the IRB simple risk-weighted approach
# (CRR Art. 155(2); disclosed per Art. 438(e)). Basel 3.1 has NO equity CR10
# subtemplate — Art. 147A removes IRB equity, so B31_CR10_SUBTEMPLATES carries
# HVCRE at CR10.5 instead. The three fixed supervisory bands, in Art. 155(2)
# order: (a) diversified private equity 190%, (b) exchange-traded 290%, (c) all
# other 370%. Rows are NOT the slotting supervisory categories — a leg is mapped
# to its band by the applied simple risk weight (``reporting_rw``).
CR10_EQUITY_ROWS: list[P3Row] = [
    P3Row("1", "Private equity exposures"),
    P3Row("2", "Exchange-traded equity exposures"),
    P3Row("3", "Other equity exposures"),
    P3Row("4", "Total", is_total=True),
]

# Applied Art. 155(2) simple risk weight (decimal) per CR10.5 band row. Drives
# both the fixed display column c (x100) and the ``reporting_rw`` band match; the
# bands are far enough apart (190/290/370%) that a small match tolerance never
# overlaps. Central-bank equity (0% simple RW) has no band row and falls only
# into the Total, exactly as the slotting Default row is the sole 0% category.
CR10_EQUITY_RISK_WEIGHTS: dict[str, float] = {
    "1": 1.90,
    "2": 2.90,
    "3": 3.70,
}


# ---------------------------------------------------------------------------
# CR9 — IRB PD Back-Testing per Exposure Class (Art. 452(h))
# Basel 3.1 only (UKB CR9) — no CRR equivalent
#
# Separate templates per FIRB and AIRB approach, with one template per
# exposure class within each. Uses the same 17 fixed PD range buckets as
# CR6. Key distinction from CR6: PD allocation uses PD estimated at the
# beginning of the disclosure period, not the pre-input-floor PD.
# ---------------------------------------------------------------------------

CR9_COLUMNS: list[P3Column] = [
    P3Column("a", "Exposure class"),
    P3Column("b", _LBL_COL_PD_RANGE),
    P3Column("c", "Number of obligors at end of previous year"),
    P3Column("d", "Of which: defaulted during the year"),
    P3Column("e", "Observed average default rate (%)"),
    P3Column("f", _LBL_COL_EW_AVG_PD_POST_FLOOR),
    P3Column("g", "Average PD at disclosure date (%) — post input floor"),
    P3Column("h", "Average historical annual default rate (%)"),
]

CR9_COLUMN_REFS: list[str] = [c.ref for c in CR9_COLUMNS]

# CR9 column-`a` leaf display labels (Art. 147(2)(b)-(d), 147A)
_LBL_CR9_CORP_SME = "Corporates — Other general corporates (SME)"
_LBL_CR9_CORP_OTHER_NON_SME = "Corporates — Other general corporates (non-SME)"
_LBL_CR9_CORP_FINANCIAL_LARGE = "Corporates — Financial and large corporates"
_LBL_CR9_RETAIL_RRE_SME = "Retail — Secured by residential immovable property (SME)"
_LBL_CR9_RETAIL_RRE_NON_SME = "Retail — Secured by residential immovable property (non-SME)"
_LBL_CR9_RETAIL_CRE_SME = "Retail — Secured by commercial immovable property (SME)"
_LBL_CR9_RETAIL_CRE_NON_SME = "Retail — Secured by commercial immovable property (non-SME)"
_LBL_CR9_RETAIL_OTHER_SME = "Retail — Other (SME)"
_LBL_CR9_RETAIL_OTHER_NON_SME = "Retail — Other (non-SME)"

# CR9 AIRB exposure class breakdown — 10 leaves (Art. 147(2)(c)-(d))
# Collapsed parents (corporate / retail_mortgage / retail_other) are dropped:
# the generator emits one template per leaf, resolving each predicate descriptor
# into a pl.Expr over exposure_class / is_sme / property_type.
CR9_AIRB_CLASSES: list[tuple[str, str, CR9ClassSpec]] = [
    ("specialised_lending", _LBL_CORP_SPECIALISED_LENDING, CR9ClassSpec(("specialised_lending",))),
    ("corporate_sme", _LBL_CR9_CORP_SME, CR9ClassSpec(("corporate_sme",))),
    ("corporate_other_non_sme", _LBL_CR9_CORP_OTHER_NON_SME, CR9ClassSpec(("corporate",))),
    (
        "retail_rre_sme",
        _LBL_CR9_RETAIL_RRE_SME,
        CR9ClassSpec(("retail_mortgage",), is_sme=True, property_type="residential"),
    ),
    (
        "retail_rre_non_sme",
        _LBL_CR9_RETAIL_RRE_NON_SME,
        CR9ClassSpec(("retail_mortgage",), is_sme=False, property_type="residential"),
    ),
    (
        "retail_cre_sme",
        _LBL_CR9_RETAIL_CRE_SME,
        CR9ClassSpec(("retail_mortgage",), is_sme=True, property_type="commercial"),
    ),
    (
        "retail_cre_non_sme",
        _LBL_CR9_RETAIL_CRE_NON_SME,
        CR9ClassSpec(("retail_mortgage",), is_sme=False, property_type="commercial"),
    ),
    ("retail_qrre", _LBL_RETAIL_QRRE, CR9ClassSpec(("retail_qrre",))),
    ("retail_other_sme", _LBL_CR9_RETAIL_OTHER_SME, CR9ClassSpec(("retail_other",), is_sme=True)),
    (
        "retail_other_non_sme",
        _LBL_CR9_RETAIL_OTHER_NON_SME,
        CR9ClassSpec(("retail_other",), is_sme=False),
    ),
]

# CR9 FIRB exposure class breakdown — 5 leaves (Art. 147(2)(b)-(c), 147A)
# Collapsed "corporate" parent dropped; F-IRB corporate splits into
# financial/large (cp_is_financial_sector_entity True) vs other non-SME.
CR9_FIRB_CLASSES: list[tuple[str, str, CR9ClassSpec]] = [
    ("institution", "Institutions", CR9ClassSpec(("institution",))),
    ("specialised_lending", _LBL_CORP_SPECIALISED_LENDING, CR9ClassSpec(("specialised_lending",))),
    (
        "corporate_financial_large",
        _LBL_CR9_CORP_FINANCIAL_LARGE,
        CR9ClassSpec(("corporate",), financial_large=True),
    ),
    ("corporate_sme", _LBL_CR9_CORP_SME, CR9ClassSpec(("corporate_sme",))),
    (
        "corporate_other_non_sme",
        _LBL_CR9_CORP_OTHER_NON_SME,
        CR9ClassSpec(("corporate",), financial_large=False),
    ),
]

# Combined display names for Excel sheet naming
CR9_APPROACH_DISPLAY: dict[str, str] = {
    "foundation_irb": "F-IRB",
    "advanced_irb": "A-IRB",
}

# ---------------------------------------------------------------------------
# CR9.1 — IRB PD Back-Testing for ECAI Mapping (Art. 180(1)(f))
# Basel 3.1 only (UKB CR9.1) — no CRR equivalent
#
# Supplementary to CR9 for firms using Art. 180(1)(f) ECAI-based PD
# estimation. Same structure as CR9 but with variable-width PD ranges
# based on the firm's internal grades, plus one column per ECAI showing
# the external rating mapping.
# ---------------------------------------------------------------------------

CR9_1_COLUMNS: list[P3Column] = [
    P3Column("a", "Exposure class"),
    P3Column("b", "PD range (firm-defined)"),
    P3Column("c", "Number of obligors at end of previous year"),
    P3Column("d", "Of which: defaulted during the year"),
    P3Column("e", "Observed average default rate (%)"),
    P3Column("f", _LBL_COL_EW_AVG_PD_POST_FLOOR),
    P3Column("g", "Average PD at disclosure date (%) — post input floor"),
    P3Column("h", "Average historical annual default rate (%)"),
    # Additional ECAI columns are added dynamically per firm
]


# ---------------------------------------------------------------------------
# CMS1 — Output Floor Comparison by Risk Type (Art. 456(1)(a))
# Basel 3.1 only (UKB CMS1) — no CRR equivalent
# ---------------------------------------------------------------------------

CMS1_COLUMNS: list[P3Column] = [
    P3Column("a", "RWA for modelled approaches"),
    P3Column("b", "RWA for portfolios where standardised approaches are used"),
    P3Column("c", "Total actual RWA"),
    P3Column("d", "RWA calculated using full standardised approach"),
]

CMS1_ROWS: list[P3Row] = [
    P3Row("0010", _LBL_CREDIT_RISK_EX_CCR),
    P3Row("0020", "Counterparty credit risk"),
    P3Row("0030", "Credit valuation adjustment"),
    P3Row("0040", "Securitisation exposures in the banking book"),
    P3Row("0050", "Market risk"),
    P3Row("0060", "Operational risk"),
    P3Row("0070", "Residual RWA"),
    P3Row("0080", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# CMS2 — Output Floor Comparison by Asset Class (Art. 456(1)(b))
# Basel 3.1 only (UKB CMS2) — no CRR equivalent
# ---------------------------------------------------------------------------

CMS2_COLUMNS: list[P3Column] = [
    P3Column("a", "RWA for modelled approaches"),
    P3Column("b", "RWA for column (a) re-computed using SA"),
    P3Column("c", "Total actual RWA"),
    P3Column("d", "RWA calculated using full standardised approach"),
]

CMS2_ROWS: list[P3Row] = [
    P3Row("0010", "Sovereign", ("central_govt_central_bank",)),
    P3Row(
        "0011",
        "  Of which: categorised as MDB/PSE in SA",
        ("mdb", "pse"),
    ),
    P3Row("0020", "Institutions", ("institution",)),
    P3Row(
        "0030",
        "Subordinated debt, equity and other own funds",
        ("equity",),
    ),
    P3Row(
        "0040",
        "Corporates",
        ("corporate", "corporate_sme", "specialised_lending"),
    ),
    P3Row("0041", "  Of which are FIRB"),
    P3Row("0042", "  Of which are AIRB"),
    P3Row("0043", "  Of which: specialised lending exposures", ("specialised_lending",)),
    P3Row(
        "0044",
        "  Of which: IPRE and HVCRE exposures",
    ),
    P3Row("0045", "  Of which: purchased receivables"),
    P3Row(
        "0050",
        "Retail",
        ("retail_mortgage", "retail_qrre", "retail_other"),
    ),
    P3Row("0051", "  Of which: qualifying revolving retail", ("retail_qrre",)),
    P3Row("0052", "  Of which: other retail", ("retail_other",)),
    P3Row(
        "0053",
        "  Of which: retail secured by residential immovable property",
        ("retail_mortgage",),
    ),
    P3Row("0054", "  Of which: purchased receivables"),
    P3Row(
        "0060",
        "Others",
        ("other", "rgla", "covered_bond", "defaulted"),
    ),
    P3Row("0070", "Total", is_total=True),
]

# Mapping of CMS2 exposure classes to SA disclosure class pipeline values
# Used to compute column d (full SA RWA) at asset class level
CMS2_SA_CLASS_MAP: dict[str, tuple[str, ...]] = {
    "0010": ("central_govt_central_bank",),
    "0011": ("mdb", "pse"),
    "0020": ("institution",),
    "0030": ("equity",),
    "0040": ("corporate", "corporate_sme", "specialised_lending"),
    "0043": ("specialised_lending",),
    "0050": ("retail_mortgage", "retail_qrre", "retail_other"),
    "0051": ("retail_qrre",),
    "0052": ("retail_other",),
    "0053": ("retail_mortgage",),
    "0060": ("other", "rgla", "covered_bond", "defaulted"),
}

# The population row 0070 "Total" decomposes — i.e. CMS2's own credit-risk RWA.
#
# CMS1 row 0070's instruction carves "the RWA arising from equity investments in
# funds (rows 12 to 14 in Template OV1)" OUT of credit-risk RWA, and CMS2
# decomposes exactly that credit-risk RWA ("Asset classes that are considered for
# RWA credit risk"), so an Art. 112(1)(o) CIU is outside this template: it gets
# NO row, and it must not be counted in the Total either. The Total bound
# ``Sum(...)`` with no class predicate at all, so the breakdown stopped footing
# to it by the whole CIU RWEA in columns c and d — measured GBP 28,000,000, with
# column d the full-standardised output-floor comparison. Equity itself STAYS
# (row 0030): the carve-out is equity investments in FUNDS, not equity generally.
#
# This is an ALLOW-list because ``RowPredicate`` has no negation, and it is
# deliberately every sealed ``ExposureClass`` value EXCEPT ``ciu`` rather than
# the union of the row tuples above: two classes (``high_risk`` and
# ``international_organisation``) are claimed by no CMS2 row today, and
# whitelisting only the rows' own classes would silently drop them from the
# Total as well — understating the floor comparison instead of curing it. Their
# absence from the breakdown is a pre-existing CMS2 mapping gap; it is not this
# carve-out. The two loan-splitter RE classes (``residential_mortgage`` /
# ``commercial_mortgage``) stay HERE but no longer appear in any row tuple: the
# class rows key the derived Art. 147 class (``reporting/kernel/art147.py``),
# which reports such a leg in its obligor's class (P1.532).
# A NEW ``ExposureClass`` member must be added here as well as to a row.
CMS2_TOTAL_CLASSES: tuple[str, ...] = (
    "central_govt_central_bank",
    "institution",
    "corporate",
    "corporate_sme",
    "retail_mortgage",
    "residential_mortgage",
    "commercial_mortgage",
    "retail_qrre",
    "retail_other",
    "specialised_lending",
    "equity",
    "defaulted",
    "pse",
    "mdb",
    "international_organisation",
    "rgla",
    "covered_bond",
    "high_risk",
    "other",
)


# ---------------------------------------------------------------------------
# CCR1 — Analysis of CCR exposure by approach (Art. 439(f))
# ---------------------------------------------------------------------------
#
# One row per CCR calculation approach. The pipeline calculates SA-CCR EAD on
# the synthetic ``ccr__`` netting-set rows (CRR Art. 274(2)); the other rows
# (IMM, original exposure, etc.) are structural placeholders left null. Column
# ``a`` carries the EAD post-CRM, column ``f`` the resulting RWEA — the two
# value columns the disclosure consumer reconciles against the OV1 CCR line.

CCR1_COLUMNS: list[P3Column] = [
    P3Column("a", "Exposure value post-CRM (EAD)", _GRP_EXPOSURE_BREAKDOWN),
    P3Column("b", "RWEAs"),
]

CCR1_ROWS: list[P3Row] = [
    P3Row("1", "SA-CCR (for derivatives)"),
    P3Row("2", "Internal Model Method (IMM)"),
    P3Row("6", "Original exposure method"),
    P3Row("11", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# CCR2 — Credit valuation adjustment (CVA) capital charge (Art. 439(h))
# ---------------------------------------------------------------------------
#
# Under Basel 3.1 the firm uses the Basic Approach to CVA (BA-CVA). The single
# populated row carries the portfolio RWEA_CVA (column ``b``) computed by the
# CVA stage. Column ``a`` (exposure value) is left null — the BA-CVA charge is a
# standalone RWEA scalar, not an EAD-derived figure.

CCR2_COLUMNS: list[P3Column] = [
    P3Column("a", "RWEAs"),
]

CCR2_ROWS: list[P3Row] = [
    P3Row("4", "BA-CVA (Basic Approach)"),
    P3Row("5", "SA-CVA (Standardised Approach)"),
    P3Row("6", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# CCR3 — SA-CCR EAD by risk weight (Art. 444(e))
# ---------------------------------------------------------------------------
#
# Allocates the SA-CCR EAD across the SA risk-weight bands: one ROW per band,
# plus an "Other" catch-all and a Total row. The single EAD column carries each
# band's CCR EAD. CRR reuses the UK CR5 band list.
#
# Basel 3.1 keeps its own band list. This in-repo CCR3 is not the published
# UKB CCR3, which is a grid of exposure-class rows 1-10 against risk-weight
# columns a-p, q Others and r Total (PS1/26 Annex XXV,
# docs/assets/ps1-26-annex-xxv-ccr-disclosure-templates.xlsx). Laying it out as
# published is a separate item. Until then its rows stay as they were before
# UKB CR5 dropped its 300% column (D4.80): the UKB CR5 bands plus a 300% row,
# numbered 1-30. They are not renumbered now only to be renumbered again when
# the published layout lands.

CCR3_COLUMNS: list[P3Column] = [
    P3Column("a", "Exposure value post-CRM (EAD)"),
]

_B31_CCR3_RISK_WEIGHTS: list[tuple[float, str]] = sorted([*B31_CR5_RISK_WEIGHTS, (3.00, "300%")])

CCR3_RISK_WEIGHTS: dict[str, list[tuple[float, str]]] = {
    "CRR": CRR_CR5_RISK_WEIGHTS,
    "BASEL_3_1": _B31_CCR3_RISK_WEIGHTS,
}


def _build_ccr3_rows(rw_list: list[tuple[float, str]]) -> list[P3Row]:
    """Build CCR3 rows: one per risk-weight band, an Other row, then Total."""
    rows: list[P3Row] = [
        P3Row(str(i + 1), f"Risk weight {label}") for i, (_, label) in enumerate(rw_list)
    ]
    rows.append(P3Row(str(len(rw_list) + 1), "Risk weight Other"))
    rows.append(P3Row(str(len(rw_list) + 2), "Total", is_total=True))
    return rows


CRR_CCR3_ROWS: list[P3Row] = _build_ccr3_rows(CCR3_RISK_WEIGHTS["CRR"])
B31_CCR3_ROWS: list[P3Row] = _build_ccr3_rows(CCR3_RISK_WEIGHTS["BASEL_3_1"])


# ---------------------------------------------------------------------------
# CCR8 — Exposures to central counterparties (Art. 439(i))
# ---------------------------------------------------------------------------
#
# Splits CCP trade-leg exposures by QCCP vs non-QCCP. The QCCP/non-QCCP
# discriminator mirrors the aggregator partition exactly
# (``cp_entity_type == "ccp"`` AND ``cp_is_qccp.fill_null(True)``). Column ``a``
# carries the EAD post-CRM, column ``b`` the resulting RWEA.

CCR8_COLUMNS: list[P3Column] = [
    P3Column("a", "RWEAs"),
    P3Column("b", "Exposure value post-CRM (EAD)", _GRP_EXPOSURE_BREAKDOWN),
]

CCR8_ROWS: list[P3Row] = [
    P3Row("1", "Exposures to QCCPs (total)"),
    P3Row("2", "Exposures to non-QCCPs (total)"),
    P3Row("21", "Total", is_total=True),
]


# ---------------------------------------------------------------------------
# Selector functions (framework switching)
# ---------------------------------------------------------------------------


def get_ov1_rows(framework: str) -> list[P3Row]:
    """Return OV1 rows for the given framework."""
    return B31_OV1_ROWS if framework == "BASEL_3_1" else CRR_OV1_ROWS


def get_cr4_columns(framework: str) -> list[P3Column]:
    """Return CR4 columns for the given framework."""
    return B31_CR4_COLUMNS if framework == "BASEL_3_1" else CRR_CR4_COLUMNS


def get_cr4_rows(framework: str) -> list[P3Row]:
    """Return CR4 rows for the given framework."""
    return B31_CR4_ROWS if framework == "BASEL_3_1" else CRR_CR4_ROWS


def get_cr5_columns(framework: str) -> list[P3Column]:
    """Return CR5 columns for the given framework."""
    return B31_CR5_COLUMNS if framework == "BASEL_3_1" else CRR_CR5_COLUMNS


def get_cr5_rows(framework: str) -> list[P3Row]:
    """Return CR5 rows for the given framework."""
    return B31_CR5_ROWS if framework == "BASEL_3_1" else CRR_CR5_ROWS


def get_cr5_risk_weights(framework: str) -> list[tuple[float, str]]:
    """Return risk weight band definitions for CR5."""
    return B31_CR5_RISK_WEIGHTS if framework == "BASEL_3_1" else CRR_CR5_RISK_WEIGHTS


def get_cr6_columns(framework: str) -> list[P3Column]:
    """Return CR6 columns for the given framework."""
    return B31_CR6_COLUMNS if framework == "BASEL_3_1" else CRR_CR6_COLUMNS


def get_cr6a_rows(framework: str) -> list[P3Row]:
    """Return CR6-A rows for the given framework."""
    return B31_CR6A_ROWS if framework == "BASEL_3_1" else CRR_CR6A_ROWS


def get_cr7_rows(framework: str) -> list[P3Row]:
    """Return CR7 rows for the given framework."""
    return B31_CR7_ROWS if framework == "BASEL_3_1" else CRR_CR7_ROWS


def get_cr7a_columns(framework: str) -> list[P3Column]:
    """Return CR7-A columns for the given framework."""
    return B31_CR7A_COLUMNS if framework == "BASEL_3_1" else CRR_CR7A_COLUMNS


def get_cr10_columns(framework: str) -> list[P3Column]:
    """Return CR10 columns for the given framework."""
    return B31_CR10_COLUMNS if framework == "BASEL_3_1" else CRR_CR10_COLUMNS


def get_cr10_subtemplates(framework: str) -> dict[str, str]:
    """Return CR10 sub-template definitions for the given framework."""
    return B31_CR10_SUBTEMPLATES if framework == "BASEL_3_1" else CRR_CR10_SUBTEMPLATES


def get_ccr3_rows(framework: str) -> list[P3Row]:
    """Return CCR3 rows (one per risk-weight band, then Total) for the framework."""
    return B31_CCR3_ROWS if framework == "BASEL_3_1" else CRR_CCR3_ROWS


def get_ccr3_risk_weights(framework: str) -> list[tuple[float, str]]:
    """Return the CCR3 risk-weight band definitions for the given framework."""
    return CCR3_RISK_WEIGHTS["BASEL_3_1"] if framework == "BASEL_3_1" else CCR3_RISK_WEIGHTS["CRR"]
