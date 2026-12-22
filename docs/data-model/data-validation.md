# Data Validation Guide

This guide explains how data validation works in the RWA calculator, the complete set of
validation functions, and how to troubleshoot data issues.

> **Source of truth**: All validation utilities are in `src/rwa_calc/contracts/validation.py`.
> Valid value constraints are defined in `COLUMN_VALUE_CONSTRAINTS` in `src/rwa_calc/data/schemas.py`.

## Overview

The RWA calculator validates input data at three points:

1. **Load-time schema seal** — every raw table is conformed to its loader edge contract
   (`contracts/edges.py`, `RAW_TABLE_EDGES`). Missing required columns become typed nulls
   plus a `DQ001` error; declared columns are cast to their declared dtype. This is what
   makes the bundle's *shape* trustworthy, so nothing downstream re-checks it.
2. **Input-domain gate** — categorical and numeric column domains, repeated keys, broken
   links, and values the run ignores or fills in, run by
   `validate_bundle_values()` at both pipeline entries (the file loader, and
   `PipelineOrchestrator.run_with_data` for in-memory bundles).
3. **Output-bounds gate** — `validate_aggregated_bundle()` at the pipeline exit, checking
   the regulatory bounds on the aggregated results frame.

Validation never raises: every issue becomes a `CalculationError` on the result bundle.

!!! note "Schema-shape validators were removed"
    `validate_schema()`, `validate_schema_to_errors()`, `validate_required_columns()`,
    `validate_raw_data_bundle()` and `validate_resolved_hierarchy_bundle()` were deleted in
    Phase 0 of the test-space correctness plan. They ran *after* the edge seal, which
    already injects missing columns and casts dtypes, so neither of their limbs could fire —
    they were guard-shaped dead code with green unit tests. Use the loader's `DQ001` errors
    for missing required columns; a producer stage breaking its own output contract raises
    `EdgeContractViolation` instead.

---

## Business Rule Validators

These four functions add boolean validation flag columns to LazyFrames without
materialising data; the flag columns follow the naming convention `_valid_{column_name}`.
They are driven on the bundle path by `_validate_numeric_ranges()`, the private collector
inside `validate_bundle_values()` that turns those flags into row-named `CalculationError`s
(one `.collect()` per table, capped at five sampled rows per column plus an omitted-count
summary). Call them directly when you want the flags rather than the errors.

### `validate_non_negative_amounts()`

Adds validation flag columns for non-negative amount checks.

```python
from rwa_calc.contracts.validation import validate_non_negative_amounts

validated = validate_non_negative_amounts(
    lf=loans,
    amount_columns=["drawn_amount", "limit"],
    context="loans"
)
# Adds _valid_drawn_amount and _valid_limit boolean columns
```

**Returns:** `pl.LazyFrame` — with added `_valid_{col}` flag columns.

### `validate_pd_range()`

Validates that PD values are in [0, 1]. The lower bound is **closed**: CRR Art. 160(1)
floors the PD of "an exposure to a corporate or an institution" and has no
central-government / central-bank limb, so the CRR rulepack carries
`pd_floors["sovereign"] = 0` and a PD of exactly 0 is an admissible sovereign IRB input.

```python
from rwa_calc.contracts.validation import validate_pd_range

validated = validate_pd_range(lf=ratings, pd_column="pd", min_pd=0.0, max_pd=1.0)
valid_ratings = validated.filter(pl.col("_valid_pd"))
```

**Returns:** `pl.LazyFrame` — with `_valid_pd` column.

### `validate_lgd_range()`

Validates that LGD values are in [0, 1.25]. The upper bound exceeds 1.0 because LGD
can legitimately exceed 100% in certain Basel scenarios.

```python
from rwa_calc.contracts.validation import validate_lgd_range

validated = validate_lgd_range(lf=exposures, lgd_column="lgd", min_lgd=0.0, max_lgd=1.25)
```

**Returns:** `pl.LazyFrame` — with `_valid_lgd` column.

### `validate_ccf_modelled()`

Validates that modelled CCF values are in [0.0, 1.5]. Null values are treated as valid
since the field is optional. The 150% cap accommodates Retail IRB CCFs that can exceed
100% due to additional drawdown behaviour during stress.

```python
from rwa_calc.contracts.validation import validate_ccf_modelled

validated = validate_ccf_modelled(lf=facilities, column="ccf_modelled")
# Adds _valid_ccf_modelled boolean column
```

**Returns:** `pl.LazyFrame` — with `_valid_ccf_modelled` column.

!!! note "Risk-type validation lives in the data layer"
    Input `risk_type` values are validated by the bundle-level value validation
    below (`COLUMN_VALUE_CONSTRAINTS` in `data/schemas.py` defines
    `VALID_RISK_TYPES_INPUT` and `RISK_TYPE_SYNONYMS`), and short codes are
    normalised inside the CCF lookup (`engine/ccf.py::_normalize_risk_type`,
    using `RISK_TYPE_SYNONYMS` from `data/schemas.py`). The former
    standalone `validate_risk_type()` / `normalize_risk_type()` helpers were
    dead code and have been removed.

---

## Column Value Validation

These functions check actual data values against allowed sets. They are the only
validation functions that materialise data (call `.collect()`).

### `validate_column_values()`

Validates that all non-null values in a column belong to a set of allowed values.
Performs case-insensitive comparison. Groups invalid values by distinct value with counts.

```python
from rwa_calc.contracts.validation import validate_column_values
from rwa_calc.data.schemas import VALID_ENTITY_TYPES

errors = validate_column_values(
    lf=counterparties,
    column="entity_type",
    valid_values=VALID_ENTITY_TYPES,
    context="counterparties"
)

for error in errors:
    print(f"Invalid value '{error.actual_value}' found {error.message}")
```

**Returns:** `list[CalculationError]` — with code `ERROR_INVALID_COLUMN_VALUE`,
severity `WARNING`, category `DATA_QUALITY`.

### `validate_bundle_values()`

Validates all categorical column values across an entire `RawDataBundle` in one call.
Uses the `COLUMN_VALUE_CONSTRAINTS` registry from `data/schemas.py` by default.

```python
from rwa_calc.contracts.validation import validate_bundle_values

# Using default constraints from COLUMN_VALUE_CONSTRAINTS
errors = validate_bundle_values(bundle)

# Or with custom constraints
custom_constraints = {
    "counterparties": {"entity_type": {"corporate", "institution"}},
}
errors = validate_bundle_values(bundle, constraints=custom_constraints)
```

The function validates these tables (when present in the bundle):

| Table | Validated Columns |
|-------|-------------------|
| `facilities` | `seniority` |
| `loans` | `seniority` |
| `contingents` | `seniority`, `bs_type` |
| `counterparties` | `entity_type` |
| `collateral` | `collateral_type`, `property_type`, `issuer_type`, `valuation_type`, `beneficiary_type` |
| `provisions` | `provision_type`, `beneficiary_type` |
| `ratings` | `rating_type` |
| `specialised_lending` | `sl_type`, `slotting_category` |
| `equity_exposures` | `equity_type` |
| `guarantees` | `beneficiary_type` |
| `facility_mappings` | `child_type` |
| `ccr.trades` | `transaction_type`, `asset_class`, `commodity_type`, `credit_quality` |
| `sft.trades` | `mpor_floor_category` |

The two CCR / SFT keys are the names `bundle_frames()` registers the nested
frames under. Until review CC-06 (2026-11) they were keyed `trades` /
`sft_trades`, matched no frame, and validated nothing.

#### Values the run ignores or fills in

Some supplied values change nothing, and some empty ones are read as a value. Both used
to happen without a word. Three findings now say so, and coded values are rewritten to
one spelling before anything reads them.

| Code | Severity | Trigger | What the run does |
|------|----------|---------|-------------------|
| `DQ025` | WARNING | A value other than the default in a field this version accepts but does not apply (`data/schemas.py::NOT_APPLIED_COLUMNS`), or a property fact (`property_ltv`, `property_type`, `is_adc`) on a `collateral` row that is not real estate | Ignores the value. The message says what happens in its place and what to do |
| `DQ026` | WARNING | A file column no schema declares | Drops the column. One that is close to a declared column the file lacks is reported by itself with that name: `nominal_amout` beside a missing `nominal_amount`. The rest share one warning per table |
| `DQ027` | WARNING, or ERROR where the empty value lowers RWA | An empty value the run replaces with a reading of its own (`data/schemas.py::UNSTATED_INPUTS`) | See the second table below |

`DQ025` covers these fields:

| Table | Field | What happens |
|-------|-------|--------------|
| `collateral` | `credit_event_reduction` | The restructuring cut of Art. 216(1) applies to credit protection. Set `includes_restructuring` on the guarantee |
| `ccr.trades` | `delta` | The supervisory delta is calculated from the trade's own terms (Art. 279a) |
| `ccr.trades` | `payment_leg_index_id` | A basis transaction stays in its ordinary hedging set (Art. 277a(2) is not applied) |
| `ccr.margin_agreements` | `is_segregated_im` | Leave segregated posted margin out of `nica` |
| `ccr.ccr_collateral` | `haircut_override` | The supervisory haircuts of Art. 224 are used |
| `ccr.failed_trades` | `is_repo_or_sec_lending`, `system_wide_failure_waiver` | The row is charged. Leave such trades out of the table |
| `ccr.failed_trades` | `is_immaterial`, `elect_cet1_deduction` | The row keeps the Art. 379 Table 2 treatment |

`DQ027` covers these empty values. A null that means "does not apply" is not reported,
and nor is one with a finding of its own (`loans.drawn_amount` `DQ001`,
`facilities.limit` `HIE006`, `collateral.currency` `CRM023`, `risk_type` `DQ016`,
`property_ltv` `RE006`, a derivative `notional` `CCR035` / `CCR038`).

| Table | Empty value | How it is read | Severity |
|-------|-------------|----------------|----------|
| `facilities`, `loans`, `contingents`, `guarantees`, `provisions`, `equity_exposures` | `currency` | The reporting currency, with no conversion and no mismatch | WARNING |
| `facilities`, `loans`, `contingents` | `maturity_date`, with no other maturity stated, on a run given `model_permissions` | 2.5 years on an IRB exposure | WARNING |
| `contingents` | `nominal_amount` | No exposure value | ERROR |
| `collateral` | `market_value`, with no `pledge_percentage` | Worth nothing as protection | WARNING |
| `collateral` | `residual_maturity_years` on a debt security, with no `maturity_date` | The haircut of the longest maturity band | WARNING |
| `guarantees` | `amount_covered`, with no `percentage_covered` | Covers nothing | WARNING |
| `guarantees` | `maturity_date` | Protection that lasts as long as the exposure (Art. 238) | WARNING |
| `provisions` | `amount` | No provision | WARNING |
| `ratings` | `pd` on an internal rating, on a run given `model_permissions`. Not asked where every exposure of the counterparty states its own loss estimate (`el_estimate` or `el_dilution_estimate`), because a purchased receivables pool takes its PD from that, or where the counterparty is in `specialised_lending`, because slotting reads a category and not a PD | No internal rating: the exposures it covers are standardised | WARNING |
| `ratings` | `cqs` on an external rating | Unrated | WARNING |
| `equity_exposures` | `fair_value` and `carrying_value` | No exposure value | ERROR |
| `ccr.trades` | `maturity_date` | No add-on for an interest-rate or credit trade, the shortest maturity factor for any other | ERROR |
| `ccr.failed_trades` | `working_days_past_due`; the settlement price or market value of a delivery-versus-payment trade | Not charged | ERROR |
| `sft.trades` | `notional` | No exposure value | ERROR |

Each finding counts the rows and names the first five by the table's key.

**Letter case and padding.** The gate compares coded values whatever their letter case.
About half of the calculation compared exactly, so `Subordinated` passed the gate and lost
the 150% subordinated debt weight. `contracts/input_spelling.py::normalise_input_spelling`
now rewrites a coded value that differs from a permitted one only in letter case or
surrounding blanks, and upper-cases currency and country codes, at both pipeline entries
and before the gate. A value that matches nothing is left as supplied, so `DQ006` still
quotes it.

**Repeated rows.** `DQ004` (ERROR) covers every table in `TABLE_UNIQUE_KEYS`: the lending
tables, `counterparties`, `collateral`, `specialised_lending`, `equity_exposures`,
`ciu_holdings` (on fund and holding together) and each CCR and SFT table. From
`specialised_lending` on, a repeated row is joined or counted once per row, so its exposure
is multiplied.

#### SA-CCR trade inputs priced with a fallback — CCR021 / CCR022 / CCR023

A missing or unrecognised SA-CCR risk input used to give its netting set a
silently zero add-on (or drop the trade). The engine now prices each one
conservatively (`engine/ccr/risk_categories.py`,
`engine/ccr/sa_ccr.py::attach_orphan_trade_netting_sets`) and the input gate
reports it — one row-named **ERROR** per trade (up to five per finding, then a
summary carrying the omitted count), category `DATA_QUALITY`
(`contracts/ccr_input_checks.py`). Matching is case-insensitive, exactly as in
the engine, so `"Interest_Rate"` or `"ig"` is recognised and raises nothing.

| Code | Trigger (derivative trades; SFT rows are CCR020's) | Engine treatment |
|------|---------------------------------------------------|------------------|
| `CCR021` | `asset_class` null or not one of `interest_rate`, `fx`, `credit`, `equity`, `commodity`, `other` (CRR Art. 277(1)) | Priced in the other-risks category (Art. 280f, SF 8%) as its own hedging set |
| `CCR022` | Credit trade with `credit_quality` null or outside `IG` / `HY` / `NON_RATED`; commodity trade with `commodity_type` null or outside the five buckets (Art. 277a(1)(c)/(e), Art. 280) | Highest factor of the table: single-name `NON_RATED` (6%), index `HY` (1.06%), commodity `ELECTRICITY` (40%) |
| `CCR023` | `netting_set_id` names no row in `ccr.netting_sets` | Priced as its own non-enforceable netting set with no counterparty (unrated fallback weight, α 1.4; Art. 274(1)). An entity-scoped run (reporting entity set) keeps trades only through their netting set's booking, so it excludes the trade |

The same gate raises **CCR035** (WARNING, one row-named entry per trade up to
five, then a summary): an `equity` or `commodity` derivative trade (matched as
above) whose `market_price` or `number_of_units` is null. Without the product
of the two, the trade is read as "contractually expressed as a notional amount"
and its `|notional|` is the adjusted notional — CCR (CRR) Part
Art. 279b(1)(c)'s own second limb, so a warning rather than an error: the engine
cannot see the contract's form. Before P1.406 the null product left the trade
out of the equity / commodity add-on with no finding
(`contracts/ccr_input_checks.py::ccr_notional_limb_findings`). Being the rule's
value, the notional nets like any other: where it offsets a trade in its hedging
set the netting set's add-on falls. Where that notional is 0 or null too, neither
limb gives the trade an adjusted notional and it adds nothing to its add-on; the
gate then raises **CCR038** (ERROR, same sampling) in place of CCR035 — the
common shape is a unit-priced trade's 0.0 placeholder notional with
`number_of_units` or `market_price` missing. Every other
risk category raises the same **CCR038** where its limb of Art. 279b(1) has no
notional to take (P1.506): an `interest_rate` or `credit` trade with a 0 or null
`notional`, an `fx` trade whose leg under limb (b) has none, and an `other` or
unrecognised trade with neither a `notional` nor a price and units. Which FX leg
the rule takes depends on the reporting currency, so the configured call raises
these.

It also reports an `fx` derivative trade (matched as above) whose
`notional_leg2` is null and whose value is not the rule's, one row-named entry
per trade up to five per code, then a summary
(`contracts/ccr_input_checks.py::ccr_fx_second_leg_findings`). The engine takes
the trade's first-leg notional (at spot) as its Art. 279b(1)(b) adjusted
notional and, for a reported trade, makes it its own FX hedging set
(Art. 277a(1)(b)), so it offsets none of the netting set's other FX trades. A
trade whose stated `currency_leg2` is the reporting currency (and whose
`currency` is not) is not reported: rule (ii) takes "the notional amount of the
other payment leg", the first leg at spot, so the missing notional is never
needed and the trade nets in its pair.

| Code | Severity | Trigger | Reading |
|------|----------|---------|---------|
| `CCR036` | WARNING | `notional_leg2` and `currency_leg2` both null | A transaction of one payment leg, whose adjusted notional is the contract notional (rule (i)); a warning because the engine cannot see the contract's form, and with no second currency the trade states no pair to share |
| `CCR037` | ERROR | `currency_leg2` stated and not the reporting currency (or both legs in it), `notional_leg2` null | The input names a second payment leg whose notional rule (ii) / (iii) needs and is unknown; the first leg's notional stands in for it as an estimate. Reads `CalculationConfig.base_currency`, so it is raised by the configured pipeline-entry call only (as DQ020) |

Before P1.406 such a trade priced at zero when its first leg was in the
reporting currency, and otherwise netted in the pair's hedging set, with no
finding; read as one payment leg in the pair's hedging set it could offset a
real forward on the pair to zero.

#### SA-CCR collateral, CSA terms and reporting currency — CCR024 / CCR025 / CCR026

Raised by the `ccr_sa_ccr` and `sft_fccm` stages rather than the input gate,
because two of them need the run configuration (the reporting currency, the
haircut table). Each is built from the same `engine/ccr` expression that prices
the netting set (`engine/ccr/findings.py`) and decoded in
`contracts/ccr_collateral_checks.py`: up to five row-named errors per finding,
then a summary carrying the omitted count, category `DATA_QUALITY`.

| Code | Severity | Trigger | Engine treatment |
|------|----------|---------|------------------|
| `CCR024` | WARNING | A `ccr.ccr_collateral` item that is not Art. 197 eligible financial collateral (non-financial type, debt security below the Art. 197(1)(b)/(d) credit quality, equity without `is_main_index`, credit-linked note), or one pledged against a non-enforceable netting set holding several trades (CCR (CRR) Part Art. 276(1)(a)/(b), Art. 274(1)) | Left out of VM and NICA: no relief if received, no exposure if posted. A single-trade non-enforceable set's collateral follows its synthetic netting set |
| `CCR025` | WARNING | A netting set and the margin agreement it names both state `margin_threshold`, `minimum_transfer_amount`, `nica` or `mpor_days`, with different values (Art. 275(2), Art. 285) | The conservative value: the larger TH / MTA / MPOR, the smaller signed NICA |
| `CCR026` | ERROR | A CCR trade, CCR collateral item, SFT or SFT collateral item whose `currency` is null or has no `fx_rates` row (with a non-null rate) to the reporting currency (Art. 279b(3), Art. 275; CRR Art. 223(5)) | Amounts used unconverted (the FXConverter's own treatment of a missing rate); the netting set's exposure value is not in the reporting currency |
| `CCR026` | ERROR | An FX trade with a second payment leg whose `currency_leg2` is null or has no rate (field `currency_leg2`; Art. 279b(1)(b), 279b(3)) | The leg enters the Art. 279b(1)(b) adjusted notional unconverted and the larger of the two legs is taken, so the missing rate does not leave the trade's adjusted notional null (before P1.406 it did, and the trade added nothing to the FX add-on, with no finding). The trade is then its own FX hedging set, so the estimate offsets none of the pair's other trades |

A collateral item naming no netting set at all is the `ccr.ccr_collateral`
foreign key's `DQ005` (below), not `CCR024`.

#### CCR / SFT obligor links — DQ005 / DQ001

`TABLE_FOREIGN_KEYS` also declares the CCR and SFT obligor links, read by
`validate_referential_integrity()`: `ccr.netting_sets.counterparty_reference`,
`sft.trades.counterparty_reference`, `ccr.failed_trades.counterparty_reference`
and `ccr.default_fund_contributions.ccp_reference`, each against
`counterparties.counterparty_reference`. An unresolvable reference keeps its
row (the synthetic CCR / SFT / settlement / default-fund row is still priced,
with every obligor attribute null) and raises `DQ005`; a null one raises `DQ001`.
`ccr.ccr_collateral.netting_set_id` is declared against
`ccr.netting_sets.netting_set_id` the same way: an item naming no netting set is
not recognised and raises `DQ005`.

#### Protection links — DQ005 / DQ001

Collateral, guarantees and provisions name the exposure they protect or reduce
with a **pair** of columns: `beneficiary_type` says which table
`beneficiary_reference` names. Each table carries its own
`PolymorphicForeignKey` in `TABLE_FOREIGN_KEYS`, and `guarantees.guarantor` is a
plain link to `counterparties.counterparty_reference`. A broken link never
re-prices the obligor; it silently withdraws relief — the item matches no
exposure, so it gives no CRM relief (collateral, guarantee) or no Art. 111
deduction (a specific adjustment) and no EL offset (provision), or, for an
unresolved guarantor, no substitution. These errors make that visible where the pointer names nothing
the input holds.

!!! warning "A `counterparty` or `facility` pointer is resolved against its table, not its exposures"
    A `counterparty`-level item is spread over the exposures whose own
    `counterparty_reference` it names, and a `facility`-level item over the
    exposures mapped under the facility or its sub-facilities. The gate checks the reference against
    `counterparties` / `facilities` (and `facility_mappings` parents), so a
    pointer at a counterparty or facility that exists but holds no exposure —
    the guarantor itself, an empty facility with no limit — passes, and the item
    gives no relief with no finding. Measured under both regimes on a
    GBP 1,000,000 loan: a guarantee at `counterparty` / the guarantor, or at
    `facility` / a facility with no children and no limit, leaves its RWA at
    1,000,000.

The valid universe follows what each table's CRM consumer resolves, not the
shared vocabulary:

| `beneficiary_type` | Resolves against | `collateral` | `guarantees` | `provisions` |
|---|---|---|---|---|
| `loan`, `contingent`, `exposure` (direct) | loan **and** contingent references | yes | yes | yes |
| `facility` | `facilities.facility_reference`, or a `facility_mappings.parent_facility_reference` | yes | yes | yes |
| `counterparty` | `counterparties.counterparty_reference` | yes | yes | yes |
| `guarantee` | `guarantees.guarantee_reference` | yes (the Art. 191A(2)(e)(i) look-through)¹ | **no** — dropped | **no** — dropped |
| null or unrecognised | — | read as a direct pointer | **dropped** | **dropped** |

The generated provision example includes three general credit risk adjustments tagged to
`BOOK_CORP_LENDING` (£500,000), `BOOK_SME_LENDING` (£100,000) and `BOOK_RETAIL`
(£75,000). These book identifiers do not resolve on the counterparty edge. They raise
DQ005 and block filing. Allocating a book provision requires an approved attribution to
the supported beneficiary keys at the reporting date.

¹ The level checks the reference, not the election. The item is re-anchored
onto the guaranteed exposure only when that guarantee elects `funded_only`;
under any other election the firm takes the guarantee alone (PS1/26
Art. 191A(2)(e), last sentence), so the item reaching no exposure is the
treatment rather than a broken link, and it is not reported.

- A direct type is **type-agnostic**: the CRM stage joins every direct pointer on
  the unified `exposure_reference`, so a `loan`-typed pointer at a contingent is
  applied and is not an orphan. The one exception is a reference two exposure
  namespaces share (`DQ019`, see [input schemas](input-schemas.md)). There the
  hierarchy stage re-keys the loan / contingent rows **and** every pointer whose
  `beneficiary_type`, stripped and lower-cased, is `loan` or `contingent` to
  `<reference>#<type>`, before any CRM step reads them. So:

    - a `loan`- or `contingent`-typed pointer resolves only to the input row of
      **its own** type, and never to a row the engine mints under the bare
      reference. Measured under both regimes: a contingent named `F1_UNDRAWN`
      collides with facility F1's undrawn row, and a guarantee or cash link
      typed `loan` at `F1_UNDRAWN` is re-keyed to `F1_UNDRAWN#loan`, reaches
      nothing and is `DQ005` / `CRM010` (ERROR; RWA 2,500,000 against 1,500,000
      with the pointer typed `contingent`);
    - an `exposure`-typed, null-typed or otherwise-typed pointer keeps the bare
      reference, so it reaches the minted rows of that name (the undrawn row
      above: RWA 2,000,000, no finding) and no input row — `DQ005` where nothing
      else carries the name;
    - the re-key reads the type **stripped** and the CRM stage does not, so a
      collateral item or link typed `' loan'` is re-keyed to `X#loan` and then
      read as an unrecognised type, which on those tables is a direct pointer:
      it secures loan `X` (no `DQ005`; `DQ006` still names the spelling). On a
      guarantee or provision the same type is dropped — `DQ005` on
      `beneficiary_type`.
- A direct pointer at a derivative or SFT netting set's `ccr__<netting_set_id>`
  resolves, because the CRM stage's direct join reaches that minted row too. A
  guarantee or provision there is applied. Collateral at a `ccr__` row mitigates
  nothing — a netting set's exposure value already reflects its collateral (CRR
  Art. 223(5A); PS1/26 Art. 191A(4)) — and the CRM stage reports that itself as
  `CRM025`, so the gate does not report it again.
- A direct pointer at one of a facility's undrawn rows resolves only where the
  input shows the hierarchy stage will mint that row, because only then does
  the item reach anything. The rows, read off the forest the hierarchy stage
  repairs `facility_mappings` into (not off the raw mappings: a sub-facility
  mapped under two parents keeps only the lower-referenced one, `DQ021`, so the
  other is standalone again, and every member of a facility-to-facility cycle
  becomes a root, `DQ022` — standalone unless a facility outside the cycle is
  mapped under it; a sub-facility's root is the facility its kept edges lead
  to, at most ten levels up, as the hierarchy stage's root lookup walks them —
  the gate collects the facility-to-facility edges, which are few, and repairs
  them exactly as the engine does):

    | Facility | Rows the engine mints | When |
    |---|---|---|
    | Root or standalone, one member | `<facility_reference>_UNDRAWN` | its `limit` exceeds what it uses: its loans' `drawn_amount` (a negative one only under a `netting_agreement_reference`) plus its contingents' `nominal_amount` (floored at 0) |
    | Root or standalone, a **Facility Share** (its owner and its drawings' counterparties number more than one) | `<facility_reference>_UNDRAWN@<member>` per member, each carrying the whole headroom — no plain row | as above |
    | **Multiple Option Facility** (a root with sub-facilities) | `<root>_UNDRAWN_<sub>` per sub-line and `<root>_UNDRAWN_RESIDUAL` | the umbrella's headroom `P` (its limit less every drawing rolled up to it) is spread over the sub-lines that take part — a `facilities` row, a risk type, and committed unless the umbrella is uncommitted or has no limit — each up to its own headroom `h` (its limit less the drawings mapped to it); the residual keeps what is left |
    | Sub-facility | none | — |

  The waterfall orders the sub-lines by their SA conversion factor, a regime
  value the gate does not read, so it decides only what the order cannot
  change: a sub-line with headroom is reached when `P` exceeds the other
  sub-lines' headroom together (or the umbrella has no limit), and the residual
  is minted when `P` exceeds all of it (never with no limit). Measured under
  both regimes: a GBP 5,000,000 guarantee or cash link at an MOF's
  `_UNDRAWN_<sub>` or `_UNDRAWN_RESIDUAL` row is applied (RWA 1,500,000 ->
  1,250,000), as is a GBP 100,000 one at a Facility Share's riskiest candidate
  (2,250,000 -> 2,175,000), and none of them is reported; one at a fully drawn
  facility's row, at an MOF's or a Facility Share's plain `_UNDRAWN` row, or at
  a sub-line or member the facility does not have moves no RWA and is `DQ005`
  (ERROR). A Facility Share's candidates are each priced and the aggregator
  keeps the riskiest (`docs/plans/facility-share-riskiest-member.md`), so an
  item on a candidate that ends up less risky than another member's is applied
  to a row the aggregator then drops: no RWA moves, by that policy rather than
  through a broken link, and it is not reported. Where the input cannot settle
  it — a drawing or sub-facility in another currency than the facility, netted
  at the run's FX rates; a drawing also mapped under another root, which the
  hierarchy stage keeps under the root of its lowest-referenced parent only
  (the gate does not yet net it under that root alone, so it reports either
  root's rows as unsettled — conservative, not exact); a drawing whose mapping pair
  still carries different `child_type`s among the rows the hierarchy stage
  keeps (below); or an umbrella
  whose headroom does not cover the sub-lines' together, so which of them it
  reaches turns on their order — the finding is a `DQ005` **WARNING** saying
  so. A direct pointer at a minted row is
  not a documented input: to protect a facility's undrawn commitment, point at
  the facility (`beneficiary_type` `facility`).

  **A mapping pair listed more than once.** The hierarchy stage reads a
  drawing's mappings one `child_type` at a time, after re-keying a loan and a
  contingent that share a reference (`DQ019`) to `<reference>#loan` /
  `<reference>#contingent`. So a `(child_reference, parent_facility_reference)`
  pair that carries **one** type is read once however often it is listed, and
  a loan and a contingent sharing a reference under one facility are two
  pairs, both netted: measured under both regimes, loan `X` and contingent `X`
  (GBP 1,000,000 each) under a facility of GBP 1,500,000 leave no undrawn row,
  so a guarantee or cash link at `F1_UNDRAWN` reaches nothing (RWA 2,000,000)
  and is `DQ005` / `CRM010` (ERROR), in either row order and with a null-typed
  copy of the pair beside them. A pair that carries **more than one** type — a
  typed row and a null- or unrecognised-typed copy, or a loan and a
  sub-facility sharing a reference — is read either way: the engine keeps one
  row of the pair and then filters on the type, and which row survives turns
  on the query plan, not on the input. Measured on the same mappings, a
  Facility Share whose drawing is also listed with a null type is read as a
  share in a book carrying a guarantee (a GBP 100,000 guarantee on the riskiest
  candidate gives RWA 2,175,000) and as no share in one carrying a cash link
  (RWA 2,500,000, the link reaching nothing). Every row such a facility mints
  is therefore unsettled — a `DQ005` / `CRM010` **WARNING** — and the fix is in
  the input: list each pair once, with its type.

  The types are counted on the rows the hierarchy stage keeps, not on the
  mappings as supplied: before any pair is de-duplicated it replaces every
  `facility`-typed row by the repaired forest (a sub-facility keeps its
  lowest-referenced parent, `DQ021`; a cycle member loses its own edge,
  `DQ022`), and keeps a loan or contingent mapped under more than one root
  under the root of its lowest-referenced parent only. A type that only a
  dropped row carries does not unsettle the pair, and the engine's reading is
  fixed. Measured under both regimes: sub-facility `X` (GBP 1,000,000) mapped
  under `P` and `Q` (GBP 2,000,000 each) keeps `P`, so loan `X` mapped under
  `Q` is read under `Q` alone; drawn 2,000,000 it leaves no `Q_UNDRAWN` and a
  guarantee or link there is an **ERROR** (RWA 3,000,000), drawn 500,000 it
  leaves 1,500,000 that the item covers and nothing is reported (RWA
  1,500,000). Likewise a contingent mapped under `B`, and listed again with a
  `loan` type under `A` and `B`, is read under `B` alone.
- A pointer at a settlement-risk (`ft__<failed_trade_id>`) or CCP default-fund
  (`dfc__<contribution_id>`) row is `DQ005`. Those rows are own-funds
  requirements, not credit exposures: the CRM stage gives them no collateral,
  guarantee or provision, so the item reaches nothing.
- A `facility` pointer resolves against a facility the `facility_mappings` name
  as a parent even when its `facilities` row is missing, because the CRM stage
  spreads a facility-level item over the exposures mapped to it.
- A collateral item listed in `collateral_links` is **allocated** by its links,
  not by its own `beneficiary_type` / `beneficiary_reference` — the link
  allocator drops the item from the pass-through and rebuilds it from the link
  rows — so for a plain linked item that pair is not checked (its links are, by
  `CRM010`). One other step still reads the pair, and takes the row out of the
  frame the allocator sees; the finding says the item is listed in
  `collateral_links` and names the step:

    | The item | Read by | What a pair naming nothing does | Severity |
    |---|---|---|---|
    | `collateral_type` `cash` / `deposit` with a non-null `held_by_counterparty_reference` | the third-party-deposit split (Art. 232(1)), CRM step 3.65 | the deposit is treated as a guarantee by the holder on the exposures this pair names only — its links are never used: the CRM stage drops them and reports each linked deposit as `CRM032` (WARNING), whatever the pair says (P1.494). A reference also stated on a non-deposit row (`DQ004`) keeps its links for that row | ERROR |

  The own-issue gate (`CRM015`, Art. 207(2)) reads a listed item through its
  links (P1.501, `engine/crm/own_issue.py`). A link to the issuer, or to a member
  of its group, is dropped and named; the item's value goes to its other links.
  An item with no link left gives no relief, and its own pair is not read in
  their place.

  **A linked `real_estate` item is read through its links.** With link
  splitting on, the hierarchy stage's property enrichment — the coverage that
  classes an exposure as secured by real estate, the LTV join and the derived
  LTV — reads a view in which each such item is one row per link, and its own
  pair is dropped (P1.450, `engine/hierarchy/re_links.py`). So its own pair is
  the allocator's alone and is **not** checked, a supplied `property_ltv`
  included; its links are, by `CRM010`. Measured under both regimes on one
  GBP 1,000,000 residential property linked to a GBP 500,000 mortgage L1: a
  null or stale own pair leaves L1 secured (RWA 175,000 under CRR, 100,000
  under Basel 3.1), exactly as an own pair naming L1 does, and nothing is
  reported; one GBP 2,000,000 property linked to two GBP 500,000 mortgages
  secures both (175,000 / 100,000 each) whether its own pair names one of
  them, the borrower or nothing. With splitting off the same pair is a plain pointer — L1 is
  weighted as unsecured (375,000 under both regimes) — and is an ERROR. The
  link view takes `collateral_type` `real_estate` only, and so does the LTV join
  (P1.502): a `property_ltv` on any other type is ignored and reported (`DQ025`).

  **A pair that resolves is not enough for a third-party deposit.** It must name
  the exposure the deposit protects. The gate checks that the pair resolves, not
  that it names every exposure the unused links name.

  With `enable_collateral_link_splitting=False` the links table is ignored, and
  the gate's configured call checks every item's own pair like any other.
  Whether a listed item is superseded, still read or a plain pointer turns on
  that switch, so the configless file-loader call checks **no** item
  `collateral_links` lists and leaves it to the configured call — see
  [the file path](#configuration-dependent-findings-and-the-file-path) below.

| Code | Field | Trigger |
|------|-------|---------|
| `DQ005` | `beneficiary_reference` | The reference names no row of the level its type (or, on collateral, the direct fallback) resolves — including a facility undrawn row (`_UNDRAWN`, `_UNDRAWN@<member>`, `_UNDRAWN_<sub>`, `_UNDRAWN_RESIDUAL`) the engine will not mint |
| `DQ005` (WARNING) | `beneficiary_reference` | The reference names a facility undrawn row the input cannot confirm will be minted |
| `DQ005` | `beneficiary_type` | Guarantees / provisions: a type the table does not resolve — `guarantee` (an Art. 214 counter-guarantee is not supported, P7.29: name the counter-guarantor as `guarantor` directly on the exposure) or any unrecognised value — so the engine drops the row. An unrecognised value also raises `DQ006` (WARNING) for the spelling; the `DQ005` (ERROR) is for the consequence, which the warning alone would understate |
| `DQ001` | `beneficiary_type` | Guarantees / provisions: a null type, so the row names no level and is dropped |
| `DQ001` | `beneficiary_reference` | No reference supplied |
| `DQ005` / `DQ001` | `guarantor` | The guarantor names no counterparty / is null |

Each is an ERROR except the unsettled undrawn row above, which is a WARNING.
All are row-named by the table's key (`collateral_reference`,
`guarantee_reference`, `provision_reference`), and sampled per the `sample_cap`
contract. A level whose parent table was not supplied is skipped, as for every
declared link. `beneficiary_type` `exposure` is a valid value (it was reported
as `DQ006` before P5.52 although every consumer applies it).

The `collateral_links` table is resolved by the same machinery
(`COLLATERAL_LINK_BENEFICIARY`) but keeps its own code, **`CRM010`**: direct types
type-agnostically, a null or unrecognised type as a direct pointer, and a
`guarantee`-typed link reported — the look-through that honours that type
re-anchors the collateral table only, before links are expanded. A link's direct
level holds a facility's undrawn rows under exactly the rule above: resolved
where the engine will mint the row, `CRM010` (ERROR) where it will not (a fully
drawn facility, an MOF's or a Facility Share's plain row, a sub-line or member
the facility does not have), and a `CRM010` **WARNING** where the input cannot
settle it. It does **not** hold the
`ccr__<netting_set_id>` netting sets: the link allocator sizes each beneficiary's
demand on the loan-table pooling basis, where a CCR row demands nothing, so a link
there takes no share of the item — and, unlike a collateral-table pointer at a
netting set, no `CRM025` says so. That link is `CRM010`.

#### Configuration-dependent findings and the file path

The gate runs twice on the file path: `engine/loader.py` runs it with no
configuration and attaches its errors to the bundle, then the pipeline entry
runs it again with the run's `CalculationConfig` and keeps only the errors not
already there. Three of the findings above turn on the configuration, so — as
`DQ020` does — the configless call raises none of them, and the configured call
raises each in a sample of its own, so every other finding is sampled, counted
and worded identically by both calls and the de-duplication is exact:

- **A collateral item `collateral_links` lists.** With link splitting on it is
  superseded, or reported as still read by a named step; with it off its own
  pair is a plain pointer. The configless call checks no listed item.
- **A pointer at a facility undrawn row whose drawings or sub-facilities
  include one in another currency.** With `apply_fx_conversion` on the headroom
  turns on the run's rates (a `DQ005` / `CRM010` **WARNING**); with it off the
  amount nets at face value and the headroom decides as for any other (no
  finding, or an ERROR where none is left). The configless call reports
  neither.
- **A pointer at a facility undrawn row whose drawings or sub-facilities are
  booked or tagged differently from the facility.** A run with a
  `reporting_entity` drops the lending rows outside the submission — by
  `book_code`, and on a consolidated basis the rows tagged intragroup to a
  member — **before** the hierarchy stage nets any headroom
  (`engine/scope/resolver.py`), so such a facility can be fully drawn in the
  whole input and keep its headroom in the submission, or lose a Facility Share
  member or a sub-line. The configured call nets each facility over the rows
  the run keeps (the same registry and book mapping the scope stage reads,
  `contracts/reporting_scope.py`); measured under both regimes, BANK_A's solo
  run mints the undrawn row of a facility fully drawn by a loan BANK_B books,
  and a guarantee there moves RWA from 600,000 to 100,000 with no finding. A
  facility the run drops altogether is read off the whole input, as any input
  row out of scope is. The configless call reports none of these rows.

So the file path reports exactly what `run_with_data` on the same bundle
reports. A caller that runs `validate_bundle_values` alone, with no
configuration, does not see these findings.

**Performance:** Internally uses `_validate_table_columns_batched()`, which checks
every constrained column of a table in one plan; that plan, the table's declared-domain
aggregate and its other per-table checks are `_TableCheck`s that
`validate_bundle_values()` executes together in a single `pl.collect_all` for the whole
bundle (one materialisation per run instead of one per table per check), decoding them
in build order so the error list is unchanged.

**Returns:** `list[CalculationError]`

---

## Type Handling

Dtypes are not compared — they are **coerced**. The loader edge seal casts every declared
column to its declared dtype with `strict=False`, so an `Int32` column where the schema
declares `Int64` is simply cast. A value that cannot be cast (a `"1.5%"` string in a
`Float64` column) becomes null, and the column raises `DQ014` (ERROR); treat the
source feed's dtypes as part of the input contract.

A CSV file states no dtypes, so each column is typed from all of its rows. An empty
column takes the declared dtype and is not reported. A column of whole numbers with a
decimal in a late row is read as decimals. One amount that is not a number empties that
amount alone, and `DQ014` names its column.

---

## Validation in the Pipeline

The pipeline validates data at stage boundaries:

```
Load → [seal_lenient: DQ001 + DQ014 + DQ026 + dtype cast]
     → [normalise_input_spelling] → [scrub_non_finite_values: DQ011]
     → [validate_bundle_values: DQ004-DQ006/DQ010/DQ012/DQ025/DQ027/IRB001/IRB002/IRB003/IRB008/CRM009-011/CCR021-023]
     → Hierarchy → Classify → CRM → Calculators → Aggregate
     → [validate_aggregated_bundle: OUT001-004]
```

Stage-to-stage column contracts are enforced by the producer seal
(`contracts/edges.py`), not by bundle validators: a stage that fails to emit a declared
column raises `EdgeContractViolation` at its own exit, which is a programming error rather
than a data-quality one.

If validation fails, the pipeline:

1. **Accumulates errors** — Does not fail immediately
2. **Continues where possible** — Processes valid records
3. **Reports all issues** — Returns complete error list in the result bundle

---

## Common Validation Issues

### 1. Missing Column

```
[facilities] Missing column: 'risk_type' (expected type: String)
```

**Fix:** Add the missing column with a default value:

```python
facilities = facilities.with_columns(
    pl.lit("MR").alias("risk_type")
)
```

### 2. Type Mismatch

```
[loans] Type mismatch for 'drawn_amount': expected Float64, got String
```

**Fix:** Cast the column to the correct type:

```python
loans = loans.with_columns(
    pl.col("drawn_amount").cast(pl.Float64)
)
```

### 3. Invalid Categorical Values

```
[counterparties] Invalid value 'CORP' for entity_type (expected one of: corporate, ...)
```

**Fix:** Map invalid values to valid ones:

```python
counterparties = counterparties.with_columns(
    pl.col("entity_type").str.to_lowercase().replace({"corp": "corporate"})
)
```

### 4. Date Format Issues

```
[facilities] Type mismatch for 'maturity_date': expected Date, got String
```

**Fix:** Parse dates from strings:

```python
facilities = facilities.with_columns(
    pl.col("maturity_date").str.strptime(pl.Date, "%Y-%m-%d")
)
```

### 5. Invalid PD/LGD Values

```
PD value -0.01 is below minimum 0.0
LGD value 1.5 exceeds maximum 1.25
```

**Fix:** Clip values to valid ranges:

```python
data = data.with_columns(
    pl.col("pd").clip(0.0, 1.0),
    pl.col("lgd").clip(0.0, 1.25),
)
```

---

## Debugging Tips

### Inspect Schema Before Validation

```python
import polars as pl

lf = pl.scan_parquet("data/facilities.parquet")

print("Actual schema:")
for name, dtype in lf.collect_schema().items():
    print(f"  {name}: {dtype}")
```

### Compare Expected vs Actual

```python
from rwa_calc.data.schemas import FACILITY_SCHEMA

expected_cols = set(FACILITY_SCHEMA.keys())
actual_cols = set(lf.collect_schema().names())

print(f"Missing columns: {expected_cols - actual_cols}")
print(f"Extra columns: {actual_cols - expected_cols}")
```

### Check Value Distributions

```python
pd_stats = ratings.select([
    pl.col("pd").min().alias("min"),
    pl.col("pd").max().alias("max"),
    pl.col("pd").mean().alias("mean"),
    pl.col("pd").null_count().alias("nulls"),
]).collect()
print(pd_stats)
```

---

## Next Steps

- [Input Schemas](input-schemas.md) — Complete schema definitions
- [Data Flow](../architecture/data-flow.md) — How data moves through pipeline
- [Error Handling](../api/contracts.md#error-handling) — Error types and handling
