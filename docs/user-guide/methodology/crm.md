---
verified: "2026-09-05 @ 0.3.32"
---

# Credit Risk Mitigation

**Credit Risk Mitigation (CRM)** techniques reduce the capital requirement for exposures by providing protection against default losses. The calculator supports collateral, guarantees, and provisions.

## Overview

```mermaid
flowchart TD
    A[Gross Exposure] --> B{CRM Available?}
    B -->|Yes| C{CRM Type}
    B -->|No| D[Calculate RWA on Gross]
    C -->|Collateral| E[Apply Haircuts]
    C -->|Guarantee| F[Substitution Approach]
    C -->|Provision| G[Reduce EAD/EL]
    E --> H[Net Exposure]
    F --> I[Split Exposure]
    G --> J[Adjusted Exposure]
    H --> K[Calculate RWA]
    I --> K
    J --> K
    D --> K
```

## Collateral

### Pledge Percentage

Collateral can be specified as a **percentage of the beneficiary's EAD** instead of an absolute `market_value`. Set `pledge_percentage` (decimal fraction, e.g. 0.5 = 50%) and leave `market_value` null or zero. The system resolves it to an absolute value before haircuts:

- **Direct** (loan/contingent): `market_value = pledge_percentage × exposure ead_gross`
- **Facility**: `market_value = pledge_percentage × sum(ead_gross)` across all facility exposures
- **Counterparty**: `market_value = pledge_percentage × sum(ead_gross)` across all counterparty exposures

When `market_value` is provided (non-null, non-zero), it takes priority and `pledge_percentage` is ignored.

### Financial Collateral

Financial collateral (cash, bonds, equity) directly reduces exposure.

#### Simple Method (SA Only)

The collateral's risk weight substitutes for the exposure's risk weight:

```python
# Protected portion uses collateral issuer's RW
RWA_protected = Protected_Amount × Collateral_RW

# Unprotected portion uses counterparty RW
RWA_unprotected = Unprotected_Amount × Counterparty_RW

# Total
RWA = RWA_protected + RWA_unprotected
```

A pledge that matures before the exposure does not count at all (Art. 239(1)): the calculator compares the pledge's residual maturity (its `residual_maturity_years`, or else its `maturity_date`) with the exposure's (from its `maturity_date`) at the reporting date, and removes the whole item when the pledge is shorter. A pledge made at facility or counterparty level is compared with the longest maturity in that pool. A pledge that matures on the exposure's own date still counts. The exposure's maturity is measured differently in the two regimes. Under CRR it is capped at five years, as CRR Art. 238(1) says, and a loan with no `maturity_date` is taken at the five-year cap. Under Basel 3.1 it is not capped, because PS1/26 Art. 238(1) applies the cap only to other methods. A Basel 3.1 loan with no `maturity_date` is treated as outliving every dated pledge, and in a facility or counterparty pool it stops a dated pool pledge from counting for every loan in the pool. That last treatment is a policy choice (an owner decision of 2026-11-30), not something the rule text settles, and it can move RWA either way, as described next. Removing a pledge usually raises RWA, but removing one weighted above the borrower lowers it, because the Simple Method puts no cap on the collateral's weight: such a pledge was raising RWA on the part it covered, or causing all the Simple-Method collateral on the exposure to be disregarded. Under Basel 3.1 the test also applies to an IRB exposure's standardised equivalent, so the output floor's S-TREA (and the floor threshold) moves the same ways where Simple-Method collateral other than a netted deposit matures before the loan; the IRB exposure's own RWA does not change.

On-balance-sheet netting under the Simple Method differs by regime. Under CRR a netted deposit is cash collateral (Art. 219), so it is weighted as Simple-Method cash and is subject to the same maturity test. Under Basel 3.1 the netted deposit reduces the SA exposure value instead (PS1/26 Art. 222(3A)(a)(i)), net of the Art. 219 currency and maturity adjustments, exactly as under the Comprehensive Method; any other Simple-Method collateral is weighted against the netted exposure value. So the RWA is lower than it was before this change in three cases: a deposit in another currency (the 8% Art. 219 currency adjustment replaces the Simple Method's 20% floor); a deposit and another pledge that together exceed the loan (the deposit is taken off the exposure value first rather than averaged at 0% against the other pledge); and a deposit beside a pledge weighted above the borrower, such as listed equity (without the deposit's 0% to average against, that pledge would raise RWA and is disregarded). An IRB exposure's standardised equivalent for the output floor still treats its netted deposit as Simple-Method cash. That cash stands in for the Art. 219 reduction, so it is not put through the maturity test, and its floor relief is what it was before this change.

#### Comprehensive Method

Applies haircuts to both exposure and collateral. See [`crm/haircuts.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/crm/haircuts.py) for the implementation.

!!! info "Conceptual Formula"
    ```python
    # Exposure with volatility adjustment
    E_adjusted = E × (1 + H_e)

    # Collateral with haircuts
    C_adjusted = C × (1 - H_c - H_fx)

    # Net exposure
    E_star = max(0, E_adjusted - C_adjusted)

    # RWA on net exposure
    RWA = E_star × Risk_Weight
    ```

### Supervisory Haircuts

Haircuts depend on collateral type, credit quality, and residual maturity. Cash has 0% haircut; government bonds range from 0.5% to 4% (CQS 1); equities are 15%-25%. A currency mismatch adds 8% (10-day basis, scaled for the liquidation period).

Three inputs decide whether those haircuts see the right facts:

- **Residual maturity.** `residual_maturity_years` wins; when it is null the residual is derived from the collateral's `maturity_date` (days to the reporting date / 365.25). Both the Table 1 maturity band and the Art. 237-239 maturity mismatch read it — a deposit that states only its maturity date is mismatch-adjusted like one that states its residual.
- **Currency.** A collateral row with **no** currency cannot show that it matches the exposure's currency, so it is treated as currency-mismatched (the 8% applies) and a rolled-up `CRM023` warning names it.
- **Attestation.** `is_eligible_financial_collateral` is the firm's attestation that the item meets the Art. 207(2)-(4) requirements (no material positive correlation, legal certainty, the operational requirements). Art. 207(1) applies "under all approaches and methods" (CRR) and names the Simple, Comprehensive and Foundation Collateral Methods (PS1/26), so the flag governs F-IRB as well as the SA: cash or other financial collateral with the flag `False` or unset reduces no SA exposure value and gives no F-IRB LGD\* relief, no Basel 3.1 A-IRB Art. 161(5) LGD-floor credit and no C 08.01 col 0180 amount, and a rolled-up `CRM031` warning names it. The loader treats an absent column as `False`.
- **Type.** `is_eligible_financial_collateral` reduces an SA exposure value only on an Art. 197 type (cash, debt securities, covered bonds, equity, gold, credit-linked notes). A flagged property, receivable, other-physical, life-insurance or unrecognised row is ignored for the SA reduction (and, under the Simple Method election, for the Art. 222 risk-weight substitution) and raises `CRM026`. A `bond` is categorised by its `issuer_type`: with a recognised issuer it is financial collateral on every path, including the F-IRB LGDS of 0%.

**Basel 3.1 — currency mismatch on non-financial collateral.** Under the Foundation Collateral Method, PS1/26 Art. 230(1) applies H_fx to every collateral type: ES is the collateral value "after the application of: (a) the volatility adjustment applicable for the type of collateral (HC) ... (b) a volatility adjustment for any currency mismatch between the exposure and the collateral (Hfx)". So a EUR property securing a GBP loan is valued at `MV × (1 − 40% − 8%)` at a 10-day period. CRR Art. 230 has no such term, and CRR keeps H_fx on financial collateral only (rulepack Feature `fcm_hfx_applies_to_non_financial`).

> **Details:** See [CRM Specification](../../specifications/crr/credit-risk-mitigation.md) for the complete haircut tables including Basel 3.1 changes (expanded maturity bands, increased equity haircuts).

### Collateral Calculation Example

**Exposure:**
- Corporate loan, £10m
- Counterparty RW: 100%

**Collateral:**
- Government bonds (CQS1), £8m
- Residual maturity: 3 years
- Same currency

**Calculation (Comprehensive Method):**
```python
# Haircuts
H_e = 0%  # Loan exposure
H_c = 2%  # Govt bond 1-5yr
H_fx = 0%  # Same currency

# Adjusted values
E_adjusted = 10,000,000 × (1 + 0.00) = 10,000,000
C_adjusted = 8,000,000 × (1 - 0.02 - 0.00) = 7,840,000

# Net exposure
E_star = max(0, 10,000,000 - 7,840,000) = 2,160,000

# RWA
RWA = 2,160,000 × 100% = £2,160,000

# vs. Gross RWA
Gross_RWA = 10,000,000 × 100% = £10,000,000

# Benefit: 78.4% reduction
```

### Physical Collateral

Physical collateral (real estate, equipment) provides CRM for IRB by reducing the supervisory LGD. Basel 3.1 significantly reduces F-IRB supervisory LGD values (e.g. CRE/RRE from 35% to 20%).

> **Details:** See [Key Differences — F-IRB Supervisory LGD](../../framework-comparison/key-differences.md#f-irb-supervisory-lgd) for the complete CRR vs Basel 3.1 comparison.

**Eligibility Requirements:**
- Legal certainty of enforcement
- Regular revaluation
- Proper documentation
- Insurance where appropriate

## Overcollateralisation (CRR Art. 230)

Non-financial collateral must meet overcollateralisation requirements before it can provide CRM benefit. This ensures sufficient excess coverage to absorb valuation uncertainty.

### Overcollateralisation Ratios

| Collateral Type | Required Ratio | Effectively Secured |
|----------------|---------------|-------------------|
| Financial | 1.0x | Full adjusted value |
| Receivables | 1.25x | Adjusted value / 1.25 |
| Real estate | 1.4x | Adjusted value / 1.4 |
| Other physical | 1.4x | Adjusted value / 1.4 |

```python
# Example: £1.4m of real estate collateral (after haircuts)
overcoll_ratio = 1.4
effectively_secured = 1_400_000 / 1.4  # = £1,000,000 of CRM benefit
```

### Minimum Coverage Thresholds

Physical collateral must cover a minimum portion of EAD to provide any benefit:

| Collateral Type | Minimum Coverage |
|----------------|-----------------|
| Financial | No minimum |
| Receivables | No minimum |
| Real estate | 30% of EAD |
| Other physical | 30% of EAD |

If the minimum threshold is not met, the non-financial collateral value is **zeroed** (no CRM benefit at all).

```python
# Example: EAD = £1,000,000, RE collateral adjusted value = £200,000
# Coverage = 200,000 / 1,000,000 = 20% < 30% threshold
# Result: collateral value set to £0 (threshold not met)
```

### Multi-Level Treatment

Financial and non-financial collateral are tracked separately through the multi-level allocation process (exposure, facility, counterparty levels). This ensures:

- Overcollateralisation ratios are applied per collateral type
- Minimum thresholds are checked against the total non-financial coverage
- Financial collateral is unaffected by the overcollateralisation requirements

## Guarantees

### Substitution Approach

The guaranteed portion is treated as an exposure to the guarantor:

```mermaid
flowchart LR
    A[£10m Exposure] --> B{Guaranteed?}
    B -->|£6m| C[Guarantor RW]
    B -->|£4m| D[Counterparty RW]
    C --> E[£6m × 20%]
    D --> F[£4m × 100%]
    E --> G[Total RWA = £5.2m]
    F --> G
```

### Eligible Guarantors

Art. 201(1) is an exhaustive list of the parties that may provide unfunded credit
protection, in both regimes (CRR Art. 201; PS1/26 Credit Risk Mitigation (CRR) Part
Art. 201). CRR Art. 194(5) and PS1/26 Art. 194(6)(c) make the list a precondition: a
guarantee from anyone else is not recognised.

| Guarantor type | Art. 201 limb | Eligible | Condition |
|----------------|---------------|----------|-----------|
| Central governments and central banks | (1)(a) | Yes | — |
| Regional governments and local authorities | (1)(b) | Yes | — |
| Multilateral development banks | (1)(c) | Yes | — |
| International organisations with a 0% risk weight | (1)(d) | Yes | — |
| Public sector entities | (1)(e) | Yes | — |
| Institutions (and financial institutions treated as institutions under Art. 119(5)) | (1)(f) | Yes | — |
| Other corporates, including parents, subsidiaries and affiliates | (1)(g), (2) | Yes | An ECAI credit assessment; or an internal rating where the guarantee takes the Parameter Substitution Method (see below). Otherwise CRM013 |
| Qualifying central counterparties (`entity_type` `ccp`, `is_qccp` True) | (1)(h) | Yes | — |
| Non-qualifying central counterparties (`ccp`, `is_qccp` False or not supplied) | treated as a corporate, (1)(g), (2) | Yes, as a corporate | An ECAI credit assessment; or an internal rating where the guarantee takes the Parameter Substitution Method. Otherwise CRM013 |
| Natural persons (`is_natural_person` True, or `entity_type` `individual`, `natural_person` or `retail`) | none | **No** | Not recognised; CRM013. The flag decides whatever the `entity_type`: a sole trader booked `corporate` is not a corporate entity, so a rating does not make it eligible |

A guarantee from an ineligible provider is not recognised: the covered part keeps the
borrower's own risk weight (or PD and LGD), no exposure moves to the guarantor's class
in COREP, and a CRM013 warning names the guarantor and the reason.

**An internal rating admits a corporate only under parameter substitution.** PS1/26
Art. 201(2) adds internally rated corporates *"for an exposure where an institution
calculates risk-weighted exposure amounts and expected loss amounts using the Parameter
Substitution Method"*; under the Risk-Weight Substitution Method Art. 201(1)(g) asks for
an ECAI assessment. The engine reads CRR Art. 201(1)(g)(ii) the same way, per exposure.
A guarantee takes parameter substitution only when all three hold: the borrower is
F-IRB or A-IRB, the guarantor has an internal PD, and the run would treat a direct
exposure to the guarantor under F-IRB or A-IRB (PS1/26 Appendix 1 Part 3). That last
test reads the two permission sources the calculator routes a direct loan by:

- **With a model permissions table** (in either permission mode): the guarantor's own
  internal rating must carry a `model_id` that a permission row grants F-IRB or A-IRB
  for the guarantor's IRB exposure class, passing the row's country and book-code
  filters (the guaranteed exposure's book code), with no `standardised` row for the
  same model and class.
- **Without one**: the firm-wide `irb_permissions` map must grant F-IRB or A-IRB for
  the guarantor's IRB exposure class.

The calculator then applies the same approach restrictions to that answer as it applies
to a direct loan:

- a direct exposure to a central counterparty (`entity_type` `ccp`) is always
  Standardised, in both regimes, so a CCP's guarantee never takes parameter
  substitution: a qualifying CCP is substituted at its SA risk weight, and a
  non-qualifying one needs an ECAI assessment;
- under Basel 3.1, an institution, a financial sector entity (`is_financial_sector_entity`,
  or `apply_fi_scalar` on a non-retail counterparty) or a large corporate (group revenue
  above GBP 440m, or no revenue or total-assets figure at all) cannot be on A-IRB
  (PS1/26 Art. 147A(1)(b) and (e)). Where the only row for its class is A-IRB, a direct
  loan to it is Standardised, and so is the guarantee's route.

The IRB exposure class is the one the calculator would give a direct loan to the
guarantor, not its SA class:

- a corporate (or a non-qualifying CCP) that passes the SME size test on its group's
  turnover (and, under CRR only, balance-sheet total) is `corporate_sme`; any other
  is `corporate`;
- under CRR, an institution-treated regional government or PSE and an MDB without a
  0% weight are `institution`; other regional governments and PSEs, 0% MDBs and
  international organisations are `central_govt_central_bank` (Art. 147(3)-(4));
- under Basel 3.1, every regional government, PSE, MDB and international
  organisation is `central_govt_central_bank`, and a central government, central
  bank, regional government, PSE, MDB or international organisation guarantor is
  never on parameter substitution, since a direct exposure to it is Standardised
  (PS1/26 Art. 147A(1)(a)).

The class tests that depend on the exposure itself — the ADC carve-out from
`corporate_sme`, retail-pool reclassification and the retail amount test, QRRE and
specialised lending — are not applied to the guarantor, because a guarantee has no
comparable product, amount or collateral of its own.

So a corporate rated only internally is declined with CRM013 on an SA or slotting
borrower, and on an F-IRB or A-IRB borrower when the run would not treat it under IRB —
for example, its rating has no `model_id`, or no model permission row covers that
model for its IRB class. To keep a guarantee on parameter substitution, give the
guarantor's internal rating the `model_id` of a model approved for the class a direct
loan to the guarantor would take: `corporate_sme` for an SME-sized corporate
guarantor, `corporate` for any other. Put simply, the guarantee takes parameter
substitution exactly where a direct loan to the guarantor in the same run would be
F-IRB or A-IRB: the same permission row and the same restrictions decide both, in a
standardised-mode run with model permissions as in an IRB-mode one. A direct loan also
needs its own LGD estimate to be A-IRB; a guarantee does not, because either IRB
approach gives parameter substitution.

**CRM033 — a model-permission miss.** Where the run has a model permissions table and
an F-IRB or A-IRB exposure's guarantor has an internal PD but no permission row covers
its rating, the miss — not the rules — takes parameter substitution away. A guarantor
with an ECAI assessment is then substituted at its SA risk weight, which can raise or
lower the result; one rated only internally is declined (CRM013). Either way a CRM033
warning says why, like CLS006 does for a direct loan: the rating has no `model_id`, the
`model_id` is in no permission row, or every row for it is for another class, outside
its country or book-code scope, or overridden by a `standardised` row. One warning per
cause, model and class, with the count and up to five guarantor and exposure pairs. No
CRM033 is raised where the rules make the route Standardised whatever the rows say
(a CCP; under Basel 3.1 a sovereign-like guarantor, or an A-IRB row for a restricted
class).

!!! note "A-IRB beneficiaries: CRR keeps a natural person's guarantee, Basel 3.1 declines it"
    Under CRR an exposure for which the firm uses its own LGD estimates takes credit
    risk mitigation under Chapter 3, not Chapter 4 (CRR Art. 108(2)). Recognition is
    then governed by Art. 161(3), 164(2) and 183, under which the firm sets the types of
    guarantor it recognises. The Art. 201 list does not apply. The engine therefore
    keeps parameter substitution for a natural person's guarantee of an A-IRB exposure.

    Basel 3.1 has no such route. PS1/26 Credit Risk: General Provisions Art. 108(1)
    sends all credit risk mitigation through CRM Part Art. 191A, and its Appendix 1
    Part 3 decision tree gives an A-IRB exposure the Risk-Weight Substitution Method,
    the Parameter Substitution Method or the LGD Adjustment Method. Both substitution
    methods need a provider on the Art. 201 list (Art. 194 para A1 and (6)(c)), and a
    natural person is not on it. So under Basel 3.1 the guarantee is declined on an
    A-IRB exposure too, with CRM013, whether or not the guarantor has an internal PD.
    The LGD Adjustment Method, which admits retail guarantors (Art. 183(1)(c)), is
    available only where the firm would apply A-IRB to a comparable direct exposure to
    the guarantor (Appendix 1 Part 3). Where it would apply the Standardised Approach,
    the only method is risk-weight substitution, so the guarantee cannot be
    recognised under any Art. 191A method. The LGD Adjustment Method works through the
    firm's own LGD estimate. Separately, a firm may reflect the guarantee in an
    adjusted obligor grade (Art. 172(1)(e)(ii)), floored at a comparable direct
    exposure to the guarantor (Art. 160(4)(b)); that reaches the engine through the
    `pd` the firm supplies. The engine applies no such adjustment, so a firm that is entitled to it
    and uses it reflects the guarantee in the `lgd` it supplies. The CRM013 message
    mentions the method only where the firm holds A-IRB permission for a direct loan to
    the guarantor, read as for the route above: its rating model's A-IRB permission row
    for its IRB exposure class with a model permissions table, the firm-wide
    `irb_permissions` map without one. The switch is the rulepack feature `airb_ucp_outside_art_201`:
    on for CRR, off for Basel 3.1.

    A declined guarantee leaves the covered undrawn amount on the firm's own conversion
    factor (Art. 166D(1)(a)), which is correct for the IRB exposure value. The
    output-floor SA-equivalent does not use it: PS1/26 Art. 92(3A)(b)(ii) computes
    S-TREA as if the firm had no IRB permission, which means on the Art. 111 SA factor,
    and since P1.474 the engine prices every A-IRB, F-IRB and slotting leg's S-TREA on
    that factor (its Art. 111 exposure value, `ead_sa_equivalent`), whatever the own
    estimate — the natural person's declined covered leg included. See
    [Output Floor — the S-TREA exposure value](../../specifications/basel31/output-floor.md#the-s-trea-exposure-value-of-irb-and-slotting-rows).

### Central Counterparty (CCP) Guarantors (Art. 107(2), Art. 235)

A guarantee from a central counterparty is not a trade exposure, so the CCR
trade-exposure weights of 2% / 4% (CCR (CRR) Part Art. 306(1), 305(3)) do not apply to
it. Art. 107(2), the same in CRR and PRA PS1/26, sends only trade exposures and
default-fund contributions to the CCR treatment and treats every other exposure to a
CCP *"(a) as exposures to an institution for other types of exposures to a qualifying
CCP; (b) as exposures to a corporate for other types of exposures to a non-qualifying
CCP"*. Art. 235(1) gives the guaranteed portion the SA risk weight of an exposure to the
guarantor, so:

| Guarantor | Class | Guaranteed-portion RW | Eligible (Art. 201) |
|-----------|-------|-----------------------|---------------------|
| Qualifying CCP (`entity_type = "ccp"`, `is_qccp = True`) | Institution (Art. 107(2)(a)) | Institution RW by CQS: CRR Art. 120 / 121; Basel 3.1 ECRA, or SCRA when unrated | Always, (1)(h) |
| Non-qualifying CCP (`is_qccp` False, null or not supplied) | Corporate (Art. 107(2)(b)) | Corporate RW by CQS: CRR Art. 122 Table 5; Basel 3.1 Table 6 | Only with an ECAI rating, or an internal rating where the guarantee takes parameter substitution. Otherwise not recognised (CRM013) |

The CCP's `is_ccp_client_cleared` flag describes a trade, not a guarantor, and has no
effect on a guarantee. The guaranteed portion is reported in COREP under the
guarantor's class: institution for a qualifying CCP, corporate for any other.

!!! warning "Set `is_qccp` on CCP counterparties"
    An unreported qualification is not assumed: a `ccp` counterparty whose `is_qccp`
    is not supplied is treated as non-qualifying, so its guarantee is priced as a
    corporate guarantee, or not recognised at all when the CCP has no rating.

#### Worked Example — QCCP-Guaranteed Corporate Exposure

**Exposure:** SA corporate loan, £1m, borrower CQS 5 (150% RW in both regimes).

**Guarantee:** a qualifying CCP with a CQS 2 rating guarantees the whole loan.

```python
# Institution weight for CQS 2 (Art. 107(2)(a) + Art. 235(1))
guarantor_rw_crr = 0.50  # CRR Art. 120 Table 3
guarantor_rw_b31 = 0.30  # PS1/26 ECRA Table 3

RWA_crr = 1_000_000 * 0.50 = 500_000
RWA_b31 = 1_000_000 * 0.30 = 300_000
```

Had the same CCP been non-qualifying, the guarantee would be priced at the CQS 2
corporate weight. Had it been non-qualifying and unrated, it would not be recognised and
the loan would stay at £1.5m.

> **See also:** [Institution Exposure Class — Central Counterparties](../exposure-classes/institution.md#central-counterparties-ccps)
> for direct exposures to a CCP, where the 2% / 4% trade-exposure weights do apply.

### Guarantee Requirements

1. **Direct claim** on guarantor
2. **Unconditional** - no conditions to payment
3. **Irrevocable** - cannot be cancelled
4. **Legally enforceable** in relevant jurisdictions

Protection that fails a requirement the input states is **not recognised** — the exposure
keeps the obligor's risk weight and a warning names the guarantee:

| Input | Rule | Warning |
|---|---|---|
| The protection contract was entered into after the reporting date | Art. 213(1)(d) | `CRM012` |
| `is_unilaterally_cancellable` (both regimes) or `is_unilaterally_changeable` (Basel 3.1) is True. On reporting dates 1 Jan 2027 – 30 Jun 2028 the changeable limb does not apply to protection whose `protection_inception_date` is before 1 Jan 2027 (PS1/26 rule 4.11) | Art. 213(1)(c)(i) | `CRM012` |
| `guarantee_type` is a letter of comfort or a keepwell | Art. 215(1)(b): "an explicitly documented obligation assumed by the guarantor" | `CRM029` |
| `attachment_amount` above zero, or any `detachment_amount` — the protection covers a band of the loss | Art. 234 (tranched transfer → securitisation framework) and Art. 235(2) (substitution only for equal seniority) | `CRM027` |

### Valuing the Protection (Art. 233)

The covered amount is worked out per guarantee before the split, in the order the rule
sets:

1. **G, the amount undertaken (Art. 233(1)).** `amount_covered`, or `percentage_covered ×
   E` (E at 100% of off-balance-sheet items). With both, G = **min(percentage × E,
   amount)**. Rows sharing a `guarantee_reference` are one contract: their total is capped
   at its amount and shared pro-rata (`CRM028` where its rows disagree).
2. **Restructuring exclusion (Art. 233(2)).** A credit derivative without restructuring as
   a credit event: G × 60% where G ≤ E; no more than 60% of E where G > E.
3. **Currency mismatch (Art. 233(3)).** G* = G × (1 − 8%) where the protection and
   exposure currencies differ.
4. **Maturity mismatch (Art. 237–239)** — below — gives GA, which is capped at E in the split.

```python
# Credit derivative, notional 16, no restructuring credit event, on a loan of 8
# from an institution guarantor (CQS 2), same currency and maturity:
G, E = 16.0, 8.0
covered = 0.60 * E if G > E else 0.60 * G   # Art. 233(2)(b): 4.8, not 8
rwa_crr = 4.8 * 0.50 + 3.2 * 1.00    # = 5.6
rwa_b31 = 4.8 * 0.30 + 3.2 * 1.00    # = 4.64
```

### Double Default (CRR Only)

For qualifying guarantees under CRR, the double default treatment (Art. 153(3)) adjusts the
risk-weighted exposure amount by a factor that reflects the guarantor's creditworthiness:

```
RWEA_dd = RW × exposure_value × (0.15 + 160 × PD_pp)
```

Where `RW` is calculated using the **obligor's PD** combined with the **LGD of a comparable
direct exposure to the protection provider** (per Art. 161(4)), `PD_pp` is the protection
provider's probability of default, and the maturity factor `b` is calculated using the lower
of the guarantor and obligor PDs. The scaling factor `(0.15 + 160 × PD_pp)` is less than 1
for investment-grade guarantors, providing meaningful capital relief.

**Eligibility — protection provider (Art. 202):**

- Must be an institution, investment firm, insurance/reinsurance undertaking, or export
  credit agency
- Must be regulated equivalently to the CRR, **or** had an ECAI assessment ≥ CQS 3 at the
  time the protection was provided (Art. 202(b))
- Must have had, at the time the protection was provided (or any period thereafter), an
  internal rating with PD equivalent to **CQS 2 or better** (Art. 202(c))
- Must currently have an internal rating with PD equivalent to **CQS 3 or better**
  (Art. 202(d))
- Export credit agency protection must not benefit from any explicit central government
  counter-guarantee

!!! note "What the calculator checks"
    Only guarantors with entity type `institution` or `bank` (and the institution
    exposure class) are treated as double-default providers. Sovereigns, central banks,
    MDBs, international organisations, RGLAs, PSEs, CCPs, generic financial
    institutions and corporates never get double default, whatever their rating.
    The input data cannot identify an insurer among corporates, an investment firm
    among generic financial institutions, or an export credit agency. Conditions
    (b)–(d) above are not checked, because they need a regulatory-equivalence
    attestation and the firm's own PD for corporate CQS 2 and 3. See
    [Double Default Overlay](../../specifications/basel31/credit-risk-mitigation.md#double-default-overlay-crr-only-art-1533).

**Eligibility — exposure & operational (Art. 153(3), Art. 154(2), Art. 217):**

- Underlying exposure must be (Art. 217(1)(a)) a corporate exposure other than to an
  insurance or reinsurance undertaking, an exposure to a regional government, local
  authority or PSE that is not treated as a central government exposure, or an SME
  exposure classed as retail (Art. 154(2) cross-refers to Art. 153(3)). The calculator
  applies double default to corporate underlyings only
- Obligor and protection provider must not be in the same group
- Risk weight on the underlying exposure must not already factor in any aspect of the
  credit protection
- The institution must hold **A-IRB own-LGD permission** for the relevant exposure class:
  Art. 153(3) requires the LGD of a comparable direct exposure to the protection provider
  (Art. 161(4)), which in turn presupposes the own-LGD recognition framework of Art. 161(3).
  Foundation-IRB firms (supervisory LGD per Art. 161(1)) cannot use the double-default
  formula and must fall back to Art. 235 risk weight substitution or Art. 236 parameter
  substitution.

Art. 161(3) stops an *adjusted PD or LGD* from giving a risk weight below that of a
comparable, direct exposure to the guarantor. The double-default formula is not a PD or LGD
adjustment: it is set by Art. 153(3), which has no such floor. The calculator therefore
applies the double-default risk weight unfloored, wherever it is below the substitution
risk weight.

> Formal definition and full eligibility text:
> [CRR Credit Risk Mitigation Specification](../../specifications/crr/credit-risk-mitigation.md).

!!! warning "Removed under Basel 3.1"
    PRA PS1/26 blanks Art. 153(3), Art. 202, and Art. 217 — the double default treatment is
    **removed entirely**. Guaranteed exposures must use parameter substitution (Art. 236) or
    risk weight substitution (Art. 235) instead. See
    [A-IRB Specification](../../specifications/basel31/airb-calculation.md#double-default-removal)
    for details.

### Guarantee Example

**Exposure:**
- SME loan, £5m
- Counterparty RW: 100%

**Guarantee:**
- UK Government (0% RW)
- Guaranteed amount: £4m

**Calculation:**
```python
# Guaranteed portion (G10 sovereign)
RWA_guaranteed = 4,000,000 × 0% = £0

# Unguaranteed portion
RWA_unguaranteed = 1,000,000 × 100% = £1,000,000

# Total RWA
RWA = £0 + £1,000,000 = £1,000,000

# vs. Gross RWA
Gross_RWA = £5,000,000

# Benefit: 80% reduction
```

### Maturity Mismatch (CRR Art. 237–239)

When protection residual maturity < exposure residual maturity, the credit
protection is either disallowed entirely (Art. 237 eligibility gates) or
its value is scaled down by the Art. 239 adjustment factor.

```python
# Maturity inputs (CRR Art. 238 — measurement of T and t):
#   t = residual maturity of the credit protection (years), as it is
#   T = min(residual exposure maturity, 5)  # 5-year cap per Art. 238(1), NO floor
# The 5-year cap on T is the rule that distinguishes the maturity-mismatch
# treatment from the IRB maturity adjustment in Art. 162. Neither residual is
# floored before the comparison: Art. 237(1) defines a mismatch as the
# protection residual being LESS THAN the exposure residual, so a loan and a
# deposit sharing one maturity date are matched at any tenor — seven days,
# sixty days, or a contractual date that has already passed on a rolled
# position. (Escape log 2026-09-05: flooring T at 0.25 before the comparison
# fabricated a mismatch for every matched pair inside three months and zeroed
# its netting benefit.)
t = protection_residual_maturity
T = min(exposure_residual_maturity, 5.0)

# Adjustment factor (CRR Art. 239(2) for funded, Art. 239(3) for unfunded):
#   funded:    CVAM = CVA × (t − 0.25) / (T − 0.25)
#   unfunded:  GA   = G*  × (t − 0.25) / (T − 0.25)
# Note: the multiplier is identical between Art. 239(2) and (3); only the
# protection input (CVA vs G*) differs. The formula is reached only when
# 0.25 <= t < T, so T − 0.25 is always positive.
if t >= T:
    adjustment = 1.0  # no mismatch (Art. 237(1)) — no gate, no scaling
elif t < 0.25:
    adjustment = 0.0  # Art. 237(1) — under 3 months AND shorter than the exposure
else:
    adjustment = (t - 0.25) / (T - 0.25)

# Adjusted protection
Adjusted_Protection = Protection × adjustment
```

Every row the treatment zeroes or scales is counted into one `CRM002` warning
per run, so a book that loses its netting benefit to these gates says so in
the error list rather than only in the LGD.

`t` for collateral is `residual_maturity_years`, or — when that is null — the
time to the collateral's `maturity_date`. For a netted deposit it is the time
to the date the deposit can be withdrawn (PS1/26 Art. 238(1)(b)), so a deposit
with **no** maturity date is repayable on demand and has `t = 0`: against a
loan maturing later it fails the three-month gate and a `CRM024` warning names
the netting agreement. A loan that is itself on demand (no maturity date)
still nets in full against an on-demand deposit.

**Example:**
- Exposure residual maturity: 5 years (so T = min(5, 5) = 5)
- Guarantee residual maturity: 3 years (so t = 3)

```python
adjustment = (3 - 0.25) / (5 - 0.25) = 2.75 / 4.75 = 0.579

# £4m guarantee provides £2.32m effective protection (Art. 239(3) GA)
```

!!! info "Cap matters when exposure maturity > 5 years"
    For an exposure with residual maturity of 7 years and a guarantee with
    residual maturity of 5 years, `T` is capped at 5 (not 7), so
    `adjustment = (5 − 0.25) / (5 − 0.25) = 1.0` — i.e. the guarantee is
    treated as fully matched. Without the Art. 238 cap the same case
    would scale the guarantee down to `(5 − 0.25) / (7 − 0.25) ≈ 0.704`.

> **Spec:** see
> [CRR CRM Specification — Maturity Mismatch (Art. 237–239)](../../specifications/crr/credit-risk-mitigation.md#maturity-mismatch-crr-art-237-239)
> for the full eligibility gates, the Art. 238(1A) list of in-scope CRM
> methods, and the Basel 3.1 (PS1/26) carry-forward note.

## On-Balance Sheet Netting (CRR Art. 195 / Art. 219)

When a legally enforceable netting agreement exists, mutual claims covered by that agreement can be netted. In practice, this means a negative drawn amount (credit balance / deposit) on one loan can reduce other exposures **covered by the same netting agreement**.

### The Netting Perimeter Is the Agreement

Netting is driven **solely by a shared `netting_agreement_reference`**. The agreement is the legal right-of-set-off boundary, so netting follows the reference rather than facility hierarchy or counterparty. A deposit booked against one counterparty nets a loan to a **different** counterparty — and under a different facility — whenever both rows carry the same reference.

CRR Art. 195 permits an institution to net *"mutual claims between itself and its counterparty"*, and limits eligibility to *"reciprocal cash balances between the institution and the counterparty"*. The calculator reads *the counterparty* as the party bound by the agreement, not as a single obligor record: where one agreement binds several entities jointly and severally, that group of entities **is** the Art. 195 counterparty. The control on this reading is CRR Art. 205(a) — an on-balance-sheet netting agreement is eligible only where it is *"legally effective and enforceable in all relevant jurisdictions, including in the event of the insolvency or bankruptcy of a counterparty"*. Supplying one reference across several obligors is therefore the firm's attestation that set-off is enforceable against every party under it.

PRA PS1/26 carries both articles forward in substance, split into numbered paragraphs. PS1/26 Art. 195(1)–(2) restates the mutual-claims and reciprocal-cash-balances limbs, and PS1/26 Art. 205(1)(a)–(d) restates the enforceability and control conditions. Each is followed by *"[Note: This rule corresponds to Article 195 of CRR as it applied immediately before revocation by the Treasury]"* (and the equivalent note for Art. 205), so neither article is a Basel 3.1 change. The perimeter rule is identical under both regimes, which is why the Feature below is enabled for both.

!!! warning "What you must evidence"
    The reference is an assertion the calculator cannot verify. Before sharing one
    reference across counterparties, the firm must hold, for **every** party under
    that reference:

    - a netting agreement that is legally effective and enforceable in all relevant
      jurisdictions, including on the insolvency or bankruptcy of a counterparty
      (Art. 205(a));
    - the ability to determine at any time which assets and liabilities the agreement
      covers (Art. 205(b));
    - ongoing monitoring and control of the risks associated with termination of the
      protection, and of the relevant exposures on a net basis (Art. 205(c)–(d)).

    A shared reference without that evidence overstates credit risk mitigation.

#### Regime Feature and the Revert

The perimeter is gated by the cited rulepack Feature `on_bs_netting_perimeter_is_agreement`, **enabled under both CRR and Basel 3.1**. The Feature exists because the agreement-perimeter reading is an operator decision recorded in the Feature's own citation note, and it keeps the stricter alternative one line away:

| Feature state | Netting pool key | Beneficiary match |
|---------------|------------------|-------------------|
| **Enabled** (default, both regimes) | `(netting_agreement_reference, deposit denomination)` | shared `netting_agreement_reference` |
| Disabled | `(netting_agreement_reference, deposit denomination, counterparty_reference)` | shared reference **and** same `counterparty_reference` |

Disabled, a deposit nets only loans owed by the same counterparty, and any cross-counterparty offset is dropped. Flipping the Feature changes no input data and no other pipeline stage.

##### Capital direction

Enabling the perimeter is **RWA-reducing** on the own-funds side: an SA row's post-CRM exposure `E*` falls by the netted deposit, and an F-IRB row's `LGD*` falls as the synthetic cash collateral enters the weighted-LGD blend. Both effects reach the risk-weighted amount computed on the firm's own approach.

Whether the Basel 3.1 **output-floor basis** falls with it depends on one firm election. The standardised-equivalent amount (S-TREA) that the floor is measured against prices an IRB row on its Standardised Approach exposure value (PS1/26 Art. 92(3A)(b)(ii), Art. 111), and on-balance-sheet netting is cash collateral there (Art. 219) — so it reduces that value exactly when the firm recognises SA funded credit risk mitigation in S-TREA (`OutputFloorConfig.recognise_sa_funded_crm`, on by default, the owner's decision; Art. 108(1), 191A). With the election on, S-TREA falls with the netted deposit too. With it off, the own-funds amount falls while the floor basis stays put, so the output floor becomes **more likely to bind**, not less. See [Output Floor — the S-TREA exposure value](../../specifications/basel31/output-floor.md#the-s-trea-exposure-value-of-irb-and-slotting-rows).

#### CRM016 — Cross-Counterparty Netting Record

Where an agreement holds a deposit and a positive-drawn loan spanning **more than one counterparty** (or carrying a null counterparty), the calculator emits data-quality warning **CRM016** once against that agreement:

```text
Netting agreement '<ref>' nets reciprocal balances across <n> counterparties
[ and an unconfirmed (null) counterparty] on the agreement-perimeter basis
(Art. 195, Feature on_bs_netting_perimeter_is_agreement); Art. 205(a) legal
enforceability against every party under the agreement must be evidenced.
```

`<n>` is the number of distinct non-null `counterparty_reference` values under that agreement — 2 in the worked example below. The bracketed null clause is present only when at least one row under the agreement has a **null** `counterparty_reference`, and absent otherwise.

- **Feature enabled** — CRM016 is an **audit-trail record, not a refusal**. The netting benefit is applied, and the record is what makes the cross-counterparty offset visible to review.
- **Feature disabled** — the same code path reports that the cross-counterparty offset was **not applied**.

Either way CRM016 is a warning-severity `CalculationError`: it flows into the run's error channel and never blocks the calculation.

!!! note "A null counterparty still nets"
    A deposit whose `counterparty_reference` is null still nets under the agreement
    perimeter — the join no longer reads that column — even though the loader
    separately raises a **DQ001** error for the null reference and CRM016 carries its
    null clause. The remedy is to fix the input row rather than to rely on the
    netting.

### Drawn-Only Beneficiaries (Art. 219)

CRR Art. 219 limits on-balance-sheet netting to **drawn loans and deposits** — it is a cash-on-cash mechanism. Off-balance-sheet items (contingent exposures and synthetic facility-undrawn rows representing unused commitment headroom) are **not eligible** to receive the netting benefit.

### How It Works

The calculator implements netting as **synthetic cash collateral**:

1. Loans with a non-null `netting_agreement_reference` and `drawn_amount < 0` contribute their absolute drawn amount to a **netting pool** per `(netting_agreement_reference, deposit denomination)` — see [Currency](#currency-art-219-and-art-2192) below
2. The pool is allocated **pro-rata by drawn portion (`on_bs_for_ead`)** to positive-drawn **loan** siblings carrying the **same reference** (and, under CRR, the same denomination) — contingents and facility-undrawn rows are excluded per Art. 219; facility hierarchy and counterparty are irrelevant to the match
3. Each allocation becomes a synthetic cash collateral row fed into the existing collateral pipeline

This reuses the full collateral mechanics:

- **SA**: Cash collateral (0% haircut) directly reduces EAD
- **F-IRB**: Cash collateral has 0% LGD → weighted LGD reduction
- **FX mismatch** (Basel 3.1 only): the Table 4 currency-mismatch haircut at a 10-day liquidation period — see [Currency](#currency-art-219-and-art-2192)
- **Maturity mismatch**: the pool carries the **earliest** deposit maturity, so the Art. 237–239 treatment is applied on the most conservative single maturity in the pool

### Currency (Art. 219 and Art. 219(2))

The currency that matters is each leg's **denomination** — the currency the deposit and the loan are booked in, which `FXConverter` preserves as `original_currency` when it rebases `currency` to the reporting currency. The two regimes treat a deposit in a different currency from the loan differently, gated by the cited rulepack Feature `on_bs_netting_same_currency_only`:

| Regime | Feature | A deposit in another currency from the loan |
|--------|---------|---------------------------------------------|
| **CRR** | enabled | **Not recognised** for that loan. CRR Art. 219 treats netted loans and deposits as cash collateral only *"which are denominated in the same currency"*. A pool protects only loans in its own denomination, and only those loans form its pro-rata denominator. |
| **Basel 3.1** | disabled | **Recognised net of H_fx.** PS1/26 Art. 219(2) applies the Art. 224(1) Table 4 volatility adjustment with *"a 10 business day liquidation period"* — 8% — scaled up under Art. 226(1) if not marked to market daily. |

Every synthetic netting row carries its liquidation period from the pack entry `on_bs_netting_liquidation_period` (10 business days under Basel 3.1; 20 under CRR, where it scales nothing because a CRR netting row is never currency-mismatched).

```python
# Base currency GBP, one agreement: a 300 deposit nets a 1,000 loan.
#                     CRR EAD    Basel 3.1 EAD
# EUR deposit, EUR loan    700          700         (same currency: no haircut)
# EUR deposit, GBP loan  1,000          724         (CRR: not netted; B31: 300 x 0.92)
# GBP 200 + EUR 100,
#   GBP loan               800          708         (two pools; only GBP nets under CRR)
```

#### CRM003 — Netted Deposit Not Recognised for Currency

Under CRR, a deposit pool whose currency **no** loan within its netting perimeter shares nets nothing at all, and one `CRM003` warning per such pool records it. The warning names the agreement and the deposit currency, and gives the pool's amount in the currency it is measured in (the converted value). A pool that nets in full, a deposit with no loan in its perimeter at all, and every Basel 3.1 run raise none.

### No Double-Counting

- The negative-drawn loan's own EAD is already floored to 0 by `drawn_for_ead()` — it never self-reduces
- The synthetic collateral only benefits positive-drawn siblings — distinct mechanism

### Counterparty-Credit-Risk Rows Take No Loan-Table Collateral

The rows the CCR engines add to the exposure frame — SA-CCR derivative and FCCM SFT netting sets, failed trades and CCP default-fund contributions — already carry an exposure value that reflects their own collateral (CRR Art. 223(5A): OTC derivative collateral is taken into account "in accordance with the provisions laid down in Sections 3, 4 and 5 of Chapter 3 of the Counterparty Credit Risk (CRR) Part"; PS1/26 Art. 191A(4) applies the CRM articles to funded protection on a derivative only where another provision cross-refers to them). So the loan collateral table never reaches them: such a row is left out of every counterparty and facility pool, every pro-rata denominator, every direct pledge and every collateral link — under the Comprehensive Method and the Simple Method alike, and for life-insurance policies (Art. 232(3)) and third-party deposits (Art. 232(1)) too. A counterparty-level pledge at a counterparty with both loans and derivatives goes wholly to the loans; a pledge whose only beneficiaries are CCR rows mitigates nothing and raises a `CRM025` warning. Supply derivative and SFT collateral in `ccr_collateral` / `sft_collateral`. Guarantees are unaffected.

### Input Data

Set `netting_agreement_reference` to the same value on every exposure covered by one netting agreement — both the negative-drawn deposit and the loans it offsets. Exposures with no reference are never netted. There is **no separate netting-agreements input file**: the reference on the loan row is the whole data model, and no facility or counterparty linkage is required.

### Example

```python
# Two loans sharing netting_agreement_reference = "AGR1", booked against
# DIFFERENT counterparties under one joint-and-several agreement:
# Loan A: drawn = -200 (credit balance), counterparty = "CP_A", reference = "AGR1"
# Loan B: drawn = 1000,                  counterparty = "CP_B", reference = "AGR1"

# Result (SA):
# Loan A EAD = 0 (floored)
# Loan B EAD = 1000 - 200 = 800 (reduced by synthetic cash collateral)
# Errors: one CRM016 warning recording that AGR1 netted across 2 counterparties
```

With `on_bs_netting_perimeter_is_agreement` disabled, those same two rows do not net: Loan B keeps an EAD of 1000, and CRM016 records that the offset was not applied.

A mixed facility containing a drawn loan, a contingent guarantee, and an undrawn commitment receives the full netting benefit on the drawn loan only:

```python
# Exposures sharing netting_agreement_reference = "AGR1":
# Loan A: drawn = -300 (deposit), netting_agreement_reference = "AGR1"
# Loan B: drawn = 500 (drawn loan), netting_agreement_reference = "AGR1"
# Contingent C: nominal = 1000 (off-balance-sheet guarantee)
# Facility undrawn: undrawn = 2000 (synthetic row for unused headroom)

# Result (SA): the full 300 nets against Loan B only.
# Loan B EAD = 500 - 300 = 200
# Contingent C EAD = unchanged from its CCF-based value
# Facility undrawn EAD = unchanged from its CCF-based value
```

> **Implementation:** `generate_netting_collateral` in
> [`crm/netting.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/crm/netting.py)
> builds the pool, applies the Features to the pool key and the beneficiary match,
> and emits CRM016 and CRM003.

## Cross-Approach CCF Substitution

When an IRB exposure is guaranteed by a counterparty that falls under the Standardised Approach, the guaranteed portion uses **SA CCFs** instead of the IRB supervisory CCFs. This reflects the principle that the risk of the guaranteed portion should be treated consistently with the guarantor's approach.

### When It Applies

Cross-approach CCF substitution triggers when:

1. The exposure is under **F-IRB or A-IRB**
2. The guarantor's approach is determined to be **SA** — either because:
   - The run would not treat a direct exposure to the guarantor under IRB (its
     rating's model holds no F-IRB / A-IRB model permission for its IRB exposure
     class; without a model permissions table, the firm-wide `irb_permissions` map
     grants none), OR
   - The guarantor only has an external rating (no internal PD estimate)
3. The guarantor is an eligible provider on that route. A corporate rated only
   internally is not: where the run would not treat it under IRB it is declined
   (CRM013), so there is no SA leg and no CCF swap

### Guarantor Approach Determination

The guarantor's approach depends on three factors:

| Condition | Guarantor Approach |
|-----------|-------------------|
| Run would treat a direct exposure to the guarantor under IRB AND guarantor has internal rating (PD) | IRB |
| Run would not treat it under IRB, guarantor not a corporate rated only internally | SA |
| Run would not treat it under IRB, guarantor a corporate with an internal rating and no ECAI assessment | None: not an eligible provider (Art. 201(2)), CRM013 |
| Guarantor has external rating only (no PD) | SA |

For example, a sovereign guarantor rated CQS 1 with no internal PD will always be treated as SA, even if the firm has F-IRB permission for sovereign exposures.

### EAD Recalculation

When the guarantor approach is SA, the exposure's EAD is recalculated with a split:

```python
# Original EAD uses IRB CCF
ead_original = drawn + undrawn × ccf_irb

# Guaranteed portion recalculated with SA CCF
ead_guaranteed = guarantee_ratio × (drawn + undrawn × ccf_sa)

# Unguaranteed portion retains IRB CCF
ead_unguaranteed = (1 - guarantee_ratio) × (drawn + undrawn × ccf_irb)
```

### Only When the Guarantee Is Recognised

The split above is provisional. The IRB stage decides afterwards whether the guarantee
is recognised (the guarantor's risk weight must be below the borrower's IRB risk
weight). If it is **declined** — or double default applies (CRR only) — the covered
leg goes back to the borrower's own IRB exposure value, `drawn + undrawn × ccf_irb`
(or the A-IRB own EAD), and its RWEA and expected loss are computed on that value.
Only a guarantee that ends as SA risk-weight substitution keeps the SA conversion
factor on its covered part, and that leg is unchanged by the check (CRR Art. 166(8)-(10)
and 193; PS1/26 Art. 166A-166D and 193(2A)).

For example, an F-IRB loan of 500,000 drawn under an 800,000 commitment, 60%
guaranteed by a CQS 3 corporate whose 100% weight is above the borrower's IRB weight,
keeps an exposure value of 500,000 + 75% × 300,000 = 725,000 under CRR — not the
680,000 the provisional split gives.

### Output Columns

The cross-approach CCF process adds these columns:

| Column | Description |
|--------|-------------|
| `ccf_original` | Original IRB CCF |
| `ccf_guaranteed` | CCF for guaranteed portion (SA if cross-approach; back to `ccf_original` on a declined or double-default leg) |
| `ccf_unguaranteed` | CCF for unguaranteed portion (IRB) |
| `guarantee_ratio` | Proportion guaranteed |
| `guarantor_approach` | "sa" or "irb" |
| `guarantor_rating_type` | "internal" or "external" |
| `ead_pre_cross_approach_ccf` | CRM exit only: the covered leg's own IRB exposure value before the split (null where no split) |

### Regulatory Reference

CRR Article 153(3) and CRE31.4 — when a guarantee provides credit protection, the CCF applicable to the protected portion should be consistent with the guarantor's treatment.

## Provisions

### SA Treatment (Art. 111(1)(a)-(b) Compliant)

Provisions are resolved **before** CCF application using a drawn-first deduction approach.
Only **specific** credit risk adjustments are deducted — provision rows whose `provision_type` is
`SCRA` (any case) or left blank. A `GCRA` row never reduces an SA exposure value: CRR / PS1/26
Art. 110(1) treat SA general credit risk adjustments as Tier 2 under Art. 62(c). The same specific
amount is the numerator of the Art. 127(1) 20% default test, so a GCRA cannot move a defaulted
exposure from 150% to 100% either.

```python
# Step 1: Drawn-first deduction (specific CRA only)
provision_on_drawn = min(provision_specific_allocated, max(0, drawn_amount))

# Step 2: Remainder reduces nominal before CCF
provision_on_nominal = min(provision_specific_allocated - provision_on_drawn, nominal_amount)
nominal_after_provision = nominal_amount - provision_on_nominal

# Step 3: CCF applied to adjusted nominal
ead_from_ccf = nominal_after_provision × CCF

# Step 4: Final EAD
EAD = (max(0, drawn_amount) - provision_on_drawn) + interest + ead_from_ccf
RWA = EAD × Risk_Weight
```

Provisions are allocated via multi-level beneficiary resolution:

- **Direct** (loan/exposure/contingent): provision matched to specific exposure
- **Facility**: provision distributed pro-rata across facility's exposures
- **Counterparty**: provision distributed pro-rata across all counterparty exposures

### IRB Treatment

Under IRB, provisions are tracked (`provision_allocated`) but **not deducted** from EAD. Instead, the calculator computes Expected Loss for comparison:

```python
# Provisions NOT deducted from EAD (provision_deducted = 0)
# provision_on_drawn = 0, provision_on_nominal = 0
EL = PD × LGD × EAD

if Provisions >= EL:
    # Excess provisions can be added to Tier 2 (limited)
    Excess = Provisions - EL
else:
    # Shortfall deducted from CET1
    Shortfall = EL - Provisions
```

### SCRA and GCRA Provisions

| Type | Description | Treatment |
|------|-------------|-----------|
| **SCRA** | Specific Credit Risk Adjustments | Reduce EAD directly |
| **GCRA** | General Credit Risk Adjustments | May be included in Tier 2 |

### Provision Allocation

Provisions can be allocated at different levels:

| Level | Application |
|-------|-------------|
| Counterparty | Applies to all exposures |
| Facility | Applies to facility and sub-loans |
| Loan | Applies to specific loan |

## CRM Hierarchy

When multiple CRM types are available, provisions are resolved first (before CCF), then the remaining CRM is applied after EAD initialization:

```python
# Order of application (Art. 111(1)(a)-(b) compliant)
1. Resolve provisions (before CCF) — drawn-first deduction, adjusts nominal
2. Apply CCFs (uses nominal_after_provision for off-balance sheet conversion)
3. Initialize EAD waterfall
4. Apply collateral (reduce net exposure with haircuts)
5. Apply guarantees (substitution on remainder)
6. Finalize EAD (no further provision subtraction)
```

### Example with Multiple CRM

**Exposure:**
- Corporate loan, £10m
- Counterparty RW: 100%

**CRM:**
- Specific provision: £1m
- Cash collateral: £3m
- Bank guarantee (20% RW): £4m

**Calculation:**
```python
# Step 1: Apply provision
Net_1 = 10,000,000 - 1,000,000 = 9,000,000

# Step 2: Apply collateral (no haircut for cash)
Net_2 = 9,000,000 - 3,000,000 = 6,000,000

# Step 3: Apply guarantee (substitution)
Guaranteed = min(4,000,000, 6,000,000) = 4,000,000
Unguaranteed = 6,000,000 - 4,000,000 = 2,000,000

# Calculate RWA
RWA_guaranteed = 4,000,000 × 20% = 800,000
RWA_unguaranteed = 2,000,000 × 100% = 2,000,000

Total_RWA = £2,800,000

# vs. Gross RWA = £10,000,000
# Benefit: 72% reduction
```

## Implementation

The CRM processing is implemented in [`crm/processor.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/crm/processor.py) and [`crm/haircuts.py`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/crm/haircuts.py).

### CRM Processor

```python
from rwa_calc.engine.crm.processor import CRMProcessor
from rwa_calc.contracts.config import CalculationConfig
from datetime import date

config = CalculationConfig.crr(reporting_date=date(2026, 12, 31))

# Create processor (regime behaviour reads from the resolved rulepack
# threaded through the pipeline, not a constructor flag)
processor = CRMProcessor()

# Process exposures through CRM pipeline — returns CRMAdjustedBundle
result = processor.get_crm_unified_bundle(
    data=classified_exposures_bundle,
    config=config,
)

# Access adjusted exposures (unified frame; filter on `approach` if needed)
adjusted = result.exposures      # All exposures with CRM adjustments
sa_adjusted = adjusted.filter(pl.col("approach") == "standardised")
```

::: rwa_calc.engine.crm.processor.CRMProcessor
    options:
      show_root_heading: true
      members:
        - get_crm_unified_bundle
        - resolve_provisions
        - apply_collateral
        - apply_guarantees
      show_source: false

??? example "CRM Processor Implementation (processor.py)"
    See `CRMProcessor.get_crm_unified_bundle()` in
    `src/rwa_calc/engine/crm/processor.py` for the full pipeline implementation.

### Haircut Calculator

```python
from rwa_calc.engine.crm.haircuts import HaircutCalculator
from decimal import Decimal

calculator = HaircutCalculator()

# Calculate haircut for a single collateral item
result = calculator.calculate_single_haircut(
    collateral_type="govt_bond",
    market_value=Decimal("8000000"),
    collateral_currency="GBP",
    exposure_currency="GBP",
    cqs=1,
    residual_maturity_years=3.0,
)

print(f"Collateral haircut: {result.collateral_haircut:.1%}")
print(f"Adjusted value: {result.adjusted_value:,.0f}")
```

??? example "Haircut Application (haircuts.py)"
    See `HaircutCalculator.apply_collateral_haircuts()` in `src/rwa_calc/engine/crm/haircuts.py`
    for the Polars expression implementation of supervisory haircuts.

## CRM Data Structure

The calculator accepts CRM data at multiple levels. The `beneficiary_reference` column links CRM items to exposures at the appropriate level (direct exposure, facility, or counterparty):

```python
# Collateral data
collateral = {
    "collateral_reference": "COL001",
    "beneficiary_reference": "CP001",  # Links to exposure/facility/counterparty
    "collateral_type": "cash",
    "market_value": 1_000_000,
    "collateral_currency": "GBP",
    "issuer_cqs": None,  # For bonds
    "residual_maturity": None,  # For bonds
}

# Guarantee data
guarantee = {
    "guarantee_reference": "GAR001",
    "beneficiary_reference": "CP001",  # Protected party
    "guarantor": "GP001",
    "amount_covered": 5_000_000,
    "guarantor_type": "SOVEREIGN",
    "guarantor_cqs": 1,
    "maturity_date": date(2028, 12, 31),
}

# Provision data
provision = {
    "provision_reference": "PRV001",
    "beneficiary_reference": "CP001",  # Links to exposure/facility/counterparty
    "provision_type": "SCRA",
    "amount": 500_000,
    "ifrs_stage": "STAGE_3",
}
```

## Regulatory References

| Topic | CRR Article | BCBS CRE |
|-------|-------------|----------|
| On-balance sheet netting | Art. 195 | CRE22.11-14 |
| On-balance sheet netting agreement requirements | Art. 205 | — |
| CRM overview | Art. 192-194 | CRE22.1-10 |
| Financial collateral | Art. 197-200 | CRE22.35-70 |
| Haircuts | Art. 224-227 | CRE22.50-55 |
| Guarantees | Art. 213-216 | CRE22.71-85 |
| Maturity mismatch | Art. 237–239 | CRE22.90-95 |
| Physical collateral | Art. 199 | CRE22.100-120 |
| Overcollateralisation | Art. 230 | CRE32.9-12 |

## Next Steps

- [Supporting Factors](supporting-factors.md) - SME and infrastructure factors
- [Standardised Approach](standardised-approach.md) - SA with CRM
- [IRB Approach](irb-approach.md) - IRB with CRM
