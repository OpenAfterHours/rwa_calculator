# Escape log

A record of defects that **reached production**, and — the point of the file —
what now stops each one from happening again.

Every entry is written by `/postmortem`. The command's deliverable is not the
code fix; it is the answer to a single question:

> Which gate should have caught this, and why didn't it?

A defect that produced a fix commit and nothing else has taught the system
nothing, and will be paid for again. A defect that produced a new check, a new
fixture in `RUNS`, or a re-anchored assertion has been converted into
permanent capability.

## How to read an entry

- **Escape class** determines the fix:

  | Class | Meaning | Fix |
  |---|---|---|
  | `gate-not-run` | a catching gate existed but didn't run at that point | move the gate earlier |
  | `path-never-exercised` | the gate ran but no fixture reached the code | build the portfolio, register it in `RUNS` |
  | `test-shared-the-assumption` | a test covered it and passed, written from the same wrong sentence | re-anchor to a source of truth |
  | `no-assertion-of-presence` | output was absent/null rather than wrong | assert presence |
  | `wrong-premise` | the plan bullet was wrong and was faithfully implemented | strengthen Wave 0 |
  | `no-gate-exists` | nothing could have caught it | create the gate |
  | `ungateable` | not mechanically detectable | `.claude/LESSONS.md` entry, with reasoning |
  | `caught-and-parked` | a gate fired, and the record of the finding became its resting place | ratchet the finding register; give every parked entry an owning bullet |

  `caught-and-parked` was added on 2026-08-09. It is for the case where a gate did
  catch it, said so, and the wrong number shipped anyway. It is a distinct class
  because its fix targets **the register of tolerated findings** rather than the
  output — the only one of the eight that does — and because the shape recurs
  across at least four parallel registers here (`KNOWN_DISAGREEMENTS`,
  `classification_table.toml`'s `[[known_disagreement]]`, `known_broken_rules`,
  `known_vacuous_rules`) plus strict xfails and plan bullets. Note that
  `no-gate-exists` would prescribe roughly the right fix, so narrative fidelity
  alone is not the argument.

  An entry may also carry **no class**, and say why. A defect *in* a gate is not a
  defect that escaped one, and the eight classes all presume the latter — so
  forcing a class on it would prescribe the wrong fix. Leave the field unclassed
  with the reasoning, and name the class you would coin if it recurs.

- **Verified red** records the command and the failure line, confirming the new
  gate fails *without* the fix. A gate nobody has seen fail is not a gate. Along
  with the escape class and the gate change, it is what closes the defect: an
  entry missing any of the three means the defect is still open, whatever
  landed in `src/`.

## 2026-12-31 — rwa-filer refused a return over a penny between two templates

- **Defect**: a CSV return was blocked (`STR007`) because two cells of one data point differed
  by 1p or 2p. The check compared the two values exactly, whatever accuracy they were stated to.
  172 data points of each EBA own-funds module and 183 of PRA001 are shown in more than one
  cell, so any source that rounds each template separately could meet it. No figure was wrong
  and nothing was filed wrongly: the return could not be built without overriding the check.
- **Rule**: Bank of England XBRL Filing Manual v1.0.1, rule 2.18: a figure is known to half a
  unit of its last stated digit. The published rules allow two figures that must be equal the
  sum of those two allowances, and the rule engine already did.
- **Escape class**: `test-shared-the-assumption`. The tests held that two values for one data
  point are refused, with 9 and 10 at an accuracy of thousands, and none asked how far apart two
  values must be to be two. The calculator never showed it, because `filing/canonical.py` gives
  such cells one value before the check sees them.
- **Gate change**: `packages/rwa-filer/tests/validate/test_rounded_datapoints.py` holds the
  largest difference accepted at each accuracy, that an accepted one is reported (`STR016`),
  and that the return and its file get one verdict. The checks on our own returns
  (`scripts/filing_mapping_report.py` and the reporting tests) now read the figures as exact,
  so a pound between two of our templates is still a failure.
- **Verified red** against d37befc: 27 failed, 5 passed; the reported case gave
  `assert {'STR007'} == {'STR016'}`.

## 2026-12-31 — a reconciliation reused a run that an earlier version had calculated

- **Defect**: the UI keeps recent runs on disk and offers one for reuse, ticked, when the
  request and the input files are the same. It did not look at which version of rwa-calc made
  the run. After an upgrade a reconciliation could start from the older version's figures. The
  size is whatever the release changed for that book: 0.5.0 moved a £1m Foundation IRB claim on
  a bank from £1,021,701 to £1,149,414, and a run saved by 0.4.0 was still offered under 0.5.1.
  `POST /api/reconcile` with the `run_id` of such a run, and `run_batch` on a persisted index,
  took it too. New calculations and filed returns were right.
- **Rule**: none. The specification (FR-6.7) says a run is reused when "the identical
  calculation has already run"; the same inputs under other rules are not the identical
  calculation.
- **Escape class**: `test-shared-the-assumption`. The module and its tests both listed what must
  prevent a reuse (a parameter, an input file, a failed run, a missing result) and neither
  listed the calculator. Every restart in the tests reloaded a run saved by the version under
  test.
- **Gate change**: `tests/unit/api/test_run_index.py` reloads a run saved by another version, and
  one saved with no version, and requires a miss with the run still listed.
  `tests/integration/test_ui_reconciliation.py` and `tests/integration/test_rest_api.py` hold the
  form and the API to the same.
- **Verified red** with the version recorded and not yet checked: `find_reusable` returned
  `run-old` for `0.4.0` and for `None`, the form held `name="reuse_calculation"`, and the API
  answered `assert 200 == 422`.
- **Not covered**: two source checkouts with the same version number are not told apart.

## 2026-12-27 — fund investments were disclosed twice in UKB OV1

- **Defect**: an investment in a fund was counted in rows 12 to 14 and again in rows 1 and 2.
  On the reporting golden book row 1 showed £28.0m of RWEA too much and row 2 the same. Row 29
  and every capital figure were right.
- **Rule**: UKB OV1 instructions (PS1/26 Annex II), row 1: equity reported in rows 11 to 14 is
  excluded.
- **Escape class**: `caught-and-parked`. The gap had been measured, and
  `test_p2_54_ciu_class_o.py` asserted the wrong total as the expected one, so the record of
  the finding kept it in place.
- **Gate change**: that test now requires rows 1 and 2 to leave the fund RWEA out, on two books.
  `test_p1_332_ov1_equity_partition.py` ties row 2 plus rows 12 to 14 to C 02.00, and
  `test_p2_29_ov1_equity_subapproach.py` covers each of rows 11 to 14.
- **Verified red** before the fix: 5 of the new and changed tests failed, 133 passed.

<!-- The seven 2026-12-22 entries record one review: from the input tables, through the
     calculation, to the regulatory templates. "Red on master" means the new test run
     against 8dd4948, the release that was reviewed. -->

## 2026-12-22 — facts the input contract accepts stopped before the calculation

- **Defect**: a value stated in a declared input column changed nothing, and nothing said
  so. `is_defaulted` was read on loans and not on facilities or contingents.
  `purchased_receivables_subtype`, `el_estimate` and `el_dilution_estimate` were the same.
  `is_hedged`, `hedge_coverage_ratio` and `original_maturity_years` reached no reader from
  any table, and neither did `ratings.rating_is_inferred`. On £1m: a facility in default was
  priced as performing (£1.0m, £1.5m by the rule), a subordinated receivables pool booked as
  a contingent took the senior LGD (Basel 3.1 £821,367, £2,053,416 by the rule), and an
  inferred rating priced specialised lending at 20% in place of 100%.
- **Rule**: CRR / PS1/26 Art. 178(1), 160(2) and (6), 161(1)(e) to (g); PS1/26 Art. 123B and
  139(2B); CRR Art. 111(1).
- **Escape class**: `no-gate-exists`. The hierarchy stage copies columns by name from the
  input tables to one exposure frame. A reader further on asks `if "x" in columns`, so a
  column that was never copied reads as one the firm did not supply. Each side was correct
  and tested by itself. No test compared the two.
- **Gate change**: `tests/contracts/test_input_columns_reach_the_engine.py`. Every column of
  every input table has a reader, or is listed as informational
  (`data/schemas.py::INFORMATIONAL_COLUMNS`), or is listed with what happens instead
  (`NOT_APPLIED_COLUMNS`), which the run reports as `DQ025`. The test also fails a presence
  guard that names a column nothing supplies. `tests/integration/test_same_facts_same_capital.py`
  states one fact on a loan, a contingent and a facility and expects one capital figure.
- **Verified red** on master: the contract test failed 5 of its tests, and named
  `purchased_receivables_subtype`, `el_estimate` and `has_income_cover` among the columns
  that were not carried. `test_same_facts_same_capital.py` failed 50 of 82,
  `test_facility_and_hedge_facts.py` 17 of 35, and
  `test_inferred_rating_specialised_lending.py` 1 of 6 (0.2, expected 1.0).

## 2026-12-22 — a bank was priced as if it were not a financial sector entity

- **Defect**: an obligor booked `bank`, `institution` or `financial_institution` counted as a
  financial sector entity only if the firm also set `is_financial_sector_entity`, which
  defaults to `False`. Without it a senior Foundation IRB claim under Basel 3.1 took the 40%
  LGD of Art. 161(1)(aa) in place of the 45% of (a) (£1,021,701, now £1,149,414 on £1m at a
  PD of 2%), and a large bank missed the 1.25 multiplier of Art. 153(2) in both regimes (CRR
  £1,353,235, now £1,681,943). The guarantor's side had no carrier at all (P1.503).
- **Rule**: CRR Art. 4(1)(27) defines a financial sector entity as "any of the following: (a)
  an institution; (b) a financial institution; ...". PS1/26 Art. 161(1)(a), 153(2), 236(1)(a)(i).
- **Escape class**: `test-shared-the-assumption`. The B31-G provisions scenario, P2.36 and the
  OV1 partition test all priced a bank with the flag unset and pinned the 40% result as the
  expected one.
- **Gate change**: `tests/integration/test_financial_sector_entity_status.py` prices each of
  the three types at two sizes in both regimes against a hand calculation from the articles,
  and requires that the flag change nothing on a bank. The tests that pinned 40% now derive
  45% beside each figure.
- **Verified red** on master: 15 of 31 failed, 1,353,235 against 1,681,943 for the large bank
  under CRR.
- **Not covered**: a flag of `False` stated on a bank cannot be told from one left out, so the
  contradiction raises no finding.

## 2026-12-22 — understatements that had been measured and filed were still being shipped

- **Defect**: eight items in `IMPLEMENTATION_PLAN.md` described an understatement of capital,
  most with the wrong and the right figure, and each release since 24 November carried them:
  P1.482 (the maturity factor scaled collateral beyond the exposure: £47,005 against £379,946),
  P1.500 (letter case), P1.501 (own-issue collateral through `collateral_links`), P1.502 (a
  loan-to-value on other collateral made a mortgage: £175,000 against £375,000), P1.503,
  P1.505 (a drawn trade loan escaped the sovereign floor: 20% against 100%), P1.506 (a trade
  with no notional priced at zero) and P1.536 (property typed `adc`: £240,000 against £600,000).
- **Rule**: CRR / PS1/26 Art. 239(2), 207(2), 124 and 124A, 279b(1); PS1/26 Art. 121(6)(b), 124K.
- **Escape class**: `caught-and-parked`. A review caught each one and wrote it down. The plan
  is a register like the others in the table above, and it has no ratchet: an open item marked
  as an understatement looks the same on the day it is filed and a month later.
- **Gate change**: each item has a test of its own, listed below. For the register itself, plan
  item **P1.548** adds the open understatements to `scripts/check_parked_registers.py`.
- **Verified red** on master: `test_maturity_mismatch_capped_at_exposure.py` 18 failures
  (P1.482); `test_what_the_property_row_says.py` 10 of 17 and
  `test_p1_262_re_material_dependence_default.py` 7 (P1.502, P1.536);
  `test_validation_beneficiary_links.py` 18 (P1.501); `test_sovereign_floor_institutions.py` 1
  (P1.505); `test_p1_406_incomplete_notional_inputs.py` 14 (P1.506);
  `test_input_spelling.py` 79 of 142 (P1.500).

## 2026-12-22 — input values were ignored, defaulted or misread without a finding

- **Defect**: the input gate checked that a value was permitted and not that the run used it as
  written. A misspelt column was dropped and its default used (`nominal_amout`: no exposure
  value). An empty currency, maturity or notional was replaced with a reading of the engine's
  own. A repeated row in eleven tables multiplied its exposure. `Subordinated` and ` gbp`
  passed the gate and missed the comparison that reads them. A CSV column with a decimal below
  row 100 stopped the load. A holding that stated only its carrying value counted as zero. A
  security lent matched the permitted list and not the haircut table, so an equity, gold or a
  rated bond took no haircut (£400,000, now £442,426 on £1m of bonds against £600,000 of cash).
- **Rule**: CRR / PS1/26 Art. 223(3) and (5), 224(4), 139(2), 161(1); PS1/26 Art. 133(5).
- **Escape class**: `no-gate-exists`.
- **Gate change**: `DQ025`, `DQ026` and `DQ027`, a wider `DQ004`, and one spelling for coded
  values ([data validation](../data-model/data-validation.md#values-the-run-ignores-or-fills-in)).
  `tests/contracts/test_input_value_gate.py` empties each listed value on a priced book and
  requires the finding. `tests/integration/test_input_spelling.py` re-cases every permitted
  value of every table. `tests/integration/test_security_lent.py` requires a haircut for every
  permitted type. `tests/unit/test_loader_ignored_columns.py` covers the file loaders.
- **Verified red** on master: 75 of 76, 79 of 142, 25 of 78 and 6 of 7 failed in that order.
- **Not covered**: the elections on a failed trade are reported (`DQ025`) and still not applied
  (P1.546).

## 2026-12-22 — template cells were bound to columns nothing produces

- **Defect**: C 09.01 and C 09.02 cols 0050 and 0055, C 09.01 col 0061, C 08.01 col 0290 and
  UKB CR6 col m read provision columns that no stage produced, so they were blank on every
  run. C 07.00 col 0120 was a fixed zero although the engine applies the haircut it reports.
  OF 08.01 rows 0190 and 0200 (corporates with no external rating) tested a column that is
  never sealed, so every corporate counted as unrated. C 07.00, C 08.07 and UKB CR6-A each
  decided by themselves why an exposure is on the Standardised Approach, and gave one loan two
  answers. A deposit or a life policy left the borrower's class in C 07.00 and arrived in none.
- **Rule**: PS1/26 Annex II, C 07.00 cols 0100 and 0120, OF 08.01 rows 0190 and 0200, OF 08.07
  cols 0070 to 0140, C 09 cols 0050 to 0061; CRR Art. 111(1), 223(3).
- **Escape class**: `no-assertion-of-presence`. A template builder guards a missing column with
  a null, which is right for an input a firm may leave out and wrong for a figure the engine
  owes. The coverage ratchet did list these cells as dead. For the provision cells its reason
  already said "suspected carrier-name defect", and no plan item owned it.
- **Gate change**: `tests/contracts/test_template_cells_read_sealed_columns.py` fails a template
  that reads a ledger column the aggregator does not seal.
  `tests/acceptance/reporting/test_provisions_tie_across_templates.py` adds the provisions up by
  exposure class and by country on each registered book that has them.
  `tests/integration/test_template_cells_from_inputs.py` follows one input fact to its cell.
- **Verified red** on master: 4 of 10, 8 of 11 and 33 of 33 failed in that order. The first of them
  found OF 08.01 rows 0190 and 0200, which the review had missed (4,000,000, expected 3,000,000).
- **Not covered**: the covered part of an SA exposure keeps its exposure value and RWEA on the
  borrower's sheet (P1.347), and OF 08.07 cols 0160 to 0180 are empty (P2.124).

## 2026-12-22 — a life policy on an IRB exposure was reported as a guarantee

- **Defect**: a pledged life insurance policy lowers the LGD of an IRB exposure. The engine put
  it in the substitution block of C 08.01 (col 0060), left col 0172 at zero, and under CRR gave
  a Foundation IRB exposure no LGD relief for it.
- **Rule**: CRR / PS1/26 Art. 232(2): where the exposure is on IRB without own LGD estimates,
  the covered part takes an LGD of 40%. Art. 232(1), treatment as a guarantee, is for a deposit
  with a third party.
- **Escape class**: `wrong-premise`. Decisions RD-3 and RD-8 of
  `docs/plans/irb-collateral-corep-reporting.md` read Art. 232 as one treatment for every
  protection in Art. 200, and three tests in `test_ofcp_routing.py` pinned it.
- **Gate change**: `tests/unit/crm/test_ofcp_routing.py::TestAPolicyIsNeverTreatedAsAGuaranteeOnAnIrbLeg`
  runs both regimes and both IRB approaches, and `test_template_cells_from_inputs.py` follows the
  policy to col 0172. The plan's two decisions are corrected.
- **Verified red** on master: 4 of 15 failed (0.0, expected 200,000).

## 2026-12-22 — a CRR run left out the CVA charge and the parent's rating without saying so

- **Defect**: a CRR run given CVA inputs returned no charge and no message, although Art. 382 to
  384 require one (P7.9). A company with no internal rating took its ultimate parent's, and no
  output named the companies (P1.464).
- **Rule**: CRR Art. 382 to 384; CRR / PS1/26 Art. 172(1)(d).
- **Escape class**: `caught-and-parked`. Both were plan items that waited for an owner decision.
  The second was decided on 2026-12-22: a company in an organisation takes the parent's rating,
  and one outside it goes to the Standardised Approach.
- **Gate change**: `tests/integration/test_crr_cva_not_calculated.py` (`CCR042`) and
  `tests/integration/test_parent_internal_rating.py` (`HIE008`).
- **Verified red** on master: 2 of 3 and 2 of 11 failed.
- **Not covered**: the charge itself is still to be built (P7.9).

## 2026-12-21 — rwa-filer read, changed or passed figures without saying so

A review of `rwa-filer` asked for before users file with it, not a user's
report. Each defect below was in the published package (0.1.18 and earlier) and
was reproduced on a hand-made or randomly varied return. Whether any filed
return met one is **not known**.

- **Numbers.** In a CSV `1234,56` was read as 123,456 and `0,125` as 125. A
  `decimals` of `2.0`, `INF` or a typing error was ignored, and an infinite
  value dropped. A count was judged at one accuracy and filed at another.
- **Workbooks.** A line of figures with no row code, a number under a heading
  that had lost its code, a worksheet without its markers and a formula with no
  saved result were each left out of the return, or read as zero.
- **Currency.** An amount in its currency of denomination (MRL003) was filed in
  the reporting currency (Filing Manual rule 3.1).
- **Duplicates.** An adjustments file merged any cell reported twice, two
  spellings of one sheet were not seen as one, and `compare` could call such a
  return equivalent to another.
- **The reader** passed files that break Filing Manual MUST rules it could have
  seen, and read a prefix declared again inside one context as declared for
  the rest of the file (plan item P6.66).
- **The rule engine** gave `boe_b0198`, `boe_b0917` and `boe_b0919` a verdict
  Arelle does not give, on a PRA001 return with some cells left out.
- **The ledger** could never be read or extended again after a reason holding a
  line separator, U+2028, which text pasted from Word can carry.

**Escape class** — `test-shared-the-assumption` for the numbers, the currency
and the reader: the tests stated what the code did, and nothing tied them to the
Filing Manual rule by rule. `path-never-exercised` for the rest. Workbook tests
filled in the template as intended. The engine's oracles use returns where
every cell a rule joins on is reported, so a join with one side missing was
never put to Arelle.

**Gate change** — all under `packages/rwa-filer/tests/`:

- `xbrl/test_reader_filing_rules.py` holds one broken file per Filing Manual rule
  the reader can see, and requires the finding to name that rule.
- `validate/test_structure_values.py`, `xbrl/test_denomination.py`,
  `test_model.py` and `readers/test_tabular.py` hold the values, currencies,
  accuracies and number formats.
- `readers/test_excel.py` damages a template one marker, code or formula at a
  time and requires each to be reported or refused.
- `boe/test_joined_oracle.py` pins the engine to Arelle's own evaluation counts
  (`releases/4.1.1/oracles/joined_oracle.json`, measured with Arelle 2.47.5) on
  returns with one side of a join missing.
- `workflow/test_adjustments.py`, `workflow/test_compare.py`,
  `workflow/test_ledger.py`, `test_filing.py` and `test_cli_build.py` hold the
  duplicates, the ledger and the files an earlier build left.

**Verified red** — the new tests run on the package as released (commit
`8dd4948`), `pytest tests -n 3`: 49 failed, 8 errors, 2862 passed. The failures:
`readers/test_tabular.py` 10, `test_model.py` 10, `readers/test_excel.py` 9,
`workflow/test_adjustments.py` 6, `boe/test_joined_oracle.py` 3,
`workflow/test_ledger.py` 3, `test_filing.py` 3, `workflow/test_compare.py` 2,
`boe/test_engine_equivalence.py` 2, `test_cli_build.py` 1. The 8 errors are
files that import a module the fix adds, `validate/test_structure_values.py` and
the `xbrl/` tests among them. For those, the fault was shown on the old package
before each fix, not by the file as it stands now.

**Not covered**

- The random comparison with Arelle that found the engine's three differences is
  not a gate. It took two PRA001 returns holding 30% of the cells and 60 returns
  of the 12 smaller modules, all built once by a scratch script.
- The Bank's own formula for `boe_b0198` stops with a type error when SA-CVA
  figures are filed and the box saying the approach is used is not. What the
  gateway does with such an error is not known (plan item P6.72).
- `STR015` is a Warning because the packaged lists of choices differ from the
  taxonomy's on a few metrics, where an Error would stop a correct return.
- The dashboard does not show `STR014` and `STR015`; the command line does.

**Lesson** — graduated (ledger, 2026-12-21). A test that states what a reader
does with its input cannot say what the reader left out.

## 2026-12-15 — the referee's verdict on six OF 08.01 rules followed Python's hash seed

- **Defect**: Arelle 2.47.5 builds the list of aspects it partitions a sequence
  variable's facts on (`arelle/formula/FormulaEvaluator.py::orderAspects`)
  through a dict keyed by each dimension's local name. `eba_dim:MCB` and
  `boe_dim:MCB` (and likewise `MCV` and `TYH`) count as one there, and which
  one Arelle keeps follows the iteration order of a set of QNames: the
  process's string-hash seed. When it drops `eba_dim:MCB`, OF 08.01 row 0017
  (revolving loan commitments, the one row that reports an EBA `MCB` member)
  falls into one sequence with row 0010. The row-sum rules `boe_b0743`,
  `_b0746`, `_b0747`, `_b0750`, `_b0751` and `_b1040` then gain unsatisfied
  evaluations whatever is filed. The referee reported them as a disagreement
  with the engine, which was right. arelle-release 2.48.1 has the same code.
- **Rule**: **Not a regulatory escape.** The filed figures and the native
  engine's verdicts were right. Arelle's second opinion was wrong, on about
  half of all worker processes, for any return that reports row 0017. That
  includes a user's `rwa-filer referee` run on every released version that
  ships the referee.
- **Origin**: Arelle, not this repository. It became visible when #610
  (`f899bc95`, 2026-12-05) put row 0017 into the `irb-shapes` golden return.
  The Referee Differential workflow was red on `master` from that merge until
  this fix, on `irb-shapes`, `declined-guarantee`, `qrre-headroom` and
  `qrre-mof`, varying from run to run.
- **Escape class**: `caught-and-parked`. The same six rules had already given
  two different counts when the sample oracles were measured. The difference
  was recorded as `batching_artefact`, with an explanation nobody tested: that
  a run of many assertions counts more than the same rules run alone. The
  batched and isolated runs were two processes, so they had two hash seeds.
  The record held the counts, and the wrong explanation became their resting
  place. Two things slowed the diagnosis when the gate went red. Its workflow
  uploaded no worker results, so the artifact showed that rules disagreed but
  not which facts did it. And the workflow is not a required check, so ten
  days of red on `master` reached no one.
- **Gate change**:
  - `rwa_filer.referee.worker.repair_order_aspects` makes Arelle keep every
    aspect, ordered by local name with the namespace breaking a tie. The
    runner asks every worker for it (`ARELLE_REPAIRS`, so it is part of the
    cache key and is named in every result).
  - `packages/rwa-filer/tests/referee/test_runner.py` pins the repair and the
    spec that asks for it.
  - `packages/rwa-filer/tests/referee/test_real_arelle_repairs.py` runs the
    evaluator of a real Arelle (opt-in, `RWA_FILER_ARELLE_PYTHON`). It
    requires the repaired order to keep both `MCB` dimensions. It also
    requires stock Arelle still to drop one, so a release that fixes this
    fails the test and makes someone re-measure rather than leave a repair
    that no longer repairs anything.
  - The workflow now uploads each worker's result (`chunk*.json`: counts and
    the facts of each broken evaluation) and the instances it read.
  - The two sample oracles' `batching_artefact` notes now give the cause.
- **Verified red**:
  - On the unfixed worker, `test_real_arelle_repairs.py` failed with
    `AttributeError: ... has no attribute 'repair_order_aspects'`, and its stock
    probe kept one `MCB` dimension of two, on both 2.47.5 and 2.48.1.
  - The `irb-shapes` chunk holding the six rules was run under
    `PYTHONHASHSEED` 0 to 13. Unrepaired, `boe_b0746` came out `[22, 2]` under
    seeds 5 to 10 and 13 and `[22, 0]` under the rest, the same for each seed
    on a rerun. Repaired, all 297 rules of the chunk gave seed 0's counts under
    all 14 seeds.
  - The full `scripts/referee_differential.py --check --no-cache` failed on
    the four returns above without the repair. With it, all 33 golden returns
    agree on all 1,441 rules, with no count differences.
- **Not covered**: the EBA 3.0 sample's six C 06.02 existence rules
  (`e8707_e` to `e8712_e`) still give the same verdict as Arelle with half
  its count. That difference is parked too. It has not been run under several
  seeds, so whether it is this defect is not known.
- **Lesson**: an Arelle count that differs between two runs of the same rules
  is a defect to find, not a property of batching. Run it under two hash seeds
  before writing an explanation.

## 2026-12-15 — a forced build failed with a message that named no cell

A user of the `rwa-filer` dashboard reported that a return with blocking
findings could not be written with "Write it anyway" ticked, and that the error
did not say what had caused it. Their return was not available, so which of the
paths below they met is **not confirmed**. Reproduced on hand-made returns:

- A cell that takes one member of a list (an enumeration) and held anything
  else passed the structure check. The writer then refused it. A return with a
  broken rule reaches the writer only when the build is forced, so the refusal
  appeared only with the box ticked, as `'X' is not a member the taxonomy
  accepts here`, with no table, row or column.
- `~nosuchuser/out` under "Write to" answered a bare HTTP 500.
- A folder that is a file, a base name holding `/`, a read-only folder and a
  full disk each answered with the system's `[Errno N]` text.
- A structure finding stopped the build without the page naming the finding,
  while the form still offered a box that cannot override it.

**Escape class** — `no-gate-exists` for the first: nothing tied what the
structure check passes to what the writer can write, and every enumeration test
used a member that is on its list. `path-never-exercised` for the rest: the
dashboard's build tests wrote to a good folder under a good name every time.

**Gate change** — `packages/rwa-filer/tests/xbrl/test_writer_refusals.py` puts a
value that is not on the list in a cell of each of the 26 enumeration metrics
of the shipped PRA001 pack, open-row tables included, and requires an `STR006`
finding for each; it fails if fewer than all of the pack's enumeration metrics
are reached. The same file requires the structure check and the writer to give
one verdict on each kind of value, and each writer refusal to name its cell.
`packages/rwa-filer/tests/validate/test_structure.py` and
`packages/rwa-filer/tests/test_filing.py` hold the finding and the forced build.
`packages/rwa-filer/tests/dash/test_filing.py` and
`packages/rwa-filer/tests/dash/test_tasks.py` build into a file, under a file,
into a folder the system refuses, under an unknown user's home and under a base
name that is a path, and require each answer to say what stopped the build and
what to change.

**Verified red** — before the fixes:

- `uv run pytest packages/rwa-filer/tests/validate/test_structure.py -k enumeration`:
  4 failed, `assert [] == ['STR006']`.
- `uv run pytest packages/rwa-filer/tests/test_filing.py -k forced_build`:
  `UnwritableReturnError: 'Not a member' is not a member the taxonomy accepts here`.
- `uv run pytest packages/rwa-filer/tests/xbrl/test_writer_refusals.py`:
  `test_every_enumeration_cell_of_the_shipped_pack_is_checked_before_it_is_written`
  failed at `eba_met:ei555`, `assert [] == ['STR006']`.
- `uv run pytest packages/rwa-filer/tests/dash/test_filing.py packages/rwa-filer/tests/dash/test_tasks.py -n 4`:
  17 failed, 34 passed, among them `assert (400 == 200)` for the mistyped
  choice and `RuntimeError: Could not determine home directory.`

**Not covered**

- The agreement test covers enumeration values only. Two rows of an open-row
  table whose key is written once by its code and once as a qualified name are
  still passed by the structure check and refused by the writer. The refusal
  now names both cells.
- A qualified name in a namespace the taxonomy declares is written as given
  even when it is not on the cell's list. The lists come from the Bank's
  workbooks and a structure finding cannot be overridden, so the check flags
  only what cannot be written at all.
- `rwa-filer build` on the command line still ends in a traceback when the
  system refuses the write.

**Since** — a follow-up the same day changed what the override does, which two
of the items above lean on. *Write it anyway* and `--force` now write the file
despite a structure finding, leaving out and listing the cells the taxonomy
cannot express (`packages/rwa-filer/tests/test_filing.py`, "A return written
despite its structure findings", one broken return per kind of finding;
`packages/rwa-filer/tests/xbrl/test_writer_expressible.py`). Keys written two
ways are still passed by the structure check: in a forced file both cells are
left out and listed, and on a return the validation calls submittable the
writer still refuses them by name. "A structure finding cannot be overridden"
no longer holds; what the check flags is unchanged.

**Lesson** — graduated (ledger, 2026-12-15). A refusal that only the last step
of a build can raise is found by the one user who forces the build.

## 2026-12-12 — a mixed batch could reuse outdated Basel reporting evidence

**Escape class** — `path-never-exercised`. The index handled perimeter changes
for individual runs. The batch planner shared the default framework's signature
with every override. A CRR default hid a perimeter edit from Basel scopes and
a Basel default unnecessarily invalidated CRR results.

**Gate change** — `TestRunIndexReuse.test_mixed_batch_perimeter_change_invalidates_only_basel`
warms the real index under both defaults and edits only the perimeter. Only
the calculation worker is stubbed. The planner now fingerprints once per
effective framework before dispatch.

**Verified red** — `pytest tests/unit/api/test_batch.py -n0 -k mixed_batch_perimeter`
failed twice before the fix. Expected reuse was `[True, False]` for CRR and
Basel respectively. Actual reuse was `[True, True]` under CRR and
`[False, False]` under Basel.

## 2026-12-03 — provisions, guarantee transfers, seniority and reporting evidence

The test portfolios reproduced a duplicated provision and inconsistent reporting of the same guarantee. Some checks had used values derived from the same calculation, while four off-balance-sheet assertions were marked as expected failures. The calculate-to-return checks now start with one provision, a known guarantee, the instrument terms and the dated reporting evidence. They assert the Article 159 deduction, the Article 127 threshold on both sides of 20%, the Article 133 instrument class, the two published off-balance-sheet coordinates and the signed default count. Restoring a persisted run must also preserve its data-quality findings. [Measured examples](../plans/rwa-input-return-review-2026-12-03.md)

## 2026-12-04 — a guarantee took effect after the return date

**Escape class** — `test-shared-the-assumption`. The date tests focused on the change-clause transition and expected future contracts to protect a current CRR loan.

**Gate change** — `tests/conformance/test_pra001_complex_guarantees.py` checks a £1m export performance bond with £800k of Crown protection and a separately dated €200k bank guarantee. It moves the bank contract across the reporting date and checks OF07 substitution and RWEA, OF09 country totals and the excluded beneficiary. Annex II §§3.2 and 3.4.1 govern the reported cells. Article 213(1)(d) requires an enforceable contract at the reporting date.

**Verified red** — on `a712d815`, the next-day contract reduced RWEA to £23,200. The expected £60,000 is the retained £200,000 × 20% CCF × 150% borrower risk weight. The preceding-day and same-day controls passed at £23,200.

## 2026-12-01 — quarterly loan, FX, provision and group inputs (D01/D02/D06/D08)

**Escape class** — `path-never-exercised`. The golden ledgers supplied a balance, a unique FX quote, current provisions and an explicit lending-group feed.

**Gate change** — `tests/integration/test_reporting_intake_controls.py` prices an independently calculated EUR 1m institution loan in the file loaders and in memory. It removes or nulls principal, repeats or contradicts the quote, moves a provision across the reporting boundary, and removes the mandatory relationship feed. Valid zero principal and a header-only group table remain covered. A failed calculation cannot produce a filing package.

**Verified red** — on `9944ccb4`, `pytest tests/integration/test_reporting_intake_controls.py` produced 27 failures and 9 passes before the fixes. Missing principal still emitted a zero loan, duplicated quotes raised no DQ004, June's provision reduced March EAD from £880,000 to £780,000, and a missing group table still allowed calculation through each file loader.

## 2026-12-04 — foreign-currency A-IRB facility EAD

**Escape class** — `path-never-exercised`. The multicurrency case used supervisory conversion factors, while the flat facility with its own EAD was denominated in sterling.

**Gate change** — `tests/conformance/test_pra001_complex_airb_facilities.py` checks five EUR cases against sterling EAD, corporate RWEA and expected loss in OF08 and OF09. For a partially drawn facility Article 166D(3) permits the institution to “assign a single exposure value to each such facility”. Annex II §3.3.3.1 puts the off-balance difference in OF08.01 r0030 and in the separate c0120 table variant. The controls vary the FX rate, the drawn balance and whether the paragraph 5 floor binds.

**Verified red** — on `a712d815`, four controls failed. At £0.80/€, a €1,500 estimate with €1,200 drawn reported £2,460 total EAD, against £1,200 (£960 drawn and £240 off balance). A fully drawn €2,000 loan with a €2,500 estimate reported £1,600, against £2,000. The fully drawn floor control passed before the change.

## Related

- `.claude/LESSONS.md` — the working set of traps every agent reads before
  starting. Entries graduate out of it into executable checks.
- `scripts/arch_check.py` — the numbered architectural invariants. Each one is
  a lesson that graduated.
- `tests/acceptance/reporting/test_supervisory_validations.py` — the
  two-way-ratcheted register of published EBA/BoE rules; the estate's strongest
  oracle for reporting defects.

---

<!-- /postmortem appends entries below this line, newest last. -->

The first six entries were written together on 2026-08-09, from a review of the
validation estate rather than from six separate `/postmortem` runs. The first four
are the escapes this project had already established with evidence and never
recorded — the file having sat at zero entries while defects reached published
output is itself the first thing the review found. The last two came out of the
review itself, one of them a measured escape and one a defect in a gate that had
not yet shipped.

Their gate changes land in **the same change-set as this file**, not in an
earlier release, and each was still under adversarial review when its entry was
written. Every `Gate change` field therefore names the item that owns it; if a
review returns `revise`, that field and its `Verified red` are what must be
re-checked, and a red produced against a revised gate is not evidence for the
gate that shipped.

## 2026-12-01 — IRB grades, slotting, movement and geography in PRA001

The previous reporting fixtures exercised numbers on internal rows while the PRA001 filing omitted the entire grade, slotting and movement grids. Geography included slotted exposure in its parameter denominator.

| Review | Escape class | Gate change and observed failure before the fix |
|---|---|---|
| R03 | no-assertion-of-presence | `tests/unit/reporting/corep/test_pra_irb_returns.py` found zero OGR keys where three ordered identifiers were expected. It also checks the provider’s source grade and the serialized XBRL dimension. |
| R04 | test-shared-the-assumption | The same test module found the project-finance amounts in `open_key_not_a_member`. It checks the published type and row, overlapping preferential conditions, and the total. |
| R05 | no-gate-exists | The previous report had no dated movement input. The new flow regression could not import a bridge and the historic per-class return generated no PRA001 movement facts. It checks signed independent sources, the single grid and CCR exclusion. |
| R08 | test-shared-the-assumption | The mixed geographic fixture reported 4.678344% instead of 0.826389% PD, with slotting and missing-parameter exposure in the calculation. It now checks separate denominators for both geography sheets. |

The source-to-filing regression also checks £2m of eligible cash on an £8m Strong project loan. The source engine had retained gross EAD under slotting and both templates had hard-coded blank FCCM amounts. Article 166C(2) and the Credit Risk Mitigation Part, Appendix 1, Part Two give £6m EAD and £4.2m RWEA. The test verifies these amounts, the £2m signed deduction in both PRA grids and the treatment of an ineligible pledge. A separate registered £1m object-finance loan verifies that an Article 232 third-party deposit leaves both own-book pre-conversion grids at £1m while its £400k secured portion gives £720k of SA-equivalent RWEA.

The elected short-maturity book preserves its four original loans and adds an £8m Strong project loan with £2m eligible GBP cash. The fifth exposure contributes £6m EAD, £3m RWEA and zero expected loss. Its £2m exposure-value relief was also incorrectly published in OF08.01 c0180 on the total rows. The regression checks that those rows exclude FCCM collateral from the CRM-in-LGD block.

The period-source control now rejects a missing opening book and a flat balance with no movement ledger. The REST filing regression submits offsetting £200 movements through the dated request model. A separate 81-run census found that OF08.02 c0005 is a string in CRR and the numeric typed ordinal in Basel 3.1. The census now counts the numeric coordinate once; 263 of 339 column coordinates are live.

The period-change diagnostic uses the filing reconciliation’s absolute £0.01 tolerance. Before the fix a £0.00000000745 floating-point difference on the £48.16m CRM book incorrectly signalled a movement. The regression checks both signs, the unchanged reported stocks and the continuing requirement for a sourced period ledger.

## 2026-12-04 — a shared A-IRB line added its whole estimate to the drawn loan

**Escape class** — `path-never-exercised`. The existing filing-refusal case used an umbrella with multiple sublimits. A single limit available to two borrowers reached a different calculation path.

**Gate change** — `tests/conformance/test_pra001_complex_airb_facilities.py` exercises a £2,000 line shared by borrowers in GB and FR. FR has drawn £1,200. The whole-facility estimate is £1,500 and the Article 166D(5)(b) floor is £1,360. The source supplies no approved attribution of the £300 residual. The test requires CRM035 on the facility and refusal of public filing, including with both export overrides. With supervisory conversion and no estimate the same book reports £1,520 EAD in OF08 and OF09.

**Verified red** — on `a712d815`, the new shared-line test received no critical finding. The diagnostic exposure ledger added £1,200 and £1,500. The shared-line control passed. P2.117 tracks the model attribution needed to produce a return from the affected input.

## 2026-08-09 — Estate coverage is measured to four decimal places and gated on nothing

- **Defect**: The four C 07.00 off-balance-sheet defects recorded in
  `.claude/LESSONS.md` B5 reached published output because every golden portfolio
  was 100% drawn loans. No data ever flowed through the off-balance-sheet
  columns, so the four published rules that tie them out (`boe_b0471`, `v6364_m`,
  `v1659_m`, `v1661_m`) were never evaluated, and the supervisory gate — which
  fails open — was green throughout. The metric that measures exactly this
  condition was already computed and consulted by nothing. Measured over the
  current 16-run matrix: **12.85% template-cell liveness, 55,553 dead cells, 785
  never-evaluated rules**, and only **257** CRR / **289** Basel 3.1 published
  rules binding.
- **Rule**: Not a regulatory escape. The regulatory content at risk is whatever
  lives in the 55,553 dead cells, which is the point: an unlit cell has no
  direction and no magnitude until something lights it.
- **Origin**: `scripts/coverage_report.py` and `scripts/coverage_baseline.json`,
  merged with the independent validation system (2026-08-08). `--check` was
  written, documented as a ratchet, and never called — not by CI, not by
  `scripts/arch_check.py`, not by any test.
- **Escape class**: `gate-not-run`
- **What the fix does and does not cover — reachability, not correctness**: every
  ratcheted quantity here is **value-insensitive by construction**. Liveness
  counts cells that are *non-null*; "binding" counts a rule that reaches `PASS`
  *or* `FAIL`. So a defect that changes a **number** in a cell that stays
  populated cannot move any of these metrics at all — it moves them only if it
  happens to null a cell or make a rule unevaluable. The worked example is the
  dropped `+ airb_sl_excl` term in C 02.00 row 0340: a full supervisory run does
  not detect it either (8 passed with the defect live). **This gate makes blind
  spots visible; catching a wrong value in a reachable cell is the supervisory
  register's job, and the C 02.00 subtotal shows the register currently fails at
  that too.** Two escapes, two separate fixes — a reader who merges them will
  conclude the estate is better defended than it is.
- **Why every gate missed it**: the gate was not weak, absent or wrongly
  anchored — it was unwired. A ratchet that no runner invokes has exactly the
  same effect on a defect as no ratchet, while reading in the repository like
  coverage is under control.

  Be precise about what wiring it would have bought, because the obvious claim is
  false. `coverage_report.py` was added on 2026-08-08 (`2a1e200c`), and the
  off-balance-sheet portfolio that surfaced the original B5 C 07.00 defects was
  built on 2026-08-01 (`00b13b83`) — the ratchet did not exist when they escaped.
  More fundamentally, **a ratchet fails on movement**: a cell that was already dead
  moves nothing, so wiring this gate would not have caught either the original B5
  defects or their recurrence. What it prevents is the *next* one — a live cell
  going dead, or a binding rule un-binding — and what it makes visible is the
  standing blind spot's size. That is worth having, and it is not the same claim as
  "this would have caught B5".

  **And the same inertness rotted the baseline it ratchets against.**
  The figures banked until this batch (`251 / 277 / 1298 / 52817`) reproduce at
  **neither** matrix: re-measured on today's tree against the exact `RUNS` tuple of
  the commit that banked them (`13046bee`, recovered with `git show`), the same
  code yields `253 / 279 / 1300 / 52803`. Nothing had re-derived those numbers
  since they were written, so they had stopped describing the estate before the
  matrix moved at all — a stronger statement of the same escape than "the matrix
  grew". Nothing noticed, because the baseline recorded no field saying which
  matrix, or which tree, it was measured over. A stale baseline is the second
  failure mode of an unwired instrument, and the one that survives the wiring.

  Do not read the `dead_cells` rise (52,817 → 55,553) as lost coverage: **live
  cells rose 7,891 → 8,193**, against 63,746 declared, so the ceiling moved because
  the declared population grew. And do not reason from the metric families moving in
  opposite directions — they are independent, so a real cell-coverage loss alongside
  an unrelated rule-coverage gain would look identical. The live-cell count is the
  decisive evidence; the direction of `dead_cells` alone is not evidence of
  anything. That property is the subject of its own entry below — the two cell
  metrics are not floors.
- **Gate change**: in this change-set, from task 0.2 —
  `tests/contracts/test_coverage_ratchet.py` (three always-on structural tests,
  including `test_the_coverage_ratchet_is_invoked_by_ci`, which asserts the CI job
  still invokes the script so unwiring it again fails locally, plus one
  `@pytest.mark.slow` test that shells out to the real ~46s measurement) and the
  `coverage-ratchet` job in `.github/workflows/ci.yml` running
  `scripts/coverage_report.py --check`. Deliberately **not** in
  `scripts/arch_check.py` or `arch_metrics.json`: the measurement is ~46s warm and
  `arch_check` runs on every commit via the pre-commit hook, so this is a
  considered placement rather than an omission to file.

  The staleness limb closed too, in the same change-set from task 0.2b: the
  baseline is re-banked over the 16-run matrix at `257 / 289 / 1285 / 55553 / 785`
  and now carries a `provenance` block naming the runs it was measured over, so
  `--check` reports a **matrix change as INVALID rather than as a regression** and
  a baseline with no provenance is called out as predating the field. That is the
  structural fix, not a re-measurement: the failure was that the numbers could not
  say what they described. Reducing the blind spot itself remains task 1.4.
- **Verified red**: two — one attacking the wiring, one attacking the ratchet.

  The one that matches this escape class — the `coverage-ratchet` job removed from
  a scratch copy of `ci.yml`, which is precisely the state the estate was in:

  ```
  .github/workflows/ci.yml has no `coverage-ratchet` job. The coverage ratchet is
  implemented but unrun, which is how it spent its whole life before P5.21: a
  change can kill a live cell or un-bind a published rule with every gate still
  green (.claude/LESSONS.md B5). Restore the job.
  ```

  And the ratchet itself rejecting a regression — a measurement moved as a defect
  that kills one column would move it, against the banked figures:

  ```
  [REGRESSED] union_binding_rules_crr: 257 -> 256 (may not decrease)
  [REGRESSED] cells_live: 8193 -> 8181 (may not decrease)
  [REGRESSED] dead_cells: 55553 -> 55565 (may not increase)
  [REGRESSED] never_evaluated_rules: 785 -> 786 (may not increase)
  ```

  Both run without mutating the tree. Task 0.2 also drove the real test body
  through six perturbations — including a typo'd metric name, which would otherwise
  surface as a `KeyError` 46 seconds into CI — and ran the `slow` test for real to a
  genuine `1 failed in 46.66s`.

  **Live caveat, and it belongs in this field rather than a footnote: `--check`
  does not run at all as of this commit.** `cells_live` is in `_RATCHET_MIN` and is
  not in the banked baseline, so `_check_baseline` raises `KeyError: 'cells_live'`
  — which is the typo'd-metric-name failure mode arriving for real, from a metric
  addition rather than a typo. The invocation guard passes throughout, because it
  asserts that CI *invokes* the script, not that the script *works*. So the red
  above was produced against the baseline with `cells_live` banked at 8,193, which
  is the state task 0.2b is landing, not the state on disk. Until that lands the
  gate is wired and broken, and the honest reading of this entry is that its
  escape is closed and its replacement gate is not yet demonstrably running.

  **The invocation guard is weaker than its own red suggests, and saying so here
  is the point of the field.** Its verified red exercises only the form where the
  `--check` invocation is deleted outright. A skeptic defeated it **five** other
  ways, each leaving the guard green: `run:` commented out, `if: false`,
  `continue-on-error: true`, the step deleted with the command left behind in a
  comment, and the workflow's `on:` triggers removed. A hardening is landing in
  this batch. Separately, the metric choice has a defect of its own — an absolute
  `dead_cells` ceiling can reward coverage *loss*, since dropping a template
  removes dead cells; ratcheting `cells_live` instead is filed. An escape log that
  overstates a gate's strength commits the error it exists to record.
- **Lesson**: **partially graduated — B5 stays as prose.** The ledger's 2026-08-09
  row records B5 as `PARTIALLY GRADUATED … STILL OPEN, narrowed to three`: the
  cell-granular case (the C 08.01 r0253 shape), the row-granular case (C 08.04's
  single column is live while six of nine movement rows never carry a figure), and
  `never_evaluated_rules`, the supervisory-register half. The first of those is
  exactly what the paragraph above concedes these metrics cannot see. Since the
  ledger's convention is that graduated prose gets deleted, calling this "graduated"
  would invite destroying the two-leg fixture pattern that is currently the only
  form the cell-granular case has. Do not delete it.

## 2026-08-09 — A defect that empties a column leaves all five register ratchets green

- **Defect**: A supervisory rule whose operands are all null or zero evaluates
  to `VACUOUS`. The per-run summary counts `VACUOUS` separately from `PASS` and
  `NOT_EVALUATED` — and then nothing constrains it. So a change that empties a
  column flips its rules `PASS` → `VACUOUS`, the register's five ratchet tests
  stay green, and the estate's strongest reporting oracle reports success for a
  column it stopped checking.
- **Rule**: Not a regulatory escape. The exposure is every published EBA/BoE
  rule whose operands can be emptied — i.e. all of them.
- **Origin**: `tests/acceptance/reporting/test_supervisory_validations.py`. The
  summary was deliberately built to keep the four statuses apart
  (`test_the_summary_keeps_unevaluable_rules_apart_from_passes` asserts they are
  all reported and sum to the enforced population) — a correct and useful
  design, one step short of a gate.
- **Escape class**: `no-assertion-of-presence`
- **Why every gate missed it**: the register asserts that no *enforced* rule
  breaks, and vacuity is not breakage — it is the absence of an evaluation. The
  count was recorded and treated as informational, which means the number moved
  and no test cared. Note this is the neighbour of `path-never-exercised`, not
  an instance of it: the 2026-08-08 recurrence proved that class's prescribed fix
  (build the portfolio, register it in `RUNS`) is necessary and **not
  sufficient** — the portfolio *was* registered and the **cell** was dead. C
  08.01 r0253 held `0.00` in all six goldens, so the mandatory Tier 2 gate was
  structurally incapable of seeing a change to that column. Closing it took a
  two-leg fixture (a live cell that survives the change plus one that moves) and
  activated five previously-`VACUOUS` rules to `PASS`, including `boe_b0752_27`,
  the r0253 tie-out itself.

  **The same interlock is live right now on the FCSM path, which is what makes this
  worth reading twice.** The seven Art. 197 capital understatements in the last
  entry are *unreachable by the estate's only FCSM golden portfolio*
  (`reporting_funded_protection_portfolio.py`), because both of its pledges are
  CQS 1 — a CQS 1 security carries the obligor's own weight, so the defect cannot
  express itself there. And that portfolio is the one **deliberately withheld from
  `RUNS`**, having been registered against a config that silenced the very feature
  it exists to exercise (B5's third form). So the defect sits behind two
  independent layers of unreachability: a portfolio outside the register, and a
  fixture shape that would not show it even inside. Neither vacuity nor coverage
  can see that; only the oracle did.
- **Gate change**: in this change-set, from task 0.3 — a two-way vacuity ratchet
  in the same register, keyed on `(regime, rule_id)` and stored as
  `known_vacuous_rules` in
  `tests/expected_outputs/reporting/validation_known_breaks.json`:
  `test_no_rule_falls_to_vacuous_outside_the_baseline` (leg f) fails a rule that
  falls to vacuity outside the register, and
  `test_no_baseline_vacuous_rule_asserts_again_without_being_removed` (leg g)
  fails a register entry that starts asserting again, so the population can only
  shrink deliberately. Both drive extracted predicates
  (`_rules_newly_vacuous` / `_rules_no_longer_vacuous`) rather than inline
  logic. Baselined at **218** rules — 57 CRR / 161 Basel 3.1, 143 Error and 75
  Warning severity — each carrying a written reason.

  **It is not a per-run count.** The key matches `known_broken_rules` because a
  vacuous rule has no failing coordinate to key on, and the 85 rule ids shared
  across the two published extracts would otherwise collide. Membership is the
  **union over the sixteen runs**: a rule qualifies only if it reaches a verdict
  somewhere and never reaches `PASS` or `FAIL` anywhere. The per-run `VACUOUS`
  counts stay in the register's `summary` block, descriptive and unasserted — the
  ratchet does not read them. The consequence is worth knowing before relying on
  it: a defect that empties a column on one portfolio **while another portfolio
  still exercises the same rule does not move this population**, and that case
  belongs to the goldens. Leg (f) catches the rule that stops asserting anything
  *anywhere*, which is the case no other gate saw.
- **Verified red**: both legs, driven through the real test functions with a
  synthetic *measured set* against the real committed register — deliberately not
  a faked pipeline run. Leg (f), inserting `b31/boe_b0752_27` (the C 08.01 r0253
  tie-out, which passes on `irb-classes` today and is therefore absent from the
  register) as vacuity-only, with its real measured facts:

  ```
  1 published rule(s) now hold ONLY VACUOUSLY, 1 of them Error-severity. Every
  operand was null or exactly zero, so the rule asserts nothing about our figures
  while still reporting a green outcome:
    b31/boe_b0752_27  [ERROR] held vacuously on 3 coordinate(s) across 4 portfolio(s)
        rule: {t: OF08.01.01.01, r: 0070, c: 0253} = sum({t: OF08.02.01.01, c: 0253})
  This is how a defect that empties a column passes this gate (LESSONS B5,
  recurrence 2026-08-08). Find what emptied the cells.
  ```

  Leg (g), removing `b31/boe_b0958` (the OF 07.00 defaulted-exposure footing)
  from the measured set, reported the entry leaving the vacuity population and
  demanded the distinction that matters — banked activation versus a cell or run
  that went away, *"the estate got WORSE — fix that instead of deleting the
  entry"*. I independently exercised the same `_rules_newly_vacuous` predicate
  against the committed 218-entry register while writing this entry and saw it
  reject the same rule. Register regeneration is idempotent over the curated
  reasons; the suite is green at 8 tests.
- **Lesson**: second production-class recurrence of `.claude/LESSONS.md` B5, and
  the second time B5 has been fixed as prose. Its executable form is this ratchet
  plus the coverage ratchet in the entry above; B5's prose should retain only the
  two-leg fixture pattern, which neither ratchet can express. The recurrence case
  is now load-bearing rather than illustrative: `boe_b0752_27` passes on
  `irb-classes` and remains vacuous on `rich`, `crm-substitution` and `art199`, so
  that one registered run is the whole reason it sits outside the vacuity
  population — re-empty r0253 and leg (f) fires. Its 26 siblings
  (`boe_b0752_*`, `boe_b0814_*`, `boe_b0757`, all Error severity) are in the
  register with the B5 discharge precedent written on each entry, so the family is
  ratcheted rather than merely known.

## 2026-08-09 — The detection rate of the whole estate is unknown, and the instrument that measures it would have lied

- **Defect**: Two compounding things. (1) `scripts/defect_injection.py` — 22
  mutants, a data-driven gate ladder, reachability as a first-class verdict —
  has never been run as a campaign, so no scorecard exists and the estate's
  detection rate is unmeasured. The plan that commissioned it
  (`docs/plans/independent-validation-system.md:455`) says that before the harness
  existed nobody could say whether the rate was 40% or 90%; that sentence is still
  true, because building the instrument and reading it are different acts. (2) Every gate command in the ladder was hardcoded to spawn
  through `uv run`. On a runner without a usable `uv`, every gate fails to spawn,
  each failure scores as a *detection*, and the harness publishes a fictitious
  detection rate near 100%. **This is measured, not hypothetical**: on this
  project's own sandbox the default `uv run` path exits 2 with
  `Could not acquire lock … Read-only file system`, so `--ladder legacy` run here
  before the fix would have reported ~100% detection and zero escapes. The one
  number the harness exists to produce was the number it was most likely to get
  wrong.
- **Rule**: Not a regulatory escape.
- **Origin**: `scripts/defect_injection.py`, merged 2026-08-08 with the
  independent validation system.
- **Escape class**: `gate-not-run`, for the unrun campaign. Limb (2) is a defect
  *in* a gate rather than one that escaped a gate, and the taxonomy has no class
  for that; it is recorded here rather than given a class it does not fit. The
  general shape is worth naming: **a gate that can go red for a reason unrelated
  to the defect scores that red as success**, so any instrument whose signal is
  "something failed" needs to distinguish *failed* from *did not run*.
- **Why every gate missed it**: nothing consumes the scorecard, so its absence
  is invisible — there is no baseline to regress against and no CI job to go
  red. Limb (2) survived review because the ladder is declared in the form a
  developer types, and on a developer's machine `uv run` works; the failure mode
  only appears on a runner nobody had tried.
- **Gate change**: in this change-set, from the injection-harness runner
  override — `DEFECT_INJECTION_PYTHON` (`INTERPRETER_ENV_VAR`,
  `scripts/defect_injection.py:129`) retargets the ladder through a named
  interpreter via a single `resolve_command` chokepoint (`:152`) that every gate
  command and the baseline command pass through. A partially retargeted ladder is
  worse than an unretargeted one, so a command it cannot rewrite is a hard error
  rather than a silent pass-through. `preflight()` (`:189`) then imports
  `rwa_calc.engine.pipeline` — not bare `rwa_calc`, whose lazy `__init__` imports
  in ~150µs without touching polars — and raises `InterpreterUnusable`, exiting 2
  from `main()`, so a broken interpreter aborts the campaign instead of reddening
  every gate.

  **Owed when this entry was written, built 2026-11-23 (P5.47)**: at the time no
  test guarded any of this, so the guard was correct-by-inspection-and-one-manual-run,
  which is what this file exists to stop people calling a gate.
  `tests/contracts/test_defect_injection_spawn.py` is that gate now. It drives
  every spawn site (`preflight`, `run_gate`, `_prepare_gate_baselines`) over the
  whole `LADDER` through a recorder on `subprocess.run`. Unset, each argv must be
  byte-identical to its declaration. Set, each must be the override's rewrite,
  and a command that cannot be rewritten must be refused. `preflight()` must
  raise `InterpreterUnusable` on each of its four failure branches, on an
  interpreter killed by a signal (exit `-9`), and on an interpreter that imports
  `rwa_calc` but cannot import the engine's dependency stack. That last case is
  the `/usr/bin/python3` red below. It is built with `-S` and an explicit
  `PYTHONPATH` naming `src`, so a probe weakened to bare `import rwa_calc`
  passes it and the test goes red. The non-zero-exit branch is
  driven by the failure measured here: `error: Could not acquire lock: Read-only
  file system` on stderr, then exit 2. The abort must quote that error. `main()`
  must return exactly 2 before the baseline digest, any gate baseline, any mutant
  or the scorecard write. That is checked three ways: with the override naming a
  missing interpreter; with the override unset and `uv` unfindable; and with the
  override unset and a `uv` stub on `PATH` that fails as `uv` did here. The last
  is the measured failure on the default path: the harness started from the
  venv's Python with no override, and the inner `uv` failing on its lock. Each
  runs under every ladder, with `--mutants` naming one mutant, and with
  `--resume`. Of the three `main()` cases, only that one goes red under two
  changes: a refusal of non-zero exits made conditional on the override being
  set, and one that tolerates "lock" in stderr. The first turns nothing else in
  the file red. A pre-flight, or a `return 2`, made conditional on the override
  fails both unset cases. Twenty-nine isolating mutations of
  `scripts/defect_injection.py` each turned it red. Each was applied to a scratch
  copy whose `__file__` was checked. Three of them were partial retargets,
  leaving only the gates, only the `baseline_cmd` or only the pytest gates on
  `uv`. Among those that weakened the pre-flight were probing bare
  `import rwa_calc`, probing `pass`, accepting exit 2, accepting a negative
  (signal) exit, refusing a non-zero exit only when the override is set,
  tolerating a non-zero exit whose stderr mentions "lock", and skipping the
  pre-flight when `--mutants` or `--resume` is given.

  **Still open, for a new plan item**: the tests cover the two spawn failures, not
  a gate that is red on the clean tree for a reason of its own while the
  interpreter starts and imports the engine. A second instance, measured in
  review: an override interpreter that imports the engine but has no `pytest`
  passes the pre-flight and turns every pytest gate red. With `DEFECT_INJECTION_PYTHON` set on a runner with no
  `uv`, the pre-flight passes, but the `contracts` rung is red on the clean tree
  because `tests/contracts/test_wheel_install_gate.py` requires `uv` on `PATH`.
  `main()` never runs a gate on the unmutated tree and the controls are judged on
  the in-process probe, so every mutant that gets past the rungs below it
  (`arch_check` and `unit` on the legacy ladder) is scored `DETECTED` at tier
  4. That is the same fabricated score by a path the pre-flight cannot see. The
  graduation target is a clean-tree run of every ladder gate before any mutant,
  aborting non-zero with nothing scored unless each is green.
- **Verified red**: the pre-flight aborting a real campaign invocation
  (`--ladder fast --mutants control-reachable-output-floor-schedule`) with
  `DEFECT_INJECTION_PYTHON=/nonexistent/python`, exit code 2, before the baseline
  digest capture and before any mutant was applied:

  ```
  SPAWN PRE-FLIGHT FAILED — CAMPAIGN ABORTED, NOTHING SCORED
    command   /nonexistent/python -c import rwa_calc.engine.pipeline
    reason    the executable does not exist ([Errno 2] No such file or directory: '/nonexistent/python')
  ```

  Two further reds from the same guard: `/usr/bin/python3` spawns but cannot
  import (`reason  it exited 1`, with the `ModuleNotFoundError` quoted), and **the
  default `uv run` path in this sandbox** gives `reason  it exited 2` with
  `Could not acquire lock … Read-only file system` — the escape this guard actually
  closes. Separately, I exercised `resolve_command` in-process and saw it refuse
  both shapes it cannot rewrite (a command not beginning `uv run`, and
  `uv run watchfire check`) rather than passing them through, which is the
  silent-partial-retarget failure mode.

  **The campaign itself is still unrun, and no scorecard exists.** Only
  `--reachability-only` probes have run, which execute no gates; their two outputs
  were written under `tmp/dij/` and deleted by another agent's `rm -rf tmp`, and a
  third run died in `out.write_text` because `main()` never creates `--out`'s
  parent directory. The default output path is `scripts/defect_scorecard.json`,
  which is gitignored. **Anyone quoting a detection rate for this workstream today
  is quoting a number that does not exist.** Filed as task 0.1, with the nightly
  campaign and a detection-rate ratchet as task S.3.

  **Closed for the runner override; the reachability probe is a separate instrument
  and it is open.** A 22-mutant probe run (1,164s) produced **four mismatches out of
  22, including the deliberate UNREACHABLE control moving output** — so the probe
  currently reports reachable for a mutant chosen to be unreachable, which would
  corrupt the denominator of any detection rate it is used to compute
  (`UNREACHABLE` mutants are excluded from numerator and denominator both). Task
  0.1a. A third defect, task 0.1b, has the harness rewriting mutation targets with
  CRLF line endings. Splitting the claim matters here: two of the three instrument
  defects in this entry are still live, and only the spawn path is demonstrably
  fixed.
- **Lesson**: this is the second of these four entries whose class is
  `gate-not-run` for the same underlying reason — the estate's habit is to build
  the measurement and stop before wiring it. That is a pattern rather than two
  slips, and the coverage ratchet's `test_the_coverage_ratchet_is_invoked_by_ci`
  is the shape of its fix: an instrument ships with a test that it is invoked.

## 2026-08-09 — Eleven wrong numbers found by the oracle and parked as accepted disagreements, eight of them understating capital

- **Defect**: `KNOWN_DISAGREEMENTS` in `tests/oracle/test_oracle.py` holds **11
  entries, all `xfail(strict=True)` rather than fixed, and eight of them understate
  capital.** Seven of the eight were added *inside this batch* by the CRM oracle
  (`7c454be1`), which is the fact this entry is really about: the register grew
  **4 → 11 in a matter of hours** with nothing constraining its size.
  - **`ORC-280` — the largest.** Art. 197 collateral eligibility is never applied
    on the Art. 222 Financial Collateral Simple Method path. At full cover on a
    CQS 5 sovereign security the oracle gives 1,500,000 against the engine's
    1,000,000 — an **understatement of 33.3%**, the whole exposure moving from the
    obligor's 150% to the security's own Art. 114(2) 100%.
  - **`ORC-257`, `ORC-258`, `ORC-275`, `ORC-278`, `ORC-279`, `ORC-281`** — the same
    defect at 30% cover, each **understating 10.0%** (1,500,000 against 1,350,000),
    across Art. 197(1)(b) rated and unrated sovereigns, Art. 197(1)(d) rated and
    unrated corporates, Art. 197(1)(f) equity, and the Art. 218 credit-linked note
    on which the engine raises `CRM019` and then recognises the pledge anyway. The
    family's own reason text is unambiguous: *"DIRECTION IS UNIFORMLY
    ANTI-CONSERVATIVE OR NEUTRAL, never conservative."* Mechanism:
    `engine/crm/processor.py` runs `compute_fcsm_columns` at Step 3.8, **before**
    `apply_haircuts` at Step 4 — and `apply_haircuts` is the only place the engine
    overrides a firm-supplied eligibility attestation, so the Simple Method
    recognises collateral the Comprehensive Method rejects. `ORC-282`, the
    Comprehensive-Method control, passes, which localises it to the one method.
  - **`ORC-109`** — CRR Art. 121(1) Table 5 not applied to the institution class:
    at CQS 6 the engine returned 100% against a required 150%, an understatement by
    a third, with `ORC-105` (CQS 1) and `ORC-020` (CQS 2) as the conservative limbs
    of the same unwired ladder. **This family is being discharged as this entry is
    written** — P1.316 has wired `cp_sovereign_cqs` through Table 5 under task S.2,
    so all three leave the register. It is recorded here because it was parked for
    a day with a known capital shortfall in it, not because it is still open.
  - **`ORC-142`** — PS1/26 Art. 154(4A)(b) limb (iii): the 10% IRB mortgage RWEA
    floor applied to residential property outside the UK (oracle 0.00, engine
    373,345.27). Conservative in direction, and **unrepresentable** rather than
    mis-gated: no module under `engine/irb/` reads any obligor or property country
    column, so no input could switch it off. Rescoped under task #21 — the fix
    needs a `property_country_code` carrier, *not* the obligor-country gate the
    original framing implied.

  **The count in this paragraph is a snapshot, and that is the point.** It was 4
  when the entry was drafted, 11 when it was corrected, and lower again by the time
  P1.316 lands. A register whose size is recorded in prose is stale the moment the
  register moves, which is exactly why the fix is a ratchet and not a sentence.
- **Rule**: CRR Art. 197(1)(b)/(d)/(f), Art. 198(1)(a), Art. 218, Art. 222,
  Art. 114(2); CRR Art. 121(1) Table 5 and Art. 121(2); PS1/26 Art. 121(6),
  Art. 154(4A)(b), Art. 163(1)(b)-(c).
- **Origin**: found 2026-08-08 by the independent oracle, on merge of the
  validation estate. The engine defects themselves predate it.
- **Escape class**: `caught-and-parked` — the eighth class, added with this entry.
  The case for a new class is **not** that the existing labels read wrong
  narratively; this file's own discriminator is that *the class determines the fix*,
  and `no-gate-exists` → "create the gate" would in fact produce the register
  ratchet named below. A class added to fit one datum is fitted, not derived. It
  earns its place on two other grounds. First, **the shape recurs across at least
  four parallel registers in this repository** — `KNOWN_DISAGREEMENTS`,
  `classification_table.toml`'s `[[known_disagreement]]` D1-D7, `known_broken_rules`
  and `known_vacuous_rules` — plus strict xfails and plan bullets, so it is a
  standing structural feature rather than one incident. Second, **its fix targets
  the register rather than a detector**, which none of the other seven prescribe:
  every one of them ends in something that *looks at the output*, and this one ends
  in something that looks at the list of things we have agreed to tolerate. The
  4 → 11 growth inside hours of the class being coined is the class earning its keep.
- **Why every gate missed it**: no gate missed it. `strict=True` is real discipline
  in one direction — it prevents a silent *fix*, because an entry that starts
  agreeing becomes an XPASS and a hard failure — and none at all in the other.
  `KNOWN_DISAGREEMENTS` has no size ratchet, no owning bullet per entry and no
  expiry, so seven new capital understatements were added in one batch and every
  gate stayed green. The register was built to make findings triageable and became
  the place they are stored.
- **Gate change**: **filed as task #28 while this entry was being corrected** — a
  two-way ratchet on the size of `KNOWN_DISAGREEMENTS` plus a requirement that each
  entry names an owning plan bullet. The 4 → 11 growth is what moved it from a
  nice-to-have to the urgent item: the entry described a mechanism, and the
  mechanism then fired. Code fixes tracked separately: the Art. 121 family under
  **P1.316** (landing now, task S.2, which must delete all three entries in the same
  change), the FCSM family needing the Art. 197 gate factored out of
  `apply_haircuts` so it applies to the Simple Method input as well — explicitly
  **not** a step reorder, since Step 3.8 must precede the Comprehensive computation
  that IRB LGD still needs — and `ORC-142` under task #21.
- **Verified red**: n/a for detection — the disagreements are red today, by design,
  as strict xfails. **NOT VERIFIED** for the disposition ratchet, which does not
  exist yet. By this file's closing rule the escape therefore remains open, which is
  the correct state to record: what exists today is the detection, not the
  correction.
- **Lesson**: candidate for `.claude/LESSONS.md` — *a strict xfail is a decision
  to ship the wrong number; it needs an owner and a date, not just a reason.*
  Filed with the team lead rather than added here, since this file does not own
  that one.

## 2026-08-09 — The register does not notice a term dropped from a C 02.00 subtotal

- **Defect**: `reporting/corep/c02.py` builds C 02.00 row 0340 (A-IRB corporate)
  as `airb_corp + airb_sl_excl`. With `+ airb_sl_excl` removed — the A-IRB
  specialised-lending contribution silently leaving the row — a **full run of the
  supervisory validation suite reported `8 passed`**. The mutation was live in the
  tree while that run happened. Direction: the term is only ever added, so
  dropping it **understates** the reported A-IRB corporate figure, and its RWEA
  goes missing from the class breakdown while the approach total still counts it —
  `.claude/LESSONS.md` B6's shape, arrived at through a dropped term rather than a
  re-key.
- **Rule**: COREP C 02.00 row 0340 composition. Ten published rules name that
  cell; the two that bear on it are `v0211_m` (ERROR, footing identity
  `{r0310} = {r0320} + … + {r0410}`) and `v4252_i` (ERROR, cross-template identity
  `{C 02.00, r0340, c0010} == {C 08.01.a, r0010, c0260, s0007}`).
- **Origin**: the mutation was transient, injected during task 0.3's work. The
  *escape* is the register's inability to see it, which is a standing property of
  the estate.
- **Escape class**: `gate-not-run`. The catching gate is not missing — **this
  repository ships it**. `v0211_m` is a live ERROR-severity footing identity in
  `src/rwa_calc/reporting/validations/rules/crr-eba-v3.0-credit-risk.json`, and it
  is never evaluated. That is the class's definition exactly, and it is why
  `no-gate-exists` would be the wrong label: the fix is to make an existing rule
  run, not to invent a check.
- **Why every gate missed it**: `v0211_m` is one of **four live ERROR rules** on the
  C 02.00 hierarchy that are never evaluated anywhere — `v0204_m`, `v0207_m`,
  `v0210_m`, `v0211_m`; the fifth rule in that family, `v0205_m`, is **WARNING**
  severity, and `v0207_m` **does** evaluate, so "none of them runs" is false and the
  split is the evidence. The mechanism is **not** that C 02.00 sits outside the
  machinery: the recorded reason is `{'row_not_emitted': 8}`, so C 02.00 *is* in the
  cellspec executor and the **rows the rules name are not emitted**. `v0210_m` needs
  r0250-0300 and `v0211_m` needs r0310-0410, which the repo does not emit;
  `v0207_m` needs r0060-0211, which it does — hence one evaluates and the others do
  not. That mechanism is already written verbatim in plan item **P1.318**, uncited
  until now. Two consequences worth stating plainly:

  - **The estate ships the rule that detects its own headline own-funds defect and
    never runs it.** `v0204_m` asserts
    `{r0010} = {r0040} + {r0490} + {r0520} + {r0590} + {r0630} + {r0640} + {r0680} + {r0690}`,
    which on a credit-only book forces `r0040 == r0010`; our `r0040` is
    `r0010 / 12.5`. `v0210_m` gives `r0250` five children, so r0250 is a parent
    where the engine puts the institutions leaf — the row-axis shift of task #17,
    detected by a rule we already own.
  - The second candidate mechanism is real but secondary: `v4252_i`, the only
    cell-level tie-out of r0340 (`== {C 08.01.a, r0010, c0260, s0007}`), carries
    `if_value_missing: do not run rule`, so a missing sheet silently removes it.
    Fail-open by the publisher's own semantics, on top of a rule set that is not
    being evaluated anyway.

  What is *not* the explanation: the path is exercised. The cell is populated and
  C 02.00 is emitted on every portfolio. And the coverage ratchet cannot see the
  *value* defect — its metrics are value-insensitive (first entry) — but it can see
  precisely this: an ERROR rule that never runs is one of the **785
  `never_evaluated_rules`** that entry counts and that nothing gated. These five
  are concrete instances of that aggregate, which is what an aggregate is for.
- **Gate change**: **deferred and filed** — task #16 for this data point (it feeds
  step 0.1's scorecard), task #17 for the row-axis shift, task #19 for the four
  unevaluated ERROR rules. Making `v0204_m`/`v0210_m`/`v0211_m` evaluate is the
  fix that catches the row shift and the subtotal composition together, but it is
  **not cheap**: emitting the rows those rules address is plan item **P1.318**,
  **Effort: L, single-stream**, moving 10 golden frames plus the validation
  baseline. I said "cheapest of the three" in an earlier draft and that was wrong.
  Independent re-derivation of C 02.00's class rows in `tests/conformance/` remains
  the second layer.
- **Verified red**: **inverted — the gate was observed not firing**, which is the
  strongest evidence in this file. A full supervisory run with the mutation live
  reported `8 passed`. That is a measured negative result rather than an inference
  from reading the rules: whatever the register checks, it does not check this.
- **Lesson**: this is the estate's first `ESCAPED` verdict, and it arrived free as
  a side effect of another item — before the injection campaign built to produce
  such verdicts has run even once (tasks 0.1 / 0.1a). Logged in the same run and
  deliberately not chased: `C 02.00: row 0300 (14,625,069.66) exceeds its class
  breakdown (21,574.13)` — a headline own-funds row exceeding the sum of its own
  class rows, a live B6 condition that the estate emits as a log line and nothing
  fails on.

## 2026-08-09 — A ratchet that can be satisfied by deleting the coverage it measures

- **Defect**: two of the coverage ratchet's five metrics are not floors.
  `template_cell_liveness_bp` is a **ratio whose denominator shrinks with its
  numerator**, and `dead_cells` is an absolute count of the complement
  (`declared − live`). Analytically, dropping N declared cells of which K are live
  passes **both** ratchets whenever `K/N ≤ 0.1285` — so deleting any region less
  live than the estate's own average *improves* both numbers. Measured: dropping
  `b31/rich` loses **689 live cells** while `template_cell_liveness_bp` improves
  1285 → 1374 and `dead_cells` improves 55,553 → 47,123. Across 16 leave-one-out
  runs the two cell metrics never caught anything on their own, and on 4 of 16
  they registered an improvement while real liveness fell; every genuine red came
  from a binding-rule fall or a `never_evaluated` rise. "Cell liveness may not
  FALL" is therefore not a coverage floor, and the CI comment and the script's
  docstrings say that it is.
- **Rule**: Not a regulatory escape.
- **Origin**: `scripts/coverage_report.py`, `_RATCHET_MIN` / `_RATCHET_MAX` — in
  this change-set. The gate had **not shipped**.
- **Escape class**: **none of the eight, and it should not be forced.** Every
  class presumes a defect that reached production; this one was caught by
  adversarial review of a gate *before* it landed, and its subject is the gate
  rather than the engine. It is recorded here because this file's question — which
  gate should have caught this — has a real answer worth keeping (adversarial
  review of a new gate's metric algebra, which is what did catch it), and because
  anyone tracing the coverage ratchet's history needs to find it. If entries of
  this shape recur, `gate-unfit` is the name to give them; one instance is not a
  taxonomy.
- **Why nothing else would have caught it**: the metric algebra is invisible to
  tests. Every structural test of the ratchet — including task 0.2's six
  perturbations — checks that a *declared regression* is rejected, which these
  metrics do correctly. None asks whether the quantity being ratcheted is the
  quantity that matters. Only leave-one-out measurement over the real matrix
  exposes it, and nothing in the estate does that automatically.
- **Gate change**: in this change-set, from task 0.2b, and **half-landed as of this
  commit** — `cells_live` is in `_RATCHET_MIN` in the code and is **not** in the
  banked baseline, so `--check` currently raises `KeyError: 'cells_live'` rather
  than gating. The floor value is 8,193; banking it is what completes this, and
  until then the gate this entry describes is broken rather than working. It is
  already computed as `payload["cells"]["live"]`, it fell in 15 of the 16 deletions
  and in both config-silencing variants, and it never rose on a loss. Filed
  separately:
  `never_evaluated_error_severity_{crr,b31}` (175 / 195) is computed and
  unratcheted, so swapping one ERROR-severity never-evaluated rule in for one INFO
  out is invisible to the flat total — while the script's own docstring calls an
  ERROR rule that never runs anywhere the worst case in the estate.
- **Verified red**: the leave-one-out measurement is itself the red, and it is red
  in the diagnostic direction — the two metrics **passed while coverage fell**, on
  4 of 16 deletions. `cells_live` was then checked against the same 16 deletions
  before being adopted and fell in 15; the one deletion it did not catch is a
  residual the follow-up should name rather than leave implied.
- **Lesson**: the executable form is the `cells_live` floor itself. The
  transferable rule — *ratchet the quantity you care about, not a ratio of it and
  not its complement* — is offered to the operator as a `.claude/LESSONS.md`
  entry, since a ratio-shaped ratchet reads as a floor to every reviewer who does
  not do the algebra.

## 2026-08-11 — The release script's test run happens before the mutation it should catch

- **Defect**: `scripts/deploy.py` bumped the package version and regenerated two
  of the four generated artifacts. Three targets embed the version in their own
  output — `docs/data-model/regulatory-tables.md`
  (`generate_regulatory_tables.py:811`), `docs/development/confidence-matrix.md`
  and `tests/contracts/data/confidence_snapshot.json`
  (`generate_confidence_matrix.py:525,747`) — so **the bump alone was sufficient
  to make all three stale**, with no other change in the tree. v0.3.25 was
  committed and tagged in that state; CI on the release commit failed
  `test_regulatory_tables_page_is_fresh` and `test_confidence_matrix_is_fresh`.
  A second, latent instance rode along: `generate_citation_matrix.py` writes
  `tests/contracts/data/citation_snapshot.json`, which `GIT_STAGE_FILES` never
  staged — the same defect, one release away from firing.
- **Rule**: Not a regulatory escape.
- **Origin**: `scripts/deploy.py::build_release` / `GIT_STAGE_FILES`, standing
  since the generated pages acquired their version stamps. Every prior release
  had the same hole; it only became visible when a freshness contract test
  covered the stamped targets.
- **Escape class**: `gate-not-run`, with a twist worth recording. A catching gate
  existed and was in fine health: both freshness contract tests ship, run in the
  default suite, and pass. `deploy.py` runs the suite as step one and bumps the
  version as step two, so the gate measured a tree in which the defect **did not
  yet exist**. The class table prescribes "move the gate earlier"; here the
  correct move is the opposite, **later** — after the mutation. The class is
  about a gate that ran at the wrong point, and *earlier* is simply the common
  case, not the definition. If this shape recurs, the prescription column should
  read "move the gate to the other side of the mutation".
- **Why every gate missed it**: ordering, and nothing else. Local `pytest`
  passed (measured pre-bump). The pre-commit gate passed (same reason). CI was
  the only gate positioned after the mutation, and CI is the last one — by the
  time it spoke, the version commit and the annotated tag existed, and the tag
  had been pushed. Note what this rules out: it is *not* that the freshness tests
  are weak or that a path went unexercised. They are strong and they ran. A gate's
  **position in the sequence** is part of its specification, and nothing in this
  estate had ever stated the position of these two.
- **Gate change**: `scripts/deploy.py::build_release` now runs both
  version-stamped generators after the bump, and `GIT_STAGE_FILES` carries their
  three targets plus `citation_snapshot.json`. That fixes the instance. The
  *category* is closed by `tests/contracts/test_release_regeneration.py`, which
  discovers version-stamped generators by inspection — any `scripts/generate_*.py`
  reading `pyproject.toml`'s version — and fails when one is not invoked by
  `deploy.py`. Discovery is deliberately not a hand-maintained list, because a
  hand-maintained list is exactly what was wrong. Its companion test asserts the
  sweep is non-empty, so a drifted heuristic fails loudly instead of passing
  vacuously.
- **Verified red**: run against the real pre-fix `deploy.py` at `6f513697`:

  ```
  RED against pre-fix deploy.py (6f513697).
  Not regenerated by the release script:
    - generate_confidence_matrix.py
    - generate_regulatory_tables.py
  ```

  Green against the shipped `deploy.py` (`2 passed`). The red is produced from
  the actual defective commit, not a reconstruction of it.
- **Lesson**: *a gate that runs before the step it protects has not run.* The
  release script's ordering — test, then mutate, then commit — reads as
  conscientious and is precisely backwards for anything the mutation itself can
  break. Worth a `.claude/LESSONS.md` entry in the operator's judgement, because
  the shape generalises past releases: any sequence that validates and then
  transforms has this hole.

## 2026-08-11 — A wheel outgrew the pinned uploader, and no gate in the release flow could see it

- **Defect**: publishing v0.3.25 to PyPI failed with

  ```
  Checking dist/rwa_calc-0.3.25-py3-none-any.whl: ERROR
  InvalidDistribution: Invalid distribution metadata:
  '2.5' is not a valid metadata version
  ```

  `uv build` resolves the build backend fresh on every run, and the current
  backend emits `Metadata-Version: 2.5`. `.github/workflows/publish.yml` pinned
  `pypa/gh-action-pypi-publish` at `cef22109…` (v1.14.0), whose vendored Twine 6
  predates 2.5 and refuses it. **Nothing in this repository changed**: v0.3.24
  published on 5 August and v0.3.25 did not, because one of the two components
  moved on its own.
- **Rule**: Not a regulatory escape.
- **Origin**: standing since the action was pinned. The pin is correct practice —
  it is the reason the failure was a clean refusal rather than a supply-chain
  surprise — but pinning one side of a two-sided compatibility relation converts
  "we are current" into "we are frozen against a moving target".
- **Escape class**: `no-gate-exists`. Nothing anywhere — locally, in the
  pre-commit gate, in CI, or in `deploy.py` — inspected a built distribution.
  `uv build` was run for its exit code alone, and its exit code is 0 for a
  perfectly well-formed wheel that this particular uploader happens to reject.
- **Why every gate missed it**: the whole estate tests *the source tree*, and
  this defect does not exist in the source tree. It exists only in the artifact,
  and only in relation to a version pinned in a YAML file that no test reads.
  Note in particular that **`twine check` alone would not have caught it**: any
  Twine new enough to install today accepts 2.5 happily, so a local `twine check`
  is green on precisely the wheel that fails. The failure is not "malformed
  distribution", it is "distribution newer than the pinned publisher" — a skew
  between two versions, visible only when both are read together. A gate built on
  the obvious reading of this incident would not have caught this incident.
- **Gate change**: `scripts/check_distribution.py` — reads `Metadata-Version`
  from every built wheel and sdist, reads the pinned publisher version out of
  `publish.yml`, and fails when the former outruns what the latter accepts
  (`PUBLISHER_METADATA_SUPPORT`). Invoked from `deploy.py::build_release` and
  from the CI `build` job, with `uvx twine check dist/*` alongside it in CI for
  the malformed-distribution class it *does* cover. `tests/contracts/test_distribution_gate.py`
  covers the checker and asserts both call sites still exist — this project has
  shipped an inert ratchet before, and a script nothing calls reports success
  forever. An empty `dist/` is a failure, not a pass.
- **Verified red**: the shipped gate, via
  `check_distributions(dist_dir, workflow)` — the gate exposes no path-typed CLI
  argument, so a reproduction calls the function, exactly as the contract tests
  do — against the real v0.3.25 artifacts with the pre-fix pin from `451e97db`:

  ```
  Built distributions declare core metadata newer than the pinned publisher accepts.
    - rwa_calc-0.3.25-py3-none-any.whl declares Metadata-Version 2.5
    - rwa_calc-0.3.25.tar.gz declares Metadata-Version 2.5
    pypa/gh-action-pypi-publish is pinned at v1.14.0, which accepts up to Metadata-Version 2.4
  ```

  Exit 1. Green (exit 0) against the shipped v1.14.2 pin. Both the artifacts and
  the pin are the genuine article, so this reproduces the escape rather than
  modelling it. The disarm case was checked too: replacing the `deploy.py` call
  site fails `test_gate_is_actually_invoked`.
- **Note — the gate's own first version failed the quality gate**: it took
  `--dist-dir` / `--workflow` as `type=Path` CLI arguments, which SonarCloud
  flagged as `pythonsecurity:S8707` (MAJOR), taking `new_security_rating` to C
  against a required A. That is the third instance of this rule here, after
  `injection_ratchet.py` and `coverage_report.py`'s `bank()`. The remedy is
  already settled and is **not** a containment guard: commit `a5d34c0d` records
  two successive attempts at resolve-then-contain that left the finding in place.
  Both path arguments were therefore removed rather than sanitised, and
  `test_gate_exposes_no_path_typed_cli_argument` now asserts that no `type=Path`
  argument returns.

  Three instances of one rule, each fixed the same way, is a lesson that has
  proven it cannot survive as prose, so it was **graduated to `arch_check.py`
  check 19**: no `type=Path` argparse argument anywhere in `scripts/`. Verified
  red by restoring this script's own pre-fix body from `d4fdcee6` — the exact
  code SonarCloud rejected — which the check names argument by argument:

  ```
  scripts/check_distribution.py: add_argument(--dist-dir) uses type=Path...
  scripts/check_distribution.py: add_argument(--workflow) uses type=Path...
  arch_check exit=1
  ```

  Exit 0 once restored. **Running it for the first time found nine further
  instances that no one had counted** — `coverage_report.py --out`,
  `defect_injection.py --out`, five in `impact_report.py`, two in
  `parity_gate.py`. They ship as a **shrink-only** `CLI_PATH_ARG_ALLOWLIST`
  rather than being fixed here, because draining them means touching four
  scripts and their workflow call sites; filed as task #36. Two things are worth
  recording about that number. It is more than double the instances anyone knew
  about, which is the usual result of converting prose into a check. And
  `coverage_report.py` is on the list *despite* commit `89bf0323` having already
  fixed this rule in that same file — the earlier pass removed `bank()`'s
  `baseline_path` and left `--out` untouched, which is precisely what
  per-instance fixing looks like from the outside: a file that has been "fixed"
  and still carries the defect.
- **Lesson**: *pinning one side of a compatibility relation makes the other side
  a moving target, and the skew is nobody's regression.* Neither component was
  wrong; both were doing their job. The general form — when you freeze one of two
  things that must agree, something has to assert they still agree — is the part
  worth carrying, and it applies to every pinned tool in this repo, not just the
  uploader.

## 2026-08-12 — The input contract was written, unit-tested, and connected to nothing

- **Defect**: 10 of the 14 public validators in `src/rwa_calc/contracts/validation.py`
  — **402 lines**, every one of them carrying green unit tests — could not be
  reached from any production path under `src/`. `validate_pd_range`,
  `validate_lgd_range`, `validate_ccf_modelled`, `validate_non_negative_amounts`,
  `validate_schema`, `validate_schema_to_errors`, `validate_required_columns`,
  `validate_raw_data_bundle`, `validate_resolved_hierarchy_bundle`, and
  `validate_aggregated_bundle` — the last of which is the **output**-bounds guard
  (RW > 1250%, RW < 0, RWA < 0, null EAD) that would have run on every result the
  engine has ever produced. 48 unit tests pass over that code in 2.7 seconds,
  testing logic that never runs on customer data.

  The consequence is measured, not inferred. On CRR, £1m senior corporate, F-IRB:
  a risk feed sending `PD = 1.5` to mean "1.5%" returns RWA **£603.67** against a
  correct £1,119,286.69 — an understatement of **99.9461%**, a £1,118,683 capital
  shortfall on every £1m of exposure, with no exception, no null and no
  `CalculationError`. `LGD = -0.2` returns £0.00. `Maturity = -3` years returns
  £776,750.85. `CQS = 0`, `7` or `99` on a corporate returns RW 100%, which moves
  capital in **both** directions — 100% against a true 20% at CQS 1, and 100%
  against 150% at CQS 6 on an institution. Every one of those is a number a
  reviewer would accept.
- **Rule**: Not a single regulatory article — the exposure is the input domain of
  every article the engine implements. The output-bounds limb is the closest to a
  named rule: RW is capped at 1250% (CRR Art. 92 / PS1/26), and
  `validate_aggregated_bundle` is the only thing in the estate that would have
  said so.
- **Origin**: `src/rwa_calc/contracts/validation.py`. The escape is old and was
  **already documented**: `docs/plans/engine-defensiveness-boundary-hardening.md`,
  written 2026-05-29, states in its root-cause line that "the
  `contracts/validation.py` bundle validators were never wired into
  `pipeline.py`." That sentence was still true 2.5 months later, which is the part
  of this entry worth reading twice — the finding did not escape detection, it
  escaped *conversion into a gate*.
- **Escape class**: `gate-not-run`. The catching gate is not missing; this
  repository ships it, with tests. It is never invoked on customer data. That is
  the class's definition exactly, and it is why `no-gate-exists` would prescribe
  the wrong fix — nothing needed inventing, only wiring. It is the **fourth**
  entry in this file to carry that class, and the fifth measured instance of the
  habit the log itself names: *build the measurement and stop before wiring it.*
- **Why every gate missed it**: no gate looks at reachability. Every existing
  guard in the estate answers "is this output right?", and an unreachable
  validator produces no output to be wrong. Worse, it produces the *opposite* of a
  signal: 48 passing unit tests over 402 lines of validation logic read, to any
  reviewer and to every coverage instrument, as an input contract that is
  enforced. Coverage tooling counts those lines as covered, because they are —
  by tests, not by the pipeline.

  Note the asymmetry with the four earlier `gate-not-run` entries. Those were
  instruments nobody had run *yet*; this one had been run, its finding recorded in
  a plan document, and the plan document then sat. A written root-cause line is not
  a gate. Prose has now failed at this five times.
- **Gate change**: `scripts/arch_check.py` **check 20 —
  `check_guard_reachability`**, registered in `main()` so
  `python scripts/arch_check.py` runs it on every commit via the pre-commit hook.
  Every public function in `contracts/validation.py` (the input contract, which is
  guard-shaped in whole) and every guard-**named** public function elsewhere under
  `contracts/` (`validate_` / `check_` / `assert_` / `require_` / `ensure_`) must
  be transitively reachable from production code under `src/`. Scoped by shape
  rather than by path so a future `contracts/checks.py` is covered on the day it
  is written; deliberately not extended to the layer's `create_empty_*` factories
  and `*_error` constructors, 10 of which are unreachable today and would have
  given the check a ten-entry allowlist on arrival.

  Three properties are load-bearing, each aimed at a way this file records gates
  going soft:

  - `GUARD_REACHABILITY_ALLOWLIST` is **empty by design**. Seeding it with the ten
    known-unreachable validators would have made the check vacuous on arrival —
    the `caught-and-parked` shape, where a gate fires, the finding is filed, and
    the wrong behaviour ships anyway. Stale entries are themselves violations, so
    the list can only be drained.
  - `CONTRACTS_GUARD_SURFACE` **pins the population**, because reachability alone
    is satisfiable by removing the thing it measures: rename `validate_pd_range`
    to `_validate_pd_range` and it leaves the measured set; delete it and the
    violation leaves with it. This repo has shipped that shape before — four
    back-compat shells silently disarmed a regression guard that read
    `module.__file__` (check 18). Deleting a guard stays legitimate; it just has
    to be deliberate, so the pin is removed in the same change and a reviewer sees
    which guard went away. **It fired for real during this batch** (see below).
  - `tests/contracts/test_guard_reachability_gate.py::test_every_arch_check_check_is_registered`
    generalises the wiring assertion past check 20: **no** `check_*` function in
    `arch_check.py` may exist without `main()` invoking it. An unregistered check
    is this escape class committed inside the gate itself.

  The analysis has exactly one implementation. `scripts/validator_reachability.py`
  — the census this grew out of, and the reproduce command in the proposal — now
  reads `measure_guard_reachability` from `arch_check` instead of keeping its own
  copy, and `test_the_reachability_analysis_has_one_implementation` asserts both
  that it does and that the two agree on the population. The dependency points
  diagnostic → gate and never the other way, so the gate keeps working if the
  diagnostic is renamed or deleted.
- **Verified red**: two, and the second was not planned.

  **(1) The escape itself**, check 20 run against the committed pre-wiring tree
  (`git archive aa2182bd src`, so the measurement is of the state that shipped
  rather than of a scratch mutation):

  ```
  [FAIL] Contracts guards are reachable from production (wire it, or delete it)
    contracts/validation.py:1140: validate_aggregated_bundle -- guard unreachable from production
    contracts/validation.py:403: validate_ccf_modelled -- guard unreachable from production
    contracts/validation.py:373: validate_lgd_range -- guard unreachable from production
    contracts/validation.py:317: validate_non_negative_amounts -- guard unreachable from production
    contracts/validation.py:348: validate_pd_range -- guard unreachable from production
    contracts/validation.py:236: validate_raw_data_bundle -- guard unreachable from production
    contracts/validation.py:151: validate_required_columns -- guard unreachable from production
    contracts/validation.py:277: validate_resolved_hierarchy_bundle -- guard unreachable from production
    contracts/validation.py:64: validate_schema -- guard unreachable from production
    contracts/validation.py:176: validate_schema_to_errors -- guard unreachable from production

  Total: 10 violation(s)
  ```

  Ten violations, zero allowlist entries, and the same ten the proposal's census
  named — an AST-based reference analysis independently reproducing the seed
  script's regex-based answer.

  **(2) The population pin, firing unprompted.** While the wiring work was landing
  in parallel, five of the ten validators were **deleted** rather than wired
  (`validate_schema`, `validate_schema_to_errors`, `validate_required_columns`,
  `validate_raw_data_bundle`, `validate_resolved_hierarchy_bundle`). The
  reachability limb went green as they disappeared — exactly the defusal the pin
  exists for — and the pin caught all five:

  ```
  contracts: validation.py::validate_schema -- pinned in CONTRACTS_GUARD_SURFACE but no
  longer a public module-level function there. Check 20 may not be satisfied by deleting,
  privatising or relocating the guard it measures; if the removal is deliberate, delete
  the pin in the same commit so a reviewer sees it
  ```

  This is the strongest evidence in the entry, because it was not a constructed
  probe: the check's anti-defusal limb fired on real concurrent work within an
  hour of being written, on a removal nobody had announced. Two of those five
  deletions are prescribed by the proposal; the other three are a wider call, and
  the pin is what turned them into a decision somebody has to state. Before the
  pins were dropped the removal was verified complete — definitions and their
  private helpers gone, and **no reference to any of the five surviving anywhere
  under `src/` or `tests/`** — so what the change-set records is a finished
  deletion, not a half-migration. The consequence worth stating plainly: the
  estate now ships **no declared-vs-actual schema-drift check at all**.

  **(3) Six adversarial perturbations**, run against a throwaway copy of `src/`
  so the real tree was never mutated (a killed injection run leaving a live
  mutation in `src/` has cost this project hours before). Control: 0 violations.
  Privatising `validate_pd_range` to `_validate_pd_range` → 1 (the pin, not the
  reachability limb, which goes *quiet* — that is the defusal). Deleting
  `validate_lgd_range` outright → 1. A new `contracts/checks.py::validate_nothing`
  that nothing calls → 1, which is the scope-by-shape decision earning its keep:
  the check covers a module it has never seen, so hard-coding `validation.py`
  would have let that through. Deleting `contracts/validation.py` entirely → 9.
  And the negative control that matters, since a gate that fires on everything
  is not a gate: a new *non-guard* public function in the same unreachable
  position (`create_empty_thing`) → **0 violations**, confirming the scope
  boundary is the one documented rather than an accident.
- **Lesson**: this is the fifth instance of the estate's dominant meta-pattern and
  the second time it has been "fixed" by writing it down. `.claude/LESSONS.md`
  carries the graduation rule for exactly this case — a lesson that reaches
  production twice cannot survive as prose — so the entry belongs in the
  Graduation ledger rather than the working set. Check 20 is the same move check
  14 made on Polars namespaces: it removes the *category*, not the instances.
  What remains prose, because no check can express it: the proposal's other three
  phases (declare the input domain as data, fuzz the pathology axis, make absence
  loud) are what stop the next silent-plausible-number defect; check 20 only
  guarantees that a guard we have already written is running.

## 2026-08-12 — The registers of tolerated findings had no size gate and named no owner, and the count everyone quoted was wrong in both directions

- **Defect**: This file's 2026-08-09 entry 4 recorded eleven wrong numbers parked
  as accepted disagreements and named its own gate change — a ratchet plus an
  owning bullet per entry — then closed its **Verified red** field with
  *"**NOT VERIFIED** for the disposition ratchet, which does not exist yet. By
  this file's closing rule the escape therefore remains open."* It stayed open for
  three days. This entry is that closure, and it is filed as its own entry rather
  than an edit because the interval produced two findings of its own.

  **First: the population was never counted again.** Measured on
  `fix/input-domain-correctness`, 2026-08-12 — `KNOWN_DISAGREEMENTS` holds **8**
  entries, **7** of them understating capital: six FCSM cases at 10.0% and
  `ORC-280` at 33.3%. The eighth, `ORC-142`, runs the *other* way (engine applies
  a 373,345.27 mortgage-floor adjustment where the oracle applies 0.00) and its
  limb is *unrepresentable* rather than mis-gated. So "11 entries, 8 understating"
  — the figure in `docs/plans/test-space-correctness-proposal.md`, in
  `IMPLEMENTATION_PLAN.md` P5.41, and in this file's own entry 4 heading — was
  wrong on **both** numbers by the time anyone acted on it. Three of the eleven
  (the Art. 121(1) Table 5 family) were discharged by P1.316 hours after entry 4
  was written. Entry 4 predicted this in terms: *"a register whose size is recorded
  in prose is stale the moment the register moves, which is exactly why the fix is
  a ratchet and not a sentence."* Its own heading is now the worked example.

  **Second: not one of sixteen entries named an owner.** Across both declared
  registers — 8 in `KNOWN_DISAGREEMENTS`, 8 in `tests/conformance/classification_table.toml`
  (D1–D7 *including D1b*, which is why the parallel register is 8 and not the 7
  everything referring to it says) — **0/16** reason strings named the plan bullet
  responsible for the fix, against `.claude/LESSONS.md` B7's explicit instruction
  to put one there. All sixteen owning bullets already existed in
  `IMPLEMENTATION_PLAN.md`; nothing linked an entry to one, so a register of
  sixteen shipped-wrong numbers had zero accountable owners while every bullet
  that would have fixed them sat filed and unreferenced.
- **Rule**: Not a regulatory escape in itself. The regulatory content at risk is
  what the sixteen entries park: CRR Art. 197(1)(b)/(d)/(f), Art. 198(1)(a),
  Art. 218, Art. 222, Art. 114(2); PS1/26 Art. 154(4A)(b); CRR Art. 154(4)(c) /
  PS1/26 Art. 147(5A)(c); PS1/26 Art. 147(4C)(b)(ii); CRR Art. 147(2)/(3)/(7).
- **Origin**: `tests/oracle/test_oracle.py::KNOWN_DISAGREEMENTS` and
  `tests/conformance/classification_table.toml`. Both were built correctly —
  `tests/oracle/README.md` is emphatic that when the engine and the oracle
  disagree you adjust neither — and both were built without a size gate.
- **Escape class**: `caught-and-parked`. Confirmed against the definition at the
  top of this file rather than assumed: *"a gate fired, and the record of the
  finding became its resting place"*, fix *"ratchet the finding register; give
  every parked entry an owning bullet"*. Both limbs match exactly, and the
  prescribed fix is the fix that landed. Worth noting that the class's *own*
  justification — "the shape recurs across at least four parallel registers here"
  — is what made the shared mechanism below the right answer rather than four
  bespoke ratchets.
- **Why every gate missed it**: `xfail(strict=True)` is a real gate in exactly one
  direction. It fails when an entry starts **agreeing**, so a silent fix is
  impossible and requirement (b) has always been enforced at the only place that
  can enforce it. Nothing anywhere constrained **growth**, and nothing read the
  reason strings at all — they are prose attached to a marker, and prose is not
  parsed. The population could therefore rise without limit while every gate
  including the two mandatory Tier 2 ones stayed green, which is precisely what
  4 → 11 in one batch looked like from the outside: a green suite.
- **Gate change**: in this change-set, from P5.41. **ONE mechanism, two runners.**
  - `scripts/tolerated_findings.py` — the shared primitive: a direction-neutral
    generic set-diff (`diff`) and the owner grammar (`owner_of` / `unowned`).
    Extracted from the supervisory register rather than written fresh.
  - `scripts/check_parked_registers.py --check` — the gate over the two
    **declared** registers, against `scripts/parked_registers_baseline.json`.
  - `tests/contracts/test_parked_register_ratchet.py` — 13 tests. Three run the
    real gate over the real registers, including one that shells the CLI; ten
    drive the mechanism synthetically so both directions are demonstrable in
    milliseconds.
  - `tests/acceptance/reporting/test_supervisory_validations.py` — all seven legs
    now route their set arithmetic through the same `diff`. Semantics-preserving:
    8 passed, unchanged.

  **Script *and* pytest, for a stated reason.** The four registers split on what it
  costs to compute current membership. The supervisory three are **measured** — a
  union over sixteen pipeline runs, and only pytest owns the fixtures that produce
  them — so that ratchet stays where the data is. The two declared ones are a dict
  literal and a TOML array; reading them is a few milliseconds, so they get a
  script, which buys the explicit `--update-baseline` verb that makes *banking* a
  separate reviewable act from *checking*.

  **Deliberately in-suite rather than a CI job.** This file's 2026-08-09 entry 1
  records a CI-only invocation guard defeated **six** ways while staying green. A
  millisecond census belongs where nobody has to remember to run it.

  **Stronger than the bullet asked: additions are shrink-only, not two-way.**
  `--update-baseline` prunes departed ids and refreshes owners and **refuses to
  add**, so banking a new parked finding means hand-editing the baseline — a diff
  in a file whose whole purpose is to be reviewed. Every other ratchet in this repo
  can be satisfied by re-banking a worse number; this one cannot, because what it
  counts is figures an independent derivation has shown are wrong.
  **Removals stay free**, and the docstrings say why: a gate that reddens on a fix
  teaches people to stop fixing, and `strict=True` already forces the entry's
  removal in the same change. The residual hole is stated in
  `scripts/tolerated_findings.py` rather than hidden — while a baseline id is
  stale it is slack in the addition gate — and closing it would mean gating
  removals.

  **Requirement (c) landed as ownership, not as a grandfathered exception set.**
  All 16 entries carry an `OWNER: P<n>.<n>` token; every owning bullet already
  existed and no new bullet was filed. `ORC-142` → **P1.337**;
  `ORC-257/258/275/278/279/280/281` → **P1.330**; `D1`/`D1b` → **P1.320**; `D2` →
  **P1.321**; `D3`/`D4`/`D6` → **P1.303**; `D5`/`D7` → **P1.322**. The grammar is
  an explicit token and not a bare `P\d+\.\d+` scan, which was tried and rejected
  on measurement: `_ART_154_4A_B_SCOPE` already reads "Since P1.319,
  engine/irb/adjustments.py gates on the first two and not the third" — a
  *historical* reference to the bullet that narrowed the gate, not an owner for
  what remains. A bare regex would have passed the one entry whose ownership was
  hardest to establish and failed the seven whose owner was obvious; it would have
  measured prose style, not accountability. That case is pinned by
  `test_a_historical_bullet_reference_is_not_an_owner`.
- **Verified red**: six, and the first two are the ones this entry's class
  demands. All were produced against the **real** registers — four by writing the
  perturbation to disk and restoring it in a `finally`, so nothing was faked
  in-process.

  (1) A ninth disagreement added to `tests/oracle/test_oracle.py`, driven through
  the suite (`2 failed, 11 passed`):

  ```
  NEW PARKED FINDING (tests/oracle/test_oracle.py::KNOWN_DISAGREEMENTS): 1 entry/entries outside the committed baseline:
      ORC-999  (owner: P1.330)
    This register may only SHRINK. Every entry is a number we have independent evidence is WRONG and are shipping anyway, so growing the population is a decision, not a side effect.
    FIX THE DEFECT. If the finding is genuinely accepted, hand-edit parked_registers_baseline.json to add the id with its owning bullet — --update-baseline will not do it for you.
  ```

  (2) The owner token stripped from `_ART_197_FCSM_ELIGIBILITY` — requirement (c),
  firing on all seven consumers of the shared reason (`3 failed, 10 passed`):

  ```
  NO OWNING BULLET (tests/oracle/test_oracle.py::KNOWN_DISAGREEMENTS): 7 entry/entries name no plan bullet:
      ORC-257
      ORC-258
      ORC-275
      ORC-278
      ORC-279
      ORC-280
      ORC-281
    An entry with no owner is the review finding, not the xfail (.claude/LESSONS.md B7). Add `OWNER: P<tier>.<n>` to the entry's reason text, naming the IMPLEMENTATION_PLAN.md bullet that owns the fix — and file that bullet in the same change if it does not exist yet.
  ```

  (3) and (4) are the same two against the *other* register, proving the mechanism
  is shared and not a single-register special case — a ninth
  `[[known_disagreement]]` appended to `classification_table.toml` gives
  `NEW PARKED FINDING … D8-synthetic-ninth (owner: P1.303)`, and stripping D2's
  token gives `NO OWNING BULLET … D2-large-corporate-test-keys-on-one-entity-type-string`.
  Both exit 1.

  (5) The whole gate before the fix, on the untouched tree, which is the state the
  estate was actually in — two `NO OWNING BULLET` blocks, `8 entry/entries` each,
  naming all sixteen ids, exit 1.

  (6) The shrink-only claim attacked directly, since a refusal that is only
  documented is not a refusal. `--update-baseline` asked to bank the ninth entry:

  ```
  baseline banked at 16 parked finding(s)

  REFUSED to bank 1 NEW entry/entries:
    oracle_known_disagreements: ORC-999
  Additions are shrink-only. Fix the defect, or hand-edit parked_registers_baseline.json so the decision to ship a known-wrong number appears in the diff.
  ```

  with the baseline file **byte-identical afterwards** — checked, not assumed.

  **What this gate does NOT do, and it is the thing a reader will assume.** It
  constrains the *size* of the register. It does not shrink it, and it says nothing
  about whether any of the sixteen parked numbers is right. Seven capital
  understatements are still shipping today; P1.330 and P1.337 own them. This is a
  ratchet, so it fails on **movement** — the sixteen entries already there move it
  not at all, and a reader who takes a green gate as evidence the estate is clean
  has read it exactly backwards. Draining is Phase 4's actual objective; this only
  stops the queue growing while that happens.
- **Lesson**: `.claude/LESSONS.md` **B7 is now graduable, and the graduation is
  filed rather than performed here** — following entry 4's own precedent, since
  this file does not own `.claude/LESSONS.md` and two other agents were editing
  the tree concurrently. Both of B7's limbs are executable for both declared
  registers: membership (`--check` on the baseline) and ownership (the `OWNER:`
  token), so its Detect line — *"a register entry naming no bullet is the thing to
  catch in review"* — is no longer a thing to catch in review. What should survive
  the trim is the judgment B7 carries and no check can: that registering the
  disagreement is the *right* first move, and that the failure is treating the
  registration as the end of it. Keep B8 ("ratchet the accumulator, not a ratio")
  as prose in full: this mechanism
  *applies* it — the accumulator is the id set, so a register that grows by one and
  shrinks by one is detected as movement — but B8's own worked example is about
  choosing the right metric, which no check can express. What also does not
  graduate, and belongs here rather than in a lesson: **the count in the bullet was
  wrong, in a bullet whose entire subject was that counts in prose go stale.** The
  ratchet fixes the register; nothing fixes a figure typed into a sentence.

## 2026-08-12 — Three input pathologies produce a plausible number and no signal, and the codes that would report two of them are declared with no producer

- **Defect**: three distinct silent-wrong-number paths, all found in the first
  hours of the `tests/robustness/` suite existing. Each returns a populated
  results row a reviewer would accept.

  **(1) An orphan or null `counterparty_reference`.** Every counterparty-attribute
  join in the hierarchy stage is `how="left"` — the obligor rating/CQS lift at
  `engine/stages/hierarchy/enrich.py:131-135`, the entity-type gate lookup at
  `:253`, and the graph joins at `graph.py:388-420` — so a loan whose obligor
  cannot be found survives with null obligor attributes, classifies to `other`,
  and takes the 100% fallback risk weight. Measured on CRR, one GBP
  1,000,000 senior loan: a CQS 6 corporate is CRR Art. 122 **150%** = GBP
  1,500,000; pointed at a reference that does not exist it returns GBP
  **1,000,000**, a **33.3% understatement** on a one-character typo. The direction
  reverses with the obligor's true class — a CQS 1 corporate is 20% = GBP 200,000
  and orphaning it returns GBP 1,000,000, a **5x overstatement** — so the defect
  is not conservative in either direction. A *null* `counterparty_reference`
  reaches the identical fallback, which matters because that is the more common
  feed shape (an outer join upstream, or a column never populated).
  `ERROR_ORPHAN_REFERENCE` (**DQ005**) is declared in `contracts/errors.py:93` and
  re-exported from `contracts/__init__.py`, and appears nowhere else under `src/`.

  **(2) An unreadable numeric is indistinguishable from an absent one.**
  **FIXED while this entry was being written** — see the closing section below;
  the measurement here is the pre-fix state, and is what the new gate was verified
  red against. `EdgeContract.conform_lenient` (`contracts/edges.py:198-251`) cast every
  mismatched declared column with `strict=False`, so Polars turns a value it
  cannot parse into a **null**, `missing` comes back empty, and no data-quality
  error is emitted. Composed with the input contract's own (correct) rule that
  null is never a domain violation, the result is a hole. Measured: the same GBP
  1,000,000 loan whose `drawn_amount` arrives as the string `"1,000,000.00"` — a
  plain CSV export with a thousands separator — reports `ead_final = 0.00` and
  `rwa_final = 0.00` against a correct GBP 200,000, with no error. Seven ordinary
  export artefacts do this (`£1000000`, `1 000 000`, `(1000000)`, `n/a`, the empty
  string, a truncated `1.0e`). `CSVLoader` reads with `pl.scan_csv`, which infers
  such a column as `String`, so this was the shipped CSV path and not a contrived
  bundle.

  **(3) A duplicated input row vanishes.**
  `engine/stages/classify/permissions.py:261` de-duplicates on
  `exposure_reference` after the model-permission join — correct for its own
  purpose, which is to stop a fan-out when several permissions match — and in
  doing so collapses genuine duplicate INPUT rows. Three input loan rows produce
  two output rows and no error; a whole file delivered twice loses every duplicate
  silently. `ERROR_DUPLICATE_KEY` (**DQ004**) exists but is emitted only for the
  org-hierarchy multi-parent case (`engine/stages/hierarchy/graph.py:474`), never
  for an exposure table.
- **Rule**: no single article. As with the 2026-08-12 input-contract entry above,
  the exposure is the input domain of every article the engine implements. The
  closest named rules are the ones the fallback silently substitutes for: CRR
  Art. 122 (corporate SA risk weights by CQS) for (1), and CRR Art. 111 (exposure
  value) for (2), where a GBP 1m exposure is reported at GBP 0.
- **Origin**: (1) `engine/stages/hierarchy/enrich.py`; (2)
  `contracts/edges.py::conform_lenient`; (3)
  `engine/stages/classify/permissions.py`.
- **Escape class**: `no-gate-exists` for all three, and the word *exists* is doing
  precise work in (1) and (3). An error **code** is declared for each; no producer
  is. That is a recognisable relative of the four `gate-not-run` entries above —
  the estate's habit of building the instrument and stopping before wiring it —
  but it is not the same class and would not take the same fix. A constant with no
  producer is not a gate that failed to run; there is nothing to move earlier. It
  has to be written. What it shares with `gate-not-run` is the *appearance* of
  coverage: `ERROR_ORPHAN_REFERENCE` in an `__all__` reads, to a reviewer and to
  every grep, as referential integrity that is enforced.
- **Why every gate missed it**: the whole estate is organised on one axis — **by
  regulatory rule**, *does Art. 123 work?* — and every generator in it starts from
  a **valid** portfolio. `tests/properties/strategies.py` bounds PD to
  `[0.0003, 0.20]` and amounts to at least GBP 10k with every field populated, and
  its docstring says so plainly. The oracle, the conformance table, the goldens
  and the supervisory register all consume well-formed fixtures. Nothing in 1,081
  test files asked what happens when the data is **wrong**, so a wrong answer to
  that question could not be observed.

  Two structural specifics are worth recording beyond that general point. First,
  `tests/acceptance/stress/test_stress_pipeline.py::TestRowCountPreservation` is
  the *only* place in the estate that states a count identity between input and
  output rows, and it counts a clean portfolio — so (3), which is exactly a
  row-count defect, was outside its reach by construction. Second, (2) is
  **pinned** at unit level: `tests/contracts/test_edge_contracts.py:368-380`
  (`test_dtype_mismatch_cast_not_raised`) asserts that an uncastable value becomes
  null with `missing == []`. That test is
  correct about `conform_lenient`'s contract and says nothing about the
  end-to-end consequence, which is a GBP 1m exposure reporting zero capital. A
  test can pin a mechanism faithfully and leave its consequence unexamined.
- **Gate change**: **`tests/robustness/`** — a new suite driving the FULL pipeline
  (not `calculate_branch`) over deliberately broken inputs, asserting a triage
  invariant rather than a hand-derived number so it scales to as many generated
  shapes as the runner will pay for. Six generators: unit-scale errors on every
  ratio column, out-of-domain numerics read off the Phase 1 `ColumnSpec.domain`
  declarations, one nulled optional field at a time, unknown enum strings with
  case and whitespace variants, sign flips / duplicate keys / orphan foreign keys,
  and structural extremes up to 1M rows. `tests/robustness/harness.py` owns the
  invariant; `.github/workflows/nightly-robustness.yml` runs it nightly under CRR
  and Basel 3.1 as separate matrix legs, and both `pyproject.toml`'s `addopts` and
  ci.yml's `test` job exclude the `robustness` marker so it never enters the dev
  loop.

  The invariant has **four** clauses, not the two the proposal drafted, and the
  two additions are what make it usable rather than what soften it. Clause (c)
  accepts a table/column-level aggregate error, because `_collect_domain_violations`
  names at most `sample_cap=5` rows per column and summarises the rest, and DQ001
  / DQ010 name no row at all — without it the suite reports false failures on
  *correct* behaviour, which is how a suite gets switched off. Clause (d) — the row
  produced no output row and no error mentions it — is the failure, and is what
  catches (1) and (3). A fifth outcome, `collapsed`, counts input **rows** as well
  as references, because a duplicate reference IS present in the output and is
  therefore invisible to any per-reference identity.

  The join back to the input row is on **`source_exposure_reference`**, never
  `exposure_reference`: the RE splitter, guarantee substitution and the
  facility-undrawn leg all make the latter non-unique per input row, and joining
  on it would report every correct split as a vanished row.

  **Not gated per-PR, deliberately.** This is a search, not a regression check;
  its output is a list of shapes to triage. It is also **red on arrival** on
  exactly the three defects above, which is the deliverable rather than a fault in
  the workflow — a green run would mean they were fixed, not that the search found
  nothing.
- **Verified red** — each defect against its own new test, before any fix, on the
  quiet tree:

  ```
  .venv/bin/python -m pytest tests/robustness/ -m robustness -o addopts= -q

  E  AssertionError: an exposure whose counterparty_reference 'CP_DOES_NOT_EXIST'
     matches no counterparty produced GBP 1,000,000.00 against a correct GBP
     1,500,000.00 — a 33.3% understatement — and the run raised NO error at all.
     DQ005 ERROR_ORPHAN_REFERENCE is declared in contracts/errors.py and emitted
     nowhere in src/.

  E  AssertionError: an exposure with no counterparty_reference at all produced
     GBP 1,000,000.00 and no error names it

  E  AssertionError: 1 input row(s) unaccounted for (3 input rows -> 2 output rows)
       injections: ['loans.loan_reference (duplicated row)']
       accumulated error codes: ['<no errors at all>']
         [collapsed] loans:LN000 — 2 input rows share this reference and collapsed
                     to 1 output row(s); no error says so

  E  AssertionError: drawn_amount='1,000,000.00' could not be cast, was silently
     nulled, and produced a zero-capital exposure with no error
  ```

  All four assertions state what **ought** to be true and none pins the wrong
  number, so a fix turns each one green rather than requiring the test to be
  rewritten (`.claude/LESSONS.md` C1) — which is not merely a claim about the
  tests but a measured fact about one of them, since the fourth went green under
  DQ014 without being touched. The measured control values are asserted
  *first* in each test, so a failure is unambiguously about the missing signal and
  not about the risk weights having moved underneath the test.
- **Defect (2) is CLOSED, by the gate rather than around it.** The eight
  `test_cast_failures.py` tests were written red against the measurement above and
  handed to the concurrent Phase 1 work as an acceptance check. **DQ014
  `ERROR_UNREADABLE_INPUT_DTYPE`** now reports a column supplied in a dtype whose
  cast is destructive: `seal_lenient` returns `LossyCast` findings alongside
  `missing`, the loader turns them into one error per (table, column)
  (`engine/loader.py:223-234`), and `tests/fixtures/raw_bundle.py` routes them into
  the bundle's error list so an in-memory bundle carries the same load-boundary
  errors a production load would. All eight tests flipped green with **no edit to
  any of them**, which is the strongest available form of this evidence: the gate
  was written first, observed red, and turned green by the fix rather than by being
  rewritten. Deliberately NOT routed through DQ003 `ERROR_TYPE_MISMATCH`, which
  Phase 0 retired as unfirable, nor through DQ001 — a value that is present and
  unreadable needs the feed RE-SENT where a missing column needs it EXTENDED, and
  `test_an_uncastable_value_is_not_reported_as_a_missing_column` pins the
  distinction.
- **Defects (1) and (3) are now CLOSED as well, and by the same route: the four
  remaining tests were turned green by the fix, with no edit to any of them.**
  DQ005 has a producer, DQ004 has an exposure-table producer, and both are read
  off DECLARATIONS in `data/schemas.py` rather than hand-written per column —
  `TABLE_FOREIGN_KEYS` (a new `ForeignKey` declaration alongside `NumericDomain`
  / `EnumDomain`) and `TABLE_UNIQUE_KEYS`, both consumed by
  `contracts/validation.py::validate_referential_integrity` and
  `::validate_duplicate_keys`. Three decisions in that fix are worth recording
  because each was a fork where the obvious move was wrong:

  **The join stays `how="left"`.** The recommendation above ("emit DQ005 from
  the counterparty-enrichment join by counting left-join misses") was followed in
  substance and not in location. The detection sits at the INPUT gate, which runs
  on both pipeline entries, because the information is strictly richer there: at
  the join the miss is a null obligor attribute, indistinguishable from an
  obligor row that exists and has no rating, and the reference that was supplied
  — the one thing an operator needs to repair the feed — has already been
  consumed. Nothing in the fix drops a row: an exposure that has left the
  portfolio is worse than one priced off a fallback, because its capital is gone
  and no total says so.

  **Null and orphan carry DIFFERENT codes**, against this entry's own
  recommendation that they "should carry the same code". They reach the same
  engine fallback, which is exactly why the distinction has to be drawn at the
  gate or not at all — downstream both are a null attribute and the information
  is gone. But they are repaired in different files: an orphan needs the PARENT
  feed extended or corrected (DQ005), a null needs THIS row's column populated
  (DQ001, `absent_reference_error`, category `DATA_QUALITY` to keep it apart from
  the seal's missing-COLUMN DQ001 under `SCHEMA_VALIDATION`). One code would have
  sent an operator looking in the wrong file.

  **DQ004 is uncapped here, breaking the module's own `sample_cap` contract**,
  and deliberately. The domain gates sample a property of a COLUMN — naming any 5
  of 900 out-of-domain rows locates the repair — whereas a duplicate key is a
  property of a ROW, and a sampled duplicate leaves every un-sampled row exactly
  as unaccounted-for as it was before the gate existed. That is also precisely
  what `tests/robustness/harness.py` encodes by refusing to let clause (c) excuse
  a `collapsed` row. The population is bounded by the number of DISTINCT
  duplicated keys: zero on well-formed input, equal to the corruption on broken
  input.

  Cost of the two new materialisations, measured on a synthetic portfolio where
  every reference resolves and every key is unique (so both checks pay their full
  scan and emit nothing): **1.06%** of a full pipeline run at 100k loans / 10k
  counterparties, **0.63%** at 1M loans. Both live in the input gate, which
  already collects per table; no collect was added to a lazy stage.

  Two fixture repairs were needed and neither loosened an assertion.
  `tests/unit/test_loader.py::test_scrub_and_validate_returns_empty_for_valid_data`
  passed `pl.LazyFrame()` for loans and facilities — a zero-COLUMN frame is not a
  zero-ROW one, and the seal's literals broadcast it to a **single phantom
  all-null row**, so the "valid data" bundle contained an exposure with no
  obligor. It now declares a key column and is genuinely empty.
  `tests/contracts/test_validation.py::test_clean_bundle_raises_nothing` declared
  a rating for a counterparty absent from the bundle and gave its loan and
  facility no obligor at all; it now names an obligor that exists. Both were
  asserting that a broken bundle is silent.
- **Lesson**: **a declared error code with no producer is negative coverage.** It
  reads as enforcement to every reviewer, to every grep and to every import-graph
  tool, while enforcing nothing — the same shape as the 402 lines of unreachable
  validators in the entry above, one level further out. Check 20
  (`check_guard_reachability`) closed the unreachable-*validator* case; the
  unreachable-*code* case is its exact analogue and is mechanically checkable in
  the same way: every `ERROR_*` constant in `contracts/errors.py` should either
  have a producer under `src/` or be explicitly listed as reserved, as Phase 0 did
  for DQ003. Two of the three defects in this entry sat behind a declared code;
  the third had no code at all until DQ014 was written for it, so the check would
  have flagged exactly the two that were flaggable.
  That is the graduation candidate this entry files; it is not performed here
  because `scripts/arch_check.py` was being edited by another agent in the same
  tree and check 20's own entry records the same reason for the same restraint.

## 2026-08-17 — Two fixes for one taint finding, neither of which touched the flow the tool reported

- **Defect**: `pythonsecurity:S2083` (BLOCKER) on
  `scripts/generate_regulatory_tables.py` survived two fixes written to close
  it. Commit `2b1be086` introduced `TARGET_PATHS` and removed `targets.items()`
  as the write-loop iterator; its successor went further and bound the loop
  variable directly off the constant at the sink, duplicating a comparison to do
  so. Neither moved the finding, because the flow SonarCloud actually reports is
  not about the path. It is two steps, identical on both versions (line numbers
  from `master` / the PR head):

  ```
  source  line 821 / 848: path.read_text(...) in _splice   → the file CONTENT
  sink    line 703 / 729: path.write_text(desired, ...)     → "a malicious value
                                                              can be used as argument"
  ```

  `_splice` reads the target to preserve the hand-written prose outside the
  `GENERATED` markers; that content becomes `targets[path]`, then `desired`,
  then the write's data argument. The taint is the content. Writing
  file-derived content to a compile-time-constant path is not path injection,
  so there was never a structural fix to find — the flow is the feature.
- **Rule**: Not a regulatory escape. No RWA number is affected; the script is
  developer/CI codegen whose only external input is a boolean `--check` flag.
- **Origin**: the diagnosis, not the code. `sonar-project.properties` asserted
  that "`scripts/` findings are always structural" and cited this very file as
  the worked example, so both fixes started from a premise the tool's own
  evidence contradicts.
- **Escape class**: `wrong-premise`. The premise ("the write path is taken from
  a mapping whose values were read off disk, therefore S2083") was wrong and was
  faithfully implemented twice, which is exactly what the class describes. Note
  that `test-shared-the-assumption` also fits the *symptom* —
  `test_generator_write_paths_do_not_come_from_the_rendered_mapping` passed
  against an unfixed finding, because it encoded the same wrong sentence — but
  it prescribes re-anchoring the test, and re-anchoring a test to a false
  mechanism produces a better-engineered wrong gate. The first attempt at this
  entry made that mistake: it classed the escape `test-shared-the-assumption`
  and shipped an AST gate asserting the write path is bound from the constant,
  a property that is real, cheap, and irrelevant to what was flagged. The class
  has to name the wrong belief, not the instrument that agreed with it.
- **Why every gate missed it**: only SonarCloud can see this flow, and nothing
  in the loop ever read what it said. The finding arrives as a rule name plus
  one line number, and both fixes were designed from that — the rule's title
  ("I/O function calls should not be vulnerable to path injection") points at
  the path, and the flow points at the content. The full source → sink was
  available the whole time and never fetched: SonarCloud uploads SARIF to GitHub
  code scanning, so `codeFlows` is two `gh api` calls away and needs no
  SonarCloud credentials. Local gates cannot substitute — `ruff` and
  `arch_check` have no taint model, and the freshness tests measure output bytes
  and were green throughout, correctly, since both refactors were
  behaviour-neutral.
- **Gate change**: the misdirecting premise is deleted at its source. The
  `S6549 / S2083` note in `sonar-project.properties` no longer claims
  `scripts/` findings are always structural; it records this flow verbatim, and
  carries the `gh api` incantation that retrieves any flow from the SARIF
  without SonarCloud access. `.claude/LESSONS.md` gains the trap in
  Trap/Why/Detect form, `Detect` being that command. The finding itself is
  resolved as **Accepted** in the SonarCloud platform (issue
  `AaAMt-IEKije7nS9AwhB`), which is the only mechanism available: taint findings
  cannot be suppressed from the properties file under Automatic Analysis, as the
  same note already recorded.

  This is prose-tier and that is a real weakness, so the stronger form is filed
  rather than hand-waved: `scripts/sonar_flow.py`, a helper that takes an alert
  number or rule key and prints the source → sink chain, would make the
  retrieval a command nobody can skip rather than a paragraph they must
  remember. It is not built here because the fix for a wrong premise is to
  delete the premise, and shipping a new script alongside it would put a second
  unreviewed thing in the same change-set.
- **Verified red**: the retrieval run against the *pre-fix* commit
  (`6456d808`, master) returns the true flow, contradicting the premise that
  shipped in both fixes:

  ```
  RULE: pythonsecurity:S2083 in scripts/generate_regulatory_tables.py
    step 1: line 821  Source: a user can craft an HTTP request with malicious content
    step 2: line 703  Sink: this invocation is not safe; a malicious value can be
                            used as argument
  ```

  Line 821 on `master` is `for line in path.read_text(encoding="utf-8")` inside
  `_splice` — the content read, not a path expression. Two minutes of this
  against the original finding would have prevented both fixes; that is the
  sense in which the gate is observed red.
- **Lesson**: *a taint finding is a flow, not a line.* The rule name tells you
  the sink family and nothing about the source, and a sink can be reported for a
  tainted **argument** rather than a tainted path — which inverts the whole
  remedy. The tell here was misread twice as evidence: `read_text` sitting
  unflagged beside a flagged `write_text` looks like proof that provenance is
  the variable, when it only means the read takes no tainted argument. Fetch the
  `codeFlows` first; every fix designed from the rule title alone in this repo
  has failed.

## 2026-08-30 — The two reconciliation surfaces disagreed about what an exposure is, and 135 tests could not express the disagreement

- **Defect**: This estate has two reconciliation surfaces, and they answered *"is
  this the same exposure?"* differently. The exposure-grain component
  reconciliation has always collapsed a split exposure's legs onto the base
  reference — `ReconciliationRunner` calls `aggregate_to_key_grain`
  (`analysis/reconciliation.py:178`), which runs `_coalesce_to_parent`
  (`analysis/_collapse.py:73-75`). The cell-grain template waterfall in
  `analysis/return_recon.py` did not. **The grain inconsistency is the defect and
  the wrong number below is its symptom**, and that ordering is what makes the
  collapse the *right* answer rather than merely an effective one: "is this the
  same exposure" is a base-grain question, and the waterfall was asking it of
  legs.

  The symptom. Our sealed ledger splits one exposure into several legs — a
  guarantee into `L1__G_BANK` / `L1__REM`, a mixed property into `M1_rre` /
  `M1_cre`, a facility into an `_UNDRAWN` row — each stamped with the pre-split
  reference, while a projected legacy extract carries the whole loan under that
  original reference and no base reference at all. Keyed on `exposure_reference`
  the two sides shared no key, so **a cell where both engines agree to the penny
  reported the whole loan as missing from BOTH sides at once**. The four-way
  additivity contract could not catch it, because two equal and opposite
  population terms sum to the same `0.00` as no terms at all:
  `CellDecomposition.reconciles` stayed true throughout.

  **What the fix did, stated narrowly, because the tempting sentence is wrong.**
  It did not surface a finding that was hidden. The delta was always the cell's
  delta and `reconciles` was always true. What was wrong is the **attribution**:
  on the measured differing portfolio the signed terms explained a 5,400
  difference as **+6,918,900 ours-only against −6,913,500 theirs-only** — two
  large, equal and opposite *scope* terms netting to the right number for the
  wrong reason, sending an analyst hunting 6.9m of missing scope when the finding
  is 1,800 of expected-loss difference per cell. The claim that survives someone
  checking it is the narrow one: **the fix deleted a fabricated scope finding
  that never existed, and re-attributed a real finding from scope to valuation.
  It hid nothing.** No cell's delta changes anywhere.

  **And it traded no detection away — measured, not argued.** The obvious worry
  is that collapsing the key blinds the waterfall to a genuinely *dropped* split
  leg. Three cases were measured on C 08.03 corporate row 0080 col 0090 under
  both frameworks, ours = the guaranteed leg (60k) only against theirs = the
  whole loan (100k): (A) an agreeing split, where nothing is wrong; (B) a leg
  moved to another row; (C) a leg genuinely dropped, which is a real scope
  failure. After the fix B and C are byte-identical at the cell (`measurement`
  −40,000, one key, `reconciles` true). **Under the old keying B and C were also
  byte-identical — and case A raised the same alarm**, `population_ours_only`
  100,000 against `population_theirs_only` −100,000. The old population term
  fired on every split exposure in the book whether or not anything was lost, so
  it had *zero* discriminating power for a dropped leg: it did not detect case C,
  it drowned it. Discriminating power went from one signal across three cases to
  two — silent on A, breaking on B and C. The closing argument: the only book in
  which the old alarm carried information is one with no split exposures at all,
  and in that book case C cannot arise, because there is no split leg to drop.

  Case C is caught elsewhere and already shipping — post-collapse the base exists
  on both sides, so it lands in the component reconciliation's `break` as a
  40,000 value break on a *named* exposure. What separates "moved" from "dropped"
  in the waterfall is sheet-wide non-conservation of the terms, and nothing
  presents that to an analyst as such; that residual is pre-existing, is not
  introduced here, and is filed rather than closed.

  Not a corner case: **21 of 128 bases in the fixture estate hold more than one
  leg, carrying 13.9% of RWA.**
- **Rule**: Not a regulatory escape. No RWA figure and no published cell moves.
  What was wrong is the *explanation* attached to a difference between two
  returns — which is the evidence a migrating firm uses to decide whether its
  parallel run ties out, and which of the two engines to go and look at.
- **Origin**: `src/rwa_calc/analysis/return_recon.py`, shipped in v0.3.28
  (2026-08-29) with the four-way waterfall. The defect is as old as the feature.
- **Escape class**: `path-never-exercised`. The gate ran — **135 tests** across
  `tests/unit/analysis/test_return_recon.py` and
  `tests/unit/ui/test_views_return_recon.py`, exercising this exact code — and no
  fixture reached the defect, because **every leg in both suites set
  `source_exposure_reference == exposure_reference`**. A split leg could not be
  *expressed* in the fixture vocabulary, so no assertion about one could be
  written, right or wrong. The class's prescribed fix is "build the portfolio,
  register it", and that is what landed.
- **Why every gate missed it**: three independent reasons, and only the first is
  the escape class.

  The fixtures could not express the input. Every leg carried its own reference
  as its base reference, which is the one shape in which the buggy key and the
  correct key agree.

  The output contract was satisfied by the wrong answer. `reconciles` scores the
  four terms against the *reported* delta, and it is exact — but it is a
  statement about a **sum**, and the defect's signature is two equal and opposite
  terms. Every additivity assertion in the suite passed on the defective output,
  correctly. An identity that a defect satisfies is not a weak identity; it is an
  identity about the wrong quantity.

  The one hazard adjacent to this fix **announced itself at runtime for the
  feature's whole life and nothing asserted on it**: `row_migration` logs a
  WARNING saying *"the first is used and the matrix may be wrong"*. That is the
  `_group_legs` collapse hazard, and it was carried in prose, and in a log line,
  and in no test. A log line is not a gate.
- **Gate change**: four, all in this change-set.

  1. **Split-leg portfolios, built and asserted** —
     `tests/unit/analysis/test_return_recon.py` and
     `tests/unit/ui/test_views_return_recon.py`, **135 → 163 tests** (`c898d950`).
     Split exposures on the IRB C 08.03 path *and* on the standardised C 07.00
     path (`test_a_standardised_re_split_pairs_against_the_legacy_whole_loan` and
     three siblings — the real-estate and facility splits, which are the commonest
     split shapes in a migration book and which no earlier fixture reached, plus
     the first split-leg coverage of `sheet_placement`); both `KEY_COLUMNS`
     settings (`test_both_key_column_settings_name_the_same_grain`); the
     plan-frame presence contract
     (`test_every_recon_template_plan_frame_carries_the_base_reference`); and
     `test_the_migration_matrix_conserves_a_split_exposures_money`, a conservation
     detector for the `_group_legs` hazard, which previously had none.
  2. **The mutation evidence made durable** — `tests/mutations/` (`909e69cb`):
     five isolating pytest plugins that each change exactly one thing in
     production code and restore it in a `finally`, plus a README carrying the
     measured red set of each. They lived in a job scratch directory and would
     have vanished with the session; this file's discipline closes a defect on
     evidence a gate was observed red, so that evidence has to outlive the run
     that produced it.
  3. **Fixture adequacy asserted inside the test** — both assertions open
     `test_the_migration_matrix_conserves_a_split_exposures_money`, and are
     greppable by their messages rather than by position (line numbers as at
     `c898d950`, where `git show` will still find them once the file moves):
     `bases.count(...) == 2` at `test_return_recon.py:1528` — *"the group holds
     no split exposure — collapsing the key would be a no-op and this test would
     prove nothing"* — and `_SPLIT_G_LEG.ead != _SPLIT_REM_LEG.ead` at `:1532` —
     *"equal legs make `.first()` undetectable"*. The pre-existing `_combined`
     fixture **fails the first of those**, which is precisely why its sibling
     test was vacuous for the life of the feature. This is the batch's real
     graduation: a test that states the property its own fixture must have cannot
     silently become a no-op.
  4. **The drill-through's own suite** —
     `tests/unit/ui/test_views_recon_placement.py` (`513937ef`, `d1538f0b`),
     348 → 355 tests, with six further isolating mutations each reddening exactly
     its own detector.

  **What these fixtures do not cover, said here rather than left to be
  discovered.** The decomposable-cell census taken over the projected legacy
  mapping yields **1,820 decomposable cells on C 07.00 and none at all on
  C 08.01 or C 08.03** — the mapping is too thin to make either template
  decomposable on that run. So any sentence of the form "measured across all
  three templates" is false of the census: it is a C 07.00 measurement. The new
  fixtures do reach C 08.01 and C 08.03, by construction (5,400 of expected-loss
  difference on C 08.01, 843,600 of row placement on C 08.03) — which is a
  different and narrower kind of evidence, hand-built cells rather than a census.
- **Verified red**: the pre-fix keying, restored as an isolating mutation —
  `mutate_prefix_key` swaps `_comparison_key` back to `pl.col(key_column)` and
  restores it in a `finally`, so nothing on disk is modified while it runs. It
  ships, and it reproduces against the finished 163-test baseline at `c898d950`:

  ```
  PYTHONPATH=tests/mutations uv run pytest \
    tests/unit/analysis/test_return_recon.py tests/unit/ui/test_views_return_recon.py \
    -q -p mutate_prefix_key
  22 failed, 141 passed

  population_ours_only 100000.0 where 0.0 expected
  measurement 0.0 where -30000.0 / -40000.0 expected
  ```

  Those 22 are every split test plus both `key_column` guards, and they *are* the
  measurement of the gate gap: on the pre-fix tree the same code produced no
  failures at all, because no fixture could express a split leg. The four sibling
  probes, from the same committed table — `mutate_drop_base_ref` 24 red,
  `mutate_no_third_rung` 4, `mutate_no_presence_filter` 2,
  `mutate_collapse_group_legs` 2.

  An earlier red was taken during implementation, against a mid-tree at 145 tests
  that was never committed. It is deliberately **not quoted here**: nobody can
  ever check it, and a figure no one can check does not belong in this field.

  **The last two are the ones this entry turns on, because before their guards
  existed both mutations were completely silent.**

  - `mutate_no_presence_filter` removes the presence filter from `_key_rungs`.
    That filter is on the **hot production path** — the projected legacy plan
    frame has no `source_exposure_reference` column at all — so removing it
    raises `ColumnNotFoundError` on every real reconciliation, and the suite was
    blind to it because every fixture pinned the column into `schema_overrides`
    as a typed null. Null and absent are different code paths, and both occur on
    the same side at once.
  - `mutate_collapse_group_legs` is the "tidy up the two inconsistent key
    expressions" change the module now forbids in prose. `_group_legs` prices
    with `.first()`, so collapsing distinct split legs onto one base key keeps
    one leg's money and discards the other's: **40,000 of `rwa_final` and 400,000
    of `ead_final`** against the conservation invariant `row_migration`'s own
    docstring states. Reproduced on **two portfolios with different totals but
    identical losses to the penny**, which is what shows the loss is one specific
    leg rather than something proportional to portfolio size.

  **Two caveats belong in this field rather than in a footnote.** First,
  `c898d950`'s commit message lists **six** mutations and gives the pre-fix keying
  as 20 red; the committed README lists **five** plugins and gives 22. Two of the
  six — a reversed coalesce, and a break of the `_key_money` / `_side_keys`
  lockstep — were not preserved as plugins, so they are not reproducible and
  should not be quoted. Where the two disagree, the README is the durable artifact
  and its figures are the ones to cite. Second, the discrepancy was **not**
  re-measured for this entry: `analysis/return_recon.py` was under concurrent edit
  in the same worktree while it was written, and running a mutation probe against
  a mid-edit file is one of the four false-green mechanisms recorded below
  (`.claude/LESSONS.md` C12).

  **What a later reader can reproduce, and what they can only read — because this
  entry had to be made self-contained before it could close anything.** Every
  field that closes the defect is reproducible **from the repository alone**: the
  escape class (check out `358e4ce2`; the two pre-fix suites hold 135 tests in
  which every leg sets `source_exposure_reference == exposure_reference`), the
  four gate changes (all committed files, with the two adequacy assertions pinned
  to `c898d950`), and the verified red (five plugins that ship, a baseline that is
  a commit, the invocation printed above). Nothing in that set needs anything
  outside git.

  The supporting measurements — the three-case A/B/C refutation, the
  +6,918,900 / −6,913,500 attribution terms and the 5,400 they concealed, the
  843,600 of row placement, the 1,820-cell C 07.00 census, and the two-portfolio
  reproduction of the 40,000 / 400,000 — are **stated in full in this entry's own
  prose above, and that is deliberate.** Their working record was batch state
  under `.claude/state/`, which `.gitignore` excludes wholesale, and the archive
  path that convention names sits *inside* the ignored directory, so none of it
  reaches the repository and all of it dies with the worktree. They are therefore
  recorded findings rather than figures anyone can re-derive, and this entry is
  their only durable home. Do not add a citation pointing at batch state to
  "support" them; there will be nothing on the other end.
- **The same escape, one level out, in the code this batch wrote.** The
  drill-through built on top of this fix (`513937ef`) shipped with five defects
  its author found by reviewing its own new code, each reproduced before being
  fixed, and **all 340 existing tests passed against two of them** — which is the
  finding, not the fix. A composite reconciliation key was token-matched segment
  by segment, so a segment coinciding with another exposure's reference merged
  that exposure's rows in, fabricating a row the loan never reached *and*
  destroying a real band move by adding a second provable leaf. A `||` inside a
  legitimate reference under a single-column mapping resolved half a reference to
  a whole loan, silently. A scheme-relative `Referer` (`//evil.example/...`)
  skipped the same-origin test entirely — an empty scheme made the guard skip
  itself — and a malformed one raised and 500'd the page. The tri-state
  parent-row flag was flattened at the render boundary, so a row `False` on ours
  and `None` on theirs claimed "provably contains and duplicates no other row"
  for both sides. And the single-leaf rule was unasserted: C 08.01 rows 0020 and
  0070 are different *cuts* of one book rather than a tree, so an exposure can
  reach two provable leaves — under the mutation each side picks its leaf from
  unguaranteed Polars row order, the two can differ **by chance**, and the panel
  renders a fabricated band move on a byte-identical exposure. A sixth followed
  in `d1538f0b`: a key that cannot be *read* was rendering as "this exposure
  reached no instrumented row", which is a different and false claim. Four of the
  six are one shape — two distinct facts collapsing into one blank — which is the
  shape of the defect this whole batch exists to fix.
- **Lesson**: four entries added to `.claude/LESSONS.md` — **B9** (a log line is
  not a gate, and neither is an alarm that always fires), **C10** (careless about
  scope, not about facts), **C11** (a fixture is a claim: assert its adequacy and
  check its label against its cause) and **C12** (four ways a green mutation probe
  lies) — plus a fold into **B1** for the null-versus-absent mirror image. C11 and
  C12 are the two closest to graduating: C11 already has an executable form in a
  single test, and C12's second, third and fourth mechanisms are all mechanically
  checkable from a shared plugin base in `tests/mutations/`. Both are filed in the
  ledger's candidates list.

## 2026-09-05 — Basel 3.1 C 07.00 deducts on-balance-sheet netting twice, and no registered portfolio had a netting agreement

- **Defect**: on the Basel 3.1 OF 07.00 template the netted deposit is deducted
  once in column 0035 "(-) Adjustment due to on-balance sheet netting" (so column
  0040 is already net of it) and **again** inside column 0130 "(-) Financial
  collateral: adjusted value", because CRR Art. 219 turns the netted deposit into
  synthetic cash collateral that the CRM stage merges into the ordinary
  collateral frame, and `reporting/corep/c07.py` sums the whole
  `collateral_adjusted_value` carrier into 0130. Column 0150 (fully adjusted
  exposure value) is therefore understated by the netting amount while column
  0200 (exposure value, from `ead_final`) is correct. Measured on the new
  `netting` portfolio (five unrated corporates, all drawn, GBP): col 0040
  19,000,000, col 0130 −3,000,000, col 0150 **16,000,000**, col 0200
  **19,000,000**. Under CRR the template has no column 0035, so the chain nets
  once and ties. The defect is **pre-existing and independent of PR #487's
  perimeter change**: with the Feature disabled (only the same-counterparty
  agreement nets) the same sheet reads col 0150 20,000,000 against col 0200
  21,000,000.
- **Rule**: `boe_b0471` (ERROR — "{c0200} = {c0150} − 0.9·{c0160} − 0.8·{c0170}
  − 0.6·{c0171} − 0.5·{c0180}", the end-exposure-value derivation) and
  `boe_b0556` (WARNING — "{c0200} ≤ {c0150}"), both live on OF 07.00.01.01;
  `boe_b0555` (an OF 07.00 collateral/exposure-value relation) left the vacuity
  population on the same run and now asserts.
- **Origin**: `src/rwa_calc/reporting/corep/c07.py` — col 0035 was added under
  `if is_b31` as `Sum("on_bs_netting_amount")` while col 0130 kept summing the
  undifferentiated `collateral_adjusted_value`. The carrier that would separate
  them — the post-haircut, post-mismatch adjusted value of the `NETTING_`
  synthetic collateral per beneficiary — does not exist on the sealed ledger;
  `on_bs_netting_amount` is the pre-haircut pro-rata allocation, which
  coincides with it only for same-currency, maturity-matched deposits.
- **Escape class**: `path-never-exercised`. `boe_b0471` is a live ERROR rule
  and the register ran on every commit, but no portfolio in `RUNS` carried a
  netting agreement at all — the template-cell census had classified
  `corep/c07_00/0035` as `NO_FIXTURE` ("no fixture supplies a netting
  agreement") for the template's whole life, so the rule was evaluated over
  sheets on which 0035 was structurally null and the double deduction summed to
  zero. Only three fixture builders in the estate set a
  `netting_agreement_reference` (P1.238, P1.241, `r1_negative_gross`), none of
  them a reporting portfolio.
- **Why nothing else would have caught it**: the unit tests for C 07.00 build
  their frames from the sealed carrier names and never populate
  `on_bs_netting_amount` and `collateral_adjusted_value` on the same row; the
  golden portfolios have no deposits; the P1.238/P1.241 acceptance twins assert
  RWA, not template cells; and the engine's own EAD path is correct (it nets
  once), so no engine-level test can see a reporting-layer double count.
- **Gate change**: `tests/fixtures/reporting_netting_portfolio.py` registered in
  `RUNS` (two runs, `crr`/`b31` × `netting`) and captured as goldens under
  `tests/expected_outputs/reporting/netting_{crr,b31}/`, pinned by
  `tests/acceptance/reporting/test_reporting_netting_golden.py` (per-leg netting,
  C 07.00 rows 0010/0070, the Basel 3.1-only col 0035, the CRR absence of it,
  the single CRM016 record, and a two-limbed Feature test). Landed in PR #487.
  The two breaks are banked in `validation_known_breaks.json` with this
  mechanism as their written reason, so the register shrinks by two the day the
  fix lands. **Code fix deferred**, design recorded here: seal a per-exposure
  `on_bs_netting_adjusted_value` (the adjusted value of the `NETTING_` collateral
  rows after Art. 223 haircuts and Art. 237-239 mismatch scaling) from the CRM
  stage through `contracts/edges.py` and the re-split carriers; under Basel 3.1
  report it in col 0035 and subtract it from col 0130, so 0150 = 0200 for an
  all-drawn book in every currency case; leave CRR untouched (no 0035).
  `C 08.01` col 0035 sits beside the LGD-collateral columns 0170-0210 and needs
  the same review.
- **Verified red**: `uv run pytest tests/acceptance/reporting/test_supervisory_validations.py -n 4 -q`
  on the unchanged reporting code with the two netting runs registered —
  `2 failed, 6 passed`:
  `b31/boe_b0471 [ERROR] left = 19,000,000.0000 vs right = 16,000,000.0000 on 2 cell(s)`
  at `OF07.00.01.01[corporate][r0010]` and `[r0230]`, and
  `b31/boe_b0556 [WARNING] left = 19,000,000.0000 vs right = 16,000,000.0000 on 3 cell(s)`.
  The golden test's own cell pins (`col 0200 == 19,000,000`) pass on the same
  run, which is the point: the exposure value is right and the intermediate
  column is wrong, and only the published identity between them sees it.
- **Lesson**: LESSONS B5 in its plainest form — the column was dead, the census
  said so, and the ERROR rule over it was green for the life of the template.
  The transferable rule is already in the file: a `NO_FIXTURE` classification
  in the template-cell baseline is a list of gates that are not running, and
  the change that lights one should expect the register to move.
- **Fix landed (2026-11-13)**: the deferred design, as recorded. The CRM stage
  seals `on_bs_netting_adjusted_value` — the netted deposit's value after the
  Art. 224 currency and Art. 237–239 maturity adjustments, the netting part of
  `collateral_adjusted_value` (`engine/crm/collateral.py`, flagged by
  `engine/crm/expressions.py::flag_netting_rows`) — through `contracts/edges.py`,
  the schemas and the re-split carriers. Under Basel 3.1, OF 07.00 col 0035
  reports it (capped per row at the exposure net of provisions, since
  Art. 219(1) floors the netted value at zero) and cols 0130 / 0140 leave the
  deposit out. CRR is unchanged. No RWA, EAD or risk weight moved in any of the
  registered runs. Two things the record did not foresee: `on_bs_netting_amount`
  was missing from the guarantee row-split carriers, so a partly guaranteed
  netted loan carried the whole netting on both legs (300 became 600); and under
  the Simple Method the new carrier is zeroed for SA with the collateral value it
  is part of.
- **Gate change (fix)**: the rule itself is now an assertion —
  `tests/acceptance/reporting/test_of07_netting_single_deduction.py` holds
  col 0200 = col 0150 − (0.9·0160 + 0.8·0170 + 0.6·0171 + 0.5·0180) and
  col 0200 ≤ col 0150 on every reported row, non-vacuously (col 0035 must carry
  a figure). The registered netting portfolio is same-currency and
  maturity-matched, so it cannot tell the adjusted value from the allocation;
  `tests/fixtures/reporting_netting_mismatch_portfolio.py` can, and is
  registered in `RUNS`. Without it the fix would have left `boe_b0555`
  (col 0130 ≤ col 0140) vacuous on every run — col 0130 was non-zero under
  Basel 3.1 only through the double count — and the coverage ratchet measured
  that as Basel 3.1 binding rules 365 → 364.
- **Verified red (fix)**: against the unchanged reporting code,
  `uv run pytest tests/acceptance/reporting/test_of07_netting_single_deduction.py -q -n 0`
  — `10 failed, 4 passed` (the four passing are the CRR controls, which must
  pass on both sides): `b31 corporate r0010: c0200 19,000,000.00 != c0150
  16,000,000.00` and `assert -300000.0 == -173626.57156237616` (col 0035
  carried the allocation, not the adjusted value). The carrier's unit tests:
  `23 failed` (`KeyError: 'on_bs_netting_adjusted_value'`; the split leg
  `assert 600.0 == 300.0`). After: all pass. `boe_b0471` and `boe_b0556` leave
  the register's known breaks; `boe_b0471` 1 → 0 portfolios on the filing
  ratchet.
- **Found while fixing, not fixed (capital-affecting; for the firm to sequence)**:
  the netting FX haircut is keyed on the wrong currency once FX conversion has
  run (a EUR deposit against a GBP loan gets no haircut — EAD 700 where 733.94 is
  due on a 300 / 1,000 pair, understating capital); and the engine scales the
  haircut to a 20-day liquidation period where PS1/26 Art. 219(2) says "The
  institution shall apply a 10 business day liquidation period" (overstating it).
  **Both closed** by the 2026-11-13 netting currency entry below (plan P1.382 /
  P1.383, PR #521). The figure due is not 733.94 once both land: Basel 3.1 gives
  EAD 724 (300 × 0.92 at 10 days). Under CRR the pair is not netted at all
  (EAD 1,000), because CRR Art. 219 recognises same-currency loans and deposits
  only. The defect was also wider than noted here: with any collateral file in
  the bundle, no netted deposit was haircut, whatever its currency.

## 2026-09-05 — A window nested inside a window made the classifier eleven times slower, and the one instrument that measured it asserted nothing

- **Defect**: commit `8ec7d302` (P1.320, *"count each facility limit once in the
  QRRE obligor aggregate"*, authored 2026-08-15) rewrote
  `engine/classify/subtypes.py::qrre_obligor_aggregate_limit_expr` so that a
  `cum_sum().over([counterparty_reference, parent_facility_reference])` ordinal
  and a `max().over([...same keys])` group limit sit **inside the input** of
  `deduped_limit.sum().over("counterparty_reference")`. Polars evaluates a
  window's input inside the outer group-by context, so both inner windows re-run
  once per obligor group: per-row cost stops being a function of row count and
  becomes a function of row count times group count. It first shipped in
  **v0.3.27** on 2026-08-28 and was present through **v0.3.32**.

  Measured 2026-09-04, same machine, back to back, `CreditRiskCalc.calculate()`
  on the repository's 100k-counterparty synthetic book (373,568 result rows, CRR
  standardised):

  | | v0.3.26 | v0.3.32 |
  |---|---|---|
  | classifier stage | 495 ms | 5,640 ms |
  | total run | 11.8 s | 18.6 s |

  With only that one function reverted, v0.3.32 measured **9.4-11.3 s** across
  three runs against **9.5-11.8 s** for v0.3.26, so the function accounts for the
  whole regression and nothing else in the release range does. The expression
  alone, in one `with_columns` at 800k legs: **46 ms** in the v0.3.26 form
  against **45,851 ms** in the shipped form, growing roughly **4x per row
  doubling**. And the decisive control — **each window alone costs ≤151 ms at
  400k rows**, so neither window is expensive and only the nesting is. A user
  reported a real book going from under one minute to over three; the measured
  curve predicts that at roughly 1.7M legs, which is a prediction about their
  shape rather than a measurement on their data, and is recorded here as such.
- **Rule**: **Not a regulatory escape.** No RWA figure moves, in either regime,
  on any portfolio. The P1.320 rewrite was regulatorily *correct* — CRR
  Art. 154(4)(c) caps the aggregate nominal exposure to a single individual, so a
  facility's limit must be counted once however many legs it carries — and the
  fix below preserves it exactly. What escaped is cost, not capital.
- **Origin**: `src/rwa_calc/engine/classify/subtypes.py`, commit `8ec7d302`,
  2026-08-15. Released 2026-08-28 in v0.3.27 and live for five releases.
- **Escape class**: `no-gate-exists`. The instrument existed and the assertion
  did not: the CI `benchmarks` job ran `test_classifier_100k` on every push from
  the day the defect landed, recorded the 11x stage regression every time, and
  uploaded it — so `gate-not-run` is the wrong label, because the job *did* run
  and simply had no failure condition to reach.
- **Why every gate missed it**: three independent reasons, none of them a weak
  assertion.

  **Nothing in the estate is big enough for the defect to be visible.** Every
  fixture and golden portfolio is under 40k rows, where the penalty is about
  **60 ms** — comfortably inside the noise of a test run. The defect's signature
  is a *curve*, and a single-point measurement cannot carry one.

  **The tests that cover this function pin behaviour, not cost.** The P1.320 unit
  and acceptance tests assert the aggregate limit is right, and it is right; they
  pass identically on both forms of the expression, before and after. A
  correctness gate cannot fail on a performance defect however thorough it is,
  which is why the gate change below is a *scaling* assertion rather than more
  coverage of the same property.

  **The benchmark job produces a number and compares it to nothing.**
  `.github/workflows/ci.yml`'s `benchmarks` job runs `tests/benchmarks` under
  `-m 'benchmark and not slow'` and uploads `benchmark-results.json` as an
  artifact. There is no baseline, no ratchet and no threshold, so the job cannot
  fail. The 11x classifier regression was therefore *recorded on every run from
  2026-08-15 onwards* and read by nobody. And the marker is deselected from both
  places a developer would otherwise meet it — `pyproject.toml`'s `addopts` for
  the dev loop, and CI's own `test` job — so the only path to the number was
  downloading an artifact from a green build. This is the estate's standing habit
  in its purest form: build the measurement, ship it, wire it to nothing.
- **Gate change**: two, both in this change-set, and they close different halves
  — one measures the cost, one forbids the shape.

  1. **`tests/unit/classifier/test_p1_320_qrre_aggregate_scaling.py`** — drives
     `classify_exposure_subtypes` at **100k and 400k synthetic legs in the
     default dev loop** (no marker, so it is not deselected anywhere) and asserts
     the 4x frame costs **less than 8x** the small one and **under 3 s** in
     absolute terms. The ratio is the assertion that matches the defect's shape;
     the absolute budget stops a uniformly slow machine passing a quadratic
     curve. Its `TestTheMeasuredPathIsLive` class carries the adequacy
     assertions — the window keys are non-degenerate (multi-leg obligors,
     multi-facility obligors, and both null slices present), and the QRRE limb
     both fires and discriminates at each size, anchored to `ExposureClass`
     rather than to a hand-written list — so the file cannot silently degrade
     into timing a dead path. Those assertions hold on the pre-change engine too,
     by design: they are the premise of the timing, not part of it.
  2. **`scripts/arch_check.py` check 21 —
     `check_no_nested_window_expressions`** — an AST scan of `engine/` that fails
     any `.over()` whose **input** contains another `.over()`. It follows
     local-name bindings within one function body, because the shipped defect
     bound the nested expression to a local first and a scan of the call chain
     alone would not have seen it; each name resolves to the last binding that
     **ends strictly before** the outer window's own line, so a self-rebinding
     statement cannot make a window find itself. Only the input is scanned, not
     the partition arguments, since the input is what Polars re-evaluates per
     group. No allowlist. It is contract-tested by
     `tests/contracts/test_nested_window_gate.py`, which pins the check's
     registration in the `arch_check` run, the two flagged shapes (direct nesting
     and nesting through a local), the clean two-step remedy, and — the reason
     the source-order rule exists at all — the real **false-positive shape in
     `engine/supporting_factors.py`**, whose single legitimate window sits in a
     statement that rebinds the frame name and which a source-order-blind
     resolver flags as nested against itself.
- **Verified red**: taken on this worktree at `cb59e53c` with the two new test
  files present and **before** the engine rewrite, so both gates are observed
  failing against the code that actually shipped.

  The scaling test, `2 failed, 4 passed in 19.94s` — the ratio limb and the
  absolute limb, from the same pair of measurements:

  ```
  test_classifier_cost_scales_linearly_in_row_count
      assert 18.3 < 8.0
      (100,000 rows: 0.281s -> 400,000 rows: 5.129s)

  test_classifier_stays_within_the_absolute_budget_at_scale
      assert 5.129 < 3.0
  ```

  The contract test was `10 failed in 7.96s` before check 21 existed, which is
  the trivial red. The one that matters came next: with the check implemented and
  the engine still on the shipped expression, it named **exactly one violation in
  the whole engine tree** —

  ```
  src\rwa_calc\engine\classify\subtypes.py:374: nested Polars window -- this .over()'s
  input contains another .over(), which Polars re-evaluates once per outer group.
  Compute the inner result as its own column in a preceding with_columns and read it
  back with pl.col()
  ```

  — with the contract suite at `1 failed, 9 passed`, the single failure being
  `test_engine_has_no_nested_window_expressions`. A check that finds one instance
  and no others across the engine tree is the useful outcome: it is neither
  vacuous nor a false-positive generator, and the one shape that could have made
  it the latter is pinned as a test.
- **The fix, stated narrowly**: the same expression tree, split across two
  `with_columns`. The per-leg deduplicated contribution is materialised as the
  scratch column `_qrre_deduped_limit`, the obligor sum reads it back with
  `pl.col()`, and the helper is dropped before the stage returns, so the classify
  exit schema is unchanged. After the rewrite the same measurement gives
  **0.095 s at 100k rows and 0.382 s at 400k, a ratio of 4.02x** against a 4x row
  increase. The aggregate is **bit-identical to the shipped form** on a 400k-leg
  frame — 0 mismatches, 20,581 QRRE rows on both sides — and the P1.320 unit and
  acceptance tests pass unchanged. Both `@cites("CRR Art. 154(4)")` and
  `@cites("PS1/26, paragraph 147")` are retained, and the function keeps its
  name so `tests/contracts/data/citation_snapshot.json` does not move.
- **Lesson**: **graduated on the first occurrence, so there is no prose entry.**
  The transferable rule — *a nested Polars window is quadratic in group count,
  and no correctness gate can see it* — is mechanically checkable from the AST,
  which is the strongest form available, so it lands as check 21 with a row in
  the `.claude/LESSONS.md` Graduation ledger rather than as a `Trap / Why /
  Detect` entry that would have to recur before earning a check. The residual
  worth naming, because check 21 does not cover it: **the benchmark job still
  compares against nothing.** Check 21 forbids one known-quadratic shape and the
  scaling test guards one stage; neither would catch a different construct
  slowing a different stage by the same order. Ratcheting `benchmark-results.json`
  against a stored baseline is the general form, and it is not built here.

## 2026-09-05 — A matched short-dated interbank pair lost its whole netting benefit to a mismatch that did not exist

- **Defect**: an F-IRB loan to an institution, fully offset by a negative-balance
  deposit under one on-balance-sheet netting agreement, in the same currency and
  with the SAME maturity date, reported LGD 45% and full RWA. `on_bs_netting_amount`
  was populated (the pair pooled) and `total_collateral_for_lgd` was 0 (the
  synthetic `NETTING_` cash row was zeroed). Reported by a user; confirmed by the
  operator on 2026-09-05: the shared maturity was under 91 days from the
  reporting date. Measured on an F-IRB institution obligor under CRR, 1m loan
  and 1m deposit: matched at 6 months and 5 years gives LGD* 0.00 and RWA 0;
  matched at 91, 89, 30 and 7 days, and one day before the reporting date, gives
  LGD* 0.45 and RWA 776,751. Basel 3.1 identical. Direct collateral with a
  matched short residual fails the same way (a 0.1-year cash deposit against a
  one-month loan).
- **Rule**: CRR Art. 237(1) — *"a maturity mismatch occurs when the residual
  maturity of the credit protection is **less than** that of the protected
  exposure. Where protection has a residual maturity of less than three months
  and the maturity of the protection is less than the maturity of the underlying
  exposure that protection does not qualify"* (crr.pdf p.232); Art. 238(1) —
  *"Subject to a maximum of five years, the effective maturity of the underlying
  shall be the longest possible remaining time"* — a cap, no floor. PS1/26
  Art. 219(3) routes netting through Art. 237-239 unchanged and Art. 219(2)
  prescribes the treatment for the currency case, so the regime carry-forward
  is word-for-word on the point that matters.
- **Origin**: `engine/crm/haircuts.py::apply_maturity_mismatch` derived the
  exposure residual as `.clip(lower_bound=0.25, upper_bound=5.0)` and then asked
  `coll_maturity < _exposure_maturity_years`. The collateral residual was not
  floored, so any matched pair under 0.25 years (91 days on the /365.25 basis)
  compared as protection-shorter-than-exposure, entered the gate chain, and hit
  the `< 0.25` three-month zero. A past-dated pair has a negative residual on
  both sides and fails the same comparison. The floor was there to keep the
  scaling denominator `T − 0.25` positive, but the scaling branch is reached only
  with `t >= 0.25` and `t < T`, where the denominator is positive on its own. The
  guarantee twin (`engine/crm/guarantees.py::_apply_maturity_mismatch_to_guarantees`,
  P1.232) had already been rewritten to compare raw residuals and carries a
  comment recording that the collateral twin still floored — the divergence was
  known and never closed.
- **Escape class**: `path-never-exercised`. The estate's netting fixtures
  (P1.238, P1.241, `reporting_netting_portfolio`, `r1_negative_gross`) all carry
  deposits maturing months or years out; the P1.241 "matched" control is a
  six-year deposit against a five-year loan. No fixture anywhere had a matched
  pair inside three months, which is the ordinary tenor of interbank money. The
  one unit test that mentioned the floor, `test_exposure_maturity_floored_at_0_25`,
  covered only collateral LONGER than a one-month exposure (factor 1.0 either
  way), so it documented the clip without ever exercising the matched limb.
- **Why nothing else would have caught it**: the treatment was silent —
  `ERROR_MATURITY_MISMATCH` (CRM002) was declared in `contracts/errors.py` and
  produced nowhere, so a zeroed deposit left no record; the supervisory
  validation register cannot see LGD* on an F-IRB row that never reaches a
  registered portfolio; and the `lgd` export column carries the unsecured
  supervisory LGD on every F-IRB row, so the number the user read (0.45) was
  the same whether the collateral had been applied or not — only `lgd_floored`
  and the RWA told the two cases apart.
- **Gate change**: (1) `tests/unit/crm/test_maturity_mismatch.py::TestMatchedAndShortDatedProtection`
  — matched pairs at 7/30/60/89/91 days, a past-dated pair, a matched pair with a
  short original term, a genuine sub-three-month mismatch (still zeroed), a
  just-over-three-months mismatch (scales, denominator positive without a
  floor), and the Basel 3.1 twin; the pinning test retitled to
  `test_collateral_outliving_a_one_month_exposure_keeps_full_value`. (2)
  `tests/acceptance/{crr,basel31}/test_art237_matched_short_dated_netting_firb.py`
  on the new in-memory `tests/fixtures/matched_short_netting/` builder — the
  user's shape exactly: F-IRB institution, same currency, same maturity, negative
  balance deposit — asserting `lgd_floored == 0` and RWA 0 at 7/60/89 days and
  past-dated, a six-month control, and a real 30-day-vs-2-year mismatch that
  must stay zeroed AND now raise CRM002. (3) P1.241 gains `matched_short` and
  `matched_past` scenarios in both regimes with the hand-calc corrected (no
  floor on T). (4) `engine/crm/haircuts.py::_record_maturity_mismatch_adjustments`
  produces CRM002 as one rolled-up count per run (zeroed and scaled rows),
  pinned by `tests/unit/crm/test_crm002_maturity_zeroed_warning.py`. Deferred to
  **P1.367**: a registered `RUNS` interbank netting portfolio so Tier 2 and the
  template-cell census see the treatment.
- **Verified red**: `uv run pytest tests/unit/crm/test_maturity_mismatch.py -n 0 -q`
  on the unchanged engine — `8 failed, 13 passed`, every new matched case
  `assert 0.0 == 1.0 ± 1.0e-06` on `maturity_adjustment_factor`; and
  `uv run pytest tests/acceptance/crr/test_art237_matched_short_dated_netting_firb.py -n 0 -q`
  — `5 failed, 2 passed`: `matched_7d`, `matched_60d`, `matched_89d` and
  `matched_past` each `assert 0.0 == 1000000.0` on `total_collateral_for_lgd`,
  and the mismatch control `assert False` on CRM002 presence. The six-month
  control and the no-warning test passed on the same run, which localises the
  defect to the sub-three-month window.
- **Lesson**: the rule's own words are the assertion. "Less than" is a strict
  comparison on the residuals as they are; a floor applied to one side of it
  for an arithmetic convenience elsewhere changed the rule's meaning for an
  entire tenor bucket, and the twin that had been corrected said so in a
  comment nobody acted on. LESSONS C10's question — *"which call site did I
  measure this on, and is there a second one?"* — applies to a comment that
  names its sibling's divergence: a known divergence between twins is a plan
  bullet, not a comment. Second, the silence: a treatment that can remove 100%
  of a protection's value must say so; declaring an error code and producing it
  nowhere is the shape LESSONS B9 warns about, and the 2026-08-12 entry names
  two more codes in the same state.

## 2026-09-05 — A BLOCKER taint finding was recorded as accepted, was not accepted, and sat open on master for three weeks

- **Defect**: `pythonsecurity:S2083` (BLOCKER) on
  `scripts/generate_regulatory_tables.py:703` — the single open code-scanning
  alert on `master` (GitHub alert 35), raised 2026-08-16 and still open on
  2026-09-05. The 2026-08-17 entry above closed this finding by recording it as
  "resolved as **Accepted** in the SonarCloud platform (issue
  `AaAMt-IEKije7nS9AwhB`)". It was not. `master` reports the issue under a
  different key entirely, and it has never been resolved:

  ```
  AZ__l2AI-nu7-4qGDJNX  BLOCKER  OPEN      scripts/generate_regulatory_tables.py:703
  AZ8Ke_9KFFhzEQA0N41T  BLOCKER  ACCEPTED  src/rwa_calc/ui/app/recon_signoff.py:244
  ```

  The second row is the control: an accept in this project does land, and does
  show as `ACCEPTED`/`WONTFIX`. The key named in the record is on neither list,
  so the accept was applied to something else — most likely a branch-scoped
  duplicate on the PR — while the issue on `master` was never touched.
- **Rule**: Not a regulatory escape. No RWA number is affected; the script is
  developer/CI codegen whose only external input is a boolean `--check` flag.
- **Origin**: the closure, not the code. The generator is byte-for-byte the
  version the 2026-08-17 entry analysed, and that analysis was correct — the
  flow really does run from `_splice`'s content read to the write's data
  argument, re-fetched here from today's SARIF and unchanged. What failed was
  the remedy: a platform action with no artefact in this repository was
  recorded as done, in a commit message, a properties note and a test
  docstring, and nothing anywhere could disagree with it.
- **Escape class**: `caught-and-parked`. The gate fired and kept firing; the
  *record* of the finding became its resting place. It is the class whose fix
  targets the register of tolerated findings rather than the output, and the
  register here was three pieces of prose asserting an accept that no one had
  checked. `no-gate-exists` is the near miss and is wrong: SonarCloud caught
  this on the day it was introduced and has reported it on every analysis of
  `master` since.
- **Why every gate missed it**: nothing in the repository can observe a platform
  accept, so "accepted" was unfalsifiable prose. Local gates cannot substitute —
  `ruff` and `arch_check` have no taint model, and the freshness tests measure
  output bytes and were correctly green throughout. CI is also no help by
  design: SonarCloud's finding surfaces as a GitHub *code-scanning alert*, not
  as a failing job, so `master` CI has been green for three weeks with a BLOCKER
  alert open on it. The alert was found by a human reading the security tab.
- **Gate change**: the finding is fixed structurally rather than accepted, and
  the property is gated executably.

  The 2026-08-17 entry concluded "there was never a structural fix to find —
  the flow is the feature", and stopped one step short of its own lesson. The
  flow is indeed the feature: `_splice` must read each target to preserve the
  hand-written prose outside the `GENERATED` markers, and the script must write
  the result back, so the content is file-derived and cannot stop being so. But
  that entry had already named the mechanism — *"a sink can be reported for a
  tainted **argument** rather than a tainted path"* — and the remedy follows
  from it: the content does not have to be an **argument to a call that also
  takes a path**. `main()` now opens the target and writes to the stream, so
  the path-taking call carries only the constant-derived path and a literal
  mode:

  ```python
  with path.open("w", encoding="utf-8") as handle:
      handle.write(targets[path])
  ```

  `tests/contracts/test_docs_freshness.py::test_generator_keeps_spliced_content_out_of_a_path_taking_call`
  parses the generator and fails on any `write_text` / `write_bytes` call, so
  the shape cannot come back. The `S6549 / S2083` note in
  `sonar-project.properties` records the remedy, drops the false claim, and now
  carries the one-line command that makes any *future* accept falsifiable:

  ```
  gh api repos/OpenAfterHours/rwa_calculator/code-scanning/alerts/<n> --jq .state
  ```

  An accept remains legitimate where the path genuinely is the trust root
  (`recon_signoff.py` above). What is no longer legitimate is recording one
  without verifying it landed.
- **Verified red**: the new gate run against the pre-fix generator restored
  from `master` (`45f5b315`) fails on the flagged line itself —

  ```
  AssertionError: scripts/generate_regulatory_tables.py hands its rendered
  content to a path-taking write call:
    line 703: .write_text(...)
  ```

  — and passes on the fix, with `tests/contracts/test_docs_freshness.py`
  6 passed. The closure claim is independently red too: the anonymous
  SonarCloud query above (no credentials needed) returns `OPEN` for the
  generator's issue against a record that said `Accepted`, and
  `gh api .../code-scanning/alerts/35 --jq .state` returns `open` with
  `dismissed_at: null`.
- **Lesson**: *a remedy that leaves no artefact in the repository is not closed
  until something outside the repository has been asked.* The closing rule
  already says a defect is closed by its escape-log entry rather than its fix
  commit — this entry is the case where the escape-log entry itself was the
  resting place, because its named gate change was an action in another system
  that nobody verified. Where a fix is a platform action, the entry must carry
  the query that proves it, and the query must be run. Second, and narrower:
  when an analysis correctly identifies a mechanism but concludes no fix
  exists, re-read the mechanism for the remedy it implies. "The sink is
  reported for a tainted argument" and "there is no structural fix" cannot both
  be true — the first names exactly what to remove.

---

## 2026-09-08 — C 08.06's placement block was reported as a population block, blaming the one mapping that was correct

- **Defect**: a firm mapping a mixed legacy extract for return reconciliation —
  SA, FIRB and AIRB rows alongside its specialised-lending book — was told:

  ```
  your mapping cannot produce this template — its approach labels
  (advanced_irb, foundation_irb, standardised) fall outside the population it reports
  ```

  Their extract *did* carry slotting, correctly mapped;
  `present_approaches` contained `slotting` while that sentence was on screen.
  The real cause was elsewhere entirely: the SL columns carried a placeholder
  (`"N/A"`) on the non-slotting rows, which put `sl_type` and
  `slotting_category` outside the engine vocabulary and made
  `_vocabulary_permits` refuse C 08.06 on `_SLOTTING_PLACEMENT_MAPPINGS`. The
  message named `[components.approach]`, the one table already right, and said
  nothing about the two `[carriers.*]` tables that were wrong.

  **And the block itself was wrong, which the first pass at this entry missed.**
  Told the placeholders were the cause, the firm cleared them and was refused
  again. `_label_facts` measures the placement columns' vocabulary over the
  WHOLE ledger, so a value on a row C 08.06 can never read — its population is
  slotting-only — was refusing the template. The rows carrying the placeholder
  were exactly the rows the template excludes. Naming the cause correctly is
  worth nothing if the cause should not have been a cause.
- **Rule**: not a regulatory escape — no RWA number is affected. C 08.06 / OF
  08.06 (Reg (EU) 2021/451 Annex II; PS1/26 Annex I/II) simply went unproduced
  on the compare surface, with a reason that sent the analyst the wrong way.
- **Origin**: `LedgerCoverage.blocking_labels` is a set subtraction —
  `present_approaches - TEMPLATE_POPULATION_LABELS[template_id]` — so on a mixed
  extract it is non-empty **whatever** made the template unreachable. Its
  docstring anticipated exactly this and guarded one case ("or when it is
  blocked by a missing COLUMN instead — a different fix"), but the placement
  block is a *third* cause and was added to `_vocabulary_permits` without a
  matching accessor. `ui/views/return_recon.py::_template_block` then walked
  columns → labels, found columns empty, and printed the subtraction.
  `_warn_unreachable` had it right on the same coverage record and in the same
  run — the log said *"invalid or null slotting placement values in sl_type,
  slotting_category"* — so the two surfaces disagreed about the cause, and only
  the one nobody reads was correct.
- **Escape class**: `no-assertion-of-presence`, in its diagnostic form. Every
  gate asserted the *block* was present and none asserted the *reason* named the
  cause. `tests/unit/analysis/test_legacy_ledger.py` covered all four placement
  blocks and asserted `blocking_columns("c08_06") == ()` — pinning that this is
  not a column problem, one step from the defect, without ever asking what the
  surface says instead. `no-gate-exists` is the near miss and is wrong: the
  gates existed and ran green; they were pointed at reachability rather than at
  the sentence.
- **Why every gate missed it**: the fixture had the right shape all along —
  `_LEGACY_ROWS`'s `Approach` column is `SA, SA, AIRB, AIRB, FIRB, SA, SA,
  SLOT, SLOT, SLOT`, precisely the mix that makes the subtraction misfire — so
  this was never `path-never-exercised`. Both existing placement tests ran over
  it and passed. The UI test file tests `_template_block`'s siblings
  (`test_an_unreachable_template_is_still_offered_with_the_blocking_columns`)
  but only that a `blocked_reason` is *non-empty*, which the wrong sentence
  satisfies. Nothing anywhere compared the two surfaces' accounts of one
  coverage record, which is what would have caught it: `_warn_unreachable` and
  `_template_block` are the same decision written twice.
- **Gate change**: the cause becomes a named thing the analysis layer owns, so a
  surface cannot invent its own answer.
  `LedgerCoverage.blocking_placement()` (`src/rwa_calc/analysis/legacy_ledger.py`)
  returns the placement mappings the refusal keyed on; `blocking_labels()`
  returns `()` when placement is the cause, so it can no longer misattribute
  through either of its two callers — nor through a third written later —
  rather than only through the one surface that was reported;
  and `_warn_unreachable` now reads the accessor instead of recomputing the
  intersection inline, so the log and the UI cannot drift apart again. The UI
  gains the matching branch, ordered columns → placement → labels.
  Regression gates: `test_a_placement_block_does_not_blame_the_approach_labels`
  (all three placement carriers; asserts `slotting` *is* in
  `present_approaches` while the block stands) and
  `test_a_slotting_placement_block_names_the_carriers_not_the_approaches`.

  **Second change, for the block itself**: the refusal is now scoped to the
  slotting book, matching the scoping the null check already had. The placement
  scan counts rows of the slotting population whose discriminator is null *or*
  out of vocabulary, and `LedgerCoverage.invalid_placements` carries that set;
  `_vocabulary_permits` keys on it instead of on the whole-ledger
  `unmapped_labels`. The whole-ledger measurement is still REPORTED — C 07.00's
  rows 0021-0023 read `sl_type` off SA rows, so an unmapped value there is worth
  naming — so nothing diagnostic is lost and only the refusal narrows. An
  unmapped blank now renders `<blank>` instead of a hole in the remedy line,
  because a blank is precisely what an analyst produces when told to clear a
  placeholder. Gate:
  `test_a_placeholder_on_the_non_slotting_rows_does_not_block_c08_06`, over five
  placeholder shapes including the empty and whitespace strings.

  Note what did NOT change: every pre-existing block test targets a slotting row
  (index 7 or 9 of `_LEGACY_ROWS`) and all still fire. That is the evidence the
  scoping is narrow rather than merely permissive — had the fix been "stop
  blocking", those tests would have gone green-by-deletion.
- **Verified red**: both gates were run against the unfixed tree first. The UI
  gate reproduces the reported sentence verbatim —

  ```
  AssertionError: assert 'sl_type' in 'your mapping cannot produce this template —
  its approach labels (advanced_irb, foundation_irb, standardised) fall outside
  the population it reports'
  ```

  — and the analysis gate fails `AttributeError: 'LedgerCoverage' object has no
  attribute 'blocking_placement'` on all three parameters. The over-refusal gate
  was run red too, on all seven of its parameters:

  ```
  AssertionError: assert 'c08_06' in frozenset({'c07_00', 'c08_01', 'c08_03'})
  ```

  After both fixes, `tests/unit/analysis/`, `tests/unit/ui/`, `tests/unit/api/`
  are 1037 passed and `tests/contracts tests/integration` 1510 passed.
- **Lesson**: *a derived explanation must be refused when it is not the reason,
  not merely computed when it is.* `blocking_labels` answers "which approaches
  are not in the population" — a question with an answer on almost every mixed
  extract — and the caller treated a non-empty answer as evidence it was the
  cause. Where several causes can block one outcome, each needs its own
  accessor, and the accessors need to be mutually exclusive at the source
  rather than by call order in each consumer; otherwise every new consumer
  re-derives the precedence and one of them gets it wrong. The tell was
  available for free: two surfaces printed different causes for the same
  coverage record in the same run.

  *Second, and the one that cost the user a second round trip:* **a comment
  admitting a check over-reports is a defect report, not a caveat.**
  `_label_facts` carried, in capitals, the sentence "it can over-report on an
  extract that reuses one source column across approaches" — an accurate
  description of this exact escape, written before it happened, directly above
  the code that caused it. It read as a documented trade-off ("conservative in
  the right direction") because the cost was invisible: an over-report on a
  *reachability* check is not a noisy warning, it is a template silently
  withheld. Conservatism is only free where the failure mode is a false alarm;
  where it is a refusal, "conservative" and "wrong" are the same thing, and the
  scoping that made it correct was three lines and available all along. When a
  comment says a check may fire on rows the consumer cannot read, ask what
  firing costs before accepting it.

## 2026-09-08 — The C 07.00 exposure-class axis was our own vocabulary, and the register's scope resolution summed two of our sheets into the class total it was checking

- **Defect**: a user reading the COREP output asked why `retail_mortgages` was
  appearing as an exposure class on C 07.00, since it is not one. They were
  right. C 07.00 and OF 07.00 keyed their **sheet (z) axis** on this repo's
  internal `ExposureClass` values instead of on the **Art. 112(1)** classes the
  templates index. `reporting/kernel/bases.py::sheet_axis` builds the axis as
  `data[class_col].drop_nulls().unique()`, so whatever string the sealed class
  carrier happens to hold becomes a sheet, with no membership test anywhere
  between the classifier and the submission.

  So `corporate_sme` opened a sheet beside `corporate`, and `retail_mortgage` /
  `residential_mortgage` / `commercial_mortgage` opened three sheets for the
  single class (i). **The Art. 112(1)(g) and (i) class totals were therefore
  reported nowhere**, and row 0020 "of which: SME" was null on the very sheet
  that should have carried it. Measured on the b31 estate before the fix: sheet
  `corporate` r0010 = 8,000,000 with r0020 NULL, beside a separate
  `corporate_sme` sheet of 500,000; `retail_mortgage` 400,000 beside
  `commercial_mortgage` 10,000,000 with no class-(i) total anywhere. Two further
  non-conforming keys were reachable in production and hit by no fixture:
  `retail_qrre` and `residential_mortgage`. Fixed in **PR #497** (`eb546935`,
  merged as `f42cf9c4`); after it `corporate` reports 8,500,000 with r0020 =
  500,000, and `real_estate` 10,400,000 split across r0330 / r0340.
- **Rule**: CRR Art. 112(1)(a)-(q) — the class list the C 07.00 z-axis indexes.
  COREP Annex II ¶47 and PS1/26 Annex II ¶47 both require the total and each
  exposure class in a separate dimension, and ¶56 assigns them in the
  Art. 112(2) Table A2 order (checked against
  `ps1-26-annex-ii-reporting-instructions.pdf` p.77 by the review that filed
  P5.65; not re-extracted for this entry). The published rule the axis broke is
  EBA `v4240_i` — ERROR, live —
  `{C 02.00, r0130, c0010} == {C 07.00.a, r0010, c0220, s0008}`.
- **Origin**: two places, and the second is why it survived.
  `reporting/corep/c07.py` keyed the sheet off the sealed class directly, and
  `reporting/validations/scope.py` then declared **the same wrong axis to the
  validator**: `_C07_SHEETS` z0008 held `("corporate", "corporate_sme")`, z0009
  `("retail_other", "retail_qrre")` and z0010 the three mortgage classes, with
  the same three shapes on the `_OF07_SHEETS` twin. Standing since C 07.00
  acquired a sheet axis. Found by a user reading the output.
- **Escape class**: `test-shared-the-assumption`.
  `tests/unit/reporting/corep/test_c07.py` covered the sheet axis and passed
  while indexing three keys — `secured_by_re_residential`,
  `secured_by_re_commercial`, `secured_by_re_property` — that are **not
  `ExposureClass` members at all**. Production and its tests were written from
  one invented vocabulary, so both sides agreed and both were wrong. The class's
  prescribed fix, *re-anchor to a source of truth*, is exactly what shipped:
  `tests/contracts/test_c07_art112_sheet_axis.py` anchors every assertion on
  `domain.enums.ExposureClass`, on the sibling template's `C02_00_SA_CLASS_MAP`,
  and on the published z-axis in `SHEET_INDEX_MAPS` — three things that cannot
  drift with `C07_00_SA_SHEET_MAP`.

  **The register limb carries no class, and forcing one would prescribe the
  wrong fix.** The supervisory register did not fail to catch this; it converted
  it into a pass (below). That is a defect *in* a gate, which this file's own
  preamble says to leave unclassed — and it is the **second** instance of the
  shape the 2026-08-09 ratchet entry conditionally named `gate-unfit`, a gate
  measuring something that is not the quantity that matters. That entry said one
  instance is not a taxonomy. Two may be, and the naming is the operator's call;
  the difference worth recording is that the first was caught by adversarial
  review *before* its gate shipped, while this one shipped, ran green, and
  masked a live defect for as long as C 07.00 has had a sheet axis.
- **Why every gate missed it**: the strongest gate in the estate was
  structurally incapable of binding, and its green was manufactured by the
  defect itself. `reporting/validations/scope.py::resolve_sheet_codes` returns
  **every** `bundle_key` a published z-code names, and the evaluator then
  aggregates the rule's reference across all of them
  (`reporting/validations/evaluate.py::_sum_cells`, whose own docstring names
  this exact case: *"or from a publisher sheet code that maps onto more than one
  of our sheets"*). With z0008 holding two keys, the live ERROR rule `v4240_i`
  compared C 02.00 row 0130 against **the sum of two of our sheets** — a figure
  appearing in no submitted workbook. A faithful pre/post comparison of the
  whole register is identical in both states: **27 broken / 4 uncovered / 188
  vacuous** either way, not one rule outcome moved. Corroborating that from the
  other side, `eb546935` does not touch
  `tests/expected_outputs/reporting/validation_known_breaks.json` at all. The
  multi-key mapping did not merely fail to catch the defect; **it masked it.**

  Nothing else was positioned to see it either.

    - **The goldens pinned it.** The pre-fix estate carried
      `corep__c07_00__corporate_sme.ndjson` and
      `corep__c07_00__retail_mortgage.ndjson` as golden files — one per wrong
      sheet — so the golden gate was green *because* it had recorded the wrong
      axis. Goldens ratchet against change, not against conformance, and a wrong
      axis presents to them as a set of filenames.
    - **The coverage ratchets are blind to it by construction.** The cells were
      populated and the rules bound; an axis error redistributes figures across
      sheets without nulling a cell or un-binding a rule, so no liveness or
      binding-rule metric moves (first entry in this file).
    - **The two unfixtured keys fail open.** A sheet we emit that no z-code
      addresses resolves to `sheet_not_emitted`, and every rule scoped to it is
      skipped rather than failed — so `residential_mortgage` and `retail_qrre`
      would have cost coverage silently rather than reddening anything.
- **Gate change**: the invariant is graduated executably in two halves that
  measure different things, and the wrong axis is additionally caught in
  positive form.

  **`scripts/arch_check.py` check 22 — `check_sheet_code_single_bundle_key`**,
  registered in `main()` so it runs on every commit through the pre-commit hook.
  An AST scan of `reporting/validations/**/*.py`: every `SheetCode(...)` — and
  any call passing `bundle_keys=` at all, which is what catches
  `replace(entry, bundle_keys=...)` — may carry **at most one** bundle key. It
  is unconditional and has **no allowlist**, which the estate can afford because
  no map violates it after #497; measured population **67 `SheetCode` entries
  across all four maps, zero violations**. It walks whole modules, so a map
  built inside a builder function or a class body is still seen, and it fails
  loudly rather than silently if it finds zero `SheetCode` literals or if
  `reporting/validations/` moves out from under it — an unmeasured invariant
  reads exactly like a satisfied one.

  Two cardinalities stay legal, deliberately. An **empty** tuple is a skip, not
  a zero (z0012 and s0015 use it; filed as P2.55 and P2.54). And the **reverse**
  shape — several z-codes onto one of our sheets — is the DPM's Art. 147(2)(d)
  IRB axis being genuinely finer than ours (z0013 SME and z0014 non-SME both
  address our single `retail_mortgage` sheet), made safe by the existing
  `sheet_scope_not_closed` refusal. A "simplification" to a 1:1 axis would break
  the IRB templates. `_C08_SHEETS` / `_OF08_SHEETS` were clean before #497 and
  after it, which is the evidence the invariant is aimed at the one direction.

  **`tests/contracts/test_sheet_index_bundle_key_cardinality.py`** carries the
  same invariant over the map the evaluator actually resolves, rather than over
  source literals, and pins the reverse shape and its closure guard beside it so
  neither can be removed without the other being read. Its last limb asserts the
  arch-gate half exists **and is dispatched by `main()`**, locating the check by
  what it reads rather than by its name — a guard that is built and never wired
  is this estate's dominant meta-pattern, and it is why `arch_check` grew check
  20.

  **`tests/contracts/test_c07_art112_sheet_axis.py`** is the positive form: the
  C 07.00 sheet axis must be in 1:1 correspondence with the C 02.00 SA class
  rows, since COREP Annex II §1.3.1 makes C 02.00 rows 0070-0211 identities
  against the C 07.00 sheet for the same Art. 112(1) letter. So the class is now
  caught two ways — at pytest time by the axis correspondence, at arch-gate time
  by the cardinality invariant — and the two are anchored on different sources.

  The axis review that produced this entry also filed **P5.65** (this
  graduation) plus **P1.371**, **P1.372**, **P2.53**, **P2.54**, **P2.55** and
  **P5.66**: further Art. 112(1) axis gaps that the fix exposes rather than
  causes, none of them closed here.
- **Verified red**: the shipped check run against the pre-fix source produces
  **6 violations** — z0008, z0009 and z0010 in each of `_C07_SHEETS` and
  `_OF07_SHEETS` — and **0** on the current tree:

  ```
  scope.py:143: _C07_SHEETS sheet code '0008' maps to 2 bundle keys
  (corporate, corporate_sme). resolve_sheet_codes returns EVERY key for a scoped
  code, so the rule evaluator aggregates the publisher's reference across all of
  them and asserts against a figure that appears in no submitted workbook ...
  ```

  The sample is `tests/contracts/data/scope_pre_art112_class_axis_fix.py.txt`,
  verbatim `eb546935^:src/rwa_calc/reporting/validations/scope.py`, so the red is
  reproducible from the repository rather than only from history; it was also
  reproduced independently straight from `git show` while this entry was
  written. The measured population is **67 in both states**, which matters — the
  red is a change in *cardinality*, not in how much the check can see.

  The contract file's limb 3 runs the identical predicate over those pre-fix
  entries transcribed verbatim, carrying z0007 unchanged as a single-key
  control, so a predicate that flagged every entry or none of them fails there.
  And its companion holds the requested z-code and the emitted sheet set fixed
  while varying only the map, showing the pre-fix entry handing the evaluator
  both `corporate` and `corporate_sme` where the live one hands it one — the
  masking measured rather than argued.
- **Lesson**: *a gate that normalises its input before asserting on it will
  report the normalisation as a pass.* Summing a multi-cell reference is a
  reasonable reading — `_sum_cells` documents it as "the only additive reading"
  — and it quietly reassembled the class total the workbook had lost, so the
  register asserted against a correct figure the submission did not contain.
  Where a validator canonicalises its input, the canonicalisation is part of the
  assertion and needs a gate of its own; here that gate is a cardinality
  invariant on the mapping, not a check on any number.

  Narrower, and the reason this was a user's finding rather than a test's: **a
  template's axis is a published vocabulary, not a free string.** `unique()`
  over a sealed column produces an axis-shaped object that is not an axis, and
  once one exists the tests written against it inherit its vocabulary — which is
  how `secured_by_re_property`, a string belonging to no enum in the repository,
  came to sit in a passing test asserting on a regulatory return.

---

## 2026-11-13 — Basel 3.1 OF 09.02 reported its RWEA in a column the template does not have, and three tests said that was right

- **Defect**: the Basel 3.1 layout of OF 09.02 (geographical breakdown, IRB)
  carried the risk-weighted exposure amount in column **0125** and had no column
  **0110**. The published template is the reverse: its column codes run
  `… 0105, 0107, 0110, 0120, 0130` — one RWEA column, 0110, and no 0125 (PS1/26
  Annex I, "OF 09.02", header row of codes; the Bank of England taxonomy v4.1.1
  agrees). 0125 is the CRR column "after supporting factors". So every IRB
  return wrote its country RWEA where a filing has no cell for it, and left
  empty the cell the Bank's rules read. Measured over the Basel 3.1 matrix: 24
  non-zero figures with no place in the taxonomy, across seven portfolios.
- **Rule**: `boe_b0278` and `boe_b0296` (ERROR — OF 09.02 country-total RWEA for
  institutions and for qualifying revolving equals the matching OF 08.01 sheet's
  column 0260). Both read OF 09.02 c0110 as unreported, so zero, against a real
  figure. Nine v4.0.0 rules over c0110 were not evaluated at all.
- **Origin**: `src/rwa_calc/reporting/corep/templates.py`,
  `B31_C09_02_COLUMNS`, under the comment "adds 0107 (defaulted EV), removes
  0110/0121/0122". The supporting factors do go; the surviving RWEA column was
  taken to keep the CRR "post" code, as it does on OF 07.00, OF 08.01 and
  OF 09.01. On OF 09.02 the Bank kept the "pre" code instead.
- **Escape class**: `test-shared-the-assumption`. Five tests asserted the wrong
  layout in so many words: `test_b31_column_refs` listed `…, "0120", "0125",
  "0130"`; `test_b31_removes_supporting_factor_columns`,
  `test_no_supporting_factor_columns` and
  `test_b31_has_no_supporting_factor_columns` each asserted `"0110" not in`
  the Basel 3.1 columns; and the acceptance test
  `test_basel_31_declares_no_supporting_factor_columns` asserted the "pre"
  column absent on every template. All five were written from the same
  sentence as the layout.
- **Why nothing else would have caught it**: the supervisory register runs the
  published rules on our frames by column code, and a rule whose column does
  not exist is `NOT_EVALUATED`, not broken — the nine rules were simply counted
  in `never_evaluated_rules`. The goldens pin whatever layout is generated. The
  only thing with an independent idea of the layout is the taxonomy pack, which
  is compiled from the Bank's own files, and it was not in the repository
  until the filing package was built.
- **Gate change**: the filing-mapping ratchet
  (`scripts/filing_mapping_report.py --check`) — the gate that found it — holds
  the result two ways. `unplaced_by_reason` no longer carries
  `c09_02|column_not_in_taxonomy`, and no cell of that breakdown may rise, so
  the column cannot come back. And the ratchet gained **`error_rule_breaks`**
  with a per-rule breakdown (`error_rules_by_rule`), added with this entry: the
  Error-severity rules of the v4.1.1 rule book that a placed return breaks, as
  (rule, portfolio) pairs, none of which may rise. The five tests are
  re-anchored to the published template and cite it.
- **Verified red**: `uv run pytest tests/unit/reporting/corep/test_c09_02.py -q -n 0`
  with the tests re-anchored and the layout unchanged — `4 failed, 48 passed`,
  the new value test failing with
  `polars.exceptions.ColumnNotFoundError: "0110" not found`. And
  `uv run python scripts/filing_mapping_report.py --check` with the new metric
  and the old baseline:
  `[FAIL] the baseline does not bank error_rule_breaks, so nothing holds it`.
  After the fix the same script, against the baseline banked before it, reports
  what moved and refuses it until read:
  `[FAIL] Error-severity rule boe_b0284 is broken on more portfolios: 0 -> 2`
  (and four more).
- **What the fix moved, rule by rule** (LESSONS C4 — never a delta alone):
  `boe_b0278` and `boe_b0296` now hold. `boe_b0284`, `boe_b0293`, `boe_b0302`,
  `boe_b1055` and `boe_b1060` now break. Those five are the RWEA members of the
  "OF 09.02 country total = OF 08.01 sheet" family, whose exposure members were
  already breaking because the OF 08.01 corporate and retail sheets are not
  placed; they went unevaluated only while the OF 09.02 side was empty too. On
  the template-level register two rules became reachable and break:
  `boe_b0303`, whose v4.0.0 text lists columns `0010; 0110` against a sum of
  RWEA and which the Bank withdrew in v4.1.1, and `boe_b0908`, a
  Warning-severity plausibility check that exposure value exceeds RWEA. Both
  are in `validation_known_breaks.json` with measured reasons.
- **Lesson**: a regime change that removes a pair of columns does not say which
  code the survivor keeps, and the answer is not uniform across one family of
  templates. Read the code row of the published template; do not infer it from
  the sibling templates.

## 2026-11-13 — OF 08.07 reported a share of nothing as 0.0, and the register's own reason for tolerating the broken rule said there was no answer to report

- **Defect**: on OF 08.07 / C 08.07 (scope of use of the IRB and SA
  approaches), columns 0030, 0040 and 0050 are the shares of a roll-out class's
  exposure under permanent partial use, under a roll-out plan and under the IRB
  approach. Each is defined as a quotient over the row's column 0020 (PS1/26
  Annex II §3.3.10.2: "Institutions shall calculate this percentage by
  dividing (1) by (2)", (2) being "the total exposure value for all exposures
  in that roll-out class as disclosed in column 0020"). On a class the firm
  has no exposure to, column 0020 is zero and there is no quotient — and the template reported `0.0` in all three cells. A return
  holding those cells asserts three measured shares that total zero.
- **Rule**: `boe_b0778` (ERROR, v4.1.1 PRA001 —
  `sum({OF 08.07, c: 0030; 0040; 0050}) = 1` on each roll-out row) and its CRR
  twin `v09796_m` (WARNING). Under the gateway's evaluation a reported 0.0 is
  a fact, so the rule binds and fails; an unreported cell does not bind.
  Measured with the taxonomy-faithful engine: broken on **all thirteen**
  Basel 3.1 portfolios, SA-only ones included.
- **Origin**: `src/rwa_calc/reporting/corep/c08_07.py` — `_pct_ppu`, `_pct_irb`
  and `_c08_07_rollout_pct` each guarded the division with
  `if total <= 0: return 0.0` (and the expression form with
  `.otherwise(0.0)`). The guard was written to avoid a division by zero and
  chose a number where the template has none.
- **Escape class**: `caught-and-parked`. The supervisory register *did* fire:
  `b31/boe_b0778` and `crr/v09796_m` sat in `known_broken_rules` on every
  portfolio, under the reason "limit of the published rule, not of our output
  … A row with no exposure admits no partition — 0/0 has no answer — and the
  rule carries no emptiness guard". The reason states the fix (no answer) and
  draws the opposite conclusion (so the rule is at fault). It could not have
  drawn the right one from what it measured: the template-level engine
  zero-fills an empty cell, so to it `0.0` and "not reported" are the same
  number and the rule fails either way. Two unit tests
  (`test_c0807_zero_ead_class`, `test_zero_denominator_row`) pinned `0.0` and
  share the assumption, but they are not why it shipped — the register entry
  is.
- **Why nothing else would have caught it**: every other gate reads our frames
  with the register's zero-fill, or pins the generated value. The difference
  between an empty cell and a zero exists only in a filed instance, and only
  an engine that evaluates rules over reported facts can see it.
- **Gate change**: `error_rule_breaks` in the filing-mapping ratchet
  (`scripts/filing_mapping_report.py --check`,
  `scripts/filing_mapping_baseline.json`). It runs the Bank's v4.1.1 rules on
  the canonical return with the gateway's semantics — the engine whose
  verdicts are pinned to Arelle's — and no rule's portfolio count may rise;
  `boe_b0778` is banked at zero. The two unit tests are re-anchored to the
  instruction text, and `test_the_three_shares_total_one_wherever_they_are_reported`
  holds the rule itself on the generated frame. The register entries stay, with
  their reason rewritten to say what they now are: an artefact of the
  zero-fill, owned by the retirement of the template-level engine.
- **Verified red**: with `c08_07.py` restored to its committed text and
  everything else in place,
  `uv run python scripts/filing_mapping_report.py --check` reports
  `[FAIL] error_rule_breaks rose: 119 -> 132 (may not rise)` and
  `[FAIL] Error-severity rule boe_b0778 is broken on more portfolios: 0 -> 13 (no rule's count may rise)`;
  `uv run pytest tests/unit/reporting/corep/test_c08_07.py -q -n 0` reports
  `3 failed, 58 passed` (the two re-anchored tests and the new one). With the
  fix: `[OK] no metric moved` and `61 passed`.
- **What the fix moved, rule by rule**: `boe_b0778` 13 → 0 portfolios. No other
  rule's count moved; `placed_cells`, `unplaced_figures` and
  `structure_findings` are unchanged. `boe_b0779` (row 0260 equals the sum of
  rows 0180–0250, read on column 0050) still breaks on four portfolios and is
  **not** this defect: column 0050 is a ratio, the instruction text scopes the
  row sum to "columns 0060-0150", and the two rules cannot both hold on that
  column. It stays in the register as a limit of the published rules.
- **Not fixed here**: Annex II §3.3.10.1 limits OF 08.07 to institutions with
  permission to use the IRB approach; the template is still generated for an
  SA-only run. That is a scope question, not a cell value, and is left open.
- **Lesson**: a register reason that says "there is no answer here" is a
  finding about our output until an engine that can tell "no answer" from
  "zero" has agreed. Where the tolerated rule fails only on empty-denominator
  rows, check what the cell holds before blaming the rule.
- **Discharged 2026-11-16**: the two register entries kept above left the
  register when the template-level engine stopped evaluating a place where none
  of a rule's cells is reported (`9e493a6` for `boe_b0778`, `12aacae` for
  `v09796_m`); see the 2026-11-16 entry on `boe_b0778`.

## 2026-11-13 — Basel 3.1 OF 07.00 reported figures in cells the published template greys out, and a column it does not have

- **Defect**: the Basel 3.1 layout of OF 07.00 (credit risk, standardised
  approach) carried a value in every cell of every row it computed. The
  published template does not: PS1/26 Annex I greys out a large part of the
  grid, and the Bank of England taxonomy (v4.1.1, tables `OF07.00.01.01` ..
  `.05`) holds no data point for a greyed cell. Four families were being
  reported where there is no cell —
  the CRM substitution block (cols 0050–0140) on the risk-weight rows
  0140–0280, visibly the col 0100 inflow and col 0110; every column before the
  exposure value on the counterparty-credit-risk rows 0090–0130; col 0211 on
  rows that are neither a netting-set row nor a risk-weight row; and the ECAI
  breakdown (0230/0235/0240) on most "of which" rows. Separately the layout
  declared a **column 0020**, "Exposures deducted from own funds", which
  OF 07.00 does not have; Annex II §3.2.2 ¶48(b) puts such exposures outside
  the scope of the template. Measured over the Basel 3.1 matrix: 64 non-zero
  figures with no place in a return, on 47 distinct cells, across eleven
  portfolios; over the reference outputs, 447 cells held a value (403 a zero,
  44 a figure) where the template is grey.
- **Rule**: none fires, which is the point. A rule is written over cells the
  template has; a figure in a cell it does not have is not broken, it is
  unfileable. The filing package refuses to write a return that leaves figures
  out, so every SA return was blocked on these.
- **Origin**: `src/rwa_calc/reporting/corep/c07.py::_row_cells` builds "the
  full 24-column surface of one row" for every row, and nothing downstream
  removed any of it. The intermediates are needed — col 0150 on a risk-weight
  row is a formula reached through that row's col 0100 and col 0110, and
  `boe_b0719` decomposes the Total row's col 0150 over those rows — so they
  were computed, and being computed, reported. Column 0020 came from plan item
  P2.12, which added it to both regimes' layouts.
- **Escape class**: `no-gate-exists` for the grey cells, `wrong-premise` for
  column 0020. No gate compared the layout with the template's cell list: the
  supervisory register evaluates rules by row and column code and never asks
  whether a populated cell exists; the goldens pin what is generated. For
  column 0020 the plan bullet was wrong and was faithfully implemented, with
  four tests asserting the column present under Basel 3.1.
- **Gate change**: `tests/contracts/test_of07_published_cells.py` — the layout's
  columns and rows must be the published ones, and the declared grey cells
  (`src/rwa_calc/reporting/corep/of07_published_cells.py`) must equal the cells
  the taxonomy lacks **exactly, in both directions**: a declaration that blanks
  a cell the template has fails as loudly as one that leaves a grey cell
  reported. The declaration rides on every `SheetPlan` (`unreported`) and is
  applied as the last pass (`postpass.blank_unreported_cells`);
  `lineage.describe_cell` describes such a cell as kind `unreported`, so the
  drill-down and the membership and return-reconciliation tie-outs do not
  treat it as a cell of the sheet. `tests/unit/reporting/corep/test_c07_published_cells.py`
  holds that the generator honours the declaration and that the arithmetic
  through the blanked cells is intact. The filing-mapping ratchet banks
  `c07_00|cell_not_reportable` at 5, and no cell of that breakdown may rise.
- **Verified red**: with an empty declaration and the layout unchanged,
  `uv run pytest tests/contracts/test_of07_published_cells.py -q -n 0` —
  `2 failed, 3 passed`: `Left contains one more item: '0020'` and
  `cells the template lacks that are still reported … Left contains 674 more
  items, first extra item: ('0010', '0020')`. The generator tests before the
  pass existed: `6 failed, 5 passed`, e.g.
  `Left contains 34 more items, first extra item: ('corporate', '0230', '0060')`.
- **What the fix moved**: every difference in the regenerated reference outputs
  was classified cell by cell — column 0020 removed (always null), and 447
  cells blanked, all at declared positions; nothing else. `unplaced_figures`
  1001 → 954. No rule's verdict moved on either engine, and the supervisory
  register is unchanged. The coverage ratchet's floor **fell deliberately**:
  `cells_live` 8754 → 8336, because 418 addresses that used to hold a value
  were never cells of the template; the baseline note says so.
- **Not fixed here**, each stated so it is not mistaken for done:
  the five figures still unplaced are memorandum row 0320 on the 'in default'
  sheet — Annex II ¶55 asks for the row there while the taxonomy publishes rows
  0300/0320 on sheets 0001–0004 and 0007–0009 only, the open question recorded
  as P1.377. The **CRR** C 07.00 layout is untouched, column 0020 included: no
  EBA template or taxonomy is held to check it against. And the template still
  has no **Total sheet** (0001), which Annex II ¶47 requires.
- **Lesson**: a generator that computes a row cell by cell will report every
  cell it computes unless something says which are cells. "Which cells exist"
  is a fact about the published template, separate from "what does each cell
  mean", and it needs its own source and its own gate.

## 2026-11-13 — C 07.00 / OF 07.00 was produced without its Total sheet, and the map that names the published sheet codes recorded the gap as design

- **Defect**: the standardised-approach template is required twice over — "The
  information in OF CR SA is required for the total exposure across all
  exposure classes and individually for each of the exposure classes under the
  Standardised Approach. The total figures as well as the information of each
  exposure class shall be reported in a separate dimension" (PS1/26 Annex II
  §3.2.2 ¶47; the C 07.00 instructions say the same). The generator produced
  the class sheets only. The published sheet code 0001 was empty in every
  return under both regimes.
- **Rule**: `boe_b0713` (ERROR, v4.1.1 PRA001 — row 0010 of sheet 0001 equals
  the sum of row 0010 over sheets 0002–0017, on columns 0010, 0030, 0035, 0200
  and 0220). Broken on **eleven** of the thirteen Basel 3.1 portfolios: a sum
  of class sheets against a total that was not reported. On the template-level
  engine the rules scoped to sheet 0001 were not broken — they were not
  evaluated at all.
- **Origin**: `src/rwa_calc/reporting/corep/c07.py` keys its sheets on the
  Art. 112(1) exposure class and nothing else. The gap was known and written
  down: `src/rwa_calc/reporting/filing/sheet_maps.py` declared
  `SheetCode("0001", "Total (all SA exposure classes)", (), …)` — the published
  code, correctly named, with an empty tuple of our sheets — and a register
  reason described it as "z0001 (Total) … carry empty bundle_keys by design (no
  ExposureClass analogue)".
- **Escape class**: `no-assertion-of-presence`. Nothing was wrong on any sheet
  that existed; one sheet was absent, and absence produces no failing rule on
  an engine that evaluates the cells it is given. The empty tuple made every
  rule on the sheet "not evaluated", which every count reported as a property
  of the estate rather than as a hole.
- **Gate change**: presence is now asserted three ways.
  `tests/unit/reporting/corep/test_c07_total_sheet.py` requires the sheet, its
  layout, and every cell to be the sum of the class sheets (empty where no
  class reports — a sum over nothing is not a measured zero).
  `tests/contracts/test_of07_published_cells.py` requires the published code
  0001 to address the generated sheet in both sheet maps, and the rows kept off
  the Total to be exactly those the taxonomy has no cell for on it. And the
  filing-mapping ratchet banks `boe_b0713` at zero portfolios, where no rule's
  count may rise.
- **Verified red**: with the sheet removed from
  `COREPGenerator._generate_all_c07` and everything else in place,
  `uv run pytest tests/unit/reporting/corep/test_c07_total_sheet.py -q -n 0`
  fails on `AssertionError: assert 'total' in {'central_govt_central_bank': …}`
  and `KeyError: 'total'`, and the template index test on
  `assert ['corporate'] == ['corporate', 'total']`. Before the change the
  banked breakdown held `boe_b0713` at 11.
- **How the sheet is built, and why**: `c07_total_sheet` adds the reported class
  sheets cell by cell; it is not a second execution over the whole population.
  Every row is evaluated per sheet over that sheet's own population — the
  real-estate rows exist on the real-estate sheet alone, a substitution inflow
  lands on the protection provider's sheet, each cell reads its own basis — so
  the sum of the sheets is the only total consistent with them, and it is what
  `boe_b0713` states. It has no execution plan, so a cell on it has no
  drill-down; the API and the UI say it is a sum and point at the class sheets
  (`lineage.summed_sheet_reason`).
- **What it cost the readers**: `bundle.c07_00` now holds one sheet that is the
  sum of the others, so anything that adds up every sheet counts each exposure
  twice. One production tie-out and 48 tests did; they read
  `c07_class_sheets(...)` now. The vocabulary guard
  `tests/conformance/test_reporting_class_keys.py` needed more than admitting
  the new key: counting it put the sheet-key maps at 13 class values in 16
  keys, a hair above the discovery floor, where one stray key would have taken
  them out of the check altogether. The key is left out of the ratio, and the
  test plants that typo.
- **What the fix moved, rule by rule** (LESSONS C4):
  on the v4.1.1 engine two rules moved — `boe_b0713` 11 → 0 portfolios, and
  `boe_b0710_1` 0 → 1. On the template-level engine 58 rules changed state and
  none regressed: no rule that passed now fails or goes unevaluated. 36 now
  pass on at least one portfolio where they had asserted nothing or were not
  evaluated, among them `boe_b0713` and the EBA's `v4728_m`; 21 moved from not
  evaluated to holding only at zero. One rule that was vacuous now fails —
  `boe_b0710_1` again.
  `boe_b0710_1` is the `boe_b0710` question (column 0150 against a
  conversion-factor breakdown the instructions define for off-balance-sheet
  items) on memorandum row 0320 of the Total. It is reachable only now: the
  taxonomy publishes rows 0300/0320 on sheets 0001–0004 and 0007–0009, our
  figure sits on the 'in default' class sheet (P1.377), and the Total is the
  first published sheet to carry it. It needs a regulatory reading, not a code
  change; the register records both sides.
- **A reading this corrected**: the register held `boe_b0959`
  (`{r0015} >= {r0010}`) as "a published-rule defect … asserts defaulted >=
  total, which no correct report can satisfy". Its scope is the nine "(-)"
  columns, which are reported as negatives — so it says the defaulted part of a
  deduction is no larger than the whole, and it now **passes** on real
  provisions on the Total sheet of two portfolios. The entry has left the
  vacuous register; the rule was right.
- **A finding it exposed, not fixed here**: `structure_findings` rose 8 → 9 and
  is banked deliberately. The taxonomy makes the Total's RWEA (row 0010, column
  0220) one data point with OF 02.00 rows 0050 and 0060. The Total's figure is
  the SA RWEA; our OF 02.00 row 0050 holds the credit-risk total, because the
  C 02.00 / OF 02.00 row codes are offset from the published ones. That defect
  has its own entry to come; this is it showing on one more cell.
- **Lesson**: an empty tuple with a good comment is a defect with a
  description. Where a published code names something we do not produce, the
  record should be a failing or ratcheted check on its absence, not a sentence
  saying the absence is intended.

## 2026-11-13 — Equity and CIU holdings reached the geographical breakdown with no country, and a test recorded that as the state of things

- **Defect**: C 09.01 / OF 09.01 breaks exposures down by "residence of the
  obligor", "the country of incorporation of the obligor" (PS1/26 Annex II §3.4
  ¶86). An equity or CIU holding was reported on the all-countries sheet and on
  **no country sheet**, although its counterparty has a country in the input.
  The country sheets therefore did not add up to the total. Measured on the
  off-balance-sheet reporting portfolio: country sheets 25,000,000 of original
  exposure against a total of 33,000,000 — the difference one CIU holding whose
  counterparty is in GB; on the main reporting portfolio the gap was the whole
  equity table, 7,000,000.
- **Rule**: `boe_b0904` (ERROR, v4.1.1 PRA001 — on OF 09.01 row 0170, the sum of
  the country sheets equals the all-countries sheet). Broken on both portfolios
  that hold equity or CIU units.
- **Origin**: equity exposures travel beside the unified exposure frame — the
  hierarchy stage converts their currency and passes them on, the equity
  calculator risk-weights them, and they rejoin the main flow only in the
  aggregator. They never pass through the classifier, which is where every
  other exposure acquires its counterparty's attributes
  (`engine/classify/attributes.py`: `country_code` → `cp_country_code`). The
  aggregator derives the reported country from `cp_country_code`; for an equity
  leg there was none.
- **Escape class**: `caught-and-parked`. It was seen, measured and written down
  — in a test. `tests/acceptance/reporting/test_p2_54_ciu_class_o.py` carried
  `test_the_country_sheet_carries_no_equity_table_leg`, whose class docstring
  read "Measured: the equity-table legs reach no country sheet at all … despite
  the obligor carrying `country_code="GB"`", and which asserted both the null
  rows and that the gap between the two sheets "is exactly the equity table".
  It was written honestly, as a tripwire so that assertions aimed at the
  country sheet could not pass vacuously — and it made the defect a passing
  test. No plan item owned it.
- **Gate change**: `tests/acceptance/reporting/test_c09_01_country_total.py`
  asserts the rule itself — the country sheets add up to the all-countries
  sheet on the three money columns, under both regimes — and that the equity
  leg carries its counterparty's country on the ledger. The tripwire is
  inverted into `test_the_country_sheet_carries_the_equity_table_legs`, which
  holds the country sheet to the all-countries one on every equity-table row.
  The filing-mapping ratchet banks `boe_b0904` at zero portfolios.
- **Verified red**: before the fix,
  `uv run pytest tests/acceptance/reporting/test_c09_01_country_total.py -q -n 0`
  failed on `assert [None] == ['GB']` and on
  `assert 25000000.0 == 33000000.0 ± 33` (original exposure),
  `14800000.0 == 22800000.0` (exposure value) and
  `13550000.0 == 16350000.0` (RWEA), under both regimes. After it: `8 passed`.
  The old tripwire, run against the fix, failed as it was written to:
  `C 09.01 [GB] r0140 now publishes [6000000.0, 6000000.0, 28000000.0]. An
  equity-table leg has reached a country sheet`.
- **The fix, and what it deliberately does not do**:
  `engine/hierarchy/enrich.py::attach_obligor_country_to_equity` joins the
  counterparty's country onto the equity exposures in the hierarchy stage. Only
  the country: the other counterparty attributes are not joined, because
  several reporting predicates read them and an equity holding acquiring an
  entity type is a change with its own evidence to bring. And such a leg is
  **not** routed to the "other countries" area, which would also have made the
  rule pass: the instructions reserve that area for supranational organisations
  (¶85–86), and a leg whose country is known is not one.
- **What the fix moved**: no RWA, EAD or risk weight — the acceptance and oracle
  suites are unchanged. Three reference sheets, all C 09.01 `[GB]`: rows 0140,
  0142/0143, 0150 and the total now carry the equity table. `boe_b0904` 2 → 0
  portfolios; no other rule on either engine.
- **Lesson**: a test that asserts a wrong state "so that it cannot go
  unexamined" has examined it and then filed it. A tripwire for a known defect
  needs an owner — a plan item or a ratcheted count — or it is a passing test
  for the defect.

## 2026-11-13 — C 02.00 / OF 02.00 addressed its rows by codes that were not the published ones, and 87 tests read the rows by the same codes

- **Defect**: the own-funds-requirements template was laid out from row
  headings, and its row **codes** were not the publishers' in either regime.
  The credit-risk RWEA was reported at row 0050 where both templates have it at
  0040; the approach totals at 0220 / 0240 / 0300 against the published 0240 /
  0250 / 0310; the other risk types at other codes again (settlement at 0430
  against 0490, operational risk at 0640 against 0590, CVA at 0590 against
  0640). Three figures were in **another figure's cell**, which is worse than
  having no cell: an "own funds requirement (8%)" in row 0040, which both
  templates define as the credit-risk RWEA; CRR supervisory slotting in row
  0410, "Retail - Other non-SME"; and, under Basel 3.1, the Art. 123B
  currency-mismatch memorandum figure in row 0500, "Settlement/delivery risk in
  the non-Trading book". Under Basel 3.1 columns 0020 and 0030 were filled on
  every row, where the template has column 0030 on four rows and column 0020 on
  the modelled rows only; row 0010 column 0030 repeated the total instead of
  stating the floor; and the multiplier was reported in column 0010 as a
  percentage (60.0) — or as 0.0 when no floor summary was passed, which no
  production path did — never as the rate 0.6 in column 0030.
- **Rules**: four ERROR rules of the Bank's v4.1.1 rule book broke on **13 of
  13** registered Basel 3.1 portfolios — `boe_b0359` (the multiplier is one of
  0.55 … 0.725), `boe_b0716` (row 0040 column 0020 = SA + the modelled book on
  SA), `boe_b0793` (the floor) and `boe_b1093` (row 0040 = rows 0050 + 0240 +
  0460 + 0470). The structure check refused the return on eight of them
  (`STR007`), and 53 distinct C 02.00 addresses carried a figure the taxonomy
  has no cell for. On the EBA side `v0204_m`, `v0205_m`, `v0210_m` and
  `v0211_m` — the footing rules of C 02.00 — had never been evaluated: they
  could resolve no row.
- **Origin**: there was no template to compare with when the layout was
  written, and it was never compared afterwards. PS1/26 Annex I's OF 02.00
  workbook was listed in `IMPLEMENTATION_PLAN.md` (P1.349) as an artefact still
  to acquire; the Bank's taxonomy, which states every row, label and cell, was
  packaged only when `rwa-filer` was built.
- **Escape class**: `test-shared-the-assumption`.
  `tests/unit/reporting/corep/test_c02_00.py` held 87 tests, every one reading
  a row by the code the generator wrote it to. They pinned the arithmetic of
  each figure exactly and could say nothing about where the figure was. The
  filing-mapping ratchet then recorded the consequences — four rules at 13
  portfolios each, the `STR007`, the unplaced cells — as the measured state.
- **Gate change**: `tests/contracts/test_of02_published_cells.py` holds the
  Basel 3.1 layout to the taxonomy — every row and column is a published one,
  every row carries the published **label** (a code can be right and its
  meaning wrong), the cells each row reports are exactly the cells the template
  has, in both directions, and the generated template files with nothing left
  over. `tests/unit/reporting/corep/test_c02_00_published_rows.py` states the
  EBA footing rules as assertions for CRR, with a guard that each is not
  vacuous on its frame. Where a figure is reported is now one table
  (`reporting/corep/c02_rows.py`: a figure, its CRR row, its Basel 3.1 row, or
  the statement that the template has no such row), and the generator addresses
  no row by code.
- **Verified red**: the two new files against the unchanged generator:
  `117 failed, 13 passed in 5.45s` — among them `OF 02.00 has no row ['0190',
  '0220', '0260', '0300', '0330', '0340', '0370', '0380', '0420', '0430',
  '0440']`, `figures reported where OF 02.00 has no cell: [('0010', '0020'),
  ('0034', '0010'), …]` (97 cells) and `assert 'Supervisory slotting' ==
  'Retail - Other non-SME'`. The declaration was written before its own tests,
  so it was mutated instead — an extra column on row 0050 and F-IRB
  institutions moved to row 0270: `5 failed, 5 passed`.
- **What the fix moved**: no RWA, EAD or risk weight. The twelve C 02.00
  reference outputs, and nothing else among the goldens. On the filing ratchet:
  unplaced figures 954 → 901, structure findings 9 → 1, Error-rule breaks
  107 → 52. `boe_b0359`, `boe_b0716` and `boe_b1093` hold on 13 of 13;
  `boe_b0793` on 8. The supervisory register loses two known breaks
  (`boe_b0638`, `boe_b0652`) and gains none. Two false cross-template findings
  on the CRR reporting portfolio are gone — the equity term sat on the wrong
  tie, so each was off by exactly the IRB equity, 25,100,000. Seven recorded
  "RWEA with no detail row" caveats are gone, the largest 16,063,845.09 of
  A-IRB RWEA whose class the corporate split did not recognise.
- **What it exposed, and is left open with an owner**:
  - **Column 0010 is un-floored, and OF 08.01 is not.** The taxonomy makes
    OF 02.00 row 0010 column 0010 one data point with OF 02.01's U-TREA, and
    each IRB class row one data point with an OF 08.01 sheet total. So the
    floor's add-on belongs in neither — but OF 08.01 still sums `rwa_final`,
    which carries the engine's pro-rata add-on. On the one registered portfolio
    whose floor binds, the tie-out `irb_rwea_c08_01_vs_c02` now reports
    1,559,200.00 against 1,105,491.29: the 453,708.71 is the add-on. This is
    **P1.369**, and the data-point identity is new evidence for its option (a).
  - **The engine's floor is not the template's.** On the same portfolio
    `total_rwea_c02_vs_ov1` reports 1,643,200 against 1,699,200: the engine
    floors the modelled subset only (**P1.367**). The template reports
    `x · S-TREA + OF-ADJ` and logs the difference; the log line is banked as a
    recorded caveat in `scripts/template_cell_coverage_baseline.json`.
  - **`boe_b0793` computes `x · (S-TREA + OF-ADJ)`.** Art. 92(2A) and Annex II
    §1.3.1 both give `x · S-TREA + OF-ADJ`, which is what is reported, so the
    rule breaks on the five portfolios whose OF-ADJ is not zero (on the main
    reporting portfolio by 2,580,750 = (1 − x) · |OF-ADJ|). A reading for the
    firm to take to the Bank; not changed to suit the rule.
- **Lesson**: a test that reads a cell by the address the generator wrote it to
  tests the arithmetic and assumes the address. The address needs its own
  source: here the taxonomy, compared row by row, label by label, cell by cell.

## 2026-11-13 — The rule engine read a figure only in the cell that named it, and failed rules the gateway passes

- **Defect**: the taxonomy shows some data points in two tables. The A-IRB total
  is OF 02.00 row 0310 and the total of OF 08.01's sheet 0001; each IRB class
  row of OF 02.00 is the total of an OF 08.01 sheet; the SA total is OF 02.00
  rows 0050 and 0060 and the OF 07.00 Total sheet. Such a figure is **one fact**
  in a submission, wherever it is shown. `rwa_filer.boe` indexed a return by the
  cells its facts named, so a figure given through one table was "not reported"
  in the other, and a rule comparing the two read it against the reference's
  default of zero. The same engine on the same return **read back from its own
  file** passed the rule, because the reader places a fact in every reported
  table that shows it.
- **Rules**: the cross-template family "the figure is the same in both
  templates" — `boe_b0621`, `boe_b0622`, `boe_b0625`, `boe_b0643`, `boe_b0644`,
  `boe_b0649`, `boe_b1060` among them, all ERROR. Measured on the IRB-classes
  portfolio once OF 02.00 row 0310 held the A-IRB total: `boe_b0622` failed
  80,755.66 against 0.
- **Origin**: two paths into the engine, with different closure. A return read
  from a file is placed by `xbrl/reader.py::_place` — "a fact is placed in every
  reported template that shows its data point". A return built cell by cell by
  the reporting adapter names only the cells our generators fill.
- **Escape class**: `no-gate-exists`. The engine's verdicts are pinned to
  Arelle's on returns read from files, and the referee differential compares
  the two engines on returns where our generators happened to fill both cells.
  Nothing evaluated a return that named one cell of a shared data point; and
  until OF 02.00's rows held the right figures, the two sides of these rules
  were a mis-keyed zero and a default zero, which agree.
- **Gate change**: `packages/rwa-filer/tests/boe/test_engine.py` —
  `test_a_fact_is_read_in_every_reported_table_that_shows_its_data_point`,
  and the invariant the defect broke,
  `test_the_verdict_is_the_same_before_and_after_the_return_is_filed`: a return
  and the same return read back from its file get the same verdict. Two guards
  hold the edges: a cell the return names itself is not overwritten by its twin
  (two values for one data point is `STR007`, the structure check's finding),
  and a table that is not reported gains nothing.
- **Verified red**: with the engine step disabled, `2 failed, 54 passed` —
  `assert ('FAIL', (0, 1)) == ('PASS', (1, 0))`. Which of the two verdicts is
  the gateway's was settled with Arelle, not by argument: a synthetic instance
  carrying the A-IRB total through OF 02.00 alone was loaded by Arelle 2.47.5
  with the Bank's v4.1.1 package — 135 rules evaluated — and Arelle agrees with
  the engine's read-back path on 1,441 of 1,441. So PASS is the gateway's
  verdict, and the cell-by-cell path now gives it too.
- **The fix**: `rwa_filer/boe/engine.py::_shown_in_every_reported_table` gives
  the engine's store each fact in every other reported cell of its data point,
  before any rule is evaluated. Open-row tables are left out, as the structure
  check leaves them out.
- **What the fix moved**: on the filing ratchet, seven rules that were failing
  for this reason alone now pass. Two that could not be evaluated now are, and
  break: `boe_b0738` and `boe_b0751` on the two IRB portfolios, on OF 08.01's
  Total A-IRB sheet — the gateway sees the one cell of that sheet OF 02.00
  shares, and nothing else of a sheet we do not produce. That is the true state,
  and its owner is the OF 08 sheet split. `boe_b0284` and `boe_b0293` now pass
  on one portfolio and fail on the other **with real figures on both sides**
  (37,918,294.87 of corporate RWEA on OF 09.02 against 22,989,230.53 across the
  OF 08.01 corporate sheet totals, known through OF 02.00's rows), where before
  they compared a figure with nothing.
- **A second, smaller thing in the same place**: two templates add the same
  exposures up in different orders, and the sums differ in the last binary
  digit (51,355,833.33333333 against …336 for the SA total). The structure
  check compares the cells of a data point exactly, rightly, so the return was
  refused over rounding. `reporting/filing/canonical.py` now files one value
  where the cells agree to eleven significant figures and leaves them as
  generated where they do not — a penny on a 50m figure is still refused
  (`tests/unit/reporting/filing/test_canonical.py`, observed red: `2 failed`
  before, and `3 failed` with the step disabled).
- **Lesson**: an engine with two ways in has two definitions of its input
  unless something states that they are one. "The same return, before and after
  it is filed" is that statement, and it is cheap to assert.

## 2026-11-13 — The Basel 3.1 IRB templates were laid out on a sheet axis coarser than the published one, and the filing ratchet banked every figure on them as unplaceable

- **Defect**: PS1/26 publishes OF 08.01, 08.02, 08.03 and 08.05 on a 17-sheet
  axis — fifteen exposure-class-and-approach sheets (F-IRB institutions, A-IRB
  specialised lending, F-IRB other general corporates non-SME, retail secured
  by residential property SME, …) and a Total per approach. We generated them
  on one sheet per exposure class. A class sheet is coarser than the published
  axis — `corporate` answers five published sheets, `retail_mortgage` four — so
  no figure on it could be put on any one published sheet, and none was filed:
  816 distinct non-zero figures over the 13 Basel 3.1 portfolios (OF 08.01 356,
  08.02 203, 08.03 198, 08.05 55, 08.04 4). The two Total sheets were not
  produced at all.
- **Rules**: every Bank rule that reads an OF 08 sheet by code was NOT_EVALUATED
  on every portfolio, and the cross-template rules that read OF 08.01 beside
  OF 02.00 or OF 09.02 compared a figure with nothing.
- **Escape class**: `caught-and-parked`. The filing-mapping ratchet measured the
  gap from the day the canonical return was built
  (`sheet_coarser_than_published_axis`) and its baseline recorded the count as
  the state. `filing/sheet_maps.py::_OF08_SHEETS` stated the coarseness in its
  own entries — two published codes per key, labelled "1st approach" and
  "2nd approach" — and the template engine's sample sheet maps describe that as
  "the case the closure logic exists for". The gap was measured, named and
  accommodated; nothing owned closing it.
- **Gate change**: `tests/contracts/test_of08_published_sheets.py` holds the
  Basel 3.1 sheet axis to the PRA001 taxonomy in both directions — the declared
  sheets are exactly the published codes of every OF 08 table, each carries
  the published label and takes the approach, size and property its dimension
  members name, no two codes share a key, each sheet total is one data point
  with its OF 02.00 row, and a book with a leg for every sheet emits every
  published sheet and nothing the taxonomy cannot place. The sheet definition
  is one table (`reporting/corep/irb_sheets.py`) that OF 02.00 and OF 08 both
  read, so the two templates cannot place a leg differently.
- **Verified red**: the contract and unit tests against the unchanged
  generator: `120 failed, 33 passed` (the 33 test the declaration alone);
  representative failures `assert 975.0 == 255.0` (a sheet carrying the whole
  class instead of its own approach and size) and `AssertionError: assert 2.0
  == 1` (one class sheet answering two published codes). The declaration was
  then mutated eight ways — a label, an approach, a dropped sheet, the SME,
  commercial-property and financial-or-large flags, the OF 02.00 row, one code
  mapped to two keys — and every mutation turned the contract test red.
- **The fix**: `reporting/corep/irb_sheets.py` (the axis and the leg
  classification, moved out of `c02.py`) and `reporting/corep/c08_sheets.py`
  (sheet keys, the two Totals, `c08_class_sheets` for consumers that add up
  class sheets). Every slotting leg is on sheet 0010 row 0080 and on the
  F-IRB-and-slotting Total, and OF 08.02 / 08.03 / 08.05 exclude slotting
  (Annex II row 0080, ¶75, ¶77, ¶77A). A pair the published axis has no sheet
  for (an A-IRB institution, say) goes on an off-axis key, is counted in its
  approach's Total as OF 02.00 counts it, and is recorded as an error — never
  dropped and never put on a neighbouring sheet. A Total averages each
  parameter only over the legs that carry it (Annex II c0250: maturity "shall
  not be filled in … for exposures subject to the slotting approach"). CRR is
  unchanged: no EBA taxonomy is held to lay its axis out against, and no CRR
  output moved.
- **What the fix moved**: no RWA, EAD or risk weight. The money columns of the
  old class sheets and the new sheets agree exactly. Filing ratchet: placed
  cells 2,349 → 4,106; unplaced figures 901 → 523 (`sheet_coarser` 816 → 0).
  Coverage: Basel 3.1 binding rules 365 → 397, live cells 9,171 → 10,309.
- **What it exposed — true before, visible now, each left open**:
  - Maturity is reported as a fraction against integer-typed data points
    (OF 08.01 c0250 in days, OF 08.03 c0080 in years): STR006, which now keeps
    four more IRB portfolios out of the referee's golden set.
  - OF 09.02 classifies "financial and large corporates" from
    `cp_apply_fi_scalar` where OF 02.00 / OF 08 read `exposure_subclass`
    (`boe_b1034`, `b1051`–`b1055` on irb-shapes).
  - The retail-guarantor leg (crm-substitution S2) is on its obligor's sheet in
    OF 08 and under retail in OF 09.02 — downstream of the missing CRR Art. 201
    eligibility gate recorded in `c02.py`.
  - OF 08.01 rows 0031–0035 (off-balance-sheet by conversion factor) are empty
    while row 0030 carries the total (`boe_b0741`, `b0742`); column 0010 (PD)
    is never emitted (`boe_b0356`, Warning); retail sheets report c0250, which
    Annex II says they must not; and OF 08.01 has per-sheet greyed cells we
    still fill (60 figures).
  - On the binding-floor portfolio OF 02.00 r0297 (un-floored) and OF 08.01
    sheet 0012 c0260 (post-floor) are one data point with two values (STR007,
    `boe_b0621`) — plan item P1.369.
  - The Bank's `boe_b0735`–`b0739` include the FIRB-and-slotting sheets on
    OF 08.03, which ¶77 says excludes slotting; the gap is exactly row 0080.
- **Lesson**: a ratchet that banks a gap as "the state" is a register, not a
  gate. A breakdown reason in a filing measure needs an owner the way a known
  break does.

## 2026-11-13 — The template-level rule engine widened a same-sheet sum to every sheet when the sheet was absent

- **Defect**: a rule evaluated on one sheet of OF 08.01 that sums a column of
  OF 08.02 without naming a sheet reads OF 08.02 on the same sheet
  (`boe_b0752_*`, `boe_b0814_*`: OF 08.01 row 0070 = the sum of OF 08.02 on
  that sheet). `rwa_filer.validate.evaluate._reference_sheets` fell back to
  EVERY OF 08.02 sheet when OF 08.02 did not carry the one in question, and so
  compared one sheet's row 0070 with the whole template.
- **Found by**: the supervisory register, on the day the OF 08 sheets took the
  published axis. OF 08.02 excludes slotting, so the FIRB-and-slotting sheet is
  absent there whenever it holds only slotting: 19 rules broke on irb-shapes.
  Before, the coordinate was skipped by the luck of a missing row.
- **Escape class**: `no-gate-exists`. Nothing tested a same-axis reference to
  a sheet the referenced table does not carry; the only fallback test was the
  one where there is no sheet to follow.
- **Gate change**: `packages/rwa-filer/tests/validate/test_evaluation_semantics.py`
  — `test_a_sum_over_a_sheet_the_summed_table_does_not_carry_is_skipped_not_widened`,
  and beside it `test_a_sum_with_no_sheet_context_still_spans_every_sheet`, which
  holds the fallback the fix keeps.
- **Verified red**: `1 failed, 1 passed` before the fix —
  `assert ('FAIL', '') == ('NOT_EVALUATED', 'sheet_not_emitted')` (it read the
  corporate sheet's 99 against the institution sheet's 5). After: both pass, and
  the 19 register breaks are gone. No CRR outcome moved.
- **The fix**: a sheet of the table's own axis that the table does not carry is
  `sheet_not_emitted` for that reference; the every-sheet fallback is kept for
  a coordinate with no sheet on that axis.
## 2026-11-13 — A parallel batch hung forever on Linux under Python 3.13, and the two tests that detect it had only ever run where the default start method hides it

- **Defect**: `rwa_calc.api.run_batch` with two or more runs to dispatch could
  fail ever to return on Linux under Python 3.13 — and did whenever the caller
  had already run a Polars query. `api/batch.py::_make_executor` built its
  `ProcessPoolExecutor` with no `mp_context`, so the pool took
  `multiprocessing`'s **default** start method — `fork` on Linux up to 3.13. A
  forked worker is a copy of the caller in which Polars is already initialised
  but none of its threads exist, and its first `LazyFrame.collect()` waits on a
  thread pool that is not there. Captured with `faulthandler` on the hung
  processes: the parent in `concurrent.futures.as_completed` (`_run_parallel`,
  `batch.py:642` as it then stood), each child in `LazyFrame.collect` ←
  `has_rows` (`engine/utils.py:123`) ← `_load_file_optional`
  (`engine/loader.py`) ← `ParquetLoader.load` ← `PipelineOrchestrator.run` ←
  `CreditRiskCalc.calculate` ← `_run_scope`, bottoming out in
  `multiprocessing/popen_fork.py`. The same inheritance left the per-worker
  Polars thread cap unapplied: the pool the initializer sizes had been sized in
  the parent.

  **It is an availability defect, not a numerical one.** Nothing wrong was ever
  published — the batch produced no result, no error, no timeout and no
  `BATCH00x` code. There is therefore no sign or magnitude to state in capital
  terms; the magnitude is "the group submission and its solo entities do not
  come back".

  **Blast radius.** Linux, Python 3.13 — which is the *floor* `pyproject.toml`
  declares (`requires-python = ">=3.13"`) — in every release from 0.3.29 to
  0.3.34: the measurements below are on the current tree, and `api/batch.py`
  has exactly one commit in its history, so they all carry this code. The
  population is library callers; `run_batch` is exported from `rwa_calc.api`
  and nothing inside the package calls it. The trigger, measured, is narrower
  than "fork": the caller must have run a Polars query before the pool is
  created.

  | Caller on Linux / CPython 3.13.18, same two-scope batch | Outcome |
  |---|---|
  | fresh process, data already on disk, nothing run first | completes, 0.7s |
  | one warm-up query in the parent, then the batch | **hangs** (killed at 40s) |
  | a script that writes its input frame first | **hangs** (`timeout 90`, exit 124, 0.5s CPU) |
  | a serial batch, then a parallel one (the equivalence test) | **hangs** (`timeout 120`, exit 124, 3.0s CPU) |

  So a one-shot script could work, which is the worst shape for a defect to
  have: it passes the smoke test and fails in the long-lived host — a service,
  a notebook, any process that reads the first batch's results before starting
  the next. Not affected: Windows and macOS (`spawn`), Linux on Python
  3.14+ (`forkserver`), and the serial path (`max_workers=1`,
  `RWA_BATCH_SERIAL=1`) everywhere.
- **Rule**: Not a regulatory escape; no article governs it. The controlling
  text is CPython's own, emitted at the moment of the fork and visible in the
  failing test's output: *"This process (pid=584) is multi-threaded, use of
  fork() may lead to deadlocks in the child."*
- **Origin**: `9e572c3` (2026-08-29, *feat(api): batch scoped calculations over
  a process pool (P1)*), released in 0.3.29. Not a `/next-items` batch. The
  module's design assumed `spawn` from the first line — its docstring argues
  from "a spawned child imports the initializer's module during bootstrap" and
  calls the picklability of its job "what Windows `spawn` requires" — while the
  code left the choice to the platform. The design was written as a property of
  the module and implemented as a property of the host.
- **Escape class**: `path-never-exercised`. Two tests that detect the defect
  were already in the suite and ran on every push — the first since the commit
  that added the feature, the second in its present form since the day after
  (`b570ad7`):
  `TestSerialParallelEquivalence::test_parallel_and_serial_batches_agree` hangs
  under `fork`, and
  `TestWorkerPolarsCap::test_the_initializer_caps_the_worker_before_polars_is_imported`
  fails with `assert 1 == 2`. Neither was ever driven down the `fork` path,
  because no environment the gates run in has `fork` as its default. That is
  this class with the interpreter in the role the fixture portfolio usually
  plays: the gate ran, and nothing it ran on reached the code. `gate-not-run` is
  the near miss and is wrong — nothing needed moving earlier; the tests ran at
  the right tier, on the wrong interpreter.
- **Why every gate missed it**: the gates run in two environments, and both
  hide it.

    - **CI runs whatever `python3` the runner image ships.**
      `.github/workflows/ci.yml` names no interpreter and the repo has no
      `.python-version`, so `uv sync` takes the system one. From the log of the
      most recent `master` run (43438755694), identically in all eight jobs:
      `Using CPython 3.14.4 interpreter at: /usr/bin/python3`, and in the Tests
      job `platform linux -- Python 3.14.4, pytest-9.1.1`. Python 3.14 changed
      the Linux default to `forkserver`, whose children are forked from a
      separate server process rather than from the caller, so they never
      inherit the caller's running Polars. So the declared floor is 3.13 and the
      interpreter CI runs is 3.14. Reproduced here on
      CPython 3.14.6 against the pre-fix source: all 35 pre-existing tests in
      `test_batch.py` pass, the hanging one included.
    - **The dev box is Windows**, where `spawn` is the only start method there
      is.
    - **The first bite was closed as an instance.** One day after the feature
      landed, `b570ad7` (*fix(tests): make the worker Polars-cap test
      independent of the start method*) fixed a CI failure caused by the
      `forkserver` capturing its environment — by making the *test* calibrate,
      and by writing into its docstring that the result was "correct under fork,
      forkserver and spawn alike". Nobody had run it under `fork`, where it
      fails — and fails with `assert 1 == 2`, the very line that commit records
      for *deleting the initializer*, because under `fork` the initializer might
      as well not be there. That is `.claude/LESSONS.md` C10 exactly (a claim
      quantified over three start methods, measured on two). It was a red CI
      run rather than a production escape, so it left no entry here and no
      lesson, and the start method's second bite arrived with nothing waiting
      for it.
    - **A hang is not a failure.** No real-pool test bounds its wait and the
      suite has no timeout plugin, so under xdist `--dist=loadfile` the symptom
      is one worker going quiet and the run stalling at ~99% — which reads as a
      slow box, not as a red test. Filed as P5.73.
- **Gate change**: the fix for this class is normally "build the portfolio and
  register it" — here, add the missing interpreter. The stronger form was
  available and was taken instead: **delete the path**, so there is no
  environment left to forget.

  **`src/rwa_calc/api/batch.py`** — `_make_executor` now builds both of its
  pools on `multiprocessing.get_context(WORKER_START_METHOD)`, with
  `WORKER_START_METHOD = "spawn"`: the one start method every platform has, and
  the one the module's design already assumed. `forkserver` was the
  alternative and was rejected because it does not exist on Windows, which
  would have kept two worker behaviours and with them the category.

  **`tests/unit/api/test_batch.py::TestWorkerStartMethod`** pins it two ways,
  because each has a blind spot the other covers:

    - `test_the_pool_is_built_on_an_explicit_spawn_context[uncapped|capped]`
      asserts on the arguments both construction branches pass. It starts no
      process, so it is red on **every** platform — including Windows and macOS,
      where the default is already `spawn` and no observation of a running pool
      can tell "pinned" from "left to the platform".
    - `test_a_real_worker_runs_as_a_spawned_process` asks a real worker which
      `multiprocessing` process class it is running as. Red wherever the default
      is not `spawn`, by whatever route the pin is lost. It reads the process
      class rather than `multiprocessing.get_start_method()` because the latter
      is useless here: measured, a spawned child reports its *parent's default*
      (`fork`) whatever context started it.

  With the pool pinned, the two pre-existing detectors now run down the same
  path on every interpreter, so they have stopped being platform-conditional.

  **Deferred, filed as P5.72**: CI still never runs the declared floor
  interpreter, and its interpreter is still chosen by the runner image. This
  defect no longer needs that leg, but the next 3.13-versus-3.14 difference
  will. It is a CI-cost decision (roughly one more Tests job per push) and is
  left to the operator rather than taken here.
- **Verified red**: in a detached worktree at the pre-fix commit `0fd6435`
  carrying the final test files, with `rwa_calc.api.batch.__file__` printed and
  confirmed to be the worktree's copy (`PYTHONPATH=.:src`, per the 2026-08-15
  ledger row).

  Linux, CPython 3.13.18 (default `fork`):

  ```
  $ python -m pytest "tests/unit/api/test_batch.py::TestWorkerStartMethod" \
      "tests/unit/api/test_batch.py::TestWorkerPolarsCap::test_the_initializer_caps_the_worker_before_polars_is_imported" -n 0 -q
  E   AssertionError: no mp_context: the pool would take the platform's default start method
  E   AssertionError: no mp_context: the pool would take the platform's default start method
  E   AssertionError: assert 'ForkProcess' == 'SpawnProcess'
  E   assert 1 == 2
  4 failed, 3 warnings in 0.49s

  $ timeout 120 uv run pytest "tests/unit/api/test_batch.py::TestSerialParallelEquivalence::test_parallel_and_serial_batches_agree" -n 0 -q
  (no output; exit 124 after 2m0.014s, 2.987s of CPU)
  ```

  Linux, CPython 3.14.6 (default `forkserver` — CI's interpreter line), the
  whole file:

  ```
  $ python -m pytest tests/unit/api/test_batch.py -n 0 -q
  E   AssertionError: no mp_context: the pool would take the platform's default start method
  E   AssertionError: no mp_context: the pool would take the platform's default start method
  E   AssertionError: assert 'ForkServerProcess' == 'SpawnProcess'
  3 failed, 35 passed, 4 warnings in 9.25s
  ```

  That second run is the one that matters for CI: without the fix, the three
  new tests are the **only** red on the interpreter CI uses, and the 35 that
  were there before are green. With the fix: `38 passed` on 3.13.18 (9.79s) and
  on 3.14.6 (10.34s), and the plain-script reproductions that hung now print
  `DONE in 1.2s parallel=True success=[True, True]` with the default still
  reported as `fork`.

  **Not observed**: Windows and macOS — there was no such host. The
  construction test's red there is by construction (it starts no process), not
  by observation; the real-worker test is green there with or without the pin,
  which is its stated blind spot.
- **Lesson**: graduated — see the 2026-11-13 row of the Graduation ledger in
  `.claude/LESSONS.md`. *A default that varies by platform and interpreter is an
  input, and it was an input nobody had varied.* The fix is not a wider test
  matrix; it is to stop taking the default, the same shape as the skill-value
  graduation: not "be more careful which Python the tests run on" but "make the
  module incapable of behaving differently by host". The second half is about
  the first bite — a test-only fix to a platform-dependent failure is a claim
  that the product is right on every platform, and it was written down as one
  ("under fork, forkserver and spawn alike") on the evidence of two.

## 2026-11-13 — A netted deposit's currency haircut compared the reporting currency with the loan's, so a cross-currency netting went un-haircut

- **Defect**: on-balance-sheet netting turns a deposit (a negative-drawn loan
  under a `netting_agreement_reference`) into synthetic `NETTING_<loan>` cash
  collateral, and the Art. 224(1) Table 4 currency-mismatch adjustment (H_fx)
  should then turn on whether the deposit and the loan are denominated in the
  same currency. Measured through the full `PipelineOrchestrator` (STANDARDISED,
  one unrated corporate, a 300 deposit and a 1,000 loan under one agreement, an
  `fx_rates` table at 1.0 so only the haircut differs, base GBP), identical in
  CRR and Basel 3.1. Each cell is the loan's `collateral_adjusted_value` /
  `ead_final`:

  | deposit / loan | no collateral file | any collateral file present |
  |---|---|---|
  | GBP / GBP | 300 / 700 | 300 / 700 |
  | **EUR / GBP** | **300 / 700** — real mismatch, no haircut | **300 / 700** |
  | GBP / EUR | 266.06 / 733.94 — right by coincidence | **300 / 700** — no haircut |
  | EUR / EUR | **266.06 / 733.94** — no mismatch, haircut anyway | 300 / 700 |

  The bolded mismatch cells **understate capital**. The EUR / EUR cell overstates it.
  The collateral-file column is the common production shape. In it, no netted
  deposit was ever haircut, whatever its currency.
- **Rule**:
  - UK CRR Art. 219 (legislation.gov.uk, onshored text): *"Loans to and deposits
    with the lending institution subject to on-balance sheet netting are to be
    treated by that institution as cash collateral for the purpose of calculating
    the effect of funded credit protection for those loans and deposits of the
    lending institution subject to on-balance sheet netting which are denominated
    in the same currency."*
  - PS1/26 Art. 219(2) (ps126app1.pdf, page 191 of 492, read with pymupdf):
    *"Where there is a currency mismatch between the exposure referred to in
    point (b)(i) of paragraph 1 and the loans and deposits referred to in point
    (b)(ii) of paragraph 1, the institution shall reflect the mismatch by
    applying the appropriate volatility adjustment specified in Table 4 in
    paragraph 1 of Article 224 to the value of the protection."*

  In both texts the currency that matters is each leg's **denomination**. The two
  regimes then part on the consequence of a mismatch: CRR recognises no
  cross-currency netting at all, and PS1/26 haircuts it. The regime
  consequences are separate fixes (below); this entry is the shared carrier
  defect.
- **Origin**: `FXConverter` runs before CRM and rewrites `currency` to the
  reporting currency on every exposure, keeping the denomination in
  `original_currency`.
  - **The generator.** `engine/crm/collateral.py::generate_netting_collateral` is
    built from that already-converted exposures frame. It pooled deposits on
    `currency` and wrote it onto the synthetic row as `currency`, with no
    `original_currency`.
  - **The haircut test.** `HaircutCalculator.apply_haircuts` compares the
    collateral's `original_currency`, chosen **per frame** (whenever the column
    exists), against `exposure_currency`. The processor sources
    `exposure_currency` from the loan's `original_currency`.
  - **No collateral file.** The comparison is therefore "reporting currency vs
    loan denomination", which gives the inverted cells above.
  - **With a collateral file.** `FXConverter.convert_collateral` adds
    `original_currency` to the user collateral. The processor diagonal-concats
    the synthetic rows onto it, so they arrive with a null there. `null !=
    exposure_currency` is null, and `when(null)` takes the `otherwise(0.0)`
    branch. H_fx was off for every netted deposit.
  - **Pooling.** Pooling on the rebased `currency` also merged deposits in
    different denominations under one agreement into a single pool.
  - **History.** P1.135 fixed exactly this carrier for user collateral, by having
    `FXConverter.convert_collateral` preserve `original_currency`. It never reached
    the second producer of rows in the same frame.
- **Escape class**: `path-never-exercised`.
  - **No fixture had the shape.** Every netting fixture in the estate is
    single-currency: P1.238, P1.241, `reporting_netting_portfolio`,
    `r1_negative_gross` and `matched_short_netting` are all GBP.
  - **The unit tests could not see it.** The CRM unit tests build frames with
    `currency == original_currency`, a shape `FXConverter` never produces for a
    foreign-currency row. At unit level the EUR-deposit / GBP-loan case
    therefore haircuts correctly.
  - **The one test named for this behaviour never ran it.**
    `tests/unit/crm/test_netting.py::test_currency_mismatch_fx_haircut`
    ("FX mismatch between negative and positive loans → 8%") sets
    `agreement_ref=None` and hands the haircut stage a pre-built row. It never
    runs the generator, and under CRR it pins a haircut as the consequence of a
    netting mismatch, which Art. 219 does not grant. Its docstring now says so.
- **Why nothing else would have caught it**:
  - **No identity is broken.** The adjusted value is internally consistent from
    C 07.00 col 0130 through to col 0200, so no supervisory rule fires. The
    number is wrong; no relation between numbers is.
  - **The reporting goldens cannot see it.** Every registered netting portfolio
    is single-currency.
  - **P1.135's regression tests pin the right branch on the wrong rows.** They
    cover the `original_currency` comparison on hand-built user-collateral rows,
    never on generator output.
- **Gate change**:
  1. `tests/acceptance/{crr,basel31}/test_art219_netting_currency_mismatch.py`
     on the in-memory `tests/fixtures/netting_currency/` builder. Coverage:
     - The four currency pairs, each run with and without a collateral file in
       the bundle.
     - A GBP + EUR deposit pool against one GBP loan.
     - Both regimes, through the full pipeline, with an `fx_rates` table.

     It carries two **adequacy assertions** (LESSONS C11): every loan row was
     rebased (`currency == GBP`, `original_currency` == its denomination), and
     the collateral file is live (the unrelated loan it secures is reduced).
     Without those the fixture could not express the defect. The
     regime-independent property is `test_mismatched_deposit_nets_less_than_matched_deposit`:
     the same deposit relieves a loan in another currency strictly less than one
     in its own. It isolates *which* currencies are compared from *how* a
     mismatch is treated. `test_mixed_pool_sits_between_its_two_currency_bounds`
     pins the two-pool split end to end: `ead(gbp_gbp) < ead(mixed_pool) <
     ead(eur_gbp)`. It was added after review found the mixed pool otherwise
     pinned only by strict xfails and a unit frame. A single mutation re-keying
     the pool on the rebased currency collapses it to 700 and reddens it.
  2. `tests/unit/crm/test_collateral_submodules.py`: pools split by deposit
     denomination, including after a rebase. This replaces a test that asserted
     only `"GBP" in currencies`.
  3. `tests/unit/crm/test_collateral_fx_mismatch.py::test_null_original_currency_falls_back_to_currency_per_row`.
  4. The engine fix:
     - `engine/crm/netting.py` (moved out of `collateral.py`, which had no
       room under `max_engine_module_loc`) pools on, and carries, the deposit's
       `original_currency`.
     - `apply_haircuts` and the life-insurance Art. 233(3) test fall back per
       row via `coalesce`, not per frame.

  **Deferred to P1.386:** a cross-currency netting leg in a `RUNS` portfolio, so
  Tier 2 and the template-cell census see the treatment.
- **Verified red**:
  - **Acceptance tests.** `uv run pytest tests/acceptance/crr/test_art219_netting_currency_mismatch.py tests/acceptance/basel31/test_art219_netting_currency_mismatch.py -n 0 -q`,
    run in a detached worktree at the pre-fix commit (module path printed and
    confirmed as the worktree's), gave `12 failed, 45 passed, 25 xfailed`:
    - In each regime, `eur_eur` failed with
      `assert 733.9411254969543 == 700.0`.
    - All four mismatch-vs-matched limbs failed: `assert 700.0 > 700.0`
      (`eur_gbp`, and both `*_coll` pairs) and
      `assert 733.9411254969543 > 733.9411254969543` (`gbp_eur`).
  - **Unit tests.** The three new unit tests gave `3 failed, 47 passed` on the
    same tree. The per-row fallback test fails as `{'COLL_002': 0.0}` where 0.08
    is due.
  - **After the fix:** `59 passed, 25 xfailed` (the two extra passes are the
    mixed-pool brackets, which fail pre-fix with all three loans at 700). The xfails are the rows whose
    final figure needs the two regime fixes, and each is strict.
- **Related, fixed separately** (each with its own commit and review):
  - PS1/26 Art. 219(2) prescribes a **10 business day** liquidation period for
    a netted deposit. The engine gave the synthetic row the haircut stage's
    default instead: 20 days (11.314%, not 8%), or 5 days for an SFT-flagged
    loan. Correcting it is RWA-REDUCING, except on an SFT loan, where it
    increases RWA. Art. 219(2)'s Art. 226(1) non-daily scale-up still does not
    reach netting rows (P1.388).
  - CRR Art. 219 recognises same-currency netting only. The engine haircut a
    cross-currency deposit instead of excluding it. Correcting it is
    RWA-increasing under CRR.

  Found during the same work and filed rather than fixed: **P1.387**, the
  simple method's Art. 222(6) same-currency 0% carve-out compares the rebased
  `currency` on both sides.
- **Lesson**: a column whose meaning changes at a boundary changes it for every
  producer downstream of that boundary. P1.135 repaired the producer it was
  looking at and left the second one, built from the other side of the same
  conversion, carrying `currency` with its new meaning.

  The concat half is LESSONS B1's mirror image in its sharpest form: *the
  column existing is not the row having a value*. `X if "X" in names else Y`
  chosen once per frame is wrong on any frame assembled by
  `pl.concat(how="diagonal")`. That idiom appeared at two collateral consumers
  (`haircuts.py`, `life_insurance.py`), and only one of them was in the bug
  report. Graduation candidate, not built here: an `arch_check` rule flagging
  per-frame column selection inside `engine/crm/` modules that read the merged
  collateral frame.

## 2026-11-13 — C 07.00 / OF 07.00 took one loan's unused collateral off every other loan on the sheet

- **Defect**: column 0130 "(-) Financial collateral adjusted value (Cvam)" summed
  the whole `collateral_adjusted_value` carrier, and the only floor was the
  CELL's — `0150 = max(0, 0110 - 0130)` over the sheet's totals. The engine
  floors each SA exposure at zero after its OWN collateral (Art. 223(5), E* =
  max{0, ...}; `engine/crm/collateral.py`), so collateral larger than its loan is
  simply unused there, but on the template it came off every other loan on the
  sheet. Measured through the full pipeline, STANDARDISED, one unrated corporate
  with two GBP loans (100 secured by 300 of cash, 1,000 unsecured), identically
  in both regimes: col 0010 1,100; col 0130 -300; col 0150 **800**; col 0200
  **1,000**. Under CRR the same happens when the excess is a netted deposit
  larger than its loan (300 against 100 gives the identical cells), because CRR
  reports the deposit in col 0130; under Basel 3.1 col 0035 was already capped
  per row (`_netting_reduction_expr`). No EAD or RWA was wrong.
- **Rule**: `boe_b0471` (ERROR) and `boe_b0556` (WARNING) under Basel 3.1;
  `v0308_m` (ERROR) and `v8726_m` (WARNING) under CRR — col 0200 against col 0150.
- **Origin**: `src/rwa_calc/reporting/corep/c07.py` — col 0130 bound
  `Sum(collateral_adjusted_value)` (or its netting-carved twin) uncapped, while
  every other per-row magnitude on the sheet (the substitution block, col 0035)
  is capped at the row's exposure.
- **Escape class**: `path-never-exercised`. Every rule that sees it is live and
  the register ran on every commit; col 0130 was live in several registered
  portfolios. But no registered portfolio held an SA exposure whose collateral
  EXCEEDS it, so the per-exposure floor was never reached and the cell-level
  `max` never bound. This is LESSONS B5 in a fourth form: registered, live cell,
  and no fixture driving a row past the clamp the defect lives behind.
- **The reading taken**: col 0130 is capped per exposure at what is left of it
  after col 0030, col 0035 and the substitution block (its own share of col
  0110, which is EVA with col 0120 unmodelled); col 0140 is NOT scaled with it.
  Annex II's col 0130 instruction gives only the Cvam formula; the block heading
  over cols 0050-0100 states "Collateral that has an effect on the exposure value
  ... shall be capped at the exposure value"; `boe_b0699` / `v0307_m` ({c0150} =
  {c0110} + {c0120} + {c0130}, live ERROR) admit no other reading once col 0150 is
  the per-exposure E*; and EBA Q&A 2015_2010 answers this case for C 07.00 — col
  0150 "shall be floored to zero", col 0130 "reported as calculated ... however
  capped at the volatility adjusted value EVA ... in line with validation rule
  v0307_m", and in its worked example col 0140 stays at its calculated -10 while
  col 0130 moves from -110 to -105.
- **Gate change**: `tests/fixtures/reporting_over_collateralised_portfolio.py`
  registered in `RUNS` under both regimes — two over-collateralised loans (one
  with a maturity mismatch, so col 0140 is live and pins the unscaled reading),
  a deposit netted against a smaller loan (the CRR form), and a loan whose
  collateral is BELOW it that the cap must leave alone (LESSONS B5's surviving
  leg). `tests/acceptance/reporting/test_c07_collateral_columns.py` states the
  published identities per regime on real pipeline output, and
  `tests/unit/reporting/corep/test_c07_collateral_cap.py` pins each mechanism
  (provisions, the substitution block, col 0035, the CRR deposit, the unscaled
  col 0140).
- **Verified red**: with the portfolio registered and `c07.py` at its pre-fix
  revision, `uv run pytest tests/acceptance/reporting/test_supervisory_validations.py -n 0 -q`
  — `1 failed, 7 passed`: `4 NEW supervisory validation break(s), 2 of them
  Error-severity`: `b31/boe_b0471 [ERROR] left = 1,300,000.0000 vs right =
  1,015,789.4737 on 4 cell(s)`, `b31/boe_b0556`, `crr/v0308_m [ERROR] left =
  1,300,000.0000 vs right = 815,789.4737 on 4 cell(s)`, `crr/v8726_m` — each
  regime red on its own. The acceptance file: `9 failed, 8 passed` (the passes are
  the controls, the engine-unchanged pin and the col 0140 pin); the unit file:
  `14 failed, 2 passed`. After the fix all pass, and the register banks the new
  runs only onto the four existing estate-wide entries.
- **Lesson**: a live cell proves a figure flows through a column, not that any
  row ever crossed the clamp inside it. For a per-row cap or floor, the fixture
  must hold a row past it AND a row short of it.

## 2026-11-13 — Under the Simple Method C 07.00 col 0140 reported the collateral's whole market value as a volatility adjustment

- **Defect**: under the Art. 222 Financial Collateral Simple Method
  `engine/crm/simple_method.py::undo_sa_ead_reduction` zeroes an SA row's
  `collateral_adjusted_value` (the method does not reduce the exposure value) and
  keeps `collateral_market_value`. Column 0140 "(-) Of which: volatility and
  maturity adjustments" was market less adjusted (`_financial_collateral_exprs`),
  so it reported the entire market value as an adjustment under a column 0130 —
  the column it is an "of which" of — of zero. Measured on
  `tests/fixtures/reporting_netting_portfolio.py` under CRR with the Simple
  Method: corporate row 0010 col 0130 0.00, col 0140 -3,000,000; on the `fcsm`
  portfolio col 0140 -1,200,000 in both regimes. Annex II: cols 0120-0140 "shall
  be reported for exposures subject to the Financial Collateral Comprehensive
  Method"; EBA Q&A 2015_2010 puts Simple-Method exposures in cols 050-100. No EAD
  or RWA was wrong.
- **Rule**: `boe_b0555` (Basel 3.1, WARNING — {c0130} <= {c0140}). Its EBA twin
  `v0008_h` is deactivated, so no enforced CRR rule sees it.
- **Escape class**: `caught-and-parked`. The `fcsm` portfolio is the estate's only
  Simple-Method book and is deliberately withheld from `RUNS` (P1.347). When it
  was registered correctly in 2026-08 it was measured to expose "six breaks, two
  of them ERROR-severity", and the record named only the two. Re-measured on the
  pre-fix code (BoE rules now v4.1.1, so this is today's set, not proven to be
  August's), the book's breaks beyond the estate-wide register entries are
  exactly six with the same two ERRORs — `v0308_m`, `v8726_m`, `e4895_n` (CRR),
  `boe_b0471`, `boe_b0556`, `boe_b0555` (Basel 3.1) — and `boe_b0555` is this
  defect. The gate fired; the count became its resting place.
- **Gate change**: `tests/acceptance/reporting/test_c07_collateral_columns.py`
  asserts on real pipeline output, without registration, that no row reports
  anything in cols 0130 / 0140 under the Simple Method (the `fcsm` book in both
  regimes, the `netting` book under CRR) and — the surviving leg — that the same
  `fcsm` book under the Comprehensive Method keeps both columns live. The
  register cannot see the Simple-Method path until P1.347 registers the book;
  that bullet now itemises the five breaks that remain.
- **Verified red**: against the pre-fix `c07.py`,
  `uv run pytest tests/acceptance/reporting/test_c07_collateral_columns.py -n 0`
  — `test_simple_method_collateral_is_not_reported_as_a_comprehensive_adjustment`
  failed for `fcsm-crr`, `fcsm-b31` and `netting-crr`
  (`total r0010: c0130 0.0, c0140 -1200000.0`); the comprehensive control passed.
  The unit file's Simple-Method case failed in both regimes. After: all pass, and
  `boe_b0555` no longer breaks on the `fcsm` book.
- **Lesson**: a parked count is not an itemised one — "six breaks" carried a
  defect nobody had named for three months. Record every rule a parked portfolio
  breaks, by ID.

## 2026-11-14 — The CRR Framework heading opened the SA-CCR page, and SA-CCR was missing from the sidebar

- **Defect**: the "CRR Framework" nav section in `zensical.toml` had no index
  page of its own. Under the `navigation.indexes` theme feature Zensical makes
  the first `index.md` directly inside a section that section's index, wherever
  it sits, so the section's 10th child, `specifications/crr/ccr/index.md`,
  became its index. On every CRR page the "SA-CCR (Counterparty Credit Risk)"
  entry was absent from the sidebar and the heading linked to `../ccr/`.
  `zensical build` exited 0 and no link broke. It predates the tab split; the
  same mechanism had just been fixed for `reconciliation/index.md` in
  [OpenAfterHours/rwa_calculator#527](https://github.com/OpenAfterHours/rwa_calculator/pull/527).
- **Escape class**: `no-gate-exists`. Nothing reads the nav's shape: the build
  does not warn, and `check_doc_links.py` sees only links. The Reconciliation
  fix was recorded as a comment beside that one entry, which is why the
  identical case two levels down survived it.
- **Gate change**: `tests/contracts/test_docs_nav_section_indexes.py` fails any
  nav section whose first `index.md` page is not at position 0, read from
  `zensical.toml` in the dev loop, with no build. Another test pins that the
  detector flags the pre-fix CRR shape and passes a one-page section. The fix
  itself is `docs/specifications/crr/index.md` at position 0 of the section.
- **Verified red**: before the fix,
  `uv run pytest tests/contracts/test_docs_nav_section_indexes.py -n0 -q` —
  `1 failed, 2 passed`: `RWA Calculator > Specifications > CRR Framework: child
  9 is specifications/crr/ccr/index.md`. The built
  `site/specifications/crr/sa-risk-weights/index.html` had the heading at
  `../ccr/` and ten children, none of them SA-CCR. After: `3 passed`; the
  heading points at the new index and all eleven entries are listed, SA-CCR and
  SFT included.
- **Lesson**: a fix recorded as a comment next to the one entry it bit is
  prose, and the next instance elsewhere in the nav had no reason to read it.

## 2026-11-14 — Every rwa-calc release from 0.2.24 to 0.3.34 installed and could not import `rwa_calc.api`

- **Defect**: in a clean environment, `uv add rwa-calc` (or `pip install
  rwa-calc`) followed by `from rwa_calc.api import CreditRiskCalc` raised

  ```
  File ".../site-packages/rwa_calc/contracts/config.py", line 24, in <module>
    from watchfire import cites
  ModuleNotFoundError: No module named 'watchfire'
  ```

  and so did `rwa-ui`, including `uvx --from rwa-calc rwa-ui`. 79 modules under
  `src/rwa_calc` import `watchfire` at module level for the `@cites` decorator;
  `watchfire==0.3.1` was declared only in the `dev` extra and in
  `[dependency-groups].dev`, neither of which a user's install includes.
  `import rwa_calc` on its own succeeds — the package `__init__` reaches no module
  that needs it — which is why a shallow smoke check passes. Reproduced in a fresh
  `uv init --python 3.13` project against PyPI 0.3.34. **Scope**, measured from
  PyPI's per-version metadata rather than inferred: 0.2.10–0.2.23 declared
  `watchfire==0.3.1` unconditionally; **0.2.24 (2026-06-07) through 0.3.34
  (2026-09-05) — 38 consecutive releases over three months — declared it only
  under `extra == "dev"` / `"all"`**, while the 0.2.24 wheel already imported it
  in 42 modules and 0.3.34 in 77. No figure was ever wrong; the package could not
  produce one. This is total unavailability for anyone installing without the dev
  extra, not a misstatement of capital.
- **Rule**: not a regulatory escape. A wheel's users get exactly its unconditional
  `Requires-Dist` entries (core metadata specification); extras and dependency
  groups are opt-in and installed for no one by default.
- **Origin**: `2888cad5` (2026-06-07, "chore(deps): update watchfire version in
  pyproject.toml", body "Remove redundant watchfire dependency"), a manual commit
  with no `[batch …]` footer, moved `watchfire==0.3.1` and `ty` out of
  `[project].dependencies` into the `dev` extra; it shipped as 0.2.24 the same
  day. Moving `ty` was right — nothing under `src/` imports it. Moving `watchfire`
  was not — 42 modules did. The next commit to touch `pyproject.toml`,
  `875127f5`, the same afternoon, met the identical `No module named 'watchfire'`
  in `arch_check` after a plain `uv sync`, and fixed it by adding `watchfire` to
  `[dependency-groups].dev`: for developers only.
- **Escape class**: `no-gate-exists`. Nothing anywhere installed the rwa-calc
  wheel. Every CI job, the dev-loop suite, `arch_check`, and `deploy.py`'s
  pre-release test run execute in the workspace dev environment (`uv sync --extra
  dev`, or the default-synced dev group), where `watchfire` is always present.
  `deploy.py` and `publish.yml` did build the wheel, and checked its metadata
  (`check_distribution.py`) and its rendering (`twine check`) — neither installs
  it. The one job in the estate that runs a package where only its declared
  dependencies exist, `rwa-filer (isolated)`, names this exact failure mode in its
  own comment ("a dependency rwa-filer forgot to declare … would pass there and
  fail only for a user who installed the wheel on its own"), and was built for the
  workspace member only; the root package never had one. `gate-not-run` was
  considered and rejected: that job never runs rwa-calc's code in any form, so
  there was no catching gate to move earlier.
- **Why every gate missed it**: the dev environment is a strict superset of a
  user's, and every gate ran in the superset. A missing runtime dependency cannot
  be expressed there — not by a thorough test, not by any test — so the class
  was invisible by construction, not by oversight of a case. The general form was
  already on record: the 2026-08-11 entry above says "the whole estate tests *the
  source tree*, and this defect does not exist in the source tree. It exists only
  in the artifact", and the gate built then read the artifact's metadata without
  ever installing it. The symptom itself had appeared in this repository at least
  twice and was both times read as a developer-environment problem: `875127f5`
  on the day of the move, and the 2026-08-15 row of the `.claude/LESSONS.md`
  Graduation ledger, where a commit from a worktree failed on `No module named
  'watchfire'`. The error users got was in the project's own history, twice,
  filed as tooling.
- **Gate change**: `scripts/check_wheel_install.py`. It builds every workspace
  wheel from the tree (`uv build --all-packages --wheel`), installs one into a
  fresh environment on the floor of its `Requires-Python`, holding the wheel, its
  unconditional dependencies, and the workspace wheels it declares taken from the
  same build (so the gate measures this tree, not whatever PyPI holds), and then,
  under `python -I` from a scratch directory:
  imports **every module the wheel ships**; resolves every `console_scripts`
  entry; runs the per-package `PROBES` (`from rwa_calc.api import CreditRiskCalc;
  from rwa_calc.ui.app.main import create_app`, `rulepack-diff --help`,
  `rwa-filer --version`); and serves `rwa-ui`'s `create_app` on a free loopback
  port, requiring `GET /` and a static asset that page references to answer 200,
  which also catches package data missing from the wheel. Each import probe
  reports where the package came from, and a path outside the fresh environment
  is a failure. Two shallower designs were measured and rejected: importing the
  top-level package passes the broken wheel (above), and a `pkgutil.walk_packages`
  walk of the installed package silently skips `rwa_calc/data/`, which has no
  `__init__.py` and holds `schemas` and `column_spec` — so the module list is
  read from the wheel's own file listing.

  Wired in three places: a new `wheel-install` CI job (every push, both packages,
  and deliberately no `uv sync` of its own), `publish.yml`'s build job before
  upload, and `deploy.py`'s `build_release` / `build_member` after the build and
  before anything is tagged. `tests/contracts/test_wheel_install_gate.py` drives
  the probes on a hand-built wheel installed offline — a module importing an
  undeclared distribution behind a clean `__init__` FAILS, the same wheel cleaned
  PASSES, a module under a directory without `__init__.py` is still imported, a
  wheel shipping nothing fails rather than passes — and asserts all three call
  sites; `tests/contracts/test_release_coverage.py` fails until a new workspace
  member has an entry in `PROBES`. Each was observed red under an isolating
  mutation: probing only the top-level package (2 tests red), skipping the
  `__init__`-less directory (1), dropping the gate from `build_release` (1),
  commenting out the CI `run:` line (1). Code fix: `watchfire==0.3.1` moved to
  `[project].dependencies`, removed from the dev extra and group, exact pin kept
  because `@cites` raises `CitationParseError` at import time on a citation its
  parser rejects.
- **Verified red**: Step 4b route 1. The shipped gate, copied into a detached
  worktree of the pre-fix commit `828849fa`, `python3
  scripts/check_wheel_install.py --package rwa-calc`:

  ```
  rwa-calc: the wheel does not work from a clean install.
    - import rwa_calc.analysis.comparison -> ModuleNotFoundError: No module named 'watchfire'
    ...
    - import rwa_calc.api -> ModuleNotFoundError: No module named 'watchfire'
    ...
    - console script rwa-ui = rwa_calc.ui.app.main:main -> ModuleNotFoundError: No module named 'watchfire'
    - from rwa_calc.api import CreditRiskCalc; from rwa_calc.ui.app.main import create_app failed:
    - the app from rwa_calc.ui.app.main:create_app exited with 1 before answering:
  ```

  Exit 1: 216 of the 266 shipped modules fail, every one on `watchfire`;
  `rulepack-diff --help` passes, its module reaching no `@cites`. On the genuine
  article as well: the same probes against the published
  `rwa_calc-0.3.34-py3-none-any.whl`, installed from PyPI with its declared
  dependencies, report 208 failed imports, all `watchfire`, and the same three
  entry-point failures. After the fix, on this tree: `imported all 266 modules`,
  `resolved console scripts: rulepack-diff, rwa-ui`, `served
  rwa_calc.ui.app.main:create_app: GET / -> 200, GET /static/favicon.png -> 200`,
  rwa-filer `imported all 43 modules`; exit 0 in about 9 seconds. Separately, the
  real `rwa-ui` console script, run from a clean install of the built wheel,
  answered `GET /` with 200 (`<title>RWA Calculator</title>`).
- **Not closed by this entry**: 0.2.24–0.3.34 stay broken on PyPI until the next
  release ships. The workaround is to add the dependency by hand (`uv add rwa-calc
  watchfire==0.3.1`, or `uvx --from rwa-calc --with watchfire==0.3.1 rwa-ui`).
  Whether to yank those releases is a maintainer decision and was not taken here.
- **Lesson**: graduated to a check — the 2026-11-14 row of the `.claude/LESSONS.md`
  Graduation ledger. The general form: *a gate whose environment is a superset
  of the user's cannot see what the user lacks.* And `No module named X` from a
  dev gate says what the package needs before it says anything about the dev
  environment.

## 2026-11-16 — The rule engine read every sum in a rule from its text, and summed all of OF 08.02's grades where the gateway sums one

- **Defect**: `boe_b0761` (ERROR) reads `{t: OF08.02.01.01, c: 0070} i=
  isum({t: OF08.02.01.01, c: 0040; 0050; 0060, seq: True})`: each obligor
  grade's total outflow equals that grade's guarantees, credit derivatives and
  other funded protection (PS1/26 Annex II, OF 08.01 cols 0040-0080, which OF
  08.02 applies "for the corresponding numbered columns" per grade).
  `rwa_filer.boe` took every `seq: True` reference on an open-row table over
  every row of the sheet. So it compared each grade's 0070 with 0040-0060 summed
  over all grades, and failed every grade of every OF 08.02 sheet with more than
  one. A user reported it from the app: "it's only taking the first value in
  C0070, whereas the other ones is a sum."
- **Why the text cannot say**: the summed reference in `boe_b0752_8` (OF 08.01's
  class total equals the sum over every grade) has the same shape. The two
  differ only in the Bank's XBRL formula. In `vr-boe_b0752_8.xml` the summed
  variable covers `eba_dim:OGR` with its own typed-dimension filter, so it binds
  every grade at once. In `vr-boe_b0761.xml` OGR is filtered only for the
  variable set, which covers nothing, so implicit filtering matches it to the
  grade `v0` is read at.
- **Rules**: every summed reference on an open-row or open-sheet-axis table, in
  every packaged rule book with a taxonomy pack, was set against the v4.1.1
  formulas. The scan found 34 (reference, dimension) pairs in 28 rules misread,
  all enforced. Summing every row where the formula sums one:
  `boe_b0760`-`b0763` (OF 08.02), `v7372_m`-`v7377_m` (C 14.01 against C 14.00,
  per securitisation), `v11871_m` (C 06.02, per entity), SDDT
  `boe_b0117_ss`-`b0122_ss` and `v11871_m`, and MREL `boe_b4101`, `boe_b4102`
  (BR 01.00, per instrument). The other direction, reading one member at a time
  where the formula sums them all: `boe_b0816`-`b0822` and `boe_b1043` on OF
  08.06's open type-of-specialised-lending axis. The sheet (z) axis was checked
  the same way: 0 mismatches.
- **Proof that this is the gateway's reading**: on a two-grade OF 08.02 return,
  Arelle 2.47.5 with the Bank's v4.1.1 package gave `boe_b0761` PASS (2, 0) and
  the engine FAIL (0, 2) — `c0070 = -100` against `c0040;0050;0060 = 6 cell(s),
  sum -150`.
- **Escape class**: `path-never-exercised`. The engine's semantics are pinned to
  Arelle in two places, and neither ever reached a table with more than one
  row:
  - The opt-in sample oracle runs on the Bank's own sample instances. Those
    carry ONE open row in OF 08.02, C 14.01 and C 06.02, and no member on OF
    08.06's open axis. There a sum over every row equals a sum over one, so the
    two readings agree.
  - The referee differential's golden returns carry no OF 08.02 facts at all
    (the filing path does not yet place OF 08.02), and none of the 28 rules
    fires on any of them.

  Secondary: `test_a_sequence_reference_takes_every_row_of_an_open_row_table`
  pinned the cross-template case, which is right. The engine's docstring then
  generalised it to every open-row table, a sentence the test shared
  (`test-shared-the-assumption`).
- **Gate change**:
  - `packages/rwa-filer/tests/summed_returns.py` builds three returns (PRA001,
    PRA116, MRL003) with several rows in each open-row table and two members on
    OF 08.06. Each family has a row that holds and a row that breaks.
  - Arelle's counts on all 28 rules, and on the `boe_b0752`/`b0814` control
    family, are kept in
    `packages/rwa-filer/tests/releases/4.1.1/oracles/summed_references_oracle.json`,
    regenerated by that module's `main`, never by hand.
  - `packages/rwa-filer/tests/boe/test_summed_references_oracle.py` runs in CI
    with no Arelle and no Bank files. It asserts the engine's counts equal
    Arelle's rule by rule, and adds two adequacy assertions: every misread rule
    fires, and read from the text alone every one of them is counted
    differently, so the returns can see the defect.
  - Six semantics tests in `packages/rwa-filer/tests/boe/test_engine.py` pin the
    reading on the synthetic pack: per row, every row beside a single cell, a
    per-row count, the cross-table control, an open axis spanned and one not.
  - `packages/rwa-filer/tests/boe/test_formulas.py` pins what the reader takes
    from a formula, what the importer writes and what the catalogue reads back.
- **Verified red**: with `engine.py` reverted to HEAD and the regenerated rule
  books and catalogue in place, `uv run pytest
  packages/rwa-filer/tests/boe/test_summed_references_oracle.py
  packages/rwa-filer/tests/boe/test_engine.py` gave `6 failed, 71 passed`. The
  failures were `test_every_rule_is_counted_as_arelle_counted_it` for MRL003,
  PRA001 and PRA116, and the three semantics detectors (`assert (0, 3) == (2,
  1)`, `assert (0, 1) == (1, 1)`, `assert (0, 2) == (1, 0)`). With the fix: all
  pass. The measured module was checked to be the reverted one before the run.
- **The fix**:
  - `boe/formulas.py` reads, for every variable bound as a sequence, the
    dimensions its own filters cover, through boolean filters. Set-level
    filters cover nothing.
  - `boe/importer.py` writes them as `spans`, and `Rule.spans_by_variable`
    reads them back, in the fingerprint when present.
  - `boe/engine.py::_select` takes every row or member of an open dimension a
    summed variable covers, and iterates and matches one it leaves uncovered.
  - A rule book built without the taxonomy package is read from the text, as
    before.
  - `scripts/build_filer_release.py 4.1.1` rebuilt the release. The rule books
    differ from HEAD only by `spans`, and the measurements are unchanged. All
    591 summed variables match an independent reading of the formula files.
- **What the fix moved**:
  - The Arelle-pinned sample oracle is unchanged: 7 passed, before and after.
  - On the golden returns, none of the 28 rules fires, so the referee
    differential cannot move.
  - The template-level engine (`rwa_filer.validate`) was not affected. It
    already reads a sum at its coordinate's row, and `boe_b0760`-`b0763` pass
    on the 2-7-grade C 08.02 sheets of `crm-substitution` and `irb-classes`. Our
    C 08 figures were right; only the verdict on them was wrong.
- **Lesson**: the workbook is a summary of the formula, and whatever the summary
  drops can only be read from the formula. That is now true of two things: the
  dimensions a formula closes (2026-11-13) and those its sums cover. Separately,
  an oracle measured on data with one row per table cannot tell a row-wise
  reading from a table-wise one. The data must have the shape that separates
  them.

The entries below were written together on 2026-11-16 from a review of the Bank
of England's v4.1.1 PRA001 validation rules against our output and against our
two rule engines, not from separate `/postmortem` runs. Each item was fixed in a
lane worktree and reviewed before merge (lanes L, Z, X, Y, R and G); the shas
are the lane commits, and `6e8b73d` finished two of them once the lanes had
merged. A movement quoted here is that lane's own, measured against its parent
commit; the merged tree re-banks every ratchet once, so a banked figure can
differ by what the other lanes moved.

Six of these defects — OF 09.02's classification, OF 08.01 column 0010, its
greyed cells and retail maturity, its conversion-factor rows, the output-floor
add-on in OF 08 and the retail guarantor — were listed under "What it exposed —
true before, visible now, each left open" in the 2026-11-13 entry on the IRB
sheet axis, each with an owning bullet. Those entries are that list being
worked. The seventh item on the list, the fractional average maturity, was fixed
too (`b347728`, P2.61) and has no entry: the structure check `STR006` refused
every such return, so no fraction was ever filed and no wrong figure reached
output. The returns it blocked are an availability defect that a gate stopped,
which none of the eight classes describes.

Four entries (row 0015, the loan split, the substituted leg, the PD column) name
one missing gate: the gateway engine computed a Warning-severity verdict on every
registered return and nothing kept it. That gate was built in the same batch
(`269cae1`, `3295585`): the supervisory register's gateway leg,
`known_gateway_breaks` (every gateway break on the registered Basel 3.1 returns, keyed on
rule, portfolio and severity, two-way ratcheted) and `known_engine_disagreements`
(every rule on which the two engines give opposite verdicts), in
`tests/acceptance/reporting/test_supervisory_validations.py`, with
`tests/contracts/test_gateway_break_registers_agree.py` holding its Error half to
the filing-mapping baseline. Before it was banked it failed with `80 NEW gateway
break(s) ... 43 of them Error-severity` and `21 NEW disagreement(s)`; the
reviewers then turned each leg red by dropping or adding one pair of the banked
register. It closes those four entries' general limb; their rule-anchored tests
close the rest.

The review also produced the publisher-issue register
(`docs/rwa-filer/publisher-issues.md`, PI-01 to PI-40): rules that a correct
return fails. Those are not escapes and have no entry here; where a fix leaves a
published rule failing on a correct return, the entry names the issue.
`tests/contracts/test_register_publisher_issues.py` (`269cae1`, `3295585`) now
requires every register reason on such a rule to cite the issue or rebut it.

## 2026-11-16 — rwa-filer enforced rules the Bank of England had switched off at its gateway, and nothing in the repository read the list that says so

- **Defect**: the Bank changes how its gateway runs some rules after a taxonomy
  is published. Its "Banking validations deny list"
  (`boe-banking-validations-deny-list-november-2026.xlsx`, Note sheet): *"These
  validation execution amendments are applied post-taxonomy publication and
  therefore override the information provided in the relevant taxonomy and the
  taxonomy validations spreadsheet. [...] Deactivate - The rule will not be
  executed in the data collection system and reporters are not expected to meet
  the requirements of this rule."* Sheet "Version 4.1.1" deactivates PRA001
  `boe_b0710`, `_1`, `_2`, `_3` and `boe_b0746` from 2026-10-19 and `boe_b0272`,
  `boe_b0274` from 2026-11-16, the PRA116 `boe_b0063_ss` family from 2026-10-19
  and PRA115 `boe_b1014`, `boe_b1022` from 2026-05-14, and downgrades MRL001
  `boe_b4006_1/_2` and `boe_b4008_1/_2` to Warning. `rwa-filer` enforced every
  one as published, in both engines. Measured before the fix: 8 of the 15
  registered Basel 3.1 returns (`ccr`, `netting`, `netting-mismatch`, `off-bs`,
  `over-collateralised`, `re-split`, `row-scope`, `sa-classes`) had `boe_b0710`
  as their only Error-severity break, so `rwa-filer validate` and
  `export_filing_package` reported them blocked where the gateway accepts them,
  and `rwa-filer compare` reported `boe_b0710` as a break in both returns.
- **Rule**: `boe_b0710` and its family (ERROR) — known issue #22 of the
  November 2026 log: *"The scope of the formula has been erroneously extended
  beyond row 0080"*; publisher issue PI-22, acknowledged. Not a regulatory
  escape: no figure was wrong, the verdict on it was.
- **Origin**: `rwa_filer.boe` and `rwa_filer.validate` take their rule
  population from the packaged rule books, built from the taxonomy package and
  the Bank's workbook. Neither carries the deny list. The known-issues log was
  downloaded (`scripts/download_docs.py`, P2.59) and read by nothing.
- **Escape class**: `no-gate-exists`. Every gate that judges our verdicts agreed
  with the stale one: the Arelle-pinned sample oracle and the referee
  differential run the taxonomy's formulas, which still contain these rules, and
  the supervisory register runs the Bank's workbook. The plan shows the cost.
  Earlier on 2026-11-16, before this fix, P2.63 was closed "as a RULE LIMIT"
  with the break to stay "banked as a liability", saying `boe_b0710` "is not in
  its known-issues log as of 27 August 2026" (commit `59e3c07` attributes it to
  the published rule's scope) — four weeks after the Bank had switched it off.
  The reading of the rule was right. The information about it was a release out
  of date, and nothing could say so.
- **Gate change**:
  - `packages/rwa-filer/src/rwa_filer/boe/data/deny/4.1.1.json`, the packaged,
    release-keyed list. It is imported, never hand-edited, by
    `scripts/build_filer_release.py 4.1.1 --deny-list` or
    `rwa-filer rulebook deny-list import`, joined to the known-issues log for
    the issue number. `--check` compares the packaged file with the Bank's
    workbook in `docs/assets/`.
  - `packages/rwa-filer/tests/test_shipped_releases.py` deny contracts: every
    shipped release has a list, none is stray, every entry names a rule of its
    module.
  - `packages/rwa-filer/tests/validate/test_deny_application.py` (gateway
    engine) and `packages/rwa-filer/tests/rules/test_deny_template_engine.py`
    (template-level engine, with the downgrade path pinned in `967fe39`): a
    deactivated rule is `NOT_EVALUATED`, reason `deactivated_by_publisher`; a
    downgraded one is a Warning (`VAL002`). Each keeps a leg dated before
    2026-10-19 on which `boe_b0710` still fails, so the test stays red-able.
  - `packages/rwa-filer/tests/workflow/test_compare.py` (`967fe39`): `compare`
    judges both returns by the list in force on its `--submission-date`.
  - The referee compares Arelle with the published verdict
    (`RuleResult.formula`), held by
    `packages/rwa-filer/tests/referee/test_differential.py::TestTheBanksDenyList`.
  - `scripts/check_wheel_install.py`'s probe loads every shipped list and runs
    `rulebook deny-list`.
- **Verified red** (`a27ecf7`, against the unchanged code):
  - gateway engine, the PRA001 corporates return run on 2026-11-16:
    `assert ('FAIL', '') == ('NOT_EVALUATED', 'deactivated_by_publisher')`;
  - template-level engine, an OF 07.00 frame breaking `boe_b0710`:
    `assert [('boe_b0710', ...)] == []` (still enforced);
  - the CLI on the same return: `[VAL001] ERROR: Validation rule boe_b0710 does
    not hold in 1 of 1 evaluation(s) - an Error-severity break rejects the
    submission`;
  - the referee with the formula unwrap mutated out: `'disagree' != 'agree'`.

  The new test files fail to collect on the parent (`ImportError`), so the
  behavioural red was taken with a probe written against the old API; the
  reviewer reproduced it on the real 4.1.1 return at both commits.

  Two limbs of the gate change were **OPEN** under the closing rule, because no
  red line was quoted for them:
  - **OPEN**: `967fe39`'s `compare` and template-level downgrade tests. Its
    message says they were "observed red with the deny list not applied" and
    quotes no line.
  - **CLOSED (P5.77)**: the `scripts/build_filer_release.py 4.1.1 --deny-list
    --check` gate. Observed red on the unchanged script, with a later-dated
    workbook (the November list plus one `Deactivate` row) beside the November
    one in `docs/assets/`: `[DIFF] packages/rwa-filer/src/rwa_filer/boe/data/deny/4.1.1.json
    is out of date: it does not match
    boe-banking-validations-deny-list-december-2026.xlsx`, exit 1. The same
    probe found it failing open: renamed `...-december-2026-v2.xlsx`, the
    workbook was skipped (its name gives no month and year) and the November
    list checked `[OK]`, exit 0. An undated file now fails the check
    (`UndatedBankFileError`). `tests/contracts/test_bank_publications.py` holds
    both directions and the undated case. The `[DIFF]` line has since been
    reworded to name the file that moved: it named the deny-list workbook even
    when only the known-issues log had moved.
- **What the fix moved**: no figure. Filing-mapping ratchet
  `error_rule_breaks` 64 → 50 (`boe_b0710` 13 → gone, `boe_b0710_1` 1 → gone).
  Register: b31 `boe_b0710` and `_1` leave `known_broken_rules`, `_2` and `_3`
  leave `known_vacuous_rules` — because the rules are no longer enforced, not
  because a cell went dark. Coverage `union_binding_rules_b31` 390 → 387.
  Referee: no movement; `compare()`'s inputs are identical on all 15 returns.
- **Not closed by this entry**:
  - The list changes monthly, between taxonomy releases, and `--check` runs only
    after someone downloads the newer workbook. A list published next month
    reaches no gate. Filed as P5.77. Until it lands, this escape is closed for the
    16 November 2026 list only.

    **Closed by P5.77.** `.github/workflows/bank-publications.yml` (weekly, on
    demand, and on a pull request touching the deny list or the register) runs
    `scripts/check_bank_publications.py`. That script finds the Bank's current
    files by the links on its banking reporting page, downloads them, and runs
    `--deny-list --check` for every shipped release. The workflow then runs
    `tests/contracts/test_known_issues_dispositions.py` with
    `RWA_BANK_FILES_REQUIRED` set. That test requires every entry of the newest
    log to be deny-listed, logged on a publisher issue, or dispositioned with a
    kind it checks against the log.
    - **Red before the fix**: the accounting, run against the November log with
      no dispositions, listed exactly the 20 entries nothing covered (#1-#14,
      #16-#20, #25). The fetch's tests failed to import the absent script.
    - **Still owed**: four open entries name a rule 4.1.1 ships and are covered
      by nothing: #10, #11 (LVR002 `boe_b0057`, which the Bank says misfires and
      "will be deactivated"), #12 and #19. They are parked `owed` on
      `OWNER: P5.92`, the bullet that deny-lists them or logs them on a
      publisher issue. Until it lands, P5.77's "packaged or cited" is not met
      for these four. An owner must be a bullet the plan holds open, as in the
      other parked registers (P5.83). The first cut parked them on P5.91, which
      the plan had closed for an unrelated fix, and every check was green.
      `test_every_disposition_has_a_known_kind_a_reason_and_an_open_owner_where_owed`
      now reads the plan on every dev-loop run, with or without the Bank's log.
      Red on P5.91, all four named: `4.1.1 #10: OWNER: P5.91 is not a bullet
      IMPLEMENTATION_PLAN.md holds open (closed, pruned or never filed), so it
      owns nothing`.
    - **Limit**: the scheduled run's first red can only come from
      `workflow_dispatch`, because a `schedule` fires on the default branch
      only.
  - `rwa_calc.reporting.filing.bindings.derive_variant_columns` still reads
    `.enforced`, which now moves with the date. Repoint it at
    `published_in_force` once rwa-calc's `rwa-filer` floor reaches the release
    that ships it (the partition is identical today, measured; P6.59).
- **Lesson**: a published rule book describes the gateway on the day it was
  published. Before calling a rule broken, or a rule limit, read the Bank's
  current deny list and known-issues log; both override the taxonomy. (LESSONS
  C5, amended.)

## 2026-11-16 — CAPITAL: the Basel 3.1 equity transitional was coded as a floor that never bound, and the audit that should have caught it read the code as the rule

- **Defect**: `engine/equity/calculator.py::EquityCalculator._apply_transitional_floor`
  applied the PS1/26 Credit Risk: General Provisions rule 4.2 / 4.3 weights as
  `pl.max_horizontal(risk_weight, transitional_rw)` under an Art. 133 weight
  that was already 250% or 400%. max(250%, 160%) is 250% and max(400%, 220%) is
  400%, so it changed no weight on any date. A firm without IRB permission on
  31 December 2026 was weighted 250% / 400% in 2027, 2028 and 2029, where the
  rules assign 160 / 190 / 220% and, for higher risk equity, 220 / 280 / 340%.
  RWEA on such holdings was overstated by 56% (standard) and 82% (higher risk)
  in 2027. The same function labelled every row `sa_transitional` (subordinated
  debt, CIUs, firms with IRB permission, 2030), and derived `equity_higher_risk`
  from a narrower predicate than the one that assigned 400%.
- **Rule** (`ps126app1.pdf`): p.20, rule 4.1: *"4.2 and 4.3 only apply to an
  institution that did not have permission to use the Internal Ratings Based
  Approach under Article 143 of CRR on 31 December 2026."* Rule 4.2: *"... equity
  exposures that are not higher risk equity exposures or within the scope of
  paragraph 6 [...] shall be assigned the following risk weights: (1) 160% [...]
  2027; (2) 190% [...] 2028; and (3) 220% [...] 2029."* Rule 4.3 (p.21): the same
  for higher risk equity, 220% / 280% / 340%. "Higher of" appears in chapter 4
  only in rules 4.6 and 4.8, which are for firms with IRB permission.
  **Direction: RWA-REDUCING** for the affected population; capital was
  overstated.
- **Origin**: the floor in `_apply_transitional_floor`. Plan item P1.296
  entrenched it: its audit (`IMPLEMENTATION_PLAN.md` line 175) rejected a
  correct claim, "transitional 160% in 2027", as "WRONG", describing rules
  4.2 / 4.3 as *"a firm-specific grandfathering provision for firms coming off
  IRB equity permission ... applied as an upward `max_horizontal` floor"* and
  citing the code line. That is the code's mechanism, with rule 4.1's scope
  inverted. The reading was then implemented: `fcsm_equity_collateral_rw` was
  set to 250% for Basel 3.1 on the strength of it.
- **Escape class**: `test-shared-the-assumption`, with `wrong-premise` and
  `path-never-exercised` contributing — the order both independent designs of
  the fix gave. Fifteen tests, the specification page and the human-reviewed
  oracle case ORC-080 were written from one sentence, "the transitional is a
  floor", and ORC-080, the gate that exists to read the rule independently of
  the code, read Art. 133(3) without the General Provisions Part that modifies
  it. `wrong-premise` contributed but is not the class: it is a wrong bullet
  faithfully implemented, and here the floor came first. P1.296's audit cited
  the code line (`engine/equity/calculator.py:560-566`), recorded the code's
  mechanism as the rule and the correct claim as "WRONG", and so entrenched the
  defect rather than caused it — only `fcsm_equity_collateral_rw` was set from
  it (P1.392). `path-never-exercised`: no registered portfolio held direct
  equity of a firm without IRB permission in 2027–2029 (`b31/rich` is an
  IRB-permission run), so the supervisory register, the ratchets and the goldens
  could not see the RWEA either.
- **Gate change**:
  - `tests/oracle/expected_values.json`: ORC-080 re-derived from the quoted rule
    text (2.50 / 2,500,000 → 1.60 / 1,600,000), and ORC-284 added (higher risk,
    the Glossary limbs, 2.20 / 2,200,000).
  - `tests/acceptance/basel31/test_sa_equity_transitional_rules_4_1_4_3.py`:
    the rule 4.2 and 4.3 weights over six dates; the exclusions (subordinated
    debt, every CIU, the central-bank type, Art. 133(6)(c) significant
    investments); the firm fact and its override; `CFG003`; and a full-pipeline
    book with two moving and three surviving legs.
  - `tests/unit/test_equity_transitional_carriers.py`: the carriers are
    non-null only on legs whose weight rules 4.2 / 4.3 set.
  - With the next entry's fix (`ee96beb`), the registered
    `b31/equity-transitional` portfolio (`RUNS`, Basel 3.1 only), which closes
    the `path-never-exercised` limb.
  - For the contributing class's prescription (strengthen Wave 0), P5.78:
    `.claude/agents/premise-auditor.md` now requires an audit whose reading
    agrees with the code to quote the rule's scope sentence, any modifying
    provision and the operative verb, with page index, before it relies on the
    code's mechanism. It must also say in one line whether the mechanism matches
    the verb. Its mandatory `## Scope sentence and operative verb` output section
    holds this. The criterion fires on **any** verdict, not only `refuted`,
    because P1.296 rejected one claim inside a confirmed diagnosis. It fires when
    the audit narrows a bullet claim to what the code already does, or cites a
    `file:line` as evidence of a rule. Wave 0 reviewer criterion C0.9
    (`.claude/commands/next-items.md` Step 4d) checks the section. All three
    lists of what fails a triggered audit (the auditor's, C0.9's `revise`
    sentence, `/implement-scenario` Step 0's) name the modifying-provisions
    line: an audit that treats the article as controlling can quote its scope
    and verb, match them to the code, and never reach the rule in another Part
    that changes it, which is how ORC-080 read Art. 133(3) without rule 4.2.
    Step 3a used to drop a `refuted` audit without a reviewer, so C0.9 could not
    fire on the verdict that closes a bullet for good. It now sends every
    verdict to the Wave 0 reviewer first and stops a refuted item only on a
    pass. The state table's `pass` row defers a refuted Wave 0 item to Step 3a
    rather than advancing it to Wave 1. Step 7 closes a refuted bullet only on
    drop reason `premise-refuted:`, and leaves open the bullet of a refutation
    dropped as `revision-failed-premise_audit` or `reviewer-drop-premise_audit`.
    `/implement-scenario` Step 0 makes its orchestrator apply C0.9 itself on
    every verdict, a refutation expressly included, before its refuted branch
    stops. Pinned by `tests/contracts/test_wave0_scope_verb_criterion.py` (27
    tests). It reads the section title from the auditor's output format, the
    verdict tokens from its `PREMISE:` line, Wave 0's name from the waves table
    and the drop reasons from Step 3a and the state table. It asserts the quote
    requirements of the auditor's body and of C0.9 on their text with that
    title (and C0.9's own title sentence) stripped. The verdict-gating detector
    runs on C0.9, the auditor's criterion, its output placeholder and Step 0's
    paragraph. It sees five gate shapes and is self-tested on the repo's own
    gated text (C0.5 and the Corrected-premise placeholder) and on paraphrases
    built from each verdict token. Red on the three harness files at `7dadcaf`
    (the batch base): `26 failed, 1 passed`. The pass is that self-test on the
    repo's gated text, green in both states by design. 43 mutations of scratch
    copies each turned at least one test red, and the unmutated copy gives `27
    passed`; each mutation asserted that it applied. They covered:
    - the scope-sentence quote removed from the auditor's list, its placeholder,
      C0.9's requirement and C0.9's `revise` list; the verb quote removed from
      the first three of those;
    - the modifying provision removed from the auditor's list, from C0.9's
      requirement, from each of the three fail lists, and its "none found" form
      from the placeholder;
    - the verb-versus-mechanism line removed from the auditor's body, from
      C0.9's requirement, from C0.9's `revise` list and from Step 0's;
    - the "shall be assigned" finding sentence removed from either file;
    - trigger (a) dropped from the auditor, trigger (b) from C0.9, and the (b)
      exception widened past question 2 three ways;
    - C0.9 deleted, or gated by an opening "When the verdict is", "It is
      checked when the verdict is" or "If the verdict is"; the auditor's
      trigger made refuted-only or "triggered on a `refuted` or `rescoped`
      verdict"; its placeholder opened "`refuted` and `rescoped` only";
    - the "not triggered" form dropped;
    - Step 3a's refuted branch reverted, or stopping "on pass or on a second
      revise"; the table's `pass` row reverted, or advancing the refutation;
    - Step 7 closing "or any other", or on `revision-failed-premise_audit`, or
      not leaving `reviewer-drop-premise_audit` open;
    - Step 0's paragraph removed, its refutation excluded, or its refuted branch
      stopping without naming C0.9;
    - the stale "no PRA CRM Part" caveat restored.

    The verdict-gating guard failed twice in review before this. Its first
    version read only the opening clause and missed a gate behind C0.9's title
    sentence. Its second ran only on C0.9 and knew two gate shapes, so "If the
    verdict is `refuted`", the placeholder copied from its Corrected-premise
    sibling, and a gated auditor trigger were all green. These are text
    detectors. They see the shapes listed, not every way the criterion could be
    weakened in prose. This checks conformance only. A reviewer can see that the
    quote is there and cited, but not that it is true: it has no `uv run
    python`, and `regulation_text.py` cannot resolve a PRA Part rule such as
    General Provisions 4.1.
- **Verified red** (`e9a84a7`, observed in the lane and reproduced by both
  reviewers against `ba53bd0`):
  - `tests/oracle`: ORC-080 `risk_weight oracle 1.6000000000 engine
    2.5000000000 rel err 5.62e-01`, ORC-284 `oracle 2.2000000000 engine
    4.0000000000` — `2 failed, 220 passed`;
  - the acceptance file: `43 failed, 46 passed` — `assert 2.5 == 1.6`,
    `assert 4.0 == 2.2`, `assert 2.5 == 1.9`, `assert 4.0 == 3.4`, and the two
    moving pipeline legs at `rwa_final` 2,500,000 / 2,000,000;
  - the carrier test: `19 failed, 11 passed` — the label on subordinated debt,
    CIUs, the significant investment, the IRB firm and 2030, and a `KeyError`
    on `risk_weight_pre_equity_transitional`.

  The 30 exclusion cases are green in both states by design; each was shown red
  under a one-change mutation (CIU exclusion dropped: 17 red; significant
  investment exclusion dropped: 6; the transitional applied to every leg: 35).
- **What the fix moved**: per 1,000,000 of exposure held by a firm without IRB
  permission, 2027 160% (was 250%) and 220% higher risk (was 400%); 2028 190% /
  280%; 2029 220% / 340%; from 1 January 2030 unchanged. RWA moves 0.00 on all
  30 previously registered runs, none of which holds such equity; the new
  `b31/equity-transitional` run carries the moved weights. One new output on a
  registered run: a `CFG003` WARNING on `b31/rich`, an IRB-permission firm,
  because rules 4.4–4.6 are not implemented. No golden, register entry or
  ratchet moved in `e9a84a7`.
- **Found in review and fixed before merge** (`13ac439`): the first fix's rule
  4.1 firm fact counted F-IRB and A-IRB permission only. A firm whose only IRB
  permission is slotting has permission under Art. 143 (PS1/26 Art. 143(2A),
  p.81: *"(a) the Slotting Approach; (b) the Foundation IRB Approach; or (c) the
  Advanced IRB Approach"*; slotting sat in the IRB chapter on 31 December 2026
  too, old Art. 153(5)), so rule 4.1 takes it out of rules 4.2 / 4.3. It now
  keeps the Art. 133 weights and gets `CFG003`, as every IRB-permission firm does
  until rules 4.4–4.6 are implemented; `test_a_slotting_only_firm_had_irb_permission`
  was red first (`assert 1.6 == 2.5`). Two qualifications from the reviews:
  equity such a firm held under Standardised permission on 31 December 2026
  takes the rule 4.2 / 4.3 weights under rule 4.5(1), so 250% is the engine's
  interim treatment, not a corrected figure; and the move reaches only a run
  given an explicit `irb_permissions` map with slotting and no F-IRB / A-IRB (a
  `PermissionMode.IRB` run already counted as permitted). Never released, so not
  an escape of its own. The `CFG003` message now names rules 4.5(1) and 4.6.
- **Not fixed here**, each filed: rules 4.4–4.6 for firms **with** IRB
  permission (capital; its design measured `b31/rich` +400,000 and 49 golden
  cells), P1.389; CRR routing of a slotting-only firm's equity, which still
  reads F-IRB / A-IRB permission only, P1.390; the CIU look-through path under
  rules 4.7 / 4.8, P1.391; `fcsm_equity_collateral_rw` (Art. 222(3)) stays 250% in
  2027–2029, P1.392; pre-existing defects in the equity weight chain, P1.393;
  equity booked on the loans table keeps 250% with no transitional (`SA005`),
  P1.344.
- **Lesson**: an audit that agrees with the code may have read the code. Where a
  rule says "shall be assigned", a floor in the code is a finding, not a
  confirmation, and the rule's scope sentence (here rule 4.1) decides who it
  applies to before the weights do. (LESSONS A1, amended.)

## 2026-11-16 — OF 07.00 memorandum rows 0371-0374 published nothing for two months, and the register recorded the gap as a vacuous rule

- **Defect**: OF 07.00 rows 0371–0374 report equity under the transitional
  (PS1/26 Annex II pp.97–98). They were null on every return. P1.371
  (2026-09-10) admitted class (p) equity to OF 07.00 and recorded the rows as a
  residual: the carriers `equity_transitional_approach` and `equity_higher_risk`
  were stripped at the aggregator exit. The residual's diagnosis — "the fix is
  two `EdgeColumn` entries, NOT calculator work" — was also wrong: the carriers
  were mis-populated, labelling every equity row (see the entry above), so
  sealing them as produced would have filled the rows with the wrong
  population.
- **Rule**: `boe_b0710_2` (ERROR, scoped to sheet 0016 and rows 0371–0374
  alone). It is now deactivated at the gateway (PI-22), so after this fix no
  enforced rule reads these rows. Once the rows are filled, a correct return
  breaks `boe_b1016`, `boe_b1031` (ERROR) and `boe_b0491`, `boe_b0506`
  (WARNING): publisher issue PI-01, because Annex II p.95 puts transitional
  RWEA on the Article 133 row and every rule 4.2 / 4.3 weight is below that
  row's weight.
- **Origin**: `contracts/edges.py` (`AGGREGATOR_EXIT_EDGE` declared neither
  carrier) and `engine/equity/calculator.py` (the carriers' population).
- **Escape class**: `caught-and-parked`. Three tests pinned the null rows, the
  last written to go red the moment a carrier was sealed, and the register held
  `boe_b0710_2` as `VACUOUS` pointing straight at them. The plan text said the
  residual "needs a P-code at the next refresh"; it never got one. The row-0280
  mis-rowing this fix also prevents (transitional legs banded on their
  transitional weight would fall into "Other risk weights") is not an escape: it
  would exist only if the entry above had landed alone.
- **Gate change**: the registered `b31/equity-transitional` portfolio (a firm
  without IRB permission at 2027-06-01: listed 1,000,000 and young unlisted
  500,000 that move; Art. 133(5) subordinated debt 200,000 and an
  Art. 133(6)(c) holding 300,000 that do not; a 2,000,000 corporate anchor);
  `tests/acceptance/reporting/test_of07_equity_transitional_rows.py` (row
  placement on the registered book, and `boe_b0458` / `boe_b0458_1` on the
  gateway); `tests/unit/reporting/corep/test_c07_equity_transitional_band.py`;
  `tests/contracts/test_equity_transitional_edge.py` (the three carriers are
  declared on the exit edge). The pinning test in
  `tests/acceptance/reporting/test_p1_371_equity_class_p.py` is rewritten to
  assert the carriers present and null on `b31/rich`, an IRB-permission firm.
- **Verified red** (`ee96beb`, on the entry above's engine; reproduced by the
  reviewer against `e9a84a7`): unit `7 failed, 23 passed` (`r0250 c0200 400 vs 1,700`;
  `r0261 None vs 700`; `r0280 c0200 2,000.0 is not None`); contract
  `5 failed, 4 passed` (`stripped by the aggregator-exit seal:
  [equity_higher_risk, equity_transitional_approach,
  risk_weight_pre_equity_transitional]`); acceptance `13 failed, 16 passed`
  (`r0371 / r0372 c0010 None`; `boe_b0458 FAIL (satisfied 0, unsatisfied 7)`).
  The old pinning test failed as its docstring said it would. One-change
  probes: the band coalesce removed, 11 red; the memorandum sheet term removed,
  3 red, unit tests only (no labelled CIU leg exists to reach it on the
  pipeline).
- **What the fix moved**: no RWA. On `b31/equity-transitional`, equity sheet:
  r0250 1,300,000 / 2,350,000, r0261 500,000 / 1,100,000, r0371 500,000 /
  1,100,000, r0372 1,000,000 / 1,600,000, r0280 empty. No golden moved
  (`b31/rich` is an IRB-permission firm). Register: the PI-01 rules become
  known breaks on the new run, cited to PI-01; `boe_b0710_2` leaves the register through the
  deny list (entry above) rather than through this fix.
- **Not fixed here**: rows 0373 / 0374 and OV1 row 11 stay null until rules
  4.4–4.6 land (P1.389); the memorandum-row sheet term is reached by no registered
  leg until then.
- **Lesson**: a residual written into a closed bullet is parked with no owner,
  whatever its words say. A diagnosis attached to it ("two `EdgeColumn`
  entries") is a claim like any other and needs measuring before it is
  sealed.

## 2026-11-16 — CAPITAL: a natural person was accepted as a provider of unfunded credit protection, and the test written to check the Art. 201 list probed only the path where a null weight declined it

- **Defect**: the Art. 201 gate in `assign_guarantor_approach` covered corporate
  guarantors only ("Non-corporate classes are governed by other Art. 201 limbs
  and not gated here"). A natural person (`entity_type` `individual`,
  `natural_person` or `retail`, guarantor class `retail_other`) went through. On
  an F-IRB beneficiary whose guarantor carries an internal PD, the engine
  applied parameter substitution at the person's retail PD. On
  `crm-substitution`, the S2 leg — 3,300,000 covered by a natural person with an
  internal PD of 2.00% — moved from the obligor's corporate risk weight
  1.1178122 (CRR) / 0.9373687 (Basel 3.1) to the retail 0.6146563 / 0.5154350.
  On SA and slotting beneficiaries the same guarantee was declined only by
  accident: `build_guarantor_rw_expr` has no retail branch, so a null guarantor
  risk weight made it non-beneficial, with no `CRM013`. Downstream, OF 02.00 /
  OF 08 reverted the leg to its obligor's class while OF 09.02 counted it as
  retail.
- **Rule**: PS1/26 Art. 201(1) (`ps126app1.pdf` p.178) lists the eligible
  providers exhaustively — central governments and central banks, regional
  governments, MDBs, 0% international organisations, PSEs, institutions,
  *"other corporate entities ... where those other corporate entities have a
  credit assessment by an ECAI"*, qualifying CCPs — and Art. 201(2) (p.179)
  adds, for the Parameter Substitution Method only, *"other corporate entities
  that are internally rated by the institution"*. Art. 194(6)(c) (p.171) allows
  unfunded protection *"only where ... the protection provider is of a kind that
  is included in the list of eligible protection providers set out in
  Article 201"*. CRR Art. 201(1)–(2) and 194(5) are the same in substance. No
  limb names a natural person. **Direction: RWA-INCREASING**; capital was
  understated. Rules that saw it: `boe_b0283`, `b0284`, `b1054`, `b1055`, and
  the CRR C 02.00 against C 08.01 tie that no published rule makes.
- **Origin**: `engine/crm/guarantees.py::_assign_guarantor_approach`, moved
  verbatim to `engine/crm/guarantor_eligibility.py` in `857aa00`.
- **Escape class**: `caught-and-parked`. The gates fired and the finding was
  parked in four places: the register entries for `boe_b0283`, `b0284`,
  `b1054`, `b1055` named "a missing Art. 201 eligibility gate in engine/crm/,
  capital-affecting, not changed here" and carried no `OWNER:` token for the
  parked-register ratchet to hold (the plan's P1.384 owned it); the reporting code
  called its revert "A REPORTING GUARD, NOT THE FIX"
  (`irb_sheets.placeable_irb_class`); the P1.227 docstrings called it "a
  possible separate plan item"; and P1.384 owned it. Underneath, LESSONS C10:
  P1.227's acceptance test probed a natural-person guarantor (G5) on an SA
  beneficiary only, where the null SA weight declines it, and its fixture comment
  generalised "NOT a capital understatement today" to every path. Within that
  test the IRB beneficiary was `path-never-exercised`.
- **Gate change**:
  - `tests/unit/crm/test_p1_384_art_201_natural_person_guarantor.py`: every
    regime × natural-person entity type × {F-IRB, SA, slotting} beneficiary must
    route to no guarantor approach, plus the CRR A-IRB control, which keeps
    parameter substitution (CRR Art. 108(2)).
  - `tests/acceptance/reporting/test_p1_384_s2_natural_person_declined.py`: the
    S2 leg in both regimes — its own risk weight to 1e-9, its EL, one `CRM013`,
    the CRR C 02.00 / C 08.01 tie and the Basel 3.1 OF 09.02 / OF 08.01 tie.
  - Owed (the class's prescription, the parked register): a register rule that
    every reason attributing a capital root cause carries an `OWNER:` token, P5.83;
    and a contract test that every guarantor class reachable from
    `entity_type_to_sa_class` is classified as Art. 201-eligible, gated, or a
    documented null weight, P5.82.
- **Verified red** (`d588294`; reproduced by the reviewer against `857aa00`):
  unit `18 failed, 1 passed` — `AssertionError: crr/foundation_irb/individual: a
  natural person must not route to 'irb'`, `b31/standardised/retail: a natural
  person must not route to 'sa'`; the CRR A-IRB control passed. Acceptance
  `11 failed, 3 passed` — leg risk weight 0.6146563 against the hand calculation
  1.1178122 (CRR) and 0.5154350 against 0.9373687 (Basel 3.1); EL 29,700 against
  8,910 and 26,400 against 7,920; `CRM013` count 0, expected 1; CRR C 02.00 r0300
  27,414,657.40 against C 08.01 c0260 25,386,291.63; OF 09.02 r0030 c0105
  43,000,000 against OF 08.01 46,300,000. The three greens are two adequacy tests
  and a guard. Mutation A (the IRB-branch guard removed) turns 8 red; mutation B
  (no A-IRB carve-out) turns exactly the control red.
- **What the fix moved** — capital, `crm-substitution` only, re-measured with
  the `RUNS` configs:
  - CRR `rwa_final` 61,473,508.63 → 63,133,923.18 (**+1,660,414.55, +2.70%**);
    EL 232,790 → 212,000.
  - Basel 3.1 TREA 54,812,921.28 → 56,205,302.46 (**+1,392,381.17, +2.54%**);
    U-TREA 48,322,921.28 → 49,715,302.46; S-TREA unchanged; the floor
    (34,055,000 → 34,286,000) does not bind; IRB EL deduction 220,880 →
    202,400; OF-ADJ −2,761,000 → −2,530,000.
  - The S2 leg's risk weight now equals its own unguaranteed basis and the
    Art. 153(1) hand calculation to 1e-9.
  - Not stated in the commit, found by the reviewer: a CRR F-IRB beneficiary
    whose natural-person guarantor has no internal PD used to route `sa`, so the
    covered off-balance-sheet part took the SA conversion factor before the
    guarantee was declined as non-beneficial. It now keeps the F-IRB factor (a
    probe: EAD 750 → 825). No registered population reaches it.
  - Register: `boe_b0283`, `b0284` removed; `crm-substitution` leaves
    `b1054` / `b1055`. Filing ratchet `error_rule_breaks` 64 → 57. Coverage
    `cells_live` 10309 → 10255: 54 CRR C 08.0x `retail_other` inflow-only cells
    that existed only because the ineligible guarantee was recognised (a fall
    to bank deliberately).
- **Not fixed here**, each filed: the Basel 3.1 A-IRB limb (P1.394); the
  `is_natural_person` flag (P1.395); Art. 201(1)(h) qualifying CCPs (P1.396); the
  internal-rating limbs of Art. 201(2) in both regimes (P1.397); the cross-approach
  conversion-factor swap left in place on a declined guarantee (P1.398); an
  ineligible leg's `guarantee_status` (P2.96).
- **Lesson**: a test of an eligibility list proves the paths it ran. A null
  weight that declines a guarantee on one path is an accident, not a gate; run
  the list over every beneficiary approach. (LESSONS C10, unchanged; the
  graduations are P5.82 and P5.83.)

## 2026-11-16 — The template-level engine failed boe_b0778, and its EBA twin v09796_m, on every return, and the reason for tolerating them was written here

- **Defect**: `rwa_filer.validate` (the template-level engine behind the
  supervisory register and `validate_submission`) read an unreported cell as
  zero for every rule. `boe_b0778` asks that an OF 08.07 roll-out class's three
  shares total 1. On a class with no exposure, where the shares are rightly
  empty (2026-11-13 entry), it compared 0 with 1 and failed: on all 15
  registered Basel 3.1 portfolios, an Error break that blocked
  `validate_submission` on returns the gateway accepts. Its EBA twin `v09796_m`
  (WARNING) failed the same way on all 15 CRR portfolios: a false `VAL002` on
  every CRR return with an empty C 08.07 roll-out class.
- **Rule**: `boe_b0778` (ERROR), `v09796_m` (WARNING). XBRL Variables 1.0 §4,
  special case 2: *"If a variable set contains fact variables but all of the
  fact variables in it evaluate to fallback values, then the variable set is not
  deemed to have been evaluated."* Arelle logs *"Variable set ... skipped
  evaluation, all fact variables have fallen back"*; the Bank's workbook Note
  sheet: *"If the default value will not be specified, an evaluation may return
  no results"*. The Bank restates 46 of the EBA's treat-as-zero rules under their
  EBA ids, none marked "Always execute" and 45 with a default on every
  reference; Arelle on one of them, `v09779_m` as the Bank files it, gives `[0,0]`
  with nothing reported, `[1,0]` with one cell reported as 0 and `[0,1]` with one
  reported as 5.
- **Origin**: `packages/rwa-filer/src/rwa_filer/validate/evaluate.py`, and for
  the EBA rules `rules/catalogue.py::_parse_eba_rule`, which marked every EBA
  rule always-execute.
- **Escape class**: `caught-and-parked`. The register fired on both, and the
  2026-11-13 OF 08.07 entry in this file kept them with the reason "an artefact
  of the zero-fill, owned by the retirement of the template-level engine" — no
  owner, no date — while the false blocking error kept shipping through
  `validate_submission`. `v09796_m`'s reason went on saying "limit of the
  published rule" after that entry had measured an artefact. The gate that
  should have caught it is a differential between the two engines on the same
  return.
- **Gate change**:
  - `packages/rwa-filer/tests/validate/test_evaluation_semantics.py`:
    `boe_b0778` passes on a class that reports no share, records the empty row
    as skipped rather than dropping it, still breaks where reported shares do not
    total one, and is evaluated on a row that reports zeros; the same three for
    `v09796_m`; and three coordinate-level tests of the guard's branches
    (`nothing_reported`, a holding place stays `VACUOUS`, an always-execute rule
    still breaks).
  - `packages/rwa-filer/tests/rules/test_rule_catalogue.py`: the "Always
    execute" flag read from the Bank's extract, `False` for every EBA rule
    (`test_no_eba_rule_is_always_execute`), and the Bank's own restatements of
    the EBA treat-as-zero rules pinned as defaulted, never always-execute.
  - The engine differential (`269cae1`): `known_engine_disagreements` in the
    supervisory register, two-way ratcheted (see the introduction). Before it
    was banked it reported `21 NEW disagreement(s)`, 15 of them `boe_b0778`, one
    per Basel 3.1 portfolio: the gate sees this defect directly.
- **Verified red**:
  - `9e493a6` (`boe_b0778`, on the unfixed engine; the reviewer reproduced each
    against `8ceca03`): `assert ('FAIL', 2, 1) == ('PASS', 2, 0)`;
    `assert (2, 0) == (1, 1)`; `assert ('FAIL', 1, 2) == ('FAIL', 1, 1)`; the
    coordinate-level tests `ImportError: cannot import name
    'SKIP_NOTHING_REPORTED'`; the catalogue tests `AttributeError:
    'ValidationRule' object has no attribute 'always_execute'`.
  - `12aacae` (`v09796_m`; reproduced against `9e493a6`):
    `test_no_eba_rule_is_always_execute` `Left contains 1011 more items`;
    `assert ('FAIL', 1, 1) == ('PASS', 1, 0)`; `assert (2, 0) == (1, 1)`.
  - Register level: `test_no_baseline_break_has_been_fixed_without_being_removed`
    names `b31/boe_b0778` and `crr/v09796_m` once the fixes are in.
- **What the fix moved**: two rules. `boe_b0778` FAIL → PASS on all 15 Basel 3.1
  runs (evaluated / passed / skipped as nothing reported: `rich` 6/6/3 ...
  `facility-share-nonbinding` 2/2/7); 35 of the 816 BoE rules are
  always-execute and keep the old reading. `v09796_m` FAIL → PASS on all 15 CRR
  runs, every formerly failing place now skipped as nothing reported; none of
  the other 740 enforced CRR rules moved in any count. No figure, golden,
  coverage or filing-ratchet movement. The 2026-11-13 entry's two register
  entries are discharged by this one.
- **Not fixed here**: `validate_submission` under Basel 3.1 still gives only the
  template-level reading, so gateway Error breaks are invisible there (P2.98).
- **Lesson**: the 2026-11-13 lesson held one step further — a register reason
  that says "artefact of the engine" is a finding about the engine, and the
  engine was ours. Tolerating it until the engine retires is parking it.

## 2026-11-16 — CRR C 08.06 reported a computed average in the fixed risk-weight column of its Total rows, and our filing binding judged that column as data

- **Defect**: CRR C 08.06 column 0070 is Art. 153(5) Table 1 printed onto the
  template. The two Total rows (0110, 0120) carried an EAD-weighted average of
  the category weights there (0.7 on `crr/rich` project finance r0120), and a
  zero-EAD Total borrowed its first leg's weight. Our filing adapter bound the
  whole C 08.06 frame, so the template-level rules `v09782_m` / `v09783_m` (the
  Total row equals the sum of its category rows) were evaluated on column 0070,
  a column of fixed weights, and failed: lhs 0.0 against rhs 4.85, lhs 0.7
  against 5.25.
- **Rule**: CRR Annex II p.115: *"0070 RISK WEIGHT Article 153(5) CRR This is a
  fixed column for information purposes. It shall not be altered."* Table 1 has
  no weight for a total. `v09782_m`, `v09783_m` (WARNING); the EBA sign rules
  `v10309_s` / `v10310_s` list every C 08.06 column except 0070, and no EBA rule
  addresses C 08.06 c0070. Basel 3.1 OF 08.06 has no column 0070 at all
  (PS1/26 Annex II pp.128–129).
- **Origin**: `src/rwa_calc/reporting/corep/c08.py` (`_c08_06_spec` and the
  zero-EAD fix in `_c08_06_sheet`), and
  `src/rwa_calc/reporting/filing/bindings.py`, which bound every column of the
  frame.
- **Escape class**: `caught-and-parked` for the output, with
  `test-shared-the-assumption` under it. The register fired on every slotting
  portfolio and parked both rules as "unattributed - needs investigation", with
  a reason that blamed the Total row's average although `v09782_m`'s Total cell
  was empty; a triage that read the measured sides, a sum of fixed weights on
  the right, would have found it. `test_col_0070_weighted_average_for_total`
  pinned the average. The binding half is a defect inside a gate (the adapter
  evaluated a column that is not a data point) and is left unclassed, as this
  file allows.
- **Gate change**: `tests/unit/reporting/filing/test_c08_06_information_column.py`
  — the binding's columns exclude 0070, `v09783_m` passes a footing frame, and a
  control that a Total not footing on c0080 still fails, at c0080 only, so the
  restriction narrows the rule rather than switching it off;
  `tests/unit/test_corep_c08_06.py` re-anchored to the instruction
  (`test_col_0070_is_empty_on_both_total_rows_under_crr`,
  `test_zero_ead_total_row_reports_no_risk_weight_under_crr`); and the register
  ratchet, which forces both entries out.
- **Verified red** (`9172d90`; the reviewer reproduced all five against
  `dd267d3`): `Left contains one more item: '0070'`;
  `('C 08.06[project_finance][c0070]',) assert 'FAIL' == 'PASS'`; the control
  with an extra c0070 coordinate beside c0080; `assert 0.5 is None` twice.
- **What the fix moved**: no RWA. One golden cell:
  `crr/corep__c08_06__project_finance` r0120 c0070 0.7 → empty. Register, on
  `crr/rich`, `crm-substitution` and `irb-shapes`: `v09782_m` FAIL → VACUOUS (its
  only real verdict was the c0070 artefact), `v09783_m` FAIL → PASS. Coverage
  `union_binding_rules_crr` 286 → 285, a false binding removed, and `cells_live`
  −1. Basel 3.1 is byte-identical.
- **Not fixed here**: Basel 3.1 OF 08.06 is still generated on the CRR row grid,
  with a column 0070 the published table does not have (P2.72, P5.84); no
  registered portfolio holds a slotting leg under 2.5 years, so the short-maturity
  rows are empty everywhere and `v09782_m` binds on nothing (P5.81).
- **Lesson**: a register reason that quotes its own measured sides has already
  measured the cause. Read them before writing "unattributed".

## 2026-11-16 — rwa-filer gave plain sum() the rounding allowance of isum(), and added OF 08.06's all-types sheet into every type

- **Defect**: two engine defects in `rwa_filer.boe`, both found when Arelle
  re-checked the publisher-issue examples.
  1. A plain `sum()` or `abs()` in a rule was read as `isum()` / `iabs()`, so
     the summed facts kept their rounding allowances. Arelle gives a plain
     function's result no allowance (Filing Manual v1.0.1 rule 2.18; Eurofiling
     `iaf:splitValueThreshold`). Affected: PRA001 `boe_b0770`, `b0794` (abs),
     `b0820`–`b0823`, `b0829`; PRA116 `b0794`, `b1037_ss`. The engine passed
     rounded returns the gateway fails.
  2. A fact with no member on OF 08.06's open axis is the "all types" sheet (the
     axis default `eba_TA:x0`). The engine gave it no place on the axis, so its
     cells were added into every type's sums: false ERROR breaks on
     `boe_b0815` and `boe_b1042` when an all-types sheet is filed.
- **Rule**: as listed. Not a regulatory escape; the verdicts were wrong in both
  directions.
- **Origin**: `packages/rwa-filer/src/rwa_filer/boe/engine.py` (`_call`,
  `_Store._member`).
- **Escape class**: `path-never-exercised`, for both. Every oracle return was
  exact to the unit, where the allowance is zero either way, and none filed an
  all-types OF 08.06 sheet. The same shape as this morning's entry: the oracle's
  data could not separate the readings.
- **Gate change**: `packages/rwa-filer/tests/rounding_and_default_returns.py`
  builds three returns — `rounded` (PRA001, figures to thousands, with a row
  that separates the readings and an exact control), `rounded_sddt` (PRA116) and
  `all_types` (project finance and IPRE sheets plus an all-types sheet).
  Arelle's counts are kept in
  `packages/rwa-filer/tests/releases/4.1.1/oracles/rounding_and_default_oracle.json`
  (generated by that module's `main`, never typed).
  `packages/rwa-filer/tests/boe/test_rounding_and_default_oracle.py` holds the
  engine to Arelle rule by rule in CI with no Arelle, and asserts that the old
  reading counts every defect rule differently, so the returns can see it. Five
  semantics tests in `packages/rwa-filer/tests/boe/test_engine.py`.
- **Verified red** (`8ceca03`: the pre-fix engine (the parent, `ba53bd0`) with
  the new tests in place; reproduced there by the reviewer): `7 failed, 76 passed` —
  `[rounded]` differs on 7 rules (`boe_b0770 ([1, 1], [2, 0])`,
  `boe_b0794 ([1, 1], [2, 0])`, `boe_b0820`–`b0823`, `b0829 ([0, 1], [1, 0])`);
  `[rounded_sddt]` on `boe_b0794` and `boe_b1037_ss`; `[all_types]` on
  `boe_b0815 ([18, 0], [0, 12])`, `b0823/b0829 ([1, 2], [0, 2])`,
  `boe_b1042 ([7, 0], [0, 4])`; and the four semantics detectors
  (`assert (1, 0) == (0, 1)` ×2, `assert (0, 2) == (1, 1)`,
  `assert (0, 2) == (3, 0)`). The oracle was regenerated by the reviewer with
  Arelle 2.47.5 and is byte-identical.
- **What the fix moved**: no figure, golden, register entry or baseline: our
  returns are written to the penny, so plain sums foot exactly, and OF 08.06 is
  not yet placed (P2.72). `rwa-filer validate` is stricter on rounded
  third-party figures under the nine rules above and no longer fails
  `boe_b0815` / `boe_b1042` on an all-types sheet.
- **Not fixed here**: plain `max` / `min` keep the old reading; no published
  rule calls them, so Arelle cannot be asked. That is now a check, not a remark:
  `packages/rwa-filer/tests/boe/test_packaged_rulebooks.py::test_no_packaged_rule_calls_plain_max_or_min`
  (`279b415`) fails on the first release that adds such a rule; red under a
  probe that rewrote `boe_b0560`'s `imax(` to `max(`. `279b415` also added a
  fourth return, an all-types OF 08.06 sheet with its total alone, red against
  the pre-fix engine on `boe_b0815`, `b0823`, `b0829` and `b1042`. The strict
  xfail `("4.1.1", "PI-10", "boe_b0770")` that recorded this defect from the
  register's side XPASSed at merge and was removed (`6e8b73d`).
- **Lesson**: recurrence, the same day, of the 2026-11-16 ledger row — an oracle
  can only separate the readings its data separates. Rounded figures and a
  default member were two more shapes no oracle return had.

## 2026-11-16 — C 07.00 / OF 07.00 row 0015 reported defaulted exposures on sheets Annex II reserves it from, and the CRR register entry stated the defect in one sentence

- **Defect**: row 0015, "of which: Defaulted exposures", lit on any sheet that
  held a defaulted leg: always the "in default" sheet, any class sheet a
  defaulted leg landed on, and through them the Total. Both regimes. On
  `rich`: 21 cells (CRR) / 18 (Basel 3.1) each on the in-default and Total
  sheets, e.g. c0010 / c0200 1,000,000, c0220 1,500,000.
- **Rule**: CRR Annex II p.91: *"This row shall only be reported in exposure
  classes 'Items associated with a particular high risk' and 'Equity
  exposures'."* PS1/26 Annex II p.88 adds CIUs. Rules: `v4721_m` (CRR,
  WARNING); `boe_b0431` and `boe_b1069` (Basel 3.1, WARNING, isNull, which leave
  sheets 0012, 0015, 0016 off their lists).
- **Origin**: `src/rwa_calc/reporting/corep/c07.py` — row 0015 had a data term
  (the defaulted flag) and no sheet term.
- **Escape class**: by regime. CRR: `caught-and-parked` — `v4721_m` FAILed on
  `crr/rich` and sat in `known_broken_rules` with a reason that stated the
  defect, and no owning bullet. Basel 3.1: `no-gate-exists` — `boe_b0431` and
  `boe_b1069` are isNull rules the template-level engine cannot evaluate, and
  the filing-mapping ratchet records Error-severity gateway breaks only, so a
  Warning break at the gateway sat in no baseline. Unit tests:
  `test-shared-the-assumption` — `test_cross.py` asserted row 0015 on the
  corporate sheet from a synthetic frame that marks a corporate-class row as
  defaulted, a shape the aggregator's applied-class overlay never produces.
- **Gate change**: `tests/contracts/test_c07_defaulted_row_published_sheets.py`
  holds the declared sheets (`templates.py::_C07_DEFAULTED_ROW_CLASSES`) to the
  published rules' own sheet lists; `tests/acceptance/reporting/test_c07_defaulted_row_scope.py`
  holds `boe_b0431` / `boe_b1069` to PASS at the gateway and `v4721_m` to
  `VACUOUS` on a book with a surviving high-risk leg;
  `tests/unit/reporting/corep/test_c07_defaulted_row_scope.py`. Since `13ac439`
  the contract's sheet lookup fails on an allowed code with no bundle key rather
  than dropping it. The general gate, a ratchet over Warning-severity gateway
  breaks, is the register's gateway leg (see the introduction).
- **Verified red** (`f9b786d`; reproduced against `ee96beb`): unit `4 failed, 4
  passed` (`[CRR] row 0015 reports on the 'ciu' sheet`, `[BASEL_3_1] row 0015
  reports on the 'corporate' sheet`, Total `assert 3000.0 == 1100.0` (CRR) and
  `== 1500.0` (Basel 3.1)); acceptance `14 failed, 6 passed` (`boe_b0431: FAIL
  0/17`, `boe_b1069: FAIL 0/1`, `v4721_m ('FAIL', ...)`); contract
  `ImportError` on the new getter. Wrong-fix probes: row 0015 blanked everywhere,
  7 red; the Basel 3.1 list used under CRR, 2 red.
- **What the fix moved**: no RWEA. 78 golden cells to empty, all row 0015 on the
  in-default and Total sheets of `crr/rich` and `b31/rich`. `v4721_m` leaves
  `known_broken_rules` for `known_vacuous_rules` (its passing verdict is vacuous
  by construction). Gateway: `boe_b0431` and `boe_b1069` FAIL → PASS on
  `b31/rich`. Coverage `cells_live` −78, `union_binding_rules_crr` 286 → 285;
  filing `placed_cells` −36.
- **Not fixed here**: equity and CIU legs cannot be flagged defaulted (no
  `is_defaulted` on the equity schema), so under CRR row 0015 can no longer be
  populated at all, and under Basel 3.1 only a defaulted high-risk loan
  populates it (P2.89). No registered portfolio emits a high-risk sheet, so
  `boe_b0264` and the rules scoped to sheet 0012 are evaluated only on this
  item's own book (P5.80).
- **Lesson**: a Warning-severity rule the gateway evaluates and nothing records
  is the same as no rule. Four items in this batch hit it (this one, the loan
  split, the substituted leg and the OF 08.01 PD column below), and it is a gate
  now: the register's gateway leg.

## 2026-11-16 — OF 07.00 reported a loan-split mortgage whole at its blended weight in "Other risk weights", and the gateway's Warning was computed and thrown away

- **Defect**: a PS1/26 Art. 124F(1) / 124H(1) exposure priced on the engine's
  whole-loan path carries one exposure-weighted weight (20% on the secured
  share, the Art. 124L weight on the rest). `c07.py::_rw_band_expr` banded the
  row on that one weight, which matches no published rung, so the loan was
  reported whole in row 0280 "Other risk weights". On `b31/rich`, `RP-LN-RRE`
  (400,000 at 60% LTV to a natural person, 24.58%) sat in row 0280 at 400,000 /
  RWEA 98,333.33, with rows 0180 and 0220 empty. It reaches every natural-person
  or retail mortgage above 55% LTV.
- **Rule**: PS1/26 Annex II p.94: *"Real estate exposures classified as
  regulatory real estate ... which are not materially dependent on the cash
  flows generated by the property (Articles 124F and 124H ...) shall be
  reported in two parts, against the risk weight applied to the portion up to
  55% of the value of the property, and against the portion above 55% of the
  value of the property (if applicable)."* `boe_b0445` (FAIL 0/7) and
  `boe_b0445_1` (FAIL 0/1), both WARNING, isNull: row 0280 empty on sheet 0010.
- **Origin**: `src/rwa_calc/reporting/corep/c07.py::_rw_band_expr`.
- **Escape class**: `gate-not-run`, as the design record classes it. The
  catching verdict existed and was computed on every run:
  `scripts/filing_mapping_report.py::measure` evaluates the Bank's rule book on
  the gateway engine and `boe_b0445` came back FAIL on `b31/rich`. The ratchet
  keeps Error-severity outcomes only, and the register that does hold Warning
  rules runs the template-level engine, which cannot evaluate isNull. So the
  Warning fired into nothing. (The row 0015 entry above classes the same gap
  `no-gate-exists`; the difference is whether one counts a verdict that is
  computed and discarded as a gate.) Secondary: the `b31` golden froze the row
  0280 figure (`test-shared-the-assumption`); for CRR,
  `path-never-exercised` — no registered row is past the 80% LTV limit.
- **Gate change**: `tests/acceptance/reporting/test_of07_loan_split_two_parts.py`
  (row placement on `b31/rich`, and `boe_b0445` / `b0445_1` on the gateway);
  `tests/unit/test_b31_loan_split_parts.py` (the engine records the parts only
  where its own route reaches the split and the weight is the blend);
  `tests/unit/reporting/kernel/test_rw_parts.py` (the reporting split, including
  a row the engine re-weighted after the split — Art. 127 default at 100%, an
  institution guarantee at 50% — stays whole);
  `tests/contracts/test_loan_split_carrier_edge.py` (the three
  `sa_loan_split_*` carriers are declared on the exit edge).
  `tests/unit/reporting/corep/test_c07_loan_split_gate.py` (`13ac439`) pins the gate order, so a Count cell is never resolved on a frame
  with nothing to split: red under the reordering mutation, 3 of 3. The general
  gate, a Warning ratchet on gateway verdicts, is the register's gateway leg (see
  the introduction).
- **Verified red** (`4e1c246`; reproduced by the reviewer against `f9b786d`):
  acceptance `18 failed, 5 passed` (row 0180 c0200 `assert None ==
  366666.66666666674`; row 0280 `assert 400000.0 is None`; `boe_b0445 FAIL ...
  satisfied=0, unsatisfied=7`); engine unit `10 failed, 6 passed`
  (`KeyError: 'sa_loan_split_secured_share'`); kernel `ModuleNotFoundError`;
  contract `12 failed, 1 passed`. Review round 1 found the stale-carrier guard
  untestable (its case used a 0% weight that another gate also refuses);
  `5ec1b10` added non-zero cases, observed red with the blend-equality clause
  removed (`4 failed, 72 passed`) and with the engine gate loosened (`assert
  [0.6875, 0.6, 0.85] == [None, None, None]`).
- **What the fix moved**: no RWA, EAD or risk weight on any of the 31 runs
  (compared row by row). Goldens: `b31` real-estate sheet 27 cells and Total 19
  — row 0280 cleared; row 0180 366,666.67 / RWEA 73,333.33 (20%); row 0220
  33,333.33 / 25,000 (75%). Gateway on `b31/rich`: `boe_b0445` and
  `boe_b0445_1` FAIL → PASS. Filing `placed_cells` −9; coverage `cells_live` −9.
- **Not fixed here**: the CRR twin (an Art. 125 / 126 blend above the LTV limit
  lands in C 07.00 row 0280; no registered CRR row past 80%), P2.87; the residual
  leg of a loan the engine splits physically is reported on the counterparty's
  sheet, P2.88; Art. 123B and junior-charge rows that are not split are still
  banded on the multiplied weight, P2.86; the carriers outlive Art. 127 and CRM
  substitution, so the reporting re-check is the only line, P6.58; Pillar 3 CR5
  has the same defect, P2.25(b).
- **Lesson**: OF 07.00's risk-weight rows ask for the weight Annex II names,
  which is often not the weight the engine finally applied. (LESSONS E2,
  amended.)
- **Knock-on, found by the adversarial review (2026-11-17)**: the two-part rows
  broke the return reconciliation, and the new placement carriers broke the
  legacy-ledger coverage. Each part carried the whole leg's `rwa_final`, and
  `return_recon._group_legs` priced a key by `.first()`, so on `b31/rich`
  `row_migration(money_column="ead_final")` gave 10,366,666.67 for real-estate
  group 0200 against 10,400,000 reported; `LEDGER_ROW_AXIS["c07_00"]` named none
  of the Basel 3.1 rows that read `reporting_class_pre_default`,
  `sa_loan_split_*` or `risk_weight_pre_equity_transitional`. Class
  `no-gate-exists`: no test held the recon's conservation identity or the
  ledger's row coverage on a two-part or equity-transitional book, so the
  knock-on was not gated. Gate: `tests/integration/test_return_recon_loan_split.py`
  and `tests/integration/test_legacy_ledger_b31_carriers.py` (`6c1a0f6`),
  observed red before the fix: `4 failed` (`assert 10366666.666666666 ==
  10400000.0`) and `2 failed` ("a projection moves 54 OF 07.00 cell(s) on rows
  coverage does not name"); 7 failed when re-run against the pre-fix source.

## 2026-11-16 — OF 07.00 memorandum rows 0300/0320 sat on the "in default" sheet, where the taxonomy has no cell, and not on the obligor's class sheet

- **Defect**: the Basel 3.1 generator keyed memorandum rows 0300/0320 on the
  applied exposure class, which for every defaulted SA leg is "in default"
  (Art. 112(1)(j)). On `b31/rich` the one defaulted SA loan (`RP-LN-DEFAULT`,
  1,000,000 at 150%) sat in row 0320 of our in-default sheet, where table
  OF07.00.01.03 has no cell — 5 non-zero unplaced figures, which on their own
  stop the default `export_filing_package` — and was absent from row 0320 of
  the corporates sheet (sheet 0008), a cell the taxonomy publishes.
- **Rule**: PS1/26 Annex II p.97, row 0320: *"Exposures included in the exposure
  class 'exposures in default', subject to Article 127(1)(a) ..., which would
  otherwise have been assigned to the exposure class being reported on if they
  were not in default."* ¶54 (pp.78–79) lists the classes. PRA001 v4.1.1
  publishes the rows on sheets 0001–0004 and 0007–0009 only. Known-issues log,
  issue #27 (19.10.2026): *"As a temporary solution, the PRA requests that firms
  report exposures assigned to the real estate exposure class in the total sheet
  s0001 for rows 0300 and 0320 but do not report such exposures separately to
  this, until the missing sheet 0010 is provided in the next taxonomy update."*
  Publisher issue PI-30, acknowledged.
- **Origin**: `src/rwa_calc/reporting/corep/c07.py` (memorandum terms with no
  sheet term), recorded since 2026-09-10 as P1.377.
- **Escape class**: `caught-and-parked`, with `test-shared-the-assumption`
  underneath. The filing-mapping ratchet banked the 5 figures
  (`c07_00|cell_not_reportable 5`), and `tests/contracts/test_of07_published_cells.py`
  said in its docstring that the sheet scope was "deliberately NOT held here ...
  open question recorded as P1.377". The missing corporates-sheet figure was
  visible to no ratchet: an empty cell is not an unplaced figure.
  `TestC0700MemorandumRows` built defaulted legs as `exposure_class
  "corporate"` with no applied-class overlay, a shape the pipeline cannot
  produce. P1.377 also carried two readings the taxonomy and issue #27 now
  reverse: that the in-default-sheet figure is required, and that the
  real-estate sheet is in scope.
- **Gate change**: `tests/contracts/test_of07_published_cells.py` holds the
  memorandum rows' sheet scope to the taxonomy in both directions, as a
  declaration (`of07_published_cells.get_c07_rows_not_on_sheet`) and
  behaviourally (no generated figure on a sheet the template lacks the row on);
  `tests/acceptance/reporting/test_of07_default_memorandum_rows.py` asserts the
  figure present on the corporates sheet of the real pipeline;
  `tests/unit/reporting/corep/test_c07_default_memorandum_rows.py` re-anchors
  the unit tests on a sealed-shape frame, and since `13ac439` pins that a
  defaulted high-risk leg is in neither memorandum row (red on the pre-fix tree:
  `assert 700.0 is None`) and opens a real-estate sheet so the real-estate cases
  are no longer skipped; the aggregator seals
  `reporting_class_pre_default` (`tests/unit/test_exposure_class_applied.py`).
- **Verified red** (`f35eedc`; reproduced against `5ec1b10`): unit `7 failed`
  (`ColumnNotFoundError: unable to find column "reporting_class_pre_default"`)
  and `14 failed, 9 passed` (corporate / retail / institution r0300 / r0320
  None; `KeyError 'institution'`); contract `assert [('0320', '0011')] == []`
  and `ImportError` on the new getter; acceptance `9 failed, 4 passed`
  (corporate r0320 c0010 None against 1,000,000; 5 unplaced figures). Probes:
  the Total summed after the sheet scope, 5 red; the in-default sheet keeping
  every memo leg, 7 red.
- **What the fix moved**: memorandum rows only (Annex II ¶53: they do not
  affect RWEA). `b31` corporates r0320 gains eight cells (1,000,000; RWEA
  1,500,000); in-default r0320 loses the same eight; the Total is unchanged.
  CRR output is byte-identical. Filing `placed_cells` +8, `unplaced_figures`
  523 → 518 (`c07_00|cell_not_reportable` 5 → 0). Not in the commit message,
  found by the reviewer: a defaulted **high-risk** leg no longer appears in rows
  0300/0320 of the Total — correct, since the Total's data point carries
  "Exposures in default" and a high-risk leg is not in that class.
- **Not fixed here**: the CRR half of P1.377 (C 07.00 rows 0290–0320); real
  estate moves to its own sheet when the Bank publishes sheet 0010 (P2.94); the
  registered matrix has one defaulted SA leg, so row 0300, the other class
  sheets, a provisioned and a guaranteed default are unit-tested only (P5.80).
- **Lesson**: "deliberately not held here" in a contract test's docstring is a
  parked finding. And a reading the plan records as settled can be reversed by
  the Bank's known-issues log; read it before implementing the reading.

## 2026-11-16 — C 07.00 / OF 07.00 reported a guaranteed exposure's original amount in the protector's risk-weight row of the obligor's sheet

- **Defect**: the risk-weight row of every cell was chosen from the
  post-substitution `risk_weight`, the origin-basis cells included. The covered
  part of an SA exposure whose protection the calculator applied is reported as
  original exposure on the obligor's sheet; banded on the protector's weight, it
  opened a row of that weight there. On `crm-substitution` the 2,800,000 covered
  part of `CSUB-LN-S4` (an unrated corporate, 100%, protected by a CQS 2
  institution) sat in the corporates sheet's row 0182 (30%, Basel 3.1) / row
  0200 (50%, CRR), and only the uncovered 5,200,000 in row 0230 (100%); the
  Total's 30% row was overstated by 2,800,000 in columns 0010 / 0040 and its 100%
  row understated by the same. Both regimes, for the template's whole life on
  any beneficially substituted SA leg; the declarative port kept the banding of
  the code it replaced.
- **Rule**: PS1/26 Annex II p.94 (rows 0140–0280): *"Institutions shall report
  the information on the allocation of risk weights within the respective
  exposure class"*; p.84: the outflow is the covered part of the original
  exposure *"deducted from the obligor's exposure class"*. EBA Q&A 2014_1636
  places column 0010 at the obligor's own weight and the substituted part in
  the provider's class from column 0100 on. `boe_b0441` and `boe_b0441_1`
  (WARNING, isNull: row 0182 is not a corporate weight) FAIL 0/7 and 0/1 on
  `b31/crm-substitution`; Arelle agrees. Under CRR no rule objects: 50% is a
  corporate weight. (`boe_b0441` also closes row 0140, which Art. 113(6)
  intragroup exposures need: that is publisher issue PI-05, not this defect.)
- **Origin**: `src/rwa_calc/reporting/corep/c07.py` (`_rw_band_expr`, one band
  for every cell of a row).
- **Escape class**: `no-gate-exists`, as the design record classes it. The
  gateway engine had failed `boe_b0441` on the registered `crm-substitution`
  return since it began evaluating the canonical return (2026-11-13), and
  nothing kept the verdict: the template-level engine returns `NOT_EVALUATED`
  for every OF 07.00 isNull rule, the filing-mapping ratchet kept Error breaks
  only, and no test asserted which risk-weight row a substituted leg's original
  exposure lands in — all 1,495 tests in the C 07.00, substitution and lineage
  scope stayed green with the fix applied. The general gate is the register's
  gateway leg (see the introduction).
- **Gate change**:
  - `tests/acceptance/reporting/test_crm_substitution_flows.py::TestRiskWeightRowsOfASubstitutedLeg`:
    the original exposure at the obligor's own weight in both regimes,
    `boe_b0441` / `boe_b0441_1` PASS on the gateway, and a control that the
    exposure value and RWEA stay at the provider's weight.
  - `tests/unit/reporting/corep/test_c07_substituted_rw_rows.py`: cross-class
    and same-class substitution, a covered default in rows 0300 / 0320, a
    covered loan-split leg, transitional equity, and four controls, each red
    under its named mutation.
  - `tests/unit/reporting/kernel/test_rw_parts.py`: a substituted loan-split
    row is split on the obligor's own weight, its RWEA with its exposure; and
    `tests/acceptance/reporting/test_of07_loan_split_two_parts.py::TestASubstitutedLoanSplitLeg`
    on the real pipeline (`rich` with a sovereign guarantee added in the test).
- **Verified red** (`63c3b5c`; the reviewer ran every new test against
  `13ac439` and got exactly these 14 failures): acceptance
  `assert 5200000.0 == 8000000.0 ± 8` (CRR and Basel 3.1: the corporates row
  0230 held only the uncovered part) and `assert {'boe_b0441': 'FAIL',
  'boe_b0441_1': 'FAIL'} == {'boe_b0441': 'PASS', 'boe_b0441_1': 'PASS'}`; unit
  `assert 600.0 == 1000.0 ± 0.001` four times; `ColumnNotFoundError: "rw_part"
  not found`; `the row was not split - this test would prove nothing`; the
  substituted loan-split leg on the real-estate sheet r0140 100,000 against
  None and r0180 275,000 against 366,666.67. The reviewer's own mutations (part
  weights written to `risk_weight`; row presence on the post band only; the
  `is_guarantee_beneficial` gate removed) turned 3, 6 and 6 tests red.
- **What the fix moved**: no RWA, EAD or risk weight on any of the 31 runs. On
  `crm-substitution` only, 33 CRR and 15 Basel 3.1 cells: the corporates sheet's
  r0200 (CRR, 21 cells) and r0182 (Basel 3.1, 9 cells) empty; corporates r0230
  c0010 / c0040 5,200,000 → 8,000,000, and under CRR c0060 / c0090 0 →
  −2,800,000; Total r0182 / r0200 c0010 4,300,000 → 1,500,000 and r0230
  5,200,000 → 8,000,000. Columns 0110, 0150, 0200 and 0220 do not move, so the
  RWEA footing holds. No golden moved. Gateway on `b31/crm-substitution`:
  `boe_b0441` FAIL 0/7 → PASS, `boe_b0441_1` FAIL 0/1 → PASS. Filing
  `placed_cells` −9 and coverage `cells_live` −9: the corporates r0182 cells the
  rules require empty.
- **Not fixed here**: Simple-Method collateral, life insurance and third-party
  deposits still blend one row's weight (P1.347), so such a leg's origin and post
  cells both band on the blend, and a beneficially guaranteed leg whose own
  weight is already that blend now falls to row 0280; the obligor's own weight is
  captured before the due-diligence override and the Art. 113(6) 0%, which run
  after substitution (P2.102); non-split Art. 123B rows still band on the
  multiplied weight (P2.86); a guaranteed loan-split mortgage and a covered
  defaulted SA leg are reached by unit tests and an unregistered variant only
  (P5.80).
- **Lesson**: the fourth instance in this batch of OF 07.00 banding on a weight
  other than the one Annex II names (LESSONS E2, amended): an origin-basis cell
  reports the exposure before mitigation, so it takes the weight before
  mitigation.

## 2026-11-16 — OF 02.00 wrote 0.0 in IRB class rows with no legs, and each zero was a fact on an OF 08.01 sheet we did not produce

- **Defect**: Basel 3.1 OF 02.00 wrote 0.0 in columns 0010 / 0020 of every IRB
  class row, including rows whose OF 08.01 class sheet has no legs. Each such row
  is one data point with that sheet's total, so the zero put a sheet into the
  filed return that OF 08 does not produce. Fourteen rows qualify (0271,
  0295–0297, 0350, 0355, 0356, 0382–0385, 0390, 0400, 0410).
- **Rule**: `boe_b1055` (ERROR) compares OF 09.02 row 0055 with OF 08.01 sheets
  0011 and 0012 one sheet at a time, so it failed wherever only one of the two
  had legs — FAIL [1,1] on five portfolios. The Bank's rule is itself at issue
  for books with legs on both sheets (PI-02). Authority for leaving the cell
  empty: Bank of England XBRL Filing Manual v1.0.1, rule 2.19 (*"Uninteresting
  zeros ... SHOULD NOT be reported"*).
- **Origin**: `src/rwa_calc/reporting/corep/c02.py::_irb_class_amounts`.
- **Escape class**: `caught-and-parked`. The gateway ratchet fired on
  2026-11-13: `boe_b1055` was banked at 7 portfolios, with the cause written
  into the baseline's `_note` ("OF 02.00 zero-fills class rows, which reports the
  shared OF 08.01 sheet as 0") and parked as P2.68. The template-level register
  could not see it: on our frames OF 02.00 and OF 08.01 share no data point, and
  an empty cell reads as zero. Two unit tests in `test_c02_00.py` pinned 0.0 on
  a row with no legs.
- **Gate change**: `tests/unit/reporting/corep/test_c02_00_class_rows_follow_sheets.py`
  — a taxonomy-anchored invariant (OF 02.00 files no data point of an OF 08.01
  class sheet that OF 08 does not report, over seven books) and four guards,
  each red only under the wrong implementation it exists to catch (rows dropped
  by amount; all fifteen rows dropped; approach totals dropped; the rule applied
  under CRR); `tests/acceptance/reporting/test_of02_class_rows_follow_of08_sheets.py`
  (`boe_b1055` on the five portfolios, and `boe_b1041` as a guard);
  since `47dbaae` the invariant asserts per book that a shared fact was placed:
  under a mutation that stops the mapping placing them it went from `7 passed`
  (vacuous) to `5 failed`;
  `tests/contracts/test_of08_published_sheets.py` (`IrbSheet.total_is_the_slot`).
- **Verified red** (`e53ebae`; reproduced against `ba53bd0`): `AssertionError:
  assert 0.0 is None` (row 0356 c0010); the invariant red on 6 of 7 books,
  24–28 orphan facts each (e.g. `('0356', '0010', '0011')`); the acceptance
  test `assert ('FAIL', 1, 1) == ('PASS', 1, 0)` on all five portfolios; the
  contract `AttributeError: 'IrbSheet' object has no attribute
  'total_is_the_slot'`; the two edited pinning tests `assert 0.0 is None`.
- **What the fix moved**: no RWA or EAD. 154 golden cells 0.0 → empty across six
  Basel 3.1 `corep__c_02_00` frames. `boe_b1055` 7 → 2 portfolios (FAIL → PASS
  on `rich`, `irb-classes`, `art199`, both `facility-share` runs); the two left
  (`crm-substitution`, `irb-shapes`) fail on sheet 0012 itself, and each leaves
  through a later entry here (Art. 201: `crm-substitution`; OF 09.02:
  `irb-shapes`) as its own lane measured. The merged count is the filing
  baseline's re-bank, not this entry's.
  Filing `error_rule_breaks` 64 → 59, `placed_cells` −16; coverage
  `cells_live` −16.
- **Not fixed here**: whether rows 0310 and the SA class rows 0070–0211 follow
  the same rule, and whether an A-IRB-only firm should emit a zero slotting row
  for `boe_b1041` (PI-06) — both owner decisions (P2.95). No registered portfolio
  has legs on both sheets 0011 and 0012, so this fix masks the Bank's both-sheets
  fault on our estate (P5.81).
- **Lesson**: a zero is a fact; an empty cell is not. On a data point shared
  between templates, a zero in one reports a sheet in the other. (LESSONS B4,
  amended.)

## 2026-11-16 — OF 09.02 split its corporate and retail rows on carriers OF 02.00 and OF 08 do not read

- **Defect**: OF 09.02 keyed row 0048 (financial and large corporates) on
  `cp_apply_fi_scalar`, the raw input to the Art. 153(2) multiplier, and row
  0055 excluded that flag; its SME rows read a column the sealed ledger never
  carries, or fell back to a class name no retail class matches; its real-estate
  rows used their own property-type lists. OF 02.00 and OF 08 classify the same
  legs through `irb_sheets`. On `b31/irb-shapes`, `IRS-LN-LFSE`
  (`cp_apply_fi_scalar=True`, subclass `corporate_other`) was in row 0048
  (3,300,000; RWEA 5,056,289.59) while OF 08.01 had it on sheet 0012.
- **Rule**: the 43 enforced OF 09.02 = OF 08.01 ties of the v4.1.1 rule book,
  among them `boe_b1034`, `b1051`–`b1055` (ERROR) and the retail ties
  `b0297`–`b0302`.
- **Origin**: `src/rwa_calc/reporting/corep/c09.py`.
- **Escape class**: `caught-and-parked` for the corporate rows — the gateway
  rules fired from 2026-11-13, were recorded in `validation_known_breaks.json`,
  banked in the filing baseline and filed as P2.67 while the output shipped.
  `path-never-exercised` for the retail rows — no registered portfolio holds an
  SME in a retail class under IRB.
- **Gate change**: `tests/contracts/test_of09_02_reads_the_of08_sheets.py`
  parses the 43 ties from the Bank's rule book (not from `c09.py` or
  `irb_sheets.py`) and asserts each on a book with one leg per sheet and the
  multiplier flag moved onto a non-financial leg, so the candidate carriers
  differ; two acceptance tests in
  `tests/acceptance/reporting/test_irb_shapes_template_coverage.py` run the real
  pipeline. The owed half is fixture coverage (P5.81).
- **Verified red** (`c494877`; reproduced against `e53ebae`): contract
  `25 failed, 20 passed` — `boe_b1052: OF 09.02 r0048 c0110 = 140.0, OF 08.01
  sheets ('0022',) r0010 c0260 = 120.0`, `boe_b1055: ... r0055 c0110 = 340.0
  ... = 360.0`, `boe_b1071: OF 09.02 r0071 c0010 = 0.0, ... = 460.0`;
  acceptance `assert 10190000.0 == 13490000.0 ± 13.49` and row 0048 reporting
  3,300,000 with no sheet 0022 to tie it to. Probes: the retail SME source
  reverted alone, exactly the 19 retail ties red; row 0048 reverted alone,
  exactly `b1034` / `b1051` / `b1052`; the class conjunction dropped, a new
  `boe_b0785` ERROR break (43,000,000 vs 46,300,000) caught by the register.
- **What the fix moved**: no RWA. 30 OF 09.02 cells, all on `b31/irb-shapes`
  (no golden): row 0048 empty; row 0055 c0010 10,190,000 → 13,490,000, c0110
  9,493,474.00 → 14,549,763.59. Register: `boe_b1053` removed, `irb-shapes`
  leaves `b1054` / `b1055`. Filing `error_rule_breaks` 59 → 53.
- **Not fixed here**: whether `apply_fi_scalar` implies
  `is_financial_sector_entity` (capital: `IRS-LN-LFSE` as an FSE is +632,036.20
  on `b31/irb-shapes`), P1.400; three more carriers of the same classification
  (OF 08.01 / 08.02 cols 0030 / 0140 / 0240 / 0270, Pillar 3 CR9, the classifier's
  entity-level revenue), P2.92.
- **Lesson**: two templates the Bank ties cell for cell must read one
  classification. Test them on a book where the candidate carriers disagree, or
  the test cannot tell them apart.

## 2026-11-16 — Basel 3.1 OF 08.01 had no column 0010 (PD), and the test said it should not

- **Defect**: the published OF 08.01 has column 0010 (PD assigned to the obligor
  grade or pool); the Basel 3.1 layout dropped it ("0010 removed: PD only in
  OF 08.02"). Under CRR the slotting-only specialised-lending sheet reported PD
  0.0 where no leg carries a PD.
- **Rule**: `boe_b0356` (WARNING; failing on 97 places across 7 portfolios) and
  `boe_b0410` (never evaluated). PS1/26 Annex II has no instruction for column
  0010 although pp.118 and 142 refer to it (PI-29).
- **Origin**: `src/rwa_calc/reporting/corep/templates.py` (`B31_C08_COLUMNS`).
- **Escape class**: `test-shared-the-assumption` —
  `tests/unit/reporting/corep/test_templates.py::test_b31_c08_no_pd_column`
  asserted the column absent, written from the same sentence as the layout
  comment and the docs. The register counts a rule over a missing column as
  `NOT_EVALUATED` and cannot parse `boe_b0356`; the gateway ratchet keeps Error
  breaks only.
- **Gate change**: `tests/contracts/test_of08_published_sheets.py::test_of0801_column_axis_is_the_published_one`
  (our OF 08.01 column axis against the taxonomy pack, both directions);
  `tests/unit/reporting/corep/test_c08_01_pd_column.py`;
  `tests/acceptance/reporting/test_of0801_pd_column.py`, which pins the residual
  `boe_b0356` places per portfolio; the register's gateway leg now holds them too
  (see the introduction).
- **Verified red** (`e8cb71c`; reproduced against `c494877`): contract
  `assert ['0010'] == []`; unit `ColumnNotFoundError: "0010" not found` and, for
  CRR, `assert 0.007318181818181818 == 0.0161` (a slotting leg averaged as PD 0)
  and `assert 0.0 is None`; `assert '0020' == '0010'` on the inverted template
  test; acceptance: the unsatisfied set held 97 places against the expected 8.
- **What the fix moved**: no RWA. New Basel 3.1 c0010 cells on 12 golden frames
  (EAD-weighted over legs that carry a PD); CRR specialised-lending c0010 rows
  0010 / 0020 / 0080 0.0 → empty. `boe_b0356` 97 → 8 places: 7 on sheet 0010
  rows that hold slotting only (the rule's limit, PI-29) and one ours
  (`crm-substitution` sheet 0006 row 0190, a substituted-in leg with exposure
  and no PD; `OWNER: P2.81`, which the plan now widens to cover it). `boe_b0410` →
  PASS on all 7 IRB portfolios. Coverage `union_binding_rules_b31` +1.
- **Not fixed here**: defaulted legs keep a performing PD (P1.381); OF / C 09.02
  column 0080 still averages slotting legs as PD 0 (P2.85).
- **Lesson**: see the 2026-11-13 OF 09.02 entry — read the published code row,
  not a sibling's or a comment's.

## 2026-11-16 — OF 08.01 reported figures in cells its published sheets do not have, and maturity on retail sheets

- **Defect**: three parts. (F1) Basel 3.1 OF 08.01 filled cells the taxonomy
  publishes on no sheet or not on that sheet: 60 figures unplaced
  (`c08_01|cell_not_reportable`), e.g. `corporate_non_sme_firb` row 0020 cols
  0030 / 0140 / 0240 / 0270 / 0310. (F2) Column 0250 (maturity) was reported on
  retail sheets of C / OF 08.01 and 08.02, both regimes, and the A-IRB Total
  averaged it over retail legs. (F3) Column 0254 was reported (as 0.0) on F-IRB
  and slotting sheets.
- **Rule**: F2 — PS1/26 Annex II p.111 and CRR Annex II p.104 (*"shall not be
  filled in for the exposure class 'retail'"*); `boe_b0748` (ERROR) failed on
  `rich` and `irb-classes`. F3 — Annex II p.112: *"This column shall not be
  reported for sheets relating to the FIRB approach or the slotting
  approach"*. F1 — the PRA001 taxonomy; known issue #25 (19.10.2026) for
  sheet 0019 r0017 / r0020 c0035: *"report this data in the total AIRB sheet
  s0001 but do not report it separately"*.
- **Origin**: `src/rwa_calc/reporting/corep/c08.py` and `c08_sheets.py`.
- **Escape class**: `caught-and-parked`, both parts. The filing ratchet banked
  the 60 figures from the day the sheet axis landed, and the 2026-11-13 IRB
  sheet-axis entry in this file listed "retail sheets report c0250, which Annex
  II says they must not" and "per-sheet greyed cells we still fill (60 figures)"
  as left open; `boe_b0748` was banked at 2. Underneath: `no-gate-exists` for
  the cells (`test_of08_published_sheets.py` holds the sheet axis, never the
  cells) and `test-shared-the-assumption` for retail maturity (the Total
  maturity test expected retail legs in the average).
- **Gate change**: `tests/contracts/test_of08_published_cells.py` holds the
  per-sheet declaration (`reporting/corep/of08_published_cells.py`) to the
  taxonomy in both directions; `tests/unit/reporting/corep/test_c08_published_cells.py`
  (including that blanking runs after the Totals, as issue #25 requires);
  `test_c08_retail_maturity.py`; `test_c08_unrecognised_exposure_column.py`;
  `tests/acceptance/reporting/test_of08_01_published_cells.py`.
- **Verified red** (`97b90fc`; reproduced against `e8cb71c`): contract
  `ModuleNotFoundError` (declaration absent), then under probes an empty
  declaration red on 17 / 17 sheets; acceptance `assert 97 == 0`
  (`irb-classes`) and `assert 131 == 0` (`rich`) cells not reportable,
  `assert 6 == 0` / `assert 3 == 0` retail c0250 facts with `boe_b0748` FAIL on
  both, `assert 13 == 0` c0254 facts on `irb-shapes`; unit `assert [885.125,
  None, ...] == [None, None, ...]` (retail maturity, both regimes) and
  `assert 833.4467821782179 == 766.5` (A-IRB Total over non-retail legs).
- **What the fix moved**: no RWA. 296 golden cells → empty over 28 frames (75 of
  them non-zero, the largest `total_firb_slotting` r0020 c0310 100,744,060.92).
  `unplaced_figures` 523 → 457; `boe_b0748` 2 → 0. Coverage `cells_live`
  10301 → 10038 — a **deliberate fall**: the addresses were never cells of the
  template.
- **Knock-on, closed 2026-11-17 (P1.399, CAPITAL)**: F3 exposed an engine
  defect it did not fix. `engine/irb/adjustments.py` multiplied
  `unrecognised_exposure_scalar` into every formula-IRB leg's RWEA, F-IRB
  included, although Art. 166D(6)(a)(ii) confines the adjustment to facilities
  where *"the institution would have applied the Advanced IRB Approach in
  accordance with Article 147A"*. With c0254 now empty on F-IRB sheets, any run
  with a non-zero scalar filed an F-IRB c0260 above c0251–c0254 and failed
  `boe_b0751` (ERROR): measured on `irb-classes` at 5%, sheet 0002 out by
  3,443,776.69 and the rule 9 satisfied / 11 unsatisfied, every break on
  sheet 0002, 0006 or 0012. Fixed in the engine: the scalar reaches legs whose
  sealed `approach` is `advanced_irb` only.
  - **Escape class**: `path-never-exercised` for the engine half (the scalar
    defaults to 0.0 and no registered run sets it, so the register and both
    ratchets read an F-IRB uplift of zero) and `caught-and-parked` for the
    filing break (found with F3, filed as P1.399 and pinned by
    `test_b31_col_0254_unrecognised_on_airb_sheets_only` with a docstring
    saying so).
  - **Gate change**: `tests/unit/irb/test_p1_399_unrecognised_exposure_airb_only.py`
    (an F-IRB leg's RWEA is unchanged by a non-zero scalar, an A-IRB leg is still
    uplifted, both in one frame, and the general PMA still reaches F-IRB);
    `tests/acceptance/reporting/test_of08_01_unrecognised_exposure_scalar.py`
    (`irb-classes` from `RUNS` at a 5% scalar, filed and traced on
    `rwa_filer.boe`: no F-IRB uplift in the ledger, the F-IRB Total's c0260 foots
    to c0251–c0253, `boe_b0751` evaluated on sheets 0002 / 0006 / 0012 with no
    unsatisfied evaluation); and the c0260 identity added to
    `test_b31_col_0254_unrecognised_on_airb_sheets_only`, whose fixture now
    carries the engine's shape (no F-IRB adjustment). The non-zero-scalar run is
    a dedicated module, not a `RUNS` entry, so the register still sees the
    default only.
  - **Verified red** (against `95be6f1`): unit `assert 50.0 == 0.0 ± 1.0e-12`
    and `assert [50.0, 50.0] == approx([0.0 ±....0 ± 5.0e-05])` (3 failed,
    2 passed — the A-IRB uplift and per-leg footing hold either way);
    acceptance `assert 3443776.6909611393 == 0.0 ± 1.0e-12`,
    `assert 72319310.51018392 == 68875533.8192228 ± 68.8755` and 11 unsatisfied
    `boe_b0751` evaluations, first `(('r', '0010'), ('z', '0002'))` (3 failed,
    1 passed); the c08 identity on the old fixture `assert 5970.0 == 5932.5`.
  - **What the fix moved**: RWA down, only where the scalar is non-zero — by
    the F-IRB part of the old uplift (`irb-classes` at 5%: F-IRB RWEA
    72,319,310.51 → 68,875,533.82, total RWEA 93,403,407.40 → 89,959,630.71,
    output floor not binding; A-IRB unchanged). `boe_b0751` 9 / 11 → 20 / 0
    there. At the default 0.0 nothing moved: goldens, register, coverage and
    filing-mapping ratchets unchanged.
- **Not fixed here**: OF 08.02's and OF 08.06's layouts are not yet held to the
  taxonomy (P2.71, P2.72, P5.84). `boe_b0763` (the OF 08.02 twin of
  `boe_b0751`) is not evaluated on `irb-classes`, which files no OF 08.02.
- **Lesson**: which cells exist is a property of the published sheet, not of the
  template. A declaration held to the taxonomy, applied after the Totals are
  summed, is the shape that worked for OF 07.00 and now OF 08.01.

## 2026-11-16 — OF 08.01's conversion-factor rows were never produced, and the row axis was coded one bucket out

- **Defect**: the Basel 3.1 OF 08.01 breakdown of row 0030 by conversion factor
  (rows 0031 10%, 0032 20%, 0001 40%, 0033 50%, 0034 100%, 0035 own estimate) was
  bound to no leg, so every row was empty while row 0030 carried the total. The
  layout had no row 0001, and rows 0033, 0034 and 0035 carried the labels of the
  bucket below them.
- **Rule**: `boe_b0741` and `boe_b0742` (ERROR) — row 0030 equals the sum of the
  six rows — failing on `irb-shapes` and `facility-share-binding`. PS1/26
  Annex II p.116; Art. 111(1) Table A1; Art. 166D(1) and (3) for own estimates.
- **Origin**: `src/rwa_calc/reporting/corep/templates.py` (row list) and
  `c08.py` (no row binding).
- **Escape class**: `caught-and-parked` for the empty rows — the filing ratchet
  banked `boe_b0741: 2`, `boe_b0742: 2` under P2.1, open "[~]" with no expiry;
  the template-level register could not see them. `test-shared-the-assumption`
  for the row axis —
  `test_templates.py::test_b31_irb_has_ccf_breakdown_rows` and
  `docs/features/corep-reporting.md` were written from the same five-row list as
  the code. An all-null row files no fact, so the canonical mapping could not
  flag it.
- **Gate change**: `tests/contracts/test_of08_01_published_rows.py` (the layout's
  rows equal the pack's in published order; the bucket rows are the published
  breakdown of row 0030; each factor's row carries the pack's label and
  `eba_dim:CFO` member); `tests/unit/reporting/corep/test_c08_01_ccf_rows.py`;
  `tests/acceptance/reporting/test_of08_01_ccf_rows.py` (hand values on both
  portfolios, and conservation on all 15 Basel 3.1 runs).
- **Verified red** (`a5ddf42`; reproduced against `97b90fc`): contract
  `ImportError: cannot import name ccf_buckets`, then with the module present
  `4 failed` — `At index 6 diff: 0033 != 0001`, and the labels `['0033'] ==
  ['0001']`, `['0034'] == ['0033']`, `['0035'] == ['0034']`; unit `33 failed`
  (`assert None == 3000.0` on r0001 c0020; row 0030 not the sum of the rows on
  18 live columns); acceptance `16 failed, 14 passed`.
- **What the fix moved**: no RWA. Golden: row 0001 inserted, all null, on 12
  frames, and three row labels corrected; no numeric cell moved. Gateway:
  `boe_b0741` → PASS on both portfolios; `boe_b0742` → PASS on
  `facility-share-binding` and 86/2 on `irb-shapes`, where both failures are
  c0250 on sheets 0002 / 0012 (1,673 against 3,346) — the rule sums an average
  (PI-07), banked as a known break. Filing `error_rule_breaks` 51 → 48,
  `placed_cells` 4076 → 4292; `STR006` +2 on `facility-share-binding` (removed
  by the whole-unit maturity fix, `b347728`, when the lanes merged).
- **Not fixed here**: an own estimate of exactly 100% files in row 0034, not
  0035, until a `ccf_is_own_estimate` flag is sealed (P2.90); rows 0031, 0032, 0035
  and every A-IRB bucket are exercised by unit tests only (P5.81); OF 08.02's
  breakdown columns (P2.1); OF 07.00 kept its own copy of the bucket
  ladder until `6e8b73d` pointed it at `corep/ccf_buckets.py` (no golden moved).
- **Lesson**: a row list written from the instruction's prose can be off by one
  and every test written from the same list agrees. Take the row codes and
  labels from the pack.

## 2026-11-16 — COREP RWEA carried the engine's output-floor add-on where the templates report the own-approach amount, and the register parked the decision Annex II had already made

- **Defect**: on a return whose output floor binds, OF 08.01–08.07, OF 09.01 /
  09.02, C 08.04 and C 34 summed `rwa_final`, which carries the engine's
  pro-rata floor add-on. On `b31/facility-share-binding` the OF 08.01 class
  sheets' c0260 summed to 1,559,200.00 against U-TREA 1,105,491.29; the
  difference, 453,708.71, is the add-on. OF 02.00 row 0297 (un-floored) and
  OF 08.01 sheet 0012 c0260 (floored) are one data point with two values.
- **Rule**: `boe_b0751` / `boe_b0763` (ERROR, OF 08.01 / 08.02 c0260 = c0251 +
  c0252 + c0253 + c0254), `boe_b0621` (ERROR), and `STR007`. Annex II p.112:
  column 0260 is *"the value reported in column 0251 and adjust[ed] for values
  reported in columns 0252 to 0254"*; p.29 states the floor at the total level
  as `x · S-TREA + OF-ADJ`; Art. 92(3)(a). The templates have no cell for the
  add-on.
- **Origin**: `src/rwa_calc/reporting/corep/c08.py`, `c08_07.py`, `c09.py`,
  `c34.py` (and, latently, `c07.py`), each picking `rwa_final` first.
- **Escape class**: `caught-and-parked`, primary. The register held
  `boe_b0751` / `b0763` from 2026-09-05 and `boe_b0621` from 2026-11-13, and the
  structure check held `STR007`, each banked with `OWNER: P1.369` and the words
  "a reporting-basis decision ... NOT made here", which became its resting
  place although Annex II p.112, the data-point model and `boe_b0560` had already
  decided it. Secondary: `wrong-premise` in P1.369, whose option (b) offers an
  adjustment column the taxonomy has no cell for; `path-never-exercised` — one
  registered run binds the floor, with none of slotting, A-IRB retail, defaulted,
  LFSE or SA-CCR rows (P5.64). `tests/conformance/cell_rederivation.toml`
  already named `rwa_pre_floor` as the carrier of c0260, on a book whose floor
  does not bind.
- **Gate change**: `tests/contracts/test_corep_rwea_carrier.py` — an AST gate:
  no COREP module passes the literal `"rwa_final"` except through
  `reporting.kernel.own_rwea` / `with_own_rwea_as`, with a strict allowlist and
  a scanner-adequacy check; `tests/unit/reporting/corep/test_c08_output_floor_carrier.py`;
  `tests/acceptance/reporting/test_of08_binding_floor.py` (the registered
  binding run, and three forced-binding books: `irb-shapes`, `rich`, `ccr`).
- **Verified red** (`dd267d3`; reproduced against `a5ddf42`): unit `55 failed,
  3 passed` (sheet 0012 `assert 1140.0 == 140.0`; slotting r0080 c0251
  `7100.0 == 2100.0`; OF 08.07 / OF 09.02 `25130.0 == 5130.0`; C 08.04 closing
  `18030.0 == 3030.0`; `STR007` on OF08.01.01.01); contract `6 failed, 2 passed`,
  naming every site (`c08.py:1144 in c08_02_plans()`, ..., `c34.py:179/424/426/428/531`);
  acceptance `assert 1559200.0 == 1105491.291068827`, `STR007
  ['OF02.00.01.01', 'OF08.01.01.01']` on three books, OF 08.06
  `assert 16611451.641231513 == 12670000.0`. The three unit tests green before
  the fix are detectors, each red under its own one-change mutation.
- **What the fix moved**: no capital — `rwa_final`, TREA and OF 02.00 are
  unchanged. 40 reporting cells on `b31/facility-share-binding`, each by exactly
  its share of 453,708.71; 0 cells on every other run. Register: `boe_b0621`,
  `b0751`, `b0763` removed. Filing `structure_findings` 49 → 47 (both `STR007`),
  `error_rule_breaks` 48 → 46.
- **Finished after the merge** (`6e8b73d`): `c07.py`'s two reads (col 0220 and
  the cols 0216 / 0217 supporting-factor delta) belonged to lane X; once it had
  merged they moved to `own_rwea`, their two allowlist entries in the AST gate
  were deleted, and the forced-binding `ccr` case, a strict xfail until then,
  passed. OF 07.00 col 0220 no longer carries the add-on.
- **Not fixed here**: Pillar 3 still sums `rwa_final` (P3.8); the leg money in
  `reporting/membership.py` and `analysis/return_recon.py` does too (P2.84);
  P1.367's subset floor is untouched.
- **Lesson**: graduated — `tests/contracts/test_corep_rwea_carrier.py` (ledger
  row). The prose form: `rwa_final` is already post-floor, so no template RWEA
  reads it.

## 2026-11-17 — C / OF 08.01 averaged a slotting leg's missing LGD and maturity in as zero, on the class sheet the Totals had already been fixed beside

- **Defect**: C / OF 08.01 (and 08.02) columns 0230 (LGD), 0240 and 0250
  (maturity) were weighted by every leg's exposure value, and `cellspec`'s
  `WeightedAvg` fills a null parameter with 0.0 while keeping the leg's weight.
  A slotting leg carries neither parameter, so a row of slotting exposure alone
  reported 0.0, and a row holding F-IRB specialised lending beside slotting
  reported a diluted average. On every registered portfolio with slotting
  (`rich`, `crm-substitution`, `irb-shapes`) the specialised-lending sheet is
  slotting-only: 16 filed 0.0 facts on Basel 3.1 OF08.01.01.01 sheet 0010 (rows
  0010 / 0020, and 0030 / 0034 on `irb-shapes`, c0230 and c0250), and 0.0 on
  CRR `specialised_lending` rows 0010 / 0020 / 0030 / 0080. A sheet holding
  F-IRB specialised lending beside slotting would have filed a diluted average.
  That shape is reachable in both regimes: a specialised-lending leg whose model
  permits F-IRB but not slotting goes to F-IRB. No registered portfolio holds it
  (P2.105). Slotting is assigned to exposure class specialised lending only
  (`engine/classify/approach.py`), so no other class sheet holds a slotting leg.
- **Rule**: PS1/26 Annex II §3.3.3 p.111, column 0250: *"This column shall
  therefore not be filled in for the exposure class 'retail' or for exposures
  subject to the slotting approach"*; column 0230: *"Data shall not be reported
  for specialised lending exposures subject to the slotting approach"*. Reg (EU)
  2021/451 Annex II p.103 excludes slotting from C 08.01 column 0230; p.104
  names only retail for column 0250 (the CRR cell is left out because no
  Article 162 maturity is carried for slotting; P2.104 asks whether CRR should
  report one). No published rule sees it: `boe_b0314_1_5` (">= 0") passes a
  zero, and `boe_b0749` (Total 0002 = sum of its sheets) omits column 0250.
- **Origin**: `src/rwa_calc/reporting/corep/c08.py` (the c0230 / c0240 / c0250
  bindings) over `src/rwa_calc/reporting/cellspec.py::_cell_aggregation`.
- **Escape class**: `caught-and-parked`. The same defect was fixed twice beside
  this cell and left here: the Totals average only legs that carry the parameter
  (`c08_sheets._averaged_cells`, held by `test_c08_total_sheets.py`), and column
  0010 got that rule on the class sheet in `e8cb71c`, whose escape entry recorded
  the CRR slotting PD 0.0. P2.74 was filed the same day with the fix's shape and
  stayed open; the filing ratchet banked the eight zero cells as placed.
  Underneath, `no-gate-exists`: nothing asserted that a class-sheet average
  leaves out a leg with no value, and no published rule can.
- **Gate change**: `tests/unit/reporting/corep/test_c08_01_slotting_parameters.py`
  — a mixed specialised-lending sheet in both regimes (an F-IRB leg whose LGD and
  maturity must survive beside a slotting leg whose weight must leave, with an
  adequacy assertion that the diluted average differs), a slotting-only sheet,
  the FIRB-and-slotting Total as a guard, and a structural check that every
  `WeightedAvg` the shared C / OF 08.01-08.02 spec binds is weighted by
  `parameter_weight` of its own parameter, so an average added later with a raw
  exposure weight fails. Every frame in that module is a shape the ledger can
  carry. And `tests/acceptance/reporting/test_of0801_slotting_parameters.py` on
  the three registered portfolios in both regimes (no c0230 / c0250 on the
  sheet, none filed on sheet 0010; Total 0002 held to the ledger).
- **Verified red** (the committed tests against `c8e699a`, the parent; re-measured
  after review): unit `8 failed, 2 passed` (the structural check cannot be
  collected there, since `parameter_weight` does not exist yet, so it was run
  without it) — `assert 597.2727272727274 == 1314.0` (c0250, mixed sheet, both
  regimes), `assert 0.17272727272727273 == 0.38` (c0230, both regimes),
  `assert 0.0 is None` (slotting-only sheet, both regimes, both columns). The
  two passes are the Total 0002 guards. Acceptance `9 failed, 6 passed` —
  `AssertionError: assert {('0010', '02...0'): 0.0, ...} == {}` on all six
  sheets, and on the filed facts
  `AssertionError: assert {('0010', '02...020', '0250')} == set()` (`rich`,
  `crm-substitution`: extra items `('0010', '0230')`, `('0010', '0250')`,
  `('0020', '0230')`, `('0020', '0250')`) and
  `AssertionError: assert {('0010', '02... '0250'), ...} == set()`
  (`irb-shapes`: rows 0010 / 0020 / 0030 / 0034 x both columns). The six
  passes are the Total 0002 guards. The structural check (added after) is red
  under the one-change mutation that restores c0250's raw `ead_final` weight
  (`('specialised_lending', ('0010', '0250')): 'ead_final'` and the other c0250
  places, on C 08.01 and C 08.02 in both regimes), beside the value tests for
  c0250.
- **Corrected after review (same day)**: as first committed (`a4c636d`), this
  entry quoted the filed-facts red as `assert 4 == 0` / `assert 8 == 0`, which
  came from a draft of the test and not the committed one. It also claimed that
  the CRR corporate sheet keeps corporate slotting and had been diluted, and the
  unit module had a test for it. That shape came only from a synthetic frame;
  the classifier cannot produce it. The claim and the test are gone.
- **What the fix moved**: no RWA. Goldens: b31 `specialised_lending_firb_slotting`
  rows 0010 / 0020 c0230 / c0250 and crr `specialised_lending` rows 0010 / 0020 /
  0080 c0230 / c0250, 0.0 → empty (10 cells). Register: `boe_b0742` on
  `irb-shapes` 86 → 85 held (the sheet 0010 c0250 place is no longer evaluated by
  the gateway); no entry added or removed. Filing `placed_cells` 4289 → 4281;
  coverage `cells_live` 10146 → 10130, both deliberate falls (each a zero that
  was not a parameter). Three Basel 3.1 golden referee returns change and need a
  fresh Arelle run: `b31/rich` and `b31/crm-substitution` file 4 fewer facts,
  `b31/irb-shapes` 8 fewer.
- **Not fixed here**: column 0240 files 0.0 on every class sheet with no large
  financial sector entity (P2.103); no registered portfolio holds F-IRB
  specialised lending beside slotting, so the mixed case is unit-tested only
  (P2.105); OF / C 09.02 column 0080 still averages slotting as PD 0 (P2.85).
- **Lesson**: a fix to an averaging rule in one place (the Totals, then column
  0010) is a statement about every average with the same binding. Grep for the
  binding, not the column: the structural check now does it for C / OF 08.01-08.02.

## 2026-11-20 — The Bank of England rule checks took time in the square of a return's countries, and no return in the estate reported more than two

- **Defect**: `rwa_filer.boe.engine` read a summed reference by scanning every
  cell the reference could read, at every evaluation (`_facts_bound` / `_read`
  -> `_matching` -> `_at` -> `_place`), and joined the places a rule runs at
  pair by pair (`_environments`). `boe_b0730` (OF 09.01 r0170 = `isum` of 15
  rows) runs once per column and country, and its sum reads the listed rows at
  every column and country, so its cost was evaluations x cells, both linear in
  the country count. Measured on the `rich` portfolio's PRA001 return with its
  OF 09.01 / OF 09.02 facts copied to more countries, the whole rule book
  (`evaluate_rules`, 1,441 rules): 0.2 s at 2 countries, 3.5 s at 50, 12.4 s at
  100, 54 s at 200; `trace_rules` (the evidence export and the dashboard) 118 s
  at 200. Five rules (`boe_b0785`, `b0786`, `b0730`, `b0783`, `b0731`) carried
  39 of 49 s in one 200-country run. Reported by the owner as the filer taking a
  long time to go through each of the controls.
- **Rule**: **Not a regulatory escape.** No verdict, count, recorded break or
  trace changes.
- **Origin**: `packages/rwa-filer/src/rwa_filer/boe/engine.py`, the
  per-evaluation scans in `_Evaluation` and the nested loop in `_environments`,
  as they stood on master at `2667055`.
- **Escape class**: `no-gate-exists`. Nothing measured how rule evaluation
  scales with the size of an open axis.
- **Why every gate missed it**: every fixture and golden return reports at most
  two countries (`rich`: two on OF 09.01 / OF 09.02), where the whole rule book
  runs in under 0.3 s. The Arelle-pinned oracles assert verdicts, not cost. The
  root `benchmarks` job measures `rwa-calc`'s pipeline, not `rwa-filer`.
- **Gate change**: `packages/rwa-filer/tests/boe/test_engine_scaling.py` runs the
  44 PRA001 rules that read OF 09.01 / OF 09.02 alone on a return built from the
  packaged pack, every cell of both tables at 10 and 40 countries. It asserts
  that the five summed rules run once per column and country at both sizes
  (adequacy, LESSONS C11), and that 4x the countries costs under 8x the time,
  best of 3, with a 5 s budget as a second line. It is in the member's own suite,
  so CI's `rwa-filer (isolated)` job runs it.
- **Verified red**: against the unfixed engine at `2667055`:
  `AssertionError: 40 countries took 16.577s against 1.150s for 10: 14.4x for 4x
  the countries` (`1 failed in 75.70s`). With the fix: 3.7x to 4.0x, and the test
  takes 4.5 s.
- **The fix, stated narrowly**: `_Evaluation._keys_at` looks up a summed
  reference's cells at an evaluation's place in an index built once per rule
  (`_place_index`, over a cached `_matching`), returning the same cells in the
  same order as the scan. `_outer_join` hash-joins the places on the axes they
  share and returns the same set as joining every pair. Old and new engine were
  compared on the 16 Basel 3.1 golden returns and on `rich` at 50, 100 and 200
  countries: every `RuleResult` with every break recorded, and every
  `trace_rules` evaluation and comparison, identical.
- **Not covered**: open-row tables (C 34.06 counterparties, OF 08.02 obligor
  grades) take the same path but were not scaled (P6.60). The Bank's sample
  return (`test_sample_oracle.py`) needs the Bank's sample instance and was not
  run; the referee differential runs on this change in CI.
- **Lesson**: the second cost that grows with the square of an input and that no
  correctness gate can see (the first: 2026-09-05, the classifier). Graduated on
  this occurrence to the scaling test above; ledger row in `.claude/LESSONS.md`.

---

The eight entries below were found together on 2026-11-22, by the rwa-filer
performance review (`docs/plans/rwa-filer-performance-review-2026-11-22.md`)
rather than by eight separate `/postmortem` runs: ten review lenses and their
independent challengers, measuring the package and attacking each other's
prototypes, met them on the way. Each fix landed in the same branch as its gate,
and each gate was observed red against the code as it shipped before the fix.

## 2026-11-22 — `rwa-filer compare` crashed on an ordinary resubmission whose changes sat in templates with no sheets

- **Defect**: `workflow/explain.py::_link_same_datapoint` built a Polars frame
  of the differing cells from column names alone. When every differing
  fixed-table cell sat in a template with no sheet axis (own funds, CCR,
  netting), the `sheet` column held only nulls, was typed `Null`, and the join to
  `pack.cells` raised `SchemaError`. `rwa-filer compare`, `compare_returns` and
  the dashboard's Compare page all went through it. 36 of the 240 ordered pairs
  of golden Basel 3.1 returns raised. The traceback exited 1, the code for "the
  returns differ", so a script could not tell a crash from an answer.
- **Rule**: **Not a regulatory escape.** No verdict is involved; a comparison
  that should have been drawn was not.
- **Origin**: `packages/rwa-filer/src/rwa_filer/workflow/explain.py`, as of
  `85cfe58`.
- **Escape class**: `path-never-exercised`. Every compare test differed in a
  sheeted template.
- **Gate change**: `packages/rwa-filer/tests/workflow/test_compare.py::test_returns_that_differ_only_in_a_table_with_no_sheets_are_compared`
  and `tests/workflow/test_compare_cli.py::test_a_difference_in_a_table_with_no_sheets_is_reported_not_raised`.
- **Verified red**: both, on the unfixed code: `polars.exceptions.SchemaError:
  datatypes of join keys don't match - `sheet`: null on left does not match
  `sheet`: str on right`. With the fix, the 204 pairs that did not raise are
  byte-identical.
- **Not covered**: `cli._compare` catches only `ValueError` and
  `ReleaseNotFoundError`, so the next internal error would also exit 1 like a
  difference (plan item P6.62).

## 2026-11-22 — `compare`'s JSON record depended on Python's hash seed

- **Defect**: `explain._link_by_rules` built a move's parts by iterating a set
  and `_moves_in` took the max and min over them, so of two rows that moved by the
  same amount the row a move named followed hash order: two runs of `rwa-filer
  compare --format json` on the same pair could disagree.
- **Rule**: **Not a regulatory escape.** The figures are the same; which of two
  tied rows a move names was not.
- **Origin**: `packages/rwa-filer/src/rwa_filer/workflow/explain.py`, as of
  `85cfe58`.
- **Escape class**: `no-gate-exists`. The evidence export has a two-seed test;
  compare had none.
- **Gate change**: `packages/rwa-filer/tests/workflow/test_compare_cli.py::test_the_json_record_is_the_same_whatever_the_hash_seed`
  (two subprocesses, `PYTHONHASHSEED` 1 and 2, a pair with twelve ties) and
  `tests/workflow/test_compare_open_axis.py::test_of_two_rows_up_by_the_same_amount_a_move_names_the_first_in_cell_order`,
  which pins the rule now chosen: the first row in cell order.
- **Verified red**: on the unfixed code, the two-seed test at `assert first ==
  second`, and the order test under seeds 1, 2 and 3: `assert {('0080',
  '00...080', '0070')} == {('0080', '0060')}`.

## 2026-11-22 — `compare`'s explanation step took time in the square of a return's countries

- **Defect**: `explain._link_open_siblings` tested every pair of countries in
  every row and column, and each total of a does-not-add-up finding rescanned
  every check of the finding. Explaining a systematic shift at 200 countries
  took 12.3 s, more than the traces it explains.
- **Rule**: **Not a regulatory escape.**
- **Origin**: `packages/rwa-filer/src/rwa_filer/workflow/explain.py`, as of
  `85cfe58`.
- **Escape class**: `path-never-exercised`. No compare fixture had an open-axis
  key at all, so no test ever explained two countries, let alone two hundred.
- **Gate change**: `packages/rwa-filer/tests/workflow/test_explain_scaling.py`,
  three shapes (one allowance, mixed allowances, every total overlaid): 4x the
  countries may cost under 4.4x the function calls, adequacy first, CPU time as
  a second line. The partition is held to a pairwise reference by
  `test_explain_siblings.py`.
- **Verified red**: on the unfixed code: `explaining 160 countries made
  8,023,332 calls against 627,102 for 40: 12.8x for 4x the countries` (12.7x and
  13.8x on the other two shapes).
- **Lesson**: the third cost of this family (2026-09-05 the classifier,
  2026-11-20 the rule engine). See the next entry and the ledger row.

## 2026-11-22 — A few blank-country cells made the rule engine quadratic again

- **Defect**: the 2026-11-20 fix indexed a summed reference's cells by place for
  returns whose open-axis facts all carry a member. A return with a handful of
  facts that do not (blank country cells in a CSV, say) took the engine's
  two-shape branch: `_Evaluation._keys_at` scanned every matching cell at every
  evaluation, and `_maximal` compared every pair of places. 40 such facts in a
  200-country return took `validate_return` from 1.3 s to 3.2-3.6 s; a whole
  member-less copy of the tables, 13.7 s for five rules.
- **Rule**: **Not a regulatory escape.** The same cells came back in the same
  order; only the cost moved.
- **Origin**: `packages/rwa-filer/src/rwa_filer/boe/engine.py`, as of
  `85cfe58`.
- **Escape class**: `path-never-exercised`. The 2026-11-20 scaling gate grows
  the country axis with every fact keyed; no fixture and none of the 18
  benchmark returns held one member-less fact.
- **Gate change**: `packages/rwa-filer/tests/boe/test_engine_scaling.py::test_a_few_cells_with_no_country_leave_rule_evaluation_linear_in_the_countries`,
  sized with a small fixed number of member-less cells, a call-count ratio
  carrying the verdict; cell order and the maximal set are held by the engine
  golden (`tests/boe/test_engine_equivalence.py`, banked from the unchanged
  engine in `79c0a7f`), whose corpus holds 33 member-less facts among 2,400
  keyed ones. Open-row tables and tracing are now scaled too (P6.60 a).
- **Verified red**: on the unfixed engine: `120 countries took 8,662,737
  function calls against 1,443,829 for 30: 6.00x for 4x the countries`.
- **Lesson**: a scaling gate measures the shape it builds. The 2026-11-20 gate
  built only the shape the defect it closed had; the next escape took the shape
  beside it. Ledger row in `.claude/LESSONS.md`.

## 2026-11-22 — Two validations started together in a cold process could crash the rule engine

- **Defect**: `Rule.tree` and its siblings were unlocked `functools.cached_property`
  values, and the engine keys a rule's selectors by the identity of the tree's
  reference nodes, then read `rule.tree` again at each evaluation. Two threads
  reading a rule nobody had parsed could each store a tree; a thread whose
  selectors were keyed by the first raised `KeyError` at
  `self._selectors[id(reference)]`. The dashboard runs each task in its own
  thread. Measured: 2 crashes in 60 two-thread trials.
- **Rule**: **Not a regulatory escape.** A crash, never a wrong verdict.
- **Origin**: `packages/rwa-filer/src/rwa_filer/boe/catalogue.py` and
  `boe/engine.py`, as of `85cfe58`.
- **Escape class**: `no-gate-exists`. No test ran two validations at once.
- **Gate change**: two, one per half of the fix.
  `packages/rwa-filer/tests/boe/test_catalogue_parse_once.py::test_two_threads_reading_a_part_at_once_are_given_one_object`
  (forced interleavings: every part is stored once, by `dict.setdefault`), and
  `tests/boe/test_engine_kept_trees.py`, deterministic with no threads: an
  evaluation built, the rule's tree then replaced, the evaluation run.
- **Verified red**: on the unfixed catalogue, all four parts of the first; on
  the unfixed engine: `boe/engine.py:1030: KeyError: 140274525492080` (and
  `:1312` for a replaced where clause), `3 failed in 0.35s`.

## 2026-11-22 — A fact carrying many open dimensions stalled the XBRL reader

- **Defect**: `xbrl/reader.py` matched a fact's dimensions to a data point by
  trying every subset of the dimensions some data point leaves open: 2^k of them.
  At k = 18 that is about a second per fact, so a malformed or hostile file with a
  few hundred such facts stalled `validate` or the dashboard for minutes. No valid
  fact has that shape; any file a user uploads can.
- **Rule**: **Not a regulatory escape.** The result was right, eventually.
- **Origin**: `packages/rwa-filer/src/rwa_filer/xbrl/reader.py`, as of
  `85cfe58`.
- **Escape class**: `no-gate-exists`.
- **Gate change**: `packages/rwa-filer/tests/xbrl/test_reader_open_subsets.py::test_a_fact_carrying_sixteen_open_dimensions_tries_a_bounded_number_of_subsets`
  - a count of subsets tried, no clock. The size is now bounded by the most
  dimensions any data point leaves open (0 on the 11 packs that have none).
- **Verified red**: on the unfixed reader: `65542 subsets tried for three facts,
  one of them carrying 16 open dimensions` (`assert 65542 <= 143`).

## 2026-11-22 — rwa-filer declared Polars 1.0 and needed 1.24

- **Defect**: `packages/rwa-filer/pyproject.toml` declared `polars>=1.0.0`.
  `validate/structure.py` calls `DataFrame.join(nulls_equal=...)`, which
  arrived in Polars 1.24, so a user who installed the wheel alone with an older
  Polars got a `TypeError` on every `validate`.
- **Rule**: **Not a regulatory escape.**
- **Origin**: `packages/rwa-filer/pyproject.toml` and
  `src/rwa_filer/validate/structure.py`, as of `85cfe58`.
- **Escape class**: `no-gate-exists`. Every job, the isolated one included,
  installs the locked Polars; nothing ran at the declared floor. The wheel-install
  gate (2026-11-14) proves the declared dependencies import, not that the lowest
  allowed versions work.
- **Gate change**: the CI job `rwa-filer (Polars floor)` in
  `.github/workflows/ci.yml`: the member installed with exactly the Polars its
  pyproject declares, read from the file, and its whole suite run.
- **Verified red**: the job's commands, run here at Polars 1.23.0: `TypeError:
  DataFrame.join() got an unexpected keyword argument 'nulls_equal'`. At 1.24.0
  the suite passes (two tests that assumed the locked Polars were made
  version-neutral later in the same branch, in `10098ab`, so the job is green
  from that commit on). The job itself first runs in CI on this
  branch.
- **Not covered**: the other declared floors (starlette, uvicorn, jinja2,
  python-multipart) are not run either (plan item P6.63).

## 2026-11-22 — Two clicks on the dashboard's evidence download could return a damaged file with HTTP 200

- **Defect**: each click on Download evidence re-collected the evidence and
  rewrote one file, `{return_id}.evidence.jsonl`, in the request. A second click
  while the first response was still being sent truncated and rewrote the file
  under it; the challenger reproduced NUL-filled bodies served as HTTP 200. A
  long return takes seconds to collect, exactly when a second click happens.
- **Rule**: **Not a regulatory escape**, but the file is the audit trail of a
  filing: a damaged one is a broken record a user believes whole.
- **Origin**: `packages/rwa-filer/src/rwa_filer/dash/workspace.py` and
  `dash/pages.py`, as of `85cfe58`.
- **Escape class**: `no-gate-exists`. No dashboard test made two requests at once.
- **Gate change**: `packages/rwa-filer/tests/dash/test_single_flight.py::test_downloads_asked_for_at_once_are_one_collection_and_the_same_whole_file`,
  with the collection held on a gate until three requests are parked inside it.
  Each validation's evidence is now collected once, written whole under a name
  of its own and only then handed out.
- **Verified red**: on the unfixed code, deterministically on the mechanism:
  `each download collected and wrote the evidence itself`, `assert 3 == 1`. The
  damaged bytes themselves stay chance-dependent and are not asserted.
- **Not covered**: `read_evidence` raises `UnicodeDecodeError`, not its own
  "incomplete or altered" error, on a damaged file (plan item P6.64).

## 2026-11-24 — A facility headroom of exactly zero emitted a near-zero undrawn row, and spill mode emitted a different set of them every run

- **Defect**: an undrawn headroom is a difference of sums — `limit - sum(drawn)`,
  an MOF sub-line's slice `H - (cum - h)`, the umbrella's residual
  `H - sum(allocation)` — and `engine/hierarchy/facility_undrawn.py` emitted a
  row wherever it was `> 0`. Where the inputs make it exactly zero (sub-lines
  that exactly cover the umbrella; a line drawn to its limit) the binary result
  is one ulp either side of zero, 9.3e-10 at GBP 7.8m, and its sign is set by the
  order the grouped sums meet their rows. Measured on the 200K benchmark (Basel
  3.1, `PermissionMode.IRB`, 2027-01-01): in memory 777,105 rows on both runs,
  **19 of them dust** (18 `_UNDRAWN_RESIDUAL`, one `_UNDRAWN_<sub>`; EAD 1.2e-11
  to 3.8e-6); with `spill_edges=True` 777,127 and 777,126 rows, 41 and 40 dust,
  a different set each run, because the parquet re-read sums in chunks. Sign:
  overstatement, immaterial — the 19 rows carry 2.2e-6 of RWA in total. The harm
  is the row set: the same inputs gave different exposure-level output by
  execution mode and by run, which breaks the spill-parity contract and every
  row-level diff or reconciliation run over it. Both regimes (the hierarchy stage
  is regime-free), every class a facility reaches.
- **Rule**: **Not a regulatory escape**, but what the row must carry is defined.
  PS1/26 Glossary, "conversion factor" (`ps126app1.pdf`, 0-indexed p. 3): "the
  currently undrawn amount of the commitment from that facility, the extent of
  the commitment being determined by the advised limit". A line drawn to its
  limit, or an umbrella its sub-lines exactly cover, has no currently undrawn
  amount left to emit.
- **Origin**: the residual and slice gates arrived with the descending-CCF
  waterfall, `c2583f84` (2026-04-29, pre-harness, no batch footer); the root
  gate predates it (`engine/hierarchy.py` by `9931b582`, 2026-01-28). Carried through `d3b67d00` (Phase 4 split) and CM-01's
  `a43229f4` unchanged.
- **Escape class**: `path-never-exercised`.
- **Why every gate missed it**: two gates covered this code and ran, and neither
  could reach the failing input. Every MOF and headroom unit test since
  `c2583f84` used round amounts (GBP 10m, 2m, 60m) whose sums are exact in
  binary, so the gates' dust branch never executed, however exact the asserted
  row lists were. The spill-parity contract (`tests/integration/test_spill_edges_parity.py`,
  CI job `Spill-Edge Parity`) asserts bit-identical results, but its bundle holds
  two standalone facilities and no MOF. A second mechanism made parity alone
  blind even on the path: a one-chunk book sums in one order in both modes, so
  both emit the same dust row. Measured: the new dust bundle passes the exact
  `assert_frame_equal` parity check on the unfixed code. The only instrument
  that runs both modes at scale, `scripts/profile_memory.py`, measures RSS and
  wall time and never compares the outputs.
- **Gate change**: three, all in this change-set.
  `tests/unit/test_facility_undrawn_commitments.py::TestHeadroomFloatDust`: one
  cent-denominated case per gate, each chosen because it reproduces the residue
  (residual, slice, root), plus
  `test_headroom_rows_do_not_depend_on_the_order_drawings_are_summed_in`, the
  spill mechanism at unit scale (1,000 exactly-drawn facilities, input order and
  reversed: on the unfixed code 94 and 85 dust rows, 53 of them different), and
  two penny guards that pin the tolerance below money. In the CI parity job,
  `tests/integration/test_spill_edges_parity.py::_build_dust_bundle`, with
  `test_float_dust_headroom_emits_no_undrawn_row[in_memory|spill]`, which asserts
  the row set itself, since parity at that scale cannot. In
  `scripts/defect_catalogue.py`, the mutant `known-headroom-float-dust`, so the
  defect-injection scorecard keeps measuring it.
- **Verified red**: route 1, a detached worktree at `1b7642c3` (pre-fix) with
  only the two test files copied in:
  `pytest tests/unit/test_facility_undrawn_commitments.py::TestHeadroomFloatDust tests/integration/test_spill_edges_parity.py`
  -> `6 failed, 6 passed`, e.g.
  `AssertionError: assert ['P_UNDRAWN_RESIDUAL', 'P_UNDRAWN_S1', 'P_UNDRAWN_S2'] == ['P_UNDRAWN_S1', 'P_UNDRAWN_S2']`
  and `AssertionError: assert ['F1_UNDRAWN'] == []`. Route 3, the fixed module
  with the catalogue mutant applied: the same 6 failed. The first draft of that
  mutant reverted the residual gate alone and turned **nothing** red — the final
  row filter, now dust-aware, masks it — so it would have scored as an escape;
  the mutant reverts the shared predicate instead. After the fix, 200K: 777,086
  rows in all four runs (memory x2, spill x2), identical `exposure_reference`
  sets, no undrawn row below EAD 1e-3, the 19 dust rows the only ones removed.
- **Fix**: `_exceeds_headroom_dust` — a headroom, slice or residual is emitted
  only above `max(1e-6, 1e-11 x the largest amount it is a difference of)` (the
  facility's limit; for a slice or the residual, the waterfall's running sum
  too). The pair is `reporting/filing/canonical.py`'s `_SAME_FIGURE_*`, kept for
  the same reason: summation-order rounding is ~1e-13 of a total, a penny on
  GBP 50m is 2e-10. Measured dust tops out at 3.2e-15 of the limit. The engine's
  own absolute zero guards (1e-10 in `engine/ccf.py` and `contracts/validation.py`)
  would not have caught it: the dust grows with the facility, and the largest on
  the 200K benchmark was 3.8e-6.
- **Not covered**: the threshold is one penny on a GBP 1bn line, so real headroom
  below a penny on a line above GBP 1bn is now dropped. A netting book whose gross
  drawings far exceed the limit can leave dust above the limit-scaled threshold
  (the netted gross is not a magnitude the gate sees).
- **Lesson**: graduated (ledger, 2026-11-24). A `> 0` gate on a difference of
  sums needs a test whose amounts are inexact in binary; round test amounts
  cannot reach the branch.

## 2026-11-30 — CAPITAL: an SA guarantee on a collateralised loan was sized on the gross exposure, so most of it was wasted

- **Defect**: on an SA exposure carrying both FCCM collateral (or Art. 219
  netting) and a guarantee, the guarantee split took the cover fraction
  `GA / E` on the GROSS `E` (`ead_for_crm`) and applied it to the
  post-collateral `E*`. Loan 1,000,000, cash 600,000, CQS 2 institution
  guarantee 400,000, unrated corporate obligor: guarantor leg 160,000 and
  obligor leg 240,000, where the rule gives 400,000 and 0. RWEA CRR 320,000
  against 200,000; Basel 3.1 288,000 against 120,000 (and S-TREA with it). The
  collateral was also pro-rated onto the guarantor leg.
- **Rule**: CRR / PS1/26 Art. 193(5) — an SA exposure covered by more than one
  form of CRM is subdivided into the parts each covers, each risk-weighted
  separately; Art. 235(1) `Eg = min(GA, E)` with `E` the Art. 111 exposure value,
  which Art. 111(3) and Art. 228(1) make the FCCM `E*`. Read from `ps126app1.pdf`
  pp.169-170, 208, 213-215, and from legislation.gov.uk for CRR (the checkout's
  `crr.pdf` is empty).
- **Origin**: `src/rwa_calc/engine/crm/guarantees.py::_join_multi_guarantees`.
  A regression from P1.218 (changelog 0.3.14), which moved the split basis from
  `ead_after_collateral` to `ead_for_crm` to stop over-recognising cover on
  undrawn commitments, and stated in three places (the split's comment,
  `protection_value.crm_basis_expr`, the changelog) that on-balance-sheet rows
  were unaffected — true only of UNCOLLATERALISED rows (LESSONS C10).
- **Escape class**: `path-never-exercised`. P1.218's acceptance case was one
  undrawn commitment with no collateral. The main fixture does hold SA loans with
  both (`LOAN_CRM_FULL`), but its scenario test CRR-H4 had been removed "due to
  fixture/expected output mismatches", and every other reader of those rows is a
  golden banked from engine output, which cannot disagree with the engine. And
  no portfolio in the supervisory register's `RUNS` holds such a row: measured,
  the fix moves no leg, collateral carrier or RWEA on any of its 59 runs. No
  assertion derived from the rule reached an SA loan with both forms of CRM.
- **Gate change**: `tests/unit/crm/test_guarantee_post_collateral_split.py` (the
  split on hand-built rows: a row at, past and short of the clamp, off-balance
  sheet, two guarantors, HE > 0, and IRB / slotting / uncollateralised controls)
  and `tests/acceptance/test_p1_459_sa_collateral_and_guarantee_pipeline.py`
  (PipelineOrchestrator, both regimes, weights read from the pack, absolute RWEA,
  Basel 3.1 U-TREA / S-TREA, and C 07.00 / OF 07.00 col 0150 = col 0200 on every
  sheet). Fix: `_post_collateral_split_exprs` (P1.459).
- **Verified red**: `PYTHONPATH=. pytest tests/acceptance/test_p1_459_sa_collateral_and_guarantee_pipeline.py tests/unit/crm/test_guarantee_post_collateral_split.py -n 0`
  on the unfixed tree — `17 failed, 10 passed` (the passes are the controls and
  the C 07.00 tie, which held pre-fix too); each regime red on its own
  (`[crr-L_AT]` … `[b31-L_SHORT]`, `[crr]` / `[b31]` book totals). With the fix,
  `27 passed`. The C 07.00 tie is a guard on where the collateral goes: with the
  new leg sizes and the collateral still pro-rated, the corporate sheet reports
  col 0150 1,420,000 against col 0200 900,000.
- **Not covered**: a `RUNS` portfolio holding an SA loan with collateral and a
  beneficial guarantee is still owed (LESSONS B5), so the published rules and the
  coverage / filing-mapping ratchets never see the corrected legs; registering
  one needs a golden banked, so it is left to the orchestrator. SA rows under
  the Simple Method (`fcsm_collateral_value` is in neither the stock split nor
  the collateral carriers, so each guarantee leg may carry the whole Art. 222
  value) and the Art. 232 life-insurance and third-party-deposit paths keep the
  gross split; their interaction with a guarantee is unmeasured (audit hazard 6,
  to be filed by the orchestrator).

## 2026-11-25 · PRA001 filing boundaries and monetary accuracy

**Escape classes.** The inclusive penny boundary and the sub-penny XBRL round
trip were `path-never-exercised`. The existing Arelle rounding fixtures used
larger denominations and the writer test expected currency to round to pence.
The missing monetary accuracy floor was `no-gate-exists`. Accuracy tests
exercised changes to defaults without checking the Banking Filing Manual's
permitted range.

**New gate.** `packages/rwa-filer/tests/boe/test_filing_materiality.py` exercises
both sides of the one-penny boundary of `boe_b0768`, a two-penny break, a
positive sub-penny fact on `boe_b1037` before and after writing, and an invalid
PRA001 accuracy supplied per fact or as the default. Structure finding STR012
blocks a monetary fact below the module's floor. The independent reference is
the Bank's v4.1.1 formula evaluated with Arelle 2.47.5 and Filing Manual §2.18.

**Observed red.** On the original 0.1.6 package the new gate gave five failures
and one pass. Both one-penny boundaries failed, the writer returned 0 instead
of 0.004, and both inputs at decimals -6 produced no blocking accuracy finding.
The two-penny break was correctly identified.

## 2026-11-25 — RWA Filer showed hidden rule occurrences again on Templates

In 0.1.7 the Rules tab kept warning thresholds and the zero-only error setting
in its own URL. Following the Templates link rebuilt the grid from every
failure, so a cell the reviewer had just hidden was flagged again.

**Escape class.** `path-never-exercised`. Dashboard tests exercised the Rules
filter and the template grid independently. They never followed one return
through both tabs with a mix of zero and nonzero failures under the same rule.

**New gate.** `packages/rwa-filer/tests/dash/test_pages.py::test_review_settings_follow_the_return_through_tabs_and_reset`
covers that journey, a warning below materiality, the complete filing evidence,
isolation between open returns, and restoring the flags.

**Observed red.** Running the two review-filter tests against 0.1.7 produced
two failures. A plain Rules URL redisplayed the hidden column and saving a
return-wide preference returned HTTP 404.

## 2026-11-25 — The zero filter kept must-be-empty warnings in the working list

In rwa-filer 0.1.8 the CLI and dashboard kept zero-only occurrences of PRA001
warning `boe_b0430` after the reviewer selected the zero filter. The engine
identified the zero correctly, but the shared review filter required Error severity.

**Escape class.** `test-shared-the-assumption`. The materiality test used
`boe_b1039` and expected the zero to reappear when its severity was set to Warning.

**New gate.** `packages/rwa-filer/tests/test_cli_accuracy.py::test_cli_hides_only_the_reported_zero_for_b0430`
uses the published rule on sheets 0002 and 0003. Both occurrences must appear in
the JSON report, and only the penny occurrence in the filtered list.
`packages/rwa-filer/tests/dash/test_pages.py::test_zero_only_b0430_warning_disappears_from_rules_and_templates`
checks that applying the filter on Rules also removes the warning from its template cell.

**Observed red.** On 0.1.8 the CLI test found no hidden occurrence and the dashboard
test found no hidden warning. The severity test also failed when updated to require
the same visible nonzero occurrence at both severities.

### 2026-11-27 · Numeric open-row identifiers were summed by the detail reader

In rwa-filer 0.1.9, two units supplying obligor grade 1 on OF 08.02's same
local row produced grade 2, which passed the structure check. The monetary
aggregation check looked up data-point metrics. Row identifiers live in the
taxonomy's open-key definitions and consequently had no metric to check.

**Escape class** `path-never-exercised`. The existing percentage test covered
non-additive metrics only. **Gate change** in
`packages/rwa-filer/tests/test_group_breakdown.py` exercises the published grade
key in detail-only mode and separately checks explicitly supplied groups with
different local row numbers. **Verified red** with
`pytest packages/rwa-filer/tests/test_group_breakdown.py -k numeric_open`,
which reported `Failed: DID NOT RAISE ValueError` on the unguarded reader.

### 2026-11-27 · Referee could show a completed run before its disagreements

PR #570's isolated filer job saw a Referee page marked done without the table
for a known disagreement. The handler read the running status and the template
later read the same mutable job after its worker had finished.

**Escape class** `path-never-exercised`. **Gate change** in
`packages/rwa-filer/tests/dash/test_referee.py` holds the worker until the first
page captures the running job, then checks that page's snapshot and the
completed page's disagreement. **Observed red** on the mutable job with
`pytest packages/rwa-filer/tests/dash/test_referee.py -k built_instance`:
`AssertionError: assert 'done' == 'running'`.

### 2026-11-30 · Selecting a bracketed return filename could read a different return

During the stdio filer check, selecting `draft[2].csv` returned the figures
from `draft2.csv` in the same folder. Parquet behaved the same way. The
single-file reader passed the selected path to Polars with globbing enabled.

**Escape class** `path-never-exercised`. The reader fixtures used filenames
without pattern characters. **Gate change** in
`packages/rwa-filer/tests/readers/test_tabular.py` places both files together
with distinguishable columns and checks both the facts and column lookup.
**Observed red** with `pytest packages/rwa-filer/tests/readers/test_tabular.py -k literal`.
Both formats reported `AssertionError: assert ['other'] == ['selected']` before the fix.


## 2026-12-01 — Basel 3.1 short-term ratings and property charges

- **Escape class** — `path-never-exercised`. Existing short-term fixtures used a single issue rating or a non-SME corporate. Property fixtures included a single legacy charge value, so they could not distinguish a senior from an equal-ranking claim. The corporate RRE split fixture assumed independence from property cash flows.
- **Verified red** — In `tests/acceptance/basel31/test_sa_review_short_term_and_property.py`, the £1m short-term SME at CQS 3 gave £750k instead of £1m, and two agencies at CQS 1 and 4 selected 20% instead of 150%. A corporate loan at 100% LTV gave £1m for explicit dependence and £560k with no evidence. Both required £750k. The £200k loan with a separate £40k external pari-passu charge derived 62.5% LTV instead of 75%. Encoding it in the legacy aggregate gave £125k RWA instead of £100k.
- **Gate change** — The acceptance module runs these cases from sealed loan, facility, counterparty, rating and collateral inputs through the normal pipeline. It varies agency, effective date, SME status, dependency, charge owner and rank and asserts the resulting exposure, band, RWA and OF 07.00 placement. PS1/26 Appendix 1 Articles 122(3), 124C, 124E–I and 138 anchor the expected figures.

The Basel 3.1 snapshot comparison covers all 33 registered books. Four change on this batch. The row-scope landlord’s £2m at 40% LTV moves from corporate RWA of £1.5m to residential Article 124G RWA of £600,000. The owner-occupier stays at £80,000 RWA. The three IRB books (IRB classes, IRB coverage and retail CRE) carry their revised standardised comparators into the floor and reporting calculations. The retail CRE comparator is £330,000 for each shop and £315,000 for the dwelling. The same source records drive the hand checks and the comparison frames. A separate £100,000 sovereign-protected mortgage share tests that residential memorandum rows remain empty on the sovereign sheet.

## 2026-12-01 — Slotting decisions, mortgage location and securitisation recognition

| Finding | Escape class | Gate and verified red on `9944ccb4` |
|---|---|---|
| C03 | `test-shared-the-assumption` | `pytest tests/acceptance/reporting/test_slotting_default_and_adjustments.py -k supervisory_default` returned `('strong', True)` on the stale Strong grade and `('default', False)` on the contradictory performing flag. The test ties both Article 159 pools and the category row of OF 08.06 to the effective default. |
| C04 | `path-never-exercised` | `pytest tests/acceptance/reporting/test_slotting_default_and_adjustments.py -k slotting_adjustments` returned `(None, None, 52500000.0)` for the base, uplift and RWEA with an assessed 10% adjustment. The regression checks OF 08.01 and the EL shortfall through the orchestrator. |
| C06 | `path-never-exercised` | `pytest tests/integration/test_p1_337_mortgage_floor_property_location.py -k low_pd` returned 0.001 for solely overseas residential security at 0.0002 input PD. The regression checks the 0.0005 other-retail minimum, EL and RWEA against the UK case and CRR control. |
| C17 | `test-shared-the-assumption` | `pytest tests/integration/test_securitisation_pipeline.py -k 'unknown_srt or retained_positions_reconcile'` returned zero RWA on the £1m underlying with unknown SRT under both regimes. The retained-inventory case also failed at the missing recognition fields. The gates cover external tranches, both recognition routes and own-funds totals. |

## 2026-12-01 — File permissions, property qualifications, rating warnings and PSE protection

| Finding | Earlier result | Regression control |
| --- | --- | --- |
| D04 | The generated CCR netting set referenced an absent institution. The IRB permission file was outside its registered path and the example internal ratings had no model linkage. | The file-to-OF 08 test checks the permitted model, approach, PD, LGD and class sheet. Filing tests exercise both missing required fields and unresolved references. |
| D05 | An unknown property qualification could receive the Article 124F preference. With two pledges, reversing the same records changed RWA between £98,333.33 and £300,000. | The £400,000 mortgage tests cover true, false, missing and future assessments and both orderings. Both mixed cases take Article 124J and give £300,000. A direct SA branch with a future-dated affirmative assessment previously returned 20% for a low-LTV mortgage. The direct calculation now prices it at the natural person’s 75%, while an assessment effective on the reporting date gives 20%. |
| D07 | The file run counted 64 internal assessments as unsolicited external ratings. | The mixed-agency test checks the count and agency, and the internal-only control produces no DQ015. |
| C18 | A qualifying short-term UK PSE guarantee received 100%. Using a day-count fraction also excluded a July-to-October claim of exactly three months. | The comparable direct and guaranteed claims each produce £200,000 RWA on £1m up to the calendar boundary and £1m after it. |

### 2026-12-01 · Closing IRB defaults were counted as opening obligations and historical observations

The IRB-shapes snapshot reported an opening obligor, a new default, a one-year rate of 100% and a historical rate of 100% in the default PD band. It contained only a closing default. The fixed-band result also had no route to either published open Article 180(1)(f) variant. The off-balance-sheet SA-only fixture emitted an IRB-permission template and the geographic reports had no dated movement source.

**Escape class** `path-never-exercised`. The positive-path fixtures supplied closing positions with current default flags. **Gate change** adds separately dated cohorts, default events, complete observation intervals and two agency-specific approved grades to the reporting estate. The integration suite checks distinct opening units, entrants, repeat defaults, incomplete annual observations, an SA-only closing book under two different firm permissions, the geographic threshold, same-basis external contributions and a typed-range XBRL round trip. **Observed red** on the pre-change worktree: `pytest tests/integration/test_historical_reporting_evidence.py` failed during collection with `ModuleNotFoundError: No module named 'rwa_calc.reporting.evidence'`. The previous registered IRB-shapes run independently reproduces the unsupported historical values.

## 2026-12-01 — UKB CR5 mortgage bands and standardised equity

- **Escape class** — `path-never-exercised`. Existing disclosure tests exercised physical mortgage splits and the loan branch. They did not reconcile an unsplit mortgage carrying a blended weight or the dedicated equity ledger to OF 07.00.
- **Verified red** — The rich portfolio put the entire £400,000 mortgage in the CR5 25% band. OF 07.00 disclosed £366,666.67 at 20% and £33,333.33 at 75%. The June 2027 equity fixture reported zero standardised holdings on CR5 despite the holdings’ OF 07.00 figures. The original £2m corporate anchor was the only amount visible there.
- **Gate change** — `tests/acceptance/reporting/test_ukb_cr5_review.py` compares the normal pipeline’s CR5 bands with OF 07.00 and CR4 with the applicable RWEA. It also checks mixed collateral, senior-lien income-dependent and corporate whole loans, origin and post-CRM approach transfers, and net exposure after a specific adjustment. Annex XX pages 2–8 define the expected amounts.

## Basel 3.1 CCR, CVA and pre-floor model comparisons

A structural address and a live numeric cell allowed the wrong economic measure to pass the reporting checks. A quarterly CCR exposure or a CVA charge could land in a monthly derivative position, collateral, or OEM transaction-count cell. Model comparisons could also pick up the post-floor allocation. The four capital feeds had worked in constructed bundles while file-backed calculations omitted them.

The acceptance case `test_capital_reporting_controls.py` writes the standard files in CSV and Parquet and reconciles their capital to the same in-memory portfolio. It compares reporting-date market values and signed margin, transaction counts, gross notionals and netting set totals to the specific published facts. It checks the fixed all/excluding-CCP sheets, qualified currency enumeration members, independent CVA component/scope amounts, and the CMS1/CMS2 permission and pre-floor bases. Missing independently required source controls block an ordinary filing. The structural coverage test compares the supported address sets to PRA001 4.1.1.

## 2026-12-02 — Group totals over connected clients moved by an ulp with the order the rows arrived in, so spill mode and the in-memory run disagreed

- **Defect**: every sum over a group of connected clients in
  `engine/hierarchy/lending_groups.py` (and `group_obligor._measures`) added the
  group's rows in the order they arrived. A floating-point sum is not
  associative, so the same exposures in another order can land one ulp apart:
  `lending_group_total_exposure` and `lending_group_adjusted_exposure` (the retail
  threshold, CRR Art. 123(c) / PS1/26 Art. 123(1)(b)(ii)), `e_star_group_drawn`
  (CRR Art. 501(1) E*), the scoped-run group increments and the
  `lending_group_totals` frame. `spill_edges=True` re-reads a spilled stage edge
  in a different order, so on the spill-parity dust bundle the two modes reported
  24,564,064.229999997 and 24,564,064.23. Measured on the 10K stress book with
  every input table reversed (pre-fix): CRR SA moved `lending_group_total_exposure`
  on 4,243 of 43,335 rows, E* on 4,165, `supporting_factor` on 31 and `rwa_final`
  on 23 (largest 2.3e-10 against a 3.0e13 total); Basel 3.1 IRB moved the two
  threshold figures on 4,226 and 4,082 rows. Every move was at most 3.5e-16
  relative. Sign: either way, immaterial in amount. A classification could flip
  only where a group total sat within one ulp of the threshold. The harm is that
  the same inputs gave different output bits by execution mode and by input row
  order, which breaks the spill-parity contract.
- **Rule**: not a regulatory escape. The amount owed "by the obligor client or
  group of connected clients" is a property of the set of exposures, not of
  their order.
- **Origin**: older than this clone's history (shallow, from 2026-11-15). At
  PR #567's merge-base `1b7642c` the hierarchy summed the same two figures as
  `sum().over()` windows in `engine/hierarchy/enrich.py`. Measured there on the
  unit test's 300-counterparty book, forward against reversed: 103 of 1,349 rows
  differ in the total and 181 in the adjusted figure. `1e816d4` (P1.465,
  2026-11-30) moved the sums to `lending_groups.py` and changed the total from
  `sum(drawn) + sum(nominal)` to `sum(drawn + nominal)`. That did not create the
  order dependence, but it moved it onto the dust bundle's amounts, which had
  happened to sum exactly in both modes before.
- **Escape class**: `path-never-exercised`.
- **Why every gate missed it**: the spill-parity job asserts bit-identical
  results, but until PR #567 its only bundle's group sums were exact in every
  order. The 10K stress book reaches it on thousands of rows, but its one
  repeat-run test (`TestDeterminism`) runs the same row order twice and compares
  the RWA total at `rel=1e-10`, so it could see neither. No unit test
  permuted rows; the closure tests use 400,000-per-counterparty amounts, which
  sum exactly in any order. The gate that finally fired was PR #567's dust bundle
  (`test_spill_run_matches_in_memory_on_float_dust_headroom`), once master's
  P1.465 change was merged into it.
- **Gate change**: three, all in this change-set.
  `tests/unit/engine/test_lending_group_sum_order.py`: each carrier (the two
  threshold figures, `lending_group_totals`, the scoped-run increments, E*) in
  forward, reversed and shuffled order, with and without connected-client
  groups, compared bit-exact. It also pins the helper against the lazy
  optimiser and pins `.sum()`'s null rule. A module fixture asserts the book's
  own sums are order-sensitive. In the stress suite (CI runs it),
  `tests/acceptance/stress/test_stress_pipeline.py::TestInputRowOrderInvariance`
  runs the 10K book with every input table reversed, CRR SA and Basel 3.1 IRB,
  bit-exact, with its own adequacy assertion. That is the pipeline-wide form
  of the property, so it also catches the next order-dependent sum, wherever it
  is. In the CI `Spill-Edge Parity` job, the dust bundle from PR #567 is the
  observed-red gate.
- **Verified red**: the merged tree before the fix:
  `pytest tests/integration/test_spill_edges_parity.py` -> `1 failed`,
  `value mismatch for column "lending_group_total_exposure"`. The new unit file
  on the unfixed tree -> `7 failed` (all value mismatches). Pre-fix worktree with
  only the new stress test copied in ->
  `TestInputRowOrderInvariance` red in both regimes (`e_star_group_drawn`,
  `lending_group_adjusted_exposure`). Isolating mutants on the fixed helper:
  `expr.sum()` -> `9 failed` (8 unit, plus the dust parity test);
  `expr.sort().sum()` -> the same 9; dropping the `fill_null(0)` -> only
  `test_order_free_sum_keeps_the_null_rule_of_sum`.
- **Fix**: `engine.utils.order_free_sum` sums a group's values in ascending
  order, `expr.sort().cum_sum().last().fill_null(0)`, and every group sum in
  `lending_groups.py` and `group_obligor._measures` uses it. The obvious
  `sort().sum()` does not work. Polars' lazy optimiser drops a `sort` (or
  `sort_by`) in front of an order-insensitive aggregation, so it collects to the
  plain row-order sum (measured on Polars 1.42, in `group_by` and under `.over`).
  A running sum is order-sensitive, so the sort survives. It costs about 3x a
  plain sum under `.over` (0.5 s against 0.15 s on 2M rows in 600k groups).
  `engine_fill_null_sites` rose from 413 to 414 for the `fill_null(0)`, banked in
  `scripts/arch_metrics.json`. It is not a defensive fill: it keeps `.sum()`'s
  rule that an all-null group sums to 0, where a running sum's last value is
  null.
- **Not covered**: other plain `.sum()` aggregations in the engine are still taken
  in row order. On the 10K stress book and both parity bundles, reversing every
  input now changes no output bit, but a sum those books reach only with exact
  amounts would not show. The stress gate reverses whole tables and does not
  shuffle, and the facility-headroom sums of 2026-11-24 are guarded by tolerance
  at the row gate, not made order-free.
- **Lesson**: graduated (ledger, 2026-12-02). The second summation-order escape
  in eight days. The gate is the property itself, results bit-identical under a
  reordering of the inputs, rather than a test per sum site.

## 2026-12-03 — `rwa-calc` declared `polars>=1.0.0` with no upper bound, so every install since Polars 2.0 ran on a major no gate here had executed

- **Defect**: the published `rwa-calc` wheel (0.3.34, 2026-09-05, and every
  release before it) declares `polars>=1.0.0`. Polars 2.0.0 was published on
  2026-10-06 (2.2.0 on 2026-11-24) and nothing else in the dependency tree caps
  the major, so from that day a fresh `pip install rwa-calc` resolved to Polars
  2. This repository's lock file held every job on 1.42.1. Measured by running
  the unchanged code on 2.2.0:
    - a file-fed run did not finish. The in-memory engine printed
      `POLARS_MAX_BLOCKING_THREAD_COUNT reached (512), this may indicate a deadlock`
      and never returned from the loader's validation plan (1,048 scan leaves on
      the 10k benchmark) or the hierarchy-exit plan (1,299);
    - on its default engine, which Polars 2 made the streaming engine, the 10k
      benchmark took 21.0 s against 6.8 s;
    - a date column supplied as text stopped the load
      (`InvalidOperationError: casting from string to date is not supported`);
    - three ratios moved by one ulp in small or uniform books, because Polars 2
      keeps a `when/then/otherwise` in compact form and divides a full column by a
      compact one through the reciprocal: the Art. 235 covered share of the only
      guaranteed exposure in a book (799,999.9999999999 covered where 800,000 was
      guaranteed), the Art. 153(1)(iii) maturity adjustment of a one-obligor book,
      and the Art. 230 secured amount of an all-property book.
  Sign: the first three are availability, not capital. The fourth is at most
  one ulp of a ratio, in either direction.
- **Rule**: not a regulatory escape. The three ratios are properties of the
  exposure and its own protection (CRR Art. 235(1), 153(1)(iii), 230), not of
  what else the book holds.
- **Origin**: older than this clone's history (shallow, from 2026-11-14). The
  range became wrong on 2026-10-06 without any commit here.
- **Escape class**: `no-gate-exists`.
- **Why every gate missed it**: every job installs from `uv.lock`, so no gate
  ran on a Polars the lock did not name, and no test compared the declared
  range with the version under test. The wheel-install gate does resolve from
  PyPI, so its clean environment has held Polars 2 since 2026-10-06, but it
  imports modules and resolves console scripts; it runs no pipeline. The
  one job that deliberately moves Polars (`rwa-filer (Polars floor)`) moves it
  down, for the other package.
- **Gate change**: in this change-set.
  `tests/contracts/test_polars_requirement.py` fails when the declared range
  admits a Polars major other than the one the suite is running on, or does not
  admit the installed version; the range is now `polars>=2.2.0,<3`. Each
  behaviour found on 2.2.0 has its own gate:
  `tests/contracts/test_polars_engine.py` (the engine pin, both import orders,
  in fresh interpreters), `tests/integration/test_raw_input_materialisation.py`
  (no plan reaches a file scan after the entry, in memory and in spill mode),
  `tests/unit/test_cast_to_declared.py` (64 date strings against the removed
  cast), `tests/unit/engine/test_ieee_quotient.py` and one book-independence
  file per ratio (`tests/unit/crm/test_guarantee_split_book_independence.py`,
  `tests/unit/irb/test_maturity_adjustment_book_independence.py`,
  `tests/unit/crm/test_overcollateralisation_book_independence.py`).
- **Verified red**: each fix removed in turn on Polars 2.2.0, the gate run, the
  fix restored.
    - `polars>=1.0.0` restored in `pyproject.toml` -> `test_polars_requirement.py`
      `2 failed, 1 passed`; on the tree before this change, `1 failed, 2 passed`.
    - no engine pin -> `test_polars_engine.py` `5 failed, 4 passed`.
    - no `materialise_raw_inputs` in `run_with_data` ->
      `test_raw_input_materialisation.py` `2 failed, 6 passed`; none in the loader
      -> `2 failed, 6 passed`.
    - a plain `cast` for date text -> `71 failed, 16 passed` over the unit and
      integration files; an ISO-only format -> `10 failed, 69 passed`.
    - a plain `/` in `ieee_quotient` -> `24 failed, 7 passed` over the helper's
      file, the three book-independence files and
      `tests/conformance/test_pra001_complex_guarantees.py`; a plain `/` at the
      maturity adjustment alone -> `3 failed`; at the secured amount alone ->
      `4 failed`.
- **Fix**: the lock moves to Polars 2.2.0 and the range to `>=2.2.0,<3`.
  `rwa_calc/__init__.py` pins the in-memory engine unless
  `POLARS_ENGINE_AFFINITY` is already set. `engine/materialise.py::materialise_raw_inputs`
  collects the input tables once, in the loaders and at
  `PipelineOrchestrator.run_with_data`. `data/column_spec.py::cast_to_declared`
  parses date text with the format that reproduces the removed cast.
  `engine/utils.py::ieee_quotient` divides by a full column at the four
  divisions behind the three ratios. Measured on 4 cores, file-fed, minimum of
  3 runs, 1.42.1 against 2.2.0: the 10k benchmark 6.5-8.8 s -> 3.4-5.0 s, the
  100k benchmark 38.6-45.7 s -> 20.7-27.0 s, and a `spill_edges` run of the 10k
  CRR SA portfolio 178 s -> 5.3 s. Peak memory on the 100k CRR SA run rose from
  5.47 GiB to 6.04 GiB. Outputs: on the 10k and 100k benchmark and 10k stress
  portfolios every row-level frame is bit-identical, row order included; over
  the 2,394 scenario runs nothing differs except figures derived from a sum
  over rows (at most 2.75e-15 relative) and row order, neither of which 1.42.1
  reproduces between two of its own runs
  (docs/architecture/pipeline-collect-barriers.md, "Polars 2"). One benchmark
  case was slower on 2.2.0, the counterparty lookup at 100k (268 ms against
  250 ms): its walk handed Polars a Python list of lists, which is built one
  Series per row. `engine/hierarchy/graph.py::_resolve_graph_eager` now folds
  the lists from a flat column (104 ms), and
  `tests/unit/test_hierarchy_graph_walk.py` fails if the number of Python calls
  into Polars grows with the number of entities (red before the change:
  28,186 calls for 2,000 entities against 2,986 for 200).
- **Not covered**:
    - `rwa-filer` declares `polars>=1.24.0`, also without an upper bound. Its
      suite runs on its floor and on the locked version, so both current majors
      are executed, but a Polars 3 would be admitted untested. Capping it also
      means changing the floor job's regex in `ci.yml`, which accepts only
      `polars>=X`.
    - Minor releases inside `>=2.2.0,<3` are admitted untested until the lock
      moves to them.
    - About eighty other divisions in `engine/` have a column as divisor and
      still use `/`. None moved in the 2,394 scenario runs compared, but a book
      that makes one of those divisors uniform will see the same one-ulp
      dependence, and the default run and `spill_edges=True` can then disagree
      in the last digit (the streaming engine always divides row by row).
    - Row order and group totals were already not reproducible bit for bit on
      1.42.1: two runs of the same commit differ in output row order in 865 of
      2,396 scenario runs, and summary totals differ in the last digit with the
      thread count.
- **Lesson**: graduated (ledger, 2026-12-03). An open-ended range on the
  library every figure is computed with is a gate that was never built: the
  lock tests one version and the range ships all of them.

## 2026-12-04 — PRA001 reported the standardised RWEA total with both ECAI determinants empty

- **Escape.** An export bond with three nominated assessments reported £23,200 in OF07.00.01.01 c0220 and no c0230. An unrated connected corporate SME group reported £926,500 with no c0235. A rated shared revolver and its linked LC reported £390,000 with no c0230. The emitter read a synthetic input column missing from the sealed ledger. Arelle and the native rules engine both found the published warning boe_b0703 on the bond.
- **Repair.** For a Basel 3.1 lending population with identifiable ratings, read the obligor's own external assessment on the retained leg and the provider's assessment when substitution was applied. Use the existing post-CRM sheet, row and RWEA measure. The dated Annex puts the determinants in c0230/c0235. The taxonomy permits them on r0010 and relevant risk-weight rows. It has neither determinant on r0080. The total sheet sums class sheets, so both determinants stay empty if any leg in the population still needs attribution.
- **Proof.** The three end-to-end cases in `test_pra001_lending_ecai.py` failed before the change. They now produce the independently priced amounts. The provider test also removes the borrower's rating and then the bank's rating independently. The corrected bond's bank sheet reports £18,400 and its corporate sheet £4,800. Arelle evaluated 336 published rules for its three templates. Of these, 140 held and 196 did not fire. No rule broke, no worker was lost and the native engine agreed on all 1,441 statuses.
- **Open scope under P2.1.** General attribution of sovereign-derived treatment (c0240), simple-method collateral, unevidenced provider ratings and the treatment of classes outside the Annex's cited Article 112 list remain open. A reported weight or an assessment used only as a reference for another entity cannot establish the nominated assessment of the exposure. Columns c0230/c0235 can therefore remain blank on a mixed book. The six retail-only simulations in this review retain the warning. See Annex II pp. 86–87 and the Bank's taxonomy 4.1.1 rule boe_b0703.

## 2026-12-12 — Firm OF 02.01 drill-down omitted signed external risk

- **Escape class** — `path-never-exercised`. The lineage tie-out covered a ledger-only comparison. The firm renderer subsequently added approved external risks. The drill-down regenerated the earlier comparison and missed £1,070,000 in the synthetic Forthmere case.
- **Repair** — Bind lineage to the report revision and show each signed source alongside the ledger. Suppress lineage when a failed reconciliation suppresses the report.
- **Gate** — `test_firm_comparison_lineage_reconciles_signed_contributions_and_paging` in `tests/integration/test_forthmere_pra001.py` compares U-TREA and S-TREA with the independent approved amounts. It checks the £150,000 market, £900,000 operational and £20,000 settlement amounts individually. The same suite checks a later sign-off, a rejected reconciliation and the single approved floor adjustment.
