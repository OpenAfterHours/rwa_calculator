"""
Domain enums for RWA calculator.

Defines core enumerations used throughout the calculation pipeline:
- RegulatoryFramework: CRR vs Basel 3.1 toggle
- ExposureClass: Credit risk exposure classifications
- ApproachType: Calculation approach (SA, F-IRB, A-IRB)
- CQS: Credit Quality Steps for external ratings
- CollateralType: Categories of eligible collateral
- IFRSStage: IFRS 9 provision staging

These enums provide type safety and self-documenting code for the
dual-framework support (CRR until Dec 2026, Basel 3.1 from Jan 2027).
"""

from __future__ import annotations

from enum import IntEnum, StrEnum


class RegulatoryFramework(StrEnum):
    """
    Regulatory framework for RWA calculations.
    """

    CRR = "CRR"
    """
    Capital Requirements Regulation (EU 575/2013) - Basel 3.0.

    Effective until 31 December 2026.
    Key features: SME supporting factors, simpler LTV treatment.
    """

    BASEL_3_1 = "BASEL_3_1"
    """
    PRA PS1/26 UK implementation of Basel 3.1.

    Effective from 1 January 2027.
    Key features: Output floor, LGD floors, differentiated PD floors.
    """


class ExposureClass(StrEnum):
    """
    Exposure classes for credit risk classification (CRR Art. 112, Basel 3.1 CRE20).
    """

    CENTRAL_GOVT_CENTRAL_BANK = "central_govt_central_bank"
    """Central government and central bank exposures (CRR Art. 112(a), CRE20.7-15)"""

    INSTITUTION = "institution"
    """Exposures to institutions (CRR Art. 112(1)(f), CRE20.16-21)"""

    CORPORATE = "corporate"
    """Corporate exposures (CRR Art. 112(g), CRE20.22-25)"""

    CORPORATE_SME = "corporate_sme"
    """SME corporate (turnover <= EUR 50m / GBP 44m)"""

    RETAIL_MORTGAGE = "retail_mortgage"
    """Mortgage-secured exposures to a retail counterparty (CRR Art. 112(1)(i),
    CRE20.71-81). Class (i) — "exposures secured by mortgages on immovable
    property" under CRR, "real estate exposures" under PRA PS1/26 — is defined by
    the SECURITY, not by the counterparty, and outranks retail (h) in the
    PS1/26 Art. 112(2) Table A2 ranking. That is why the C 07.00 / C 09.01
    class (i) key legitimately absorbs ``RESIDENTIAL_MORTGAGE`` and
    ``COMMERCIAL_MORTGAGE`` alongside this member."""

    RESIDENTIAL_MORTGAGE = "residential_mortgage"
    """Residential mortgage exposures emitted by the SA real-estate loan-splitter
    for non-retail counterparties (CRR Art. 125, PRA PS1/26 Art. 124F).
    Set by ``engine/re_split/`` on the secured child row of a
    property-collateralised SA exposure whose original class was non-RE."""

    COMMERCIAL_MORTGAGE = "commercial_mortgage"
    """Commercial mortgage exposures emitted by the SA real-estate loan-splitter
    (CRR Art. 126, PRA PS1/26 Art. 124H). Set by ``engine/re_split/``
    on the secured child row (split mode) or whole-loan reclassified row
    (Art. 124H(3) corporate path)."""

    RETAIL_QRRE = "retail_qrre"
    """Retail - qualifying revolving retail exposures (CRE30.23-24)"""

    RETAIL_OTHER = "retail_other"
    """Retail - other (CRR Art. 112(h), CRE20.65-70)"""

    SPECIALISED_LENDING = "specialised_lending"
    """Specialised lending - slotting approach (CRE33)"""

    CIU = "ciu"
    """Units or shares in collective investment undertakings (CRR Art. 112(1)(o),
    PRA PS1/26 Art. 112(1)(o), CRE60). Class (o) and class (p) are DISJOINT in
    both regimes, distinguished by the article that supplies the risk weight:
    Arts. 132-132C for (o), Art. 133 for (p). PS1/26 Art. 112(2) Table A2 ranks
    (o) at row (2), above (p) at row (3) and above real estate at row (7); the
    COREP Annex II decision tree answers its point-(p) gate ("see also Article
    133 CRR") NO for a CIU and routes it to the rank-5 (l)+(o) gate, which
    states those two classes are "disjoint among themselves". A CIU is
    identified by ``equity_type == "ciu"`` on the equity input table, never by
    the counterparty's ``entity_type`` — a CIU wrapper's counterparty is an
    ordinary corporate or equity entity."""

    EQUITY = "equity"
    """Equity exposures (CRR Art. 112(p), CRE20.58-62)"""

    DEFAULTED = "defaulted"
    """Exposures in default (CRR Art. 112(j), CRE20.88-90)"""

    PSE = "pse"
    """Exposures to PSEs (CRR Art. 112(c), CRE20.7-15)"""

    MDB = "mdb"
    """Exposures to MDBs (CRR Art. 117)"""

    INTERNATIONAL_ORGANISATION = "international_organisation"
    """Exposures to named international organisations (CRR Art. 112(1)(e), Art. 118)"""

    RGLA = "rgla"
    """Regional government and local authorities (CRR Art. 115)"""

    COVERED_BOND = "covered_bond"
    """Covered bonds (CRR Art. 129, PRA PS1/26 Art. 129)"""

    HIGH_RISK = "high_risk"
    """Items associated with particularly high risk (CRR Art. 112(1)(k), Art. 128)"""

    OTHER = "other"
    """Other items (CRR Art. 112(q))"""


class ExposureSubclass(StrEnum):
    """
    Corporate exposure sub-classes for the Basel 3.1 COREP split (PRA PS1/26 Art. 147A(1)).

    Derived by the Classifier (Basel 3.1 only — CRR leaves it null) for rows whose
    ``exposure_class`` is corporate / corporate_sme. Routes the C 02.00 / OF 02.00
    F-IRB corporate sub-rows (0295/0296/0297) and the A-IRB sub-rows (0355/0356).
    """

    CORPORATE_FINANCIAL_LARGE = "corporate_financial_large"
    """Financial sector entity OR large corporate (annual revenue > GBP 440m).

    Art. 147A(1)(e): FSE and large corporates are F-IRB only — COREP row 0295."""

    CORPORATE_OTHER = "corporate_other"
    """Other general corporate (non-FSE, non-large, non-SME).

    Art. 147A(1)(f): COREP row 0297 (F-IRB) / 0356 (A-IRB)."""

    CORPORATE_SME = "corporate_sme"
    """Corporate SME (turnover <= GBP 44m).

    Art. 147A(1)(f): COREP row 0296 (F-IRB) / 0355 (A-IRB)."""


class ApproachType(StrEnum):
    """
    Calculation approach for credit risk.
    """

    SA = "standardised"
    """Standardised Approach - risk weights from lookup tables"""

    FIRB = "foundation_irb"
    """Foundation IRB - bank-estimated PD, supervisory LGD/EAD"""

    AIRB = "advanced_irb"
    """Advanced IRB - bank-estimated PD, LGD, EAD"""

    SLOTTING = "slotting"
    """Slotting approach for specialised lending (CRE33)"""

    EQUITY = "equity"
    """Equity approach - routes to equity calculator or SA equity risk weights"""


class CQS(IntEnum):
    """
    Credit Quality Steps for external ratings mapping.
    """

    CQS1 = 1
    """CQS 1: AAA to AA- (S&P/Fitch), Aaa to Aa3 (Moody's)"""

    CQS2 = 2
    """CQS 2: A+ to A-"""

    CQS3 = 3
    """CQS 3: BBB+ to BBB-"""

    CQS4 = 4
    """CQS 4: BB+ to BB-"""

    CQS5 = 5
    """CQS 5: B+ to B-"""

    CQS6 = 6
    """CQS 6: CCC+ and below"""

    UNRATED = 0
    """UNRATED: Applies when no eligible rating exists (uses 0 for type handling)"""


class CollateralType(StrEnum):
    """
    Categories of eligible collateral for CRM.

    Determines applicable haircuts and LGD treatment based on CRR Art. 197-199 and CRE22.
    """

    FINANCIAL = "financial"
    """Cash and eligible financial collateral (CRE22.40)"""

    IMMOVABLE = "immovable"
    """Real estate / immovable property (CRE22.72-78)"""

    RECEIVABLES = "receivables"
    """Eligible receivables (CRE22.65-66)"""

    OTHER_PHYSICAL = "other_physical"
    """Other eligible physical collateral (CRE22.67-71)"""

    OTHER = "other"
    """Collateral not eligible for CRM"""


class IFRSStage(IntEnum):
    """
    IFRS 9 expected credit loss staging.
    """

    STAGE_1 = 1
    """Stage 1: 12-month ECL (performing)"""

    STAGE_2 = 2
    """Stage 2: Lifetime ECL, not credit-impaired"""

    STAGE_3 = 3
    """Stage 3: Lifetime ECL, credit-impaired (defaulted)"""


class ErrorSeverity(StrEnum):
    """
    Severity levels for calculation errors.
    """

    WARNING = "warning"
    """Informational warning - calculation proceeds"""

    ERROR = "error"
    """Error that may affect result accuracy"""

    CRITICAL = "critical"
    """Critical error that may invalidate results"""


class ErrorCategory(StrEnum):
    """
    Categories for calculation errors.
    """

    DATA_QUALITY = "data_quality"
    """Missing or invalid input data"""

    BUSINESS_RULE = "business_rule"
    """Violation of regulatory business rules"""

    SCHEMA_VALIDATION = "schema_validation"
    """Schema validation failures"""

    CONFIGURATION = "configuration"
    """Configuration issues"""

    CALCULATION = "calculation"
    """Internal calculation errors"""

    HIERARCHY = "hierarchy"
    """Hierarchy resolution issues"""

    CRM = "crm"
    """CRM application issues"""

    CLASSIFICATION = "classification"
    """Exposure classification issues"""

    SCOPE = "scope"
    """Reporting-scope resolution issues — reporting-entity registry validity,
    book-to-entity attribution, and intragroup tagging (CRR Art. 6 / 11-18
    individual / sub-consolidated / consolidated levels of application)."""

    CCR_LEGAL = "ccr_legal"
    """CCR legal-enforceability issues — non-enforceable netting set falls
    back to single-trade NS treatment (CRR Art. 272(4); Art. 295-297)."""

    CCR_WWR_SPECIFIC = "ccr_wwr_specific"
    """CCR specific wrong-way risk — trade with ``is_specific_wwr=True`` is
    broken out into a synthetic single-trade netting set with LGD=100%
    (CRR Art. 291(1)(b), 291(4)-(5))."""

    CCR_WWR_GENERAL = "ccr_wwr_general"
    """CCR general wrong-way risk — netting set carries
    ``has_general_wwr_flag=True`` indicating positive correlation between
    counterparty PD and exposure size (CRR Art. 291(1)(a), 291(6))."""


class SlottingCategory(StrEnum):
    """
    Supervisory slotting categories for specialised lending (CRE33.5-8).
    """

    STRONG = "strong"
    """70% RW (50% if < 2.5yr maturity)"""

    GOOD = "good"
    """90% RW (70% if < 2.5yr maturity)"""

    SATISFACTORY = "satisfactory"
    """115% RW"""

    WEAK = "weak"
    """250% RW"""

    DEFAULT = "default"
    """0% RW (100% provisioning expected)"""


class SpecialisedLendingType(StrEnum):
    """
    Types of specialised lending exposures (CRE33.1-4).
    """

    PROJECT_FINANCE = "project_finance"
    """Project Finance"""

    OBJECT_FINANCE = "object_finance"
    """Object Finance"""

    COMMODITIES_FINANCE = "commodities_finance"
    """Commodities Finance"""

    IPRE = "ipre"
    """Income-producing real estate"""

    HVCRE = "hvcre"
    """High-volatility commercial real estate"""


class ProjectPhase(StrEnum):
    """
    Project-finance phases for the Basel 3.1 SA weights (PRA PS1/26 Art. 122B).

    The ``specialised_lending.project_phase`` input vocabulary. Art. 122B(3)
    defines the operational phase by conditions the firm must show, so a
    project-finance exposure with no recognised phase is treated as
    PRE_OPERATIONAL under Basel 3.1.
    """

    PRE_OPERATIONAL = "pre_operational"
    """Before the Art. 122B(3) operational conditions are met (130%)"""

    OPERATIONAL = "operational"
    """Art. 122B(3) operational phase (100%)"""

    HIGH_QUALITY_OPERATIONAL = "high_quality_operational"
    """Operational and high quality per Art. 122B(5) (80%, Art. 122B(4))"""


class PropertyType(StrEnum):
    """
    Property types for real estate collateral.
    """

    RESIDENTIAL = "residential"
    """Residential property"""

    COMMERCIAL = "commercial"
    """Commercial property"""

    ADC = "adc"
    """Acquisition, Development, Construction (ADC)"""


class Seniority(StrEnum):
    """
    Seniority of exposure for LGD determination.
    """

    SENIOR = "senior"
    """
    Senior unsecured debt - first claim after secured creditors.

    Under F-IRB, senior exposures get 45% LGD.
    """

    SUBORDINATED = "subordinated"
    """
    Subordinated unsecured debt - claim after senior unsecured creditors.

    Under F-IRB, subordinated exposures get 75% LGD.
    Under Basel 3.1 SA, subordinated debt gets flat 150% RW (CRE20.47).
    """


class SCRAGrade(StrEnum):
    """
    Standardised Credit Risk Assessment Approach (SCRA) grades (Basel 3.1 CRE20.16-21).

    Short-term (≤3m) risk weights differ from long-term — see B31_SCRA_SHORT_TERM_RISK_WEIGHTS.
    """

    A = "A"
    """Meets all minimum requirements + buffers → 40% RW (>3m), 20% (≤3m)"""

    A_ENHANCED = "A_ENHANCED"
    """CET1 >= 14% AND leverage ratio >= 5% → 30% RW (>3m), 20% (≤3m) (CRE20.19)"""

    B = "B"

    C = "C"
    """Below minimum regulatory requirements → 150% RW"""


SCRAGrade.B.__doc__ = (
    "Substantial credit risk but meets published minimum requirements "
    "(excluding buffers) (Art. 121(1)(b)) -> 75% RW (>3m), 50% (<=3m)"
)


class CommitmentType(StrEnum):
    """
    Commitment types for CCF determination.

    Affects credit conversion factors for undrawn amounts.
    """

    UNCONDITIONALLY_CANCELLABLE = "unconditionally_cancellable"
    """Unconditionally Cancellable - 0% CCF under SA (10% under Basel 3.1)"""

    COMMITTED = "committed"
    """Other committed facilities - 40% or higher CCF"""

    TRADE_FINANCE = "trade_finance"
    """Trade finance - 20% CCF"""

    DIRECT_CREDIT_SUBSTITUTE = "direct_credit_substitute"
    """Direct credit substitutes - 100% CCF"""


class RiskType(StrEnum):
    """
    Off-balance sheet risk categories for CCF determination.

    The CRR Annex I categories (via CRR Art. 111) and their PRA PS1/26 Art. 111
    Table A1 rows. The SAME code can carry a different factor per regime (OC,
    LR) and the two regimes classify some products differently — CRR Annex I
    2(a)/2(b)(i) puts documentary credits not secured by the shipment and
    shipping / customs / tax bonds in medium risk (50%) where Table A1 row 6
    gives them 20% — so a product-level input should use ``obs_product`` and
    let the regime's pack map choose the code (CM-07 / CM-08).
    """

    FR = "full_risk"
    """
    Full Risk - 100% CCF under SA and F-IRB (Table A1 Row 1, CRR Annex I 1)

    -- Issued credit substitutes: financial guarantees having the character of
       credit substitutes, credit derivatives, acceptances, endorsements, and
       irrevocable standby LCs that ARE credit substitutes (Annex I 1(f) /
       Table A1 Row 1(e)). A standby LC that is not a credit substitute is MLR.
    """

    FRC = "full_risk_commitment"
    """
    Full Risk Commitment - 100% CCF under SA and F-IRB (Table A1 Row 2)

    Commitments with certain drawdown, distinct from Row 1 (credit substitutes).
    -- Factoring / invoice discounting facilities
    -- Outright forward purchase agreements
    -- Asset sale and repurchase agreements (repos)
    -- Forward deposits
    -- Partly-paid shares and securities
    -- Other commitments with certain drawdowns

    Ref: PRA PS1/26 Art. 111 Table A1 Row 2, CRR Annex I para 2
    Under Basel 3.1 A-IRB, these cannot use own-estimate CCFs even if revolving
    (Art. 166D(1)(a) carve-out).
    """

    MR = "medium_risk"
    """
    Medium Risk - 50% CCF under SA (Table A1 Row 4(a)), 75% under CRR F-IRB
    (Art. 166(8)(d)) when ``is_obs_commitment=True``

    Medium-risk *commitments*: NIFs and RUFs (CRR Annex I 2(b)(iii)). NOT for
    ordinary committed undrawn facilities — those are ``OC`` (CRR 50% / 20% by
    original maturity, Basel 3.1 Row 5 40%; as ``MR`` they would take 50%
    under Basel 3.1) — and NOT for standby LCs (``FR`` when a credit
    substitute, ``MLR`` when not). Distinct from issued OBS items, which carry
    ``RiskType.MR_ISSUED``.
    """

    MR_ISSUED = "medium_risk_issued"
    """
    Medium Risk Issued - 50% CCF under SA (Table A1 Row 3, CRR Annex I 2)

    Issued medium-risk off-balance-sheet items (``is_obs_commitment=False``):
    Table A1 Row 3 "other issued off-balance sheet items that do not have the
    character of credit substitutes"; under CRR also documentary credits issued
    or confirmed that are not secured by the shipment (Annex I 2(a)) and
    shipping guarantees, customs and tax bonds (2(b)(i)) — the CRR
    ``obs_product`` map books those here, while Basel 3.1 Table A1 row 6 gives
    them 20% (MLR). Performance / tender / bid bonds, warranties and
    non-credit-substitute standby LCs are MLR (20%) in BOTH regimes (Annex I
    3(a)(ii)-(iii), Table A1 Row 6(b)-(c)), not MR_ISSUED. Same 50% SA CCF as
    ``MR`` but conceptually distinct: the bank has *issued* a contingent rather
    than *committed* to extend credit. CRR F-IRB: Art. 166(10)(b) -> 50%, or
    the Art. 166(8)(b) 20% for a short-term trade LC.
    """

    MLR = "medium_low_risk"
    """
    Medium Low Risk - 20% CCF under SA (Table A1 Row 6, CRR Annex I 3(a));
    CRR F-IRB 20% for an issued item (Art. 166(10)(c)), 75% for a commitment

    -- Issued trade / performance items: warranties, tender and performance
       bonds, advance payment and retention guarantees, non-credit-substitute
       guarantees and standby LCs, self-liquidating (shipment-secured)
       documentary credits; under Basel 3.1 also every documentary credit and
       shipping / customs / tax bonds (Row 6(a), (d)).
    -- NOT for commitments: the CRR "MLR for a commitment of up to one year"
       encoding (Annex I 3(b)(i)) takes Row 6's 20% under Basel 3.1 instead of
       Row 5's 40% — use ``OC``, which applies the CRR maturity split itself.
    """

    OC = "other_commit"
    """
    Other Commitments - 40% CCF under Basel 3.1 SA (PRA Art. 111 Table A1 Row 5)

    -- Every ordinary committed undrawn facility not in another row. Under CRR
       the engine splits it on ORIGINAL maturity: 50% above one year (Annex I
       2(b)(ii)), 20% up to one year (3(b)(i)); CRR F-IRB 75% (Art. 166(8)(d)).
    """

    LR = "low_risk"
    """
    Low Risk - unconditionally cancellable commitments
    -- CRR: 0% under SA (Annex I 4) and F-IRB (Art. 166(8)(a)).
    -- Basel 3.1: 10% under SA and F-IRB (Table A1 Row 7, via Art. 166C).
    """

    # CCR provenance tags (CRR Art. 271). Surface members so consumers can
    # reference RiskType.CCR_DERIVATIVE / RiskType.CCR_SFT instead of bare
    # strings. The literal values match VALID_RISK_TYPES_INPUT in
    # data/schemas.py exactly so existing input validation keeps working.
    CCR_DERIVATIVE = "CCR_DERIVATIVE"
    """
    Counterparty Credit Risk - OTC derivative.

    Synthetic-exposure tag emitted by the SA-CCR pipeline stage for one row
    per netting set. drawn_amount carries the SA-CCR EAD (alpha x (RC + PFE))
    directly; no CCF conversion applies.
    """

    CCR_SFT = "CCR_SFT"
    """
    Counterparty Credit Risk - securities financing transaction.

    Synthetic-exposure tag emitted by the CCR pipeline stage for SFTs
    (repos, securities lending). EAD is computed via the Financial Collateral
    Comprehensive Method (FCCM) per CRR Art. 271(2) and Art. 220-223:
    ``E* = max(0, E·(1+HE) − CVA·(1−HC−HFX))``. The ``ccr_method`` column
    carries the ``"fccm_sft"`` discriminator on rows tagged with CCR_SFT.
    """

    # Own-funds lines minted by the CCR stage. Their ``drawn_amount`` is an own
    # funds REQUIREMENT, not an exposure value: the SA chain pins RW to 12.5
    # (Art. 92(3)(ca) / CCR Part Art. 308(3), 309(2)), the classifier keeps them
    # SA and the CRM stage gives them no mitigation (engine/crm/own_funds_lines.py).
    # Engine-minted only — not accepted on any input table.
    SETTLEMENT_FAILED_TRADE = "SETTLEMENT_FAILED_TRADE"
    """Settlement-risk own funds for an unsettled transaction (CRR Art. 378-380)."""

    CCR_DEFAULT_FUND = "CCR_DEFAULT_FUND"
    """Own funds for a CCP default-fund contribution (CCR (CRR) Part Art. 307-310)."""


class PermissionMode(StrEnum):
    """
    High-level permission mode for the calculation.

    Controls whether the firm uses the Standardised Approach for all exposures
    or routes exposures to IRB based on model-level permissions.

    When IRB is selected, approach routing is driven entirely by the
    ``model_permissions`` input table — each model's approved approach
    (AIRB, FIRB, slotting) is resolved per-exposure. Exposures without
    a matching model permission fall back to SA.
    """

    STANDARDISED = "standardised"
    """All exposures use the Standardised Approach."""

    IRB = "irb"
    """
    IRB approaches permitted, driven by model-level permissions.

    Requires ``model_permissions`` input data. Without it, all exposures
    fall back to SA with a warning.
    """


class EquityType(StrEnum):
    """
    Types of equity exposures for risk weight determination.

    Used for both Article 133 (SA) and Article 155 (IRB Simple) approaches.
    """

    CENTRAL_BANK = "central_bank"
    """Central bank equity - 0% CRR SA (sovereign treatment)"""

    LISTED = "listed"
    """Listed equity on recognised exchange - 100% CRR SA / 250% B31 SA (never higher risk) / 290% IRB Simple"""

    EXCHANGE_TRADED = "exchange_traded"
    """Explicitly exchange-traded - 100% CRR SA / 250% B31 SA (never higher risk) / 290% IRB Simple"""

    GOVERNMENT_SUPPORTED = "government_supported"
    """Government programme equity - 100% CRR SA / 250% B31 SA (Art. 133(3); 400% if unlisted with business age < 5y, Art. 133(4)) / 190% IRB Simple"""

    UNLISTED = "unlisted"
    """Unlisted equity - 100% CRR SA (Art. 133(2)) / 250% B31 SA / 370% IRB Simple"""

    SPECULATIVE = "speculative"
    """Asserted higher-risk equity - 100% CRR SA (Art. 133(2)) / 400% B31 SA (Art. 133(4), unless listed or business age >= 5y, then 250%) / 370% IRB Simple"""

    PRIVATE_EQUITY = "private_equity"
    """Private equity holdings - 100% CRR SA (Art. 133(2)) / 400% B31 SA (Art. 133(4), unlisted and business age < 5y or unknown) / 370% IRB Simple"""

    PRIVATE_EQUITY_DIVERSIFIED = "private_equity_diversified"
    """PE in diversified portfolio - 100% CRR SA / 400% B31 SA (Art. 133(4), unlisted and business age < 5y or unknown) / 190% IRB Simple"""

    SUBORDINATED_DEBT = "subordinated_debt"
    """Subordinated debt / non-equity own funds - 100% CRR SA / 150% B31 SA (Art. 133(1))"""

    CIU = "ciu"
    """Collective investment undertakings - 1,250% fallback under both CRR and B31 SA (Art. 132(2)) when neither look-through (Art. 132A(1)) nor mandate-based (Art. 132A(2)) approach is applied"""

    OTHER = "other"
    """Other equity exposures - 100% CRR SA (Art. 133(2)) / 250% B31 SA / 370% IRB Simple"""


EquityType.CIU.__doc__ = (
    "Collective investment undertakings - 1,250% fallback under both CRR "
    "and B31 SA (Art. 132(2)) when neither look-through (Art. 132A(1)) nor "
    "mandate-based (Art. 132A(2)) approach is applied"
)


class EquityApproach(StrEnum):
    """
    Equity exposure calculation approach.
    """

    SA = "sa"
    """
    Article 133 Standardised Approach:
    - CRR: 0% central bank, 100% all other equity (Art. 133(2) flat)
    - B31: 0% central bank, 150% subordinated debt, 250% standard (incl.
      govt-supported and Art. 133(6)(c) significant investments), 400% higher-risk
    """

    IRB_SIMPLE = "irb_simple"
    """
    Article 155 IRB Simple Risk Weight Method:
    - 190% for diversified private equity
    - 290% for exchange-traded
    - 370% for other equity
    """

    PD_LGD = "pd_lgd"
    """
    Article 155(3) PD/LGD approach (CRR only):
    Risk-weighted exposure amounts use the corporate IRB K formula (Art. 153(1))
    with supervisory parameters from Art. 165 — PD floors (165(1)), LGD 65%/90%
    (165(2)), and fixed M = 5 years (165(3)). A 1.5x scaling applies where the
    institution lacks Art. 178 default-definition data (155(3)).
    """

    IRB_FIXED_RISK_WEIGHT = "irb_fixed_rw"
    """
    CRR equity of an IRB firm that attracts a fixed risk weight OUTSIDE the
    Art. 155 approaches (CRR only): today the Art. 48(4) 250% leg
    (``is_significant_investment``), which Art. 155(1) excludes from paragraphs
    2-4. COREP Annex II, C 10.01 row 0110 "Equity exposures subject to risk
    weights": equity "which attract a fixed risk weight treatment (without however
    being explicitly treated according to the Simple Risk Weight approach or the
    (temporary or permanent) partial use of the credit risk standardised
    approach)" -- so IRB-umbrella equity (C 02.00 row 0420), neither Art. 155(2)
    simple-RW equity (Pillar 3 CR10.5, OV1 UK 4a) nor SA equity (C 07.00).
    """


class InstitutionType(StrEnum):
    """
    Institution type for output floor applicability (PRA PS1/26 Art. 92 para 2A).

    The output floor applies only to specific (institution_type, reporting_basis)
    combinations. Exempt entities use U-TREA (no floor add-on).
    """

    STANDALONE_UK = "standalone_uk"
    """Stand-alone UK institution — floor applies on individual basis (para 2A(a)(i))."""

    RING_FENCED_BODY = "ring_fenced_body"
    """Ring-fenced body in a sub-consolidation group — floor applies on
    sub-consolidated basis (para 2A(a)(ii)). Exempt at individual level (para 2A(c))."""

    NON_RING_FENCED = "non_ring_fenced"
    """Non-ring-fenced institution on sub-consolidated basis — exempt (para 2A(b))."""

    INTERNATIONAL_SUBSIDIARY = "international_subsidiary"
    """International subsidiary CRR consolidation entity — exempt (para 2A(d))."""

    CRR_CONSOLIDATION_ENTITY = "crr_consolidation_entity"
    """Non-international-subsidiary CRR consolidation entity — floor applies
    on consolidated basis (para 2A(a)(iii))."""


class ReportingBasis(StrEnum):
    """
    Basis on which the capital calculation is performed.

    Determines output floor applicability in combination with InstitutionType
    (PRA PS1/26 Art. 92 para 2A, Reporting (CRR) Part Rule 2.2A).
    """

    INDIVIDUAL = "individual"
    """Individual entity basis — applies to stand-alone UK institutions."""

    SUB_CONSOLIDATED = "sub_consolidated"
    """Sub-consolidated basis — applies to ring-fenced body sub-groups."""

    CONSOLIDATED = "consolidated"
    """Consolidated basis — applies to UK group-level CRR consolidation entities."""


class CRMCollateralMethod(StrEnum):
    """
    Method for recognising financial collateral in credit risk mitigation.

    Institutions must elect one method for financial collateral recognition.
    The choice applies firm-wide for all SA exposures (CRR Art. 191A / PRA PS1/26 Art. 191A).
    IRB exposures always use the Foundation Collateral Method regardless.
    """

    COMPREHENSIVE = "comprehensive"
    """Financial Collateral Comprehensive Method (Art. 223-224).

    Default method. Reduces EAD via supervisory haircuts applied to collateral
    market values (H_c, H_fx, maturity mismatch). Both SA and IRB eligible.
    """

    SIMPLE = "simple"
    """Financial Collateral Simple Method (Art. 222).

    SA-only. Substitutes the risk weight on the collateralised portion with the
    collateral's own SA risk weight, subject to a 20% floor. EAD is NOT reduced.
    Special 0% RW for same-currency cash deposits and 0%-RW sovereign bonds.
    """


class AIRBCollateralMethod(StrEnum):
    """
    A-IRB collateral recognition method under Basel 3.1 (Art. 169A/169B).

    Under Basel 3.1, A-IRB firms must use one of two methods to recognise
    collateral in LGD estimates. Under CRR, A-IRB is free-form (no method
    constraint). Art. 191A Part 2 governs the choice.
    """

    LGD_MODELLING = "lgd_modelling"
    """LGD Modelling Collateral Method (Art. 169A).

    Default for A-IRB under Basel 3.1.  The firm models collateral effects
    directly in its LGD estimates.  When the firm has sufficient data to model
    a collateral type in a jurisdiction (Art. 169A(1)(a)), own LGD captures
    collateral effects — the calculator keeps the modelled LGD.  When data is
    insufficient (Art. 169B), the calculator falls back to the Foundation
    Collateral Method formula (Art. 230/231) with the firm's own unsecured LGD
    as LGDU instead of the supervisory value.
    """

    FOUNDATION = "foundation"
    """Foundation Collateral Method (Art. 229-231).

    A-IRB firm elects to use the same Foundation Collateral Method as F-IRB,
    with supervisory LGDS values and supervisory LGDU.  Same formula and
    parameters as F-IRB collateral recognition.
    """


class PpuReason(StrEnum):
    """
    Legal basis for routing an IRB-eligible exposure to the Standardised Approach.

    Carried on ``model_permissions`` rows whose ``approach="standardised"`` and
    threaded onto the classifier output. Provenance-only — it does not alter the
    SA risk weight or RWA. Drives the COREP C 07.00 / OF 07.00 Section 1
    "of which" split:

    - any ``ART_150_1_*`` permanent partial use condition  -> row 0050
      ("of which: Exposures under permanent partial use of SA")
    - ``ART_148_ROLLOUT`` sequential roll-out               -> row 0060
      ("of which: Exposures under sequential IRB implementation")
    - null / no-match (SA fallback, no permission)          -> neither (row 0010 only)

    Regime status of the Art. 150(1) points the ``ART_150_1_*`` members name:

    - UK CRR (to 31 Dec 2026): points (a)-(j) are all in the text, but point (f)
      cross-refers to a paragraph the UK omitted (see ``ART_150_1_F``).
    - Basel 3.1 (PS1/26, from 1 Jan 2027): points (a)-(d) and (f)-(j) are
      "[Note: Provision left blank]", i.e. deleted. Of these members only point (e)
      survives, beside the new points (k) (whole roll-out classes) and (l) (types of
      exposures), whose limbs are the ``ART_150_1_K_*`` / ``ART_150_1_L_*`` members.
      The deleted codes are still accepted on Basel 3.1 runs — the value is
      provenance only and moves no risk weight — but OF 08.07 has no column for
      them, so their RWEA is reported in column 0140 ("Other").

    On Basel 3.1 the member also picks the OF 08.07 RWEA column: (e) 0070,
    (k)(i)-(iii) 0080-0100, (l)(i)-(ii) 0110-0120, Art. 148 0130.

    References:
    - CRR Art. 150(1)(a)-(j): permanent partial use (PPU) conditions
    - PRA PS1/26 Appendix 1, Art. 150(1)(e), (k), (l) and (1A); Annex II §3.3.10.2
    - CRR Art. 148: sequential IRB roll-out
    """

    ART_150_1_A = "art_150_1_a"
    """Art. 150(1)(a): sovereign class — limited material counterparties, unduly burdensome."""

    ART_150_1_B = "art_150_1_b"
    """Art. 150(1)(b): institution class — limited material counterparties, unduly burdensome."""

    ART_150_1_C = "art_150_1_c"
    """Art. 150(1)(c): non-significant business units / immaterial exposure classes or types."""

    ART_150_1_D = "art_150_1_d"
    """Art. 150(1)(d): UK central government / Bank / RGLA / PSE with 0% RW public arrangements."""

    ART_150_1_E = "art_150_1_e"
    """Art. 150(1)(e): intra-group exposures to parent / subsidiary / sister entities."""

    ART_150_1_F = "art_150_1_f"
    """Art. 150(1)(f): inter-institution exposures meeting Art. 113(7) — inoperative in the UK.

    UK CRR (to 31 Dec 2026): point (f) is unamended and still cross-refers to
    Art. 113(7), but that paragraph (the institutional protection scheme provision)
    was omitted on 31.12.2020 by S.I. 2018/1401 reg. 111(3). The cross-reference is
    left dangling, so no UK exposure can meet point (f).

    Basel 3.1 (PS1/26, from 1 Jan 2027): point (f) is
    "[Note: Provision left blank]", i.e. deleted. PS1/26 reuses the number
    Art. 113(7) for an unrelated rule — the conditions a firm holding the
    Art. 113(6) intragroup 0% permission must keep meeting — so point (f) must not
    be read as pointing there. Intragroup PPU is point (e) (``ART_150_1_E``), not (f).
    """

    ART_150_1_G = "art_150_1_g"
    """Art. 150(1)(g): equity exposures to 0% RW entities under Chapter 2."""

    ART_150_1_H = "art_150_1_h"
    """Art. 150(1)(h): equity under government subsidy programmes (<= 10% own funds)."""

    ART_150_1_I = "art_150_1_i"
    """Art. 150(1)(i): minimum-reserve exposures identified in Art. 119(4)."""

    ART_150_1_J = "art_150_1_j"
    """Art. 150(1)(j): State / State-reinsured guarantees within Art. 215(2)."""

    ART_150_1_K_I = "art_150_1_k_i"
    """PS1/26 Art. 150(1)(k)(i): whole roll-out class — SA not significantly lower capital."""

    ART_150_1_K_II = "art_150_1_k_ii"
    """PS1/26 Art. 150(1)(k)(ii): whole roll-out class — cannot reasonably be modelled."""

    ART_150_1_K_III = "art_150_1_k_iii"
    """PS1/26 Art. 150(1)(k)(iii): whole roll-out class — immaterial."""

    ART_150_1_L_I = "art_150_1_l_i"
    """PS1/26 Art. 150(1)(l)(i): type of exposures — cannot reasonably be modelled."""

    ART_150_1_L_II = "art_150_1_l_ii"
    """PS1/26 Art. 150(1)(l)(ii): type of exposures — immaterial in aggregate."""

    ART_148_ROLLOUT = "art_148_rollout"
    """Art. 148: sequential IRB roll-out — temporary SA during a PRA-approved IRB plan."""
