# Hierarchy & Classification Specification

Counterparty hierarchy resolution, rating inheritance, and exposure class determination.

---

## Counterparty Hierarchy

### Organisation Mappings

The calculator resolves parent-child relationships between counterparties using `org_mappings`:

- A counterparty in an organisation, with no external rating of its own, takes its ultimate
  parent's external rating
- A counterparty in an organisation, with no internal rating of its own, takes its ultimate
  parent's PD and model. This is the firm's election (P1.464, 2026-12-22): CRR / PS1/26
  Art. 172(1)(d) rate each legal entity by itself. The run names the counterparties
  concerned in one warning (`HIE008`), and `internal_rating_inherited_from` in the
  classification audit names the parent
- A counterparty in no organisation, with no internal rating, goes to the Standardised
  Approach

### Multi-Rating Resolution (CRR Art. 138)

When a counterparty has more than one external rating from nominated ECAIs, the
resolver applies CRR Art. 138 rather than picking the most recent:

1. **Per-agency dedup** — multiple assessments from the same agency are first
   reduced to the most recent (one assessment per agency).
2. **Art. 138 selection** across the remaining distinct-agency assessments:
    - 1 assessment → use it.
    - 2 assessments → use the **higher risk weight** (worse of the two).
    - ≥ 3 assessments → take the two assessments generating the two lowest
      risk weights, then use the **higher** of those two (i.e. the
      "second-best" rating).

Resolution is performed on CQS rather than RW because the CQS → RW mapping is
monotone non-decreasing within every SA exposure class, so ranking by CQS
ascending gives the same outcome as ranking by RW. External ratings are **not**
inherited from the parent — only the counterparty's own assessments participate
in Art. 138 resolution.

!!! info "Basel 3.1 additions — Art. 138(1)(g) and Art. 139(6)"
    Basel 3.1 extends Art. 138 with a new sub-point **(g)** and adds a new
    Art. 139(6) "higher-of" rule for institution exposures whose ECAI ratings
    incorporate **implicit government support**. Neither exists in CRR (CRR Art. 138
    has only (a)–(f); CRR Art. 139 has only paragraphs (1)–(4)). The new provisions
    apply **only where the obligor is an institution** and only on the ECRA (rated)
    path — they do not change the per-agency dedup or second-best selection mechanics
    above for corporate, sovereign, or retail obligors.

    **Art. 138(1)(g) is implemented** (pack Feature
    `sa_implicit_support_ratings_disapplied`, Basel 3.1 only): before step 1 above,
    and before the per-exposure short-term override reads the same table, the
    resolver removes every external (ECAI) assessment flagged
    `rating_incorporates_government_support = True` whose counterparty is an
    institution obligor not flagged `is_government_owned_or_sponsored`. Internal
    ratings are never removed — Art. 138 governs ECAI credit assessments — so the
    internal PD / model id selection and its parent inheritance are unaffected. Because the
    assessments leave the *selection set*, the remaining ones go through the 1 / 2 /
    ≥ 3 rule above (a flagged CQS 2 among CQS 1 / 2 / 3 turns a second-best 2 into a
    worse-of-two 3); with none left the institution is unrated (SCRA). Because the
    removal comes before the per-agency dedup in step 1, an agency whose newest
    assessment is flagged is represented by its latest *unflagged* assessment — the
    intended result for one agency's concurrent support-uplifted and stand-alone
    ratings (e.g. Moody's long-term rating and BCA, S&P ICR and SACP), which the
    engine would otherwise treat as history and reduce to the flagged one. The
    consequence: the ratings input must not carry superseded assessments, or an
    agency's stale unflagged rating is used in place of its flagged current one.
    Art. 139(6) is not yet implemented (P1.259b). See
    [B31 SA Risk Weights — Art. 138(1)(g), Art. 139(6)](../basel31/sa-risk-weights.md#ecai-assessment-implicit-government-support-art-1381g-art-1396)
    for the full treatment, including the government-owned / government-sponsored
    exemption and the distinction from Art. 121(6).

### Lending Group Aggregation

Lending groups aggregate exposure across related counterparties for the retail
threshold (CRR Art. 123(c); PS1/26 Art. 123(1)(b)(ii) / 123A(1)(b)(ii) /
147(5)(a)(ii)) and the SME supporting factor's E* (CRR Art. 501(1)). SME
*turnover* is not a lending-group measure — it is sized on the org hierarchy's
consolidated accounts (see [SME Detection](#sme-detection)).

- Members are defined via `lending_mappings`. Each row is a directed edge: the
  parent (lead) controls, or is connected to, the child.
- A group is a lead **and every counterparty reachable from it**, directly or
  through intermediate members — CRR Art. 4(1)(39)(a): "one of them, directly or
  indirectly, has control over the other or others". A chain `G -> X -> Y` is one
  group {G, X, Y}; X's own reach is part of it, not a separate group.
- Mappings that form a **cycle** (`A -> B`, `B -> A`) name no lead: the members
  form one group, keyed by the lowest reference, and `HIE007` names the cycle.
- A counterparty reachable from two leads that do not reach each other
  (`P1 -> Y`, `P2 -> Y`) belongs to **both** groups. The leads are *not* merged
  through the shared member — sharing a dependant does not make one lead's
  difficulties the other's (Art. 4(1)(39)(b)) — so each group keeps its own
  total and Y counts in each. Y's own figure is the **largest** group containing
  it. `HIE007` names every such counterparty. The result does not depend on the
  order of the mapping rows.
- Every consumer reads the same groups (`engine/hierarchy/lending_groups.py`):
  the retail threshold (`lending_group_adjusted_exposure`), CRR Art. 501 E*
  (`compute_e_star_group_drawn`, given the run's `lending_mappings`), the
  scoped-run increments below, and `lending_group_totals` (one row per group; a
  shared member counts in each). The row's `lending_group_reference` names the
  group whose totals it carries — the largest by the threshold amount, ties to
  the lowest reference; null for a counterparty in no group, which aggregates
  its own exposures.
- Every group sum is taken in an order set by the values, not by the rows
  (`engine.utils.order_free_sum`): the same exposures in any row order give the
  same figures to the bit. A plain floating-point sum adds a group's rows in the
  order they arrive, and `spill_edges=True` re-reads a spilled stage edge in a
  different order, so the two modes reported totals one ulp apart (escape log
  2026-12-02).
- Residential property exposures are excluded from retail aggregation per CRR Art. 123(c)
- `org_mappings` control edges are **not** unioned into these groups: the
  Art. 4(1)(39)(a) presumption ("unless it is shown otherwise") is a firm
  election, tracked as its own plan item.
- A larger group moves RWA **either way**. An obligor pushed over the threshold
  leaves the 75% retail weight: an unrated one weighs more, but a rated SME takes
  its corporate rating weight, which can be lower (20% at CQS 1, 50% at CQS 2),
  and the Basel 3.1 output floor's S-TREA falls with it. Under IRB an SME that
  leaves retail is re-routed by the corporate permission, so an own-estimate
  retail LGD can give way to the F-IRB supervisory LGD (lower RWA when the own
  LGD was high, higher when it was low).

#### Group-wide aggregates on solo and sub-consolidated runs

Both aggregates count what the obligor owes to the whole banking group, not only
to the reporting entity: CRR Art. 123(c) "the total amount owed to the
institution and parent undertakings and its subsidiaries"; PS1/26
Art. 123A(1)(b)(ii) "owed to the institution, its parent undertakings, its
subsidiaries and subsidiaries of its parent undertakings"; CRR Art. 501(1) E*
"owed to the institution, its subsidiaries, its parent undertakings and other
subsidiaries of those parent undertakings". Every entity in the reporting-entity
registry sits under the registry root, so every in-registry book is one of
those undertakings.

On a scoped run (`reporting_entity` set) whose population is smaller than the
whole registry — an individual run, or a sub-consolidated / consolidated run
below the root:

1. The scope stage publishes `GROUP_POPULATION`: the feed filtered to **every**
   in-registry book, with rows tagged intragroup to a registry entity removed
   (`engine/scope/resolver.py::resolve_group_population`). It is the population
   a consolidated run at the registry root sees.
2. The hierarchy stage resolves that population with the same resolver (FX,
   facility and counterparty-level collateral allocation) and, per obligor-group
   key (each group of connected clients above, else the counterparty), publishes
   what the rest of the group adds: `max(whole group − the run's own books, 0)` for
   the retail-threshold amount (net of residential cover) and for E*
   (`engine/hierarchy/group_obligor.py`). Measuring both sides with one set of
   rules means a residential pledge whose exposures span the scope boundary is
   allocated as the whole-group run allocates it. Both sides are keyed on the
   groups resolved from the run's `lending_mappings` (never scope-filtered), not
   on the rows' `lending_group_reference`: a shared member booked in another
   entity counts toward each of its groups, not only the one its row reports.
3. The threshold half rides on the exposures as
   `out_of_scope_group_adjusted_exposure`; the classifier tests
   `lending_group_adjusted_exposure + out_of_scope_group_adjusted_exposure`
   against the limit. The E* half is added to its group's total by
   `compute_e_star_group_drawn`. For a counterparty in several groups each
   group's increment is added **before** the largest group is taken, so the
   carrier is that group-wide maximum less the run's own maximum.
4. **AGG004** (WARNING) names the rows that failed the threshold only because of
   debt booked in other group entities. Only natural persons and SME-sized
   obligors are counted — the threshold governs those alone, so a large corporate
   or a bank whose group-wide debt passes the limit raises nothing.

Unscoped runs and whole-group runs (consolidated at the root) publish nothing and
are unchanged. The Art. 123A granularity limb keeps reading the run's own
`lending_group_adjusted_exposure`: it measures the reporting entity's retail
portfolio. Limits: other entities' CCR / SFT exposures are not run through the
group pass, and group entities whose books are not in the feed cannot be counted.

### Facility-to-Exposure Mapping

The `facility_mappings` table links facilities to their underlying exposures (loans and contingents):

- Facility undrawn amount = `max(facility_limit - sum(drawn_amounts) - sum(contingent_nominals), 0)`
- Supports multiple exposure types under a single facility
- Pro-rata allocation of facility-level attributes

### Multi-Level Facility Hierarchies

Facilities can form their own hierarchies (e.g., a master facility with sub-facilities beneath it). The resolver handles this via **facility root lookup** — an iterative traversal that mirrors the counterparty hierarchy pattern:

- **Facility-to-facility edges** are identified from `facility_mappings` where `child_type = "facility"`
- The hierarchy is traversed upward (up to 10 levels) to find the **root facility** for each sub-facility
- Output columns: `child_facility_reference`, `root_facility_reference`, `facility_hierarchy_depth`

#### Graph validation (DQ021 / DQ022)

Every consumer reads the mappings as a **tree**, so the stage makes them one before anything else
reads them (`graph.collect_facility_graph`, `graph.resolve_exposure_mappings`; review findings
RC-01 / RC-02 / SF-03). Each repair is deterministic — independent of row order — and named:

1. **A sub-facility with several parents** keeps its lowest-referenced parent (`DQ021`). Its root
   used to come from a last-wins dict over an unordered `unique()`, so the same input priced
   differently from run to run.
2. **A cycle** (`F1 -> F2 -> F1`, or a self-mapping) makes every member a root of its own
   (`DQ022`); an edge into the cycle from outside it is kept. Every member used to be somebody's
   child, and only roots emit an undrawn row, so every member's commitment vanished.
3. **A loan / contingent under facilities of several roots** keeps only the mappings under the root
   of its lowest-referenced parent (`DQ021` names the ignored ones): a drawing is made under one
   commitment and must not reduce the headroom of every root it was mapped to.
4. **A loan / contingent under several sub-limits of one root** keeps them all — each sub-limit's
   own headroom is reduced by it — but `facility_utilisation_rows` reduces the root's headroom once
   (the mapping pairs are made unique per child and root before the join).

The rule each resolution serves: CRR Art. 4(1)(56) / PS1/26 Glossary "conversion factor" — the
undrawn amount is that of "the commitment ... determined by the advised limit", which one drawing
reduces once — and CRR / PS1/26 Art. 111(1), under which every commitment is measured. No article
sets a graph rule; these shapes are malformed input, which is why the codes are WARNINGs.

#### Undrawn Amount Aggregation

For multi-level facility hierarchies, drawn amounts from loans under sub-facilities are aggregated up to the root facility. The root undrawn equals the parent's headroom net of every drawn loan/contingent across the descendant tree:

```
Root Facility (limit = 1,000,000)
├── Sub-Facility A
│   ├── Loan 1 (drawn = 200,000)
│   └── Loan 2 (drawn = 100,000)
└── Sub-Facility B
    └── Loan 3 (drawn = 150,000)

Root undrawn = 1,000,000 - (200,000 + 100,000 + 150,000) = 550,000
```

Key rules:

- **Root/standalone facilities** produce undrawn exposure records
- **Sub-facilities are excluded** from producing their own undrawn records (avoids double-counting)
- Negative drawn amounts are clamped to zero before aggregation (negative balances do not increase headroom)
- Every facility with `undrawn_amount > 0` (above float dust; see the MOF section) generates an exposure record, committed or not. A
  `committed = False` facility is an **accepted, unconditionally cancellable (UCC) commitment**
  and its row is priced in the UCC bucket `LR` whatever `risk_type` it declares (PS1/26
  Table A1 row (7) 10%; CRR Annex I 4(a) 0%; a declared non-LR type raises `HIE004`). PS1/26
  Glossary "commitment": *"means any off-balance sheet contractual arrangement that has been
  offered by the institution and accepted by the obligor ... This includes but is not limited to
  any such arrangement that may be: (1) unconditionally cancelled by the institution at any time
  without prior notice to the obligor"*. An internal limit never offered to and accepted by the
  obligor is not a commitment at all: supply its `limit` as the accepted amount, or 0.
- A facility with a null `limit` (other than an MOF umbrella, where null means "uncapped")
  generates no record and raises `HIE006`: the commitment's extent is *"determined by the
  advised limit"* (CRR Art. 4(1)(56)), so an unknown limit cannot be measured.

**Currency.** The subtraction `limit − utilisation` is made in the **facility's** currency. Each
loan's `drawn_amount` / contingent's `nominal_amount` is first converted at the run's FX rates:
`amount × rate(child → reporting) / rate(facility → reporting)` (the reporting currency's own rate
is 1). This runs inside unify, before the run's FX step rebases every row to the reporting
currency, so the undrawn row is still stated in the facility's currency. Where the run holds no
rate for either side, that amount is **not netted** — the headroom is never reduced by an amount
the run cannot measure — and `HIE005` names the facility and the currency. Same-currency netting
is unchanged, and with `apply_fx_conversion = False` amounts are netted as supplied (no amount in
the run is rebased, so all are taken to share one unit of account).

```
GBP 10m line, EUR 5m drawn, EUR→GBP 0.85:   undrawn = 10m − 5m × 0.85 = 5.75m GBP
(raw netting gave 5.0m; a JPY 1bn drawing at 0.005 used to clip the whole line to 0)
```

#### Multi-Option Facility (MOF) Waterfall Allocation

A **Multi-Option Facility** is any facility with at least one `child_type='facility'` mapping. Each sub-facility carries its own `risk_type` (and therefore its own SA CCF), so the parent's undrawn headroom is split across sub-facility CCF buckets — not collapsed onto the worst-case CCF as in earlier versions of the engine.

**Allocation rule** (per MOF parent):

1. Compute per-sub headroom: `sub_headroom = max(0, sub_limit − sub_drawn)`, where `sub_drawn` sums loans and contingents directly mapped to that sub (no roll-up), each converted into the **sub's** currency; then convert `sub_headroom` into the **parent's** currency, in which the waterfall caps and emits.
2. Compute parent headroom: `parent_headroom = max(0, parent_limit − total_drawn − total_contingent)` rolled up across the whole descendant tree, each amount converted into the parent's currency.
3. Sort the eligible sub-facilities (see the edge cases) by descending SA CCF — the SA CCF the sub's row **will be priced at** — with deterministic tie-break on `risk_type` then `facility_reference`. The ranking CCF is built from the same `engine/ccf.py` expressions as the CCF stage, on the columns the sub row carries: the sub's own bucket with the umbrella's `is_obs_commitment` (Table A1 row 5 / row 3 residual), then under CRR the Annex I 2(b)/3(b) original-maturity split of an `OC` bucket on the umbrella's dates, and under Basel 3.1 Table A1 row (4)(b) where the row's flag is `True` (the sub's own, or the umbrella's `True` filling a silent sub — see step 5) and the PS1/26 Art. 111(1)(c) lower-of against the sub's `underlying_risk_type`. Row (4)(b) is ranked only on a stated flag: its derivation reads the exposure class and obligor country, which do not exist before classification. The ordering is a worst-case-first allocation policy, not regulation — neither regime mentions multiple-option facilities.
4. Walk subs in order. Allocate `min(sub_headroom_i, max(0, parent_headroom − cum_{i-1}))` to each sub, where `cum_{i-1}` is the running sum of higher-CCF allocations.
5. Emit one `facility_undrawn` row per sub with `allocation > 0` (read past float dust — see below). Each row is priced as the **sub-limit's own item** (PS1/26 Art. 111(1)(b) "the percentage specified in the corresponding row of Column B"; CRR Art. 111(1) / Art. 166(8) / (10)), so it carries, from the **sub**, outright — never coalesced to the umbrella, because a null there carries meaning (P1.452):
    - `risk_type` (resolved from the sub's own `obs_product` through the regime's `obs_product_to_risk_type` map when it states none) and `counterparty_reference`;
    - `underlying_risk_type` — null means "not a commitment to issue", so a cash sub under an umbrella tagged as an LC commitment takes Table A1 row 5 40%, not the umbrella's 20% cap;
    - `is_uk_residential_mortgage_commitment` — tri-state, null means "derive Row (4)(b) on the row's own evidence", so an umbrella's explicit `False` does not suppress it. A sub that **states** the flag keeps it (`True` or `False`); the one fall-back is that a sub stating **nothing** takes an umbrella's `True` — an affirmative statement about the whole commitment covers a silent sub-line, so it is not moved off Row (4)(b)'s 50%;
    - `is_purchased_receivable_commitment` (PS1/26 Art. 166A(5)), `is_short_term_trade_lc` (CRR Art. 166(8)(b) 20%) and `obs_product`.

    Each moved column moves the row's CCF in **both** directions, depending on whether the sub or the umbrella carries the attribute. **`is_short_term_trade_lc` reaches more than the CCF**, and every consumer reads it together with the row's dates, which are the umbrella's (held, below):

    - the Art. 162(3) one-day M floor (both regimes) reads **residual** maturity, so it fires on a trade-LC sub in the **final year of any umbrella**, whatever the umbrella's original term — M falls from the one-year floor to the residual maturity;
    - the Basel 3.1 SA six-month trade windows (the ECRA short-term weight; Art. 121(4) Table 5A for an unrated institution) and the Art. 121(6)(b) sovereign-floor exemption (original maturity under one year) read **original** maturity, so they fire only under an umbrella whose own original term qualifies; they lower the SA risk weight and with it the output floor's S-TREA;
    - under CRR, Art. 121(4) holds an unrated institution's trade finance out of the Table 5 sovereign-derived ladder (the interim 100% residual, P1.326 / P7.8) — an increase. The Art. 140(2) short-term floor reads the same window (an increase where it binds).

    Every other column is the umbrella's. **Held on the umbrella pending an owner decision:** `value_date` / `maturity_date` (the CRR Annex I original-maturity split, and IRB M), `is_obs_commitment`, and `ccf_modelled`. Under a committed, limited umbrella the headroom a sub takes is still the umbrella's commitment (the uncommitted-sub rule below), so a shorter-dated or issued-item sub-line does not lower the CCF on its own terms until that is decided. `ead_modelled` also stays the umbrella's, and is therefore copied onto every waterfall and residual row — which multiplies the single facility exposure value of PS1/26 Art. 166D(3); that is a separate open defect, not settled here. `is_revolving` and the other QRRE-coupled columns stay the root's (P1.355). Provenance is captured in `mof_risk_type_source`.
6. If `parent_headroom > sum(allocations)`, emit one **residual** row at the parent's own `risk_type` and `counterparty_reference` for the leftover headroom.

**"Positive" means above float dust.** Every amount above — a facility's headroom, a sub's slice,
the residual — is a difference of sums. Where the inputs make it exactly zero (a line drawn to its
limit; sub-lines that exactly cover the umbrella's headroom), the binary result is one ulp either
side of zero (9.3e-10 at GBP 7.8m), and *which* side depends on the order the grouped sums meet
their rows. An amount is therefore emitted only when it exceeds
`max(1e-6, 1e-11 × the largest amount it is a difference of)` — the facility's limit, and for a
slice or the residual the waterfall's running sum too. That is one penny on a GBP 1bn line. A bare
`> 0` made the row set depend on summation order: `spill_edges=True` emitted a different,
run-to-run varying set of `_UNDRAWN_RESIDUAL` rows on the 200K benchmark (escape log 2026-11-24).

**Worked example** — sub-limits exceed parent limit (waterfall caps):

```
FAC_01    limit £100m,  parent's risk_type = MR
├── FAC_SUB_01  limit £60m, risk_type = MR  (50% CCF)
└── FAC_SUB_02  limit £60m, risk_type = MLR (20% CCF)
```

| sub | sub_limit | sub_drawn | sub_headroom | CCF | allocation | EAD |
|---|---|---|---|---|---|---|
| FAC_SUB_01 | 60m | 0 | 60m | 50% | 60m | 30m |
| FAC_SUB_02 | 60m | 0 | 60m | 20% | 40m (capped) | 8m |
| residual | — | — | — | — | 0 | — |
| **total** | | | | | **100m** | **38m** |

**Worked example** — drawn loans nets per sub, residual emerges:

```
FAC_01    limit £100m,  parent's risk_type = FR (100% CCF)
├── FAC_SUB_01  limit £50m, MR (50% CCF), Loan_A drawn £20m
└── FAC_SUB_02  limit £30m, MLR (20% CCF)

per-sub: sub_01 headroom = 30m, sub_02 headroom = 30m
parent headroom = 100m − 20m = 80m
```

| sub | CCF | sub_headroom | allocation | EAD |
|---|---|---|---|---|
| FAC_SUB_01 | 50% | 30m | 30m | 15m |
| FAC_SUB_02 | 20% | 30m | 30m | 6m |
| residual (FR) | 100% | — | 80m − 60m = 20m | 20m |
| **total** | | | **80m** | **41m** |

**Output schema**:

- `exposure_reference = "{parent_ref}_UNDRAWN_{sub_ref}"` for sub waterfall rows; `"{parent_ref}_UNDRAWN_RESIDUAL"` for the parent residual row.
- `source_facility_reference = parent_ref` on every row, so facility-level collateral allocation and downstream rollups still group by the MOF parent.
- `mof_risk_type_source = sub_ref` on sub rows; `null` on the residual row.

**Edge cases**:

- **Each sub-line's OWN `committed` flag governs its row.** (Sub rows used to inherit the parent's flag, so committed sub-lines under an uncommitted umbrella were dropped with no warning.)
- **Committed sub under an uncommitted parent** (`committed=False` umbrella): the sub keeps its waterfall row at its own `risk_type`; the umbrella's residual is a UCC commitment, priced as `LR`. Example — umbrella 30m UCC, two committed `OC` sub-lines of 10m with 2m drawn on each: rows of 8m, 8m (`OC`) and a 10m residual (`LR`) — CRR EAD 8m, Basel 3.1 EAD 7.4m.
- **Uncommitted sub** (`committed=False`): a UCC commitment, weighted and emitted in the `LR` bucket. It takes a slice of the parent's headroom only where the parent has not already committed that headroom — an uncommitted parent (whose residual is UCC too) or one with no limit. Under a **committed parent with a limit** it takes nothing: the whole headroom is the parent's commitment and stays at the parent's own `risk_type` in the residual (so moving it into the sub-line's 0% CRR / 10% Basel 3.1 bucket can never reduce capital).
- **Sub-limit in a currency the run cannot convert into the parent's** (no FX rate): the sub takes no slice and `HIE005` names it; the residual carries that headroom.
- **Sub with zero headroom** (fully drawn): drops out of the waterfall — emits no row.
- **Sub described only by its product** (`risk_type` null, `obs_product` set): bucketed by its own product on the regime's map — a plain `DOCUMENTARY_CREDIT` is `MR_ISSUED` (Annex I 2(a), 50%) under CRR and `MLR` (Table A1 row (6)(a), 20%) under Basel 3.1 — and gets its own row. (It used to be dropped from the waterfall, its headroom left in the umbrella's residual.) A sub with neither a `risk_type` nor a mapped product still takes no slice.
- **Sub-limits sum below parent limit**: residual at parent's own `risk_type` covers the gap.
- **Standalone facility (no facility-typed children)**: single undrawn row with parent's own `risk_type` (non-MOF path unchanged).

#### Type Column Handling

The engine's contract is a single discriminator column `child_type`, guaranteed
to exist by the loader edge seal — the resolver itself carries no presence
guards. The loader handles the three accepted input shapes exactly once at
load:

| Input Shape | Treatment (at the loader) |
|-------------|---------------------------|
| `child_type` present | Pass through unchanged. **Producers MUST emit this form.** |
| `node_type` present, `child_type` absent | Renamed to `child_type` at load (legacy alias in `engine/loader.py` `_INPUT_COLUMN_ALIASES`). Do not introduce new `node_type` producers. |
| Neither column present | `child_type` injected as typed nulls by the seal. The downstream filter chain treats null as "no children of any type" — single-level mappings only, no facility hierarchy traversal, no loan or contingent aggregation against the parent. |

A file carrying both `child_type` and `node_type` is structurally ambiguous:
the loader's alias rename collides at schema resolution and the load wrappers
surface it (required table → `DataLoadError`; optional table → DQ007).

## Exposure Classification

### Entity Type to Exposure Class

Counterparty entity type determines the base SA exposure class:

| Entity Type(s) | Exposure Class |
|----------------|---------------|
| `sovereign`, `central_bank` | CENTRAL_GOVT_CENTRAL_BANK |
| `rgla_sovereign`, `rgla_institution` | RGLA |
| `pse_sovereign`, `pse_institution` | PSE |
| `mdb` | MDB |
| `international_org` | INTERNATIONAL_ORGANISATION |
| `institution`, `bank`, `ccp`, `financial_institution` (Basel 3.1: raises **CLS021**, see [entity types](../../data-model/input-schemas.md)) | INSTITUTION |
| `corporate`, `company` | CORPORATE |
| `individual`, `retail` | RETAIL_OTHER (if qualifying) |
| `specialised_lending` | SPECIALISED_LENDING |
| `equity` | EQUITY |

### IRB Exposure Class (Art. 147)

The IRB exposure class (`exposure_class_irb`) is a separate column, read by IRB
model-permission matching and by the Basel 3.1 Art. 147A restrictions. For the
quasi-sovereign entity types it differs from the SA class, because Art. 147(2) has no
RGLA, PSE, MDB or international-organisation class:

| Entity type | CRR IRB class | Basel 3.1 IRB class |
|-------------|---------------|---------------------|
| `rgla_sovereign`, `pse_sovereign` | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(a)) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(c)-(e)) |
| `rgla_institution`, `pse_institution` | INSTITUTION (Art. 147(4)(a)-(b)) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(c)-(e)) |
| `mdb_named` (Art. 117(2) list) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(b)) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(f)) |
| `mdb` (other MDBs) | INSTITUTION (Art. 147(4)(c)) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(f)) |
| `international_org` (Art. 118 list, 0%) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(c)) | CENTRAL_GOVT_CENTRAL_BANK (Art. 147(3)(g)) |

PS1/26 Art. 147(3) assigns regional governments, local authorities, public sector
entities and multilateral development banks to the Art. 147(2)(a) class without
condition, and PS1/26 Art. 147(4) admits only institutions and Art. 119(5) financial
institutions to the institutions class. The CRR Art. 147(4)(a)-(c) "treated as
institutions" limbs therefore have no Basel 3.1 counterpart.

The class is derived from the entity type in `attributes.derive_independent_flags`. The
two regime differences are cited pack Features: `crr_non_named_mdb_institution_irb_class`
(CRR Art. 147(4)(c), P1.276) and `b31_quasi_sovereign_irb_class_central_government`
(PS1/26 Art. 147(3)(c)-(e), P1.303). `subtypes.sync_irb_exposure_class` then copies the
SA class into `exposure_class_irb` for every other entity type, so that SME, retail and
QRRE re-classification reaches the IRB class too. It leaves the RGLA, PSE, MDB and
international-organisation types alone. Before P1.303 it overwrote the named MDB and the
international organisation (and, under Basel 3.1, every MDB) with the SA label, so a
central-government IRB permission could not match them.

On an IRB-routed row, `approach._align_irb_exposure_class` copies the IRB class into the
routing `exposure_class`, which the IRB calculator reads for the PD floor and the
reporting projection reads for the IRB templates' class. It does this for the RGLA / PSE
types, the named MDB and the international organisation. A CRR named MDB or international
organisation on F-IRB / A-IRB is therefore a central-government exposure throughout:

- it takes the central-government PD floor (CRR Art. 160(1) floors only corporates and
  institutions);
- it is reported on the C 08.01 central-government sheet and in C 09.02 row 0010.

A permission row keyed on the SA label (`mdb`, `international_organisation`) no longer
matches either type: Art. 147(2) has no such class. An internally rated row whose firm
holds only such SA-label permissions is routed Standardised, and the classifier raises
the CLS006 warning that its permission rows were all filtered out by exposure class.

The CRR non-named `mdb` is not aligned (its IRB parameters equal the institution ones).
The IRB templates relabel it to the institutions class on the reporting side
(`aggregator._art147_reporting_class`, P1.366). Under Basel 3.1 none of these types reaches
IRB (Art. 147A(1)(a)), so the alignment never fires and the SA class the output floor
reads is unchanged.

### Basel 3.1 Exposure Class Priority (Art. 112)

PRA PS1/26 Art. 112 Table A2 defines 16 exposure classes with a strict priority ordering. When an exposure could belong to multiple classes, the highest-priority class takes precedence:

| Priority | Exposure Class | Art. 112(1) Ref | Table A2 row |
|----------|---------------|-----------------|--------------|
| 1 (highest) | Securitisation positions | (m) | Row 1 |
| 2 | CIUs | (o) | Row 2 |
| 3 | Subordinated debt / equity / own funds | (p) | Row 3 |
| 4 | Items associated with particularly high risk | (k) | Row 4 |
| 5 | Exposures in default | (j) | Row 5 |
| 6 | Covered bonds (eligible) | (l) | Row 6 |
| 7 | Real estate (RESI / CRE / ADC) | (i) | Row 7 |
| 8 | International organisations | (e) | Row 8 |
| 9 | MDBs | (d) | Row 9 |
| 10 | Institutions | (f) | Row 10 |
| 11 | Central governments / central banks | (a) | Row 11 |
| 12 | Regional governments / local authorities | (b) | Row 12 |
| 13 | Public sector entities | (c) | Row 13 |
| 14 | Retail | (h) | Row 14 |
| 15 | Corporates (including specialised lending per Art. 122A) | (g) | Row 15 |
| 16 (lowest) | Other items | (q) | Row 16 |

!!! note "Art. 112(1) letter mapping (verified 17 Apr 2026)"
    The PRA PS1/26 Art. 112(1) letters differ from earlier drafts of this spec:
    covered bonds are letter **(l)** and securitisation positions are letter **(m)**
    (not (m) and (n) as previously shown). Point **(n)** is left blank in the onshored
    text. High-risk is (k) and default is (j). Verified against ps126app1.pdf p.33
    (Art. 112(1) enumeration) and p.33–34 (Art. 112(2) Table A2 priority ordering).

!!! note "Specialised Lending is a Corporate Sub-Type"
    Under SA, specialised lending is classified within the corporate class (Art. 112(1)(g)) with distinct risk weights via Art. 122A-122B. There is no separate Art. 112(1)(ga) — the "(ga)" reference does not exist in the regulation. SL exposures are assigned to the corporate SA class and then sub-classified for risk weight purposes.

**Calculator coverage**: The calculator currently implements classes for: central govt/CB, RGLA, PSE, MDB, institution, corporate, specialised lending, retail, equity, real estate, ADC, and default. Securitisation, CIU (beyond 1,250% fallback per Art. 132(2) / Art. 132c), and covered bonds are tracked as future enhancements.

!!! info "High-Risk Items (Art. 128)"
    Art. 128 was omitted from UK CRR by SI 2021/1078 (effective 1 Jan 2022) and is
    only active under Basel 3.1 (PRA PS1/26, from 1 Jan 2027). The calculator has
    a HIGH_RISK exposure class wired in the classifier and SA calculator for both
    framework paths, but the CRR path application has no current UK legal basis
    (see D3.12). Under B31, Art. 128(2) is left blank — no specific categories are
    named; institutions assess risk per Art. 128(3) criteria.

### SME Detection

Corporate counterparties are reclassified as CORPORATE_SME when the **consolidated
group's** size passes the regime's SME test:

- **CRR:** group turnover < EUR 50m (GBP converted at the configured rate), or —
  when no turnover is known anywhere in the group — group balance-sheet total
  < EUR 43m (Art. 4(1)(128D) → Commission Rec 2003/361/EC Annex Art. 2).
- **Basel 3.1:** group turnover **not more than GBP 44m** — PS1/26 glossary SME:
  "a micro, small or medium enterprise with an annual turnover of not more than
  GBP 44 million where: (1) the annual turnover shall be calculated on the basis
  of the highest consolidated accounts of the group to which the enterprise
  belongs". Turnover only (no balance-sheet limb) and an inclusive bound: GBP
  44,000,000 exactly is an SME. A corporate with no turnover anywhere in its group
  is **not** an SME; **CLS015** names those whose total assets would have
  qualified under the CRR balance-sheet limb.

The regime differences are cited pack Features: `sme_size_assets_fallback` (CRR
on, Basel 3.1 off) and `sme_turnover_threshold_inclusive` (Basel 3.1 on).

**Group figures.** `cp_group_annual_revenue` / `cp_group_total_assets`
(`hierarchy/graph.py::with_group_size_figures`, read by the classifier) are the **maximum** over the counterparty
and **every** org ancestor — parent, grandparent, up to the ultimate parent
(`ancestor_references`, from the hierarchy's org walk). A parent's own figures are
by convention its consolidated audited accounts. Taking every ancestor means an
apex without accounts (a fund, a sovereign owner, a holding company) does not hide
the consolidating parent beneath it. The SME size metric, the Art. 153(4) IRB
firm-size adjustment (`turnover_m`), the Art. 147(4C) large-corporate test and the
Basel 3.1 large-FSE asset test all read these group figures. **CLS016** names
counterparties whose own figures are SME-sized but whose group's are not. The
Art. 501 supporting factor additionally requires the counterparty's own
`annual_revenue` (Art. 501(2)(b) turnover-only gate).

### Retail Qualification

Individual counterparties qualify for retail treatment when:

- **CRR:** Aggregate exposure < EUR 1m (GBP ~873k at default EUR/GBP rate of 0.8732)
- **Basel 3.1:** Aggregate exposure < GBP 880k
- **QRRE limit (IRB Art. 147(5A)(c)):** Largest aggregate nominal exposure to any single individual in the QRRE sub-portfolio ≤ EUR 100k (CRR) / **GBP 90,000** (Basel 3.1). This is a **portfolio-level** constraint, not a per-facility check.
    - The nominal basis is each QRRE-candidate facility's committed limit, counted
      **once per (individual, parent facility)** however many hierarchy legs share that
      parent (a drawn loan plus its `_UNDRAWN` headroom row; a multi-option root's
      waterfall rows, which all key on the root) —
      `engine/classify/subtypes.py::qrre_obligor_aggregate_limit_expr`. The one leg
      that carries the limit is the first *candidate* leg of the group, not its first
      row. Distinct facilities of one individual are summed, so two that each clear the
      limit can together breach it.
    - **Residual (P1.355), still live:** the dedupe key is the leg's *immediate*
      parent, so a multi-option facility is counted once at each grain it has legs on.
      A loan under a sub-line keys on the sub-line, while the root's waterfall and
      `_RESIDUAL` rows key on the root: a 70,000 root with a 25,000 sub-line that
      carries a loan counts 95,000 (`tests/fixtures/p1_320` leg (v)). This
      over-counts, which denies QRRE (the conservative direction), and it is not
      fixed by the once-per-parent rule above.
    - **Reporting-tier guard:** `tests/fixtures/reporting_qrre_headroom_portfolio.py`,
      registered in the supervisory register as `qrre-headroom` under both regimes. It
      holds an individual whose one facility qualifies counted once and fails counted
      per leg, one well inside the limit, one with two facilities past it together, and
      two facilities whose legs differ in candidacy — one whose candidate leg comes
      first, and a loan-free multi-option root whose non-candidate leg comes first.
      `tests/acceptance/reporting/test_qrre_headroom_reporting.py` asserts the C 08.01 /
      OF 08.01 sheet (qualifying revolving or retail other) each leg reports on, reading
      the limit from the pack rather than restating it. It does not reach the P1.355
      residual: that root has no loans. The multi-option root's expected class
      (retail other) is a reading, not the text: the engine counts the root's limit,
      and the owner's P1.355 sign-off keeps that "conservative treatment ... when some
      sibling sub-lines are not QRRE-eligible". Read on the eligible sub-line's own
      limit, its cancellable leg would be QRRE, so adopting that reading reddens the
      test by design.

#### How the per-individual aggregate nominal is built (CRR Art. 154(4)(c) / PS1/26 Art. 147(5A)(c))

The nominal basis is the committed `facility_limit`, summed only over rows that pass
the QRRE gates below (`qrre_obligor_aggregate_limit_expr`). The hierarchy emits one
row per *leg* of a facility, and a leg carries the limit of the facility it is keyed
on: a drawn loan or contingent under a multi-option facility (MOF) is keyed on its
immediate sub-facility and carries the sub-limit, while every MOF waterfall and
`_RESIDUAL` row is keyed on the root and carries the root's limit. The aggregate is
built in three steps, each read back as a plain column so that no window sits inside
another (`arch_check` check 21):

1. **One limit per facility** (P1.320): per (individual, `parent_facility_reference`)
   the facility's limit is counted once, however many legs it has.
2. **Never more than the umbrella** (P1.355): per (individual,
   `root_facility_reference`) the step-1 limits are summed and capped at the root's
   own limit, `root_facility_limit` (joined onto every leg by the hierarchy stage):
   `min(root limit, sum of the limits counted under it)`. An individual cannot draw
   more under an umbrella than the umbrella allows, so a sub-limit is no longer
   charged on top of the umbrella that contains it, and the sub-limits of a fully
   drawn umbrella (which emits no root-keyed row at all) are no longer summed past it.
   The cap is never the largest single sub-limit, which would drop every other
   sub-limit and under-count — nothing validates that the sub-limits sum to no more
   than the root.
3. **Per individual**: the step-2 values are summed per counterparty.

Today's conservative result is kept, deliberately, where the umbrella cannot be
relied on (owner decision, P1.355):

| Case | Treatment | Why |
|---|---|---|
| The root facility has no `limit` | no cap; the root's own headroom rows carry the null limit as unbounded | a "sum of the sub-limits" rule would admit the individual on missing data |
| A limit counted under the root is null | the group stays unbounded | capping missing data at the umbrella would admit it |
| The individual has drawn more under the root than its limit (a zero limit included) | no cap; the step-1 sum is kept | the limit bounds nothing, and capping would count the individual below their own drawn balance |
| A drawing under the root cannot be put in the root's currency (the run holds no FX rate for it) | no cap; the step-1 sum is kept | the drawings cannot be shown to be within the limit |
| A sibling sub-line fails a QRRE gate | the root's waterfall rows still charge the root's full limit to the QRRE sub-portfolio | a waterfall row is one sub's slice of the root's headroom but carries the whole root limit |

Only the root is applied as a cap: an intermediate umbrella in a hierarchy deeper
than two levels is not, which can only over-count.

The cap is keyed on the **individual and** the root, never on the root alone.
Where sub-lines under one umbrella belong to different individuals, each
individual's figure under it is capped at the root's limit separately: the rule
caps the exposure to "a single individual". This is where the cap differs from
headroom netting, which nets per root across every obligor under it — copying
that grain would pool the owners' sub-limits into one capped figure, credit it to
one owner and nothing to the others, and wrongly admit them to QRRE.
`TestTwoIndividualsUnderOneUmbrella`
(`tests/unit/classifier/test_p1_355_qrre_umbrella_cap.py`) and the registered
`qrre-mof` reporting portfolio both go red on that pooling.

**What counts as drawn, and in which currency.** The hierarchy stage puts two
columns on every leg, both read from the root facility (one row per facility
reference, so a facilities table that repeats a reference — DQ004 — copies no
leg; where the copies disagree the joined limit is the one that caps least: null
if any copy's limit is null or the copies disagree on currency, else the
largest):

- `root_facility_limit` — the root's `limit`, as supplied, in its own currency;
- `root_facility_utilisation` — what the leg draws against it: a loan's drawn
  balance and a contingent's amount, which the unified frame holds in
  `drawn_amount` for an on-balance-sheet contingent and in `nominal_amount` for an
  off-balance-sheet one. Each is floored at zero — a credit balance under a
  `netting_agreement_reference` included, which headroom netting does count
  (Art. 195 / 219): a deposit netted elsewhere must not make the umbrella look
  less drawn than its debit balances — a headroom row draws nothing,
  and the amount is put in the **root facility's currency** at the run's FX rates
  — the amounts and the conversion headroom netting uses
  (`facility_undrawn.facility_utilisation_rows`; amounts as stated when the run's
  FX conversion is off) — and is null where the run holds no rate.

The overdrawn test therefore compares like with like, whatever the currency of
each drawing and of the run. The cap itself compares limits as supplied — the
root's limit with the step-1 limits, each in its own facility's currency — which
is exact when the facilities under one umbrella share a currency.
`facility_limit` is never FX-converted, so step 1 and the comparison with the
ceiling read every limit as stated; that is pre-existing and outside this cap.

Capping can only lower an individual's figure, so rows only
ever move from **RETAIL_OTHER** to **RETAIL_QRRE**; the capital effect of that move
goes either way (see the crossover below) and is measured in
`tests/acceptance/test_p1_355_qrre_umbrella_cap_pipeline.py`. The reporting
consequence — the movers leave the other-retail sheet of C 08.01 / OF 08.01 for the
QRRE sheet, while a QRRE and an other-retail obligor survive on theirs — is held by
the `qrre-mof` portfolio (`tests/fixtures/reporting_qrre_mof_portfolio.py`),
registered in the supervisory validation register under both regimes and asserted
in `tests/acceptance/reporting/test_qrre_mof_portfolio.py`.

#### QRRE assignment gates (CRR Art. 154(4)(a)-(b) / PS1/26 Art. 147(5A)(a)-(b))

A revolving regulatory-retail exposure is admitted to the **RETAIL_QRRE** sub-class
(`classify_exposure_subtypes`) only when, in addition to the (c) aggregate-nominal
limit above, it satisfies all of:

| Gate | Condition | Engine signal | Null / direction of error |
|---|---|---|---|
| (a) individuals | exposure is to a natural person | `natural_person_expr()` — `is_natural_person` flag OR `individual` / `natural_person` / `retail` entity type | null/non-natural → **not** an individual → not QRRE (conservative) |
| (b) unsecured | facility is not collateralised | `~is_secured` (`FACILITY_SCHEMA.is_secured`, facility-coupled to drawn + undrawn rows) | null → **unsecured** (backward-compatible; matches absent-collateral handling elsewhere) |
| (b) cancellable | to the extent undrawn, unconditionally cancellable | `undrawn_amount == 0` OR `risk_type` ∈ {LR, low_risk} (the CCF unconditionally-cancellable bucket) | null/non-LR `risk_type` on an undrawn row → **not** cancellable → not QRRE (mirrors the CCF null convention, no divergence) |

Both regimes apply the same conditions (CRR Art. 154(4) is identical; only the (c)
limit *value* differs, from the pack), so the gates are **not** regime-Featured. A row
that fails any gate is left in **RETAIL_OTHER** (never mortgage, never expelled from
retail); this is the conservative direction because QRRE's fixed 0.04 correlation is
below the retail-other correlation at the low PDs typical of performing revolving
retail (the two cross at PD ≈ 7.3%), so QRRE would understate RWA. Above the
crossover the direction reverses, and under Basel 3.1 it reverses sooner: demotion
also lowers the Art. 164(4)(b) LGD input floor, so with a modelled LGD below the QRRE
floor the crossover falls (≈ 2.9% at or below the other-unsecured floor) — measured in
[Facility Share Allocation](../facility-share-allocation.md#candidates-in-obligor-aggregates).
A gate-driven
demotion raises a single **CLS010** classification warning per run. The Art. 147(5A)
**wage-account derogation** (a wage-account-linked collateralised facility is treated as
unsecured) is applied via input semantics — set `is_secured=False` for such a facility.
Conditions (5A)(d) low loss-rate volatility and (5A)(e) consistency with the
sub-portfolio's risk characteristics are supervisory, portfolio-level attestations, not
per-exposure inputs, and are out of scope for row-level classification.

If the **SA regulatory-retail** criteria are not met, the exposure loses its SA
regulatory-retail (75%) treatment. Where it then lands is a regime difference, carried by
the pack Feature `non_qualifying_retail_leaves_retail_class`:

- **CRR** — CRR Art. 123 (last sub-paragraph): exposures that do not comply "shall not be
  eligible for the retail exposures class", so the SA `exposure_class` is reclassified to
  CORPORATE.
- **Basel 3.1** — PS1/26 Art. 123(1)(a) categorises every non-SME natural-person exposure
  as retail; Art. 123A only decides whether it is *regulatory* retail. The row stays
  RETAIL_OTHER as a non-regulatory retail exposure at 100% (Art. 123(3)(c)), and the
  Art. 123B currency-mismatch multiplier (scoped by retail class) still reaches it. An
  SME failing PS1/26 Art. 123(1)(b) is not a retail exposure and moves to CORPORATE_SME in
  both regimes.

!!! warning "SA regulatory retail (Art. 123/123A) vs IRB retail class (Art. 147(5)) — the monetary cap is SME-limb-only in IRB"
    The aggregate-owed cap above (`qualifies_as_retail`) implements the **SA**
    regulatory-retail test (CRR Art. 123 / PS1/26 Art. 123A), which caps natural
    persons for the 75% treatment (and, where a firm elects it, applies the optional
    0.2% granularity test). The **IRB** retail *exposure class* (CRR Art. 147(5)(a) /
    PS1/26 Art. 147(5)(a)) is a **different** rule: it admits **(i)** exposures to
    natural persons with **no monetary cap** and no granularity limb, or **(ii)**
    exposures to an SME **provided** the total amount owed (excluding
    residential-property-secured exposures) does not exceed **EUR 1,000,000 (CRR) /
    GBP 880,000 (PS1/26)**. The cap and granularity limb condition the **SME limb
    only**.

    Consequently, under CRR, a natural person owing more than the cap is expelled
    from SA regulatory retail (`exposure_class` → CORPORATE) but **stays in the IRB
    retail class**: `sync_irb_exposure_class` restores such a row's `exposure_class_irb`
    to RETAIL_OTHER (subject to the Art. 147(5)(c) management-basis condition —
    `is_managed_as_retail` not explicitly False), and `_align_irb_exposure_class`
    propagates it to `exposure_class` for the IRB-routed leg so the retail A-IRB
    formula applies. The natural-person signal is the `is_natural_person` flag OR
    an entity type in `NATURAL_PERSON_ENTITY_TYPES` (`individual` / `natural_person`
    / `retail`); an unknown obligor is treated as NOT a natural person, so the cap
    keeps binding (conservative). The SME limb is unchanged — an SME above the cap
    stays corporate. Under Basel 3.1 the SA class already stays RETAIL_OTHER
    (see above), so the divergence can only run the other way: a natural person with
    `is_managed_as_retail` explicitly False fails Art. 147(5)(c) and its
    `exposure_class_irb` is CORPORATE while the SA class is RETAIL_OTHER — the same
    IRB class it had before RE-03, so IRB permission lookup and routing are unchanged.

### Basel 3.1 Retail Qualifying Criteria (Art. 123A)

Under Basel 3.1, Art. 123A has a two-path structure:

- **Art. 123A(1)(a) — SME retail**: Exposures to SMEs automatically qualify as regulatory retail without further conditions.
- **Art. 123A(1)(b) — Natural person retail**: Three conditions must **all** be met:

1. **Product type** (Art. 123A(1)(b)(i)): The exposure takes the form of revolving credits/lines of credit (credit cards, overdrafts), personal term loans/leases (instalment loans, auto loans, student loans), or small business facilities. Must not be a derivative, bond, or equity instrument. Mortgages are excluded (separate class).
2. **Aggregate amount owed** (Art. 123A(1)(b)(ii)): Total amount owed by the obligor (or group of connected clients), excluding residential real estate exposures, does not exceed **GBP 880,000**. That is the whole of the limb — PS1/26 has **no** 0.2% granularity limb (the 0.2% test is BCBS CRE20.66, which the PRA did not adopt).
3. **Pool management** (Art. 123A(1)(b)(iii)): The exposure is part of a **significant number of similarly managed exposures** with similar characteristics. This is a qualitative/attestation requirement, not a calculated check.

!!! note "Implementation Status"
    - **Condition 1 (product type)**: Not enforced — the calculator relies on input data for product type classification. A dedicated `product_type` field would be needed to validate this condition programmatically.
    - **Condition 2 (aggregate amount owed)**: Implemented — the GBP 880,000 threshold is enforced via lending group aggregation.
    - **Optional 0.2% test**: a firm may evidence condition 3 quantitatively with the BCBS CRE20.66 test (no obligor above 0.2% of the candidate-retail portfolio) by setting `CalculationConfig.enforce_retail_granularity=True`. It is **off by default** (it was on by default until RE-04, applying a limb PS1/26 does not contain). An obligor failing it is non-regulatory retail at 100%. Known limitation: the denominator adds each counterparty's `lending_group_adjusted_exposure` (its group's total), so a group of N members is counted N times. Larger groups therefore inflate the denominator and can let an unrelated small obligor pass. So resolving chains, cycles and shared members into larger groups (P1.465) can LOWER RWA for a firm that elects this test. Counting each obligor's own amount once in the denominator is left to a separate plan item.
    - **Condition 3 (pool management)**: Implemented under Basel 3.1 — non-SME entities must have `is_managed_as_retail=True` to qualify. The loader seals an omitted flag to `False`, so a feed that omits it makes every natural person non-regulatory retail (100%); the classifier's own null default (`True`) is reached only on hand-built frames. SME entities auto-qualify per Art. 123A(1)(a) and are not subject to this condition.
    - **Failure is not an exit from retail**: a natural person failing any condition stays RETAIL_OTHER at the Art. 123(3)(c) 100% weight (RE-03).
    - **SME auto-qualification (Art. 123A(1)(a))**: Explicitly implemented — SME counterparties bypass the three conditions under (b) and qualify for retail treatment directly.

!!! note "No Art. 123A(d)"
    There is no Art. 123A(d) — the article has only two paths (a) and (b), with three sub-conditions under (b). Previous documentation incorrectly described four criteria.

### Large Corporate Revenue Threshold (Basel 3.1)

Under Basel 3.1, corporates with consolidated annual revenue exceeding **EUR 500 million (GBP 440 million)** are classified as **large corporates** and, together with financial corporates, form the Art. 147(2)(c)(ii) subclass restricted to **F-IRB only** (cannot use A-IRB, per Art. 147A(1)(e)). This threshold is distinct from the SME firm-size adjustment threshold (EUR 50m / GBP 44m).

**Group-consolidation basis (Art. 147(4C)(b)(ii)).** The revenue is measured "at the highest level of consolidation which is performed and at which audited financial statements are available" — the *group's* revenue, not the individual counterparty's. The classifier therefore reads `cp_group_annual_revenue` (`hierarchy/graph.py::with_group_size_figures`): the **maximum** of the counterparty's own turnover and the turnover of every org ancestor. A parent's own `annual_revenue` is, by convention, its consolidated audited-accounts figure (which subsumes its subsidiaries). Taking every ancestor rather than only the ultimate parent matters when the apex performs no consolidation with a figure: under a null-revenue fund, the GBP 1bn mid-level holding company is the highest level "at which audited financial statements are available". A small subsidiary of a > GBP 440m group is therefore correctly F-IRB-only even when its own turnover is below the threshold. The `max` (rather than a source-preference coalesce) is the conservative direction for a test that *forces* F-IRB: neither a small subsidiary figure nor a data-anomalous small parent figure can let a large obligor escape.

The SME size test reads the same group figures (see [SME Detection](#sme-detection)); only the Art. 501 supporting factor's turnover-present gate reads the counterparty's own `annual_revenue`.

**Null composition.** `max_horizontal` ignores nulls, so a null own turnover under a revenue-bearing parent yields the parent figure; a standalone corporate (null `ultimate_parent_reference`) yields its own; both-null yields null, at which point the existing conservative default applies (a corporate whose group revenue is null and whose **group** total assets do not confirm SME size is treated as large and **CLS008** is emitted). A subsidiary with null own revenue under a large parent is thus resolved by the roll-up and no longer trips CLS008.

**Warning.** When the roll-up itself drives the restriction — the counterparty's own turnover is at/below GBP 440m but its group turnover exceeds it — a **CLS011** classification warning records that F-IRB was forced by the group rather than the entity, for audit transparency (mirroring the CLS010 pattern). CLS008 and CLS011 are mutually exclusive.

**Who the test reads (P1.321).** Art. 147(4C) assigns an exposure to the (c)(ii) subclass only if "(a) they do not fall within the specialised lending exposure subclass ... and (b) the exposures are to: (i) financial sector entities; or (ii) 'large' corporates". The classifier draws that population in two parts:

- **Entity types.** The revenue test (b)(ii) — and its CLS008 / CLS011 / CLS015 warnings — reads `LARGE_CORPORATE_TEST_ENTITY_TYPES` (`data/schemas.py`): `corporate` and its documented alias `company`, through one shared predicate (`engine/classify/attributes.py::large_corporate_test_entity_expr`). Until P1.321 it keyed on the literal `corporate`, so a GBP 600m `company` kept A-IRB with its own LGD while the identical `corporate` got F-IRB.
- **Specialised-lending exclusion, both limbs.** A row in the specialised-lending subclass (a specialised-lending record with an `sl_type`, so `exposure_class == specialised_lending`) is never in (c)(ii), whatever its obligor's revenue or FSE flag. It is routed by Art. 147A(1)(c)/(d) instead, so an object / project / commodities-finance row on A-IRB keeps its own LGD. Before P1.321 the FSE and revenue limbs both fired on such rows: the approach stayed A-IRB, but the F-IRB LGD-clearing step nulled the own LGD, which then fell to the 40% senior-unsecured fallback with a BR001 warning. CLS008 and CLS011 likewise no longer count a counterparty that has a specialised-lending record; CLS015 (SME turnover unknown) still does, because SME status is not a subclass test.

`specialised_lending` is deliberately **not** in the entity-type list. A `specialised_lending`-typed obligor that has a specialised-lending record is excluded by limb (a) anyway. One with **no** record is classed as a plain corporate yet sits outside the revenue test. Whether the entity-type label alone puts it in the Art. 147(4B) subclass is an open owner decision, recorded as conformance register entry D2 (`tests/conformance/classification_table.toml`).

**Deferral (3-year averaging).** Art. 147(4C)(b)(ii) prescribes "the average annual amount over the last three years". The counterparty schema carries a single point-in-time `annual_revenue`, so the most-recent-figure convention is used; multi-year revenue inputs are a documented future enhancement.

**CRR.** CRR has no financial-/large-corporates subclass — the whole restriction (and the roll-up) is gated on the `approach_restrictions_b31_applicable` feature and is a no-op under CRR, where A-IRB remains available regardless of revenue.

### FSE Classification Requirements

**Financial sector entity (FSE)** classification is required under Basel 3.1 for:

- Applying the correct F-IRB LGD (45% for FSE vs 40% for non-FSE, per Art. 161(1))
- Applying the FI scalar (1.25x correlation multiplier)
- Determining approach restrictions under Art. 147A(1)(e) (**all** FSEs → F-IRB only, not just large FSEs)

The `cp_is_financial_sector_entity` flag is sourced from the counterparty schema and propagated through the classifier. It is used for the Art. 147(4C)(b)(i) subclass, the Art. 147A(1)(e) F-IRB-only block and the Art. 161(1)(a) 45% FSE LGD (supervisory LGD and Foundation Collateral Method LGDU).

**The multiplier population is an FSE population (Basel 3.1).** Art. 153(2) applies the 1.25 multiplier "for all exposures to large financial sector entities and unregulated financial sector entities", and IRB Part rule 1.3 defines both as financial sector entities ("large financial sector entity means any financial sector entity whose total assets ..."; "unregulated financial sector entity means a financial sector entity that is not prudentially regulated ..."). `subtypes.derive_effective_fse_status` therefore overwrites `cp_is_financial_sector_entity` with the effective status — the raw flag OR `apply_fi_scalar` — for every row that is a non-retail exposure to an obligor that is not a natural person, before the approach is assigned, so every consumer above reads one status. Gated on the `fi_scalar_population_is_fse` pack Feature (off under CRR, where no IRB treatment reads FSE status). The scope matters: the A-IRB block and the F-IRB LGD are not class-gated, so reading the flag on a retail leg would move it off A-IRB. Scope is read on the **final** class — the derivation runs after the corporate-to-retail reclassification (Art. 147(5)) and `sync_irb_exposure_class`, so a flagged SME corporate that is managed as retail and reclassified to `retail_other` keeps A-IRB (it is counted under CLS019); a derivation placed beside `requires_fi_scalar` would still see the corporate class and push that leg to the Standardised Approach. Two warnings name the resolution: **CLS018** (rows whose FSE status came from `apply_fi_scalar` alone) and **CLS019** (`apply_fi_scalar` on a natural-person or retail row, not read as FSE status). The converse is not implied — `requires_fi_scalar` is not FSE status: a plain FSE below the large-FSE size test stays an FSE without the multiplier.

### Defaulted Exposures

Exposures flagged with a default status are identified and tracked throughout the calculation. Defaulted status affects risk weighting (e.g., 150% SA risk weight for defaulted unsecured).

## Approach Assignment

### Basel 3.1 Approach Restrictions (Art. 147A)

Under Basel 3.1, PRA PS1/26 Art. 147A mandates specific approaches by exposure sub-class. These are **not optional** — firms cannot choose an alternative even if they have model approval:

| Exposure Sub-Class | Mandatory Approach | Reference |
|-------------------|-------------------|-----------|
| Sovereign (incl. quasi-sovereigns: RGLA, PSE, MDB, Int'l Org with 0% RW) | **SA only** | Art. 147A(1)(a) → Art. 147(2)(a) |
| Institution | **F-IRB only** (no A-IRB) | Art. 147A(1)(b) → Art. 147(2)(b) |
| IPRE | **SA or Slotting only** (no F-IRB/A-IRB) | Art. 147A(1)(c) → Art. 147(2)(c)(i) |
| HVCRE | **SA or Slotting only** (no F-IRB/A-IRB) | Art. 147A(1)(c) → Art. 147(2)(c)(i) |
| **Large corporate (revenue > GBP 440m) AND Financial sector entity (all FSEs)** | **F-IRB only** (no A-IRB) — both share Art. 147(2)(c)(ii) | **Art. 147A(1)(e)** |
| Corporate (other general) | **F-IRB** (default); A-IRB only with explicit Art. 143(2A)/(2B) permission | Art. 147A(1)(f) → Art. 147(2)(c)(iii) |
| Retail — mortgage | A-IRB (if approved) — **unchanged from CRR Art. 151(7)** | Art. 147A(1)(g) → Art. 147(2)(d) |
| Retail — QRRE | A-IRB (if approved) — **unchanged from CRR Art. 151(7)** | Art. 147A(1)(g) |
| Retail — other | A-IRB (if approved) — **unchanged from CRR Art. 151(7)** | Art. 147A(1)(g) |
| Equity | **SA only** (IRB equity removed; Art. 155 left blank) | Art. 147A(1)(h) → Art. 147(2)(e) |
| Specialised lending — OF / PF / CF | SA, F-IRB, A-IRB or Slotting subject to permission | Art. 147A(1)(d) → Art. 147(2)(c)(i) |

!!! note "Implementation Status — Implemented (P1.4 Complete)"
    Art. 147A restrictions are enforced via `IRBPermissions.full_irb_b31()`, which encodes the mandatory approach assignments for sovereign/institution/IPRE/HVCRE/FSE/large corporate/equity sub-classes. The classifier enforces IPRE and HVCRE slotting routing, and blocks FSE and large-corporate exposures from A-IRB (F-IRB only). Equity is restricted to SA. Sovereign sub-classes (RGLA, PSE, MDB, international org with 0% RW) are forced to SA.

    The sovereign-class SA restriction is keyed on the counterparty's entity type alone (`B31_SOVEREIGN_LIKE_ENTITY_TYPES`, applied in `approach._apply_b31_approach_restrictions`): Art. 147A(1)(a) has no currency, country or funding limb, so a central government exposure is SA-only in its domestic currency and in any other. The domestic-currency 0% of CRR Art. 114(4)/(7) is an SA risk weight, not an approach gate — under CRR a firm with a central government IRB permission routes such an exposure to IRB (Art. 150(1) permanent partial use is an election). The restriction stays complete only while every entity type mapped to the central government, RGLA, PSE or MDB SA class is in that set; `tests/contracts/test_sovereign_approach_gate.py` enforces it.

    The IPRE / HVCRE slotting is forced only where an IRB permission covers the exposure — an org-wide map granting slotting / F-IRB / A-IRB for `specialised_lending`, or a matching `model_permissions` row with no matching `standardised` (Art. 148 / 150) row. Art. 147A is an IRB-Part rule and Art. 107(1) makes every IRB approach, slotting included, subject to permission, so an SA-only firm (the default `PermissionMode.STANDARDISED` factory) and an Art. 150 SA permission keep IPRE / HVCRE on the Standardised Approach — limb (i) of Art. 147A(1)(c). See [Model Permissions](../basel31/model-permissions.md#iprehvcre-routing).

!!! info "Retail Rows Are Carry-Forward from CRR Art. 151(7)"
    The three retail rows (mortgage, QRRE, other) in the Art. 147A table above restate
    an existing CRR obligation in the Basel 3.1 structured form. CRR Art. 151(7) already
    required firms applying IRB to retail to "provide own estimates of LGDs and conversion
    factors" (i.e. A-IRB); CRR Art. 151(8) explicitly restricted F-IRB to exposure classes
    (a)–(c), omitting retail (d). Accordingly, Art. 147A(1)(g) is a **carry-forward**, not
    a new Basel 3.1 restriction. See the detailed note in
    [`../basel31/model-permissions.md#art-147a-approach-restrictions`](../basel31/model-permissions.md#art-147a-approach-restrictions)
    and the CRR/B31 comparison matrix in
    [`../../framework-comparison/key-differences.md#irb-approach-restrictions`](../../framework-comparison/key-differences.md#irb-approach-restrictions).

!!! note "The A-IRB rung needs an A-IRB LGD (both regimes)"
    On the model-permission path A-IRB requires an own LGD (`lgd`, or `ccr_modelled_lgd`
    on a CCR row) or an LGD the rule supplies: a purchased corporate receivable whose PD
    the Art. 160(2)/(6) method derived, on an obligor not in default (Art. 160(3) sets a
    defaulted obligor's PD at 100%) (PS1/26 Art. 161(2)(a); CRR Art. 161(2)), or
    retail dilution risk on a PD set
    equal to the dilution EL (PS1/26 Art. 164(1)(b) / 163(3)(a); CRR Art. 164(1) /
    163(3)), which no retail row derives today. A row with neither keeps its route (F-IRB
    if an F-IRB permission also matches, else SA or slotting) and draws a **CLS017** warning naming the
    approach it landed on (CRR Art. 151(7)/(9); PS1/26 Art. 151(7)(b)). The
    managed-as-retail-without-LGD rung, on either permission source, reads the lending
    `lgd` and holds a row whose obligor is managed as retail and qualifies as retail on SA
    without one, because a retail-eligible exposure's default-risk LGD is an own estimate
    (CRR Art. 164(1); PS1/26 Art. 164(1)(a)). Retail is natural persons or SMEs only
    (Art. 147(5)(a)), and the rung has no such limb, so it lets one population past: a
    non-SME obligor's derived-PD corporate receivable (not in default) fails (a)(ii), is
    corporate with an own LGD or without (CRR Art. 147(7); PS1/26 Art. 147(4A)), and takes
    A-IRB at the rule's LGD wherever the A-IRB rung takes it (on an F-IRB-only map, or where
    Basel 3.1 Art. 147A blocks A-IRB, it keeps its SA route). An SME's receivable stays on
    SA on every permission map, a derived-PD receivable included. CLS017 names a demotion
    only where an own LGD would have taken the row to A-IRB, judged on the row as the
    classifier would have built it with that LGD — an SME managed as retail is then in the
    retail class, where no receivables PD is derived — so an SME's derived-PD receivable is
    not named, and its firm-PD row only where the retail class holds an A-IRB permission.
    The specialised-lending A-IRB rung needs an LGD on both
    permission sources, so an SL row without one falls to slotting with CLS017 (except a
    Basel 3.1 IPRE / HVCRE row, slotted whatever its LGD). The org-wide A-IRB
    rung itself has no LGD term, so an org-wide non-SL row the managed-as-retail rung does
    not catch stays on A-IRB without an LGD — with a `purchased_receivables_subtype` and a PD the
    derivation did not supply it is priced at the supervisory subtype LGD and named by
    nothing (P1.348 residual (d)). See
    [Model Permissions](../basel31/model-permissions.md#a-irb-permission-no-own-lgd).

### Art. 112 Table A2 Priority Ordering

When an exposure qualifies for multiple SA exposure classes, the highest-priority class takes precedence. See the priority table in the [Exposure Classification](#exposure-classification) section above. The classifier should apply this ordering systematically rather than relying on entity type alone.

### Dual-Approach Split

Based on IRB permissions in the configuration, exposures are routed to:

1. **SA** - Standardised Approach
2. **IRB** - Foundation IRB or Advanced IRB
3. **Slotting** - Specialised lending categories
4. **Equity** - Equity exposures (pass-through, no CRM applied)

## Real estate classification derivation

The Basel 3.1 SA real-estate framework (Art. 124 to Art. 124L) relies on a number
of classification flags — `is_adc`, material dependence (`has_income_cover`),
`is_mixed_use`, `exposure_subclass` for corporate granularity — that the
pipeline largely consumes as **pre-tagged** inputs from the caller. Each
subsection records the regulatory expectation for full compliance and what the
hierarchy and classifier derive today.

### ADC classification trigger (PS1/26 App 1, Art. 124K)

**Verbatim PDF definition (PS1/26 App 1, p.3, Glossary entry):**

> "*ADC exposure* means an exposure to a corporate or special purpose entity
> financing any land acquisition for development and construction purposes, or
> financing development and construction of any residential real estate or
> commercial real estate."

**Verbatim PDF quote (PS1/26 App 1, p.58, Art. 124K):**

> "Subject to paragraph 2, an institution shall assign a risk weight of 150%
> to an ADC exposure. An institution may assign a risk weight of 100% to an
> ADC exposure financing any land acquisition for the development and
> construction of residential real estate, or financing the development and
> construction of residential real estate if: (a) the exposure is subject to
> prudent underwriting standards …; and (b) at least one of the following
> conditions is met: (i) legally binding pre-sale or pre-lease contracts …
> amount to a significant portion of total contracts; or (ii) the borrower
> has substantial equity at risk."

**Expected derivation.** ADC classification should be derived from the
conjunction of:

- `product_type ∈ {construction_loan, development_finance}` **OR**
  `acquisition_financing == True` **OR** the exposure funds ADC activity as
  defined in the Glossary;
- `counterparty_entity_type ∈ {corporate, spv, special_purpose_entity}`
  (natural-person ADC lending is out of scope of Art. 124K by definition); and
- the property purpose is development/construction of RRE or CRE (not a
  completed income-producing or owner-occupied building).

**Current implementation.** `is_adc` is derived by the classifier
(`engine/classify/attributes.py::_build_is_adc_expr`) from four signals —
the loan/facility `is_under_construction` flag, a development-finance
`product_type`, a loan-row `property_type` of `adc`, or an `is_adc=True` or
`property_type` of `adc` on any real-estate **collateral** row
linked to the exposure (direct, facility or counterparty level, any-True per
beneficiary; carried by the hierarchy stage as `re_collateral_is_adc`) — all
behind the definition's corporate / SPE gate, so a natural person's
self-build is never ADC. The collateral `is_presold` flag reaches the
Art. 124K(2) branch the same way (`re_collateral_is_presold` → `is_presold`),
but only when every property linked to the exposure is residential — a mixed
residential / commercial security is not residential ADC and takes 150% in any row order.
Before review RE-01 / RE-02 the collateral flags were read by nothing: ADC
lending flagged only on its property was loan-split onto the regulatory-RE
tables (B31 20% instead of 150%; CRR 35% instead of the corporate 100%), and
the Art. 124K(2) 100% weight was unreachable.

!!! note "Art. 124K(2)(b)(ii) — equity at risk — is not representable"
    `is_presold=True` attests condition (a) (prudent underwriting) and limb
    (b)(i) (pre-sale / pre-lease contracts). No input carries limb (b)(ii),
    "the borrower has substantial equity at risk", so a residential ADC
    exposure that qualifies only through it stays at the conservative 150%.

### Residential-presence flag for the Basel 3.1 IRB retail floors (P1.324)

The classifier puts every property-secured retail exposure in `retail_mortgage`,
commercial security included — right for R = 0.15 (Art. 154(3), "secured by
immovable property collateral"), the CRR Art. 164(4) 15% commercial LGD bucket and
the OF 08.01 retail CRE sheets. Art. 147(5B), though, assigns only "retail exposures
secured by residential immovable property" to the (d)(ii) subclass, and three
Basel 3.1 IRB treatments read that subclass (see the
[A-IRB specification](../basel31/airb-calculation.md#retail-secured-only-on-commercial-property-p1324)).

To tell the two apart, `engine/hierarchy/enrich.py::enrich_with_residential_security`
adds `re_collateral_may_be_residential`: True wherever a collateral row that is, or may
be, residential property reaches the exposure. A row is residential when its
`property_type` is `residential` or its `collateral_type` is a residential synonym
(`data/schemas.py::RESIDENTIAL_REAL_ESTATE_COLLATERAL_TYPES`); a real-estate row of any
recognised spelling (`REAL_ESTATE_COLLATERAL_TYPES`) not reported as `commercial`
(ADC, or no type) may be residential. It follows every route the CRM allocates
collateral on:

| Route | How the flag reaches the exposure |
|-------|-----------------------------------|
| Direct pledge | `beneficiary_reference` = `exposure_reference` (an unrecognised beneficiary type reads as direct, as in the CRM) |
| Facility pledge | the parent facility **or any ancestor** (`ancestor_facilities`, the CRM's cascade) |
| Obligor pledge | `counterparty_reference` |
| `collateral_links` | each link's beneficiary, at its own level, as well as the collateral row's own beneficiary |

It is any-True per beneficiary and OR-ed across the levels, never weighted and
independent of input row order. That is the difference from the two older carriers:
`residential_collateral_value` is drawn-basis and immediate-parent only (0 on a
facility's undrawn row, blind to a grandparent pledge, a link or a synonym-typed
house), and `property_type` is keep-first (a house-and-shop security reads
`commercial` when the shop comes first). It records presence, not recognition — an
ineligible house still counts — and reads only the `collateral` and
`collateral_links` tables; it is a definite False when no usable collateral table is
supplied. It is required on every edge from `hierarchy_resolved` to `re_split_exit`.

### Art. 124(4) mixed-use splitting

**Verbatim PDF quote (PS1/26 App 1, p.50, Art. 124(4)):**

> "An institution shall split a mixed real estate exposure into a residential
> real estate exposure and a commercial real estate exposure according to the
> ratio of the values of the residential real estate and the commercial real
> estate that the exposure is secured by. An institution shall assign the
> relevant risk weights set out in Article 124J to each part of the exposure
> …"

**Expected derivation.** When an exposure's collateral comprises both RRE and
CRE portions, the exposure must be split pro-rata by property value. The RRE
portion is risk-weighted under Art. 124F–124I (as RRE), and the CRE portion
under Art. 124J (as CRE) — each with its own RRE/CRE-specific LTV and
materially-dependent logic. A single blended risk weight is not permitted.

**Current implementation.** Real-estate exposures are classified as either RRE
or CRE on the basis of a single `is_residential_real_estate` flag. Mixed-use
splitting is not performed.

!!! warning "Not yet implemented — Art. 124(4) mixed-use splitting"
    See **IMPLEMENTATION_PLAN.md P1.141** (mixed-use pro-rata splitting). This
    requires new input fields: residential portion value, commercial portion
    value (or a ratio), and the ability to emit two classified rows per input
    exposure.

### Art. 124E three-property limit for "materially dependent"

**Verbatim PDF quote (PS1/26 App 1, p.54, Art. 124E(1)–(2)):**

> "A residential real estate exposure is materially dependent on the
> cash-flows generated by the property unless it is: (a) to one or more
> natural persons and the exposure is secured by a single property that is
> the obligor's primary residence; (b) to one or more natural persons that
> individually meet the three property limit in accordance with paragraph 2;
> …
>
> A natural person meets the three property limit referred to in point (b)
> of paragraph 1 if they have no more than three qualifying properties. A
> qualifying property is a property that is residential real estate, is not
> the primary residence of the natural person and that is either: (a)
> security for a residential real estate exposure to the natural person …;
> or (b) security for a residential real estate exposure to an entity which
> is created specifically to finance and/or operate immovable property,
> where the natural person acts as a guarantor …"

Art. 124E(4): "each separate housing unit shall count as an individual
property, including for real estate exposures secured by a single charge."

**Expected derivation.** A natural-person obligor with more than three
qualifying properties fails limb (b), and their residential exposures flip
from Art. 124F (not materially dependent — the 20% loan split plus the
Art. 124L counterparty weight) to Art. 124G (materially dependent — whole-loan
Table 6B), or, for a non-qualifying ("other") residential exposure, from
Art. 124J(2) (the Art. 124L counterparty weight) to Art. 124J(1) (150%). Two things follow from the text. First, the primary residence is
**never** a qualifying property, so the count excludes it. Second, limbs (a)
and (b) are **independent**: the exposure secured by the borrower's single
primary residence is not materially dependent whatever their buy-to-let count.
The count runs across **all** lenders' exposures ("regardless of which lender
has the residential real estate exposure"), which a single-firm calculator
cannot see, so it is an input.

**Current implementation (Basel 3.1 only; Feature
`b31_art_124e_three_property_limit_applies`, disabled in the CRR pack).**

| Input | Where | Meaning |
|-------|-------|---------|
| `qualifying_property_count` | counterparty | The Art. 124E(2) count: residential properties other than the person's primary residence, all lenders, each housing unit counted. Null = unknown (no re-route) |
| `is_primary_residence` | real-estate collateral | The property is one housing unit and is the obligor's primary residence. Read only on a `property_type` residential row. Null = not attested |

1. The hierarchy (`engine/hierarchy/enrich.py::_single_primary_residence_expr`)
   sets `re_collateral_is_primary_residence` where the exposure's real-estate
   security is exactly **one** linked collateral row — one row, at one of the
   direct / facility / counterparty levels — and that row is a residential
   property flagged `True`. A home pledged beside a buy-to-let, two flagged
   properties, or a loan-level property plus a counterparty-level one is not "a
   single property". A **commercial** row never carries limb (a), flag or no
   flag: Art. 124E(1)(a) is a limb of the residential test, and a commercial
   exposure is decided by Art. 124E(6) — materially dependent "except where each
   property ... is predominantly used by the borrower for its own business
   purpose", which a home is not (the same residential gate the sibling
   `re_collateral_is_presold` applies for Art. 124K(2)).
2. The classifier (`engine/classify/re_dependence.py::_three_property_breach_expr`)
   sets `has_income_cover = explicit OR (natural person AND count > 3 AND NOT
   re_collateral_is_primary_residence AND NOT commercial-only security)`. An
   explicit `is_income_producing = True` is the institution's own assessment and
   stands; only the derived re-route is spared. The flag is never null. The
   breach is part of the **residential** test (Art. 124E(1)): pure commercial
   security that a `property_type` names commercial is decided by Art. 124E(6)
   alone, so an attested `False` there stands (P1.262 review round 13; before it
   the breach overrode the attestation, and a flagged natural person's commercial
   loan at LTV 0.5 took Art. 124I 100%, 400,000, instead of Art. 124H(1) 60%,
   240,000). Mixed security keeps the breach for its residential part, and so does
   property with no `property_type`. "Natural person" is `natural_person_expr()` —
   the `is_natural_person` flag OR an `individual` / `natural_person` / `retail`
   entity type — as for every Art. 124E exception. Before P1.262 the breach read
   the flag alone, and `is_natural_person` is loader-defaulted `False`, so an
   `individual` with the flag unset kept the Art. 124F split above the limit. It
   now takes its flagged twin's Art. 124G weight (P1.262 review round 12): mostly
   up — mortgage, residential LTV 0.75, count 4, EAD 400,000: 165,333.33 to 200,000
   — and down behind charges ranking ahead, where the Art. 124F split was above
   Art. 124G(2): LTV 0.70 behind prior charges of 0.50 of the value, 377,142.86 to
   200,000.

Measured (P1.473 acceptance test, 500,000 property, LTV 0.60, count 4). Every
consumer of `has_income_cover` moves with the flag, so the exception reaches
more than the Art. 124F / 124G choice. It **lowers** RWA:

- A 300,000 first charge on the flagged home moves from Art. 124G 35% (105,000)
  to the Art. 124F split, 275,000 × 20% + 25,000 × 75% = 73,750 (RW 0.245833).
  The same holds when the home loan sits beside the landlord's own buy-to-let
  loans at **one** counterparty: limb (a) tests the exposure's security, not the
  obligor's, so the home is 73,750 and each buy-to-let stays 105,000.
- The same 300,000 on a flagged home that is not regulatory real estate
  (`is_qualifying_re` False, an "other" residential exposure) moves from
  Art. 124J(1) 150% (450,000) to Art. 124J(2), the Art. 124L(1)(a) 75%
  natural-person weight (225,000) — the largest cut measured here.
- A **defaulted** flagged home (no provisions) moves from Art. 127(1)(a) 150%
  (450,000) to Art. 127(3), "a residential real estate exposure which is a
  defaulted exposure and is not materially dependent ... 100%" (300,000).
- A natural person booked `entity_type` corporate with `is_natural_person` True
  (a sole trader), product `term_loan`, changes **row shape**. Before, the
  re-route kept the row off the real-estate splitter, leaving one corporate row
  at 100% (300,000; that weight is the separate P1.262 routing gap). After, the
  row is a split candidate and comes back as **two legs**: `_sec` 275,000 × 20%
  on the real-estate class (OF 07.00 real_estate sheet) and `_res` 25,000 at the
  corporate 100% (corporate sheet) = 80,000. The rule's residual weight is
  Art. 124L(1)(a) 75% (73,750 in all). The engine's 100% is a separate defect,
  and the test pins it so that a fix shows. A `retail_mortgage` row, by contrast,
  is priced within the row and keeps one row.
- On A-IRB retail mortgages the same loans' SA-equivalent RWA (the output
  floor's S-TREA) moves identically: 105,000 → 73,750, 450,000 → 225,000 and,
  for the defaulted home, 450,000 → 300,000.

A commercial-typed property flagged as the home does not move: Art. 124I(1)
100% (300,000) before and after.

The exception can also **raise** RWA: a 50,000 junior charge behind a 250,000
third-party prior charge moves from Art. 124G(2) 35% × 1.25 = 0.4375 to
Art. 124F(2)(a), where the prior charge uses up the 20% band (rule value 0.475;
the engine gives 0.704167 until P1.449 fixes the stacked-LTV denominator).
CRR has no such test and is unchanged (35% on every first charge; CRR
Art. 127(3) 100% on the defaulted home).

!!! warning "Residual — inputs the exception cannot yet use"
    Limb (a) is read from collateral rows only: a loan whose property data is
    carried on the loan row (`ltv` / `property_type`, no collateral row) cannot
    attest a primary residence and stays on the count re-route. Multi-property
    mortgage rows are P1.471.

!!! info "Reassessment obligations (Art. 124E(5) and (7))"
    Art. 124E(5) requires institutions to **reassess** material dependency of a
    residential RE exposure whenever a new residential-RE-secured loan is issued to the
    obligor (including replacement loans). Discretionary updates at other times are
    permitted only if new information is applied consistently portfolio-wide —
    Art. 124E(5) explicitly prohibits selective reassessment aimed at reducing own-funds
    requirements. Art. 124E(7) requires **commercial RE** reassessment at least annually.

    The mandatory residential trigger is **obligor-level**: a new RRE loan to the same
    borrower at a different address re-opens the paragraph-2 three-property count for
    every existing RRE exposure to that borrower. See the
    [B31 SA spec reassessment subsection](../basel31/sa-risk-weights.md#reassessment-triggers-residential-re-art-124e5)
    for verbatim PS1/26 wording.

### Art. 147A(1)(e)/(f) subclass reporting for corporates

**Verbatim PDF quote (PS1/26 App 1, p.92, Art. 147A(1)(e)–(f)):**

> "(e) for point (c)(ii) of Article 147(2) (financial corporates and large
> corporates): (i) the Standardised Approach for exposures where permission
> has been granted under Article 148 or Article 150; (ii) the Foundation
> IRB Approach for all other exposures within that exposure subclass;
>
> (f) for point (c)(iii) of Article 147(2) (other general corporates):
> (i) the Standardised Approach for exposures where permission has been
> granted under Article 148 or Article 150; (ii) the Advanced IRB Approach
> for exposures where permission has been granted under Article 143(2A) or
> (2B) to use the Advanced IRB Approach; (iii) the Foundation IRB Approach
> for all other exposures within that exposure subclass …"

**Expected derivation.** Corporate exposures subject to Art. 147A should
carry three distinct `exposure_subclass` values corresponding to the
Art. 147(2)(c)(ii)/(iii) split:

| Sub-class | Trigger | Approach gate (Art. 147A) |
|-----------|---------|---------------------------|
| Large corporate | consolidated annual revenue > GBP 440m (EUR 500m) | Art. 147A(1)(e) — F-IRB only |
| Financial sector entity (FSE) | `cp_is_financial_sector_entity == True` — the effective status, which includes an obligor flagged `apply_fi_scalar` (IRB Part rule 1.3) | Art. 147A(1)(e) — F-IRB only |
| Other general corporate | Corporate not meeting the above | Art. 147A(1)(f) — F-IRB default; A-IRB with Art. 143(2A)/(2B) permission |

Even though large corporate and FSE share the same approach restriction
(F-IRB only), they should be reported separately because COREP templates
split these sub-classes on distinct rows and PRA Pillar 3 disclosures
(Annex XX / XXII) use sub-class-level granularity. Likewise, "other general
corporates" differs in that A-IRB remains available with the Art. 143(2A)/(2B)
permission.

**Current implementation.** The classifier enforces the approach restrictions
(F-IRB block on large corporates and FSEs) but does not emit a distinct
`exposure_subclass` value for each of (d), (e) and (f). All three flow
through as a generic `CORPORATE` class with approach-level distinction only.

!!! warning "Not yet implemented — Art. 147A subclass reporting"
    See **IMPLEMENTATION_PLAN.md P2.28** (CR9 row taxonomy — AIRB RE 4-way and
    FIRB financial / large corporate sub-rows) and the related P2.25 CR5 gap.
    The sub-class distinction has **no impact on risk-weight or RWA**; it is
    purely a reporting granularity gap.

### FX Conversion

All monetary values are converted to the base currency (GBP) using provided FX rates before calculation.

## Key Scenarios

!!! note "Test Coverage"
    Hierarchy and classification are validated through unit tests (`test_hierarchy.py`, `test_classifier.py`) and integration tests (`test_loader_to_hierarchy.py`, `test_hierarchy_to_classifier.py`), not dedicated acceptance test scenarios. The scenario IDs below document the key behaviours for traceability.

### Hierarchy Resolution (HIER)

| Scenario ID | Description |
|-------------|-------------|
| HIER-1 | Rating inheritance — child counterparty inherits CQS from rated parent |
| HIER-2 | Multi-level hierarchy — rating traversed upward through two or more parent levels |
| HIER-3 | Lending group aggregation — turnover/exposure summed across group members |
| HIER-4 | Facility hierarchy — sub-facility undrawn amount aggregated to root facility |
| HIER-5 | Shared membership, chains and cycles — a counterparty in two lending groups counts in each and is tested against the largest; a chain or cycle is one group; `HIE007` names overlaps and cycles (`tests/unit/engine/test_lending_group_closure.py`) |
| HIER-6 | Negative drawn amount clamping — negative balances do not increase undrawn headroom |
| HIER-7 | Multi-rating resolution — CRR Art. 138 applied when ≥ 2 external ratings present |
| HIER-8 | Group sums do not depend on row order — the threshold amount, E\*, the scoped-run increments and `lending_group_totals`, bit-identical in forward, reversed and shuffled order (`tests/unit/engine/test_lending_group_sum_order.py`) |

### Exposure Classification (CLASS)

| Scenario ID | Description |
|-------------|-------------|
| CLASS-1 | Entity-type to exposure class mapping (e.g., `sovereign` → CENTRAL_GOVT_CENTRAL_BANK) |
| CLASS-2 | SME detection — corporate reclassified as CORPORATE_SME when turnover < threshold |
| CLASS-3 | Retail qualification — individual reclassified as RETAIL when aggregate exposure < threshold |
| CLASS-4 | Retail breach — exposure exceeding threshold reclassified as CORPORATE |
| CLASS-5 | Art. 112 priority ordering — higher-priority class takes precedence (e.g., equity > corporate) |
| CLASS-6 | Art. 147A approach restriction — FSE forced to F-IRB, sovereign forced to SA (Basel 3.1) |
| CLASS-7 | Large corporate restriction — revenue > GBP 440m forced to F-IRB (Basel 3.1, Art. 147A(1)(e)) |
| CLASS-8 | Defaulted exposure identification — default status flag propagated through classification |
