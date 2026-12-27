"""
Pillar 3 OV1 — Overview of RWEAs, as a declarative TemplateSpec.

Pipeline position:
    sealed aggregator-exit ledger + ReportingContext
        -> build_ov1_spec(framework) -> cellspec.execute() -> OV1 DataFrame

Cell semantics (golden-gated):

- Row 29 (Total): Sum of ``rwa_final`` over the WHOLE ledger — an
  all-risk-type total; column c takes the generic 8% own-funds shim.
- Row 1 ("Credit risk (EXCLUDING CCR)"): Sum of ``rwa_final`` over the
  NON-CCR legs. The instructions are explicit — "RWEAs ... for CCR are
  excluded and disclosed in rows 6 and 16 of this template" — so rows 1-5
  are cut by ``risk_type``, NEVER by the approach label: under CRR the CCR
  legs carry ``reporting_approach_origin == "standardised"``, so an
  approach-keyed exclusion no-ops exactly where the defect lives (recorded
  fix 2026-07-14, docs/plans/c07-ccr-derivatives.md §4 D1/D4; before it,
  row 1 was the whole ledger and equalled row 29 on a book with CCR).
  The Basel 3.1 row also leaves out the equity its own rows 11-14 disclose:
  "RWEAs for equity positions that shall be reported in rows 11-14 of this
  template are excluded" (Annex II, row 1). Rows 2-5 are of-which rows of row 1
  and shed the same legs; direct Art. 133 equity stays in rows 1 and 2 (Annex II,
  row 11). UK OV1 has no rows 11-14, so the CRR rows keep every equity leg.
- Row 2 (SA incl. equity) and the per-approach rows (3 F-IRB, 4 slotting,
  UK4a equity, 5 A-IRB): Sum of ``rwa_final`` over the POST-substitution
  approach (``reporting_approach``, degrading to ``reporting_approach_origin``
  on a frame that seals no post-substitution approach — see
  ``_APPROACH_REFS``), conjoined with the same non-CCR cut — they are "of
  which" rows of row 1 and inherit its exclusion. These cells report 0.0 for
  an absent approach (per-cell zero override on the Pillar 3 null template).
  The ``equity`` approach label is split three ways on the sealed
  ``equity_method`` (the module-owned ``ov1_is_equity_simple`` /
  ``ov1_is_equity_irb_other`` flags below): Art. 155(2) simple-RW equity to
  UK 4a, the other CRR IRB-method equity (Art. 155(3) PD/LGD and an IRB
  firm's Art. 48(4) fixed-RW leg) to row 3, and SA / unsealed equity to
  row 2 — row 2 is "Chapter 2 of Title II of Part Three CRR" only, and
  keying on the label alone either counted an equity leg twice or put
  Chapter 3 equity in the SA row (P1.332, P1.343).
- The CCR block (6 / 7 / 8 / UK8a / 9), keyed on the module-owned derived
  Booleans below:
    * 6 (Chapter 6) is a POPULATION — ``risk_type`` in the CCR set — and
      NOT ``Formula(7 + 8 + UK8a + 9)``. That choice does NOT turn the
      "children partition the parent" tie-out into a real assertion: row 9
      is DEFINED as the residual (``is_ccr & ~is_sa_ccr & ~is_ccp``), so
      ``6 == 7 + UK8a + 9`` holds algebraically whichever way row 6 is
      bound. What it does buy is smaller and worth stating honestly — the
      tie-out exercises the executor's population plumbing end to end, and
      it catches a MIS-KEYED row-6 population (a CCR risk type missing from
      ``_CCR_RISK_TYPES``, say) that a Formula parent would silently absorb.
    * 7 (Section 3, SA-CCR) is a CCR derivative NOT faced to a CCP; UK8a
      (Section 9) is the CCP-faced leg, whatever its risk type; 9 is the
      explicit residual ("CCR RWEAs ... that are not disclosed under rows 7,
      8 and UK 8a") — the CCR legs that are neither SA-CCR-against-a-non-CCP
      (row 7), nor IMM (row 8), nor faced to a CCP (row UK8a). Today that is
      exactly the SFTs faced to a NON-CCP counterparty: an SFT faced to a CCP
      is inside Section 9's scope (Art. 301(1)(b)) and routes to UK8a, and so
      does a default-fund contribution (Art. 307-309, also inside Section 9).
    * 8 (Section 6, IMM) is bound to NOTHING and stays null: IMM is not
      implemented, and null is not the same claim as 0.0 (CCR1 row 2 is
      the precedent).
  Rows 6/7/UK8a/9 zero-fill — "this book has no CCR" is a claim the
  calculator can make.
- Row 24: the Art. 48(4) threshold-item 250%-RW memo. UKB OV1 row 24
  ("Amounts below the thresholds for deduction (subject to 250% risk weight)")
  is NOT "any leg risk-weighted at 250%" — it is specifically the items subject
  to a 250% risk weight under Art. 48(4) CRR: deferred-tax assets that arise
  from temporary differences and significant investments in a financial-sector
  entity's CET1, each below the 10%-of-CET1 deduction threshold of Art. 48(1)
  (PS1/26 Annex II, "Template UKB OV1", row 24, pp. 4-5). It is disclosed "for
  information purposes only as the amount included here is also included in
  row 1". The sealed ledger carries no flag that positively identifies an
  Art. 48(4) item, so this is a RECORDED APPROXIMATION: the cell sums
  ``rwa_final`` over legs whose ORIGIN class is the SA "Other items" bucket
  (``reporting_class_origin == "other"`` — the CR4/CR5 row-16 class under which
  the codebase files "items below deduction thresholds") AND whose
  ``reporting_rw`` is in the [2.495, 2.505] band. Restricting to "other items"
  is what excludes the equity holdings that carry an exactly-250% SA risk weight
  under Basel 3.1 (Art. 133): equity exposures are definitionally NOT Art. 48(4)
  threshold-deduction items, so the earlier unrestricted 250%-RW predicate
  MIS-STATED row 24 by the whole equity RWEA (the rich B31 book's 2.5M holding).
  The residual — we cannot distinguish, within the "other" class, a genuine
  Art. 48(4) item from a hypothetical non-threshold "other item" that happens to
  carry a 250% RW — is pinned in test_r16_ov1_row24_threshold.py. The
  approximation also UNDER-includes: a significant investment in a
  financial-sector entity's CET1 held as shares would classify as an equity
  exposure, not "other", and is silently excluded here.
- Rows 11-14 (Basel 3.1 equity sub-approaches; excluded from rows 1-5): equity-
  origin legs narrowed by the presence-TOLERANT discriminators (``equity_transitional_approach``
  / ``ciu_approach``, both sealed on the aggregator exit; absent on an
  equity-free run, which leaves the rows null). Row 11 keys
  ``irb_transitional``, which no leg carries until the IRB Transitional
  Approach (PS1/26 Credit Risk: General Provisions rules 4.4-4.6) is
  implemented, so it is null in production today.
- Row 26: output-floor multiplier (first non-null ``output_floor_pct``).
- Row 27: OF-ADJ from the output-floor summary (SideContext).
- Column b (T-1) stays null throughout; column c = a x 0.08 except the
  floor rows 26/27 (the no-shim set).

Lineage-instrumented (R21): ``ov1_plans`` exposes the single (no sheet axis)
execution plan — its frame is the full sealed ledger with the derived CCR
discriminators (``ov1_is_ccr`` and its three-way partition) — so
``reporting.lineage`` can drill into a reported cell. The plan carries NO
output-floor summary (the current-period / no-side view). Because the REPORTED
template is generated WITH the run's summary (api/rest.py get_template_bundles),
row 27's OF-ADJ (a ``SideContext``) would render null on this plan — a figure
that contradicts the screen — so the resolver REFUSES that cell (a distinct 404,
mirroring the treatment of CR8's prior-period rows) rather than serving the
null. Row 26's multiplier (a ``FirstNonNull``) reads the sealed
``output_floor_pct`` and drills down normally. ``generate_ov1`` keeps its
distinct signature (it threads the summary) and is NOT the provider generator —
``ov1_frames`` is.

References:
- CRR Part 8 Art. 438; Art. 48(4) (row 24 threshold items); PRA PS1/26
  Annex II ("Template UKB OV1", incl. rows 11-14 Art. 132-132C CIU
  sub-approaches and the floor rows 26/27)
- CRR Art. 274-280f (SA-CCR, Chapter 6 Section 3); Art. 283 (IMM,
  Section 6); Art. 300-311 (exposures to CCPs, Section 9 — including
  Art. 301(1)(b), which puts SFTs faced to a CCP in Section 9's scope, and
  Art. 307-309, the default-fund-contribution charge)
- docs/plans/phase7-declarative-reporting.md §3.2 (S8 — Pillar 3 first)
- docs/plans/c07-ccr-derivatives.md §4 D1 (the CCR block this adds)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.domain.enums import EquityApproach
from rwa_calc.reporting.cellspec import (
    CellSpec,
    FirstNonNull,
    Formula,
    RowPredicate,
    SideContext,
    Sum,
    TemplateSpec,
    execute,
)
from rwa_calc.reporting.corep.templates import EQUITY_IRB_METHODS
from rwa_calc.reporting.metadata import ReportingContext
from rwa_calc.reporting.pillar3.templates import OV1_COLUMNS, P3Row, get_ov1_rows
from rwa_calc.reporting.plans import SheetPlan

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_calc.contracts.bundles import OutputFloorSummary

# Single-frame lineage key: OV1 has no sheet axis, so its one plan keys under a
# canonical name (see reporting.plans / _resolve_sheet_key single_frame path).
_SHEET_KEY = "ov1"

# Rows whose column ``a`` sums one POST-SUBSTITUTION approach (0.0 when absent).
#
# These are "of which" splits of row 1 by the approach the RWEA was actually
# calculated under after CRM. CRR Art. 235 makes the covered part of a
# guaranteed exposure a direct exposure to the protection provider, treated
# under the PROVIDER's approach, so a slotting exposure fully guaranteed by an
# SA counterparty contributes to row 2, not row 4 — keying the origin approach
# disclosed the whole RWEA under "Supervisory slotting" for an exposure that is
# no longer slotted. Row 1 (their parent) is a flat non-CCR sum and is basis-
# independent, so the split moves between rows without changing their total.
# Moved with COREP C 02.00 rows 0050/0240 (the SA and IRB totals — written as
# 0060/0220 until 2026-11-13, when that template took its published row codes),
# which make the same disclosure
# (f94be554 put C 07.00's exposure-value and RWEA columns on this basis first).
_APPROACH_REFS: dict[str, tuple[str, ...]] = {
    "2": ("standardised", "equity"),
    "4": ("slotting",),
    "UK4a": ("equity",),
    "5": ("advanced_irb",),
}

# The equity split the of-which rows make, on top of the approach labels: the
# ``equity`` label covers three disjoint disclosures, so it cannot discriminate
# between them. Keyed on the sealed ``equity_method`` (the two derived flags in
# ``_prepare``), the value C 02.00 r0050/r0420 and CR10's equity sheet also key
# on:
#
# - UK 4a is "equities under the simple risk weighted approach in accordance with
#   Article 155(2) CRR" — ``irb_simple`` only (``ov1_is_equity_simple``).
# - Row 3 (F-IRB, Chapter 3) takes the OTHER IRB-method equity
#   (``ov1_is_equity_irb_other``): Art. 155(3) PD/LGD (``pd_lgd``) and an IRB
#   firm's Art. 48(4) fixed-RW leg (``irb_fixed_rw``, excluded from Art. 155 by
#   its paragraph 1; COREP Annex II CR EQU IRB row 0110 "equity exposures which
#   attract a fixed risk weight treatment", i.e. IRB equity). Neither may sit in
#   row 2, which is "Chapter 2 of Title II of Part Three CRR" only, nor in UK 4a;
#   rows 3 and 5 are the rest of Chapter 3. Row 3, not row 5: CRR Art. 165(2)/(3)
#   PRESCRIBE the equity LGD and M, so no own estimate of LGD or conversion factor
#   is ever used (the C 02.00 r0250 / r0310 discriminator). The instructions name
#   neither article — an inference, confirmed by the owner (P1.343, 2026-11-24).
# - Row 2 keeps the rest: ``sa``, a null method and an ABSENT ``equity_method``
#   column, all Art. 133 SA equity (Chapter 2).
#
# The IRB method set is C 02.00's own (``templates.EQUITY_IRB_METHODS``), so OV1
# row 2 and C 02.00's SA total cannot drift apart on a method one of them learns.
# The price is that C 02.00 is no longer an independent opinion on WHICH methods
# are IRB (.claude/LESSONS.md B3) — CR10 (keyed on the enum) still is for UK 4a,
# and the hand-derived pins in test_p1_343_ov1_irb_method_equity.py are the
# independent anchor for rows 2 and 3.
_EQUITY_IRB_OTHER_METHODS: tuple[str, ...] = tuple(
    method for method in EQUITY_IRB_METHODS if method != EquityApproach.IRB_SIMPLE.value
)

# Basel 3.1 equity sub-approach memo rows: origin equity legs narrowed by a
# presence-tolerant discriminator column == value (sealed; absent on an
# equity-free run).
_EQUITY_SUBAPPROACH_REFS: dict[str, tuple[str, str]] = {
    "11": ("equity_transitional_approach", "irb_transitional"),
    "12": ("ciu_approach", "look_through"),
    "13": ("ciu_approach", "mandate_based"),
    "14": ("ciu_approach", "fallback"),
}

# Floor rows whose column ``a`` is a multiplier (26) or RWA adjustment (27).
_FLOOR_NO_SHIM_REFS: frozenset[str] = frozenset({"26", "27"})

# The CCR population (Chapter 6). Keyed by ``risk_type``, NEVER by the approach
# label: under CRR the CCR legs carry ``standardised`` and under Basel 3.1
# ``standardised_ccr`` (the output-floor relabel), so an approach-based rule
# no-ops exactly where the CRR defect lives (§4 D4). THREE risk types, not two:
# CCP default-fund contributions (Art. 307-309) are a Chapter 6 charge carrying
# ``rwa_final``, so they belong in row 6 — and in row UK8a, NOT in the row-9
# residual: Art. 307-309 sits INSIDE Section 9 (Art. 300-311), so a default-fund
# contribution IS an "exposure to a CCP" in the disclosure taxonomy (the CCR8
# template carries explicit pre-funded / unfunded default-fund rows under both
# its QCCP and non-QCCP blocks). That is already what the code does, with no
# special-casing: the CCR stage gives the synthetic default-fund row the CCP as
# its counterparty (``counterparty_reference = ccp_reference``), enrichment
# stamps ``cp_entity_type == "ccp"``, and ``_IS_CCP`` fires. No fixture carries
# one today — latent, not a reason to drop it.
#
# Deliberately LOCAL to OV1 (the of02.py / cms1.py precedent): each template owns
# its own tuple, so one template's recorded basis cannot leak into another's
# (docs/plans/c07-ccr-derivatives.md §4 D4).
_CCR_RISK_TYPES: tuple[str, ...] = ("CCR_DERIVATIVE", "CCR_SFT", "CCR_DEFAULT_FUND")

# Module-owned derived discriminator columns (the cms1.py / of02.py pattern):
# RowPredicate carries no negation and no risk-type field, so the CCR cut and its
# three-way partition are derived in ``_prepare`` as Boolean flags and matched
# with tolerant ``equals``.
_SEC_ROWS = (
    P3Row("16", "Securitisation exposures in the non-trading book (after the cap)"),
    P3Row("17", "Of which SEC-IRBA"),
    P3Row("18", "Of which SEC-ERBA (including IAA)"),
    P3Row("19", "Of which SEC-SA"),
    P3Row("UK19a", "Of which 1,250% / deduction"),
)
_SEC_METHOD = {"17": "sec_irba", "18": "sec_erba", "19": "sec_sa", "UK19a": "1250_or_deducted"}
_IS_CCR: str = "ov1_is_ccr"
_IS_SA_CCR: str = "ov1_is_sa_ccr"
_IS_CCP: str = "ov1_is_ccp"
_IS_OTHER_CCR: str = "ov1_is_other_ccr"
_IS_EQUITY_SIMPLE: str = "ov1_is_equity_simple"
_IS_EQUITY_IRB_OTHER: str = "ov1_is_equity_irb_other"
_IS_EQUITY_OWN_ROW: str = "ov1_is_equity_own_row"

# The CCR block's populated rows -> the derived flag each one selects. Row 8
# (IMM, Section 6) is absent on purpose: it binds NO CellSpec and stays null.
_CCR_ROW_FLAGS: dict[str, str] = {
    "6": _IS_CCR,
    "7": _IS_SA_CCR,
    "UK8a": _IS_CCP,
    "9": _IS_OTHER_CCR,
}

# Rows 1-5 are "Credit risk (excluding CCR)" and its "of which" rows: the CCR
# legs are excluded here and disclosed in the block above. A row set that lays out
# rows 11-14 also excludes the equity legs those rows disclose (Annex II, row 1).
_NON_CCR: tuple[tuple[str, bool], ...] = ((_IS_CCR, False),)
_NON_CCR_NOR_EQUITY_OWN_ROW: tuple[tuple[str, bool], ...] = (
    *_NON_CCR,
    (_IS_EQUITY_OWN_ROW, False),
)

# The equity-method terms rows 2 and UK 4a add to their approach labels (see
# ``_EQUITY_IRB_OTHER_METHODS``): row 2 sheds both IRB-method flags, UK 4a keeps
# the simple-RW one.
_EQUITY_METHOD_TERMS: dict[str, tuple[tuple[str, bool], ...]] = {
    "2": ((_IS_EQUITY_SIMPLE, False), (_IS_EQUITY_IRB_OTHER, False)),
    "UK4a": ((_IS_EQUITY_SIMPLE, True),),
}

# Row 3: the F-IRB approach OR the IRB-method equity outside Art. 155(2), each
# limb inside the credit-risk population. ``approaches`` compiles inside the limb
# against the same post-substitution column the flag reads, so a leg substituted off
# either leaves row 3 by the same test.
_ROW_3_LIMBS: tuple[RowPredicate, ...] = (
    RowPredicate(approaches=("foundation_irb",)),
    RowPredicate(equals=((_IS_EQUITY_IRB_OTHER, True),)),
)


def _own_funds_shim(cells: Mapping[str, float | None], _prior: bool) -> float | None:
    """Column c = a x 0.08 (own-funds requirement) when a is populated."""
    a = cells["a"]
    return a * 0.08 if a is not None else None


def _row_a_cell(ref: str, credit_risk: tuple[tuple[str, bool], ...]) -> CellSpec | None:
    """The column-``a`` binding for one OV1 row ref (None = stays null).

    ``credit_risk`` holds the terms that select row 1's population, which its
    of-which rows 2-5 inherit.
    """
    if ref == "29":
        return CellSpec(Sum("rwa_final"))
    if ref == "1":
        return CellSpec(
            Sum("rwa_final"),
            predicate=RowPredicate(equals=(*credit_risk, ("ov1_is_securitisation", False))),
        )
    if ref == "16":
        return CellSpec(
            Sum("ov1_securitisation_rwa"),
            predicate=RowPredicate(equals=(("ov1_is_securitisation", True),)),
        )
    if ref in _SEC_METHOD:
        return CellSpec(
            Sum("ov1_securitisation_rwa"),
            predicate=RowPredicate(equals=(("ov1_sec_method", _SEC_METHOD[ref]),)),
        )
    if ref in _CCR_ROW_FLAGS:
        return CellSpec(
            Sum("rwa_final"),
            predicate=RowPredicate(equals=((_CCR_ROW_FLAGS[ref], True),)),
            empty_cell="zero",
        )
    if ref == "24":
        # Art. 48(4) threshold items only: the SA "Other items" class (the row-16
        # bucket where "items below deduction thresholds" are filed) at a 250% RW.
        # The "other" restriction excludes the Basel 3.1 Art. 133 equity holdings
        # that also weight exactly 250% but are NOT threshold-deduction items — a
        # recorded approximation (see module docstring; pins in
        # test_r16_ov1_row24_threshold.py).
        return CellSpec(
            Sum("rwa_final"),
            predicate=RowPredicate(classes_origin=("other",), rw_between=(2.495, 2.505)),
        )
    if ref in _EQUITY_SUBAPPROACH_REFS:
        return CellSpec(
            Sum("rwa_final"),
            predicate=RowPredicate(
                approaches_origin=("equity",), equals=(_EQUITY_SUBAPPROACH_REFS[ref],)
            ),
        )
    if ref == "26":
        return CellSpec(FirstNonNull("output_floor_pct"))
    if ref == "27":
        return CellSpec(SideContext("of_adj"))
    if ref == "3":
        return CellSpec(
            Sum("rwa_final"),
            predicate=RowPredicate(equals=credit_risk, any_of=_ROW_3_LIMBS),
            empty_cell="zero",
        )
    if ref in _APPROACH_REFS:
        # An "of which" of row 1 inherits row 1's exclusions. POST-substitution
        # approach — see the module docstring and _APPROACH_REFS. Rows 2 and UK 4a
        # take the extra equity-method terms that make the block disjoint.
        equals = (*credit_risk, *_EQUITY_METHOD_TERMS.get(ref, ()))
        return CellSpec(
            Sum("rwa_final"),
            predicate=RowPredicate(approaches=_APPROACH_REFS[ref], equals=equals),
            empty_cell="zero",
        )
    return None


@cites("PS1/26, paragraph 132")
def build_ov1_spec(framework: str, *, retained_positions: bool = False) -> TemplateSpec:
    """Build the OV1 TemplateSpec for one framework's row set.

    Carries the Art. 132-132C citation for the Basel 3.1 equity sub-approach
    memo rows 11-14 (moved here with the semantics from the retired
    ``_ov1_equity_subapproach_rwa`` generator helper).
    """
    rows = tuple(get_ov1_rows(framework))
    if retained_positions:
        # The calculator's published credit-only extract adds the SEC section when a
        # dated inventory is provided. Include every method in that section.
        first_after_sec = next(i for i, row in enumerate(rows) if row.ref == "24")
        rows = (*rows[:first_after_sec], *_SEC_ROWS, *rows[first_after_sec:])
    has_equity_rows = any(row.ref in _EQUITY_SUBAPPROACH_REFS for row in rows)
    credit_risk = _NON_CCR_NOR_EQUITY_OWN_ROW if has_equity_rows else _NON_CCR
    cells: dict[tuple[str, str], CellSpec] = {}
    for row in rows:
        a_cell = _row_a_cell(row.ref, credit_risk)
        if a_cell is not None:
            cells[(row.ref, "a")] = a_cell
            if row.ref not in _FLOOR_NO_SHIM_REFS:
                cells[(row.ref, "c")] = CellSpec(Formula(refs=("a",), fn=_own_funds_shim))
    return TemplateSpec(
        name="ov1",
        rows=rows,
        column_refs=tuple(col.ref for col in OV1_COLUMNS),
        cells=cells,
        empty_cell="null",
    )


_OV1_SPECS: dict[str, TemplateSpec] = {
    framework: build_ov1_spec(framework) for framework in ("CRR", "BASEL_3_1")
}


def ov1_plans(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, SheetPlan]:
    """Build the single OV1 execution plan (the lineage seam).

    OV1 has no sheet axis, so the one plan keys under the single-frame
    canonical key. The plan's frame is the full sealed ledger carrying the seven
    derived discriminator columns (``ov1_is_ccr`` and its three-way partition,
    plus ``ov1_is_equity_simple``, ``ov1_is_equity_irb_other`` and
    ``ov1_is_equity_own_row``) the cell predicates key off. NO output-floor
    summary is threaded — the current-period / no-side view — so the resolver
    REFUSES row 27's OF-ADJ (a ``SideContext(of_adj)`` whose ``side_value`` is
    None here),
    rather than serving a null the summary-generated report would contradict.
    Preserves the imperative generator's error contract: a missing ``rwa_final``
    column records the OV1 error and yields no plan. There is no post-execute
    pass, so ``negative_cols`` is empty.
    """
    if "rwa_final" not in cols:
        errors.append("OV1: missing RWA column")
        return {}
    spec = (
        build_ov1_spec(framework, retained_positions=True)
        if "retained_position_treatment" in cols
        else _OV1_SPECS.get(framework) or build_ov1_spec(framework)
    )
    return {
        _SHEET_KEY: SheetPlan(
            spec=spec,
            frame=_prepare(results, cols).collect(),
            ctx=ReportingContext(),
            negative_cols=frozenset(),
        )
    }


def ov1_frames(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
) -> dict[str, pl.DataFrame]:
    """Render the current-period OV1 frame for lineage (keyed like ``ov1_plans``).

    The lineage-facing generator: it mirrors ``ov1_plans`` and executes each
    plan under the same key, so a cell's reported value and its spec are looked
    up under the same key. The plan carries NO output-floor summary, so this
    frame renders row 27's OF-ADJ as null — which is exactly why the resolver
    REFUSES that cell rather than serving the null (the report is generated WITH
    the summary). ``generate_ov1`` is the dispatch entry that threads the summary
    (its extra parameter keeps it OUT of the 4-arg provider signature). OV1 has
    no post-execute pass, so this is a plain ``execute``.
    """
    return {
        key: execute(plan.spec, plan.frame, plan.ctx)
        for key, plan in ov1_plans(results, cols, framework, errors).items()
    }


def generate_ov1(
    results: pl.LazyFrame,
    cols: set[str],
    framework: str,
    errors: list[str],
    output_floor_summary: OutputFloorSummary | None,
) -> pl.DataFrame | None:
    """Execute OV1 over the full sealed ledger.

    The dispatch entry: it threads the EXTERNAL output-floor summary (which the
    current-period lineage view cannot carry) into row 27's OF-ADJ
    ``SideContext``, reusing ``ov1_plans`` for the spec and prepared frame so
    the reported frame and the lineage view differ ONLY by that side input.
    Preserves the imperative generator's contract: a missing ``rwa_final``
    column (impossible on the sealed ledger; reachable via direct invocation
    with synthetic frames) records the OV1 error and yields no template.
    """
    plans = ov1_plans(results, cols, framework, errors)
    if not plans:
        return None
    plan = plans[_SHEET_KEY]
    ctx = ReportingContext(output_floor_summary=output_floor_summary)
    return execute(plan.spec, plan.frame, ctx)


@cites("CRR Art. 155(3)")
def _prepare(results: pl.LazyFrame, cols: set[str]) -> pl.LazyFrame:
    """Derive the discriminator columns the cell predicates key off.

    All SEVEN are ALWAYS derived — a missing source column yields a literal
    False, never an absent column. That matters: an absent column makes a
    tolerant ``equals`` term match NOTHING, which would drop the whole book out
    of row 1 rather than route it to the non-CCR side, and would likewise zero
    rows 2, 3 and UK 4a on every equity-free portfolio.

    Rows 7 / UK8a / 9 PARTITION row 6, so they are cut mutually exclusively:

    - 7 (Section 3, SA-CCR): a CCR derivative NOT faced to a CCP.
    - UK8a (Section 9): the CCP-faced legs. Section 9 (Art. 300-311) scopes
      "exposures to a CCP" — ALL CCPs, qualifying and non-qualifying — so this
      is the literal reading (``cp_entity_type == "ccp"``), NOT a QCCP-only cut.
      Our fixture carries only a QCCP, so the two readings are numerically
      identical today; the literal one is chosen and recorded here. (Contrast
      c07.py's ``c07_qccp``, whose rows are explicitly "of which: cleared
      through a QCCP" and so DO consult ``cp_is_qccp``.)
    - 9: the explicit residual — is-CCR and neither of the above. Today that is
      exactly the FCCM SFTs faced to a NON-CCP counterparty. It is NOT "the SFTs
      and the default-fund contributions": an SFT faced to a CCP is in Section
      9's scope (Art. 301(1)(b)) and so lands in UK8a, as does a default-fund
      contribution (Art. 307-309, also inside Section 9) — both by the plain
      ``cp_entity_type == "ccp"`` cut above, with no special-casing.

    ``ov1_is_equity_own_row`` marks the legs rows 11-14 disclose, by the same
    origin approach and discriminators those rows select on, so rows 1-5 exclude
    exactly what rows 11-14 report. A null or absent discriminator is direct
    Art. 133 equity, which stays in rows 1 and 2.

    The two equity-method flags split the ``equity`` approach across three of-which
    rows: an ``equity``-approach leg the equity calculator sealed ``irb_simple``
    is Art. 155(2) simple risk-weighted equity (``ov1_is_equity_simple``,
    UK 4a); one sealed ``pd_lgd`` (Art. 155(3)) or ``irb_fixed_rw`` (an IRB
    firm's Art. 48(4) leg) is the other CRR IRB-method equity
    (``ov1_is_equity_irb_other``, row 3 — see ``_EQUITY_IRB_OTHER_METHODS``);
    an ``sa`` method, a null method and an ABSENT ``equity_method`` column all
    mean Art. 133 SA equity (neither flag, row 2) — an unsealed method is not
    evidence of IRB treatment, which is the reading c02.py already takes
    through ``.is_in(...).fill_null(False)``. Both read the same
    POST-substitution approach column the ``approaches`` term compiles against
    (``cellspec._compile``'s ladder), so a leg substituted off the equity
    approach leaves all three rows by the same test and lands in its
    provider's row, rather than falling out of the partition.
    """
    is_ccr = (
        pl.col("risk_type").is_in(_CCR_RISK_TYPES).fill_null(value=False)
        if "risk_type" in cols
        else pl.lit(value=False)
    )
    is_derivative = (
        (pl.col("risk_type").fill_null("") == "CCR_DERIVATIVE")
        if "risk_type" in cols
        else pl.lit(value=False)
    )
    faces_ccp = (
        (pl.col("cp_entity_type").fill_null("") == "ccp")
        if "cp_entity_type" in cols
        else pl.lit(value=False)
    )
    is_sa_ccr = is_derivative & ~faces_ccp
    is_ccp = is_ccr & faces_ccp
    approach_col = (
        "reporting_approach" if "reporting_approach" in cols else "reporting_approach_origin"
    )
    has_method = "equity_method" in cols and approach_col in cols
    is_equity = pl.col(approach_col).fill_null("") == "equity"
    is_equity_simple = (
        is_equity & (pl.col("equity_method").fill_null("") == EquityApproach.IRB_SIMPLE.value)
        if has_method
        else pl.lit(value=False)
    )
    is_equity_irb_other = (
        is_equity & pl.col("equity_method").is_in(_EQUITY_IRB_OTHER_METHODS).fill_null(value=False)
        if has_method
        else pl.lit(value=False)
    )
    is_equity_own_row = (
        (pl.col("reporting_approach_origin").fill_null("") == "equity")
        & pl.any_horizontal(
            pl.lit(value=False),
            *(
                pl.col(column).fill_null("") == value
                for column, value in _EQUITY_SUBAPPROACH_REFS.values()
                if column in cols
            ),
        )
        if "reporting_approach_origin" in cols
        else pl.lit(value=False)
    )
    sec_method = (
        pl.col("retained_position_treatment")
        if "retained_position_treatment" in cols
        else pl.lit(None, dtype=pl.String)
    )
    sec_rwa = (
        pl.coalesce("rwa_pre_floor", "rwa_final")
        if "rwa_pre_floor" in cols
        else pl.col("rwa_final")
    )
    return results.with_columns(
        sec_method.is_not_null().alias("ov1_is_securitisation"),
        pl.when(sec_method.is_in(["1250", "deducted"]))
        .then(pl.lit("1250_or_deducted"))
        .when(sec_method == "sec_iaa")
        .then(pl.lit("sec_erba"))
        .otherwise(sec_method)
        .alias("ov1_sec_method"),
        sec_rwa.alias("ov1_securitisation_rwa"),
        is_ccr.alias(_IS_CCR),
        is_sa_ccr.alias(_IS_SA_CCR),
        is_ccp.alias(_IS_CCP),
        (is_ccr & ~is_sa_ccr & ~is_ccp).alias(_IS_OTHER_CCR),
        is_equity_simple.alias(_IS_EQUITY_SIMPLE),
        is_equity_irb_other.alias(_IS_EQUITY_IRB_OTHER),
        is_equity_own_row.alias(_IS_EQUITY_OWN_ROW),
    )
