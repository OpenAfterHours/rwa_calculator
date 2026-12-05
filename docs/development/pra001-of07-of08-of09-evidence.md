# PRA001 review perimeter: OF 07, OF 08 and OF 09

This inventory is specific to Banking Taxonomy v4.1.1 and to the public
calculator. It records test scope, not a firm's applicability decision or
sign-off. An evidence link demonstrates only the cases it asserts. The
[Annex II reference inventory](pra001-annex-citation-inventory.md) also lists
the rest of PRA001; [article-level evidence](pra001-article-evidence.md)
explains the independent calculation and canonical-fact method.

| Published table | Review surface | Evidence and limitations |
| --- | --- | --- |
| `OF07.00.01.01` | Standardised credit risk | New Article 111/122 source-to-fact suite and OF 07 institution/default cases. Still distinguish classification inputs from firm attestations; extend coverage by exposure class and CRM path. |
| `OF07.00.01.02` | Counterparty credit risk of-which | Existing CCR/SFT reporting tests cover selected examples; not a new independent exposure-method and sheet sign-off. |
| `OF07.00.01.03` | Exposures in default memorandum | Existing `test_of07_default_memorandum_rows.py`; performing/default routing and SCRA boundary tested in the new OF 07 cases, not every memorandum cell. |
| `OF07.00.01.04` | Equity transition memorandum | Existing `test_of07_equity_transitional_rows.py`; no new review of every date/risk-weight limb. |
| `OF07.00.01.05` | FX-mismatched retail and real estate memorandum | Published layout is held by `test_of07_published_cells.py`. Independent input and multiplier-to-fact evidence remains to be added. |
| `OF08.01.01.01` | IRB by exposure class and approach | New F-IRB supervisory CCF, A-IRB own CCF/direct EAD and corporate Article 153 RWEA/EL evidence. Direct corporate and retail purchased credit now appears in memo r0175 without increasing the grade/pool or parent totals; Dilution risk is reported separately in r0180 and excluded from OF08.02 grades; split-credit/dilution CRM inflows and the published grade tie-outs are tested. Wider cross-class protection combinations remain to be reviewed. The direct-EAD correction is limited to flat A-IRB facilities with one obligor, unshared headroom whose monetary inputs can be translated into the reporting currency. A fully drawn single loan sharing the currency and borrower of its facility is also tested in GBP and EUR. Nested/shared whole estimates (P2.117) and more complex fully drawn attribution (P2.118) are not treated as supported. |
| `OF08.01.01.02` | CCR and off-balance of-which | Existing conversion rows and decomposition tests. Review CCR origin/crossing legs and own-estimate classification separately. |
| `OF08.02.01.01` | IRB by obligor grade or pool | New grade-level PD, EAD, RWEA and EL checks start from actual rating grades; existing cell rederivation tests also cover the grade-vs-PD-band distinction. |
| `OF08.03.01.01` | IRB by PD ranges | New test for the implied CCF on directly estimated off-balance EAD: 20% and 51% in the worked cases, not the 40% supervisory default. Separately test every published PD boundary and the protected/mixed-leg basis. |
| `C08.04.01.01` | IRB RWEA movement (Annex II OF 08.04) | Requires prior and current positions and reconciled movement reasons. A single-date portfolio cannot demonstrate it. |
| `OF08.05.00.01` | IRB PD back-testing | Requires historical PD and subsequent defaults, not today's exposure ledger. Verify data completeness, observation windows and missing data separately. |
| `OF08.05.01.01` | External-rating back-testing ranges | Requires applicable permission and a history with a correctly defined rating-scale mapping. Dependency on external data is not a pass. |
| `OF08.05.01.02` | External-rating back-testing agencies | Requires agency-specific historical assessments and applicable permission; verify the open rows and dimensions independently. |
| `OF08.06.01.01` | Specialised-lending slotting | Existing `test_of08_06_slotting_maturity_rows.py`; independently validate the grade and maturity inputs and all applicable regulatory treatments separately. |
| `OF08.07.01.01` | Scope of IRB and SA | Requires firm permission, rollout and permanent partial use evidence. A synthetic route is not proof of organisational scope. |
| `OF09.01.01.01` | SA geography | New cross-country tests separately work original obligor geography, post-CRM geography, EAD and RWEA. Complete remaining class, CRM and jurisdictional exceptions before sign-off. |
| `OF09.02.01.01` | IRB geography | New multi-country F-IRB and slotting calculations and OF 08 tie-back. Purchased-receivable cells r0049/r0105 now have corporate/retail controls and a no-double-count assertion. Remaining examples include IRB CCR and wider A-IRB geography. |
| `C09.04.01.01` | Countercyclical buffer by country | No calculator filing binding for this table on the reviewed branch. If applicable, identify the approved source for the buffer inputs and add separate interface/evidence checks. OF 09.01/02 are not substitutes. |

Use the [effective PRA rules](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/january/implementation-of-the-basel-3-1-final-rules-policy-statement)
and [PRA Annex II reporting guidance](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf).
For rated and unrated institution treatment, also check
[PRA2026/24](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/july/liaf0226app9.pdf).

## Verification boundaries

The new regression cases were observed failing before the relevant fixes:
OF 07's adjusted conversion bucket and institution month-end cutoffs;
OF 08's direct EAD allocation, implied conversion factor and purchased-credit
memo; and OF 09's purchased-receivables rows. The geography cases also pin
which country owns amounts before and after CRM, without treating a total
tie as proof that the country allocation is right.

The simple facility reconciliation uses lazy group operations. A local
preliminary stress comparison (43,335 output rows, mostly with no modelled
EAD) showed approximately 6.7 s before and 7.2 s after; the checked EAD, RWA
and SA-equivalent values were unchanged. This is not a production benchmark.
The added work is a performance follow-up before expanding the treatment to
complex facility hierarchies. Purchased-receivable evidence covers credit
legs, not a decision on the OF 09.02 treatment of dilution risk.
