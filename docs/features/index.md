# Features

This section provides an overview of all implemented features in the RWA calculator with links to detailed documentation.

## Core Calculation Features

| Feature | Description | Documentation |
|---------|-------------|---------------|
| **Standardised Approach (SA)** | CQS-based risk weights for all exposure classes, including UK CRR deviations | [Methodology](../user-guide/methodology/standardised-approach.md), [Specification](../specifications/crr/sa-risk-weights.md) |
| **Foundation IRB (F-IRB)** | Supervisory LGD, PD floors, correlation formulas, maturity adjustment | [Methodology](../user-guide/methodology/irb-approach.md), [Specification](../specifications/crr/firb-calculation.md) |
| **Advanced IRB (A-IRB)** | Internal LGD/CCF estimates with Basel 3.1 LGD floors | [Methodology](../user-guide/methodology/irb-approach.md), [Specification](../specifications/crr/airb-calculation.md) |
| **Slotting Approach** | Category-based risk weights for specialised lending (PF, OF, CF, IPRE, HVCRE) | [Methodology](../user-guide/methodology/specialised-lending.md), [Specification](../specifications/crr/slotting-approach.md) |
| **Equity Calculator** | Article 133 (SA) and Article 155 (IRB Simple) equity risk weights | [Methodology](../user-guide/methodology/equity.md), [API](../api/engine.md#equity-calculator) |

## Credit Risk Mitigation Features

| Feature | Description | Documentation |
|---------|-------------|---------------|
| **Collateral Haircuts** | CRR Art. 224 supervisory haircuts for financial and physical collateral | [Methodology](../user-guide/methodology/crm.md#collateral), [Specification](../specifications/crr/credit-risk-mitigation.md) |
| **Overcollateralisation** | CRR Art. 230 overcollateralisation ratios and minimum thresholds | [Methodology](../user-guide/methodology/crm.md#overcollateralisation-crr-art-230), [Specification](../specifications/crr/credit-risk-mitigation.md#overcollateralisation-ratios) |
| **Guarantee Substitution** | Risk weight substitution for beneficial guarantees with pre/post CRM tracking | [Methodology](../user-guide/methodology/crm.md#guarantees), [Specification](../specifications/crr/credit-risk-mitigation.md#guarantee-substitution-crr-art-213-217) |
| **Provisions** | SA provision deduction and IRB expected loss comparison | [Methodology](../user-guide/methodology/crm.md#provisions), [Specification](../specifications/crr/provisions.md) |
| **Maturity Mismatch** | CRR Art. 237–239 adjustment for funded (CVAM) and unfunded (GA) protection where credit-protection maturity is shorter than the exposure | [Methodology](../user-guide/methodology/crm.md#maturity-mismatch-crr-art-237239), [Specification](../specifications/crr/credit-risk-mitigation.md#maturity-mismatch-adjustment-crr-art-239) |

## Pipeline & Infrastructure Features

| Feature | Description | Documentation |
|---------|-------------|---------------|
| **Classification** | Entity type mapping, SME/retail detection, approach assignment | [Detail](classification.md), [Specification](../specifications/common/hierarchy-classification.md) |
| **Hierarchy Resolution** | Parent-child traversal, rating inheritance, lending group aggregation | [Architecture](../architecture/pipeline.md), [Specification](../specifications/common/hierarchy-classification.md) |
| **FX Conversion** | Multi-currency support with configurable base currency and audit trail | [Methodology](../user-guide/methodology/fx-conversion.md), [API](../api/engine.md#fx-converter) |
| **Credit Conversion Factors** | SA and F-IRB CCFs for off-balance sheet exposures | [Specification](../specifications/crr/credit-conversion-factors.md), [API](../api/engine.md#ccf-calculator) |
| **Supporting Factors** | CRR SME tiered factor (0.7619/0.85) and infrastructure factor (0.75) | [Methodology](../user-guide/methodology/supporting-factors.md), [Specification](../specifications/crr/supporting-factors.md) |
| **Output Floor** | Basel 3.1 output floor (72.5% of SA) with transitional schedule | [Specification](../framework-comparison/technical-reference.md#output-floor), [API](../api/engine.md#aggregator) |
| **Input Validation** | Categorical value validation with DQ006 error codes | [Data Model](../data-model/data-validation.md) |
| **Audit Trail** | Trace a reported amount to the contributing exposure legs and calculation rules | [Report cell lineage](report-cell-lineage.md) |

## Reporting & Analysis Features

| Feature | Description | Documentation |
|---------|-------------|---------------|
| **COREP Reporting** | C 07.00 (SA), C 08.01–08.07 (IRB), C 09.01–09.02 (Geo breakdown) | [Feature Guide](corep-reporting.md), [API](../api/reporting.md) |
| **Pillar III Disclosures** | OV1, CR4, CR5, CR6, CR6-A, CR7, CR7-A, CR8, CR10 | [Feature Guide](pillar3-disclosures.md) |
| **Dual-Framework Comparison** | Side-by-side CRR vs Basel 3.1 analysis with per-exposure delta joins | [Feature Guide](../framework-comparison/impact-analysis.md), [API](../api/engine.md#comparison-impact-analysis) |
| **Capital Impact Analysis** | 4-driver waterfall attribution (scaling, supporting, methodology, floor) | [Feature Guide](../framework-comparison/impact-analysis.md#capital-impact-analysis-m32), [API](../api/engine.md#comparison-impact-analysis) |
| **Transitional Floor Schedule** | Year-by-year output floor modelling from 60% (2027) to 72.5% (2030) | [Feature Guide](../framework-comparison/impact-analysis.md#transitional-floor-schedule-m33), [API](../api/engine.md#comparison-impact-analysis) |
| **Parallel-Run Reconciliation** | Component-by-component comparison against a legacy/incumbent calculator to validate the numbers before migrating | [Guide](../reconciliation/index.md), [API](../api/service.md) |
| **Multi-Entity Reporting** | Individual / sub-consolidated / consolidated submissions from one dataset, with intragroup elimination and a reporting-hierarchy view | [Feature Guide](multi-entity-reporting.md), [Data Model](../data-model/input-schemas.md#multi-entity-reporting-schemas) |

## Dual-Framework Support

The calculator supports both CRR and Basel 3.1 via a single configuration toggle:

```python
config = CalculationConfig.crr(reporting_date=date(2026, 12, 31))     # CRR
config = CalculationConfig.basel_3_1(reporting_date=date(2027, 1, 1))  # Basel 3.1
```

Key differences are documented in the [CRR vs Basel 3.1](../framework-comparison/index.md) section.

## Performance

All calculations use Polars LazyFrames for vectorized performance. Calculator and domain logic are plain module-level typed functions composed via `lf.pipe(fn, ...)` — Polars namespace extensions were removed and are banned by `scripts/arch_check.py` check 14. See [Design Principles](../architecture/design-principles.md).
