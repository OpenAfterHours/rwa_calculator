# Validate a return

Use the standalone `rwa-filer` package to check a UK regulatory return from any system. An XBRL file carries its own entity, module and reporting date. You can try the check without bank data.

## Try a PRA001 return

[Download the synthetic export-bond instance](https://raw.githubusercontent.com/OpenAfterHours/rwa_calculator/290856a6084f4caf5371cca624b48e63222f3268/docs/development/pra001-review-2026-12-04/export-bond.xbrl) and save it as `export-bond.xbrl`. In that directory, run the following with [uv](https://docs.astral.sh/uv/). The example fixes the taxonomy and submission date so the same published rule decisions apply.

```sh
uvx rwa-filer@latest validate export-bond.xbrl --taxonomy 4.1.1 --submission-date 2026-12-05 --report review.json --evidence evidence.jsonl
```

**Expected status: `INCOMPLETE`.** The sample has four filed tables. Its credit figures pass the enforced rules that ran, but linked templates such as C01.00.01 are absent. Read the status line below `SUBMITTABLE`, then open `review.json` for the missing templates and affected rules. Keep `evidence.jsonl` for the underlying evaluations. The regulator decides acceptance at submission.

| Status | What to do |
|---|---|
| `CLEAN` | All required checks ran with no blocking finding. Review applicable warnings and save the evidence. |
| `INCOMPLETE` | Identify what went unchecked and whether your firm must supply the missing data. Use `--require-complete` to make this outcome exit with code 3 in automation. |
| `BLOCKED` | Inspect the blocking findings and their reported cells, correct the source and rerun. |

For a repeat review, record the installed package version, taxonomy, submission date and input file digest. Replace `@latest` with that package version. [Worked bond review and independent comparison](https://github.com/OpenAfterHours/rwa_calculator/tree/290856a6084f4caf5371cca624b48e63222f3268/docs/development/pra001-review-2026-12-04)

## Work with your return

- [Open the dashboard and inspect a finding](dash.md) or [connect a desktop agent](desktop-agents.md).
- [Read CSV, Parquet, Excel or XBRL](reference.md#validating-a-file), [select a taxonomy](reference.md#taxonomy-releases), or [write the filing package](reference.md#writing-the-submission-file).
- [Compare the filed instance with an independent validator](reference.md#the-referee) and [review calculator scope and evidence](../specifications/regulatory-compliance.md).

## Filing reference

[Open the full filing reference](reference.md) for all commands, rule evaluation, adjustments and evidence formats.

<details markdown="1">
<summary>Find a reference section</summary>

- <a id="what-it-does-today"></a>[What it does today](reference.md#what-it-does-today)
- <a id="review-returns-through-an-agent"></a>[Review returns through an agent](reference.md#review-returns-through-an-agent)
- <a id="validating-a-file"></a>[Validating a file](reference.md#validating-a-file)
- <a id="seeing-how-far-a-check-has-got"></a>[Seeing how far a check has got](reference.md#seeing-how-far-a-check-has-got)
- <a id="taxonomy-releases"></a>[Taxonomy releases](reference.md#taxonomy-releases)
- <a id="modules"></a>[Modules](reference.md#modules)
- <a id="how-the-rules-are-evaluated"></a>[How the rules are evaluated](reference.md#how-the-rules-are-evaluated)
- <a id="the-fact-table"></a>[The fact table](reference.md#the-fact-table)
- <a id="a-fact-table-with-several-rows-per-cell"></a>[A fact table with several rows per cell](reference.md#a-fact-table-with-several-rows-per-cell)
- <a id="when-the-file-already-contains-the-group-return"></a>[When the file already contains the group return](reference.md#when-the-file-already-contains-the-group-return)
- <a id="when-the-detail-supplies-the-return"></a>[When the detail supplies the return](reference.md#when-the-detail-supplies-the-return)
- <a id="the-workbook"></a>[The workbook](reference.md#the-workbook)
- <a id="from-python"></a>[From Python](reference.md#from-python)
- <a id="rules-the-bank-has-switched-off-the-validations-deny-list"></a>[Rules the Bank has switched off: the validations deny list](reference.md#rules-the-bank-has-switched-off-the-validations-deny-list)
- <a id="known-issues-with-the-published-rules"></a>[Known issues with the published rules](reference.md#known-issues-with-the-published-rules)
- <a id="the-validation-report-and-the-evidence-export"></a>[The validation report and the evidence export](reference.md#the-validation-report-and-the-evidence-export)
- <a id="the-validation-report"></a>[The validation report](reference.md#the-validation-report)
- <a id="the-evidence-export"></a>[The evidence export](reference.md#the-evidence-export)
- <a id="writing-the-submission-file"></a>[Writing the submission file](reference.md#writing-the-submission-file)
- <a id="adjusting-signing-off-and-comparing"></a>[Adjusting, signing off and comparing](reference.md#adjusting-signing-off-and-comparing)
- <a id="adjustments"></a>[Adjustments](reference.md#adjustments)
- <a id="the-audit-ledger"></a>[The audit ledger](reference.md#the-audit-ledger)
- <a id="sign-off"></a>[Sign-off](reference.md#sign-off)
- <a id="what-changed-since-the-last-filing"></a>[What changed since the last filing](reference.md#what-changed-since-the-last-filing)
- <a id="is-this-return-the-same-as-the-one-we-file-today"></a>[Is this return the same as the one we file today?](reference.md#is-this-return-the-same-as-the-one-we-file-today)
- <a id="reading-an-xbrl-file"></a>[Reading an XBRL file](reference.md#reading-an-xbrl-file)
- <a id="the-referee"></a>[The referee](reference.md#the-referee)
- <a id="taxonomy-packs"></a>[Taxonomy packs](reference.md#taxonomy-packs)
- <a id="the-template-level-engine"></a>[The template-level engine](reference.md#the-template-level-engine)
- <a id="findings"></a>[Findings](reference.md#findings)
- <a id="the-rwa-filer-command"></a>[The `rwa-filer` command](reference.md#the-rwa-filer-command)
- <a id="in-this-repository"></a>[In this repository](reference.md#in-this-repository)
- <a id="packaging-a-taxonomy-release"></a>[Packaging a taxonomy release](reference.md#packaging-a-taxonomy-release)

</details>
