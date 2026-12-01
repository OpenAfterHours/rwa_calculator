# Securitisation pool allocation and retained positions

## Purpose

Firms originate loans and other exposures and routinely transfer some or
all of their economic interest into securitisation pools (traditional
SPVs or synthetic transactions). Once significant risk transfer is
achieved (CRR Art. 244–246 / PS1/26 equivalents), the originator excludes
the securitised portion from standard credit-risk RWA and instead
calculates RWA under the securitisation framework (CRR Art. 248–264 /
SEC-SA, SEC-IRBA — PS1/26 Art. 147A(1)(j)).

The originator supplies its approved assessment of the transaction and its retained
positions. The calculator reconciles the underlying exposures and brings the external
tranche assessments into the ledger once per position.

## Input schema

The user supplies an optional `securitisation_allocations` table —
many rows per exposure when the exposure is split across more than one
pool. Loaded from `securitisation/securitisation_allocations.parquet`
via the data source registry.

| Column | Type | Required | Notes |
|---|---|---|---|
| `exposure_reference` | String | Yes | Native key on the source table (loan_reference / contingent_reference / facility_reference). |
| `exposure_type` | String | Yes | One of `loan`, `contingent`, `facility`. Validated by `COLUMN_VALUE_CONSTRAINTS`. |
| `pool_reference` | String | Yes | Free-text pool / SPV identifier. |
| `allocation_pct` | Float64 | Yes | Fraction transferred to this pool. Each row must be in `(0, 1]`; per-exposure sums must be in `[0, 1]`. |
| `transfer_type` | String | No | `traditional` (default) or `synthetic`. Each current allocation in the pool must identify the same transaction form. |
| `significant_risk_transfer` | Boolean | No | The firm attests that the effective transaction qualifies under Article 244(1)(a) or 245(1)(a), including applicable conditions. Missing or false supplies no SRT evidence. |
| `all_retained_1250_or_deducted` | Boolean | No | The firm attests to the alternative route in Article 244(1)(b) or 245(1)(b). Each retained position must have the full 1,250% risk weight or a full CET1 deduction. |
| `no_retained_positions` | Boolean | No | An explicit declaration of zero retained positions at the reporting date. Any matching position in the external inventory conflicts with this declaration. |
| `effective_date` | Date | No | The transfer enters the calculation on this date. For an undated allocation the assertion describes the reporting date. |

Supply either an affirmative zero-retention declaration or a complete external
inventory for each recognised pool. Legacy allocations that omitted evidence remain
in the underlying credit calculation. To migrate a recognised transfer, supply the
firm's approved recognition route and its current inventory or zero-retention declaration.

### Retained positions

`securitisation/securitisation_positions.parquet` accepts one assessed retained
position per `(reporting_date, pool_reference, position_reference)`, in reporting
currency. The fields below are required on each row.

| Fields | Meaning |
|---|---|
| `pool_reference`, `position_reference`, `reporting_date` | Originated pool, unique tranche identifier within that pool, and exact reporting date. |
| `inventory_complete` | The firm attests that the feed contains every retained position for the pool at this date. |
| `treatment` | `sec_irba`, `sec_iaa`, `sec_sa`, `sec_erba`, `1250` or `deducted`. SEC-IRBA and the Internal Assessment Approach require a separate standardised comparator under Article 92(3A)(b)(iii). |
| `exposure_value`, `own_rwea`, `standardised_rwea` | Assessed exposure, own-approach RWEA and output-floor standardised RWEA. For a standardised position, both RWEA amounts reflect the standardised treatment. |
| `cet1_deduction` | Full exposure value for `deducted`, zero for risk-weighted positions. A deducted position carries zero RWEA. |

The pool remains in ordinary credit risk if its inventory is missing, incomplete,
duplicated, inconsistent or fails the asserted alternative route. Positions reach
the ledger only for pools whose underlying exposures passed allocation controls.
RWEA reaches C/OF 02.00 row 0470 and the credit-risk subtotal. OF 02.01 and CMS1
carry securitisation on row 0040. OV1 row 16 reports retained positions and rows 17–19 / UK19a show the method. [PRA Annex II overview disclosures](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-output-floor-and-capital-summaries-disclosure-instructions.pdf#page=4)

The ledger records the position and its CET1
deduction separately for the own-funds process. The per-pool summary reconciles
`total_ead` removed with `retained_exposure_value`, `retained_own_rwea`,
`retained_standardised_rwea` and `retained_cet1_deduction` when positions are supplied.

When `exposure_type = "facility"`, the allocation applies to the
synthetic `facility_undrawn` exposure derived from that facility's
unused commitment — not to any drawn loan mapped to the facility.

## Algebra

For every per-row pipeline output, the aggregator multiplies every
monetary column by `securitisation_residual_pct`:

```
on_balance_sheet_ead  = ead_final  × securitisation_residual_pct
on_balance_sheet_rwa  = rwa_final  × securitisation_residual_pct
on_balance_sheet_el   = expected_loss × securitisation_residual_pct
```

where `securitisation_residual_pct = 1 - sum(allocation_pct)` over the
recognised slices, clipped to `[0, 1]`. Per-pool contributions are derived by exploding the
`securitisation_pool_allocations` struct list and multiplying by each
`allocation_pct`:

```
pool_X_ead = ead_final × allocation_pct_X     # for each pool in the struct list
```

The two sets reconcile: `residual + sum(pool_pct) = 1` (when not
over-allocated) implies `on_balance_sheet_ead + sum(pool_ead) = ead_final`.
The struct list carries only the recognised slices, so the
identity holds with a `SEC006` row present; its share is in the residual.

## Why late multiplication (not pre-CRM scaling)?

The CRM → RWA formula is linear in (EAD, collateral) when both scale
by the same factor. For a single exposure with direct-attached
collateral:

- £1m loan, £600k collateral, 50% securitised, secured_rw = 35%,
  unsecured_rw = 100%
- Late multiplication: full RWA = 600k × 0.35 + 400k × 1.00 = £610k;
  residual = ×0.5 → 300k × 0.35 + 200k × 1.00 = **£305k**
- Pre-CRM scaling: scale EAD + collateral to £500k / £300k; RWA =
  300k × 0.35 + 200k × 1.00 = **£305k**

Same answer. LTV-band step-functions also produce the same answer
because `LTV = collateral / EAD` is invariant to a common scaling
factor. The linearity property is pinned in
`tests/integration/test_securitisation_pipeline.py::test_sec_06_residual_equals_pro_rata_via_linearity`.

The only place these two approaches diverge is **shared counterparty /
facility-level collateral** that allocates pro-rata across multiple
exposures of the same counterparty. Pre-CRM scaling would re-distribute
the spare collateral to the un-securitised siblings; late multiplication
leaves it where the CRM stage put it on the full inputs. That second-
order effect is a known phase-1 limitation (see below).

## Validation rules

The allocator stage runs six validation checks in order:

| Code | Trigger | Severity | Outcome |
|---|---|---|---|
| `SEC002` | `allocation_pct <= 0` or `> 1` or null | ERROR | Row dropped before per-exposure aggregation. |
| `SEC003` | `exposure_reference` does not resolve to any loan / contingent / facility | WARNING | Row dropped. |
| `SEC004` | Duplicate `(exposure_reference, pool_reference)` | WARNING | First row kept, others dropped. |
| `SEC006` | An effective recognition route and complete inventory are unevidenced | WARNING | No carve-out for that row: it is excluded from the residual and the pool slices (but still counted by `SEC001`); `audit_status = "no_significant_risk_transfer"`. CRR Art. 244(1) / 245(1). One rolled-up warning naming up to five exposures. |
| `SEC001` | Per-exposure sum > 1 (after dedup, every valid row including `SEC006` rows) | ERROR | All pool slices dropped for that exposure; residual_pct = 1.0; `audit_status = "over_allocated"`. |
| `SEC005` | Per-exposure carved-out sum == 1 (residual = 0) | WARNING | Exposure flows through pipeline with zero on-balance-sheet contribution; `audit_status = "fully_securitised"`. |

All errors accumulate in `RawDataBundle.errors` (the loader-validation
channel) so the original `SEC###` codes survive verbatim into
`AggregatedResultBundle.errors`.

## Bundle wiring

- `RawDataBundle.securitisation_allocations` — raw input table.
- `ResolvedHierarchyBundle.securitisation_audit` — resolved per-exposure
  lookup (one row per securitised exposure carrying residual_pct,
  pool_allocations struct list, audit_status).
- `ClassifiedExposuresBundle.securitisation_audit` — pass-through.
- `CRMAdjustedBundle.securitisation_audit` — pass-through.
- `AggregatedResultBundle.securitisation_summary` — per-pool grouping
  (`pool_reference`, `exposure_count`, `total_ead`,
  `total_rwa_placeholder`, `total_expected_loss`).
- `AggregatedResultBundle.securitisation_audit` — per-exposure
  reconciliation (`exposure_reference`, `parent_ead`, `residual_ead`,
  `securitised_ead`, `reconciliation_delta`, `audit_status`).

The `total_rwa_placeholder` column is a memorandum value computed as
`standard_rwa × allocation_pct`. It is **not** regulatory capital — the
actual securitisation-framework RWA (SEC-SA / SEC-IRBA) lands in phase 2.

## Pipeline position

```
Loader → SecuritisationAllocator → HierarchyResolver → Classifier
       → CRMProcessor → RealEstateSplitter → SA/IRB/Slotting Calculators
       → OutputAggregator
```

The allocator runs immediately after the loader. It does **not** scale
any input amounts — its sole job is to resolve the allocations table
into the per-exposure columns and emit the audit frame. Every other
pipeline stage runs unmodified; the new columns ride through.

## Scope of the assessment

- **Shared collateral re-allocation**: counterparty-level or facility-
  level collateral that the CRM stage pro-rates across multiple
  exposures of the same counterparty does **not** re-allocate to the
  un-securitised siblings when one exposure is securitised. The CRM
  stage runs on the full inputs; only the multiplier at the aggregator
  reflects securitisation. For single-exposure metrics with directly-
  attached collateral this is mathematically equivalent to pro-rata
  scaling (linearity argument above); for shared collateral it
  understates the residual book's secured ratio. Fixing this properly
  requires re-running the CRM allocation against the residual amounts —
  deferred to phase 2.
- The firm assesses the legal, operational and risk-transfer conditions, including any required supervisory permission. Its assertions must be supported by its files. The calculator verifies the supplied inventory and monetary treatment.
- Firms supply assessed SEC-SA, SEC-IRBA and SEC-ERBA position RWEA. The per-pool `total_rwa_placeholder` remains a memorandum of the removed underlying credit RWEA. The ledger's retained positions supply the amount for the own-funds return.

## References

- **CRR Art. 109** — gateway to the securitisation framework.
- **CRR Art. 244** — traditional securitisation, significant risk transfer.
- **CRR Art. 245** — synthetic securitisation.
- **CRR Art. 246** — early-amortisation operational safeguards.
- **CRR Art. 248–264** — securitisation RWA framework (phase 2).
- **PRA PS1/26 Art. 147A(1)(j)** — retained positions are outside the ordinary credit IRB approach.
- The PRA Securitisation (CRR) Part sets the recognition routes in Articles 244 and 245. [PS3/26 instrument](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy/pra-rulebook-instruments-2026.pdf#page=512)
