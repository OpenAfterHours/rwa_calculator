<a id="regulatory-compliance-matrix"></a>

# Scope and evidence

Use this page to decide whether there is enough evidence for the **regime, reporting date, product and output** you intend to use. The calculator covers credit risk and counterparty credit risk. The separately released filer validates the facts present in a return. A firm’s own input quality, permissions and filing perimeter remain part of its sign-off.

<a id="acceptance-test-summary"></a><a id="overall-acceptance-test-summary"></a><a id="crr-scenarios-169-tests"></a><a id="basel-31-scenarios-212-tests"></a><a id="comparison-scenarios-60-tests"></a>

## Start with a worked result

The [4 December 2026 PRA001 review](../development/pra001-review-2026-12-04/README.md) covers 33 synthetic lending portfolios under Basel 3.1, with February or March 2027 reference dates and taxonomy 4.1.1. At the selected cells, all 33 matched independently derived EAD and risk-weighted exposure amounts. **Fourteen returns had blocking validation findings and nineteen were incomplete.** The [case ledger](../development/pra001-review-2026-12-04/results.csv) records the inputs’ scenario IDs, expected and observed amounts, coordinates and filing findings. The review includes the replay command and an export-bond instance.

To challenge a particular treatment, use the [risk reviewer’s walkthrough](../user-guide/rwa-assurance.md). It identifies the build, shows a contract-to-XBRL trace, and records missing data and unresolved validation differences. To repeat the filing check yourself, [validate a return](../rwa-filer/index.md).

<a id="crr-basel-30-current-uk-rules"></a><a id="basel-31-pra-ps126-upcoming-uk-rules"></a><a id="regulatory-references"></a>

## Check coverage for a rule

| Question | Where to check |
|---|---|
| Which rules apply? | [UK CRR specifications](crr/index.md) for reporting through 31 December 2026, [PRA Basel 3.1 specifications](basel31/index.md) from 1 January 2027, and [regulatory sources](../appendix/regulatory-references.md). Check the relevant Part, article, date and permissions. |
| Where is the rule implemented? | [Citation-to-code matrix](../development/citation-matrix.md) and [resolved regulatory tables](../data-model/regulatory-tables.md). These identify functions and the values read by the engine. |
| Which result has an independent expectation? | The [confidence matrix](../development/confidence-matrix.md) identifies hand-derived cases and gives the package version and rulepack hashes. Its test-reference column uses text matching. Inspect the case and its observed output to establish which branch ran. |
| What produced this figure on my book? | [Cell lineage](../features/report-cell-lineage.md) identifies the contributing exposures. [Parallel-run reconciliation](../reconciliation/index.md) compares them with the existing engine so the reviewer can investigate differences. |

## Material limits for a filing decision

- **Equity transition.** For firms with IRB permission, the direct-equity transitional higher-of calculation in Rules 4.4–4.6 is outstanding. The calculator uses Article 133 and raises `CFG003` when applicable. For CIU underlyings under Rules 4.7–4.8, the firm fact required by Rule 4.7 is missing. Review these cases separately. [Equity specification](basel31/equity-approach.md)
- **Institution-wide return.** The lending scenarios exercise selected cells. Other schedules, perimeter decisions and signed inputs may still be required. Read the filer’s status, missing templates and rule-level findings alongside the checked amounts. The regulator decides acceptance on upload. [Reporting evidence inputs](../data-model/reporting-evidence.md) · [Filing outcomes](../rwa-filer/index.md)
- **Your portfolio.** Record the installed versions, reporting date, inputs, independent expectation, observed result and material unresolved differences before signing off a migration. [Reconciliation guide](../reconciliation/index.md)

<a id="stress-tests-60-tests"></a>

For numerical stability, row conservation and portfolio-scale scenarios, see the [stress testing specification](common/stress-testing.md).
