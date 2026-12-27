"""
Input schemas, categorical constraints, and reference-data tables for rwa_calc.

Supports both UK CRR (Basel 3.0, until Dec 2026) and PRA PS1/26 (Basel 3.1, from Jan 2027).

Pipeline position:
    DataSource -> Loader (validates against these schemas) -> HierarchyResolver

Key responsibilities:
- Declare frozen ColumnSpec schemas for every input bundle (Loan, Facility, ...)
- Declare the VALID_* enum sets and COLUMN_VALUE_CONSTRAINTS (the input-validation
  map built from them) consumed by validate_bundle_values to catch invalid input
  values early; engine/** may not redeclare these string collections (arch_check check 6)
- Declare the column-shape of the reference / lookup tables (risk weights, CCFs,
  haircuts, LGD/PD floors). NOTE: shape declarations only — the regulatory VALUES
  now live in the rulepack packs (rwa_calc/rulebook/packs/{common,crr,b31}.py) and
  are read through the resolved pack, not from these dicts
- Declare the Calculation_output schema (full RWA audit trail)

Key Data Inputs:
- Loan                      # Drawn exposures (leaf nodes in exposure hierarchy)
- Facility                  # Committed credit limits (parent nodes) with seniority, risk_type
- Contingents               # Off-balance sheet commitments with CCF category
- Counterparty              # Borrower/obligor with entity flags (PSE, MDB, institution, etc.)
- Collateral                # Security items with RE-specific fields (LTV, property type, ADC);
                            # linked to its beneficiary via beneficiary_type/beneficiary_reference
- Collateral_links          # Optional M:N side table splitting one collateral item across many
                            # beneficiaries (sub-limit + priority); FK to Collateral. Logical key
                            # (collateral_reference, beneficiary_type, beneficiary_reference) (Art. 230-231)
- Guarantee                 # Guarantees and credit protection; linked via beneficiary_type/beneficiary_reference
- Provision                 # IFRS 9 provisions/impairments (SCRA, GCRA); linked via beneficiary_type/beneficiary_reference
- Ratings                   # Internal and external credit ratings; linked to counterparty via counterparty_reference
- Specialised_lending       # Slotting approach for PF, OF, CF, IPRE (CRE33)
- Equity_exposure           # Equity holdings - SA only under Basel 3.1 (CRE20.58-62)
- CIU_holdings              # Fund look-through holdings for the CIU look-through approach (Art. 132)
- FX_rates                  # Currency conversion table (currency_from, currency_to, rate)

Counterparty Credit Risk (CCR) Inputs:
- Trade                     # OTC derivative / long-settlement row for SA-CCR (Art. 271-279a).
                            # Carries asset_class, notional, MtM, supervisory delta, option / CDO
                            # inputs, the client-cleared-to-QCCP flag (is_client_cleared, Art. 307),
                            # and the specific-WWR flag. SFTs are NOT carried here since the
                            # SFT/FCCM split — see SFT_trade below
- Netting_set               # Per-netting-set row with legal-enforceability flag (Art. 295),
                            # margined / unmargined toggle, large-NS / illiquid-collateral MPOR
                            # cascade inputs (Art. 285), and general-WWR flag
- Margin_agreement          # ISDA CSA-level row (threshold, MTA, NICA, MPOR, segregation) —
                            # separable from netting set so one CSA can cover multiple sets
- CCR_collateral            # CCR-specific collateral keyed by netting_set_id (vs the
                            # exposure-keyed Collateral schema); haircut lookup via Art. 224
- DF_contribution           # Optional clearing-member default-fund contribution to a (Q)CCP;
                            # is_qccp_ccp discriminates the Art. 308 (QCCP) vs Art. 309
                            # (non-QCCP) capital branch

Securities Financing Transaction (SFT) Inputs:
- SFT_trade                 # Lean SFT row (RawDataBundle.sft) priced via the Financial
                            # Collateral Comprehensive Method (Art. 271(2), 220-223). Carries the
                            # Art. 223(5) exposure-side volatility-haircut (HE) inputs first-class
                            # and the netting-set counterparty denormalised onto the trade
                            # (single-trade-NS scope, Art. 220(1)(a)); optional margined / MPOR flags
- SFT_collateral            # Optional SFT collateral keyed by netting_set_id; market_value +
                            # Art. 224 haircut (HC/HFX) inputs feeding the FCCM E* formula

CVA Risk Inputs (Basel 3.1 / PS1/26 only — BA-CVA):
- CVA_counterparty          # Optional BA-CVA counterparty row (sector x credit-quality RW_c,
                            # M_NS); gates BA-CVA inclusion via cva_in_scope (PS1/26 CVA Part Ch.4)
- CVA_hedge                 # Optional BA-CVA single-name / index CDS hedge feeding K_hedged
                            # (correlation band, RW_h, M_h, notional B_h); PS1/26 CVA Part Ch.4

Settlement Risk Inputs:
- Failed_trade              # One row per failed DvP or non-DvP free-delivery settlement
                            # (Art. 378 Table 1 / Art. 379 Table 2); reserves Art. 379(2)-(3)
                            # and Art. 380 elective flags (immateriality, CET1 deduction,
                            # system-wide failure waiver)

Securitisation:
- Securitisation_allocation # Many-to-one flag mapping originated exposures to securitisation
                            # pools; allocated portion is excluded from standard credit-risk
                            # RWA totals (Art. 244-246 significant risk transfer); SEC-SA /
                            # SEC-IRBA / SEC-ERBA framework itself remains out of scope

Mappings:
- Facility_mappings         # Mappings between Facilities, Loans and Contingents
- Org_mapping               # Mapping between counterparties (parents to children) for rating/turnover inheritance
- Lending_mapping           # Mapping between connected counterparties for Retail threshold aggregation
- Exposure_class_mapping    # Mapping of counterparty/exposure attributes to SA/IRB exposure classes
- Book_entity_mapping       # Maps booking books (book_code) to reporting entities for
                            # multi-entity scope filtering (CRR Art. 6 / 11-18)

Multi-Entity Reporting Inputs (optional — group / sub-consolidated / solo submissions):
- Reporting_entities        # Reporting-hierarchy registry: entity tree, LEI, institution
                            # type per legal entity, for per-scope submissions (CRR Art. 6 / 11-18)

  Note: ratings, collateral, provisions and guarantees do NOT use standalone
  *_mapping tables. Ratings link to their counterparty via a counterparty_reference
  column on the Ratings schema; collateral / provision / guarantee each link to
  their beneficiary via embedded beneficiary_type + beneficiary_reference columns
  (constrained by VALID_BENEFICIARY_TYPES). The only standalone collateral side
  table is the optional M:N Collateral_links frame above.

Reference/Lookup Data (column-shape declarations only — VALUES live in the rulepack
packs, read via the resolved pack; not consumed from these dicts):
- Central_govt_central_bank_risk_weights  # CQS to risk weight mapping for central govts/central banks (0%-150%)
- Institution_risk_weights  # CQS to risk weight mapping (ECRA) with UK CQS2=30% deviation
- Corporate_risk_weights    # CQS to risk weight mapping for corporates
- Mortgage_risk_weights     # LTV band to risk weight mapping (residential: 20%-70%)
- Collateral_haircuts       # Supervisory haircuts by collateral type
- CCF_table                 # Credit Conversion Factors by product/commitment type
- FIRB_LGD_table            # Supervisory LGD values by collateral type (0%-75%)
- AIRB_LGD_floors           # LGD floors by collateral type (0%-25%)
- PD_floors                 # PD floors by exposure class (Corporate 0.03%, Retail 0.05%, QRRE 0.10%)
- Correlation_parameters    # Asset correlation formulas/values by exposure class

Configuration (column-shape declarations; runtime config is the CalculationConfig dataclass):
- IRB_permissions           # Which exposure classes can use IRB (SA/FIRB/AIRB)
- Model_permissions         # Per-model approach + geography / book-code scoping
                            # (model_id, exposure_class, approach, country_codes,
                            # excluded_book_codes)
- Calculation_config        # Basel version toggle (3.0 vs 3.1), reporting date

Output Schemas:
- Calculation_output        # Full RWA calculation results with complete audit trail
                            # Includes: classification, EAD breakdown, CRM impact, risk weights,
                            # IRB parameters, hierarchy tracing, floor impact, and data quality flags

Intermediate Pipeline-Stage Schemas (emitted mid-pipeline; consumed downstream
via ``ensure_columns``; not user inputs):
- Hierarchy_output          # ``cp_*`` columns joined from counterparty data during hierarchy resolution
- CRM_output                # Collateral buckets + provision allocations after the CRM stage (Art. 111(1), 127)
- Classifier_output         # SME / retail / RE / SL flags + LTV + RE loan-split candidate flags
- RE_splitter_output        # ``split_parent_id`` + ``re_split_role`` rows from the real-estate splitter

References:
- CRR Art. 110: Treatment of credit risk adjustments (basis for Provision schema)
- CRR Art. 111: Exposure value and CCF basis (basis for Contingents schema)
- CRR Art. 112-134: SA exposure classes (basis for exposure-class enums)
- CRR Art. 132: CIU look-through approach (basis for CIU_holdings schema)
- CRR Art. 147-153: IRB approach assignment (basis for approach/permission enums)
- CRR Art. 153(5): Specialised-lending slotting categories (PF, OF, CF, IPRE)
- CRR Art. 197-200: Eligible collateral types (basis for collateral_type enum)
- CRR Art. 213-217: Eligible guarantor types (basis for guarantor_type enum)
- CRR Art. 220-223: Financial Collateral Comprehensive Method (basis for SFT_trade / SFT_collateral)
- CRR Art. 223-230: Collateral valuation / supervisory haircut categories
- CRR Art. 230-231: Collateral substitution / sequential allocation (basis for Collateral_links)
- CRR Art. 244-246: Securitisation significant risk transfer (basis for Securitisation_allocation)
- CRR Art. 271(2): SFT exposure value via FCCM under the CCR framework (basis for SFT_trade)
- CRR Art. 271-279a: SA-CCR scope and exposure-value methodology (basis for Trade schema)
- CRR Art. 272(7), 285(5): Margin agreement (CSA) parameters (basis for Margin_agreement schema)
- CRR Art. 285, 295: MPOR cascade and netting-set legal enforceability (basis for Netting_set schema)
- CRR Art. 291: Wrong-way risk flags (general + specific) on Trade / Netting_set
- CRR Art. 306-307: QCCP proprietary vs client-cleared routing (``is_client_cleared``)
- CRR Art. 308-309: CCP default-fund contribution capital (basis for DF_contribution)
- CRR Art. 378-380: Settlement risk treatment (basis for Failed_trade schema)
- CRR Art. 501 / 501a: SME and infrastructure supporting-factor eligibility fields
- PRA PS1/26 (Basel 3.1): LTV bands, ADC flag, IPRE flags, equity SA-only treatment
  (CRE20.58-62), and revised SA input fields effective 1 Jan 2027
- PRA PS1/26 CVA Part Ch.4: Basic Approach for CVA (BA-CVA) — basis for CVA_counterparty / CVA_hedge
"""

from __future__ import annotations

import polars as pl

from rwa_calc.data.column_spec import (
    ColumnSpec,
    ForeignKey,
    NumericDomain,
    OwnPairReader,
    PolymorphicForeignKey,
    Reference,
    ReferenceLevel,
    ReferenceTarget,
    RowTest,
    SupersedingTable,
    UnstatedInput,
)

# =============================================================================
# SHARED INPUT DOMAINS
# =============================================================================
#
# Phase 1 of docs/plans/test-space-correctness-proposal.md. Each constant is
# the input domain of one regulatory QUANTITY, attached to every column that
# carries that quantity, so the bound and its justification have exactly one
# home. ``contracts/validation.py`` reads these declarations generically — a
# new column gets validation by being declared, not by someone remembering to
# add a branch — and ``scripts/check_input_domains.py`` ratchets the declared
# population so a domain cannot silently go away.
#
# EVERY constant states its basis, because a wrong bound is worse than no
# bound: it emits false errors on valid customer data and trains people to
# ignore the error channel. Where the basis is an engineering ceiling rather
# than a regulatory cap, it says so instead of implying a citation.
#
# Nulls are never a domain violation — a MISSING PD is IRB004's business, not
# this gate's.

_CQS_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 136(1)-(2) / PS1/26 Art. 136 — the ECAI mapping assigns each "
        "eligible external assessment to one of SIX credit quality steps, and "
        "every CQS-keyed table in both regimes is indexed 1-6 (Art. 114(2) "
        "Table 1 sovereign, Art. 120(1) Table 3 institution, Art. 122(1) "
        "Table 6 corporate, Art. 224(1) Table 1 haircuts). An out-of-domain "
        "CQS does NOT degrade to a null: engine/sa/risk_weights.py reads "
        "cqs <= 0 as UNRATED (100% on a corporate against a true 20% at CQS 1 "
        "— a 5x overstatement) and lets cqs > 6 fall through the banded chain "
        "to the bottom limb (100% against 150% at CQS 6 on an institution — an "
        "understatement). Both directions ship a plausible wrong number."
    ),
    lower=1,
    upper=6,
)

_PD_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 4(1)(54) defines PD as a probability, so [0, 1]; Art. 160 / "
        "163 and PS1/26 Art. 160(1) / 163(1) govern its use. The upper bound "
        "catches the highest-probability real feed defect — a risk feed "
        "expressing PD in PERCENT rather than as a fraction (1.5 meaning "
        "1.5%), measured at a 99.95% RWA understatement on a GBP 1m senior "
        "corporate F-IRB exposure. The lower bound is CLOSED because PD = 0 is "
        "an admissible regulatory input: Art. 160(1) floors corporates and "
        "institutions at 0.03% and has no central-government / central-bank "
        "limb, which is why the CRR rulepack carries pd_floors['sovereign'] = "
        "0. A half-open (0, 1] would reject every sovereign IRB exposure "
        "priced at zero. Basel 3.1 does floor sovereigns at 0.05%, but a floor "
        "applied downstream is not the same statement as an invalid input, and "
        "this gate is regime-invariant — it runs before any pack is resolved."
    ),
    lower=0.0,
    upper=1.0,
)

_LGD_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 161 / 164 and PS1/26 Art. 161(5) / 164(4) — LGD is the ratio "
        "of loss to exposure at default. 1.0 is NOT a hard ceiling: own-"
        "estimate downturn LGD can exceed 100% where workout costs exceed the "
        "exposure. The 1.25 upper bound is therefore an ENGINEERING ceiling, "
        "not a regulatory cap; it is the bound the Phase 0 gate already "
        "shipped, and it still catches the percent-scale feed error (45 for "
        "45%). A negative LGD is unambiguously invalid — measured returning "
        "RWA 0.00 in silence."
    ),
    lower=0.0,
    upper=1.25,
)

_BEEL_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 181(1)(h) / Art. 159 — BEEL is the best estimate of expected "
        "loss for a defaulted exposure, expressed on the same basis as LGD (a "
        "fraction of EAD: engine/irb/adjustments.py computes EL = BEEL x EAD "
        "and K = max(0, LGD - BEEL)). Shares LGD's bounds and rationale: the "
        "1.25 ceiling is an engineering bound, not a regulatory cap."
    ),
    lower=0.0,
    upper=1.25,
)

_CCF_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 166(8) / (10) — own-estimate conversion factor. Retail A-IRB "
        "CCFs can exceed 100% because borrowers draw beyond committed amounts "
        "under stress, so 1.0 is not the ceiling; 1.5 is the engineering bound "
        "the Phase 0 gate already shipped. A negative CCF would manufacture "
        "negative off-balance-sheet exposure."
    ),
    lower=0.0,
    upper=1.5,
)

_EFFECTIVE_MATURITY_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 162(1)-(3) / PS1/26 Art. 162 — the explicit M override in "
        "years. Capped at the Art. 162(1) five-year maximum and OPEN at zero: "
        "a zero-year maturity is not a maturity, and the engine clips the "
        "column to [1/365, 5.0] downstream, so an out-of-range value is "
        "silently absorbed rather than rejected (a maturity of -3 was measured "
        "returning a plausible RWA with no signal). Reported as a WARNING "
        "under the pre-existing IRB003 code precisely because the clip makes "
        "the row calculable — see contracts/validation.py::_DOMAIN_REPORTING."
    ),
    lower=0.0,
    upper=5.0,
    lower_closed=False,
)

_EL_RATE_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 160(2) / 160(6) and PS1/26 equivalents — the firm's expected-"
        "loss estimate for a purchased receivables pool, declared in "
        "LOAN_SCHEMA as a decimal RATE of the exposure value (0.0225 = 2.25%), "
        "matching the IRB identity EL = PD x LGD. It is a probability-scaled "
        "rate, hence [0, 1]. The engine already treats a zero or negative "
        "value as 'no estimate supplied'; the bound makes that silent "
        "fall-back visible in the error channel instead."
    ),
    lower=0.0,
    upper=1.0,
)

_NON_NEGATIVE_AMOUNT_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 111 (SA exposure value) / Art. 166 (IRB exposure value) — a "
        "monetary amount whose regulatory domain excludes negatives: a "
        "facility limit, a contingent nominal, a collateral value, a guarantee "
        "cover, a provision, an equity carrying / fair value. A negative here "
        "manufactures exposure or capital relief out of nothing. Deliberately "
        "NOT declared on loans.drawn_amount / loans.interest, where a negative "
        "IS the on-balance-sheet netting convention (Art. 195/219, reported "
        "separately as DQ010), nor on equity_exposures.position_value, which "
        "is declared SIGNED for the Art. 133 net-long calculation, nor on "
        "counterparties.annual_revenue / total_assets, which are size measures "
        "where a negative is an accounting fact rather than a domain error."
    ),
    lower=0.0,
)

_MATURITY_YEARS_DOMAIN = NumericDomain(
    reason=(
        "A duration in years cannot be negative. Consumed by the Art. 224(1) "
        "Table 1 maturity bands (collateral / exposure-security residual "
        "maturity), the Art. 237(2)(a) one-year unfunded-protection "
        "eligibility test (guarantee original maturity), the Annex I / "
        "Art. 111(1) original-maturity CCF split, and the PS1/26 CVA Part 4 "
        "M_NS / M_h terms. NO upper bound is declared: a 30-year mortgage, a "
        "perpetual, or a long-dated swap are all legitimate, and inventing a "
        "ceiling would reject valid data."
    ),
    lower=0.0,
)

_LTV_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 125 / 126 and PS1/26 Art. 124C-124K — loan-to-value as a "
        "fraction. NO upper bound: the Basel 3.1 LTV band tables run past 100% "
        "and negative equity puts real exposures there, so a ceiling would "
        "reject valid data. A negative LTV is impossible — value and loan are "
        "both non-negative."
    ),
    lower=0.0,
)

_RISK_WEIGHT_DOMAIN = NumericDomain(
    reason=(
        "A firm-supplied risk weight expressed as a FRACTION (0.20 = 20%) — "
        "the Art. 232(3) insurer RW, the Art. 197(1)(h) securitisation "
        "position RW, the Art. 132(4) / 132A CIU mandate RW, the Art. 79 / "
        "PS1/26 Art. 122(4) due-diligence override. Bounded above by the "
        "1250% capital-equivalent cap (CRR Art. 92(3); CRE31.5), which is the "
        "same bound the aggregated-output gate applies to OUT001. A percent-"
        "scale feed (20 for 20%) lands far outside it."
    ),
    lower=0.0,
    upper=12.5,
)

_HEDGE_COVERAGE_DOMAIN = NumericDomain(
    reason=(
        "PRA PS1/26 Art. 123B(2) — the proportion of the exposure hedged "
        "against the currency mismatch, declared in LOAN_SCHEMA as 0.0-1.0. At "
        ">= 0.90 the 1.5x currency-mismatch multiplier is suppressed, so a "
        "percent-scale value (90 for 90%) would suppress it unconditionally."
    ),
    lower=0.0,
    upper=1.0,
)

_COVER_FRACTION_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 235 / Art. 236 proportional cover — the fraction of the "
        "exposure a guarantee covers. engine/crm/guarantees.py multiplies it "
        "by the CRM basis, so a percent-scale value (50 for 50%) would claim "
        "50x the exposure as protected."
    ),
    lower=0.0,
    upper=1.0,
)

_PLEDGE_FRACTION_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 207 — the fraction of the beneficiary's EAD this collateral "
        "item is pledged against. engine/crm/processor.py resolves it as "
        "pledge_percentage x beneficiary EAD, so a percent-scale value would "
        "inflate the recognised collateral 100-fold."
    ),
    lower=0.0,
    upper=1.0,
)

_ALLOCATION_FRACTION_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 244-246 significant risk transfer — the fraction of an "
        "exposure transferred to a securitisation pool. The schema's own "
        "contract states each row must be in (0, 1]: a zero-allocation row is "
        "a no-op that should not have been supplied, and the allocated portion "
        "is CARVED OUT of standard credit-risk RWA, so an over-unity value "
        "removes more exposure than exists."
    ),
    lower=0.0,
    upper=1.0,
    lower_closed=False,
)

_HAIRCUT_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 224 — a supervisory volatility haircut applied as "
        "value x (1 - H). The published Table 1 haircuts top out well below "
        "100%; a value above 1.0 would give the collateral NEGATIVE value, and "
        "a negative haircut would inflate it above market value."
    ),
    lower=0.0,
    upper=1.0,
)

_CDO_TRANCHE_POINT_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 279a(3) / CRE52.43 — the attachment (A) and detachment (D) "
        "points of a CDO tranche, which the article states as 0 <= A < D <= 1. "
        "They enter the supervisory-delta closed form 15 / ((1 + 14A)(1 + "
        "14D)), where a negative point drives the denominator towards zero and "
        "the delta towards infinity."
    ),
    lower=0.0,
    upper=1.0,
)

_RENTAL_COVER_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 126(2)(d) — rental income divided by interest payments; the "
        "preferential 50% CRE risk weight requires >= 1.5. A ratio of two "
        "non-negative cash flows cannot itself be negative. NO upper bound: a "
        "very well-covered property legitimately reports a large ratio."
    ),
    lower=0.0,
)

_ECA_SCORE_DOMAIN = NumericDomain(
    reason=(
        "CRR Art. 137(1)-(2) Table 9 — the nominated export credit agency's "
        "minimum export insurance premium score, which the table defines over "
        "exactly 0-7. Used as a DIRECT sovereign risk-weight input with no "
        "intermediate CQS step, so an out-of-range score silently takes the "
        "engine's null / out-of-range fallback."
    ),
    lower=0,
    upper=7,
)

_PROPERTY_COUNT_DOMAIN = NumericDomain(
    reason=(
        "PRA PS1/26 Art. 124E(1)(b) / (2) — the natural person's count of "
        "qualifying properties: residential properties, other than their "
        "primary residence, securing a residential RE exposure to them (or to a "
        "property SPV they guarantee) with any lender, each separate housing "
        "unit counted as a property (Art. 124E(4)). A count cannot be negative. "
        "NO upper bound: exceeding the three-property limit is a legitimate "
        "value, not an invalid one; it re-routes the exposure to Art. 124G / "
        "Art. 124J(1) unless the exposure is secured by the single primary "
        "residence (Art. 124E(1)(a))."
    ),
    lower=0,
)

_BUSINESS_AGE_DOMAIN = NumericDomain(
    reason=(
        "PRA PS1/26 Art. 133(4) / Glossary — years the underlying business has "
        "existed, tested against a 5.0-year threshold for the PE/VC 400% "
        "higher-risk weight. An age cannot be negative; there is no upper "
        "bound on how long a business may have existed."
    ),
    lower=0.0,
)

_FX_RATE_DOMAIN = NumericDomain(
    reason=(
        "An exchange rate is strictly positive by construction, hence OPEN at "
        "zero. A zero rate silently zeroes every amount converted through it "
        "and a negative rate flips its sign — neither raises anything today, "
        "and both propagate to every downstream EAD and RWA in the reporting "
        "currency."
    ),
    lower=0.0,
    lower_closed=False,
)

FACILITY_SCHEMA: dict[str, ColumnSpec] = {
    "facility_reference": ColumnSpec(pl.String),
    "product_type": ColumnSpec(pl.String, required=False),
    "book_code": ColumnSpec(pl.String, default="", required=False),
    "counterparty_reference": ColumnSpec(pl.String),
    "value_date": ColumnSpec(pl.Date, required=False),
    "maturity_date": ColumnSpec(pl.Date, required=False),
    # CRR Art. 111(1) / Annex I items 2(b),3(b): original maturity (years) of an
    # "other commitment" (OC). The SA CCF engine keys the 50% (MR, original > 1yr)
    # / 20% (MLR, original <= 1yr) split on ORIGINAL — not residual — maturity.
    # Nullable; when absent the engine falls back to (maturity_date - value_date),
    # else the conservative 50% MR default. Mirrors the nullable
    # original_maturity_years on GUARANTEE_SCHEMA / COLLATERAL_SCHEMA.
    "original_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "currency": ColumnSpec(pl.String, required=False),
    # CRR Art. 114(4)/(7) via Art. 235(3): funding currency of any undrawn
    # exposure this facility generates. See LOAN_SCHEMA.funding_currency for the
    # full null-PERMISSIVE semantics (falls back to the denomination currency).
    "funding_currency": ColumnSpec(pl.String, required=False),
    "limit": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "committed": ColumnSpec(pl.Boolean, default=True, required=False),
    "lgd": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    "lgd_unsecured": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    "has_sufficient_collateral_data": ColumnSpec(pl.Boolean, default=False, required=False),
    "beel": ColumnSpec(pl.Float64, required=False, domain=_BEEL_DOMAIN),
    "is_revolving": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_qrre_transactor": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 147(5A)(b) / CRR Art. 154(4)(b): a qualifying revolving
    # retail exposure (QRRE) must be UNSECURED. This facility-level attestation
    # flags a revolving retail facility as collateralised so the classifier's
    # QRRE gate demotes it to RETAIL_OTHER (QRRE correlation is lower, so leaving
    # a secured facility as QRRE would understate RWA). Defaults False (unsecured)
    # — consistent with the pipeline's treatment of absent collateral everywhere
    # else, and with the reality that revolving retail credit is unsecured by
    # nature. By way of the Art. 147(5A) second-sub-paragraph derogation, a
    # collateralised credit facility linked to a WAGE ACCOUNT is treated as
    # unsecured for this test — set is_secured=False for such a facility.
    "is_secured": ColumnSpec(pl.Boolean, default=False, required=False),
    "seniority": ColumnSpec(pl.String, default="senior", required=False),
    "risk_type": ColumnSpec(pl.String, required=False),
    "underlying_risk_type": ColumnSpec(pl.String, required=False),
    # CRR Annex I / PS1/26 Art. 111 Table A1: a normalised concrete OBS product
    # key (e.g. "ACCEPTANCE", "PERFORMANCE_BOND", "SHIPPING_GUARANTEE"), distinct
    # from the free-text ``product_type``. When ``risk_type`` is null/empty the
    # CCF engine resolves the risk_type bucket from this product via the
    # regime's ``obs_product_to_risk_type`` pack map (VALID_OBS_PRODUCTS below).
    # Explicit ``risk_type`` always wins.
    "obs_product": ColumnSpec(pl.String, required=False),
    "ccf_modelled": ColumnSpec(pl.Float64, required=False, domain=_CCF_DOMAIN),
    "ead_modelled": ColumnSpec(pl.Float64, required=False),
    "is_short_term_trade_lc": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 166(8)(d) vs Art. 166(10): True for credit lines / NIFs / RUFs
    # (75% F-IRB CCF), False for issued OBS items (Art. 166(10) — 50% MR / 20% MLR).
    # Facilities default to True because a facility row is, by construction, a
    # commitment / credit line.
    "is_obs_commitment": ColumnSpec(pl.Boolean, default=True, required=False),
    # PRA PS1/26 Art. 111(1) Table A1 Row 4(b): "UK residential mortgage
    # commitments that are not subject to a conversion factor of 10% or 100%"
    # take 50% (Row 5 "any other commitment" is 40%). TRI-STATE, deliberately no
    # default (RE-14): True / False are honoured; null (not stated) is derived
    # under Basel 3.1 — True for a retail-mortgage commitment secured on
    # residential property to a GB obligor in GBP (engine/ccf.py::
    # _derived_uk_residential_mortgage_commitment). A default of False made the
    # flag unreachable unless set by hand, so UK mortgage offers took 40%. The
    # 10% / 100% carve-out always applies. No effect under CRR.
    "is_uk_residential_mortgage_commitment": ColumnSpec(pl.Boolean, required=False),
    # PRA PS1/26 Art. 166A(5) (IRB Part): an undrawn purchase commitment for
    # *revolving* purchased receivables takes a fixed 40% conversion factor, or
    # 10% where it meets the Table A1 point 7 UCC criteria (LR risk_type). When
    # True (with ``is_revolving``) under Basel 3.1 the CCF engine applies that
    # factor to F-IRB, slotting AND A-IRB rows (no own estimate) whatever the
    # row's risk_type. The rule is IRB-only: an SA row keeps its Table A1 bucket
    # (a factoring / invoice discount line "with recourse" is Row 2(a) FRC 100%;
    # an ordinary purchase commitment is Row 5 OC 40%). No effect under CRR.
    "is_purchased_receivable_commitment": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_payroll_loan": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_buy_to_let": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 178 row-level default flag. When True, the exposure is routed
    # through the Art. 153(1)(ii) / 154(1)(i) defaulted IRB treatment (or the
    # Art. 127 SA defaulted branch) even if the counterparty's
    # ``default_status`` is False — supports the case of a single defaulted
    # facility on an otherwise-performing obligor. The counterparty-level
    # ``default_status`` propagates to every exposure of that counterparty
    # regardless of this flag.
    "is_defaulted": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 124(3) / Art. 124K: True when the financed property is
    # under construction. Drives the ADC ("Acquisition, Development and
    # Construction") classification path in the classifier. Combined with the
    # corporate (non-natural-person) gate, a True value derives is_adc=True so
    # the SA branch routes to the 150% Art. 124K(1) ADC risk weight.
    "is_under_construction": ColumnSpec(pl.Boolean, default=False, required=False),
    # Exposure-level decision under PRA Art. 153(5)(e)/(f), including all qualifying criteria.
    "slotting_stronger_treatment": ColumnSpec(pl.Boolean, default=False, required=False),
    "has_one_day_maturity_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_sft": ColumnSpec(pl.Boolean, default=False, required=False),
    "facility_termination_date": ColumnSpec(pl.Date, required=False),
    # Art. 162(3) / PS1/26: explicit numeric M override (years). When populated it
    # supersedes the maturity_date-derived M and bypasses the 1-year floor —
    # firm-owned judgement for short-term carve-outs.
    "effective_maturity": ColumnSpec(pl.Float64, required=False, domain=_EFFECTIVE_MATURITY_DOMAIN),
    # PRA PS1/26 Art. 161(1)(e)/(f)/(g): purchased-receivables F-IRB LGD routing.
    # Null for non-purchased-receivables exposures (default). When set, takes
    # precedence over the seniority-based LGD selector:
    #   "senior"        -> Art. 161(1)(e) LGD = 40% (B3.1) / 45% (CRR)
    #   "subordinated"  -> Art. 161(1)(f) LGD = 100%
    #   "dilution_risk" -> Art. 161(1)(g) LGD = 100% (B3.1) / 75% (CRR)
    "purchased_receivables_subtype": ColumnSpec(pl.String, required=False),
    # CRR Art. 160(2) / PS1/26 Art. 160(2): the institution's expected-loss estimate
    # for a purchased corporate receivables pool it cannot produce a compliant PD
    # for. Expressed as a decimal RATE of the exposure value (0.0225 = 2.25%),
    # matching the IRB identity EL = PD x LGD — NOT a monetary amount. Read only
    # when ``purchased_receivables_subtype`` is set, and only for the "senior" /
    # "subordinated" subtypes:
    #   "senior"       -> Art. 160(2)(a) PD = el_estimate / supervisory LGD
    #   "subordinated" -> Art. 160(2)(b) PD = el_estimate
    # Null (the default) means "no estimate supplied": the exposure keeps whatever
    # PD it already has and, absent one, stays on the Standardised Approach. A zero
    # or negative value is treated the same way — it must never become PD 0%.
    "el_estimate": ColumnSpec(pl.Float64, required=False, domain=_EL_RATE_DOMAIN),
    # CRR Art. 160(6) first sentence / PS1/26 Art. 160(6): the institution's EL
    # estimate for DILUTION risk of a purchased corporate receivables pool, again a
    # decimal rate. Read only on the "dilution_risk" subtype, where PD = this value
    # directly (no LGD division). Deliberately separate from ``el_estimate``: the
    # default-risk and dilution-risk EL estimates are distinct regulatory inputs and
    # one must never stand in for the other.
    "el_dilution_estimate": ColumnSpec(pl.Float64, required=False, domain=_EL_RATE_DOMAIN),
    # CRR Art. 6 / 11-18 (individual / consolidated / sub-consolidated levels of
    # application): non-null tags this exposure as an intragroup claim on the
    # named reporting entity (an ``entity_reference`` in REPORTING_ENTITY_SCHEMA).
    # The scope-resolver stage eliminates such rows on a consolidated /
    # sub-consolidated run and keeps them on an individual run. Null = external
    # counterparty — never fabricated (an absent tag means "not intragroup").
    "intragroup_entity_reference": ColumnSpec(pl.String, required=False),
    # CRR Art. 113(6) core-UK-group 0% risk weight. Carrier the scope resolver
    # overwrites on an individual-basis run when the reporting entity and the
    # tagged intragroup entity both sit in the "core UK group" (registry
    # core_uk_group=True); the SA final-RW override then assigns 0% unless the
    # row is subordinated (the own-funds-item carve-out). Default False —
    # unscoped / non-CUG / consolidated runs leave it all-False, so the override
    # is a no-op and behaviour is byte-identical.
    "intragroup_zero_rw_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 148 (sequential IRB implementation) / Art. 150 (permanent partial
    # use): True flags an SA-treated exposure that the firm's approved roll-out
    # plan schedules to move to the IRB approach. A firm-owned INPUT fact (not
    # derivable) surfaced ONLY in COREP C 08.07 / OF 08.07 col 0040 ("Of which:
    # % subject to a roll-out plan"), which carves this slice out of col 0030
    # (permanent partial use); it never changes any RWA/EAD figure. Default False
    # — an absent / unflagged exposure is treated as permanent partial use, so
    # col 0040 stays 0.0 and behaviour is byte-identical.
    "is_under_irb_rollout": ColumnSpec(pl.Boolean, default=False, required=False),
}

LOAN_SCHEMA: dict[str, ColumnSpec] = {
    "loan_reference": ColumnSpec(pl.String),
    "product_type": ColumnSpec(pl.String, required=False),
    "book_code": ColumnSpec(pl.String, default="", required=False),
    "counterparty_reference": ColumnSpec(pl.String),
    "value_date": ColumnSpec(pl.Date, required=False),
    "maturity_date": ColumnSpec(pl.Date, required=False),
    "currency": ColumnSpec(pl.String, required=False),
    # CRR Art. 114(4)/(7) via Art. 235(3): the currency in which the exposure is
    # FUNDED. The 0% domestic-CGCB extension to a centrally-guaranteed exposure
    # requires the exposure to be BOTH denominated AND funded in the guarantor's
    # domestic currency. Distinct from ``currency`` (the denomination): a loan can
    # be denominated in one currency yet funded in another. Null-PERMISSIVE — when
    # absent the funding-currency limb falls back to the exposure's denomination
    # currency (engine/eu_sovereign.funding_currency_expr), preserving datasets
    # that do not report a separate funding currency (mirrors the Art. 237(2)(a)
    # original-maturity null fallback).
    "funding_currency": ColumnSpec(pl.String, required=False),
    # LEASE INPUT CONVENTION (CRR Art. 166(4) IRB / Art. 134(7) SA; PS1/26 Art.
    # 166A(4) IRB / Art. 134(7) SA — identical wording in all four): "the exposure
    # value for leases shall be the discounted minimum lease payments". For a
    # finance-lease receivable ``drawn_amount`` must therefore ARRIVE ALREADY
    # DISCOUNTED — the engine has no lease product type, no minimum-lease-payment
    # schedule input and no discount-rate input, so it can neither perform the
    # discounting nor validate that the feed did. An IFRS 16 / IAS 17 net
    # investment in a finance lease already IS the discounted MLP; an undiscounted
    # gross-investment feed overstates the exposure value. Deliberately NO lease
    # flag: a Boolean no code reads would read as a compliance attestation while
    # guaranteeing nothing, and the consistency check that would justify one
    # (discount rate vs undiscounted flows) is unbuildable until those inputs
    # exist. Requirement is regime- AND approach-invariant. The residual-value leg
    # is a separate exposure (``other_residual_lease`` entity type, Art. 134(7)
    # 1/t x 100%). A third party's obligation to pay that residual value (the
    # closing sentence of each provision above: eligible per Art. 201 and Art.
    # 213-215, Art. 213(1)(c)(iii) setting the payout test at lease expiry) is an
    # ordinary GUARANTEE_SCHEMA row whose beneficiary_reference is the
    # residual-value loan, never the lessee's: the generic SA risk-weight
    # substitution and its Art. 193(1) benefit test then apply. See
    # docs/data-model/input-schemas.md (Loan schema, "Lease exposures").
    "drawn_amount": ColumnSpec(pl.Float64),
    # Only for a separate other_residual_lease leg. Drawn is the discounted
    # accounting value; these two inputs separately determine its SA RWEA.
    "lease_residual_value": ColumnSpec(
        pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN
    ),
    "lease_remaining_term_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "interest": ColumnSpec(pl.Float64, default=0.0, required=False),
    "lgd": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    "lgd_unsecured": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    "has_sufficient_collateral_data": ColumnSpec(pl.Boolean, default=False, required=False),
    "beel": ColumnSpec(pl.Float64, required=False, domain=_BEEL_DOMAIN),
    "seniority": ColumnSpec(pl.String, default="senior", required=False),
    "is_payroll_loan": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_buy_to_let": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 178 row-level default flag. See FACILITY_SCHEMA for full notes.
    "is_defaulted": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 124(3) / Art. 124K: True when the financed property is
    # under construction — drives the ADC classification derivation in the
    # classifier (combined with a corporate / non-natural-person gate).
    "is_under_construction": ColumnSpec(pl.Boolean, default=False, required=False),
    # Exposure-level decision under PRA Art. 153(5)(e)/(f), including all qualifying criteria.
    "slotting_stronger_treatment": ColumnSpec(pl.Boolean, default=False, required=False),
    "has_one_day_maturity_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_sft": ColumnSpec(pl.Boolean, default=False, required=False),
    "effective_maturity": ColumnSpec(pl.Float64, required=False, domain=_EFFECTIVE_MATURITY_DOMAIN),
    # CRR Art. 195/219 on-balance-sheet netting. A non-null reference is the sole
    # signal that the exposure participates in a netting agreement: a deposit
    # (negative drawn amount) and the loans it offsets net iff they carry the SAME
    # reference. The reference defines the netting perimeter ACROSS facilities and
    # counterparties, reflecting the legal right of set-off, and is gated by the
    # pack Feature ``on_bs_netting_perimeter_is_agreement``; disabling that Feature
    # adds counterparty_reference as a second key (the P1.238 keying).
    "netting_agreement_reference": ColumnSpec(pl.String, required=False),
    "due_diligence_performed": ColumnSpec(pl.Boolean, default=False, required=False),
    "due_diligence_override_rw": ColumnSpec(pl.Float64, required=False, domain=_RISK_WEIGHT_DOMAIN),
    # PRA PS1/26 Art. 123B(2) / CRE20.93: loan-level hedge flag that suppresses
    # the 1.5x retail/RE currency-mismatch multiplier when True. Defaults to
    # False (unhedged — multiplier fires under FX mismatch).
    "is_hedged": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 123B(2): hedge coverage proportion (0.0-1.0). When >= 0.90
    # the loan is treated as fully hedged and the 1.5x currency-mismatch
    # multiplier is suppressed even if ``is_hedged`` is False. Defaults to 0.0
    # (no hedge coverage — multiplier fires under FX mismatch unless is_hedged).
    "hedge_coverage_ratio": ColumnSpec(
        pl.Float64, default=0.0, required=False, domain=_HEDGE_COVERAGE_DOMAIN
    ),
    # PRA PS1/26 Art. 161(1)(e)/(f)/(g): purchased-receivables F-IRB LGD routing.
    # Null for non-purchased-receivables exposures (default). When set, takes
    # precedence over the seniority-based LGD selector:
    #   "senior"        -> Art. 161(1)(e) LGD = 40% (B3.1) / 45% (CRR)
    #   "subordinated"  -> Art. 161(1)(f) LGD = 100%
    #   "dilution_risk" -> Art. 161(1)(g) LGD = 100% (B3.1) / 75% (CRR)
    "purchased_receivables_subtype": ColumnSpec(pl.String, required=False),
    # CRR Art. 160(2) / PS1/26 Art. 160(2): the institution's expected-loss estimate
    # for a purchased corporate receivables pool it cannot produce a compliant PD
    # for. Expressed as a decimal RATE of the exposure value (0.0225 = 2.25%),
    # matching the IRB identity EL = PD x LGD — NOT a monetary amount. Read only
    # when ``purchased_receivables_subtype`` is set, and only for the "senior" /
    # "subordinated" subtypes:
    #   "senior"       -> Art. 160(2)(a) PD = el_estimate / supervisory LGD
    #   "subordinated" -> Art. 160(2)(b) PD = el_estimate
    # Null (the default) means "no estimate supplied": the exposure keeps whatever
    # PD it already has and, absent one, stays on the Standardised Approach. A zero
    # or negative value is treated the same way — it must never become PD 0%.
    "el_estimate": ColumnSpec(pl.Float64, required=False, domain=_EL_RATE_DOMAIN),
    # CRR Art. 160(6) first sentence / PS1/26 Art. 160(6): the institution's EL
    # estimate for DILUTION risk of a purchased corporate receivables pool, again a
    # decimal rate. Read only on the "dilution_risk" subtype, where PD = this value
    # directly (no LGD division). Deliberately separate from ``el_estimate``: the
    # default-risk and dilution-risk EL estimates are distinct regulatory inputs and
    # one must never stand in for the other.
    "el_dilution_estimate": ColumnSpec(pl.Float64, required=False, domain=_EL_RATE_DOMAIN),
    # CRR Art. 159(1) Pool B components (c)/(d): additional value adjustments
    # (AVAs per Art. 34/105) and other own funds reductions associated with the
    # exposure. Enter the per-exposure Pool B exactly once at the IRB EL
    # shortfall stage (engine/irb/adjustments.py compute_el_shortfall_excess);
    # hierarchy passes them through from the loan row. Null (not 0.0) when
    # unreported — absence of data must not imply a zero AVA.
    "ava_amount": ColumnSpec(pl.Float64, required=False),
    "other_own_funds_reductions": ColumnSpec(pl.Float64, required=False),
    # CRR Art. 223(5) FCCM exposure volatility haircut (HE) inputs. Populated when
    # the exposure itself is a debt security (typical for SFTs where the firm lends
    # out a bond — the bond carries its own price-volatility risk on the exposure
    # side). Null/cash/standard loan exposures derive HE = 0. The same Art. 224
    # Table 1 used for HC governs HE — keyed off these three fields.
    "exposure_collateral_type": ColumnSpec(pl.String, required=False),
    "exposure_security_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "exposure_security_residual_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    # CRR Art. 124-126 / PRA PS1/26 Art. 124C-124K: loan-level real-estate
    # inputs for exposures whose LTV / property data live on the loan row
    # rather than a separate collateral row (e.g. CRE Art. 126(2)(d)
    # proportion-split scenarios). HierarchyResolver passes these through to
    # the unified exposure frame; without them the SA real-estate branch
    # cannot route the exposure. Null (never 0.0 / "") when unreported —
    # absence of data must not fabricate an LTV or a property type.
    "ltv": ColumnSpec(pl.Float64, required=False, domain=_LTV_DOMAIN),
    "property_type": ColumnSpec(pl.String, required=False),
    # Material dependence on the property's cash flows, for property data
    # carried on the loan row: True = materially dependent (CRR Art. 125(2)(b) /
    # 126(2)(b) not met; PS1/26 Art. 124G / 124I), False = not. A collateral
    # ``is_income_producing`` the hierarchy READS wins over this one. Basel 3.1
    # reads every linked property row (the first reported flag per level, a
    # ``contingent`` pledge included) and falls back to this one where all are
    # null (not on mixed residential + commercial security); on commercial
    # security, which reads each property (PS1/26 Art. 124E(6)), it falls back to
    # this one where any row is null and none True. CRR reads one row
    # per level (``loan`` / ``exposure`` pledges at the exposure's own level) and
    # uses this one only where no collateral file is supplied. No Boolean
    # default on purpose (P1.262): null means "not assessed", which is NOT the
    # same as False. Under Basel 3.1 the classifier resolves a null by PS1/26
    # Art. 124E — residential RE is dependent unless an exception in 124E(1)(a)-(e)
    # can apply, commercial RE is dependent unless 124E(6) is attested — and
    # raises RE007 / RE008; under CRR, which has no such default, null is read as
    # not dependent (``re_unassessed_material_dependence_is_dependent`` Feature).
    "has_income_cover": ColumnSpec(pl.Boolean, required=False),
    "qualification_assessment_date": ColumnSpec(pl.Date, required=False),
    "qualification_evidence_reference": ColumnSpec(pl.String, required=False),
    # The loan-row twin of the collateral ``is_qualifying_re`` (CRR Art. 125(2) /
    # 126(2) attestation; Basel 3.1 Art. 124A), for property data carried on the
    # loan. The CRR Art. 126 50% needs an explicit True (PRA Credit Risk Part rule
    # 4.1 / 4.1A). A linked collateral row's value wins over this one.
    "is_qualifying_re": ColumnSpec(pl.Boolean, required=False),
    # CRR Art. 6 / 11-18 (individual / consolidated / sub-consolidated levels of
    # application): non-null tags this exposure as an intragroup claim on the
    # named reporting entity (an ``entity_reference`` in REPORTING_ENTITY_SCHEMA).
    # The scope-resolver stage eliminates such rows on a consolidated /
    # sub-consolidated run and keeps them on an individual run. Null = external
    # counterparty — never fabricated (an absent tag means "not intragroup").
    "intragroup_entity_reference": ColumnSpec(pl.String, required=False),
    # CRR Art. 113(6) core-UK-group 0% RW carrier — see FACILITY_SCHEMA for full
    # notes. Default False; the scope resolver sets it on eligible individual-
    # basis intragroup rows and the SA final-RW override assigns the 0% value.
    "intragroup_zero_rw_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 148/150 IRB roll-out-plan flag — see FACILITY_SCHEMA for full
    # notes. Default False; surfaced only in COREP C 08.07 / OF 08.07 col 0040.
    "is_under_irb_rollout": ColumnSpec(pl.Boolean, default=False, required=False),
    # Note: CCF fields (risk_type, ccf_modelled, is_short_term_trade_lc) are NOT included
    # because CCF only applies to off-balance sheet items (undrawn commitments, contingents).
    # Drawn loans are already on-balance sheet, so EAD = drawn_amount + interest directly.
}

CONTINGENTS_SCHEMA: dict[str, ColumnSpec] = {
    "contingent_reference": ColumnSpec(pl.String),
    "product_type": ColumnSpec(pl.String, required=False),
    "book_code": ColumnSpec(pl.String, default="", required=False),
    "counterparty_reference": ColumnSpec(pl.String),
    "value_date": ColumnSpec(pl.Date, required=False),
    "maturity_date": ColumnSpec(pl.Date, required=False),
    # CRR Art. 111(1) / Annex I items 2(b),3(b): OC original maturity (years).
    # Mirrored from FACILITY_SCHEMA; see the FACILITY_SCHEMA notes for full detail.
    "original_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "currency": ColumnSpec(pl.String, required=False),
    # CRR Art. 114(4)/(7) via Art. 235(3): funding currency of this contingent
    # exposure. See LOAN_SCHEMA.funding_currency for the full null-PERMISSIVE
    # semantics (falls back to the denomination currency).
    "funding_currency": ColumnSpec(pl.String, required=False),
    "nominal_amount": ColumnSpec(
        pl.Float64, default=0.0, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN
    ),
    "lgd": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    "lgd_unsecured": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    "has_sufficient_collateral_data": ColumnSpec(pl.Boolean, default=False, required=False),
    "beel": ColumnSpec(pl.Float64, required=False, domain=_BEEL_DOMAIN),
    "seniority": ColumnSpec(pl.String, default="senior", required=False),
    "risk_type": ColumnSpec(pl.String, required=False),
    "underlying_risk_type": ColumnSpec(pl.String, required=False),
    # CRR Annex I / PS1/26 Table A1: normalised concrete OBS product key.
    # Mirrored from FACILITY_SCHEMA; when ``risk_type`` is null/empty the CCF
    # engine resolves the risk_type bucket from this product via the regime's
    # ``obs_product_to_risk_type`` pack map. Explicit ``risk_type`` always wins.
    "obs_product": ColumnSpec(pl.String, required=False),
    "ccf_modelled": ColumnSpec(pl.Float64, required=False, domain=_CCF_DOMAIN),
    "ead_modelled": ColumnSpec(pl.Float64, required=False),
    "is_short_term_trade_lc": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 166(8)(d) vs Art. 166(10): contingent rows are issued OBS items by
    # default (False -> Art. 166(10) fallback: 50% MR / 20% MLR / 100% FR / 0% LR).
    # Override to True for genuine commitment-style contingents (e.g., an
    # NIF / RUF booked as a contingent), in which case Art. 166(8)(d) -> 75% applies.
    "is_obs_commitment": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 111(1) Table A1 Row 4(b): UK residential mortgage
    # commitment flag, tri-state (null = derive). Mirrored from FACILITY_SCHEMA
    # for parity; see the FACILITY_SCHEMA notes for full detail. A contingent is
    # an issued item by default (``is_obs_commitment`` False) and is never
    # derived — set the flag (or ``is_obs_commitment``) for a mortgage offer
    # booked as a contingent.
    "is_uk_residential_mortgage_commitment": ColumnSpec(pl.Boolean, required=False),
    # PRA PS1/26 Art. 166A(5): revolving purchased-receivables undrawn purchase
    # commitment flag (IRB rows only). Mirrored from FACILITY_SCHEMA for parity;
    # see the FACILITY_SCHEMA notes for full detail.
    "is_purchased_receivable_commitment": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 178 row-level default flag. See FACILITY_SCHEMA for full notes.
    "is_defaulted": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 124(3) / Art. 124K: True when the financed property is
    # under construction — drives the ADC classification derivation in the
    # classifier (combined with a corporate / non-natural-person gate).
    "is_under_construction": ColumnSpec(pl.Boolean, default=False, required=False),
    # Material dependence on the property's cash flows. Mirrored from
    # LOAN_SCHEMA with the same null = "not assessed" meaning (no Boolean
    # default, P1.262); see the LOAN_SCHEMA notes.
    "has_income_cover": ColumnSpec(pl.Boolean, required=False),
    # Exposure-level decision under PRA Art. 153(5)(e)/(f), including all qualifying criteria.
    "slotting_stronger_treatment": ColumnSpec(pl.Boolean, default=False, required=False),
    "has_one_day_maturity_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_sft": ColumnSpec(pl.Boolean, default=False, required=False),
    "effective_maturity": ColumnSpec(pl.Float64, required=False, domain=_EFFECTIVE_MATURITY_DOMAIN),
    "bs_type": ColumnSpec(pl.String, default="OFB", required=False),
    "due_diligence_performed": ColumnSpec(pl.Boolean, default=False, required=False),
    "due_diligence_override_rw": ColumnSpec(pl.Float64, required=False, domain=_RISK_WEIGHT_DOMAIN),
    # PRA PS1/26 Art. 161(1)(e)/(f)/(g): purchased-receivables F-IRB LGD routing.
    # Null for non-purchased-receivables exposures (default). When set, takes
    # precedence over the seniority-based LGD selector:
    #   "senior"        -> Art. 161(1)(e) LGD = 40% (B3.1) / 45% (CRR)
    #   "subordinated"  -> Art. 161(1)(f) LGD = 100%
    #   "dilution_risk" -> Art. 161(1)(g) LGD = 100% (B3.1) / 75% (CRR)
    "purchased_receivables_subtype": ColumnSpec(pl.String, required=False),
    # CRR Art. 160(2) / PS1/26 Art. 160(2): the institution's expected-loss estimate
    # for a purchased corporate receivables pool it cannot produce a compliant PD
    # for. Expressed as a decimal RATE of the exposure value (0.0225 = 2.25%),
    # matching the IRB identity EL = PD x LGD — NOT a monetary amount. Read only
    # when ``purchased_receivables_subtype`` is set, and only for the "senior" /
    # "subordinated" subtypes:
    #   "senior"       -> Art. 160(2)(a) PD = el_estimate / supervisory LGD
    #   "subordinated" -> Art. 160(2)(b) PD = el_estimate
    # Null (the default) means "no estimate supplied": the exposure keeps whatever
    # PD it already has and, absent one, stays on the Standardised Approach. A zero
    # or negative value is treated the same way — it must never become PD 0%.
    "el_estimate": ColumnSpec(pl.Float64, required=False, domain=_EL_RATE_DOMAIN),
    # CRR Art. 160(6) first sentence / PS1/26 Art. 160(6): the institution's EL
    # estimate for DILUTION risk of a purchased corporate receivables pool, again a
    # decimal rate. Read only on the "dilution_risk" subtype, where PD = this value
    # directly (no LGD division). Deliberately separate from ``el_estimate``: the
    # default-risk and dilution-risk EL estimates are distinct regulatory inputs and
    # one must never stand in for the other.
    "el_dilution_estimate": ColumnSpec(pl.Float64, required=False, domain=_EL_RATE_DOMAIN),
    # CRR Art. 223(5) FCCM exposure volatility haircut (HE) inputs — see
    # LOAN_SCHEMA for full notes. Mirrored on contingents for symmetry with
    # the loans schema; populated only when the contingent exposure is itself
    # a debt security under an SFT.
    "exposure_collateral_type": ColumnSpec(pl.String, required=False),
    "exposure_security_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "exposure_security_residual_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    # CRR Art. 6 / 11-18 (individual / consolidated / sub-consolidated levels of
    # application): non-null tags this exposure as an intragroup claim on the
    # named reporting entity (an ``entity_reference`` in REPORTING_ENTITY_SCHEMA).
    # The scope-resolver stage eliminates such rows on a consolidated /
    # sub-consolidated run and keeps them on an individual run. Null = external
    # counterparty — never fabricated (an absent tag means "not intragroup").
    "intragroup_entity_reference": ColumnSpec(pl.String, required=False),
    # CRR Art. 113(6) core-UK-group 0% RW carrier — see FACILITY_SCHEMA for full
    # notes. Default False; the scope resolver sets it on eligible individual-
    # basis intragroup rows and the SA final-RW override assigns the 0% value.
    "intragroup_zero_rw_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 148/150 IRB roll-out-plan flag — see FACILITY_SCHEMA for full
    # notes. Default False; surfaced only in COREP C 08.07 / OF 08.07 col 0040.
    "is_under_irb_rollout": ColumnSpec(pl.Boolean, default=False, required=False),
}

COUNTERPARTY_SCHEMA: dict[str, ColumnSpec] = {
    "counterparty_reference": ColumnSpec(pl.String),
    "counterparty_name": ColumnSpec(pl.String, required=False),
    # entity_type: Single source of truth for exposure class determination.
    # Maps directly to SA and IRB exposure classes. Valid values:
    #   Central govt/central bank class:
    #     - "sovereign"           → SA: CENTRAL_GOVT_CENTRAL_BANK, IRB: CENTRAL_GOVT_CENTRAL_BANK
    #     - "central_bank"        → SA: CENTRAL_GOVT_CENTRAL_BANK, IRB: CENTRAL_GOVT_CENTRAL_BANK
    #   RGLA class (CRR Art. 115) - requires explicit IRB treatment:
    #     - "rgla_sovereign"      → SA: RGLA, IRB: CENTRAL_GOVT_CENTRAL_BANK (has taxing powers/govt guarantee)
    #     - "rgla_institution"    → SA: RGLA, IRB: INSTITUTION (no sovereign equivalence)
    #   PSE class (CRR Art. 116) - requires explicit IRB treatment:
    #     - "pse_sovereign"       → SA: PSE, IRB: CENTRAL_GOVT_CENTRAL_BANK (govt guaranteed)
    #     - "pse_institution"     → SA: PSE, IRB: INSTITUTION (commercial PSE)
    #   MDB/International org class (CRR Art. 117-118):
    #     - "mdb"                 → SA: MDB (0% RW), IRB: CENTRAL_GOVT_CENTRAL_BANK
    #     - "international_org"   → SA: MDB (0% RW), IRB: CENTRAL_GOVT_CENTRAL_BANK
    #   Institution class (CRR Art. 112(d)):
    #     - "institution"         → SA: INSTITUTION, IRB: INSTITUTION
    #     - "bank"                → SA: INSTITUTION, IRB: INSTITUTION
    #     - "ccp"                 → SA: INSTITUTION, IRB: INSTITUTION (CCP treatment Art. 300-311)
    #     - "financial_institution" → SA: INSTITUTION, IRB: INSTITUTION. CRR
    #       Art. 119(5); under Basel 3.1 only an "Article 119 institution" belongs in
    #       the class (PRA2026/19), so the run asks for the type to be checked (CLS021)
    #   Corporate class (CRR Art. 112(g)):
    #     - "corporate"           → SA: CORPORATE, IRB: CORPORATE
    #     - "company"             → SA: CORPORATE, IRB: CORPORATE
    #   Retail class (CRR Art. 112(h)):
    #     - "individual"          → SA: RETAIL_OTHER, IRB: RETAIL_OTHER
    #     - "retail"              → SA: RETAIL_OTHER, IRB: RETAIL_OTHER
    #   Specialised lending (CRR Art. 112(1)(g) / Art. 147(8)):
    #     - "specialised_lending" → SA: CORPORATE (sub-type), IRB: SPECIALISED_LENDING
    #   Other items class (CRR Art. 112(q), Art. 134):
    #     - "other_cash"              → SA: OTHER, 0% RW (Art. 134(3) 2nd sentence)
    #     - "other_gold"              → SA: OTHER, 0% RW (Art. 134(4)) — ONLY the
    #       share of gold bullion held in own vaults or on an allocated basis
    #       that is backed by bullion liabilities ("to the extent backed"; the
    #       IRB twin Art. 156(1)(a) states the same condition). The condition is
    #       read as binding both the own-vaults and the allocated limb.
    #     - "other_gold_unbacked"     → SA: OTHER, 100% RW — the rest of the
    #       holding, booked as a separate row against its own pseudo-
    #       counterparty. Arts. 114-134 provide no calculation for it, so it
    #       takes the Art. 113(5) 100% (IRB: Art. 156(1) 100%).
    #     - "other_items_in_collection" → SA: OTHER, 20% RW (Art. 134(3))
    #     - "other_tangible"          → SA: OTHER, 100% RW (Art. 134(1)/(2))
    #     - "other_residual_lease"    → SA: OTHER, 1/t × 100% RW (Art. 134(7))
    #   NOT REPRESENTABLE, and deliberately so — no entity_type expresses these,
    #   and no other field does either, so there is no data-quality error to
    #   raise (a guard here would fire on the wrong population). Recorded rather
    #   than left silent, because the omission is what made the gap invisible:
    #     - Art. 134(5) repo-style transactions (RW of the underlying asset)
    #     - Art. 134(6) SOLD nth-to-default basket protection. GUARANTEE_SCHEMA
    #       models protection RECEIVED only — no direction flag, no basket
    #       linkage, no n — and the CCR sold-index-CDS / CDO-tranche columns are
    #       different products the article does not govern. The IRB sibling
    #       (CRR/PS1/26 Art. 153(8)) and the classification limb (CRR Art.
    #       147(10) / PS1/26 Art. 147(9)) are equally unimplemented. Anti-
    #       conservative; implementing it needs a basket-membership table.
    #       Scope exclusion: docs/specifications/crr/sa-risk-weights.md.
    "entity_type": ColumnSpec(pl.String),
    "country_code": ColumnSpec(pl.String, required=False),
    "annual_revenue": ColumnSpec(pl.Float64, required=False),
    "total_assets": ColumnSpec(pl.Float64, required=False),
    "default_status": ColumnSpec(pl.Boolean, default=False, required=False),
    "sector_code": ColumnSpec(pl.String, required=False),
    "apply_fi_scalar": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_managed_as_retail": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_natural_person": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 124E(1)(b) / (2): the natural person's QUALIFYING properties —
    # residential properties, other than the person's primary residence, that
    # secure a residential RE exposure to the person, or to a property SPV the
    # person guarantees and takes the economic benefit from; across ALL lenders,
    # and each separate housing unit counted as a property (Art. 124E(4)). The
    # primary residence is never counted (P1.473: this used to read "including
    # the financed one"). Above the three-property limit the exposure routes to
    # the materially-dependent track (Art. 124G / 124J) unless its own security
    # is the single primary residence (collateral ``is_primary_residence``,
    # Art. 124E(1)(a)). Null = unknown: no re-route, and an unassessed
    # natural-person residential exposure stays not materially dependent with an
    # RE008 warning (P1.262 owner decision).
    "qualifying_property_count": ColumnSpec(
        pl.Int32, required=False, domain=_PROPERTY_COUNT_DOMAIN
    ),
    "is_social_housing": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_financial_sector_entity": ColumnSpec(pl.Boolean, default=False, required=False),
    "scra_grade": ColumnSpec(pl.String, required=False),
    "is_investment_grade": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_ccp_client_cleared": ColumnSpec(pl.Boolean, required=False),
    "borrower_income_currency": ColumnSpec(pl.String, required=False),
    "sovereign_cqs": ColumnSpec(pl.Int32, required=False, domain=_CQS_DOMAIN),
    "local_currency": ColumnSpec(pl.String, required=False),
    # Firm-resolved CQS (one value, no per-assessment rows), so the engine cannot
    # apply Art. 138 to it: it is taken as already compliant with Art. 138 —
    # under Basel 3.1 including the (1)(g) implicit-support limb, which the engine
    # applies only to RATINGS_SCHEMA rows (P1.259 scope decision).
    "institution_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    # CRR Art. 116(5): True where the Treasury has determined by regulations
    # that this counterparty's third-country jurisdiction "applies supervisory
    # and regulatory arrangements at least equivalent to those applied in the
    # United Kingdom". Gates the Art. 116(1)/(2)/(3) PSE treatments for
    # third-country PSEs; without it Art. 116(5) mandates a flat 100%
    # ("Otherwise the institutions shall apply a risk weight of 100 %").
    #
    # NULL MEANS NOT EQUIVALENT — deliberately NO default. Equivalence is an
    # affirmative Treasury determination, so the absence of an assertion cannot
    # manufacture one, and the article's own residual is the 100% weight. Only
    # an explicit True opens the Table 2 / Table 2A / short-term limbs.
    # UK counterparties never consult this flag (a UK PSE is not a
    # third-country PSE), so it may stay null for an entirely UK book.
    #
    # This is the PRUDENTIAL-SUPERVISION equivalence determination. It is NOT
    # the Art. 115(4) / 116(4) "treated as exposures to the central government"
    # concept, which is modelled by the rgla_sovereign / pse_sovereign
    # entity_type values.
    "is_equivalent_jurisdiction": ColumnSpec(pl.Boolean, required=False),
    # PRA PS1/26 Art. 138(1)(g) tail clause (Basel 3.1 only): True where the
    # counterparty is an institution "owned by or set up and sponsored by central
    # governments, regional governments or local authorities" — its assessments
    # may be used even where they incorporate implicit government support
    # (RATINGS_SCHEMA.rating_incorporates_government_support). An actual ownership
    # or sponsorship relationship, not a market expectation of support. Defaults
    # to False: the carve-out is affirmative, so its absence cannot manufacture it.
    "is_government_owned_or_sponsored": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 137(1)-(2) Table 9: nominated ECA's minimum export insurance
    # premium (MEIP) score 0-7 used as a direct sovereign risk-weight input
    # when no ECAI rating is available. Null when ECA path is not used.
    "eca_score": ColumnSpec(pl.Int8, required=False, domain=_ECA_SCORE_DOMAIN),
    # CRR Art. 227(3) / PRA PS1/26 Art. 227(3): True when the counterparty is
    # enumerated as a core market participant (sovereigns/CBs eligible for 0%
    # RW under Art. 114, supervised institutions and investment firms, certain
    # insurance undertakings, regulated CIUs subject to capital requirements,
    # regulated pension funds, recognised clearing organisations). Drives the
    # Art. 222(4) FCSM SFT carve-out: 0% RW (CMP) vs 10% RW (non-CMP).
    # Defaults to False (conservative — non-CMP treatment).
    "is_core_market_participant": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 272 Def (88) / PRA PS1/26 Art. 306: True when the counterparty
    # is a qualified central counterparty (QCCP). Drives the Art. 306(1) 2%
    # trade-exposure RW (and the Art. 307 4% client-cleared route). Defaults
    # to False so pre-existing fixtures route to the non-QCCP / SA fallback.
    # From 1 January 2027 the PRA definition (PRA2026/35) also counts a CCP inside
    # the transitional period that CRR Art. 497 used to give: set True for it.
    "is_qccp": ColumnSpec(pl.Boolean, default=False, required=False),
    # PS1/26 Art. 274(2) (Basel 3.1 only): SA-CCR supervisory-alpha discriminator.
    # "financial" (default) → alpha = 1.4; "non_financial" (EMIR Art. 2(9)),
    # "pension_scheme" (EMIR Art. 2(10)) and "pension_default_comp" → alpha = 1.0
    # carve-out under Basel 3.1. Ignored under CRR (alpha = 1.4 for every netting
    # set, CCR (CRR) Part Art. 274(2)). Read by engine/ccr/pipeline_adapter.py to compute the per-row
    # ``alpha_applied`` scalar. Defaults to "financial" so pre-existing CCR
    # fixtures (which never set this column) keep the standard alpha = 1.4.
    "counterparty_type": ColumnSpec(pl.String, default="financial", required=False),
}

# Property-currency amounts of other claims on the same property. The subject
# exposure and any own loans already in the collateral link pool are excluded.
PROPERTY_CHARGE_AMOUNTS = (
    "external_prior_charge_amount",
    "own_prior_charge_amount",
    "external_pari_passu_amount",
    "own_pari_passu_amount",
)

COLLATERAL_SCHEMA: dict[str, ColumnSpec] = {
    **{
        field: ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN)
        for field in PROPERTY_CHARGE_AMOUNTS
    },
    "collateral_reference": ColumnSpec(pl.String),
    "collateral_type": ColumnSpec(pl.String),
    "currency": ColumnSpec(pl.String, required=False),
    "maturity_date": ColumnSpec(pl.Date, required=False),
    "market_value": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "nominal_value": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "pledge_percentage": ColumnSpec(pl.Float64, required=False, domain=_PLEDGE_FRACTION_DOMAIN),
    "beneficiary_type": ColumnSpec(pl.String),
    "beneficiary_reference": ColumnSpec(pl.String),
    # Firm-resolved issuer CQS: like COUNTERPARTY_SCHEMA.institution_cqs it is
    # taken as already Art. 138-compliant (under Basel 3.1 including the (1)(g)
    # implicit-support limb for an institution issuer) — P1.259 scope decision.
    "issuer_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "issuer_type": ColumnSpec(pl.String, required=False),
    "residual_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "original_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "is_eligible_financial_collateral": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_eligible_irb_collateral": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 199(7) with Art. 211 / PRA PS1/26 Art. 199(7) with Art. 211 (P1.273):
    # an exposure arising from a leasing transaction "may be treated in the same
    # manner as loans collateralised by the type of property leased" when the Art.
    # 211 conditions are met. The leased asset is supplied as an ordinary non-
    # financial collateral row (collateral_type real_estate for property leases,
    # other_physical for equipment/vehicle/plant leases) pledged to the lease
    # exposure; this flag is the lessor's attestation that the lease-SPECIFIC Art.
    # 211 conditions hold: (b) robust lessor risk management of the asset's use,
    # location, age and planned duration; (c) the lessor's legal ownership and
    # timely enforcement rights; (d) the unamortised-amount vs market-value gap does
    # not overstate the CRM. Art. 211(a) — the Art. 208/210 eligibility of the
    # property type — is subsumed: attesting Art. 211 attests a SUPERSET, so
    # is_lease_collateral_attested=True is on its own a complete recognition route
    # through the FIRB Foundation Collateral Method (engine/crm/collateral.py),
    # independent of is_eligible_irb_collateral. No Boolean default on purpose: null
    # means "not a lease-collateralised row / no lease attestation supplied" and the
    # FCM gate resolves it to False (conservative — absence of the attestation must
    # not fabricate a lease CRM benefit), so existing non-lease collateral is
    # unaffected. Consulted only for non-financial collateral (leased assets are
    # physical property); financial-collateral rows ignore it.
    "is_lease_collateral_attested": ColumnSpec(pl.Boolean, required=False),
    # CRR / PS1-26 Art. 197(1)(h): a securitisation position is eligible financial
    # collateral only if it is NOT a resecuritisation AND its own risk weight is
    # <= 100%. These two fields drive that gate for issuer_type/collateral_type
    # "securitisation" (dedicated Art. 224 Table 1 supervisory-haircut column).
    #   is_resecuritisation: True => hard-ineligible (Art. 197(1)(h)). The default
    #     False means "NOT KNOWN to be a resecuritisation", not "confirmed plain
    #     securitisation" — RESIDUAL RISK: a genuine resecuritisation posted
    #     without this flag set is wrongly recognised. Unlike the RW/CQS gate
    #     (conservative on null), resecuritisation cannot be inferred from other
    #     fields, so the correct signal must be supplied by the data provider.
    #   securitisation_position_risk_weight: the position's own RW as a fraction
    #     (e.g. 0.20 = 20%). Null is CONSERVATIVE — the RW<=100% gate cannot be
    #     confirmed, so the position is treated as ineligible (absence of data
    #     must not fabricate eligibility). Only consulted for securitisation rows.
    "is_resecuritisation": ColumnSpec(pl.Boolean, default=False, required=False),
    "securitisation_position_risk_weight": ColumnSpec(
        pl.Float64, required=False, domain=_RISK_WEIGHT_DOMAIN
    ),
    # PRA PS1/26 Art. 191A(2)(d)-(f): two-layer protection look-through.
    # Optional reference to the counterparty that posted the collateral (e.g.
    # the guarantor for guarantee-anchored collateral). When the engine
    # honours an Art. 191A(2)(e)(i) "funded-only" election, the collateral is
    # re-anchored from the guarantee onto the original obligor exposure.
    "posted_by_counterparty_reference": ColumnSpec(pl.String, required=False),
    # CRR/PS1-26 Art. 200(a)/232(1) with Art. 212(1) (P1.239/P1.240): cash on
    # deposit with (or cash-assimilated instruments held by) a THIRD-PARTY
    # institution, pledged to the lender, is "other funded credit protection" —
    # treated as a GUARANTEE by the deposit-holding institution (its own SA risk
    # weight substitutes on the covered part), NOT as own-bank cash at a 0%
    # haircut. This optional reference identifies that holder institution; the
    # deposit row's issuer_type/issuer_cqs describe the holder (a cash deposit is
    # a claim on the institution holding it), so the holder's institution RW is
    # derived from issuer_cqs. NULL is PERMISSIVE = own-bank deposit → the
    # existing 0% cash treatment is preserved (the overwhelmingly common case, so
    # existing datasets are unaffected). Populated => third-party: the row is
    # excluded from every 0% cash-collateral value channel (SA E*, FIRB LGD*) and
    # instead drives the SA risk-weight substitution. FIRB substitution is a
    # deferred follow-up — under FIRB a third-party deposit currently gives NO
    # benefit (conservative) and raises CRM017.
    "held_by_counterparty_reference": ColumnSpec(pl.String, required=False),
    # CRR/PS1-26 Art. 207(2): a security issued by the obligor, or by a related
    # group entity, is not eligible collateral. This optional reference identifies the counterparty that
    # ISSUED the collateral security (distinct from posted_by_counterparty_reference,
    # which is who PROVIDED it). When it resolves to the obligor or a counterparty
    # sharing the obligor's ultimate parent, the CRM engine gives that exposure no
    # relief from it and raises CRM015. An item listed in ``collateral_links`` is
    # tested against each linked exposure (P1.501). Null is PERMISSIVE (issuer unknown / not an issued security,
    # e.g. cash on deposit) — the gate never fires, so existing data is unaffected.
    "issuer_counterparty_reference": ColumnSpec(pl.String, required=False),
    # CRR Art. 181 / CRE36 / Basel 3.1 Art. 169A: AIRB own LGD already reflects
    # the collateral effect, so collateral incorporated into the firm's internal
    # LGD model must not contribute CRM benefit to non-AIRB exposures of the
    # same counterparty (otherwise double-counted). When True, the row is
    # routed only to AIRB exposures whose modelled LGD is preserved.
    "is_airb_model_collateral": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 224 Table 4 / PRA PS1/26: distinguishes main-index equity (15%
    # haircut CRR / 20% Basel 3.1) from other listed equity (25% / 30%). No
    # Boolean default on purpose: null means "index membership unreported" and
    # the haircut engine (engine/crm/haircuts.py) resolves null -> other-listed
    # equity (the higher, CONSERVATIVE haircut) per P1.237/P1.271 — CRR/PS1-26
    # Art. 197(1)(f)/198(1)(a): only main-index equities earn the cheaper
    # all-methods treatment, so unknown membership must not fabricate it.
    "is_main_index": ColumnSpec(pl.Boolean, required=False),
    # CRR Art. 198(1)(a) / PRA PS1/26 Art. 198(1)(a): a non-main-index equity (or
    # convertible bond) is eligible financial collateral only if it is traded on a
    # recognised exchange, i.e. LISTED — and then only under the comprehensive
    # method this calculator uses by default. Main-index equities are eligible
    # under all methods regardless (Art. 197(1)(f)), so this flag is only consulted
    # for equity that is NOT attested main-index. No Boolean default on purpose:
    # null means "listing status unreported" and the haircut engine
    # (engine/crm/haircuts.py) resolves null -> not listed -> INELIGIBLE (the
    # conservative default; absence of data must not fabricate eligibility). Per
    # P1.271 — CRR/PS1-26 Art. 197(1)(f)/198(1)(a).
    "is_listed": ColumnSpec(pl.Boolean, required=False),
    # CRR Art. 218 / PRA PS1/26 Art. 218 (retained): a credit-linked note is
    # treated as cash collateral (0% haircut, full EAD/LGD* offset) only when it
    # is ISSUED BY THE LENDING INSTITUTION itself — the note's cash proceeds fund
    # the protection. A CLN issued by a THIRD PARTY is not within Art. 218: its
    # value is materially correlated with the reference entity (typically the
    # obligor — Art. 194(4) wrong-way risk), so it is not clean cash collateral.
    # This attestation gates the CLN→cash treatment. No Boolean default on
    # purpose: null means "own-issuance unattested" and the haircut engine
    # (engine/crm/haircuts.py) resolves null -> NOT own-issued -> ineligible
    # funded protection (value zeroed, is_eligible_financial_collateral cleared,
    # CRM019 raised) — absence of attestation must not fabricate cash treatment.
    # Only consulted for credit_linked_note collateral rows (P1.274).
    "is_own_issued_cln": ColumnSpec(pl.Boolean, required=False),
    "qualification_assessment_date": ColumnSpec(pl.Date, required=False),
    "qualification_evidence_reference": ColumnSpec(pl.String, required=False),
    "valuation_date": ColumnSpec(pl.Date, required=False),
    "valuation_type": ColumnSpec(pl.String, required=False),
    "property_type": ColumnSpec(pl.String, required=False),
    "property_ltv": ColumnSpec(pl.Float64, required=False, domain=_LTV_DOMAIN),
    # PS1/26 Art. 154(4A)(b) (P1.337): where the PROPERTY is — ISO 3166-1 alpha-2
    # ("GB"; "UK" is read as "GB"). The 10% IRB mortgage RWEA floor reaches "retail
    # exposures secured by UK residential immovable property", so the hierarchy
    # stage (``engine/hierarchy/property_location.py``) switches it off only where a
    # non-UK ``real_estate`` row is pledged to the exposure, its immediate parent
    # facility or its counterparty AND no possibly-residential property that is in
    # the UK or unlocated reaches the exposure by any CRM route (collateral_links,
    # any ancestor facility, any real-estate alias, loan-row property_type / ltv).
    # No default and no domain on purpose: null means "location not supplied" and
    # keeps the floor (an unknown location must not release capital); a malformed
    # value such as "GBR", or a code outside ISO_3166_1_ALPHA2_ASSIGNED (the
    # placeholders "ZZ" / "XX"), is likewise not evidence. The obligor's
    # ``country_code`` is NOT a proxy — the article locates the property.
    "property_country_code": ColumnSpec(pl.String, required=False),
    # Material dependence on the property's cash flows (True = the exposure's
    # repayment materially depends on them: CRR Art. 125(2)(b) / 126(2)(b) not
    # met; PS1/26 Art. 124G / 124I / 124J(1)). No Boolean default on purpose
    # (P1.262): null means "not assessed", and the loader must not turn it into
    # False. Basel 3.1 resolves a null by PS1/26 Art. 124E (dependent unless an
    # exception can apply; RE007 / RE008) and lets it defer to a flag reported at a
    # less specific level (not on mixed residential + commercial security, where
    # the most specific level's null stands, nor on commercial security, where a
    # null on any property row leaves the exposure unassessed beside a False —
    # Art. 124E(6) "each property", ``re_commercial_dependence_reads_each_property``);
    # CRR reads it as not dependent at its own level, exactly as the old default did
    # (``re_unassessed_income_flag_defers_to_other_sources``). Basel 3.1 also
    # reads a second row at the same level and a row pledged with
    # ``beneficiary_type = "contingent"``; CRR reads one row per level (a row
    # carrying ``property_ltv`` first) and no ``contingent`` pledge.
    "is_income_producing": ColumnSpec(pl.Boolean, required=False),
    "is_adc": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_presold": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 124E(1)(a): True where this real-estate collateral is ONE
    # housing unit (Art. 124E(4): "each separate housing unit shall count as an
    # individual property") that is the primary residence of the natural-person
    # obligor of the exposures it secures. The hierarchy grants limb (a) only to
    # an exposure whose real-estate security is exactly one linked property, of
    # ``property_type`` residential (a commercial property is Art. 124E(6)'s), and
    # that property carries True (``re_collateral_is_primary_residence``); the
    # classifier then spares it the Art. 124E(2) three-property re-route to
    # Art. 124G / Art. 124J(1). No Boolean default on purpose (P1.473): null means "not
    # attested" and never exempts. Read under Basel 3.1 only.
    "is_primary_residence": ColumnSpec(pl.Boolean, required=False),
    "is_qualifying_re": ColumnSpec(pl.Boolean, required=False),
    "prior_charge_ltv": ColumnSpec(pl.Float64, default=0.0, required=False, domain=_LTV_DOMAIN),
    # CRR Art. 126(2)(d): rental income / interest payments ratio (>= 1.5
    # required to qualify CRE for the 50% preferential RW). Optional; if
    # absent, CRE collateral is conservatively treated as failing the test
    # under CRR and the loan-splitter leaves the exposure in its original
    # corporate / retail class. Not used under Basel 3.1.
    "rental_to_interest_ratio": ColumnSpec(pl.Float64, required=False, domain=_RENTAL_COVER_DOMAIN),
    "liquidation_period_days": ColumnSpec(pl.Int32, required=False),
    # CRR Art. 226(1) / PRA PS1/26 Art. 226(1): non-daily mark-to-market or
    # non-daily-remargining adjustment. When N_R > 1 the supervisory haircut
    # is scaled by sqrt((N_R + T_m - 1) / T_m) where T_m is the liquidation
    # period in business days. Null is treated as daily revaluation (N_R=1)
    # with no scaling applied.
    "revaluation_frequency_days": ColumnSpec(pl.Int32, required=False),
    "qualifies_for_zero_haircut": ColumnSpec(pl.Boolean, default=False, required=False),
    "insurer_risk_weight": ColumnSpec(pl.Float64, required=False, domain=_RISK_WEIGHT_DOMAIN),
    "credit_event_reduction": ColumnSpec(pl.Float64, default=0.0, required=False),
}

# Optional M:N linkage of one collateral item to multiple beneficiaries.
#
# COLLATERAL_SCHEMA carries a single ``beneficiary_reference`` per row. When a
# physical pledge backs several facilities/loans, the firm supplies this side
# table instead: the collateral row defines the finite value once, and each
# link row names one beneficiary it may protect. The CRM stage then splits the
# finite value across the linked beneficiaries for the most beneficial RWA
# impact (engine/crm/link_allocation.py). Entirely additive — a corpus with no
# collateral_links table behaves exactly as the single-beneficiary path.
#
# Many-to-one with collateral: multiple rows share a ``collateral_reference``.
# Logical key = (collateral_reference, beneficiary_type, beneficiary_reference).
#
# References:
# - CRR Art. 193/194/207: CRM eligibility and recognition conditions
# - CRR Art. 230-231: substitution / sequential allocation of collateral
COLLATERAL_LINK_SCHEMA: dict[str, ColumnSpec] = {
    # FK to COLLATERAL_SCHEMA primary key. The finite value lives on that row.
    "collateral_reference": ColumnSpec(pl.String),
    # One of VALID_BENEFICIARY_TYPES. Direct types (exposure/loan/contingent)
    # resolve on exposure_reference; "facility"/"counterparty" resolve on the
    # pooled parent reference, mirroring the collateral cascade.
    "beneficiary_type": ColumnSpec(pl.String),
    "beneficiary_reference": ColumnSpec(pl.String),
    # Optional per-link sub-limit (e.g. a legal cap on how much of this item may
    # protect this beneficiary). Null = bounded only by the item's finite value.
    "max_pledge_amount": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    # Optional manual fill order (lower = filled first). Null = engine ranks by
    # pre-CRM RWA density (greedy most-beneficial allocation).
    "priority": ColumnSpec(pl.Int32, required=False),
}

GUARANTEE_SCHEMA: dict[str, ColumnSpec] = {
    "guarantee_reference": ColumnSpec(pl.String),
    "guarantee_type": ColumnSpec(pl.String, required=False),
    "guarantor": ColumnSpec(pl.String),
    "currency": ColumnSpec(pl.String, required=False),
    "maturity_date": ColumnSpec(pl.Date, required=False),
    "amount_covered": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "percentage_covered": ColumnSpec(pl.Float64, required=False, domain=_COVER_FRACTION_DOMAIN),
    "beneficiary_type": ColumnSpec(pl.String),
    "beneficiary_reference": ColumnSpec(pl.String),
    "protection_type": ColumnSpec(pl.String, default="guarantee", required=False),
    "includes_restructuring": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 237(2)(a): original maturity of unfunded credit protection.
    # A guarantee with original_maturity_years < 1.0 is ineligible. Null is
    # treated permissively (defaulted to >= 1y) — mirrors the collateral
    # original_maturity_years fallback in engine/crm/haircuts.py.
    "original_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    # CRR / PS1-26 Art. 213(1)(c)(i): unfunded credit protection eligibility.
    # A guarantee the protection provider can unilaterally CANCEL is ineligible
    # under both regimes; one the provider can unilaterally CHANGE "in a way that
    # would adversely impact the institution" is additionally ineligible under
    # Basel 3.1 only (the "or change" words are new in PS1/26, gated by the
    # ucp_unilateral_change_ineligible pack Feature). Both flags are
    # null-PERMISSIVE — a null means "no known defect => eligible", mirroring
    # the Art. 237(2)(a) original_maturity_years fallback above: no default is
    # declared, so apply_boolean_column_defaults leaves nulls untouched.
    "is_unilaterally_cancellable": ColumnSpec(pl.Boolean, required=False),
    "is_unilaterally_changeable": ColumnSpec(pl.Boolean, required=False),
    # PS1/26 Credit Risk: General Provisions (CRR) Part rule 4.11: the date the
    # protection was entered into. From 1 January 2027 to 30 June 2028 (both
    # days included) the "or change" words of Art. 213(1)(c)(i) / 183(1A)(b) are
    # omitted for protection entered into before 1 January 2027, so a pre-2027
    # changeable-only row stays eligible in that window. The opposite polarity
    # to the two flags above, deliberately: rule 4.11 relaxes the screen, so it
    # needs a stated fact — a null date is NOT grandfathered.
    "protection_inception_date": ColumnSpec(pl.Date, required=False),
    # Seniority of the guarantor's claim drives F-IRB supervisory LGD selection
    # in PSM (parameter substitution) — Art. 161(1)(a)/(aa)/(b). Allowed
    # values: "senior", "subordinated". Engine treats missing as "senior".
    "guarantor_seniority": ColumnSpec(pl.String, required=False),
    # PRA PS1/26 Art. 191A(2)(d)-(f): two-layer protection look-through.
    # Flags a guarantee whose obligation is itself collateralised by the
    # guarantor (e.g. cash pledged against the guarantee).  When True and
    # ``look_through_election`` is "funded_only", the engine suppresses
    # the guarantee row (no Art. 235 RWSM substitution) and re-anchors the
    # guarantor-posted collateral directly onto the original obligor exposure.
    "is_collateralised_by_guarantor": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 191A(2)(e)(i): election on how to recognise the
    # two-layer protection. Allowed values:
    #   "none"        — default; recognise the guarantee normally (no look-through).
    #   "funded_only" — recognise ONLY the funded collateral; suppress the
    #                   guarantee and re-anchor the collateral on the obligor.
    #   "both"        — out of scope for the current implementation; treated
    #                   as "none" with a CRM warning.
    "look_through_election": ColumnSpec(pl.String, default="none", required=False),
    # CRR Art. 234 / PS1/26 Art. 234(1): tranched protection. A guarantee that
    # protects a BAND of the loss distribution — ``attachment_amount`` (a) above
    # zero, or any ``detachment_amount`` (d) — transfers risk "in one or more
    # tranches", which Art. 234 sends to the securitisation framework, and Art.
    # 235(2) allows the risk-weight substitution only where the protected and
    # unprotected parts are of equal seniority. The engine does not run that
    # framework for such protection, so the row is NOT recognised (CRM027) and
    # the exposure keeps the obligor's own basis. Leave both null for a guarantee
    # of a pro-rata share of the exposure, or of all of it.
    "attachment_amount": ColumnSpec(pl.Float64, required=False),
    "detachment_amount": ColumnSpec(pl.Float64, required=False),
    # CRR Art. 6 / 11-18: non-null tags the guarantor as the named group
    # reporting entity (an ``entity_reference`` in REPORTING_ENTITY_SCHEMA).
    # Internal protection is not CRM at the consolidated / sub-consolidated
    # level, so the scope resolver drops such guarantee rows on those runs;
    # they are kept on an individual run. Null = external guarantor.
    "guarantor_entity_reference": ColumnSpec(pl.String, required=False),
}

PROVISION_SCHEMA: dict[str, ColumnSpec] = {
    "provision_reference": ColumnSpec(pl.String),
    "provision_type": ColumnSpec(pl.String, required=False),
    "ifrs9_stage": ColumnSpec(pl.Int8, required=False),
    "currency": ColumnSpec(pl.String, required=False),
    "amount": ColumnSpec(
        pl.Float64, default=0.0, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN
    ),
    "as_of_date": ColumnSpec(pl.Date, required=False),
    "beneficiary_type": ColumnSpec(pl.String),
    "beneficiary_reference": ColumnSpec(pl.String),
}

RATINGS_SCHEMA: dict[str, ColumnSpec] = {
    "rating_reference": ColumnSpec(pl.String),
    "counterparty_reference": ColumnSpec(pl.String),
    "rating_type": ColumnSpec(pl.String),
    "rating_agency": ColumnSpec(pl.String, required=False),
    "rating_value": ColumnSpec(pl.String, required=False),
    "cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "pd": ColumnSpec(pl.Float64, required=False, domain=_PD_DOMAIN),
    "rating_date": ColumnSpec(pl.Date, required=False),
    "is_solicited": ColumnSpec(pl.Boolean, default=True, required=False),
    "model_id": ColumnSpec(pl.String, required=False),
    # PRA PS1/26 Art. 120(2B) Table 4A / Art. 122(3) Table 6A: short-term ECAI
    # assessments are issue-specific (attached to a particular exposure, not the
    # counterparty as a whole). ``is_short_term=True`` flags this rating row as
    # such; ``scope_type`` / ``scope_id`` identify which exposure it attaches to.
    # When ``is_short_term=False`` the rating applies counterparty-wide (legacy
    # behaviour) and the two scope columns must be null.
    "is_short_term": ColumnSpec(pl.Boolean, default=False, required=False),
    "scope_type": ColumnSpec(pl.String, required=False),
    "scope_id": ColumnSpec(pl.String, required=False),
    # PRA PS1/26 Art. 139(2B): inferred / issuer-level (non-issue-specific) ECAI
    # assessments are disapplied for the SA specialised-lending routing under
    # Art. 122B(1). These provenance flags let the engine distinguish a directly
    # applicable issue-specific rating from one inferred from a related entity.
    # Defaults preserve legacy behaviour: existing ratings are treated as
    # directly applicable (issue-specific) and not inferred.
    "rating_is_issue_specific": ColumnSpec(pl.Boolean, default=True, required=False),
    "rating_is_inferred": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 138(1)(g) (Basel 3.1 only): True where the assessment
    # incorporates assumptions of implicit government support (e.g. an agency's
    # support-uplifted long-term rating rather than its stand-alone one). Such an
    # assessment is not used for an exposure to an institution unless the
    # institution is government-owned or sponsored
    # (COUNTERPARTY_SCHEMA.is_government_owned_or_sponsored). External (ECAI)
    # assessments only (rating_type "external"): Art. 138 governs ECAI credit
    # assessments, so a flag on an internal rating row is ignored and that row's
    # PD / model_id stay in use. Per assessment,
    # because the answer differs by agency methodology. A flagged row is removed
    # BEFORE the per-agency "most recent" reduction, so the agency's latest
    # unflagged assessment is used: do not carry superseded assessments, or a
    # stale unflagged one is revived. NO default on purpose:
    # null means "no ECAI methodology review recorded" and is NOT treated as
    # True — the assessment stays usable — so the tri-state survives for the
    # Art. 139(6) "clean issue-specific assessment" test (P1.259b).
    "rating_incorporates_government_support": ColumnSpec(pl.Boolean, required=False),
    # Firm-supplied internal rating grade (COREP Annex II, C 08.02 obligor grade
    # scale). Free-text firm master-scale label; no COLUMN_VALUE_CONSTRAINTS entry.
    "internal_rating_grade": ColumnSpec(pl.String, required=False),
}

# Specialised Lending exposures - slotting approach (CRE33.1-8, PS1/26 Ch.5)
# These are corporate exposures with specific risk characteristics requiring separate treatment
SPECIALISED_LENDING_SCHEMA: dict[str, ColumnSpec] = {
    "counterparty_reference": ColumnSpec(pl.String),
    "sl_type": ColumnSpec(pl.String),
    "project_phase": ColumnSpec(pl.String, required=False),
    "slotting_category": ColumnSpec(pl.String, required=False),
    "is_hvcre": ColumnSpec(pl.Boolean, default=False, required=False),
    # Supervisory risk weights by category (CRE33.5):
    # strong: 70% (50% if <2.5yr), good: 90% (70% if <2.5yr),
    # satisfactory: 115%, weak: 250%, default: 0%
}

# Equity exposures - must use SA under Basel 3.1 (CRE20.58-62, CRR Art 133)
# IRB approaches for equity withdrawn under PRA PS1/26
EQUITY_EXPOSURE_SCHEMA: dict[str, ColumnSpec] = {
    "exposure_reference": ColumnSpec(pl.String),
    "counterparty_reference": ColumnSpec(pl.String),
    "equity_type": ColumnSpec(pl.String, default="other", required=False),
    "currency": ColumnSpec(pl.String, required=False),
    "carrying_value": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "fair_value": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "is_speculative": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_exchange_traded": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_government_supported": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_significant_investment": ColumnSpec(pl.Boolean, default=False, required=False),
    "ciu_approach": ColumnSpec(pl.String, required=False),
    "ciu_mandate_rw": ColumnSpec(pl.Float64, required=False, domain=_RISK_WEIGHT_DOMAIN),
    "ciu_third_party_calc": ColumnSpec(pl.Boolean, default=False, required=False),
    # Art. 132(4) final sub-paragraph: "By way of derogation ... where the
    # institution has unrestricted access to the detailed calculations carried
    # out by the third party, the factor of 1.2 shall not apply." An affirmative
    # carve-out, so absence cannot manufacture one -- default False keeps the
    # 1.2x uplift, which is the conservative reading.
    "ciu_unrestricted_access": ColumnSpec(pl.Boolean, default=False, required=False),
    "fund_reference": ColumnSpec(pl.String, required=False),
    "fund_nav": ColumnSpec(pl.Float64, required=False),
    # Number of years the underlying business has existed.
    # Used by the Basel 3.1 higher-risk test (PRA PS1/26 Glossary p.5,
    # Art. 133(4)): an unlisted leg with business_age_years < 5.0 routes to
    # 400% (unlisted PE also when null, treated conservatively); >= 5.0 routes
    # to standard 250% even when flagged is_speculative.
    "business_age_years": ColumnSpec(pl.Float64, required=False, domain=_BUSINESS_AGE_DOMAIN),
    # CRR Art. 155(3): True -> institution has sufficient Art. 178 default-
    # definition data, so the 1.5x PD/LGD scaling does NOT apply. False/null ->
    # the 1.5x scaling applies. Skipping the scaling is the preferential
    # treatment and requires affirmative attestation, so unknown -> False
    # (apply the 1.5x — conservative). Recorded FIX decision 2026-06-12:
    # the previous default=True made the code contradict this very comment.
    "has_default_definition_info": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 155(2) non-trading-book short-position netting inputs.
    # position_value: signed market value (+long / -short). When absent the
    #   equity calculator falls back to the fair_value/carrying_value/ead chain
    #   (every position stands alone on its absolute value).
    # issuer_reference: netting key — same string means the same individual
    #   stock (Art. 155(2) permits netting only within one issuer). Null -> no
    #   netting for that row.
    # is_explicitly_hedged: True -> the offsetting short is an explicit hedge
    #   covering at least one year, so it may net the matching long. Default
    #   False -> the short is treated as a standalone long on its absolute value.
    "position_value": ColumnSpec(pl.Float64, required=False),
    "issuer_reference": ColumnSpec(pl.String, required=False),
    "is_explicitly_hedged": ColumnSpec(pl.Boolean, default=False, required=False),
    # Risk weight: 100% (listed), 250% (unlisted), 400% (speculative)
    # Booking-unit code, joined to BOOK_ENTITY_MAPPING_SCHEMA by the scope
    # resolver to attribute the row to a reporting entity (CRR Art. 6 / 11-18).
    # Mirrors the facility/loan/contingent book_code (default "", nullable).
    "book_code": ColumnSpec(pl.String, default="", required=False),
    # CRR Art. 6 / 11-18: non-null tags this equity holding as an intragroup
    # claim on the named reporting entity (an ``entity_reference`` in
    # REPORTING_ENTITY_SCHEMA). The scope resolver eliminates such rows on a
    # consolidated / sub-consolidated run and keeps them on an individual run.
    # Null = external counterparty (never fabricated).
    "intragroup_entity_reference": ColumnSpec(pl.String, required=False),
}

# CIU fund holdings for look-through approach (Art. 132)
CIU_HOLDINGS_SCHEMA: dict[str, ColumnSpec] = {
    "fund_reference": ColumnSpec(pl.String),
    "holding_reference": ColumnSpec(pl.String),
    "exposure_class": ColumnSpec(pl.String),
    "cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "holding_value": ColumnSpec(pl.Float64, required=False),
}


# =============================================================================
# FX RATES SCHEMA
# =============================================================================

FX_RATES_SCHEMA: dict[str, ColumnSpec] = {
    "currency_from": ColumnSpec(pl.String),
    "currency_to": ColumnSpec(pl.String),
    "rate": ColumnSpec(pl.Float64, domain=_FX_RATE_DOMAIN),
}


# =============================================================================
# MAPPING SCHEMAS
# =============================================================================

FACILITY_MAPPING_SCHEMA: dict[str, ColumnSpec] = {
    "parent_facility_reference": ColumnSpec(pl.String),
    "child_reference": ColumnSpec(pl.String),
    "child_type": ColumnSpec(pl.String, required=False),
}

ORG_MAPPING_SCHEMA: dict[str, ColumnSpec] = {
    "parent_counterparty_reference": ColumnSpec(pl.String),
    "child_counterparty_reference": ColumnSpec(pl.String),
}

LENDING_MAPPING_SCHEMA: dict[str, ColumnSpec] = {
    "parent_counterparty_reference": ColumnSpec(pl.String),
    "child_counterparty_reference": ColumnSpec(pl.String),
}

# =============================================================================
# MULTI-ENTITY REPORTING SCHEMAS (CRR Art. 6 / 11-18 levels of application)
# =============================================================================
# Two OPTIONAL registries enabling per-scope regulatory submissions (group
# consolidated, sub-consolidated, solo/individual) from one institution. The
# scope-resolver stage reads them to resolve a reporting entity's membership
# subtree and to attribute booking books to entities. Absent → the pipeline
# runs unscoped exactly as today (no scope filtering, no behaviour change).
# See docs/plans/multi-entity-reporting.md.

# Reporting-hierarchy registry: one row per legal / reporting entity, linked
# into a single-rooted tree by ``parent_entity_reference``. Keyed by the unique
# ``entity_reference`` that intragroup_entity_reference / guarantor_entity_reference
# / BOOK_ENTITY_MAPPING_SCHEMA point at.
REPORTING_ENTITY_SCHEMA: dict[str, ColumnSpec] = {
    "entity_reference": ColumnSpec(pl.String),
    "entity_name": ColumnSpec(pl.String, required=False),
    # Legal Entity Identifier (ISO 17442); surfaces on filing metadata / display.
    "lei": ColumnSpec(pl.String, required=False),
    # Parent link forming the consolidation tree; null = group apex (the single
    # root). The scope resolver derives an entity's subtree from these links.
    "parent_entity_reference": ColumnSpec(pl.String, required=False),
    # Entity classification; values mirror the InstitutionType enum
    # (domain/enums.py) and drive output-floor applicability per scope.
    "institution_type": ColumnSpec(pl.String, required=False),
    # CRR Art. 113(6) core-UK-group permission perimeter. On an individual-basis
    # run the scope resolver assigns the 0% intragroup risk weight when both the
    # reporting entity and the tagged intragroup entity carry core_uk_group=True
    # (see engine/scope/resolver.py). Conservative default False (outside
    # the permission perimeter).
    "core_uk_group": ColumnSpec(pl.Boolean, default=False, required=False),
}

# Booking-book → reporting-entity map: attributes each booking book to the
# entity that owns it, so exposure rows carrying a ``book_code`` can be filtered
# to a reporting scope's membership set. Both columns required.
BOOK_ENTITY_MAPPING_SCHEMA: dict[str, ColumnSpec] = {
    "book_code": ColumnSpec(pl.String),
    "reporting_entity_reference": ColumnSpec(pl.String),
}


# =============================================================================
# COLUMN VALUE CONSTRAINTS
# =============================================================================
# MODEL PERMISSIONS SCHEMA
# =============================================================================

MODEL_PERMISSIONS_SCHEMA: dict[str, ColumnSpec] = {
    "model_id": ColumnSpec(pl.String),
    "exposure_class": ColumnSpec(pl.String),
    "approach": ColumnSpec(pl.String),
    # country_codes / excluded_book_codes absent → null (all geographies / no exclusions)
    "country_codes": ColumnSpec(pl.String, required=False),
    "excluded_book_codes": ColumnSpec(pl.String, required=False),
    # ppu_reason absent → null. Identifies the legal basis for an SA-routed
    # (approach="standardised") permission: an Art. 150(1) permanent partial use
    # condition, or Art. 148 sequential IRB roll-out. Provenance-only — drives
    # COREP C 07.00 / OF 07.00 Section 1 rows 0050/0060, C 08.07 / OF 08.07 cols
    # 0030/0040 and OF 08.07 cols 0070-0140 (PpuReason enum).
    "ppu_reason": ColumnSpec(pl.String, required=False),
}


# =============================================================================
# SECURITISATION ALLOCATIONS SCHEMA
# =============================================================================
# User-supplied flag mapping originated exposures to securitisation pools.
# Phase 1 scope: flag + exclude from standard credit-risk RWA totals. The
# securitisation RWA framework itself (SEC-SA, SEC-IRBA, SEC-ERBA — CRR
# Art. 259-264 / PS1/26 Art. 261-264) is out of scope.
#
# Many-to-one with exposures: a single exposure_reference may have multiple
# rows when the exposure is split across more than one pool. The sum of
# allocation_pct values for the same exposure must satisfy
# ``sum(pct) <= 1.0``; the residual (1 - sum) flows on-balance-sheet.
#
# References:
# - CRR Art. 109: gateway to securitisation framework
# - CRR Art. 244-246: significant risk transfer (originator's right to exclude)
# - PRA PS1/26 Art. 147A(1)(j): securitisation positions restricted from IRB
SECURITISATION_ALLOCATION_SCHEMA: dict[str, ColumnSpec] = {
    # Native key on the source table (loan_reference / contingent_reference /
    # facility_reference). Discriminated by ``exposure_type``.
    "exposure_reference": ColumnSpec(pl.String),
    # One of {"loan", "contingent", "facility"}. Validated by
    # COLUMN_VALUE_CONSTRAINTS["securitisation_allocations"]["exposure_type"].
    "exposure_type": ColumnSpec(pl.String),
    # Free-text pool / SPV identifier. No enum — pool universes are firm-
    # specific and may include synthetic / traditional pools of varying types.
    "pool_reference": ColumnSpec(pl.String),
    # Fraction of the exposure transferred to this pool. Each row must be in
    # ``(0, 1]``; per-exposure sums must be in ``[0, 1]``.
    "allocation_pct": ColumnSpec(pl.Float64, domain=_ALLOCATION_FRACTION_DOMAIN),
    # Transaction form determines the applicable legal recognition article.
    "transfer_type": ColumnSpec(pl.String, default="traditional", required=False),
    # Originator attests to the effective recognition route and its retained inventory.
    "significant_risk_transfer": ColumnSpec(pl.Boolean, required=False),
    "all_retained_1250_or_deducted": ColumnSpec(pl.Boolean, required=False),
    "no_retained_positions": ColumnSpec(pl.Boolean, required=False),
    "effective_date": ColumnSpec(pl.Date, required=False),
}


# =============================================================================
# Dated external inventory of retained positions in originated securitisations.
# RWEA and deductions are already assessed in the calculation reporting currency.
SECURITISATION_POSITION_SCHEMA: dict[str, ColumnSpec] = {
    "pool_reference": ColumnSpec(pl.String),
    "position_reference": ColumnSpec(pl.String),
    "reporting_date": ColumnSpec(pl.Date),
    "inventory_complete": ColumnSpec(pl.Boolean),
    "treatment": ColumnSpec(pl.String),
    "exposure_value": ColumnSpec(pl.Float64, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "own_rwea": ColumnSpec(pl.Float64, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "standardised_rwea": ColumnSpec(pl.Float64, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "cet1_deduction": ColumnSpec(pl.Float64, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
}


# COUNTERPARTY CREDIT RISK (CCR) INPUT SCHEMAS — P8.5
# =============================================================================
# Four parquet-backed input tables consumed by the SA-CCR pipeline (P8.20+).
# Held under ``RawDataBundle.ccr`` as a ``RawCCRBundle`` composite; entirely
# optional at the firm level — firms without derivative or SFT books leave
# ``RawDataBundle.ccr = None`` and the CCR stage no-ops.
#
# References:
# - CRR Art. 271 (CCR scope — derivatives, repos, SFTs, long-settlement)
# - CRR Art. 272(4) (netting set), 272(7) (margin agreement), 272(9) (MPOR)
# - CRR Art. 275(1)-(2) (replacement cost — V, C)
# - CRR Art. 285(2)(b) (10 business-day MPOR minimum)
# - CRR Art. 295-297 (contractual netting recognition)

#: Trade-level input for SA-CCR (OTC derivatives / long-settlement trades).
#: One row per derivative trade. Consumed by the ``ccr_sa_ccr`` derivative
#: stage. SFTs are NOT carried here since the SFT/FCCM separation — securities
#: financing transactions have their own lean ``SFT_TRADE_SCHEMA`` input
#: (``RawDataBundle.sft``), priced by the peer ``sft_fccm`` FCCM stage
#: (CRR Art. 271(2), Art. 220-223).
TRADE_SCHEMA: dict[str, ColumnSpec] = {
    # Required (8) — primary key + core economic terms.
    "trade_id": ColumnSpec(pl.String),
    "netting_set_id": ColumnSpec(pl.String),
    # CRR Art. 277(1) risk category — one of VALID_SA_CCR_ASSET_CLASSES:
    # "interest_rate" | "fx" | "credit" | "equity" | "commodity" | "other".
    # Case-insensitive. A missing or unrecognised value is priced in the
    # Art. 277(1)(f) other-risks category and reported as CCR021 (review CC-06).
    # Inflation trades are "interest_rate" (Art. 277(4)(a)) with is_inflation.
    "asset_class": ColumnSpec(pl.String),
    # "derivative" — REQUIRED on every CCR (derivative) trade row. The "sft"
    # value remains valid in VALID_TRANSACTION_TYPES (the guard detects it), but
    # SFT rows belong in SFT_TRADE_SCHEMA / RawDataBundle.sft, not here — a "sft"
    # row reaching this frame is flagged CCR020 and excluded from the Art. 274
    # chain. See partition_out_sft_rows (engine/ccr/pipeline_adapter.py).
    "transaction_type": ColumnSpec(pl.String),
    "notional": ColumnSpec(pl.Float64),
    "currency": ColumnSpec(pl.String),
    "maturity_date": ColumnSpec(pl.Date),
    "start_date": ColumnSpec(pl.Date),
    # Optional with defaults (3).
    # CRR Art. 279a(1) supervisory delta — defaults to 1.0 for non-option
    # directional trades. Options carry a separate computed delta.
    "delta": ColumnSpec(pl.Float64, default=1.0, required=False),
    "is_long": ColumnSpec(pl.Boolean, default=True, required=False),
    # CRR Art. 275 replacement cost: V (current market value). Defaulted to
    # 0.0 (at-par trade) — conservative for typical IRS / vanilla derivatives.
    "mtm_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    # Optional with default (4th) — long-settlement flag.
    "is_long_settlement": ColumnSpec(pl.Boolean, default=False, required=False),
    # Optional nullable (3) — schema-present for richer trade types added later.
    "underlying_reference": ColumnSpec(pl.String, required=False),
    "option_strike": ColumnSpec(pl.Float64, required=False),
    # Optional nullable (4) — option/CDO supervisory delta inputs (CRR Art. 279a(2)/(3)).
    # option_type: "call" | "put" — null for non-option trades.
    # option_underlying_price: current price of the underlying (P in Black-Scholes Φ(d1)).
    # cdo_attachment: attachment point A of a CDO tranche (0 ≤ A < D ≤ 1); null if not CDO.
    # cdo_detachment: detachment point D of a CDO tranche (0 ≤ A < D ≤ 1); null if not CDO.
    "option_type": ColumnSpec(pl.String, required=False),
    "option_underlying_price": ColumnSpec(pl.Float64, required=False),
    "cdo_attachment": ColumnSpec(pl.Float64, required=False, domain=_CDO_TRANCHE_POINT_DOMAIN),
    "cdo_detachment": ColumnSpec(pl.Float64, required=False, domain=_CDO_TRANCHE_POINT_DOMAIN),
    "payment_leg_index_id": ColumnSpec(pl.String, required=False),
    # CRR Art. 307: True when the trade is client-cleared through a clearing
    # member to a QCCP — routes the trade exposure to the 4% RW branch (vs.
    # the 2% proprietary branch in Art. 306(1)). Trade-level (not CP-level)
    # because Art. 307 keys on the trade's clearing relationship. Defaults to
    # False so pre-existing fixtures route to the proprietary/non-QCCP branch.
    "is_client_cleared": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 291(1)(b)/(4)-(5): specific wrong-way risk flag. When True,
    # ``engine/ccr/wwr.py::apply_wwr_gate`` breaks the trade out into its own
    # single-trade synthetic netting set (id ``<original>__wwr__<trade_id>``)
    # and assigns ``wwr_lgd_override = 1.0`` to that synthetic NS.
    "is_specific_wwr": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 279b(1)(b): FX-derivative second-leg notional and ISO-4217
    # currency, expected on every two-leg FX trade. The FX adjusted-notional
    # branch converts both legs to ``CalculationConfig.base_currency`` at spot
    # and applies the one-leg-is-base (ii) / max(both-foreign) (iii) rule. A
    # null ``notional_leg2`` prices the trade on ``notional`` (at spot): read as
    # one payment leg (i) when ``currency_leg2`` is null too (its own hedging
    # set; reported CCR036 WARNING); (ii)'s complete value when the stated
    # ``currency_leg2`` is the reporting currency (netted in its pair, nothing
    # reported); otherwise an estimate, its own hedging set (CCR037 ERROR).
    # A leg with no rate enters unconverted, the larger leg is taken and the
    # trade is its own hedging set (reported CCR026; P1.406). Null for non-FX
    # trades (interest_rate uses the single ``notional`` / ``currency`` pair).
    "notional_leg2": ColumnSpec(pl.Float64, required=False),
    "currency_leg2": ColumnSpec(pl.String, required=False),
    # P8.33 — equity / credit / commodity asset-class hedging-set columns.
    # All nullable: only populated for the relevant asset_class; null for
    # interest_rate / fx rows. Consumed downstream by P8.34-P8.37 (per-asset-class
    # add-on calculators) — see ``data/tables/sa_ccr_factors.py`` for the
    # supervisory factor / correlation lookups keyed by these columns.
    #
    # CRR Art. 279b(1)(c) / CRE52.45: equity & commodity adjusted notional is
    # ``d = market_price × number_of_units`` (current spot price times share or
    # unit count) rather than the IR / FX notional convention. A trade with
    # either left null is read as contractually expressed as a notional amount
    # and priced on ``|notional|`` (the article's second limb; reported CCR035),
    # or — with a 0 / null notional too — priced at zero (reported CCR038 ERROR).
    "market_price": ColumnSpec(pl.Float64, required=False),
    "number_of_units": ColumnSpec(pl.Float64, required=False),
    # CRR Art. 277(2)(c)-(d) / CRE52.60: credit & equity hedging sets are
    # partitioned by issuer reference (single-name LEI) or index ticker. Used
    # by the per-entity correlation step (Art. 280a / 280b).
    "reference_entity": ColumnSpec(pl.String, required=False),
    # CRR Art. 277(3)(b) / CRE52.67: commodity hedging sets are partitioned
    # into 5 fixed buckets — ELECTRICITY / OIL_GAS / METALS / AGRICULTURAL /
    # OTHER. UPPER-CASE to match ``SA_CCR_SUPERVISORY_FACTORS_COMMODITY``
    # keys in ``data/tables/sa_ccr_factors.py``. See COLUMN_VALUE_CONSTRAINTS.
    "commodity_type": ColumnSpec(pl.String, required=False),
    # CRR Art. 280c / CRE52.68: the individual commodity reference within a
    # bucket (e.g. a specific power product or delivery hub). Trades that share
    # a ``commodity_reference`` are fully netted into one effective notional
    # ``D_k`` BEFORE the within-bucket ρ=0.40 aggregation — mirroring how
    # ``reference_entity`` partitions the credit / equity add-ons. Free-text
    # (no COLUMN_VALUE_CONSTRAINTS entry). Nullable: when null the commodity
    # add-on falls back to per-trade (``trade_id``) granularity, preserving the
    # pre-existing behaviour for inputs that do not populate the column.
    "commodity_reference": ColumnSpec(pl.String, required=False),
    # CRR Art. 280a / 280b / CRE52.61: discriminator for single-name vs index
    # in credit / equity asset classes. Default None (not False) — null means
    # "not applicable" (IR / FX / commodity rows); False would be a load-bearing
    # "single-name" claim for credit / equity rows.
    "is_index": ColumnSpec(pl.Boolean, required=False),
    # CRR Art. 280 Table 2: credit-quality discriminator for the credit asset
    # class supervisory factor lookup. Valid values {"IG", "HY", "NON_RATED"};
    # null for non-credit rows (IR / FX / equity / commodity). Keyed by
    # COLUMN_VALUE_CONSTRAINTS["ccr.trades"]["credit_quality"] for input validation.
    "credit_quality": ColumnSpec(pl.String, required=False),
    # Execution date, distinct from the economic start of a forward-starting trade.
    "trade_date": ColumnSpec(pl.Date, required=False),
    # PRA CCR Art. 274(2A): firm attests pre-2027 execution and that the
    # counterparty meets CVA Risk 7.1(1)(a)/(b). When still elected, the
    # phased charge uses opening_alpha_add_on on the regulatory netting set.
    "is_legacy_cva_exempt": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 277(4)(a) / Art. 277a(1) second sub-paragraph (unchanged by PS1/26):
    # an interest-rate trade whose primary risk driver is an inflation variable is
    # mapped to the interest-rate category but "shall be assigned to separate
    # hedging sets, other than the hedging sets established for transactions ...
    # that do not have an inflation variable as the primary risk driver" — one
    # per currency. Default False (a nominal-rate trade); null reads as False.
    # Read by engine/ccr/pfe.py::_compute_addon_ir (review CC-04).
    "is_inflation": ColumnSpec(pl.Boolean, default=False, required=False),
    # IRB effective-maturity (Art. 162) input flags (3) — CCR/SFT IRB
    # effective-maturity fix Phase 2. SA-CCR derivatives are IN SCOPE for the
    # carrier (an internally-rated CP routes the synthetic CCR_DERIVATIVE row to
    # FIRB/AIRB and hits the Art. 162 chain). Mirror of the SFT_TRADE_SCHEMA
    # flags — CARRY-ONLY this phase; the producer (engine/ccr/pipeline_adapter.py)
    # reads them in Phase 3 alongside the NS-grain margining cascade
    # (_attach_mpor_cascade_inputs, which sources is_margined /
    # remargining_frequency_days from NETTING_SET_SCHEMA / MARGIN_AGREEMENT_SCHEMA,
    # not from this trade schema). All three are Boolean (no
    # COLUMN_VALUE_CONSTRAINTS entry needed) and default conservatively to False:
    # an absent flag NEVER unlocks a sub-1y floor, so a derivative omitting them
    # falls to the Art. 162(2)(f) / 162(2A)(f) 1-year catch-all.
    #
    # under_master_netting_agreement: Art. 162(2) MNA precondition for any sub-1y
    # floor. (CRR Art. 162(2); PS1/26 Art. 162(2A).)
    "under_master_netting_agreement": ColumnSpec(pl.Boolean, default=False, required=False),
    # qualifies_one_day_maturity_floor: all three Art. 162(3) conditions
    # conjunctively (daily re-margin AND revaluation AND prompt-liquidation docs).
    # (CRR Art. 162(3); PS1/26 Art. 162(3).)
    "qualifies_one_day_maturity_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    # qualifies_mna_intermediate_floor: B31 Art. 162(2A)(c)/(d) "daily re-margin
    # OR revaluation AND prompt-liquidation" documentation condition gating the
    # 5BD/10BD intermediate floors UNDER B31 ONLY (unused under CRR, where the
    # 5BD/10BD apply on MNA alone). (PS1/26 Art. 162(2A)(c)/(d).)
    "qualifies_mna_intermediate_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    # Own-estimate LGD carrier for A-IRB routing of the synthetic SA-CCR
    # derivative row (P1.215, mirrors ``ccr_effective_maturity`` / the SFT
    # sibling on SFT_TRADE_SCHEMA). Null (the common case) => no modelled LGD =>
    # the row routes to SA / FIRB, bit-identical to today.
    # (CRR Art. 143 / Art. 169-171: own-estimate LGD under A-IRB.)
    "ccr_modelled_lgd": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
}

#: Netting-set-level input for SA-CCR. One row per netting set keyed by
#: ``netting_set_id``. Carries legal-enforceability flag (Art. 295) and the
#: denormalised margin parameters consumed by the margined Replacement Cost
#: formula (P8.11) — null in the unmargined CCR-A1 case.
NETTING_SET_SCHEMA: dict[str, ColumnSpec] = {
    # Required (2).
    # PRA CCR Part 1.2: frozen reporting-currency difference EAD(1.4) − EAD(1)
    # on 1 January 2027 for the eligible legacy population of this regulatory set.
    "opening_alpha_add_on": ColumnSpec(
        pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN
    ),
    # First day on which the firm no longer uses the relevant CVA 7.1 transition.
    "cva_transition_cessation_date": ColumnSpec(pl.Date, required=False),
    # PRA CVA Risk Part 4.3: M_NS for this regulatory netting set.
    "cva_effective_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "netting_set_id": ColumnSpec(pl.String),
    "counterparty_reference": ColumnSpec(pl.String),
    # Optional with defaults (2).
    # CRR Art. 295: a netting set is only recognised for capital relief if
    # the bank can demonstrate legal enforceability in each relevant
    # jurisdiction. Conservative default: False (no netting benefit until
    # legality confirmed).
    "is_legally_enforceable": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_margined": ColumnSpec(pl.Boolean, default=False, required=False),
    # Optional nullable (6) — margined RC / MF parameters. TH / MTA / NICA /
    # mpor_days are coalesced with the same terms on the margin agreement named
    # by ``margin_agreement_id`` (engine/ccr/margin_terms.py, review CC-03): a
    # conflict takes the conservative value and is CCR025; an unstated TH / MTA
    # is 0. TH / MTA / NICA are reporting-currency amounts; NICA is signed and
    # ADDED to the NICA itemised in ccr.ccr_collateral (never enter one twice).
    "netting_agreement_type": ColumnSpec(pl.String, required=False),
    "margin_threshold": ColumnSpec(pl.Float64, required=False),
    "minimum_transfer_amount": ColumnSpec(pl.Float64, required=False),
    "nica": ColumnSpec(pl.Float64, required=False),
    "mpor_days": ColumnSpec(pl.Int32, required=False),
    "margin_agreement_id": ColumnSpec(pl.String, required=False),
    # Optional with defaults (2) — consumed by the margined maturity-factor
    # (Art. 279c(2)) MPOR cascade (Art. 285(3)(b) and Art. 285(4)).
    # ``number_of_trades``: netting-set trade count used to determine whether
    # the large-netting-set 20-day MPOR floor applies (Art. 285(3)(a):
    # threshold > 5000 trades "at any point during a quarter"). The engine uses
    # max(stated, trades in the input) — the input is a lower bound (CC-03).
    "number_of_trades": ColumnSpec(pl.Int32, default=0, required=False),
    # ``has_illiquid_collateral_or_hard_to_replace_otc``: True when the
    # netting set contains illiquid collateral or hard-to-replace OTC trades
    # per Art. 285(3)(b), triggering the 20-day MPOR floor regardless of
    # trade count.  Conservative default: False (no uplift when unknown).
    "has_illiquid_collateral_or_hard_to_replace_otc": ColumnSpec(
        pl.Boolean, default=False, required=False
    ),
    # CRR Art. 291(1)(a) / 291(6): general wrong-way risk flag. Conservative
    # default False — flips ``engine/ccr/wwr.py::apply_wwr_gate`` into emitting
    # a CCR011 WARNING for the netting set.
    "has_general_wwr_flag": ColumnSpec(pl.Boolean, default=False, required=False),
    # CRR Art. 291(5)(c): LGD override applied by the WWR gate to synthetic
    # single-trade netting sets carved out for specific WWR. Null on regular
    # netting sets; set to 1.0 by the gate on the synthetic NS row.
    "wwr_lgd_override": ColumnSpec(pl.Float64, default=None, required=False, domain=_LGD_DOMAIN),
    # Booking-unit code, joined to BOOK_ENTITY_MAPPING_SCHEMA by the scope
    # resolver to attribute the netting set to a reporting entity (CRR Art. 6 /
    # 11-18). Mirrors the facility/loan/contingent book_code (default "",
    # nullable). Scope filtering is at netting-set grain; surviving netting sets
    # then semi-join their trades.
    "book_code": ColumnSpec(pl.String, default="", required=False),
    # CRR Art. 6 / 11-18: non-null tags the netting set as an intragroup claim on
    # the named reporting entity (an ``entity_reference`` in
    # REPORTING_ENTITY_SCHEMA). The scope resolver eliminates such netting sets
    # on a consolidated / sub-consolidated run and keeps them on an individual
    # run. Null = external counterparty (never fabricated).
    "intragroup_entity_reference": ColumnSpec(pl.String, required=False),
    # CRR / PS1/26 Art. 113(6) core-UK-group 0% risk weight — the same carrier as
    # on the lending schemas: neither regime excludes counterparty credit risk
    # from the permission (Annex II para 126). The scope resolver overwrites it on
    # an individual-basis run; the SA-CCR adapter projects it onto the netting
    # set's synthetic exposure row. Default False (unscoped / consolidated runs
    # are unchanged, and the SA override fires only on a scoped individual run).
    "intragroup_zero_rw_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
}

#: Margin-agreement-level (CSA) input for SA-CCR. Separate from
#: ``NETTING_SET_SCHEMA`` so a single ISDA CSA covering multiple netting
#: sets can be represented without denormalisation. Empty (zero-row) frame
#: is the unmargined case.
MARGIN_AGREEMENT_SCHEMA: dict[str, ColumnSpec] = {
    # Required (2).
    "margin_agreement_id": ColumnSpec(pl.String),
    "counterparty_reference": ColumnSpec(pl.String),
    # Optional nullable (4) — the CSA terms. Read by engine/ccr/margin_terms.py
    # (review CC-03), which coalesces each with the same-named NETTING_SET_SCHEMA
    # column (netting-set value first). No default-fill: a null is "not stated
    # on the CSA", which must stay distinguishable from an explicit 0 so a
    # netting-set value is not reported as conflicting with a fabricated one
    # (CCR025). TH / MTA / NICA are reporting-currency amounts (the schema has no
    # currency column); NICA is signed (received +, posted -, CCR (CRR) Part
    # Art. 276(1)(c)) and is ADDED to the NICA itemised in ccr.ccr_collateral, so
    # an amount itemised there must not be entered here too.
    "margin_threshold": ColumnSpec(pl.Float64, required=False),
    "minimum_transfer_amount": ColumnSpec(pl.Float64, required=False),
    "nica": ColumnSpec(pl.Float64, required=False),
    # CRR Art. 285: firm-supplied MPOR floor (business days). Null => the
    # Art. 285(2)(b) 10-BD floor the margined maturity factor applies anyway.
    "mpor_days": ColumnSpec(pl.Int32, required=False),
    "is_segregated_im": ColumnSpec(pl.Boolean, default=False, required=False),
    # Optional nullable (3).
    "remargining_frequency_days": ColumnSpec(pl.Int32, required=False),
    "dispute_count_qtr": ColumnSpec(pl.Int32, required=False),
    "governing_law": ColumnSpec(pl.String, required=False),
}

#: CCR-specific collateral input. Keyed by ``netting_set_id`` (structurally
#: different from ``COLLATERAL_SCHEMA`` which is keyed by beneficiary). Valued by
#: ``engine/ccr/collateral.py`` (review CC-02) into the VM / NICA of CCR (CRR)
#: Part Art. 275-276 with the run regime's Art. 224 supervisory haircuts
#: (``engine/crm/haircuts.py``).
CCR_COLLATERAL_SCHEMA: dict[str, ColumnSpec] = {
    # Required (3).
    "ccr_collateral_reference": ColumnSpec(pl.String),
    "netting_set_id": ColumnSpec(pl.String),
    "collateral_type": ColumnSpec(pl.String),
    # Optional with defaults (5).
    # Market value C before the Art. 223 volatility adjustment, in ``currency``
    # (rebased to the reporting currency by the engine, Art. 279b(3)). Unsigned:
    # the direction is ``is_posted_by_firm``. Default 0.0 (no collateral).
    "market_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    # Art. 276(1)(c): received collateral is recognised with a positive sign,
    # posted collateral with a negative sign.
    "is_posted_by_firm": ColumnSpec(pl.Boolean, default=False, required=False),
    # Art. 276(1)(g): posted collateral segregated from the counterparty's assets
    # (bankruptcy remote) is not recognised in NICA.
    "is_segregated": ColumnSpec(pl.Boolean, default=False, required=False),
    # Art. 275(2) / 276(1)(e): "vm" (variation margin) or "im" (independent
    # collateral -> NICA); one item is never both. Read only on a margined netting
    # set; on an unmargined one every item is NICA (Art. 275(1)). Default "vm":
    # for received collateral VM gives less relief than NICA (it does not reduce
    # the TH + MTA - NICA floor term), the common case on a CSA.
    "collateral_role": ColumnSpec(pl.String, default="vm", required=False),
    # Art. 197(1)(f): an equity is eligible collateral only when it is included in
    # a main index (Art. 276(1)(a)/(b) admit Art. 197 collateral only — the
    # Art. 198 listed-equity extension does not apply). Default False.
    "is_main_index": ColumnSpec(pl.Boolean, default=False, required=False),
    # Optional nullable (5).
    "currency": ColumnSpec(pl.String, required=False),
    "issuer_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "issuer_type": ColumnSpec(pl.String, required=False),
    "residual_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    # Not read: Art. 276(1)(d) values SA-CCR collateral with the Art. 224
    # supervisory volatility adjustments only ("institutions shall not use the
    # method set out in Article 225"), so an own-estimate haircut has no route in.
    "haircut_override": ColumnSpec(pl.Float64, required=False, domain=_HAIRCUT_DOMAIN),
}

#: Valid ``CCR_COLLATERAL_SCHEMA.collateral_role`` values (CCR (CRR) Part
#: Art. 275(2) VM vs NICA; Art. 276(1)(e) — no item in both).
VALID_CCR_COLLATERAL_ROLES: set[str] = {"vm", "im"}

#: The normalised collateral types (``engine/crm/eligibility.py::
#: normalise_collateral_type_expr`` tokens) that SA-CCR may recognise: CCR (CRR)
#: Part Art. 276(1)(a)/(b) admit Art. 197 collateral only — (a) cash, (b)/(d)
#: debt securities, (f) equities in a main index, (g) gold — still subject to the
#: Art. 197 credit-quality and main-index gates of ``HaircutCalculator``. Read by
#: ``engine/ccr/collateral.py`` (review CC-02); anything else is CCR024.
SA_CCR_RECOGNISED_COLLATERAL_TYPES: set[str] = {"cash", "gold", "govt_bond", "corp_bond", "equity"}


# =============================================================================
# SECURITIES FINANCING TRANSACTION (SFT) INPUT SCHEMAS — SFT/FCCM separation
# =============================================================================
# Dedicated, lean input schemas for SFTs priced via the Financial Collateral
# Comprehensive Method (FCCM, CRR Art. 220-223). Today SFTs are tunnelled
# through the SA-CCR ``TRADE_SCHEMA`` / ``CCR_COLLATERAL_SCHEMA`` (discriminated
# by ``transaction_type == "sft"``), carrying ~25 derivative-only columns they
# never use and three HE-input columns that ``TRADE_SCHEMA`` never declared.
# These schemas declare the FCCM input contract first-class so a developer can
# see exactly what an SFT row needs.
#
# Declaration-only at this phase — the loader / bundle / stage wiring lands in
# later phases of docs/plans/sft-fccm-separation.md. The current engine path
# still reads SFT rows out of the shared CCR bundle.
#
# Scope: single-trade, single-counterparty netting sets (Art. 220(1)(a)), so
# the netting-set ``counterparty_reference`` is denormalised onto the trade
# row and no separate SFT netting-set table is needed.
#
# References:
# - CRR Art. 220(1)(a) — single-counterparty SFT / master-netting-set scope
# - CRR Art. 223(5) — E* = max(0, E·(1+HE) − CVA·(1−HC−HFX))
# - CRR Art. 224 Table 1 — supervisory haircuts (H_10) by type / CQS / maturity
# - CRR Art. 271(2) — SFT EAD via FCCM, not SA-CCR Art. 274

#: Trade-level FCCM input. One row per SFT (repo / securities-lending). The
#: netting-set counterparty is denormalised onto the trade (single-trade-NS
#: scope, Art. 220(1)(a)) so FCCM needs no separate SFT netting-set table.
#: The ``exposure_*`` columns carry the Art. 223(5) exposure-side volatility
#: haircut (HE) inputs — declared first-class here, where they were previously
#: tunnelled undeclared through ``TRADE_SCHEMA``. Same dtypes as the identically
#: named LOAN_SCHEMA / CONTINGENTS_SCHEMA lending-side declarations.
SFT_TRADE_SCHEMA: dict[str, ColumnSpec] = {
    # Required (7) — primary key + core economic terms + denormalised CP.
    # CVA Risk 1.2 and 4.3. Terms apply to the covered transactions of the
    # regulatory set, in reporting currency. Repeat equal values or supply once.
    "cva_fair_valued": ColumnSpec(pl.Boolean, required=False),
    "cva_risk_material": ColumnSpec(pl.Boolean, required=False),
    "cva_covered_ead": ColumnSpec(pl.Float64, required=False, domain=_NON_NEGATIVE_AMOUNT_DOMAIN),
    "cva_effective_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "trade_id": ColumnSpec(pl.String),
    "netting_set_id": ColumnSpec(pl.String),
    # Denormalised from the netting set; becomes the synthetic exposure row's
    # ``counterparty_reference`` and drives the SA institution risk-weight lookup
    # (CRR Art. 120(1) Table 3).
    "counterparty_reference": ColumnSpec(pl.String),
    # E — the exposure amount lent / sold under the SFT (Art. 223(5)).
    "notional": ColumnSpec(pl.Float64),
    "currency": ColumnSpec(pl.String),
    "maturity_date": ColumnSpec(pl.Date),
    "start_date": ColumnSpec(pl.Date),
    # Optional nullable (3) — Art. 223(5) exposure-side HE inputs, keyed into the
    # Art. 224 Table 1 supervisory-haircut lookup. Null when the exposure side is
    # cash / a standard loan (HE = 0; engine treats null as no haircut).
    "exposure_collateral_type": ColumnSpec(pl.String, required=False),
    "exposure_security_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "exposure_security_residual_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    # Optional margining inputs (5) — SFT/FCCM separation Phase 0b. These make a
    # margined SFT under a qualifying Art. 285(2)-(4) margin agreement
    # REPRESENTABLE. NO engine math reads them yet (carry-only this phase): an
    # SFT row that omits them seals to the unmargined defaults below, so the
    # FCCM E* is bit-identical to today's path. All denormalised onto the trade
    # row (single-CP single-trade NS scope, Art. 220(1)(a)).
    #
    # is_margined: True => this SFT is under a qualifying Art. 285(2)-(4) margin
    # agreement (margined branch (b): T_M = MPOR, Art. 226 non-daily term
    # suppressed). False/absent => unmargined branch (a) = today's behaviour.
    "is_margined": ColumnSpec(pl.Boolean, default=False, required=False),
    # remargining_frequency_days: dual-purpose revaluation/remargin period in
    # business days. Branch (a): N_R feeding the Art. 226 √((N_R+T_M−1)/T_M)
    # term (1 => daily => term 1.0). Branch (b): N feeding Art. 285(5)
    # MPOR = F + N − 1. Default 1 keeps both branches at the daily minimum.
    "remargining_frequency_days": ColumnSpec(pl.Int16, default=1, required=False),
    # mpor_floor_category: selects the Art. 285(2)-(3) floor F (branch (b) only):
    # 'repo_only' => F=5 (Art. 285(2)(a)); 'other' => F=10 (Art. 285(2)(b));
    # 'illiquid_or_large' => F=20 (Art. 285(3)). The actual F is read from cited
    # pack scalars — never hardcoded in engine. Value-constrained via
    # VALID_MPOR_FLOOR_CATEGORIES in COLUMN_VALUE_CONSTRAINTS["sft.trades"].
    "mpor_floor_category": ColumnSpec(pl.String, default="repo_only", required=False),
    # has_margin_dispute_doubling: True => apply the Art. 285(4) doubling of F
    # (> 2 margin-call disputes over the preceding two quarters, each exceeding
    # the applicable MPOR). Pre-computed upstream; the engine does not track
    # quarters. When True: F → 2·F before MPOR = 2F + N − 1.
    "has_margin_dispute_doubling": ColumnSpec(pl.Boolean, default=False, required=False),
    # mpor_days_override: optional explicit MPOR (business days) that SUPERSEDES
    # the F + N − 1 derivation (branch (b) only). Null (the common case) => the
    # engine derives MPOR from the fields above; non-null => used directly as
    # T_M. No default-fill — null is the 'derive me' signal.
    "mpor_days_override": ColumnSpec(pl.Int16, default=None, required=False),
    # IRB effective-maturity (Art. 162) input flags (3) — CCR/SFT IRB
    # effective-maturity fix Phase 2. CARRY-ONLY this phase: declared so a
    # margined / netted SFT routing to FIRB/AIRB is REPRESENTABLE; the producer
    # (engine/sft/fccm.py) and the IRB maturity chain that read them land in
    # Phases 3-4. All three are Boolean — no COLUMN_VALUE_CONSTRAINTS entry is
    # needed (the dtype is the constraint). All default conservatively to False:
    # an absent flag NEVER unlocks a sub-1y maturity floor (anti-conservative
    # trap), so an SFT omitting them falls to the Art. 162(2)(f) / 162(2A)(f)
    # 1-year catch-all — bit-identical to today's behaviour.
    #
    # under_master_netting_agreement: Art. 162(2) MNA precondition. ANY sub-1y
    # maturity floor (one-day, 5BD, 10BD) requires this True; without it the row
    # falls to the 1-year catch-all. (CRR Art. 162(2); PS1/26 Art. 162(2A).)
    "under_master_netting_agreement": ColumnSpec(pl.Boolean, default=False, required=False),
    # qualifies_one_day_maturity_floor: carries ALL THREE Art. 162(3) conditions
    # conjunctively — (i) daily re-margining AND (ii) daily revaluation AND
    # (iii) documentation provisions for prompt liquidation / set-off. True =>
    # the ~1-day (1/365 y) floor is available. Default False: NEVER inferred
    # from remargining_frequency_days (absent ≠ qualifying). (CRR Art. 162(3);
    # PS1/26 Art. 162(3) — the AND condition is unchanged under B31.)
    "qualifies_one_day_maturity_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    # qualifies_mna_intermediate_floor: the B31 Art. 162(2A)(c)/(d) documentation
    # condition — "daily re-margining OR revaluation AND prompt-liquidation /
    # set-off" (note the OR, distinct from 162(3)'s AND) — that gates the
    # 5BD / 10BD intermediate MNA floors UNDER B31 ONLY. Under CRR the 5BD/10BD
    # floors apply on MNA alone (Art. 162(2)(c)/(d): "subject to an MNA" is the
    # only condition), so this flag is unused under CRR; under B31 a repo/deriv
    # under an MNA but lacking it falls to the 162(2A)(f) 1-year catch-all.
    # Default False (conservative). (PS1/26 Art. 162(2A)(c)/(d).)
    "qualifies_mna_intermediate_floor": ColumnSpec(pl.Boolean, default=False, required=False),
    # is_legally_enforceable: the master netting agreement covering this SFT meets
    # the Art. 206(1)(a)-(d) conditions (legally effective and enforceable in all
    # relevant jurisdictions incl. insolvency; close-out right; netting of gains
    # and losses; prompt liquidation / set-off of collateral). Together with
    # ``under_master_netting_agreement`` it makes the MNA ELIGIBLE (Art. 220(1)):
    # a netting set holding more than one trade is netted into one E* only when
    # EVERY trade carries both flags and the set has one counterparty; otherwise
    # each trade is its own exposure (CCR028 / CCR029, engine/sft/netting.py).
    # Default False (conservative): an absent attestation never unlocks netting.
    # A single-trade netting set is unaffected either way. (CRR / PS1-26
    # Art. 206, 220(1); PS1/26 Art. 111(2A).)
    "is_legally_enforceable": ColumnSpec(pl.Boolean, default=False, required=False),
    # Own-estimate LGD carrier for A-IRB routing of the synthetic CCR/SFT row
    # (P1.215, mirrors ``ccr_effective_maturity``). A netting-set/trade that
    # routes to A-IRB carries the firm's modelled LGD here — the synthetic
    # ``ccr__<NS>`` row has no lending ``lgd`` of its own, so this dedicated
    # carrier feeds the classifier's ``has_modelled_lgd`` AIRB gate and the IRB
    # LGD selection (engine/irb/transforms.py). Null (the common case) => no
    # modelled LGD => the row falls to SA / FIRB, bit-identical to today.
    # (CRR Art. 143 / Art. 169-171: own-estimate LGD under A-IRB.)
    "ccr_modelled_lgd": ColumnSpec(pl.Float64, required=False, domain=_LGD_DOMAIN),
    # Booking-unit code, joined to BOOK_ENTITY_MAPPING_SCHEMA by the scope
    # resolver to attribute the SFT to a reporting entity (CRR Art. 6 / 11-18).
    # Mirrors the facility/loan/contingent book_code (default "", nullable).
    "book_code": ColumnSpec(pl.String, default="", required=False),
    # CRR Art. 6 / 11-18: non-null tags the SFT as an intragroup claim on the
    # named reporting entity (an ``entity_reference`` in REPORTING_ENTITY_SCHEMA).
    # The scope resolver eliminates such rows on a consolidated / sub-consolidated
    # run and keeps them on an individual run. Null = external counterparty.
    "intragroup_entity_reference": ColumnSpec(pl.String, required=False),
    # CRR / PS1/26 Art. 113(6) core-UK-group 0% risk weight carrier — see
    # NETTING_SET_SCHEMA. Declared (not an in-flight column) because the scope
    # resolver re-seals the SFT trade frame, which strips undeclared columns. The
    # FCCM row builder collapses it to netting-set grain (every trade eligible).
    "intragroup_zero_rw_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
}

#: Netting-set-keyed collateral received against an SFT, feeding the
#: ``CVA·(1−HC−HFX)`` term of the FCCM E* formula (Art. 223(5)). A lean subset
#: of ``CCR_COLLATERAL_SCHEMA`` — the SA-CCR-only columns (``is_posted_by_firm``,
#: ``is_segregated``, ``issuer_type``, ``haircut_override``) are intentionally
#: dropped. Optional table: an uncollateralised SFT carries no collateral row.
SFT_COLLATERAL_SCHEMA: dict[str, ColumnSpec] = {
    # Required (3).
    "sft_collateral_reference": ColumnSpec(pl.String),
    "netting_set_id": ColumnSpec(pl.String),
    "collateral_type": ColumnSpec(pl.String),
    # Optional with default (1) — CVA (collateral market value) in the E*
    # formula; 0.0 when unknown (no collateral credit).
    "market_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    # Optional nullable (3) — Art. 224 Table 1 HC lookup inputs + the HFX
    # same-currency shortcut (Art. 224 Table 4: HFX = 0 when collateral and
    # exposure currencies match).
    "currency": ColumnSpec(pl.String, required=False),
    "issuer_cqs": ColumnSpec(pl.Int8, required=False, domain=_CQS_DOMAIN),
    "residual_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    # Optional nullable (1) — the SFT trade (``SFT_TRADE_SCHEMA.trade_id``) this
    # collateral was received against. Read only when the netting set is NOT
    # covered by an eligible master netting agreement and is therefore split
    # into one exposure per trade (CRR / PS1-26 Art. 220(1), 223(5)): a linked
    # row moves with its trade; an unlinked row cannot be attributed to a single
    # transaction and is not recognised (CCR028). Ignored on a netted set and on
    # a single-trade set, where the collateral is netting-set-keyed as before.
    "trade_id": ColumnSpec(pl.String, required=False),
}

#: Valid values for the CCR/SFT trade discriminator ``transaction_type``
#: (TRADE_SCHEMA). A bad value silently mis-routes an SFT into the SA-CCR
#: Art. 274 chain (≈0 EAD) instead of FCCM (Art. 271(2)), so it is value-
#: constrained via ``COLUMN_VALUE_CONSTRAINTS["ccr.trades"]`` below (live since
#: review CC-06 keyed it on the ``bundle_frames`` table name).
VALID_TRANSACTION_TYPES: set[str] = {"derivative", "sft"}

#: Valid values for the margined-SFT MPOR floor selector ``mpor_floor_category``
#: (SFT_TRADE_SCHEMA, SFT/FCCM separation Phase 0b). Selects the Art. 285(2)-(3)
#: floor F (branch (b) only): ``repo_only`` => F=5 (Art. 285(2)(a)); ``other`` =>
#: F=10 (Art. 285(2)(b)); ``illiquid_or_large`` => F=20 (Art. 285(3)). A bad value
#: would silently mis-floor the MPOR, so it is value-constrained via
#: ``COLUMN_VALUE_CONSTRAINTS['sft.trades']`` below. The actual F value is read
#: from cited pack scalars in the engine — this set only constrains the input.
VALID_MPOR_FLOOR_CATEGORIES: set[str] = {"repo_only", "other", "illiquid_or_large"}


# =============================================================================
# FAILED-TRADE (SETTLEMENT RISK) INPUT SCHEMA — P8.24
# =============================================================================
# One row per failed settlement (DvP or non-DvP free delivery) consumed by
# ``engine/ccr/failed_trades.py``. Held under an optional leaf bundle on
# ``RawCCRBundle.failed_trades``; absent when the firm has no failed trades.
#
# References:
# - CRR Art. 378 + Table 1: DvP multiplier ladder.
# - CRR Art. 379(1) + Table 2: non-DvP free-delivery treatment.
# - CRR Art. 379(2)-(3): immateriality / CET1-deduction electives (schema
#   reserves the flags; engine currently treats them as no-op false).
# - CRR Art. 380: system-wide failure waiver (schema reserves the flag).

#: Eligible ``settlement_type`` values (compared case-insensitively by the input
#: gate and by ``engine/ccr/failed_trades.py``): Art. 378 DvP and Art. 379
#: free delivery. Any other value gets no settlement-risk charge, so it is
#: reported (DQ006) rather than silently zeroed (review item CC-09).
VALID_SETTLEMENT_TYPES = {"dvp", "non_dvp_free_delivery"}

#: Failed-trade input schema. ``settlement_type`` discriminates the two
#: branches: ``"dvp"`` rows require ``agreed_settlement_price`` +
#: ``current_market_value``; ``"non_dvp_free_delivery"`` rows require
#: ``value_transferred`` + ``current_positive_exposure``. Optional booleans
#: default False per Art. 378-380 scope rules.
FAILED_TRADE_SCHEMA: dict[str, ColumnSpec] = {
    # Required (5) — primary key + core settlement attributes.
    "failed_trade_id": ColumnSpec(pl.String),
    "counterparty_reference": ColumnSpec(pl.String),
    # "dvp" | "non_dvp_free_delivery"
    "settlement_type": ColumnSpec(pl.String),
    "working_days_past_due": ColumnSpec(pl.Int32),
    # "debt" | "equity" | "fx" | "commodity"
    "instrument_class": ColumnSpec(pl.String),
    # DvP-only (Art. 378 Table 1 inputs) — null for non-DvP rows.
    "agreed_settlement_price": ColumnSpec(pl.Float64, required=False),
    "current_market_value": ColumnSpec(pl.Float64, required=False),
    # DvP-only: the side of the trade (Art. 378 "where the difference could
    # involve a loss"). True = the firm is to receive the instrument and pay the
    # agreed price (loses when MV > agreed); False = the firm is to deliver it
    # (loses when MV < agreed). Null = unknown: the engine charges the absolute
    # difference and raises CCR031 — never a silent seller-only reading (CC-09).
    "is_purchase": ColumnSpec(pl.Boolean, required=False),
    # Non-DvP-only (Art. 379(1) Table 2 inputs) — null for DvP rows.
    "value_transferred": ColumnSpec(pl.Float64, required=False),
    "current_positive_exposure": ColumnSpec(pl.Float64, required=False),
    # Optional boolean flags — Art. 378-380 scope and election gates.
    # Art. 378 first paragraph: repo / sec-lending exclusion.
    "is_repo_or_sec_lending": ColumnSpec(pl.Boolean, default=False, required=False),
    # Art. 379(2): immateriality carve-out (100% RW alternative).
    "is_immaterial": ColumnSpec(pl.Boolean, default=False, required=False),
    # Art. 379(3): CET1 deduction election.
    "elect_cet1_deduction": ColumnSpec(pl.Boolean, default=False, required=False),
    # Art. 380: system-wide failure waiver.
    "system_wide_failure_waiver": ColumnSpec(pl.Boolean, default=False, required=False),
}


# =============================================================================
# DEFAULT-FUND-CONTRIBUTION (CCP) INPUT SCHEMA — P8.49
# =============================================================================
# One row per clearing-member default-fund contribution consumed by
# ``engine/ccr/default_fund.py``. Held under an optional frame on
# ``RawCCRBundle.default_fund_contributions``; absent when the firm has no
# CCP default-fund contributions.
#
# References:
# - CRR Art. 308(2): QCCP pre-funded own funds
#   K_i = max(K_CCP x DF_i / (DF_CCP + DF_CM), 8% x 2% x DF_i).
# - CRR Art. 308(3): QCCP pre-funded RWEA = K_i x 12.5.
# - CRR Art. 309(1)/(2): non-QCCP K = DF + UC (the contributions themselves);
#   RWEA = K x 12.5.
# - CRR Art. 310: unfunded contributions to a QCCP take a 0% risk weight.

#: Default-fund-contribution input schema. ``is_qccp_ccp`` discriminates the
#: Art. 308/310 (QCCP) vs Art. 309 (non-QCCP) branch; ``is_unfunded_commitment``
#: marks an unfunded contribution (Art. 309 UC for a non-QCCP, Art. 310 0% for a
#: QCCP). ``df_i_contribution_amount`` is the row's own contribution — DF_i when
#: pre-funded, UC when unfunded. ``k_ccp_published`` (K_CCP), ``df_ccp_prefunded``
#: (DF_CCP) and ``df_cm_total_contributions`` (DF_CM) are read only on the
#: Art. 308(2) QCCP pre-funded branch. Optional booleans default False.
DF_CONTRIBUTION_SCHEMA: dict[str, ColumnSpec] = {
    # Required — primary key + CCP reference.
    "contribution_id": ColumnSpec(pl.String),
    "ccp_reference": ColumnSpec(pl.String),
    # QCCP flag (CRR Art. 272 Def (88)): True -> Art. 308/310, False -> Art. 309.
    "is_qccp_ccp": ColumnSpec(pl.Boolean, default=False, required=False),
    # The row's own contribution: DF_i (pre-funded) or UC (unfunded), >= 0.
    "df_i_contribution_amount": ColumnSpec(pl.Float64),
    # Art. 308(2) QCCP pre-funded allocation inputs, as communicated by the CCP
    # (EMIR Art. 50c). DF_CM > 0 is the denominator's clearing-member term.
    "df_cm_total_contributions": ColumnSpec(pl.Float64),
    # DF_CCP — the CCP's own pre-funded financial resources. Optional: an absent
    # value is read as 0 by the engine, which can only RAISE K_i (smaller
    # denominator), so omitting it is conservative, never a silent relief.
    "df_ccp_prefunded": ColumnSpec(
        pl.Float64,
        required=False,
        domain=NumericDomain(
            lower=0.0,
            reason="DF_CCP is a stock of pre-funded resources and cannot be negative",
        ),
    ),
    # Art. 308(2) K_CCP supplied by the firm (simulation out of scope).
    "k_ccp_published": ColumnSpec(pl.Float64),  # K_CCP (>= 0)
    # Unfunded-contribution flag: Art. 309 UC (non-QCCP) or Art. 310 (QCCP, 0%).
    "is_unfunded_commitment": ColumnSpec(pl.Boolean, default=False, required=False),
}


# =============================================================================
# BA-CVA COUNTERPARTY INPUT SCHEMA — P8.60
# =============================================================================
# One row per counterparty in scope of the Basic Approach to CVA risk
# (PRA PS1/26 Credit Valuation Adjustment Risk Part, Chapter 4). Held under an
# optional frame on ``RawDataBundle.cva_counterparties``; absent when the firm
# has no CVA scope (the CVA stage then no-ops, leaving ``cva_rwa = None``).
#
# References:
# - PS1/26 CVA Part 4.3: SCVA_c inputs (M_NS, EAD_NS, DF_NS, RW_c).
# - PS1/26 CVA Part 4.4: sector x credit-quality supervisory RW table.

#: Eligible ``cva_rw_sector`` keys — must match the first key of the
#: ``cva_ba_supervisory_risk_weights`` DecisionTable in packs/b31.py.
VALID_CVA_RW_SECTORS = {
    "SOVEREIGN",
    "LOCAL_GOVERNMENT",
    "FINANCIAL",
    "PENSION_FUND",
    "BASIC_MATERIALS",
    "CONSUMER",
    "TECHNOLOGY",
    "HEALTHCARE",
    "OTHER",
}

#: Eligible ``cva_rw_rating_band`` keys — investment grade vs high-yield/non-rated
#: (PS1/26 CVA Part 4.4 table columns).
VALID_CVA_RW_RATING_BANDS = {"IG", "HY_NR"}

#: BA-CVA counterparty input schema. ``counterparty_reference`` is the FK to the
#: netting set's counterparty; ``cva_rw_sector`` / ``cva_rw_rating_band`` select
#: RW_c from the Art. 4.4 table; ``cva_effective_maturity_years`` is M_NS;
#: ``cva_in_scope`` gates BA-CVA inclusion (out-of-scope rows are dropped). A group
#: counterparty is out of scope only under CVA Risk Part 3.2, on its conditions and
#: with the 3.3 notification: PRA2026/34 removes the CRR Art. 382(4)(b) limb.
CVA_COUNTERPARTY_SCHEMA: dict[str, ColumnSpec] = {
    "counterparty_reference": ColumnSpec(pl.String),
    "cva_rw_sector": ColumnSpec(pl.String),
    "cva_rw_rating_band": ColumnSpec(pl.String),
    # Legacy single-covered-set input. Multi-set counterparties supply M_NS per set.
    "cva_effective_maturity_years": ColumnSpec(
        pl.Float64, required=False, domain=_MATURITY_YEARS_DOMAIN
    ),
    "cva_in_scope": ColumnSpec(pl.Boolean, default=True, required=False),
}

#: Eligible ``cva_hedge_type`` keys — single-name vs index CDS hedges
#: (PS1/26 CVA Part 4.7 single-name / 4.8 index).
VALID_CVA_HEDGE_TYPES = {"SINGLE_NAME", "INDEX"}

#: Eligible ``cva_hedge_correlation_band`` keys — must match the key of the
#: ``cva_ba_single_name_hedge_correlation`` DecisionTable in packs/b31.py
#: (PS1/26 CVA Part 4.10 r_hc supervisory correlation table).
VALID_CVA_HEDGE_CORRELATION_BANDS = {"IDENTICAL", "LEGALLY_RELATED", "SAME_SECTOR_REGION"}

#: Full BA-CVA hedge input schema (P8.62). ``counterparty_reference`` is the FK
#: to the hedged counterparty (null for INDEX hedges); ``cva_hedge_correlation_band``
#: selects r_hc from the Part 4.10 table; ``cva_hedge_rw_sector`` /
#: ``cva_hedge_rw_rating_band`` select RW_h from the Part 4.4 table;
#: ``cva_hedge_residual_maturity_years`` is M_h; ``cva_hedge_notional`` is B_h;
#: ``cva_hedge_eligible`` gates inclusion in K_hedged (ineligible rows are dropped).
CVA_HEDGE_SCHEMA: dict[str, ColumnSpec] = {
    "cva_hedge_reference": ColumnSpec(pl.String),
    "cva_hedge_type": ColumnSpec(pl.String),
    "counterparty_reference": ColumnSpec(pl.String, required=False),
    "cva_hedge_correlation_band": ColumnSpec(pl.String, required=False),
    "cva_hedge_rw_sector": ColumnSpec(pl.String),
    "cva_hedge_rw_rating_band": ColumnSpec(pl.String),
    "cva_hedge_residual_maturity_years": ColumnSpec(pl.Float64, domain=_MATURITY_YEARS_DOMAIN),
    "cva_hedge_notional": ColumnSpec(pl.Float64),
    "cva_hedge_eligible": ColumnSpec(pl.Boolean, default=True, required=False),
}


# Short-code mapping for the five SA-CCR asset classes used to compose the
# stable ``hedging_set_id`` per CRR Art. 277(1) (e.g. "IR-NS-IR-01-GBP-GT_5Y").
# Keys are the canonical ``TRADE_SCHEMA.asset_class`` input strings; values are the
# BCBS / CRR conventional short codes. NOTE: only the ``interest_rate`` entry is
# currently consumed (engine/ccr/hedging_sets.py looks up ``asset_short`` for the IR
# hedging-set id); the FX / credit / equity / commodity ids use hardcoded literals.
ASSET_CLASS_SHORT_CODE: dict[str, str] = {
    "interest_rate": "IR",
    "fx": "FX",
    "credit": "CR",
    "equity": "EQ",
    "commodity": "CO",
}

#: The six CRR Art. 277(1) SA-CCR risk categories, as ``TRADE_SCHEMA.asset_class``
#: tokens: "(a) interest rate risk; (b) foreign exchange risk; (c) credit risk;
#: (d) equity risk; (e) commodity risk; (f) other risks." Regime-invariant (PS1/26
#: leaves Art. 277 unamended). Matching is case-insensitive. Read by
#: ``engine/ccr/risk_categories.py`` (a value outside the set is priced in the
#: other-risks category) and by the CCR021 input check
#: (``contracts/ccr_input_checks.py``) — the two must flag the same rows.
VALID_SA_CCR_ASSET_CLASSES: set[str] = {
    "interest_rate",
    "fx",
    "credit",
    "equity",
    "commodity",
    "other",
}

#: The credit-quality keys of the SA-CCR credit supervisory-factor tables
#: (``sa_ccr_supervisory_factors_credit_sn`` / ``_idx``, CRR Art. 280). Case-
#: insensitive. A credit trade whose ``credit_quality`` is missing or outside the
#: set takes the highest factor of its sub-class table (CCR022). Kept equal to
#: the pack keys by tests/unit/ccr/test_cc06_risk_category_fallbacks.py.
VALID_SA_CCR_CREDIT_QUALITIES: set[str] = {"IG", "HY", "NON_RATED"}

#: The commodity hedging-set keys of ``sa_ccr_supervisory_factors_commodity``
#: (CRR Art. 277a(1)(e), Art. 280). Case-insensitive. A commodity trade whose
#: ``commodity_type`` is missing or outside the set is assigned to the hedging set
#: with the highest supervisory factor (CCR022). Kept equal to the pack keys by
#: tests/unit/ccr/test_cc06_risk_category_fallbacks.py.
VALID_SA_CCR_COMMODITY_TYPES: set[str] = {
    "ELECTRICITY",
    "OIL_GAS",
    "METALS",
    "AGRICULTURAL",
    "OTHER",
}


# =============================================================================
# Valid value sets for categorical input columns.
# Used by validate_bundle_values() to catch invalid values at input time.

VALID_ENTITY_TYPES = {
    "sovereign",
    "central_bank",
    # CRR Art. 114(3) / PS1/26 Art. 114(3): "Exposures to the [European] Central
    # Bank shall be assigned a 0% risk weight" — unconditionally, under BOTH
    # regimes. The ECB needs its own entity_type because none of the existing
    # inputs can identify it: it is supranational so ``country_code`` has no ISO
    # entry (and a member state's code would wrongly pull it into the Art. 114(7)
    # EU-domestic-currency branch), ``counterparty_name`` is free text and is not
    # a regulatory identifier, and plain ``central_bank`` cannot be told apart
    # from the Bank of England or the Federal Reserve. This mirrors the
    # ``mdb_named`` convention below — a distinct entity_type VALUE, not a new
    # column. Use it only for the ECB itself.
    "central_bank_ecb",
    "rgla_sovereign",
    "rgla_institution",
    "pse_sovereign",
    "pse_institution",
    "mdb",
    "mdb_named",
    "international_org",
    "institution",
    "bank",
    "ccp",
    "financial_institution",
    "corporate",
    "company",
    "individual",
    "retail",
    "natural_person",
    "specialised_lending",
    "equity",
    "covered_bond",
    "other_cash",
    "other_gold",
    # The unbacked share of a gold-bullion holding (Art. 134(4) gives 0% only "to
    # the extent backed by bullion liabilities"); OTHER class, 100% residual.
    "other_gold_unbacked",
    "other_items_in_collection",
    "other_tangible",
    "other_residual_lease",
    "high_risk",
    "high_risk_venture_capital",
    "high_risk_private_equity",
    "high_risk_speculative_re",
}

VALID_SENIORITY = {"senior", "subordinated"}

# PRA PS1/26 Art. 161(1)(e)/(f)/(g): purchased-receivables F-IRB LGD sub-types.
VALID_PURCHASED_RECEIVABLES_SUBTYPES = {"senior", "subordinated", "dilution_risk"}

# RGLA / PSE entity types whose SA exposure class differs from their IRB
# exposure class (CRR Art. 147(3)/147(4)(b); PS1/26 Art. 147(3)(c)-(e)). Used
# by the classifier's IRB-class sync (excluded from the SA-class sync because their
# IRB class is already correct) and by the post-approach exposure_class
# alignment (rewrites their post-approach ``exposure_class`` to the IRB
# class so the IRB calculator sees CGCB / INSTITUTION rather than RGLA /
# PSE).
RGLA_PSE_ENTITY_TYPES: tuple[str, ...] = (
    "rgla_sovereign",
    "rgla_institution",
    "pse_sovereign",
    "pse_institution",
)

# The institution-treated RGLA / PSE entity types. CRR Art. 147(4)(a)-(b) assign
# regional governments, local authorities and PSEs "not treated as exposures to
# central governments" to the IRB institutions class; PS1/26 Art. 147(3)(c)-(e)
# assign every regional government, local authority and PSE to the Art. 147(2)(a)
# central-government class unconditionally (PS1/26 Art. 147(4) admits only
# institutions and Art. 119(5) financial institutions to the institutions class).
# Read by the classifier's IRB-class derivation behind the cited
# ``b31_quasi_sovereign_irb_class_central_government`` pack Feature (P1.303).
INSTITUTION_TREATED_RGLA_PSE_ENTITY_TYPES: tuple[str, ...] = (
    "rgla_institution",
    "pse_institution",
)

# Multilateral development banks and international organisations. Their SA
# classes (Art. 112(1)(d) MDB, (e) international organisation) are not
# Art. 147(2) IRB classes, so like the RGLA / PSE types their IRB class is
# derived from the entity type and must survive the classifier's IRB-class sync
# (P1.303): CRR Art. 147(3)(b)-(c) put the Art. 117(2) named MDBs and the
# Art. 118 0%-weighted international organisations in the central-government
# class and Art. 147(4)(c) the other MDBs in the institutions class; PS1/26
# Art. 147(3)(f)-(g) put every MDB and 0%-weighted international organisation in
# the central-government class. Every ``international_org`` is an Art. 118(1)
# organisation here (the SA branch weights the class 0% unconditionally).
MDB_IO_ENTITY_TYPES: tuple[str, ...] = (
    "mdb",
    "mdb_named",
    "international_org",
)

# The 0%-weighted subset of MDB_IO_ENTITY_TYPES — the Art. 117(2) named MDBs and
# the Art. 118 international organisations — whose IRB class is the
# central-government class in BOTH regimes (CRR Art. 147(3)(b)-(c); PS1/26
# Art. 147(3)(f)-(g)). An IRB-routed row of one of these takes that class on its
# routing ``exposure_class`` too (``engine/classify/approach.py``
# ``_align_irb_exposure_class``). The non-named ``mdb`` is deliberately NOT a
# member: under CRR its IRB class is institutions (Art. 147(4)(c)) and its IRB
# leg keeps the SA label, relabelled on the reporting side (P1.366).
ZERO_RW_MDB_IO_ENTITY_TYPES: tuple[str, ...] = (
    "mdb_named",
    "international_org",
)

# Entity types that denote a natural person (as opposed to an SME / legal
# person). CRR Art. 147(5)(a)(i) / PS1/26 Art. 147(5)(a)(i): exposures to
# natural persons enter the IRB retail exposure class with NO monetary cap —
# the EUR 1,000,000 (CRR) / GBP 880,000 (PS1/26) total-amount-owed cap in
# Art. 147(5)(a)(ii) conditions the SME limb ONLY. These three strings all map
# to RETAIL_OTHER under entity_type_to_{sa,irb}_class and are the documented
# natural-person aliases (see rulebook/packs/common.py). Consumed by the
# classifier's natural-person predicate alongside the explicit
# ``is_natural_person`` flag. A row whose entity type is none of these and
# whose ``is_natural_person`` flag is null/False is NOT treated as a natural
# person (conservative: the monetary cap still binds).
NATURAL_PERSON_ENTITY_TYPES: tuple[str, ...] = (
    "individual",
    "natural_person",
    "retail",
)

# Entity types the Basel 3.1 large-corporate revenue test is applied to: PS1/26
# Art. 147(4C)(b)(ii) assigns "'large' corporates with annual revenue of more than
# GBP 440 million" to the financial-and-large subclass, which Art. 147A(1)(e)(ii)
# restricts to Foundation IRB. ``company`` is the documented alias of
# ``corporate`` (both map to CORPORATE in the common pack's class maps), so the
# two are one population (P1.321). Read by
# ``engine/classify/approach.py::_apply_b31_approach_restrictions`` and by the
# CLS008 / CLS011 / CLS015 counts in ``engine/classify/audit.py``.
#
# ``specialised_lending`` is deliberately NOT a member, unlike the ADC corporate
# gate's list (whose SPV member is justified by the ADC glossary's "a corporate
# or special purpose entity"). Art. 147(4C)(a) excludes the specialised-lending
# subclass from (c)(ii) outright, and the classifier excludes SL rows by
# exposure class; how to route a ``specialised_lending``-typed obligor that has
# NO specialised-lending record is an open owner decision (register entry D2 in
# tests/conformance/classification_table.toml), not settled by this list.
LARGE_CORPORATE_TEST_ENTITY_TYPES: tuple[str, ...] = (
    "corporate",
    "company",
)

# Entity types the Basel 3.1 approach-restriction step forces to the
# Standardised Approach only (no IRB), under PS1/26 Art. 147A(1)(a) read
# with Art. 147(3). Art. 147(3)(a)-(f) assign central governments, central
# banks, regional governments, local authorities, public sector entities
# and MDBs to the central-government / quasi-sovereign exposure class
# (Art. 147(2)(a)); Art. 147(3)(g) adds international organisations that
# carry a 0% SA risk weight. The "0% SA RW" qualifier binds ONLY the
# (g) international-organisations limb — regional governments (c), local
# authorities (d) and public sector entities (e) are assigned to that
# class UNCONDITIONALLY, dropping the CRR-era "treated as institutions"
# carve-out. Art. 147A(1)(a) then makes the whole class SA-only, so the
# institution-typed variants rgla_institution / pse_institution are IN
# scope here (superseding the earlier Art. 147A(1)(b)/147(4)(b) reading
# that routed them to institution F-IRB).
B31_SOVEREIGN_LIKE_ENTITY_TYPES: tuple[str, ...] = (
    "sovereign",
    "central_bank",
    # The ECB is a central bank, so PS1/26 Art. 147(3) puts it in the sovereign
    # class and Art. 147A(1)(a) makes it SA-only — exactly as for "central_bank".
    "central_bank_ecb",
    "rgla_sovereign",
    "rgla_institution",
    "pse_sovereign",
    "pse_institution",
    "mdb",
    "mdb_named",
    "international_org",
)

# Guarantor entity types that may be a CRR Art. 202 double-default protection
# provider (Art. 153(3) treatment). Art. 202 lists "institutions, investment
# firms, insurance and reinsurance undertakings and export credit agencies".
# Only two entity types are certainly on that list:
# - "institution": Art. 4(1)(3), a credit institution or a designated investment firm;
# - "bank": a credit institution.
# Left out on purpose, so they never get double default (the conservative choice):
# - sovereign / central_bank / central_bank_ecb / mdb / mdb_named /
#   international_org / rgla_* / pse_*: not on the Art. 202 list. Export credit
#   agencies are on it, but no entity type identifies one;
# - corporate / company / specialised_lending: insurers and reinsurers are on the
#   list, but no entity type tells them apart from non-financial corporates;
# - financial_institution: Art. 4(1)(26) defines it as "an undertaking other than
#   an institution". It covers investment firms (listed) but also financial holding
#   companies, payment institutions and asset management companies (not listed),
#   and the input cannot tell them apart;
# - ccp: a central counterparty is not on the list.
# To admit a type, add it here. Consumed by engine/irb/guarantee.py::_apply_double_default
# together with the guarantor's institution exposure class.
DOUBLE_DEFAULT_PROVIDER_ENTITY_TYPES: tuple[str, ...] = (
    "institution",
    "bank",
)

# Entity types that ARE financial sector entities by definition, whatever the
# counterparty's ``is_financial_sector_entity`` flag says. CRR Art. 4(1)(27)
# defines the term as "any of the following: (a) an institution; (b) a financial
# institution; ...", so an obligor booked under one of these types is an FSE with
# no further input. The flag can only ADD status (an insurer or an asset manager
# booked ``corporate``); its schema default is False, so a book that leaves it
# out cannot be told from one that sets it, and reading False as "not an FSE"
# priced every F-IRB bank exposure at the 40% non-FSE corporate LGD (PS1/26
# Art. 161(1)(aa) against (a)) with no message.
#
# Left out on purpose: ccp (Standardised in both regimes, so no IRB consumer
# reads it), and rgla_* / pse_* / mdb* / international_org, which Art. 147 may
# TREAT as institutions but which Art. 4(1)(27) does not list.
#
# PS1/26 IRB Part rule 1.4 takes a captive group treasury company out of the
# definition. The input cannot identify one, so a firm relying on that rule books
# it ``corporate``, not ``financial_institution``.
FSE_BY_DEFINITION_ENTITY_TYPES: tuple[str, ...] = (
    "institution",
    "bank",
    "financial_institution",
)

VALID_COLLATERAL_TYPES = {
    "cash",
    "gold",
    "equity",
    "bond",
    "real_estate",
    "receivables",
    "other_physical",
    "life_insurance",
    "credit_linked_note",
}

# =============================================================================
# Engine-side collateral classification (CRM)
# =============================================================================
# These lists capture every collateral_type string the CRM engine recognises,
# grouped by the regulatory category it maps to. They are broader than
# VALID_COLLATERAL_TYPES because the engine accepts synonyms (e.g. "rre" /
# "residential_property" for residential real estate, "govt_bond" / "gilt" for
# sovereign debt). VALID_COLLATERAL_TYPES is the canonical input set used by
# validate_bundle_values; these engine lists drive Polars expression builders
# in engine/crm/expressions.py for category-based dispatch.
#
# References: CRR Art. 161 / 230, CRE22.40-78

FINANCIAL_COLLATERAL_TYPES: list[str] = [
    "cash",
    "deposit",
    "gold",
    "financial_collateral",
    "government_bond",
    "corporate_bond",
    "equity",
    "credit_linked_note",
    # The Art. 197 debt-security / equity synonyms the haircut lookup
    # (``engine/crm/eligibility.py::normalise_collateral_type_expr``) already
    # resolves to a financial class. Listed here so the CATEGORY agrees with the
    # haircut: before review CL-11 they fell to the "other" category (CRM021, the
    # F-IRB Art. 199 gate) while taking a debt-security haircut.
    "govt_bond",
    "sovereign_bond",
    "gilt",
    "corp_bond",
    "securitisation",
    "shares",
    "stock",
]

RECEIVABLE_COLLATERAL_TYPES: list[str] = ["receivables", "trade_receivables"]

REAL_ESTATE_COLLATERAL_TYPES: list[str] = [
    "real_estate",
    "property",
    "rre",
    "cre",
    "residential_re",
    "commercial_re",
    "residential",
    "commercial",
    "residential_property",
    "commercial_property",
]

# The REAL_ESTATE_COLLATERAL_TYPES synonyms that name RESIDENTIAL property by
# themselves, whatever ``property_type`` says. The hierarchy reads a pledge of
# one of these as residential security for the Basel 3.1 IRB floors PS1/26 ties
# to it (Art. 147(5B), 154(4A)(b), 163(1)(b), 164(4)(a); P1.324).
RESIDENTIAL_REAL_ESTATE_COLLATERAL_TYPES: list[str] = [
    "rre",
    "residential_re",
    "residential",
    "residential_property",
]

OTHER_PHYSICAL_COLLATERAL_TYPES: list[str] = [
    "other_physical",
    "equipment",
    "inventory",
    "other",
]

COVERED_BOND_COLLATERAL_TYPES: list[str] = ["covered_bond", "covered_bonds"]

LIFE_INSURANCE_COLLATERAL_TYPES: list[str] = ["life_insurance"]

# The canonical generic debt-security input type. Its CRM category is decided by
# its ``issuer_type``, not by the type string: ``engine/crm/expressions.py``
# dispatches a ``bond`` whose issuer resolves to an Art. 197(1)(b)-(d)/(h) debt
# security (sovereign / pse / institution / corporate / securitisation) to the
# financial category, and any other ``bond`` to other physical — the same
# resolution ``normalise_collateral_type_expr`` gives the Art. 224 haircut
# lookup (review CL-11). Deliberately absent from COLLATERAL_TYPE_CATEGORY,
# which maps a type string to ONE category.
BOND_COLLATERAL_TYPES: list[str] = ["bond"]

# Every collateral_type string ``collateral_category_expr`` recognises, unioned
# from the six sets above so it cannot drift from them. A value OUTSIDE this set
# falls through that expression's ``.otherwise()`` to the "other" category, where
# it reports in no CRM column and silently changes RWA — CRM021 names it.
#
# NOTE "other" and "other_physical" are legitimate members of
# OTHER_PHYSICAL_COLLATERAL_TYPES and are therefore RECOGNISED. They are matched
# one branch before the fallback, which merely happens to carry the same label;
# a row whose collateral_type literally reads "other" must not be warned about.
# ``cash`` / ``deposit`` are matched by an inline branch in the expression but
# are also FINANCIAL_COLLATERAL_TYPES members, so they are covered here too.
RECOGNISED_COLLATERAL_TYPES: list[str] = [
    *LIFE_INSURANCE_COLLATERAL_TYPES,
    *COVERED_BOND_COLLATERAL_TYPES,
    *FINANCIAL_COLLATERAL_TYPES,
    *BOND_COLLATERAL_TYPES,
    *RECEIVABLE_COLLATERAL_TYPES,
    *REAL_ESTATE_COLLATERAL_TYPES,
    *OTHER_PHYSICAL_COLLATERAL_TYPES,
]

# CRR/PS1-26 Art. 200(a)/232(1): cash-on-deposit collateral types eligible for the
# third-party-deposit (other-funded-protection) treatment when held at another
# institution (P1.239/P1.240).
THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES: list[str] = ["cash", "deposit"]

# CRR/PS1-26 Art. 232(1) applies only where the deposit holder is an INSTITUTION.
# The deposit row's issuer_type describes the holder; only these values reach the
# institution risk-weight substitution — any other populated holder is out of
# scope (no benefit + CRM017).
INSTITUTION_DEPOSIT_HOLDER_TYPES: list[str] = ["institution", "bank", "credit_institution"]

CREDIT_LINKED_NOTE_COLLATERAL_TYPES: list[str] = ["credit_linked_note"]

# CRR/PS1-26 Art. 197(1)(f)/198(1)(a): the collateral_type synonyms the CRM engine
# treats as equity (main-index and non-main-index). Mirrors the equity branch of
# engine/crm/haircuts.py::_normalize_collateral_type_expr; used by the Art. 198(1)(a)
# non-main-index-equity listing-eligibility gate (P1.271).
EQUITY_COLLATERAL_TYPES: list[str] = ["equity", "shares", "stock"]

# SFT FCCM (engine/sft/fccm.py): the security / collateral type strings the SFT
# path prices from the Art. 224 Tables 1 and 3, each mapped to the key
# ``engine/crm/haircut_tables.py::lookup_collateral_haircut`` prices it under.
# A type OUTSIDE this map is not eligible financial collateral on the SFT path:
# - received as COLLATERAL it is not recognised in E* (CRR / PS1-26 Art. 223(1)
#   applies volatility adjustments "when valuing financial collateral"; the
#   eligible items are listed in Art. 197/198) and CCR027 names the row;
# - LENT or SOLD (the exposure side) it takes the Art. 224(4) volatility
#   adjustment for "non-eligible securities and commodities", i.e. the
#   non-main-index listed equity value.
# Covered bonds are debt securities issued by institutions (Art. 197(1)(c)) and
# price in the Table 1 "points (c) and (d)" column, as the lending-side CRM does
# (engine/crm/eligibility.py::normalise_collateral_type_expr). A bare "bond" is
# deliberately absent: SFT_COLLATERAL_SCHEMA carries no issuer class, so the
# Art. 197(1)(b) column cannot be told from the (c)/(d) one. CIU units are absent
# pending the Art. 224(5) look-through (P1.199).
SFT_FCCM_HAIRCUT_LOOKUP_TYPES: dict[str, str] = {
    "cash": "cash",
    "deposit": "cash",
    "gold": "gold",
    "govt_bond": "govt_bond",
    "sovereign_bond": "govt_bond",
    "government_bond": "govt_bond",
    "gilt": "govt_bond",
    "corp_bond": "corp_bond",
    "corporate_bond": "corp_bond",
    "covered_bond": "corp_bond",
    "covered_bonds": "corp_bond",
    "equity": "equity",
    "shares": "equity",
    "stock": "equity",
}

# ``exposure_collateral_type``: the security an institution lends or sells, on a loan or
# contingent flagged ``is_sft`` and on an SFT trade. Both paths read this one map, and
# ``COLUMN_VALUE_CONSTRAINTS`` permits exactly its keys plus the two names below that
# Art. 224(4) prices. A bare "bond" has no issuer class on this side, so it takes the
# Table 1 "points (c) and (d)" column, which is never below the point (b) one.
SECURITY_LENT_LOOKUP_TYPES: dict[str, str] = {
    **SFT_FCCM_HAIRCUT_LOOKUP_TYPES,
    "bond": "corp_bond",
}
NON_ELIGIBLE_SECURITY_LENT_TYPES: list[str] = ["securitisation", "other_physical"]
VALID_SECURITY_LENT_TYPES: set[str] = {
    *SECURITY_LENT_LOOKUP_TYPES,
    *NON_ELIGIBLE_SECURITY_LENT_TYPES,
}

# Art. 227(2)(a): collateral types eligible for zero-haircut treatment in repos.
# Both the exposure and collateral must be cash or 0%-RW sovereign debt securities.
ZERO_HAIRCUT_ELIGIBLE_TYPES: list[str] = [
    "cash",
    "deposit",
    "govt_bond",
    "sovereign_bond",
    "government_bond",
    "gilt",
]

# risk_type tags the counterparty-credit-risk engines put on the synthetic rows
# they mint (SA-CCR derivative netting sets, FCCM SFT netting sets, failed-trade
# settlement rows, CCP default-fund contributions). Their exposure value already
# reflects collateral under the CCR Part, so the CRM stage keeps loan-table
# collateral pools away from them (CRR Art. 223(5A) / PS1/26 Art. 191A(4);
# engine/crm/expressions.py::ccr_engine_row_expr).
CCR_ENGINE_RISK_TYPES: list[str] = [
    "CCR_DERIVATIVE",
    "CCR_SFT",
    "SETTLEMENT_FAILED_TRADE",
    "CCR_DEFAULT_FUND",
]

# Beneficiary types treated as direct attachment to a single exposure
# (vs. facility-level or counterparty-level pro-rata allocation).
DIRECT_BENEFICIARY_TYPES: list[str] = ["exposure", "loan", "contingent"]

# ``guarantee_type`` is a free-text descriptor; the engine reads it only to
# recognise the two families below. Values are matched after lower-casing and
# folding spaces / hyphens to underscores (``"Letter of Comfort"`` matches).
#
# Not eligible unfunded credit protection (CRR / PS1/26 Art. 213(1)(b)-(d),
# Art. 215(1)(b)): a letter of comfort or a keepwell is not "an explicitly
# documented obligation assumed by the guarantor" to pay on the obligor's
# default, so such a row is dropped with a CRM029 warning.
NON_ELIGIBLE_GUARANTEE_TYPES: list[str] = [
    "letter_of_comfort",
    "comfort_letter",
    "keepwell",
    "keepwell_agreement",
]

# ``guarantee_type`` values naming a credit derivative (Art. 204(1)). A row with
# one of these whose ``protection_type`` is not ``credit_derivative`` is treated
# as a credit derivative (Art. 233(2) applies when restructuring is excluded) and
# raises a CRM030 warning.
CREDIT_DERIVATIVE_GUARANTEE_TYPES: list[str] = [
    "credit_derivative",
    "credit_default_swap",
    "cds",
    "total_return_swap",
    "trs",
]

# Canonical mapping from accepted collateral_type string to its CRM category.
# Single source of truth for engine-side categorisation. Engine code can use
# either the per-category lists above (is_in checks) or this mapping
# (category-resolution joins).
COLLATERAL_TYPE_CATEGORY: dict[str, str] = {
    **dict.fromkeys(FINANCIAL_COLLATERAL_TYPES, "financial"),
    **dict.fromkeys(RECEIVABLE_COLLATERAL_TYPES, "receivables"),
    **dict.fromkeys(REAL_ESTATE_COLLATERAL_TYPES, "real_estate"),
    **dict.fromkeys(OTHER_PHYSICAL_COLLATERAL_TYPES, "other_physical"),
    **dict.fromkeys(COVERED_BOND_COLLATERAL_TYPES, "covered_bond"),
    **dict.fromkeys(LIFE_INSURANCE_COLLATERAL_TYPES, "life_insurance"),
}

# Non-financial funded collateral types recognised under Art. 230 (the F-IRB /
# Foundation Collateral Method path). Their Art. 230 HC is not scaled by the
# Art. 226 liquidation period, and whether they take the Art. 224 Table 4
# currency-mismatch adjustment (H_fx) is the cited pack Feature
# ``fcm_hfx_applies_to_non_financial``: CRR Art. 230(1) compares the raw value C
# with C* / C** and names no currency adjustment (disabled), while PS1/26
# Art. 230(1)(b) builds ES "after the application of ... a volatility adjustment
# for any currency mismatch between the exposure and the collateral (Hfx)" for
# every Foundation Collateral Method type (enabled; review CL-09).
#
# Used by ``engine/crm/haircuts.py`` for the HC scaling and the H_fx gate.
#
# References:
#   CRR Art. 229–230: Foundation Collateral Method (no H_fx in the CRR formula)
#   PS1/26 Art. 230(1)(b) / 231(1): H_fx on every FCM collateral type
NON_FINANCIAL_COLLATERAL_TYPES: list[str] = [
    *RECEIVABLE_COLLATERAL_TYPES,
    *REAL_ESTATE_COLLATERAL_TYPES,
    *OTHER_PHYSICAL_COLLATERAL_TYPES,
]


VALID_PROPERTY_TYPES = {"residential", "commercial", "adc"}

# The officially assigned ISO 3166-1 alpha-2 country codes (249) — the input
# domain of a collateral ``property_country_code`` that can LOCATE a property.
# An input-domain constant, not a regulatory value. Read by
# ``engine/hierarchy/property_location.py``: only a code in this set other than
# "GB" is evidence that a property is outside the UK, so the PS1/26 Art.
# 154(4A)(b) UK residential mortgage floor may come off. Every other value is an
# unknown location and keeps the floor — a malformed code ("GBR"), the alias "UK"
# (read as "GB"), and the codes ISO 3166-1 leaves user-assigned: AA, QM-QZ, XA-XZ
# and ZZ (CLDR's "Unknown Region"), which hold placeholders such as "XX" / "ZZ".
# Kosovo's "XK" is user-assigned too and is left out on purpose (conservative).
# Exceptionally / transitionally reserved codes ("UK", "EU", "AC", "TA", ...) are
# not officially assigned and are left out likewise. Pinned against the Bank of
# England PRA001 taxonomy's ``eba_GA`` country members in
# ``tests/unit/test_p1_337_property_location_hierarchy.py``.
ISO_3166_1_ALPHA2_ASSIGNED: frozenset[str] = frozenset(
    {
        *[
            "AD",
            "AE",
            "AF",
            "AG",
            "AI",
            "AL",
            "AM",
            "AO",
            "AQ",
            "AR",
            "AS",
            "AT",
            "AU",
            "AW",
            "AX",
            "AZ",
        ],
        *[
            "BA",
            "BB",
            "BD",
            "BE",
            "BF",
            "BG",
            "BH",
            "BI",
            "BJ",
            "BL",
            "BM",
            "BN",
            "BO",
            "BQ",
            "BR",
            "BS",
            "BT",
            "BV",
            "BW",
            "BY",
            "BZ",
        ],
        *[
            "CA",
            "CC",
            "CD",
            "CF",
            "CG",
            "CH",
            "CI",
            "CK",
            "CL",
            "CM",
            "CN",
            "CO",
            "CR",
            "CU",
            "CV",
            "CW",
            "CX",
            "CY",
            "CZ",
        ],
        *[
            "DE",
            "DJ",
            "DK",
            "DM",
            "DO",
            "DZ",
            "EC",
            "EE",
            "EG",
            "EH",
            "ER",
            "ES",
            "ET",
            "FI",
            "FJ",
            "FK",
            "FM",
            "FO",
            "FR",
        ],
        *[
            "GA",
            "GB",
            "GD",
            "GE",
            "GF",
            "GG",
            "GH",
            "GI",
            "GL",
            "GM",
            "GN",
            "GP",
            "GQ",
            "GR",
            "GS",
            "GT",
            "GU",
            "GW",
            "GY",
        ],
        *[
            "HK",
            "HM",
            "HN",
            "HR",
            "HT",
            "HU",
            "ID",
            "IE",
            "IL",
            "IM",
            "IN",
            "IO",
            "IQ",
            "IR",
            "IS",
            "IT",
            "JE",
            "JM",
            "JO",
            "JP",
        ],
        *[
            "KE",
            "KG",
            "KH",
            "KI",
            "KM",
            "KN",
            "KP",
            "KR",
            "KW",
            "KY",
            "KZ",
            "LA",
            "LB",
            "LC",
            "LI",
            "LK",
            "LR",
            "LS",
            "LT",
            "LU",
            "LV",
            "LY",
        ],
        *[
            "MA",
            "MC",
            "MD",
            "ME",
            "MF",
            "MG",
            "MH",
            "MK",
            "ML",
            "MM",
            "MN",
            "MO",
            "MP",
            "MQ",
            "MR",
            "MS",
            "MT",
            "MU",
            "MV",
            "MW",
            "MX",
            "MY",
            "MZ",
        ],
        *["NA", "NC", "NE", "NF", "NG", "NI", "NL", "NO", "NP", "NR", "NU", "NZ", "OM"],
        *[
            "PA",
            "PE",
            "PF",
            "PG",
            "PH",
            "PK",
            "PL",
            "PM",
            "PN",
            "PR",
            "PS",
            "PT",
            "PW",
            "PY",
            "QA",
            "RE",
            "RO",
            "RS",
            "RU",
            "RW",
        ],
        *[
            "SA",
            "SB",
            "SC",
            "SD",
            "SE",
            "SG",
            "SH",
            "SI",
            "SJ",
            "SK",
            "SL",
            "SM",
            "SN",
            "SO",
            "SR",
            "SS",
            "ST",
            "SV",
            "SX",
            "SY",
            "SZ",
        ],
        *[
            "TC",
            "TD",
            "TF",
            "TG",
            "TH",
            "TJ",
            "TK",
            "TL",
            "TM",
            "TN",
            "TO",
            "TR",
            "TT",
            "TV",
            "TW",
            "TZ",
        ],
        *[
            "UA",
            "UG",
            "UM",
            "US",
            "UY",
            "UZ",
            "VA",
            "VC",
            "VE",
            "VG",
            "VI",
            "VN",
            "VU",
            "WF",
            "WS",
            "YE",
            "YT",
            "ZA",
            "ZM",
            "ZW",
        ],
    }
)

VALID_ISSUER_TYPES = {"sovereign", "pse", "corporate", "securitisation"}

VALID_VALUATION_TYPES = {"market", "indexed", "independent"}

VALID_PROVISION_TYPES = {"scra", "gcra"}

VALID_RATING_TYPES = {"internal", "external"}

VALID_SL_TYPES = {
    "project_finance",
    "object_finance",
    "commodities_finance",
    "ipre",
    "hvcre",
}

VALID_PROJECT_PHASES = {"pre_operational", "operational", "high_quality_operational"}

VALID_SLOTTING_CATEGORIES = {"strong", "good", "satisfactory", "weak", "default"}

VALID_EQUITY_TYPES = {
    "central_bank",
    "subordinated_debt",
    "listed",
    "exchange_traded",
    "government_supported",
    "unlisted",
    "speculative",
    "private_equity",
    "private_equity_diversified",
    "ciu",
    "other",
}

# The shared ``beneficiary_type`` vocabulary of collateral, collateral links,
# guarantees and provisions. ``exposure`` is a direct type
# (DIRECT_BENEFICIARY_TYPES) every CRM consumer applies; it was missing here,
# so the categorical gate called a pointer the engine honours invalid (DQ006,
# P5.52). Which of these values a given TABLE resolves is narrower and is
# declared per table in TABLE_FOREIGN_KEYS (``guarantee`` is a collateral level
# only).
VALID_BENEFICIARY_TYPES = {
    "counterparty",
    "loan",
    "facility",
    "contingent",
    "exposure",
    "guarantee",
}

# PRA PS1/26 Art. 191A(2)(e)(i): allowed values for the look-through election
# on a two-layer protection guarantee. "funded_only" is the only path
# implemented today — "both" is reserved for future work (treated as "none").
VALID_LOOK_THROUGH_ELECTIONS = {"none", "funded_only", "both"}

VALID_PROTECTION_TYPES = {"guarantee", "credit_derivative"}

VALID_SCRA_GRADES = {"A", "A_ENHANCED", "B", "C"}

# PS1/26 Art. 274(2) (Basel 3.1 only — new text from 1 Jan 2027; the CCR (CRR)
# Part in force to 31 Dec 2026 has alpha = 1.4 for every netting set): the
# supervisory alpha carve-out
# (alpha = 1.0 instead of the 1.4 default) applies to derivative netting sets
# whose counterparty is a non-financial counterparty (EMIR Art. 2(9)), a
# pension scheme arrangement (EMIR Art. 2(10)), or a pension-scheme
# default-fund-contribution position. "financial" is the default — standard
# alpha = 1.4. Consumed by engine/ccr/pipeline_adapter.py to select the per-row
# ``alpha_applied`` scalar (pack entries ``sa_ccr_alpha`` / ``sa_ccr_alpha_carve_out``,
# gated by the ``sa_ccr_alpha_nfc_carve_out_applicable`` Feature).
VALID_CCR_COUNTERPARTY_TYPES = {
    "financial",
    "non_financial",
    "pension_scheme",
    "pension_default_comp",
}

# The subset of VALID_CCR_COUNTERPARTY_TYPES that qualifies for the PS1/26
# Art. 274(2) alpha = 1.0 carve-out (Basel 3.1 only) (non-financial / pension-scheme / pension
# default-fund-contribution). "financial" is excluded — it keeps alpha = 1.4.
# engine/ccr/pipeline_adapter.py membership-tests ``counterparty_type`` against
# this set so the category strings are not inlined in engine scope.
CCR_ALPHA_CARVE_OUT_COUNTERPARTY_TYPES = {
    "non_financial",
    "pension_scheme",
    "pension_default_comp",
}

# P8.5 extension: "CCR_DERIVATIVE" / "CCR_SFT" tag exposures originated by
# the SA-CCR pipeline (CRR Art. 271). They flow through the same exposure
# row model as on-balance-sheet items but are routed into the dedicated CCR
# stages downstream.
# MR_ISSUED (P2.30): CRR Annex I Row 3 — "other" issued medium-risk OBS items
# (performance bonds, bid bonds, warranties, standby LCs not direct credit
# substitutes). Same 50% SA CCF as MR (Row 4 NIF/RUF commitments) but routed
# separately so Row 3 issued contingents are distinguishable from Row 4
# commitments.
VALID_RISK_TYPES_INPUT = {
    "FR",
    "FRC",
    "MR",
    "MR_ISSUED",
    "OC",
    "MLR",
    "LR",
    "CCR_DERIVATIVE",
    "CCR_SFT",
}

# Lowercase synonyms accepted on input for the risk_type column. Maps every
# permitted spelling (short code or full name) to its canonical uppercase
# form in VALID_RISK_TYPES_INPUT. Consumed by the CCF builders in
# data/tables/ccf.py so risk_type matching is case-insensitive and accepts
# both "FR" and "full_risk" style inputs.
RISK_TYPE_SYNONYMS: dict[str, str] = {
    "fr": "FR",
    "full_risk": "FR",
    "frc": "FRC",
    "full_risk_commitment": "FRC",
    "mr": "MR",
    "medium_risk": "MR",
    "mr_issued": "MR_ISSUED",
    "medium_risk_issued": "MR_ISSUED",
    "oc": "OC",
    "other_commit": "OC",
    "mlr": "MLR",
    "medium_low_risk": "MLR",
    "lr": "LR",
    "low_risk": "LR",
}

# The domain actually ACCEPTED on the ``risk_type`` / ``underlying_risk_type``
# input columns: the canonical codes plus every documented synonym above.
#
# This is the constraint set, deliberately wider than ``VALID_RISK_TYPES_INPUT``
# (which stays the canonical output vocabulary). ``validate_column_values``
# lower-cases both sides, so a short code like ``"fr"`` was already accepted —
# but the long forms were not, and a preparer writing the documented
# ``"full_risk"`` got a DQ006 while the CCF builders resolved it correctly to
# 100%. An error that fires on input the engine handles perfectly is worse than
# no error at all: DQ006 is the same code that carries the genuinely
# unrecognised case, so a false positive on documented spellings trains readers
# to ignore the true ones (P1.354).
VALID_RISK_TYPES_ACCEPTED = VALID_RISK_TYPES_INPUT | set(RISK_TYPE_SYNONYMS)

# Risk types that only the ENGINE mints, on the rows its counterparty-credit-risk
# stages build: ``CCR_DERIVATIVE`` (SA-CCR netting sets), ``CCR_SFT`` (FCCM SFT
# netting sets), ``CCR_DEFAULT_FUND`` (CCP default-fund contributions) and
# ``SETTLEMENT_FAILED_TRADE`` (failed trades; both ``engine/stages/ccr.py``). They
# are canonical OUTPUT vocabulary, not a lending category: on a loans /
# contingents / facilities row they routed the item to a CCR treatment while it
# was still priced at a CCF on its nominal amount (review finding CC-19). The
# exposure value of a derivative or an SFT comes from the CCR methods or the
# FCCM, never from an Annex I / Table A1 CCF (CRR Art. 111(2); PS1/26 Art. 111(2)
# / (2A)). A lending table carrying one draws DQ023 (``contracts/validation.py``);
# what the hierarchy stage does with the value is
# :data:`DISREGARDED_ENGINE_ONLY_RISK_TYPES`.
ENGINE_ONLY_RISK_TYPES: frozenset[str] = frozenset(
    {"CCR_DERIVATIVE", "CCR_SFT", "CCR_DEFAULT_FUND", "SETTLEMENT_FAILED_TRADE"}
)

# The engine-only tags the hierarchy stage DISREGARDS on a lending row
# (``engine/hierarchy/unify.py``): the two CCR routing tags. Every treatment they
# select - the Basel 3.1 ``standardised_ccr`` label, the repo-style 0.5-year CRR
# F-IRB maturity and the sub-1-year maturity-floor waiver, the QCCP trade
# exemption from the Art. 121(6) sovereign floor, the C 07.00 CCR rows - is one
# the row is not priced under, and none raises its capital, so removing them
# cannot lower RWA. The two OWN-FUNDS tags are reported (DQ023) but HONOURED:
# ``CCR_DEFAULT_FUND`` / ``SETTLEMENT_FAILED_TRADE`` select the SA chain's 1250%
# own-funds conversion (``engine/sa/risk_weights.py``), the weight such a row
# carried before CC-19, and disregarding them would cut its SA RWA - and the Basel
# 3.1 output floor's SA-equivalent - by up to 92%, an RWA reduction no rule text
# or owner decision makes.
DISREGARDED_ENGINE_ONLY_RISK_TYPES: frozenset[str] = frozenset({"CCR_DERIVATIVE", "CCR_SFT"})

#: The input amounts ``engine/fx`` rebases to the reporting currency, per raw
#: table, read by ``contracts/validation.py::_validate_missing_fx_rates`` to
#: report (DQ020) the rows whose
#: currency has no rate into ``base_currency`` and therefore pass through 1:1
#: (review finding RC-11). Each table's ``currency`` column is the one the
#: converter joins on; a facility's currency is its undrawn rows' currency.
FX_CONVERTED_AMOUNT_COLUMNS: dict[str, tuple[str, ...]] = {
    "loans": ("drawn_amount", "interest"),
    "contingents": ("nominal_amount",),
    "facilities": ("limit",),
    "collateral": ("market_value",),
    "guarantees": ("amount_covered",),
    "provisions": ("amount",),
    "equity_exposures": ("carrying_value",),
}

# What the hierarchy stage rewrites a DISREGARDED engine-only risk type on a lending
# row to: this prefix + the upper-cased value (``"DQ023:CCR_SFT"``). Deliberately NOT null.
# An explicit but unrecognised risk type outranks ``obs_product`` and takes the CCF
# residual (``engine/ccf.py``), exactly as the tag did before; nulling it would let
# ``obs_product`` re-price the row. The prefix removes ONLY the CCR routing, which
# keys on the exact tag, and leaves the supplied value readable in the output.
DISREGARDED_RISK_TYPE_PREFIX = "DQ023:"

# The domain accepted on a LENDING table's ``risk_type`` / ``underlying_risk_type``:
# every accepted spelling except the engine-only tags above. A value outside it is
# DQ006, except an engine-only tag, which is reported once, as DQ023.
LENDING_RISK_TYPES_ACCEPTED = VALID_RISK_TYPES_ACCEPTED - ENGINE_ONLY_RISK_TYPES

# CRR Annex I paras 1-4 / PS1/26 Art. 111(1) Table A1: canonical normalised OBS
# *product* keys accepted on the ``obs_product`` column. Each maps, via the
# REGIME-SPECIFIC ``obs_product_to_risk_type`` CategoryMap in
# ``rulebook/packs/{crr,b31}.py``, to a risk_type bucket. The two maps differ —
# CRR Annex I 2(a)/2(b)(i) puts plain documentary credits and shipping / customs /
# tax bonds in medium risk (50%) where Table A1 row 6 gives them 20% (CM-07).
# Distinct from the free-text ``product_type``. Every member must map in BOTH
# packs (``tests/unit/test_ccf_obs_product_regime_map.py``): DQ016 tests only
# the ABSENCE of a product, so an unmapped member would price on the residual
# with no warning.
VALID_OBS_PRODUCTS = {
    # Full risk / Table A1 row 1 (credit substitutes)
    "ACCEPTANCE",
    "FINANCIAL_GUARANTEE",
    "AVAL",
    "ENDORSEMENT",
    "STANDBY_LC_CREDIT_SUBSTITUTE",
    # Full-risk commitments / Table A1 row 2(a): transactions with recourse
    "FACTORING_FACILITY",
    "INVOICE_DISCOUNT_FACILITY",
    # Trade finance: documentary credits issued or confirmed (CRR medium risk,
    # B31 row 6(a)); shipment-collateralised / self-liquidating (both 20%)
    "DOCUMENTARY_CREDIT",
    "DOCUMENTARY_CREDIT_SHIPMENT_SECURED",
    "TRADE_LC",
    # Shipping guarantees, customs and tax bonds (CRR 2(b)(i) 50%, B31 row 6(d) 20%)
    "SHIPPING_GUARANTEE",
    "CUSTOMS_BOND",
    "TAX_BOND",
    # Warranties / performance-type guarantees, non-credit-substitute SBLCs (20%)
    "PERFORMANCE_BOND",
    "WARRANTY",
    "TENDER_BOND",
    "BID_BOND",
    "ADVANCE_PAYMENT_GUARANTEE",
    "RETENTION_GUARANTEE",
    "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
}

# Lowercase synonyms accepted on input for the obs_product column. Maps every
# permitted spelling to its canonical uppercase form in VALID_OBS_PRODUCTS.
# Consumed by engine/ccf.py::build_product_to_risk_type_expr so product
# matching is case-insensitive. Mirrors RISK_TYPE_SYNONYMS in shape.
OBS_PRODUCT_SYNONYMS: dict[str, str] = {
    "acceptance": "ACCEPTANCE",
    "bankers_acceptance": "ACCEPTANCE",
    "financial_guarantee": "FINANCIAL_GUARANTEE",
    "aval": "AVAL",
    "endorsement": "ENDORSEMENT",
    "standby_lc_credit_substitute": "STANDBY_LC_CREDIT_SUBSTITUTE",
    "standby_lc_financial": "STANDBY_LC_CREDIT_SUBSTITUTE",
    "sblc_financial": "STANDBY_LC_CREDIT_SUBSTITUTE",
    "factoring_facility": "FACTORING_FACILITY",
    "factoring": "FACTORING_FACILITY",
    "invoice_discount_facility": "INVOICE_DISCOUNT_FACILITY",
    "invoice_discounting": "INVOICE_DISCOUNT_FACILITY",
    "documentary_credit": "DOCUMENTARY_CREDIT",
    "doc_credit": "DOCUMENTARY_CREDIT",
    "documentary_credit_shipment_secured": "DOCUMENTARY_CREDIT_SHIPMENT_SECURED",
    "self_liquidating_dc": "DOCUMENTARY_CREDIT_SHIPMENT_SECURED",
    "trade_lc": "TRADE_LC",
    "shipping_guarantee": "SHIPPING_GUARANTEE",
    "customs_bond": "CUSTOMS_BOND",
    "tax_bond": "TAX_BOND",
    "performance_bond": "PERFORMANCE_BOND",
    "perf_bond": "PERFORMANCE_BOND",
    "warranty": "WARRANTY",
    "tender_bond": "TENDER_BOND",
    "bid_bond": "BID_BOND",
    "advance_payment_guarantee": "ADVANCE_PAYMENT_GUARANTEE",
    "retention_guarantee": "RETENTION_GUARANTEE",
    "standby_lc_non_credit_substitute": "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
    "standby_lc_performance": "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
    "sblc_performance": "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
}

# The domain actually ACCEPTED on the ``obs_product`` input column: canonical
# keys plus every documented synonym. Same reasoning as VALID_RISK_TYPES_ACCEPTED
# (P1.354): ``validate_column_values`` lower-cases both sides, so the documented
# ``bankers_acceptance`` / ``perf_bond`` / ``doc_credit`` drew a DQ006 while the
# CCF stage priced them correctly (CM-12).
VALID_OBS_PRODUCTS_ACCEPTED = VALID_OBS_PRODUCTS | set(OBS_PRODUCT_SYNONYMS)

VALID_BS_TYPES = {"ONB", "OFB"}

VALID_CHILD_TYPES = {"facility", "loan", "contingent"}

# Allowed values for ``RATINGS_SCHEMA.scope_type`` — identifies which exposure a
# short-term rating row attaches to. Mirrors VALID_CHILD_TYPES but kept as a
# distinct set because the two concepts (facility-mapping child type vs rating
# scope) are independent contracts. Null is also valid (counterparty-wide).
VALID_RATING_SCOPE_TYPES = {"facility", "loan", "contingent"}

VALID_MODEL_PERMISSION_APPROACHES = {
    "foundation_irb",
    "advanced_irb",
    "slotting",
    # "standardised" permits an IRB-permissioned firm to route an exposure class
    # to SA under a permanent partial use (CRR Art. 150(1)) or sequential roll-out
    # (CRR Art. 148) permission; the legal basis is carried in ``ppu_reason``.
    "standardised",
}

# Allowed values for ``model_permissions.ppu_reason`` — the legal basis for an
# SA-routed (approach="standardised") permission. CRR Art. 150(1)(a)-(j) permanent
# partial use conditions, the PS1/26 Art. 150(1)(k) and (l) ones, and Art. 148
# sequential IRB roll-out. Mirrors the PpuReason enum (domain/enums.py); null is
# also valid (plain SA fallback).
VALID_PPU_REASONS = {
    "art_150_1_a",
    "art_150_1_b",
    "art_150_1_c",
    "art_150_1_d",
    "art_150_1_e",
    "art_150_1_f",
    "art_150_1_g",
    "art_150_1_h",
    "art_150_1_i",
    "art_150_1_j",
    "art_150_1_k_i",
    "art_150_1_k_ii",
    "art_150_1_k_iii",
    "art_150_1_l_i",
    "art_150_1_l_ii",
    "art_148_rollout",
}

VALID_CIU_APPROACHES = {"look_through", "mandate_based", "fallback"}

# CRR Art. 244 (traditional) vs Art. 245 (synthetic) — see
# SECURITISATION_ALLOCATION_SCHEMA. Carried for future use; phase 1 trusts
# the firm's classification without validation of the underlying transfer.
VALID_TRANSFER_TYPES = {"traditional", "synthetic"}

# Native source table per exposure_reference on securitisation_allocations.
VALID_SECURITISATION_EXPOSURE_TYPES = {"loan", "contingent", "facility"}

# =============================================================================
# TABLE REGISTRY
# =============================================================================
#
# Maps the RawDataBundle frame name a validator sees to the ColumnSpec schema
# that declares it. The input-domain gate (contracts/validation.py) resolves a
# table's declared domains through this map, and
# ``scripts/check_input_domains.py`` uses it to prove that every schema
# carrying a declared domain is actually REACHED by the gate — a declaration
# nothing reads is guard-shaped code that reads as coverage, which is the
# failure arch_check check 20 exists to stop on the function side.
#
# Nested CCR / SFT tables are named with their bundle path (``ccr.trades``)
# because ``RawDataBundle.ccr`` / ``.sft`` are composites, not frames.
TABLE_SCHEMAS: dict[str, dict[str, ColumnSpec]] = {
    "facilities": FACILITY_SCHEMA,
    "loans": LOAN_SCHEMA,
    "contingents": CONTINGENTS_SCHEMA,
    "counterparties": COUNTERPARTY_SCHEMA,
    "collateral": COLLATERAL_SCHEMA,
    "collateral_links": COLLATERAL_LINK_SCHEMA,
    "guarantees": GUARANTEE_SCHEMA,
    "provisions": PROVISION_SCHEMA,
    "ratings": RATINGS_SCHEMA,
    "specialised_lending": SPECIALISED_LENDING_SCHEMA,
    "equity_exposures": EQUITY_EXPOSURE_SCHEMA,
    "ciu_holdings": CIU_HOLDINGS_SCHEMA,
    "fx_rates": FX_RATES_SCHEMA,
    "facility_mappings": FACILITY_MAPPING_SCHEMA,
    "org_mappings": ORG_MAPPING_SCHEMA,
    "lending_mappings": LENDING_MAPPING_SCHEMA,
    "model_permissions": MODEL_PERMISSIONS_SCHEMA,
    "securitisation_allocations": SECURITISATION_ALLOCATION_SCHEMA,
    "securitisation_positions": SECURITISATION_POSITION_SCHEMA,
    "reporting_entities": REPORTING_ENTITY_SCHEMA,
    "book_entity_mappings": BOOK_ENTITY_MAPPING_SCHEMA,
    "cva_counterparties": CVA_COUNTERPARTY_SCHEMA,
    "cva_hedges": CVA_HEDGE_SCHEMA,
    "ccr.trades": TRADE_SCHEMA,
    "ccr.netting_sets": NETTING_SET_SCHEMA,
    "ccr.margin_agreements": MARGIN_AGREEMENT_SCHEMA,
    "ccr.ccr_collateral": CCR_COLLATERAL_SCHEMA,
    "ccr.failed_trades": FAILED_TRADE_SCHEMA,
    "ccr.default_fund_contributions": DF_CONTRIBUTION_SCHEMA,
    "sft.trades": SFT_TRADE_SCHEMA,
    "sft.collateral": SFT_COLLATERAL_SCHEMA,
}

#: What a firm can state about an exposure whether it books it as a loan, a contingent
#: or a facility, and the engine prices the same way on all three: a default (CRR
#: Art. 178) and the purchased-receivables pool inputs (Art. 160(2), 160(6) and
#: 161(1)(e)-(g); the loss estimates are rates, not amounts). The hierarchy stage
#: (``unify``, ``facility_undrawn``) projects these names from each table, and
#: ``tests/integration/test_same_facts_same_capital.py`` holds the three to one answer.
FACTS_OF_ANY_EXPOSURE: tuple[str, ...] = (
    "is_defaulted",
    "purchased_receivables_subtype",
    "el_estimate",
    "el_dilution_estimate",
)

#: Columns no calculation or template reads, because they are a label, a key or a
#: pointer to the firm's own records: ``{table: {column: why nothing reads it}}``.
#: A fact that could change a figure does not belong here. Wire it, or list it in
#: :data:`NOT_APPLIED_COLUMNS` so a firm that supplies it is told.
#: ``tests/contracts/test_input_columns_reach_the_engine.py`` holds both lists to the
#: engine, in both directions.
INFORMATIONAL_COLUMNS: dict[str, dict[str, str]] = {
    "loans": {"qualification_evidence_reference": "a pointer to the firm's own file"},
    "counterparties": {
        "counterparty_name": "a label",
        "sector_code": "an industry label; the infrastructure and lending flags carry the facts",
    },
    "collateral": {
        "qualification_evidence_reference": "a pointer to the firm's own file",
        "posted_by_counterparty_reference": "who posted the item; the pledge itself is stated "
        "by the beneficiary columns",
    },
    "guarantees": {
        "is_collateralised_by_guarantor": "a description; look_through_election is what elects "
        "the PS1/26 Art. 191A(2)(e) treatment",
    },
    "provisions": {"ifrs9_stage": "an accounting label; provision_type decides the treatment"},
    "ciu_holdings": {"holding_reference": "a key that names the row in findings"},
    "reporting_entities": {"lei": "an identifier; the filing package is given its own"},
    "cva_hedges": {"cva_hedge_reference": "a key that names the row in findings"},
    "ccr.trades": {
        "is_long_settlement": "long settlement transactions take the same SA-CCR treatment",
    },
    "ccr.netting_sets": {
        "netting_agreement_type": "a label; is_legally_enforceable decides recognition",
    },
    "ccr.margin_agreements": {
        "governing_law": "a label; is_legally_enforceable decides recognition",
    },
    "ccr.failed_trades": {"instrument_class": "a label; no charge depends on it"},
}

#: Columns that state something a rule would act on and that this version accepts but
#: does not apply: ``{table: {column: what happens instead}}``. A firm that supplies a
#: value other than the default gets a DQ025 warning quoting the text, because an
#: election that is silently not honoured reads as one that was.
NOT_APPLIED_COLUMNS: dict[str, dict[str, str]] = {
    "collateral": {
        "credit_event_reduction": "the restructuring cut applies to credit protection only: "
        "set includes_restructuring on the guarantee (CRR / PS1/26 Art. 216(1))",
    },
    "ccr.trades": {
        "delta": "the supervisory delta is calculated from is_long and the option or tranche "
        "terms (CRR Art. 279a)",
        "payment_leg_index_id": "basis transactions are not put in a hedging set of their own "
        "(CRR Art. 277a(2)); the trade stays in its asset class's ordinary set",
    },
    "ccr.margin_agreements": {
        "is_segregated_im": "segregation is read from the margin itself: leave segregated "
        "posted margin out of nica (CRR Art. 272(12a))",
    },
    "ccr.ccr_collateral": {
        "haircut_override": "only the Art. 224 supervisory haircuts may be used (CRR "
        "Art. 276(1)(d))",
    },
    "ccr.failed_trades": {
        "is_repo_or_sec_lending": "the Art. 378 exclusion is not applied and the row is "
        "charged: leave repos and securities lending out of this table",
        "is_immaterial": "the Art. 379(2) 100% weight is not applied; the row takes the "
        "standard Table 2 treatment",
        "elect_cet1_deduction": "the Art. 379(3) deduction is not applied; the row keeps its "
        "1,250% weight",
        "system_wide_failure_waiver": "the Art. 380 waiver is not applied and the row is "
        "charged: leave waived trades out of this table",
    },
}

#: Property facts on ``collateral`` rows, which only a real-estate row can state: the
#: hierarchy stage reads them from ``REAL_ESTATE_COLLATERAL_TYPES`` rows alone (P1.536,
#: P1.502). Stated on any other row they are not applied, and the firm is told (DQ025).
PROPERTY_ROW_COLUMNS: tuple[str, ...] = ("property_ltv", "property_type", "is_adc")

_NO_CURRENCY = "it is read as the reporting currency, with no conversion and no mismatch"
_NO_MATURITY = (
    "an IRB exposure takes the default maturity of 2.5 years, which understates a longer one"
)
_DEBT_SECURITIES = frozenset(
    {
        *BOND_COLLATERAL_TYPES,
        "government_bond",
        "govt_bond",
        "sovereign_bond",
        "gilt",
        "corporate_bond",
        "corp_bond",
        "securitisation",
    }
)

#: The empty values the run replaces with a reading of its own: ``{table: rules}``. Each
#: was measured on 2026-12-22 by emptying the value on a priced book: capital moved and no
#: finding said so. A null that means "does not apply" does not belong here, nor does one
#: with a finding of its own (``loans.drawn_amount`` DQ001, ``facilities.limit`` HIE006,
#: ``collateral.currency`` CRM023, a missing ``risk_type`` DQ016, a missing
#: ``property_ltv`` RE006, a derivative ``notional`` CCR035 / CCR038). Read by
#: ``contracts/input_value_checks.py`` (DQ027).
UNSTATED_INPUTS: dict[str, tuple[UnstatedInput, ...]] = {
    "facilities": (
        UnstatedInput(column="currency", treatment=_NO_CURRENCY),
        UnstatedInput(
            column="maturity_date",
            treatment=_NO_MATURITY,
            unless=("effective_maturity", "facility_termination_date"),
            only_with_table="model_permissions",
        ),
    ),
    "loans": (
        UnstatedInput(column="currency", treatment=_NO_CURRENCY),
        UnstatedInput(
            column="maturity_date",
            treatment=_NO_MATURITY,
            unless=("effective_maturity",),
            only_with_table="model_permissions",
        ),
    ),
    "contingents": (
        UnstatedInput(
            column="nominal_amount",
            treatment="the item has no exposure value and adds nothing",
            understates=True,
        ),
        UnstatedInput(column="currency", treatment=_NO_CURRENCY),
        UnstatedInput(
            column="maturity_date",
            treatment=_NO_MATURITY,
            unless=("effective_maturity",),
            only_with_table="model_permissions",
        ),
    ),
    "collateral": (
        UnstatedInput(
            column="market_value",
            treatment="the item is worth nothing as protection",
            unless=("pledge_percentage",),
        ),
        UnstatedInput(
            column="residual_maturity_years",
            treatment="the security takes the haircut of the longest maturity band and is "
            "treated as outlasting the exposure",
            unless=("maturity_date",),
            only_where=("collateral_type", _DEBT_SECURITIES),
        ),
    ),
    "guarantees": (
        UnstatedInput(
            column="amount_covered",
            treatment="the guarantee covers nothing",
            unless=("percentage_covered",),
        ),
        UnstatedInput(column="currency", treatment=_NO_CURRENCY),
        UnstatedInput(
            column="maturity_date",
            treatment="the protection is treated as lasting as long as the exposure (CRR / "
            "PS1/26 Art. 238), with no maturity mismatch",
        ),
    ),
    "provisions": (
        UnstatedInput(column="amount", treatment="the provision is not taken into account"),
        UnstatedInput(column="currency", treatment=_NO_CURRENCY),
    ),
    "ratings": (
        UnstatedInput(
            column="pd",
            treatment="the rating supports no IRB treatment that needs a PD, and the "
            "exposures it covers are standardised",
            only_where=("rating_type", frozenset({"internal"})),
            only_with_table="model_permissions",
            # A pool of purchased receivables takes its PD from its loss estimate
            # (CRR / PS1/26 Art. 160(2), 160(6)); its rating row carries the model only.
            unless_exposures_state=("el_estimate", "el_dilution_estimate"),
            # Slotting reads a category, not a PD (CRR / PS1/26 Art. 153(5)).
            unless_in_table="specialised_lending",
        ),
        UnstatedInput(
            column="cqs",
            treatment="the counterparty is treated as unrated",
            only_where=("rating_type", frozenset({"external"})),
        ),
    ),
    "equity_exposures": (
        UnstatedInput(
            column="fair_value",
            treatment="the holding has no exposure value and adds nothing",
            understates=True,
            unless=("carrying_value",),
        ),
        UnstatedInput(column="currency", treatment=_NO_CURRENCY),
    ),
    "ccr.trades": (
        UnstatedInput(
            column="maturity_date",
            treatment="an interest-rate or credit trade gets no add-on, and any other trade "
            "the shortest maturity factor",
            understates=True,
        ),
    ),
    "ccr.failed_trades": (
        UnstatedInput(
            column="working_days_past_due",
            treatment="the trade is not charged",
            understates=True,
        ),
        UnstatedInput(
            column="agreed_settlement_price",
            treatment="the trade has no price difference and is not charged",
            understates=True,
            only_where=("settlement_type", frozenset({"dvp"})),
        ),
        UnstatedInput(
            column="current_market_value",
            treatment="the trade has no price difference and is not charged",
            understates=True,
            only_where=("settlement_type", frozenset({"dvp"})),
        ),
    ),
    "sft.trades": (
        UnstatedInput(
            column="notional",
            treatment="the trade has no exposure value and adds nothing",
            understates=True,
        ),
    ),
}

#: String columns that hold an ISO 4217 currency or ISO 3166 country code, by table. The
#: engine compares them with upper-case codes, so the input gate trims and upper-cases
#: them (``contracts/input_spelling.py``); ``gb`` otherwise read as a foreign country.
ISO_CODE_COLUMNS: dict[str, tuple[str, ...]] = {
    "facilities": ("currency", "funding_currency"),
    "loans": ("currency", "funding_currency"),
    "contingents": ("currency", "funding_currency"),
    "counterparties": ("country_code", "borrower_income_currency", "local_currency"),
    "collateral": ("currency", "property_country_code"),
    "guarantees": ("currency",),
    "provisions": ("currency",),
    "equity_exposures": ("currency",),
    "fx_rates": ("currency_from", "currency_to"),
    "ccr.trades": ("currency", "currency_leg2"),
    "ccr.ccr_collateral": ("currency",),
    "sft.trades": ("currency",),
    "sft.collateral": ("currency",),
}

#: Natural key per table — the column whose value NAMES the offending row in a
#: domain-violation error. Absent for tables with no single-column identity
#: (the mapping tables); the gate then reports one aggregate error per column
#: rather than skipping the table.
TABLE_KEY_COLUMNS: dict[str, str] = {
    "facilities": "facility_reference",
    "loans": "loan_reference",
    "contingents": "contingent_reference",
    "counterparties": "counterparty_reference",
    "collateral": "collateral_reference",
    "collateral_links": "collateral_reference",
    "guarantees": "guarantee_reference",
    "provisions": "provision_reference",
    "ratings": "rating_reference",
    "specialised_lending": "counterparty_reference",
    "equity_exposures": "exposure_reference",
    "ciu_holdings": "holding_reference",
    "fx_rates": "currency_from",
    "securitisation_allocations": "exposure_reference",
    "securitisation_positions": "position_reference",
    "cva_counterparties": "counterparty_reference",
    "cva_hedges": "cva_hedge_reference",
    "ccr.trades": "trade_id",
    "ccr.netting_sets": "netting_set_id",
    "ccr.margin_agreements": "margin_agreement_id",
    "ccr.ccr_collateral": "ccr_collateral_reference",
    "ccr.failed_trades": "failed_trade_id",
    "ccr.default_fund_contributions": "contribution_id",
    "sft.trades": "trade_id",
    "sft.collateral": "sft_collateral_reference",
}

#: Input tables whose natural key must identify AT MOST ONE input row, and the
#: column or columns that key lives in. Read by
#: ``contracts/validation.py::validate_duplicate_keys``.
#:
#: Deliberately NOT derived from :data:`TABLE_KEY_COLUMNS`, which answers a
#: different question — *which column NAMES the offending row in an error* —
#: and includes columns that are legitimately repeated: ``fx_rates`` is keyed
#: there on ``currency_from`` (one row per currency PAIR). Uniqueness is a
#: separate claim about each table and is stated separately.
#:
#: The tables listed are those where a repeat is silent data loss or silent
#: double-counting rather than a fan-out an operator would notice:
#:
#: - ``loans`` / ``contingents`` / ``facilities`` — the exposure tables. The
#:   model-permission join de-duplicates on ``exposure_reference``
#:   (``engine/classify/permissions.py``) to stop a fan-out when several
#:   permissions match, and in doing so collapses genuine duplicate INPUT rows:
#:   three input loan rows produce two output rows, and the missing row's
#:   capital simply leaves the portfolio total.
#: - ``counterparties`` — the opposite direction. A repeated obligor MULTIPLIES
#:   every exposure that joins to it (``attach_counterparty_rating`` is a plain
#:   left join), double-counting capital. This is the exposure-table analogue of
#:   the ``org_mappings`` duplicate-child fan-out that ``DQ004`` already reports
#:   from ``engine/hierarchy/graph.py``.
#: - ``collateral`` — one item of collateral per reference (review CL-03,
#:   P1.444). The collateral row states the item's finite value once; a pledge
#:   backing several exposures is split through ``collateral_links``
#:   (:data:`COLLATERAL_LINK_SCHEMA`), whose repeats are legal and checked on
#:   the link triple (``CRM011``). A repeated collateral row is applied once
#:   per row, so an item supplied at its full value on two rows protects two
#:   exposures in full — the double-counting PS1/26 Art. 193(7)(b) forbids.
#:   Only the CRM link allocator's value split repairs it (splitting enabled,
#:   the default, and ``collateral_links`` names the item: valued once, at the
#:   smallest stated value). Real-estate property attributes (LTV, property
#:   type, property coverage, loan split — read per row in the hierarchy stage,
#:   which never reads ``collateral_links``) and third-party deposits (taken out
#:   of the collateral frame before the allocator runs) are still applied once
#:   per row even when links name the item.
#:   The finding names the collateral, never an exposure
#:   (``contracts/errors.py::duplicate_collateral_reference_error``). Null
#:   references (e.g. a life-insurance policy row) are not keys and stay legal.
#:
#: - ``specialised_lending`` (one slotting row per obligor), ``equity_exposures``,
#:   ``ciu_holdings`` (one row per fund and holding), and the derivative, SFT and
#:   failed-trade tables: nothing de-duplicates these, so a row supplied twice is
#:   counted twice (an equity holding, a trade) or multiplies what joins to it (a
#:   slotting row, a netting set). Each was measured silent on 2026-12-22.
#:
#: ``guarantees`` is deliberately absent: rows sharing a ``guarantee_reference``
#: are ONE contract with one cap (the pool / aggregate-cap form, Art. 233(1)),
#: valued once by ``engine/crm/protection_value.py``; inconsistent sharing is
#: reported there as ``CRM028``, not as a duplicate key. The contrast with
#: ``collateral`` is the documented contract: a shared ``guarantee_reference``
#: is the pool form, while a shared ``collateral_reference`` is no documented
#: form at all (the M:N form is ``collateral_links``).
TABLE_UNIQUE_KEYS: dict[str, tuple[str, ...]] = {
    "loans": ("loan_reference",),
    "contingents": ("contingent_reference",),
    "facilities": ("facility_reference",),
    "counterparties": ("counterparty_reference",),
    "collateral": ("collateral_reference",),
    "specialised_lending": ("counterparty_reference",),
    "equity_exposures": ("exposure_reference",),
    "ciu_holdings": ("fund_reference", "holding_reference"),
    "ccr.trades": ("trade_id",),
    "ccr.netting_sets": ("netting_set_id",),
    "ccr.margin_agreements": ("margin_agreement_id",),
    "ccr.ccr_collateral": ("ccr_collateral_reference",),
    "ccr.failed_trades": ("failed_trade_id",),
    "ccr.default_fund_contributions": ("contribution_id",),
    "sft.trades": ("trade_id",),
    "sft.collateral": ("sft_collateral_reference",),
}

#: The :data:`TABLE_UNIQUE_KEYS` tables whose key names an obligor, so the finding goes
#: on ``counterparty_reference``; and those whose repeated row is counted, or joined,
#: once per row (their finding says so: ``errors.py::repeated_input_row_error``).
OBLIGOR_KEYED_TABLES = frozenset({"counterparties", "specialised_lending"})
TABLES_COUNTED_PER_ROW = frozenset(
    {
        "specialised_lending",
        "equity_exposures",
        "ciu_holdings",
        "ccr.trades",
        "ccr.netting_sets",
        "ccr.margin_agreements",
        "ccr.ccr_collateral",
        "ccr.failed_trades",
        "ccr.default_fund_contributions",
        "sft.trades",
        "sft.collateral",
    }
)

#: The exposure_reference NAMESPACES: every input whose key becomes an exposure
#: row's ``exposure_reference``, as ``bundle_frames`` key -> (key column, prefix
#: the engine puts on it). Read by ``contracts/validation.py::
#: validate_duplicate_keys``: a reference claimed by more than one namespace is
#: DQ019 (review finding RC-10). ``TABLE_UNIQUE_KEYS`` above states uniqueness
#: per table only, so a loan and a contingent sharing a reference were plausible
#: input — and every join keyed on the bare reference merged them (the IRB
#: model-permission de-duplication kept one; a guarantee on one covered both).
#:
#: The prefixed entries are the engine-minted rows: ``ccr__<netting_set_id>`` for
#: SA-CCR (``engine/ccr/pipeline_adapter.py``) and FCCM SFT
#: (``engine/sft/fccm.py``) netting sets, ``ft__`` / ``dfc__`` for failed trades
#: and CCP default-fund contributions (``engine/stages/ccr.py``). A facility's
#: undrawn rows are the one minted family not listed here, because their
#: reference is the facility's PLUS a suffix: see
#: :data:`FACILITY_UNDRAWN_REFERENCE_INFIX`. A ``facilities`` reference is not an
#: exposure reference at all — ``facility_reference == loan_reference`` is a
#: legitimate pattern (``engine/hierarchy/unify.py::_join_facility_metadata``).
EXPOSURE_REFERENCE_NAMESPACES: dict[str, tuple[str, str]] = {
    "loans": ("loan_reference", ""),
    "contingents": ("contingent_reference", ""),
    "equity_exposures": ("exposure_reference", ""),
    "ccr.trades": ("netting_set_id", "ccr__"),
    "sft.trades": ("netting_set_id", "ccr__"),
    "ccr.failed_trades": ("failed_trade_id", "ft__"),
    "ccr.default_fund_contributions": ("contribution_id", "dfc__"),
}

#: The namespaces whose minted rows are OWN-FUNDS LINES, not credit exposures:
#: settlement risk (CRR Art. 378-380) and CCP default-fund contributions (CCR
#: (CRR) Part Art. 307-310). The CRM stage cuts them out before any collateral,
#: guarantee or provision is matched (``engine/crm/own_funds_lines.py``), so a
#: beneficiary pointer at one reaches nothing.
OWN_FUNDS_LINE_NAMESPACES = frozenset({"ccr.failed_trades", "ccr.default_fund_contributions"})

#: The infix of every engine-minted facility-undrawn reference:
#: ``<facility_reference>_UNDRAWN`` plus an optional ``_<sub>`` / ``_RESIDUAL``
#: (MOF waterfall) or ``@<member>`` (Facility Share) suffix
#: (``engine/hierarchy/facility_undrawn.py``). A loan / contingent / equity
#: reference of that shape for an existing facility claims the minted namespace
#: too (DQ019).
FACILITY_UNDRAWN_REFERENCE_INFIX = "_UNDRAWN"

#: The separator the hierarchy stage puts between a colliding loan / contingent
#: reference and its exposure type when it keeps the rows apart
#: (``engine/hierarchy/namespace.py``): ``X1`` -> ``X1#loan`` / ``X1#contingent``.
#: DQ019's message names the re-keyed references with it.
EXPOSURE_REFERENCE_QUALIFIER = "#"

#: Declared referential links, keyed by the REFERENCING table. Read generically
#: by ``contracts/validation.py::validate_referential_integrity``.
#:
#: The first family is the OBLIGOR links — the ones whose failure silently
#: re-prices the exposure. Every counterparty-attribute join in the hierarchy stage is
#: ``how="left"`` and must stay that way (dropping the row would lose its
#: capital outright), so an unresolvable obligor produces a fully populated
#: result row carrying the fallback treatment named in each ``reason`` below.
#:
#: The second family is the PROTECTION links (P5.52): the
#: ``beneficiary_type`` / ``beneficiary_reference`` pairs on ``collateral`` /
#: ``guarantees`` / ``provisions`` (a :class:`PolymorphicForeignKey` each, built
#: from the levels below) and the guarantor link ``guarantees.guarantor``. Their
#: failure does not re-price an exposure, it silently withdraws relief from it:
#: the item matches no exposure and the run reports a populated table. Each
#: table carries its OWN declaration, because the tables share a vocabulary
#: (:data:`VALID_BENEFICIARY_TYPES`) but not a resolution:
#:
#: - A direct type resolves against loans AND contingents. The CRM stage joins a
#:   direct pointer on the unified ``exposure_reference`` whatever the type says,
#:   so a ``loan``-typed pointer at a contingent IS applied; only at a reference
#:   two exposure namespaces share (DQ019) does the type decide, because the
#:   hierarchy stage re-keys those rows AND every ``loan``- / ``contingent``-typed
#:   pointer there by type (``ReferenceTarget.exposure_type``). Such a pointer
#:   reaches only the row of its own type, never an engine-minted row of the
#:   bare name; an ``exposure``-typed or untyped one reaches only the minted rows.
#: - A null or unrecognised type is read as a direct pointer on ``collateral``
#:   and dropped on ``guarantees`` / ``provisions``
#:   (``engine/kernels/allocation.py::beneficiary_level_expr``).
#: - ``guarantee`` is a level of ``collateral`` only (the Art. 191A(2)(e)(i)
#:   look-through re-anchors collateral pledged to a guarantee). Guarantees and
#:   provisions drop it, so there it is reported, not passed (Art. 214
#:   counter-guarantees: P7.29). The level checks the REFERENCE, not the
#:   election: the item is re-anchored only where that guarantee elects
#:   ``funded_only``; under any other election the firm takes the guarantee
#:   alone (PS1/26 Art. 191A(2)(e), last sentence), so the item reaching no
#:   exposure is the treatment, not a broken link.
#: - A collateral item listed in ``collateral_links`` is allocated by its links,
#:   not its own pair, while link splitting is on (``SupersedingTable``); its
#:   links are CRM010's to check. A linked REAL-ESTATE item's property
#:   attributes are read through the links too (P1.450,
#:   ``engine/hierarchy/re_links.py::expand_real_estate_links``). The steps in
#:   :data:`_COLLATERAL_OWN_PAIR_READERS` still read the item's own pair, so
#:   the items they read stay checked.
#:
#: The M:N ``collateral_links`` table reads the same machinery through
#: :data:`COLLATERAL_LINK_BENEFICIARY` but reports under its own code (CRM010,
#: ``validation.py::validate_collateral_links``), so it is not listed here.
#:
#: The direct level: an input loan or contingent, or a credit-exposure row the
#: engine mints into the same ``exposure_reference`` space, which the direct join
#: reaches as well. Two kinds of minted row count. One is a facility's undrawn
#: rows, but only those the input shows the engine will mint
#: (``ReferenceTarget.requires_headroom``): ``<facility>_UNDRAWN`` for a root or
#: standalone facility whose limit exceeds what its loans and contingents use;
#: ``<facility>_UNDRAWN@<member>`` per member of a Facility Share in its place;
#: ``<root>_UNDRAWN_<sub>`` / ``<root>_UNDRAWN_RESIDUAL`` for a Multiple Option
#: Facility's sub-lines and residual while its headroom reaches them. So a
#: pointer at a fully drawn facility's undrawn row reaches nothing and is
#: reported. The other, for the collateral, guarantee and provision TABLES, is a derivative or
#: SFT netting set (``ccr__<netting_set_id>``). A guarantee or provision at a
#: ``ccr__`` row is applied; collateral there mitigates nothing (CRR
#: Art. 223(5A) / PS1/26 Art. 191A(4)) and the CRM stage says so itself (CRM025),
#: so it is not reported twice. The OWN-FUNDS namespaces
#: (:data:`OWN_FUNDS_LINE_NAMESPACES`: ``ft__`` / ``dfc__``) are not targets — the
#: CRM stage gives those rows nothing, so a pointer at one is an orphan. Equity
#: exposures are not listed: they never enter the CRM stage.
_INPUT_EXPOSURE_TARGETS = (
    ReferenceTarget(table="loans", column="loan_reference", exposure_type="loan"),
    ReferenceTarget(table="contingents", column="contingent_reference", exposure_type="contingent"),
)
_UNDRAWN_EXPOSURE_TARGET = ReferenceTarget(
    table="facilities",
    column="facility_reference",
    suffix=FACILITY_UNDRAWN_REFERENCE_INFIX,
    requires_headroom=True,
)
_NETTING_SET_TARGETS = tuple(
    ReferenceTarget(table=namespace, column=key_column, prefix=prefix)
    for namespace, (key_column, prefix) in EXPOSURE_REFERENCE_NAMESPACES.items()
    if prefix and namespace not in OWN_FUNDS_LINE_NAMESPACES
)
_DIRECT_BENEFICIARY_LEVEL = ReferenceLevel(
    values=frozenset(DIRECT_BENEFICIARY_TYPES),
    targets=(*_INPUT_EXPOSURE_TARGETS, *_NETTING_SET_TARGETS, _UNDRAWN_EXPOSURE_TARGET),
)
#: The direct level of a ``collateral_links`` row: no netting sets. The link
#: allocator sizes each beneficiary's demand on the loan-table pooling basis,
#: where a CCR row demands nothing (CRR Art. 223(5A) / PS1/26 Art. 191A(4)), so a
#: link there is spent on nothing — and, unlike a collateral-table pointer, no
#: CRM025 says so. CRM010 reports it, as it did before P5.52.
_LINK_DIRECT_BENEFICIARY_LEVEL = ReferenceLevel(
    values=frozenset(DIRECT_BENEFICIARY_TYPES),
    targets=(*_INPUT_EXPOSURE_TARGETS, _UNDRAWN_EXPOSURE_TARGET),
)
#: The facility level joins the exposures' ``parent_facility_reference``, which
#: ``facility_mappings`` supplies — so a facility named only as a mapping parent
#: (its ``facilities`` row missing) still has children to spread an item over.
_FACILITY_BENEFICIARY_LEVEL = ReferenceLevel(
    values=frozenset({"facility"}),
    targets=(
        ReferenceTarget(table="facilities", column="facility_reference"),
        ReferenceTarget(table="facility_mappings", column="parent_facility_reference"),
    ),
)
_COUNTERPARTY_BENEFICIARY_LEVEL = ReferenceLevel(
    values=frozenset({"counterparty"}),
    targets=(ReferenceTarget(table="counterparties", column="counterparty_reference"),),
)
_GUARANTEE_BENEFICIARY_LEVEL = ReferenceLevel(
    values=frozenset({"guarantee"}),
    targets=(ReferenceTarget(table="guarantees", column="guarantee_reference"),),
)
#: The levels every pro-rata CRM consumer resolves: direct, facility, counterparty.
_EXPOSURE_BENEFICIARY_LEVELS = (
    _DIRECT_BENEFICIARY_LEVEL,
    _FACILITY_BENEFICIARY_LEVEL,
    _COUNTERPARTY_BENEFICIARY_LEVEL,
)

#: The steps that read a collateral item's OWN pair although ``collateral_links``
#: lists it. The link allocator expands a listed item at CRM step 3.7. A step that
#: reads the collateral table before that, or takes the row out of the frame the
#: allocator sees, and does not read the links, is named here, so the item's own
#: pair is checked with that step's reason.
#:
#: There is one, the third-party-deposit split. The two others read a listed item
#: through its links: the hierarchy stage's property enrichment (P1.450,
#: ``engine/hierarchy/re_links.py::expand_real_estate_links``; it reads
#: ``real_estate`` items only, P1.502) and the own-issue gate (P1.501,
#: ``engine/crm/own_issue.py``).
#:
#: A ``collateral_links`` row naming a third-party deposit is not used, because the
#: deposit has left the frame the allocator expands - the CRM stage drops the row
#: and reports it as CRM032, whether or not the pair resolves (P1.494, owner
#: decision 2026-11-30: own pair only), unless the reference is also stated on a
#: row that is not a deposit (DQ004), whose split keeps the links.
_COLLATERAL_OWN_PAIR_READERS = (
    OwnPairReader(
        when=(
            RowTest(
                column="collateral_type",
                values=frozenset(THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES),
            ),
            RowTest(column="held_by_counterparty_reference"),
        ),
        reason=(
            "A deposit held at a third party is taken out of the collateral before "
            "the links are expanded and is treated as a guarantee by the holder on "
            "the exposures this pair names only (CRR / PS1/26 Art. 232(1); "
            "engine/crm/third_party_deposit.py). Its links are never used, so a "
            "pair that names no exposure gives the deposit no relief, and a pair "
            "naming one exposure gives it to that one only. The CRM stage reports the "
            "unused links as CRM032."
        ),
    ),
)

TABLE_FOREIGN_KEYS: dict[str, tuple[Reference, ...]] = {
    "loans": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 112 / PS1/26 Art. 112 — the SA exposure class, and "
                "therefore the risk weight, is a property of the OBLIGOR, not of "
                "the exposure. A loan whose counterparty_reference resolves to no "
                "counterparty row keeps every obligor attribute null, classifies "
                "to 'other' and takes the 100% fallback weight. Measured on CRR, "
                "one GBP 1,000,000 senior loan: a CQS 6 corporate is Art. 122 "
                "150% = GBP 1,500,000 and the fallback returns GBP 1,000,000, a "
                "33.3% understatement; a CQS 1 corporate is 20% = GBP 200,000 and "
                "the same fallback returns GBP 1,000,000, a 5x overstatement. The "
                "defect is not conservative in either direction — which face it "
                "lands on depends on the obligor nobody could find."
            ),
        ),
    ),
    "contingents": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 111(1) / Art. 112 — an off-balance-sheet item takes its "
                "CCF from its own nature and its risk weight from the obligor, so "
                "an unresolvable counterparty re-prices it exactly as it re-prices "
                "a loan (see the loans declaration for the measured figures)."
            ),
        ),
    ),
    "facilities": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 111(1) — a committed facility's undrawn headroom is a "
                "synthesised exposure in its own right (``facility_undrawn``), "
                "carrying the parent facility's obligor. An unresolvable "
                "counterparty on the facility therefore re-prices the undrawn leg "
                "and, through the counterparty-level collateral and lending-group "
                "windows, the facility's drawn loans as well."
            ),
        ),
    ),
    "ratings": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 138 / PS1/26 Art. 138 — an ECAI assessment is used only "
                "for the obligor it was issued on. A rating row naming a "
                "counterparty that does not exist is inherited by nobody: the "
                "rating simply does not apply, and the obligor it was meant for "
                "stays UNRATED at the 100% Art. 122(2) fallback while the run "
                "reports a fully populated ratings table."
            ),
        ),
    ),
    "specialised_lending": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 153(5) / PS1/26 Art. 122B — a specialised-lending row "
                "is what routes an exposure to the slotting tables. One naming a "
                "counterparty that does not exist routes nothing: the exposures "
                "it was meant to slot stay on their ordinary corporate treatment, "
                "which for an unrated obligor is materially lighter than the "
                "Art. 153(5) supervisory categories."
            ),
        ),
    ),
    # Review CC-06: the CCR / SFT obligor links. Each synthetic CCR / SFT /
    # settlement / default-fund row takes its counterparty from these columns, so
    # an unresolvable one re-prices the row exactly as an unresolvable loan
    # obligor does — silently, before this declaration.
    "ccr.netting_sets": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 271 / Art. 274 — the SA-CCR exposure value of a netting "
                "set is risk-weighted against its counterparty. A netting set whose "
                "counterparty_reference resolves to no counterparty row reaches the "
                "SA calculator with every obligor attribute null, classifies to "
                "'other' at the 100% fallback weight, and takes alpha = 1.4."
            ),
        ),
    ),
    # Review CC-02: a CCR collateral item is netted into the netting set it names.
    "ccr.ccr_collateral": (
        ForeignKey(
            column="netting_set_id",
            parent_table="ccr.netting_sets",
            parent_column="netting_set_id",
            reason=(
                "CCR (CRR) Part Art. 275-276 — collateral enters the replacement "
                "cost and PFE multiplier of the netting set it names. An item whose "
                "netting_set_id resolves to no netting set is not recognised: "
                "received collateral gives no relief and posted collateral adds no "
                "exposure."
            ),
        ),
    ),
    "sft.trades": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 220-223 — the FCCM E* of a securities-financing "
                "transaction is risk-weighted against its counterparty. An "
                "unresolvable counterparty_reference classifies the synthetic SFT "
                "row to 'other' at the 100% fallback weight."
            ),
        ),
    ),
    "ccr.failed_trades": (
        ForeignKey(
            column="counterparty_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR Art. 378-379 — a failed trade's settlement-risk row carries "
                "its counterparty. An unresolvable counterparty_reference leaves "
                "every obligor attribute null on the synthetic row."
            ),
        ),
    ),
    "ccr.default_fund_contributions": (
        ForeignKey(
            column="ccp_reference",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CCR (CRR) Part Art. 308-309 — a default-fund contribution is "
                "attributed to its CCP. An unresolvable ccp_reference leaves every "
                "obligor attribute (including the QCCP flag) null on the synthetic "
                "row."
            ),
        ),
    ),
    # P5.52: the protection links. Each reason says what the CRM stage does with
    # the row when its link breaks; none of them re-prices the obligor.
    "collateral": (
        PolymorphicForeignKey(
            column="beneficiary_reference",
            discriminator="beneficiary_type",
            levels=(*_EXPOSURE_BENEFICIARY_LEVELS, _GUARANTEE_BENEFICIARY_LEVEL),
            fallback="exposure",
            superseded_by=SupersedingTable(
                table="collateral_links",
                key="collateral_reference",
                required=frozenset(
                    {"collateral_reference", "beneficiary_type", "beneficiary_reference"}
                ),
                switch="enable_collateral_link_splitting",
                still_read_by=_COLLATERAL_OWN_PAIR_READERS,
            ),
            reason=(
                "CRR / PS1/26 Art. 223 / Art. 230 — funded protection reduces the "
                "exposure it is pledged against (the Comprehensive Method's E*, the "
                "F-IRB LGD*). The CRM stage joins each collateral row to the "
                "exposures at the level beneficiary_type names (a null or "
                "unrecognised type is read as a direct pointer); a row whose "
                "reference names no row of that level matches no exposure, so the "
                "item gives no CRM relief to anything and the exposure it was "
                "meant to secure keeps its unsecured treatment."
            ),
        ),
    ),
    "guarantees": (
        PolymorphicForeignKey(
            column="beneficiary_reference",
            discriminator="beneficiary_type",
            levels=_EXPOSURE_BENEFICIARY_LEVELS,
            fallback=None,
            reason=(
                "CRR / PS1/26 Art. 235-236 — the covered part of an exposure takes "
                "the guarantor's risk weight (PS1/26: the Risk-Weight Substitution "
                "Method) or the guarantor's PD (the Parameter Substitution Method). The CRM "
                "stage expands each guarantee onto the exposures at the level "
                "beneficiary_type names and DROPS a row whose type is null or "
                "names no level it resolves; a row whose reference names no row of "
                "its level is expanded onto nothing. Either way the guarantee "
                "gives no substitution and the exposure keeps the obligor's own "
                "risk weight. A 'guarantee'-typed row (an Art. 214 "
                "counter-guarantee) is not resolved (P7.29): name the "
                "counter-guarantor as the guarantor directly on the exposure."
            ),
        ),
        ForeignKey(
            column="guarantor",
            parent_table="counterparties",
            parent_column="counterparty_reference",
            reason=(
                "CRR / PS1/26 Art. 235 and Art. 201 — the covered part takes the "
                "GUARANTOR's risk weight, and eligibility is a property of the "
                "guarantor. Its entity type, country and rating are joined from "
                "the counterparties table on this column (how='left'); a guarantor "
                "that resolves to no counterparty has no exposure class, so the "
                "guarantee gives no substitution and the covered part keeps the "
                "obligor's own risk weight."
            ),
        ),
    ),
    "provisions": (
        PolymorphicForeignKey(
            column="beneficiary_reference",
            discriminator="beneficiary_type",
            levels=_EXPOSURE_BENEFICIARY_LEVELS,
            fallback=None,
            reason=(
                "CRR / PS1/26 Art. 111(1) and Art. 159 — an SA exposure value is "
                "measured after specific credit risk adjustments, and under IRB the "
                "provision enters the expected-loss comparison. The CRM stage "
                "allocates each provision at the level beneficiary_type names and "
                "DROPS a row whose type is null or names no level it resolves; a "
                "row whose reference names no row of its level is allocated to "
                "nothing. Either way the provision is deducted from no exposure "
                "value and counted in no EL shortfall or excess."
            ),
        ),
    ),
}

#: The ``collateral_links`` beneficiary resolution, read by
#: ``contracts/validation.py::validate_collateral_links`` (CRM010) rather than by
#: the DQ005 gate. The link allocator (``engine/crm/link_allocation.py``) reads a
#: null or unrecognised type as a direct pointer, and it runs AFTER the
#: Art. 191A(2)(e)(i) look-through, which re-anchors the collateral table only —
#: so a ``guarantee``-typed link reaches no exposure and is not a level here. Its
#: direct level holds no netting set (:data:`_LINK_DIRECT_BENEFICIARY_LEVEL`).
COLLATERAL_LINK_BENEFICIARY = PolymorphicForeignKey(
    column="beneficiary_reference",
    discriminator="beneficiary_type",
    levels=(
        _LINK_DIRECT_BENEFICIARY_LEVEL,
        _FACILITY_BENEFICIARY_LEVEL,
        _COUNTERPARTY_BENEFICIARY_LEVEL,
    ),
    fallback="exposure",
    reason=(
        "CRR Art. 230-231 — the link allocator splits an item's finite value "
        "across the beneficiaries its links name; a link that resolves to "
        "nothing takes no share of it."
    ),
)


# Registry: maps table_name -> {column_name -> valid_values_set}
# Used by validate_bundle_values() for input validation.
COLUMN_VALUE_CONSTRAINTS: dict[str, dict[str, set[str]]] = {
    "facilities": {
        "seniority": VALID_SENIORITY,
        "risk_type": LENDING_RISK_TYPES_ACCEPTED,
        "underlying_risk_type": LENDING_RISK_TYPES_ACCEPTED,
        "obs_product": VALID_OBS_PRODUCTS_ACCEPTED,
        "purchased_receivables_subtype": VALID_PURCHASED_RECEIVABLES_SUBTYPES,
    },
    "loans": {
        "seniority": VALID_SENIORITY,
        "purchased_receivables_subtype": VALID_PURCHASED_RECEIVABLES_SUBTYPES,
        "exposure_collateral_type": VALID_SECURITY_LENT_TYPES,
    },
    "contingents": {
        "seniority": VALID_SENIORITY,
        "bs_type": VALID_BS_TYPES,
        "risk_type": LENDING_RISK_TYPES_ACCEPTED,
        "underlying_risk_type": LENDING_RISK_TYPES_ACCEPTED,
        "obs_product": VALID_OBS_PRODUCTS_ACCEPTED,
        "purchased_receivables_subtype": VALID_PURCHASED_RECEIVABLES_SUBTYPES,
        "exposure_collateral_type": VALID_SECURITY_LENT_TYPES,
    },
    "counterparties": {
        "entity_type": VALID_ENTITY_TYPES,
        "scra_grade": VALID_SCRA_GRADES,
        # PS1/26 Art. 274(2) — SA-CCR alpha carve-out discriminator (Basel 3.1 only).
        "counterparty_type": VALID_CCR_COUNTERPARTY_TYPES,
    },
    "collateral": {
        "collateral_type": VALID_COLLATERAL_TYPES,
        "property_type": VALID_PROPERTY_TYPES,
        "issuer_type": VALID_ISSUER_TYPES,
        "valuation_type": VALID_VALUATION_TYPES,
        "beneficiary_type": VALID_BENEFICIARY_TYPES,
    },
    "collateral_links": {
        "beneficiary_type": VALID_BENEFICIARY_TYPES,
    },
    "provisions": {
        "provision_type": VALID_PROVISION_TYPES,
        "beneficiary_type": VALID_BENEFICIARY_TYPES,
    },
    "ratings": {
        "rating_type": VALID_RATING_TYPES,
        "scope_type": VALID_RATING_SCOPE_TYPES,
    },
    "specialised_lending": {
        "sl_type": VALID_SL_TYPES,
        "slotting_category": VALID_SLOTTING_CATEGORIES,
        "project_phase": VALID_PROJECT_PHASES,
    },
    "equity_exposures": {
        "equity_type": VALID_EQUITY_TYPES,
        "ciu_approach": VALID_CIU_APPROACHES,
    },
    "guarantees": {
        "beneficiary_type": VALID_BENEFICIARY_TYPES,
        "protection_type": VALID_PROTECTION_TYPES,
        "look_through_election": VALID_LOOK_THROUGH_ELECTIONS,
    },
    "facility_mappings": {
        "child_type": VALID_CHILD_TYPES,
    },
    "model_permissions": {
        "approach": VALID_MODEL_PERMISSION_APPROACHES,
        "ppu_reason": VALID_PPU_REASONS,
    },
    "securitisation_allocations": {
        "exposure_type": VALID_SECURITISATION_EXPOSURE_TYPES,
        "transfer_type": VALID_TRANSFER_TYPES,
    },
    # P8.60 — BA-CVA counterparty sector / credit-quality discriminators
    # (PS1/26 CVA Part 4.4 supervisory RW table).
    "cva_counterparties": {
        "cva_rw_sector": VALID_CVA_RW_SECTORS,
        "cva_rw_rating_band": VALID_CVA_RW_RATING_BANDS,
    },
    # P8.62 — full BA-CVA hedge sector / credit-quality / correlation-band / type
    # discriminators (PS1/26 CVA Part 4.4 RW table, 4.7/4.8 hedge types, 4.10
    # r_hc correlation table).
    "cva_hedges": {
        "cva_hedge_type": VALID_CVA_HEDGE_TYPES,
        "cva_hedge_correlation_band": VALID_CVA_HEDGE_CORRELATION_BANDS,
        "cva_hedge_rw_sector": VALID_CVA_RW_SECTORS,
        "cva_hedge_rw_rating_band": VALID_CVA_RW_RATING_BANDS,
    },
    # The SA-CCR trade table. Keyed ``ccr.trades`` — the name
    # ``contracts/validation.py::bundle_frames`` registers the frame under. It was
    # keyed ``trades`` until review CC-06, which matched no frame, so every entry
    # here was dormant. The engine's conservative treatment of a missing or
    # unrecognised value is reported separately as CCR021 / CCR022.
    "ccr.trades": {
        # SFT/FCCM separation — the CCR/SFT trade discriminator.
        "transaction_type": VALID_TRANSACTION_TYPES,
        # CRR Art. 277(1) risk category.
        "asset_class": VALID_SA_CCR_ASSET_CLASSES,
        # CRR Art. 277a(1)(e) commodity hedging sets (UPPER-CASE pack keys).
        "commodity_type": VALID_SA_CCR_COMMODITY_TYPES,
        # CRR Art. 280 credit-quality keys of the credit supervisory factors.
        "credit_quality": VALID_SA_CCR_CREDIT_QUALITIES,
    },
    # SFT/FCCM separation Phase 0b — the margined-SFT MPOR floor selector. A bad
    # value would silently mis-floor the Art. 285 margin period of risk. Keyed
    # ``sft.trades`` (the bundle_frames name; ``sft_trades`` until review CC-06).
    "sft.trades": {
        "exposure_collateral_type": VALID_SECURITY_LENT_TYPES,
        "mpor_floor_category": VALID_MPOR_FLOOR_CATEGORIES,
    },
    # CRR Art. 378 / 379 — the failed-trade branch discriminator (CC-09).
    "ccr.failed_trades": {
        "settlement_type": VALID_SETTLEMENT_TYPES,
    },
    # Review CC-02 — the Art. 275(2) VM / NICA split of an SA-CCR collateral item.
    "ccr.ccr_collateral": {
        "collateral_role": VALID_CCR_COLLATERAL_ROLES,
    },
}


# =============================================================================
# STAGE-OUTPUT SCHEMAS (calculator-derived columns)
# =============================================================================
#
# Columns produced by upstream pipeline stages (HierarchyResolver, CRMProcessor,
# Classifier) and consumed by downstream calculators (SA, IRB, Equity, Slotting).
# These are NOT input columns — they are emitted mid-pipeline. Calculators call
# ``ensure_columns(lf, <STAGE>_OUTPUT_SCHEMA)`` to guarantee the columns exist
# with declared defaults before using them, which previously required dozens of
# hand-written ``if "col" not in schema.names()`` blocks per calculator.
#
# All columns here are ``required=False`` — they are produced optionally by the
# upstream stage (e.g., when a counterparty has no parent, ``cp_scra_grade``
# stays null) and defaulted when absent.

# Columns joined onto exposures from counterparty data during hierarchy
# resolution. Prefixed ``cp_`` to distinguish from exposure-native columns.
HIERARCHY_OUTPUT_SCHEMA: dict[str, ColumnSpec] = {
    "cp_country_code": ColumnSpec(pl.String, required=False),
    "cp_entity_type": ColumnSpec(pl.String, required=False),
    "cp_is_natural_person": ColumnSpec(pl.Boolean, default=False, required=False),
    "cp_is_social_housing": ColumnSpec(pl.Boolean, default=False, required=False),
    "cp_is_managed_as_retail": ColumnSpec(pl.Boolean, default=False, required=False),
    "cp_is_investment_grade": ColumnSpec(pl.Boolean, default=False, required=False),
    "cp_is_ccp_client_cleared": ColumnSpec(pl.Boolean, required=False),
    # CRR Art. 272 Def (88) — qualifying-CCP flag. Gates the Art. 306(1) 2%/4%
    # QCCP trade-exposure pin: only an explicit False makes a ``ccp``
    # entity_type a non-QCCP, classified corporate (Art. 107(2)(b), CC-11).
    "cp_is_qccp": ColumnSpec(pl.Boolean, required=False),
    "cp_scra_grade": ColumnSpec(pl.String, required=False),
    "cp_sovereign_cqs": ColumnSpec(pl.Int32, required=False),
    "cp_local_currency": ColumnSpec(pl.String, required=False),
    "cp_institution_cqs": ColumnSpec(pl.Int8, required=False),
    # CRR Art. 116(5) third-country supervisory-equivalence determination,
    # propagated from COUNTERPARTY_SCHEMA. Gates the Art. 116(1)/(2)/(3) PSE
    # treatments for non-UK PSEs; NO default — null means NOT equivalent, so a
    # third-country PSE without an explicit True takes the Art. 116(5) flat
    # 100%. See COUNTERPARTY_SCHEMA.is_equivalent_jurisdiction.
    "cp_is_equivalent_jurisdiction": ColumnSpec(pl.Boolean, required=False),
    # CRR Art. 137(1)-(2) Table 9 — nominated ECA MEIP score (0-7).
    "cp_eca_score": ColumnSpec(pl.Int8, required=False),
    # CRR Art. 227(3) / PRA PS1/26 Art. 227(3) — core market participant flag
    # propagated from COUNTERPARTY_SCHEMA. Used by the FCSM SFT carve-out
    # (Art. 222(4)) to select 0% RW (True) vs 10% RW (False).
    "cp_is_core_market_participant": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 139(2B): whether the Art. 138-resolved external rating came
    # from an issue-specific assessment. False signals an inferred / issuer-level
    # rating, which is disapplied for the SA specialised-lending routing under
    # Art. 122B(1). Default True preserves legacy behaviour (directly applicable).
    "external_rating_is_issue_specific": ColumnSpec(pl.Boolean, default=True, required=False),
    # Firm-supplied internal rating grade carried through as a cp_-prefixed
    # results column for COREP C 08.02 grade-keyed rows (Annex II, C 08.02).
    "cp_internal_rating_grade": ColumnSpec(pl.String, required=False),
}

# Columns produced by the CRM stage: collateral value buckets and provision
# allocations. Calculators consume these when computing secured/unsecured
# splits (Art. 127) and EAD net of specific provisions (Art. 111(1)).
CRM_OUTPUT_SCHEMA: dict[str, ColumnSpec] = {
    "collateral_re_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    "collateral_receivables_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    "collateral_other_physical_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    "provision_allocated": ColumnSpec(pl.Float64, default=0.0, required=False),
    # Specific CRA only (CRR Art. 111(1) / 127(1)). No default on purpose: the
    # CRM exit edge requires it, so it is absent only on a frame that bypassed
    # the CRM stage, where the SA Art. 127 test reads ``provision_allocated``
    # (that frame carries no specific / general split to honour).
    "provision_specific_allocated": ColumnSpec(pl.Float64, required=False),
    "provision_deducted": ColumnSpec(pl.Float64, default=0.0, required=False),
}

# Columns produced by the classification stage: SME / retail / RE / SL flags
# derived from counterparty attributes + exposure amounts + regulatory rules.
CLASSIFIER_OUTPUT_SCHEMA: dict[str, ColumnSpec] = {
    # CRR Art. 123 / PS1/26 Art. 123A / CRE20.65-67: the 75% retail weight
    # is PREFERENTIAL — available only when the qualifying criteria are
    # demonstrated. Unknown -> False (100% non-qualifying retail), the
    # conservative direction. Recorded FIX decision 2026-06-12 (was True,
    # diverging from b31_risk_weights' coalesce-False); the classifier
    # always recomputes this in-pipeline, so only direct-invocation paths
    # are affected and no goldens change.
    "qualifies_as_retail": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_sme": ColumnSpec(pl.Boolean, default=False, required=False),
    "is_defaulted": ColumnSpec(pl.Boolean, default=False, required=False),
    "has_income_cover": ColumnSpec(pl.Boolean, default=False, required=False),
    "ltv": ColumnSpec(pl.Float64, required=False),
    "sl_project_phase": ColumnSpec(pl.String, required=False),
    # Real estate loan-split candidate flags (CRR Art. 125/126, B3.1 Art. 124F/H).
    # Populated by Classifier._flag_property_reclassification_candidates.
    # Consumed by the downstream RealEstateSplitter stage.
    "re_split_target_class": ColumnSpec(pl.String, required=False),
    "re_split_mode": ColumnSpec(pl.String, required=False),
    "re_split_property_type": ColumnSpec(pl.String, required=False),
    "re_split_property_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    "re_split_residential_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    "re_split_commercial_value": ColumnSpec(pl.Float64, default=0.0, required=False),
    "re_split_residential_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
    "re_split_commercial_eligible": ColumnSpec(pl.Boolean, default=False, required=False),
    "re_split_cre_rental_coverage_met": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 124(4) all-or-nothing gate: True for mixed-RE rows where
    # at least one component fails Art. 124A — splitter routes BOTH secured rows
    # through Art. 124J (Other RE) and allocates full pro-rata EAD (no 0.55xV cap).
    "re_split_force_other_re": ColumnSpec(pl.Boolean, default=False, required=False),
    # PRA PS1/26 Art. 147A(1)(e)/(f) corporate sub-class — Basel 3.1 only (null
    # under CRR). Drives the COREP C 02.00 / OF 02.00 corporate sub-row split:
    # corporate_financial_large (FSE or revenue > GBP 440m) -> 0295,
    # corporate_sme -> 0296/0355, corporate_other -> 0297/0356. Populated by
    # Classifier._derive_exposure_subclass for corporate / corporate_sme rows.
    "exposure_subclass": ColumnSpec(pl.String, required=False),
    # CRR Art. 150(1)(a)-(j) PPU / Art. 148 roll-out provenance for SA-routed
    # exposures, carried from the surviving model_permissions row by
    # Classifier._resolve_model_permissions. Null under CRR/B31 when no SA-routing
    # permission applied. Drives COREP C 07.00 / OF 07.00 Section 1 rows 0050/0060.
    "ppu_reason": ColumnSpec(pl.String, required=False),
}


# Columns produced by the RealEstateSplitter stage. Both rows of a split share
# `split_parent_id`; `re_split_role` is one of "secured" / "secured_rre" /
# "secured_cre" / "residual" / "whole" (or null for unaffected rows).
# - "secured" — single-component (pure RRE or pure CRE) preferential row
# - "secured_rre" / "secured_cre" — emitted in pairs for mixed RRE+CRE exposures
#   (PRA PS1/26 Art. 124(4); CRR Art. 124(1) "any part of an exposure")
# - "residual" — uncollateralised remainder, original counterparty class
# - "whole" — B3.1 whole-loan reclassification: Art. 124H(3) non-NP/SME corporate
#   CRE-only, and (P1.262) a materially dependent exposure in a non-real-estate
#   class — Art. 124G for pure residential security, Art. 124I for security no
#   property_type names
RE_SPLITTER_OUTPUT_SCHEMA: dict[str, ColumnSpec] = {
    "split_parent_id": ColumnSpec(pl.String, required=False),
    "re_split_role": ColumnSpec(pl.String, required=False),
}


# =============================================================================
# INTERMEDIATE PIPELINE SCHEMAS
# =============================================================================

# Schema for exposures after loading (unified from facilities, loans, contingents)
RAW_EXPOSURE_SCHEMA = {
    "exposure_reference": pl.String,  # Unique identifier
    "exposure_type": pl.String,  # "facility", "loan", "contingent"
    "product_type": pl.String,
    "book_code": pl.String,
    "counterparty_reference": pl.String,
    "value_date": pl.Date,
    "maturity_date": pl.Date,
    # CRR Art. 111(1)/Annex I 2(b),3(b): OC original maturity (years) for the SA CCF MR/MLR split
    "original_maturity_years": pl.Float64,
    "currency": pl.String,
    "drawn_amount": pl.Float64,  # Drawn balance (0 for facilities without loans)
    "interest": pl.Float64,  # Accrued interest (adds to on-balance-sheet EAD, not undrawn)
    "undrawn_amount": pl.Float64,  # Undrawn commitment (limit - drawn for facilities)
    "nominal_amount": pl.Float64,  # Total nominal (for contingents)
    "lgd": pl.Float64,  # Internal LGD estimate (if available)
    "lgd_unsecured": pl.Float64,  # Art. 169B(2)(c): firm's own unsecured LGD estimate
    "has_sufficient_collateral_data": pl.Boolean,  # Art. 169A/169B: True=LGD modelling, False=Foundation fallback
    "beel": pl.Float64,  # Best estimate expected loss
    "seniority": pl.String,  # senior, subordinated
    "risk_type": pl.String,  # FR, FRC, MR, OC, MLR, LR - determines CCF (Art. 111)
    "underlying_risk_type": pl.String,  # Art. 111(1)(c) - OBS item type for commitment-to-issue
    "ccf_modelled": pl.Float64,  # A-IRB modelled CCF (0.0-1.5, can exceed 100% for retail)
    "ead_modelled": pl.Float64,  # A-IRB modelled facility-level EAD (Art. 166D(3)/(4))
    "is_short_term_trade_lc": pl.Boolean,  # Short-term LC for goods movement - 20% CCF under F-IRB (Art. 166(8)(b))
    "is_payroll_loan": pl.Boolean,  # Payroll/pension loan — 35% RW under Basel 3.1 (Art. 123(4))
    "is_buy_to_let": pl.Boolean,  # BTL property lending - excluded from SME supporting factor (CRR Art. 501)
    "slotting_stronger_treatment": pl.Boolean,
    "has_one_day_maturity_floor": pl.Boolean,  # Art. 162(3): repos/SFTs with daily margining — 1-day M floor
    "is_sft": pl.Boolean,  # CRR Art. 162(1): repurchase / securities / commodities lending/borrowing — F-IRB M = 0.5y
    "facility_termination_date": pl.Date,  # Art. 162(2A)(k): max contractual termination date for revolving facilities (Basel 3.1 M)
    "effective_maturity": pl.Float64,  # Art. 162(3): explicit numeric M override (years); bypasses 1y floor when populated
    # FX conversion audit trail (populated after FX conversion)
    "original_currency": pl.String,  # Currency before FX conversion
    "original_amount": pl.Float64,  # Amount before FX conversion (drawn + interest + nominal)
    "fx_rate_applied": pl.Float64,  # Rate used (null if no conversion needed)
    # CCR provenance (CRR Art. 271). Populated only on synthetic exposure rows
    # appended by the SA-CCR pipeline stage (engine/ccr/pipeline_adapter.py);
    # null on traditional lending / contingent / facility-undrawn rows.
    "source_netting_set_id": pl.String,
    "ccr_method": pl.String,
}

# Schema for exposures after hierarchy resolution
RESOLVED_HIERARCHY_SCHEMA = {
    # Original exposure fields
    "exposure_reference": pl.String,
    "exposure_type": pl.String,
    "product_type": pl.String,
    "book_code": pl.String,
    "counterparty_reference": pl.String,
    "value_date": pl.Date,
    "maturity_date": pl.Date,
    # CRR Art. 111(1)/Annex I 2(b),3(b): OC original maturity (years) for the SA CCF MR/MLR split
    "original_maturity_years": pl.Float64,
    "currency": pl.String,
    "drawn_amount": pl.Float64,
    "interest": pl.Float64,  # Accrued interest (adds to on-balance-sheet EAD, not undrawn)
    "undrawn_amount": pl.Float64,
    "nominal_amount": pl.Float64,
    "lgd": pl.Float64,
    "lgd_unsecured": pl.Float64,  # Art. 169B(2)(c): firm's own unsecured LGD estimate
    "has_sufficient_collateral_data": pl.Boolean,  # Art. 169A/169B: True=LGD modelling, False=Foundation fallback
    "seniority": pl.String,
    "risk_type": pl.String,  # FR, FRC, MR, OC, MLR, LR - determines CCF (Art. 111)
    "underlying_risk_type": pl.String,  # Art. 111(1)(c) - OBS item type for commitment-to-issue
    "ccf_modelled": pl.Float64,  # A-IRB modelled CCF (0.0-1.5, can exceed 100% for retail)
    "ead_modelled": pl.Float64,  # A-IRB modelled facility-level EAD (Art. 166D(3)/(4))
    "is_short_term_trade_lc": pl.Boolean,  # Short-term LC for goods movement - 20% CCF under F-IRB (Art. 166(8)(b))
    "is_buy_to_let": pl.Boolean,  # BTL property lending - excluded from SME supporting factor (CRR Art. 501)
    # Counterparty hierarchy additions
    "counterparty_has_parent": pl.Boolean,
    "parent_counterparty_reference": pl.String,
    "ultimate_parent_reference": pl.String,
    "counterparty_hierarchy_depth": pl.Int8,
    # Facility hierarchy additions
    "exposure_has_parent": pl.Boolean,
    "parent_facility_reference": pl.String,
    "root_facility_reference": pl.String,
    # The root facility's limit on every leg under it — the QRRE umbrella cap
    # (CRR Art. 154(4)(c) / PS1/26 Art. 147(5A)(c)); null = no cap.
    "root_facility_limit": pl.Float64,
    # What the leg draws against that limit, in the root's currency; null =
    # unmeasurable (no FX rate) — no cap.
    "root_facility_utilisation": pl.Float64,
    "facility_hierarchy_depth": pl.Int8,
    # Parent + every ancestor facility (incl. self) — drives the CRM cascade of
    # facility-level collateral down nested facility hierarchies.
    "ancestor_facilities": pl.List(pl.String),
    # Lending group aggregation
    "lending_group_reference": pl.String,
    "lending_group_total_exposure": pl.Float64,
    # Retail threshold adjustment (CRR Art. 123(c) - residential property exclusion)
    "lending_group_adjusted_exposure": pl.Float64,  # Excludes residential RE for retail threshold
    "residential_collateral_value": pl.Float64,  # Residential RE collateral securing this exposure
    "exposure_for_retail_threshold": pl.Float64,  # This exposure's contribution (excl. residential RE)
    # CCR provenance (CRR Art. 271); null for traditional lending rows.
    "source_netting_set_id": pl.String,
    "ccr_method": pl.String,
}

# Schema for exposures after classification
CLASSIFIED_EXPOSURE_SCHEMA = {
    # Include all resolved hierarchy fields
    "exposure_reference": pl.String,
    "exposure_type": pl.String,
    "counterparty_reference": pl.String,
    "currency": pl.String,
    "drawn_amount": pl.Float64,
    "interest": pl.Float64,  # Accrued interest (adds to on-balance-sheet EAD, not undrawn)
    "undrawn_amount": pl.Float64,
    "seniority": pl.String,
    "risk_type": pl.String,  # FR, FRC, MR, OC, MLR, LR - determines CCF (Art. 111)
    "underlying_risk_type": pl.String,  # Art. 111(1)(c) - OBS item type for commitment-to-issue
    "ccf_modelled": pl.Float64,  # A-IRB modelled CCF (0.0-1.5, can exceed 100% for retail)
    "ead_modelled": pl.Float64,  # A-IRB modelled facility-level EAD (Art. 166D(3)/(4))
    "is_short_term_trade_lc": pl.Boolean,  # Short-term LC for goods movement - 20% CCF under F-IRB (Art. 166(8)(b))
    "is_buy_to_let": pl.Boolean,  # BTL property lending - excluded from SME supporting factor (CRR Art. 501)
    # A-IRB LGD modelling (Art. 169A/169B)
    "lgd_unsecured": pl.Float64,  # Art. 169B(2)(c): firm's own unsecured LGD estimate
    "has_sufficient_collateral_data": pl.Boolean,  # Art. 169A/169B: True=LGD modelling, False=Foundation fallback
    # Classification additions
    "exposure_class": pl.String,  # central_govt_central_bank, institution, corporate, retail, etc.
    "exposure_class_reason": pl.String,  # Explanation of classification
    "approach_permitted": pl.String,  # SA, FIRB, AIRB based on permissions
    "approach_applied": pl.String,  # Actual approach used
    "approach_selection_reason": pl.String,  # Why this approach was selected
    # Rating information
    "cqs": pl.Int8,  # Credit Quality Step (1-6, 0 for unrated)
    "pd": pl.Float64,  # Probability of default (for IRB)
    "rating_agency": pl.String,  # Source of external rating
    "rating_value": pl.String,  # Original rating value
    # Entity flags carried forward
    "is_sme": pl.Boolean,  # SME classification flag
    "is_retail_eligible": pl.Boolean,  # Meets retail criteria
    # CCR provenance (CRR Art. 271); null for traditional lending rows.
    "source_netting_set_id": pl.String,
    "ccr_method": pl.String,
}

# Schema for exposures after CRM application
CRM_ADJUSTED_SCHEMA = {
    # Include all classified exposure fields
    "exposure_reference": pl.String,
    "exposure_type": pl.String,
    "counterparty_reference": pl.String,
    "currency": pl.String,
    "exposure_class": pl.String,
    "approach_applied": pl.String,
    "cqs": pl.Int8,
    "pd": pl.Float64,
    "seniority": pl.String,
    # EAD calculation
    "drawn_amount": pl.Float64,
    "interest": pl.Float64,  # Accrued interest (adds to on-balance-sheet EAD, not undrawn)
    "undrawn_amount": pl.Float64,
    "ccf_applied": pl.Float64,  # Credit conversion factor
    "converted_undrawn": pl.Float64,  # undrawn × CCF
    "gross_ead": pl.Float64,  # drawn + converted_undrawn
    # Collateral impact
    "collateral_gross_value": pl.Float64,
    "collateral_haircut_applied": pl.Float64,
    "fx_haircut_applied": pl.Float64,
    "collateral_adjusted_value": pl.Float64,
    "ead_after_collateral": pl.Float64,
    # Guarantee impact
    "guarantee_coverage_pct": pl.Float64,
    "guaranteed_amount": pl.Float64,
    "guarantee_fx_haircut": pl.Float64,  # FX mismatch haircut on guarantee (8% or 0%)
    "guarantee_restructuring_haircut": pl.Float64,  # CDS restructuring exclusion (40% or 0%)
    "ead_after_guarantee": pl.Float64,
    # Final EAD
    "final_ead": pl.Float64,
    # LGD determination
    "lgd_type": pl.String,  # "supervisory" or "modelled"
    "lgd_value": pl.Float64,  # LGD for calculation
    "lgd_floor": pl.Float64,  # Applicable floor (Basel 3.1)
    "lgd_floored": pl.Float64,  # max(lgd_value, lgd_floor)
    # CCR provenance (CRR Art. 271); null for traditional lending rows.
    "source_netting_set_id": pl.String,
    "ccr_method": pl.String,
}

# Pre/Post CRM columns for regulatory reporting
# These columns support dual-view reporting per COREP requirements:
# - Pre-CRM: Original exposure under borrower's risk class
# - Post-CRM: Split exposure between borrower (unguaranteed) and guarantor (guaranteed)
CRM_PRE_POST_COLUMNS = {
    # Pre-CRM attributes (original exposure before CRM substitution)
    "pre_crm_counterparty_reference": pl.String,  # Original borrower reference
    "pre_crm_exposure_class": pl.String,  # Original exposure class before substitution
    # Post-CRM attributes (for guaranteed portion)
    "post_crm_counterparty_guaranteed": pl.String,  # = guarantor_reference for guaranteed exposures
    "post_crm_exposure_class_guaranteed": pl.String,  # Derived from guarantor's entity_type
    # CRM impact indicators
    "is_guaranteed": pl.Boolean,  # Whether exposure has effective guarantee
    "guaranteed_portion": pl.Float64,  # EAD covered by guarantee
    "unguaranteed_portion": pl.Float64,  # EAD not covered by guarantee
    "guarantor_reference": pl.String,  # Foreign key to get guarantor attributes via joins
    # Risk weight tracking (populated by calculators)
    "pre_crm_risk_weight": pl.Float64,  # Borrower's RW before guarantee substitution
    "guarantor_rw": pl.Float64,  # Guarantor's RW (SA lookup or IRB-calculated)
    "guarantee_benefit_rw": pl.Float64,  # RW reduction from guarantee
    # IRB-specific pre/post CRM tracking
    "rwa_irb_original": pl.Float64,  # IRB RWA before guarantee substitution
    "risk_weight_irb_original": pl.Float64,  # IRB RW before guarantee substitution
    "guarantee_method_used": pl.String,  # "SA_RW_SUBSTITUTION", "PD_SUBSTITUTION", or "NO_GUARANTEE"
    "is_guarantee_beneficial": pl.Boolean,  # Whether guarantee reduces RWA
    "guarantee_status": pl.String,  # "NO_GUARANTEE", "SA_RW_SUBSTITUTION", "PD_SUBSTITUTION", "GUARANTEE_NOT_APPLIED_NON_BENEFICIAL"
}

# Schema for SA calculation results
SA_RESULT_SCHEMA = {
    "exposure_reference": pl.String,
    "exposure_class": pl.String,
    "final_ead": pl.Float64,
    # Risk weight determination
    "sa_cqs": pl.Int8,
    "sa_base_risk_weight": pl.Float64,
    "sa_rw_adjustment": pl.Float64,
    "sa_rw_adjustment_reason": pl.String,
    "sa_final_risk_weight": pl.Float64,
    "sa_rw_regulatory_ref": pl.String,
    # RWA calculation
    # final_ead x risk_weight on an SA row; on a Basel 3.1 IRB / slotting row the
    # S-TREA leg, ead_sa_equivalent x SA risk weight (PS1/26 Art. 92(3A), P1.474)
    "sa_rwa": pl.Float64,
}

# Schema for IRB calculation results.
# NOTE (documentary only — NOT enforced): the live IRB output uses un-prefixed
# names (``pd_floored``/``pd``, ``lgd_floored``/``lgd_input``/``lgd``), not the
# ``irb_``-prefixed names below. See CALCULATION_OUTPUT_SCHEMA's note.
IRB_RESULT_SCHEMA = {
    "exposure_reference": pl.String,
    "exposure_class": pl.String,
    "final_ead": pl.Float64,
    # IRB parameters
    "irb_pd_original": pl.Float64,
    "irb_pd_floor": pl.Float64,
    "irb_pd_floored": pl.Float64,  # max(pd_original, pd_floor)
    "irb_lgd_type": pl.String,  # "supervisory" or "modelled"
    "irb_lgd_original": pl.Float64,
    "irb_lgd_floor": pl.Float64,
    "irb_lgd_floored": pl.Float64,  # max(lgd_original, lgd_floor)
    "irb_maturity_m": pl.Float64,  # Effective maturity
    # Formula components
    "irb_correlation_r": pl.Float64,  # Asset correlation
    "irb_maturity_adj_b": pl.Float64,  # Maturity adjustment factor
    "irb_capital_k": pl.Float64,  # Capital requirement (K)
    "irb_scaling_factor": pl.Float64,  # 1.06
    # RWA calculation
    "irb_risk_weight": pl.Float64,  # 12.5 × K × scaling_factor
    "irb_rwa": pl.Float64,  # final_ead × risk_weight
    # Expected loss
    "irb_expected_loss": pl.Float64,  # PD × LGD × EAD
}

# Schema for slotting calculation results
SLOTTING_RESULT_SCHEMA = {
    "exposure_reference": pl.String,
    "sl_type": pl.String,  # project_finance, object_finance, etc.
    "slotting_category": pl.String,  # strong, good, satisfactory, weak, default
    "remaining_maturity_years": pl.Float64,
    "is_hvcre": pl.Boolean,
    "sl_base_risk_weight": pl.Float64,
    "sl_maturity_adjusted_rw": pl.Float64,
    "sl_final_risk_weight": pl.Float64,
    "sl_rwa": pl.Float64,
}

# =============================================================================
# OUTPUT SCHEMAS
# =============================================================================

# Main RWA calculation output schema
# Designed to enable full auditability: users can investigate why results occurred
# and replicate the calculation from the output data alone.
#
# NOTE (documentary only — NOT enforced): this dict is never applied to the output
# frame via select/rename/cast. The real per-exposure output (what scan_results()
# scans) is the raw aggregator ``results`` frame sealed by
# ``contracts/edges.AGGREGATOR_EXIT_EDGE``. Several IRB columns below use aspirational
# ``irb_``-prefixed names the engine never emits — the real output names are
# un-prefixed: ``pd_floored``/``pd``, ``lgd_floored``/``lgd_input``/``lgd``,
# ``ead_final``, ``rwa_final``, ``risk_weight``. Consumers that must match the live
# output (the reconciliation registry in analysis/recon_registry.py and the
# COREP/Pillar-III generators) key on those real names, never on this schema.
# Guarded by tests/integration/test_reconciliation_output_contract.py.
CALCULATION_OUTPUT_SCHEMA = {
    # -------------------------------------------------------------------------
    # IDENTIFICATION & LINEAGE
    # -------------------------------------------------------------------------
    "calculation_run_id": pl.String,  # Unique run identifier for audit trail
    "calculation_timestamp": pl.Datetime,  # When calculation was performed
    "exposure_reference": pl.String,  # Links to source loan/facility/contingent
    "source_exposure_reference": pl.String,  # Pre-concatenation base ref for reconciliation (strips guarantee/undrawn/RE suffixes)
    "parent_exposure_reference": pl.String,  # Original exposure before multi-guarantor split
    "exposure_type": pl.String,  # "loan", "facility", "contingent"
    "counterparty_reference": pl.String,  # Links to counterparty
    "book_code": pl.String,  # Portfolio/book classification
    "currency": pl.String,  # Exposure currency
    "model_id": pl.String,  # IRB model identifier (for model-level permission audit trail)
    "basel_version": pl.String,  # "3.0" or "3.1"
    # -------------------------------------------------------------------------
    # COUNTERPARTY HIERARCHY (Rating Inheritance)
    # -------------------------------------------------------------------------
    "counterparty_has_parent": pl.Boolean,  # Whether counterparty is part of org hierarchy
    "parent_counterparty_reference": pl.String,  # Immediate parent in org structure
    "ultimate_parent_reference": pl.String,  # Top-level parent (for group-level analysis)
    "counterparty_hierarchy_depth": pl.Int8,  # Levels from ultimate parent (0=top)
    "internal_pd": pl.Float64,  # Internal PD from firm's IRB model (gates IRB approach)
    "external_cqs": pl.Int8,  # CQS from external rating agency
    # -------------------------------------------------------------------------
    # LENDING GROUP HIERARCHY (Retail Threshold Aggregation)
    # -------------------------------------------------------------------------
    "lending_group_reference": pl.String,  # Lending group parent if applicable
    "lending_group_total_exposure": pl.Float64,  # Aggregated exposure across group
    "retail_threshold_applied": pl.Float64,  # £1m (3.0) or £880k (3.1)
    "retail_eligible_via_group": pl.Boolean,  # Whether retail classification based on group aggregation
    # -------------------------------------------------------------------------
    # EXPOSURE HIERARCHY (Facility Structure)
    # -------------------------------------------------------------------------
    "exposure_has_parent": pl.Boolean,  # Whether exposure is child of a facility
    "parent_facility_reference": pl.String,  # Parent facility reference
    "root_facility_reference": pl.String,  # Top-level facility in hierarchy
    "facility_hierarchy_depth": pl.Int8,  # Levels from root facility (0=top)
    "facility_hierarchy_path": pl.List(pl.String),  # Full path from root to this exposure
    "ancestor_facilities": pl.List(
        pl.String
    ),  # Parent + all ancestors (incl. self) for CRM cascade
    # -------------------------------------------------------------------------
    # CRM INHERITANCE (From Hierarchy)
    # -------------------------------------------------------------------------
    "collateral_source_level": pl.String,  # "exposure", "facility", "counterparty"
    "collateral_inherited_from": pl.String,  # Reference of entity collateral inherited from
    "collateral_allocation_method": pl.String,  # "direct", "pro_rata", "waterfall", "optimised"
    "guarantee_source_level": pl.String,  # "exposure", "facility", "counterparty"
    "guarantee_inherited_from": pl.String,  # Reference of entity guarantee inherited from
    "provision_source_level": pl.String,  # "exposure", "facility", "counterparty"
    "provision_inherited_from": pl.String,  # Reference of entity provision inherited from
    "crm_allocation_notes": pl.String,  # Explanation of how CRM was allocated down hierarchy
    # -------------------------------------------------------------------------
    # EXPOSURE CLASSIFICATION
    # -------------------------------------------------------------------------
    "exposure_class": pl.String,  # Determined class (central_govt_central_bank, institution, corporate, retail, etc.)
    "exposure_class_reason": pl.String,  # Explanation of classification decision
    "approach_permitted": pl.String,  # "SA", "FIRB", "AIRB" based on permissions
    "approach_applied": pl.String,  # Actual approach used
    "approach_selection_reason": pl.String,  # Why this approach was selected
    # -------------------------------------------------------------------------
    # ORIGINAL EXPOSURE VALUES
    # -------------------------------------------------------------------------
    "drawn_amount": pl.Float64,  # Original drawn balance
    "undrawn_amount": pl.Float64,  # Undrawn commitment amount
    "original_maturity_date": pl.Date,  # Contractual maturity
    "residual_maturity_years": pl.Float64,  # Years to maturity
    # -------------------------------------------------------------------------
    # CCF APPLICATION (Off-balance sheet conversion)
    # -------------------------------------------------------------------------
    "ccf_applied": pl.Float64,  # CCF percentage (0%, 20%, 40%, 50%, 100%)
    "ccf_source": pl.String,  # Reference to regulatory article
    "converted_undrawn": pl.Float64,  # undrawn_amount × ccf_applied
    # -------------------------------------------------------------------------
    # CRM - COLLATERAL IMPACT
    # -------------------------------------------------------------------------
    "collateral_references": pl.List(pl.String),  # IDs of collateral items used
    "collateral_types": pl.List(pl.String),  # Types of collateral
    "collateral_gross_value": pl.Float64,  # Total market value before haircuts
    "collateral_haircut_applied": pl.Float64,  # Weighted average haircut %
    "fx_haircut_applied": pl.Float64,  # FX mismatch haircut (8% or 0%)
    "maturity_mismatch_adjustment": pl.Float64,  # Adjustment for maturity mismatch
    "collateral_adjusted_value": pl.Float64,  # Net collateral value after haircuts
    "on_bs_netting_amount": pl.Float64,  # On-balance sheet netting benefit (CRR Art. 195)
    # The same after the Art. 224 / 237-239 mismatch adjustments (CRR Art. 219)
    "on_bs_netting_adjusted_value": pl.Float64,
    # Per-type collateral tracking for COREP C 08.01 (cols 0170-0210)
    "collateral_financial_value": pl.Float64,  # Eligible financial collateral adj value
    "collateral_re_value": pl.Float64,  # Real estate collateral adj value
    "collateral_receivables_value": pl.Float64,  # Receivables collateral adj value
    "collateral_other_physical_value": pl.Float64,  # Other physical collateral adj value
    "collateral_cash_value": pl.Float64,  # Cash/deposit collateral adj value (subset of financial)
    # -------------------------------------------------------------------------
    # CRM - GUARANTEE IMPACT (Substitution approach)
    # -------------------------------------------------------------------------
    "guarantee_references": pl.List(pl.String),  # IDs of guarantees used
    "guarantor_references": pl.List(pl.String),  # Guarantor counterparty IDs
    "guarantee_coverage_pct": pl.Float64,  # % of exposure guaranteed
    "guaranteed_amount": pl.Float64,  # Amount covered by guarantee
    "guarantee_fx_haircut": pl.Float64,  # FX mismatch haircut on guarantee (8% or 0%)
    "guarantee_restructuring_haircut": pl.Float64,  # CDS restructuring exclusion (40% or 0%)
    "guarantor_risk_weight": pl.Float64,  # RW of guarantor (for substitution)
    "guarantee_benefit": pl.Float64,  # RWA reduction from guarantee
    # -------------------------------------------------------------------------
    # PRE/POST CRM COUNTERPARTY TRACKING (Regulatory reporting)
    # -------------------------------------------------------------------------
    # Pre-CRM attributes (original exposure before CRM substitution)
    "pre_crm_counterparty_reference": pl.String,  # Original borrower reference
    "pre_crm_exposure_class": pl.String,  # Original exposure class before substitution
    # Post-CRM attributes (for guaranteed portion)
    "post_crm_counterparty_guaranteed": pl.String,  # = guarantor_reference for guaranteed
    "post_crm_exposure_class_guaranteed": pl.String,  # Derived from guarantor's entity_type
    "guarantor_reference": pl.String,  # Foreign key to guarantor data
    # CRM split tracking
    "is_guaranteed": pl.Boolean,  # Whether exposure has effective guarantee
    "guaranteed_portion": pl.Float64,  # EAD covered by guarantee
    "unguaranteed_portion": pl.Float64,  # EAD not covered by guarantee
    # Risk weight tracking for pre/post CRM reporting
    "pre_crm_risk_weight": pl.Float64,  # Borrower's RW before guarantee substitution
    "guarantee_benefit_rw": pl.Float64,  # RW reduction from guarantee (pre_crm_rw - post_crm_rw)
    # IRB-specific tracking
    "rwa_irb_original": pl.Float64,  # IRB RWA before guarantee substitution
    "risk_weight_irb_original": pl.Float64,  # IRB RW before guarantee substitution
    "guarantee_method_used": pl.String,  # "SA_RW_SUBSTITUTION", "PD_SUBSTITUTION", or "NO_GUARANTEE"
    "guarantee_status": pl.String,  # Detailed status including non-beneficial flag
    "protection_type": pl.String,  # "guarantee" or "credit_derivative" — unfunded protection type
    # -------------------------------------------------------------------------
    # CRM - PROVISION IMPACT
    # -------------------------------------------------------------------------
    "provision_references": pl.List(pl.String),  # IDs of provisions applied
    "scra_provision_amount": pl.Float64,  # Specific provisions
    "gcra_provision_amount": pl.Float64,  # General provisions
    "provision_capped_amount": pl.Float64,  # Amount eligible for CRM
    # -------------------------------------------------------------------------
    # EAD CALCULATION
    # -------------------------------------------------------------------------
    "gross_ead": pl.Float64,  # drawn + converted_undrawn
    "ead_after_collateral": pl.Float64,  # After collateral CRM
    "ead_after_guarantee": pl.Float64,  # Portion not guaranteed
    "final_ead": pl.Float64,  # Final EAD for RWA calculation
    "ead_calculation_method": pl.String,  # "simple", "comprehensive", "supervisory_haircut"
    # Art. 222 Financial Collateral Simple Method (FCSM)
    "fcsm_collateral_value": pl.Float64,  # Total eligible financial collateral (raw market value)
    "fcsm_collateral_rw": pl.Float64,  # Weighted-average SA RW of collateral
    "pre_fcsm_risk_weight": pl.Float64,  # Risk weight before FCSM substitution
    "fcsm_substitution_applied": pl.Boolean,  # Blend applied (False = Art. 193 decline)
    # -------------------------------------------------------------------------
    # RISK WEIGHT DETERMINATION - SA
    # -------------------------------------------------------------------------
    "sa_cqs": pl.Int8,  # Credit Quality Step used (1-6, 0=unrated)
    "sa_rating_source": pl.String,  # Rating agency or "internal"
    "sa_base_risk_weight": pl.Float64,  # Base RW from lookup table
    "sa_rw_adjustment": pl.Float64,  # Any adjustments applied
    "sa_rw_adjustment_reason": pl.String,  # Reason for adjustment
    "sa_final_risk_weight": pl.Float64,  # Final SA risk weight
    "sa_rw_regulatory_ref": pl.String,  # CRR article / CRE reference
    # -------------------------------------------------------------------------
    # RISK WEIGHT DETERMINATION - IRB
    # -------------------------------------------------------------------------
    "irb_pd_original": pl.Float64,  # PD before flooring
    "irb_pd_floor": pl.Float64,  # Applicable PD floor
    "irb_pd_floored": pl.Float64,  # max(pd_original, pd_floor)
    "irb_lgd_type": pl.String,  # "supervisory" (F-IRB) or "modelled" (A-IRB)
    "irb_lgd_original": pl.Float64,  # LGD before flooring
    "irb_lgd_floor": pl.Float64,  # Applicable LGD floor
    "irb_lgd_floored": pl.Float64,  # max(lgd_original, lgd_floor)
    "irb_maturity_m": pl.Float64,  # Effective maturity (M)
    "irb_correlation_r": pl.Float64,  # Asset correlation
    "irb_maturity_adj_b": pl.Float64,  # Maturity adjustment factor
    "irb_capital_k": pl.Float64,  # Capital requirement (K)
    "irb_risk_weight": pl.Float64,  # 12.5 × K × 100%
    # -------------------------------------------------------------------------
    # SPECIALISED LENDING / EQUITY (Alternative approaches)
    # -------------------------------------------------------------------------
    "sl_type": pl.String,  # SL category if applicable
    "sl_project_phase": pl.String,  # pre_operational/operational/high_quality_operational
    "sl_slotting_category": pl.String,  # strong/good/satisfactory/weak/default
    "sl_risk_weight": pl.Float64,  # Slotting RW
    "equity_type": pl.String,  # Equity category if applicable
    "equity_risk_weight": pl.Float64,  # Equity RW
    # B3.1 equity transitional carriers (PS1/26 General Provisions rules 4.1-4.3).
    # Non-null ONLY on a leg whose weight the rules set; null otherwise (sub
    # debt, CIUs, central bank, Art. 133(6), IRB-permission firms, dates outside
    # 2027-2029); absent under CRR. Only "sa_transitional" is produced today.
    "equity_transitional_approach": pl.String,  # "sa_transitional" / "irb_transitional"
    "equity_higher_risk": pl.Boolean,  # Art. 133(4) higher risk equity (the 400% rung)
    "risk_weight_pre_equity_transitional": pl.Float64,  # Art. 133(3)/(4) weight replaced
    # -------------------------------------------------------------------------
    # REAL ESTATE SPECIFIC
    # -------------------------------------------------------------------------
    "property_type": pl.String,  # residential/commercial
    "property_ltv": pl.Float64,  # Loan-to-value ratio
    "ltv_band": pl.String,  # LTV band for RW lookup
    "is_income_producing": pl.Boolean,  # CRE income flag
    "is_adc": pl.Boolean,  # ADC exposure flag
    "is_qualifying_re": pl.Boolean,  # Art. 124A: meets regulatory RE qualifying criteria
    "materially_dependent_on_property": pl.Boolean,  # Cash-flow dependency on property (B3.1)
    "mortgage_risk_weight": pl.Float64,  # LTV-based RW
    # -------------------------------------------------------------------------
    # FINAL RWA CALCULATION
    # -------------------------------------------------------------------------
    "rwa_before_floor": pl.Float64,  # EAD × RW (before output floor)
    "sa_equivalent_rwa": pl.Float64,  # SA RWA for floor comparison
    "output_floor_pct": pl.Float64,  # Floor percentage (72.5% for 3.1)
    "output_floor_rwa": pl.Float64,  # sa_equivalent_rwa × floor_pct
    "floor_binding": pl.Boolean,  # Whether floor increased RWA
    "floor_impact": pl.Float64,  # Additional RWA from floor
    "final_rwa": pl.Float64,  # max(rwa_before_floor, output_floor_rwa)
    "risk_weight_effective": pl.Float64,  # final_rwa / final_ead (implied RW)
    # -------------------------------------------------------------------------
    # CURRENCY MISMATCH (Basel 3.1 Art. 123B / CRE20.93)
    # -------------------------------------------------------------------------
    "borrower_income_currency": pl.String,  # ISO currency of borrower's primary income
    "currency_mismatch_multiplier_applied": pl.Boolean,  # True if 1.5x RW multiplier applied
    "risk_weight_pre_currency_mismatch": pl.Float64,  # RW snapshot before 1.5x mismatch multiply
    # -------------------------------------------------------------------------
    # LOAN-SPLIT PARTS (Basel 3.1 Art. 124F(1) / 124H(1); OF 07.00 Annex II p.94)
    # Non-null only where the SA dispatcher priced the row at the two-part weight; a
    # later step (Art. 127, CRM substitution, Art. 123B) may re-weight such a row and
    # leave them stale, so a reader re-checks the weight. Absent under CRR. Named once
    # in contracts/edges.py::LOAN_SPLIT_CARRIERS (this layer cannot import it).
    # -------------------------------------------------------------------------
    "sa_loan_split_secured_share": pl.Float64,  # share up to the 55% cap
    "sa_loan_split_secured_rw": pl.Float64,  # Art. 124F(1)(a) 20% / 124H(1)(a) 60%
    "sa_loan_split_residual_rw": pl.Float64,  # Art. 124L counterparty weight
    # -------------------------------------------------------------------------
    # POST-MODEL ADJUSTMENTS (Basel 3.1 PRA PS1/26 Art. 153(5A), 154(4A), 158(6A))
    # -------------------------------------------------------------------------
    "rwa_pre_adjustments": pl.Float64,  # RWEA before post-model adjustments
    "post_model_adjustment_rwa": pl.Float64,  # General PMA add-on to RWEA
    "mortgage_rw_floor_adjustment": pl.Float64,  # RWEA increase from mortgage RW floor
    "unrecognised_exposure_adjustment": pl.Float64,  # RWEA increase for unrecognised exposures
    "el_pre_adjustment": pl.Float64,  # EL before post-model adjustments
    "post_model_adjustment_el": pl.Float64,  # General PMA add-on to EL
    "el_after_adjustment": pl.Float64,  # EL after post-model adjustments
    # -------------------------------------------------------------------------
    # DOUBLE DEFAULT (CRR Art. 153(3), 202-203 — CRR only)
    # -------------------------------------------------------------------------
    "is_double_default_eligible": pl.Boolean,  # Whether exposure qualifies for DD treatment
    "double_default_unfunded_protection": pl.Float64,  # Guaranteed portion under DD → COREP 0220
    "irb_lgd_double_default": pl.Float64,  # LGD used in DD calculation (= obligor LGD)
    # -------------------------------------------------------------------------
    # EXPECTED LOSS (IRB comparison to provisions)
    # -------------------------------------------------------------------------
    "irb_expected_loss": pl.Float64,  # PD × LGD × EAD
    "provision_held": pl.Float64,  # Total provision amount
    "ava_amount": pl.Float64,  # Additional value adjustments (Art. 34) — Pool B component
    "other_own_funds_reductions": pl.Float64,  # Other own funds reductions — Pool B component
    "el_shortfall": pl.Float64,  # max(0, EL - pool_b) where pool_b = prov + AVA + other
    "el_excess": pl.Float64,  # max(0, pool_b - EL)
    # -------------------------------------------------------------------------
    # BASEL 3.1 ADJUSTMENTS
    # -------------------------------------------------------------------------
    "sme_supporting_factor": pl.Float64,  # SME factor (3.0 only, 0.7619/0.85)
    "infra_supporting_factor": pl.Float64,  # Infrastructure factor if applicable
    "supporting_factor_benefit": pl.Float64,  # RWA reduction from factors
    # -------------------------------------------------------------------------
    # WARNINGS & VALIDATION
    # -------------------------------------------------------------------------
    "calculation_warnings": pl.List(pl.String),  # Any issues/assumptions made
    "data_quality_flags": pl.List(pl.String),  # Missing/imputed values
}


# =============================================================================
# FRAMEWORK-SPECIFIC OUTPUT SCHEMA ADDITIONS
# =============================================================================

# CRR (Basel 3.0) specific output fields
# These fields track CRR-specific treatments not available under Basel 3.1
CRR_OUTPUT_SCHEMA_ADDITIONS = {
    "regulatory_framework": pl.String,  # "CRR"
    "crr_effective_date": pl.Date,  # Regulation effective date
    # SME Supporting Factor (Art. 501)
    "sme_supporting_factor_eligible": pl.Boolean,  # Turnover < EUR 50m
    "sme_supporting_factor_applied": pl.Boolean,  # Whether factor was applied
    "sme_supporting_factor_value": pl.Float64,  # 0.7619
    "rwa_before_sme_factor": pl.Float64,  # RWA before SME factor
    "rwa_sme_factor_benefit": pl.Float64,  # RWA reduction from SME factor
    # Infrastructure Supporting Factor (Art. 501a)
    "infrastructure_factor_eligible": pl.Boolean,  # Qualifies as infrastructure
    "infrastructure_factor_applied": pl.Boolean,  # Whether factor was applied
    "infrastructure_factor_value": pl.Float64,  # 0.75
    "rwa_infrastructure_factor_benefit": pl.Float64,  # RWA reduction
    # CRR exposure classes (Art. 112)
    "crr_exposure_class": pl.String,  # CRR-specific classification
    "crr_exposure_subclass": pl.String,  # Sub-classification where applicable
    # Residential mortgage treatment (Art. 125)
    "crr_mortgage_treatment": pl.String,  # "35_pct" or "split_treatment"
    "crr_mortgage_ltv_threshold": pl.Float64,  # 80% LTV threshold
    # PD floor (Art. 163) - single floor for all classes
    "crr_pd_floor": pl.Float64,  # 0.03% single floor
    # No LGD floors under CRR A-IRB
    "crr_airb_lgd_floor_applied": pl.Boolean,  # Always False under CRR
}

# Basel 3.1 (PRA PS1/26) specific output fields
# These fields track Basel 3.1-specific treatments
BASEL31_OUTPUT_SCHEMA_ADDITIONS = {
    "regulatory_framework": pl.String,  # "BASEL_3_1"
    "b31_effective_date": pl.Date,  # 1 January 2027
    # Output floor (CRE99.1-8, PS1/26 Ch.12)
    "output_floor_applicable": pl.Boolean,  # Whether floor applies to this exposure
    "output_floor_percentage": pl.Float64,  # 72.5% (fully phased in)
    "rwa_irb_unrestricted": pl.Float64,  # IRB RWA before floor
    "rwa_sa_equivalent": pl.Float64,  # Parallel SA calculation
    "rwa_floor_amount": pl.Float64,  # sa_equivalent × floor_pct
    "rwa_floor_impact": pl.Float64,  # Additional RWA from floor
    "is_floor_binding": pl.Boolean,  # Whether floor increased RWA
    # LTV bands for real estate (CRE20.71-87)
    "b31_ltv_band": pl.String,  # "0-50%", "50-60%", "60-70%", etc.
    "b31_ltv_band_rw": pl.Float64,  # Risk weight for LTV band (20%-70%)
    # Differentiated PD floors (CRE30.55, PS1/26 Ch.5)
    "b31_pd_floor_class": pl.String,  # Exposure class for PD floor
    "b31_pd_floor_value": pl.Float64,  # 0.03% (corp), 0.05% (retail), 0.10% (QRRE)
    "b31_pd_floor_binding": pl.Boolean,  # Whether PD floor was binding
    # A-IRB LGD floors (CRE30.41, PS1/26 Ch.5)
    "b31_lgd_floor_class": pl.String,  # Classification for LGD floor
    "b31_lgd_floor_value": pl.Float64,  # 0%, 5%, 10%, 15%, 25% depending on collateral
    "b31_lgd_floor_binding": pl.Boolean,  # Whether LGD floor was binding
    # SME factors NOT available under Basel 3.1
    "b31_sme_factor_note": pl.String,  # "Not available under Basel 3.1"
}


# The parallel-run reconciliation component registry (ReconcilableComponent /
# RECONCILABLE_COMPONENTS) and the LegacyColumnMapping / ComponentMapping config
# moved to rwa_calc.analysis.recon_registry (migration Phase 6 - analysis layer).
# The collapse-helper output-domain tuples below stay here (engine-consumed).

# Numeric result fields that must be SUMMED when collapsing guarantee/RE sub-rows
# (and any coarser key grain) back to a parent/key. Mirrors the runtime results
# frame names (ead_final / rwa_final / expected_loss). Single source of truth for
# the engine collapse helper and the acceptance-test result lookup.
ADDITIVE_OUTPUT_FIELDS: frozenset[str] = frozenset(
    {
        "ead_final",
        "ead_pre_crm",
        "ead_after_collateral",
        "rwa_final",
        "rwa_pre_crm",
        "rwa_post_factor",
        "rwa_pre_factor",
        "guaranteed_portion",
        "unguaranteed_portion",
        "drawn_amount",
        "undrawn_amount",
        "nominal_amount",
        "provision_deducted",
        "provision_on_drawn",
        "provision_on_nominal",
        "expected_loss",
        # Both are pro-rata allocated across real-estate split legs by
        # ``engine/re_split/carriers.py::_PRORATA_CARRIERS``, so the collapse
        # MUST sum them; ``_collapse.py`` takes ``.first()`` for every non-member,
        # which returns one leg's share instead of the parent total.
        # ``collateral_adjusted_value`` is additionally a reconciliation component
        # (``analysis/recon_registry.py``), so omitting it understated a compared
        # value. ``interest`` is the second component of the
        # ``reporting_gross_on_bs`` carrier alongside ``drawn_amount``; leaving one
        # summed and the other ``.first()``-ed made the two halves of one gross
        # figure disagree. Measured pre-fix: interest collapsed to 30,769.23 of a
        # 40,000.00 parent (-23.1% CRR, -47% B31).
        "collateral_adjusted_value",
        "interest",
        # The on-balance-sheet netting PART of ``collateral_adjusted_value`` (CRR
        # Art. 219), allocated across split legs with it. It has to collapse the
        # way the column it is part of does: ``.first()`` beside a summed total
        # would leave one leg's netting against the whole parent's collateral.
        "on_bs_netting_adjusted_value",
        # Read off the COLLAPSED frame by analysis/reconciliation.py, which takes
        # ``*spec.explain_columns, *spec.input_columns`` and not only
        # ``our_columns``. All five are pro-rata allocated across split legs, so
        # ``.first()`` returned one leg's share: a collateral break report showed
        # four type-level inputs that did not foot to the
        # ``collateral_adjusted_value`` they exist to explain. No compared verdict
        # changed -- these are explanatory payload -- but a self-inconsistent
        # diagnostic on a frame a human debugs is worse than a wrong number
        # nobody reads.
        "collateral_financial_value",
        "collateral_re_value",
        "collateral_receivables_value",
        "collateral_other_physical_value",
        "guarantee_amount",
    }
)

# Columns that carry a row's link to its pre-concatenation base exposure. The
# collapse helper coalesces whichever are present, in order (then falls back to
# exposure_reference), to derive the parent/base grain.
# ``source_exposure_reference`` is the primary, always-present base: unify.py sets
# it on loans/contingents, facility_undrawn.py sets it to the facility reference
# (recovering undrawn / MOF rows the parent-link columns cannot), the equity path
# and synthetic CCR/SFT builders set it too. It is listed first so it wins the
# coalesce; guarantee (``parent_exposure_reference``) and RE-split
# (``split_parent_id``) recovery is unchanged because on those sub-rows the base
# equals the parent link. The latter two are retained as defensive fallbacks for
# result parquets written before ``source_exposure_reference`` existed (typed null
# there -> fall through). All three are declared required on the sealed
# aggregator-exit edge, so they are always present on a live results frame.
RECON_PARENT_KEY_COLUMNS: tuple[str, ...] = (
    "source_exposure_reference",
    "parent_exposure_reference",
    "split_parent_id",
)

# Ratio columns that are meaningless when summed/first-ed across sub-rows and must
# be recomputed as sum(rwa) / sum(ead) after the collapse group-by.
RECON_RATIO_COLUMNS: tuple[str, ...] = ("risk_weight", "risk_weight_effective")

# Categorical columns whose within-group disagreement is surfaced when a coarse
# reconciliation key aggregates rows of mixed class/approach.
RECON_HETEROGENEITY_COLUMNS: tuple[str, ...] = ("exposure_class", "approach_applied")
