# Product-led evidence for complex PRA001 exposures

Use actual products and facility agreements to choose combinations that occur
in lending. Use the effective PRA rules to decide the expected treatment.
The examples below are synthetic, not reconstructions of the named deals and
not a statement that any particular guarantee or exposure is eligible.

## Why these cases

| Product structure | What it can break | Test design |
| --- | --- | --- |
| Multicurrency group revolver with cash, swingline, guarantees or LCs under overlapping sublimits | Nested limits counted as new commitments, an issued LC consuming headroom twice or not at all, currency conversion at different points, shared headroom assigned to the wrong entity | Compare the agreement's usable common limit, issued items and cash draws at one rate set; independently calculate residual commitments by conversion factor. Assert source legs, OF 07/08 totals and the country allocation. |
| Export performance bond with partial bank protection | Treating an issued performance bond as an undrawn revolver, replacing the whole obligor, wrong exchange or maturity adjustment, overlap between guarantors | Keep the bond CCF separate from the protection terms. Work each provider's eligible coverage and retained amount independently; assert same-currency control, FX adjustment, provider in/outflows, and an ineligible-provider control. |
| Multiple legal borrowers in one lending group | Applying a regulatory limit per borrower instead of per connected group, using shared undrawn limits where the rule asks for amount owed, or altering an unconnected borrower | Hold individual balances fixed while changing control; test the statutory boundary, then assert credit conversion and reporting independently of the classification basis. |
| Purchased invoices with separate debtor protection or retained seller obligations | Assuming financing structure from the product label, confusing debtor non-payment with discounts/credits that reduce debt, using debtor PD for dilution, dropping or double-counting the dilution amount in OF 08 | Declare the purchase/subtype and separate dilution EL as input facts. Include an ordinary loan as a control. Independently price the two risks and check OF 08.01 memo, grade, dilution and grand total. |

Commercial sources used for scenario selection:

- [Filed multicurrency revolving credit agreement, sections 1.1 and 2.10](https://www.sec.gov/Archives/edgar/data/769520/000110465926122729/tm2628847d1_ex10-1.htm):
  common commitments, LC limits and separate borrower/issuer sublimits.
  [Filed UK-form multicurrency facility, clause 7](https://www.sec.gov/Archives/edgar/data/2099039/000119312526151439/d19735dex41.htm)
  provides a separate example of ancillary commitments with guarantees,
  bonds and letters of credit.
- [UK Export Finance General Export Facility](https://www.ukexportfinance.gov.uk/products-and-services/general-export-facility/)
  and [Bond Support Scheme](https://www.ukexportfinance.gov.uk/products-and-services/bond-support-scheme/):
  partial guarantees can support trade loans, bond lines or letter-of-credit
  lines. The scheme's headline percentage is not a decision on regulatory
  eligibility, maturity, the protected amount or the treatment of a second
  guarantor.
- [Filed group revolver with aggregate and borrower sublimits](https://www.sec.gov/Archives/edgar/data/100826/000119312514440217/d833967dex101.htm).
  A contractual headroom calculation is not the same as a classification
  test using amount owed. PRA [PS9/24 paragraphs 2.183 and 3.45](https://www.bankofengland.co.uk/prudential-regulation/publication/2024/september/implementation-of-the-basel-3-1-standards-near-final-policy-statement-part-2)
  explains why the UK kept undrawn amounts out of the retail eligibility
  criterion; use the final Articles 123/123A for the expected verdict.
  [SS3/25](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/supervisory-statement/2025/ss325-july-2025.pdf)
  gives control and economic dependence examples for large exposures, not
  independent permission to use a large-exposures threshold for credit RWA.
- [Lloyds Bank invoice finance](https://www.lloydsbank.com/business/invoice-finance.html),
  [Lloyds debtor protection](https://www.lloydsbank.com/business/invoice-finance/debtor-protection.html)
  and [HSBC receivables credit protection](https://www.business.hsbc.uk/-/media/media/uk/pdfs/products/credit-protection-service.pdf)
  show why financing, recourse and debtor protection must be distinct input
  facts.

Rule and filing sources: [effective PRA Basel 3.1 instrument](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf)
and [PRA001 Annex II](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf).
The [OF 07–09 review perimeter](pra001-of07-of08-of09-evidence.md) remains the
table denominator.

## Next combinations to test

These are deliberately not counted as coverage:

1. **A-IRB shared and fully drawn facility EAD:** whole-facility estimate
   versus drawn plus converted headroom, multiple obligors, and FX. Do not
   apply the simple single-obligor allocation to a different contract grain.
2. **Guarantee priority and portfolio claims:** capped overlapping claims,
   pari passu versus first-loss allocation, multi-beneficiary limits, and
   the difference between commercial guarantees and securitisation
   tranching. Test positive coverage and ineligible protection separately.
3. **Dynamic groups and ancillary availability:** cross-guarantees versus
   common control versus economic dependence; a group merger mid-period,
   borrower-specific versus pooled availability, and expired, uncommitted
   or cancellable lines. Use signed group and product facts as inputs.
4. **Borrowing bases and competing security:** invoice/stock eligibility,
   concentration limits, reserves, dilution, letters of credit and
   authorised overadvances; collateral shared across separate lenders,
   priority, prior charges and enforcement. Distinguish contractual limit
   and eligible CRM from a bank's operational draw-control calculation.
5. **Syndicated and acquired exposures:** lender share versus borrower
   aggregate, funded/unfunded risk participations, credit protection and FX
   over different valuation dates. Do not make the entire syndicate the
   reporting institution's own exposure.

## Executable evidence

The suites in `tests/conformance/test_pra001_complex_*.py` use the real
calculator entry point with synthetic source tables. Monetary oracles are
hand-worked from fixture inputs and policy, not from output totals.

- **Nested/common revolver:** £1m of aggregate limit despite £1.25m of
  overlapping borrower sublimits. Two drawings and an issued standby LC
  leave £550k of headroom under the linked case, with £520k total EAD.
  The otherwise identical separately booked LC keeps its own exposure but
  does not consume this facility's limit; total EAD becomes £550k. Both SA
  and F-IRB have ledger and filing assertions. The overlap allocation
  order is an explicit input assumption, not a clause inferred from the
  published agreement.
- **Two-provider export bond:** £1m issued bond, with an eligible 80%
  Crown guarantee and a distinct bank guarantee over the other share.
  The three cases vary currency, maturity alignment and cancelability
  while holding the bond's EAD at £200k. OF 07 and OF 09 assert the
  independently worked retained exposure and reported RWEA.
- **Connected SMEs:** at £880,000 owed the eligible example remains
  retail; one penny higher the connected case becomes corporate SME.
  Removing the group relationship restores retail treatment on the
  same balances. The undrawn £100k does not count towards amount owed,
  but still contributes £40k EAD.
- **Purchased receivables:** credit and dilution get separate PD/LGD,
  RWEA and expected-loss calculations. The portfolio contains £450k
  of purchased credit, £100k of separately priced dilution and a £300k
  ordinary-loan control. **Open P2.116:** OF 08.01 z0012 r0180 c0110 is
  missing and r0070 c0110 says £850k instead of £750k. The £850k total
  and £450k r0175 memo are correct. The strict expected failure matches
  only the reproduced omission together with the inflated grade total;
  it is not counted as coverage passing.
