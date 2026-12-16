# Report Cell Lineage

Ask a reported figure where it came from: **which exposures and which rules produced this cell?**

Given a cell address — template, sheet, row ref, column ref — lineage answers what the cell *means*
(its metric, its filter criteria, the scope of its population) and lists the contributing ledger legs or reporting controls.

## Using it

Open the [report template viewer](report-template-viewer.md) for a run and **click any cell**. The
drill-down page shows:

- the **reported value**, the **sum of contributions**, and whether the two reconcile (allowing for the
  deduction-column sign convention — a mismatch is flagged as a defect, not hidden);
- what the cell measures, and the criteria a leg must satisfy to be counted;
- the population the criteria were applied to;
- the contributing legs or source records, largest first.

For an approach total with no underlying ledger of its own, open the relevant class sheet.

## The key idea: lineage is a query, not an index

A cell's lineage **is its specification**. Every declarative template is a `TemplateSpec` whose cells
are a value binding plus a row predicate — so C 07.00's RWEA cell literally *is*
`CellSpec(Sum("rwa_final"), predicate=…)`.

Lineage therefore **reads the spec the generator executes** and re-runs that same predicate over the
same prepared frame. It does not store cell → row-id memberships, and it does not re-implement a
template's row selection. A second copy of that logic could silently disagree with the figure actually
reported — the one thing a lineage feature must never do.

Two consequences worth knowing:

- **The reported value wins.** `cell_value` is read from the *generated template* — the number you
  clicked — and is never recomputed. `contribution_total` is the sum over the returned legs, reported
  separately, with a `sign` flag ("positive" / "negated") that reconciles the two across the COREP
  Annex II §1.3 deduction-column convention.
- **A contributor is a *leg*, not an exposure.** A guaranteed exposure is physically split into a
  guaranteed leg (under the guarantor's class) and a retained leg. Every row carries
  `reporting_leg_role`, both class endpoints, and `source_exposure_reference` so the split is visible
  rather than looking like a stray exposure.

## The six kinds of cell

Not every cell has contributing exposures, and a drill-down that pretends otherwise is lying. The kind
falls straight out of the cell's binding:

| Kind | Meaning | What you get |
|---|---|---|
| `rows` | An aggregate over ledger legs (sum, mean, weighted average, ratio, count) | The contributing legs |
| `formula` | Derived from *other cells* — e.g. C 07.00 `0040 = 0010 − 0030` | The cell refs it derives from |
| `side_context` | An out-of-frame value — e.g. the C 07.00 substitution inflow | The context key |
| `prior_period` | Evaluated over the previous period (CR8, C 08.04 opening RWEA) | The prior run's basis |
| `constant` | A source the engine never produces (structurally null) | Why it is blank |
| `unbound` | No binding — the template's empty-cell policy applies | The policy (COREP 0.0 / Pillar III null) |

!!! warning "A reported zero is not always a measured zero"

    Some cells sum a column the engine does not produce (C 07.00 col 0030 sums SCRA/GCRA provision
    amounts, which are not on the calculation ledger). Under the COREP zero policy such a cell still
    **reports `0.0`** — but that zero is a structural artefact, not a measurement.

    Lineage says so explicitly: `is_source_backed` is `false`, `missing_columns` names the absent
    sources, and `contribution_total` is `null` rather than a misleading `0`. This is the difference
    between *"we computed zero"* and *"we cannot compute this"* — a distinction the template viewer
    alone cannot make.

## The API

```
GET /api/lineage?run_id=…&template=c07_00&sheet=corporate&row=0010&col=0220
```

```json
{
  "cell": {"template": "c07_00", "sheet": "corporate", "row_ref": "0010",
           "col_ref": "0220", "row_name": "TOTAL EXPOSURES"},
  "kind": "rows",
  "metric": "sum",
  "metric_columns": ["rwa_final"],
  "is_source_backed": true,
  "filter_terms": [],
  "scope": [
    "Standardised-approach legs, plus BOTH counterparty-credit-risk populations — FCCM SFT rows and SA-CCR derivative netting sets. The CCR rows are admitted by risk type (not by the approach label, which the output floor relabels), and Annex II breaks them out in rows 0090-0130. A CCR row whose ORIGIN approach is IRB is an IRB exposure and is not admitted that way; only its part substituted onto an SA guarantor enters, on the post-substitution basis",
    "Specialised lending is merged into corporate (Art. 112(1)(g): under the standardised approach SL is a corporate sub-type)",
    "Sheet: obligor class = corporate"
  ],
  "basis": "aggregator_exit",
  "sign": "positive",
  "cell_value": 1000000.0,
  "contribution_total": 1000000.0,
  "total_rows": 1,
  "columns": ["exposure_reference", "reporting_leg_role", "…", "rwa_final"],
  "rows": [{"exposure_reference": "LN-P1147-001", "reporting_leg_role": "whole", "rwa_final": 1000000.0}]
}
```

`filter_terms` are the cell's row-selection criteria, each tagged `ledger` (a sealed fact about the
exposure) or `derived` (a discriminator the template computes for its own row structure, such as a
risk-weight band). `scope` names the population steps that ran before the predicate. Together they are
the full, reviewable answer to "which rules contributed".

The sealed ledger has `basis: aggregator_exit`. Source-backed PRA001 cells use `basis: PRA001`
and a `contribution` column. The reported figure and contribution total cover the full population,
even when the response contains only one page. Ratios have no additive total.

!!! success "What it found first: a scope note that was not true"
    The `scope` line above used to read *"Standardised-approach legs, plus FCCM SFT rows (SA-CCR
    derivatives are excluded — they report under C 34)"*. An operator read it in the drill-down and
    asked why. The answer: C 07.00 and C 34 are **not alternatives** — Annex II puts CCR exposures in
    C 07.00 rows 0090–0130, and a derivative belongs in both templates. Under Basel 3.1 the
    derivatives were being dropped from C 07.00 entirely, understating SA exposure value and RWEA.

    That sentence was never a scope decision; it rationalised a defect. Making a hidden scope
    decision *visible* is how it got caught — see the
    [changelog](../appendix/changelog.md) for the four templates the resulting fix moved.

## Coverage

Lineage is available for templates whose execution plan is exposed (`LINEAGE_PLANS`). Today that is
the **multi-sheet** templates **C 07.00** (SA credit risk, per obligor class), **C 08.01** (IRB
totals, per exposure class), **C 08.02** (IRB by PD grade, per exposure class), **C 08.03** (IRB by PD
range, per exposure class), **C 08.04** (IRB RWEA flow, per exposure class), **C 08.05** (IRB PD
back-testing, per exposure class), **C 08.06** (IRB slotting specialised lending, per SL type),
**C 09.01** (geographical breakdown of SA exposures, per country), **C 09.02** (geographical
breakdown of IRB exposures, per country), **CR6** (IRB by exposure class and PD range, per obligor
class), **CR7-A** (extent of IRB CRM techniques, per origin approach) and the Basel-3.1-only
**CR9** / **CR9.1** (IRB PD back-testing, per approach x leaf class — by PD band / by ECAI grade)
and **CR10** (slotting specialised lending + CRR simple-RW equity, per subtemplate); the
**single-frame** COREP **C 08.07** (IRB scope of use) and the Basel-3.1-only **OF 02.01**
(output-floor comparison); and the single-frame Pillar 3 templates **OV1** (overview of RWEAs),
**CR4** (SA exposure and CRM effects), **CR5** (SA risk-weight allocation), **CR6-A** (scope of IRB
use), **CR7** (credit-derivatives effect on RWEA), **CR8** (IRB RWEA flow) and the Basel-3.1-only
**CMS1** / **CMS2** (modelled vs standardised RWEA, by risk type / by asset class); and the
Pillar 3 **CCR1/2/3/8** family.

### PRA001 counterparty credit risk and firm totals

Use the bundle from the report being reviewed. It retains a snapshot of the supplied CCR controls
and signed contributions. The template viewer and REST endpoint use the cached preview for that run.
For a separate reporting revision generated with additional controls, pass that bundle in Python.

```python
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.lineage import drilldown

report = COREPGenerator().generate(
    response,
    ccr_reporting_inputs=controls,
    output_floor_summary=response.output_floor_summary,
)
cell = drilldown(response, "c34_02", "0030", "0200", sheet="all", corep_bundle=report)
```

| Template | Source for a numeric cell |
|---|---|
| C 34.01 | Month-end record, with gross positions, internal hedges and accounting assets. |
| C 34.02 | The `all` and `excluding_ccps` sheets separate the two populations. A counterparty counts once. Trade counts, notional and SA-CCR components use one row per method and netting set. Posted and received margin split after netting by agreement. EAD and RWEA include each capital leg, using pre-floor RWEA where present. |
| C 34.03 | The `sa_ccr` sheet counts distinct trades. Market values and add-ons use the renderer’s grouping. Currency labels identify the ranked rows. |
| C 34.08 | Collateral records at fair value, including direction, margin type and segregation. |
| C 34.10 | CCP trade legs, venue or initial margin records and default fund charges. The total includes the contributing children once. |
| OF 34.07 | The class sheet uses the same PD-band predicates as OF 08.03. Row 0180 spans the bands. The approach total sheets direct reviewers to their class sheets. |
| OF 02.01 | Rows 0050 to 0070 identify signed market, operational and settlement amounts. Row 0080 combines these records with the ledger, including any calculated BA-CVA charge. |
| OF 02.00 | With signed external risks, the available drill-downs cover their rows, the firm U-TREA total when the comparison is available, and the adjusted floor and signed adjustment when applied. Other own-funds rows have no drill-down. |

Missing controls leave the relevant cells unavailable. A mismatched approval that suppresses OF 02
also suppresses its drill-down. A recorded nil contribution remains visible as zero. These checks
explain reported cells and do not change the filing decision.

Archived CRR C 34.02 retains one sheet per netting set. Its C 34.01 and C 34.08 layouts remain
separate from PRA001. Basel 3.1 never falls back to the archived spec for the same coordinate.
C 34.04 and OF 25 have no PRA001 source drill-down here. An unsupported cell returns `None` in
Python or HTTP 404.

### Other ledger templates

**C 09.01**, **C 09.02** and **CR6** are the R25 instrumentation. The two **C 09** geo templates are
the first **C 09-family** sign-aware sweep: their plans pass the CRR supporting-factor adjustment
columns (C 09.01's 0081/0082, C 09.02's 0121/0122) as `negative_cols`, and both fire non-zero and
negative on the tie-out fixture, so the drill-down reconciles the negated, row-backed cells against
their legs' positive magnitudes. **C 09.01** carries the **two-basis** row model: a *primary* cell
keys the **applied** Art. 112 class (`reporting_class_origin`), while the 0020 "Defaulted exposures"
**memorandum** keys the raw **original** class (`exposure_class`) plus the defaulted flag — so on a
defaulted leg whose applied class moved, the two cells of the same row drill *different* legs (Basel
3.1 additionally exercises R7's real-estate rows 0090/0091 through the sweep, its supporting-factor
columns being CRR-only). **C 09.02** keeps a value-dependent unweighted-mean fallback for its PD/LGD
averages when a subset's total EAD is non-positive (`_c09_02_avg_postfix`, on the reported frame the
drill-down reads); it changes no cell's legs, and no fixture subset triggers it — a recorded
limitation, since the sweep does not reconcile a `WeightedAvg` cell and so is not that fallback's
tripwire (a `Sum`-cell fallback would be caught). **CR6** keys the **obligor** basis (`reporting_class_origin`
— Annex XXII bars substitution effects, the opposite basis from CR4/CR5), forces every defaulted leg
into the 100% PD band (row 17) via the derived `cr6_alloc_pd` column, and injects its String PD-range
label into col `a` post-execute (not an addressable numeric cell, skipped by the value-column sweep).

**CR9**, **CR9.1** and **CR10** are the R26 instrumentation — the final item, closing the declarative
estate. All three key a **compound** sheet axis. **CR9** / **CR9.1** key `f"{approach} - {leaf class}"`
on the **obligor** basis (the CR6 basis — Annex XXII bars substitution effects), Basel 3.1 only: like
the CMS pair under CRR, `cr9_plans` yields nothing on a CRR run, so a CRR lineage request degrades to
the same clean `404`. Their value cells are **counts, weighted averages, arithmetic means and
intra-row formulas — no `Sum` cell at all**, so the tie-out sweep is the first to reconcile a whole
sheet by *predicate-match count* rather than a signed total (CR9 forces every defaulted leg into the
100% band via `cr9_alloc_pd`, exactly as CR6 does, and drops empty PD bands post-execute — the sparse
convention). **CR10** keys per **subtemplate** (`sl_type`, plus the CRR `equity` sheet): its fixed
col `c` risk weight — "This is a fixed column. It shall not be altered" — is **unbound** in the spec
and stamped post-execute, so the drill-down reports it as the template's empty policy and reads the
display weight from the reported frame rather than a binding that could disagree (the C 08.06
unbound-0070 precedent; the equity sheet's col `b` is unbound the same way, equity having no
off-balance-sheet leg). Every other CR10 cell is a `Sum`/`SafeSum` and reconciles against its legs.

**C 08.04** and **CR7-A** are the first multi-sheet instrumentations since C 07.00: a lineage request
names the sheet (an exposure class for C 08.04, an origin approach for CR7-A). C 08.04 is the CR8-clone
RWEA flow — its provider drills the **current-period** view (no prior frame), so its opening (row 0010,
a `prior_period` cell) and residual (row 0080, a `formula` deriving from it) rows are **refused** with
the same distinct `404` as CR8's opening/residual rows, while the reported generator keeps threading
the prior frame. **C 08.07** and **OF 02.01** each carry post-execute passes (C 08.07's col-0040
percentage rescale and its fixed structural-null rows; OF 02.01's signed external amounts) that live on
the *reported* frame — the drill-down reads a cell's value from there, so it honours them rather than
contradicting the sheet.

**C 08.01** and **C 08.02** are per-exposure-class IRB templates that share one value surface. C 08.01
carries the first large Annex II §1.3 "(-)" deduction set through lineage since C 07.00 (columns
0035/0040/0050/0060/0070/0102/0103/0256/0257/0290) — the sweep proves the sign-aware reconciliation on
a live negated cell (col 0256, the CRR SME supporting-factor adjustment, fires non-zero on the
*corporate_sme* sheet). Its Total-row col 0080 is the cross-sheet CRM substitution **inflow**, a
`side_context` cell whose plan threads the real per-class value (the C 07.00 pattern) — so it drills
down normally rather than being refused. C 08.02 breaks the same book down by **data-driven** rows
(firm rating grades, else PD bands) and deliberately holds col 0080 at a constant `0.0` at grade grain
(there is no obligor-basis grade home for a cross-class inflow); its string row-label column 0005 is
injected post-execute and is **not** an addressable report cell — the drill-down offers lineage only
for the numeric value columns.

**C 08.03**, **C 08.05** and **C 08.06** complete the C 08 estate. C 08.03 (IRB by PD range) and
C 08.05 (PD back-testing) share a **sparse PD-range** row axis — only populated buckets emit a row,
each keyed on the derived `c08_pd_range` band. C 08.05 is execute-only; C 08.03 keeps a single
post-execute pass on the *reported* frame (the provisions ladder on col 0110). Its on/off-balance-sheet
gross columns (0010/0020) now bind the **sealed per-side gross carriers** — `reporting_gross_on_bs`
and `reporting_gross_off_bs`, sealed at the aggregator exit and summed over the band — so a band with
no off-balance-sheet rows sums `0.0` naturally and the retired on/off whole-bucket fallback (formerly a
value no-op on a loans-only book) is gone. C 08.06 (IRB slotting specialised lending) keys sheets by **SL
type** rather than class, and is the first template with a **per-sheet spec**: the row set is
number-neutral but the *empty*-row set is per sheet, and an empty non-Total category row carries a
**fixed display risk weight** in col 0070 (a zero-fill artefact, not a measured weighted average), so
that one cell is left **unbound** — the drill-down reports the template's empty policy and reads the
value from the reported frame rather than a `WeightedAvg` with no legs that would contradict the screen.

**CMS1 / CMS2 and OF 02.01 are produced only under Basel 3.1**, so a lineage request for one on a CRR
run degrades to the same clean `404` as an uninstrumented template — the provider's `plans()` yields
nothing rather than crashing. **OV1** is the first instrumented template with an out-of-frame
`side_context` cell
(row 27's OF-ADJ) and a `first_non_null` cell (row 26's output-floor multiplier). The drill-down's plan
carries no output-floor summary, but the *reported* template is generated **with** the run's summary —
so row 27 would render null on the drill-down against a real figure on the screen. Rather than break
the never-disagree promise, the resolver **refuses** row 27 with a distinct `404` (*cell reads an
out-of-frame side value this drill-down does not carry*), exactly as CR8 refuses its prior-period rows.
The refusal is **conditional**, not blanket: C 07.00's col 0100 is also a `side_context` cell, but its
plan threads the real per-sheet substitution inflow, so that value is present and the cell drills down
normally. Row 26 (`first_non_null`) reads the sealed `output_floor_pct` and drills down normally.

A single-frame template has no sheet axis, so its cells report `sheet = null` and the `sheet` query
parameter is ignored. CR8 is the first template whose opening row (a `prior_period` cell) and residual
row (a `formula` deriving from it) carry **prior-period** figures. The drill-down runs on the
current-period ledger only, so it cannot reproduce those figures — asking for one returns a distinct
`404` (*cell derives from the prior period; drill-down covers the current-period ledger only*) rather
than a `200` with a null that would contradict a comparative-period report. The closing row (current
period) drills down normally. This keeps the never-disagree promise: a drill-down never shows a value
that differs from the figure on the screen.

The drill-down machinery is template-agnostic (the `SheetPlan` container lives in
`reporting/plans.py`, shared by every generator), so instrumenting the next template is small and
mechanical — a few lines, no new lineage logic:

1. **Extract the plan** — in the template's module, split `generate_<t>` into a
   `<t>_plans(results, cols, framework, errors) -> dict[str, SheetPlan]` builder plus a thin
   `generate_<t>` that executes each plan. Pass `negative_cols` **explicitly** (the Annex II §1.3
   "(-)" deduction set for this template, or `frozenset()` if it has none — it is required, so no
   template silently inherits another's sign convention). This extraction is number-neutral and
   golden-gated.
2. **Register it** — add one `_Provider` entry to `LINEAGE_PLANS` in `reporting/lineage.py`, wiring
   `plans=<t>_plans`, `generate=generate_<t>`, the population `scope` steps in words, and the
   `sheet_label`. For a template with no sheet axis (a single frame), set `single_frame=True`: its
   cells report `sheet = None` and its `plans()`/`generate()` return a one-entry dict.
3. **Add the tie-out** — append `(template_id, sheet)` to `_TIEOUT_CASES` in
   `tests/acceptance/reporting/test_lineage_tieout.py`. The parametrised sweep then checks every
   cell of that sheet (value, kind, predicate satisfaction, sign-aware reconciliation) with no new
   test code.
4. **Note the coverage** — add the template to the "Today that is …" line above.

## References

- Regulation (EU) 2021/451, Annex I/II — COREP; CRR Part 8 — Pillar III
- [Report Template Viewer](report-template-viewer.md) — where a cell key comes from
- `docs/plans/report-cell-lineage.md` — the design, and what is deliberately out of scope
