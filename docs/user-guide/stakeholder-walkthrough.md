# Stakeholder walkthrough

Use this 15-minute walkthrough to show a bank, independent reviewer or supervisor what the calculator has demonstrated and what still needs checking. The example uses synthetic data, UK Basel 3.1, a reference date of **31 March 2027**, PRA001 taxonomy **4.1.1** and [calculator revision `290856a6`](https://github.com/OpenAfterHours/rwa_calculator/commit/290856a6084f4caf5371cca624b48e63222f3268). This is evidence for the stated cases, not approval to file a bank’s return.

## 1. Set the scope (2 minutes)

The calculator turns exposures and contract terms into exposure at default (EAD) and risk-weighted assets (RWA), then maps them to reporting cells. The [assurance guide](rwa-assurance.md) shows which regulatory treatments were tested and which still need evidence. A bank still needs to establish which entities and exposures are in scope, confirm its model permissions and legal agreements, and supply the other inputs for a complete return.

## 2. Trace one number (5 minutes)

Open the [worked FX example](rwa-assurance.md#trace-a-ccr-result-from-contract-to-return). The loan and two FX forwards are the same in both cases; only the legal netting arrangement changes.

| Case | Netting treatment | Expected total EAD and RWA |
| --- | --- | ---: |
| LIF-093 | Both forwards in one enforceable netting set | £170,000.00 each |
| LIF-098 | Forwards in separate netting sets | £267,606.58 each |

Ask: **Why does the same pair of trades produce a different result?** In one set the opposite notionals offset. In separate sets, replacement cost and potential future exposure are calculated for each set without offsetting across the two. For LIF-098, follow £267,606.58 of RWA into OF07.00.01.01, sheet 0001, row 0010, column 0220, and find it in the [readback from the exported XBRL](../development/pra001-commercial-lifecycle/instance-cells.csv). The worked example gives the arithmetic and the PRA references.

## 3. Explain what can still block filing (5 minutes)

In the [100-portfolio replay](../development/pra001-commercial-lifecycle/README.md#filing-status-and-existing-findings), all 640 selected amount checks matched. **85 standardised returns were incomplete** because the synthetic inputs did not define the whole reporting group or its template decisions. **15 IRB returns were blocked** by published formula assertions even though their tested amounts matched. Those are different findings.

| Rule | Difference documented in taxonomy 4.1.1 | Filing impact in the replay |
| --- | --- | --- |
| [b0742](../rwa-filer/publisher-issues.md#pi-07) | The OF08 formula sums average maturity and obligor counts across conversion-factor buckets. Maturity is an average; an obligor can appear in more than one bucket. | Blocked the five Foundation IRB cases, alongside b0793. |
| [b0793](../rwa-filer/publisher-issues.md#pi-25) | The OF02 formula applies the output-floor multiplier to both standardised TREA and the adjustment. The cited instructions apply the multiplier before adding the adjustment. | Blocked all 15 IRB cases. |
| [b1041](../rwa-filer/publisher-issues.md#pi-06) | The OF08 formula requires a slotting row even in the tested portfolios with no slotting exposures. | Blocked the ten Advanced IRB cases, alongside b0793. |

For the meeting, open **LIF-069**: the independently expected revolving commitment and EAD matched the exported amounts, yet Arelle reproduced failures for b0742 and b0793. Arelle also reproduced both blocking rules on **LIF-075**, an Advanced IRB case. See the [independent assertion results](../development/pra001-commercial-lifecycle/referee.csv). The linked findings document discrepancies in the tested publication, not regulator-confirmed corrections or waivers. Check the [Bank of England’s current taxonomy updates and validation deny list](https://www.bankofengland.co.uk/prudential-regulation/regulatory-reporting/regulatory-reporting-banking-sector/banks-building-societies-and-investment-firms) before any live filing. Do not alter correct figures or suppress a blocker just to make the test pass.

## 4. Hand the evidence to the reviewer (3 minutes)

- [Reproduce the worked cases and inspect the filing status](rwa-assurance.md#reproduce-the-evidence). Record the calculator revision, taxonomy version and generated instance hash. For a filing handoff, [check the package belongs to the successful current build and its format fits the intended reporting route](../rwa-filer/reference.md#sign-off).
- [Pick a case to challenge](rwa-assurance.md#choose-a-treatment-to-challenge). Agree the expected result before running it.
- [See what a bank would need to supply](../data-model/reporting-evidence.md), including its reporting scope, template applicability and other risk contributions. Agree what must be evidenced before moving from a synthetic demonstration to a complete return.
