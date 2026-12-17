# Forthmere: a consolidated PRA001 demonstration

Forthmere is a fictional UK banking group: one parent, a retail bank, a commercial bank and a treasury entity. The reporting scope is the top prudential group at **31 March 2027**, in **GBP**, under Basel 3.1 and PRA001 taxonomy **4.1.1**. The contracts, model permissions, financial amounts, names and reporting decisions are invented. They do not represent a named bank's holdings or permissions. The XBRL uses a reserved test identifier scheme and is **not for submission**.

## Reproduce and inspect

From a source checkout with the locked development dependencies:

```sh
uv sync --locked
out="$(mktemp -d)/forthmere"
uv run --locked python -m tests.fixtures.forthmere "$out"
```

The command writes the source Parquet files and reporting evidence to `inputs/`, the calculated positions to `positions.csv`, and the expected and observed XBRL amounts to `instance-checks.csv`. Read `status.json` for the instance hash, normal filing decision, missing inputs, and published findings. The expected output includes **no normal submission file**, but a diagnostic XBRL under `diagnostic/`. A successful command means the demonstration checks passed, not that the filing passed. The integration tests also reject a £1 mismatch in the approved firm-wide total and detect a change to the exported floor.

## What reconciles

| External position | Applied approach | EAD | RWA |
| --- | --- | ---: | ---: |
| Owner-occupied mortgage, 50% LTV | Standardised | £240,000 | £48,000 |
| Unrated SME term loan | Standardised | £600,000 | £510,000 |
| GBP UK sovereign exposure, funded in GBP | Standardised | £1,000,000 | £0 |
| Large corporate term loan, 1% PD, 40% supervisory LGD, five-year maturity | Foundation IRB | £2,000,000 | £2,205,288.91 |
| Unsecured consumer pool, 2% PD and 40% LGD | Retail IRB | £120,000 | £61,852.21 |

The three individual books total £4.36m EAD. Removing £400,000 of internal treasury funding leaves **£3.96m** in the group. The tests compare each external position to a separate calculation, not an output snapshot. The IRB calculation uses the corporate and retail formulae in Articles 153 and 154. The reporting checks follow the results into **21 facts** in OF02, OF07, OF08, OF09 and C08.04. For C08.04, the notional group had no opening IRB exposure and both IRB positions were originated in the quarter; an independently attributed volume bridge reconciles the opening and closing totals.

Separate synthetic ledgers supply £150,000 market, £900,000 operational and £20,000 settlement risk RWA. This gives **£3,895,141.11 U-TREA**, **£3,718,000 S-TREA** and an output floor of **£2,280,800**, including a separately stated £50,000 adjustment. These contributors test the interface and reconciliation, not those risk engines or their detailed templates. [PRA final rules](https://www.bankofengland.co.uk/prudential-regulation/publication/2026/january/implementation-of-the-basel-3-1-final-rules-policy-statement) · [PRA001 reporting instructions](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/november/annex-ii-instructions-for-reporting-on-own-funds.pdf)

## Why the return is not submittable

- **Source and scope gaps.** The fixture provides explicit group scope and some template decisions, but it does not have a capital-resources ledger for C01, the resulting C03/C04 facts, a full market and operational risk reporting feed, or a decision for every remaining indicator. The report lists these rather than assuming an unknown value is zero or an unreviewed template is inapplicable. No nonzero mapped amount was left unplaced.
- **A reserved test identifier.** The entity is named `FORTHMERE-SYNTHETIC` under the scheme `https://example.invalid/filing-id`, which the Bank of England does not accept (XBRL Filing Manual rule 2.8 allows only the LEI and FCA register schemes). `rwa-filer` reports it as structure finding `STR008`, so the instance is written only as a diagnostic, with structure findings overridden, and could never be filed.
- **Published formula discrepancies.** The written diagnostic instance also blocks on [b0779 (PI-23)](../../rwa-filer/publisher-issues.md#pi-23), which adds the shares of different IRB classes in OF08.07 rather than comparing the aggregate share, and on [b0793 (PI-25)](../../rwa-filer/publisher-issues.md#pi-25), which applies 60% to the £50,000 adjustment as well as S-TREA and expects £2,260,800 rather than £2,280,800. These results describe the tested taxonomy, not an official correction or waiver. Do not change the reconciled figures to satisfy the formulas.
- **Separate boundary cases.** [b0742 (PI-07)](../../rwa-filer/publisher-issues.md#pi-07) and [b1041 (PI-06)](../../rwa-filer/publisher-issues.md#pi-06) were blockers in the [commercial lifecycle replay](../pra001-commercial-lifecycle/README.md#filing-status-and-existing-findings). They are not blocking findings on this Forthmere instance. That does not mean either issue was fixed.

Arelle 2.47.5 agreed with the native validator on the outcomes and assertion counts of all four selected rules. This is a targeted comparison, not an independent run of all 1,441 rules. [Recorded comparison](referee.csv) · [Official taxonomy and deny list](https://www.bankofengland.co.uk/prudential-regulation/regulatory-reporting/regulatory-reporting-banking-sector/banks-building-societies-and-investment-firms)

To repeat it, set `BOE_TAXONOMY_ZIP` to the Bank’s 4.1.1 package (SHA-256 `b414cf871ad2986f83fdf7495655bab88de38679e8ff6eced61f1033cdac41d0`) and `ARELLE_PYTHON` to a separate environment containing `arelle-release==2.47.5`. Then run:

```sh
uv run --locked python -m rwa_filer.cli referee \
  "$out/diagnostic/FORTHMERE-NOT-FOR-SUBMISSION.xbrl" \
  --taxonomy-package "$BOE_TAXONOMY_ZIP" --arelle-python "$ARELLE_PYTHON" \
  --rules 'boe_b0(742|779|793)$|boe_b1041$' --jobs 1 --max-rss-gb 2 \
  --workdir "$out/arelle" --format json > "$out/referee.json"
```

The next step towards a complete return is to supply the remaining group accounts and risk-template sources and document the applicable indicators. Expand the group cases separately: shared multicurrency limits and issuance sublimits, connected borrowers, overlapping guarantees and collateral, and retail pool and delinquency changes. Use the [existing assurance guide](../../user-guide/rwa-assurance.md) to select a worked case today. A complete group test and a wider product coverage matrix are separate evidence objectives.
