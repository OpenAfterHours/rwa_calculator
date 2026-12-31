# COREP Reporting

The RWA Calculator generates COREP (COmmon REPorting) credit risk templates for regulatory
submissions. These templates follow the EBA DPM taxonomy as defined in Regulation (EU) 2021/451.

The results ledger carries the firm’s model-permission and floor-applicability decisions on each exposure. A supplied model-permissions register takes precedence over configuration. An empty register records no credit model permission. Selecting a subset of ledger columns preserves the number and value of exposures.

## PRA001 counterparty credit risk and BA-CVA

The Basel 3.1 generator uses trade counts and gross notional, netting-set replacement cost and PFE, and pre-floor weighted exposure amounts in C 34.02. The two fixed sheets cover all counterparties and all counterparties excluding CCPs. SA-CCR is row 0030 and FCCM SFTs are row 0090. C 34.03 uses trade hedging sets for positive/negative market values. OF 34.07 applies to the IRB-weighted CCR book. C 34.10 shows CCP trades and default fund contributions. OEM C 34.04 applies only where the original exposure method is used.

Supply the reporting quarter's independent controls through `CCRReportingInputs(reference_date, monthly, collateral)` in the `ccr_reporting_inputs` argument to `COREPGenerator.generate`, `export_to_corep`, `export_corep_facts`, or `export_filing_package`. `CCRReportingInputs.from_directory(directory, reference_date)` reads one CSV or Parquet file per supplied control. Values use the reporting currency.

| File stem | Fields |
| --- | --- |
| `ccr_monthly_size` | `month_end`, `source_ref`, `long_value`, `short_value`, `long_internal_hedges`, `short_internal_hedges`, `total_assets`. Submit unsigned amounts for all three consecutive calendar month-ends. |
| `ccr_collateral_fair_values` | `reference_date`, unique `source_ref`, `book` (`derivative`/`sft`), `direction` (`received`/`posted`), `segregation` (`segregated`/`unsegregated`), `role` (`im`/`vm`/`security`), `asset_type`, `fair_value`. Asset types are `domestic_cash`, `foreign_cash`, `domestic_sovereign_debt`, `other_sovereign_debt`, `government_agency_debt`, `corporate_bonds`, `equity`, `other`. File fair value before haircut. An empty collateral file confirms a nil population. |
| `ccr_netting_controls` | `reference_date`, `source_ref`, `netting_set_id`, `pre_crm_exposure`, `post_crm_exposure`, `wrong_way_risk`, `margin_agreement_id`, `vm_signed`, `nica_signed`, `market_value`. If derivative and SFT systems reuse an identifier, supply `method` as `sa_ccr` or `fccm_sft`. Signed netting-set market value is reconciled to measured derivative CMV and supplies the FCCM security/loan valuation. Pre/post-CRM exposure precedes CVA loss deductions. Supply each netting set's share of VM and NICA, positive for received and negative for posted. The generator sums each agreement before separating positive and negative amounts. |
| `ccr_trade_risk_drivers` | `reference_date`, `source_ref`, `netting_set_id`, `trade_id`, `risk_category`, `hedging_set`, `currency`, `second_currency`, `reference_type`, `commodity_group`, `hedging_set_addon`. Supply one record per material risk category per trade. The primary mapping must agree with the calculated trade. For rates and FX supply ISO currencies. For credit and equity supply `single` or `multiple`. Commodity groups are `energy`, `metals`, `agricultural`, `climate` and `other`. The reporting-currency add-on is repeated consistently across members of one hedging set, then counted once. The ranking uses the sum of absolute position market values. |
| `ccr_ccp_positions` | `reference_date`, unique `source_ref`, `counterparty_reference`, `netting_set_id`, `ccp_kind` (`qccp`/`non_qccp`), `position` (`otc`, `exchange_traded`, `sft`, `cross_product`, `segregated_im`, `unsegregated_im`), `exposure`, `rwea`, and `capital_exposure_reference` for charged initial margin. Its exposure and RWEA must match the booked own-funds exposure. Trade splits reconcile to each calculated CCP netting set. Initial margin uses the distinct CCP exposure and capital treatment, independently of C 34.08 fair values. |
| `cva_sft_attribution` | `reference_date`, `source_ref`, `method` (`full_ba_cva`/`reduced_ba_cva`), `calculation_basis`, `rwea`, `capital`. Submit one reconciled SFT-only CVA amount for the active method. RWEA must equal 12.5 times capital. For an SFT-only book it must also equal portfolio CVA RWEA. The same amounts flow to OF 25.01 c0020/c0040 for the active method and total. |


`CreditRiskCalc` and the calculation REST request accept `uses_non_credit_internal_models` for an institution with non-credit models. The REST COREP download, `/filing/status` and `/filing/package` accept `ccr_reporting_directory` to apply the selected controls to that export.

A return with a missing applicable control records the source requirement in `missing_reporting_inputs`. The filing exporter holds the package unless incomplete export is explicitly requested. Excel includes the control list. The legacy CRR reporting path is unchanged.

The standard data layout accepts `cva/cva_counterparties`, `cva/cva_hedges`, `ccr/failed_trades` and `ccr/default_fund_contributions` in the selected file format. OF 25.01 reports the applied BA-CVA method, capital, risk exposure amount and non-centrally cleared derivatives notional. OF 25.02 uses the full or reduced calculation's actual components. OF 02.00 rows 0640 and 0642 take BA-CVA RWEA. Its total includes that charge once. A covered SFT requires an independently reconciled SFT-only CVA amount. OF 02.01 applies to an in-scope internal-model firm. CMS1 uses the firm-wide internal-model scope and CMS2 uses credit-model scope. Each uses the own pre-floor RWEA for its comparisons.

[Bank of England reporting instructions, Annex II §§1.3, 3.9 and 5.9](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-ii-reporting-instructions.pdf)

## CRR XBRL filing (EBA 3.0)

Until 31 December 2026 a UK CRR firm files COREP own funds on the EBA's reporting framework 3.0, which the PRA adopted from 1 January 2022. From 1 January 2027 the Basel 3.1 return is PRA001 on the Bank of England's banking taxonomy v4.1.1. `export_filing_package` writes either. The run's framework chooses the taxonomy. For a CRR run, the consolidation basis chooses the module:

| Consolidation basis | Module | Taxonomy release |
| --- | --- | --- |
| `individual` | `COREP_OF_IND` | EBA 3.0.1 |
| `sub_consolidated`, `consolidated` | `COREP_OF_CON` | EBA 3.0.1 |

The basis is the run's `reporting_basis`. If the run has none, pass `consolidation_basis=` to `export_filing_package`, or as a query parameter to `/filing/status` and `/filing/package`, or choose it on the filing page. A basis that contradicts the run's own is refused. `rwa_calc.reporting.filing.filing_target(framework, basis)` returns the module and release for any run.

```python
from datetime import date

from rwa_calc.api.export import ResultExporter

outcome = ResultExporter().export_filing_package(
    response,                        # a CRR CalculationResponse
    output_dir,
    entity_identifier="5493001KJTIIGC8Y1R12",
    reference_date=date(2026, 3, 31),
    consolidation_basis="individual",
    allow_rule_breaks=True,          # required: the estate has no C 00.01 (see below)
)
outcome.package.instance_path       # .../5493001KJTIIGC8Y1R12_COREPOFIND_2026-03-31.xbrl
```

A CRR return is checked twice. Its structure is checked against the EBA taxonomy: every fact must be a data point of the module, in its own table, with the dimensions the table allows. Then the EBA's published validation rules for the module are run on it, as the Bank's are on PRA001: 1,316 rules on `COREP_OF_IND` and 1,343 on `COREP_OF_CON`. A rule the EBA has switched off is reported as deactivated and does not block. Three rules could not be translated and are reported as not evaluated: `v7299_a` and `v7482_m` on both modules, and `v4023_a` on `COREP_OF_CON`.

**No CRR return the calculator generates is submittable as it stands.** The EBA requires template C 00.01 (nature of report) on every return, and the calculator does not hold the firm's accounting standard or reporting level to fill it. Rules `e4428_e` and `e4431_e` therefore fail on every CRR run. The package reports each broken rule as `VAL001` (an error, which blocks) or `VAL002` (a warning), writes the instance only with `allow_rule_breaks=True`, and never marks a return written that way submittable. To file, add C 00.01 to the return in `rwa-filer` and validate it again there; see [Validate a return](../rwa-filer/index.md).

Of the 34 registered CRR test portfolios, 28 break those two rules only. The other six break more, 48 distinct rules across the estate (28 errors, 20 warnings):

| Rules | Portfolios | What the first failing evaluation shows |
| --- | --- | --- |
| `e4428_e`, `e4431_e` | 34 | No C 00.01. |
| `v0337_m`, `v0338_m`, `v0341_m`, `v4769_m` | 4 | A C 08.01 total with none of the breakdown rows, columns or sheets the rule sums it from. |
| `v04nn_m` (errors), `v75nn_m` and `v87nn_m` (warnings); 39 rules | 4, the same four IRB portfolios | The C 09.02 geographical breakdown against C 08.01 and C 08.02. |
| `v09801_m`, `v09804_m`, `v09845_m` | 2 | A C 34.01 or C 34.08 total with a part that is not reported. |

The causes are not traced. Each is either a generator gap or a consequence of the figures that do not place (below); plan item P2.121 tracks them. The register is `tests/expected_outputs/reporting/crr_eba_rule_breaks.json`. `tests/acceptance/reporting/test_crr_eba_filing.py` holds it both ways: a new break fails, and so does a banked break that has gone.

Each figure the CRR generator produces either has a cell in the EBA module or is listed in `unplaced_figures.csv` with a reason. Across the registered CRR test portfolios, the figures that do not place are:

| Reason | Templates | What it means |
| --- | --- | --- |
| `sheet_coarser_than_published_axis` | C 08.01–08.05 | The generator keeps one sheet per IRB exposure class. The EBA splits each class by whether own estimates of LGD and conversion factors are used, and retail by SME and non-SME. This is the largest gap. |
| `cell_not_reportable` | C 07.00, C 08.01, C 08.04, C 09.02 | The generator fills a cell the EBA greys out. Most are in C 07.00: columns 0100 and 0110 on the risk-weight rows, and rows 0090–0120, 0230, 0240 and 0290–0320. |
| `column_not_in_taxonomy` | C 08.06 | Column 0070 holds the printed Table 1 risk weight. It is part of the template's layout, not a data point. |
| `missing_internal_grade_or_pd` | C 08.02 | A grade row keyed by a rating label rather than a PD. |
| `open_key_not_a_member` | C 34.02 | The generator keys the CRR template per netting set, not per method. |

`tests/acceptance/reporting/test_crr_eba_filing.py` files every registered CRR portfolio on `COREP_OF_IND`. Each one must place figures, raise no structure finding, give only documented reasons for what it leaves unplaced, break exactly the banked rules, and read back with every placed cell present.

EBA table C 08.05.1.b has two open sheet axes. `rwa-filer` refuses to write a return that reports it rather than write a wrong file. None of the registered CRR test portfolios reports it.

This support is temporary. PRA001 replaces the EBA return for reference dates from 1 January 2027. [Removing the EBA release](../development/removing-the-eba-release.md) lists what to take out and when.

[EBA reporting framework 3.0](https://www.eba.europa.eu/node/2354) · [EBA reporting framework 2.10, whose tables 3.0 reuses](https://www.eba.europa.eu/risk-and-data-analysis/reporting/reporting-frameworks/reporting-framework-210)

## Why COREP Matters

UK-regulated banks submit quarterly COREP returns to the PRA as part of ongoing supervisory
reporting. The credit risk templates require firms to aggregate their exposure-level RWA
calculations into standardised row/column formats by exposure class. Manual aggregation is
error-prone and audit-unfriendly — generating templates directly from calculation results
ensures consistency between the RWA engine output and the reported figures.

## Template Overview

The calculator covers nine credit risk template families across SA, IRB, and geographical
breakdowns. Each template is reported **once per SA or IRB exposure class** (or per country
for geographical templates) — the exposure class acts as a filter, not a row dimension.

```mermaid
flowchart TD
    P["Pipeline Output<br/>(LazyFrame)"] --> SPLIT{"Split by<br/>approach"}

    SPLIT -->|SA exposures| C07["<b>C 07.00 / OF 07.00</b><br/>CR SA<br/><i>One submission per<br/>SA exposure class</i>"]

    SPLIT -->|IRB exposures| C0801["<b>C 08.01 / OF 08.01</b><br/>CR IRB Totals<br/><i>Per IRB class (CRR);<br/>per class and approach + Totals (B3.1)</i>"]

    SPLIT -->|IRB exposures| C0802["<b>C 08.02 / OF 08.02</b><br/>CR IRB by Obligor Grade<br/><i>Same sheets as<br/>C 08.01 / OF 08.01</i>"]

    SPLIT -->|IRB exposures| C0803["<b>C 08.03 / OF 08.03</b><br/>CR IRB PD Ranges<br/><i>Fixed PD range buckets</i>"]

    SPLIT -->|IRB exposures| C0804["<b>C 08.04 / OF 08.04</b><br/>RWEA Flow Statements<br/><i>Period-over-period movements</i>"]

    SPLIT -->|IRB exposures| C0805["<b>C 08.05 / OF 08.05</b><br/>PD Back-Testing<br/><i>Same sheets as<br/>C 08.01 / OF 08.01</i>"]

    SPLIT -->|Slotting exposures| C0806["<b>C 08.06 / OF 08.06</b><br/>Specialised Lending Slotting<br/><i>By SL type</i>"]

    SPLIT -->|All IRB| C0807["<b>C 08.07 / OF 08.07</b><br/>Scope of Use<br/><i>SA vs IRB coverage</i>"]

    SPLIT -->|SA by country| C0901["<b>C 09.01 / OF 09.01</b><br/>Geo Breakdown SA<br/><i>Per country</i>"]

    SPLIT -->|IRB by country| C0902["<b>C 09.02 / OF 09.02</b><br/>Geo Breakdown IRB<br/><i>Per country</i>"]

    C0801 -.->|"Same columns,<br/>disaggregated by<br/>obligor grade"| C0802

    C0801 -.->|"Aggregated into<br/>fixed PD bands"| C0803

    style C07 fill:#fff3e0,stroke:#fb8c00
    style C0801 fill:#e3f2fd,stroke:#1e88e5
    style C0802 fill:#e3f2fd,stroke:#1e88e5
    style C0803 fill:#e3f2fd,stroke:#1e88e5
    style C0804 fill:#e3f2fd,stroke:#1e88e5
    style C0805 fill:#e3f2fd,stroke:#1e88e5
    style C0806 fill:#e8f5e9,stroke:#43a047
    style C0807 fill:#f3e5f5,stroke:#8e24aa
    style C0901 fill:#fce4ec,stroke:#e53935
    style C0902 fill:#fce4ec,stroke:#e53935
```

| Template | CRR Name | Basel 3.1 Name | Purpose |
|----------|----------|----------------|---------|
| **C 07.00** | CR SA | OF CR SA | SA credit risk — totals, exposure type breakdown, risk weight breakdown, memorandum items |
| **C 08.01** | CR IRB 1 | OF CR IRB 1 | IRB totals — exposure value, CRM, RWEA, expected loss, obligor count |
| **C 08.02** | CR IRB 2 | OF CR IRB 2 | IRB breakdown by obligor grade/pool — same columns as C 08.01, one row per internal rating grade |
| **C 08.03** | CR IRB 3 | OF CR IRB 3 | IRB breakdown by fixed PD ranges — key parameters (PD, LGD, CCF, RWEA, EL) per PD bucket |
| **C 08.04** | CR IRB 4 | OF CR IRB 4 | RWEA flow statements — period-over-period movement decomposition |
| **C 08.05** | CR IRB 5 | OF CR IRB 5 | PD back-testing — average PD vs realised default rates per fixed PD range bucket |
| **C 08.06** | CR IRB 6 | OF CR IRB 6 | Specialised lending slotting — by category and maturity |
| **C 08.07** | CR IRB 7 | OF CR IRB 7 | Scope of use of IRB and SA approaches — coverage percentages and RWEA attribution |
| **C 09.01** | CR GB 1 | OF CR GB 1 | Geographical breakdown of SA exposures by country of obligor residence |
| **C 09.02** | CR GB 2 | OF CR GB 2 | Geographical breakdown of IRB exposures by country of obligor residence |

!!! info "Template Naming"
    Under CRR the templates are prefixed **C** (e.g., C 07.00). Under Basel 3.1 (PRA PS1/26)
    they are prefixed **OF** (Own Funds, e.g., OF 07.00). The structure and purpose are
    equivalent but columns and rows differ as detailed below.

---

## C 02.00 / OF 02.00 — Own Funds Requirements

C 02.00 / OF 02.00 is the **master capital template** — the single point at which RWEA
across every risk type (credit, CCR, market, operational, CVA, securitisation, settlement)
is aggregated into the firm's Total Risk Exposure Amount (TREA). This calculator populates
the credit risk rows; the other risk types are laid out and left empty because they are
outside its scope.

**The row codes are the publishers' own.** Every figure is computed against a named slot
in `src/rwa_calc/reporting/corep/c02_rows.py`, which carries the row code the CRR template
gives it and the row code the Basel 3.1 template gives it. The sources are the Bank of
England PRA001 taxonomy (table `OF02.00.01.01`) with PS1/26 Annex II §1.3 for OF 02.00,
and the EBA validation rules with the PRA's rendering of the template for C 02.00.

**Reference:** CRR Art. 92 (own funds requirements); PRA PS1/26 Art. 92 para 2A / 3A / 5
(output floor); Regulation (EU) 2021/451 Annex I (CRR layout); PRA PS1/26 Annex I
(OF 02.00 layout).

!!! warning "There is no "own funds requirement" row"
    Row **0040** is the **credit-risk RWEA** — "RISK WEIGHTED EXPOSURE AMOUNTS FOR CREDIT,
    COUNTERPARTY CREDIT AND DILUTION RISKS AND FREE DELIVERIES" — in both templates
    (EBA `v0205_m` / BoE `boe_b1093`: `r0040 = r0050 + r0240 + r0460 + r0470`). Neither
    template has an "8% × TREA" row. Until the 2026-11 fix this calculator reported that
    figure in row 0040 and the credit-risk RWEA one row down, at 0050.

!!! warning "Row 0040 **includes** counterparty credit risk — and the SA rows foot"
    CCR is *inside* row 0040 — C 02.00 has no sibling "Counterparty credit risk" row to hold
    it, unlike [OF 02.01](#of-0201-output-floor-comparison-basel-31-only) and Pillar 3 OV1,
    whose row labels legitimately read "Credit risk (excluding CCR)".

    Its **"Standardised approach"** child (rows 0050 / 0060) and the Art. 112 class rows
    (0070–0211) cover SA **and** SA-CCR, because Annex II defines the SA row as the "CR SA
    template at the level of total exposures" — the SA row **is** the C 07.00 total, and
    C 07.00 reports CCR business. Before the 2026-07 fix the Basel 3.1 template did not foot:
    the SA row reported 2,500,000 against a 4,060,296.72 credit-risk total, the gap being
    exactly the SA-CCR derivative RWEA.

### Column Structure

=== "CRR (C 02.00)"

    | Column | Label | Description |
    |--------|-------|-------------|
    | **0010** | Amount | RWEA — single column, all approaches |

=== "Basel 3.1 (OF 02.00)"

    | Column | Label | Where it has a cell | Content |
    |--------|-------|---------------------|---------|
    | **0010** | All approaches | every row except 0034–0036 | The **un-floored** RWEA under the approach each exposure is actually on. Row 0010 is U-TREA |
    | **0020** | Standardised approaches only (Output Floor) | row 0040 and the modelled rows (0240–0450); **not** the SA rows, **not** row 0010 | The standardised-approach RWEA of the *same* exposures the row counts in column 0010. Row 0040 is S-TREA: row 0050 col 0010 + row 0240 col 0020 (`boe_b0716`) |
    | **0030** | Output Floor | rows 0010, 0034, 0035, 0036 **only** | Row 0010: the floor itself, `x · S-TREA + OF-ADJ`. Rows 0034–0036: the indicators below |

    A standardised row has no column 0020 because its column 0010 already *is* its
    standardised-approach RWEA.

    **Column 0020 is reported whenever it is known; only column 0030 depends on the entity.**
    An entity outside the output floor's scope (Art. 92 para 2A) has no floor and reports
    nothing in column 0030. It still reports column 0020: `boe_b0716` is an Error rule with
    no precondition, so a return with SA RWEA in row 0050 and nothing in row 0040 column
    0020 is rejected, and the class cells are OF 08.01 column 0276's data points. "Known"
    means the ledger carries `sa_rwa`, or holds no modelled exposure that would need it; a
    modelled exposure without `sa_rwa` leaves the column empty, with a logged warning.

!!! info "Column 0010 is un-floored, even when the floor binds"
    Row 0010 column 0010 is **one data point** with [OF 02.01](#of-0201-output-floor-comparison-basel-31-only)'s
    U-TREA total, and `boe_b1092` sums it from the rows beneath it. So every figure in
    column 0010 sums `rwa_pre_floor`; the add-on a binding floor spreads over `rwa_final`
    appears in none of them. The firm's TREA is the greater of row 0010 column 0010 and
    row 0010 column 0030 — which is exactly how the Bank's own capital-ratio rules read the
    template (`boe_b0560`, `boe_b0787` – `boe_b0792`).

    The two templates each add the exposures up in their own order, and two sums of the
    same exposures can differ in the last binary place — while a return can hold only one
    value for a data point. That is settled when the return is put in the taxonomy's
    coordinates, for every data point shown in more than one cell and not only this one:
    cells that agree to eleven significant figures are filed with one value, and cells that
    do not are left as generated. The structure check then refuses the return (`STR007`), or,
    where the difference is within the accuracy the amounts are filed to, warns of it
    (`STR016`).
    The same holds for the SA rows, which are one data point each with an OF 07.00 sheet.

!!! note "The engine's floor and the template's floor are the same whole-book max"
    Since P1.367 the engine takes the Art. 92(2A) max over the whole book (PS1/26
    Art. 92(3) / 92(3A)), as row 0010 does, so on a credit-risk book its post-floor total —
    the figure Pillar 3 OV1 row 29 discloses — equals `max(row 0010 col 0010, col 0030)`.
    Before it the engine floored the modelled subset alone (defect D6 in
    `docs/plans/c07-ccr-derivatives.md`) and overstated that total by up to `(1 − x)` of the
    standardised book. The engine and OF 02.00 each include BA-CVA once in both legs. A residual is logged when the independently constructed bases disagree.

!!! note "Template RWEA is the own-approach amount; the floor is reported once"
    Under Basel 3.1 the engine spreads a binding floor's shortfall pro rata over
    `rwa_final` on every floor-eligible exposure and keeps the un-floored figure on
    `rwa_pre_floor`. The templates do not report that add-on: their risk-weighted
    exposure amounts — OF 08.01 / 08.02 cols 0251 (slotting rows), 0260, 0265, 0270 and
    0310, OF 08.03 col 0090, C 08.04, OF 08.06 col 0080, OF 08.07 cols 0060 / 0150,
    OF 09.01 / 09.02 and C 34 — sum the amount the exposure's own approach produces
    (Art. 92(3)(a)), resolved by one helper, `reporting.kernel.own_rwea`:
    `rwa_pre_floor` wherever the floor ran, else `rwa_final`, which then has no floor in
    it. Annex II defines OF 08.01 col 0260 as col 0251 adjusted for cols 0252 – 0254
    only, the taxonomy makes each OF 08.01 class sheet total one data point with an
    un-floored OF 02.00 class row, and the floor's one home is OF 02.00 row 0010
    column 0030. `tests/contracts/test_corep_rwea_carrier.py` fails any template that
    binds `rwa_final` directly, and lists the sites not yet moved (OF 07.00 col 0220,
    pending). Total reported RWA does not change: TREA is still
    `max(row 0010 col 0010, col 0030)`.

### Row Structure

=== "CRR (C 02.00)"

    | Row | Label | Content |
    |-----|-------|---------|
    | 0010 | TOTAL RISK EXPOSURE AMOUNT | Whole ledger (`v0204_m`) |
    | 0040 | Credit, counterparty credit and dilution risk | Whole ledger — the only risk type in scope |
    | 0050 / 0060 | Standardised approach / SA exposure classes excl. securitisation | One figure in two rows: SA, SA-CCR and SA-method equity |
    | 0070–0211 | Art. 112(1) classes | Routed by `C02_00_SA_CLASS_MAP`; each ties to its C 07.00 sheet |
    | 0240 | IRB approach | F-IRB + A-IRB + slotting + Art. 155 equity |
    | 0250 | IRB without own estimates of LGD / CF | = 0260 central governments + 0270 institutions + 0280 corporates SME + 0290 corporates specialised lending + 0300 corporates other (`v0210_m`) |
    | 0310 | IRB with own estimates of LGD / CF | = 0320 central governments + 0330 institutions + 0340 / 0350 / 0360 corporates + 0370 / 0380 retail real estate SME / non-SME + 0390 QRRE + 0400 / 0410 retail other SME / non-SME (`v0211_m`) |
    | 0420 | Equity IRB | Art. 155 IRB-method equity (ties to C 10.01, `v4260_i`) |
    | 0450, 0460, 0470 | Other non credit-obligation assets, CCP default fund, securitisation | **Empty** — not computed |
    | 0640 / 0642 | CVA risk and BA-CVA | The applicable standalone BA-CVA RWEA |
    | 0490, 0520, 0590, 0630, 0680, 0690 | Settlement, market, operational, fixed overheads, large exposures, other | Source and applicability depend on the risk type |

    **Supervisory slotting has no row of its own under CRR.** It is reported as
    "Corporates - Specialised Lending" *without* own estimates — row 0290, inside row 0250:
    EBA `v10673_m` lets the C 08.01 slotting row carry a figure on the specialised-lending
    sheets only, `v0338_m` puts that row in the sheet's total, and `v4248_i` ties the total
    to row 0290.

=== "Basel 3.1 (OF 02.00)"

    | Row | Label | Content |
    |-----|-------|---------|
    | 0010 | TOTAL RISK EXPOSURE AMOUNT | Col 0010 U-TREA; col 0030 the output floor |
    | ==0034== | Output floor activated | Yes/No: row 0010 col 0030 ≥ col 0010 |
    | ==0035== | Output floor multiplier | The rate `x` — 0.55, 0.60, 0.65, 0.70 or 0.725 (`boe_b0359`), **not** a percentage |
    | ==0036== | Output floor adjustment (OF-ADJ) | From the run's `OutputFloorSummary` |
    | 0040 | Credit, counterparty credit and dilution risk | Col 0010 whole ledger; col 0020 S-TREA |
    | 0050 / 0060 | Standardised approach / SA exposure classes excl. securitisation | **One data point** in the taxonomy: SA, SA-CCR and all equity |
    | 0070–0211 (incl. ==0131==; no 0190) | Art. 112(1) classes | As CRR; ==0131== is "of which: specialised lending" |
    | 0240 | IRB approach | F-IRB + A-IRB + slotting |
    | 0250 | Exposures subject to the FIRB approach | = ==0271== institutions + 0290 specialised lending + ==0295== financial and large corporates + ==0296== / ==0297== other general corporates SME / non-SME |
    | 0310 | Exposures subject to the AIRB approach | = 0350 specialised lending + ==0355== / ==0356== other general corporates SME / non-SME + ==0382== – ==0385== retail residential / commercial × SME / non-SME + 0390 QRRE + 0400 / 0410 retail other SME / non-SME |
    | ==0411== – ==0416== | Exposures subject to the slotting approach | Total, then project / object / commodities finance, IPRE, HVCRE |
    | 0450, 0460, 0470 | Other non credit-obligation assets, CCP default fund, securitisation | **Empty** — not computed |
    | 0490, 0520, 5898, 0590, 0630, 0640, 0680, 0690 | Other risk types | **Empty** — out of scope |

    PS1/26 Art. 147A withdraws the IRB approach for sovereigns and for equity, and A-IRB for
    institutions, so OF 02.00 has **no** rows for them. An exposure that nevertheless arrives
    on such an (approach, class) pair is neither dropped nor reported in a neighbouring row:
    its RWEA stays in the approach total and the shortfall of the detail rows is logged.

    **An IRB class row with no exposures is left empty, not zero.** Fourteen of the IRB
    class rows (0271, 0295–0297, 0350, 0355, 0356, 0382–0385, 0390, 0400, 0410) are, in
    the taxonomy, the same data point as the total of an
    [OF 08.01 class sheet](#c-0801-of-0801-cr-irb-totals) — row 0010, column 0260 for
    column 0010 and column 0276 for column 0020. OF 08 reports no sheet for a class the
    firm has no exposures in, so a zero in the OF 02.00 row would file a figure on a sheet
    the return otherwise leaves out, and the Bank's per-sheet rules would run on it
    (`boe_b1055` compared the OF 09.02 country total with that zero and failed). The Bank
    of England XBRL Filing Manual v1.0.1, rule 2.19, treats a missing numeric fact of a
    reported template as zero, allows inapplicable facts to be omitted and asks that
    "uninteresting zeros" not be reported. The test is whether the class has exposures,
    not its amount: a class whose exposures carry no RWEA still reports 0.0. Row 0290
    (F-IRB specialised lending), the approach totals (0050, 0060, 0240, 0250, 0310, 0411),
    the slotting-type rows, the Art. 112 class rows and every CRR C 02.00 row are still
    reported as zero when empty — row 0290 because its sheet's total also counts slotting,
    so it is no OF 08.01 data point.

!!! info "The output-floor rows need the run's floor summary"
    `x` is read from the `OutputFloorSummary` or, without one, from the ledger's sealed
    `output_floor_pct`. **OF-ADJ is a portfolio figure the ledger does not carry**, so
    without the summary it is unknown — and then OF-ADJ, the floor (row 0010 column 0030)
    and the activation indicator are all left empty rather than reported as zero. The API
    export, validation and filing paths pass the run's own summary.

!!! note "The currency-mismatch RWEA is not an OF 02.00 row"
    The RWEA of retail and real-estate exposures subject to the Art. 123B 1.5× multiplier is
    reported in **OF 07.00 memorandum row 0380**, on the retail and real estate sheets.
    OF 02.00's row 0500 is "Settlement/delivery risk in the non-Trading book".

!!! note "Full row listing"
    Both layouts — codes, the publishers' labels and, for Basel 3.1, the cells each row has —
    are declared in `src/rwa_calc/reporting/corep/c02_rows.py` (`CRR_LAYOUT`, `B31_LAYOUT`),
    from which `templates.py` builds `CRR_C02_00_ROW_SECTIONS` and `B31_C02_00_ROW_SECTIONS`.
    `tests/contracts/test_of02_published_cells.py` holds the Basel 3.1 layout to the taxonomy.

### CRR vs Basel 3.1 — Output Floor Delta

!!! warning "Pre-2027 C 02.00 had no output-floor row"
    Under CRR, C 02.00 has a single column (0010) and contains no output-floor mechanism —
    TREA in row 0010 is simply the arithmetic sum of all risk-type RWEAs. PRA PS1/26
    introduces:

    1. **Two new columns** — 0020, the standardised-approach RWEA of the modelled rows, and
       0030, the output floor;
    2. **Three new indicator rows** (0034 / 0035 / 0036) carrying the floor activation
       flag, multiplier, and OF-ADJ;
    3. **A floor beside the total, not in place of it**: row 0010 keeps the un-floored
       U-TREA in column 0010 and states `x·S-TREA + OF-ADJ` in column 0030. TREA is the
       greater of the two.

### Implementation

| Item | Detail |
|------|--------|
| Generator | `generate_c02_00()` in `src/rwa_calc/reporting/corep/c02.py` |
| Bundle field | `COREPTemplateBundle.c_02_00` |
| Row codes, labels and cells | `src/rwa_calc/reporting/corep/c02_rows.py` (`Slot` table, `CRR_LAYOUT`, `B31_LAYOUT`) |
| Row section objects | `CRR_C02_00_ROW_SECTIONS` / `B31_C02_00_ROW_SECTIONS` in `src/rwa_calc/reporting/corep/templates.py` |
| Column refs | `CRR_C02_00_COLUMN_REFS` / `B31_C02_00_COLUMN_REFS` |
| SA class → row map | `C02_00_SA_CLASS_MAP` (templates.py) |
| Framework | Both CRR (1 column) and Basel 3.1 (3 columns) |
| Output floor inputs | `OutputFloorSummary` (OF-ADJ, multiplier) and `OutputFloorConfig` (scope) drive cols 0020/0030 and rows 0034–0036 |
| Status | **Complete** — credit risk rows populated; non-credit risk-type rows empty (out of scope) |

---

## OF 02.01 — Output Floor Comparison (Basel 3.1 only)

OF 02.01 is a Basel 3.1-only template with no CRR equivalent. It provides a dedicated output
floor comparison for internal-model firms, showing modelled versus standardised total risk
exposure amounts side by side by risk type. The template supplies the raw comparison data
consumed by [C 02.00 / OF 02.00](#c-0200-of-0200-own-funds-requirements) to apply the floor multiplier.

**Reference:** PRA PS1/26 Art. 92 para 2A / 3A

### Column Structure

| Column | Label | Description |
|--------|-------|-------------|
| **0010** | Modelled RWA | RWEA of the portfolios calculated under **modelled** approaches only — F-IRB, A-IRB and supervisory slotting (Art. 153(5) is an IRB-chapter approach) |
| **0020** | Standardised RWA | RWEA of the portfolios calculated under **standardised** approaches only — the **complement** of col 0010, so SA, SA-CCR and equity all land here |
| **0030** | U-TREA | Un-floored Total Risk Exposure Amount (Art. 92 para 3) = **col 0010 + col 0020** |
| **0040** | S-TREA | Standardised Total Risk Exposure Amount (Art. 92 para 3A) — the SA re-computation of the row's **whole** population (modelled and standardised alike), calculated without IRB, SFT VaR, SEC-IRBA, IAA, IMM, or IMA |

!!! warning "Cols 0010 and 0020 **partition** the book — they do not overlap"
    Annex II defines col 0030 as "a sum of 0010 and 0020, i.e. the complete current
    portfolio". That identity only holds because the two columns partition the portfolio:
    each exposure is counted in exactly one of them. Col 0020 is therefore the
    **complement** of the modelled set — not an allow-list of approach labels — so an
    approach the template does not recognise falls into the standardised side rather than
    into neither column.

    Both columns sum the **pre-floor own-approach RWA** (`rwa_pre_floor`). Only col 0040
    sums the SA-equivalent (`sa_rwa`), and it does so over the row's whole population —
    that is what S-TREA *is*. Equity legs bypass the SA calculator, so the aggregator
    populates their `sa_rwa` as their own pre-floor RWA (Basel 3.1 equity is
    standardised-only, Art. 147A); without this, col 0040 (and the equivalent
    C 02.00 col 0020 / CMS1/CMS2 col d) would silently drop equity's
    standardised-equivalent RWA.

    Until the 2026-07 fix, cols 0010 and 0020 were each summed over the **whole**
    portfolio, so col 0030 reported U-TREA + S-TREA rather than U-TREA. See the
    [changelog](../appendix/changelog.md) for the measured impact.

### Row Structure

| Row | Risk Type | Current Scope |
|-----|-----------|---------------|
| **0010** | Credit risk (excluding CCR) | Populated — the SA and IRB credit book, CCR excluded |
| **0020** | Counterparty credit risk (CCR) | Populated — SA-CCR derivative netting sets, FCCM SFT legs, CCP default-fund contributions |
| **0030** | CVA | BA-CVA in the standardised, own pre-floor, and full standardised amounts |
| **0040** | Securitisation | Null — securitisation out of scope |
| **0050** | Market risk | Null — market risk out of scope |
| **0060** | Operational risk | Null — operational risk out of scope |
| **0070** | Other risk | Null — no other risk types in scope |
| **0080** | Total | Populated — the whole book, and therefore the sum of rows 0010 and 0020 |

!!! note "Scope"
    Rows 0010 (credit risk excl. CCR), 0020 (CCR) and 0080 (Total) are populated. Rows 0010
    and 0020 **partition** the credit-risk book by `risk_type`, so row 0080 is their sum.
    Row 0020 is bound, not hard-coded — on a book with no derivatives, SFTs or default-fund
    contributions it reports `0.0`, which is a claim this calculator can actually make.

    The remaining rows (securitisation, market risk, operational risk, other) are
    **null**, not zero: those risk types are genuinely outside a credit-risk calculator's
    scope, and null is not the same claim as 0.0.

### Implementation

| Item | Detail |
|------|--------|
| Generator | `reporting/corep/of02.py::generate_of_02_01` (declarative — one `TemplateSpec` through `reporting/cellspec.py`) |
| Bundle field | `COREPTemplateBundle.of_02_01` |
| Framework | Basel 3.1 only — not generated for CRR frameworks |
| CCR membership | Keyed by `risk_type` (`CCR_DERIVATIVE`, `CCR_SFT`, `CCR_DEFAULT_FUND`), never by the approach label — under CRR the CCR legs carry `standardised` and under Basel 3.1 `standardised_ccr` (the output-floor relabel), so an approach-based rule would no-op exactly where it matters |
| Output floor summary | Deliberately **not** read: since P1.367 `OutputFloorSummary.u_trea` / `.s_trea` are the whole-book Art. 92 aggregates (modelled-subset quantities before it), but they include the BA-CVA RWEA, which this credit-risk comparison's rows must not, so the columns are derived from the ledger |
| Status | **Complete** |

---

## C 07.00 / OF 07.00 — CR SA

### Sheets

The template is produced once for each standardised exposure class the portfolio holds, and
once more as a **Total** sheet (published sheet code 0001) — the instructions ask for "the
total exposure across all exposure classes and individually for each of the exposure classes".

The Total is the cell-by-cell sum of the class sheets: a cell no class reports is empty on it
rather than zero. In the bundle it is `c07_00["total"]`. The Excel export and the template
index list sheets alphabetically by key, so it appears among the class sheets, not first. A
cell on the Total has no drill-down of its own — open the same cell on a class sheet.

!!! warning "Adding the sheets up"
    Because the Total is the sum of the others, anything that adds up **all** the sheets
    counts every exposure twice. Add the class sheets:

    ```python
    from rwa_calc.reporting.corep.c07 import c07_class_sheets

    sa_rwea = sum(
        sheet.filter(pl.col("row_ref") == "0010")["0220"][0]
        for sheet in c07_class_sheets(bundle.c07_00).values()
    )
    ```

    or read the figure straight off `bundle.c07_00["total"]`. Before 2026-11-13 the bundle
    held the class sheets only.

### Column Structure

The SA template has a wide column layout covering the full credit risk waterfall from original
exposure through CRM to final RWEA. The column derivation flows left to right:

```mermaid
flowchart LR
    A["<b>0010</b><br/>Original<br/>Exposure"] --> B["<b>0030</b><br/>(-) Provisions"]
    B --> C["<b>0040</b><br/>Net Exposure"]
    C --> CRM["CRM Substitution<br/>Effects"]
    CRM --> D["<b>0050-0060</b><br/>Unfunded:<br/>Guarantees,<br/>Credit Derivs"]
    CRM --> E["<b>0070-0080</b><br/>Funded:<br/>Fin. Collateral,<br/>Other FCP"]
    CRM --> F["<b>0090/0100</b><br/>Substitution<br/>Out/Inflows"]
    F --> G["<b>0110</b><br/>Net After<br/>CRM Subst."]
    G --> FCCM["Fin. Collateral<br/>Comprehensive"]
    FCCM --> H["<b>0120</b><br/>Volatility Adj"]
    FCCM --> I["<b>0130</b><br/>(-) Cvam"]
    I --> J["<b>0150</b><br/>Fully Adjusted<br/>Exposure (E*)"]
    J --> K["<b>0160-0190</b><br/>Off-BS by CCF"]
    J --> L["<b>0200</b><br/>Exposure Value"]
    L --> M["<b>0220</b><br/>RWEA"]

    style A fill:#e8f5e9,stroke:#43a047
    style M fill:#fff3e0,stroke:#fb8c00
```

#### Full Column Reference

=== "CRR (C 07.00)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | Original exposure pre conversion factors | Exposure |
    | 0030 | (-) Value adjustments and provisions | Exposure |
    | 0040 | Exposure net of value adjustments and provisions | Exposure |
    | 0050 | (-) Guarantees | CRM Substitution: Unfunded |
    | 0060 | (-) Credit derivatives | CRM Substitution: Unfunded |
    | 0070 | (-) Financial collateral: Simple method | CRM Substitution: Funded |
    | 0080 | (-) Other funded credit protection | CRM Substitution: Funded |
    | 0090 | (-) Substitution outflows | CRM Substitution |
    | 0100 | Substitution inflows (+) | CRM Substitution |
    | 0110 | Net exposure after CRM substitution effects pre CCFs | Post-CRM |
    | 0120 | Volatility adjustment to the exposure | Fin. Collateral Comprehensive |
    | 0130 | (-) Financial collateral: adjusted value (Cvam) | Fin. Collateral Comprehensive |
    | 0140 | (-) Of which: volatility and maturity adjustments | Fin. Collateral Comprehensive |
    | 0150 | Fully adjusted exposure value (E*) | Post-CRM |
    | 0160 | Off-BS by CCF: 0% | CCF Breakdown |
    | 0170 | Off-BS by CCF: 20% | CCF Breakdown |
    | 0180 | Off-BS by CCF: 50% | CCF Breakdown |
    | 0190 | Off-BS by CCF: 100% | CCF Breakdown |
    | 0200 | Exposure value | Final |
    | 0210 | Of which: arising from CCR | Final |
    | 0211 | Of which: CCR excl. CCP | Final |

    !!! info "Columns 0210 / 0211 — the CCR exposure value (populated)"
        Column **0210** ("Of which: Arising from Counterparty Credit Risk") is the row's exposure
        value narrowed to its CCR legs — SA-CCR derivative netting sets, FCCM SFT legs and CCP
        default-fund contributions. Column **0211** narrows it further by excluding the contracts
        and transactions listed in **Art. 301(1)** (i.e. the CCP-cleared ones). Column 0200 is
        anchored to them: *"Exposure values for CCR business shall be the same as reported in
        column 0210."*

        Both columns were hard-coded null until the 2026-07 fix. They are populated by
        `risk_type` — never by the approach label, which the output floor relabels to
        `standardised_ccr` under Basel 3.1.

    | 0215 | RWEA pre supporting factors | RWEA |
    | 0216 | (-) SME supporting factor adjustment | RWEA |
    | 0217 | (-) Infrastructure supporting factor adjustment | RWEA |
    | 0220 | RWEA after supporting factors | RWEA |
    | 0230 | Of which: with ECAI credit assessment | RWEA |
    | 0240 | Of which: credit assessment derived from central govt | RWEA |

=== "Basel 3.1 (OF 07.00)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | Original exposure pre conversion factors | Exposure | |
    | 0030 | (-) Value adjustments and provisions | Exposure | |
    | ==0035== | ==(-) Adjustment due to on-balance sheet netting== | ==Exposure== | ==**New**== |
    | 0040 | Exposure net of adjustments, provisions, and netting | Exposure | Changed |
    | 0050 | (-) Guarantees (adjusted values) | CRM Substitution: Unfunded | |
    | 0060 | (-) Credit derivatives | CRM Substitution: Unfunded | |
    | 0070 | (-) Financial collateral: Simple method | CRM Substitution: Funded | |
    | 0080 | (-) Other funded credit protection | CRM Substitution: Funded | |
    | 0090 | (-) Substitution outflows | CRM Substitution | |
    | 0100 | Substitution inflows (+) | CRM Substitution | |
    | 0110 | Net exposure after CRM substitution effects pre CCFs | Post-CRM | |
    | 0120 | Volatility adjustment to the exposure | Fin. Collateral Comprehensive | |
    | 0130 | (-) Financial collateral: adjusted value (Cvam) | Fin. Collateral Comprehensive | |
    | 0140 | (-) Of which: volatility and maturity adjustments | Fin. Collateral Comprehensive | |
    | 0150 | Fully adjusted exposure value (E*) | Post-CRM | |
    | ==0160== | ==Off-BS by CCF: 10%== | ==CCF Breakdown== | ==**Changed** (was 0%)== |
    | 0170 | Off-BS by CCF: 20% | CCF Breakdown | |
    | ==0171== | ==Off-BS by CCF: 40%== | ==CCF Breakdown== | ==**New**== |
    | 0180 | Off-BS by CCF: 50% | CCF Breakdown | |
    | 0190 | Off-BS by CCF: 100% | CCF Breakdown | |
    | 0200 | Exposure value | Final | |
    | 0210 | Of which: arising from CCR | Final | |
    | 0211 | Of which: CCR excl. CCP | Final | |

    !!! info "Columns 0210 / 0211 — the CCR exposure value (populated)"
        Same as CRR — see the CRR tab. Under Basel 3.1 the CCR legs carry the
        `standardised_ccr` approach label (the output-floor relabel), which is precisely why
        the population is keyed by `risk_type`: before the 2026-07 fix that relabel dropped
        SA-CCR derivatives out of OF 07.00 **entirely**, understating SA exposure value and RWEA.

    !!! info "Columns 0035 / 0130 / 0140 — on-balance-sheet netting is deducted once"
        A netted deposit (CRR / PS1/26 Art. 219) is reported in **column 0035** and nowhere
        else. PS1/26 Annex II defines column 0035 as *"the reduction in exposure value due to
        on-balance sheet netting determined in accordance with Article 219"* and column 0040
        as the *"sum of columns 0010, 0030, and 0035"*, so:

        - **0035** is the deposit's **adjusted** value — after the Art. 224 currency-mismatch
          haircut and the Art. 237–239 maturity-mismatch scaling that Art. 219(2)–(3) apply —
          and never more than the exposure it reduces (Art. 219(1) floors the netted exposure
          value at zero). It is *not* the deposit's face amount: a deposit shorter than its
          loan, or in another currency, reduces the exposure value by less than its balance.
        - **0130** (financial collateral adjusted value) and **0140** (its volatility and
          maturity adjustments) are the collateral that is **not** the deposit. Art. 223(3)
          starts the Financial Collateral Comprehensive Method from the exposure value *after*
          Art. 219, so the deposit cannot appear there as well.
        - **0150 = 0040 − 0090 + 0100 − 0130**, and for a fully drawn book it equals column
          0200 (the published identity `boe_b0471`).

        Internally the engine carries the deposit as synthetic cash collateral, so the ledger's
        `collateral_adjusted_value` includes it; `on_bs_netting_adjusted_value` is the part of
        that column that is the deposit. Until the 2026-11 fix column 0035 reported the
        pre-haircut allocation (`on_bs_netting_amount`) and column 0130 the whole collateral
        column, deducting the deposit twice and leaving column 0150 below column 0200.

        **CRR C 07.00 has no column 0035**: there the deposit is financial collateral and stays
        in columns 0130 / 0140. Under the Financial Collateral **Simple** Method the deposit
        is recognised as Simple-Method cash (column 0070) and column 0035 is zero.

    !!! info "Columns 0130 / 0140 — collateral is capped at the exposure it secures"
        The engine floors each exposure at zero after its **own** collateral (Art. 223(5):
        E\* = max{0, …}), so collateral worth more than its loan is simply unused. The
        template follows it, in both regimes:

        - **0130** is each exposure's adjusted collateral value (Cvam), **capped** at what is
          left of that exposure after column 0030, column 0035 (Basel 3.1) and the
          substitution columns 0050–0080 — its own share of column 0110. One loan's unused
          collateral never reduces another loan's figures, and column 0150 is the sum of the
          per-exposure E\* (`v0307_m` / `boe_b0699`: 0150 = 0110 + 0120 + 0130).
        - **0140** is the joint volatility and maturity adjustment **as calculated**
          (C − Cvam), not scaled down by the cap.

        This is the reading of EBA Q&A 2015_2010 for this template (column 0150 *"shall be
        floored to zero"*, column 0130 *"capped at the volatility adjusted value EVA … in line
        with validation rule v0307_m"*, column 0140 left as calculated in its worked example),
        and of the Annex II heading over columns 0050–0100: *"Collateral that has an effect on
        the exposure value … shall be capped at the exposure value"*. Until the 2026-11 fix
        column 0130 summed every pledge whole and only the column 0150 cell was floored.

        Under the Financial Collateral **Simple** Method columns 0130 and 0140 are **zero**:
        Annex II reports columns 0120–0140 *"for exposures subject to the Financial Collateral
        Comprehensive Method"*, and Simple-Method collateral is in column 0070.

    !!! info "Not every row carries every column"
        The published OF 07.00 greys out much of its grid, and a greyed cell is left empty:

        - the **risk-weight rows** (0140–0280) carry no CRM substitution block (cols
          0050–0140) — the inflow in col 0100 is still counted in their col 0150;
        - the **counterparty-credit-risk rows** (0090–0130) carry the exposure value and the
          RWEA only (cols 0200, 0210, 0220, and 0211 on the netting-set rows);
        - **col 0211** appears on the netting-set rows and the risk-weight rows only;
        - the on-balance-sheet row 0070 has no conversion-factor breakdown, and most
          "of which" rows no ECAI breakdown of the RWEA.

        The list is held to the Bank of England's taxonomy cell by cell
        (`corep/of07_published_cells.py`). OF 07.00 has no column 0020. The CRR layout is
        unchanged.

    | ~~0215~~ | ~~RWEA pre supporting factors~~ | | **Removed** |
    | ~~0216~~ | ~~(-) SME supporting factor adjustment~~ | | **Removed** |
    | ~~0217~~ | ~~(-) Infrastructure supporting factor adjustment~~ | | **Removed** |
    | 0220 | Risk-weighted exposure amount | RWEA | Changed |
    | 0230 | Of which: with ECAI credit assessment | RWEA | |
    | ==0235== | ==Of which: without ECAI credit assessment== | ==RWEA== | ==**New**== |
    | 0240 | Of which: credit assessment derived from central govt | RWEA | |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Added** | 0035 | On-balance sheet netting — the deposit's adjusted value (Art. 219), reported here instead of in col 0130 |
    | **Added** | 0171 | 40% CCF bucket — new Basel 3.1 conversion factor |
    | **Added** | 0235 | Unrated RWEA — separate reporting of exposures without ECAI |
    | **Changed** | 0160 | CCF 0% bucket becomes **10%** (minimum 10% CCF for unconditionally cancellable) |
    | **Changed** | 0040 | Now also nets on-balance sheet netting (col 0035) |
    | **Changed** | 0130, 0140 | Exclude the netted deposit, which CRR reports there as financial collateral |
    | **Changed** | 0220 | No longer "after supporting factors" — factors removed |
    | **Removed** | 0215 | RWEA pre supporting factors |
    | **Removed** | 0216 | SME supporting factor adjustment |
    | **Removed** | 0217 | Infrastructure supporting factor adjustment |

### Row Structure

Each SA template submission (per exposure class) contains five row sections:

```mermaid
flowchart TD
    T["C 07.00 / OF 07.00<br/>Row Structure"] --> S1["<b>Section 1</b><br/>Total Exposures<br/><i>+ 'of which' breakdowns</i>"]
    T --> S2["<b>Section 2</b><br/>Breakdown by<br/>Exposure Types<br/><i>On-BS, Off-BS, CCR</i>"]
    T --> S3["<b>Section 3</b><br/>Breakdown by<br/>Risk Weights<br/><i>0% to 1250%</i>"]
    T --> S4["<b>Section 4</b><br/>Breakdown by<br/>CIU Approach"]
    T --> S5["<b>Section 5</b><br/>Memorandum<br/>Items"]

    style S1 fill:#fff3e0,stroke:#fb8c00
    style S3 fill:#e8f5e9,stroke:#43a047
```

=== "CRR (C 07.00)"

    **Section 1 — Total Exposures**

    | Ref | Row |
    |-----|-----|
    | 0010 | **TOTAL EXPOSURES** |
    | 0015 | of which: Defaulted exposures — high-risk and equity sheets, and the Total, only |
    | 0020 | of which: SME |
    | 0030 | of which: Exposures subject to SME-supporting factor |
    | 0035 | of which: Exposures subject to infrastructure supporting factor |
    | 0040 | of which: Secured by mortgages on immovable property — Residential |
    | 0050 | of which: Exposures under permanent partial use of SA |
    | 0060 | of which: Exposures under sequential IRB implementation |

    !!! note "Row 0015 is not reported on the \"exposures in default\" sheet"
        Annex II reports row 0015 only in the classes that keep a defaulted exposure:
        high risk and equity under CRR, plus CIUs under Basel 3.1. A defaulted exposure
        of any other class moves to the "exposures in default" class (j), where row
        0010 carries it and row 0015 stays blank; the Total adds up the allowed sheets
        only. The published rules `v4721_m` / `v4722_m` (EBA) and `boe_b0431` /
        `boe_b1069` (Bank of England) require the row blank everywhere else.

        **Under UK CRR the row cannot carry a figure today.** UK CRR has no high-risk
        class (Art. 128 was omitted by SI 2021/1078), so the engine folds high-risk
        exposures into "other items" (pack Feature `b31_high_risk_class_applicable` is
        off), and equity and CIU holdings carry no default flag: the equity input table
        has no `is_defaulted`, and a counterparty's `default_status` does not reach
        them. Under Basel 3.1 the same holds for equity and CIUs, so a defaulted
        high-risk exposure is the only leg that populates the row.

    **Section 2 — Breakdown by Exposure Types**

    | Ref | Row |
    |-----|-----|
    | 0070 | On balance sheet exposures subject to credit risk |
    | 0080 | Off balance sheet exposures subject to credit risk |
    | 0090 | SFT netting sets |
    | 0100 | &emsp;of which: centrally cleared through a QCCP |
    | 0110 | Derivatives & Long Settlement Transactions netting sets |
    | 0120 | &emsp;of which: centrally cleared through a QCCP |
    | 0130 | From Contractual Cross Product netting sets |

    !!! info "Rows 0090–0130 — counterparty credit risk (C 07.00 **does** cover CCR)"
        Annex II is explicit that CCR belongs here. Rows 0070 / 0080 carry the instruction:
        *"Exposures that are subject to counterparty credit risk shall be reported in
        **rows 0090 – 0130**, and therefore shall not be reported in this row."*

        | Row | Population |
        |-----|------------|
        | 0090 | SFT netting sets — the FCCM SFT legs |
        | 0100 | &emsp;of which: cleared through a QCCP — the "of which" **subset of row 0090** |
        | 0110 | Derivatives & long settlement transaction netting sets — the **additive parent**: every derivative netting set, **including** the QCCP-cleared ones |
        | 0120 | &emsp;of which: cleared through a QCCP — the "of which" subset of row 0110 |
        | 0130 | Contractual cross-product netting sets (Art. 295(c)) — **null: not modelled**. There is no input carrier for a cross-product netting agreement. This is a scope limitation, not "we checked and found none" |

        Rows 0110 / 0120 were inert until the 2026-07 fix, and under Basel 3.1 derivatives were
        dropped from C 07.00 altogether. Row 0110 is deliberately **not** written as "derivative
        AND NOT QCCP": that would make 0120 a sibling rather than an "of which", and the
        breakdown would stop footing to row 0010.

    !!! note "C 07.00 and C 34 are not alternatives"
        C 34 analyses counterparty credit risk **by CCR approach** (SA-CCR / IMM); C 07.00
        risk-weights those same exposures **under the SA**. A derivative belongs in **both**, and
        no roll-up sums the two — C 02.00, OF 02.01 and Pillar 3 OV1 each read the calculation
        ledger directly. The earlier claim that "SA-CCR derivatives report under C 34, not
        C 07.00" was not a scope decision; it rationalised a defect.

    **Section 3 — Breakdown by Risk Weights**

    | Ref | Risk Weight |
    |-----|-------------|
    | 0140 | 0% |
    | 0150 | 2% |
    | 0160 | 4% |
    | 0170 | 10% |
    | 0180 | 20% |
    | 0190 | 35% |
    | 0200 | 50% |
    | 0210 | 70% |
    | 0220 | 75% |
    | 0230 | 100% |
    | 0240 | 150% |
    | 0250 | 250% |
    | 0260 | 370% |
    | 0270 | 1,250% |
    | 0280 | Other risk weights |

    **Section 4 — Breakdown by CIU Approach**

    | Ref | Row |
    |-----|-----|
    | 0281 | Look-through approach |
    | 0282 | Mandate-based approach |
    | 0283 | Fall-back approach |

    **Section 5 — Memorandum Items**

    | Ref | Row |
    |-----|-----|
    | 0290 | Exposures secured by mortgages on commercial immovable property |
    | 0300 | Exposures in default subject to RW of 100% |
    | 0310 | Exposures secured by mortgages on residential immovable property |
    | 0320 | Exposures in default subject to RW of 150% |

=== "Basel 3.1 (OF 07.00)"

    **Section 1 — Total Exposures**

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | 0010 | **TOTAL EXPOSURES** | |
    | 0015 | of which: Defaulted exposures — high-risk, equity and CIU sheets, and the Total, only | Adds CIU |
    | 0020 | of which: SME — every leg whose obligor is an SME (sealed `is_sme`), whatever its class name | |
    | ==0021== | ==of which: Specialised lending — Object finance== | ==**New**== |
    | ==0022== | ==of which: Specialised lending — Commodities finance== | ==**New**== |
    | ==0023== | ==of which: Specialised lending — Project finance== | ==**New**== |
    | ==0024== | ==&emsp;of which: pre-operational phase== | ==**New**== |
    | ==0025== | ==&emsp;of which: operational phase== | ==**New**== |
    | ==0026== | ==&emsp;of which: high quality operational phase== | ==**New**== |
    | ==0330== | ==of which: Regulatory residential RE== | ==**New**== |
    | ==0331== | ==&emsp;of which: not materially dependent on property cash flows== | ==**New**== |
    | ==0332== | ==&emsp;of which: materially dependent on property cash flows== | ==**New**== |
    | ==0340== | ==of which: Regulatory commercial RE== | ==**New**== |
    | ==0341== | ==&emsp;of which: not materially dependent (SME and non-SME)== | ==**New**== |
    | ==0343== | ==&emsp;&emsp;of which: to SMEs (inside 0341)== | ==**New**== |
    | ==0342== | ==&emsp;of which: materially dependent== | ==**New**== |
    | ==0344== | ==&emsp;&emsp;of which: to SMEs (inside 0342)== | ==**New**== |
    | ==0350== | ==of which: Other real estate== | ==**New**== |
    | ==0351-0354== | ==&emsp;Residential/Commercial x cash-flow dependency splits== | ==**New**== |
    | ==0360== | ==of which: Land ADC exposures== | ==**New**== |
    | 0050 | of which: Exposures under permanent partial use of SA | |
    | 0060 | of which: Exposures under sequential IRB implementation | |

    !!! warning "Removed Rows"
        Rows **0030** (SME supporting factor) and **0035** (infrastructure supporting factor) are
        removed — these factors no longer exist under Basel 3.1. Row **0040** (secured by
        residential mortgages) is replaced by the detailed 0330-0360 real estate structure.

    **Section 2 — Breakdown by Exposure Types**

    Identical to CRR (rows 0070-0130), and populated identically — rows 0090/0100 (SFT netting
    sets and their QCCP subset) and 0110/0120 (derivative netting sets and their QCCP subset)
    carry the CCR book; row 0130 (cross-product netting) is null because it is not modelled.
    See the CRR tab.

    !!! warning "Basel 3.1 was the material case"
        Under Basel 3.1 the CCR legs are relabelled `standardised_ccr` so the output floor can
        route them, and OF 07.00 used to filter on the `standardised` label — so derivatives
        fell out of the template **entirely**, understating SA exposure value and RWEA. They are
        now admitted by `risk_type`, which is regime-independent. Under CRR the legs already
        carried `standardised` and reached the total row incidentally; what was missing there
        was only the 0110 / 0120 exposure-type breakdown.

    **Section 3 — Breakdown by Risk Weights**

    | Ref | Risk Weight | vs CRR |
    |-----|-------------|--------|
    | 0140 | 0% | |
    | 0150 | 2% | |
    | 0160 | 4% | |
    | 0170 | 10% | |
    | ==0171== | ==15%== | ==**New**== |
    | 0180 | 20% | |
    | ==0181== | ==25%== | ==**New**== |
    | ==0182== | ==30%== | ==**New**== |
    | 0190 | 35% | |
    | ==0191== | ==40%== | ==**New**== |
    | ==0192== | ==45%== | ==**New**== |
    | 0200 | 50% | |
    | ==0201== | ==60%== | ==**New**== |
    | ==0202== | ==65%== | ==**New**== |
    | 0210 | 70% | |
    | 0220 | 75% | |
    | ==0221== | ==80%== | ==**New**== |
    | ==0222== | ==85%== | ==**New**== |
    | 0230 | 100% | |
    | ==0231== | ==105%== | ==**New**== |
    | ==0232== | ==110%== | ==**New**== |
    | ==0233== | ==130%== | ==**New**== |
    | ==0234== | ==135%== | ==**New**== |
    | 0240 | 150% | |
    | 0250 | 250% | |
    | ==0261== | ==400%== | ==**New** (replaces 370%)== |
    | 0270 | 1,250% | |
    | 0280 | Other risk weights | |

    !!! info "A loan-split real-estate exposure is reported in two rows"
        PS1/26 Annex II (p.94): real estate exposures under Art. 124F / 124H — not
        materially dependent on the cash flows of the property — *"shall be reported in two
        parts, against the risk weight applied to the portion up to 55% of the value of the
        property, and against the portion above 55% of the value of the property (if
        applicable)"*. The part up to the cap is reported in row 0180 (20%, residential) or
        0201 (60%, commercial), the rest in the row of its Art. 124L counterparty weight
        (0220 for a natural person). Both parts stay on the real-estate sheet, and their
        exposure values and RWEAs add up to the loan's own; nothing changes in the risk
        weight or the RWEA.

        A 400,000 mortgage at 60% LTV to a natural person, weighted 24.58% as a whole, is
        reported as 366,666.67 (RWEA 73,333.33) in row 0180 and 33,333.33 (RWEA 25,000.00)
        in row 0220. Reported on its blended weight it matched no row and fell to row 0280,
        which the Bank's rule `boe_b0445` requires to be empty on the real-estate sheet. An
        exposure under the Art. 123B currency mismatch multiplier is split on its weight
        before the multiplier, and its RWEA keeps the multiplier. A loan inside the 55% cap
        is reported whole.

    !!! info "A guaranteed exposure is reported in two risk-weight rows"
        When the calculator applies a guarantee or credit derivative (Art. 235
        substitution), the covered part's **original exposure** (cols 0010–0150) stays in
        the borrower's own risk-weight row on the borrower's sheet, and its **exposure
        value and RWEA** (cols 0160–0235, and the col 0100 inflow) move to the protection
        provider's row on the provider's sheet. Annex II (p.84) makes cols 0090 / 0100 the
        covered part "deducted from the obligor's exposure class" and (p.94) the rows "the
        allocation of risk weights within the respective exposure class".

        An unrated corporate loan of 8,000,000 with 2,800,000 covered by a CQS 2 bank is
        reported with 8,000,000 in the corporates sheet's 100% row (cols 0010 / 0040) and
        5,200,000 there from col 0150 on; the 2,800,000 arrives in the institutions sheet's
        30% row. The corporates sheet's 30% row is empty, as the Bank's rules
        `boe_b0441` / `boe_b0441_1` require. A guarantee from a borrower's own class puts
        the one loan in two rows of the same sheet. A guaranteed loan-split mortgage
        reports its covered part's original exposure in the two loan-split rows. Nothing
        changes in the risk weight or the RWEA.

    **Section 4 — Breakdown by CIU Approach**

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | 0281 | Look-through approach | |
    | ==0284== | ==&emsp;of which: exposures to relevant CIUs== | ==**New**== |
    | 0282 | Mandate-based approach | |
    | ==0285== | ==&emsp;of which: exposures to relevant CIUs== | ==**New**== |
    | 0283 | Fall-back approach | |

    **Section 5 — Memorandum Items**

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | 0300 | Exposures in default subject to RW of 100% — Total and the six class sheets below | Class before default |
    | 0320 | Exposures in default subject to RW of 150% — Total and the six class sheets below | Class before default |
    | ==0371== | ==Equity transitional: SA higher risk== | ==**New**== |
    | ==0372== | ==Equity transitional: SA other equity== | ==**New**== |
    | ==0373== | ==Equity transitional: IRB higher risk== | ==**New**== |
    | ==0374== | ==Equity transitional: IRB other equity== | ==**New**== |
    | ==0380== | ==Retail and RE: subject to currency mismatch multiplier== | ==**New**== |

    !!! warning "Removed Memorandum Rows"
        Rows **0290** (secured by commercial RE) and **0310** (secured by residential RE) are
        removed — replaced by the detailed real estate breakdown in Section 1 (rows 0330-0360).

    !!! info "Rows 0300 / 0320: the exposure class before default"
        Rows 0300 and 0320 report exposures in the "in default" class (Art. 112(1)(j)) at the
        Art. 127 100% / 150% weights, split by the class each exposure "would otherwise have
        been assigned to ... if they were not in default" (PS1/26 Annex II row 0320, p.97;
        ¶54). The Bank's taxonomy (table OF07.00.01.03) publishes them on the **Total** and on
        six class sheets: central governments or central banks, regional governments or local
        authorities, public sector entities, institutions, corporates and retail. So:

        - a defaulted corporate loan at 150% appears in row 0320 of the Total and of the
          **corporates** sheet;
        - nothing is reported in these rows on the **"in default"** sheet — the Total's data
          point already is the "exposures in default" figure;
        - an exposure whose class before default is **real estate** appears on the **Total
          only**. Annex II ¶52 lists real estate, but the table has no real-estate sheet; the
          Bank's known-issues log (November 2026, issue #27) records the gap and the PRA's
          interim request: report such exposures "in the total sheet s0001 for rows 0300 and
          0320 but do not report such exposures separately to this, until the missing sheet
          0010 is provided in the next taxonomy update". The same holds for an MDB or
          international-organisation exposure, which no table sheet carries either;
        - a defaulted **high-risk** exposure is in **neither** row, on the high-risk sheet or on
          the Total, even at 100% / 150%. Art. 112(2) Table A2 ranks items of particularly high
          risk above exposures in default, so it stays in class (k) and never enters the
          "exposures in default" class these rows report (it shows in row 0015, "of which:
          defaulted", on the high-risk sheet instead). Before rows 0300 / 0320 were keyed on
          the class before default, such a leg was counted in both rows of its own sheet and
          of the Total.

        The class before default is the sealed `reporting_class_pre_default` column: the
        applied class with the default reassignment left out, so a defaulted SME managed as
        retail is retail and a defaulted corporate secured on commercial property is real
        estate. A class sheet with no exposure of its own is still emitted for its memorandum
        row. The CRR C 07.00 rows 0290-0320 are unchanged.

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **"Of which" rows** | 8 rows (0015-0060) | 26+ rows — adds specialised lending (0021-0026), detailed RE breakdown (0330-0360) |
    | **Risk weight rows** | 15 rows (0%-1250% + Other) | 29 rows — adds 15 new granular weights, removes 370% |
    | **CIU approach** | 3 rows | 5 rows — adds "relevant CIUs" sub-rows |
    | **Memorandum items** | 4 rows | 7 rows — adds equity transitional, currency mismatch; removes RE mortgage rows |
    | **Removed rows** | — | 0030 (SME factor), 0035 (infra factor), 0040 (residential mortgages), 0290, 0310 |

???+ example "Row Mapping — Source Code"
    The SA exposure class to row mapping used by the calculator's COREP generator:

    ```python
    --8<-- "src/rwa_calc/reporting/corep/templates.py:72:87"
    ```

??? example "Column Definitions — Source Code"
    ```python
    --8<-- "src/rwa_calc/reporting/corep/templates.py:109:138"
    ```

??? example "Risk Weight Band Definitions — Source Code"
    ```python
    --8<-- "src/rwa_calc/reporting/corep/templates.py:376:392"
    ```

---

## C 08.01 / OF 08.01 — CR IRB Totals

The IRB totals template is filtered by **IRB exposure class** and by **own estimates of
LGD/CCF** (Foundation vs Advanced IRB). It covers the full IRB waterfall: original exposure,
CRM substitution effects, CRM in LGD estimates (with detailed collateral breakdown), exposure
value, LGD, maturity, RWEA, and memorandum items (expected loss, provisions, obligor count).

### Sheets

The sheets differ by regime, and the difference applies to OF 08.01, OF 08.02, OF 08.03 and
OF 08.05 alike (C 08.04 stays keyed by exposure class under both).

=== "CRR (C 08.01)"

    One sheet per IRB exposure class the portfolio holds, keyed by the class
    (`corporate`, `institution`, `retail_mortgage`, …). There is no Total sheet.

=== "Basel 3.1 (OF 08.01)"

    The published axis has seventeen sheets (PS1/26 Annex II §3.3.2 ¶76, and the Bank of
    England taxonomy v4.1.1, table `OF08.01.01.01`): fifteen exposure sub-classes, each under
    **one** approach, and two Totals. The bundle keys them as follows.

    | Code | Published sheet | Bundle key |
    |------|-----------------|------------|
    | 0001 | Total (AIRB approach) | `total_airb` |
    | 0002 | Total (FIRB approach and slotting approach) | `total_firb_slotting` |
    | 0006 | Institutions (FIRB) | `institution_firb` |
    | 0009 | Corporates – Specialised lending (AIRB) | `specialised_lending_airb` |
    | 0010 | Corporates – Specialised lending (FIRB or slotting) | `specialised_lending_firb_slotting` |
    | 0011 | Corporates – Other general corporates, non-SME (AIRB) | `corporate_non_sme_airb` |
    | 0012 | Corporates – Other general corporates, non-SME (FIRB) | `corporate_non_sme_firb` |
    | 0015 | Retail – Qualifying revolving (AIRB) | `retail_qrre_airb` |
    | 0016 | Retail – Other SME (AIRB) | `retail_other_sme_airb` |
    | 0017 | Retail – Other non-SME (AIRB) | `retail_other_non_sme_airb` |
    | 0018 | Retail – Commercial immovable property, SME (AIRB) | `retail_commercial_re_sme_airb` |
    | 0019 | Retail – Commercial immovable property, non-SME (AIRB) | `retail_commercial_re_non_sme_airb` |
    | 0020 | Retail – Residential immovable property, SME (AIRB) | `retail_residential_re_sme_airb` |
    | 0021 | Retail – Residential immovable property, non-SME (AIRB) | `retail_residential_re_non_sme_airb` |
    | 0022 | Corporates – Financial corporates and large corporates (FIRB) | `corporate_financial_large_firb` |
    | 0023 | Corporates – Other general corporates, SME (AIRB) | `corporate_sme_airb` |
    | 0024 | Corporates – Other general corporates, SME (FIRB) | `corporate_sme_firb` |

    Codes 0003–0005, 0007, 0008, 0013 and 0014 do not exist. The Excel export names each tab
    with a short form of the published label.

    **One classification with OF 02.00.** Each OF 02.00 IRB class row is the same data point
    as the total (row 0010, column 0260; column 0020 is column 0276) of one of these sheets —
    row 0297 is sheet 0012, row 0356 is sheet 0011, and so on. Both templates therefore place a
    leg with one definition (`rwa_calc.reporting.corep.irb_sheets`): by approach, by exposure
    class, by SME (the classifier's sub-class, or `is_sme`), by financial-or-large corporate
    (the classifier's sub-class) and, for retail real estate, by property type
    (`commercial` / `cre` is commercial, anything else residential). And OF 02.00 reports one
    of those rows only when its sheet is reported here — a class with no exposures has
    neither. Two choices carried over from OF 02.00:

    - An A-IRB financial or large corporate is reported on sheet 0011 (other general
      corporates, non-SME, AIRB). PS1/26 Art. 147A permits no A-IRB for that sub-class, and
      the published axis has no sheet for it.
    - A leg that moved to a retail guarantor's class while keeping its obligor's F-IRB
      approach stays on its obligor's sheet (retail exposures are A-IRB only, CRR Art. 151(4)).
      Accepted input no longer produces such a leg: the only retail-class guarantor is a
      natural person, and the engine declines a natural person's guarantee of an F-IRB
      exposure (Art. 201, P1.384). The rule stays as a safety net.

    OF 09.02's sub-class rows read the same definition, because the Bank ties each of them
    to the total of these sheets (see [OF 09.02](#c-0902-of-0902-cr-gb-2-geographical-breakdown-irb)).

    **Supervisory slotting** is reported on row 0080 of sheet 0010 and of Total 0002, and
    nowhere else. On those two sheets row 0080 is reported as zero when the firm has no
    slotting exposure. OF 08.02, 08.03 and 08.05 exclude slotting, so their sheet 0010 holds
    F-IRB specialised lending only.

    **The Totals.** Total 0001 is built from the AIRB sheets, Total 0002 from the FIRB and
    slotting sheets, and a firm on one approach reports one Total. Amounts and counts are the
    sum of the sheets (the Bank's rules `boe_b0748` and `boe_b0749`). An exposure-weighted
    average (PD, LGD, maturity) is the average over the exposures the Total covers that carry
    the parameter — a slotting exposure carries no LGD or maturity and does not dilute
    them, and a retail sheet reports no maturity, so the AIRB Total's maturity is the
    average over its non-retail legs. A class sheet averages LGD and maturity the same
    way ("Not every row carries every column, and not every sheet every column", below). The OF 08.05 observed default rate is re-derived from the Total's own counts.
    `boe_b0748` also lists column 0250 (maturity) as a sum; the Total reports the average,
    so that rule breaks on column 0250 wherever two non-retail AIRB sheets report a
    maturity (publisher issue PI-31; banked on the registered `b31/irb-pairings` book,
    whose two A-IRB corporate sheets carry different exposures and maturities so the
    Total's figure is visibly the exposure-weighted mean). A Total has no drill-down of its
    own: open the same cell on a class sheet.

    **Every published sheet is exercised.** Each of the fifteen class sheets is reached by
    a registered portfolio of the supervisory register (P5.81):
    `tests/fixtures/reporting_irb_coverage_portfolio.py` (sheet 0006 by a guarantor's
    inflow alone, sheet 0011 alone, sheets 0016-0020, 0022 and 0024, and the 10% / 20%
    rows 0031 / 0032), `reporting_irb_specialised_lending_portfolio.py` (sheet 0009, beside
    a slotting control on sheet 0010) and `reporting_irb_pairings_portfolio.py`
    (sheets 0011 and 0012 together, and 0011 beside 0023). The first two hold at most one
    non-retail A-IRB sheet and never 0011 beside 0012, so neither raises the PI-02 or PI-31
    break; the pairings book exists for those two. The owner of each sheet is pinned in
    `tests/acceptance/reporting/test_irb_coverage_legs.py`.

    **Known gap: a guaranteed off-balance-sheet item (both regimes).** Annex II splits an
    exposure for the substitution columns "prior to the application of conversion
    factors" (Basel 3.1 c0040) and makes the outflow and inflow "the covered part of the
    original exposure pre-conversion factors" (c0070-c0080, CRR and Basel 3.1 alike;
    c0090 is pre-conversion factors too). On C 08.01 / OF 08.01 and C 08.02 / OF 08.02
    these columns currently take the guarantee's covered *exposure value*, after the
    conversion factor (plan item P1.490). So the coverage book's 60%-guaranteed 20% trade
    item (nominal 800,000) moves 96,000 instead of 480,000 to the institution's sheet,
    and the SME's sheet keeps 704,000 where 320,000 remains. Separately, column 0100 (of
    which off-balance-sheet items, an of-which of c0090) leaves the inflow out on C 08.01
    and C 08.02 in both regimes while c0090 carries it (plan item P1.491): under Basel 3.1
    that files two values for one PRA001 data point (OF 08.01 r0010 c0100 and row 0030
    c0090). Exposure value (c0110) and RWEA are right. Strict xfails in the same test
    file pin the Annex II figures in both regimes and turn XPASS when the reporting is
    fixed.

    **Open question: `boe_b0735` on a guaranteed off-balance-sheet item.** The Bank's
    rule ties OF 08.01 row 0010 c0100 (after substitution) to the sum of OF 08.03 c0020,
    which this calculator reports on the obligor's basis before substitution (Annex II
    allocates OF 08.03 "without considering ... any substitution effects due to CRM";
    see the recorded decision in `reporting/corep/c08.py`). So the rule also fails a
    return that follows Annex II wherever a guarantee moves an off-balance-sheet item's
    covered part to another sheet or to the SA. The EBA deactivated the rule's CRR twin
    (`v09773_m`) in 2021. Publisher issue PI-24 covers only the rule's slotting case, so
    this is recorded as a reading to investigate, not as a publisher issue.

    **Maturity in the filed return.** The PRA001 taxonomy types the exposure-weighted
    average maturity as a whole number: OF 08.01 / OF 08.02 column 0250 in days
    (`eba_met:ii163`) and OF 08.03 column 0080 in years (`eba_met:ii791`), both integer
    metrics. A fraction in either is not valid XBRL. The filing adapter
    (`reporting/filing/canonical.py`) therefore files these two columns rounded to the
    nearest whole day or year, ties to even, as the Bank's XBRL Filing Manual v1.0.1
    rule 2.18 requires of any rounded fact, and states them with `decimals="0"`. So
    912.5 days files as 912, 2.5 years as 2 and 4.58 years as 5. Only the filed return
    is rounded: the generated templates, the ledger and Pillar 3 CR6 keep the exact
    average. Counts (number of obligors) are not rounded — a fractional count is a defect,
    and the filing package still refuses it.

    **A pair with no sheet.** PS1/26 Art. 147A withdraws the IRB approaches for sovereigns
    and A-IRB for institutions. A leg that still carries such a pair is reported on a sheet
    outside the published axis, keyed by class and approach (`institution_airb`,
    `central_govt_central_bank_firb`), counted in its approach's Total — as OF 02.00 counts it
    in its approach row — and recorded in `bundle.errors`. It is never dropped and never added
    to a neighbouring sheet. It cannot be filed: the filing package lists it as
    `sheet_has_no_published_code`.

    !!! warning "Adding the sheets up"
        Because each Total is a sum of the others, anything that adds up **all** the sheets
        counts every exposure twice. Add the class sheets:

        ```python
        from rwa_calc.reporting.corep.c08_sheets import c08_class_sheets

        irb_rwea = sum(
            sheet.filter(pl.col("row_ref") == "0010")["0260"][0]
            for sheet in c08_class_sheets(bundle.c08_01).values()
        )
        ```

        Before 2026-11-13 the Basel 3.1 sheets were keyed by exposure class alone, with no
        Totals — a coarser partition than the published axis, so none of their figures could
        be filed.

### Column Structure

=== "CRR (C 08.01)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | PD assigned to obligor grade or pool (%) | Internal Rating |
    | 0020 | Original exposure pre conversion factors | Exposure |
    | 0030 | &emsp;Of which: large financial sector entities | Exposure |
    | 0040 | (-) Guarantees | CRM Substitution: Unfunded |
    | 0050 | (-) Credit derivatives | CRM Substitution: Unfunded |
    | 0060 | (-) Other funded credit protection | CRM Substitution: Funded |
    | 0070 | (-) Substitution outflows | CRM Substitution |
    | 0080 | Substitution inflows (+) | CRM Substitution |
    | 0090 | Exposure after CRM substitution pre CCFs | Post-CRM |
    | 0100 | &emsp;Of which: off balance sheet | Post-CRM |
    | 0110 | Exposure value | Exposure Value |
    | 0120 | &emsp;Of which: off balance sheet | Exposure Value |
    | 0130 | &emsp;Of which: arising from CCR | Exposure Value |
    | 0140 | &emsp;Of which: large financial sector entities | Exposure Value |

    !!! warning "Null Columns — CCR and Off-BS Breakdown"
        Column **0130** ("Of which: arising from CCR") is always null. **Not because CCR is out
        of scope** — the engine computes counterparty credit risk and reports it in
        [C 07.00 rows 0090–0130](#c-0700-of-0700-cr-sa) — but because the engine risk-weights CCR
        under **SA**-CCR, so no CCR exposure value reaches an IRB template. The column carries no
        binding: an IRB-routed CCR exposure (an IRB-permissioned counterparty, whose derivative
        takes the SA-CCR EAD into the IRB risk-weight function) would not be broken out here.
        Column **0120** ("Of which: off balance sheet" under Exposure Value) is also null
        (implementation Phase 2B). Column **0030** ("Of which: large financial sector entities")
        is null (Phase 2F).

    | 0150 | Guarantees (own LGD estimates) | CRM in LGD: Unfunded |
    | 0160 | Credit derivatives (own LGD estimates) | CRM in LGD: Unfunded |
    | 0170 | Other funded credit protection (own LGD estimates) | CRM in LGD: Funded |
    | 0171 | &emsp;Cash on deposit | CRM in LGD: Funded |
    | 0172 | &emsp;Life insurance policies | CRM in LGD: Funded |
    | 0173 | &emsp;Instruments held by a third party | CRM in LGD: Funded |
    | 0180 | Eligible financial collateral | CRM in LGD: Funded |
    | 0190 | &emsp;Other eligible collateral: Real estate | CRM in LGD: Funded |
    | 0200 | &emsp;Other eligible collateral: Other physical | CRM in LGD: Funded |
    | 0210 | &emsp;Other eligible collateral: Receivables | CRM in LGD: Funded |
    | 0220 | Subject to double default treatment: Unfunded | Double Default |
    | 0230 | Exposure-weighted average LGD (%) | Parameters |
    | 0240 | &emsp;For large financial sector entities | Parameters |
    | 0250 | Exposure-weighted average maturity (days) | Parameters |
    | 0255 | RWEA pre supporting factors | RWEA |
    | 0256 | (-) SME supporting factor adjustment | RWEA |
    | 0257 | (-) Infrastructure supporting factor adjustment | RWEA |
    | 0260 | RWEA after supporting factors | RWEA |
    | 0270 | &emsp;Of which: large financial sector entities | RWEA |
    | 0280 | Expected loss amount | Memorandum |
    | 0290 | (-) Value adjustments and provisions | Memorandum |
    | 0300 | Number of obligors | Memorandum |
    | 0310 | Pre-credit derivatives RWEA | Memorandum |

=== "Basel 3.1 (OF 08.01)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | PD assigned to obligor grade or pool (%) | Internal Rating | No cell on rows 0080 / 0170 |
    | 0020 | Original exposure pre conversion factors | Exposure | |
    | 0030 | &emsp;Of which: large financial sector entities | Exposure | |
    | ==0035== | ==(-) Adjustment due to on-balance sheet netting== | ==Exposure== | ==**New**== |
    | 0040 | (-) Guarantees | CRM Substitution: Unfunded | |
    | 0050 | (-) Credit derivatives | CRM Substitution: Unfunded | |
    | 0060 | (-) Other funded credit protection | CRM Substitution: Funded | |
    | 0070 | (-) Substitution outflows | CRM Substitution | |
    | 0080 | Substitution inflows (+) | CRM Substitution | |
    | 0090 | Exposure after CRM substitution pre CCFs | Post-CRM | |
    | 0100 | &emsp;Of which: off balance sheet | Post-CRM | |
    | ==0101== | ==Volatility adjustment to the exposure (Slotting)== | ==Fin. Collateral Comprehensive== | ==**New**== |
    | ==0102== | ==(-) Financial collateral adjusted value Cvam (Slotting)== | ==Fin. Collateral Comprehensive== | ==**New**== |
    | ==0103== | ==(-) Of which: volatility and maturity adj (Slotting)== | ==Fin. Collateral Comprehensive== | ==**New**== |
    | ==0104== | ==Exposure after all CRM pre CCFs (Slotting)== | ==Fin. Collateral Comprehensive== | ==**New**== |
    | 0110 | Exposure value | Exposure Value | |
    | 0120 | &emsp;Of which: off balance sheet | Exposure Value | |
    | ==0125== | ==&emsp;Of which: defaulted== | ==Exposure Value== | ==**New**== |
    | 0130 | &emsp;Of which: arising from CCR | Exposure Value | |
    | 0140 | &emsp;Of which: large financial sector entities | Exposure Value | |

    !!! warning "Null Columns — CCR and Off-BS Breakdown"
        Columns **0120** (off-BS EAD), **0130** (CCR EAD), and **0030** (LFSE) are always null —
        same as CRR, and for the same reason: the CCR book is SA-risk-weighted and reports in
        OF 07.00, not in an IRB template. See CRR tab. Additionally, B31-only columns
        **0101–0104** (slotting FCCM) and **0275–0276** (output floor SA-equivalent) are null
        (Phase 3A/2D).

    | 0150 | Guarantees | CRM in LGD: Unfunded | |
    | 0160 | Credit derivatives | CRM in LGD: Unfunded | |
    | 0170 | Other funded credit protection | CRM in LGD: Funded | |
    | 0171 | &emsp;Cash on deposit | CRM in LGD: Funded | |
    | 0172 | &emsp;Life insurance policies | CRM in LGD: Funded | |
    | 0173 | &emsp;Instruments held by a third party | CRM in LGD: Funded | |
    | 0180 | Eligible financial collateral | CRM in LGD: Funded | |
    | 0190 | &emsp;Other eligible collateral: Real estate | CRM in LGD: Funded | |
    | 0200 | &emsp;Other eligible collateral: Other physical | CRM in LGD: Funded | |
    | 0210 | &emsp;Other eligible collateral: Receivables | CRM in LGD: Funded | |
    | ~~0220~~ | ~~Subject to double default treatment~~ | | **Removed** |
    | 0230 | Exposure-weighted average LGD (%) | Parameters | |
    | 0240 | &emsp;For large financial sector entities | Parameters | |
    | 0250 | Exposure-weighted average maturity (days) | Parameters | |
    | ==0251== | ==RWEA pre adjustments== | ==RWEA== | ==**New**== |
    | ==0252== | ==Adjustment due to post-model adjustments== | ==RWEA== | ==**New**== |
    | ==0253== | ==Adjustment due to mortgage RW floor== | ==RWEA== | ==**New**== |
    | ==0254== | ==Unrecognised exposure adjustments== | ==RWEA== | ==**New**== |
    | ~~0255~~ | ~~RWEA pre supporting factors~~ | | **Removed** |
    | ~~0256~~ | ~~(-) SME supporting factor adjustment~~ | | **Removed** |
    | ~~0257~~ | ~~(-) Infrastructure supporting factor adjustment~~ | | **Removed** |
    | 0260 | RWEA after adjustments | RWEA | Changed |
    | ==0265== | ==&emsp;Of which: defaulted== | ==RWEA== | ==**New**== |
    | 0270 | &emsp;Of which: large financial sector entities | RWEA | |
    | ==0275== | ==Non-modelled approaches: exposure value== | ==Output Floor== | ==**New**== |
    | ==0276== | ==Non-modelled approaches: RWEA== | ==Output Floor== | ==**New**== |
    | 0280 | Expected loss amount (pre post-model adj) | Memorandum | Changed |
    | ==0281== | ==Adjustment to EL due to post-model adjustments== | ==Memorandum== | ==**New**== |
    | ==0282== | ==Expected loss amount after post-model adjustments== | ==Memorandum== | ==**New**== |
    | 0290 | (-) Value adjustments and provisions | Memorandum | |
    | 0300 | Number of obligors | Memorandum | |
    | 0310 | Pre-credit derivatives RWEA | Memorandum | |

=== "Differences Summary"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Added** | 0035 | On-balance sheet netting (same as OF 07.00) |
    | **Added** | 0101-0104 | Financial Collateral Comprehensive Method columns for slotting approach |
    | **Added** | 0125, 0265 | "Of which: defaulted" for exposure value and RWEA |
    | **Added** | 0251-0254 | Post-model adjustment columns (pre-adj RWEA, post-model adj, mortgage RW floor, unrecognised exposure adj) |
    | **Added** | 0275-0276 | Output floor columns (SA-equivalent exposure value and RWEA) |
    | **Added** | 0281-0282 | Post-model adjustments to expected loss |
    | **Removed** | 0220 | Double default treatment (removed in Basel 3.1) |
    | **Removed** | 0255-0257 | Supporting factor columns (SME and infrastructure factors removed) |
    | **Kept** | 0010 | PD column — Annex I and the PRA001 taxonomy keep it on every sheet; greyed (no cell) on rows 0080 and 0170 |

!!! note "Column 0010 — what the PD is, both regimes"
    Column 0010 reports the **exposure-weighted average of the post-input-floor PD**
    (`pd_floored`, a decimal fraction) over the row's legs that **carry a PD**, weighted
    by the exposure value — the CRR Annex II C 08.01 definition ("the exposure weighted
    average of the PDs assigned to the obligor grades or pools included in the
    aggregation ... The exposure value (column 0110) shall be used"). PS1/26 Annex II
    gives OF 08.01 column 0010 no instruction of its own (its column table starts at
    0020) but defines OF 08.02 column 0010 and OF 09.02 column 0080 by reference to it.

    - **Slotting legs are left out, not averaged in as zero.** A slotting exposure has
      no PD, so a row made of slotting exposure alone — row 0080, and rows 0010 / 0020 /
      0030 of a specialised-lending sheet with no F-IRB legs — reports **no** PD. Under
      CRR such a row used to report 0.0. The Total sheets apply the same rule.
    - **Post-floor**, because that is what OF 08.02 column 0010 and OF 09.02 column 0080
      report and what `boe_b0356` ("PD floor for these exposures is 0.05%") checks.
    - **Known limits.** `boe_b0356` (Warning) still fails on rows 0010 / 0020 / 0030 of
      sheet 0010 when they hold slotting exposure only: the rule asks for a PD the
      exposure does not have (a limit of the published rule). A defaulted obligor enters
      the average at a PD of 100% (CRR / PS1/26 Art. 160(3) and 163(2), P1.381) — the
      same figure OF 08.02, 08.03 and 09.02 report.

!!! info "Not every row carries every column, and not every sheet every column"
    Two kinds of cell are left empty on purpose.

    **Columns Annex II says not to fill on a sheet** (both bound to no figure on that
    sheet, so a Total adds up or averages only what its sheets report):

    - **Column 0250 (maturity) on a retail sheet**, C / OF 08.01 and 08.02, **both
      regimes** — *"This column shall therefore not be filled in for the exposure class
      'retail' or for exposures subject to the slotting approach"* (PS1/26 Annex II p.111;
      CRR Annex II says the same of C 08.01). C / OF 08.03 column 0080 already did this.
      Before 2026-11-16 retail sheets reported the legs' maturity and the AIRB Total
      averaged it in.
    - **Column 0254 (unrecognised exposure adjustments) on an F-IRB or slotting sheet**
      (0002, 0006, 0010, 0012, 0022, 0024 and any F-IRB sheet off the published axis),
      OF 08.01 and 08.02 — *"This column shall not be reported for sheets relating to the
      FIRB approach or the slotting approach"* (p.112). These sheets used to report 0.0.
      The engine applies the adjustment to Advanced IRB legs only (Art. 166D(6); P1.399), so
      an F-IRB sheet's column 0260 still equals columns 0251-0253 at any
      `unrecognised_exposure_scalar` (`boe_b0751`).

    **Cells the published sheet does not have** (Basel 3.1, OF 08.01). The PRA001 taxonomy
    has no data point for 279 of the template's row-by-column positions on any sheet, and
    seven more depend on the sheet. Among them: column 0310 (RWEA pre credit derivatives) is
    published on the Total row 0010 and the counterparty-credit-risk rows 0040-0060 only (and
    on row 0017 of sheet 0010); the "of which" columns (large financial sector
    entities, off balance sheet, defaulted) are not on the exposure-type rows; the slotting
    row 0080 has no PD, LGD, maturity, CRM-in-LGD or output-floor columns; the
    unrated-corporate rows 0190 / 0200 have no column 0104. The generator still computes
    them — column 0090 is a waterfall over columns that some rows do not publish, and each
    Total is the sum of its sheets — and then leaves them empty on every sheet, Totals
    included. The list is held to the taxonomy sheet by sheet
    (`corep/of08_published_cells.py`).

    One family is the Bank's open issue: rows 0017 and 0020 column 0035 (on-balance-sheet
    netting) are missing on sheet 0019 (retail, commercial immovable property, non-SME)
    only. The Bank's known-issues log (item 25) asks firms to *"report this data in the total
    AIRB sheet s0001 but do not report it separately until the next taxonomy update"* — so
    that netting is in Total 0001 and not on sheet 0019. The CRR layout is unchanged.

    And one kind of **exposure** is left out of cells it is on: **slotting exposures in the
    LGD and maturity columns** (0230, 0240, 0250), both regimes. They are left out per
    exposure, not per sheet, because sheet 0010 holds F-IRB
    specialised lending beside slotting and its LGD and maturity are reported. Each column
    is the exposure-weighted average over the row's legs that carry the parameter, as
    column 0010 (PD) is, so a slotting leg (which carries neither) is left out rather than
    averaged in as zero. PS1/26 Annex II p.111, column 0230: *"Data shall not be reported
    for specialised lending exposures subject to the slotting approach"*; column 0250:
    *"... or for exposures subject to the slotting approach"*. CRR Annex II excludes slotting
    from column 0230 (p.103) but names only retail for column 0250 (p.104); the CRR cell is
    left out too, because the engine carries no Article 162 maturity for a slotting
    exposure. Before 2026-11-17 a row of slotting exposure alone reported 0.0 in both
    columns, and a row holding F-IRB specialised lending beside slotting reported a
    diluted average.

### Row Structure

=== "CRR (C 08.01)"

    | Ref | Row |
    |-----|-----|
    | 0010 | **TOTAL EXPOSURES** |
    | 0015 | of which: Exposures subject to SME-supporting factor |
    | 0016 | of which: Exposures subject to infrastructure supporting factor |
    | | **BREAKDOWN BY EXPOSURE TYPES** |
    | 0020 | On balance sheet items subject to credit risk |
    | 0030 | Off balance sheet items subject to credit risk |
    | 0040 | SFT netting sets |
    | 0050 | Derivatives & Long Settlement Transactions netting sets |
    | 0060 | From Contractual Cross Product netting sets |

    !!! warning "Null Rows — CCR reports under C 07.00, not here"
        Rows **0040–0060** (SFT netting sets, derivatives and long settlement transactions,
        cross-product netting) are always null. The pipeline **does** produce counterparty credit
        risk exposure data — it risk-weights it under **SA**-CCR, so it lands in
        [C 07.00 rows 0090–0130](#c-0700-of-0700-cr-sa), the SA template. Only rows 0020 (on-BS)
        and 0030 (off-BS) are populated here. These three rows carry no binding, so an IRB-routed
        CCR exposure would not be broken out; IRB CCR would also be reported in OF 34.07, which
        is not yet implemented.

    | | **CALCULATION APPROACHES** |
    | 0070 | Exposures assigned to obligor grades or pools: Total |
    | 0080 | Specialised lending slotting approach: Total |
    | 0160 | Alternative treatment: Secured by real estate |
    | 0170 | Exposures from free deliveries (alternative RW treatment or 100%) |
    | 0180 | Dilution risk: Total purchased receivables |

=== "Basel 3.1 (OF 08.01)"

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | 0010 | **TOTAL EXPOSURES** | |
    | ==0017== | ==of which: revolving loan commitments== | ==**New**== |
    | | **BREAKDOWN BY EXPOSURE TYPES** | |
    | 0020 | On balance sheet items subject to credit risk | |
    | 0030 | Off balance sheet items subject to credit risk | |
    | ==0031== | ==&emsp;of which: conversion factor 10%== | ==**New**== |
    | ==0032== | ==&emsp;of which: conversion factor 20%== | ==**New**== |
    | ==0001== | ==&emsp;of which: conversion factor 40%== | ==**New**== |
    | ==0033== | ==&emsp;of which: conversion factor 50%== | ==**New**== |
    | ==0034== | ==&emsp;of which: conversion factor 100%== | ==**New**== |
    | ==0035== | ==&emsp;of which: own estimate (conversion factor or EAD)== | ==**New**== |
    | 0040 | SFT netting sets | |
    | 0050 | Derivatives & Long Settlement Transactions netting sets | |
    | 0060 | From Contractual Cross Product netting sets | |

    !!! info "Rows 0031, 0032, 0001, 0033, 0034, 0035 — off-balance-sheet items by conversion factor"
        Row 0030 is broken down by the conversion factor each item is reported at, in the
        published order — **row 0001 is the 40% bucket** and sits between 0032 and 0033
        (PRA001 v4.1.1 table `OF08.01.01.01`). PS1/26 Annex II p.116: slotting, F-IRB, and
        A-IRB items where *"neither conversion factors nor EADs are estimated"* go in the row of
        their Art. 111 Table A1 factor; A-IRB items *"for which conversion factors are
        estimated, or where EADs are estimated directly"* go in row **0035**.

        - Each leg is placed by `corep/ccf_buckets.py`: row 0035 when its origin approach is
          A-IRB and it is a revolving loan commitment (`is_revolving` and
          `is_obs_commitment`, not a flagged Art. 166A(5) purchased-receivables commitment)
          that carries an own estimate of EAD (`ead_modelled`, Art. 166D(3)) or whose own
          estimate of conversion factor was applied (`ccf_modelled`, Art. 166D(1)(a)) — the
          engine's own population for both routes; otherwise the Table A1 row its applied
          `ccf` equals (rounded to four places). An issued item under a revolving facility
          therefore files by its Table A1 factor. The own-estimate test wins: an own estimate floored
          at half of a 40% item is 0.20 and still goes in row 0035, not the 20% row.
        - An own estimate of exactly 100% is filed in row 0034 with identical figures: the
          engine's eligibility flag is not sealed per leg, so "applied" is read as "below 100%".
        - Every additive column of row 0030 is the sum of the six rows (`boe_b0741`,
          `boe_b0742`), the column-0080 substitution inflow included (split by the bucket of
          the leg it came from). An empty bucket is reported empty, not zero; the thirteen
          columns the taxonomy does not publish on these rows (`0030`, `0035`, `0100`, `0120`,
          `0125`, `0130`, `0140`, `0240`, `0265`, `0270`, `0275`, `0276`, `0310`) are left out.
        - `boe_b0742` also adds the rows on column **0250** (an exposure-weighted average
          maturity) and **0300** (a count of obligors), which do not add: two buckets carrying
          the same maturity break it (1,673 against 1,673 + 1,673 on `irb-shapes`). That is a
          limit of the published rule, recorded in the supervisory register, not a figure to
          change.
        - Off-balance-sheet money that falls in no bucket (a factor that is no Table A1 factor
          and no own estimate) stays in row 0030 and is logged as a WARNING with its amount.

    !!! warning "Null Rows — CCR"
        Rows **0040–0060** are null — the CCR book is SA-risk-weighted and reports in OF 07.00
        rows 0090–0130 (see CRR tab).

    | | **CALCULATION APPROACHES** | |
    | 0070 | Exposures assigned to obligor grades or pools: Total | |
    | 0080 | Specialised lending slotting approach: Total | |
    | ~~0160~~ | ~~Alternative treatment: Secured by real estate~~ | **Removed** |
    | 0170 | Exposures from free deliveries | |
    | ==0175== | ==Purchased receivables== | ==**New**== |
    | 0180 | Dilution risk: Total purchased receivables | |
    | ==0190== | ==Corporates without ECAI== | ==**New**== |
    | ==0200== | ==&emsp;of which: investment grade== | ==**New**== |

    !!! info "Why rows 0190 / 0200 exist — output floor only (Art. 122(6)–(8))"
        These rows are **not** a general SA reporting requirement. They exist solely to
        enable the **output-floor S-TREA leg** for IRB firms that have unrated exposures
        in the *financial corporates and large corporates* exposure subclass (Art. 147(2)(c)(ii),
        cross-ref Art. 147A(1)(e); the "large corporate" definition is annual revenue above
        GBP 440 million per Art. 147(4C)(b)(ii)).

        Under PRA PS1/26 Art. 122(8), an IRB firm computing the output floor must, for IRB
        exposures within the corporate exposure class without an ECAI assessment, **either**:

        - **(a)** assign a flat **100%** SA risk weight (the Art. 122(5) default), or
        - **(b)** apply the Art. 122(6) *weights* — on notice to the PRA; the Art. 122(6)
          SA permission is not required (`output_floor_investment_grade_election`):
            - **65%** for exposures the firm has assessed as *investment grade*
              (Art. 122(6)(a), conditions in Art. 122(9)–(10))
            - **135%** for exposures assessed as *not investment grade* (Art. 122(6)(b))

        Row **0190** captures the total IRB carrying value of unrated corporates routed
        into the SA leg of the floor; row **0200** ("of which: investment grade") isolates
        the 65%-weighted subset so supervisors can verify the `0.65 × IG + 1.35 × non-IG`
        split versus the flat-100% alternative.

        Annex II requires row 0200 to be "consistent with approach used for the purpose of
        calculating the output floor", so the generator reads the engine's sealed
        `sa_investment_grade_assessed` column, never the raw `cp_is_investment_grade`
        input. The reading is the weight-governing one: row 0200 holds a leg only where
        the investment-grade assessment sets its output-floor weight — the 65% under
        branch (b). A leg assessed investment grade whose weight another rule sets is left
        out, alike: an SME (Art. 122(11), 85%), a subordinated instrument (Art. 133(5),
        150% — Art. 112(1)(p), and Art. 122(8) reaches only point (g)) and an exposure in
        default (Art. 127). Row 0190 still holds the SME leg (on the SME sheet) and the
        subordinated leg. Under branch (a) no leg's weight is set by the assessment and
        row 0200 is **left unreported** (an empty cell, not a zero); row 0190 is populated
        under either branch (P1.475).

        These rows feed the S-TREA term in the output floor formula
        `max(U-TREA, x · S-TREA + OF-ADJ)` (see
        [OF 02.01 — Output Floor Comparison](#of-0201-output-floor-comparison-basel-31-only)),
        where `x` phases from 60% in 2027 to 72.5% from 2030 per Art. 92(5).

        > **Details:** Risk-weight values are sourced from the canonical
        > [SA risk weights — additional Basel 3.1 corporate treatments](../specifications/crr/sa-risk-weights.md#additional-basel-31-corporate-treatments).
        > Do not duplicate the table here.

    !!! warning "Removed Rows"
        Rows **0015** (SME factor), **0016** (infrastructure factor), and **0160** (alternative
        RE treatment) are removed under Basel 3.1.

=== "Differences Summary"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Added** | 0017 | Revolving loan commitments breakdown |
    | **Added** | 0031, 0032, 0001, 0033, 0034, 0035 | Off-balance sheet items by conversion factor (10%, 20%, 40%, 50%, 100%, own estimate) |
    | **Added** | 0175 | Purchased receivables (explicit row) |
    | **Added** | 0190, 0200 | Corporates without ECAI / investment grade (output floor) |
    | **Removed** | 0015 | SME supporting factor |
    | **Removed** | 0016 | Infrastructure supporting factor |
    | **Removed** | 0160 | Alternative treatment: Secured by real estate |

???+ example "IRB Row Mapping — Source Code"
    ```python
    --8<-- "src/rwa_calc/reporting/corep/templates.py:91:101"
    ```

??? example "Column Definitions — Source Code"
    ```python
    --8<-- "src/rwa_calc/reporting/corep/templates.py:676:689"
    ```

---

## C 08.02 / OF 08.02 — CR IRB by Obligor Grade

C 08.02 disaggregates C 08.01 by **individual obligor grade or pool** from the firm's
internal rating system. It uses the same column structure as C 08.01 with the addition of
an obligor grade identifier column.

!!! info "Dynamic Rows"
    Unlike C 07.00 and C 08.01, this template has **no pre-defined data rows**. Each row
    represents one PD grade or pool from the firm's internal rating system. Rows are ordered
    from best to worst credit quality, with defaulted obligors last. The number of rows varies
    by firm and exposure class.

### Structure

=== "CRR (C 08.02)"

    - **Column 0005**: Obligor grade row identifier
    - **Columns 0010-0310**: Identical to C 08.01 (including PD in column 0010)
    - Rows ordered by PD: best credit quality first, defaulted (PD = 100%) last
    - Excludes exposures subject to the alternative RE collateral treatment

=== "Basel 3.1 (OF 08.02)"

    - **Column 0005**: Obligor grade row identifier
    - **Columns 0010-0310**: Identical to OF 08.01 (including PD in column 0010)
    - ==**New columns 0001, 0101-0105**==: Off-balance sheet CCF breakdown columns per obligor grade
    - PD ordering uses PDs **without** input floor adjustments
    - Excludes slotting approach exposures (slotting has its own template OF 08.03)

=== "Differences Summary"

    | Change | Description |
    |--------|-------------|
    | **PD column** | Column 0010 in both OF 08.01 and OF 08.02, as under CRR |
    | **CCF breakdown** | New columns 0001, 0101-0105 for off-BS items by CCF bucket |
    | **PD ordering** | Basel 3.1 uses PDs without input floor adjustments |
    | **Slotting excluded** | Slotting exposures reported separately (new OF 08.03) |
    | **Alt RE removed** | CRR exclusion for alternative RE treatment no longer applies |
    | **Double default** | Column 0220 removed (same as OF 08.01) |
    | **Supporting factors** | Columns 0255-0257 removed (same as OF 08.01) |
    | **Post-model adj** | New columns 0251-0254, 0281-0282 (same as OF 08.01) |
    | **Output floor** | New columns 0275-0276 (same as OF 08.01) |

??? example "PD Band Definitions — Source Code"
    The calculator groups obligor grades into standardised PD bands for aggregation:

    ```python
    --8<-- "src/rwa_calc/reporting/corep/templates.py:630:641"
    ```

---

## C 08.03 / OF 08.03 — CR IRB PD Ranges

C 08.03 aggregates IRB exposures into fixed PD range buckets for disclosure under
Article 452(g). It provides a standardised view of key risk parameters (PD, LGD, CCF,
RWEA, EL) across comparable PD bands. This template excludes slotting exposures
(reported in C 08.06) and CCR exposures.

### Column Structure

=== "CRR (C 08.03)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | On-balance sheet exposures | Exposure |
    | 0020 | Off-balance sheet exposures pre conversion factors | Exposure |
    | 0030 | Exposure weighted average conversion factors | Parameters |
    | 0040 | Exposure value post conversion factors and post CRM | Exposure Value |
    | 0050 | Exposure weighted average PD (%) | Parameters |
    | 0060 | Number of obligors | Parameters |
    | 0070 | Exposure weighted average LGD (%) | Parameters |
    | 0080 | Exposure-weighted average maturity (years) | Parameters |
    | 0090 | Risk-weighted exposure amount after supporting factors | RWEA |
    | 0100 | Expected loss amount | Memorandum |
    | 0110 | Value adjustments and provisions | Memorandum |

=== "Basel 3.1 (OF 08.03)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | On-balance sheet exposures | Exposure | |
    | 0020 | Off-balance sheet exposures pre conversion factors | Exposure | |
    | 0030 | Exposure weighted average conversion factors | Parameters | |
    | 0040 | Exposure value post conversion factors and post CRM | Exposure Value | |
    | ==0050== | ==Exposure weighted average PD (post input floor) (%)== | ==Parameters== | ==**Changed**== |
    | 0060 | Number of obligors | Parameters | |
    | ==0070== | ==Exposure weighted average LGD (%)== | ==Parameters== | ==**Changed** (includes input floors, downturn)== |
    | 0080 | Exposure-weighted average maturity (years) | Parameters | |
    | ==0090== | ==Risk-weighted exposure amount== | ==RWEA== | ==**Changed** (no supporting factors)== |
    | 0100 | Expected loss amount | Memorandum | |
    | 0110 | Value adjustments and provisions | Memorandum | |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Changed** | 0050 | PD now explicitly labelled "post input floor" — reflects new PD floors (Art 160(1), 163(1)) |
    | **Changed** | 0070 | LGD explicitly includes CRM effects, input floors, and downturn conditions |
    | **Changed** | 0090 | "RWEA" — no longer "after supporting factors" (Art 501/501a removed) |

### Row Structure

The PD scale is **hierarchical, not a partition**. Rows 0010, 0070, 0100 and 0130 are
parent bands that repeat their span as the finer sub-breakdown indented beneath them, so
a parent row *overlaps* its children and equals their sum. The published validation rules
assert exactly that — EBA `v09753`–`v09756` / BoE `boe_b0767`–`boe_b0770`, e.g.
`{r0070} = {r0080} + {r0090}`. Summing every emitted row therefore double-counts;
aggregate over the leaf bands only.

=== "CRR (C 08.03)"

    | Ref | PD Range |
    |-----|----------|
    | 0010 | 0.00 to < 0.15 |
    | 0020 | &emsp;0.00 to < 0.10 |
    | 0030 | &emsp;0.10 to < 0.15 |
    | 0040 | 0.15 to < 0.25 |
    | 0050 | 0.25 to < 0.50 |
    | 0060 | 0.50 to < 0.75 |
    | 0070 | 0.75 to < 2.50 |
    | 0080 | &emsp;0.75 to < 1.75 |
    | 0090 | &emsp;1.75 to < 2.50 |
    | 0100 | 2.50 to < 10.00 |
    | 0110 | &emsp;2.50 to < 5.00 |
    | 0120 | &emsp;5.00 to < 10.00 |
    | 0130 | 10.00 to < 100.00 |
    | 0140 | &emsp;10.00 to < 20.00 |
    | 0150 | &emsp;20.00 to < 30.00 |
    | 0160 | &emsp;30.00 to < 100.00 |
    | 0170 | 100.00 (Default) |

=== "Basel 3.1 (OF 08.03)"

    | Ref | PD Range | vs CRR |
    |-----|----------|--------|
    | 0010 | 0.00 to < 0.15 | |
    | 0015 | &emsp;0.00 to < 0.05 | **New** — CRR row 0020 is split at 0.05% |
    | 0025 | &emsp;0.05 to < 0.10 | **New** — the other half of CRR row 0020 |
    | 0030 | &emsp;0.10 to < 0.15 | |
    | 0040 | 0.15 to < 0.25 | |
    | 0050 | 0.25 to < 0.50 | |
    | 0060 | 0.50 to < 0.75 | |
    | 0070 | 0.75 to < 2.50 | |
    | 0080 | &emsp;0.75 to < 1.75 | |
    | 0090 | &emsp;1.75 to < 2.50 | |
    | 0100 | 2.50 to < 10.00 | |
    | 0110 | &emsp;2.50 to < 5.00 | |
    | 0120 | &emsp;5.00 to < 10.00 | |
    | 0130 | 10.00 to < 100.00 | |
    | 0140 | &emsp;10.00 to < 20.00 | |
    | 0150 | &emsp;20.00 to < 30.00 | |
    | 0160 | &emsp;30.00 to < 100.00 | |
    | 0170 | 100.00 (Default) | |

    !!! info "PD Range Allocation"
        In Basel 3.1, exposures are allocated to PD range buckets using the PD estimate
        **without** input floor adjustments (pre-floor PD). The weighted average PD reported
        in column 0050 uses the **post-floor** PD. Slotting exposures are excluded from this
        template and reported in OF 08.06.

    !!! warning "18 rows, not 17"
        OF 08.03 splits the CRR `0.00 to < 0.10` child band at 0.05%, replacing row 0020
        with rows **0015** and **0025**. That is the only row-axis change from C 08.03,
        and it takes the template to 18 rows. Pillar 3 template UKB CR6 does **not**
        follow — it keeps `0.00 to < 0.10` in both regimes.

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **PD column** | "Average PD" | "Average PD (post input floor)" — explicitly reflects PD floors |
    | **LGD column** | Final LGD after CRM and downturn | Same, plus explicitly includes input floors |
    | **RWEA** | "After supporting factors" | "RWEA" — supporting factors removed |
    | **PD allocation** | PD-based bucket assignment | Uses pre-input-floor PD for bucket allocation |
    | **Slotting** | Excluded (in C 08.06) | Excluded (in OF 08.06) |

---

## C 08.04 / OF 08.04 — CR IRB RWEA Flow Statements

C 08.04 reports quarter-over-quarter movements in IRB RWEA, decomposed into seven
standardised driver categories. This template excludes CCR exposures. It is submitted
once per IRB exposure class.

### Column Structure

=== "CRR (C 08.04)"

    | Ref | Column |
    |-----|--------|
    | 0010 | Risk-weighted exposure amount (after supporting factors) |

=== "Basel 3.1 (OF 08.04)"

    | Ref | Column | vs CRR |
    |-----|--------|--------|
    | ==0010== | ==Risk-weighted exposure amount== | ==**Changed** (no supporting factors)== |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Changed** | 0010 | "RWEA" — no longer references supporting factors (Art 501/501a removed) |

### Row Structure

=== "CRR (C 08.04)"

    | Ref | Row |
    |-----|-----|
    | 0010 | RWEA at the end of the previous reporting period |
    | 0020 | Asset size (+/-) |
    | 0030 | Asset quality (+/-) |
    | 0040 | Model updates (+/-) |
    | 0050 | Methodology and policy (+/-) |
    | 0060 | Acquisitions and disposals (+/-) |
    | 0070 | Foreign exchange movements (+/-) |
    | 0080 | Other (+/-) |
    | 0090 | RWEA at the end of the reporting period |

=== "Basel 3.1 (OF 08.04)"

    Identical row structure to CRR. All 9 rows (0010–0090) are unchanged.

    | Ref | Row |
    |-----|-----|
    | 0010 | RWEA at the end of the previous reporting period |
    | 0020 | Asset size (+/-) |
    | 0030 | Asset quality (+/-) |
    | 0040 | Model updates (+/-) |
    | 0050 | Methodology and policy (+/-) |
    | 0060 | Acquisitions and disposals (+/-) |
    | 0070 | Foreign exchange movements (+/-) |
    | 0080 | Other (+/-) |
    | 0090 | RWEA at the end of the reporting period |

    !!! info "Transitional Arrangements"
        Any RWEA changes arising from transitional arrangements (Chapter 4 of the Credit
        Risk: General Provisions (CRR) Part) are reported in row 0050 (Methodology and policy).

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **RWEA column** | "After supporting factors" | "RWEA" — supporting factors removed |
    | **Rows** | 9 rows (0010–0090) | Identical — no changes |
    | **Overall** | Virtually identical between frameworks |  |

### Implementation Notes

C 08.04 / OF 08.04 is implemented in v0.1.169. The pipeline provides current-period
data only, so:

- **Row 0090** (closing RWEA) is populated from `rwa_final` per exposure class
- **Row 0010** (opening RWEA) and **rows 0020–0080** (movement drivers) are null —
  they require prior-period comparison data that a single pipeline run cannot produce
- Slotting exposures are excluded (C 08.06 covers specialised lending separately)
- Template definitions: `CRR_C08_04_COLUMNS`, `B31_C08_04_COLUMNS`, `C08_04_ROWS`
- Generator: `_generate_all_c08_04()`, `_generate_c08_04_for_class()`
- Bundle field: `COREPTemplateBundle.c08_04: dict[str, pl.DataFrame]`

To populate the full flow statement, callers can supply prior-period RWEA externally
and merge it with the generated template.

---

## C 08.05 / OF 08.05 — CR IRB PD Back-Testing

C 08.05 reports **PD model back-testing** per IRB exposure class — comparing
model-assigned PDs against realised one-year default rates across the same fixed
PD range buckets used in C 08.03. This template is the supervisory back-testing view
that supports IRB model validation under CRR Art. 180. One submission is filed per
IRB exposure class. Slotting and CCR exposures are excluded.

The B31 column 0010 label is explicit that the reported average PD is **after** the
PD input floors (Art. 160(1) / 163(1)) and any exposure-level risk weight floors
(Art. 161(3) / 164(5)). PD-bucket *allocation*, however, uses the **pre-input-floor**
PD — the same convention as OF 08.03.

!!! note "Pillar III equivalent"
    UKB CR9 is the public-disclosure counterpart of C 08.05 / OF 08.05. They cover
    the same back-testing concept but are **not column-for-column equivalent**:
    UKB CR9 has 8 columns (a–h) including a PD-range column, an external rating
    equivalent column, an obligor-weighted PD-at-disclosure-date column, and the
    exposure-class designator; C 08.05 / OF 08.05 has 5 columns (0010–0050).
    See [Disclosure Differences — CR9](../framework-comparison/disclosure-differences.md#cr9-irb-back-testing-of-pd-per-exposure-class)
    for the full UKB CR9 column structure and the CR9 vs C 08.05 mapping.

### Column Structure

=== "CRR (C 08.05)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | Arithmetic average PD (%) | PD |
    | 0020 | Number of obligors at end of previous year | Obligors |
    | 0030 | Of which: defaulted during the year | Defaults |
    | 0040 | Observed average default rate (%) | Default Rate |
    | 0050 | Average historical annual default rate (%) | Historical Rate |

=== "Basel 3.1 (OF 08.05)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | ==0010== | ==Arithmetic average PD (post-input floor) (%)== | ==PD== | ==**Renamed** — explicit "post-input floor"== |
    | 0020 | Number of obligors at end of previous year | Obligors | |
    | 0030 | Of which: defaulted during the year | Defaults | |
    | 0040 | Observed average default rate (%) | Default Rate | |
    | 0050 | Average historical annual default rate (%) | Historical Rate | |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Renamed** | 0010 | "Arithmetic average PD (post-input floor) (%)" — Basel 3.1 explicitly clarifies the average uses PD **after** Art. 160(1) / 163(1) input floors and Art. 161(3) / 164(5) RW floors |
    | **Allocation rule** | rows | Basel 3.1 allocates exposures to PD-range rows using **pre-input-floor** PD (matches OF 08.03); CRR uses the floored PD |

=== "Column Definitions (PRA PS1/26 Annex II §3.3.7)"

    - **0010 Arithmetic average PD (%)** — arithmetic average (weighted by number of
      obligors) of the PD at the beginning of the reporting period for obligors falling
      within the bucket. Basel 3.1: post-input floor; CRR: pre any floor description.
    - **0020 Number of obligors at end of previous year** — count of obligors with any
      credit obligation. Joint-obligor treatment matches PD calibration; obligor count
      method matches OF 08.01 col 0300.
    - **0030 Of which: defaulted during the year** — count of obligors that defaulted
      (per Art. 178) during the one-year observation period. Each defaulted obligor is
      counted only once even if multiple defaults occurred.
    - **0040 Observed average default rate (%)** — Art. 4(1)(78) one-year default rate.
      Denominator: non-defaulted obligors with any credit obligation at the start of the
      observation period. Numerator: those obligors that had at least one default event
      during the period.
    - **0050 Average historical annual default rate (%)** — simple average of the
      five most recent annual default rates (or a longer period consistent with the
      institution's risk-management practice).

### Row Structure

The PD range buckets are **identical** to C 08.03 / OF 08.03 — the same hierarchical
scale, and the same Basel 3.1 split of the first sub-band into rows 0015 / 0025 (17 rows
under CRR, 18 under Basel 3.1). Defaulted exposures are assigned to the 100% bucket
(row 0170).

=== "CRR (C 08.05)"

    | Ref | PD Range |
    |-----|----------|
    | 0010 | 0.00 to < 0.15 |
    | 0020 | &emsp;0.00 to < 0.10 |
    | 0030 | &emsp;0.10 to < 0.15 |
    | 0040 | 0.15 to < 0.25 |
    | 0050 | 0.25 to < 0.50 |
    | 0060 | 0.50 to < 0.75 |
    | 0070 | 0.75 to < 2.50 |
    | 0080 | &emsp;0.75 to < 1.75 |
    | 0090 | &emsp;1.75 to < 2.50 |
    | 0100 | 2.50 to < 10.00 |
    | 0110 | &emsp;2.50 to < 5.00 |
    | 0120 | &emsp;5.00 to < 10.00 |
    | 0130 | 10.00 to < 100.00 |
    | 0140 | &emsp;10.00 to < 20.00 |
    | 0150 | &emsp;20.00 to < 30.00 |
    | 0160 | &emsp;30.00 to < 100.00 |
    | 0170 | 100.00 (Default) |

=== "Basel 3.1 (OF 08.05)"

    Identical row structure to OF 08.03 (18 PD range buckets: 0010–0170 with the
    0015 / 0025 split replacing CRR's row 0020). Allocation uses
    **pre-input-floor** PD — see [PRA PS1/26 Annex II §3.3.7](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf)
    "PD RANGE (PRE-INPUT FLOOR) (%)".

    !!! info "Floor convention asymmetry"
        Row allocation: **pre-input-floor** PD. Column 0010 reported value: **post-input-floor**
        average PD. This asymmetry is deliberate: it lets supervisors back-test the model's
        unfloored predictions while still showing the floored PD that drives capital.

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **Columns** | 5 (0010–0050) | 5 (0010–0050) — col 0010 renamed |
    | **PD column** | "Arithmetic average PD" | "Arithmetic average PD (post-input floor)" |
    | **Bucket allocation** | Floored PD | Pre-input-floor PD (matches OF 08.03) |
    | **Rows** | 17 PD range buckets | Identical |
    | **Scope** | F-IRB and A-IRB; excludes slotting and CCR | Identical |

### Implementation Notes

Basel 3.1 OF 08.05 uses dated opening obligors, default events and signed observation windows. Column 0010 averages opening post-floor PDs. Columns 0020 and 0030 count the separately rated opening population and its new defaults. Column 0040 divides new defaults by opening performing obligors. Column 0050 needs each annual observation in the approved historical period. Missing historical evidence is recorded in the reporting findings. [Historical reporting evidence](../data-model/reporting-evidence.md)

For Article 180(1)(f) models, OF 08.05.1 adds the firm's approved PD ranges and each nominated ECAI's applicable rating equivalent. The PRA001 filing uses separate open-row tables for the range and the agency-specific text. [PRA Annex II, sections 3.3.7 and 3.3.8](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/annex-ii-reporting-instructions.pdf)

The CRR C 08.05 generator reads its existing `prior_year_obligor_count` and `historical_annual_default_rate` columns when available. Otherwise it estimates cols 0020 and 0050 from today's obligors, and the return's messages say so.


---

## C 08.06 / OF 08.06 — CR IRB Specialised Lending Slotting

C 08.06 reports specialised lending exposures subject to the supervisory slotting
criteria under Article 153(5). Exposures are broken down by slotting category (1–5) and
remaining maturity (< 2.5 years / ≥ 2.5 years). One submission covers all SL types; the
SL type (project finance, object finance, etc.) acts as a filter dimension.

### Column Structure

=== "CRR (C 08.06)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | Original exposure pre conversion factors | Exposure |
    | 0020 | Exposure after CRM substitution effects pre conversion factors | Post-CRM |
    | 0030 | Of which: off-balance sheet items (original) | Exposure |
    | 0040 | Exposure value | Exposure Value |
    | 0050 | Of which: off-balance sheet items (exposure value) | Exposure Value |
    | 0060 | Of which: arising from counterparty credit risk | Exposure Value |
    | 0070 | Risk weight | Parameters |
    | 0080 | Risk-weighted exposure amount after supporting factors | RWEA |
    | 0090 | Expected loss amount | Memorandum |
    | 0100 | (-) Value adjustments and provisions | Memorandum |

    !!! note "Column 0070 is fixed information, not a reported figure"
        Annex II (p.115) defines column 0070 as Article 153(5) Table 1: *"This is a fixed
        column for information purposes. It shall not be altered."* Each category row shows
        the Table 1 risk weight for its category and maturity band. The two **Total** rows
        (0110, 0120) leave column 0070 **blank**, because Table 1 has no weight for a total.
        The CR10 disclosure of the same grid does the same.

        Column 0070 is also not a data point of the EBA taxonomy. The supervisory-validation
        adapter therefore evaluates C 08.06 rules on columns 0010–0060 and 0080–0100 only
        (`reporting/filing/bindings.py`). Otherwise the summation rules `v09782_m` and
        `v09783_m`, which apply to every column, would compare a Total row with a sum of
        fixed category weights.

=== "Basel 3.1 (OF 08.06)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | Original exposure pre conversion factors | Exposure | |
    | 0020 | Exposure after CRM substitution effects pre conversion factors | Post-CRM | |
    | 0030 | Of which: off-balance sheet items (original) | Exposure | |
    | ==0031== | ==(-) Change in exposure due to FCCM== | ==Fin. Collateral Comprehensive== | ==**New**== |
    | 0040 | Exposure value | Exposure Value | |
    | 0050 | Of which: off-balance sheet items (exposure value) | Exposure Value | |
    | 0060 | Of which: arising from counterparty credit risk | Exposure Value | |
    | 0070 | Risk weight | Parameters | |
    | ==0080== | ==Risk-weighted exposure amount== | ==RWEA== | ==**Changed** (no supporting factors)== |
    | 0090 | Expected loss amount | Memorandum | |
    | 0100 | (-) Value adjustments and provisions | Memorandum | |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Added** | 0031 | (-) Change in exposure due to FCCM — Financial Collateral Comprehensive Method adjustment for slotting |
    | **Changed** | 0080 | "RWEA" — no longer "after supporting factors" (Art 501/501a removed) |

### Row Structure

=== "CRR (C 08.06)"

    SL types: Project finance, IPRE and HVCRE (combined), Object finance, Commodities finance.

    | Ref | Category | Maturity | Risk Weight |
    |-----|----------|----------|-------------|
    | 0010 | Category 1 (Strong) | < 2.5 years | 50% |
    | 0020 | Category 1 (Strong) | ≥ 2.5 years | 70% |
    | 0030 | Category 2 (Good) | < 2.5 years | 70% |
    | 0040 | Category 2 (Good) | ≥ 2.5 years | 90% |
    | 0050 | Category 3 (Satisfactory) | < 2.5 years | 115% |
    | 0060 | Category 3 (Satisfactory) | ≥ 2.5 years | 115% |
    | 0070 | Category 4 (Weak) | < 2.5 years | 250% |
    | 0080 | Category 4 (Weak) | ≥ 2.5 years | 250% |
    | 0090 | Category 5 (Default) | < 2.5 years | Deducted |
    | 0100 | Category 5 (Default) | ≥ 2.5 years | Deducted |
    | 0110 | **Total** | < 2.5 years | |
    | 0120 | **Total** | ≥ 2.5 years | |

=== "Basel 3.1 (OF 08.06)"

    SL types expanded to 5: Object finance, Project finance, Commodities finance, IPRE, HVCRE
    (HVCRE separated from IPRE).

    | Ref | Category | Maturity | Risk Weight | vs CRR |
    |-----|----------|----------|-------------|--------|
    | 0010 | Category 1 (Strong) | < 2.5 years | 50% | |
    | ==0015== | ==Category 1 (Strong) — substantially stronger== | ==≥ 2.5 years== | ==50%== | ==**New**== |
    | 0020 | Category 1 (Strong) | ≥ 2.5 years | 70% | |
    | 0030 | Category 2 (Good) | < 2.5 years | 70% | |
    | ==0025== | ==Category 2 (Good) — substantially stronger== | ==≥ 2.5 years== | ==70%== | ==**New**== |
    | 0040 | Category 2 (Good) | ≥ 2.5 years | 90% | |
    | 0050 | Category 3 (Satisfactory) | < 2.5 years | 115% | |
    | 0060 | Category 3 (Satisfactory) | ≥ 2.5 years | 115% | |
    | 0070 | Category 4 (Weak) | < 2.5 years | 250% | |
    | 0080 | Category 4 (Weak) | ≥ 2.5 years | 250% | |
    | 0090 | Category 5 (Default) | < 2.5 years | Deducted | |
    | 0100 | Category 5 (Default) | ≥ 2.5 years | Deducted | |
    | 0110 | **Total** | < 2.5 years | | |
    | 0120 | **Total** | ≥ 2.5 years | | |

    !!! info "Substantially Stronger"
        Exposures in the "strong" category meeting both the "substantially stronger" criteria
        and the 2.5 years maturity condition are reported in **both** row 0015 (or 0025) **and**
        the parent category row.

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **Columns** | 10 (0010–0100) | 11 — adds 0031 (FCCM adjustment) |
    | **RWEA** | "After supporting factors" | "RWEA" — supporting factors removed |
    | **SL types** | 4 (PF, IPRE/HVCRE combined, OF, CF) | 5 — HVCRE separated from IPRE |
    | **Rows** | 12 (categories 1–5 × 2 maturities + totals) | 14 — adds "substantially stronger" sub-rows (0015, 0025) |

---

## C 08.07 / OF 08.07 — CR IRB Scope of Use

C 08.07 reports the split of a firm's exposures between SA and IRB approaches, showing
what proportion of each exposure class (CRR) or roll-out class (Basel 3.1) is subject to
each approach. **Significantly expanded in Basel 3.1** with detailed RWEA attribution
by reason for SA use and materiality thresholds.

### Column Structure

=== "CRR (C 08.07)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | Total exposure value subject to IRB (Art 166) | Exposure |
    | 0020 | Total exposure value subject to SA and IRB | Exposure |
    | 0030 | % of total exposure value subject to permanent partial use of SA (%) | Coverage |
    | 0040 | % of total exposure value subject to a roll-out plan (%) | Coverage |
    | 0050 | % of total exposure value subject to IRB approach (%) | Coverage |

=== "Basel 3.1 (OF 08.07)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | Total exposure value subject to IRB (Art 166A–166D) | Exposure | |
    | 0020 | Total exposure value subject to SA and IRB | Exposure | |
    | 0030 | % subject to permanent partial use of SA (%) | Coverage | |
    | 0040 | % subject to a roll-out plan (%) | Coverage | |
    | 0050 | % subject to IRB approach (%) | Coverage | |
    | ==0060== | ==Total RWEA for exposures subject to SA or IRB== | ==RWEA== | ==**New**== |
    | ==0070== | ==RWEA for SA: connected counterparties (Art 150(1)(e))== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0080== | ==RWEA for SA: all exposures in roll-out classes — SA does not result in significantly lower capital== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0090== | ==RWEA for SA: all exposures in roll-out classes — cannot reasonably model== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0100== | ==RWEA for SA: all exposures in roll-out classes — immaterial== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0110== | ==RWEA for SA: all exposures in types — cannot reasonably model== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0120== | ==RWEA for SA: all exposures in types — immaterial in aggregate== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0130== | ==RWEA for SA: due to roll-out plan== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0140== | ==RWEA for SA: other== | ==RWEA: SA Breakdown== | ==**New**== |
    | ==0150== | ==RWEA for exposures subject to IRB== | ==RWEA== | ==**New**== |
    | ==0160== | ==Materiality of roll-out class (Art 150(1A)(c))== | ==Materiality== | ==**New**== |
    | ==0170== | ==% subject to permanent partial use (type of exposures) (%)== | ==Materiality== | ==**New**== |
    | ==0180== | ==% subject to permanent partial use (immaterial in aggregate) (%)== | ==Materiality== | ==**New**== |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Added** | 0060 | Total RWEA for all exposures (SA + IRB) |
    | **Added** | 0070–0140 | RWEA breakdown for SA exposures by reason: connected counterparties, roll-out class reasons (3 sub-categories), type reasons (2 sub-categories), roll-out plan, other |
    | **Added** | 0150 | RWEA for IRB exposures |
    | **Added** | 0160–0180 | Materiality thresholds for permanent partial use permissions |
    | **Overall** | — | Expanded from 5 columns (CRR) to 18 columns (Basel 3.1) |

### Row Structure

=== "CRR (C 08.07)"

    | Ref | Row |
    |-----|-----|
    | 0010 | Central governments or central banks |
    | 0020 | Of which: regional governments or local authorities |
    | 0030 | Of which: public sector entities |
    | 0040 | Institutions |
    | 0050 | Corporates |
    | 0060 | Of which: corporates — specialised lending, excluding slotting |
    | 0070 | Of which: corporates — specialised lending, including slotting |
    | 0080 | Of which: corporates — SMEs |
    | 0090 | Retail |
    | 0100 | Of which: retail — secured by RE SMEs |
    | 0110 | Of which: retail — secured by RE non-SMEs |
    | 0120 | Of which: retail — qualifying revolving |
    | 0130 | Of which: retail — other SMEs |
    | 0140 | Of which: retail — other non-SMEs |
    | 0150 | Equity |
    | 0160 | Other non-credit obligation assets |
    | 0170 | **Total** |

=== "Basel 3.1 (OF 08.07)"

    Rows restructured from **exposure classes** (Art 147(2)) to **roll-out classes**
    (Art 147B).

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | ==0180–0250== | ==Roll-out classes (per Art 147B)== | ==**Restructured**== |
    | ==0260== | ==**Total**== | ==**New**== |
    | ==0270== | ==% subject to permanent partial use (immateriality in aggregate)== | ==**New**== |

    !!! warning "Structural Change"
        The CRR rows (0010–0170) by exposure class are replaced by roll-out class rows
        (0180–0250) in Basel 3.1. Roll-out classes are defined in Art 147B and broadly
        correspond to exposure classes but have a different regulatory basis. The CRM
        substitution effects do not change the roll-out class assignment.

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **Columns** | 5 (0010–0050) | 18 — adds total RWEA, SA RWEA breakdown by reason, IRB RWEA, materiality thresholds |
    | **Row basis** | 17 rows by exposure class (Art 147(2)) | Roll-out classes (Art 147B) with total and materiality rows |
    | **RWEA detail** | No RWEA columns | Full RWEA decomposition (cols 0060–0150) |
    | **Materiality** | Not reported | Cols 0160–0180 report materiality thresholds for SA permissions |

### Which row a Standardised real-estate leg reports on

Both layouts row by the **Art. 147 class** (Basel 3.1: the Art. 147B(1) roll-out
class built on it), and column 0020 includes the Standardised exposures (PS1/26
Annex II ¶83; COREP Annex II §3.3.6). There is no "secured by real estate" class
in Article 147, so a leg the SA loan-splitter labels `residential_mortgage` /
`commercial_mortgage` reports in its **obligor's** Art. 147 class — the class the
classifier derived (`exposure_class_irb`):

| Obligor's Art. 147 class | Real-estate leg | CRR (C 08.07) row | Basel 3.1 (OF 08.07) row |
|---|---|---|---|
| Corporate / large or financial corporate (147(4C)-(4D)) | either | 0050 | 0210 |
| Corporate SME | either | 0080 | 0210 |
| Specialised lending (147(4B) / CRR 147(8)) | either | 0070 | 0190 |
| Institution | either | 0040 | 0180 |
| Retail | residential | 0110 (in 0090) | 0230 |
| Retail | commercial | 0110 (in 0090) — CRR retail RE rows cover any immovable property | 0250 — PS1/26 Art. 147(5B) names residential property only |
| Central government | either | 0010 | no roll-out class (outside 0260) |

Every other leg keeps its raw `exposure_class`. A real-estate leg whose obligor
class is unknown stays on its raw class (no row) and is logged, never guessed.
Before this rule (P1.532) every SA real-estate leg was on no class row: it left the
OF 08.07 Total (the sum of rows 0180-0250) and CRR row 0050 while staying in the
book — on the registered `b31/re-split` run OF 08.07 r0260 c0020 read 4,625,000
against a 9,500,000 book. The derivation is `reporting/kernel/art147.py`, shared
with Pillar 3 CR6-A and CMS2.

### Why an exposure is on the Standardised Approach

Four places split the Standardised exposures by the reason for that approach: C 07.00 rows
0050 and 0060, C 08.07 cols 0030 and 0040, OF 08.07 cols 0070 to 0140 and UKB CR6-A. They
read one answer (`reporting/kernel/sa_use_reason.py`). An exposure is under a roll-out plan
where the permission that covers it says so (`model_permissions.ppu_reason` of
`art_148_rollout`) or the exposure does (`is_under_irb_rollout`). Where the two contradict,
the return's messages name the rows.

OF 08.07 splits the Standardised RWEA by the PS1/26 reason: Art. 150(1)(e) in col 0070,
(k)(i) to (iii) in cols 0080 to 0100, (l)(i) and (ii) in cols 0110 and 0120, a roll-out plan
in col 0130, and anything else in col 0140. The reasons deleted from the CRR, and an exposure
with no reason, are in col 0140.

OF 08.07 is left out when the run holds no IRB exposure and does not say whether the firm has
an IRB permission. The return's messages say so.

---

## C 09.01 / OF 09.01 — CR GB 1 (Geographical Breakdown SA)

C 09.01 provides a geographical breakdown of SA exposures by country of obligor
residence. It is submitted once at total level and once per material country (threshold
defined in Art 5(5) of the Reporting (CRR) Part).

Original exposure pre-conversion factors is reported by country of the **immediate** obligor.
Exposure value and RWEA are reported by country of the **ultimate** obligor (after CRM
substitution effects).

!!! info "C 09.01 shares C 07.00's population — CCR included"
    The geographical breakdown of the SA book is taken over the *same* population as
    [C 07.00](#c-0700-of-0700-cr-sa): the standardised book **plus** both counterparty-credit-risk
    populations, admitted by `risk_type`. So an SA-CCR derivative appears in its counterparty's
    country sheet, under the counterparty's Art. 112 class row (a bank counterparty under row 0060,
    Institutions). That shared population is why the Basel 3.1 institution row now populates: the
    derivative netting sets used to be dropped by the `standardised_ccr` output-floor relabel and
    reached neither template.

### Column Structure

=== "CRR (C 09.01)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | Original exposure pre conversion factors | Exposure |
    | 0020 | Defaulted exposures | Exposure |
    | 0040 | Observed new defaults for the period | Defaults |
    | 0050 | General credit risk adjustments | Provisions |
    | 0055 | Specific credit risk adjustments | Provisions |
    | 0060 | Write-offs | Provisions |
    | 0061 | Additional value adjustments and other own funds reductions | Provisions |
    | 0070 | Credit risk adjustments/write-offs for observed new defaults | Provisions |
    | 0075 | Exposure value | Exposure Value |
    | 0080 | RWEA pre supporting factors | RWEA |
    | 0081 | (-) SME supporting factor adjustment | RWEA |
    | 0082 | (-) Infrastructure supporting factor adjustment | RWEA |
    | 0090 | RWEA after supporting factors | RWEA |

=== "Basel 3.1 (OF 09.01)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | Original exposure pre conversion factors | Exposure | |
    | 0020 | Defaulted exposures | Exposure | |
    | 0040 | Observed new defaults for the period | Defaults | |
    | 0050 | General credit risk adjustments | Provisions | |
    | 0055 | Specific credit risk adjustments | Provisions | |
    | 0060 | Write-offs | Provisions | |
    | 0061 | Additional value adjustments and other own funds reductions | Provisions | |
    | 0070 | Credit risk adjustments/write-offs for observed new defaults | Provisions | |
    | 0075 | Exposure value | Exposure Value | |
    | ~~0080~~ | ~~RWEA pre supporting factors~~ | | **Removed** |
    | ~~0081~~ | ~~(-) SME supporting factor adjustment~~ | | **Removed** |
    | ~~0082~~ | ~~(-) Infrastructure supporting factor adjustment~~ | | **Removed** |
    | ==0090== | ==Risk-weighted exposure amount== | ==RWEA== | ==**Changed** (no supporting factors)== |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Removed** | 0080 | RWEA pre supporting factors |
    | **Removed** | 0081 | (-) SME supporting factor adjustment |
    | **Removed** | 0082 | (-) Infrastructure supporting factor adjustment |
    | **Changed** | 0090 | "RWEA" — no longer "after supporting factors" |

### Row Structure

=== "CRR (C 09.01)"

    | Ref | Row |
    |-----|-----|
    | 0010 | Central governments or central banks |
    | 0020 | Regional governments or local authorities |
    | 0030 | Public sector entities |
    | 0040 | Multilateral development banks |
    | 0050 | International organisations |
    | 0060 | Institutions |
    | 0070 | Corporates |
    | 0075 | &emsp;of which: SME |
    | 0080 | Retail |
    | 0085 | &emsp;of which: SME |
    | 0090 | Secured by mortgages on immovable property |
    | 0095 | &emsp;of which: SME |
    | 0100 | Exposures in default |
    | 0110 | Items associated with particularly high risk |
    | 0120 | Covered bonds |
    | 0130 | Claims on institutions and corporates with a short-term credit assessment |
    | 0140 | Collective investment undertakings (CIU) |
    | 0141 | &emsp;Look-through approach |
    | 0142 | &emsp;Mandate-based approach |
    | 0143 | &emsp;Fall-back approach |
    | 0150 | Equity exposures |
    | 0160 | Other exposures |
    | 0170 | **Total exposures** |

=== "Basel 3.1 (OF 09.01)"

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | 0010 | Central governments or central banks | |
    | 0020 | Regional governments or local authorities | |
    | 0030 | Public sector entities | |
    | 0040 | Multilateral development banks | |
    | 0050 | International organisations | |
    | 0060 | Institutions | |
    | 0070 | Corporates | |
    | 0075 | &emsp;of which: SME | |
    | ==0071== | ==&emsp;of which: specialised lending — object finance== | ==**New**== |
    | ==0072== | ==&emsp;of which: specialised lending — commodities finance== | ==**New**== |
    | ==0073== | ==&emsp;of which: specialised lending — project finance== | ==**New**== |
    | 0080 | Retail | |
    | 0085 | &emsp;of which: SME | |
    | ==0090== | ==Real estate exposures== | ==**Changed** (was "Secured by mortgages")== |
    | 0095 | &emsp;of which: SME | |
    | ==0091== | ==&emsp;of which: regulatory residential real estate== | ==**New**== |
    | ==0092== | ==&emsp;of which: regulatory commercial real estate== | ==**New**== |
    | ==0093== | ==&emsp;of which: other real estate== | ==**New**== |
    | ==0094== | ==&emsp;of which: land acquisition, development and construction== | ==**New**== |
    | 0100 | Exposures in default | |
    | 0110 | Exposures associated with particularly high risk | |
    | 0120 | Eligible covered bonds | |
    | ~~0130~~ | ~~Claims on institutions and corporates with a short-term credit assessment~~ | **Removed** |
    | 0140 | Collective investment undertakings (CIU) | |
    | 0141 | &emsp;Look-through approach | |
    | 0142 | &emsp;Mandate-based approach | |
    | 0143 | &emsp;Fall-back approach | |
    | ==0150== | ==Subordinated debt, equity and other own funds instruments== | ==**Changed** (was "Equity exposures")== |
    | 0160 | Other items | |
    | 0170 | **Total exposures** | |

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **Columns** | 13 (0010–0090) | 10 — removes 3 supporting factor columns (0080–0082) |
    | **RWEA** | Pre/post supporting factors | Single RWEA column (no factors) |
    | **Corporate sub-rows** | SME only | Adds specialised lending sub-rows (0071–0073) |
    | **RE rows** | "Secured by mortgages" (1 row + SME) | "Real estate exposures" with 4 sub-rows (0091–0094) |
    | **Removed rows** | — | 0130 (short-term credit assessment) |
    | **Renamed rows** | — | 0090 (RE), 0150 (subordinated debt/equity) |

!!! info "How the Basel 3.1 real-estate and SL rows are keyed"
    Row **0090 (Real estate exposures)** and its of-which sub-rows key the
    Basel 3.1 real-estate reporting classes — `retail_mortgage` (retail
    residential RE) plus the SA loan-splitter's `residential_mortgage` /
    `commercial_mortgage` secured legs — so RE exposure lands in a class row
    rather than surviving only in the country Total. The sub-rows split that
    class by the Art. 124 limb the SA dispatcher's real-estate route places each
    leg in —
    **0091/0092** regulatory residential / commercial RE, **0093** other RE
    (Art. 124J: attested non-qualifying, or a property with no value), **0094**
    land ADC — and **0095** is the SME of-which. A leg is in at most one of
    0091–0094, and each row holds exactly the legs of OF 07.00 row
    0330/0340/0350/0360, whose derivation it shares. Row 0090 equals their sum
    for every leg the route places in a limb, which is every shape measured
    through the pipeline. Income-producing commercial RE that classifies as
    `corporate` stays in the corporate parent row 0070 (as it does under CRR),
    keeping row 0090 a clean class partition. The specialised-lending rows
    **0071–0073** split the corporate parent row 0070 by `sl_type` (object /
    commodities / project finance) — SL remains a corporate sub-type under SA
    (Art. 112(1)(g)), so this adds granularity only. **CRR C 09.01 is
    unaffected** — its rows key `retail_mortgage` / `corporate` directly and
    never reach the RE/SL branch.

---

## C 09.02 / OF 09.02 — CR GB 2 (Geographical Breakdown IRB)

C 09.02 provides a geographical breakdown of IRB exposures by country of obligor
residence, including PD, LGD, and expected loss parameters. Submitted once at total level
and once per material country.

### Column Structure

=== "CRR (C 09.02)"

    | Ref | Column | Group |
    |-----|--------|-------|
    | 0010 | Original exposure pre conversion factors | Exposure |
    | 0030 | Of which: defaulted | Exposure |
    | 0040 | Observed new defaults for the period | Defaults |
    | 0050 | General credit risk adjustments | Provisions |
    | 0055 | Specific credit risk adjustments | Provisions |
    | 0060 | Write-offs | Provisions |
    | 0070 | Credit risk adjustments/write-offs for observed new defaults | Provisions |
    | 0080 | PD assigned to the obligor grade or pool (%) | Parameters |
    | 0090 | Exposure weighted average LGD (%) | Parameters |
    | 0100 | Of which: defaulted (LGD) | Parameters |
    | 0105 | Exposure value | Exposure Value |
    | 0110 | RWEA pre supporting factors | RWEA |
    | 0120 | Of which: defaulted (RWEA) | RWEA |
    | 0121 | (-) SME supporting factor adjustment | RWEA |
    | 0122 | (-) Infrastructure supporting factor adjustment | RWEA |
    | 0125 | RWEA after supporting factors | RWEA |
    | 0130 | Expected loss amount | Memorandum |

=== "Basel 3.1 (OF 09.02)"

    | Ref | Column | Group | vs CRR |
    |-----|--------|-------|--------|
    | 0010 | Original exposure pre conversion factors | Exposure | |
    | 0030 | Of which: defaulted | Exposure | |
    | 0040 | Observed new defaults for the period | Defaults | |
    | 0050 | General credit risk adjustments | Provisions | |
    | 0055 | Specific credit risk adjustments | Provisions | |
    | 0060 | Write-offs | Provisions | |
    | 0070 | Credit risk adjustments/write-offs for observed new defaults | Provisions | |
    | 0080 | PD assigned to the obligor grade or pool (%) | Parameters | |
    | 0090 | Exposure weighted average LGD (%) | Parameters | |
    | 0100 | Of which: defaulted (LGD) | Parameters | |
    | 0105 | Exposure value | Exposure Value | |
    | ==0107== | ==Of which: defaulted (exposure value)== | ==Exposure Value== | ==**New**== |
    | ~~0110~~ | ~~RWEA pre supporting factors~~ | | **Removed** |
    | 0120 | Of which: defaulted (RWEA) | RWEA | |
    | ~~0121~~ | ~~(-) SME supporting factor adjustment~~ | | **Removed** |
    | ~~0122~~ | ~~(-) Infrastructure supporting factor adjustment~~ | | **Removed** |
    | ==0125== | ==Risk-weighted exposure amount== | ==RWEA== | ==**Changed** (no supporting factors)== |
    | 0130 | Expected loss amount | Memorandum | |

=== "Differences"

    | Change | Ref(s) | Description |
    |--------|--------|-------------|
    | **Added** | 0107 | Of which: defaulted — defaulted exposure value (complements existing LGD and RWEA defaulted columns) |
    | **Removed** | 0110 | RWEA pre supporting factors |
    | **Removed** | 0121 | (-) SME supporting factor adjustment |
    | **Removed** | 0122 | (-) Infrastructure supporting factor adjustment |
    | **Changed** | 0125 | "RWEA" — no longer "after supporting factors" |

### Row Structure

=== "CRR (C 09.02)"

    | Ref | Row |
    |-----|-----|
    | 0010 | Central governments or central banks |
    | 0020 | Institutions |
    | 0030 | Corporates |
    | 0042 | &emsp;Of which: specialised lending (excl. slotting approach) |
    | 0045 | &emsp;Of which: specialised lending under the slotting approach |
    | 0050 | &emsp;Of which: SME |
    | 0060 | Retail |
    | 0070 | &emsp;Secured by immovable property |
    | 0080 | &emsp;&emsp;SME |
    | 0090 | &emsp;&emsp;Non-SME |
    | 0100 | &emsp;Qualifying revolving |
    | 0110 | &emsp;Other retail |
    | 0120 | &emsp;&emsp;SME |
    | 0130 | &emsp;&emsp;Non-SME |
    | 0140 | Equity |
    | 0150 | **Total exposures** |

=== "Basel 3.1 (OF 09.02)"

    | Ref | Row | vs CRR |
    |-----|-----|--------|
    | ~~0010~~ | ~~Central governments or central banks~~ | **Removed** |
    | 0020 | Institutions | |
    | 0030 | Corporates | |
    | 0042 | &emsp;Of which: specialised lending (excl. slotting approach) | |
    | 0045 | &emsp;Of which: specialised lending under the slotting approach | |
    | ==0048== | ==&emsp;Of which: financial corporates and large corporates (Art 147(4C))== | ==**New**== |
    | ==0049== | ==&emsp;Of which: purchased receivables (Art 157)== | ==**New**== |
    | ==0050== | ==&emsp;Of which: other general corporates — SME (Art 147(4E)(c))== | ==**Changed** (was "Of which: SME")== |
    | ==0055== | ==&emsp;Of which: other general corporates — non-SME (Art 147(4E))== | ==**New**== |
    | 0060 | Retail | |
    | ==0071== | ==&emsp;Secured by residential immovable property — SME== | ==**New** (replaces 0070/0080)== |
    | ==0072== | ==&emsp;Secured by residential immovable property — non-SME== | ==**New**== |
    | ==0073== | ==&emsp;Secured by commercial immovable property — SME== | ==**New**== |
    | ==0074== | ==&emsp;Secured by commercial immovable property — non-SME== | ==**New**== |
    | 0100 | &emsp;Qualifying revolving | |
    | ==0105== | ==&emsp;Purchased receivables (Art 157)== | ==**New**== |
    | 0120 | &emsp;Other retail — SME | |
    | 0130 | &emsp;Other retail — non-SME | |
    | ~~0140~~ | ~~Equity~~ | **Removed** |
    | 0150 | **Total exposures** | |

    !!! warning "Removed Rows"
        Row **0010** (Central governments or central banks) is removed: PS1/26 Art. 147A(1)(a)
        makes every central-government, central-bank and quasi-sovereign exposure
        Standardised, and PS1/26 Annex II §3.4.2 starts the OF 09.02 rows at 0020 — the PRA001
        taxonomy has no row 0010 either. The layout is held to the taxonomy's row and column
        codes by `tests/contracts/test_of09_02_published_rows.py`. Row **0140** (Equity) is
        removed — equity is no longer an IRB exposure class under Basel 3.1.

        Total exposures (0150) equals the sum of rows 0020, 0030 and 0060 (Annex II;
        `boe_b0786`, ERROR). Row 0150 is nevertheless computed over **every** leg of the IRB
        book, not as that sum, so a leg of no published class stays visible as a break of
        `boe_b0786` rather than vanishing from the return;
        `tests/acceptance/reporting/test_of09_02_total_row_partition.py` requires the
        difference to be 0.00 in every column the rule covers, on every country sheet of every
        registered Basel 3.1 IRB run.

    **One classification with OF 08.01.** The Bank ties each sub-class row, all countries,
    to the OF 08.01 sheets of that sub-class: row 0048 to sheet 0022, row 0050 to sheets
    0023 and 0024, row 0055 to sheets 0011 and 0012, rows 0071–0074 to sheets 0020, 0021,
    0018 and 0019, and rows 0120 and 0130 to sheets 0016 and 0017 (`boe_b1034`,
    `boe_b0288`, `boe_b1053`, `boe_b1071`, `boe_b0297`, `boe_b0300` and their siblings, all
    ERROR). OF 09.02 therefore places each leg with the definition OF 02.00 and OF 08 use
    (`rwa_calc.reporting.corep.irb_sheets`):

    - Rows 0048, 0050 and 0055 count the corporate legs whose OF 08 sheet is one of the
      row's sheets, on the column's own basis (the obligor's for original exposure,
      provisions, PD, LGD and expected loss; the guarantor's for exposure value and RWEA).
      Row 0048 is the classifier's "financial corporates and large corporates" sub-class
      (Art. 147(4C)), not the correlation-multiplier flag `cp_apply_fi_scalar`, which marks
      the narrower Art. 153(2) population. An A-IRB financial or large corporate is counted
      in row 0055, as OF 08 reports it on sheet 0011.
    - Rows 0071–0074, 0120 and 0130 count the row's retail class split by the SME flag
      (the classifier's sub-class, or `is_sme`) and, for real estate, by property type
      (`commercial` / `cre` is commercial, anything else residential). They use the flags
      rather than the sheet itself so that a leg moved to a retail guarantor's class while
      keeping its obligor's F-IRB approach stays in the retail row its parent row 0060
      counts it in; OF 08 keeps that leg on its obligor's sheet (plan P1.384).

    **Row 0055 is both approaches' sheets, and two of the Bank's rules disagree.** Annex II
    p.143 defines row 0055 as the other corporate exposures not reported in rows 0042-0050,
    so it is sheet 0011 (A-IRB) plus sheet 0012 (F-IRB). `boe_b1053`-`boe_b1055` test row
    0055 against each sheet separately, so a correct return with figures on both sheets fails
    them (publisher issue PI-02). The registered `b31/irb-pairings` book holds both sheets
    on purpose (and `b31/declined-guarantee` happens to); the breaks are banked in the
    supervisory register with that citation, and the figures are not changed to satisfy
    them.

    CRR C 09.02 is unchanged: it has no financial-and-large row and keeps C 07.00's
    row-0020 SME test.

=== "Differences Summary"

    | Area | CRR | Basel 3.1 |
    |------|-----|-----------|
    | **Columns** | 17 (0010–0130) | 15 — removes 3 supporting factor columns, adds 0107 (defaulted exp value) |
    | **Corporate sub-rows** | SL excl. slotting, SL slotting, SME | Adds financial/large corporates (0048), purchased receivables (0049), non-SME (0055); renames SME to "other general corporates — SME" |
    | **Retail RE rows** | Single "secured by immovable property" with SME/non-SME | Split into residential RE (0071/0072) and commercial RE (0073/0074), each with SME/non-SME |
    | **Retail other rows** | Adds purchased receivables (0105) | |
    | **Equity** | Row 0140 | Removed — no longer an IRB exposure class |

---

## Overall CRR vs Basel 3.1 Template Comparison

| Area | CRR (C templates) | Basel 3.1 (OF templates) |
|------|-------------------|--------------------------|
| **Template prefix** | C (e.g., C 07.00) | OF (e.g., OF 07.00) |
| **SA columns** | 24 columns (0010-0240) | 22 columns — adds 0035, 0171, 0235; removes 0215-0217 |
| **SA risk weight rows** | 15 (0%-1250% + Other) | 29 — adds 15 new granular weights, removes 370% |
| **SA "of which" rows** | 8 | 26+ — adds specialised lending and detailed RE breakdowns |
| **IRB columns** | 33 columns (0010-0310) | 40+ columns — adds netting, slotting CRM, defaults, post-model adj, output floor; removes double default, supporting factors |
| **IRB approach filter** | Binary (Foundation / Advanced) | Three-way (FIRB / AIRB / Slotting) |
| **Supporting factors** | SME (Art 501) + Infrastructure (Art 501a) | **Removed** |
| **Double default** | Column 0220 | **Removed** |
| **Output floor** | Not applicable | Columns 0275-0276 (SA-equivalent for floor calculation) |
| **Post-model adjustments** | Not applicable | Columns 0251-0254 (RWEA), 0281-0282 (EL) |
| **CCF buckets (SA)** | 0%, 20%, 50%, 100% | 10%, 20%, 40%, 50%, 100% |
| **PD ranges (08.03)** | 11 columns, PD/LGD/RWEA after factors | Same structure, PD post input floor, RWEA without factors |
| **RWEA flow (08.04)** | 1 column (RWEA after factors), 9 rows | Virtually identical — supporting factors removed |
| **Slotting (08.06)** | 10 columns, 4 SL types, 12 rows | 11 columns (adds FCCM), 5 SL types (HVCRE split), 14 rows |
| **Scope of use (08.07)** | 5 columns, 17 rows by exposure class | 18 columns (adds RWEA breakdown + materiality), roll-out classes |
| **Geo SA (09.01)** | 13 columns (incl. supporting factors) | 10 columns (factors removed), adds SL and RE sub-rows |
| **Geo IRB (09.02)** | 17 columns (incl. supporting factors) | 15 columns (factors removed), adds corporate/retail sub-rows, removes equity |

## Cells to complete by hand

A run holds one date and one calculation. These cells need something else, so check or fill
them before you file. The return's messages name the ones marked with a star.

| Template | Cells | What is missing |
|---|---|---|
| C 02.00 (CRR) | row 0640 \* | The CVA charge of CRR Art. 382 to 384 is not calculated |
| C 07.00 (CRR) | col 0020 | The part of an exposure deducted from own funds |
| C 08.05 (CRR) | cols 0020 and 0050 \* | Obligors at the end of last year, and the historical default rate |
| OF 08.07 | cols 0160 to 0180 | The materiality percentages of Art. 150(1) and (1A). They divide cells the template holds, and are due only on the basis the firm reports them on |
| C 09.01, C 09.02 | cols 0040, 0060 and 0070 | New defaults and write-offs in the period |
| UKB OV1 | col b | The previous period's figures |

---

## Usage

### Generate from Pipeline Results

```python
from rwa_calc.reporting import COREPGenerator

generator = COREPGenerator()

# From a LazyFrame of calculation results
bundle = generator.generate_from_lazyframe(results, framework="CRR")

# From a CalculationResponse (uses cached Parquet)
bundle = generator.generate(response)

# Access templates as DataFrames
print(bundle.c07_00)      # C 07.00 SA credit risk
print(bundle.c08_01)      # C 08.01 IRB totals
print(bundle.c08_02)      # C 08.02 IRB by PD grade
print(bundle.c08_05)      # C 08.05 IRB PD back-testing (per exposure class)
print(bundle.c07_rw_breakdown)  # C 07.00 risk weight breakdown
```

### Export to Excel

```python
from pathlib import Path
from rwa_calc.reporting import COREPGenerator

generator = COREPGenerator()
bundle = generator.generate_from_lazyframe(results)

# Export multi-sheet Excel workbook
result = generator.export_to_excel(bundle, Path("corep_templates.xlsx"))
# Creates sheets: "C 07.00", "C 07.00 RW Breakdown", "C 08.01", "C 08.02"

print(result.format)      # "corep_excel"
print(result.row_count)   # Total rows across all sheets
```

!!! note "Excel dependency"
    Excel export requires `xlsxwriter`. Install via `uv add xlsxwriter`.

!!! tip "Readable column-name header band"
    Each sheet carries a **two-row header band**: the top row is a readable
    column-name banner ("Row code" / "Row name", then each column's name —
    e.g. *Original exposure pre conversion factors* over `0010`), and the row
    beneath it is the regulatory 4-digit COREP ref codes that the cells are
    keyed by. The top two rows are frozen so both stay visible while scrolling.
    The banner is a presentation layer only — the underlying template data is
    still keyed by ref, so machine-readable consumers are unaffected.

## Regulatory References

| Reference | Topic |
|-----------|-------|
| Regulation (EU) 2021/451, Annex I | CRR COREP template layouts |
| Regulation (EU) 2021/451, Annex II | CRR COREP reporting instructions |
| CRR Art. 112-134 | SA exposure classes and risk weights |
| CRR Art. 142-191 | IRB exposure classes and capital requirements |
| PRA PS1/26 | Basel 3.1 final rules |
| PRA PS1/26 Annex I | Basel 3.1 OF template layouts |
| PRA PS1/26 Annex II | Basel 3.1 OF reporting instructions |
