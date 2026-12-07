<a id="quick-start"></a><a id="choose-your-approach"></a>

# Run a calculation

Calculate UK CRR risk-weighted assets for one synthetic GBP term loan at 31 December 2026. The facility is fully drawn, the unrated corporate borrower has a 100% risk weight, and the sample has no collateral or interest. The expected exposure at default (EAD) and RWA are each **£1,000,000**.

<a id="step-1-install"></a>

## Install and open the sample

With [uv installed](installation.md), create a project and add the calculator.

```sh
uv init --python 3.13 rwa-example
cd rwa-example
uv add rwa-calc
```

If you install calculator **0.3.34**, follow the [Watchfire setup note](installation.md#install-from-pypi-recommended) before starting the API or UI.

[Download the sample portfolio](sample-portfolio.zip) into this project folder. Extract it with the following command. The resulting `sample-portfolio` folder contains the inputs and a short Python script.

```sh
uv run python -m zipfile -e sample-portfolio.zip .
```

<a id="basic-usage"></a><a id="complete-example"></a>

## Using the Python API

```sh
uv run python sample-portfolio/run_sample.py
```

The last line should read **`1 exposure | Total RWA: GBP 1,000,000.00`**. The script validates the inputs, prints any findings, and calls the public `CreditRiskCalc.calculate()` method. [Read the sample script](run_sample.py)

<a id="step-2-start-the-server"></a><a id="step-3-open-your-browser"></a>

## Using the interactive UI

Run `uv run rwa-ui` from the project and open [Calculator](http://localhost:8000/calculator). Enter the absolute path to the extracted `sample-portfolio` folder. Choose **Parquet**, **CRR**, **Standardised** and **31 December 2026**, then run the calculation. Check the same total and find loan `LN-P1147-001` in the exposure results. [UI guide](../user-guide/interactive-ui.md)

<a id="summary-statistics"></a><a id="detailed-breakdown"></a><a id="error-handling"></a>

## Understanding results

Both routes use the same five input files. The example intentionally leaves the facility’s off-balance-sheet risk category empty. Warning `DQ016` flags the missing category. The fully drawn facility has no undrawn balance to convert. On your own book, supply the applicable category before relying on an undrawn amount.

<a id="specifying-data-format"></a><a id="required-data-files"></a><a id="validating-data-before-calculation"></a><a id="configuration-options"></a><a id="crr-framework"></a><a id="basel-31-framework"></a><a id="permission-mode"></a>

## Working with custom data

Use the [required file layout](../data-model/input-schemas.md#required-data-files), then fill the schemas for the products in your portfolio. IRB mode also requires a model-permissions file. Check the regime and reporting date, resolve data errors, and compare the results with your existing calculator. [Configuration](../user-guide/configuration.md) · [Results and exports](../api/service.md) · [Parallel-run reconciliation](../reconciliation/index.md)

<a id="export-results"></a><a id="advanced-pipeline-api"></a><a id="next-steps"></a>

For output formats, see [service exports](../api/service.md). For applications that supply their own pipeline stages, see the [pipeline API](../api/pipeline.md).
