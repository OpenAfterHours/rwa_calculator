# Output Floor Specification

Basel 3.1 output floor mechanism limiting the benefit of internal models relative to the Standardised Approach.

**Regulatory Reference:** PRA PS1/26 Art. 92(2A)–(2D), Rules 3.1–3.3
**Test Group:** B31-F

---

## Requirements Status

| ID | Requirement | Priority | Status |
|----|-------------|----------|--------|
| FR-6.1 | Output floor calculation — RWA_floored = max(RWA_IRB, floor% × RWA_SA) | P0 | Done |
| FR-6.2 | PRA 4-year transitional schedule (60%–72.5%, 2027–2030) | P0 | Done |
| FR-6.3 | OF-ADJ own funds adjustment | P1 | Done |
| FR-6.4 | Entity-type carve-outs (Art. 92(2A)(b)–(d)) | P2 | Done |
| FR-6.5 | GCRA qualifying criteria (Art. 110, Reg (EU) 183/2014) documented | P1 | Done (documentation — institution-supplied input) |
| FR-6.6 | Unrated corporate S-TREA election — flat 100% vs IG/non-IG split with PRA notification (Art. 122(8)) | P2 | Done — its own engine switch, `output_floor_investment_grade_election` (Art. 122(8)(b); default = branch (a)), independent of the Art. 122(6) SA permission (P1.475); the PRA notification is firm governance upstream of the calculator |
| FR-6.7 | S-TREA prices IRB / slotting rows on the SA Art. 111 exposure value (Table A1 factor, net of specific credit risk adjustments), with SA funded CRM as one firm election (Art. 92(3A)(b)(ii), 108(1), 111, 191A) | P1 | Done (P1.474) |

---

## Overview

The output floor prevents IRB firms from reducing their total RWA below a specified percentage of what
the Standardised Approach would produce. This addresses the concern that internal models can produce
unjustifiably low capital requirements.

!!! warning "PRA vs BCBS Schedule"
    The PRA adopts a **4-year** transitional schedule (2027–2030), not the BCBS 6-year schedule
    (2023–2028). All PRA dates are shifted to align with the UK implementation timeline.

## Floor Calculation

The full TREA formula from PRA PS1/26 Art. 92(2A) is:

```
TREA = max{U-TREA; x × S-TREA + OF-ADJ}
```

Where:

- **U-TREA** = un-floored total risk exposure amount (Art. 92(3))
- **S-TREA** = standardised total risk exposure amount (Art. 92(3A)) — calculated without IRB, SFT VaR, SEC-IRBA, IAA, IMM, or IMA
- **x** = 72.5% fully phased (or transitional rate per Art. 92(5))
- **OF-ADJ** = own-funds adjustment reconciling IRB vs SA provisions treatment — see [below](#of-adj-capital-adjustment)

At the RWA level (ignoring OF-ADJ for simplicity):

```
RWA_floored = max(RWA_IRB, floor_percentage × RWA_SA)
floor_impact = max(0, floor_percentage × RWA_SA - RWA_IRB)
```

The floor applies at the **portfolio level** (per entity/basis combination — see
[Entity-Type Applicability](#entity-type-applicability)), not to individual exposures.

### Both legs are whole-book

Art. 92(3) builds U-TREA from points (a)–(f) "in respect of all the business
activities of an institution", and Art. 92(3A) builds S-TREA as "the sum of points (a)
to (f) of paragraph 3 … calculated without using … the IRB Approach". So the SA book,
the equity book and the CVA requirement sit **inside both legs** of the max. They
cancel out of the comparison only at `x = 1`; at `x < 1` they reduce the floor's bite
by `(1 − x)` of themselves.

The engine (`engine/aggregator/_floor.py::apply_floor_with_impact`) therefore takes:

| Leg | Modelled rows (IRB, slotting, CCR-via-SA) | Standardised and equity rows | BA-CVA |
|-----|------------------------------------------|------------------------------|--------|
| U-TREA | own RWEA (`rwa_pre_floor`) | own RWEA | `cva_rwa` |
| S-TREA | SA-equivalent (`sa_rwa`) | own RWEA (their SA RWEA *is* their own) | `cva_rwa` |

A row whose approach label is not in the modelled set is standardised by construction
(the same complement rule OF 02.01 column 0020 uses). The BA-CVA RWEA (Art. 92(3)(d),
× 12.5 by Art. 92(4)(b); no CVA approach is on the 3A exclusion list) is computed by the
aggregation stage *before* the floor and passed in; it stays a separate scalar
(`AggregatedResultBundle.cva_rwa`) and is in neither `rwa_final` nor
`total_rwa_post_floor`. With it, `total_rwa_post_floor + cva_rwa = max(u_trea,
floor_threshold)`.

A modelled row's `sa_rwa` is priced on its Art. 111 exposure value, net of its specific
provisions (`ead_sa_equivalent`; see "The S-TREA Exposure Value of IRB and Slotting Rows" below), not on
its IRB `ead_final`, which Art. 166A(2) keeps gross of them. A 1,000,000 F-IRB corporate loan with
a 10,000 SCRA therefore has an S-TREA of 990,000, the same as the loan run without IRB permission;
`tests/integration/test_p1_385_b31_irb_t2_credit_pipeline.py::test_b31_s_trea_nets_the_specific_provision_like_the_sa_only_run`
pins the two equal. Before P1.474 it read 1,000,000, gross of the provision.

**Scope.** The engine prices the credit-risk book and BA-CVA only. Market, operational
and settlement risk outside the ledger are not priced, so the max is Art. 92's max over
those components — the scope of OF 02.00's credit-risk rows plus CVA — not the
entity's whole TREA.

**Allocation (firm choice).** When the floor binds, the shortfall is allocated pro-rata
to the floor-eligible (modelled) rows by their `sa_rwa`; standardised and equity rows
keep their own RWEA. Art. 92 is silent on allocation; this is the recorded choice
(P1.367 owner sign-off). Before P1.367 the engine summed both legs over the modelled
rows alone and re-added the SA and equity books outside the max, which overstated TREA
by up to `(1 − x) × (SA + equity)` wherever its floor bound, and bound on books where
the article's floor does not.

| `OutputFloorSummary` field | Meaning |
|---|---|
| `u_trea`, `s_trea` | The two whole-book legs above, each including `cva_rwa` |
| `floor_threshold`, `shortfall` | `x × s_trea + of_adj`; `max(0, floor_threshold − u_trea)` |
| `floored_modelled_rwa` | The modelled rows' own RWEA plus the shortfall they carry |
| `sa_rwa_total`, `equity_rwa_total` | Own RWEA of the standardised (every non-modelled, non-equity row) and equity rows |
| `total_rwa_post_floor` | Post-floor credit-risk RWEA, `Σ rwa_final` |
| `cva_rwa` | The BA-CVA RWEA that entered both legs |

## The S-TREA Exposure Value of IRB and Slotting Rows

S-TREA is calculated "as if permission to use ... the IRB Approach ... has not been granted"
(Art. 92(3A)(b)(ii)), so the S-TREA leg of every F-IRB, A-IRB and slotting row (`sa_rwa`) is
the row's **Standardised Approach** exposure value times its SA risk weight, never its own IRB
`ead_final` times that weight. The value is carried as `ead_sa_equivalent` (Basel 3.1 only, and
only where the `output_floor` pack Feature is on) and is built in the CRM stage by
`engine/crm/sa_equivalent.py`:

| Component | SA basis (S-TREA) | IRB basis (U-TREA, unchanged) |
|---|---|---|
| Conversion factor | Table A1 factor of the item, `ccf_sa` (Art. 111(1)(b)/(c)) | A-IRB own CCF / own EAD (Art. 166D); Art. 166A(5) 40% / 10% for revolving purchased receivables; otherwise the Table A1 factor (Art. 166C(1)) |
| Specific credit risk adjustments | Deducted drawn-first (Art. 111(1)(a), (b)(i)) — the same split SA rows use (`provisions.sa_drawn_first_split`) | Not deducted (Art. 166A(2)); they feed the EL comparison |
| Funded credit protection | Only where the firm elects it (below) | LGD* / own LGD — not the exposure value |

So, per row: `ead_sa_equivalent = max(0, drawn − on_drawn) + interest + (nominal − on_nominal) × ccf_sa`,
reduced by the elected SA funded CRM. A provision pledged at facility level is shared pro-rata
across the facility's rows, so an undrawn row's share reduces its nominal before the factor. A
standardised row's S-TREA leg is its own `ead_final`; a counterparty-credit-risk row's is its
`ead_final` too (its exposure value comes from the CCR Part under either approach). An equity row
carries a null `ead_sa_equivalent`: its `sa_rwa` is its own pre-floor RWA. `ead_final`,
`rwa_pre_floor` and therefore U-TREA never move.

On an IRB or slotting leg of a multi-guarantor exposure, the SA pass leaves the leg's own carriers
alone and scales its `ead_sa_equivalent` by the SA-side redistribution factor (P1.458) before
`sa_rwa` is priced on it, so `sa_rwa = ead_sa_equivalent x factor x SA risk weight` and OF 08.01
col 0275 holds the value col 0276 is priced on. A frame that reaches the SA calculator without
`ead_sa_equivalent` (it did not pass the CRM stage) prices its IRB and slotting rows on their own
`ead_final` and logs a WARNING, rather than leaving a null `sa_rwa` that the floor would sum as
zero (`engine/sa/calculator.py::_with_sa_equivalent_exposure_value`).

The direction is **either way**. An own CCF below the SA factor (floored at 50% of it, Art.
166D(5)(a)) and the 166A(5) 40% against a higher Table A1 bucket understated S-TREA; an own CCF
or own EAD above the SA factor, and every provisioned IRB row, overstated it.

### The SA funded CRM election

Recognising credit risk mitigation is an election, not an obligation: Art. 108(1) "may take into
account", Art. 111(3) "may be amended", Art. 191A(2) "chooses to take into account". It is one
switch, `OutputFloorConfig.recognise_sa_funded_crm` (`CalculationConfig.basel_3_1(...,
floor_recognises_sa_funded_crm=...)`), governing every funded route a modelled **loan-book** row
can take at once, by the firm's own SA method (`crm_collateral_method`). That is Art. 111(3)'s own
scope, "an exposure not in scope of paragraph 2 or 2A": a derivative (Art. 111(2)) or securities
financing transaction (Art. 111(2A)) keeps the exposure value the counterparty-credit-risk engine
computed for its own capital in either state of the switch, so an SFT priced by the Financial
Collateral Comprehensive Method keeps its E* even with the switch off. Which SFT method the firm
uses is chosen upstream of the floor, not by this switch.

| Route | Comprehensive Method | Simple Method |
|---|---|---|
| Art. 197 financial collateral | E* reduces `ead_sa_equivalent`: E is 100% of an off-balance-sheet item's nominal (Art. 223(4)(a)) and the Table A1 factor applies to E* (Art. 228(1)) | Art. 222 risk-weight substitution on `ead_sa_equivalent` (the post-factor value) |
| On-balance-sheet netting (Art. 195 / 219, cash collateral) | inside E* | inside the substitution |
| Art. 232(2) life insurance | Art. 232(3) risk-weight mapping on `ead_sa_equivalent`, never an exposure-value reduction | same |
| Art. 232(1) third-party deposits | **slotting rows only**: holder-institution weight on the covered part | same |

The two methods agree on a drawn row whose cash secures it alone, and legitimately differ on an
off-balance-sheet item: a 1,000,000 Row 5 (40%) commitment with 300,000 cash is (1,000,000 −
300,000) × 40% = 280,000 under the Comprehensive Method, and 400,000 with 300,000 of it at 0%
(100,000 RWA) under the Simple Method — each what an SA row of the same shape gets. They can also
differ where cash secures several rows at once (see Known residuals).

Collateral the firm pledged against an **A-IRB row whose modelled LGD stands** is held apart from
every other row for U-TREA: an unflagged pledge at facility or counterparty level is shared over
the members outside that A-IRB pool only (Art. 169A), and so, where every member is such a row,
it reaches no row at all. An SA run would share it over those rows. S-TREA does the same: the
Comprehensive Method's E* deducts the row's own `collateral_adjusted_value` plus its pro-rata share
of any pledge the gate leaves on no row (`_sa_equivalent_collateral_value`, written by
`engine/crm/collateral.py`). A 10,000,000 A-IRB revolving commitment (Row 5, own CCF floored at
20%) whose facility holds 1,000,000 of unflagged cash is therefore priced at (10,000,000 −
1,000,000) × 40% = 3,600,000 in S-TREA, as in an SA run, not 4,000,000. The Simple Method's
substitution was never pool-gated and already recognised it (4,000,000 with 1,000,000 at 0%).

A third-party deposit reaches S-TREA on a slotting row only. On an F-IRB or A-IRB row
`engine/crm/third_party_deposit.py` zeroes `third_party_deposit_value` upstream (CRM017), so S-TREA
prices that row unmitigated in either state of the election — conservative, and the same as before
P1.474.

The Art. 232 risk-weight routes (a life policy, a slotting row's third-party deposit) re-weight
"the portion of the exposure" the protection covers, and on an S-TREA leg that portion is a share
of the row's Art. 111 value, not of its IRB EAD: `calculate_unified` passes `ead_sa_equivalent` to
both blends (`engine/sa/rw_adjustments.py::apply_funded_protection`), as it does to the Simple
Method's. A 1,000,000 life policy from a 50% insurer on a 10,000,000 A-IRB revolving commitment
(Row 5, own CCF floored at 20%: IRB EAD 2,000,000, Art. 111 value 4,000,000) covers 25% at the
Art. 232(3)(b) 35%: S-TREA leg 4,000,000 x (25% x 35% + 75% x 100%) = 3,350,000, as in an SA run.
A share of the IRB EAD (50%) would give 2,700,000, understating S-TREA by 650,000 (leg L2 of
`tests/fixtures/p1_474/p1_474.py`). The exposure value itself stays the Art. 111 value in either
state of the election: the route re-weights it, never reduces it.

**Default: on (`True`), confirmed by the owner on 2026-11-30.** S-TREA recognises the SA funded
CRM the firm recognises on its own SA book, as Annex II OF 08.01 col 0275 describes it ("after
taking into account value adjustments, all credit risk mitigants and conversion factors"). The rule
text does not settle the default (the article makes recognition an election), so it is the
owner's decision, recorded as on for every method: every default reads the one constant
`contracts/config.py::_DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM`, and every route reads the one
switch through `engine/crm/sa_equivalent.py::recognises_sa_funded_crm`, so flipping the default is
a one-line change. `False` prices a modelled loan-book row's
S-TREA leg on its unmitigated Art. 111(1) value under either method — conservative, and
RWA-increasing wherever the floor binds. Only
SA-eligible protection counts: real estate is an SA exposure class, not CRM, and Art. 199
receivables and other physical collateral are IRB-only. Before this, the election was made
inconsistently: the Simple Method's substitution and the Art. 232 mappings already reached IRB
rows' S-TREA leg, while the Comprehensive Method's E* never did. Unfunded protection
(guarantees, credit derivatives) is unaffected by the switch and is substituted as before.

The SA basis reaches the weight as well as the exposure value. Art. 127(1) weighs "the part of
any item or facility which is not secured by recognised collateral or covered by recognised
unfunded credit protection" 150% where its specific credit risk adjustments are "less than 20% of
the outstanding amount of the item or facility", 100% otherwise. The denominator is the item's, not
the unsecured part's: it is taken before CRM and over the whole item. On an S-TREA leg that amount
is the SA one: the item's pre-CRM Art. 111 value with the SA drawn-first split of its specific
credit risk adjustments added back (`sa_equivalent_outstanding`, written by
`engine/crm/sa_equivalent.py` before collateral and read by `engine/sa/defaulted_rw.py`). On an
SA row that no guarantee splits, that is what `ead_gross + provision_deducted` is. The carrier is
not one of the stocks the guarantee split divides, so every leg of a split item carries the whole
item's amount, as it carries the whole item's provision (`provision_allocated`), the numerator.
The SA engine's own denominator does not do this on a split SA leg (Known residuals). The IRB EAD
is not that amount on any defaulted off-balance-sheet row whose nominal carries a
specific provision (the IRB measures the nominal gross, Art. 166A(2)) or whose own conversion
factor or own EAD differs from the Table A1 basis, and before this the test read it (P1.474
review, 2026-12-01). A provision on the nominal, or an own CCF below the Table A1 factor, made the
IRB denominator the smaller, so the test could buy 100% where an SA run gives 150%
(capital-reducing, both legs below); an own CCF or own EAD above the SA basis made it the larger
(capital-increasing). Measured on two commitments of 1,000,000 at Row 5's 40% (legs D1 and D2 of
`tests/fixtures/p1_474/p1_474.py`):

| Leg | IRB EAD | Art. 111 value | Coverage on the IRB EAD | Coverage on the SA amount | S-TREA leg |
|---|---|---|---|---|---|
| D1: F-IRB, 85,000 provision | 400,000 | 366,000 | 85,000 / 400,000 = 21.25% (100%) | 85,000 / 451,000 = 18.8% (150%) | 549,000, was 366,000 |
| D2: A-IRB, own CCF 10% floored at 20%, 50,000 provision | 200,000 | 380,000 | 50,000 / 200,000 = 25% (100%) | 50,000 / 430,000 = 11.6% (150%) | 570,000, was 380,000 |

Both are what an SA-only run gives the same rows; on these two legs the correction is
RWA-increasing wherever the floor binds. Two more legs pin the two limbs of "the item or
facility" that no D1 / D2 shape can tell apart from the S-TREA exposure value plus the provision:

| Leg | S-TREA exposure value | Coverage on the item | Coverage on the wrong amount | S-TREA leg |
|---|---|---|---|---|
| D3: F-IRB loan of 1,000,000, 120,000 provision, 500,000 cash (Comprehensive Method) | E* 880,000 − 500,000 = 380,000 | 120,000 / 1,000,000 = 12% (150%) | post-CRM: 120,000 / (380,000 + 120,000) = 24% (100%) | 570,000 (380,000 on the wrong amount) |
| D4 remainder: F-IRB loan of 1,000,000, 190,000 provision, 300,000 guarantee from a CQS 2 corporate | 70% x 810,000 = 567,000 | 190,000 / 1,000,000 = 19% (150%) | the leg alone: 190,000 / (567,000 + 190,000) = 25.1% (100%) | 850,500 (567,000 on the wrong amount) |

D3 is what an SA-only run gives (570,000 in both). D4's guaranteed leg takes the guarantor's 50%
(243,000 x 50% = 121,500), so its book's S-TREA is 972,000 (1,200,000 before P1.474, priced on the
gross IRB EAD); it is not compared with an SA-only run, for the two reasons in Known residuals. D4
runs on its own book (`build_p1_474_guarantee_split_bundle`), not the registered one, because of a
third, unrelated residual there: the EL comparison counts a split item's provision on every leg.
A row the carrier does not cover (an SA-branch or counterparty-credit-risk row, or a frame that
bypassed the CRM stage) keeps its own `ead_gross + provision_deducted`, and CRR, which has no
S-TREA, never mints it.

With the election on, a modelled row's `ead_sa_equivalent` and `sa_rwa` equal the `ead_final` and
`sa_rwa` the same row gets when the portfolio is run with no IRB permission at all, as Art.
92(3A)(b)(ii) reads, with five exceptions (all in Known residuals): a guaranteed item, which the
two runs split on different bases; a collateral pool that mixes a
modelled A-IRB row with other rows; under the Simple Method, collateral above a modelled row's
IRB EAD where its Art. 111 value is higher still; and, under the Simple Method, a modelled row's
on-balance-sheet netting, which stays Simple-Method cash instead of reducing the exposure value;
and SA-eligible collateral flagged `is_airb_model_collateral` on a modelled A-IRB row, which counts
in the S-TREA E* of the IRB run but which the SA-only run ignores (CRM006). The
acceptance test `tests/acceptance/basel31/test_p1_474_s_trea_sa_exposure_value.py` pins that
identity under both methods on every other leg (none of which holds collateral above its IRB EAD
where its Art. 111 value is higher still), pins the netted leg's `sa_rwa` equal and its exposure
value apart under the Simple Method, beside the hand-derived value of every leg, and pins each
mixed pool's pledge as counted exactly once — at facility level (leg M1) and at counterparty
level (leg M2, where an A-IRB row also taking its counterparty pro-rata share would count
266,666.67 of a 400,000 pledge twice). The over-collateralised F-IRB loan (leg C2: 1,000,000
with 1,500,000 of cash) pins the Comprehensive Method's E* at 0, never negative, so an
over-collateralised row cannot take capital off the rest of S-TREA.

The same book is registered in the supervisory register as `b31/s-trea-basis`
(`tests/acceptance/reporting/test_supervisory_validations.py::RUNS`), on the config that test uses
(`tests/fixtures/p1_474/p1_474.py::p1_474_config`). So the published rules, the cell-coverage and
coverage ratchets, the filing-mapping ratchet and the referee differential read its provisioned,
own-CCF, Art. 166A(5), pooled-cash, mixed-pool, over-collateralised, netting, Art. 232 and
defaulted legs too. Without it, no registered run holds an IRB or slotting row with a provision, and OF 08.01 /
OF 08.02 cols 0035 and 0290 and OF 08.03 col 0110 are zero on every run (measured 2026-11-30 over
the other thirty-one Basel 3.1 runs; the `guarantor-sovereign` run registered since, P1.335, is
SA-only). Its floor binds — 60% x S-TREA 24,623,000 = 14,773,800, plus OF-ADJ 919,853.90 (12.5 x
the IRB Tier 2 credit its provisioned F-IRB legs earn, at its 0.6% cap of the IRB RWEA
12,264,718.70), is a threshold of 15,693,653.90 against U-TREA 14,364,718.70 (shortfall
1,328,935.20, measured 2026-12-01; priced on the IRB EAD as before P1.474, S-TREA is 18,915,000
and the floor does not bind) — so it is also the first binding-state run that holds slotting
rows or defaulted modelled rows (D1, D2, D3), and the second, after
`b31/retail-cre` (P1.324), that holds A-IRB retail rows. A CRR run of the book is registered
beside it as `crr/s-trea-basis` (`p1_474_crr_config`): it re-prices nothing (CRR has no S-TREA),
but its provisioned IRB legs are the only registered CRR IRB rows with a specific provision, so
it is what puts C 08.03 col 0110 (-585,000 on the corporate sheet: -330,000 on the performing
grades, -255,000 on the default grade) in front of EBA `v10306_s`.

### Reporting

OF 08.01 col 0275 ("Article 111 ... exposure value") sums `ead_sa_equivalent`, and col 0276 sums
`sa_rwa`; OF 02.00 col 0020, OF 02.01 col 0040 and Pillar 3 OV1 / CMS1 / CMS2 follow `sa_rwa`. A
ledger that does not seal `ead_sa_equivalent` reports col 0275 empty rather than the IRB EAD, and
the return reconciliation's legacy-ledger coverage
(`analysis/legacy_ledger.py::LedgerCoverage`) names col 0275, like col 0276, unavailable: no
legacy mapping can supply `ead_sa_equivalent` or `sa_rwa`, so the cell is refused rather than
compared against a null. CRR has no output floor (Art. 92(3)), so neither column is minted on a
CRR run.

### Known residuals

- **A modelled row's guarantee is not split as an SA row's is.** Since P1.459 an SA row's
  guarantee covers what its financial collateral leaves (Art. 235(1) on E*): the collateral stays
  whole on the uncovered leg and the guaranteed part is `min(GA, E*)`. A modelled row is split
  into guaranteed and uncovered legs on its IRB basis (`ead_for_crm`, gross of specific
  provisions), and its S-TREA E* then divides the row's collateral pro rata across those legs. So
  the guaranteed leg absorbs part of the collateral and less of the exposure is substituted, and
  S-TREA is overstated by that leg's collateral share x (obligor weight − guarantor weight):
  conservative wherever the guarantee is beneficial. Measured on the P1.459 book run with F-IRB
  permission (a 1,000,000 loan, 600,000 cash, a 400,000 guarantee from a CQS 2 bank at 30%): the
  IRB run's S-TREA legs are 160,000 x 30% + 240,000 x 100% = 288,000, against the SA-only run's
  400,000 x 30% = 120,000; over that book's four loans, S-TREA 1,656,000 against 1,320,000 —
  the pre-P1.459 SA figure. The split also differs by specific provisions, and so does the
  multi-guarantor redistribution factor (P1.458), which the SA pass sizes on the IRB legs and
  carries to the leg's S-TREA exposure value (`sa_rwa = ead_sa_equivalent x factor x SA risk
  weight`): a 1,000,000 F-IRB loan with a 100,000 specific provision, a 500,000 guarantee at 50%
  and a declined 1,000,000 one is 300,000 x 1.5 x 50% + 600,000 x 0.75 x 100% = 675,000 in
  S-TREA, against an SA-only run's 650,000 (conservative;
  `tests/acceptance/basel31/test_p1_474_multi_guarantor_s_trea.py`). On leg D4 (a 1,000,000
  F-IRB loan, 190,000 provision, 300,000 guarantee from a CQS 2 corporate) the IRB run covers 30%
  (of the gross 1,000,000) and an SA run 37% (of the net 810,000): legs of 243,000 and 567,000
  against 300,000 and 510,000. With the remainder weighted 150% in both, as Art. 127(1) reads,
  S-TREA is 972,000 against 915,000 (conservative by 57,000).
- **The SA engine tests a guarantee-split SA leg's Art. 127(1) coverage on a mixed amount.** The
  S-TREA leg of a modelled row reads the whole item's outstanding amount (above). An SA row reads
  its own `ead_gross + provision_deducted`, and on a guarantee-split SA leg `ead_gross` is the
  item's (unsplit) while `provision_deducted` is the leg's pro-rata share. Measured on D4's book
  run with no IRB permission (2026-12-01, identical on main): the remainder leg's denominator is
  810,000 + 119,629.63 = 929,629.63, so the item's 190,000 provision covers 20.4% and the leg is
  weighted 100%, where the item's outstanding amount (1,000,000, 19%) gives 150%. The remainder's
  510,000 therefore carries 255,000 less SA RWA than Art. 127(1) reads (capital-reducing, in the
  SA book and in an SA-only S-TREA: 660,000 against 915,000). The IRB run's S-TREA leg is not
  affected: it reads `sa_equivalent_outstanding`. Pre-existing; not fixed by P1.474 (to be filed
  as its own plan item: the SA row's Art. 127(1) denominator should be the item's, not a mix).
- **A guarantee-split item's specific provision is counted on every leg.** Each leg of a split
  item carries the item's whole `provision_allocated` (the Art. 127(1) numerator rightly reads
  it so), and the Art. 159 EL comparison (`engine/aggregator/_el_summary.py`) and C 08.03 col
  0110 sum it per row. On D4's book the comparison counts 380,000 of provisions against the
  190,000 held: the EL shortfall is 20,000 instead of 210,000, so OF-ADJ is −250,000 instead of
  −2,625,000 (capital-reducing). CRR is affected the same way (the same loan at a CRR date: CET1
  deduction 70,000 instead of 260,000). Pre-existing in both regimes and unrelated to S-TREA's
  basis; not fixed by P1.474 (to be filed). This is why D4 runs on its own book rather than in
  the registered `s-trea-basis` book.
- The Art. 124F / 124H real-estate loan split still passes IRB rows through unsplit.
- **Pooled collateral keeps the IRB run's allocation.** Where a facility or counterparty pool mixes
  a modelled A-IRB row with other rows (an SA, F-IRB or slotting row, or an A-IRB row on the
  Foundation Collateral Method or the Art. 169B fallback), the Comprehensive Method's gated
  allocation has already given an unflagged pledge to those other rows, and their own exposure
  value, or LGD, uses it. S-TREA keeps that allocation, so the pledge is recognised once. Sharing
  it again across the A-IRB row, as an SA-only run would, counts part of it twice. The total is
  conserved but the split is not the SA-only run's: a 2,000,000 facility whose 1,000,000 drawn loan
  is SA and whose undrawn 1,000,000 is A-IRB, with 400,000 of cash, gives S-TREA 600,000 + 400,000
  = 1,000,000 against an SA-only 800,000 + 320,000 = 1,120,000. That is because the cash relieves a
  100%-factor row instead of being split with a 40%-factor one. **In this example the residual is
  capital-reducing**: S-TREA sits 120,000 below the as-if-no-IRB value Art. 92(3A)(b)(ii) asks
  for, so where the floor binds the floor is understated by the floor percentage of that gap. In
  general the direction depends on the members' factors and weights, so it can go either way; it
  is recorded as an open owner question. Before P1.474 the A-IRB row recognised
  nothing from such a pool either (only its basis moved, from its IRB EAD to its Art. 111 value).
  The Simple Method shares a pool
  over every member, but on each member's own EAD, which is the IRB EAD for a modelled row. It
  also caps a modelled row's collateral at that EAD. So its split, too, can differ from an SA-only
  run's (either direction for the split; conservative for the cap).
- **The Simple Method caps a modelled row's collateral at its IRB EAD.**
  `engine/crm/simple_method.py::_finalise_fcsm_columns` caps `fcsm_collateral_value` at the row's
  IRB `ead_gross`, and the S-TREA substitution blends on that capped value. Where the row's Art.
  111 value exceeds its IRB EAD (an A-IRB own CCF below the SA factor, or the Art. 166A(5) 40%
  against a higher Table A1 bucket), collateral between the two is never recognised in S-TREA, so
  S-TREA is overstated against an SA-only run (conservative). Measured on leg A2 of the P1.474
  fixture with its facility cash raised to 3,000,000: the IRB run's `sa_rwa` is 2,000,000 against
  the SA-only run's 1,000,000 under the Simple Method; under the Comprehensive Method both are
  2,800,000. No registered leg holds collateral above its IRB EAD where its Art. 111 value is
  higher still (leg C2's cash exceeds its IRB EAD, but its two values are equal). P1.474 leaves the cap as it
  is; capping a non-SA row at its `ead_sa_equivalent` instead would close this residual.
- **Under the Simple Method a modelled row's on-balance-sheet netting stays Simple-Method cash.**
  Since P1.462 an SA row's netted deposit reduces its exposure value under the Simple Method
  (PS1/26 Art. 222(3A)(a)(i) weights the Art. 219 exposure value; pack Feature
  `on_bs_netting_sets_exposure_value_under_fcsm`). A modelled row keeps its netted deposit in the
  Simple-Method pool as a 0%-weighted, maturity-ungated stand-in for that reduction
  (`engine/crm/simple_method.py`), because P1.462 was signed off on the condition that IRB S-TREA
  not rise for it. So under the Simple Method the row's `ead_sa_equivalent` (OF 08.01 col 0275) is
  gross of the deposit where an SA-only run nets it: leg N1 of the P1.474 fixture, a 1,000,000
  loan netted against a 400,000 same-currency deposit, reads 1,000,000 against 600,000. Its
  `sa_rwa` agrees (600,000) wherever the deposit is in the loan's currency and does not mature
  first. Otherwise it does not, in either direction, as P1.462 measured: a deposit maturing first
  keeps its full relief where Art. 219(3) would scale it (capital-reducing: 2,000 against 4,525.16
  on a 6,000 loan, 6-year loan and 2-year 4,000 deposit), and a deposit in another currency keeps
  the Art. 222(3) 20% floor where Art. 219(2) applies an 8% haircut (conservative: 2,800 against
  2,320). Under the Comprehensive Method the netting is inside the S-TREA E* and none of this
  applies. Aligning the Simple Method would lift the stand-in, and with it P1.462's condition: an
  owner decision, not made here.
- The Comprehensive Method's pro-rata shares are sized on the IRB Art. 223(4) basis
  (`ead_for_crm`), which differs from the SA basis only by specific provisions.
- SA-eligible collateral flagged `is_airb_model_collateral` counts in the S-TREA E* of the A-IRB
  row it is allocated to, as part of that row's own `collateral_adjusted_value`. An SA-only run of
  the same book gives flagged collateral to no row, because the flag on a non-A-IRB row is a
  data-quality finding (CRM006). That run cannot be the comparison for this case.

## PRA Transitional Schedule

**Art. 92(5), Rules 3.1–3.3**

!!! warning "Article Number Correction (P4.46)"
    The transitional schedule is in **Art. 92(5)**, not Art. 92(2A). Art. 92(2A) contains
    the output floor **formula** (`TREA = max{U-TREA; x * S-TREA + OF-ADJ}`).
    Art. 92(5) is the transitional **opt-in** allowing institutions to apply reduced
    floor percentages during the phase-in period.

The transitional percentages are **permissive** ("may apply"), not mandatory. An institution
may elect to apply the full 72.5% floor from day one. If the transitional is elected, the
following schedule applies:

| Year | Floor Percentage | Rule Reference |
|------|-----------------|----------------|
| 2027 | 60% | Art. 92(5)(a) |
| 2028 | 65% | Art. 92(5)(b) |
| 2029 | 70% | Art. 92(5)(c) |
| 2030+ | 72.5% | Art. 92(2A) — fully phased |

!!! warning "Art. 92(5) has only three transitional steps"
    PS1/26 App 1 Art. 92(5) (p.15) enumerates three periods only — (a) 60% from
    1 Jan 2027 to 31 Dec 2027, (b) 65% from 1 Jan 2028 to 31 Dec 2028, and
    (c) 70% from 1 Jan 2029 to 31 Dec 2029. There is **no Art. 92(5)(d)**. From
    1 Jan 2030 onwards the transitional election falls away and the fully
    phased 72.5% applies directly under Art. 92(2A). The `2030+ / 72.5%` row
    above reflects the steady-state Art. 92(2A) formula, not a fourth
    transitional step.

    Verbatim PDF quote (PS1/26 App 1, p.15):

    > "When calculating TREA for the purposes of paragraph 2A(a), an
    > institution or CRR consolidation entity **may** apply the following
    > factor x during the periods specified below:
    > (a) 60% during the period from 1 January 2027 to 31 December 2027;
    > (b) 65% during the period from 1 January 2028 to 31 December 2028;
    > (c) 70% during the period from 1 January 2029 to 31 December 2029."

!!! note "Configuration"
    The floor percentage is set via `CalculationConfig.basel_3_1(output_floor_percentage=0.725)`.
    Transitional percentages are selected by setting the appropriate year's value.
    The `skip_transitional` config flag on `OutputFloorConfig` bypasses the
    Art. 92(5) election and forces the steady-state 72.5% from day one. Source:
    `src/rwa_calc/engine/aggregator/_floor.py` and
    `src/rwa_calc/contracts/config.py:OutputFloorConfig`.

## OF-ADJ Capital Adjustment

**Art. 92(2A)**

The TREA formula includes an OF-ADJ term that reconciles the different treatment of provisions
under IRB and SA, ensuring the floor comparison is on a like-for-like own-funds basis:

```
OF-ADJ = 12.5 x (IRB_T2 - IRB_CET1 - GCRA + SA_T2)
```

| Component | Description | Regulatory Ref |
|-----------|-------------|----------------|
| IRB_T2 | IRB excess provisions T2 **credit** (provisions > EL): Art. 62(d) excess, i.e., where provisions exceed EL amounts | Art. 62(d) |
| IRB_CET1 | IRB EL shortfall CET1 deduction (EL > provisions) per Art. 36(1)(d). Art. 40 is the technical clarifier — see [Art. 40 — no DTA grossing-up](#art-40-no-deferred-tax-grossing-up-of-the-el-shortfall-deduction). | Art. 36(1)(d), Art. 40 |
| GCRA | General credit risk adjustments included in T2, gross of tax effects. **Capped at 1.25% of the risk-weighted exposure amounts calculated under Art. 92(3A)** — the whole book's credit and CCR RWEA at its standardised value, not S-TREA. | Art. 62(c), Art. 92(2A) |
| SA_T2 | SA general credit risk adjustments recognised as T2 capital under Art. 62(c) | Art. 62(c) |

!!! note "GCRA Cap"
    Art. 92(2A) caps GCRA at "1.25% of risk-weighted exposure amounts calculated in
    accordance with paragraph 3A" (not 1.25% of IRB RWA). The base
    (`_floor.py::gcra_cap_base`) is every row's standardised RWEA — modelled rows at
    `sa_rwa`, standardised and equity rows at their own RWEA, CCR and default-fund rows,
    Art. 379 Table 2 Column 4 free deliveries — **except** the Art. 378 DvP settlement
    lines, which are own-funds requirements under Art. 92(3)(ca), not risk-weighted
    exposure amounts. It is not S-TREA, which also holds those lines and the CVA
    requirement. A non-finite figure counts as zero, so one poisoned row cannot leave
    GCRA uncapped. Until P1.212 the base was the modelled rows' `sa_rwa` alone, which
    over-tightened the cap for any mixed book.

The 12.5 multiplier converts own-funds amounts to risk-weighted equivalents (the inverse of the 8%
minimum capital ratio). Under IRB, EL shortfall adds to capital requirements (via CET1 deduction)
while excess provisions provide T2 relief. Under SA, general credit risk adjustments provide T2
relief directly. Without OF-ADJ, switching from IRB to SA in the floor comparison would change
the own-funds base, making the TREA comparison inconsistent.

### Art. 40 — no deferred-tax grossing-up of the EL-shortfall deduction

PRA PS1/26 Art. 92(2A) defines the `IRB CET1` input to OF-ADJ as "amounts calculated in
accordance with point (d) of paragraph 1 of Article 36 **and Article 40** of Own Funds (CRR)
Part" (PS1/26 App 1, p. 13). Art. 40 is **not** a separate prudential filter or supervisory
deduction — it is a one-line technical clarifier that ring-fences how the Art. 36(1)(d) EL-
shortfall deduction is measured.

!!! quote "CRR Art. 40 — verbatim (legislation.gov.uk, eur/2013/575)"
    "**Article 40 — Deduction of negative amounts resulting from the calculation of expected
    loss amounts.**

    The amount to be deducted in accordance with point (d) of Article 36(1) shall not be
    reduced by a rise in the level of deferred tax assets that rely on future profitability,
    or other additional tax effects, that could occur if provisions were to rise to the level
    of expected losses referred to in Section 3 of Chapter 3 of Title II of Part Three."

In practical terms, Art. 40 forbids the firm from netting a hypothetical deferred-tax benefit
against the EL-shortfall CET1 deduction. The deduction is the **gross** EL-minus-provisions
amount; the firm cannot argue that "if we had topped provisions up to EL, we would have
recognised a DTA, so the net CET1 hit is smaller" — that DTA does not exist and Art. 40
prevents it from being imputed.

#### Effect on the OF-ADJ denominator

The PS1/26 Art. 92(2A) cross-reference to Art. 40 ensures the `IRB CET1` term in OF-ADJ is the
same gross figure that would be deducted from CET1 under the Own Funds Part:

```
IRB CET1 (in OF-ADJ) = Art. 36(1)(d) EL-shortfall deduction (gross of imputed DTA per Art. 40)
                     = max(0, EL - eligible provisions)        # Art. 159 Pool A/B/C/D outcome
```

Because OF-ADJ enters the floor formula as `12.5 × (IRB T2 − IRB CET1 − GCRA + SA T2)`, any
under-statement of `IRB CET1` (for example, by netting a hypothetical DTA) would understate
the CET1 add-back and inflate the floored TREA. Art. 40 closes that arbitrage: the same gross
EL-shortfall figure that hits CET1 under Art. 36(1)(d) is the figure that flows into the
OF-ADJ denominator.

!!! note "Engine inputs"
    The `IRB CET1` term is assembled inside the aggregator
    (`src/rwa_calc/engine/aggregator/aggregator.py`) from two sources:

    - **Art. 36(1)(d) deduction** — derived from the Art. 159 EL-vs-provisions comparison
      (`ELPortfolioSummary.cet1_deduction`, computed in
      `src/rwa_calc/engine/aggregator/_el_summary.py`). This is the gross EL-shortfall figure
      that Art. 40 protects from DTA grossing-up.
    - **`OutputFloorConfig.art_40_deductions`** (`src/rwa_calc/contracts/config.py`) — an
      institution-supplied scalar, defaulting to `0.0`. This slot is provided to let firms
      pass through any additional Art. 36(1)(d)/Art. 40 amount that the engine has not
      derived from exposure-level Pool A/B/C/D data (for example, when the EL summary is
      computed outside the engine and only the residual is supplied). Reconciliation between
      the engine-derived figure, this override, and the firm's Own Funds Art. 36(1)(d) line
      is an upstream control — the calculator does not re-derive the deduction from
      first principles when this field is set.

### T2 Component Caps — Art. 62(c) and Art. 62(d)

!!! info "Clarification, not a new mechanic"
    The OF-ADJ formula above is unchanged. This subsection makes explicit the
    pre-existing Tier 2 caps that govern the `IRB T2` and `SA T2` inputs
    **before** they are substituted into the OF-ADJ expression. These caps live
    in Own Funds (CRR) Part Art. 62(c) and (d) — the same provisions that
    Art. 92(2A) names in its OF-ADJ definition — and are applied by the firm
    upstream of the calculator, alongside the GCRA cap that is applied inside
    `compute_of_adj()`.

`IRB T2`, `SA T2`, and `GCRA` are each capped relative to a different RWA base.
The three caps interact but never reduce a positive OF-ADJ below itself by a
single combined ceiling — each input is capped independently before the formula
is evaluated:

| Input | Cap | Reference | Applied where |
|-------|-----|-----------|---------------|
| `IRB T2` (excess provisions) | **0.6% of IRB credit-risk RWA** | Own Funds (CRR) Part Art. 62(d) | Inside the engine — `compute_el_portfolio_summary()` (`src/rwa_calc/engine/aggregator/_el_summary.py`) caps the Art. 159(3) excess at 0.6% of the IRB and slotting legs' pre-floor `rwa_final`, and `el_summary.t2_credit` enters `compute_of_adj()` as `IRB T2`. |
| `SA T2` (general credit risk adjustments admitted as Tier 2) | **1.25% of SA credit-risk RWA** | Own Funds (CRR) Part Art. 62(c) | Upstream of the engine — the firm passes the post-cap amount via `OutputFloorConfig.sa_t2_credit`. |
| `GCRA` (general credit risk adjustments) | **1.25% of paragraph-3A RWEA** | PRA PS1/26 Art. 92(2A) | Inside `compute_of_adj()` against `gcra_cap_base()` (`src/rwa_calc/engine/aggregator/_floor.py`) — callers pass the **uncapped** amount. |

!!! quote "PRA PS1/26 Art. 92(2A) — verbatim definitions of the OF-ADJ T2 inputs (PS1/26 App 1, p. 13)"
    "**IRB T2** = amounts calculated in accordance with point (d) of Own Funds
    (CRR) Part Article 62;
    [...]
    **SA T2** = amounts calculated in accordance with point (c) of Own Funds
    (CRR) Part Article 62."

#### Distinguishing `GCRA` from `SA T2`

`GCRA` and `SA T2` both capture general credit risk adjustments, but they enter
OF-ADJ at different points and under different caps:

- **`SA T2`** is the Art. 62(c) Tier 2 credit — GCRAs that the firm admits to
  Tier 2 capital, capped at 1.25% of SA credit-risk RWA. It enters OF-ADJ
  with a positive sign (adding to the Tier 2 base on the SA side of the
  reconciliation).
- **`GCRA`** is the same population of general credit risk adjustments
  measured **gross of tax effects** and capped at 1.25% of the paragraph-3A
  risk-weighted exposure amounts — the output-floor reference base. It enters OF-ADJ with a negative sign
  (subtracting the GCRA element that would otherwise be double-counted on
  the SA side).

The two caps reference different RWA bases (SA credit-risk RWA vs the whole book's
paragraph-3A RWEA),
so the input figures `sa_t2_credit` and `gcra_amount` will not in general be
equal even when they describe the same provisions.

#### Worked illustration

```
Inputs:
  irb_t2_credit       = £20m   (engine: min(EL excess, 0.6% of IRB + slotting RWEA), Art. 62(d))
  irb_cet1_deduction  = £15m
  gcra_amount         = £40m   (uncapped — engine applies 1.25% of the 3A RWEA)
  sa_t2_credit        = £30m   (already capped at 1.25% of SA RWA per Art. 62(c))
  gcra_cap_base       = £2,400m (paragraph-3A RWEA)

Engine GCRA cap (Art. 92(2A)):
  gcra_cap     = 1.25% × £2,400m = £30m
  gcra_capped  = min(£40m, £30m) = £30m

OF-ADJ:
  = 12.5 × (irb_t2_credit − irb_cet1_deduction − gcra_capped + sa_t2_credit)
  = 12.5 × (20 − 15 − 30 + 30)
  = 12.5 × 5
  = £62.5m
```

`IRB T2` is computed, not passed in: the engine takes it from the portfolio
EL summary. Its Art. 62(d) cap base is each IRB and slotting leg's pre-floor
`rwa_final` — not `rwa_post_factor`, which the Basel 3.1 IRB and slotting
branches never compute (no supporting factors) and their seal pads with typed
nulls. Read from that column the base summed to 0, so `IRB T2` — and with it
OF-ADJ and the floor threshold — was understated on every Basel 3.1 book with
net excess provisions until P1.385. If the firm passed an `sa_t2_credit` that
exceeded the Art. 62(c) cap, the engine would not detect or correct it — that
post-cap discipline is institution-side. Reconciliation between the OF-ADJ
inputs and the Tier 2 line items in the firm's COREP own funds template is the
audit gate; see the
[output reporting spec](../output-reporting.md#output-floor-adjustment-of-adj)
for the OF 02.00 / OF 02.01 mapping that consumes these post-cap values.

!!! note "CRR has no equivalent"
    CRR (the framework that applies until 31 December 2026) has no output
    floor and therefore no OF-ADJ. The Art. 62(c) / Art. 62(d) Tier 2 caps
    themselves exist under both CRR and the PRA PS1/26 Own Funds (CRR) Part
    — they are own-funds rules independent of the floor — but the
    cross-link between those caps and the floor reconciliation is a
    Basel 3.1 / PS1/26 construct only.

!!! info "Full formula context"
    The complete output floor formula is `TREA = max{U-TREA; x × S-TREA + OF-ADJ}` — see the
    [Floor Calculation](#floor-calculation) section above and the
    [output reporting spec](../output-reporting.md#output-floor-adjustment-of-adj) for COREP
    template mapping.

## General Credit Risk Adjustments (GCRA) — Qualifying Criteria

**Art. 110(1)–(3A), Art. 62(c), Commission Delegated Regulation (EU) No 183/2014**

The OF-ADJ `GCRA` term (capped at 1.25% of paragraph-3A RWEA) and the `SA_T2` term both aggregate
**general credit risk adjustments only** — specific credit risk adjustments (SCRAs) follow a
different capital path via exposure-value reduction (SA) or Pool D of Art. 159 (IRB defaulted).
Incorrectly classifying an SCRA as GCRA (or vice versa) produces a mis-stated OF-ADJ, so the
GCRA/SCRA boundary and its IFRS 9 mapping must be established upstream of the engine.

### GCRA vs SCRA Definition

The general/specific CRA split is fixed by **Commission Delegated Regulation (EU) No 183/2014**
— the "RTS on credit risk adjustments", onshored under UK law and cross-referenced by
Art. 110 and Art. 159(1). Reg (EU) 183/2014 superseded EBA GL 2013/04, which had set the
same framework prior to CRR2.

| Category | Scope (Reg (EU) 183/2014) | Typical IFRS 9 source |
|----------|---------------------------|-----------------------|
| **General CRA (GCRA)** | Loss allowances covering incurred-but-not-yet-identified losses on the **non-defaulted** portfolio, **not allocated to any specific exposure**, and "freely and fully available with regard to timing and amount" to absorb credit losses that have not yet materialised (Reg 183/2014 Art. 1(5)(b)). | Stage 1 (12-month ECL) pool allowances; Stage 2 ECL produced by a **collective** model and not attached to a named obligor. |
| **Specific CRA (SCRA)** | Loss allowances that have been **allocated to a specific exposure or group of exposures** because credit deterioration has been identified (Reg 183/2014 Art. 1(5)(a)). Always tied to a named obligor, facility, or homogeneous sub-pool. | Stage 2 individually assessed (watch-list); Stage 3 (credit-impaired) allowances. |

!!! note "IFRS 9 staging does not map mechanically"
    Stage 1 is almost always GCRA because it is measured on a 12-month collective basis and
    does not identify losses on specific exposures. Stage 3 is almost always SCRA because it
    covers exposures that have already met the credit-impaired / default test under Art. 178.
    **Stage 2 is the ambiguous bucket.** A Stage 2 allowance produced by a lifetime-ECL
    collective model and held at portfolio level is GCRA; a Stage 2 allowance derived from
    individual obligor review (for example, a watch-list SICR overlay) is SCRA. Institutions
    must document the Stage 2 split methodology and apply it consistently across reporting
    periods.

!!! warning "Exclusion — funds for general banking risk"
    Funds for general banking risk (contingency reserves held as free capital rather than
    against specific credit exposures) are **not** GCRA and must be excluded. See
    Art. 110(2) final sentence: "general and specific credit risk adjustments shall exclude
    funds for general banking risk."

### Framework Treatment by Approach

Art. 110 routes each CRA category to a different capital path depending on whether the
underlying exposure is measured under SA or IRB:

| Category | SA exposures | IRB exposures |
|----------|-------------|---------------|
| **GCRA** | T2 credit per Art. 62(c) — populates `SA_T2` in OF-ADJ. (The separate `GCRA` term in OF-ADJ is the portion of GCRA that is carried as T2 gross of the 1.25% paragraph-3A RWEA cap.) | Enters Pool B of Art. 159 per Art. 110(2); if `A + C > B + D` → CET1 deduction (Art. 36(1)(d)); if `B + D > A + C` → T2 credit capped at 0.6% of IRB credit-risk RWA (Art. 62(d)). |
| **SCRA — non-defaulted** | Reduces exposure value: `EAD_net = EAD_gross − SCRA` (Art. 111(1)(a)). Does **not** flow to `SA_T2`. | Enters Pool B of Art. 159 together with GCRA; does not reduce EAD. |
| **SCRA — defaulted** | Reduces exposure value (Art. 111(1)(a)); may also drive the 20% provision-coverage split under Art. 127(1)(a). | Enters Pool D of Art. 159 — drives the defaulted-EL vs provisions comparison for defaulted exposures. |

See the [Provisions Specification](provisions.md#el-shortfall--excess-comparison-art-159)
for full Art. 159 Pool A / B / C / D mechanics.

### Mixed-Approach Allocation (Art. 110(3), (3A))

Institutions that apply IRB to some exposures and SA to others must split GCRA between
the two capital paths **before** OF-ADJ is computed. The allocation is prescriptive:

- **Art. 110(3)(a)** — GCRA of a subsidiary that exclusively applies IRB → IRB treatment (Art. 159 + Art. 62(d)).
- **Art. 110(3)(b)** — GCRA of a subsidiary that exclusively applies SA → SA treatment (Art. 62(c)).
- **Art. 110(3)(c)** — The remainder (unallocated parent-level GCRA) is pro-rated across IRB and SA by the share of risk-weighted exposure amounts subject to each approach.
- **Art. 110(3A)** — Where the IRB firm uses the Risk-Weight Substitution Method (Art. 235), the covered portion of an exposure is treated **as if it were under SA** for the purposes of the GCRA allocation. The substituted RW drives the classification, not the original obligor's approach.

### Double-Count Avoidance

The GCRA / SCRA framework is designed to recognise each loss allowance exactly once.
The key invariants are:

1. **SCRAs reduce EAD at the exposure level under SA** (Art. 111(1)(a)). They do **not**
   additionally flow into `SA_T2` or the `GCRA` term in OF-ADJ. The same amount cannot
   be used twice.
2. **GCRAs never reduce EAD** under either approach. They are a capital-side item only,
   feeding `SA_T2` for SA exposures (Art. 62(c)) and Pool B of Art. 159 for IRB exposures.
3. **Under IRB, neither GCRA nor SCRA reduces EAD.** Both feed Pool B (non-defaulted) or
   Pool D (defaulted SCRA only) in the Art. 159 comparison — see Art. 159(1) Pool B items
   (i) general CRAs, (ii) specific CRAs for non-defaulted exposures.
4. **Securitisation exclusion** (Art. 159(2)(b)) — general and specific CRAs that relate
   to securitised exposures are excluded from both B and D; the securitisation framework
   handles those provisions separately.
5. **Risk-Weight Substitution exclusion** (Art. 159(2)(c)) — CRAs on the portion of an
   exposure covered by Art. 235 substitution are excluded from B and D because the
   covered portion is already reflected via the guarantor's risk weight.

### Input Source and Validation

!!! warning "Engine inputs are institution-supplied"
    The calculator does **not** derive GCRA from IFRS 9 balances. Classification under
    Reg (EU) 183/2014 and Art. 110 must be performed upstream, and the resulting
    GCRA-qualifying amounts supplied to the engine through two fields on
    `OutputFloorConfig`:

    - `OutputFloorConfig.gcra_amount` — the institution's total qualifying GCRA (gross of
      tax effects). The engine applies the 1.25% paragraph-3A RWEA cap inside `compute_of_adj()`
      (`src/rwa_calc/engine/aggregator/_floor.py`); callers should pass the **uncapped**
      qualifying amount and let the engine cap it.
    - `OutputFloorConfig.sa_t2_credit` — the SA-side GCRA recognised under Art. 62(c).
      For firms with no IRB exposure (or whose IRB GCRA allocation per Art. 110(3)(a)
      is zero) this equals the total qualifying GCRA; for mixed-approach firms it is
      the portion attributable to SA under Art. 110(3)(a)–(c).

    Both inputs must reconcile to the same Reg (EU) 183/2014 classification. COREP
    CMS1/CMS2 column d and OF 02.01 row 0040 ("GCRA included in T2") are reported from
    these two fields post-cap — see the
    [output reporting spec](../output-reporting.md#output-floor-adjustment-of-adj).

!!! info "Config factories"
    `CalculationConfig.basel_3_1()` defaults both `gcra_amount` and `sa_t2_credit` to
    zero, producing a conservative OF-ADJ that omits the T2 benefit. Firms that hold
    qualifying GCRA must pass explicit values — for example:

    ```python
    from rwa_calc.contracts.config import CalculationConfig

    cfg = CalculationConfig.basel_3_1(
        gcra_amount=50_000_000.0,   # £50m Reg 183/2014-qualifying GCRA
        sa_t2_credit=50_000_000.0,  # same amount if fully SA-allocated
    )
    ```

    The CRR factory (`CalculationConfig.crr()`) does not expose `gcra_amount` / `sa_t2_credit`
    because CRR has no output floor (OF-ADJ = 0).

## Entity-Type Applicability

**Art. 92(2A)(a)–(d)**

The output floor formula applies only to specific entity/basis combinations. All other
combinations use U-TREA (the un-floored amount) directly.

### Floor Applies To

| Art. 92 Para | Entity Type | Reporting Basis |
|--------------|-------------|-----------------|
| 2A(a)(i) | Standalone UK institution; ring-fenced body not in sub-consolidation group | Individual |
| 2A(a)(ii) | Ring-fenced body in sub-consolidation group | Sub-consolidated |
| 2A(a)(iii) | CRR consolidation entity (**not** an international subsidiary) | Consolidated |

### Floor Does NOT Apply To

| Art. 92 Para | Entity Type | Reporting Basis | Reason |
|--------------|-------------|-----------------|--------|
| 2A(b) | Institution other than a ring-fenced body | Sub-consolidated | Non-RFB on sub-consolidated basis |
| 2A(c) | Ring-fenced body in sub-consolidation group; non-standalone UK institution | Individual | Individual basis where sub-consolidation applies |
| 2A(d) | CRR consolidation entity that is an international subsidiary | Consolidated | International subsidiary exemption |

!!! note "Implementation"
    Entity-type carve-outs are implemented via `OutputFloorConfig.is_floor_applicable()` which
    checks the `institution_type` / `reporting_basis` combination against the applicable set.
    When both are `None`, the floor defaults to applicable (backward-compatible mode).
    Source: `src/rwa_calc/contracts/config.py`

## Unrated Corporate Election (Art. 122(8))

**Art. 122(7)–(8)**

Art. 122(8) governs how **IRB firms** treat unrated non-SME corporate exposures
(Art. 112(1)(g)) in the `S-TREA` leg of the output floor. The election is
output-floor-specific — it does not alter how the same exposures are risk-weighted
for `U-TREA` (IRB) or for SA firms' regular SA capital.

!!! quote "Art. 122(8) — verbatim (PRA PS1/26 p. 45)"
    "For the purposes of calculating the output floor, an institution with permission
    to use the IRB Approach shall, for exposures to which it applies the IRB Approach
    within the exposure class set out in point (g) of Article 112(1), subject to
    paragraph 11:

    (a) assign a 100% risk weight to all exposures for which a credit assessment by a
    nominated ECAI is not available; or

    (b) assign the risk weights in points (a) or (b) of paragraph 6 to all exposures
    for which a credit assessment by a nominated ECAI is not available. **An
    institution that assigns, or ceases to assign, risk weights in accordance with
    this point (b) shall give notice to the PRA.**"

### Two Branches

| Branch | S-TREA weight for unrated non-SME corporates | Requires Art. 122(6) permission? | PRA notification |
|--------|----------------------------------------------|----------------------------------|------------------|
| Art. 122(8)(a) | Flat **100%** (mirrors Art. 122(5) default) | No | Not required |
| Art. 122(8)(b) | **65%** IG / **135%** non-IG (Art. 122(6)(a)/(b) split) | **No** — it borrows the weights, not the permission | **Required on adoption *and* on cessation** |

The branch is independent of the firm's Art. 122(6) SA permission in both directions: a
permission holder that has given no (b) notice is on branch (a) for S-TREA, and a firm
without the permission may give the (b) notice. Art. 122(9)–(10) apply the same
investment-grade criteria "for the purposes of paragraph 6 and point (b) of paragraph
8".

Art. 122(11) SME corporates (turnover ≤ GBP 44m) retain the 85% weight under both
branches — the (a)/(b) election only governs the unrated non-SME population.

### Notification Obligation

Art. 122(8)(b)'s final sentence requires a notification to the PRA whenever the firm
**starts or stops** applying the IG/non-IG split in S-TREA. It is the only formality
branch (b) carries — the Art. 122(6) prior permission and the Art. 122(7)
sound-processes obligation attach to the SA permission, not to this election. Because
the notification is symmetric, the firm must keep a record of
every branch switch — for example, a firm that elects branch (b) for 2027 and
reverts to branch (a) for 2028 owes the PRA two notifications (one at adoption, one
at cessation). This is a firm-governance step upstream of the calculator; the
engine does not emit or record the notification.

### Consistency — Portfolio-wide

Both Art. 122(8)(a) and (b) apply to "**all** exposures for which a credit assessment
by a nominated ECAI is not available". The election is portfolio-wide within the
output-floor corporate population. A firm on branch (b) that assesses no obligor as IG
still applies 135% to every unrated non-SME corporate in S-TREA — it cannot
cherry-pick branch (a) for non-IG obligors while using branch (b) for IG obligors.

### Why This Matters for Floor-Binding IRB Firms

The S-TREA leg determines the minimum RWA when the output floor binds. Branch (a)
fixes every unrated non-SME corporate at 100%, which is conservative relative to an
IG-heavy portfolio. Branch (b) lets the firm recognise its internal IG assessment
(65%) in S-TREA — typically reducing floor impact materially — at the cost of the
135% penalty on any obligor assessed as non-IG. Firms that expect the floor to bind
should compare the portfolio-weighted 100% against the portfolio-weighted
`w_IG × 65% + w_nonIG × 135%` before electing.

!!! note "Implementation — `output_floor_investment_grade_election`"
    Branch (b) is the `CalculationConfig.output_floor_investment_grade_election` field
    (not stated = branch (a)), separate from the Art. 122(6)
    `sa_investment_grade_permission` (P1.475; the deprecated
    `use_investment_grade_assessment` stands in for whichever of the two is left
    unstated, and the engine reads the `resolved_*` properties). The engine derives
    S-TREA by running
    the SA risk-weight chain over every row, and `engine/sa/investment_grade.py` applies
    the election only to rows the firm weights under F-IRB / A-IRB, so it moves their
    `sa_rwa` and never an SA-branch row's weight — SA-CCR legs, whose `approach` stays
    `standardised` although the floor counts them, follow the permission. The
    guaranteed leg of an F-IRB / A-IRB exposure substituted onto an SA guarantor keeps
    its IRB `approach` at that stage, so it follows the election, although it is
    reported under the SA. The S-TREA sum never reads the election: it adds up the
    `sa_rwa` the election has already set. The election can still move U-TREA,
    through the floor-aware facility-share resolver, which picks a shared facility's
    member on whole-book totals that include `x · S-TREA` (see
    [`configuration.md`](../../api/configuration.md#sa_investment_grade_permission-and-output_floor_investment_grade_election)).
    OF 08.01 row 0200 ("of which: investment grade") follows the election, as Annex II
    requires, and holds only the legs whose output-floor weight the assessment sets —
    not an SME (Art. 122(11)), subordinated (Art. 133(5)) or defaulted (Art. 127) leg
    assessed investment grade (see the
    [COREP OF 08.01 notes](../../features/corep-reporting.md)). See the
    [B31 SA spec](sa-risk-weights.md#output-floor-election-for-unrated-corporates-art-12278)
    for the full treatment, including the Art. 122(7) sound-processes obligation of an
    Art. 122(6) permission holder.

## SA Specialised Lending in S-TREA (Art. 122A–122B, Art. 139(2B))

**Art. 122A, Art. 122B, Art. 139(2B)**

When an IRB firm computes the `S-TREA` leg of the output floor, exposures that
the firm risk-weights via SL slotting under IRB (Art. 153(5)) must be re-mapped
to the **SA specialised-lending regime** in Art. 122A–122B, because S-TREA is the
SA-equivalent quantity (Art. 92(3A) excludes the IRB approach). This subsection
records the rule that determines whether a given SL exposure picks up an
ECAI-driven weight or the unrated SL ladder when it crosses into S-TREA.

!!! warning "Plan-item misattribution corrected"
    `DOCS_IMPLEMENTATION_PLAN.md` item D4.59 originally described an
    "Art. 139(2B) SA specialised lending **exclusion** from the output floor"
    in which IRB firms applying SA SL via Art. 122A "do not include those
    exposures in the output floor SA-RWA calculation". **No such exclusion
    exists in PS1/26 App 1.** Verbatim Art. 139(2B) reads (PS1/26 App 1 p. 71):

    > "Paragraphs 2 and 2A do not apply for the purposes of Article 122B(1)."

    Art. 139(2B) is therefore an **ECAI-rating routing rule** that constrains
    which credit assessments can be used to invoke the rated-SL pathway in
    Art. 122B(1); it is not a carve-out from the output floor and does not
    remove SL exposures from the SA-RWA leg. SA SL exposures continue to enter
    `S-TREA` in full — the only thing Art. 139(2B) governs is **which row of the
    Art. 122A–122B table** they land on once they get there.

### Mechanic

Art. 122B(1) routes a rated SA SL exposure to the rated corporate ECAI table in
Art. 122(2): "Where a relevant issue-specific credit assessment by a nominated
ECAI is available for a specialised lending exposure, an institution shall apply
the risk weight treatment set out in Article 122(2)" (PS1/26 App 1 p. 46). Under
the general ECAI rules, Art. 139(2) and Art. 139(2A) would let the firm fall
back to an issuer-level rating (or a rating on a different issue) where no
directly applicable issue-specific rating exists. Art. 139(2B) **switches both
fallbacks off** for the purposes of Art. 122B(1):

- **Art. 139(2)** — issuer-level rating, or rating from a different issue, where
  the exposure ranks pari passu / senior — **disapplied for SA SL**.
- **Art. 139(2A)** — issuer-level rating that applies only to a limited class of
  liabilities — **disapplied for SA SL**.
- **Art. 122B(1)** therefore requires a **directly issue-specific credit
  assessment** on the SL exposure itself before the rated corporate table is
  used; otherwise the exposure falls to the unrated SL ladder in Art. 122B(2).

### Numerical effect on S-TREA

The practical consequence for IRB firms computing `S-TREA` is that more SL
exposures end up on the **unrated SL ladder** than they would under the
general ECAI rules:

| Path | Without Art. 139(2B) (counterfactual) | With Art. 139(2B) (actual) |
|------|----------------------------------------|-----------------------------|
| SL exposure with issuer-level rating only, no issue-specific rating | Rated corporate table per Art. 122(2) (e.g. CQS 1 → 20%, CQS 3 → 75%) via 139(2) fallback | Unrated SL ladder per Art. 122B(2): OF/CF 100%, PF pre-op 130%, PF op 100%, high-quality op PF 80% |
| SL exposure with directly issue-specific rating | Rated corporate table per Art. 122(2) | **Unchanged** — rated corporate table per Art. 122(2) (Art. 139(2B) does not bite) |
| SL exposure with no rating at all | Unrated SL ladder per Art. 122B(2) | **Unchanged** — unrated SL ladder per Art. 122B(2) |

Because Art. 122B(2) weights cluster at 100% (object/commodities finance and
operational PF) and 130% (pre-operational PF), Art. 139(2B) is generally
**conservative** — it prevents firms from using a low-CQS issuer rating to
weight an unrated PF tranche at 20%–50% in S-TREA. The 80% high-quality
operational PF weight under Art. 122B(4) remains available where the Art.
122B(5) criteria are met, but it is not an ECAI fallback — it is a
structural-quality test on the unrated path.

The rule applies to both branches of the floor formula via S-TREA: it shapes
the SA-equivalent input to `x × S-TREA + OF-ADJ` and is unaffected by the
transitional `x` in Art. 92(5). U-TREA is computed using IRB SL slotting (Art.
153(5)) and is not touched by Art. 139(2B).

### Engine status

The engine's S-TREA path runs the SA calculator over the IRB-permissioned
population, so SL exposures classified under Art. 122A automatically pick up the
Art. 122B(2)/(4) ladder when no rated SA path applies. The Art. 139(2B)
constraint on the rated-SL fallback is **not currently encoded as a dedicated
rating-eligibility check** — the engine treats the firm-supplied
`external_cqs` as already reflecting Art. 138 / Art. 139 routing (consistent
with how Art. 139(6) implicit-support handling is treated upstream — see
[Art. 138(1)(g) / Art. 139(6) treatment in the SA spec](sa-risk-weights.md#ecai-assessment-implicit-government-support-art-1381g-art-1396)).

Firms must therefore either (i) pre-adjust `external_cqs` for SL exposures so
that issuer-level / cross-issue ratings are suppressed before the S-TREA run,
or (ii) model the SL population as unrated and rely on Art. 122B(2)/(4). This
is a documentation gap in `IMPLEMENTATION_PLAN.md` (no dedicated code item
filed at the time of writing) and should be tracked there as a follow-up if
firms in scope of the output floor are observed to rely on Art. 139(2)/(2A)
fallbacks for SL.

!!! note "What this rule is not"
    Art. 139(2B) does **not**:

    - exclude SA SL exposures from S-TREA;
    - reduce S-TREA by the SL RWA;
    - introduce a separate add-on or carve-out term in the
      `TREA = max{U-TREA; x × S-TREA + OF-ADJ}` formula;
    - change the IRB slotting treatment that drives U-TREA.

    It governs ECAI rating eligibility within the unchanged Art. 122B(1) entry
    point only.

## Structural Invariants

The output floor has two structural invariants verified by acceptance tests:

1. **Non-reduction invariant** — The floor can only increase total RWA, never decrease it:
   `RWA_floored >= RWA_IRB`
2. **Non-negative impact** — The floor impact is always ≥ 0:
   `floor_impact >= 0`

These invariants hold regardless of portfolio composition or floor percentage.

### Floor state in the supervisory register

Art. 92(2A) puts every Basel 3.1 return in one of two states, floor binding or
floor slack, and a published rule over a floored figure has a branch for each.
`boe_b0751` and `boe_b0763` (OF 08.01 / OF 08.02 column 0260) broke the first
time a registered portfolio bound the floor, because none had before. The
supervisory register (`tests/acceptance/reporting/test_supervisory_validations.py`)
therefore records the floor state of every registered Basel 3.1 run, at no
extra pipeline run, and holds four things:

| Leg | Holds |
|-----|-------|
| (m) | Every Basel 3.1 run carries an `OutputFloorSummary`; no CRR run does (UK CRR Art. 92(3) has no floor) |
| (n) | The runs whose floor binds are exactly `BINDING_FLOOR_RUNS`, as a set, both ways |
| (o) | OF 02.00 row 0034 column 0030 ("Output floor activated", Annex II p.29: column 0030 equal to or greater than column 0010 on row 0010) says Yes exactly where `portfolio_floor_binding` is true |
| (p) | The row shapes each state reaches — F-IRB, A-IRB retail, slotting, defaulted, large financial sector entity and CCR rows — are exactly `FLOOR_STATE_SHAPES`, both ways |

The engine state and the reported state are recorded separately because they
are computed apart: the engine compares over the floor-eligible subset with a
strict `>`, OF 02.00 over the whole book with `>=`. Leg (o) fails on any
registered book that the subset formula floors and the whole-book formula does
not.

Three runs bind today (`BINDING_FLOOR_RUNS`). `b31/facility-share-binding`
holds F-IRB corporate legs only. `b31/retail-cre` (P1.324) is an all-A-IRB
retail book at PD 0.04%, and adds A-IRB retail rows. `b31/s-trea-basis` (the
P1.474 book, `tests/fixtures/p1_474/p1_474.py`) binds because its S-TREA legs
are priced on the Art. 111 exposure value; it adds A-IRB retail (QRRE) rows
again and is the first to add slotting rows and defaulted modelled rows (its
D1 / D2 commitments and its D3 loan) to the binding state. The binding state still owes two
shapes: every rule over an LFSE or CCR row has been evaluated only with the
floor slack. Leg (p) keeps that gap from widening
silently. Closing it means registering a Basel 3.1 book whose floor binds and
which holds those rows.
`tests/acceptance/reporting/test_of08_binding_floor.py` forces the floor on
three registered books for a handful of named rules; that is not a
registration, and the register's other legs do not see those runs.

## Per-exposure vs portfolio-level reporting

!!! warning "Per-exposure `floor_rwa` does NOT include OF-ADJ"
    The output aggregator exposes a per-exposure `floor_rwa` column on IRB rows,
    computed as the pro-rata SA-share of `floor_percentage × S-TREA`. This
    column **does not** allocate the `OF-ADJ` capital adjustment across
    exposures — OF-ADJ is an own-funds reconciliation defined at the
    portfolio/entity level (Art. 92(2A)) and has no meaningful per-exposure
    decomposition. Only the portfolio-level `shortfall` (the amount that the
    floored TREA exceeds un-floored TREA) reflects the full
    `x × S-TREA + OF-ADJ` formula.

    Consumers that need a floor number inclusive of OF-ADJ must read
    `OutputFloorSummary.of_adj` and `OutputFloorSummary.floored_trea` at the
    portfolio level, not sum the per-exposure `floor_rwa` column. This is
    particularly relevant for COREP C 02.00 row mapping where OF-ADJ is a
    separate line item and must not be mingled with per-exposure floor
    numerators.

    See `OutputFloorSummary` in `src/rwa_calc/contracts/bundles.py` for the
    portfolio-level fields, and the
    [output reporting spec](../output-reporting.md#output-floor-adjustment-of-adj)
    for COREP mapping.

---

## Key Scenarios

| Scenario ID | Description | Expected Outcome |
|-------------|-------------|------------------|
| B31-F1 | Low-PD corporate: SA RW × 72.5% > IRB RW — floor binds | RWA = 72.5% × SA RWA |
| B31-F2 | High-PD exposure: IRB RW > SA RW × 72.5% — floor does not bind | RWA = IRB RWA (unchanged) |
| B31-F3 | 2027 transitional: same portfolio as F1 at 60% floor | RWA = 60% × SA RWA |

## Acceptance Tests

| Group | Scenarios | Tests | Pass Rate |
|-------|-----------|-------|-----------|
| B31-F: Output Floor | F1–F3 | 6 | 100% (6/6) |
