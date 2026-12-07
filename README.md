# UK Credit Risk RWA Calculator

Calculate UK credit risk and counterparty credit risk exposure and risk-weighted assets, or validate a regulatory return you already have. The repository publishes two independently versioned Python packages.

| Package | First task |
|---|---|
| `rwa-calc` | [Run a £1m sample loan in Python or the web UI](https://openafterhours.github.io/rwa_calculator/getting-started/quickstart/) |
| `rwa-filer` | [Validate a PRA001 return and inspect the evidence](https://openafterhours.github.io/rwa_calculator/rwa-filer/) |

The calculator is in active development. Production readiness is targeted for release 1.0.0 for current UK CRR and 2.0.0 for Basel 3.1. Review the evidence for the regime, product and reporting date you intend to use. [Scope and evidence](https://openafterhours.github.io/rwa_calculator/specifications/regulatory-compliance/)

## Install the calculator

```sh
uv init --python 3.13 rwa-example
cd rwa-example
uv add rwa-calc
```

If the resolved calculator is **0.3.34**, run `uv add "watchfire==0.3.1"` before importing the API or starting the UI. That release omits this runtime dependency.

Run `uv run rwa-ui` to open the local web interface. The UI and REST API ship with the base package. The quick start includes the sample portfolio and expected result. [Installation](https://openafterhours.github.io/rwa_calculator/getting-started/installation/) · [Data and APIs](https://openafterhours.github.io/rwa_calculator/data-model/input-schemas/) · [Reconcile against an existing calculator](https://openafterhours.github.io/rwa_calculator/reconciliation/)

## Develop from source

Run `uv sync` in the checkout to install the workspace and its development tools. Generate the test fixtures with `uv run python tests/fixtures/generate_all.py` before running the tests. [Developer guide](https://openafterhours.github.io/rwa_calculator/development/) · [Testing](https://openafterhours.github.io/rwa_calculator/development/testing/) · [Apache 2.0 license](LICENSE)
