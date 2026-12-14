"""
The C 08 / OF 08 sheet axis — the population, the sheet keys and the Total sheets.

Pipeline position:
    sealed aggregator-exit ledger
        -> irb_population() / sheet_keys() / inflow_sheet_key()
        -> corep/c08.py (one execution plan per sheet)
        -> sheet_plans() (each sheet's spec, and the cells its published sheet lacks)
        -> reported_sheets() (the two published Total sheets, then the grey cells
           left out of every sheet)
        -> COREPTemplateBundle

Key responsibilities:
- Select the IRB book C 08.01-08.05 report (``irb_population`` /
  ``non_slotting``).
- Key each leg to its sheet, on both bases. Basel 3.1: the published
  class-and-approach sheet (``corep/irb_sheets.py``, the definition OF 02.00
  shares). CRR: the exposure class.
- Build the two Basel 3.1 Total sheets (published codes 0001 and 0002) from the
  class sheets, and record a sheet that is not on the published axis.
- Narrow the shared C / OF 08.01-08.02 spec to the columns a sheet reports
  (``sheet_spec``) and leave out of every OF 08.01 sheet, Totals included, the
  cells its published sheet does not have (``reported_sheets``).

THE BASEL 3.1 AXIS (recorded fix 2026-11-13). OF 08.01, 08.02, 08.03 and 08.05
are published on seventeen sheets: fifteen exposure sub-classes each under one
approach, and two Totals (Annex II §3.3.2; taxonomy table ``OF08.01.01.01``).
They were generated on sheets keyed by exposure class alone, which is coarser —
one ``corporate`` sheet answered two published sheets, one ``retail_mortgage``
sheet four — so no figure on them could be assigned to a published sheet and
filed.

CRR IS NOT RE-KEYED YET. C 08.01 has its own published axis — exposure class
by own-estimates-or-not, with sovereign sheets and no "financial and large
corporates" — so it would be a second layout, not this one reused. When this
was decided no EBA taxonomy was held to lay it out against. The EBA's
reporting framework 3.0 taxonomy is now packaged (``rwa-filer`` release 3.0.1)
and a CRR estate is filed on it (``filing/canonical.py``), so a re-key could
now be held to its publisher as the Basel 3.1 one is
(``tests/contracts/test_of08_published_sheets.py``). Until it is, the CRR
sheets stay keyed by exposure class, with no Total sheet, and a figure on a
class the EBA splits by own estimates has no single published sheet: it is
listed as ``sheet_coarser_than_published_axis`` and stops a CRR filing unless
the caller writes it incomplete on purpose.

SUPERVISORY SLOTTING. The slotting row (0080) "shall only apply to the exposure
sub-class 'corporate - specialised lending'" (Annex II §3.3.3), and the template
has it on two sheets: 0010 "Specialised Lending (FIRB approach or slotting
approach)" and the FIRB-and-slotting Total 0002. ``boe_b1041`` requires it to be
REPORTED on those two and ``boe_b0206`` requires it EMPTY on every other. So a
slotting leg is on sheet 0010 (``irb_sheets``), and on those two sheets row 0080
is a zero, never empty, when the firm has no slotting exposure
(``REPORTED_ROWS``). OF 08.02, 08.03 and 08.05 exclude slotting altogether
(§3.3.4 ¶77A, §3.3.5.1 ¶77), so their sheet 0010 is F-IRB specialised lending
alone.

WHAT A TOTAL SHEET CONTAINS. Annex II says only that "The Total template must be
reported for the FIRB and the slotting approaches and, separately for the AIRB
approach". The Bank's rules say what that is wherever a figure can be added up:
``boe_b0748`` — the AIRB Total equals the sum of the AIRB sheets — and
``boe_b0749`` for the FIRB-and-slotting Total, each over a listed set of
columns (``boe_b0749``'s list is the shorter: it omits seventeen of
``boe_b0748``'s, among them 0250 and 0300). So a Total is the CELL-BY-CELL SUM OF ITS
CLASS SHEETS (the C 07.00 decision, ``c07_sheet_scope.c07_total_sheet``, for the same
reason: every row is evaluated per sheet over that sheet's own population and
basis, so the sum of the sheets is the only total consistent with them). Three
kinds of cell are not a sum:

- AN EXPOSURE-WEIGHTED AVERAGE cannot be added up. Neither rule lists PD (0010)
  or LGD (0230 / 0240). On a Total such a cell is the average over the
  exposures the Total covers that CARRY the parameter, weighted as the sheets
  weight it and measured over each sheet's own plan, so a sheet that does not
  report the cell contributes nothing to it. A leg with no value is left out,
  not averaged in as a zero: the engine seals no LGD and no maturity on a
  slotting leg, Annex II keeps slotting out of both columns (below), and on the
  FIRB-and-slotting Total a slotting leg sits beside the F-IRB legs of every
  other sheet.
- COLUMN 0250 IS LISTED BY ``boe_b0748`` AND IS AN AVERAGE ALL THE SAME. Annex II
  defines it as the exposure-weighted average maturity in days. A sum of
  averages is not a figure, so the AIRB Total reports the average and
  ``boe_b0748`` breaks on column 0250 wherever two AIRB sheets report a
  maturity — a limit of the published rule, not a number to manufacture. A
  RETAIL sheet reports none (next paragraph), so the A-IRB Total's maturity is
  the average over its non-retail legs, and a Total of retail sheets alone
  reports none.
- A RATE DERIVED FROM OTHER CELLS (OF 08.05 column 0040, the observed default
  rate) is re-derived from the Total's own counts.

COLUMNS 0010, 0230 / 0240 AND 0250 ON A CLASS SHEET FOLLOW THE SAME RULE
(recorded fixes 2026-11-16, PD, and 2026-11-17, LGD and maturity). Each is the
exposure-weighted average of its parameter over the row's legs that CARRY it
(``parameter_average``, weighted by ``parameter_weight``: the exposure value
where the leg carries the parameter, else null); a slotting leg is left out,
not averaged in as a zero, so a row of slotting exposure alone reports none of
the three, and a row that holds F-IRB specialised lending beside slotting (both
are on Basel 3.1 sheet 0010 and on the CRR ``specialised_lending`` sheet; the
classifier slots only exposure class specialised lending) reports the F-IRB
legs' figure, not a diluted one.

The PD a row reports is the post-input-floor PD (``pd_floored``,
``pd_average``). (``pd_floored`` is sealed by the
IRB formula path only — ``engine/irb/formulas.py`` and ``engine/irb/transforms.py``
— as the larger of the input PD and the floor, so every F-IRB / A-IRB leg
carries one and no slotting leg does.) CRR Annex II C 08.01 column 0010
defines the aggregate ("the exposure weighted average of the PDs assigned to
the obligor grades or pools included in the aggregation ... The exposure value
(column 0110) shall be used"); PS1/26 Annex II gives OF 08.01 column 0010 no
instruction of its own (its column table starts at 0020) and defines OF 08.02's
and OF 09.02's PD columns by reference to it. Post-floor because that is what
OF 08.02 column 0010 and OF 09.02 column 0080 report and what ``boe_b0356``
("PD floor for these exposures is 0.05%") checks. The PS1/26 Annex I template
shades column 0010 on rows 0080 (slotting) and 0170 (free deliveries), and the
PRA001 taxonomy has no cell there: a PD filed on row 0080 is refused. One
definition for both regimes — under CRR a slotting-only row used to report a
PD of 0.0, which is not a PD.

LGD and maturity are excluded from slotting by the instruction itself, not by
an absence of risk-weight dependence: maturity sets a slotting risk weight in
both regimes (PS1/26 Art. 153(5)(d), "if less than 2.5 years remain until
maturity"; CRR Art. 153(5) Table 1). PS1/26 Annex II §3.3.3 p.111, column 0230:
"Data shall not be reported for specialised lending exposures subject to the
slotting approach"; column 0250: "This column shall therefore not be filled in
for the exposure class 'retail' or for exposures subject to the slotting
approach". Reg (EU) 2021/451 Annex II says the same of C 08.01 column 0230
(p.103: "Data shall not be reported for specialised lending exposures referred
to in Article 153(5) CRR") but of column 0250 names retail only (p.104: "That
means that this column shall not be filled in for the exposure class
'retail'"). The CRR cell is left out all the same, because the engine seals no
Article 162 maturity on a slotting leg — one definition for both regimes, as
column 0010 has; whether CRR C 08.01 should report a slotting maturity is open
(IMPLEMENTATION_PLAN.md P2.104). The exclusion is per LEG, not per sheet: sheet
0010 also holds F-IRB specialised lending, whose LGD and maturity are reported,
so binding the column to no figure on the sheet (``sheet_spec``, the retail
mechanism below) would blank them.

WHAT A SHEET DOES NOT REPORT (recorded fix 2026-11-16). Two kinds of cell are
left out, by different mechanisms:

- COLUMNS ANNEX II SAYS NOT TO FILL ON A SHEET, both bound to no figure in the
  sheet's own spec (``sheet_spec``), so a Total built from the sheets averages
  or sums only what they report. Column 0250 on a RETAIL sheet, both regimes,
  C / OF 08.01 and 08.02 — PS1/26 Annex II p.111: "This data shall not be
  reported for the exposure values for which the maturity is not an element in
  the calculation of risk-weighted exposure amounts. This column shall therefore
  not be filled in for the exposure class 'retail' or for exposures subject to
  the slotting approach" (Reg (EU) 2021/451 Annex II p.104 says the same of
  C 08.01; OF / C 08.02 inherit it: "0010-0300 Instructions for each of these
  columns are the same as for the corresponding numbered columns in [OF] CR IRB
  1 template"). C 08.03 column 0080 already applied it (``c08_03_cells``).
  Column 0254 on a sheet relating to the F-IRB or slotting approach (a sheet
  that adds into the FIRB-and-slotting Total), Basel 3.1 — Annex II p.112:
  "This column shall not be reported for sheets relating to the FIRB approach
  or the slotting approach"; the adjustment is Art. 166D(6)'s, an A-IRB one.
  The taxonomy publishes both cells all the same, so only the instruction says
  to leave them out.
- CELLS THE PUBLISHED OF 08.01 SHEET DOES NOT HAVE (Basel 3.1), declared per
  sheet in ``corep/of08_published_cells.py`` and held to the PRA001 taxonomy.
  The generator computes them — a reported cell is often a formula over one,
  and the Totals are sums of the class sheets — and ``reported_sheets`` blanks
  them on every sheet AS ITS LAST STEP, AFTER the Totals are built. The order
  is load-bearing: r0017 / r0020 c0035 are missing on sheet 0019 only, and the
  PRA "requests that firms report this data in the total AIRB sheet s0001 but
  do not report it separately" (known-issues log item 25), so blanking first
  would drop it from Total 0001 too. Each Total is then blanked by its own
  sheet's grid.

The obligor count (0300) is summed on both Totals: an obligor with exposures on
two sheets is counted on each, as the sheets count it. ``boe_b0748`` lists it;
``boe_b0749`` does not, and the FIRB-and-slotting Total is summed the same way
so the two Totals are one definition.

A cell no sheet reports is EMPTY on the Total, never zero. A Total is reported
only where one of its sheets is: a firm on one approach reports one Total
(Annex II §3.3.1 ¶75).

A SHEET THAT IS NOT ON THE PUBLISHED AXIS — an A-IRB institution, an IRB
sovereign (``irb_sheets``) — is still reported, is counted in its approach's
Total, and is recorded as an error on the bundle. OF 02.00's approach rows count
the same legs (``c02._warn_if_a_breakdown_strands``), and the A-IRB Total is one
data point with OF 02.00 row 0310, so leaving them out of the Total would file
one data point with two values. The published rule then says what it should:
``boe_b0748`` fails by exactly the amount Basel 3.1 has no sheet for.

A Total sheet has no execution plan: it is built from its sheets, and
``lineage.summed_sheet_reason`` tells a reader so.

References:
- PRA PS1/26 Annex I OF 08.01 (column 0010); Annex II §3.3.1-§3.3.5, §3.3.7
  (OF 08.01 / 08.02 / 08.03 / 08.05)
- Reg (EU) 2021/451 Annex II §3.3 (C 08.01-08.05, the CRR sheets)
- PRA PS1/26 Annex II §3.3.3 columns 0230 / 0250 (p.111) and 0254 (p.112),
  §3.3.4 (p.118); Reg (EU) 2021/451 Annex II C 08.01 columns 0230 (p.103) and
  0250 (p.104); PS1/26 Art. 153(5)(d)
- Bank of England Banking Taxonomy v4.1.1: ``boe_b0206``, ``boe_b0356``,
  ``boe_b0410``, ``boe_b0748``, ``boe_b0749``, ``boe_b0749_1``, ``boe_b1041``;
  known-issues log (November 2026) item 25
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final

import polars as pl
from watchfire import cites

from rwa_calc.reporting.cellspec import CellSpec, Formula, Sum, TemplateSpec, WeightedAvg, execute
from rwa_calc.reporting.corep import c02_rows, irb_sheets
from rwa_calc.reporting.corep.of08_published_cells import get_c08_01_unreported_cells
from rwa_calc.reporting.corep.pd_scale import UNASSIGNED, published_row_refs
from rwa_calc.reporting.corep.postpass import blank_unreported_cells
from rwa_calc.reporting.corep.templates import PD_BANDS
from rwa_calc.reporting.kernel import (
    TwoBasis,
    class_keys,
    pick,
    population_flags,
)
from rwa_calc.reporting.kernel.bases import (
    ORIGIN_APPROACH_SOURCE,
    POST_APPROACH_SOURCE,
    POST_CLASS_SOURCE,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from rwa_calc.reporting.cellspec import RowPredicate
    from rwa_calc.reporting.plans import SheetPlan

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

IRB_APPROACHES: Final[tuple[str, ...]] = (
    irb_sheets.FIRB,
    irb_sheets.AIRB,
    irb_sheets.SLOTTING,
)

#: The C 08 two-basis discriminators. The mechanism — derived boolean columns
#: rather than ``RowPredicate`` fields, and why that is the only shape the post
#: basis can DEGRADE in — lives in ``reporting/kernel/bases.py``, shared with
#: C 07.00. C 08.01-03 opt into the two-basis population; C 08.04/05 keep
#: ``irb_population``'s origin-only default.
BASIS: Final = TwoBasis("c08")

#: OF 08.01 rows that are REPORTED on a sheet even with nothing in them — a
#: zero, where every other empty row is rendered empty. The slotting row, on the
#: two sheets the template has it on (module docstring).
REPORTED_ROWS: Final[dict[str, frozenset[str]]] = {
    irb_sheets.SLOTTING_SHEET_KEY: frozenset({"0080"}),
    irb_sheets.TOTAL_FIRB_SLOTTING_KEY: frozenset({"0080"}),
}

#: The parameters C / OF 08.01-08.02 report as exposure-weighted averages — the
#: post-input-floor PD (column 0010), either LGD carrier (0230 / 0240) and the
#: maturity (0250). Each is averaged over the legs that CARRY it, weighted by
#: ``parameter_weight``: a leg's exposure value where it carries the parameter,
#: else null, so a leg with no value weighs nothing (module docstring).
AVERAGED_PARAMETERS: Final[tuple[str, ...]] = (
    "pd_floored",
    "lgd_floored",
    "lgd_input",
    "irb_maturity_m",
)

#: The PD column 0010 reports, the maturity column 0250 reports (in years; the
#: column is in days), and the exposure value (column 0110) every average is
#: weighted by.
_PD: Final = "pd_floored"
_MATURITY_YEARS: Final = "irb_maturity_m"
_DAYS_PER_YEAR: Final = 365.0
_EXPOSURE_VALUE: Final = "ead_final"

_TOTAL_KEYS: Final[tuple[str, ...]] = tuple(
    key for _code, key, _label, _tab in irb_sheets.B31_TOTAL_SHEETS
)
_TOTAL_LABELS: Final[dict[str, str]] = {
    key: label for _code, key, label, _tab in irb_sheets.B31_TOTAL_SHEETS
}

_LABEL_COLS: Final[tuple[str, str]] = ("row_ref", "row_name")

#: The C / OF 08.01-08.02 columns a sheet may not report (module docstring):
#: the maturity on a retail sheet, the unrecognised exposure adjustment on an
#: F-IRB or slotting sheet.
_MATURITY: Final = "0250"
_UNRECOGNISED_EXPOSURE: Final = "0254"

# Rows that sort after every other on a Total: the residual for a leg with no
# grade or an out-of-scale PD (the C 08.02 label and the C 08.03 / 08.05 code).
_TRAILING_ROWS: Final[frozenset[str]] = frozenset({UNASSIGNED, "9999"})


# =============================================================================
# The population
# =============================================================================


def irb_population(
    results: pl.LazyFrame, cols: set[str], *, both_bases: bool = False
) -> pl.LazyFrame:
    """The IRB book (retired _filter_by_irb_approach): F-IRB/A-IRB/slotting.

    ``both_bases`` selects WHICH IRB book. The default is the ORIGIN-approach one
    — the obligor's own book, which is what C 08.04/05 read. C 08.01/02/03
    take the UNION of it and the POST-substitution book, tagged with
    ``c08_pop_origin`` / ``c08_pop_post`` so each cell reads its own basis (see
    the ``corep/c08.py`` module docstring). A leg with no substitution is in
    both, which is why the split is number-neutral on a book that never
    substitutes.

    The post book is a SUBSET of the origin one here, unlike C 07.00's:
    ``aggregator._post_crm_approach_expr`` maps an SA guarantor to the SA literal
    and everything else to the obligor's own approach, so an IRB-origin leg can
    only LEAVE the IRB population post-substitution (to an SA guarantor) and an
    SA-origin leg can never enter it. No dedupe is needed, and the row-0070/0080
    approach-partition terms — which key ``reporting_approach_origin`` — stay a
    valid partition of the post population.
    """
    tagged = results.with_columns(population_flags(BASIS, cols, IRB_APPROACHES))
    if both_bases:
        return tagged.filter(pl.col(BASIS.pop_origin) | pl.col(BASIS.pop_post))
    return tagged.filter(pl.col(BASIS.pop_origin)).drop(BASIS.pop_origin, BASIS.pop_post)


def non_slotting(
    results: pl.LazyFrame, cols: set[str], *, both_bases: bool = False
) -> pl.LazyFrame:
    """The IRB book less supervisory slotting — what C 08.02-08.05 report."""
    irb = irb_population(results, cols, both_bases=both_bases)
    approach_col = pick(cols, "reporting_approach_origin", "approach")
    if approach_col is not None:
        return irb.filter(pl.col(approach_col) != irb_sheets.SLOTTING)
    return irb


# =============================================================================
# The sheet keys
# =============================================================================


@cites("PS1/26, paragraph 1.3")
def sheet_keys(cols: set[str], origin_class_col: str, framework: str) -> list[pl.Expr]:
    """The two sheet-key columns of a leg — the obligor's sheet and the guarantor's.

    Basel 3.1 keys the published class-and-approach sheet on each basis: the
    origin key from the obligor's own approach and class, the post key from the
    post-substitution pair, its class passed through
    ``irb_sheets.placeable_irb_class`` exactly as OF 02.00 passes it. CRR keys
    the exposure class (module docstring). C 08 applies no other key transform —
    no specialised-lending merge, unlike C 07.00.

    The post key degrades to the origin key on a frame that seals no
    post-substitution column, which is what makes the two-basis split
    number-neutral wherever nothing substitutes. Each basis reads the other's
    approach where its own is not sealed, exactly as ``population_flags`` admits
    it; a frame with no approach at all has an empty IRB population, so its keys
    are never read and it takes the class keys.
    """
    approaches = [name for name in (ORIGIN_APPROACH_SOURCE, POST_APPROACH_SOURCE) if name in cols]
    if framework != c02_rows.FRAMEWORK_BASEL_3_1 or not approaches:
        return class_keys(BASIS, cols, origin_class_col)
    origin_approach, post_approach = approaches[0], approaches[-1]
    post_class = POST_CLASS_SOURCE if POST_CLASS_SOURCE in cols else origin_class_col
    return [
        irb_sheets.sheet_key_expr(cols, pl.col(origin_approach), pl.col(origin_class_col)).alias(
            BASIS.class_origin
        ),
        irb_sheets.sheet_key_expr(
            cols,
            pl.col(post_approach),
            irb_sheets.placeable_irb_class(post_class, origin_class_col, post_approach),
        ).alias(BASIS.class_post),
    ]


def inflow_sheet_key(
    cols: set[str], origin_class_col: str, framework: str
) -> Callable[[str], pl.Expr] | None:
    """How a substitution inflow's destination class becomes a destination SHEET.

    ``None`` under CRR, where the destination is the guarantor's class. Under
    Basel 3.1 the covered part lands on the sheet its exposure value and RWEA
    land on — the post-basis key of ``sheet_keys``, read over the guarantor's
    class — so an inflow can never open a sheet of its own beside them.
    """
    if framework != c02_rows.FRAMEWORK_BASEL_3_1:
        return None
    approach = pick(cols, POST_APPROACH_SOURCE) or pick(cols, ORIGIN_APPROACH_SOURCE)
    if approach is None:
        # No approach at all: the IRB population is empty and nothing can arrive.
        return lambda _class_col: pl.lit(None, dtype=pl.String)
    return lambda class_col: irb_sheets.sheet_key_expr(
        cols,
        pl.col(approach),
        irb_sheets.placeable_irb_class(class_col, origin_class_col, approach),
    )


# =============================================================================
# The Total sheets
# =============================================================================


def c08_class_sheets(sheets: Mapping[str, pl.DataFrame]) -> dict[str, pl.DataFrame]:
    """The class sheets of an OF 08 template — everything but the two Totals.

    A Total is the sum of these, so anything that ADDS THE SHEETS UP (a tie-out
    against C 02.00 or OV1, a conservation check against the population) must
    read this view; adding the whole template counts every exposure twice.
    """
    return {key: sheet for key, sheet in sheets.items() if key not in _TOTAL_KEYS}


@cites("PS1/26, paragraph 1.3")
def with_total_sheets(
    template: str,
    sheets: dict[str, pl.DataFrame],
    plans: Mapping[str, SheetPlan],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """``sheets`` with the published Total sheets added in front (Basel 3.1).

    ``sheets`` is one template's generated class sheets and ``plans`` the plans
    they were executed from, keyed alike; ``template`` names it (``"C08.01"``)
    and selects its ``_TOTAL_POLICIES`` entry. Each Total is built from the class
    sheets that add into it (module docstring); a sheet outside the published
    axis is counted in its approach's Total and recorded on ``errors``. CRR, and
    a template that produced nothing, are returned unchanged.
    """
    if framework != c02_rows.FRAMEWORK_BASEL_3_1 or not sheets:
        return sheets
    policy = _TOTAL_POLICIES[template]
    groups: dict[str, list[str]] = {}
    for key in sheets:
        place = irb_sheets.place_of(key)
        if not place.published:
            _record_off_axis(template, key, place.total, errors)
        if place.total is not None:
            groups.setdefault(place.total, []).append(key)
    totals: dict[str, pl.DataFrame] = {}
    for total_key in _TOTAL_KEYS:
        members = [key for key in groups.get(total_key, []) if sheets[key].height > 0]
        if members:
            totals[total_key] = _total_sheet(
                [sheets[key] for key in members],
                [plans[key] for key in members],
                row_order=policy.row_order(framework),
                rederived=policy.rederived,
                zero_rows=policy.reported_rows.get(total_key, frozenset()),
            )
    return {**totals, **sheets}


# =============================================================================
# What a sheet reports
# =============================================================================


def sheet_plans(
    template: str, plans: Mapping[str, SheetPlan], framework: str
) -> dict[str, SheetPlan]:
    """``plans`` as each sheet reports them — C / OF 08.01 and 08.02.

    Each plan takes its sheet's own spec (``sheet_spec``), carries the cells its
    published sheet does not have (``unreported_cells``) — which
    ``reported_sheets`` blanks and ``lineage.describe_cell`` describes as kind
    ``unreported`` — and keeps the rows reported even when empty
    (``REPORTED_ROWS``) out of the empty-row pass, with its inflow rows.
    """
    reported_rows = _TOTAL_POLICIES[template].reported_rows
    return {
        key: replace(
            plan,
            spec=sheet_spec(plan.spec, key),
            inflow_rows=plan.inflow_rows | reported_rows.get(key, frozenset()),
            unreported=unreported_cells(template, framework, key),
        )
        for key, plan in plans.items()
    }


def sheet_spec(spec: TemplateSpec, sheet_key: str) -> TemplateSpec:
    """The shared C / OF 08.01-08.02 spec as sheet ``sheet_key`` reports it.

    A retail sheet binds no maturity (column 0250) and a sheet relating to the
    F-IRB or slotting approach no unrecognised exposure adjustment (column 0254)
    — each cell becomes a ``Formula`` with no figure, as C 08.03's retail column
    0080 is (module docstring, "What a sheet does not report"). Because the
    cell is no longer a ``WeightedAvg``, a Total leaves the sheet out of its
    average (``_averaged_cells``). Every other sheet keeps ``spec`` unchanged.
    """
    place = irb_sheets.place_of(sheet_key)
    unbound = {
        _MATURITY: place.retail,
        _UNRECOGNISED_EXPOSURE: place.total == irb_sheets.TOTAL_FIRB_SLOTTING_KEY,
    }
    if not any(unbound.values()):
        return spec
    cells = {
        address: _NOT_REPORTED if unbound.get(address[1], False) else cell
        for address, cell in spec.cells.items()
    }
    return replace(spec, cells=cells)


def unreported_cells(template: str, framework: str, sheet_key: str) -> Mapping[str, frozenset[str]]:
    """Row ref -> the column refs ``template``'s published sheet ``sheet_key``
    has no cell for: the OF 08.01 declaration; nothing for the other templates."""
    declaration = _UNREPORTED.get(template)
    return {} if declaration is None else declaration(framework, sheet_key)


def reported_sheets(  # noqa: PLR0913 - with_total_sheets' inputs plus the switch
    template: str,
    sheets: dict[str, pl.DataFrame],
    plans: Mapping[str, SheetPlan],
    framework: str,
    errors: list[str],
    *,
    totals: bool,
) -> dict[str, pl.DataFrame]:
    """The sheets ``template`` reports: its class sheets, its Total sheets when
    ``totals`` (``with_total_sheets``), and on every one of them only the cells
    its published sheet has.

    The blanking is the LAST step, after the Totals are summed from the
    unblanked class sheets, and each Total is blanked by its own sheet's grid —
    the order known-issues log item 25 needs (module docstring).
    """
    reported = with_total_sheets(template, sheets, plans, framework, errors) if totals else sheets
    return {
        key: blank_unreported_cells(frame, unreported_cells(template, framework, key))
        for key, frame in reported.items()
    }


# =============================================================================
# The averaged parameters (columns 0010, 0230 / 0240, 0250)
# =============================================================================


def parameter_weight(parameter: str) -> str:
    """The derived column ``parameter``'s average is weighted by: a leg's exposure
    value where it carries ``parameter``, else null (``parameter_weight_exprs``)."""
    return f"c08_weight_{parameter}"


def parameter_weight_exprs(cols: set[str]) -> list[pl.Expr]:
    """The ``parameter_weight`` column of every ``AVERAGED_PARAMETERS`` member the
    frame seals; nothing on a frame without the exposure value.

    ``cols`` is the frame's columns before the derived ones are added.
    """
    if _EXPOSURE_VALUE not in cols:
        return []
    return [
        pl.when(pl.col(parameter).is_not_null())
        .then(pl.col(_EXPOSURE_VALUE))
        .alias(parameter_weight(parameter))
        for parameter in AVERAGED_PARAMETERS
        if parameter in cols
    ]


def parameter_average(parameter: str, *, scale: float = 1.0) -> WeightedAvg:
    """The binding of an averaged-parameter column: the exposure-weighted average
    of ``parameter`` over the legs that carry it (module docstring).

    Weighted by ``parameter_weight(parameter)``, which ``parameter_weight_exprs``
    derives on a frame that seals ``parameter`` and ``ead_final``. On any other
    frame one of the two columns is absent, and a ``WeightedAvg`` over an absent
    column is an empty cell.
    """
    return WeightedAvg(parameter, weight=parameter_weight(parameter), scale=scale)


def pd_average() -> WeightedAvg:
    """Column 0010: the post-input-floor PD over the legs that carry a PD (CRR
    Annex II C 08.01 column 0010, PS1/26 Annex I OF 08.01 column 0010)."""
    return parameter_average(_PD)


def maturity_average() -> WeightedAvg:
    """Column 0250: the maturity in days over the legs that carry one (PS1/26
    Annex II p.111; ``irb_maturity_m`` is in years despite its suffix)."""
    return parameter_average(_MATURITY_YEARS, scale=_DAYS_PER_YEAR)


def no_figure(_cells: Mapping[str, float | None], _prior_available: bool) -> None:
    """The ``Formula`` of a cell that reports no figure: a column a sheet does not
    report, or one the template defines as empty. The one home for the C 08
    family (OF 08.01's unreported cells, C 08.03, C 08.06)."""
    return None


# =============================================================================
# Private helpers
# =============================================================================


def _layout_order(_framework: str) -> Sequence[str]:
    """No published order to impose: every sheet of the template has one layout."""
    return ()


def _pd_band_order(_framework: str) -> Sequence[str]:
    """The C 08.02 PD-band labels in scale order (firm grades follow, as first seen)."""
    return [label for _lower, _upper, label in PD_BANDS]


@dataclass(frozen=True)
class _TotalPolicy:
    """How one template's Total sheets are built.

    Attributes:
        row_order: The published row order of a template whose sheets report
            different rows. Rows it does not name keep the order they are first
            seen in.
        rederived: Columns whose ``Formula`` cell is re-applied to the Total's
            own row instead of summed (a rate over two counts).
        reported_rows: Per Total key, the rows that are a zero and never empty.
    """

    row_order: Callable[[str], Sequence[str]] = _layout_order
    rederived: frozenset[str] = frozenset()
    reported_rows: Mapping[str, frozenset[str]] = field(default_factory=dict)


_TOTAL_POLICIES: Final[dict[str, _TotalPolicy]] = {
    "C08.01": _TotalPolicy(reported_rows=REPORTED_ROWS),
    "C08.02": _TotalPolicy(row_order=_pd_band_order),
    "C08.03": _TotalPolicy(row_order=published_row_refs),
    # Column 0040 is the observed default rate (0030 / 0020) and column 0050
    # copies it where no historical rate is supplied: rates, not amounts.
    "C08.05": _TotalPolicy(row_order=published_row_refs, rederived=frozenset({"0040", "0050"})),
}


_NOT_REPORTED: Final = CellSpec(Formula(refs=(), fn=no_figure))

#: Template -> its declaration of the cells each published sheet lacks.
_UNREPORTED: Final[dict[str, Callable[[str, str], Mapping[str, frozenset[str]]]]] = {
    "C08.01": get_c08_01_unreported_cells,
}


def _record_off_axis(template: str, key: str, total_key: str | None, errors: list[str]) -> None:
    """Record a generated sheet the published axis has no code for."""
    counted = "no Total" if total_key is None else f"'{_TOTAL_LABELS[total_key]}'"
    message = (
        f"{template}: sheet '{key}' is an (approach, exposure class) pair the published "
        f"Basel 3.1 axis has no sheet for (PS1/26 Art. 147A); reported outside the "
        f"published axis and counted in {counted}"
    )
    errors.append(message)
    logger.warning("%s", message)


def _total_sheet(
    frames: list[pl.DataFrame],
    plans: list[SheetPlan],
    *,
    row_order: Sequence[str],
    rederived: frozenset[str],
    zero_rows: frozenset[str],
) -> pl.DataFrame:
    """One Total: its class sheets added up, averaged where a cell is an average."""
    schema = frames[0].schema
    value_cols = [name for name in schema if name not in _LABEL_COLS and schema[name].is_numeric()]
    sheet_rows = [{row["row_ref"]: row for row in frame.iter_rows(named=True)} for frame in frames]
    names: dict[str, str] = {}
    for rows in sheet_rows:
        for ref, row in rows.items():
            names.setdefault(ref, row["row_name"])
    averages = _averaged_cells(sheet_rows, plans)
    formulas = _formula_cells(plans, rederived)
    populated = {
        col
        for col in value_cols
        if any(row.get(col) is not None for rows in sheet_rows for row in rows.values())
    }

    out: list[dict[str, object]] = []
    for ref in _ordered(list(names), row_order):
        record: dict[str, object] = dict.fromkeys(schema)
        record["row_ref"] = ref
        record["row_name"] = names[ref]
        for col in value_cols:
            if (ref, col) in averages:
                record[col] = averages[(ref, col)]
                continue
            reported = [
                value for rows in sheet_rows if (value := rows.get(ref, {}).get(col)) is not None
            ]
            if reported:
                record[col] = float(sum(reported))
            elif ref in zero_rows and col in populated:
                record[col] = 0.0
        cells = {col: _number(record[col]) for col in value_cols}
        for col in value_cols:
            formula = formulas.get((ref, col))
            if formula is not None:
                record[col] = formula.fn(cells, False)
        for name in schema:
            if name not in _LABEL_COLS and name not in value_cols:
                record[name] = names[ref]  # the C 08.02 row label column
        out.append(record)
    return pl.DataFrame(out, schema=schema)


def _averaged_cells(
    sheet_rows: list[dict[str, dict[str, object]]], plans: list[SheetPlan]
) -> dict[tuple[str, str], float | None]:
    """Each exposure-weighted-average cell of the Total, over all its sheets.

    The average is taken over the legs the Total covers that CARRY the averaged
    parameter: per sheet, the weighted sum of the parameter and the sum of the
    weight over the legs of that cell where the parameter is reported, measured
    by executing the sheet's own plan over its own rows. A leg with no value is
    left out rather than averaged in as a zero — a slotting exposure has no
    maturity and no LGD (Annex II column 0250: "not be filled in ... for
    exposures subject to the slotting approach"), and on the FIRB-and-slotting
    Total it sits beside the F-IRB legs of every other sheet. A sheet that
    reports no value in the cell (it binds no average there, or the row is
    empty) contributes nothing.
    """
    numerators: dict[tuple[str, str], float] = {}
    denominators: dict[tuple[str, str], float] = {}
    averaged: set[tuple[str, str]] = set()
    for rows, plan in zip(sheet_rows, plans, strict=True):
        bindings = {
            address: (cell.binding, cell.predicate)
            for address, cell in plan.spec.cells.items()
            if isinstance(cell.binding, WeightedAvg)
        }
        if not bindings:
            continue
        averaged.update(bindings)
        measured = _weighted_sums(plan, bindings)
        for address in bindings:
            ref, col = address
            numerator, denominator = measured.get(address, (0.0, 0.0))
            if rows.get(ref, {}).get(col) is None or not denominator:
                continue
            numerators[address] = numerators.get(address, 0.0) + numerator
            denominators[address] = denominators.get(address, 0.0) + denominator
    return {
        address: (numerators[address] / denominators[address] if address in denominators else None)
        for address in averaged
    }


def _weighted_sums(
    plan: SheetPlan, bindings: Mapping[tuple[str, str], tuple[WeightedAvg, RowPredicate | None]]
) -> dict[tuple[str, str], tuple[float, float]]:
    """Per ``WeightedAvg`` cell of one sheet: the scaled weighted sum of its
    parameter and the sum of its weight, over the legs where the parameter is
    reported.

    Executes ``plan`` with each cell replaced by two ``Sum`` cells over derived
    columns, under the cell's own predicate — so the legs are exactly the legs
    the sheet's own cell reads.
    """
    present = set(plan.frame.columns)
    derived: dict[WeightedAvg, tuple[str, str]] = {}
    exprs: list[pl.Expr] = []
    cells: dict[tuple[str, str], CellSpec] = {}
    for (ref, col), (binding, predicate) in bindings.items():
        if binding.col not in present or binding.weight not in present:
            continue
        if binding not in derived:
            names = (f"_c08_total_n{len(derived)}", f"_c08_total_d{len(derived)}")
            weight = pl.when(pl.col(binding.col).is_not_null()).then(pl.col(binding.weight))
            exprs.append((pl.col(binding.col) * weight * binding.scale).alias(names[0]))
            exprs.append(weight.alias(names[1]))
            derived[binding] = names
        numerator, denominator = derived[binding]
        cells[(ref, f"{col}n")] = CellSpec(Sum(numerator), predicate=predicate)
        cells[(ref, f"{col}d")] = CellSpec(Sum(denominator), predicate=predicate)
    if not cells:
        return {}
    spec = TemplateSpec(
        name=plan.spec.name,
        rows=plan.spec.rows,
        column_refs=tuple(sorted({col for _row, col in cells})),
        cells=cells,
        predicate=plan.spec.predicate,
        empty_cell="zero",
    )
    executed = {
        row["row_ref"]: row
        for row in execute(spec, plan.frame.with_columns(exprs), plan.ctx).iter_rows(named=True)
    }
    return {
        (ref, col): (
            float(executed[ref].get(f"{col}n") or 0.0),
            float(executed[ref].get(f"{col}d") or 0.0),
        )
        for ref, col in bindings
        if ref in executed and f"{col}d" in executed[ref]
    }


def _formula_cells(
    plans: list[SheetPlan], rederived: frozenset[str]
) -> dict[tuple[str, str], Formula]:
    """The ``Formula`` cells a Total re-applies to its own row, by address."""
    formulas: dict[tuple[str, str], Formula] = {}
    if not rederived:
        return formulas
    for plan in plans:
        for (ref, col), cell in plan.spec.cells.items():
            if col in rederived and isinstance(cell.binding, Formula):
                formulas.setdefault((ref, col), cell.binding)
    return formulas


def _number(value: object) -> float | None:
    """A Total's cell as a formula reads it: a number, or None where empty."""
    return float(value) if isinstance(value, int | float) else None


def _ordered(rows: list[str], row_order: Sequence[str]) -> list[str]:
    """``rows`` in published order: the named order, then first seen, residual last."""
    rank = {ref: position for position, ref in enumerate(row_order)}
    seen = {ref: position for position, ref in enumerate(rows)}
    return sorted(
        rows, key=lambda ref: (ref in _TRAILING_ROWS, rank.get(ref, len(rank)), seen[ref])
    )
