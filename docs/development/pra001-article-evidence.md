# PRA001 article-level evidence

This is a test of the **calculation and filing mapping**, not a claim that the
whole PRA001 return, a real firm's inputs, or its regulatory interpretations
are compliant. Keep this layer separate from gateway validations, golden
regressions and cell re-derivations that start from the calculator's ledger.

## Baseline and review inventory

- UK Basel 3.1, effective 1 January 2027, PRA Rulebook instrument PRA2026/1:
  [PS1/26 Appendix 1](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf),
  Annex D, Credit Risk: Standardised Approach (CRR) Part.
  Check same-day and later-effective amendments when expanding the suite; the
  [July credit-risk instrument PRA2026/24](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/july/liaf0226app9.pdf)
  amends Articles 120, 121 and 151, not the two articles exercised here.
  [PRA2026/36, Annex A, p. 2](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/december/liaf0326app1.pdf#page=2),
  also effective 1 January 2027, removes the Liquidity (CRR) Articles 428s and
  428ra cross-reference from Article 111(1), Table A1 row (6). The row's listed
  items and 20% credit conversion factor remain unchanged. The 20% cases below
  therefore retain the same expected amounts.
- [PRA001 Annex II reporting instructions](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf),
  §3.2 and especially the specific positions in §3.2.5.
- [Banking Taxonomy v4.1.1](https://www.bankofengland.co.uk/prudential-regulation/regulatory-reporting/regulatory-reporting-banking-sector).
  The [Annex II citation inventory](pra001-annex-citation-inventory.md)
  keeps every published table variant visible, including tables with no
  identified calculator feed. It is a list of review leads, not a coverage
  percentage or a substitute for the applicable rules.

For review, record the rulebook **Part**, article, paragraph or table row and
effective date; the Annex II section and taxonomy coordinates; the source
table, field, units and attestation or permission; one independently worked
expected result; and a stable test ID. Check both the calculator result and
the canonical fact, asserting that the addressed fact actually exists. Add
negative controls and boundaries when a case could otherwise agree by
coincidence. Keep expected values independent of the production rulepack and
reporting code.
Here “filed fact” means the canonical taxonomy coordinate immediately before
XBRL serialization; this suite does not submit a return or rerun Arelle.

## Evidence implemented

All cases use synthetic data as at 31 March 2027, a performing SA corporate,
GBP and no unrelated mitigants. Facts below are from **OF07.00.01.01 z0008**
(corporates), not the all-corporates-and-other-classes total.

| Rule | Input tables and case | Independent expectation | Filed evidence |
| --- | --- | --- | --- |
| 111(1)(a) | `loans.drawn_amount`, `loans.interest`, and `provisions` linked to the loan | £1,000 + £20 − £120 specific credit risk adjustment = £900 | r0070 c0010 = £1,020; c0200 = £900 |
| 111(1)(b), Table A1 | `contingents.nominal_amount`, `obs_product` or `risk_type`, and `is_obs_commitment` | £2,500 at 100%, 50%, 40%, 20%, and 10% gives £2,500, £1,250, £1,000, £500, and £250. Representative items exercise both the product-derived and input-bucket paths. | r0080 c0010 = £2,500; exactly one populated CCF bucket; c0200 = converted exposure |
| 111(1)(b)(i), OBS SCRA | `provisions` linked to the same contingent as the £2,500 performance bond | (£2,500 − £125) × 20% = £475; the pre-conversion basis is £2,375 | r0080 c0150 and c0170 = £2,375; c0200 = £475 after the P2.115 fix |
| 111(3) and CRM 223, FCCM cash | GBP cash collateral of £500 linked to the performing contingent, with and without £125 SCRA | (£2,500 − £500) × 20% = £400; with SCRA (£2,500 − £125 − £500) × 20% = £375 | r0080 c0150 and c0170 are £2,000 or £1,875; c0200 reconciles |
| 111(1)(c) | `contingents.underlying_risk_type`, holding the other commitment facts constant | min(40%, 20%) × £2,500 = £500; min(40%, 100%) × £2,500 = £1,000 | r0080 c0170 or c0171; c0200 |
| 122(2), Table 6; 122(5) | `ratings.cqs` on a nominated external long-term assessment, or no assessment and no paragraph 6 permission | £900 × 20%, 50%, 75%, 100%, 150%, 150% for CQS 1–6; £900 × 100% without a rating | r0070 c0220 equals pre-floor RWEA |

### Fixed P2.115: the pre-conversion CCF bucket must not use gross nominal

Before the fix, the independently worked £2,375 pre-conversion amount
appeared correctly in c0150 but the 20% bucket c0170 showed £2,500.
Both funded cases failed on the same cell: before the FCCM change it
carried £2,500 or £2,375 instead of £2,000 or £1,875. The regression now
requires a real numeric fact at the exact coordinates, equality to the
independently worked adjusted amount, no duplicate bucket, and correct EAD.

The engine exposure value and original exposure c0010 were correct and are
unchanged. This is a fix to OF 07.00's breakdown, not evidence that a
particular firm's filed return contained the defect.

## What is not yet demonstrated

- **Article 111:** additional valuation adjustments and own-funds reductions
  under (1)(a); the remaining product subtypes and the UK residential
  commitment carve-outs in Table A1; SFTs/long settlements in (1A) and (2A),
  derivatives in (2), and funded protection in (3) beyond the same-currency FCCM cash cases. The tests that supply an
  input bucket do not establish that the bank assigns that bucket correctly.
- **Article 122:** short-term ratings, due-diligence uplift, permissions and
  unrated exceptions. The test starts from CQS, not a raw rating-to-CQS lookup.
- **Rest of PRA001:** trace the inventory to paragraph-level obligations
  and signed applicability. Start with the rest of OF07 and related OF09,
  then the IRB and slotting feeds, CCR/SFT/CVA, securitisation, and OF02
  roll-up/output floor. Where a figure comes from another system, require
  separately verified source evidence and test the interface and roll-up.
  An unreviewed table or externally produced input is not a pass and is
  not automatically out of scope.

Run the suite and show exception details:

```sh
uv run pytest -o addopts= -q -rx tests/conformance/test_pra001_*.py
```

For a third-party review, record the commit, rules and taxonomy releases,
fixture and test ID, expected and actual amounts, result, and any signed
scope decision. Treat an expected failure as a finding, not a pass.
