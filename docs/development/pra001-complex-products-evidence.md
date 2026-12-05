# Product-led evidence for complex PRA001 exposures

Use actual products and facility agreements to choose combinations that occur
in lending. Use the effective PRA rules to decide the expected treatment.
The examples below are synthetic, not reconstructions of the named deals and
not a statement that any particular guarantee or exposure is eligible.

[100 additional scenarios with cell-level comparisons and filing validation](pra001-100-scenarios/README.md)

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

## Additional product coverage

`tests/conformance/test_pra001_complex_portfolios.py` extends the evidence:

- **Lending-group merger:** £440k UK and £460k French SME loans are independently
  retail at the first reference date. After closing, an approved relationship
  snapshot places them under one transitive parent. The unchanged £900k is
  above the £880k threshold, so the class moves to corporate SME and RWEA
  moves from £675k to £765k. OF07 checks the classification and OF09 checks
  that the UK and French exposures stay in their own countries. Re-running the
  first snapshot gives its original outcome. The input has no effective-date
  fields: an upstream process must select the correct snapshot and determine
  control or economic dependence. A commercial cross-guarantee alone is not
  treated as automatic proof of connectedness here.
- **Capped portfolio guarantee:** one £400k bank undertaking covers two loans
  totalling £1.1m. The synthetic contract splits equal claims pro rata, so each
  takes £200k, not £400k. EAD remains £1.1m and RWEA is £820k across the
  borrower and guarantor countries. A retained first-loss variant gets no
  ordinary Article 235 substitution and reports CRM027; it does not test the
  separate securitisation capital framework. Two additional cases swap
  which guarantee is recognised for the £200k overlap using approved
  disjoint allocations. RWEA changes from £380k to £320k with the same
  £800k total protected exposure; OF07/OF09 pin provider attribution.
  The input contract does not identify an overlapping loss slice or claim priority across independent
  undertakings. Do not treat additive rows as legal evidence that claims are
  disjoint; supply approved allocations before calculating them.
- **Syndicated borrowing-base revolver:** the reporting lender owns 25% of an
  £8m line with £3m funded and a £1m non-credit-substitute standby LC. After
  booked use, its £1m unused commitment at 40% plus the LC share at 20%
  and its £750k drawn amount give £1.2m EAD. A separately established
  contractual reduction of the effective syndicate commitment to £6m brings
  the lender's EAD to £1m. OF07 and OF09 agree. The facility input is the
  approved regulatory amount for that lender, not the entire syndicated
  line or a raw operational borrowing-base calculation. No general inference
  about which covenants reduce regulatory commitments is made.

Commercial examples include a
[filed borrowing-base revolver defining eligibility and reserves](https://www.sec.gov/Archives/edgar/data/1530979/000162828026023738/honestco2026revolverex101.htm)
and a [filed agreement with separate aggregate and lender LC ceilings](https://www.sec.gov/Archives/edgar/data/916863/000091686310000121/form8k.pdf#page=34).
These explain the product mechanics, not their prudential classification.

### A-IRB modelled facility EAD

`tests/conformance/test_pra001_complex_airb_facilities.py` separately works
a shared multicurrency facility with no whole-facility own estimate, a
directly estimated flat commitment, and fully drawn controls. Article
166D(4) and (5)(c) now reach the drawn loan for the tested single-loan,
same-obligor reporting-currency root. A £2,000 drawing with a £2,500
estimate reports £2,500 in OF08 and OF09, with no synthetic off-balance
leg. Estimates below the drawn floor cannot reduce EAD.

A nested umbrella with £1,200 drawn and a single £1,500 direct estimate
must not apply that estimate to three residual and sublimit legs. Doing
so produces £5,700 total and £4,500 off-balance EAD, instead of £1,500 and
£300. The precise known gap is tracked as P2.117 for one and multiple
obligors. The public calculation is unsuccessful (CRM035) and PRA001
filing is refused even with overrides. The internal ledger is retained
for diagnosis, not as filing evidence. The portfolio total is not
permission to invent a borrower, geography or LGD split. More complex fully drawn attribution is tracked
separately as P2.118.

A flat limit shared by GB and FR borrowers has the same attribution problem
when FR has drawn £1,200 and the root supplies one £1,500 estimate. The
calculator previously allowed £2,700 through. The public calculation now
flags CRM035 before export. With no own estimate the same £2,000 line
reports £1,520 EAD in OF08 and OF09 (£1,200 drawn plus 40% of £800).

## Remaining combinations

These are deliberately not counted as coverage:

1. **A-IRB estimate attribution for nested and shared facilities:** require
   an approved model-to-obligor and exposure attribution, including
   currency, separately estimated legs and fully drawn facilities with
   multiple exposures. The simple fully drawn case above is now covered.
2. **Overlapping guarantees and independent claims:** specify approved
   claim slices, priority or mutually exclusive rights across contracts.
   Pro-rata sharing of one cap is covered above; priority across contracts
   and securitisation capital for first-loss structures are not.
3. **Ancillary availability:** expiry and cancellability in combination with
   borrower-specific and pooled capacity. The merger example only consumes
   approved relationship snapshots; it does not establish the rules for
   constructing or dating those relationships.
4. **Competing security and borrowing-base derivation:** invoice/stock
   eligibility, concentration limits, reserves, dilution, overadvances
   and cross-lender security ranking are not derived. The covered cases
   start with the contractual regulatory limit already established.
5. **Acquired and layered risk participations:** distinguish booked funded
   and unfunded positions, risk-transfer eligibility and FX at different
   valuation dates. Only a stated lender share of a revolver and its LC is
   tested above.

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
- **Shared third-party bank deposit:** one £400k item pledged against two
  £1m loans gives £1.72m RWA when the lender supplies documented £250k and
  £150k portions with separate references. Repeating the full £400k under
  one reference used to give £1.44m. The ambiguous deposit now receives no
  benefit, so the diagnostic RWA is £2m; CRM034 prevents PRA001 export even
  with overrides. The valid split writes an XBRL package with OF07 corporate
  RWEA of £1.72m. Optional collateral links still do not allocate a
  third-party deposit (CRM032). This checks the reference/portion contract,
  not whether two different references encode the same physical deposit.
- **Purchased receivables:** credit and dilution get separate PD/LGD,
  RWEA and expected-loss calculations. The portfolio contains £450k
  of purchased credit, £100k of separately priced dilution and a £300k
  ordinary-loan control. **P2.116:** OF 08.01 z0012 r0180 c0110 reports
  £100k, r0070 and OF08.02 report £750k, and the £850k total and £450k
  r0175 memo remain unchanged. Also check the separately calculated RWEA
  and expected loss and the published grade tie-outs.

The [4 December 2026 simulation review](pra001-review-2026-12-04/README.md) records four fixes, 33 independent EAD and RWEA comparisons, the underlying taxonomy cells, reproduced validation findings and outstanding filing questions.
