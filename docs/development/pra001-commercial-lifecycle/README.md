# Commercial lending simulations for PRA001

Across 100 new commercial portfolios at 31 March 2027, master reported the expected total EAD and RWEA in every case. **25 portfolios had missing detail cells.** Ten FX portfolios lacked the OF07 credit-assessment breakdown. Fifteen IRB portfolios lacked the OF08 revolving-loan commitment amount. With the two reporting fixes, all 100 portfolios matched their independently calculated totals and all selected Annex II cells.

| Revision | Portfolios matching every selected amount | Monetary checks passed | Evidence |
| --- | ---: | ---: | --- |
| Master `e8407fbd` | 75 / 100 | 570 / 640 | [Scenarios](master/results.csv) · [Cells](master/cells.csv) |
| With [#609](https://github.com/OpenAfterHours/rwa_calculator/pull/609) and [#610](https://github.com/OpenAfterHours/rwa_calculator/pull/610) | 100 / 100 | 640 / 640 | [Scenarios](results.csv) · [Cells](cells.csv) |

[Download the workbook](commercial-lifecycle-review.xlsx) · [Input-order replay](input-order.csv) · [Independent XBRL results](referee.csv) · [Prior lease controls](lease-recheck.csv)

## Fixes found by the simulations

- **OF07 nominated credit assessments.** In LIF-098 the working-capital loan and two separate FX netting sets produced £267,606.58 in RWEA, but OF07 c0235 was blank on both the total and corporate sheets. These exposures belong to an eligible class and have no nominated assessment. The same issue can suppress rated c0230 and affect securities financing. The fix classifies the netting set by the counterparty’s assessment. The 10 FX cases recover 40 cells across the total and 100% risk-weight rows. Independent tests exchange a rating between a derivative and a reverse repo. [PR #609](https://github.com/OpenAfterHours/rwa_calculator/pull/609)
- **OF08 revolving loan commitments.** Row 0017 must include the remaining commitment under qualifying F-IRB and A-IRB revolvers. A missing row on master left 30 tested cells blank, even when the off-balance exposure and model row were populated. The fixed shared-facility cases report only the remaining right to borrow cash. The issued letter of credit and capacity reserved for issuance stay outside this memo. The regression tests also trace guarantee substitution onto the provider’s sheet. [PR #610](https://github.com/OpenAfterHours/rwa_calculator/pull/610)

## Contracts and regulatory basis

The ten cases in each row are separate contractual snapshots. They enter through the ordinary calculator, PRA001 mapper and taxonomy validator. The comparison uses explicit contract terms and hand-derived arithmetic, including a standard-library implementation of the corporate IRB formula. The scenario hashes were checked against both earlier scenario ledgers. The [previous product review](../pra001-commercial-products/README.md) contains the commercial product inventory, market sources and at least two cases for each of its 76 entries.

| Cases | What varies | Basis of the expected output |
| --- | --- | --- |
| LIF-001–010 | Syndicated multi-product revolver before and after draws, repayments and a legal limit reduction, with 15% and 55% retained shares | Article 111 Table A1. Take the bank’s share of funded cash and each undertaking. Apply 100% to the financial guarantee, 20% to the performance bond and 40% to the remaining commitment. Check on-balance and off-balance EAD and all three conversion buckets. |
| LIF-011–020 | Issued financial or shipping guarantee outstanding, provisioned, partly called, recovered or fully called | Articles 111 and 122. The paid claim creates a reimbursement receivable. Deduct recoveries from that receivable and apply the relevant conversion factor to the remaining undertaking after its own specific provision. A separate £55,000 loan stays on balance throughout. |
| LIF-021–030 | Received bank guarantee starting before, on or after the reporting date, with revocability and stronger replacement borrowers | Articles 120, 122, 193, 194, 213 and 235. Substitute eligible protected exposure at the bank’s applicable weight when beneficial. Check the corporate and institution sheets. A future or unilaterally cancellable undertaking raises CRM012. |
| LIF-031–040 | Equipment and inventory lending to UK and French SMEs before and after common control, just below, at and above £880,000 | Articles 122, 123 and 123A. Assume retail management and qualifying granularity in the wider bank portfolio. Aggregate the amount owed by the connected group and preserve each borrower’s country for OF09. |
| LIF-041–050 | Performing and defaulted £1m term loans with five specific credit risk adjustments and a separate £145,000 rated loan | Articles 111 and 127(1). For the unsecured defaulted loan use 150% below a 20% adjustment and 100% at or above 20%. Test the default and corporate sheets separately. |
| LIF-051–060 | Cash-flow-dependent residential and commercial property exposures across LTV thresholds, with a separate tenant bond | Articles 124G and 124I. Apply the relevant property weight to the whole qualifying loan and the 20% CCF to the independent tenant undertaking. Assume qualifying senior security, documented income cover and GBP income. |
| LIF-061–070 | Shared EUR cash and GBP issuance facility under SA and F-IRB. Change exchange rate, umbrella cap, unexpired letter-of-credit amount and whether it uses the cap | Articles 111, 153, 162 and 166C. Convert drawings before measuring legal headroom. Allocate remaining capacity first to the 40% cash option up to its sublimit and then to the 20% issuance option. Check both countries’ EAD and RWEA and the revolving cash commitment on OF08 row 0017. |
| LIF-071–080 | EUR and USD A-IRB revolvers below, equal to or above the local-currency floor, including a near-exhausted line | Articles 153, 158, 162 and 166D(3) and (5)(b). Compare the model EAD with drawn plus 50% of the 40%-converted undrawn amount in the booking currency. Translate once. Check total and off-balance EAD, the row 0017 memo, expected loss and country EAD. |
| LIF-081–090 | A corporate deposit outside or inside a qualifying cash pool with two rated borrowers and a separate business charge card | Articles 195, 205 and 219. The shared-pool cases stipulate legally enforceable reciprocal claims, joint and several liability, and ongoing monitoring for all parties. Allocate effective GBP set-off to the drawn loans in their 60:40 proportions, capped at drawn principal. Check the signed OF07 adjustment and that the card still contributes £140,000. The expected CRM016 records the need for the bank’s legal evidence. |
| LIF-091–100 | Two opposite GBP/USD forwards and a working-capital loan. Change the legal netting set, size of the hedge and both mark-to-market values | Counterparty Credit Risk Articles 274, 275, 278 and 280b. The unmargined corporate sets have alpha one, maturity factors of one and a 4% FX supervisory factor. Compute replacement cost and potential future exposure per enforceable set. Check the derivative row, both CCR columns and the corporate and total unrated RWEA. The inputs intentionally omit the separate BA-CVA population and trigger CCR030. |

The November 2026 Annex II sections 3.2, 3.3.3 and 3.4 specify the SA, IRB and geographic reporting fields. OF07 columns 0200 and 0220 report EAD and RWEA, 0035 records the netting reduction and 0210/0211 identify CCR. OF08 includes the IRB approach sheet, off-balance component and expected loss after post-model adjustments. OF09 uses the obligor’s residence. Amounts in the ledgers are GBP. [November Annex II](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/november/annex-ii-instructions-for-reporting-on-own-funds.pdf) · [PS1/26 and final rules](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/january/implementation-of-the-basel-3-1-final-rules-policy-statement) · [Counterparty Credit Risk Part](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2021/october/ps2221app1.pdf)

## What changes the reported amount

| Comparison | Reported outcome |
| --- | --- |
| LIF-038 → 039, £1 more to a connected SME group | At £880,000 the group qualifies for 75%, giving £660,000 RWEA. At £880,001 the 85% corporate SME weight gives £748,000.85. |
| LIF-047 → 048, £1 more in the specific adjustment | On the defaulted £1m loan, the adjustment moves from £199,999 to £200,000. Loan RWEA falls from £1,200,001.50 to £800,000. The rated control adds £72,500 to the portfolio in both cases. |
| LIF-062 → 063, the letter of credit moves outside the shared cap | Portfolio EAD rises from £562,800 to £606,800. Both bookings properly count the issued letter of credit. Moving it outside releases £110,000 of cap for a 40%-converted cash commitment. |
| LIF-093 → 098, identical FX trades under different legal netting terms | The £125,000 loan and equal opposite FX notionals give £170,000 portfolio EAD with one set and £267,606.58 with separate sets. Both replacement cost and potential future exposure are calculated within each set. |

A second full calculation reversed the rows in every input table. This changed the bytes of 86 portfolios. The other 14 contained at most one row per table. All 640 amount comparisons, sparse-zero decisions, validation counts and findings agreed between orders. Of the 640 reviewed comparisons, 602 have a reported amount and 38 are explicitly permitted sparse zeroes. The largest absolute deviation from the independent expectation was £0.000077 against a £0.005 tolerance. [Input-order comparison](input-order.csv)

## Filing status and existing findings

| Cases | Native result | Independent check |
| --- | --- | --- |
| 85 SA | Incomplete. The synthetic books omit the firm-wide reporting perimeter and signed filing decisions. | For LIF-048 the OF07 breakdown b0719 had 26 satisfied assertions on master. For LIF-098, b0703 went from 14 satisfied / 4 unsatisfied to 18 / 0. b0719 went from 20 / 0 to 24 / 0. |
| 5 F-IRB | Blocked by b0742 and b0793. The former reconciles maturity and obligor-count columns across CCF buckets. The latter concerns the output-floor formula. | For LIF-069, Arelle found two unsatisfied b0742 assertions and one unsatisfied b0793 assertion. |
| 10 A-IRB | Blocked by b0793 and b1041. The latter tests slotting-row presence on these non-slotting portfolios. | For LIF-075, Arelle found one unsatisfied assertion under each blocking rule. The separate row 0017 warning b0355 changed from 44 satisfied / 16 unsatisfied to 62 / 0. |

All 16 logged rule, instance and revision comparisons agreed with the native validator on outcome and counts. The native ledger gives pass, fail and unevaluated counts across the 1,441 published rules for each return. The independent sample used the Bank’s 4.1.1 package with SHA-256 `b414cf871ad2986f83fdf7495655bab88de38679e8ff6eced61f1033cdac41d0`. These results support the stated credit amounts for the synthetic contracts. A firm’s filing also requires its perimeter, filing decisions, missing populations and resolution of applicable blocking rules. [Independent XBRL checks](referee.csv) · [Published formula findings, PI-06, PI-07 and PI-25](../../rwa-filer/publisher-issues.md) · [Bank taxonomy packages](https://www.bankofengland.co.uk/prudential-regulation/regulatory-reporting/regulatory-reporting-banking-sector/banks-building-societies-and-investment-firms)

The remaining monetary formula warnings were inspected by case and failed coordinate. On 23 SA books, b0703 includes retail, default or property RWEA outside the eligible classes for columns 0230/0235. In LIF-048 the total is £872,500 and the assessed corporate control contributes £72,500. Five defaulted books trigger b0350 because the OF09 default memorandum can exceed the original exposure on the performing class row. Two commercial property cases require the 110% row on the property sheet and trigger b0445 and b0445_1. In the five F-IRB books, b0908 compares RWEA with EAD although applying a weight above 100% can make RWEA larger. These differ from the actual missing amounts corrected above. Across the reviewed portfolios the mapper placed 31,703 facts and left zero nonzero amounts unplaced. The full scenario ledger retains every warning, blocking finding and unevaluated-rule count. [Native validation](results.csv) · [Published formula findings, PI-05, PI-27 and PI-28](../../rwa-filer/publisher-issues.md)

## Replay of the 76-product catalogue

The combined reporting fixes were also tested against all 173 previous portfolios with their original inputs. Across all 76 product entries, 171 portfolios matched and 829 of 833 monetary checks passed. Every comparable selected amount was identical to the earlier product review. The only four differences were the two already identified lease residuals, each on the total and class sheet. All 35,617 generated facts were placed. The replay introduced no new blocking findings or formula warnings. [173 catalogue results](prior-products.csv) · [833 checked cells](prior-product-cells.csv)

Separately, the three existing lease controls were replayed on master and on the draft Article 134(7) fix. On master, the 1.6-year and five-year cases still report £2m and £4m RWEA against £1m and £800,000 expected. With the new contractual residual and remaining term populated on the draft branch, both amounts match. The one-year £480,000 control matches on both. The existing fix keeps the discounted carrying amount in EAD and uses the undiscounted contractual residual for RWEA. All 15 focused acceptance tests also passed on the draft. Existing feeds need the two contractual fields to receive the corrected treatment. The ledger records the revision and supplied-input hash for each replay. [Lease comparison](lease-recheck.csv) · [Lease fix PR #604](https://github.com/OpenAfterHours/rwa_calculator/pull/604)

On the combined tree, 94 focused IRB tests, 86 registered-reporting and supervisory checks and 63 stress tests passed. The reporting coverage and filing-mapping checks matched their measured baselines.

## Reproduce the review

Use the repository’s development environment and run the following from the calculator checkout under test. The evidence branch supplies the scenarios and the older comparison helper.

```sh
EVIDENCE=/path/to/evidence/docs/development/pra001-commercial-lifecycle
export PYTHONPATH="$PWD/src:$PWD/packages/rwa-filer/src:$PWD"
export POLARS_MAX_THREADS=1
python "$EVIDENCE/replay.py" /tmp/lifecycle-run
python "$EVIDENCE/replay.py" /tmp/lifecycle-reversed --reverse-rows
python "$EVIDENCE/compare_order.py" /tmp/lifecycle-run /tmp/lifecycle-reversed /tmp/input-order.csv
python "$EVIDENCE/replay.py" /tmp/lifecycle-sample --only LIF-048 LIF-069 LIF-075 LIF-098 --instances /tmp/lifecycle-xbrl
python "$EVIDENCE/build_workbook.py"
```

For independent XBRL checks, supply a local Bank package and Arelle environment. Run the example below on LIF-048 and LIF-098 for b0719, LIF-069 for `boe_b0(742|793)$`, and LIF-075 for `boe_b(0793|1041)$`. A published assertion failure and a difference between engines are distinct fields in the JSON report.

```sh
python -m rwa_filer.cli referee /tmp/lifecycle-xbrl/LIF-048.xbrl \
  --taxonomy-package /path/to/boe-banking-v411.zip --arelle-python /path/to/arelle/bin/python \
  --rules 'boe_b0719$' --jobs 1 --max-rss-gb 2 --workdir /tmp/referee-048 --format json
```

To reproduce the separate lease comparison, run `docs/development/pra001-commercial-products/replay.py` from each listed revision with an output directory followed by `--only COM-164 COM-165 COM-166`. Each revision supplies its own contractual inputs. For the 173-portfolio replay, run the same product runner on the combined build without the case selector. The 100 new portfolios are replayed unchanged on master `e8407fbd` and with the production source of `2ef98ffb`, which includes both reporting fixes. The baseline run returns exit code 1 for the 25 discrepancies. The combined run returns zero.
