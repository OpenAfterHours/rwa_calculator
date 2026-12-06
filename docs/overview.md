<a id="uk-credit-risk-counterparty-credit-risk-rwa-calculator"></a><a id="two-packages"></a><a id="overview"></a><a id="key-features"></a>

# UK credit risk and counterparty credit risk RWA

`rwa-calc` calculates EAD and risk-weighted assets under UK CRR and the PRA’s Basel 3.1 rules. It produces exposure-level results, COREP reports and Pillar 3 disclosures. The calculator is in development. Before using a result for reporting, check the treatment, reporting date, model permissions and evidence for the exposures in scope.

<a id="who-is-this-documentation-for"></a><a id="for-engineers"></a><a id="for-risk-audit-teams"></a><a id="for-business-users"></a><a id="quick-navigation"></a>

| I want to | Start here |
|---|---|
| Run a portfolio in the UI or Python | [Calculate RWA for a sample loan](getting-started/quickstart.md) |
| Validate a return from this or another system | [Run the standalone filer](rwa-filer/index.md) |
| Review coverage, known gaps and worked evidence | [Scope and evidence](specifications/regulatory-compliance.md) |
| Present and reproduce evidence in a 15-minute meeting | [Stakeholder walkthrough](user-guide/stakeholder-walkthrough.md) |
| Prepare inputs or integrate an application | [Input files and schemas](data-model/input-schemas.md) · [Service API](api/service.md) |
| Reconcile my own book before switching | [Parallel-run reconciliation](reconciliation/index.md) |
| Change a rule or verify a contribution | [Development guide](development/index.md) |

<a id="supported-calculations"></a><a id="by-approach"></a><a id="by-exposure-class"></a><a id="regulatory-references"></a><a id="version-information"></a>

Use UK CRR for reporting through 31 December 2026 and the PRA Basel 3.1 framework from 1 January 2027. For parallel runs, the framework comparison guide explains the assumptions behind the differences. [Framework comparison](framework-comparison/index.md) · [Regulatory references](appendix/regulatory-references.md)

<a id="calculation-pipeline-overview"></a><a id="technology-stack"></a>

For the calculation stages and their interfaces, see [pipeline architecture](architecture/pipeline.md).
