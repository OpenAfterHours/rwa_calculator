# Credit Risk Mitigation Specification

Basel 3.1 CRM changes: revised 5-band haircut tables, increased equity and gold haircuts,
and IRB parameter substitution replacing double default.

**Regulatory Reference:** PRA PS1/26 Art. 191A–241, CRE22
**Test Group:** B31-D, B31-D7

---

## Requirements Status

| ID | Requirement | Priority | Status |
|----|-------------|----------|--------|
| FR-8.1 | Revised 5-band maturity haircut tables (was 3-band) | P0 | Done |
| FR-8.2 | Increased equity haircuts: main index 20%, other 30% | P0 | Done |
| FR-8.3 | Increased gold haircut: 20% (was 15%) | P0 | Done |
| FR-8.4 | IRB parameter substitution for guarantors (B31-D7) | P0 | Done |
| FR-8.5 | Double default removal (replaced by parameter substitution) | P0 | Done |
| FR-8.6 | Art. 191A method taxonomy (FCM, PSM, LGD-AM) | P1 | Done |
| FR-8.7 | Unfunded credit protection transitional (Rule 4.11) | P2 | Done |
| FR-8.8 | Art. 123B currency mismatch 1.5x multiplier (retail/RRE) | P1 | Partial (flag only; auto-detection and 90% hedge test not implemented) |
| FR-8.9 | Art. 232(3) life insurance derivation table with B31 input tiers (30% / 65% / 135%) | P1 | Done |
| FR-8.10 | Art. 229(1)(b) prior claims on immovable property: `P / (1 − HC − Hfx)` reduction, negative value → 0 | P0 | Done |
| FR-8.11 | Art. 229(1)(c) pari-passu claims: institution's proportion of the remaining value | P1 | Not Implemented (needs the P1.449 input split; the whole prior/pari-passu input is deducted as P, conservatively) |
| FR-8.12 | Art. 207 attestation gates financial collateral under the Foundation Collateral Method and the A-IRB Art. 161(5) floor | P0 | Done |

---

## Overview

Basel 3.1 introduces more granular collateral haircut tables (5 maturity bands instead of 3),
increases haircuts for equity and gold collateral, and replaces the double default treatment
with parameter substitution for IRB-rated guarantors.

### Key Changes from CRR

| Feature | CRR | Basel 3.1 | Reference |
|---------|-----|-----------|-----------|
| Maturity bands | 3 (0–1y, 1–5y, 5y+) | **5** (0–1y, 1–3y, 3–5y, 5–10y, 10y+) | Art. 224 |
| Equity haircut (main index) | 15% | **20%** | Art. 224 Table 3 |
| Equity haircut (other listed) | 25% | **30%** | Art. 224 Table 3 |
| Gold haircut | 15% | **20%** | Art. 224 Table 3 |
| Double default | Available (Art. 202–203) | **Removed** | — |
| IRB guarantor treatment | Double default / SA-RW substitution | **PD parameter substitution** | New |
| Method names | Unnamed | **FCM / PSM / LGD-AM** (Art. 191A) | Art. 191A |
| Life insurance derivation (Art. 232(3)) | 4 input tiers (20/50/100/150) | **7 input tiers** — adds 30%, 65%, 135% | Art. 232(3) |

---

## Financial Collateral Haircuts (Art. 224)

### Cash and Gold

| Collateral Type | CRR | Basel 3.1 | Change |
|----------------|-----|-----------|--------|
| Cash / deposit / CLN | 0% | 0% | Unchanged |
| Gold | 15% | **20%** | +5pp |

### Government Bond Haircuts (5-Band)

**PRA PS1/26 Art. 224 Table 1 — 10-day liquidation period** (verified against
ps126app1.pdf p.203, 17 Apr 2026; "entity type (b) of paragraph 1 of Article 197"
— sovereigns / central banks / certain PSEs and MDBs treated as sovereign):

| CQS | 0–1y | 1–3y | 3–5y | 5–10y | 10y+ |
|-----|------|------|------|-------|------|
| CQS 1 | 0.5% | 2% | 2% | 4% | 4% |
| CQS 2–3 | 1% | 3% | 3% | 6% | **6%** |
| CQS 4 | 15% | 15% | 15% | 15% | 15% |

CQS 5–6 government bonds are **ineligible** as financial collateral (Art. 197(1)(b)).

!!! note "Change log — Art. 224 Table 1 sovereign corrections (17 Apr 2026)"
    Earlier drafts of this spec showed 4% at the CQS 2–3 / 3–5y cell and 12% at
    the CQS 2–3 / 10y+ cell. The PRA Table 1 values are **3%** and **6%**
    respectively — CQS 2–3 sovereigns cap out at 6% even for the longest
    residual-maturity band. The 5-band split is not a penal re-scale for
    well-rated sovereigns.

### Corporate and Institution Bond Haircuts (5-Band)

**PRA PS1/26 Art. 224 Table 1 — 10-day liquidation period** (verified against
ps126app1.pdf p.203; "entity types (c) and (d) of paragraph 1 of Article 197" —
institutions / corporates):

| CQS | 0–1y | 1–3y | 3–5y | 5–10y | 10y+ |
|-----|------|------|------|-------|------|
| CQS 1 | 1% | 3% | 4% | 6% | 12% |
| CQS 2–3 | 2% | 4% | 6% | **12%** | **20%** |

CQS 4–6 corporate/institution bonds are **ineligible** (Art. 197(1)(d)).

!!! note "Change log — Art. 224 Table 1 corporate corrections (17 Apr 2026)"
    Earlier drafts of this spec understated the CQS 2–3 haircuts for long residual
    maturities (showing 15% flat at 5–10y and 10y+). PRA Table 1 applies
    **12%** at 5–10y and **20%** at 10y+ for CQS 2–3 corporate/institution debt.
    CQS 1 values have also been brought into line with Table 1 (1 / 3 / 4 / 6 / 12).

### Equity Haircuts

| Equity Type | CRR | Basel 3.1 | Change |
|------------|-----|-----------|--------|
| Main index | 15% | **20%** | +5pp |
| Other listed | 25% | **30%** | +5pp |

### FX Mismatch Haircut

Unchanged from CRR: **8%** (10-day base liquidation period).

Scaled for other liquidation periods via:

```
H_fx_scaled = H_fx x sqrt(T_m / 10)
```

| Period | H_fx |
|--------|------|
| 5-day (repo) | 5.66% |
| 10-day (capital market) | 8.00% |
| 20-day (secured lending) | 11.31% |

**Scope (changed from CRR for funded non-financial collateral — review CL-09):**

- **Financial collateral (Art. 224 comprehensive method)** — H_fx applies via Art. 224 Table 4.
- **Unfunded credit protection (Art. 233(3))** — H_fx applies to guarantees and credit derivatives. Article 232 cross-references Art. 233(3) (PS1/26 also pulls in Art. 233(4)) for life insurance / credit-linked notes.
- **Funded non-financial collateral under the Foundation Collateral Method (receivables, real estate, other physical)** — H_fx **does** apply. PS1/26 Art. 230(1) defines ES as "the current value of the collateral received after the application of: (a) the volatility adjustment applicable for the type of collateral (HC), as specified in paragraph 2; (b) a volatility adjustment for any currency mismatch between the exposure and the collateral (Hfx) in accordance with Articles 224, 226, and 227; (c) an adjustment for any maturity mismatch calculated in accordance with Articles 237 to 239", with no limit to financial collateral; Art. 231(1) restates (b) for each Ci of a mixed pool, and Art. 229(1)(b) uses `P / (1 − HC − Hfx)` on immovable property. So a currency-mismatched pledge is valued at `C × (1 − HC − Hfx)` — e.g. EUR property 100,000 securing a GBP loan at a 10-day period: `100,000 × (1 − 0.40 − 0.08) = 52,000`. This is the cited pack Feature `fcm_hfx_applies_to_non_financial` (enabled in `packs/b31.py`, disabled in `packs/crr.py`, where CRR Art. 230(1) compares the raw `C` with C\* / C\*\*), read by the H_fx expression in `engine/crm/haircuts.py`. It re-opens P1.198, which removed the term on the strength of the CRR reading.
- **Collateral with no stated currency** — treated as currency-mismatched (H_fx applies wherever it applies to the type) and recorded by the `CRM023` warning: an unknown denomination cannot establish that there is no mismatch (review CL-14). Both regimes.

---

## Maturity Band Classification

The 5-band boundaries use inclusive upper thresholds:

| Band | Residual Maturity |
|------|-------------------|
| 0–1y | ≤ 1.0 year |
| 1–3y | > 1.0 and ≤ 3.0 years |
| 3–5y | > 3.0 and ≤ 5.0 years |
| 5–10y | > 5.0 and ≤ 10.0 years |
| 10y+ | > 10.0 years |

Null maturity defaults to **10y+** (conservative) under Basel 3.1, vs 5y+ under CRR.

---

## Volatility Scaling (Art. 226)

PRA PS1/26 restructures CRR Art. 226 into two numbered paragraphs: paragraph 1 retains
the non-daily revaluation formula (from CRR Art. 226); paragraph 2 absorbs the liquidation
period scaling formula previously in CRR Art. 225(2)(c), since the own-estimates approach
(Art. 225) is removed under Basel 3.1.

### Art. 226(1) — Non-Daily Revaluation Adjustment

When collateral is revalued less frequently than daily, haircuts must be scaled up using
the square-root-of-time formula:

```
H = H_m × sqrt((N_R + T_m − 1) / T_m)
```

| Variable | Definition |
|----------|-----------|
| H | Volatility adjustment to be applied |
| H_m | Volatility adjustment where there is daily revaluation |
| N_R | Actual number of business days between revaluations |
| T_m | Liquidation period for the transaction type (business days) |

When revaluation is daily (N_R = 1), the formula reduces to H = H_m (no adjustment).

!!! warning "Not Yet Implemented"
    Art. 226(1) non-daily revaluation adjustment is not implemented. No
    `revaluation_frequency_days` input field exists in the collateral schema. Haircuts are
    understated when collateral is not marked-to-market daily. See IMPLEMENTATION_PLAN.md
    P1.101.

### Art. 226(2) — Liquidation Period Scaling

When the applicable liquidation period differs from the haircut table's reference period,
scale using:

```
H_m = H_n × sqrt(T_m / T_n)
```

| Variable | Definition |
|----------|-----------|
| T_m | Liquidation period for the transaction type |
| T_n | Liquidation period under Art. 224(2)(a)–(c) (the table reference period) |
| H_m | Volatility adjustment based on T_m |
| H_n | Volatility adjustment based on T_n |

### Liquidation Periods (Art. 224(2))

| Transaction Type | Minimum Holding Period (T_m) |
|-----------------|------------------------------|
| Repo-style / SFT | 5 business days |
| Other capital market transactions | 10 business days |
| Secured lending | 20 business days |

Art. 224 Table 3 provides haircuts at the 10-day holding period. Apply Art. 226(2) to
scale to 5-day (repos) or 20-day (secured lending) periods. Apply Art. 226(1) additionally
when revaluation is not daily.

### Key Change from CRR

| Aspect | CRR | Basel 3.1 |
|--------|-----|-----------|
| Non-daily revaluation formula | Art. 226 (single article) | Art. 226(1) — **unchanged** |
| Liquidation period scaling | Art. 225(2)(c) | Art. 226(2) — **moved** |
| Own-estimates approach | Art. 225 (permitted) | Art. 225 **removed** |
| Art. 226 scope | Supervisory + own-estimates | Supervisory only |

---

## F-IRB LGDS Values (Art. 230, Art. 161)

For F-IRB exposures, supervisory LGD values for secured exposures:

| Collateral Type | CRR LGDS | Basel 3.1 LGDS | Reference |
|----------------|----------|----------------|-----------|
| Financial / cash | 0% | 0% | — |
| Receivables | 35% | **20%** | CRE32.9 |
| Residential RE | 35% | **20%** | CRE32.10 |
| Commercial RE | 35% | **20%** | CRE32.11 |
| Other physical | 40% | **25%** | CRE32.12 |

See [F-IRB Specification](firb-calculation.md) for full LGD details including unsecured
values and the blended LGD formula.

### Financial Collateral Requirements (Art. 207)

PS1/26 Art. 207(1): *"An institution using the Financial Collateral Simple Method, the
Financial Collateral Comprehensive Method, the Foundation Collateral Method or the SFT
VaR Method may use financial collateral and gold as eligible collateral where all the
requirements laid down in paragraphs 2 to 4 are met."* It corresponds to CRR Art. 207
and survives unchanged; paragraph 5 (residual maturity) binds the Simple Method only.

`is_eligible_financial_collateral` is the firm's attestation of paragraphs 2-4, read
through one predicate for every method (`engine/crm/expressions.py::art207_attested_expr`).
Under the Foundation Collateral Method (P1.445, review CL-06) an unattested cash or
financial row is zeroed on the Art. 231 waterfall feed, so it gives no LGD\* relief and
no `crm_alloc_financial` — the 0% LGDS term of the A-IRB Art. 161(5)(b) / 164(4)(c)
LGD input floor, which Art. 161(5)(b) computes "using the Foundation Collateral Method"
— and reports in no C 08.01 col 0180 cell; a rolled-up `CRM031` warning names it. An
absent or null flag is sealed to `False` by the loader. The A-IRB market-value carriers
(`collateral_*_market_value`, the Art. 169A limb of col 0180) are outside the gate.

Example (F-IRB senior non-FSE corporate, E = 10,000,000, 6,000,000 cash): attested
LGD\* = 0.40 x 4,000,000 / 10,000,000 = 0.16; unattested LGD\* = 0.40.

### Prior Claims on Immovable Property (Art. 229(1)(b))

PS1/26 Art. 229 applies to the Foundation Collateral Method (A1). Paragraph 1 reduces
the property's market value "(b) to take account of any claims on the immovable
property with priority over the institution's claim. This shall be done by reducing
the value of the property by: P / (1 − HC − Hfx) where: P = total value of all claims
ranking higher than the institution's claim; HC and Hfx are as determined pursuant to
Article 230", and "Where the calculations under this paragraph 1 result in a negative
value, the institution shall assign zero value to the collateral." Carried into the
Art. 230(1) ES, the gross-up cancels against the haircuts:

```
ES = (MV − P / (1 − HC − Hfx)) × (1 − HC − Hfx) × MM = max(0, MV × (1 − HC − Hfx) − P) × MM
P  = prior_charge_ltv × MV
```

`engine/crm/haircuts.py::apply_haircuts` deducts P (`prior_claim_amount_expr`) from
`value_after_haircut`, before the Art. 237-239 maturity factor `MM`. The same
expression gives CRR Art. 229(1)'s `MV − P` (the CRR pack's property HC is 0% and CRR
takes no Hfx on non-financial collateral), so no regime Feature is needed. It reaches
the F-IRB LGD\*, the A-IRB LGD input floors (Art. 161(5)(b) / 164(4)(c) compute LGD\*
"using the Foundation Collateral Method"), and the Foundation-limb carrier
`collateral_re_value` (OF 08.01 col 0190, the adjusted `Ci`); the AIRB market-value
carrier `collateral_re_market_value` stays the gross property value. A null or zero
`prior_charge_ltv` deducts nothing. Only real-estate rows read it: any
`REAL_ESTATE_COLLATERAL_TYPES` spelling in any letter case (`real_estate`,
`residential_property`, `CRE`, ...), the set `collateral_category_expr` files as real
estate.

| Prior charge | ES (10m loan, 10m property, HC 40%) | LGD\* (LGDU 40%, LGDS 20%) |
|---|---|---|
| 0% | 6m | 28% |
| 30% | 6m − 3m = 3m | 34% |
| 60% | 6m − 6m = 0 | 40% |
| 120% | negative → 0 | 40% |

The 30% row is the one that separates `MV × (1 − HC) − P` (3m) from the wrong
`(MV − P) × (1 − HC)` (4.2m).

**Pari-passu claims, Art. 229(1)(c), are not separately modelled.** The limb keeps
"only the proportion of the remaining value that is attributable to the institution",
but `prior_charge_ltv` carries prior and pari-passu claims in one figure and there is
no own-share input, so the whole figure is deducted as P. That never recognises more
than limb (c) would: with `R` the haircut value, `E` the institution's claim and `Q`
the pari-passu claims, `R − Q ≤ R × E / (E + Q)` whenever `R ≤ E + Q`, and above that
both exceed `E`, the most ES can be for a loan (no exposure haircut, `HE = 0`). The
input split is P1.449. Pinned by
`tests/acceptance/basel31/test_p1_415_art_229_firb_prior_claims.py` (F-IRB LGD\*, a
synonym spelling, P before the maturity factor, and the A-IRB input floor: a 10m
property behind a 10m A-IRB corporate loan floors at 16% with no prior charge, 20.5%
at a 30% prior charge and 25% at 60%) and `tests/unit/crm/test_p1_415_fcm_prior_claims.py`.

---

## IRB Parameter Substitution (B31-D7)

### Overview

Basel 3.1 replaces the CRR double default treatment with the **Parameter Substitution
Method** (PSM) for IRB-rated guarantors. PSM is one of the six CRM methods listed in
Art. 191A and is applied per Art. 236 to the *covered* portion of an exposure.

The substitution is a four-parameter swap: PD, LGD, correlation R, and maturity M are
each replaced (where appropriate) with the value that would apply to a *comparable
direct exposure to the protection provider*. The covered portion's risk weight is then
re-computed via the standard IRB capital formula at Art. 153 (corporate / institution /
sovereign) or Art. 154 (retail).

**Regulatory anchor:** PRA PS1/26 Art. 236(1)(a) (BCBS CRE22.70–85), with
parameter-specific cross-references to Art. 160, Art. 161, Art. 162, Art. 163 and
Art. 164. Verified against `ps126app1.pdf` pp.215–216 (17 Apr 2026).

### Trigger Conditions

Per `engine/irb/guarantee.py::_apply_parameter_substitution`, PSM activates row-wise
when **all** of the following hold:

1. The exposure carries a non-zero `guaranteed_portion` (Art. 236(1)(a) covered part);
2. `guarantor_approach == "irb"` and the guarantor has a non-null `guarantor_pd`
   (i.e. the guarantor is rated under an IRB model rather than only externally rated);
3. The guarantee is eligible per Art. 213–217 (gating performed upstream in
   `engine/crm/guarantees.py`).

If only `guarantor_pd` is missing — i.e. the guarantor is on the SA — the row falls
back to the SA Risk-Weight Substitution Method (RWSM, Art. 235), with `guarantor_rw`
sourced from `_compute_guarantor_rw_sa` instead. A corporate guarantor with an internal
PD but no ECAI assessment that the run would not treat under IRB as a direct exposure
(Part 3 below) does not fall back: Art. 201(2) admits its internal rating under PSM only,
so the CRM stage declines it (`guarantor_approach` `""`, CRM013) and the leg keeps the
borrower's PD and LGD (P1.397).

The PSM branch fires under both CRR and Basel 3.1 whenever an internal `guarantor_pd`
exists, but the framework selects the F-IRB LGD table used (CRR 0.45 senior unsecured
vs Basel 3.1 0.40 non-FSE / 0.45 FSE under Art. 161(1)(aa)). Under CRR, the optional
double-default overlay (Art. 153(3) / Art. 202–203) can sit on top — see
[Double Default Overlay](#double-default-overlay-crr-only-art-1533) below.

### Step 1 — PD Substitution (Art. 202 / CRE22.72)

The PD on the covered portion is substituted with the PD that would apply to a
comparable direct exposure to the protection provider (PRA PS1/26 Art. 236(1)(a)(i),
"PD = ..."; BCBS CRE22.72):

```
PD_substituted = max(guarantor_pd, PD_floor)
```

Where:

- `guarantor_pd` is the firm's internal PD estimate for the protection provider on
  the rating system the protection provider sits on.
- `PD_floor` is the Art. 160(1) input floor (corporate / institution / sovereign) or
  Art. 163(1) input floor (retail) appropriate to the **guarantor's** exposure class —
  evaluated via `_pd_floor_expression(config, has_transactor_col=...)` in the engine.
- The Art. 160(4) (or Art. 163(4)) "no better than direct" uplift is implicit in the
  way PSM is applied: PSM is recognised only when the resulting `guarantor_rw <
  risk_weight_irb_original` (the `is_guarantee_beneficial` gate); a non-beneficial
  PSM result is simply not applied (Art. 236(1)(c) blended formula collapses to
  `rn × E / E`). Declining one of several guarantees disregards that item only
  (Art. 193(2A)); how the remaining guarantors are re-sized is in the CRR
  specification, "Several Guarantors, Some Declined (P1.458)" — the mechanics are
  the same in both regimes.

The same floored PD is used in the correlation and maturity-adjustment formulas
below — it is *not* re-floored separately at each step.

### Step 2 — LGD Adjustment by Guarantor Seniority (Art. 161 / CRE22.73)

PRA PS1/26 Art. 236(1)(a)(i) gives the firm a **choice** of LGD source for the
covered portion:

1. **Option (i): Borrower LGD, unprotected** — the LGD the borrower exposure would
   carry under Art. 161 (F-IRB) or Art. 161 + Art. 164(4)/(4A) (A-IRB) **as if no
   unfunded credit protection existed**, with the Art. 161(5) input floor and the
   Art. 161(6) uplift applied; or
2. **Option (ii): Guarantor F-IRB LGD** — the LGD that would apply to the guarantee
   if it were a direct exposure to the protection provider under the **Foundation
   IRB Approach**, "taking into account the seniority of the guarantee" (Art.
   236(1)(a)(i), verbatim). Under Art. 161(1)(aa) (Basel 3.1):
    - **40%** — senior unsecured, non-FSE counterparty
    - **45%** — senior unsecured, FSE counterparty (Art. 142(1)(4))
    - **75%** — subordinated guarantee
    - Art. 161(1)(d) covered-bond LGDs (e.g. 11.25%) where the guarantee is itself
      a covered-bond claim.

Either choice is then "increased as necessary" to comply with the Art. 161(3) /
Art. 160(4) "no better than direct" obligation (Art. 236(1)(a)(i), final
sub-paragraph).

The implementation in `_apply_parameter_substitution` defaults to option (ii) — it
sources the F-IRB senior unsecured LGD via `get_firb_lgd_table_for_framework` and
plugs it into `_parametric_irb_risk_weight_expr(lgd=firb_lgd_senior, ...)`. Option (i)
(borrower-LGD retention) is not currently surfaced as a config switch.

| Framework | F-IRB senior unsecured LGD used | Source |
|-----------|---------------------------------|--------|
| CRR | 45% | `firb_lgd.crr["unsecured_senior"]` |
| Basel 3.1 | **40%** (non-FSE) / 45% (FSE) | Art. 161(1)(aa); `firb_lgd.basel_31["unsecured_senior"]` |

!!! note "Code-side gating — LGD seniority not modelled per row"
    The engine looks up a single `firb_lgd_senior` scalar per framework rather than
    deriving the seniority from each guarantee individually. Subordinated guarantees
    (Art. 161(1)(b), 75%) and covered-bond guarantees (Art. 161(1)(d)) are therefore
    not differentiated at the row level — both currently route through the
    senior-unsecured entry. This is a known simplification of Art. 236(1)(a)(i) /
    Art. 161(1) and is tracked in `IMPLEMENTATION_PLAN.md`.

### Step 3 — Correlation Re-Derivation (CRE22.74)

PRA PS1/26 Art. 236(1)(a)(i) defines:

> R = the correlation coefficient that would be assigned to a comparable direct
> exposure to the protection provider.

Under Art. 153(2)–(4), R depends on the guarantor's **exposure class** (and, for
SME corporates, the guarantor's turnover and the firm-size adjustment). The
Basel 3.1 correlation formulas reused for the substitution step are documented in
[Asset Correlation (Art. 153(2)–(4))](firb-calculation.md#asset-correlation-art-15324)
and [Step 2 from F-IRB Capital Formula](firb-calculation.md#capital-formula-art-153);
for retail guarantors the Art. 154(1) fixed / decay correlations apply (R = 0.15
mortgage, R = 0.04 QRRE, decay form for retail-other).

!!! warning "Known gap — no SME size adjustment for an SME guarantor"
    The engine prices the covered part on the guarantor's class curve without the
    Art. 153(4) SME size adjustment: the guarantor's turnover is not carried to the
    substitution step (`engine/irb/guarantee.py` sets `turnover_m` null), although the
    CRM stage now joins the guarantor's group revenue to decide its IRB class
    (P1.397). For an SME guarantor with GBP 10m revenue at PD 0.5% (F-IRB senior LGD
    40%, M 2y) the covered part is weighted 0.567077 where the comparable direct
    exposure's correlation gives 0.463694 — conservative (RWA overstated by about
    10.3% of the covered amount). Filed as a P1.397 residual.

!!! note "Which retail-class providers can exist"
    PS1/26 Art. 201(1) lists the eligible providers under the Risk-Weight and Parameter
    Substitution Methods, and Art. 201(2) adds *"other corporate entities that are
    internally rated by the institution"* for the Parameter Substitution Method. No limb
    names a natural person, and Art. 194(6)(c) admits unfunded protection *"only where
    ... the protection provider is of a kind that is included in the list of eligible
    protection providers set out in Article 201"*. So a retail-class provider under
    Art. 236(1)(a)(ii) can only be an SME corporate entity eligible under Art. 201(2). The
    engine maps only natural persons to a retail guarantor class, and declines their
    guarantees on SA, slotting and F-IRB beneficiaries with a CRM013 warning (P1.384).
    A guarantor whose own counterparty row has `is_natural_person` True is declined the
    same way whatever its `entity_type`: a sole trader booked `corporate` is not one of
    the "other corporate entities" of Art. 201(1)(g) or (2), so its ECAI assessment or
    internal rating does not admit it (P1.395). The decline holds in the outcome for
    every entity type, `ccp` included: the covered leg keeps the borrower's PD, LGD and
    output-floor SA-equivalent, because the guarantor risk-weight chain prices nothing
    once the gate has cleared the guarantor class. A CCP guarantor is priced as the
    class Art. 107(2) gives a non-trade exposure to it: a qualifying CCP as an
    institution (ECRA / SCRA), any other as a corporate, eligible only with an ECAI
    assessment (Art. 201(1)(g): a direct exposure to a CCP is Standardised, so the
    guarantee never takes the Parameter Substitution Method under which Art. 201(2)
    admits an internal rating; P1.397); never at the Art. 306 2% / 4% trade-exposure weights
    (P1.396; detail in the
    [CRR CRM specification](../crr/credit-risk-mitigation.md#eligible-unfunded-protection-providers-art-201)).
    The same holds on an **A-IRB** beneficiary (P1.394). CRR Art. 108(2) sends an
    own-LGD exposure's CRM to Chapter 3, outside the Art. 201 list. PS1/26 has no such
    route: Credit Risk: General Provisions Art. 108(1) points to CRM Part Art. 191A, and
    the Appendix 1 Part 3 tree (Art. 191A(2)(c)) gives an Advanced IRB exposure the
    Risk-Weight Substitution Method (comparable direct exposure to the provider on SA
    or slotting), the Parameter Substitution Method (F-IRB), or *"either the Parameter
    Substitution Method or the LGD Adjustment Method"* (A-IRB). Both substitution
    methods are under Art. 194 (para A1), so Art. 194(6)(c) and Art. 201 apply. The
    engine therefore declines a natural person's guarantee of an A-IRB exposure with
    CRM013, whether its guarantor would route to parameter substitution (internal PD)
    or to the risk-weight substitution fallback (no internal PD). The LGD Adjustment
    Method, which admits retail guarantors (Art. 183(1)(c)), acts through the firm's
    own LGD estimate (Art. 161(3), 164(2)) and is reported in OF 08.01 col 0150.
    It is a branch of the tree only where the firm would apply A-IRB to a comparable
    direct exposure to the provider; where it would apply SA, the only method is
    risk-weight substitution and the guarantee cannot be recognised under any Art. 191A
    method. Outside Art. 191A, Art. 160(4)(b) / 163(4)(b) also admit an adjusted
    obligor grade (Art. 172(1)(e)(ii)) that reflects the guarantee, floored at a
    comparable direct exposure to the guarantor; that is a PD input the firm supplies.
    The engine
    applies no such adjustment, so a firm entitled to it and using it reflects the
    guarantee in its `lgd` input. The CRM013 names the method only where the firm would
    apply A-IRB to a direct exposure to the guarantor, read as the route is read (its
    rating model's A-IRB row where the run has model permissions, else the class map;
    P1.397), and qualifies it even then. The
    regime switch is the pack Feature `airb_ucp_outside_art_201` (CRR True, Basel 3.1
    False), read in `engine/crm/guarantor_eligibility.py::assign_guarantor_approach`.

    Capital moves in either direction. On the parameter-substitution route, IRB RWEA
    can only rise or stay the same, because substitution was applied only where it beat
    the obligor's own weight. Expected loss can fall, because the obligor's PD x LGD
    replaces the guarantor's, and that moves the Art. 159 shortfall and OF-ADJ. That is
    the change the rule requires. On the fallback route the guarantee was already
    declined and IRB RWEA does not move (P1.398 settles the leg on its own exposure
    value, Art. 166D(1)(a)). What moves there is S-TREA, and not towards the rule. The
    P1.398 cross-approach swap had kept the covered undrawn amount on the Art. 111
    factor in the CRM-exit `ead_final` that the output-floor SA-equivalent (`sa_rwa`)
    reads, which is the basis Art. 92(3A)(b)(ii) requires ("as if permission to use ...
    the IRB Approach has not been granted"). With no route there is no swap, so when
    P1.394 landed `sa_rwa` followed the firm's own conversion factor, as it then did on
    every A-IRB leg whose guarantor is not treated under SA. That own-CCF basis was the
    defect P1.474 closed: since P1.474 every IRB and slotting leg's `sa_rwa` is priced
    on its Art. 111 exposure value (`ead_sa_equivalent`, built in the CRM stage; see
    [Output Floor](output-floor.md#the-s-trea-exposure-value-of-irb-and-slotting-rows)),
    whatever the own estimate. On the pinned example (500,000 drawn, 300,000 undrawn,
    60% covered, the engine's Art. 111 factor for it 0.50) the engine reports the Art.
    92(3A) S-TREA of 650,000 at an own conversion factor of 0.30 and at 0.80 (P1.394
    alone gave 590,000 and 740,000; before P1.394, 626,000 and 686,000). Pinned by
    `tests/integration/test_p1_394_b31_airb_natural_person_guarantor.py`.

The FI scalar (Art. 153(2), 1.25× correlation multiplier) re-applies if the
guarantor is itself a large or unregulated FSE — see
[FI Scalar (Art. 153(2))](firb-calculation.md#fi-scalar-art-1532).

!!! warning "Code-side gating — correlation read from borrower's class, not guarantor's"
    `_parametric_irb_risk_weight_expr` (in `engine/irb/formulas.py`) computes the
    substituted correlation by reading the **borrower's** `exposure_class`,
    `turnover_m` and `requires_fi_scalar` columns rather than the guarantor's. This
    is a known engine deviation from the strict Art. 236(1)(a)(i) reading: in the
    common case where guarantor and borrower share an exposure class (e.g.
    corporate-to-corporate guarantee) it is harmless, but cross-class guarantees
    (e.g. an institution guaranteeing a corporate exposure, or a retail guarantor)
    will currently use the borrower's correlation curve. Tracked in
    `IMPLEMENTATION_PLAN.md` for a future engine fix; do not assume the spec text
    of Step 3 is currently fully realised.

### Step 4 — Maturity Adjustment (Art. 162 / CRE22.80)

For non-retail substitutions, Art. 236(1)(a)(i) reads:

> M = the maturity of the exposure calculated in accordance with Credit Risk:
> Internal Ratings Based Approach (CRR) Part Article 162.

The maturity used in the substitution is therefore **the maturity of the
underlying exposure** measured under Art. 162 (Art. 162(2A) calculation methods,
floored at 1.0 year, capped at 5.0 years), **not** a separate maturity for the
guarantor. The Art. 162(2A) machinery is documented in
[Effective Maturity (Art. 162)](firb-calculation.md#effective-maturity-art-162); the
Art. 162(3) one-day floor exceptions for short-term / daily-margined exposures are
preserved.

The MA factor itself reuses the Art. 153(1) form documented in
[Maturity Adjustment Formula](firb-calculation.md#maturity-adjustment-formula),
evaluated with the **substituted PD** from Step 1:

```
b = (0.11852 - 0.05478 * ln(PD_substituted))^2
MA = (1 + (M - 2.5) * b) / (1 - 1.5 * b)
```

For retail guarantees (`exposure_class` ∈ {`RETAIL`, `RETAIL_MORTGAGE`, `QRRE`,
`RETAIL_OTHER`, `RETAIL_SME`}), MA = 1.0 — this matches Art. 154 (retail formula
omits the maturity adjustment) and the explicit override in
`_parametric_irb_risk_weight_expr` (`is_retail` branch).

A separate maturity-mismatch adjustment (Art. 236A / Art. 237–239) applies *before*
this step when the protection's residual maturity is shorter than the underlying
exposure's. The `G* → GA` reduction is documented in
[Maturity Mismatch (Art. 237–239)](#maturity-mismatch-art-237-239); the
Art. 237(1) / 237(2) eligibility gates can disqualify the protection entirely (e.g.
protection with residual maturity < 3 months and < exposure maturity).

!!! info "Art. 236A is folded into Art. 239 in PS1/26"
    BCBS CRE22.80–85 distinguishes a "maturity adjustment" treatment for guarantees
    (CRE22.80) from the maturity-mismatch GA formula (CRE22.83). PRA PS1/26
    consolidates both into Section 5 (Art. 237–239); there is no standalone
    Art. 236A in the UK rule instrument. The substantive outcome is unchanged — the
    GA reduction is applied to the protection amount before Step 1's PD substitution
    sees it (the engine consumes `GA` as `guaranteed_portion`).

### Composing the Four Steps — Covered-Portion Risk Weight

The covered portion's risk weight `r_g` (Art. 236(1)(a)(i)) is the IRB capital
formula evaluated with the substituted parameters:

```
K_g = LGD_covered * N[(1 - R_g)^(-0.5) * G(PD_g) + (R_g / (1 - R_g))^(0.5) * G(0.999)]
       - PD_g * LGD_covered
r_g = K_g * 12.5 * scaling * MA_g
```

Where `PD_g`, `LGD_covered`, `R_g` and `MA_g` are the Step 1–4 substituted values,
and `scaling` is **1.0** under Basel 3.1 (Art. 153(1) — 1.06 removed), retained at
**1.06** under CRR.

The implementation lives in
[`_parametric_irb_risk_weight_expr`](https://github.com/OpenAfterHours/rwa_calculator/blob/master/src/rwa_calc/engine/irb/formulas.py)
(`engine/irb/formulas.py:756`).

### Composing the Four Steps — Blended RWA (Art. 236(1)(c))

The whole-exposure risk weight blends the covered and uncovered portions per
Art. 236(1)(c):

```
RW_blended = (E_n * r_n + E_g * r_g) / E
RWA_blended = RWA_borrower * (E_n / E) + E_g * r_g * 12.5_via_K
```

With:

- `E_n` (uncovered) = `unguaranteed_portion`
- `E_g` (covered) = `guaranteed_portion = min(GA, E)`
- `r_n` = the borrower's pre-CRM IRB risk weight (`risk_weight_irb_original`)
- `r_g` = the Step 1–4 result above (`guarantor_rw` post-substitution)

The benefit gate (`is_guarantee_beneficial = guarantor_rw < risk_weight_irb_original`)
disapplies PSM when it would *worsen* the capital outcome, in line with the explicit
CRR Art. 193(1) cap — "No exposure in respect of which an institution obtains credit
risk mitigation shall produce a higher risk-weighted exposure amount **or expected
loss amount** than an otherwise identical exposure in respect of which an institution
has no credit risk mitigation" — and the explicit Art. 160(4) "no better than direct"
floor.

Art. 193(1) is mandatory and per-exposure, so the gate is compliance with a cap, not
an election. The matching permissive limb is Art. 193(3) ("institutions **may amend**
the calculation of risk-weighted exposure amounts under the Standardised Approach and
the calculation of risk-weighted exposure amounts and expected loss amounts under the
IRB Approach"), which is the hook that reaches the IRB leg — Art. 113(3) speaks only
to the SA risk weight. Earlier revisions cited an "implicit Art. 213 economic-substance
test"; Art. 213 is an eligibility article (conditions on the protection contract) and
carries no benefit test. It is a *precondition* of the Art. 193(3) election, not the
election itself, which is how the two came to be conflated.

> **PS1/26 position (read verbatim, P1.346).** The Credit Risk Mitigation (CRR) Part
> is in `ps126app1.pdf`. Its Art. 193 (p.169, *"[Note: This rule corresponds to
> Article 193 of CRR …]"*) has paragraph 1 *"[Note: Provision left blank]"* — the
> no-worse cap is **deleted** — and a new paragraph 2A: *"For the purpose of applying
> the methods set out in paragraph A1, an institution may choose to disregard any item
> of credit protection"*. So from 1 Jan 2027 this gate is a **firm election** under
> Art. 193(2A), with a capital consequence (the uncapped substitution is permitted) —
> see the CRR-vs-B3.1 caveat under
> [Anti-Double-Counting and Consistency Rules](#anti-double-counting-and-consistency-rules).
> The Simple-Method twin of the decline records that election as a cited pack Feature
> ([below](#art-1932a-the-simple-method-decline-is-an-election)); the guarantee gate has
> no Feature of its own yet.

### Expected Loss Under PSM (Art. 236(1A))

Art. 236(1A) blends EL by the same covered/uncovered split:

```
EL_blended = EL_original * (E_n / E) + PD_g * LGD_covered * E_g
```

Where `PD_g` and `LGD_covered` are the **same values** used in `r_g` at Step 1 and
Step 2 respectively (Art. 236(1A)(b) verbatim). The implementation (`_adjust_expected_loss`
in `engine/irb/guarantee.py`) uses `guarantor_pd_floored * firb_lgd_senior * guaranteed_portion`
for the covered-portion EL when `_is_pd_substitution` is set and the row is not also on
the CRR double-default branch.

### Double Default Overlay (CRR Only, Art. 153(3))

Under CRR, A-IRB firms with a corporate underlying and a guarantor that is an
eligible Art. 202 protection provider may, in addition to PSM, apply the
**double-default multiplier** of Art. 153(3) / Art. 202–203:

```
RW_dd = RW_obligor * (0.15 + 160 * PD_g_floored)
```

`RW_dd` is not floored. It replaces the substituted RW `RW_g` (Steps 1–4, or the
SA substitution RW for an SA-routed guarantor) only where it is lower. Art. 153(3)
has no "not lower than a direct exposure to the protection provider" floor; that
floor was Basel II paragraph 286 and was not onshored.

**Eligible providers (Art. 202).** CRR Art. 202 admits only "institutions,
investment firms, insurance and reinsurance undertakings and export credit
agencies". The engine admits a guarantor only if its entity type is in
`data.schemas.DOUBLE_DEFAULT_PROVIDER_ENTITY_TYPES` (`institution`, `bank`) **and**
it still holds the institution exposure class. The Art. 201 gate clears the class
of a rejected guarantor but keeps its entity type, which is why both are tested
(`_double_default_provider_expr` in `engine/irb/guarantee.py`). Every other entity
type is never a double-default provider, whatever its rating:

| Guarantor entity type | Why it is excluded |
|-----------------------|--------------------|
| `sovereign`, `central_bank`, `central_bank_ecb`, `mdb`, `mdb_named`, `international_org`, `rgla_*`, `pse_*` | Not on the Art. 202 list. Export credit agencies are on it, but no entity type identifies one. |
| `corporate`, `company`, `specialised_lending` | Insurers and reinsurers are on the list, but no entity type tells them apart from non-financial corporates. |
| `financial_institution` | Art. 4(1)(26) defines it as "an undertaking other than an institution". It covers investment firms (listed) but also financial holding companies, payment institutions and asset management companies (not listed). |
| `ccp` | A central counterparty is not on the list. |

Before P1.203 the engine also admitted sovereign, MDB and CQS 1–2 corporate
guarantors. That copied the general Art. 201 provider list, not Art. 202.

**Not yet enforced.** The engine does not test Art. 202 conditions (a)–(d):
(a) expertise; (b) regulated in a manner equivalent to the CRR, **or** an ECAI
assessment of CQS 3 or better when the protection was provided; (c) an internal PD
no worse than the PD the firm associates with corporate CQS 2, at the time the
protection was provided or at any time afterwards; and (d) a current internal PD no
worse than the PD for corporate CQS 3. Condition (b) needs an equivalence
attestation. Conditions (c) and (d) need the firm's own grade-to-PD mapping, which is
not a regulatory value. The schema carries neither, so an institution guarantor
passes these conditions unchecked. The engine also does not apply the Art. 217(1)
limits that exclude insurer obligors and providers in the obligor's own group.

The Basel 3.1 rule instrument leaves Art. 153(3), Art. 202 and Art. 217
"Provision left blank": double default is not available under PS1/26. The CRR
overlay is therefore gated in the engine on the `double_default_treatment` pack
Feature together with `config.enable_double_default and has_guarantor_pd`
(`_apply_double_default`). See
[Double Default Removal](airb-calculation.md#double-default-removal) on the
Basel 3.1 A-IRB page for the framework-level rationale.

### Audit Trail

The `guarantee_method_used` output column indicates the method applied per row:

| Value | Meaning |
|-------|---------|
| `PD_PARAMETER_SUBSTITUTION` | IRB guarantor — Steps 1–4 above (PSM, Art. 236) |
| `SA_RW_SUBSTITUTION` | SA guarantor — RWSM (Art. 235) instead |
| `DOUBLE_DEFAULT` | CRR-only — Art. 153(3) overlay applied on top of PSM |
| `NO_SUBSTITUTION` | Beneficial gate failed; protection ignored |

### Worked Example

See acceptance scenarios **B31-D7** (single IRB guarantor, full coverage) and
**B31-D7b** (partial coverage blending) in
[`tests/acceptance/`](https://github.com/OpenAfterHours/rwa_calculator/tree/master/tests/acceptance)
for end-to-end PSM walk-throughs with verified PD / LGD / R / MA inputs and the
Art. 236(1)(c) blended-RWA output.

---

## CRM Method Taxonomy (Art. 191A)

Art. 191A replaces the old CRR Art. 108, introducing a formal four-part decision tree for
CRM method selection with explicit method names.

### Method Names

| Method | Acronym | Scope |
|--------|---------|-------|
| Financial Collateral Simple Method | FCSM | SA only: financial collateral (Art. 222) |
| Financial Collateral Comprehensive Method | FCCM | SA + IRB: financial collateral (Art. 223) |
| Foundation Collateral Method | FCM | F-IRB: financial and physical collateral (Art. 230) |
| Parameter Substitution Method | PSM | F-IRB / A-IRB: unfunded credit protection (Art. 236) |
| LGD Adjustment Method | LGD-AM | A-IRB **with own-LGD estimate permission** for the exposure class: unfunded credit protection (Art. 183) |
| Risk-Weight Substitution Method | RWSM | SA / Slotting: unfunded credit protection (Art. 235) |

### Art. 191A Decision Tree

**Part 1 — Funded CRM with CCR exposure:**
CCR exposures use IMM / SFT VaR / FCCM / FCSM (SA only).

**Part 2 — Funded CRM without CCR (non-CCR exposures):**

1. On-balance sheet netting (Art. 219)
2. Financial collateral → FCSM (SA only, Art. 222) or FCCM (Art. 223)
3. Non-financial collateral → FCM (F-IRB, Art. 229-231) / LGD Modelling (A-IRB)
4. Life insurance / other funded CP → Other Funded Protection Method (Art. 232)

**Part 3 — Unfunded CRM** (Appendix 1 Part Three, `ps126app1.pdf` p.222). The first
question is the approach applied to the exposure; for F-IRB and A-IRB the tree then asks
*"Which credit risk approach would the institution apply to a comparable direct exposure
to the protection provider?"*:

- SA or Slotting exposure → Risk-Weight Substitution Method (Art. 235)
- F-IRB exposure: comparable direct exposure SA → Risk-Weight Substitution Method;
  F-IRB or A-IRB → Parameter Substitution Method (Art. 236)
- A-IRB exposure: comparable direct exposure SA → Risk-Weight Substitution Method;
  F-IRB → Parameter Substitution Method; A-IRB → LGD Adjustment Method (Art. 183) **or**
  Parameter Substitution Method. Selection is a firm-level methodology choice subject to
  the Art. 191A(3) consistency rule (same method across the same type of unfunded
  protection).

The engine routes the covered part to parameter substitution (`guarantor_approach`
`irb`) when the beneficiary is F-IRB / A-IRB, the guarantor has an internal PD, and the
run would treat a comparable direct exposure to the guarantor under F-IRB or A-IRB;
otherwise an eligible guarantor takes risk-weight substitution (`sa`). The comparable
direct exposure is answered from the permission source the classifier routes a direct
exposure by (P1.397):

- where the run has `model_permissions` (in either permission mode — the classifier
  honours them in either), the F-IRB / A-IRB permission of the guarantor's own rating
  model, resolved by the classifier's `resolve_model_permissions`: the rating `model_id`,
  the guarantor's IRB exposure class (below) and country, the guaranteed exposure's book
  code, and a `standardised` row for the same model and class taking precedence
  (Art. 148 / 150). A rating with no model id, or a model no row covers for that class,
  gives Standardised;
- otherwise the `config.irb_permissions` class map, read on the same IRB class;
- then the classifier's own approach restrictions (`classify/approach.py`), mirrored in
  `guarantor_eligibility._join_guarantor_irb_permission` (P1.397 round 4):
    - a sovereign-like guarantor (Art. 147A(1)(a): central governments, central banks,
      RGLAs, PSEs, MDBs, international organisations) is always Standardised, as the
      classifier's entity-type gate keeps a direct exposure to it;
    - a CCP guarantor is always Standardised (the classifier's CCP rung routes every
      exposure to a `ccp` entity to SA), qualifying or not;
    - an institution (Art. 147A(1)(b)), a financial sector entity (Art. 147(4C)(b)(i):
      the guarantor's `is_financial_sector_entity`, or its `apply_fi_scalar` outside
      the retail / natural-person scope, as `derive_effective_fse_status` reads an
      obligor) or a large corporate (Art. 147(4C)(b)(ii): group revenue above GBP 440m,
      null figures read as large — the classifier's shared `is_large_corporate_expr`)
      cannot be A-IRB (Art. 147A(1)(e)), so a class or model holding A-IRB without
      F-IRB leaves it Standardised.

So the covered part takes parameter substitution exactly where a direct loan to the
guarantor in the same run is F-IRB / A-IRB — pinned shape by shape, against the
classifier's own output for a direct loan, by
`tests/integration/test_p1_397_internal_rating_psm_only_end_to_end.py`. One difference
is deliberate: a direct loan needs its own LGD estimate to be A-IRB, a guarantee does
not (either IRB approach gives parameter substitution, and the own-LGD test is of the
exposure, not the provider).

Where the run has model permissions and the guarantor has an internal PD but its rating
model is covered by no row (no `model_id`, a `model_id` in no row, or every row filtered
out — the classifier's CLS006 causes), the engine raises **CRM033**, rolled up per cause,
model and IRB class: the miss decided the method — an ECAI-rated guarantor is
substituted at its SA weight, an internal-only one declined (CRM013).

The class is the IRB exposure class the classifier would give a direct exposure to the
guarantor (`guarantor_eligibility.derive_guarantor_irb_class`), since the classifier keys
a direct exposure's permission on `exposure_class_irb`, not the SA class: a corporate
(the Art. 107(2)(b)-demoted CCP included) that passes the classifier's own SME test
(`is_sme_by_size_expr` on the group's turnover — PS1/26 glossary SME, turnover only) is
`corporate_sme`; every RGLA, PSE, MDB and international organisation is
`central_govt_central_bank` (Art. 147(3)(c)-(g)); a natural person booked `corporate`
is IRB retail unless managed individually (Art. 147(5)). The exposure-level class tests
(the ADC carve-out from `corporate_sme`, retail-pool reclassification and the retail
amount test, QRRE, specialised lending) are not applied: a guarantee has no comparable
product, amount or collateral. The LGD Adjustment Method is not implemented; the CRM013 that declines a natural person on an A-IRB exposure points to
it where the same lookup finds an A-IRB permission for the person (P1.394). Art. 201(2) admits an internally rated corporate
only *"for an exposure where an institution calculates risk-weighted exposure amounts and
expected loss amounts using the Parameter Substitution Method"*, so an internal-only
corporate guarantor whose covered part would take risk-weight substitution is declined
with a CRM013 and the leg stays on the borrower's own basis (P1.397; see
[Eligible Unfunded Protection Providers](../crr/credit-risk-mitigation.md#eligible-unfunded-protection-providers-art-201)).

**Part 4 — Unfunded CP covered by funded CP:**
Where unfunded protection is itself collateralised, funded CRM may be applied to the
unfunded protection first (the "look-through"), then the adjusted unfunded protection
is applied to the original exposure. Detailed mechanics in
[Look-Through for Unfunded Protection Backed by Funded Protection](#look-through-for-unfunded-protection-backed-by-funded-protection-art-191a2e-f)
below.

### Look-Through for Unfunded Protection Backed by Funded Protection (Art. 191A(2)(e), (f))

PS1/26 Art. 191A(2)(e) introduces an **explicit "look-through" optionality** for the
case where an institution's exposure is covered by **unfunded credit protection** (a
guarantee or credit derivative) and that unfunded protection is **itself covered by
funded credit protection** posted by the unfunded-protection provider — for example,
a guarantor that has pledged collateral to the lending institution to back the
guarantee it has written. Verified against `ps126app1.pdf` p.168 (Art. 191A(2)(e),
(f), 1 January 2027 effective text).

#### Verbatim Text — Art. 191A(2)(e) and (f)

> **(e)** where an institution has an exposure that is covered by unfunded credit
> protection that, in turn, is covered by funded credit protection and such
> institution chooses to take into account either (i) only the funded credit
> protection or (ii) both the unfunded credit protection and the funded credit
> protection, then the institution shall take into account the applicable credit
> protection or credit protections in an appropriate manner that is consistent
> with the decision tree in Part 4 of Appendix 1 (and, to the extent referenced
> therein, the decision trees in Parts 1 to 3 of Appendix 1), and in a way that
> does not double count the effects of the credit protection. Notwithstanding
> this point (e), such institution may choose to take into account only the
> unfunded credit protection in accordance with point (c) and not the funded
> credit protection; and
>
> **(f)** to the extent an institution chooses to take into account funded
> credit protection under point (e), references to the 'borrower' or the
> 'obligor' in this Part (in the context of unfunded credit protection which is
> covered by funded credit protection) shall be deemed to refer to either:
>
>   - **(i)** only the provider of the unfunded protection;
>   - **(ii)** one of the borrower/obligor or the provider of the unfunded
>     credit protection; or
>   - **(iii)** both the obligor and the provider of the unfunded credit
>     protection,
>
> in each case where appropriate from a prudential point of view to reflect the
> nature of the credit protection arrangement and the risks related to that
> arrangement.

#### Plain-English Reading

The institution has a **choice** of three treatments for the
exposure → guarantor → collateral chain (Art. 191A(2)(e), final sentence:
*"may choose"*):

| Election | What is recognised | Decision-tree route |
|----------|--------------------|---------------------|
| **(i) Funded only** | The collateral the guarantor has posted is treated as if it directly secured the obligor exposure; the guarantee is ignored. | Part 4 of Appendix 1, then Parts 1–2 (funded) |
| **(ii) Unfunded + funded** | Both protections are recognised, with the funded protection treated as collateralising the unfunded protection (i.e. the guarantor's exposure is reduced by the collateral) before the unfunded protection is substituted onto the original exposure. | Part 4, then Parts 1–3 |
| **Default fallback** | Treat only the unfunded protection per the ordinary Part 3 unfunded path; ignore the funded leg of the guarantor's collateral. | Part 3 only (no look-through) |

The Art. 191A(2)(f) "borrower deeming" rule is a definitional clean-up:
where the funded protection sits between the guarantor and the institution, the
ordinary Part 2 funded-CRM articles (which speak of "obligor" / "borrower")
have to be re-read with the **guarantor** standing in as the obligor of the
funded leg — because the collateral is securing a claim against the guarantor,
not directly against the original obligor. The (f)(i)–(iii) options give the
firm flexibility to reflect either party (or both) as the relevant counterparty
in eligibility tests (e.g. wrong-way-risk checks under Art. 194), depending on
which assignment is "appropriate from a prudential point of view".

#### CRR Comparison — Wholly New Under PS1/26

CRR Art. 108 (the predecessor of Art. 191A) was a one-paragraph cross-reference
to the CRM techniques in Chapter 4 of Title II of Part Three. It contained
**no equivalent of (2)(e) / (2)(f)**: the look-through mechanic for
unfunded-backed-by-funded protection is not enumerated as an explicit option
anywhere in the CRR text. Under CRR a firm holding a guarantee secured by
guarantor-posted collateral could in practice rely on the same economic
substance, but the route was via the general "no double-counting" obligation
(CRR Art. 193(2)) plus per-form CRM application — not a named optionality with
the borrower-deeming flexibility set out in PS1/26 Art. 191A(2)(f).

| Feature | CRR (pre-1 Jan 2027) | PS1/26 Art. 191A(2)(e), (f) |
|---------|----------------------|------------------------------|
| Explicit look-through option | No standalone provision | **Yes — Art. 191A(2)(e)** |
| Recognise funded only (ignore guarantee) | Implicit; not a named election | **Explicit (Art. 191A(2)(e)(i))** |
| Recognise unfunded + funded jointly | Implicit; subject to general no-double-count rule | **Explicit (Art. 191A(2)(e)(ii))** |
| Borrower-deeming rule (i)–(iii) | None | **Yes — Art. 191A(2)(f)** |
| Decision-tree anchor | None | Part 4 of Appendix 1 |

This is a substantive widening of optionality: PS1/26 lets a firm reach the
funded protection directly (skipping the guarantee), which under PSM (Art. 236)
or RWSM (Art. 235) can be the more capital-efficient route when the guarantor's
PD / risk weight is worse than the substituted CRM benefit from the underlying
collateral.

#### Cross-References

- The funded leg, once "looked through", is run through the ordinary funded
  CRM machinery: see [FCSM Under Basel 3.1 (Art. 222)](#fcsm-under-basel-31-art-222),
  [FCCM E\* Formula (Art. 223(5))](#fccm-e-formula-art-2235), and the
  Foundation Collateral Method documented under
  [Supervisory LGD (Art. 161)](firb-calculation.md#supervisory-lgd-art-161) /
  [Collateral-Type LGDS Values](firb-calculation.md#collateral-type-lgds-values-art-230-cre329-12).
- The unfunded leg, where retained alongside the funded leg, follows
  [IRB Parameter Substitution (B31-D7)](#irb-parameter-substitution-b31-d7)
  (PSM, Art. 236) or the SA Risk-Weight Substitution Method (Art. 235), per
  the [Method Selection by Approach](#method-selection-by-approach) table.
- The no-double-counting obligation is anchored in Art. 191A(2)(d) under PS1/26
  and, for the pre-2027 CRR regime, in Art. 193(2) — two separate framework
  provisions, not joint anchors; see
  [Anti-Double-Counting and Consistency Rules](#anti-double-counting-and-consistency-rules)
  immediately below.
- Maturity-mismatch handling on each leg is governed by
  [Art. 237–239](#maturity-mismatch-art-237-239) — the GA / CVAM
  adjustment is computed per leg before the look-through composes the two.

#### Implementation Status

!!! warning "Not Yet Implemented"
    The Art. 191A(2)(e) / (f) look-through is not modelled by the engine. The
    CRM processor (`engine/crm/processor.py`) treats funded and unfunded
    protection as covering distinct portions of the original exposure
    (the no-double-counting rule of Art. 191A(2)(d)) and does not provide an
    election to recognise guarantor-posted collateral *through* the guarantee
    as if it secured the original exposure directly. Firms with collateralised
    guarantees will currently get either the unfunded substitution
    (Art. 235 / 236) **or** unrelated funded collateral on the obligor leg —
    not the (e)(i) "funded only" or (e)(ii) "both" combinations. The
    `borrower`-deeming flexibility of Art. 191A(2)(f) is also not surfaced.

    This sits in the same family as IMPLEMENTATION_PLAN.md item **P1.30**
    (CRM method selection decision tree under Art. 191A), which currently
    enumerates sub-items (a)–(f) but does **not** carry a dedicated entry for
    the (2)(e) / (2)(f) look-through option. The orchestrator should add this
    as a **new P-coded item** referencing PS1/26 Art. 191A(2)(e), (f) and
    Part 4 of Appendix 1; it is not the same gap as P1.30(e) (which is about
    Art. 234 *tranched* coverage on a single exposure, not Art. 191A(2)(e)
    look-through across two protection layers).

### Anti-Double-Counting and Consistency Rules

!!! note "CRR vs Basel 3.1 — which framework each article belongs to"
    The paragraph references below are **PS1/26 Art. 191A**. Their CRR-regime
    counterpart is the general no-double-counting obligation of **CRR Art. 193(2)**
    ("Where the risk-weighted exposure amount already takes account of credit
    protection under Chapter 2 or Chapter 3 … institutions shall not take into
    account that credit protection in the calculations under this Chapter"). The two
    are separate provisions in separate frameworks and should not be cited as joint
    anchors — CRR has no equivalent of the Art. 191A(2)(e) / (f) look-through, which
    is why the pre-2027 route ran through Art. 193(2) plus per-form CRM application.

    The same framework caution applies to the **Art. 193(1)** no-worse cap relied on
    by the PSM benefit gate above: it exists in **CRR only**. PS1/26 Art. 193 (in the
    Credit Risk Mitigation (CRR) Part of `ps126app1.pdf`, p.169) leaves paragraph 1
    blank and adds paragraph 2A, the election to *"disregard any item of credit
    protection"*. (An earlier note here read the cross-reference to *"paragraph 7 of
    Credit Risk Mitigation (CRR) Part Article 193"*, printed just above the PS1/26
    Art. 161 note, as a renumbering of Art. 193; it is not.) So from 1 Jan 2027 the
    benefit gate is a firm election with a capital consequence, not compliance.

- **Para 2(d)**: Funded and unfunded CRM must not be recognised simultaneously on the same
  portion of an exposure (no double-counting).
- **Collateral and a guarantee on one SA exposure (Art. 193(5))**: "without prejudice to
  paragraph 5 of Article 193", the exposure is subdivided by CRM form. On an SA row the
  FCCM (or Art. 219 netting) reduced, the guarantee's covered part is
  `Eg = min(GA, E*_100)`, E*_100 being the post-collateral exposure at a 100% CCF, and the
  collateral stays on the uncovered leg — identical in both regimes; see "Collateral and a
  Guarantee on One SA Exposure" in the
  [CRR CRM spec](../crr/credit-risk-mitigation.md) (P1.459).
- **Substituting funded protection and a guarantee (Art. 193(5), 193(2A))**: Simple-Method
  collateral and Art. 232 life insurance / third-party deposits stay on the uncovered leg
  only, under either collateral method; where they and the guarantees together exceed the
  exposure, the protection with the lower effective weight covers first, decided per
  guarantee (owner decision 2026-11-30, the RWEA-minimising subdivision Art. 193(2A)
  permits), a declined one weighed at the obligor's weight so it covers after the others
  (within the guarantees' own pro-rata pooling, a recorded residual). Identical in both
  regimes, on SA exposures the real-estate splitter did not divide: an IRB or slotting
  row's SA-equivalent and an RE-split exposure keep every guarantee before the funded
  protection, so there a declined guarantee still strands it (recorded residuals, with
  measured figures, in the CRR spec). RWEA falls against the pre-fix figures where a guarantee alone covers the
  exposure beside cheaper funded protection, and where a life policy mapped above the
  obligor's weight sits beside a guarantee — the latter also lowers S-TREA through an IRB
  row's SA-equivalent; see "Substituting Funded Protection and a Guarantee on One SA
  Exposure" in the [CRR CRM spec](../crr/credit-risk-mitigation.md) (P1.493).
- **Para 3**: An institution must use the same CRM method for the same type of unfunded
  credit protection across its portfolio (consistency requirement).
- **One item, several exposures (Art. 193(7))**: an item of eligible collateral covering
  multiple exposures is subdivided into portions, each allocated to one exposure "without any
  double-counting" (Art. 193(7)(b)). The item is stated once on the collateral table and its
  beneficiaries listed in `collateral_links`; the link allocator never credits more than its
  finite value. A `collateral_reference` repeated on several collateral rows raises **DQ004**
  naming the collateral. When collateral-link splitting is enabled
  (`enable_collateral_link_splitting`, the default) and `collateral_links` names the item, its
  CRM collateral value is split once at the **smallest** value its rows state. That is the
  repair for ordinary linked collateral. Real-estate property attributes (LTV, property
  type, property coverage, the Art. 124 loan split) still read each row even when links
  name the item. Ordinary collateral outside the link allocator still reads each row
  as stated (P1.444). A uniquely referenced third-party deposit is read through its own
  pair only and its links are not used (**CRM032**, Art. 232(1) read with Art. 193(2A)).
  If that deposit's reference occurs more than once, no deposit protection is recognised
  (**CRM034**) and PRA001 filing is blocked until the input is corrected and recalculated.
  Distinct, documented portions can use their own references and beneficiaries. A link naming
  an item the allocator does not hold, or with a null reference, gets no slice (**CRM009**
  WARNING, P1.494) — see the
  [CRR CRM spec, Art. 193](../crr/credit-risk-mitigation.md#art-193-general-principles).
- **AIRB own-LGD anti-double-counting (Art. 169A)**: Where collateral has been used to
  construct the firm's own LGD model, that collateral must not also contribute supervisory
  CRM benefit to non-AIRB exposures of the same counterparty. The pipeline supports this via
  the `is_airb_model_collateral` flag on the collateral table (default `False`):
  - When `True`, the collateral is allocated only to AIRB-pool exposures (rows where the
    modelled LGD is preserved). Non-AIRB exposures receive zero. Direct allocation onto a
    non-AIRB exposure raises a CRM006 data-quality warning.
  - Even when `False`, AIRB-pool exposures are excluded from the **pro-rata base** at
    facility / counterparty level, so unflagged collateral routes entirely to non-AIRB rows
    rather than being "wasted" on AIRB rows whose LGD ignores it.

### Method Selection by Approach

| Approach | Funded Protection | Unfunded Protection |
|----------|-------------------|---------------------|
| SA | FCSM (Art. 222) or FCCM (Art. 223) | RWSM — SA-RW substitution (Art. 235) |
| F-IRB | FCM (Art. 230) or FCCM (Art. 223) | PSM — PD substitution for IRB guarantors, SA-RW for SA guarantors (Art. 236) |
| A-IRB (own-LGD permission **not** held for class) | LGD modelling unavailable — use FCM / FCCM | PSM (Art. 236) — LGD-AM not available |
| A-IRB (own-LGD permission held for class) | LGD modelling (Art. 169A/169B) or FCM / FCCM | LGD-AM (Art. 183) **or** PSM (Art. 236) — firm methodology choice under Art. 191A(3) |

!!! warning "LGD-AM is not universally available to A-IRB firms"
    "A-IRB" is not a single blanket permission. Under PS1/26 Art. 143(2A)(c) / Art.
    143(2B)(b)(iii), a firm specifies in its IRB permission which exposure classes,
    exposure subclasses or types of exposure it proposes to run under A-IRB — and
    A-IRB permission for one class does not extend to another. A firm holding A-IRB
    permission for one class (e.g. retail mortgages) but only F-IRB for another
    (e.g. general corporates) must use **PSM (Art. 236)** for the F-IRB class and
    may not reach for LGD-AM there. See [LGD-AM Availability Gate](#lgd-am-availability-gate-art-143-art-1791aa-art-147a)
    below.

### LGD-AM Availability Gate (Art. 143, Art. 179(1)(aa), Art. 147A)

LGD-AM sits inside the A-IRB own-LGD model rather than as a stand-alone CRM
overlay. Four PS1/26 provisions, read together, gate whether a firm may apply
LGD-AM to a given exposure at all.

#### 1. A-IRB permission for the exposure class (Art. 143(2A)(c))

Art. 143(2A) requires a firm, when applying for IRB permission, to state "in
relation to **each exposure class, exposure subclass or type of exposures**"
which IRB approach it proposes — (a) Slotting, (b) F-IRB, or (c) A-IRB. The
permission therefore attaches to the class/subclass, not to the institution as
a whole. Art. 143(2B) confirms that a firm with IRB permission for one approach
(e.g. F-IRB) that wishes to move a class to a more sophisticated approach
(e.g. A-IRB) needs **further** prior PRA permission.

Consequence: LGD-AM is available **only** for exposures that fall inside an
exposure class / subclass / type of exposures for which the firm currently
holds A-IRB permission. F-IRB classes are restricted to PSM under Art. 236.

#### 2. Art. 179(1)(aa) — own-LGD ban on guarantee recoveries except via LGD-AM

Art. 179(1)(aa) (ps126app1.pdf p.131) states verbatim: "an institution shall
**not** take account of recoveries from guarantees, credit derivatives and
other support arrangements when quantifying LGD estimates, **except where
recoveries are recognised under the LGD Adjustment Method in accordance with
Article 183**."

Consequence: the LGD Adjustment Method is the *only* channel through which an
A-IRB firm may reflect unfunded credit protection inside its own-LGD model.
Firms without A-IRB permission for the class cannot take the Art. 179(1)(aa)
exception — they fall back to PSM (Art. 236) applied outside the LGD model.

#### 3. Art. 147A — approach restrictions that pre-empt LGD-AM

Even where a firm holds A-IRB permission historically, PS1/26 Art. 147A
removes A-IRB from the menu for certain classes. The restrictions most
material for LGD-AM scope are:

| Art. 147A limb | Exposure class | Permitted approaches | LGD-AM available? |
|----------------|----------------|----------------------|-------------------|
| (1)(a) | Sovereigns and quasi-sovereigns (incl. RGLAs, PSEs, MDBs, International Organisations) | SA only | **No** — A-IRB not available |
| (1)(b) | Institutions | F-IRB or SA | **No** — A-IRB not available |
| (1)(e) | Large corporates (consolidated revenue > £440m) and financial sector entities | F-IRB or SA | **No** — A-IRB not available |
| (1)(d) | Equity exposures | SA only | **No** — IRB approach not available |

For these classes, PSM under Art. 236 is the only unfunded-CRM channel,
regardless of any historical A-IRB permission. See
[Model Permissions spec](model-permissions.md) for the full Art. 147A
restriction table.

#### 4. Art. 191A(3) — portfolio-wide consistency

Art. 191A(3) requires a firm to use the **same CRM method for the same type of
unfunded credit protection** across its portfolio. A firm that elects LGD-AM
for guarantees in one A-IRB class must not also run PSM on the same type of
guarantee in another A-IRB class — the consistency rule is per protection
type, not per exposure class. (The rule does not force LGD-AM onto F-IRB
classes: PSM remains mandatory there under limb 1 above.)

!!! info "Decision summary — where LGD-AM is available"
    For a given (exposure class, protection type) pair, LGD-AM is on the menu
    **only** when **all** of the following hold:

    1. The firm holds an A-IRB permission for the exposure class under Art.
       143(2A)(c) or Art. 143(2B)(b)(iii).
    2. Art. 147A does not remove A-IRB from the permitted-approach list for
       that class.
    3. The firm has chosen LGD-AM (rather than PSM) as its portfolio-wide
       method for this protection type under Art. 191A(3).
    4. The unfunded credit protection meets the Art. 183(1A) eligibility
       conditions (written contract, no unilateral cancellation, not a
       second-to-default derivative).

    If any condition fails, the firm applies PSM (Art. 236) instead, with SA
    risk-weight substitution for SA-approach guarantors.

---

## Several Guarantors, Some Declined (Art. 193(2A), Art. 235(1))

The mechanism is shared with CRR and documented under
[CRR — Several Guarantors, Some Declined](../crr/credit-risk-mitigation.md#several-guarantors-some-declined-p1458).
It covers greedy absorption of a declined share on the CCF=100% basis and
re-sizing each leg on every carrier.

**One benefit test per real-estate-split exposure (owner decision
2026-11-30).** The RE splitter divides every leg into an Art. 124F secured part
and a residual part, each at its own weight. The guarantee benefit test does not
run per part: it compares the guarantor's weight with `rn`, the weight of the
whole exposure without the guarantee, and every part of the guarantor's leg takes
that one decision. Art. 235(1):

> (a) The covered part shall be the portion of the exposure that is in scope of
> the unfunded credit protection. The size of this part prior to the application
> of any applicable conversion factors, Eg, shall equal min{GA, E} ...
>
> (b) The uncovered part shall be the remainder of the exposure ... rn = the risk
> weight of the exposure calculated as if there were no unfunded credit
> protection.

Recognised, every covered part takes the guarantor's weight, the secured part
included; disregarded (Art. 193(2A)), every part keeps its own. Art. 235(1)(a)
does not say which RE part the covered amount sits in. The engine's reading
spreads it over the parts in proportion to their sizes, which is what makes the
uncovered parts sum to `En x rn` and the exposure's weight
`(En x rn + Eg x rg) / E` as Art. 235(1)(c) gives it. The CRR page has the
partial-cover arithmetic.

**Each guarantee leg gets its share of the property (P1.492).** Art. 124F(1)(a)
weights "the part of the exposure up to 55% of the value of the property" at 20%:
the cap binds the exposure, and a guarantee leg is a slice of that one exposure.
The CRM guarantee split runs before the RE splitter and gives every leg the
parent's whole property value, so the splitter sizes each leg against its share
of that value in proportion to the leg's exposure value. Each leg then carries
the whole loan's secured fraction (343,750 / 1,000,000 on a 625,000 property)
and the legs' secured parts sum to 343,750. Before P1.492 each leg claimed 55% of
the whole value again, so a partially guaranteed loan was understated: a CQS 5
obligor with a rejected 400,000 guarantee was 606,250 against the 1,053,125 it
gives with no guarantee, and a 50% guarantor covering 400,000 was 653,125 against
the Art. 235 figure 400,000 x 50% + 600,000 x 105.3125% = 831,875. Wherever the
residual's weight (Art. 124L) is at least the secured part's — every corporate,
retail and SME obligor (Art. 124F 20%, Art. 124H(1) 60%) — over-counting the
secured part lowered the RWEA or left it unchanged, so there the fix never lowers
it: it raises it, or, where the two weights are equal (a 20% corporate, 200,000
before and after), leaves it.

That holds for a property attested non-qualifying only since P5.13 (a39fa89d),
which gives such a loan the obligor's own unsecured weight on both parts, so the
over-count has no effect there. Measured through the pipeline on the code with
P5.13, a 1,000,000 loan on a 625,000 non-qualifying residential property with a
rejected 400,000 guarantee: a CQS 2 corporate 500,000 and a CQS 1 corporate
200,000, before and after P1.492. On the code before P5.13 the secured part took
100%, and the fix lowered both to their unprotected figures (843,750 -> 671,875
and 750,000 -> 475,000).

The exception is an obligor weighted **below 20%**, whose residual takes that
lower weight (Art. 124L(1)(e), the weight of an unsecured exposure to the
counterparty): a central government or central bank at 0% (Art. 114), and any
other counterparty the SA weights below 20%. The classifier makes such a loan a
split candidate, and its 20% secured part is above its own weight, so a secured
part counted twice RAISED the RWEA above the unprotected figure, breaching the
no-higher property the decline holds (Art. 193(2A); Art. 235(1)(b) takes `rn`
"as if there were no unfunded credit protection"). The fix LOWERS it. Measured
through the pipeline, a 1,000,000 loan to the UK central government (CQS 1) on a
625,000 residential property with a rejected 400,000 guarantee: 137,500 before,
68,750 after, which is the unprotected figure (343,750 x 20%); the same loan in
USD, where the engine also applies its 1.5 currency-mismatch multiplier to the
secured part, 206,250 before and 103,125 after. These rows are SA, so U-TREA and
S-TREA fall by the same amount (on the single GBP loan, the 2027 floor threshold
moves from 82,500 to 41,250, shortfall 0 both times). The splitter runs on SA
and equity rows only, so no IRB row's SA-equivalent moves. That a property-secured
loan to a 0% central government is RE-split at all is a separate classification
reading P1.492 does not change (see the CRR page). The CRR page has the measured
table for both regimes.

Basel 3.1 examples: a 1,000,000 loan, residential property worth 625,000, one
75% guarantor (corporate CQS 3) covering 3,000,000. The Art. 124F secured 343,750
is at 20% and the residual 656,250 at the obligor's weight.

- **Unrated corporate obligor (100%).** `rn` = (343,750 x 20% + 656,250 x 100%) /
  1,000,000 = 72.5%, below 75%: declined, 725,000 (= unprotected).
- **CQS 5 corporate obligor (150%).** `rn` = 105.3125%, above 75%: recognised on
  the whole loan, 1,000,000 x 75% = 750,000 against 1,053,125 unprotected.

For comparison, the wrong figures, on both obligors:

- **Before P1.458: 818,750.** The secured 343,750 at 20%, plus the whole
  1,000,000 of cover at 75% on the residual leg, whose `ead_final` was not
  re-sized.
- **A test per part, legs re-sized, no per-part grouping: 750,000.** All
  1,000,000 goes to the residual leg at 75% — above the 100% obligor's 725,000.
- **A test per part with the grouping: 560,937.5** (343,750 x 20% + 656,250 x
  75%). This item's previous revision produced it; the per-part decision
  recognises the guarantee on the residual part alone.

**A guarantee covering exactly E raises RWEA.** The same loans with one
1,000,000 guarantee (the commonest guaranteed-mortgage shape) take the same
whole-loan figures: 750,000 for the CQS 5 obligor, 725,000 for the unrated one.
Before P1.458 both were 560,937.5. The per-part test recognised the guarantee on
the residual part alone, and with no spare cover nothing was double-charged, so
the whole-loan test adds 189,062.5 and 164,062.5. A 50% guarantor covering E goes
from 396,875 to 500,000 on either obligor. So against the code before P1.458 the
direction on a guaranteed real-estate-split exposure is mixed: up where the
guarantee covers no more than E, down where it covers more (where that code
double-charged). The CRR page has the measured table.

**`rn` weights each part by its size.** With the property worth 312,500 the
Art. 124F secured part is 171,875 at 20% and the residual 828,125 at 150%, so
`rn` = (34,375 + 1,242,187.5) / 1,000,000 = 127.65625%. A 100% guarantor
(corporate CQS 4) covering E is recognised: 1,000,000 against 1,276,562.5
unprotected. A plain mean of the two parts' weights (85%) would decline it.

Two points are specific to Basel 3.1:

- **The basis of the decline.** PS1/26 CRM (CRR) Part Art. 193(1) is "[Note:
  Provision left blank]", so the CRR no-worse cap is deleted. Declining a
  non-beneficial guarantee rests on the Art. 193(2A) election: "an institution
  may choose to disregard any item of credit protection". "No higher RWEA than
  unprotected" is therefore an engine property under Basel 3.1, not a rule.
  Art. 235(1)(a)–(c) still requires the covered and uncovered parts to sum to E.
- **The output floor.** The unified SA pass (`calculate_unified`) runs the
  redistribution with the SA benefit test on every row. It re-sizes SA legs only.
  An IRB or slotting leg keeps the EAD that its own branch weights; only its
  SA-equivalent `sa_rwa`, the S-TREA input, carries the SA-side re-sizing.
  Before P1.458 that pass moved the covered and uncovered split on IRB rows by
  the SA test.

---

## Tranched Coverage (Art. 234)

PS1/26 Art. 234(1): "Where an institution transfers a part of the risk of a loan in one or
more tranches, the institution shall comply with the requirements set out in Chapter 5 of
Title II of Part Three of CRR. An institution shall consider materiality thresholds on
payments below which no payment shall be made in the event of loss to be equivalent to
retained first loss positions and to give rise to a tranched transfer of risk."

Art. 235(2) allows the risk-weight substitution where GA < E "only where the protected and
unprotected parts of the exposure are of equal seniority". A guarantee of a band of the
loss (first loss or mezzanine) does not meet that, and the calculator does not run the
securitisation framework for such protection. A guarantee row with an `attachment_amount`
above zero, or any `detachment_amount`, is therefore **not recognised** (`CRM027`) and the
exposure keeps its unprotected requirement — the Art. 268(1) upper bound of the Chapter 5
result. The treatment is regime-invariant.

!!! warning "Not modelled"
    Chapter 5 (SEC-SA) is not run for tranched protection, and deductibles / payment
    thresholds have no input field — a policy with a threshold must not be entered as a
    plain percentage guarantee under Basel 3.1.

> **Details:** See [CRR CRM spec — Partial Protection and Tranching](../crr/credit-risk-mitigation.md#partial-protection-and-tranching-art-234-art-2352)
> for the valuation of G (percentage with an amount cap, one cap per `guarantee_reference`),
> the Art. 233(2) restructuring exclusion and the letter-of-comfort screen, which read the
> same under both regimes.

---

## FCSM Under Basel 3.1 (Art. 222)

The Financial Collateral Simple Method is retained for SA exposures under Basel 3.1.
Paragraph references below verified against ps126app1.pdf pp.199–200 (17 Apr 2026).

### Art. 222(3) — 20% RW Floor

The risk weight of the collateralised portion is the RW that would apply to a
direct exposure to the collateral instrument, with a minimum **20%** floor
(Art. 222(3), second sub-paragraph), **except** as specified in paragraphs 4 and 6.

### Art. 222(3) — Equity Collateral and the Rule 4.2 Transitional

Only equity "included in a main index" is eligible under the Simple Method
(Art. 197(1)(f); the Art. 198(1)(a) listed-equity extension is for the
Comprehensive Method only). Its weight is the weight of a direct equity
exposure, Art. 133(3)'s **250%** (pack entry `fcsm_equity_collateral_rw`, the
end state). PS1/26 Credit Risk: General Provisions rule 4.2 *"modifies
paragraph 3 of [...] Article 133 for a transitional period beginning with
1 January 2027 and ending with 31 December 2029"*, so for a firm that did not
have IRB permission on 31 December 2026 (rule 4.1) the direct-exposure weight
in those years is the `equity_transitional_std_rw` Schedule: **160%** (2027),
**190%** (2028), **220%** (2029). The engine
(`engine/crm/simple_method.py::_fcsm_equity_collateral_rw`) applies that weight
only when all three hold:

| Condition | Read from |
|---|---|
| Basel 3.1 run | `equity_transitional` Feature |
| 1 Jan 2027 ≤ reporting date < 1 Jan 2030 | `equity_transitional_std_rw` Schedule steps |
| No IRB permission on 31 Dec 2026 | `EquityTransitionalConfig.irb_permission_at_2026_year_end`, else any F-IRB, A-IRB or slotting permission in the run (`engine/equity_transitional.py`) |

Otherwise the collateral keeps 250%: before 2027 on a Basel 3.1 config, from
2030, and for a firm that had IRB permission (F-IRB, A-IRB or slotting). That
last case mirrors the engine's interim treatment of such a firm's direct
equity, whose own rules 4.5 / 4.6 are not implemented (CFG003). Rule 4.3
(higher risk equity) cannot be reached: a main-index share is listed, so never a
"higher risk equity exposure". The blend has no benefit-only cap and runs in
the SA weight pipe that also feeds the output floor's SA-equivalent weight, so
the rule 4.2 weight lowers both the SA RWEA of the covered portion and, for a
firm with IRB rows, S-TREA. Under CRR the weight is Art. 133(2)'s 100%, with no
transitional.

### Art. 222(4) — 0% / 10% Floor for SFTs (Art. 227 Criteria)

For **securities financing transactions** that meet the criteria in Art. 227, the
collateralised portion receives a **0%** risk weight where the counterparty is a
**core market participant**, and **10%** where the counterparty is not a core market
participant. This paragraph replaces the flat 20% floor for qualifying SFTs.

### Art. 222(6) — 0% Floor for Same-Currency Cash or 0%-RW Sovereign Debt

For **non-SFT transactions** where the exposure and the collateral are denominated
in the **same currency**, the floor drops to **0%** if either:

- **(a)** the collateral is cash on deposit (or a cash-assimilated instrument) with the lending institution, or
- **(b)** the collateral is central-government or central-bank debt that is eligible
  for a 0% SA risk weight, with its market value discounted by 20% (Art. 222(6)(b),
  with the extended definition of "central government / central bank debt" in
  Art. 222(7) covering certain RGLAs, MDBs, and international organisations).

!!! note "Change log — Art. 222 carve-outs clarified (17 Apr 2026)"
    Earlier drafts mixed up the two carve-outs. Paragraph **4** is the
    SFT-with-Art.227 rule (0% core market / 10% otherwise); paragraph **6** is
    the same-currency cash / 0%-RW sovereign carve-out for non-SFT transactions.
    There is no sub-point (d) in Art. 222(4); sub-points (a) and (b) sit under
    Art. 222(**6**).

### Art. 193(2A) — The Simple-Method Decline Is an Election

Art. 222(3) keeps the 20% floor on the collateralised portion and sets no ceiling, so
collateral weighted above the obligor would raise the blend — most visibly 250% equity
(PS1/26 Art. 133) against a 100% corporate: 40% cover takes the exposure to 160%. Under
CRR, Art. 193(1) forbids that (see the
[CRR spec](../crr/credit-risk-mitigation.md#art-1931-the-simple-method-may-not-raise-the-rwea)).
Under PS1/26 it does not: Art. 193(1) is *"[Note: Provision left blank]"*, and
Art. 193(2A) instead lets the firm *"choose to disregard any item of credit protection"*
for the methods paragraph A1 lists — the Financial Collateral Simple Method among them.

The uncapped blend is therefore **permitted** under Basel 3.1, and declining it is a firm
**election**. The calculator makes it (owner decision, P1.346): wherever an exposure's
value-weighted collateral weight is above its own, `apply_fcsm_rw_substitution` declines
the whole Simple-Method leg, holds the exposure at its unsecured weight, sets
`fcsm_substitution_applied = False` and drops the collateral from OF 07.00 column 0070
(*"the portion … identified as collateralised under article 222(3)"*). It is gated by the
pack Feature `fcsm_decline_non_beneficial`, cited **PS1/26 Art. 193(2A)** — never
193(1) — and switching it off restores the uncapped Art. 222(3) blend. At equality the
substitution stands.

The decline is RWA-reducing, and because `calculate_unified` prices every row on the SA
path, it also lowers the SA-equivalent `sa_rwa` of IRB rows that carry Simple-Method
collateral, and with it S-TREA — which moves capital only where the output floor binds.

### Art. 222 — No Maturity Mismatch

Under the FCSM, the collateral's residual maturity must be at least equal to the exposure's
residual maturity. The Art. 239(2) maturity mismatch adjustment formula
(`CVAM = CVA × (t − 0.25) / (T − 0.25)`, with `t` and `T` measured per Art. 238) does **not**
apply to the FCSM — Art. 239(1) excludes FCSM from the maturity-mismatch formula entirely:
the collateral simply does not qualify as eligible funded credit protection where any
mismatch exists.

!!! info "How the calculator applies the Art. 239(1) gate (P1.462)"
    Each Simple-Method collateral item whose residual maturity is shorter than the
    exposure's is removed whole. Both residuals are measured from the reporting date
    on a days / 365.25 count (the Comprehensive Method's day count, so equal dates
    compare equal): the exposure's from its `maturity_date`, the pledge's from a
    supplied `residual_maturity_years` or else its `maturity_date`. A pledge that
    states no maturity is not mismatched, and a pledge maturing on the exposure's
    own date is not either (Art. 237(1) "less than"; the comparison allows 1e-9
    years for float rounding). A facility- or counterparty-level pledge is compared
    with the longest maturity in that pool. Before P1.462 the gate read an exposure
    column no input carries before CRM and never fired.

    Removing an item moves RWA **both ways**. Removing collateral weighted below
    the obligor raises RWA. Removing collateral weighted **above** the obligor
    lowers it, because Art. 222(3) sets no ceiling on the collateral's weight: the
    item was raising its covered part, or pulling the whole Simple-Method leg into
    the Art. 193(2A) decline. On a 6,000 loan (5y) to a CQS 1 corporate (20%) with
    GBP cash (7y) and a CQS 3 corporate bond (75%) maturing in 3y: cash 4,000 plus
    bond 500 goes from 675 to 400; cash 1,000 plus bond 3,000 from 1,200 (whole leg
    declined) to 1,000.

    The exposure's residual is **not** capped at five years. PS1/26 Art. 238(1)
    caps the underlying's maturity only for *"An institution using any of the
    methods set out in paragraph 1A"*, and paragraph 1A (like Art. 237 A1) leaves
    the Simple Method out, so Art. 239(1) compares the plain maturities (pack
    Feature `fcsm_maturity_gate_caps_underlying_maturity`, disabled in the Basel 3.1
    pack; CRR caps it — see the CRR specification). That is the text, and it moves
    RWA both ways. On a 6,000 loan maturing in 8y to a 100% corporate, a 4,000 CQS
    1 sovereign bond maturing in 6y no longer counts (2,800 before P1.462, now
    6,000). On the same loan to a CQS 1 corporate (20%) with 4,000 of GBP cash (9y), a 500 CQS 3
    corporate bond maturing in 6y is rejected and RWA falls (675 to 400).

    A loan with **no** maturity date is a different matter: PS1/26 gives the
    Simple Method no maturity to compare a pledge with. The calculator treats such
    a loan as outliving every dated pledge. That is a **policy choice** (owner
    decision, 2026-11-30, P1.462), not the text, and it is not one-directional: it raises
    RWA where the rejected pledge is weighted below the borrower (a 7y CQS 1
    sovereign bond of 4,000 against an undated 6,000 loan to a 100% corporate: 2,800
    to 6,000) and **lowers** it where the pledge is weighted above the borrower
    (undated cash of 4,000 and a 6y CQS 3 bond of 500 against an undated 6,000 loan
    to a CQS 1 corporate: 675 to 400). Because a pool-level pledge is compared with
    the pool's longest maturity, one undated loan in a facility or counterparty
    pool disqualifies a dated pool pledge for **every** loan in it: a 4,000 CQS 1
    sovereign bond (7y) pledged at counterparty level against a 6,000 loan (5y) and
    a 2,000 undated loan gives RWA 8,000 (4,800 before P1.462; a gate applied loan
    by loan would give 5,600). The reading reaches ordinary pledges only. A netted
    deposit is never put through the Art. 239(1) gate under Basel 3.1 (see Art.
    222(3A) below), so an undated loan netted against a term deposit keeps the same
    relief as one netted against an on-demand deposit.

    The gate also reaches the **output floor**. An IRB exposure's SA-equivalent
    (`sa_rwa`, summed into S-TREA) is weighted with the Simple-Method substitution,
    so S-TREA and the floor threshold move the same ways; the IRB exposure's own
    RWEA (U-TREA) does not move. They rise wherever lower-weighted Simple-Method
    collateral matures before the loan. On an F-IRB 6,000 loan (5y, PD 1%) with a
    4,000 CQS 1 sovereign bond maturing in 3y, `sa_rwa` and S-TREA go from 2,800 to
    6,000. They fall where the rejected collateral is weighted above the obligor:
    the two CQS 1-obligor cases above, on an F-IRB loan, go from 675 to 400 and from
    1,200 to 1,000. An IRB exposure's **netted deposit** is not subject to the gate
    (see Art. 222(3A) below), so its floor relief is unchanged.

### Art. 222(3A) — On-Balance-Sheet Netting Sets the Exposure Value

Art. 222(3A) (ps126app1.pdf pp.199–200): *"For the purposes of paragraph 3, the
institution shall: (a) for an on-balance sheet exposure: (i) where Article 219
applies, use the exposure value calculated in accordance with that Article"*.
Appendix 1 Part Two (p.221) asks *"Is the funded credit protection on-balance
sheet netting?"* before it asks whether the Simple Method is elected, and on YES:
*"Institution shall determine the exposure value in accordance with Article 219"*.

So under a Simple Method election a netted deposit **reduces the exposure value**
— net of the Art. 219(2) Table 4 currency adjustment (10 business days) and
the Art. 219(3) / 239(2) maturity scaling — and is **not** also Simple-Method
cash. Other Simple-Method collateral is then weighted against the netted exposure
value. The calculator applies this to SA exposures (pack Feature
`on_bs_netting_sets_exposure_value_under_fcsm`, enabled in the Basel 3.1 pack).
The deposit is reported in OF 07.00 column 0035, not column 0070.

Under the Simple Method, an IRB exposure's output-floor SA-equivalent still treats
its netted deposit as Simple-Method cash. P1.474 (which absorbed P2.27) put the S-TREA
leg on the Art. 111 exposure value and nets the deposit inside the Comprehensive
Method's E*, but kept the Simple-Method stand-in, because P1.462 was signed off on
the condition that IRB S-TREA not rise for it; lifting it is an owner decision
("Known residuals" in [Output Floor](output-floor.md#known-residuals)). That cash
stands in for the Art. 219 reduction, so it is **not** put
through the Art. 239(1) gate. Art. 219(3) reflects a netting maturity mismatch
*"in accordance with paragraph 2 of Article 239"*, a scaling whose T is capped at
five years, never the binary Simple-Method gate. Gating it would invert the relief.
On a 6,000 F-IRB loan with no maturity date, netted against a 4,000 GBP deposit,
an 8-year term deposit would lose all relief (S-TREA 6,000) while an on-demand
deposit, whose netting row states no maturity, kept it (2,000). So S-TREA is 2,000
in both cases, as it was before P1.462. The stand-in falls short of Art. 219 where
the deposit matures before the loan or is on demand. For example, a 2-year deposit
against a 6-year loan gives S-TREA 2,000, where Art. 219 gives 4,525.16. For a
deposit in another currency it errs the other way: the netting row keeps the
Art. 222(3) 20% floor (4,000 EUR deposit at par: S-TREA 2,800), where Art. 219 with
the Art. 219(2) 8% FX haircut gives 2,320. Both gaps are unchanged by P1.462 and by
P1.474, and close only if the stand-in is lifted, which would move S-TREA in either
direction.

| 6,000 loan (6y), 4,000 deposit, SA RW 100% | Before P1.462 | Art. 219 |
|---|---|---|
| GBP deposit maturing in 2y | 2,000 | 4,525.16 |
| GBP deposit repayable on demand | 2,000 | 6,000 |
| EUR deposit maturing in 8y | 2,800 | 2,320 |
| GBP deposit maturing in 8y | 2,000 | 2,000 |
| GBP deposit maturing in 8y, plus a 4,000 CQS 2 corporate bond (7y) | 1,500 | 1,000 |
| GBP deposit maturing in 8y, plus a 1,000 CQS 2 corporate bond (7y) | 1,500 | 1,500 |
| GBP deposit maturing in 8y, plus a 3,000 guarantee from a 100% corporate | 0 | 2,000 |
| GBP deposit of 2,000 maturing in 8y, plus 2,000 of main-index equity | 5,200 | 4,000 |
| GBP deposit maturing in 8y, plus 2,000 of main-index equity | 3,200 | 2,000 |
| GBP deposit of 500 maturing in 8y, plus 3,000 of main-index equity | 6,000 | 5,500 |

RWA falls in five of these rows. In the EUR row the Art. 219(2) 8% currency
adjustment replaces the Simple Method's 20% floor. In the first bond row the
deposit and the bond together exceed the 6,000 loan: before P1.462 the deposit was
averaged at 0% against the bond's 50% over the gross 6,000 (a blended 25%); now
the deposit comes off the exposure value first (6,000 − 4,000 = 2,000) and 2,000
of the bond covers what is left at 50%. With a 1,000 bond nothing is
over-collateralised and the figure is unchanged. In the three equity rows the
equity weighs 160% in 2027, above the borrower's 100%, and no
over-collateralisation is needed. Before P1.462 the deposit's 0% in the
Simple-Method blend kept the blend below 100% in the first two (80% and 53%), so
the equity was recognised. Without the deposit the equity is on its own, would
raise the RWEA, and is disregarded under Art. 193(2A) (the P1.346 election). In
the third the blend was above 100% already, so the whole Simple-Method leg,
deposit included, was disregarded; the deposit now nets under Art. 219 whatever
happens to the equity. In the guarantee row the 0 before
P1.462 was the deposit's 4,000 of Simple-Method cash counted on both legs of the
guarantee split; netted through Art. 219 the loan is 2,000 at 100%, the
Comprehensive Method's figure.

Under CRR, Art. 219 treats a netted deposit as cash collateral, so it remains
Simple-Method cash (subject to the Art. 239(1) gate) — see the CRR specification.

---

## FCCM E* Formula (Art. 223(5))

The Financial Collateral Comprehensive Method produces a net adjusted exposure value:

```
E* = max(0, E(1 + HE) - CVA(1 - HC - HFX))
```

| Variable | Definition |
|----------|-----------|
| E | Current exposure value |
| HE | Exposure volatility haircut (for SFTs where exposure is a debt security; HE = 0 for standard lending) |
| CVA | Current value of collateral received |
| HC | Collateral volatility haircut (Art. 224 5-band tables) |
| HFX | FX mismatch haircut (8% at 10-day; 0% if same currency) |

---

## Life Insurance Method (Art. 232)

Life insurance policies assigned to the institution are the principal
non-cash item recognised through the **Other Funded Credit Protection
Method** (`OFCP`) introduced by PS1/26 Art. 191A. Paragraph references below
verified against `ps126app1.pdf` pp.211–212.

### Scope Gate (Art. 232(A1))

Art. 232 applies only to an institution that has elected the Other Funded
Credit Protection Method under the Art. 191A(1) taxonomy. Under Basel 3.1
life insurance is **not** available through FCSM or FCCM — those methods
are restricted to financial collateral (Art. 222, 223). This is a structural
change from CRR, where Art. 232 stood alone without the Art. 191A method
taxonomy.

### Paragraph 1 — Cash / Cash-Assimilated Deposits Held by a Third Party

Where the Art. 212(1) conditions are met (pledge / assignment, notification,
payment-control), cash on deposit with — or cash-assimilated instruments
issued by the institution and held by — a **third-party institution** in a
**non-custodial arrangement** may be treated as a **guarantee by the third
party institution**. The exposure is then routed through the unfunded CRM
path (Art. 235 Risk-Weight Substitution for SA, or Art. 236 Parameter
Substitution for IRB) per the Part 3 decision tree of Appendix 1.

### Paragraph 2 — Life Insurance Treatment

Where the Art. 212(2) conditions are met (policy pledged / assigned,
insurer notified, right to cancel on default, surrender value declared and
non-reducible, maturity-match), the portion of the exposure collateralised
by the **current surrender value** is subjected to:

- **(a) Standardised Approach**: risk-weighted per paragraph 3 (derivation
  table below).
- **(b) Foundation IRB**: assigned **LGD = 40%**. CRR's broader "IRB but not
  own estimates of LGD" phrasing is narrowed to F-IRB in PS1/26 — A-IRB
  firms now handle life insurance through their own LGD models (subject to
  Art. 169A/169B).

The credit protection value equals the current surrender value, reduced for
currency mismatch in accordance with Art. 233(3) **and (4)** (PS1/26 adds
the (4) cross-reference to capture the full Art. 233 currency-mismatch
machinery, not just the 8% haircut).

### Paragraph 3 — SA Derivation Table (Life Insurance)

The risk weight applied to the secured portion is derived from the risk
weight that **would** be assigned to a **senior unsecured exposure to the
insurer** under the SA (Credit Risk: Standardised Approach (CRR) Part and
Chapter 2 of Title II of Part Three of CRR):

| PS1/26 para | Insurer Senior-Unsecured RW        | Secured Portion RW |
|-------------|------------------------------------|--------------------|
| (a)         | 20%                                | 20%  |
| (b)         | **30%** or 50%                     | 35%  |
| (c)         | **65%**, 100% or **135%**          | 70%  |
| (d)         | 150%                               | 150% |

!!! info "New Basel 3.1 input tiers — 30%, 65%, 135%"
    PS1/26 Art. 232(3) expands the paragraph 3 groupings to accommodate the
    new SA institution / corporate risk weights introduced by the Basel 3.1
    reforms. The output columns are unchanged; only the inputs widen:

    | New input | Origin | Article |
    |-----------|--------|---------|
    | **30%** → 35% | SCRA Grade A enhanced (well-capitalised bank) | Art. 121(5) |
    | **65%** → 70% | Investment-grade corporate | Art. 122(2)(a) |
    | **135%** → 70% | Non-investment-grade corporate (institution permission) | Art. 122(6)(b) |

    Under CRR the derivation table had only **four** input tiers
    (20% / 50% / 100% / 150%). A CRR firm holding life insurance issued by a
    well-capitalised but unrated bank could not map the B31 30% SCRA Grade A
    enhanced weight onto the derivation table at all — the gap is closed by
    Art. 232(3)(b). The 135% non-IG corporate tier is gated on PRA permission
    per Art. 122(6); firms without that permission fall back to the 100%
    tier (Art. 122(5)).

### Paragraph 4 — Repurchase-on-Request Instruments (Art. 200(1)(c))

Instruments repurchased on request by the issuing institution and eligible
under Art. 200(1)(c) may be treated as a **guarantee by the issuing
institution** (again routed via Art. 235 / 236 per the Part 3 decision
tree). Protection value = face value if face-repurchase, or the Art. 197(4)
valuation if market-price-repurchase.

### Paragraph 5 — Mandatory Maturity-Mismatch Adjustment (new)

Unlike FCSM, which is exempt from the Art. 237-239 maturity-mismatch
framework (see [Art. 239(1)](#art-237-eligibility-gates)), the Other
Funded Credit Protection Method **is** in scope. Paragraph 5 makes this
explicit: an institution using OFCP "shall take into account any maturity
mismatch in accordance with the provisions of Articles 237 to 239". CRR
had no equivalent standalone sub-paragraph — the obligation was implicit
through the general Art. 238 scope — so PS1/26 tightens the wording
without changing the substantive outcome.

### Structural Changes vs CRR Art. 232

| Change | CRR Art. 232 | PS1/26 Art. 232 |
|--------|--------------|-----------------|
| Scope gate | Standalone article | New paragraph A1: only for firms using OFCP under Art. 191A |
| Para 1 routing | "Guarantee by the third party institution" | Same, but explicitly routed via Art. 235 / 236 decision tree (Part 3 Appendix 1); cash instruments must be in a **non-custodial arrangement** |
| Para 2 IRB scope | "IRB Approach but not subject to own estimates of LGD" | Narrowed to "Foundation IRB Approach" |
| Para 3 input tiers | 4 tiers: 20% / 50% / 100% / 150% | 7 tiers: 20% / **30%** / 50% / **65%** / 100% / **135%** / 150% |
| Para 2 currency mismatch | Cross-ref Art. 233(3) only | Cross-ref Art. 233(3) **and (4)** |
| Para 5 maturity mismatch | Not stated (implicit via Art. 238) | Explicit sub-paragraph requiring Art. 237-239 adjustment |

### Implementation

Life insurance collateral flows through the Art. 232 derivation table in
`engine/crm/life_insurance.py`. Inputs: the insurer identifier on the
facility / loan row, the pledged surrender value, and the policy currency.
The insurer's senior-unsecured SA RW is re-computed against the framework
in play (CRR: CRR Table 3 / 4; B31: ECRA Table 3 / 4 or SCRA Table 5 per
Art. 121). The mapping is then applied to produce the secured-portion RW
emitted as the `life_ins_secured_rw` column.

#### Spec ↔ Output-Column Cross-Reference

The two `life_ins_*` columns produced by
`engine/crm/life_insurance.py::compute_life_insurance_columns` are the
machine-readable image of Art. 232(2) and Art. 232(3). The mapping
between regulatory mechanics and engine outputs is one-to-one:

| Art. 232 mechanic | PS1/26 ref | Engine output column | Engine semantics |
|-------------------|------------|----------------------|------------------|
| Eligibility (assigned/pledged, notified, surrender value declared) | Art. 200(b), Art. 212(2) | (gating only — no column) | Ineligible policies are filtered out by `LIFE_INSURANCE_COLLATERAL_TYPES` and the `beneficiary_reference` join; non-matching rows do not contribute. |
| Value of credit protection = current surrender value, reduced for currency mismatch per Art. 233(3) **and (4)** | Art. 232(2), 2nd sub-paragraph | `life_ins_collateral_value` (`Float64`) | Sum of `market_value` across eligible pledged policies per beneficiary, capped at `ead_gross`. The surrender value is taken from the collateral row's `market_value` field by convention (`compute_life_insurance_columns` lines 109, 121-122). Currency-mismatch reduction is applied upstream when the haircut pipeline runs. |
| SA secured-portion RW per Art. 232(3) derivation table (20% / 35% / 70% / 150%) | Art. 232(3)(a)-(d) | `life_ins_secured_rw` (`Float64`) | Value-weighted average across pledged policies of the per-policy mapped RW from `LIFE_INSURANCE_RW_MAP` (`engine/crm/life_insurance.py` lines 34-42). Computed by `_map_insurer_rw_to_secured_rw_expr` from the per-policy `insurer_risk_weight`. |
| Blended RW = secured share × mapped RW + unsecured share × exposure RW (no Art. 222 floor) | Art. 232(2)(a) read with Art. 232(3) | `risk_weight` (overwritten in place) | `apply_life_insurance_rw_mapping(...)` (composed via `lf.pipe(apply_life_insurance_rw_mapping, ...)`, `engine/sa/rw_adjustments.py`) consumes the two `life_ins_*` columns and overwrites the row's `risk_weight` with the blended value. EAD is **not** reduced (life insurance is an RW substitution, not an EAD substitution). |
| F-IRB LGD<sub>S</sub> = 40% on secured portion | Art. 232(2)(b) | (handled in IRB LGD waterfall) | The two `life_ins_*` columns describe SA only. F-IRB consumption of life-insurance collateral runs through the LGD waterfall — see [F-IRB collateral LGDs](../crr/firb-calculation.md). A-IRB firms apply own-estimate LGDs (Art. 169A/169B) and ignore these columns. |

Defaults: where no eligible life-insurance collateral is pledged to an
exposure, both columns are emitted as `0.0`
(`_add_default_life_ins_columns`, `engine/crm/life_insurance.py`
lines 155-160) and `apply_life_insurance_rw_mapping` is a no-op.

The full output-frame schema entry for these two columns lives in
[Output Schemas — CRM life insurance collateral](../../data-model/output-schemas.md#crm-life-insurance-collateral-art-232).

#### Worked Example — SA Exposure Secured by an Investment-Grade Life-Insurance Policy

A small, PDF-faithful end-to-end trace using the new B31 input tier
35% (Art. 232(3)(b), insurer SA RW = 30%):

**Inputs**

| Field | Value |
|-------|-------|
| `exposure_reference` | `LOAN-001` |
| `ead_gross` | GBP 1,000,000 |
| Borrower SA risk weight (pre-CRM) | 100% (unrated corporate) |
| Pledged policy `collateral_type` | `life_insurance` |
| Pledged policy `market_value` (= surrender value) | GBP 600,000 |
| Pledged policy currency | GBP (no FX mismatch) |
| Insurer entity | UK insurance undertaking, SCRA Grade A bank-equivalent treatment, well-capitalised → **`insurer_risk_weight` = 30%** under Art. 121(5) |
| `beneficiary_reference` (collateral row) | `LOAN-001` |

**Step 1 — Eligibility (Art. 200(b), Art. 212(2))**

The policy is pledged to the institution, the insurer has been
notified, the surrender value is declared and non-reducible, and the
policy is in scope of `LIFE_INSURANCE_COLLATERAL_TYPES`. The collateral
row therefore enters the Art. 232 path. (If any operational requirement
fails, the row is dropped from `li_coll`.)

**Step 2 — Per-policy mapped secured-portion RW (Art. 232(3))**

`insurer_risk_weight = 30%` falls into Art. 232(3)(b) ("30% or 50%"),
so the per-policy mapped secured-portion RW is **35%**
(`LIFE_INSURANCE_RW_MAP[0.30] = 0.35`).

**Step 3 — Aggregation per beneficiary (`compute_life_insurance_columns`)**

A single policy is pledged, so the value-weighted RW collapses to the
per-policy RW:

```
_li_total_value   = 600,000
_li_weighted_rw   = 600,000 × 0.35 = 210,000
avg_rw            = 210,000 / 600,000 = 0.35
capped_value      = min(600,000, 1,000,000) = 600,000   # ≤ ead_gross
```

**Step 4 — Output columns set on the exposure frame**

| Column | Value |
|--------|-------|
| `life_ins_collateral_value` | `600000.0` |
| `life_ins_secured_rw` | `0.35` |

**Step 5 — SA risk-weight blending (`apply_life_insurance_rw_mapping`)**

```
secured_pct   = min(life_ins_collateral_value / ead, 1.0)
              = 600,000 / 1,000,000 = 0.60
unsecured_pct = 1 − 0.60 = 0.40
blended_rw    = 0.60 × 0.35 + 0.40 × 1.00
              = 0.210 + 0.400 = 0.610
```

The original `risk_weight = 1.00` is overwritten with **`0.61`**. EAD
is unchanged (Art. 232 is an RW mechanic, not an EAD reduction).

**Step 6 — Resulting RWA**

```
RWA = ead_final × risk_weight
    = 1,000,000 × 0.61 = 610,000
```

vs. an unmitigated RWA of GBP 1,000,000 — a 39.0% RWA reduction driven
entirely by the Art. 232(3)(b) 30% → 35% mapping on the secured 60% of
the exposure. No Art. 222 20% floor applies (Art. 232 does not import
the FCSM floor) — see `apply_life_insurance_rw_mapping`,
`engine/sa/rw_adjustments.py`.

!!! note "Why the worked example uses a 30% insurer RW"
    The 30% input tier is one of the three new B31 tiers (30%, 65%,
    135%) added by Art. 232(3) — a CRR firm holding the same policy
    would have no derivation row for a 30% SCRA Grade A enhanced
    insurer and would have to fall back to a less favourable tier or
    refuse recognition. Picking 30% in the example therefore exercises
    the B31-only path and matches the structural changes table above.

---

## Maturity Mismatch (Art. 237-239)

PS1/26 Section 5 (ps126app1.pdf pp.217–219) covers maturity mismatches across
**both funded and unfunded** credit protection. Article 238(1A) enumerates the
six CRM methods within scope; Article 237 sets the eligibility gates that
apply to all six; Article 239 sets the per-method valuation formula.

### Methods in Scope (Art. 238(1A))

The maturity-mismatch framework applies to credit protection recognised under
**any** of the following methods:

| Letter | Method | Type |
|--------|--------|------|
| (a) | On-balance sheet netting (Art. 219) | Funded |
| (b) | FCCM (excluding SFTs covered by a master netting agreement) | Funded |
| (c) | Foundation Collateral Method (Art. 230) | Funded |
| (d) | Other Funded Credit Protection Method (Art. 232) | Funded |
| (e) | Risk-Weight Substitution Method — SA / Slotting guarantees and CDS (Art. 235) | **Unfunded** |
| (f) | Parameter Substitution Method — F-IRB / A-IRB guarantees and CDS (Art. 236) | **Unfunded** |

!!! warning "FCSM and LGD-AM are out of scope"
    - **Financial Collateral Simple Method (FCSM)** — Art. 239(1) excludes
      FCSM entirely: where a maturity mismatch exists, *"an institution
      using the Financial Collateral Simple Method **shall not use** the
      collateral as eligible funded credit protection"* (PS1/26 Art. 239(1)
      verbatim). The collateral is simply not recognised — no GA / CVAM
      adjustment is permitted. Cross-reference: [Art. 222 — No Maturity
      Mismatch](#art-222-no-maturity-mismatch).
    - **LGD Adjustment Method (LGD-AM, Art. 183)** — A-IRB own-estimate of
      LGD is not listed in Art. 238(1A). Maturity mismatches on unfunded
      protection recognised through own-LGD estimates are captured within
      the institution's own LGD model rather than via the Art. 239 GA
      formula. This is the only treatment of unfunded protection that
      sits *outside* the Art. 237–239 perimeter.

### Art. 237 — Eligibility Gates

Two cumulative tests determine whether the protection is eligible at all when
a mismatch exists. Failing either makes the protection ineligible — no
adjustment formula is applied; the protection is simply ignored.

**Art. 237(1) — Combined residual-maturity and shorter-than-exposure test.**
A maturity mismatch arises when the residual maturity of the credit protection
is less than that of the protected exposure. Where the protection has
**residual maturity < 3 months *and*** the protection maturity is less than
the underlying exposure maturity, *"an institution **shall not use** that
protection as eligible credit protection"* (PS1/26 Art. 237(1) verbatim).

**Art. 237(2) — Disqualifying conditions (either limb).** Where there is a
maturity mismatch, *"an institution **shall not use** the credit protection
as eligible credit protection where either of the following conditions is
met"* (PS1/26 Art. 237(2) verbatim):

- **(a)** the original maturity of the protection is less than one year; or
- **(b)** the exposure is a short-term exposure subject to a one-day floor on
  the maturity value M under Credit Risk: Internal Ratings Based Approach
  (CRR) Part Article 162(3) (e.g. certain repo / SFT / short-term
  trade-finance IRB exposures with M floored at one day).

!!! info "Near-final → final wording change (resolves D2.55)"
    The near-final rule instrument (PS9/24) rendered both Art. 237(1) and
    Art. 237(2) chapeau as *"an institution **may not** use that
    protection"* — which could be read as discretionary. The final PS1/26
    rule instrument (effective 1 January 2027) replaces *"may not"* with
    *"**shall not**"* in both paragraphs and in Art. 239(1) (FCSM
    exclusion), making the outcome unambiguously mandatory. The change
    is visible in the comparison document at `docs/assets/comparison-of-the-final-rules.pdf`
    pp. 221–223 (strikethrough / insert mark-up). Functionally the
    outcome is identical in both drafts — the protection is simply not
    recognised — but the final text removes any residual drafting
    ambiguity. Under the prior CRR text the same outcome was framed as
    *"that protection **does not qualify** as eligible credit
    protection"* (CRR Art. 237, outcome-voiced rather than
    obligation-voiced); see the CRR CRM spec for the verbatim CRR
    phrasing.

These eligibility gates apply uniformly to funded **and** unfunded protection
under the six in-scope methods — a guarantee or CDS with original maturity
< 1 year is ineligible for an exposure with residual maturity > 1 year, just
as a financial-collateral instrument with the same characteristics is.

### Art. 238 — Measuring Protection Maturity

Effective protection maturity is the **time to the earliest date at which the
protection may terminate** (or be terminated). Specific rules:

- **On-balance sheet netting** — earlier of the netting agreement termination
  date and the date the deposit can be withdrawn / loan called (Art. 238(1)).
- **Protection-seller termination option** — maturity is the earliest exercise
  date of that option (Art. 238(2), first sentence).
- **Protection-buyer termination option** — maturity is the earliest exercise
  date **only if** the contract contained a positive incentive at origination
  for the institution to call before contractual maturity; otherwise the
  buyer option is ignored for maturity measurement (Art. 238(2)(a)–(b)).
- **Credit-derivative grace period** — protection maturity is reduced by the
  length of any grace period before failure-to-pay default, where the credit
  derivative is not prevented from terminating before the grace period
  expires (Art. 238(3)).

The effective maturity of the **underlying exposure** is the longest possible
remaining time before the obligor is scheduled to perform, capped at **5
years** (Art. 238(1)).

### Art. 239 — Adjustment Formulas (Funded vs Unfunded)

Two parallel formulas — Art. 239(2) for funded methods (a)–(d) and
Art. 239(3) for unfunded methods (e)–(f). The multiplier
`(t − 0.25) / (T − 0.25)` is identical between the two; only the protection
input differs.

**Art. 239(2) — Funded credit protection (methods (a)–(d)):**

```
CVAM = CVA x (t - 0.25) / (T - 0.25)
```

| Variable | Definition |
|----------|-----------|
| CVA | Volatility-adjusted collateral value per Art. 223(2), or the exposure amount if lower |
| t | Years to credit-protection maturity per Art. 238, capped at T |
| T | Years to exposure maturity per Art. 238, capped at 5 |

For **FCCM**, `CVAM` substitutes for `CVA` in the E* formula at Art. 223(5).
For **on-balance sheet netting**, `CVAM` flows through Art. 219(3), where
"collateral" is read as the netted loans/deposits.

**Art. 239(3) — Unfunded credit protection (methods (e)–(f)):**

```
GA = G* x (t - 0.25) / (T - 0.25)
```

| Variable | Definition |
|----------|-----------|
| G* | Protection amount adjusted for any currency mismatch (Art. 233) |
| t | Years to credit-protection maturity per Art. 238, capped at T |
| T | Years to exposure maturity per Art. 238, capped at 5 |

`GA` is then used as the credit-protection amount input to the **RWSM**
(Art. 235, SA / slotting guarantees and CDS) or the **PSM** (Art. 236,
F-IRB / A-IRB guarantees and CDS). The same GA formula governs guarantee
and credit-derivative maturity mismatches under both SA and IRB — the
distinction between RWSM and PSM is only in *how* the resulting `GA` is
consumed (RW substitution vs PD/LGD parameter substitution), not in the
maturity-mismatch adjustment itself.

When **t ≥ T**, no maturity-mismatch adjustment is needed — the multiplier
collapses to 1 and `GA = G*` / `CVAM = CVA`.

!!! info "Heading scope correction (21 April 2026)"
    Earlier drafts of this spec presented the maturity-mismatch formula
    under the heading "Art. 237–238" with only the unfunded `GA` formula
    visible, which left ambiguity about whether the framework applied to
    guarantee / CDS mismatches at all. The formulas themselves sit in
    **Art. 239**: paragraph 2 (`CVAM`, funded methods (a)–(d)) and
    paragraph 3 (`GA`, unfunded methods (e)–(f)). Art. 237 sets the
    eligibility gates that govern *all* six methods listed in
    Art. 238(1A). Resolves D2.39.

---

## Currency Mismatch 1.5x Multiplier (Art. 123B)

### Overview

PS1/26 introduces a new **1.5x risk-weight multiplier** (Art. 123B of the Credit Risk:
Standardised Approach (CRR) Part) for unhedged retail and residential real estate exposures
where the lending currency differs from the currency of the obligor's source of income. This
captures FX risk on household and SME borrowers that is not otherwise reflected in the
exposure's base risk weight.

### Scope

Applies to exposures assigned to the SA exposure classes at points (h) (retail) and (i)
(residential real estate) of Art. 112(1) where **either**:

- the obligor is a natural person and the lending currency differs from the currency of the
  obligor's source of income (Art. 123B(1)(a)); **or**
- the obligor is a special-purpose entity created to finance or operate immovable property,
  a natural-person guarantor receives the economic benefit of the residential real estate,
  and the lending currency differs from the currency of that guarantor's source of income
  (Art. 123B(1)(b)).

"Source of income" includes salary, rental income and remittances but **excludes** proceeds
from asset sales or institution recourse actions (Art. 123B(4)(a)).

### Multiplier and Cap

```
RW_adjusted = min(1.5 x RW_base, 150%)
```

where `RW_base` is the risk weight calculated under Art. 123 (retail) or Art. 124F-124L
(real estate), as applicable. The multiplier is applied **after** any other risk-weight
overrides (e.g. regulatory-RE loan-splitting, ADC floor, charge-priority adjustments), and
is capped so the final risk weight does not exceed 150%.

### Hedge Exemption (Art. 123B(2))

An exposure is **hedged** (and therefore outside Art. 123B scope) only if:

1. The obligor — or, for the SPE case, the obligor and/or guarantor — has a **natural hedge
   or financial hedge** against the FX risk arising from the currency mismatch; and
2. Those hedges together cover **at least 90% of any instalment** for the exposure.

For natural hedges comprising assets held by the obligor, the hedge value is determined by
applying volatility adjustments assuming the assets are collateral against an exposure
without currency mismatch, using a 5-day liquidation period under Art. 223(2) and
Art. 224-227 (Art. 123B(2)(b)).

**Revolving facilities** (Art. 123B(2A)): instalment amount is the greater of (a) the
contractual minimum, (b) the fully-drawn contractual amount; for multi-currency facilities
the instalment is calculated ignoring current drawings and assuming full draw in a currency
which both mismatches the income currency and for which hedges cover less than 90%
(conservative drawing assumption).

### Fallback Rule (Art. 123B(3))

Where an institution is unable to identify which exposures have a currency mismatch and the
exposure was incurred **prior to 1 January 2027**, the 1.5x multiplier must be applied to
**all** unhedged retail and residential real estate exposures in scope of points (h)/(i) of
Art. 112(1) — **except** where the lending currency equals the domestic currency of the
obligor's country of residence **or** country of employment — subject to the 150% cap.

### Reporting

The multiplier-affected exposures appear in:

- **OF 07.00** row 0380 — "Retail and real estate exposures subject to the currency
  mismatch multiplier (Art. 112(1)(h)/(i))".
- **UKB CR5** — reported against the base (pre-multiplier) risk weight, but the RWEA column
  reflects the multiplier (per Annex XX CR5 instructions).

### Implementation Status

`engine/sa/rw_adjustments.py::apply_currency_mismatch_multiplier` (pack Feature
`sa_currency_mismatch_multiplier`, Basel 3.1 only, from the 1 January 2027
commencement date):

- **Scope** is by exposure class: `retail_other`, `retail_qrre`, `retail_mortgage`,
  `residential_mortgage`. Under Basel 3.1 a natural person that fails the regulatory-retail
  criteria stays `retail_other` (Art. 123(1)(a), 100% under Art. 123(3)(c)), so the
  multiplier reaches it. There is no obligor-type gate yet (the Art. 123B(1)(b) SPE limb
  and a corporate obligor holding an RRE-class leg are both out of the class-based
  scope test's sight).
- **Lending currency** is the exposure's denomination (`original_currency` once FX
  conversion has run), never the reporting currency the converter writes into `currency`.
- **Art. 123B(1)(a)**: `borrower_income_currency` (counterparty) populated and different
  from the lending currency → 1.5x, capped at 150%.
- **Art. 123B(3) fallback**: `borrower_income_currency` null → 1.5x unless the lending
  currency equals the obligor's domestic currency — the counterparty `local_currency` when
  supplied, else the domestic currency of `country_code` (GB → GBP; EU member states from
  the pack map). An unmapped or null country with no `local_currency` cannot establish the
  exception, so the multiplier applies. There is no country-of-employment input. A null
  lending currency leaves both limbs unevaluable (no multiplier). The fallback is applied
  whatever the exposure's `value_date`: for exposures incurred on or after 1 January 2027
  Art. 123B(1) requires the income currency to be known, and the fallback is the
  conservative proxy. Warning **SA010** counts the SA exposures in scope with no income
  currency, split by value date.
- **Art. 123B(2) hedge**: `is_hedged=True` or `hedge_coverage_ratio >= 0.90` (revolving
  facilities rescaled to the fully-drawn base, Art. 123B(2A)) waives both limbs.

### References

- PS1/26 Appendix 1, Credit Risk: Standardised Approach (CRR) Part, **Article 123B** —
  Retail exposures and residential real estate exposures with a currency mismatch
  (Annex D, pages 49–50 of ps126app1.pdf).
- BCBS CRE20.88 (currency mismatch multiplier for retail and RRE exposures — underlying
  methodology).

---

## Unfunded Credit Protection Eligibility (Art. 213(1)(c)(i))

Basel 3.1 tightens Art. 213(1)(c)(i): credit protection is ineligible not only where the
provider can unilaterally **cancel** it (as under CRR) but also where the provider can
unilaterally **change** it "in a way that would adversely impact the institution". Art.
183(1A)(b) carries the same words for IRB. The calculator enforces this base limb; the
screen runs on every guarantee row before the SA / IRB split, so it serves both articles.

The gate is regime-invariant engine code driven by the cited pack Feature
`ucp_unilateral_change_ineligible` — `enabled=True` under Basel 3.1 (`rulebook/packs/b31.py`),
`enabled=False` under CRR (`rulebook/packs/crr.py`). Under Basel 3.1 a guarantee or credit
derivative flagged `is_unilaterally_cancellable` **or** `is_unilaterally_changeable` is
dropped before multi-level expansion; the covered leg reverts to the borrower's own basis
and a `CRM012` warning is raised per dropped protection. Both flags are null-permissive
(a null means "no known defect ⇒ eligible").

> **Details:** See [CRR CRM spec — Unfunded Credit Protection Eligibility](../crr/credit-risk-mitigation.md#unfunded-credit-protection-eligibility-art-2131ci) for the full mechanism, the source link, and the null-permissive rationale.

## Unfunded Credit Protection Transitional (Rule 4.11)

PS1/26 Credit Risk: General Provisions (CRR) Part, rule 4.11 (ps126app1.pdf):

> "During the period beginning with 1 January 2027 and ending with 30 June 2028, point (b)
> of paragraph 1A of Credit Risk: Internal Ratings Based Approach (CRR) Part Article 183 and
> point (c)(i) of paragraph 1 of Credit Risk Mitigation (CRR) Part Article 213 shall apply to
> unfunded credit protection entered into prior to 1 January 2027 with the words 'or change'
> wherever they appear omitted."

The calculator applies it in `engine/crm/protection_screen.py::screen_unfunded_protection`.
The change limb is not applied to a guarantee or credit derivative when all of these hold:

- the run's reporting date is from **1 January 2027 to 30 June 2028, both days included**
  (pack entries `ucp_change_limb_transitional_start` / `_end`);
- the row's `protection_inception_date` is **strictly before 1 January 2027** ("prior to";
  pack entry `ucp_change_limb_grandfather_inception_cutoff`);
- the change limb is in force (`ucp_unilateral_change_ineligible`, Basel 3.1 only).

| Row | Reporting date in window | Outcome |
|---|---|---|
| `is_unilaterally_changeable` True, inception before 2027 | Yes | Recognised, no `CRM012` |
| Same row | No (31 Dec 2026, or 1 Jul 2028 onwards) | Not recognised, `CRM012` |
| `is_unilaterally_changeable` True, inception on or after 1 Jan 2027 | Yes | Not recognised, `CRM012` naming rule 4.11 |
| `is_unilaterally_changeable` True, inception **null** | Yes | Not recognised, `CRM012` naming rule 4.11 |
| `is_unilaterally_cancellable` True, inception before 2027 | Yes | Not recognised — rule 4.11 omits only "or change" |

!!! note "A missing inception date is not grandfathered"
    The Art. 213 flags are null-permissive (null = no known defect). The inception date is
    the opposite on purpose: rule 4.11 **relaxes** the screen, so it needs a stated fact. A
    null or absent `protection_inception_date` leaves the change limb in force.

Rule 4.11 covers unfunded credit protection only (guarantees and credit derivatives). The
Art. 213(1)(c)(ii) cost-increase limb is still not detected (a recorded deferral from the
base gate). Worked example: `tests/acceptance/basel31/test_p1_143_rule_4_11_ucp_transitional.py`
(200,000 recognised / 1,000,000 not, on a GBP 1m loan to an unrated corporate with a CQS 2
sovereign guarantee).

---

## Key Scenarios

| Scenario ID | Description | Key Feature |
|-------------|-------------|-------------|
| B31-D1 | Government bond CQS 1, 10-day — 5-band haircut | Haircut from 5-band table |
| B31-D2 | Equity collateral (main index) — 20% haircut | Increased from CRR 15% |
| B31-D3 | Cash collateral — 0% | Unchanged |
| B31-D4 | Guarantee with SA guarantor — SA-RW substitution | SA method, not PD substitution |
| B31-D5 | Maturity mismatch — adjustment factor | Maturity mismatch formula |
| B31-D6 | FX mismatch — 8% haircut | Unchanged from CRR |
| B31-D7 | IRB guarantor — PD parameter substitution | New B31 method |
| B31-D7b | IRB guarantor — partial guarantee blending | Blended RWA calculation |
| B31-D7c | SA guarantor under B31 — falls back to SA-RW substitution | Not PD substitution |
| B31-D7d | IRB guarantor — guarantee not beneficial (guarantor RW > borrower RW) | No substitution applied |
| B31-D7e | CRR comparison — always SA-RW substitution | CRR has no PD substitution |

## Acceptance Tests

| Group | Scenarios | Tests | Pass Rate |
|-------|-----------|-------|-----------|
| B31-D: Credit Risk Mitigation | D1–D6 | 15 | 100% (15/15) |
| B31-D7: Parameter Substitution | D7, D7b–D7e | 5 | 100% (5/5) |
