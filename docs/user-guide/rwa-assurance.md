# Reviewing credit risk and counterparty credit risk RWA

A bank risk officer, independent validator or supervisory reviewer can reproduce the UK credit risk and counterparty credit risk (CCR) results below without customer data. Select a contractual treatment, read the rule and its reporting instructions, then compare the independently expected exposure at default (EAD), risk-weighted assets (RWA) and reporting cells with the calculator’s output. The evidence identifies the tested build, assumptions and unresolved findings.

## What has been demonstrated

The commercial inventory contains 76 publicly identified product entries, each with at least two synthetic cases across 173 portfolios. A separate set of 100 portfolios varies contract terms over the product lifecycle. Its 640 selected monetary checks cover totals and detail. On the earlier baseline all 100 matched headline EAD and RWA, yet 25 portfolios omitted 70 detail cells. Fixes to OF07 credit assessments and the OF08 revolving commitment memo restored those cells. [Product and scenario index](../development/pra001-commercial-products/products.csv) · [Lifecycle audit and fix history](../development/pra001-commercial-lifecycle/README.md)

On calculator revision `290856a6`, the product replay passed **833 of 833** selected pre-export checks on 173 portfolios, including the lease residuals with contractual residual value and remaining term supplied. Its filing results were 165 incomplete and eight blocked. The previously published product review records the differences on the earlier inputs. [Product replay by case](../development/pra001-commercial-products/reviewer-results.csv) · [Earlier lease comparison](../development/pra001-commercial-lifecycle/lease-recheck.csv)

For the same build, synthetic reporting date **31 March 2027** and PRA001 taxonomy **4.1.1**, every selected lifecycle amount matched when the written XBRL was reopened. Of 640 checks, 613 returned a numeric amount and 27 met an explicit permission to omit a zero. The pre-export ledger has 602 numeric amounts and 38 permitted omissions. On readback a single XBRL data point can populate several reporting coordinates. Each row of the readback ledger includes the file’s SHA-256 digest so a reviewer can identify the exact instance. [Written-instance results](../development/pra001-commercial-lifecycle/instance-cells.csv) · [Pre-export results](../development/pra001-commercial-lifecycle/cells.csv) · [Tested revision](https://github.com/OpenAfterHours/rwa_calculator/commit/290856a6084f4caf5371cca624b48e63222f3268)

The same lifecycle replay classified **85 standardised approach (SA) returns as incomplete and 15 internal ratings-based (IRB) returns as blocked**. The first group lacks firm-wide perimeter and signed filing decisions. The second has applicable blocking rules. A case can pass its expected amounts while its filing remains blocked. [Scenario and filing outcomes](../development/pra001-commercial-lifecycle/results.csv) · [Required reporting evidence](../data-model/reporting-evidence.md)

For a consolidated group example with explicit internal exposure elimination and separate risk contributors, see [the Forthmere replay](../development/pra001-forthmere/README.md). It reports passing amounts and remaining filing blockers separately.

## Choose a treatment to challenge

| Contract question | Cases to inspect | Observable check |
| --- | --- | --- |
| Who carries the guarantee? | COM-003/004, LIF-021–030 | Contrast an issued financial guarantee with protection received. For received cover, change the effective date or revocability and check the amounts on the borrower and protection provider sheets. |
| Can both borrowers draw on the same limit? | LIF-062/063 | Moving a £110,000 letter of credit outside a shared cap releases cash headroom. The 40% conversion adds £44,000, taking portfolio EAD from £562,800 to £606,800. |
| Which borrowers form a connected group? | LIF-038/039 | Under the cases’ assumptions on retail management and granularity, moving the commonly controlled group from £880,000 to £880,001 changes RWA from £660,000 to £748,000.85. Check the obligors’ countries separately in OF09. |
| What remains committed under foundation IRB? | LIF-069 | On OF08.01.01.01, sheet 0012, row 0017, the remaining cash commitment is £284,400 in column 0020 and its EAD is £113,760 in column 0110. The emitted return also has blocking formula results. |
| May two FX forwards offset? | LIF-093/098 | Recompute replacement cost and potential future exposure per enforceable netting set, then apply the counterparty treatment once. The full trace follows below. |
| Where do other products enter? | COM-158–161, COM-164–173 | Inspect securities financing haircuts, contractual lease residuals and remaining term, or service-only activities that become exposures when the bank advances funds or gives an undertaking. |

The product index gives the booked terms and applicable case IDs. The lifecycle audit lists the articles and assumptions for each family. Use the article confidence matrix to find where a rule has a hand-derived benchmark and where the evidence is thinner. A textual citation in a test is a lead for review. The case and its observed output establish what ran. [Commercial product review](../development/pra001-commercial-products/README.md) · [Lifecycle assumptions and articles](../development/pra001-commercial-lifecycle/README.md) · [Article confidence matrix](../development/confidence-matrix.md)

## Trace a CCR result from contract to return

1. **Fix the terms.** Both books contain a £125,000 working-capital loan and two opposite GBP/USD forwards with equal £1m effective notionals. Market values are +£75,000 and −£30,000. The cases stipulate an eligible non-financial counterparty, unmargined trades, maturity factors of one, a 4% FX supervisory factor, alpha of one and a 100% SA counterparty weight. The legal netting set is the variable. The audit identifies CCR Articles 274, 275, 278 and 280b. [Contract and rule basis](../development/pra001-commercial-lifecycle/README.md) · [PRA Counterparty Credit Risk Part](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2021/october/ps2221app1.pdf)
2. **Derive the amounts.** In LIF-093 the opposite notionals cancel in one enforceable set. Net replacement cost is £45,000, so total EAD and RWA are each £170,000. In LIF-098 the positive trade contributes £75,000 replacement cost plus £40,000 potential future exposure. The negative trade contributes zero replacement cost and £27,606.58 potential future exposure after the multiplier. Derivative EAD is £142,606.58. Including the loan gives **£267,606.58** for both total EAD and RWA. The separate CVA input is intentionally absent and produces diagnostic CCR030. [Independent case arithmetic](../development/pra001-commercial-lifecycle/lifecycle.py)
3. **Locate the filed amounts.** In LIF-098, OF07.00.01.01 sheet 0001 column 0200 contains £125,000 at row 0070 and £142,606.58 at row 0110. Row 0010 carries £267,606.58 in columns 0200 and 0220, and the same unrated RWA in column 0235. OF07.00.01.02 sheet 0001 row 0010 column 0210 carries £142,606.58 of CCR EAD. Values here are displayed to pence. The replay compares the underlying GBP values within £0.005. [Exact coordinates and amounts](../development/pra001-commercial-lifecycle/instance-cells.csv) · [PRA reporting instructions, Annex II](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/november/annex-ii-instructions-for-reporting-on-own-funds.pdf)

## Reproduce the evidence

Use a source checkout containing this guide and the locked development dependencies. Run these commands from its root. The full revision, input hashes in the scenario ledger and XBRL hashes in the readback ledger identify the evidence. The two-case replay supplies synthetic contract fixtures directly to the calculation and reporting engines. To extend the evidence to file intake, map a held-back extract through the normal file interface and reconcile source counts, gross balances, keys and rejected records before comparing the same outputs. [File intake and validation](../getting-started/quickstart.md)

```sh
uv sync --locked
git rev-parse HEAD
export PYTHONPATH="$PWD/src:$PWD/packages/rwa-filer/src:$PWD"
export POLARS_MAX_THREADS=1
audit=docs/development/pra001-commercial-lifecycle
out=$(mktemp -d)
uv run --locked python "$audit/replay.py" "$out/run" \
  --only LIF-093 LIF-098 --instances "$out/xbrl"
uv run --locked python "$audit/verify_instances.py" "$out/xbrl" \
  --only LIF-093 LIF-098 > "$out/instance-cells.csv"
```

Expect 20 cell checks for this pair. Remove the `--only` argument **and both IDs** from both commands to run all 100 portfolios. The verifier exits unsuccessfully for a missing instance, an unexpected header, a reader finding or a difference in a selected amount. Inspect `run/results.csv` for findings, unplaced nonzero amounts and filing status. To exercise the product inventory, run `uv run --locked python docs/development/pra001-commercial-products/replay.py "$out/products"`. [Replay scope and controls](../development/pra001-commercial-lifecycle/README.md)

For an independent check, run Arelle on the **same written instance** with the Bank’s taxonomy package. In LIF-098, rules b0703 and b0719 gave 18 and 24 satisfied assertions respectively and zero unsatisfied. In LIF-069, b0742 gave 54 satisfied and two unsatisfied, and b0793 gave zero satisfied and one unsatisfied. Both engines agreed on those outcomes. These are selected rule comparisons. A wider run recorded differences on four IRB test books. Record any affected claim as open until a replay on the review build resolves it. [Arelle setup and comparison](../rwa-filer/index.md#the-referee) · [Rule-level evidence](../development/pra001-commercial-lifecycle/referee.csv) · [Wider validator run](https://github.com/OpenAfterHours/rwa_calculator/actions/runs/47508544058)

To repeat the LIF-098 comparison, set `BOE_TAXONOMY_ZIP` to the downloaded 4.1.1 Bank ZIP and `ARELLE_PYTHON` to a separate environment with `arelle-release==2.47.5`. The package used here has SHA-256 `b414cf871ad2986f83fdf7495655bab88de38679e8ff6eced61f1033cdac41d0`. Keep the JSON with the instance. Check `referee.complete`, the per-rule assertion counts, and `differential.disagreements`. An agreement can mean both validators found the same failure.

```sh
uv run --locked python -m rwa_filer.cli referee "$out/xbrl/LIF-098.xbrl" \
  --taxonomy-package "$BOE_TAXONOMY_ZIP" --arelle-python "$ARELLE_PYTHON" \
  --rules 'boe_b0(703|719)$' --jobs 1 --max-rss-gb 2 \
  --workdir "$out/arelle-098" --format json > "$out/arelle-098.json"
```

## Evidence to hand to an organisation or regulator

For each product, contractual variant and regulatory method the organisation asks about, record the following on a dated coverage register. Keep proposed simulations in a separate count until executed.

| Evidence | What a reviewer can inspect |
| --- | --- |
| Scope and legal basis | Jurisdiction, entity, regime and reference date, applicable article and paragraph, Annex instruction, taxonomy release, product terms, assumed permissions and legal evidence for netting or protection. |
| Calculation and reporting | Test ID, immutable inputs, independent derivation, engine and dependency versions, EAD before and after mitigation, risk weight and RWA, and the expected and observed template, sheet, row, column, period and currency. Attach the instance, its hash, readback results and rule-level validation output. |
| Coverage and exceptions | Count passed, failed, untested, unsupported and justified inapplicable treatments against the declared inventory. Record gross affected balances, the first point of divergence, root cause, responsible owner, fix PR and independent retest. Distinguish an unevaluated rule from a pass, and a known issue in the published taxonomy from a confirmed implementation defect. |
| Review and decision | Have an independent reviewer select a boundary or adverse case, predict the result and replay it. Record reviewer, date, limits of the claim and remaining blockers. Keep the approved evidence with that build. Reopen affected rows after changes to rules, models, taxonomy, product terms or mapping. |

The synthetic catalogue supplies a starting denominator before a bank shares any data. To extend assurance to an institution, reconcile its product register and source balances, including contingent and treasury positions, to the mapped and excluded populations. Confirm model permissions, enforceable agreements and filing decisions with their owners. IRB model performance also needs realised outcomes. A supervisory review can use the synthetic evidence immediately and identify precisely which assertions still require firm evidence. [PRA final rules](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/january/implementation-of-the-basel-3-1-final-rules-policy-statement) · [Annex citation inventory](../development/pra001-annex-citation-inventory.md) · [Taxonomy packages](https://www.bankofengland.co.uk/prudential-regulation/regulatory-reporting/regulatory-reporting-banking-sector/banks-building-societies-and-investment-firms) · [Publisher issue register](../rwa-filer/publisher-issues.md)
