"""Reconcile C08.04.01.01 to a dated IRB movement ledger (PRA Annex II §3.3.6)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

import polars as pl
from watchfire import cites

from rwa_calc.reporting.cellspec import CellSpec, Formula, PriorPeriod, Sum, TemplateSpec, execute
from rwa_calc.reporting.corep.c08_sheets import non_slotting
from rwa_calc.reporting.corep.templates import C08_04_ROWS, get_c08_04_columns
from rwa_calc.reporting.kernel import available_columns, own_rwea, pick, with_own_rwea_as
from rwa_calc.reporting.metadata import ReportingContext
from rwa_calc.reporting.plans import SheetPlan

_C08_04_RWA_LADDER: tuple[str, ...] = ("rwa_final", "rwa")

DRIVER_ROWS: Final = {
    "asset_size": "0020",
    "asset_quality": "0030",
    "model_updates": "0040",
    "methodology_policy": "0050",
    "acquisitions_disposals": "0060",
    "foreign_exchange": "0070",
    "other": "0080",
}


@dataclass(frozen=True)
class IRBMovement:
    """One signed, independently attributed movement in reporting-currency units."""

    cause: str
    amount: Decimal
    source_reference: str


@dataclass(frozen=True)
class IRBMovementBridge:
    """Approved reconciliation for one entity, basis and pair of reporting dates."""

    previous_date: date
    reference_date: date
    reporting_entity: str
    reporting_basis: str
    opening: Decimal
    closing: Decimal
    movements: tuple[IRBMovement, ...]

    def validate_scope(self, reference_date: date, entity: str | None, basis: str | None) -> None:
        """Reject a bridge from another date, entity or consolidation basis."""
        if (
            self.reference_date != reference_date
            or (entity and entity != self.reporting_entity)
            or (basis and basis != self.reporting_basis)
        ):
            raise ValueError("IRB movement bridge and reporting run have different dates or scopes")

    def values(self, closing: float, opening: float | None) -> dict[str, float]:
        """Validate independent stocks, evidence and movements before reporting the drivers."""
        if not self.reporting_entity.strip() or not self.reporting_basis.strip():
            raise ValueError("IRB movement bridge requires entity and basis")
        if self.previous_date >= self.reference_date:
            raise ValueError("IRB movement bridge requires two successive reporting dates")
        if self.reference_date.month in (3, 6, 9, 12):
            quarter_start = self.reference_date.replace(month=self.reference_date.month - 2, day=1)
            if self.previous_date != quarter_start - timedelta(days=1):
                raise ValueError("IRB movement bridge must open at the prior quarter-end")
        if not self.opening.is_finite() or not self.closing.is_finite():
            raise ValueError("IRB movement bridge stocks must be finite")
        if (
            opening is None
            or abs(Decimal(str(opening)) - self.opening) > Decimal(".01")
            or abs(Decimal(str(closing)) - self.closing) > Decimal(".01")
        ):
            raise ValueError("IRB movement bridge stocks differ from the prior or current IRB book")
        values = dict.fromkeys(DRIVER_ROWS.values(), Decimal(0))
        references: set[str] = set()
        for movement in self.movements:
            if movement.cause not in DRIVER_ROWS or not movement.amount.is_finite():
                raise ValueError(
                    "IRB movement requires a recognised cause and finite signed amount"
                )
            reference = movement.source_reference.strip()
            if not reference or reference in references:
                raise ValueError("IRB movement requires a unique source line reference")
            references.add(reference)
            values[DRIVER_ROWS[movement.cause]] += movement.amount
        if self.opening + sum(values.values()) != self.closing:
            raise ValueError(
                "IRB movement bridge fails opening plus signed movements equals closing"
            )
        return {key: float(value) for key, value in values.items()}


def credit_book(data: pl.LazyFrame, cols: set[str]) -> pl.LazyFrame | None:
    """Post-substitution IRB credit risk, including slotting and excluding CCR."""
    approach = pick(cols, "reporting_approach", "reporting_approach_origin")
    if not approach:
        return None
    eligible = pl.col(approach).is_in(["foundation_irb", "advanced_irb", "slotting"])
    if "risk_type" in cols:
        eligible &= ~pl.col("risk_type").is_in(
            ["CCR_DERIVATIVE", "CCR_SFT", "CCR_DEFAULT_FUND"]
        ).fill_null(False)
    return data.filter(eligible)


def flow_statement(
    current: pl.LazyFrame,
    previous: pl.LazyFrame | None,
    bridge: IRBMovementBridge | None,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """The one published flow grid. A prior-only book has a zero closing balance."""

    def balance(data: pl.LazyFrame | None) -> tuple[int, float | None]:
        if data is None:
            return 0, None
        cols = set(data.collect_schema().names())
        book = credit_book(data, cols)
        rwa = own_rwea(cols, "rwa_final", "rwa_post_factor", "rwa")
        if book is None or not rwa:
            return 0, None
        count, total = book.select(pl.len(), pl.col(rwa).sum()).collect().row(0)
        return count, total

    current_count, closing = balance(current)
    previous_count, opening = balance(previous)
    if not current_count and not previous_count and bridge is None:
        return {}
    values = {"0010": opening, "0090": closing}
    if bridge:
        if closing is None:
            raise ValueError("IRB movement bridge requires a current IRB balance")
        values.update(bridge.values(closing, opening))
    elif opening is not None and (closing is None or abs(closing - opening) > 0.01):
        errors.append(
            "C08.04: supply the dated movement bridge to attribute the change in IRB RWEA."
        )
    frame = pl.DataFrame(
        {
            "row_ref": [r.ref for r in C08_04_ROWS],
            "row_name": [r.name for r in C08_04_ROWS],
            "0010": [values.get(r.ref) for r in C08_04_ROWS],
        },
        schema={"row_ref": pl.String, "row_name": pl.String, "0010": pl.Float64},
    )
    return {"TOTAL": frame}


def _c08_04_spec(cols: set[str], framework: str) -> TemplateSpec:
    """The C 08.04 flow spec (the CR8 clone): closing (row 0090, current
    period), opening (row 0010, a ``PriorPeriod`` binding) and residual (row
    0080, a ``Formula`` deriving from both). Shared by the reported generator
    (which threads a prior-period frame) and the lineage plan (the
    current-period view — no prior, so the opening/residual rows stay null and
    are refused by the drill-down exactly as CR8 refuses its rows 1/8). RWEA is
    the own-approach carrier over ``_C08_04_RWA_LADDER``."""
    rwa_col = own_rwea(cols, *_C08_04_RWA_LADDER)
    column_refs = tuple(col.ref for col in get_c08_04_columns(framework))
    rows = tuple(C08_04_ROWS)
    cells: dict[tuple[str, str], CellSpec] = {}
    if rwa_col is not None:
        cells[("0090", "0010")] = CellSpec(Sum(rwa_col))  # closing RWEA
        cells[("0010", "0010")] = CellSpec(PriorPeriod(Sum(rwa_col)))  # opening RWEA
        cells[("0080", "0010")] = CellSpec(
            Formula(refs=("0090", "0010"), fn=_c08_04_other_flow)  # signed residual
        )
    return TemplateSpec(
        name="c08_04", rows=rows, column_refs=column_refs, cells=cells, empty_cell="null"
    )


def c08_04_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the per-class C 08.04 execution plans for lineage (current period).

    The current-period view: no prior-period frame is threaded, so the opening
    (row 0010, a ``PriorPeriod`` cell) and residual (row 0080, a ``Formula``
    deriving from it) rows stay null — both are prior-period-derived, so lineage
    REFUSES them exactly as CR8 refuses its opening/residual rows (R20's refusal,
    free). Keys the per-class plans on the sealed ``reporting_class_origin``,
    identically to ``generate_c08_04``, and preserves its error contract. C 08.04
    carries no "(-)"-labelled deduction column, so ``negative_cols`` is empty.
    """
    if framework == "BASEL_3_1":
        book = credit_book(results, cols)
        if book is None:
            return {}
        frame = book.collect()
        if frame.is_empty():
            return {}
        return {
            "TOTAL": SheetPlan(
                spec=_c08_04_spec(cols, framework),
                frame=frame,
                ctx=ReportingContext(),
                negative_cols=frozenset(),
            )
        }
    ec_col = pick(cols, "reporting_class_origin")
    if ec_col is None:
        errors.append("C08.04: Missing required column (exposure_class)")
        return {}
    irb_df = non_slotting(results, cols).collect()
    if len(irb_df) == 0:
        return {}
    data_cols = set(irb_df.columns)
    spec = _c08_04_spec(data_cols, framework)
    plans: dict[str, SheetPlan] = {}
    for ec in irb_df[ec_col].drop_nulls().unique().sort().to_list():
        plans[ec] = SheetPlan(
            spec=spec,
            frame=irb_df.filter(pl.col(ec_col) == ec),
            ctx=ReportingContext(),
            negative_cols=frozenset(),
        )
    return plans


def c08_04_frames(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Render the current-period C 08.04 frames for lineage (keyed like
    ``c08_04_plans``). The lineage-facing generator — no prior-period frame —
    so a cell's reported value and its spec are looked up under the same class
    key. C 08.04 has no post-execute passes, so this is a plain ``execute``.
    ``generate_c08_04`` (the prior-aware dispatch entry) keeps its distinct
    signature and threads the external prior frame the current-period lineage
    view cannot carry."""
    return {
        key: execute(plan.spec, plan.frame, plan.ctx)
        for key, plan in c08_04_plans(results, cols, framework, errors).items()
    }


@cites("PS1/26, paragraph 1.3")
def generate_c08_04(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
    prior_results: pl.LazyFrame | None = None,
    movement_bridge: IRBMovementBridge | None = None,
) -> dict[str, pl.DataFrame]:
    """Execute C 08.04 per class sheet — closing, opening, and residual flow.

    Mirrors Pillar 3 CR8 (``pillar3/cr8.py``): row 0090 (closing) sums the
    current period's RWEA; row 0010 (opening) sums the SAME population over
    the prior-period frame (``prior_results``, filtered identically and keyed
    per sheet) through the ``PriorPeriod`` binding; row 0080 (Other) carries
    the signed residual ``closing - opening`` so the statement foots. The six
    attributable driver rows (0020-0070) stay null — two point-in-time
    snapshots cannot supply the exposure-level period-over-period lineage they
    need. With NO prior period every row but the closing stays null (unchanged
    behaviour; PS1/26 Annex XXII paragraph 11).

    ``prior_results`` is a prior run sealed like ``results`` (an aggregator-exit
    frame). Both periods report the own-approach RWEA (``own_rwea``), and the two
    need not seal the same carrier: ``rwa_col`` is resolved from the CURRENT
    frame, and ``_c08_04_prior`` writes the prior's OWN own-approach figure under
    that name — so a prior the floor never ran on (no ``rwa_pre_floor``: a CRR
    prior at the 1 January 2027 transition) still opens, and a prior whose floor
    bound opens without its add-on. A prior carrying none of the candidates
    yields a null opening, never a raise.

    Prior-only-class limitation (recorded, deliberate — NOT a bug): the sheet
    loop iterates the CURRENT period's classes only. A class that carried RWEA
    last period but has zero exposures this period (fully run off) therefore
    emits NO sheet, and its run-off leaves no trace in any flow statement. This
    is inherent to the per-class-sheet pattern — every C 08.0x template behaves
    this way. Unioning current+prior class keys to emit an opening-only run-off
    sheet is the possible future extension if a supervisor ever requires the
    run-off to be visible; it is intentionally NOT implemented here.
    """
    if framework == "BASEL_3_1":
        return flow_statement(results, prior_results, movement_bridge, errors)
    if movement_bridge is not None:
        raise ValueError("The PRA001 IRB movement bridge applies to Basel 3.1")
    ec_col = pick(cols, "reporting_class_origin")
    if ec_col is None:
        errors.append("C08.04: Missing required column (exposure_class)")
        return {}
    irb_df = non_slotting(results, cols).collect()
    if len(irb_df) == 0:
        return {}
    data_cols = set(irb_df.columns)
    rwa_col = own_rwea(data_cols, *_C08_04_RWA_LADDER)
    prior_irb_df, prior_ec_col = _c08_04_prior(prior_results, rwa_col)
    spec = _c08_04_spec(data_cols, framework)
    result: dict[str, pl.DataFrame] = {}
    for ec in irb_df[ec_col].drop_nulls().unique().sort().to_list():
        class_df = irb_df.filter(pl.col(ec_col) == ec)
        ctx: ReportingContext | None = None
        if prior_irb_df is not None and prior_ec_col is not None:
            prior_class = prior_irb_df.filter(pl.col(prior_ec_col) == ec)
            ctx = ReportingContext(previous_period_results=prior_class.lazy())
        result[ec] = execute(spec, class_df, ctx)
    return result


def _c08_04_prior(
    prior_results: pl.LazyFrame | None,
    rwa_col: str | None,
) -> tuple[pl.DataFrame | None, str | None]:
    """Collect and IRB-filter the prior-period frame for the opening RWEA.

    Returns ``(None, None)`` when no prior period is supplied, or when the
    prior frame lacks the ``reporting_class_origin`` key the current sheets
    are keyed on — the opening then stays null (graceful degradation, never a
    raise). The prior frame is IRB non-slotting filtered exactly as the
    current one, so its per-class RWEA sum is the like-for-like opening, and
    carries its OWN own-approach RWEA under ``rwa_col`` — the column the
    current period's spec binds (``with_own_rwea_as``).
    """
    if prior_results is None:
        return None, None
    prior_cols = available_columns(prior_results)
    prior_ec_col = pick(prior_cols, "reporting_class_origin")
    if prior_ec_col is None:
        return None, None
    prior = with_own_rwea_as(
        non_slotting(prior_results, prior_cols), prior_cols, rwa_col, *_C08_04_RWA_LADDER
    )
    return prior.collect(), prior_ec_col


def _c08_04_other_flow(cells: Mapping[str, float | None], prior_available: bool) -> float | None:
    """C 08.04 row 0080 (Other) = closing(0090) - opening(0010) with a prior
    period, else null (the CR8 row-8 convention; a None side coerces to zero —
    PS1/26 Annex XXII paragraph 11)."""
    if not prior_available:
        return None
    return (cells["0090"] or 0.0) - (cells["0010"] or 0.0)
