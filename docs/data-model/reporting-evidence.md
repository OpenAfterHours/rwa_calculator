# Historical reporting evidence

From 1 January 2027 the Basel 3.1 file service can associate a reporting snapshot with a calculation. Place the signed manifest at `reporting/perimeter.json` beneath the portfolio data directory. Each optional ledger in that directory uses the same format as the ordinary input tanks, Parquet or CSV. A caller with an in-memory portfolio can supply the same `ReportingEvidence` object to the COREP or Pillar 3 generator. The snapshot is specific to one legal entity, consolidation basis, currency of the calculated ledger and reference date.

## Manifest

Supply ISO dates for `reference_date`, `previous_submission`, `effective_from` and `effective_to`. Supply `entity`, `basis`, `source` and `approved_by`. Use `filing_identifier` for the entity's filing LEI when its internal identifier differs. Set the manifest currency to the ISO reporting currency when it differs from GBP. Set the following booleans from evidence at the firm level.

| Field | Decision |
|---|---|
| `irb_permission` | The firm holds the relevant IRB permission at this consolidation level. OF 08.07 remains applicable when the current book temporarily contains only SA positions. |
| `annual_backtest_due` | The annual IRB backtest is due at this reporting date. |
| `ecai_mapping` | An in-scope IRB model uses the Article 180(1)(f) method. `mapped_models` can list the approved models explicitly. |
| `geography_required` | The Article 5(5) country-breakdown threshold is met. All institutions retain the total under Annex II paragraph 85. |

A default `history_years` of five uses the five successive one-year observation periods ending at the reference date. A longer approved window can be specified. Enter the independently approved `expected_u_trea` and, where applicable, `expected_s_trea` for the whole firm. Enter `floor_adjustment` when external contributions change the floor calculation.

## Ledgers

The source column names below are part of the file contract. PDs are fractions. Monetary amounts are in the reporting currency. Source identifiers such as `001` retain their lexical form in CSV.

| File stem | Source columns and meaning |
|---|---|
| `cohorts` | `opening_date, obligor, sheet, model, pd_pre, pd_post, opening_default, grade`. Supply all opening IRB obligations in scope, excluding CCR and slotting. Use the IRB leaf sheet key for the opening class and approach. Use the calibration unit approved for the type of portfolio, including a facility identifier where retail default is identified at facility level. Identical facilities of a single obligor count once. |
| `defaults` | `obligor, event_date`. Retain default transitions in the observation year for opening obligors, including those subsequently cured or exited. |
| `observations` | `period_start, period_end, complete, source, approved_by`. A positive sign-off attests complete observation of the default ledger over the open-left, closed-right interval. One year without this evidence leaves its annual rate unavailable. Five valid annual denominators and outcomes support the five-year mean. UKB CR9 column e uses every completed one-year interval in the available dataset. |
| `ratings` | `model, grade, range_id, pd_lower, pd_upper, agency, rating, effective_from, effective_to`. Supply firm-defined pre-floor PD intervals as fractions, the range label, the nominated ECAI's taxonomy member (for example `x267`) and its lexical rating. Use one effective row per model, grade and agency. The upper endpoint is exclusive except at 100%. |
| `nominations` | `model, agency, effective_from, effective_to, source, approved_by`. The current nominated roster identifies any required agency wholly absent from the mappings. Without this separate ledger, each grade is checked against the effective agencies supplied for its model. |
| `movements` | `event_id, exposure, event_date, kind, amount, country, approach, original_class`. Use the geography of the immediate obligor and its original reporting class, with `sa` or `irb`. Supply original exposure at each actual `default` and the reporting amounts for `write_off` and `credit_adjustment`. Supply the closing Article 111 amount as `additional_value_adjustment` on the reference date. Debit reductions and write-offs use positive reporting amounts. A complete quarterly source covers the period after the preceding quarter end through the reporting date. |
| `contributors` | `risk, reference_date, entity, basis, source, approved_by, own_modelled, own_standardised, standardised_floor`. Supply `market`, `operational` and `settlement` once each, including signed zeros. These are RWA components on the same perimeter and currency. Credit, CCR, CVA and securitisation belong to the engine or its dedicated risk stream. The same amounts feed UKB CMS1 subject to its reporting scope. UKB CMS2 has a credit-only asset-class breakdown. |
| `decisions` | `indicator, filed, rule, decision_basis, source, approved_by, effective_from, effective_to`. Supply one current signed decision per published PRA001 filing indicator, including negative decisions. A positive `filed` decision with no matching facts needs an explicit signed `nil_return=true` to attest all numeric cells are zero and other cells blank under the [BoE filing manual, 1.7](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2025/xbrl-filing-manual-april-2024.pdf#page=12). The published consistency checks still apply. Record the permission, materiality calculation, election or other evidence used in `decision_basis`. The filing outcome's `mapping.perimeter_register` shows the decision and whether placed facts exist. Missing or conflicting decisions prevent a default release. An intended positive with no facts and no signed nil remains in the register and is omitted from the diagnostic instance. |

A supplied empty event ledger attests no events within its documented observation coverage. Missing source data and unjustified historical periods leave their measures blank. The filing outcome lists perimeter and reconciliation exceptions alongside mapping and validation diagnostics. A diagnostic export explicitly allowed to be incomplete retains those exceptions and cannot be marked submittable.

[Reporting Annex II, sections 1.3, 3.3.7–9 and 3.4](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/annex-ii-reporting-instructions.pdf) · [Disclosure Annex XXII, UKB CR9 and CR9.1](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/regulatory-reporting/banking/2026/january/annex-xxii-credit-risk-irb-disclosure-instructions.pdf)
