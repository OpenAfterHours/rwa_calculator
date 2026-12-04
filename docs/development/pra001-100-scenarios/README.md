# PRA001 review of 100 additional lending scenarios

All 100 synthetic portfolios matched their expected EAD, risk-weighted exposure amounts (RWEA) and selected reporting cells with the six proposed fixes applied. The reference date is 31 March 2027. The native validator marked all 25 IRB returns **BLOCKED** and all 75 standardised returns **INCOMPLETE**. Each represents a credit portfolio. None supplies the full institution-wide reporting perimeter and signed filing decisions.

[Download the review workbook](scenario-review.xlsx) · [Raw input tables for all 100 books](inputs.jsonl) · [Scenario definitions and calculations](scenarios.py) · [Replay](run.py) · [Previous 33 scenarios](https://github.com/OpenAfterHours/rwa_calculator/pull/599)

| Calculator revision | Portfolios matching total EAD and RWEA | Portfolios matching every specified cell | Cell checks passed | Audit evidence |
| --- | ---: | ---: | ---: | --- |
| Master at `a712d815` | 95 / 100 | 69 / 100 | 650 / 732 | [Scenario results](master/results.csv) · [Expected and reported cells](master/cells.csv) |
| With the four earlier fixes, #595–598 | 100 / 100 | 88 / 100 | 694 / 732 | [Scenario results](prior/results.csv) · [Expected and reported cells](prior/cells.csv) |
| With the two new fixes, #600 and #601, as well | 100 / 100 | **100 / 100** | **732 / 732** | [Scenario results](reviewed/results.csv) · [Expected and reported cells](reviewed/cells.csv) |

The final run reported 712 checked values and 20 permitted absent zeroes. The largest absolute difference on a reported value was £0.000246. All 34,777 generated facts mapped, with zero unplaced nonzero figures. Four negative controls raised their expected calculator warnings. Each CSV records the table, sheet or country member, row, column and unrounded amounts, or the full validation outcome for that portfolio. The workbook joins the three runs by scenario and cell.

## Findings and fixes

| Finding | Evidence | Fix |
| --- | --- | --- |
| A zero-weight UK Crown guarantee suppressed the rated and unrated OF07 breakdown across the book. | Nine of the ten overlapping-guarantee portfolios lost figures after the earlier fixes. In PRA-051 the £1m loan correctly produced £485,000 RWEA, but the £135,000 rated bank and £350,000 unrated corporate amounts were absent. Both amounts now appear on the provider or borrower sheet and on the Total. | [PR #600](https://github.com/OpenAfterHours/rwa_calculator/pull/600) |
| Holding retail and corporate SME loans together suppressed the corporate OF07 assessment amount. | PRA-027, 028 and 030 each lost two cells. In PRA-027 the £900,000 corporate loan at 85% contributes £765,000 to OF07 c0235 on both the corporate and Total sheets. The two retail loans contribute £446,250 to overall RWEA. Their Article 112(1)(h) class falls outside Annex II's population for c0230/c0235. | [PR #601](https://github.com/OpenAfterHours/rwa_calculator/pull/601) |
| Master recognised a future guarantee and mismeasured four euro A-IRB facilities. | In PRA-045 master reported £1.28m RWEA and the date-correct result was £1.70m. In PRA-064 master reported £2,039,999 EAD and the sterling value of the binding floor was £1,008,000. | [PR #596](https://github.com/OpenAfterHours/rwa_calculator/pull/596) · [PR #595](https://github.com/OpenAfterHours/rwa_calculator/pull/595) |

The comparison includes the earlier fixes for assessment attribution and unallocated shared model estimates. The 100 scenarios exercise funded and undrawn shared limits under SA and F-IRB. The earlier review contains the negative A-IRB allocation and export-refusal test. [PR #598](https://github.com/OpenAfterHours/rwa_calculator/pull/598) · [PR #597](https://github.com/OpenAfterHours/rwa_calculator/pull/597)

## Scenario coverage

Each range contains ten distinct sets of raw contracts. Amounts are in sterling unless the input identifies another currency. The final instrument supplies the prudential treatment, Annex II sections 3.2–3.4 define the reporting populations, and the taxonomy supplies the coordinates and rule formulas. [Final PRA instrument](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf) · [Annex II reporting instructions](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf) · [Banking Taxonomy 4.1.1](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/boe-banking-v411.zip)

| IDs | Product and variation | Expected treatment and cells checked |
| --- | --- | --- |
| 001–010 | Acceptances, recourse factoring, credit-substitute and other standby LCs, note issuance, commitments, performance bonds and shipping guarantees | Apply Article 111 Table A1 to nominal amounts and the lower factor on commitments to issue another item. Combine with a separate draw, then apply the corporate weight. Check OF07 conversion bucket, on/off balance and assessment breakdown. |
| 011–020 | Performance bond with cash security and specific provisions, including exact and excess coverage | Under Articles 111 and 223–224, apply the provision and eligible same-currency cash to the £1m nominal amount, floor the exposure at zero, then apply the 20% conversion factor. The separate £100k loan retains £75k RWEA. Check OF07. |
| 021–030 | Separate, connected and partly connected corporate SMEs in GB, FR and DE | Use the approved group and Article 123 amount owed. Assume the retail-managed exposures satisfy the portfolio granularity criterion in the institution's wider book. Article 123A gives 75% on the boundary and Article 122(11) gives 85% for the corporate SME in these cases. At £880,000 RWEA is £660,000. One penny above gives £748,000.0085. Check class sheets, the eligible assessment breakdown and each country's EAD and RWEA. |
| 031–040 | Syndicated revolvers with different lender shares, legal availability, utilisation and LC placement | Apply the reporting lender's participation to both limit and usage. Deduct a linked LC once from common headroom. Apply 40% to the unused commitment and 20% to the issued non-credit-substitute standby LC. Check OF07 gross, residual bucket and final exposure under Article 111. |
| 041–050 | One capped guarantee across two obligors, varying provider rating, cap, inception, cancellation and first loss | The synthetic undertaking shares one cap pro rata to the covered claims. In PRA-043 the £750k UK loan can claim £750k and the £950k French loan can claim £900k. The £900k cap therefore allocates £409,090.91 and £490,909.09. OF09 residual EAD is £340,909.09 in GB and £459,090.91 in FR. The initial equal-share expectation was corrected for the contract terms. Articles 194, 213, 233 and 235 govern recognition and substitution. First-loss cases test exclusion from ordinary guarantee treatment. |
| 051–060 | Overlapping Crown and rated bank guarantees, full and partial protection and alternative claim priority | Allocate the overlap once using approved disjoint slices. Under Articles 114, 120, 193 and 235, apply each provider's weight to its slice and retain the unprotected borrower amount. Check OF07 outflows, inflows and assessment amounts, and OF09 geography. |
| 061–070 | A-IRB revolvers in GBP and EUR, own estimates above, at and below the floor, including fully drawn controls | Single borrower and single draw. Translate the larger of the own estimate and the Article 166D floor. Check OF08 EAD, RWEA, expected loss, off-balance amount and OF09 country EAD. IRB Articles 153, 158, 162, 166A and 166D. |
| 071–080 | Purchased receivables, dilution and an ordinary term loan, with independently varied balances and probabilities | Inputs are separately determined regulatory exposure legs. Each purchased-credit amount is supplied after the applicable Article 166A(5) dilution capital deduction. These cases test reporting from that point. Gross-pool linkage and the automatic deduction remain open under P7.62. Assume monitored dilution can be resolved in one year. Apply Articles 153, 157, 158, 160 and 161, check grade RWEA, purchased credit, dilution and expected loss in OF08, and split three amounts across the parent, purchased and residual OF09 rows. |
| 081–090 | Interbank advances and goods-related documentary credits, rated and unrated institutions, three- and six-month boundaries | Test original calendar maturity, goods attestation, external CQS and standardised credit risk assessment grades under Articles 111, 120 and 121. A £750k CQS4 advance gives £375k RWEA at three months and £750k one day later. Check institution-sheet EAD and RWEA. |
| 091–100 | One multicurrency umbrella with separate obligors, cash and issuance sublimits, linked and standalone LCs | Convert with the stated spot rate, allocate remaining headroom to the cash sublimit first as agreed, then to issuance, and apply the respective conversion factors. Run five profiles under both SA and F-IRB. PRA-091 and 096 both produce £570,400 EAD. RWEA is £427,800 and £718,352.51 respectively. Check the UK and French legs in OF09, with OF07 or OF08 totals. Articles 111, 122, 153, 161, 162 and 166C. |

A fresh checkout combining the six fix branches reproduced both final CSVs byte for byte. The four registered portfolios affected by #601 gained 16 distinct mapped facts. The registered golden outputs changed only in OF07 c0230 and c0235. The 61 registered golden tests and 20 supervisory-register checks passed after these measured changes were recorded.

## Filing validation

The native validator assessed the 1,441-rule PRA001 catalogue on each return. The ledgers retain counts of rules that passed, failed or were unevaluated. All 100 returns lack institution-wide data, including capital and other templates. The 25 IRB books also lack prior-period movement information. A favourable cell result does not establish filing readiness.

| Population after all fixes | Blocking outcomes |
| --- | --- |
| 75 SA books | **INCOMPLETE**. No blocking rule. Seven books with retail balances retain the published `boe_b0703` warning. Annex II pp. 86–87 restrict the assessment columns to the listed classes. The published equation also compares the retail and all-exposures amounts. |
| 10 A-IRB facilities | **BLOCKED**. `boe_b0793` on the output floor and `boe_b1041` on slotting-row presence in these non-slotting portfolios. |
| 10 F-IRB purchased-receivables books | **BLOCKED**. `boe_b0793` and `boe_b1053/1054/1055`. Annex II assigns purchased receivables to OF09.02 r0049 and other non-SME corporates to the residual r0055. The three cross-template equations compare that residual with an OF08 sheet including the purchased exposures. |
| 5 F-IRB shared facilities | **BLOCKED**. `boe_b0793` and `boe_b0742` on weighted-average maturity. |

The repository documents these formula interpretations under PI-06, PI-07, PI-15 and PI-25. They have no effect on the recorded rule severities. The individual ledgers also retain warnings for average maturity, high risk weights and absent movements. [Publisher issue register](../../rwa-filer/publisher-issues.md)

Arelle 2.47.5 independently evaluated six selected rule/scenario combinations on three actual XBRL instances using the Bank ZIP. All six agreed with the native validator on verdict and count. For the mixed retail book (PRA-027), `boe_b0703` had 17 satisfied and six unsatisfied comparisons. For the overlapping guarantees (PRA-051) all 22 comparisons held. For purchased receivables (PRA-071) all 14 comparisons in the OF09 parent breakdown held and each of the three cross-template equations failed once. These are local checks. [Independent results and instance hashes](referee.csv)

The GitHub clean-install check also reproduced the web UI startup failure previously observed on master when FastAPI 0.165.1 resolves with opentelemetry-api 1.46.0. It fails at the telemetry logger call. The locked development environment ran the calculator, filing validator and replay. [Clean-install CI log](https://github.com/OpenAfterHours/rwa_calculator/actions/runs/47414806235/job/145327753972) · [Earlier base-revision reproduction](https://github.com/OpenAfterHours/rwa_calculator/pull/599)

## Replay the review

Run the same evidence script from each target checkout, with that checkout first on the Python import path. Each fingerprint covers the date, approach and complete raw tables. Duplicate inputs and scenario names fail catalogue validation. A missing or duplicate required fact fails a comparison, as does a difference greater than £0.005. Only explicitly marked zero-amount checks accept an absent fact. The IRB reference formula uses the standard-library normal distribution independently of the calculator. The replay returns a nonzero status for monetary discrepancies or unexpected calculator diagnostics. Filing verdicts are always recorded separately.

From the evidence checkout, capture the path and set up a fresh worktree. Fetch the fix PR heads from this repository if they are absent locally.

```sh
review_dir="$(pwd)/docs/development/pra001-100-scenarios"
git worktree add --detach /tmp/pra001-100-calc a712d815b4a6d912ec30327856f7773b6ce26a97
cd /tmp/pra001-100-calc
uv sync --frozen
export PYTHONPATH="$PWD/src:$PWD/packages/rwa-filer/src:$PWD"
export POLARS_MAX_THREADS=1
uv run python "$review_dir/run.py" /tmp/pra001-master
```

The master replay should identify differences in 31 books. Apply the first four reviewed revisions, run the comparison, then apply the last two and repeat.

```sh
for pr in 595 596 597 598 600 601
do
  git fetch origin "refs/pull/$pr/head:refs/remotes/origin/pra-review-$pr"
done
git merge --no-edit 8ffbb13c5c81373d86266d2ca87db2dbb4853ae3
git merge --no-edit 47d0a2b92394a27efc649cc1913840f744df8752
git merge --no-edit 37d4689098de8b22ddc19b8ac6db32b1b342758a
git merge --no-edit ce2a6e332d86a975cd203b13388a3fe4a3d8f75f
uv run python "$review_dir/run.py" /tmp/pra001-prior
git merge --no-edit 2815e43e29b42122e6e71f12bf38e7bfc449d3e4
git merge --no-edit 87741edae9d51291422614196e86ad8149140f26
uv run python "$review_dir/run.py" /tmp/pra001-reviewed --write-inputs /tmp/pra001-inputs.jsonl
```

Use `--only PRA-027 PRA-051 PRA-071 --instances /tmp/pra001-xbrl` for the independent examples. Build the workbook from the three archived runs with `uv run python "$review_dir/workbook.py"`. The unrounded values and explicit missing facts are available in the CSVs. The Annex II PDF SHA-256 is `ecadecbbe77c2ff1714d6128b847a8c4d200081afda57f2d0fa4cac4ea0c01ce`. The taxonomy ZIP SHA-256 is `b414cf871ad2986f83fdf7495655bab88de38679e8ff6eced61f1033cdac41d0`.
