# UK PRA001 complex lending review, 4 December 2026

All 33 simulated portfolios matched the independently calculated exposure at default (EAD) and risk-weighted exposure amount (RWEA) at the specified taxonomy cells after the four changes below. Twelve advanced IRB and two foundation IRB returns had blocking validation findings. The other 19 returns were incomplete. Each simulation represents a synthetic credit portfolio as at 28 February or 31 March 2027. A complete institution-wide return requires further data.

[Scenario ledger with expected and reported values, coordinates and validation findings](results.csv) · [Executable replay](replay.py) · [Synthetic export-bond XBRL instance checked by Arelle](export-bond.xbrl)

## Defects reproduced and corrected

| Product and defect | Observed on the base revision | Outcome with the fix |
| --- | --- | --- |
| Advanced IRB revolving facility with a EUR model estimate | EUR 1,500 estimated EAD on a EUR 2,000 line with EUR 1,200 drawn, at £0.80 per euro, produced £2,460. A fully drawn EUR 2,000 line with a EUR 2,500 estimate produced £1,600. | The partial draw reports £1,200 EAD, including £240 off balance sheet. The fully drawn single-loan case reports £2,000 on balance sheet. Expected loss, RWEA, OF08 and the OF09 country totals reconcile. [PR #595](https://github.com/OpenAfterHours/rwa_calculator/pull/595) |
| Export bond with two guarantors | A bank guarantee starting the day after the reporting date reduced RWEA from £60,000 to £23,200. | Only protection in force on the reference date enters the calculation. The same-day and preceding-day controls retain the bank relief. The tests check substitutions, provider sheets and geography. [PR #596](https://github.com/OpenAfterHours/rwa_calculator/pull/596) |
| Single GBP facility shared by British and French obligors | The calculator added a £1,500 whole-facility model estimate to £1,200 already drawn and allowed the £2,700 result to proceed. | Both default and override exports stop with CRM035. The model leaves £300 above drawn exposure to allocate. The supplied contract does not establish which borrower carries that amount. A control with supervisory conversion factors reports £1,520. [PR #597](https://github.com/OpenAfterHours/rwa_calculator/pull/597) |
| Nominated external credit assessment (ECAI) breakdown for standardised lending | The return reported total RWEA in OF07 c0220 and left the rated and unrated determinants empty, even when the ratings were explicit. | The bond reports £18,400 rated RWEA on the bank sheet and £4,800 on the corporate sheet. The linked rated revolver reports £390,000 rated. The connected unrated corporate SMEs report £926,500 unrated. The two columns are published for total row 0010 and relevant risk-weight rows. At off-balance-sheet row 0080 the taxonomy has no c0230/c0235 cells. [PR #598](https://github.com/OpenAfterHours/rwa_calculator/pull/598) |

## Simulations and expected treatment

| Variants | Independent expectation and reporting checks |
| --- | --- |
| **8 lending-group cases**. Connected or separate SMEs, with borrower B at £479,999.99, £480,000, £480,000.01 and £650,000. | Borrower A owes £400,000 and has £100,000 undrawn. The £880,000 test uses the amount owed. The undrawn amount contributes £40,000 to EAD. On the boundary, the connected loans report £920,000 EAD and £690,000 RWEA. One penny over, the group moves to the corporate SME sheet and £782,000.0085 RWEA. The same balances without the relationship remain retail at £690,000.0075. OF07 row 0010, c0200/c0220 on sheet 0008 or 0009. SA Articles 111, 122(11), 123 and 123A. |
| **12 foreign-currency facilities**. Three GBP/EUR rates (0.65, 0.80 and 1.20), partial and full draws and estimates above and below the floor. | On these inputs the GBP amount is the FX rate times the greater of the model estimate and drawn amount plus half of 40% of the undrawn commitment. At 0.80 a EUR 1,250 estimate floors to £1,088. The EUR 1,500 model estimate produces £1,200 EAD, £1,101.352564 RWEA and £240 off balance sheet. OF08.01.01.01 c0110/c0260, OF08.01.01.02 c0120, expected loss and OF09.02. IRB Articles 153(1), 158(5), 166A and 166D(3)–(5). |
| **9 export bonds**. The bank contract starts a day before, on or a day after the reference date. Each date has an ordinary, short-maturity and cancellable variant. | A £1m performance bond at 20% CCF yields £200,000 EAD. £800,000 eligible Crown cover has a zero weight. After the 8% FX haircut, up to £184,000 nominal moves from a 150% corporate weight to a 50% bank weight. Full eligible bank cover gives £23,200 RWEA, shortened maturity gives £44,228.571429 and unavailable coverage gives £60,000. OF07 exposure and RWEA, provider flows and OF09.01. SA Articles 111, 114, 120 and 122 and CRM Articles 213, 215, 224, 233, 235, 237 and 239. |
| **4 multicurrency revolvers**. Shared draws and sublimits, with a letter of credit inside or outside the common limit, under SA and F-IRB. | Counting the LC once gives £520,000 EAD when linked to the facility and £550,000 when separately committed. SA RWEA is £390,000 and £412,500 respectively. F-IRB RWEA is £649,124.295117 and £688,233.658114. OF07, OF08 and OF09 tie back to the per-borrower legs. SA Articles 111 and 122 and IRB Articles 153, 158, 161, 162 and 166C. |

The base conformance suite exercised a further 253 passing tests and seven known expected failures. Its product cases include common-control mergers at successive dates, a capped portfolio guarantee, overlapping and first-loss claims, a syndicated borrowing base, purchased receivables with dilution risk, and nested limits. The filing refusal in PR #597 was separately tested through the export entry point. The CSV contains 33 monetary comparisons and excludes knowingly unallocatable transactions. [Existing product case evidence](../pra001-complex-products-evidence.md)

## Filing validation

The replay validates the actual canonical facts against the packaged Banking Taxonomy 4.1.1 PRA001 rules. It records passing, failing and unevaluated counts for each case. VAL004 identifies templates for which these credit-only portfolios provide no facts. The native validator kept all 19 standardised books at INCOMPLETE. Six retail-only books retain the ECAI warning. For the other 13 standardised books no numeric rule warning remains.

| Finding | Cases | Interpretation |
| --- | ---: | --- |
| boe_b1041 (error) | 12 | Requires a slotting row on the A-IRB-only examples. The repository's PI-06 records the disagreement with the reporting population. |
| boe_b0742 and boe_b0793 (errors) | 2 each | The F-IRB books hit the rule that adds weighted-average maturities (PI-07) and the published output-floor formula involving OF-ADJ (PI-25). |
| boe_b0703 (warning) | 6 | Annex II pp. 86–87 cite Article 112(1)(a–d, f, g, l, o, q). The published equation tests equality on the retail sheet as well. Determine the firm's reporting treatment of that scope. General c0240 and incomplete assessment attribution remain open under P2.1. |
| v09779_m (warning) | 14 | The movement bridge requires opening and movement data absent from these standalone IRB snapshots. |
| boe_b0383 (warning) | 11 | Compares the output-floor indicator with monetary values at the stated fact precision. On the £1,200 A-IRB example the native result changed from FAIL at the default thousand-pound precision to PASS at penny precision with the same economic amounts. |
| boe_b0355 and boe_b0908 (warnings) | 6 and 2 | The first applies a subset comparison to average maturity (PI-32). The second compares RWEA against exposure value where weights may exceed 100% (PI-27). |

A separate scale check increased the EUR 2,000 line, draw and model estimate by a factor of 1,000, keeping the FX rate, obligor, PD and LGD fixed. The calculated £1,200,000 EAD, £1,101,352.56 RWEA and £5,400 expected loss reconciled across OF08 and OF09. At the standard thousand-pound fact precision boe_b0383 passed. The slotting-row and average-maturity rules still failed. This sensitivity sits outside the 33-row CSV.

The PI references are the repository's documented interpretations. Arelle 2.47.5 independently read the actual XBRL and the Bank's taxonomy ZIP. On the export bond, boe_b0703 moved from **15 satisfied / 7 unsatisfied** to **22 satisfied / 0 unsatisfied**. On the corrected bond, 140 rules held, 196 did not fire and 1,105 concerned unfiled templates. Arelle and the native engine agreed on all 1,441 statuses. On representative A-IRB and F-IRB instances, both engines also agreed on the failing outcomes of the six selected IRB rules above. These tests were local. No return was submitted to the Bank. [Publisher issue evidence](../../rwa-filer/publisher-issues.md)

## Inputs still needed for a filing decision

- **Shared or nested A-IRB model estimates.** P2.117 and P2.118 cover outstanding attribution to multiple borrowers, loans or currencies. A bank-approved allocation must preserve the whole estimate and identify the borrower and grade on each leg. The diagnostic £2,700 ledger is evidence of the defect. It cannot support a geographical allocation or a filing.
- **Incomplete OF07 assessment evidence.** The calculator still needs evidence to attribute a sovereign-derived assessment, a provider without a clear rating or simple-method collateral. It leaves the split empty on books whose determinants it cannot fully allocate. A mixed portfolio needs the gaps resolved before relying on its Total.
- **Institution-wide data.** The simulation inputs cover credit products. The population for a live return also depends on the firm's permissions, other risks and reporting perimeter, approved relationships, enforceability, guarantee terms, model inputs and prior-period figures. Those firm-specific facts were outside the synthetic review.

## Verification of the combined changes

- The post-fix conformance suite passed 267 cases and retained seven known expected failures. All 20 supervisory-register checks passed. The OF07 template census moved c0230 and c0235 from empty to live, and the filing-mapping census gained 38 distinct reported cells.
- The calculator suite, including stress and scale cases, reported 25,963 passed, 402 skipped, 13 expected failures and three wheel-install probe failures. All three probes attempted to create a temporary file in a read-only uv cache. The same error reproduced on base code. With a writable `UV_CACHE_DIR`, all 14 tests in the wheel-install module passed. The independent clean-install gate also installed both distribution wheels. A later unconstrained PyPI resolution selected FastAPI 0.165.1 with opentelemetry-api 1.46.0. On both the base and the reviewed code, the calculator UI landing page then failed inside FastAPI telemetry on a get_logger call. With the same FastAPI and opentelemetry-api 1.45.3, both wheels passed the full check, including the UI landing page and static asset. The regulatory PRs leave the dependency manifests and lockfile untouched.
- The filing-package suite passed 2,549 tests with 30 skipped. Both packages passed lint, formatting and type checks. A final run from the combined checkout reproduced `results.csv` byte for byte. GitHub CI passed on all four fix PRs. The independent referee differential workflow also passed on PR #598.

## Sources and reproduction

The PS1/26 final instrument supplies the prudential treatment. Annex II specifies the amounts, exposure classes, sheet placement and dimensions. The taxonomy fixes the permissible coordinates and the encoded validation formula. The review used Annex II sections 3.2–3.4 for OF07–OF09 and the release effective for the 2027 test dates. [PRA final policy and instrument](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf) · [Annex II reporting instructions](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf) · [Banking Taxonomy 4.1.1](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/boe-banking-v411.zip)

From a checkout containing PRs #595, #596, #597 and #598, run the replay from this review against the same revision. The base was `a712d815b4a6d912ec30327856f7773b6ce26a97`. The test oracles derive the expected figures from the synthetic contracts and statutory parameters. EAD agreed exactly in all 33 comparisons. The largest absolute RWEA difference was £0.0000675988, below one penny. The CSV preserves sub-penny precision so boundary behaviour can be reproduced.

```sh
uv sync --frozen
uv run python tests/fixtures/generate_all.py
uv run pytest tests/conformance
PYTHONPATH=.:src:packages/rwa-filer/src uv run python docs/development/pra001-review-2026-12-04/replay.py /tmp/pra001-review.csv
```

To repeat the independent bond check, give the referee the downloaded Bank ZIP and an interpreter with `arelle-release==2.47.5` installed. The command reads the bundled synthetic instance locally.

```sh
uv run rwa-filer referee docs/development/pra001-review-2026-12-04/export-bond.xbrl \
  --taxonomy-package /path/to/boe-banking-v411.zip \
  --arelle-python /path/to/arelle-venv/bin/python --jobs 1
```

The Annex II PDF used here has SHA-256 `ecadecbbe77c2ff1714d6128b847a8c4d200081afda57f2d0fa4cac4ea0c01ce`. The Banking Taxonomy ZIP has SHA-256 `b414cf871ad2986f83fdf7495655bab88de38679e8ff6eced61f1033cdac41d0`.
