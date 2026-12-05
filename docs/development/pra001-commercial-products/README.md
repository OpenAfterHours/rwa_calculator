# Commercial product testing for PRA001

At 31 March 2027, 171 of 173 distinct synthetic portfolios matched their expected exposure at default (EAD), risk-weighted exposure amount (RWEA), and every selected reporting cell after the proposed fixes. The two differences both concern the residual value of a leased asset. Every catalogue entry has at least two scenarios. All scenarios matched for 75 of the 76 entries. The filterable index gives the regulatory basis, terms, case IDs and results for all 76 entries. The suite adds 148 new portfolios and replays 25 cases from the earlier 100.

[Download the Excel review](commercial-product-review.xlsx) · [Product index](products.csv) · [Expected and reported cells](reviewed/cells.csv) · [Full validation log](reviewed/results.csv) · [Six service comparisons](services.csv)

| Calculator revision | Portfolios matching | Cell checks matching | Evidence |
| --- | ---: | ---: | --- |
| Master at `a712d815` | 164 / 173 | 802 / 833 | [Results](master/results.csv) · [Cells](master/cells.csv) |
| Master with #595–598, #600 and #601 | 169 / 173 | 819 / 833 | [Results](six-fixes/results.csv) · [Cells](six-fixes/cells.csv) |
| With the Article 279b correction in #605 as well | **171 / 173** | **829 / 833** | [Results](reviewed/results.csv) · [Cells](reviewed/cells.csv) |

## Product coverage

The inventory uses public UK commercial-bank product ranges and the repository's earlier product inventory. It covers SME, commercial and selected corporate or wholesale offerings. Bank catalogues establish product families. Enforceable obligations, the obligor, recourse, maturity, collateral and facility terms determine the regulatory treatment of each case. No institution-specific product register or live agreements were supplied. Documentary credits have separate intake codes and many facilities share the same regulatory treatment. The catalogue counts each specified entry once and checks that each portfolio has a distinct input hash. [Market sources and regulator publications](sources.csv) · [Earlier product inventory](../../plans/product-review-2026-11-18.md)

| Tested area | Entries | Scenarios | Conditions exercised |
| --- | ---: | ---: | --- |
| Trade instruments and undertakings | 21 | 42 | Bank acceptances, avals, recourse invoice finance, goods credits, guarantees, bonds and underwriting facilities. Vary the obligor rating and a provision on the actual item. Check the Article 111 CCF bucket and converted amount. |
| Funded corporate lending | 18 | 36 | Term, acquisition and bridge lending, import/export, payables, inventory, hire purchase, dealer finance, agricultural finance and premium finance. Vary carrying value after specific credit adjustments, obligor rating or booking currency. |
| Limits and cards | 5 | 15 | Business overdraft, credit card, charge card, revolver and borrowing-base line under lightly drawn committed, mostly drawn cancellable and fully drawn terms. |
| Property and specialised lending | 7 | 15 | Owner-occupied premises, investment property, corporate buy-to-let, development, project, object and commodity finance. Exercise property cash-flow dependence, LTV, qualifying presales, project phase and provisions. |
| Asset finance | 2 | 5 | Finance lease rentals discounted at different rates and terms, and three residual values with one, 1.6 and five years remaining. |
| Cash accounts and pooling | 3 | 6 | Current and deposit balances against a loan inside and outside an eligible netting agreement. Check the signed OF07 netting adjustment. |
| Structured contracts | 10 | 29 | Syndication, connected SME groups, received portfolio protection, covered export loans, forfaiting, overlapping claims, shared facilities, A-IRB facilities, purchased receivables with dilution, and interbank trade confirmation. |
| Treasury hedging | 6 | 12 | FX forwards, options and forward-start FX swaps, interest-rate swaps, oil forwards and power swaps. Vary MtM, tenor, option direction or the balance of opposing legs. |
| Securities financing | 3 | 6 | Bank posts securities against cash, lends cash against listed equity, or lends securities against securities. Vary collateralisation and check bilateral CCR rows. |
| Agency and settlement services | 1 | 7 | Six distinct obligations against a shared fee-only control. Each of the six services has a paired comparison in the services register. |

The service control has an unrelated £90,000 loan and carries no credit obligation for the agency mandate. Adding a £420,000 aval to a documentary collection gives £510,000 EAD. A funded merchant chargeback of £155,000 gives £245,000. Best-efforts arranging carries no credit increment in the control. A binding £950,000 revolving underwriting facility adds £475,000. These comparisons begin at the bank's exposure feed. They test the reporting effect once a receivable, advance or undertaking has been identified. They cannot establish whether a payment, custody or merchant system identifies every obligation. [Service-to-scenario crosswalk](services.csv)

## Differences requiring action

| Finding | Expected and reported | PR |
| --- | --- | --- |
| Interest-rate derivatives used the ten-business-day floor on their start date. Article 279b places it on supervisory duration. | COM-106, a £1m spot swap with £45,000 positive MtM, moved from £58,720.56 to the expected £58,920.37 EAD and RWEA. The negative-MtM swap COM-105 moved from £2,617.86 to £2,740.29. The CCR-specific cells reconcile on the second OF07 table. | [#605, calculation fix](https://github.com/OpenAfterHours/rwa_calculator/pull/605) |
| Article 134(7) requires the residual value of a leased asset to be divided by the rounded remaining term, floored at one year. The term does not reach the SA calculation from a loan booking. | COM-164 passes at one year. COM-165 reports £2m against £1m expected at 1.6 years. COM-166 reports £4m against £800,000 expected at five years. The stated residual and carrying value agree in these examples. Two aggregate RWEA cells and two on-balance-sheet RWEA cells differ. | [#604, draft reproduction and open valuation decision](https://github.com/OpenAfterHours/rwa_calculator/pull/604) |
| Previously identified issues affect five other cases on master. | COM-116 loses the unrated corporate assessment breakdown. COM-120–122 lose assessment figures for overlapping guarantees. COM-128 overstates the foreign-currency A-IRB facility exposure. All five reconcile on the six-fix build. | [#595](https://github.com/OpenAfterHours/rwa_calculator/pull/595) · [#600](https://github.com/OpenAfterHours/rwa_calculator/pull/600) · [#601](https://github.com/OpenAfterHours/rwa_calculator/pull/601) |

The lease decision concerns the bank's input basis for cases where discounted carrying value and contractual residual differ. The proposed explicit-input route requires the feed to identify both the undiscounted residual and the remaining lease term. The alternative derives remaining term from maturity and applies it to the supplied carrying value. The draft pins the observed reporting defect while that decision is open. [P1.360 valuation decision](../../plans/plan-validation-2026-11-23.md#p1360)

## How the expected amounts were set

- For funded SA corporate exposures, use the carrying amount after specific credit adjustments and the legal obligor's risk weight. For stock or equipment security in ordinary SA examples, no financial-collateral benefit is asserted. Where a lease rental schedule is specified, the scenario independently discounts the payments, then supplies that carrying value to the engine. Residual value is a separate exposure.
- For issued undertakings, reduce the nominal by applicable specific provisions before applying the Article 111 factor. The 100% recourse cases assume a qualifying transaction with recourse. A commercial standby for a debt payment uses 100%. The qualifying performance standby uses 20%. Facility simulations apply conversion only to remaining legal headroom. A 10% case assumes contractual unconditional cancellability.
- The property examples assume eligible first charges and documented use or dependency. Qualifying residential development also assumes prudent underwriting and binding qualifying presales. The engine's separate optional substantial-equity-only route is outside the tested concession. Borrowing-base availability, lender share, priority of overlapping guarantees and investor mandates are supplied as contractual inputs.
- Treasury examples use an unmargined, enforceable set with a non-financial corporate and the Article 274 alpha of one. The rate-swap examples use the implementation's elapsed-calendar-day/365.25 year fraction. They isolate the placement of the Article 279b minimum. Business-day and holiday-calendar conventions require separate institution-specific reconciliation. The 12 hedges deliberately omit BA-CVA counterparty input and raise the expected CCR030. Credit EAD and RWEA are checked here. A full CVA or market-risk charge would require its own data.
- Ordinary credit rows use OF07.00.01.01. The “of which CCR” cells use OF07.00.01.02. Drawn and contingent exposures, CCR derivative sets, and securities-financing sets are checked on their respective rows. IRB books include OF08 and selected OF09 geography. Purchased receivable cases enter after the applicable dilution-capital deduction. A monetary check passes within half a penny. Fourteen specified zeroes could be omitted under the applicable sparse-cell policy. All 35,213 final facts were placed.

The formula basis and calculation inputs are available for every case. The same fixtures run on every revision. Tests address selected reporting cells for synthetic contracts. They do not cover every possible default, netting opinion, secured lending structure, hedge or bespoke customer agreement. [Calculations and inputs](products.py) · [PS1/26 and final rules](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/january/implementation-of-the-basel-3-1-final-rules-policy-statement) · [PRA reporting instructions, Annex II](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf)

## Filing validation

The native validator assessed each generated return against taxonomy 4.1.1. It marked 165 SA returns **INCOMPLETE** because the portfolios lack the firm's reporting perimeter and signed filing decisions. It marked eight IRB returns **BLOCKED**. Three A-IRB books triggered b0793 and b1041, three purchased-receivables books triggered b0793 and b1053–b1055, and two shared F-IRB books triggered b0742 and b0793. The result ledgers retain warnings and unevaluated formula counts for each portfolio. No return in this review is ready to file. [Native validation log](reviewed/results.csv) · [Published formula issue register](../../rwa-filer/publisher-issues.md)

Arelle independently evaluated the Bank's b0719 OF07 breakdown on the written instances for COM-106 (interest-rate swap) and COM-158 (reverse repo). Both agreed with the native validator on outcome and counts. Exact rule results and instance hashes are logged. [Independent XBRL checks](referee.csv) · [Bank taxonomy packages](https://www.bankofengland.co.uk/prudential-regulation/regulatory-reporting/regulatory-reporting-banking-sector/banks-building-societies-and-investment-firms)

## Reproduce

Keep the evidence checkout on this branch and select the calculator revision by its source path. The runner reuses the previous scenario suite and the repository's raw-data fixtures. From an environment with the locked calculator development dependencies, run:

```sh
EVIDENCE=/path/to/evidence/docs/development/pra001-commercial-products
CALC=/path/to/calculator-checkout
PYTHONPATH="$CALC/src:$CALC/packages/rwa-filer/src:$CALC" POLARS_MAX_THREADS=1 \
  python "$EVIDENCE/replay.py" /tmp/commercial-results
```

Master uses `a712d815`. The six-fix build is master plus the fixes listed in the previous [100-scenario report](../pra001-100-scenarios/README.md#replay-the-review). The reviewed build adds the calculator code from #605 at `4eb18614`. A second complete run reproduced both reviewed CSVs byte for byte. The duration fix passed all 888 CCR unit and acceptance tests, 69 reporting and integration checks, and both the reporting coverage and filing-mapping checks. The evidence branch extends #602 so it can use the same comparison routine. With the seven proposed calculation and reporting fixes applied, the expected exit code is 1 for the two outstanding lease comparisons. Use `--only COM-105 COM-106` to select cases and `--instances /tmp/commercial-xbrl` to write the generated XBRL. Run `python "$EVIDENCE/workbook.py"` to rebuild the product index and workbook from the committed CSVs.
