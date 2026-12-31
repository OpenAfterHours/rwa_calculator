# Connect data and APIs

The web UI, Python service and REST API all read the same portfolio directory. A first integration should validate the files, run the calculation and inspect the exposure-level result before exporting a report.

<a id="overview"></a><a id="schema-usage"></a><a id="schema-categories"></a><a id="input-schemas"></a>

1. **Prepare the inputs.** Use the [required file layout](input-schemas.md#required-data-files), then look up the schema for each product, relationship and permission in scope. The [downloadable portfolio](../getting-started/quickstart.md) is a working example.
2. **Choose the interface.** In Python, create a [CreditRiskCalc service](../api/service.md) and call `validate()` before `calculate()`. Over HTTP, use [the REST API](../user-guide/interactive-ui.md#rest-api) served by `rwa-calc ui`.
3. **Check the output.** Inspect the findings, exposure count and total RWA. Look up the fields in [output schemas](output-schemas.md). For material differences on your own book, use [parallel-run reconciliation](../reconciliation/index.md).

<a id="validation"></a><a id="data-types"></a><a id="nullable-fields"></a><a id="type-checking"></a>

## Data validation

File validation checks that required inputs exist. During calculation, the loader checks columns and their types, and the pipeline records findings about values and relationships. Read the finding’s code, source field and affected reference before using the result. [Validation rules and findings](data-validation.md) · [Input field definitions](input-schemas.md)

<a id="intermediate-schemas"></a><a id="output-schemas"></a><a id="regulatory-tables"></a><a id="next-steps"></a>

## Reference

- [Intermediate schemas](intermediate-schemas.md) describe what each stage passes to the next.
- [Output schemas](output-schemas.md) describe result fields used by downstream reporting and reconciliation.
- [Regulatory tables](regulatory-tables.md) give the cited values resolved by the calculator for each regime.
