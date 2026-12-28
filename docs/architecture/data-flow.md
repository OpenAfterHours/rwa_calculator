# Data Flow

This document describes how data flows through the RWA calculator, including schemas, transformations, and validation points.

## Data Flow Overview

```mermaid
flowchart TD
    subgraph External
        A[Parquet Files]
        B[CSV Files]
    end

    subgraph Loading
        C[Schema Validation]
        D[RawDataBundle]
    end

    subgraph Processing
        E[Hierarchy Resolution]
        F[Classification]
        G[CRM Application]
    end

    subgraph Calculation
        H[SA/IRB/Slotting/Equity]
    end

    subgraph Output
        I[Aggregation]
        J[Results]
    end

    A & B --> C --> D
    D --> E --> F --> G --> H --> I --> J
```

## Input Data

### Required Files

| File | Description | Required |
|------|-------------|----------|
| `counterparties.parquet` | Counterparty master data | Yes |
| `facilities.parquet` | Credit facilities | Yes |
| `loans.parquet` | Individual loans/draws | Yes |

### Optional Files

| File | Description |
|------|-------------|
| `contingents.parquet` | Off-balance sheet items |
| `collateral.parquet` | Collateral details |
| `guarantees.parquet` | Guarantee information |
| `provisions.parquet` | Provision allocations |
| `ratings.parquet` | Credit ratings |
| `org_mapping.parquet` | Organization hierarchy |
| `lending_mapping.parquet` | Retail lending groups |
| `model_permissions.parquet` | Per-model IRB approach permissions (overrides org-wide `IRBPermissions`) |

## Schema Definitions

Schemas are defined in `data/schemas.py`. The key column names use `_reference` suffixes (e.g., `counterparty_reference`, `facility_reference`) rather than `_id`.

### Counterparty Schema

```python
COUNTERPARTY_SCHEMA = {
    "counterparty_reference": pl.String,  # Unique identifier
    "counterparty_name": pl.String,       # Legal name
    "entity_type": pl.String,             # Single source of truth: sovereign, institution, corporate, etc.
    "country_code": pl.String,            # ISO country code
    "annual_revenue": pl.Float64,         # For SME classification (EUR 50m threshold)
    "total_assets": pl.Float64,           # For LFSE threshold (EUR 70bn CRR / GBP 79bn B31)
    "default_status": pl.Boolean,         # Default indicator
    "sector_code": pl.String,             # Based on SIC
    "apply_fi_scalar": pl.Boolean,        # User flag: True = apply 1.25x FI correlation scalar
    "is_managed_as_retail": pl.Boolean,   # SME managed on pooled retail basis - 75% RW
    "scra_grade": pl.String,              # SCRA grade for unrated institutions: A, B, C
    "is_investment_grade": pl.Boolean,    # Firm internal assessment (UK B31 Art. 122(9)-(10))
}
```

The investment-grade assessment alone does not determine the risk weight. See the [input schema](../data-model/input-schemas.md#counterparty-schema) for the separate SA permission and output-floor election requirements.

### Facility Schema

```python
FACILITY_SCHEMA = {
    "facility_reference": pl.String,      # Unique identifier
    "product_type": pl.String,            # Product classification
    "book_code": pl.String,               # Book identifier
    "counterparty_reference": pl.String,  # Link to counterparty
    "value_date": pl.Date,                # Facility start
    "maturity_date": pl.Date,             # Final maturity
    "currency": pl.String,                # ISO currency code
    "limit": pl.Float64,                  # Total commitment
    "committed": pl.Boolean,              # Committed flag
    "lgd": pl.Float64,                    # A-IRB modelled LGD
    "beel": pl.Float64,                   # Best estimate expected loss
    "is_revolving": pl.Boolean,           # Revolving facility flag
    "seniority": pl.String,              # senior/subordinated - affects F-IRB LGD
    "risk_type": pl.String,              # FR/MR/MLR/LR - determines CCF
    "ccf_modelled": pl.Float64,          # A-IRB modelled CCF (0.0-1.5)
    "is_short_term_trade_lc": pl.Boolean, # 20% CCF under F-IRB (Art. 166(9))
    "is_buy_to_let": pl.Boolean,         # BTL - excluded from SME supporting factor
    "is_qrre_transactor": pl.Boolean,    # QRRE transactor flag (CRE30.55)
}
```

### Loan Schema

```python
LOAN_SCHEMA = {
    "loan_reference": pl.String,          # Unique identifier
    "product_type": pl.String,            # Product classification
    "book_code": pl.String,               # Book identifier
    "counterparty_reference": pl.String,  # Link to counterparty
    "value_date": pl.Date,                # Loan start
    "maturity_date": pl.Date,             # Final maturity
    "currency": pl.String,                # ISO currency code
    "drawn_amount": pl.Float64,           # Outstanding principal
    "interest": pl.Float64,              # Accrued interest (adds to EAD)
    "lgd": pl.Float64,                   # A-IRB modelled LGD
    "beel": pl.Float64,                  # Best estimate expected loss
    "seniority": pl.String,             # senior/subordinated
    "is_buy_to_let": pl.Boolean,        # BTL property lending
    "netting_agreement_reference": pl.String, # CRR Art. 195/219 netting set (drives netting)
}
```

### Rating Schema

```python
RATINGS_SCHEMA = {
    "rating_reference": pl.String,        # Unique identifier
    "counterparty_reference": pl.String,  # Link to counterparty
    "rating_type": pl.String,             # internal/external
    "rating_agency": pl.String,           # internal, S&P, Moodys, Fitch, DBRS, etc.
    "rating_value": pl.String,            # AAA, AA+, Aa1, etc.
    "cqs": pl.Int8,                       # Credit Quality Step 1-6
    "pd": pl.Float64,                     # Probability of Default (for internal ratings)
    "rating_date": pl.Date,               # Rating as-of date
    "is_solicited": pl.Boolean,           # Whether rating was solicited
    "model_id": pl.String,                # IRB model identifier
}
```

### Collateral Schema

```python
COLLATERAL_SCHEMA = {
    "collateral_reference": pl.String,    # Unique identifier
    "collateral_type": pl.String,         # cash, gold, equity, bond, real_estate, etc.
    "currency": pl.String,                # ISO currency code
    "maturity_date": pl.Date,             # Collateral maturity
    "market_value": pl.Float64,           # Current market value
    "nominal_value": pl.Float64,          # Nominal value
    "pledge_percentage": pl.Float64,      # Fraction of beneficiary EAD (0.5 = 50%)
    "beneficiary_type": pl.String,        # counterparty/loan/facility/contingent
    "beneficiary_reference": pl.String,   # Reference to linked entity
    "issuer_cqs": pl.Int8,               # CQS of issuer (1-6) for haircut lookup
    "issuer_type": pl.String,            # sovereign/pse/corporate/securitisation
    "residual_maturity_years": pl.Float64, # For haircut bands
    "property_type": pl.String,          # residential/commercial (RE collateral)
    "property_ltv": pl.Float64,          # Loan-to-value ratio
    "is_income_producing": pl.Boolean,   # Material income dependence
    "is_adc": pl.Boolean,               # Acquisition/Development/Construction
    "is_eligible_financial_collateral": pl.Boolean, # Art. 197/207(1)-(4) eligibility, all methods
    "is_eligible_irb_collateral": pl.Boolean,       # IRB eligibility (CRR Art 199)
    "valuation_date": pl.Date,           # Date of last valuation
    "valuation_type": pl.String,         # market, indexed, independent
    "pledge_percentage": pl.Float64,     # Fraction of beneficiary EAD
    "is_presold": pl.Boolean,            # ADC pre-sold to qualifying buyer
}
```

## Data Transformations

### Stage 1: Loading

**Input:** Raw files
**Output:** `RawDataBundle`

Transformations:
- Load files as LazyFrames
- Validate against schemas
- Convert data types
- Add metadata columns

```python
# Example transformation
counterparties = (
    pl.scan_parquet(path / "counterparties.parquet")
    .with_columns(
        _load_timestamp=pl.lit(datetime.now()),
        _source_file=pl.lit("counterparties.parquet")
    )
)
```

### Stage 2: Hierarchy Resolution

**Input:** `RawDataBundle`
**Output:** `ResolvedHierarchyBundle`

See the [`engine/hierarchy/`](https://github.com/OpenAfterHours/rwa_calculator/tree/master/src/rwa_calc/engine/hierarchy) package (`resolver.py`, `graph.py`, `ratings.py`, …) for implementation.

Transformations:
- Resolve parent-child relationships
- Calculate aggregate exposures
- Inherit ratings
- Resolve lending groups

```python
# Hierarchy resolution adds columns
resolved = (
    exposures
    .with_columns(
        ultimate_parent_id=...,
        group_total_exposure=...,
        inherited_rating=...,
        inherited_cqs=...,
    )
)
```

See [`engine/hierarchy/resolver.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/hierarchy/resolver.py) for the `HierarchyResolver` recipe and its delegators (`graph.py`, `ratings.py`, `facility_undrawn.py`, `unify.py`, `enrich.py`).

### Stage 3: Classification

**Input:** `ResolvedHierarchyBundle`
**Output:** `ClassifiedExposuresBundle`

See the [`engine/classify/`](https://github.com/OpenAfterHours/rwa_calculator/tree/master/src/rwa_calc/engine/classify) package (`classifier.py`, `attributes.py`, `subtypes.py`, `permissions.py`, `approach.py`, `audit.py`) for implementation.

Transformations:
- Assign exposure class
- Resolve per-model IRB permissions (`model_permissions` join on `model_id`, producing `model_airb_permitted`, `model_firb_permitted`, `model_slotting_permitted` flags)
- Determine calculation approach (Art. 147A hard constraints override model permissions)
- Calculate CCFs
- Calculate EAD

```python
# Classification adds columns
classified = (
    resolved
    .with_columns(
        exposure_class=...,
        approach_type=...,
        ccf=...,
        ead=pl.col("drawn_amount") + pl.col("undrawn_amount") * pl.col("ccf"),
    )
)
```

See [`engine/classify/classifier.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/classify/classifier.py) for the `ExposureClassifier` recipe (with `attributes.py`, `subtypes.py`, `permissions.py`, `approach.py`, `audit.py`).

### Stage 4: CRM Processing

**Input:** `ClassifiedExposuresBundle`
**Output:** `CRMAdjustedBundle`

See [`crm/processor.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/crm/processor.py) for implementation.

Transformations (Art. 111(1)(a)-(b) compliant order):

1. **Resolve provisions** — drawn-first deduction (SA), tracking only (IRB/Slotting)
2. **Apply CCFs** — uses `nominal_after_provision` for off-balance sheet conversion
3. **Initialize EAD** — set `ead_pre_crm` from drawn + interest + CCF contribution
4. **Apply collateral** — haircuts, overcollateralisation, multi-level allocation
5. **Apply guarantees** — substitution, cross-approach CCF substitution
6. **Finalize EAD** — floor at zero, no further provision subtraction

```python
# CRM processing adds columns
crm_adjusted = (
    classified
    .with_columns(
        # Provision resolution (before CCF)
        provision_allocated=...,
        provision_on_drawn=...,
        provision_on_nominal=...,
        nominal_after_provision=...,
        provision_deducted=...,
        # Collateral
        collateral_value=...,
        collateral_haircut=...,
        # Guarantees
        guaranteed_amount=...,
        guarantor_rw=...,
        # Final
        net_ead=...,
    )
)
```

??? example "CRM Processing (processor.py)"
    ```python
    --8<-- "src/rwa_calc/engine/crm/processor.py:96:169"
    ```

### Stage 5: RWA Calculation

**Input:** `CRMAdjustedBundle`
**Output:** Result bundles

See [`sa/calculator.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/sa/calculator.py) and [`irb/formulas.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/irb/formulas.py) for implementations.

Transformations:
- Look up risk weights (SA)
- Calculate K formula (IRB)
- Apply maturity adjustment
- Calculate RWA

```python
# SA calculation
sa_result = (
    sa_exposures
    .with_columns(
        risk_weight=...,
        supporting_factor=...,
        rwa=pl.col("ead") * pl.col("risk_weight") * pl.col("supporting_factor"),
    )
)

# IRB calculation
irb_result = (
    irb_exposures
    .with_columns(
        pd_floored=...,
        lgd_floored=...,
        correlation=...,
        k=...,
        maturity_adjustment=...,
        rwa=pl.col("k") * 12.5 * pl.col("ead") * pl.col("ma") * scaling,
        expected_loss=pl.col("pd") * pl.col("lgd") * pl.col("ead"),
    )
)
```

??? example "IRB Formula Application (formulas.py)"
    ```python
    --8<-- "src/rwa_calc/engine/irb/formulas.py:75:179"
    ```

### Stage 6: Aggregation

**Input:** Result bundles
**Output:** `AggregatedResultBundle`

See the [`engine/aggregator/`](https://github.com/OpenAfterHours/rwa_calculator/tree/master/src/rwa_calc/engine/aggregator) package (`aggregator.py`, with `_floor.py` for the output-floor logic, `_summaries.py`, `_el_summary.py`, …) for implementation.

Transformations:
- Combine results from all approaches
- Apply output floor (Basel 3.1)
- Calculate totals and breakdowns

```python
# Aggregation
aggregated = (
    pl.concat([sa_result, irb_result, slotting_result])
    .with_columns(
        # Basel 3.1 output floor
        rwa_floored=pl.when(framework == "BASEL_3_1")
            .then(pl.max_horizontal("rwa", "sa_equivalent_rwa" * floor))
            .otherwise(pl.col("rwa"))
    )
)
```

See [`engine/aggregator/aggregator.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/aggregator/aggregator.py) for the combine logic and [`engine/aggregator/_floor.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/aggregator/_floor.py) for the output-floor application.

## Data Validation

### Schema Validation

Schema shape is sealed at the loader boundary rather than checked by a standalone
validator. `seal_lenient` conforms each raw table to its `EdgeContract`: a missing required
column is injected as a typed null and reported by name, and a declared column whose dtype
differs is cast with `strict=False`.

```python
from rwa_calc.contracts.edges import RAW_TABLE_EDGES, seal_lenient
from rwa_calc.contracts.errors import missing_required_column_error

sealed, missing = seal_lenient(facilities_lf, RAW_TABLE_EDGES["facilities"])
errors = [missing_required_column_error(table="facilities", column=c) for c in missing]
```

Downstream, each stage seals its own output the same way but strictly — a producer that
omits a declared column raises `EdgeContractViolation`, because that is a programming
error, not a data-quality one.

### Business Rule Validation

```python
def validate_exposure(exposure: dict) -> list[ValidationError]:
    """Validate exposure against business rules."""
    errors = []

    # EAD must be positive
    if exposure["ead"] <= 0:
        errors.append(ValidationError(
            field="ead",
            message="EAD must be positive"
        ))

    # PD must be in valid range
    if not (0 <= exposure["pd"] <= 1):
        errors.append(ValidationError(
            field="pd",
            message="PD must be between 0 and 1"
        ))

    return errors
```

## Output Data

### Result Schema

```python
CALCULATION_OUTPUT_SCHEMA = {
    "exposure_reference": pl.String,
    "counterparty_reference": pl.String,
    "exposure_class": pl.String,
    "approach_applied": pl.String,
    "final_ead": pl.Float64,
    "sa_final_risk_weight": pl.Float64,
    "irb_risk_weight": pl.Float64,
    "final_rwa": pl.Float64,
    "irb_expected_loss": pl.Float64,  # IRB only
    "rwa_before_floor": pl.Float64,   # Basel 3.1
    "floor_impact": pl.Float64,       # Basel 3.1
}
```

### Export Formats

```python
# Export to various formats
result.to_parquet("results.parquet")
result.to_csv("results.csv")
result.to_json("results.json")

# Get as DataFrame
df = result.to_dataframe()
```

## Data Lineage

Each calculator produces an audit trail LazyFrame alongside results. The audit trail captures the full calculation reasoning per exposure, including classification decisions, CRM adjustments, and formula parameters. Access audit data via the result bundles:

```python
# Access audit trails from result bundles
result = pipeline.run_with_data(raw_data, config)

# SA audit
sa_audit = result.sa_result.calculation_audit

# IRB audit
irb_audit = result.irb_result.calculation_audit

# Materialize results with full detail
df = result.to_dataframe()
```

## Next Steps

- [Component Overview](components.md) - Individual components
- [API Reference](../api/index.md) - API documentation
- [Data Model](../data-model/index.md) - Complete schema reference
