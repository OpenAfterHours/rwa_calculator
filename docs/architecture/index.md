# Architecture Overview

This section provides detailed documentation of the RWA calculator's architecture for engineers and technical users.

## Design Philosophy

The calculator is built on several key principles:

### 1. Dual-Framework Support

A single codebase supports both CRR and Basel 3.1:

```mermaid
graph TD
    A[Configuration] --> B{Framework}
    B -->|CRR| C[CRR Parameters]
    B -->|Basel 3.1| D[Basel 3.1 Parameters]
    C --> E[Calculation Engine]
    D --> E
    E --> F[Results]
```

Regime is **data**. The user chooses a regime via the `.crr()` / `.basel_3_1()`
config factories (which set `regime_id`); each run resolves a frozen
`ResolvedRulepack` from `(regime_id, reporting_date)`, and regime-divergent
behaviour reads cited pack `Feature`s / values from that pack — the engine never
branches on a regime boolean (`scripts/arch_check.py` check 17 bans engine reads
of `config.is_crr` / `config.is_basel_3_1`).

### 2. Pipeline Architecture

Calculations flow through a well-defined pipeline:

```mermaid
flowchart LR
    subgraph Input
        A[Raw Data]
    end

    subgraph Processing
        B[Loader]
        C[Hierarchy]
        D[Classifier]
        E[CRM]
    end

    subgraph Calculation
        F[SA]
        G[IRB]
        H[Slotting]
    end

    subgraph Output
        I[Aggregator]
        J[Results]
    end

    A --> B --> C --> D --> E
    E --> F & G & H
    F & G & H --> I --> J
```

### 3. Protocol-Based Interfaces

All components implement protocols for dependency injection:

```python
from typing import Protocol

class CalculatorProtocol(Protocol):
    def calculate(
        self,
        exposures: ClassifiedExposuresBundle,
        config: CalculationConfig
    ) -> ResultBundle:
        ...
```

### 4. Immutable Data Contracts

Data flows through immutable bundles:

```python
@dataclass(frozen=True)
class RawDataBundle:
    counterparties: pl.LazyFrame
    facilities: pl.LazyFrame
    loans: pl.LazyFrame
    # ... immutable after creation
```

### 5. LazyFrame Optimization

All processing uses Polars LazyFrames for performance:

```python
# Deferred execution
result = (
    df
    .filter(pl.col("exposure_class") == "CORPORATE")
    .with_columns(rwa=pl.col("ead") * pl.col("risk_weight"))
    .group_by("counterparty_id")
    .agg(pl.col("rwa").sum())
)  # Not executed yet

# Execute when needed
materialized = result.collect()
```

## Architecture Sections

- [**Design Principles**](design-principles.md) - Core architectural decisions
- [**Pipeline Architecture**](pipeline.md) - Detailed pipeline documentation
- [**Data Flow**](data-flow.md) - How data moves through the system
- [**Component Overview**](components.md) - Individual component documentation

## High-Level Structure

```
src/rwa_calc/
├── cli.py                  # The rwa-calc command line (rwa-calc ui)
├── api/                    # API layer
│   ├── models.py          # API request/response models
│   ├── service.py         # Service layer
│   ├── validation.py      # API validation
│   └── formatters.py      # Output formatting
├── config/                 # Configuration
│   ├── fx_rates.py        # FX rate configuration
│   └── ...
├── contracts/              # Interfaces and data contracts
│   ├── bundles.py         # Data transfer objects
│   ├── config.py          # Configuration classes
│   ├── errors.py          # Error handling
│   ├── protocols.py       # Component interfaces
│   └── validation.py      # Schema validation
├── data/                   # Input-domain schemas only
│   ├── column_spec.py     # Column specifications
│   └── schemas.py         # Polars schemas + validation constants
├── rulebook/               # Cited regulatory values (the value home)
│   ├── packs/             # common.py / crr.py / b31.py — cited entries
│   ├── resolve.py         # resolve(regime, date) -> frozen ResolvedRulepack
│   └── compile.py         # the only Decimal -> float boundary
├── domain/                 # Core domain
│   └── enums.py           # Enumerations
├── ui/                     # User interface
│   ├── app/               # Server-rendered FastAPI + Jinja read-only UI (rwa-calc ui)
│   └── views/             # Framework-agnostic chart / table view helpers
└── engine/                 # Calculation engine
    ├── pipeline.py        # Run-lifecycle facade (run_id, edge capture, audit)
    ├── registry.py        # Literal ordered StageSpec list
    ├── orchestrator.py    # run_stages — the fold over the registry
    ├── loader.py          # Data loading
    ├── ccf.py             # Credit conversion factors
    ├── stages/            # Wiring layer ONLY — one run(ctx, rulepack,
    │   │                  #   run_config) adapter per registry stage
    │   ├── hierarchy.py   # Hierarchy stage adapter
    │   ├── classify.py    # Classification stage adapter
    │   ├── crm.py         # CRM stage adapter
    │   └── calc.py        # Calculator stage adapter
    ├── hierarchy/         # Hierarchy resolution (domain)
    ├── classify/          # Exposure classification (domain)
    ├── re_split/          # Real-estate loan splitting (domain)
    ├── scope/             # Multi-entity reporting scope (domain)
    ├── fx/                # FX conversion kernel (not a registry stage)
    ├── aggregator/        # Result aggregation (package)
    ├── crm/               # Credit risk mitigation
    ├── sa/                # Standardised approach
    ├── irb/               # IRB approach
    ├── slotting/          # Slotting approach
    └── equity/            # Equity approach
```

The pipeline is a fold over a literal stage registry: `engine/registry.py`
holds the ordered `StageSpec` list, `engine/orchestrator.py::run_stages`
threads an immutable `PipelineContext` (typed `ArtifactKey[T]` map,
`contracts/context.py`) through one `run(ctx, rulepack, run_config)` adapter per
stage under `engine/stages/`, and stages exchange eager sealed frames (edge
contracts in `contracts/edges.py`).

## Key Patterns

### Factory Method

Configuration uses factory methods for clarity:

```python
# Clear framework intent
config = CalculationConfig.crr(date(2026, 12, 31))
config = CalculationConfig.basel_3_1(date(2027, 1, 1))
```

### Strategy Pattern

Different approaches implement a common interface:

```python
# All calculators implement CalculatorProtocol
sa_calculator = SACalculator()
irb_calculator = IRBCalculator()
slotting_calculator = SlottingCalculator()

# Used interchangeably
for calculator in [sa_calculator, irb_calculator, slotting_calculator]:
    result = calculator.calculate(exposures, config)
```

### Builder Pattern

Complex objects built incrementally:

```python
result = (
    ResultBuilder()
    .add_sa_results(sa_results)
    .add_irb_results(irb_results)
    .add_slotting_results(slotting_results)
    .with_config(config)
    .build()
)
```

### Error Accumulation

Errors collected without exceptions:

```python
# Errors accumulated, not thrown — each stage bundle carries its list
bundle = CRMAdjustedBundle(
    exposures=processed_lf,
    crm_errors=[
        CalculationError(exposure_reference="E001", message="Missing PD", ...),
        CalculationError(exposure_reference="E002", message="Invalid LGD", ...),
    ],
)

# All exposures processed; the pipeline merges every stage's errors into
# AggregatedResultBundle.errors with their original codes
```

## Performance Characteristics

### LazyFrame Benefits

| Operation | DataFrame | LazyFrame |
|-----------|-----------|-----------|
| Memory | Eager allocation | On-demand |
| Execution | Immediate | Deferred |
| Optimization | Manual | Automatic |
| Parallelism | Limited | Full |

### Benchmark Results

For typical portfolio sizes (full RWA pipeline with pure Polars IRB):

| Exposures | LazyFrame | DataFrame | Speedup |
|-----------|-----------|-----------|---------|
| 10,000 | 0.05s | 0.5s | 10x |
| 100,000 | 0.15s | 5.2s | 35x |
| 1,000,000 | 0.5s | 45s | 90x |

IRB formula calculation alone achieves 3.4M rows/second throughput using `polars-normal-stats`.

## Technology Stack

| Component | Technology | Purpose |
|-----------|------------|---------|
| Data Processing | Polars | High-performance DataFrames |
| Numerics | polars-normal-stats | IRB formulas (pure Polars) |
| Testing | Pytest | Comprehensive testing |
| Documentation | Zensical | This documentation |

## Next Steps

- [Design Principles](design-principles.md) - Understand architectural decisions
- [Pipeline Architecture](pipeline.md) - Detailed pipeline documentation
- [API Reference](../api/index.md) - Component API documentation
