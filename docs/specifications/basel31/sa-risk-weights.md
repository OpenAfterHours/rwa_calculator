# SA Risk Weights Specification

Basel 3.1 Standardised Approach risk weight changes: ECRA/SCRA for institutions,
corporate sub-categories, real estate loan-splitting, SA specialised lending,
currency mismatch multiplier, and SME corporate class.

**Regulatory Reference:** PRA PS1/26 Art. 112–134, CRE20
**Test Group:** B31-A

---

## Requirements Status

| ID | Requirement | Priority | Status |
|----|-------------|----------|--------|
| FR-1.1 | Sovereign risk weights (unchanged from CRR, flat 100% unrated) | P0 | Done |
| FR-1.2 | Institution ECRA risk weights (Art. 120, Table 3) | P0 | Done |
| FR-1.3 | Institution SCRA risk weights (Art. 121, grades A–C) | P0 | Done |
| FR-1.3a | SCRA sovereign floor for foreign-currency exposures (Art. 121(6)) with self-liquidating trade < 1yr carve-out | P1 | Done |
| FR-1.4 | Corporate CQS-based risk weights with PRA CQS 5 = 150% | P0 | Done |
| FR-1.5 | Corporate sub-categories: IG 65%, non-IG unrated 135%, SME 85% | P0 | Done |
| FR-1.6 | Retail 75%, salary/pension 35% (Art. 123(4), carried from CRR2) | P0 | Done |
| FR-1.6a | QRRE transactor 45% gated by 12-month full-repayment history (Art. 123(3)(a), PRA Glossary) | P0 | Done (input-driven — upstream assessment) |
| FR-1.7 | Residential RE loan-splitting (Art. 124F–124G) | P0 | Done |
| FR-1.8 | Commercial RE loan-splitting and income-producing (Art. 124H–124I) | P0 | Done |
| FR-1.9 | SA Specialised Lending (Art. 122A–122B) | P0 | Done |
| FR-1.10 | Currency mismatch multiplier 1.5× (Art. 123B) | P0 | Done |
| FR-1.11 | Defaulted provision-coverage split (Art. 127) | P0 | Done |
| FR-1.12 | Real estate qualifying criteria routing (Art. 124A, 124J) | P0 | Done |
| FR-1.13 | ADC exposures 150% / qualifying residential 100% (Art. 124K) | P0 | Done |
| FR-1.17 | Regulatory LTV definition and prior charges stacking (Art. 124C) | P1 | Done |
| FR-1.14 | Covered bond rated risk weights (Art. 129(4), Table 7) — PRA values = CRR values | P0 | Done (spec correct; code bug P1.113) |
| FR-1.15 | Covered bond unrated derivation (Art. 129(5)) — expanded 7-entry table for SCRA | P0 | Done |
| FR-1.16 | Non-UK unrated PSE/RGLA: sovereign CQS-derived weights, not flat 100% | P1 | Code bug P1.112 |
| FR-1.18 | Material dependency classification for RE exposures (Art. 124E) | P1 | Done (input-driven) |
| FR-1.19 | Due diligence obligation risk-weight override (Art. 110A) | P1 | Done (input-driven; SA004 attestation census, `due_diligence_override_rw` floor). Inputs reach the SA branch since P1.368 — before it they were dropped at the hierarchy stage and the override was unreachable |
| FR-1.20 | ECRA trade-finance ≤ 6m extension of Table 4 (Art. 120(2A)) | P1 | Done (input-driven via `is_short_term_trade_lc`) |
| FR-1.21 | Real estate framework routing (Art. 124(1)–(3)) and mixed RE proportional split (Art. 124(4)) | P1 | Partial — single-property routing done; mixed-property split requires per-component property values (input-schema gap, see D3.59) |
| FR-1.22 | RE valuation requirements — qualifying valuation, >10% market decline and GBP 2.6m / 5% own funds revaluation triggers, self-build floor, pre-2027 transitional (Art. 124D(1)–(11)) | P1 | Input-driven — calculator consumes `property_value` as already Art. 124D-compliant; valuation governance is firm-side (no Art. 124D-specific input fields for valuation source, revaluation date, or self-build flag) |
| FR-1.23 | Output-floor S-TREA election for unrated corporates by IRB firms — 100% vs IG/non-IG split with PRA notification obligation (Art. 122(8)) | P2 | Done — `output_floor_investment_grade_election` (Art. 122(8)(b); default = branch (a)), a config switch of its own, independent of the Art. 122(6) `sa_investment_grade_permission` (P1.475); notification to PRA on adoption or cessation is a firm governance step upstream of the calculator |
| FR-1.24 | Implicit government support for rated institution exposures (Art. 138(1)(g), Art. 139(6)) | P2 | Partial — Art. 138(1)(g) done (input-driven: `rating_incorporates_government_support` per assessment, `is_government_owned_or_sponsored` per counterparty; flagged assessments of institution obligors are removed before the Art. 138 selection and the short-term override, P1.259). Art. 139(6) higher-of for an exposure to an issue not implemented (P1.259b) — firms pre-adjust offline or use the Art. 110A `due_diligence_override_rw` pathway. |
| FR-1.25 | Real estate underwriting-standards policy obligation — affordability assessment at origination (Art. 124B) | P2 | Firm-governance only — no calculator input or validation; compliance evidenced through underwriting-policy documentation and supervisory review |

---

## Table-Key Provenance (`sa_rw_table_key`)

As under CRR (see the CRR SA specification), every row the SA risk-weight ladder
prices carries `sa_rw_table_key`: the keyed table site whose cell its weight depends
on and the exact key it read, as `<site>::<key>` (sites in
`src/rwa_calc/domain/table_keys.py`). Under Basel 3.1 the ladder runs on every row of
the unified SA / IRB / slotting frame — IRB and slotting rows included — for the
output floor's SA-equivalent weight, so those rows carry the id too. Equity holdings
are not in that frame (the equity calculator weights them), so their column is null,
as under CRR.

The Basel 3.1 sites are Art. 114 Table 1, Art. 115(1)(a)/(b), Art. 115(2)/(4) (an RGLA
treated as its central government, on Table 1 at its sovereign's CQS),
Art. 116(1)/(2), Art. 117(1) Table 2B, Art. 120(1) Table 3, Art. 120(2)/(2A) Table 4,
Art. 120(2B) Table 4A, Art. 121(2) Table 5 (with the Art. 121(5) `A_ENHANCED` key),
Art. 121(3)/(4) Table 5A, Art. 122(2) Table 6, Art. 122(3) Table 6A and Art. 129(4).
The SCRA sites read `cp_scra_grade` by exact grade: Table 5A prices `A` and
`A_ENHANCED` alike but the id still names the grade, and a null grade reads the
site's `DEFAULT` (it is priced at Grade C's weight; the id does not claim Grade C).

As under CRR, a key is kept only while the row's output depends on it: the
Art. 140(2)(a) 150%, the Art. 127 defaulted weight and the Art. 113(6) intragroup 0%
replace the whole weight without reading it and leave `not_table_keyed`, while the
steps that read the base weight keep the key — among them the Art. 121(6) sovereign
floor, which takes the higher of the ladder's weight and the sovereign's. That floor
itself reads `cgcb_risk_weights` on `cp_sovereign_cqs`; it is not a table-key site
(its outcomes are censused by `scripts/check_branch_census.py`). The column changes
no weight. `scripts/check_table_key_census.py` ratchets which ids the registered
portfolios reach (IMPLEMENTATION_PLAN.md P5.42).

---

## Due Diligence Obligation (Art. 110A)

Article 110A is a new **framework-wide obligation** applying to every exposure within the Standardised Approach (subject to five named exemptions). It has no CRR equivalent. The obligation sits above the exposure-class tables below: a firm cannot rely on the standard risk weight unless it has performed due diligence consistent with Art. 110A(2).

### Regulatory text (PRA PS1/26 Art. 110A, ps126app1.pdf pp. 29–30)

!!! quote "Art. 110A — Due Diligence"
    1. This Article applies to an institution subject to the Standardised Approach to credit risk set out in this Part.
    2. An institution shall perform due diligence to ensure that it has an adequate understanding of the risk profile, creditworthiness and characteristics of exposures to individual obligors and at a portfolio level.
    3. The sophistication of the due diligence undertaken by the institution in accordance with paragraph 2 shall be appropriate to the nature, scale and complexity of the institution's activities.
    4. As part of its obligations under paragraph 2, an institution shall:
        - (a) take reasonable and adequate steps to assess the operating and financial condition of each obligor;
        - (b) ensure that it has in place effective internal policies, processes, systems and controls to ensure that the appropriate risk-weighted exposure amounts are assigned to an obligor;
        - (c) perform the due diligence prior to incurring an exposure to an obligor and at least annually thereafter;
        - (d) to the extent reasonably practicable, perform the due diligence at the level of each individual exposure; and
        - (e) if applicable, take into account the extent to which membership of a corporate group affects an obligor's risk profile and credit worthiness.
    5. The obligations in paragraph 2 do not apply in respect of exposures in scope of:
        - (a) points (a) to (c) of Article 112(1);
        - (b) Article 117(2); and
        - (c) Article 118(1).

### Scope and exemptions

| Art. 110A(5) reference | Exempt obligor class | Rationale |
|------------------------|----------------------|-----------|
| Art. 112(1)(a) | Central governments and central banks | Sovereign counterparties — DD would not change the 0% / sovereign-CQS risk weight |
| Art. 112(1)(b) | Regional governments and local authorities (RGLA) | Sovereign-derived or treated-as-sovereign treatment |
| Art. 112(1)(c) | Public sector entities (PSE) | Sovereign-derived or treated-as-sovereign treatment |
| Art. 117(2) | Named 0% risk weight multilateral development banks (MDBs) | Named list; DD does not change the 0% treatment |
| Art. 118(1) | International organisations (EU, IMF, BIS, EFSF, ESM) | 0% risk weight by enumeration |

All other obligor classes — **institutions, corporates, retail, real estate, equity, CIUs, and Art. 117(1) non-named MDBs (Table 2B)** — are within the DD obligation.

### Minimum DD standard (Art. 110A(4))

- **Assess condition of every obligor** (Art. 110A(4)(a)). The requirement is "reasonable and adequate steps" — the sophistication scales with the institution's activities (Art. 110A(3)).
- **Policy, process, system, and control framework** for assigning risk weights (Art. 110A(4)(b)). Art. 110A itself sets no risk-weight mechanic: the mandatory **risk-weight uplift** — "at least one step higher" where DD shows more risk than the credit quality step implies — is in Art. 120(4) (rated institutions), 122(4) (rated corporates) and 129(4A) (covered bonds). The calculator carries it, and any other firm-determined uplift, through `due_diligence_override_rw` (see [Implementation](#implementation)).
- **Timing**: initial DD before the exposure is incurred; re-performed at least annually thereafter (Art. 110A(4)(c)).
- **Granularity**: per-exposure where reasonably practicable (Art. 110A(4)(d)); portfolio-level otherwise.
- **Group structure**: membership of a corporate group must be factored into the assessment (Art. 110A(4)(e)) — relevant to connected-client and intra-group support analysis.

### Distinction from class-specific CQS step-up overrides

Art. 110A is the **umbrella obligation**. Three narrower, class-specific CQS step-up rules apply to *rated* exposures where ECAI assessment is the default RW source:

| Provision | Obligor class | Trigger | Effect |
|-----------|---------------|---------|--------|
| Art. 120(4) | Rated institutions | DD reveals risk higher than ECAI implies | The weight of a CQS **at least one step higher** (e.g. CQS 2 → CQS 3 weight or worse) |
| Art. 122(4) | Rated corporates | Same | At least one CQS step higher |
| Art. 129(4A) | Covered bonds | Same | At least one CQS step higher than the derivation (Art. 129(4)/(5)) result |

"At least one step" is a minimum, not a cap: where the DD finding supports it, the firm
assigns a weight more than one step higher.

Art. 110A is broader in scope: it applies to **every non-exempt SA exposure**, rated or unrated. It sets no risk-weight mechanic of its own; the calculator's `due_diligence_override_rw` accepts any firm-determined weight, which is applied only where it exceeds the calculated RW.

### Implementation

Two optional input fields on the **loan** and **contingent** schemas support Art. 110A.
They are carried through the hierarchy, classifier, CRM and real-estate-split edges to the
SA calculator; guarantee-substituted and RE-split legs inherit them from the row they were
split from.

| Field | Type | Nullable | Description |
|-------|------|----------|-------------|
| `due_diligence_performed` | Boolean | Yes (loader default `False`) | Firm attestation that DD per Art. 110A(2) has been performed for this exposure |
| `due_diligence_override_rw` | Float64 | Yes | Firm-determined uplifted risk weight (decimal — e.g. `1.50` for 150%) where DD reveals higher risk than the calculated RW |

The **facility** schema has neither field, and nor do the SA-CCR and SFT inputs. A
facility's undrawn-headroom row, and every SA-CCR netting-set and SFT row, therefore
reaches the calculator with both fields null: it cannot be attested, cannot be
overridden, and is not counted by SA004. Attest and override on the drawn loan or the
contingent itself. Holdings in the `equity_exposures` table are in the same position:
they are SA exposures (Art. 133) and in scope of Art. 110A, but the equity calculator
that weights them reads neither field, so they are neither counted nor overridable. An
equity-class row supplied on the loan or contingent table is an SA-branch row and is
both.

**Override behaviour:**

- Apply as the **final** risk-weight modification — after CQS lookup, CRM substitution (life-insurance / guarantee / FCSM), and currency-mismatch multiplier (Art. 123B).
- **Directional floor:** `RW_final = max(RW_calculated, RW_override)`. The override can only increase the RW; a lower override has no effect.
- Null override values are silently ignored.
- The override is honoured whatever `due_diligence_performed` says: a firm-supplied uplift is
  conservative, so it is applied even on a row that is not attested.
- It is applied to **every leg** of the exposure, including a guarantee-substituted leg
  (a 0% sovereign-guaranteed leg rises to the override weight) and a real-estate-secured
  leg. That is broader than Art. 120(4) / 122(4) / 129(4A), which lift only the weight
  "determined by the external credit assessment" of the obligor. It can only raise RWA;
  a leg-scoped override is an open follow-up.
- Under the output floor the SA risk-weight pipeline also runs over IRB and slotting rows
  to compute their SA-equivalent weight. A populated override there raises that
  SA-equivalent (and so S-TREA) only; it never changes the reported IRB weight, and the
  audit flag below is carried for SA-branch rows only. This is deliberate: Art. 92(3A)(b)(ii)
  computes S-TREA "as if permission to use [the IRB Approach] has not been granted", so the
  SA-equivalent is the SA weight in full, Art. 122(4) included. The override is therefore
  **not** scoped to SA-branch rows the way the SA004 census is; scoping it so would lower
  S-TREA. Pinned end to end by `TestDueDiligenceOverrideOutputFloor` in
  `tests/acceptance/test_p1_368_due_diligence_override.py`.

**Sequencing in the SA calculator:**

1. Standard CQS/class-based risk weight determination (Art. 112–134).
2. CRM substitution — FCSM, life insurance, guarantee (Art. 197–236).
3. Currency-mismatch multiplier — 1.5×, 150% cap (Art. 123B).
4. **Due diligence override (Art. 120(4) / 122(4) / 129(4A) uplift)** — `max(calculated, override)` applied here.
5. RWA calculation — `RWA = EAD × RW_final`.

**Validation (SA004):**

- Under Basel 3.1 the calculator counts, once per run, the rows that are inside the scope of
  Art. 110A and carry `due_diligence_performed = False`, and emits **one** data-quality
  warning `SA004` (`ERROR_DUE_DILIGENCE_NOT_PERFORMED`, severity `WARNING`,
  `regulatory_reference="PRA PS1/26 Art. 110A"`) carrying the count in `actual_value`
  (`"False on N exposure row(s)"`). A book whose in-scope rows all attest raises nothing.
- In scope means: an SA-branch row (Art. 110A(1) — IRB and slotting rows are not counted),
  outside the Art. 110A(5) exemptions (the CGCB, RGLA and PSE classes; MDBs whose
  `entity_type` is `mdb_named`; the international-organisation class), with a non-null
  attestation. Facility-undrawn, SA-CCR and SFT rows and `equity_exposures` holdings have
  no attestation field and are not counted.
- A loans or contingents feed that omits `due_diligence_performed` is read as `False` on
  every row (the loader default), so every in-scope row is counted.
- The calculation continues — the warning does not block execution.
- Under CRR, no warning is emitted (no CRR equivalent to Art. 110A).

**Audit:**

- Under Basel 3.1 the output column `due_diligence_override_applied` (Boolean) flags SA
  exposures whose RW was raised by the override (`False` where it was not, including on
  equity-class rows from the loan or contingent tables; null on IRB and slotting rows and
  on `equity_exposures` holdings; absent under CRR). Use this to reconcile against internal DD
  records and to populate SA RW-uplift disclosures.

!!! warning "Firm responsibility — not an engine determination"
    The calculator does not attempt to determine whether DD is *adequate* under Art. 110A(2)–(4). It only:
    (1) warns when in-scope exposures are not attested, and (2) applies any firm-supplied uplifted risk weight as a floor. The firm remains responsible for the policies, processes, and annual review obligations under Art. 110A(4)(b)/(c). Values supplied via `due_diligence_override_rw` should be traceable to the firm's DD process documentation.

### CRR comparison

CRR has no Art. 110A equivalent. SA firms under CRR rely on generic risk-management obligations in Art. 79 CRD IV (not a CRR provision) and the IRB-specific Art. 186 requirements. There is no SA-specific DD gate. The calculator therefore does not apply the SA004 warning under CRR, and the `due_diligence_override_rw` column is ignored on the CRR path.

---

## Sovereign Risk Weights (Art. 114)

Largely unchanged from CRR. The key Basel 3.1 clarification is the treatment of unrated sovereigns.

**Table 1 — Sovereign Risk Weights (Art. 114)**

| CQS | Risk Weight |
|-----|-------------|
| CQS 1 | 0% |
| CQS 2 | 20% |
| CQS 3 | 50% |
| CQS 4 | 100% |
| CQS 5 | 100% |
| CQS 6 | 150% |
| Unrated | 100% |

!!! note "No OECD Bifurcation"
    PRA PS1/26 Art. 114(1) assigns a flat **100%** to unrated sovereigns. There is no OECD
    bifurcation (0% OECD / 100% non-OECD) — that was a Basel I/II legacy not carried forward
    into CRR or Basel 3.1. Domestic currency exemption (Art. 114(4)) is a separate provision
    allowing 0% for GBP-denominated UK government exposures.

---

## PSE and RGLA Risk Weights (Art. 115–116)

Article 116(3) applies to both an eligible UK PSE guarantee and the equivalent direct exposure. The original maturity of the protected claim determines whether the three-month rule applies. The calculator uses the protected claim’s supplied original tenor or, when it is absent, compares maturity with the inception date plus three calendar months. Article 116(3) states that “For exposures to UK public sector entities with an original maturity of three months or less, the risk weight shall be 20%.” Substitution applies the provider’s direct weight under Article 235(1)(a). [PRA instrument, page 38](https://www.bankofengland.co.uk/-/media/boe/files/prudential-regulation/policy-statement/2026/january/ps126app1.pdf#page=38)

PSE (Public Sector Entities) and RGLA (Regional Governments and Local Authorities)
risk weights are largely unchanged from CRR. The key Basel 3.1 clarification concerns
non-UK unrated exposures.

!!! warning "Non-UK Unrated PSE/RGLA — Sovereign-Derived, Not Flat 100%"
    Unrated non-UK PSE and RGLA exposures should use **sovereign CQS-derived weights**
    (Art. 115(1)(a) Table 1A for RGLA, Art. 116(1) Table 2 for PSE), not a flat 100%.
    The sovereign CQS maps to the following risk weights:

    **RGLA sovereign-derived (Art. 115(1)(a), Table 1A):**

    | Sovereign CQS | RGLA Risk Weight |
    |---------------|-----------------|
    | CQS 1 | 20% |
    | CQS 2 | 50% |
    | CQS 3 | 100% |
    | CQS 4 | 100% |
    | CQS 5 | 100% |
    | CQS 6 | 150% |
    | Unrated sovereign | 100% |

    **PSE sovereign-derived (Art. 116(1), Table 2):**

    | Sovereign CQS | PSE Risk Weight |
    |---------------|----------------|
    | CQS 1 | 20% |
    | CQS 2 | 50% |
    | CQS 3 | 100% |
    | CQS 4 | 100% |
    | CQS 5 | 100% |
    | CQS 6 | 150% |
    | Unrated sovereign | 100% |

    UK PSEs and RGLAs are entitled to preferential treatment per Art. 115(5) /
    Art. 116(3) (20% for sterling-denominated short-term). See the CRR spec for
    full table details: [CRR SA Risk Weights — RGLA/PSE](../crr/sa-risk-weights.md).

!!! warning "Code Issue — P1.112"
    The calculator currently defaults non-UK unrated PSE/RGLA to a flat **100%**
    instead of performing the sovereign CQS lookup. This overstates capital for
    non-UK PSE/RGLA backed by well-rated (CQS 1–2) sovereigns (e.g., Germany: 20%
    vs incorrectly assigned 100%). See P1.112 in IMPLEMENTATION_PLAN.md.

### Art. 116(4) — Competent-Authority Equivalence Not Retained

PRA PS1/26 Art. 116(4) is marked `[Note: Provision left blank]` (ps126app1.pdf p.38), and the PS1/26 rule is stated to correspond only to CRR Art. 116(1)–(3). The CRR Art. 116(4) route — permitting, in **exceptional circumstances**, a PSE exposure to be treated as an exposure to the central government, regional government or local authority where an **appropriate guarantee** exists and the competent authorities determine there is no difference in risk — has **no Basel 3.1 successor**.

From 1 January 2027, any guarantee-based RGLA/sovereign substitution for a PSE must be routed through the general CRM guarantee substitution regime (PS1/26 Art. 235, Chapter 4) rather than through an Art. 116-specific carve-out. See the [CRR PSE spec — Sub-treatment 3](../crr/sa-risk-weights.md#sub-treatment-3-competent-authority-equivalence-art-1164) for the CRR-side text.

### Art. 116(5) — Third-Country PSE Equivalence Preserved by Cross-Reference

PRA PS1/26 Art. 116(5) itself is marked `[Note: Provision not in PRA Rulebook]`, but PS1/26 Art. 116(3A) explicitly cross-refers to "Article 116(5) of CRR" to redirect the "UK public sector entities" references in paragraphs 1 and 2 to third-country PSEs when CRR Art. 116(5) applies. The Art. 112 class-mapping table (ps126app1.pdf p.34) likewise lists "Article 116 or Article 116(5) of CRR" as the basis for PSE class assignment. The CRR Art. 116(5) third-country equivalence gate (Treasury equivalence determination; otherwise flat 100%) therefore remains operative under Basel 3.1.

### Art. 116(3A) — Third-Country PSE Sovereign-Derived Floor Mechanism

PS1/26 Art. 116(3A) (ps126app1.pdf p. 38) is the redirection clause that activates third-country PSE treatment when CRR Art. 116(5) equivalence is met:

!!! quote "PS1/26 Art. 116(3A) verbatim (ps126app1.pdf p. 38)"
    "For the purpose of Article 116(5) of CRR, the references in paragraphs 1 and 2 to:

    (a) the central government of the UK means the central government of the jurisdiction in which the third country public sector entity is based; and

    (b) UK public sector entities means third country public sector entities."

The mechanism therefore operates as a two-stage redirection rather than a single explicit "floor of 20%":

1. **Equivalence gate (CRR Art. 116(5))** — the Treasury must have determined the third-country jurisdiction's supervisory and regulatory arrangements to be at least equivalent to those of the UK. If not, the exposure is risk-weighted at a flat **100%** and the redirection in Art. 116(3A) is never reached.
2. **Sovereign-derived lookup (PS1/26 Art. 116(1)/(2) as redirected)** — once the equivalence gate is passed, the PSE is risk-weighted via Table 2 (unrated PSE, indexed on the third-country sovereign's CQS) or Table 2A (ECAI-rated PSE).

#### How the 20% floor arises when the sovereign RW is 0%

Sovereigns at the strongest credit-quality step receive a 0% risk weight under PS1/26 Art. 114 Table 1, but the same CQS 1 row in PSE Table 2 is **20%** — Table 2 is bounded below at 20%, not 0%:

| Third-country sovereign CQS (Art. 114 Table 1) | Sovereign RW (Art. 114) | PSE RW via Art. 116(3A) -> Table 2 |
|---|---|---|
| 1 | **0%** | **20%** |
| 2 | 20% | 50% |
| 3 | 50% | 100% |
| 4 | 100% | 100% |
| 5 | 100% | 100% |
| 6 | 150% | 150% |
| Unrated | 100% | 100% |

The trigger for the 20% PSE risk weight is therefore **"sovereign RW = 0%" (i.e. sovereign CQS 1)**, not a generic 20% floor: a third-country PSE whose sovereign would receive 0% under Art. 114 still attracts a 20% risk weight via the Table 2 lookup. This 20% floor matches the Art. 121(3) institution-grade-A short-term Table 5A entry (20% for SCRA Grade A institutions with original maturity <= 3 months) — i.e. once the sovereign linkage delivers the strongest credit-quality outcome, the PSE is treated no more favourably than an equivalent short-term Grade A institution exposure.

!!! note "Why the floor matters"
    The floor prevents a third-country PSE — even one whose sovereign attracts a 0% risk weight under Art. 114 — from inheriting the sovereign 0%. Without this floor, third-country PSEs in CQS 1 jurisdictions would be capital-free, materially undercutting the institution-grade-A Art. 121(3) 20% benchmark.

!!! info "Framework delta vs CRR"
    CRR Art. 116(5) (crr.pdf p. 115) already permitted third-country PSE treatment under paragraph 1 or 2 where competent-authority equivalence applied, with the same Table 2 sovereign-CQS structure (CQS 1 -> 20%). PS1/26 Art. 116(3A) is therefore a **clarification of the redirection mechanism** rather than a new floor: the 20%-when-sovereign-RW-is-0% outcome is structurally identical, but PS1/26 makes the cross-reference explicit by spelling out the substitution of "central government of the UK" -> "central government of the third country" and "UK public sector entities" -> "third country public sector entities". The CRR-side text is documented in the [CRR PSE spec — Sub-treatment 4](../crr/sa-risk-weights.md#sub-treatment-4-third-country-pse-equivalence-art-1165); do not edit it without re-reading CRR Art. 116(5) verbatim.

!!! info "Art. 116(5) implemented — direct and guarantor paths; Art. 116(4) not"
    The CRR Art. 116(5) / PS1/26 Art. 116(3A) third-country equivalence gate is implemented, regime-invariant, on both paths that weight a PSE: a **direct** exposure (`engine/sa/risk_weights.py`, P1.252) and a PSE **guarantor** (`engine/sa/guarantor_rw.py::build_guarantor_rw_expr`, P1.298), because PS1/26 Art. 235(1)(a) prices the covered part at "the risk weight of a comparable direct exposure to the protection provider". Each reads the PSE's own `country_code` / `is_equivalent_jurisdiction`: a non-GB (or no-country) PSE whose flag is not `True` takes the flat 100% whatever its rating. A null flag raises the **SA011** warning. See the [CRR PSE spec — Sub-treatment 4](../crr/sa-risk-weights.md#sub-treatment-4-third-country-pse-equivalence-art-1165) for the predicates, the guarantor table and the null semantics.

    The CRR Art. 116(4) guarantee-backed equivalence is not implemented, and has no PS1/26 successor (Art. 116(4) is `[Note: Provision left blank]`).

---

## MDB Exposures (Art. 117)

### Named MDBs at 0% (Art. 117(2))

The 16 named MDBs receiving a **0% risk weight** are unchanged from CRR — see
[CRR SA Risk Weights — Named MDBs](../crr/sa-risk-weights.md#named-mdbs-at-0-art-1172)
for the full list.

### Rated Non-Named MDBs — Table 2B (Art. 117(1)(a))

PRA PS1/26 Art. 117(1) replaces the CRR "treated as institution" approach with a **dedicated
MDB risk weight table (Table 2B)**. Non-named MDBs with an ECAI rating use Table 2B:

| CQS | Risk Weight |
|-----|-------------|
| 1   | 20%         |
| 2   | 30%         |
| 3   | 50%         |
| 4   | 100%        |
| 5   | 100%        |
| 6   | 150%        |

### Unrated Non-Named MDBs (Art. 117(1)(b))

Unrated non-named MDBs receive a risk weight of **50%**.

### Key Change from CRR

| Aspect | CRR (Art. 117(1)) | Basel 3.1 (Art. 117(1)) |
|--------|-------------------|------------------------|
| Treatment | "Same as institutions" (use Art. 120/121 tables) | Dedicated Table 2B |
| CQS 2 | 50% (institution Table 3) | **30%** (Table 2B) |
| Unrated | Institution-dependent (Art. 121 sovereign-derived) | **50%** (fixed) |
| Short-term preferential | Excluded (Art. 117(1)) | N/A (Table 2B is CQS-only) |

!!! info "Four Named Non-0% MDBs"
    Art. 117(1) names four MDBs that use Table 2B (not on the 0% list): Inter-American
    Investment Corporation, Black Sea Trade and Development Bank, Central American Bank
    for Economic Integration, and CAF — Development Bank of Latin America.

---

## Institution Risk Weights — ECRA (Art. 120)

The External Credit Risk Assessment (ECRA) approach uses the institution's own ECAI rating.

**Table 3 — Institution ECRA Risk Weights (Art. 120(1))**

| CQS | Risk Weight | Change from CRR |
|-----|-------------|-----------------|
| CQS 1 | 20% | Unchanged |
| CQS 2 | **30%** | CRR = 50% |
| CQS 3 | 50% | Unchanged |
| CQS 4 | 100% | Unchanged |
| CQS 5 | 100% | Unchanged |
| CQS 6 | 150% | Unchanged |

!!! warning "CQS 2 Change from CRR"
    The CRR CQS 2 rate for institutions is **50%** (Art. 120 Table 3, confirmed from UK onshored
    CRR PDF p.119). Basel 3.1 reduces this to **30%** (PRA PS1/26 Art. 120 Table 3, p.40).
    This 20pp reduction for well-rated (A-range) institutions is a deliberate Basel 3.1 change,
    not a pre-existing UK CRR deviation. See D3.17 for the code bug where CRR uses 30%.

!!! warning "Art. 119(2)/(3) National-Currency Short-Term Preferential — Removed under Basel 3.1"
    PS1/26 Appendix 1 p. 40 marks Art. 119(2), (3), and (4) as
    `[Note: Provision left blank]`. The CRR national-currency short-term preferential path
    — under which an institution exposure of residual maturity ≤ 3 months denominated and
    funded in the borrower's national currency was assigned a risk weight "one category
    less favourable than the preferential risk weight" from Art. 114(4)–(7), floored at
    20% by Art. 119(3) — is **not retained** in Basel 3.1.

    **Consequence.** All short-term institution exposures under Basel 3.1 route through
    **Art. 120(2) Table 4** (rated ECRA: CQS 1–3 = 20%, CQS 4–5 = 50%, CQS 6 = 150%) or
    **Art. 121(3)** (unrated SCRA: 20% for original maturity ≤ 3 months). There is no
    parallel sovereign-derived national-currency channel for institution exposures. See
    [CRR SA Risk Weights — National-Currency Short-Term Preferential (Art. 119(2), 119(3))](../crr/sa-risk-weights.md#national-currency-short-term-preferential-treatment-crr-art-1192-1193)
    for the removed mechanics.

    **Impact.** Neutral for UK-domestic sterling-funded cases (Art. 120(2) Table 4 20%
    and Art. 121(3) 20% already match the Art. 119(3) 20% floor). Tighter for
    cross-border short-term exposures to institutions incorporated in jurisdictions
    with preferential sovereign treatment under Art. 114(6)/(7), which can no longer
    use the national-currency override and must instead take the Art. 120/121 grade.

### ECRA Short-Term (Art. 120(2), Table 4)

For exposures with an original maturity ≤ 3 months:

| CQS | Short-Term RW |
|-----|--------------|
| CQS 1 | 20% |
| CQS 2 | 20% |
| CQS 3 | 20% |
| CQS 4 | 50% |
| CQS 5 | 50% |
| CQS 6 | 150% |

Art. 120(2) keys on **original** maturity (not residual), mirroring CRR Art. 119(2).
The opening clause "Subject to paragraph 3" cross-refers to the Art. 120(3) interaction
rules below — when a specific short-term ECAI assessment exists, Table 4A (Art. 120(2B))
may override Table 4 for that exposure.

### ECRA Short-Term Trade Finance Exception (Art. 120(2A), Table 4)

Basel 3.1 extends the Table 4 short-term preferential window from 3 months to **6 months**
for rated institution exposures whose tenor is driven by the underlying flow of goods,
mirroring the SCRA carve-out at [Art. 121(4)](#scra-short-term-trade-finance-exception-art-1214).
The exception preserves the BCBS CRE20.20 capital treatment of cross-border documentary
credits and similar short-dated trade instruments that would otherwise miss the 3-month
window and fall back to the Table 3 long-term weights.

!!! quote "Art. 120(2A) — verbatim (PRA PS1/26 p. 40)"
    "Subject to paragraph 3, exposures to institutions for which a credit assessment by a
    nominated ECAI is available where the **original maturity of the exposure was six
    months or less and the exposure arose from the movement of goods** shall be assigned
    a risk weight in accordance with the credit quality step in Table 4 which corresponds
    to the relevant credit assessment of the ECAI as mapped in Commission Implementing
    Regulation (EU) 2016/1799 of 7 October 2016."

**Trigger.** Both limbs must be satisfied:

- **(a)** The exposure is to an institution with a long-term ECAI credit assessment
    (the ECRA path — unrated institutions use SCRA under Art. 121 and pick up the
    analogous Art. 121(4) exception).
- **(b)** The exposure has **original maturity ≤ 6 months** *and* **arose from the
    movement of goods**. Both sub-conditions must hold — a 6-month working-capital
    facility unrelated to goods movement does not qualify; it reverts to Table 3.

**Effect.** Table 4 weights apply (CQS 1–3 = 20%, CQS 4–5 = 50%, CQS 6 = 150%), even
though the exposure's tenor exceeds the general Art. 120(2) ≤ 3 months threshold. For a
rated CQS 4 trade-goods exposure with 5-month original maturity, Table 4 gives 50% vs
Table 3's 100% — a 50pp (halving) capital saving for genuine trade finance.

**Worked example.** A 5-month USD-denominated documentary credit financing cross-border
shipment of goods from a CQS 3-rated foreign bank to a UK buyer:

- Rated institution on the ECRA path → Art. 120 applies.
- Original maturity 5 months > 3 months → Art. 120(2) (Table 4) would not apply directly.
- Original maturity ≤ 6 months **and** arose from the movement of goods → Art. 120(2A)
    extends Table 4 eligibility.
- CQS 3 Table 4 weight = **20%** (vs Table 3 CQS 3 = 50%).
- 30pp RW reduction preserved relative to a non-trade-finance 5-month exposure.

!!! info "Distinction from Art. 121(4) SCRA trade-finance exception"
    Art. 120(2A) (ECRA) and [Art. 121(4)](#scra-short-term-trade-finance-exception-art-1214)
    (SCRA) are the **rated** and **unrated** counterparts of the same 6-month trade-goods
    carve-out. Both use a 6-month original-maturity threshold and the same "arose from
    the movement of goods" scope test; they differ only in the underlying risk-weight
    table (Table 4 CQS bands for Art. 120(2A) versus Table 5A SCRA grades for Art. 121(4)).

    | Feature | Art. 120(2A) — ECRA | Art. 121(4) — SCRA |
    |---------|---------------------|--------------------|
    | Counterparty | Rated institution | Unrated institution |
    | Source table | Table 4 (short-term ECRA) | Table 5A (short-term SCRA) |
    | Max tenor | Original maturity ≤ 6m | Original maturity ≤ 6m |
    | Scope test | Arose from movement of goods | Arose from movement of goods |
    | Replaces | Art. 120(2) ≤ 3m window | Art. 121(3) ≤ 3m window |

!!! note "Interaction with Art. 120(2B) Table 4A"
    The opening "Subject to paragraph 3" in Art. 120(2A) means the Art. 120(3) interaction
    rules between Table 4 and Table 4A apply just as they do for the Art. 120(2) 3-month
    window. Where the institution also has a specific short-term ECAI assessment:

    - **(a)** No short-term ECAI → Art. 120(2A) applies as described above.
    - **(b)** Short-term ECAI yields a more favourable or identical RW → Table 4A (short-term
        ECAI) applies for that specific exposure; other trade-goods short-term exposures
        to the same obligor keep Table 4 under Art. 120(2A).
    - **(c)** Short-term ECAI yields a less favourable RW → the general preferential
        treatment of (2)/(2A) is withdrawn; all unrated short-term claims against that
        obligor take the specific short-term assessment's RW.

    Art. 120(2A) does **not** short-circuit the due-diligence step-up at
    [Art. 120(4)](#rated-institution-due-diligence-cqs-step-up-art-1204). A firm whose DD
    reveals higher risk than the CQS implies must still step up within the same short-term
    table — a Table 4 CQS 3 (20%) trade-finance exposure stepped up one CQS moves to the
    CQS 4 band (50%) within Table 4.

!!! warning "CRR has no direct analogue"
    CRR Art. 120(2) provides only a single short-term preferential window keyed to
    **residual** maturity ≤ 3 months (no original-maturity variant, no 6-month trade-goods
    extension). A 5-month trade-goods exposure to a rated CRR institution reverts to the
    Table 3 long-term weight regardless of its trade-finance character. Basel 3.1
    Art. 120(2A) closes this gap by aligning the UK framework with BCBS CRE20.20.

**Implementation.** The SA calculator routes Art. 120(2A) through the same ECRA
short-term branch as Art. 120(2), gated on the `is_short_term_trade_lc` input field
(already used by the Art. 121(4)/121(6) SCRA branches). When
`is_short_term_trade_lc = True` *and* `original_maturity_years ≤ 0.5`, a rated
institution exposure receives Table 4 weights even if the standard ≤ 0.25 window has
been missed. The logic sits in the B31 ECRA maturity branch in
`src/rwa_calc/engine/sa/risk_weights.py`:

```python
# ECRA short-term rated institutions — Art. 120(2) Table 4 extended by Art. 120(2A).
chain.when(
    is_institution
    & is_rated
    & (
        (original_mty <= 0.25)                                        # Art. 120(2) — ≤ 3m
        | (pl.col("is_short_term_trade_lc").fill_null(False)          # Art. 120(2A) — ≤ 6m
           & (original_mty <= 0.5))                                   #   trade-goods gate
    )
)
```

Required input fields:

| Field | Type | Purpose |
|-------|------|---------|
| `is_short_term_trade_lc` | Bool | Flags self-liquidating trade arising from movement of goods |
| `original_maturity_years` | Float | Original (not residual) maturity in years |
| `cqs` | Int | ECAI credit quality step for Table 3/4 lookup |

!!! warning "Firm responsibility — upstream classification"
    The calculator relies on the firm's upstream classification of
    `is_short_term_trade_lc = True` for genuine self-liquidating trade finance arising
    from goods movement. The engine does not re-verify trade-finance eligibility; mis-flagged
    non-trade short-term exposures will incorrectly pick up Table 4 weights. Evidence of
    eligibility (underlying invoice, shipping documents, trade-finance classification) should
    be retained by the firm in line with Art. 110A(4)(d) per-exposure documentation.

### ECRA Short-Term ECAI (Art. 120(2B), Table 4A)

New in Basel 3.1 — for exposures with a specific short-term ECAI assessment:

| Short-Term CQS | Risk Weight |
|----------------|-------------|
| CQS 1 | 20% |
| CQS 2 | 50% |
| CQS 3 | 100% |
| CQS 4 | 150% |
| CQS 5 | 150% |

!!! info "Table 4A wiring"
    Short-term ECAI assessments are issue-specific (attached to a particular
    exposure rather than the counterparty as a whole). The producer signals
    them on the **ratings table** by setting `is_short_term=True` together with
    `scope_type` (`facility` / `loan` / `contingent`) and `scope_id` (the
    matching identifier). The HierarchyResolver overrides the counterparty
    long-term CQS for the targeted exposure and routes the SA engine to
    Table 4A. See `RATINGS_SCHEMA` in `src/rwa_calc/data/schemas.py`.

    Before overriding, the resolver applies the Art. 140(1) obligor-class gate:
    the assessment is used only where the obligor's `entity_type` maps to the
    `institution` or `corporate` SA class; otherwise it is ignored and a DQ009
    warning is raised. The map is the run's resolved rulepack
    `entity_type_to_sa_class` — the gate reads the same map the classifier
    reads — so a pack overlay passed to
    `PipelineOrchestrator.run_with_data(rulepack=...)` reaches both. The CRM
    stage derives `guarantor_exposure_class` from the same pack map (P1.370).

### Rated Institution Due Diligence CQS Step-Up (Art. 120(4))

Basel 3.1 introduces a class-specific CQS step-up rule for **rated** institution exposures
that sits alongside the [framework-wide Art. 110A due diligence obligation](#due-diligence-obligation-art-110a)
discussed earlier in this specification. The rule is textually parallel to
[Art. 122(4) for rated corporates](#rated-corporate-due-diligence-cqs-step-up-art-1224)
and [Art. 129(4A) for covered bonds](#covered-bond-due-diligence-cqs-step-up-art-1294a).

!!! quote "Art. 120(4) — verbatim (PRA PS1/26 p. 41)"
    "An institution shall conduct due diligence to ensure that the external credit
    assessments appropriately and prudently reflect the risk of the exposure to which
    the institution is exposed. If the due diligence analysis reflects higher risk
    characteristics than that implied by the credit quality step of the exposure, the
    institution shall assign a risk weight associated with a credit quality step that
    is at least one step higher than the risk weight determined by the external credit
    assessment."

**Trigger.** Applies whenever a rated institution exposure uses Art. 120(1) Table 3 (or
the short-term Art. 120(2B) Table 4A once implemented — see
[ECRA Short-Term ECAI (Art. 120(2B), Table 4A)](#ecra-short-term-ecai-art-1202b-table-4a))
for its risk weight and the firm's internal due diligence reveals risk characteristics
higher than the ECAI-implied credit quality step.

**Effect.** The firm must assign the risk weight of the **next CQS step higher**. Worked
examples against Table 3:

| ECAI CQS | ECAI RW | Step-up CQS | Step-up RW | Uplift |
|----------|---------|-------------|------------|--------|
| CQS 1 | 20% | CQS 2 | 30% | +10 pp |
| CQS 2 | 30% | CQS 3 | 50% | +20 pp |
| CQS 3 | 50% | CQS 4 | 100% | +50 pp |
| CQS 4 | 100% | CQS 5 | 100% | 0 (already at CQS-4/5 plateau) |
| CQS 5 | 100% | CQS 6 | 150% | +50 pp |
| CQS 6 | 150% | — | 150% | 0 (already at cap) |

Art. 120(4) is **not** a discretionary floor — it is a mandatory override where the DD
finding is triggered. The CQS 4 → CQS 5 row yields no uplift because Table 3 assigns
both bands the same 100% weight; the mandatory step-up still applies in name but the
resulting RW is unchanged until CQS 6 (150%) is reached.

!!! note "Short-term applicability"
    When the starting weight is drawn from Art. 120(2) Table 4 (general short-term
    preferential) or Art. 120(2B) Table 4A (short-term ECAI assessment), the one-step
    uplift is applied within the same table rather than reverting to long-term Table 3
    weights. For example, a Table 4 CQS 2 exposure (20%) stepped up under Art. 120(4)
    moves to the Table 4 CQS 3 band (still 20%) and then, if DD points further, to the
    CQS 4 band (50%). The step-up operates on the credit quality step itself, not on
    the maturity overlay.

**Distinction from Art. 110A.** Art. 120(4) is a narrower, rated-exposure-only rule with
a minimum one-step uplift (at least one step, not exactly one);
[Art. 110A](#due-diligence-obligation-art-110a) applies to every non-exempt SA exposure
(rated or unrated) and sets no risk-weight mechanic of its own. The two rules can
interact: a firm's DD finding may be satisfied by a one-step CQS uplift under Art. 120(4)
or by a larger uplift, both channelled through the `due_diligence_override_rw` path.
Where both would apply, the final RW is `max(RW_Art_120_4, RW_Art_110A_override, RW_ECAI)`.

**Distinction from SCRA (Art. 121).** Art. 120(4) applies to **rated** institutions only.
Unrated institution exposures are routed to the SCRA grade table at
[Institution Risk Weights — SCRA (Art. 121)](#institution-risk-weights-scra-art-121)
and do not use the ECAI-based step-up at all. A rated institution whose DD reveals
higher-than-implied risk is stepped up one CQS band under Art. 120(4); it is **not**
reclassified into SCRA.

**Parallel provisions.** Art. 120(4) is textually near-identical to two other
class-specific step-up rules in PS1/26:

| Provision | Obligor class | RW reference |
|-----------|---------------|--------------|
| **Art. 120(4)** | **Rated institutions** | **Art. 120(1) Table 3** |
| Art. 122(4) | Rated corporates | Art. 122(1) Table 6 |
| Art. 129(4A) | Covered bonds | Art. 129(4) Table 7 / Art. 129(5) unrated derivation |

All three share the same trigger ("DD reveals higher risk than implied by the CQS") and
the same consequence ("at least one CQS step higher"). CRR has no equivalent provision
for any of the three classes — the rules are Basel 3.1-only. For rated institutions
specifically, the CRR ECAI-based approach in Art. 120 Table 3 is applied without any
direct DD step-up mechanism; firms relied solely on Art. 79 CRD (sound credit-granting)
and ICAAP-level overlays.

**Implementation status.** The calculator does not yet implement a dedicated Art. 120(4)
branch. Firms currently carry Art. 120(4) findings through the Art. 110A pathway: set
`due_diligence_override_rw` on the loan or contingent to the next-CQS-band weight drawn from
Table 3 (or Table 4 / Table 4A for short-term exposures), and the SA calculator will
apply it as a directional floor (see
[Implementation](#implementation) earlier in this specification). This is functionally
equivalent and captured in the output via the `due_diligence_override_applied` audit
column.

!!! warning "Firm responsibility — not an engine determination"
    The engine does not evaluate whether a DD finding is material enough to trigger
    Art. 120(4). The firm determines when the step-up applies; the calculator only
    applies the resulting RW as a floor. Evidence that the step-up has been considered
    should be traceable to the firm's DD process documentation.

---

## Institution Risk Weights — SCRA (Art. 121)

The Standardised Credit Risk Assessment (SCRA) approach applies when ECAI ratings are not available.
This replaces the CRR sovereign-derived approach (CRR Art. 121, Table 5).

| Grade | Risk Weight | Short-Term (≤3m) | Criteria |
|-------|-------------|------------------|----------|
| Grade A enhanced | **30%** | 20% | CET1 ≥ 14%, leverage ratio ≥ 5% (Art. 121(5)) |
| Grade A | **40%** | 20% | Adequate capacity to meet financial commitments robust to the cycle; meets published minimum requirements **and buffers** (Art. 121(1)(a)) |
| Grade B | **75%** | 50% | Substantial credit risk but meets published minimum requirements (**excluding buffers**) (Art. 121(1)(b)) |
| Grade C | **150%** | 150% | Material default risk; does not meet Grade B requirements, or adverse audit / going-concern opinion in last 12 months (Art. 121(1)(c)) |

!!! info "Grade A vs Grade A Enhanced"
    Grade A enhanced (30%, Art. 121(5)) requires **quantitative** thresholds: CET1 ≥ 14% and
    leverage ratio ≥ 5%. Grade A (40%) requires only **qualitative** compliance: the institution
    meets all minimum requirements and capital buffers. This distinction is new in Basel 3.1
    (CRE20.19).

### SCRA Disclosure Barring Rules (Art. 121(1)(a), (1)(b))

Art. 121(1) ties each SCRA grade to the **public disclosure** of the institution's
minimum financial regulatory requirements. The disclosure tests are asymmetric between
Grade A and Grade B and form a two-step barring ladder rather than a single
"undisclosed → Grade C" rule. A single piece of missing disclosure can bar Grade A
without forcing Grade C, producing a Grade B outcome that the simpler "undisclosed →
Grade C" characterisation would miss.

| Disclosure state                                                         | Consequence                                                  | Article        |
|--------------------------------------------------------------------------|--------------------------------------------------------------|----------------|
| Minimum requirements **and** buffers publicly disclosed                  | Grade A available (subject to qualitative adequacy in (1)(a)) | Art. 121(1)(a) |
| Minimum requirements disclosed; **buffers not disclosed**                | **May not be classified as Grade A** → Grade B at best       | Art. 121(1)(a) |
| Minimum requirements **not disclosed**                                   | **Shall be classified as Grade C**                           | Art. 121(1)(b) |

!!! quote "Art. 121(1)(a) — Grade A disclosure barring (ps126app1.pdf p. 42)"
    If such minimum financial regulatory requirements **and buffers** (other than
    institution-specific minimum requirements or buffers) are not publicly disclosed
    or otherwise made available by the counterparty institution, the counterparty
    institution **may not be classified as Grade A**.

!!! quote "Art. 121(1)(b) — Grade C forced classification (ps126app1.pdf p. 42)"
    If such minimum financial regulatory requirements are not publicly disclosed or
    otherwise made available by the counterparty institution, the counterparty
    institution **shall be classified as Grade C**.

**Institution-specific carve-out.** Both tests exclude "institution-specific"
minimum requirements or buffers imposed through **supervisory actions and not made
public** — a confidential Pillar 2A add-on kept private by the home supervisor does
not itself trigger either barring rule. The disclosure test applies only to the
**publicly applicable** prudential framework. For CRR firms, Art. 121(1A) defines
that baseline as the Required Level of Own Funds (CRR Part Art. 92), the additional
own funds required by regulation 34(1) of the Capital Requirements Regulations, the
minimum leverage ratio requirement (Leverage Ratio — Capital Requirements and Buffers
Part 3.1), the combined buffer (Capital Buffers Part 1.1), the countercyclical
leverage ratio buffer, and the additional leverage ratio buffer.

**Third-country counterparties (Art. 121(1B)).** For counterparties outside the UK,
the disclosure test extends to any **local-equivalent or additional** regulatory
requirements and buffers, so long as they are published and required to be met by
CET1, Tier 1, or other own funds. A US G-SIB whose home supervisor requires a
jurisdiction-specific SCB is assessed on the disclosure of that SCB alongside the
baseline Basel minima. This is distinct from the Art. 119(3) third-country
equivalence gate that governs whether the institution treatment is available at all.

!!! warning "Near-final → final correction (PS9/24 → PS1/26)"
    The near-final rules drafted the (1)(a) barring rule as "shall not be classified
    as **Grade B or lower**" — a Grade B *floor*. Final PS1/26 inverted the direction
    to "may not be classified as **Grade A**" — a Grade A *ceiling*. The two
    formulations sound similar but produce opposite outcomes for an institution that
    discloses requirements but withholds buffers: near-final would have forced
    Grade A; final forces Grade B at best. Firms reconciling implementation against
    PS9/24 drafts must pick up this change.

**Implementation status.** The calculator consumes `scra_grade` as a pre-determined
input (`A` / `A_ENHANCED` / `B` / `C`). Both barring rules are therefore **firm-side
governance responsibilities** — the firm must evaluate disclosure (requirements
*and* buffers for Grade A; requirements alone for Grade B) before passing the grade
to the calculator. No dedicated input field flags the disclosure test outcome; no
audit column surfaces the (1)(a) ceiling or (1)(b) forced-to-C path.

### SCRA Short-Term Trade Finance Exception (Art. 121(4))

Self-liquidating trade-related exposures arising from the movement of goods with an
original maturity ≤ 6 months may receive the short-term risk weight applicable to
Table 5A (Grade A/A enhanced: 20%, Grade B: 50%, Grade C: 150%) even if the exposure
is not otherwise eligible for short-term preferential treatment. This exception ensures
trade finance exposures are not penalised by the full-term SCRA weights.

### SCRA Sovereign Floor for Foreign-Currency Exposures (Art. 121(6))

Notwithstanding Art. 121 paragraphs (2) to (5), the risk weight assigned to an unrated
institution exposure **may not be lower** than the risk weight applicable to the central
government of the jurisdiction where the institution is incorporated (per Art. 114(1)
and (2)) when **both** of the following conditions are met:

- **(a) Foreign currency.** The exposure is denominated in a currency other than the
    local currency of the institution's jurisdiction of incorporation. For exposures
    booked through a branch of the institution in a foreign jurisdiction, the test
    is against the local currency of the jurisdiction in which the branch operates.
- **(b) Not short-term self-liquidating trade.** The exposure is **not** a self-liquidating,
    trade-related contingent item arising from the movement of goods with an original
    maturity of less than one year.

When both conditions hold, the SCRA grade weight (Grade A: 40%, Grade A enhanced: 30%,
Grade B: 75%, Grade C: 150%) is overridden by `max(SCRA_grade_RW, sovereign_RW)`. The
floor binds whenever the institution's home sovereign carries a higher risk weight than
the SCRA grade derives — for example, an unrated Grade A institution (40%) of a
sovereign at CQS 4 (100%) is floored at 100%.

**Worked example.** A USD-denominated 2-year loan to an unrated Brazilian bank
(Brazil sovereign CQS 4 → 100%) classified as SCRA Grade A (40%):

- Condition (a): exposure currency USD ≠ Brazil's local currency BRL → **met**.
- Condition (b): not a trade-related contingent item, original maturity > 1 year → **met**.
- Floor applies: `RW = max(40%, 100%) = 100%`.

A 6-month USD-denominated documentary credit financing the movement of goods to the
same bank would fail condition (b) and retain the SCRA Grade A 40% weight (or the
Art. 121(4) Table 5A 20% weight if it qualifies for the trade-finance preferential
treatment).

!!! warning "Implementation status — condition (a) reads the converted currency (direction: mixed)"
    Art. 121(6)(a)(i) asks whether the exposure "is not in the local currency of
    the jurisdiction of incorporation of the debtor institution", which is a
    question about the exposure's denomination.
    `engine/sa/sovereign_floor.py::apply_sovereign_floor_for_institutions` answers
    it as `currency != cp_local_currency` whenever the institution states
    `local_currency`. When the run converts amounts, the converter
    (`engine/fx/converter.py`) has already rewritten `currency` to the reporting
    currency (`config.base_currency`, GBP by default) and kept the denomination in
    `original_currency`. So the test compares the reporting currency, not the
    denomination, with the institution's local currency, and it errs in **both
    directions**. Only the fallback branch, taken when `cp_local_currency` is null,
    reads the denomination (through `denomination_currency_expr`). Measured through
    `PipelineOrchestrator` under Basel 3.1 (2026-11-30, P5.22):

    - **Understated: the institution's local currency is the reporting currency.**
      Every foreign-currency exposure reads as domestic and escapes the floor. An
      unrated Grade A GB bank with `local_currency` GBP and a null `sovereign_cqs`,
      and a USD 1,000,000 loan converted at USD→GBP 0.8 (EAD 800,000): the engine
      gives 40%, reason `domestic_currency`, `rwa_final` 320,000. The rule binds the
      floor at the Art. 114(1) 100%, so RWA should be 800,000. With conversion off,
      the same loan takes 100%, reason `floor_bound`.
    - **Overstated: the institution's local currency is not the reporting
      currency.** Every exposure reads as foreign and is floored, including those
      in the local currency. An ARS loan to an unrated Grade A Argentine bank
      (sovereign CQS 6) takes 150% (`floor_bound`) once an ARS→GBP rate is
      supplied. Art. 121(6)(a)(i) leaves it at Grade A's 40%, which is what the
      engine gives with conversion off.

    `base_currency` is configurable (`contracts/config.py`). The understating side
    therefore reaches every unrated institution whose local currency is the firm's
    reporting currency, whatever that currency is. It moves RWA wherever that
    jurisdiction's Table 1 weight exceeds the institution's own. On the registered
    book below,
    turning conversion on moves `SVD-LN-INST-GB-USD` from `floor_not_binding` to
    `domestic_currency`. Its weight stays 40% only because the UK's step-1 Table 1
    weight (0%) is below Grade A's. Under CRR the floor does not exist (reason
    `regime_not_applicable`), so neither side reaches a CRR run. The fix is to read
    the denomination (`original_currency`, through `denomination_currency_expr`),
    as the Art. 114(4) branch already does. That fix raises RWA on the first side
    and lowers it on the second, so its direction is mixed. Open for the plan.

    The registered `sovereign-derived` reporting portfolio
    (`tests/fixtures/reporting_sovereign_derived_portfolio.py`) reaches each limb of
    the floor in the Basel 3.1 run. The floor binds at a CQS 6 sovereign (150%) and
    at an unrated one (the Art. 114(1) 100%), applies without binding at CQS 1, and
    abstains on two loans in the institution's own currency. The book runs with FX
    conversion off, so `currency` is the denomination and neither side of the
    defect reaches it. `tests/acceptance/reporting/test_of07_sovereign_derived.py`
    pins the weights, the limb and the OF 07.00 rows.

**On an unrated institution guarantor (P1.335).** PS1/26 Art. 235(1)(a) gives the
covered part of a guaranteed exposure "the risk weight of a comparable direct exposure
to the protection provider", and Art. 121(6) is part of that direct weight. So the
guarantor institution branch (`engine/sa/guarantor_sovereign.py::floor_unrated_institution_guarantor_rw_expr`,
compiled by both the SA and the IRB substitution paths and by the output-floor
SA-equivalent) applies the same floor to an unrated (SCRA-graded) institution
guarantor, reading the **guarantor's own** counterparty row: `sovereign_cqs` and
`local_currency`, joined as `guarantor_sovereign_cqs` / `guarantor_local_currency`.

- **(a)** tests the guarantee's currency (the currency of the exposure to the
  guarantor; the exposure's denomination where the guarantee states none) against the
  guarantor's `local_currency`, or, where that is not supplied, the UK / EU
  member-state domestic currency of its country. Where neither is known the floor does
  not fire, as on the direct path. Both currencies read here are denominations, never
  the converted reporting currency: `guarantee_currency` is taken from the guarantee's
  pre-conversion `original_currency` (`engine/crm/guarantees.py`), and the exposure's
  fallback goes through `denomination_currency_expr`. So the converted-currency defect
  in condition (a) on the direct path (warning above) does not reach the guarantor
  floor. Pinned through `PipelineOrchestrator` with FX conversion on
  (`TestCoverCurrencyUnderFXConversion` in
  `tests/acceptance/test_p1_335_guarantor_home_sovereign_pipeline.py`): a USD loan
  under a USD cover from an unrated Grade A GB bank (`local_currency` GBP, null
  `sovereign_cqs`) reads `currency` GBP after conversion, yet is floored at the
  Art. 114(1) 100%, on the SA path and on the IRB consumer's SA-weight fallback for
  an F-IRB obligor; the same leg in GBP stays at 40%. The same test holds the
  Art. 115(5) sterling test of a GB RGLA guarantor to the guarantee's currency (USD
  cover 100%, GBP cover 20%, both regimes).
- **(b)** carries the covered exposure's own trade-LC flag and original maturity, as
  the short-term branches already do. The exemption needs both: a trade-LC cover with
  an original maturity of **less than** one year. At one year or more, with an unknown
  original maturity, or for a short cover that is not a trade item, the floor applies.
- The value is Art. 114(2) Table 1 on the guarantor's sovereign CQS, and the
  Art. 114(1) 100% where that government is unrated — never the Table 5 / 1A / 2
  sovereign-derived tables: an SCRA Grade A guarantor (40%) of a CQS 3 sovereign is
  floored at **50%**, of a CQS 2 sovereign it stays at 40%.
- Art. 121(6) applies "Notwithstanding paragraphs 2 to 5", so it also floors the
  Art. 121(3) Table 5A short-term weight: a Grade A cover of original maturity of
  three months or less (20%) from a guarantor of a CQS 3 sovereign is floored at
  **50%** (SA path; the IRB path carries no short-term flag).

A rated (ECRA) guarantor is outside the floor, and CRR has no Art. 121(6) (the
regime decision is the cited `sa_unrated_institution_sovereign_floor_applies`
Feature).

!!! info "Distinct from Art. 121(4) Trade Finance Exception"
    Art. 121(4) and Art. 121(6) both reference trade finance, but they operate
    independently:

    - **Art. 121(4)** is a *preferential* RW for self-liquidating trade ≤ **6 months**
        (Table 5A weights, e.g. Grade A: 20%).
    - **Art. 121(6)** is a *floor* for foreign-currency exposures, with a *carve-out*
        for self-liquidating trade < **1 year**. The carve-out disapplies the floor;
        it does not assign a preferential weight.

    A 9-month foreign-currency self-liquidating trade exposure is below the (6) floor
    (carved out) but above the (4) trade-finance threshold (>6 months) — it receives
    the standard SCRA grade weight (e.g. Grade A: 40%), neither floored to sovereign
    nor reduced to Table 5A.

!!! note "Cross-Reference: Art. 121(6) vs Currency Mismatch Multiplier (Art. 123B)"
    The Art. 121(6) sovereign floor applies to unrated **institution** exposures.
    The Art. 123B currency mismatch multiplier (1.5×, 150% cap) is a distinct
    mechanism applying to **retail and residential mortgage** exposures where the
    obligor's income currency differs from the loan currency. Both mechanisms
    address foreign-currency risk but at different points in the framework.

**Implementation.** The floor is applied in `_apply_sovereign_floor_for_institutions()`
within `engine/sa/calculator.py`. Required input fields:

| Field | Type | Purpose |
|-------|------|---------|
| `currency` | String | Loan currency (ISO code) |
| `cp_local_currency` | String | Counterparty's home jurisdiction currency |
| `cp_sovereign_cqs` | Int | Sovereign CQS for floor RW lookup (Art. 114(1)/(2)) |
| `is_short_term_trade_lc` | Bool | Marks self-liquidating trade for the (b) carve-out (a drawn loan inherits it only from its own parent facility) |
| `original_maturity_years` | Float | Maturity check for the (b) carve-out — strictly **less than** one year (pack scalar `sa_sovereign_floor_trade_exemption_original_maturity_years`); a 365-day item derives exactly 1.0 and is floored |

When `cp_local_currency` is unavailable, the calculator falls back to a domestic-currency
heuristic; upstream enrichment is recommended for accurate floor application.

---

## ECAI Assessment — Implicit Government Support (Art. 138(1)(g), Art. 139(6))

Basel 3.1 introduces two new anti-arbitrage provisions governing how institution ECAI
ratings that incorporate assumptions of implicit government support may be used to
determine risk weights for institution exposures. Art. 138(1)(g) is a general
prohibition on the nominated-ECAI side; Art. 139(6) is the residual "higher-of" rule
that applies where the prohibition binds and an issue-specific rating is nonetheless
available.

Both provisions apply **only to exposures where the obligor is an institution** (Art.
139(6)(a)). They do not alter the risk weighting of exposures to sovereigns,
corporates, retail obligors, or other SA classes, and they do not change the single-
or multi-rating resolution mechanics in
[hierarchy-classification — Multi-Rating Resolution](../common/hierarchy-classification.md#multi-rating-resolution-crr-art-138)
beyond the institution-obligor carve-out documented here.

### Regulatory text (PRA PS1/26, ps126app1.pdf pp. 70–72)

!!! quote "Art. 138(1)(g) — Implicit government support prohibition"
    An institution shall not use a credit assessment that incorporates assumptions of
    implicit government support for the purposes of assigning a risk weight to an
    exposure to an institution, unless the respective credit assessment applies to an
    institution owned by or set up and sponsored by central governments, regional
    governments or local authorities.

!!! quote "Art. 139(6) — Higher-of rule for institution exposures"
    An institution, when determining the risk weight of an exposure to an issue where:

    (a) the obligor is an institution; and

    (b) there is no issue-specific credit assessment available from a nominated ECAI
    that does not incorporate assumptions of implicit government support in accordance
    with the requirements of point (g) of Article 138(1),

    shall use the higher of the following risk weights:

    (i) the risk weight that would be assigned to the exposure in accordance with
    paragraphs 2 to 2B and 4, and Article 138;

    (ii) if an issue-specific credit assessment is available from a nominated ECAI,
    the risk weight that would be assigned to the exposure if the institution used an
    issue-specific credit assessment, disregarding point (g) of Article 138(1).

### Trigger

Art. 139(6) fires only when **all three** of the following conditions hold
simultaneously:

| Condition | Requirement |
|-----------|-------------|
| Obligor class | Obligor is an institution (Art. 139(6)(a)). Sovereign, corporate, retail, and RE exposures are out of scope. |
| No "clean" issue-specific rating | The portfolio lacks an issue-specific ECAI assessment that explicitly excludes implicit government support (Art. 139(6)(b)). |
| Art. 138(1)(g) exemption does not apply | The institution is **not** owned by, or set up and sponsored by, central governments, regional governments, or local authorities. If it is, the implicit-support-based assessment may be used directly without the higher-of comparison. |

### Effect

When the trigger is met, the firm computes **two** candidate risk weights and applies
the **higher**:

| Candidate | Source | Art. 138(1)(g) treatment |
|-----------|--------|--------------------------|
| (i) Baseline | Art. 139(2)–(2B), 139(4), and Art. 138 — i.e. the general ECAI rules applied to the issuer-level or reference-issue assessment that complies with Art. 138(1)(g) (implicit support excluded). | Implicit-support assessments suppressed; only "clean" ratings enter the selection. |
| (ii) Issue-specific override | Art. 138 applied to the issue-specific rating **disregarding Art. 138(1)(g)** — i.e. the implicit-support assessment is allowed back in. Only computable if an issue-specific rating exists for this specific exposure. | Implicit support permitted, producing the unadjusted rated weight. |

Effective rule: `RW = max(RW_baseline, RW_issue_specific_with_support)`. If no
issue-specific rating exists, (ii) is undefined and the baseline (i) applies without
comparison.

### Worked example

Consider a 5-year senior-unsecured bond issued by "Bank X" — an institution **not**
owned or sponsored by a government (so the Art. 138(1)(g) exemption does not apply):

- **Bank X's general issuer rating** (from its nominated ECAI) is BBB+ (CQS 3), which
    includes implicit sovereign support in the agency's methodology. Without that
    support, the agency would rate Bank X at BB+ (CQS 5).
- **The specific bond** carries an issue-specific rating of BBB+ (CQS 3), also
    incorporating implicit support.

Application of Art. 139(6):

1. **Candidate (i) — baseline with Art. 138(1)(g) applied.** The BBB+ general rating
     is disallowed because it incorporates implicit support. The firm must step back to
     any remaining "clean" assessment. If none exists, the exposure is treated as
     unrated under Art. 139(2) final sentence ("in all other cases, the exposure shall
     be treated as unrated") — 100% under Art. 121 SCRA defaulting to Grade A/B, or the
     relevant CQS derived from the BB+ clean rating if one is published (→ CQS 5,
     100%).
2. **Candidate (ii) — issue-specific disregarding Art. 138(1)(g).** The BBB+
     issue-specific rating is used as-is → CQS 3 → 50% under Art. 120 Table 3.
3. **Apply the higher:** `RW = max(100%, 50%) = 100%`.

The firm cannot simply lean on the cleaner-looking issue-specific 50% weight — the
higher-of rule forces recognition of the unsupported creditworthiness whenever the
issue-specific rating relies on implicit support.

### Art. 138(1)(g) exemption — government-owned or government-sponsored institutions

Where the rated institution is **owned by or set up and sponsored by central
governments, regional governments, or local authorities**, Art. 138(1)(g) does not
apply and implicit-support ratings may be used directly. Art. 139(6) never engages for
these institutions (there is no "clean" rating requirement to fail). Typical examples:

- State-owned development banks, policy banks, and export-credit agencies
- RGLA-owned local banks
- Municipally-sponsored clearing or settlement institutions

The exemption is a narrow one: **private institutions whose ratings benefit from
market-anticipated sovereign bailout expectations** (the classic "too big to fail"
uplift) are **not** exempt — the government must have an actual ownership or
sponsorship relationship with the institution.

### Distinction from Art. 121(6) SCRA Sovereign Floor

Both provisions impose institution-level floors that reference sovereign or support-
adjusted risk, but they sit in different parts of the framework and address different
facts:

| Aspect | Art. 139(6) — Higher-of | Art. 121(6) — SCRA sovereign floor |
|--------|-------------------------|-------------------------------------|
| Obligor scope | Institutions only | Unrated institutions only (SCRA path) |
| Rated/unrated | **Rated** institutions (ECRA path) | **Unrated** institutions (SCRA path) |
| Mechanic | `max(baseline_clean_RW, issue_specific_with_support_RW)` | `max(SCRA_grade_RW, home_sovereign_RW)` |
| Trigger | Implicit support in ECAI rating + no "clean" issue-specific rating | Foreign-currency exposure + not short-dated self-liquidating trade |
| Anti-arbitrage target | Prevents firms selecting the cleaner issue-specific rating to escape the Art. 138(1)(g) prohibition | Prevents unrated-institution weights falling below the home sovereign's own weight |

The two rules are complementary rather than alternatives: Art. 139(6) governs the
ECRA path when implicit support is embedded in the rating; Art. 121(6) governs the
SCRA path when there is no rating at all.

### Comparison to CRR

| Element | CRR Art. 138 / Art. 139 | Basel 3.1 Art. 138 / Art. 139 |
|---------|--------------------------|--------------------------------|
| Art. 138(1) sub-points | (a)–(f) only | (a)–(g) — new (g) implicit-support prohibition |
| Art. 139 paragraphs | (1), (2), (3), (4) | (1), (2), (2A), (2B), (2C), (3), (4), (5), (6) — new paragraphs (2A)–(2C), (5), (6) |
| Higher-of rule | Not present | New Art. 139(6) |
| Exemption for government-owned/sponsored institutions | Not applicable (no prohibition) | Art. 138(1)(g) tail clause |

The Art. 139(6) higher-of rule is a **new Basel 3.1 provision** with no CRR analogue.
CRR firms do not suppress implicit-support assessments at all; the rating that
comes out of the Art. 138 multi-rating selection is used directly. The corresponding
CRR spec does **not** document an equivalent mechanism because none exists — see
[CRR SA Risk Weights](../crr/sa-risk-weights.md) for CRR-era Art. 120 institution
treatment, which relies on sovereign-derived weights (CRR Art. 121 Table 5) rather
than the ECAI rating directly for many institution exposures.

### Implementation Status

**Art. 138(1)(g) — implemented (P1.259).** Pack Feature
`sa_implicit_support_ratings_disapplied` (enabled in the Basel 3.1 pack, disabled in
the CRR pack). Inputs:

| Input | Grain | Meaning |
|-------|-------|---------|
| `ratings.rating_incorporates_government_support` | per assessment — **external (ECAI) rows only** | `True` = the assessment incorporates implicit government support (e.g. a support-uplifted long-term rating rather than the agency's stand-alone one). **No default**: null means no ECAI methodology review is recorded, and the assessment stays usable. |
| `counterparties.is_government_owned_or_sponsored` | per counterparty | `True` = owned by, or set up and sponsored by, a central government, regional government or local authority — the (g) tail clause. Defaults to `False`. |

`engine/hierarchy/ratings.py::disregard_implicit_support_ratings`, called once by
`HierarchyResolver.resolve`, removes from the **ratings table** every **external
(ECAI) assessment** (`rating_type = "external"`) that is flagged `True` and belongs to
an institution obligor that is not government-owned or sponsored. Art. 138 governs
credit assessments by nominated ECAIs, so an `internal` rating row is never removed,
whatever its flag says: dropping it would strip the obligor's IRB PD and model id
(sending a model-permissioned exposure to SA, or letting the parent's internal rating
be inherited in its place). It runs **before** both readers of that table:

- the long-term Art. 138 selection — so the remaining assessments go through the
  1 / 2 / ≥ 3 rule (a flagged CQS 2 among CQS 1 / 2 / 3 turns the second-best CQS 2
  into the worse-of-two CQS 3; nulling the *selected* rating instead, the Art. 139(2B)
  pattern, would leave the institution unrated); with none left the institution is
  unrated and takes its SCRA grade (a null grade is Grade C);
- the per-exposure short-term ECAI override — a flagged dedicated short-term
  assessment no longer routes the exposure to Table 4A; the long-term rating, if any,
  routes it by Table 4 (Art. 120(2)).

**Same agency, more than one assessment.** The removal also comes before the
per-agency "most recent assessment" reduction that precedes the Art. 138 ranking, so
the latest *unflagged* assessment from each agency is used. That is the intended
result where one agency publishes two concurrent long-term assessments of a bank — a
support-uplifted rating and a stand-alone one (e.g. Moody's long-term rating and BCA,
S&P ICR and SACP): (g) bars the first and the second is still usable. Reducing to the
newest row first would select the flagged rating and then remove it, leaving the bank
unrated. The consequence is that the ratings input **must not carry superseded
assessments**: an agency's stale unflagged rating would be used in place of its
flagged current one.

Everything downstream reads the resulting `cqs`: guarantor substitution (an
institution guarantor's flagged assessments are disregarded too, Art. 235), the CCR
rows, and the SA-equivalent weight of the output floor for IRB institution exposures.

**Who counts as "an institution".** The counterparties whose `entity_type` the run's
pack maps to the `institution` SA class — `bank` / `institution`, `financial_institution`
(Art. 119(5) "treated as exposures to institutions") and a **qualifying** CCP (Art.
107(2)(a): other exposures to a QCCP are treated "as exposures to an institution").
A **non-qualifying** CCP (`is_qccp` not `True`) is excluded: Art. 107(2)(b) treats it
"as exposures to a corporate", the same reading the classifier applies. Corporates,
sovereigns, RGLAs, PSEs and MDBs are out of scope.

**The weight can move either way.** Removing an assessment raises the weight where the
fallback is worse (a CQS 1 bank with a clean CQS 3 → 50%; a sole CQS 2 → SCRA B 75%)
and lowers it where it is better (a sole CQS 4 → SCRA A 40%; a flagged short-term CQS 3
beside a clean long-term CQS 1 → Table 4 20% instead of Table 4A 100%).

**Out of scope, by decision.**

- `counterparties.institution_cqs` (the Art. 129(5) covered-bond issuer weight and the
  MDB / non-QCCP CQS lift) and `collateral.issuer_cqs` (Art. 197 / 222 / 224 / 232) are
  **firm-resolved single CQS values** with no per-assessment rows, so the engine cannot
  apply Art. 138 to them. They are taken as already Art. 138-compliant, including (g):
  the firm must supply a CQS that does not rest on a barred assessment.
- **Art. 139(6)** — the higher-of for an exposure to an *issue* with an institution
  obligor and no clean issue-specific assessment — is **not implemented** (P1.259b). It
  can only raise the weight above the (g) result. Until it lands, firms with such
  exposures must pre-adjust offline or use the Art. 110A `due_diligence_override_rw`
  pathway to floor the risk weight at the higher-of value.

**Reporting.** A disregarded assessment leaves `external_cqs` null, so an institution
whose only assessments were disregarded reports in the Pillar 3 CR5 "of which unrated"
column (Annex XX: "a credit assessment by a nominated ECAI is not available") — under
(g) the assessment is not available for that exposure.

### Firm responsibility

Determining whether a specific ECAI assessment incorporates implicit government
support is a **firm governance responsibility** (ECAI methodology review under the
institution's use-test framework) and cannot be automated by the calculator: the firm
records the outcome in `rating_incorporates_government_support`, and the calculator
applies it. The Art. 138(1)(g) exemption (government-owned or government-sponsored)
likewise requires firm-level determination of the ownership / sponsorship
relationship, recorded in `is_government_owned_or_sponsored`. A null support flag is
read as "not reviewed", not as `True`, and raises no warning — a firm with a material
rated-institution book should populate it for every institution assessment.

---

## Corporate Risk Weights (Art. 122)

### CQS-Based Table (Art. 122(1), Table 6)

| CQS | Risk Weight |
|-----|-------------|
| CQS 1 | 20% |
| CQS 2 | 50% |
| CQS 3 | 75% |
| CQS 4 | 100% |
| CQS 5 | **150%** |
| CQS 6 | 150% |
| Unrated | 100% |

!!! warning "PRA Deviation — CQS 5 = 150%"
    BCBS CRE20.42 reduced corporate CQS 5 from 150% to 100%. The PRA retained **150%** per
    PRA PS1/26 Art. 122(1) Table 6.

### Corporate Sub-Categories (Art. 122(4)–(11))

New in Basel 3.1 — corporates are divided into sub-categories with differentiated risk weights:

| Sub-Category | Risk Weight | Conditions | Reference |
|-------------|-------------|------------|-----------|
| SME corporate | **85%** | Turnover ≤ GBP 44m (PS1/26 Glossary SME definition, p.9; diverges from BCBS/CRR EUR 50m SF threshold) | Art. 122(11) |
| Investment grade (IG) | **65%** | PRA permission + internal IG assessment (Art. 122(9)–(10)) | Art. 122(6)(a) |
| Non-IG unrated | **135%** | PRA permission + internal assessment determines non-IG | Art. 122(6)(b) |
| General unrated | **100%** | Default without PRA permission (Art. 122(5)) | Art. 122(5) |

!!! warning "PRA Permission Required for IG/Non-IG Differentiation"
    The 65% IG and 135% non-IG rates require **prior PRA permission** (Art. 122(6)).
    Without permission, all unrated corporates receive the default 100% (Art. 122(5)).
    Investment grade is determined by the **institution's own internal assessment**
    (Art. 122(9)–(10)), not by external rating. SME 85% overrides IG/non-IG regardless
    (Art. 122(11)). IRB firms may elect the IG/non-IG split in the S-TREA leg of the
    output floor under Art. 122(8)(b), on notice to the PRA and independently of the
    Art. 122(6) permission — see
    [Output-Floor Election for Unrated Corporates (Art. 122(7)–(8))](#output-floor-election-for-unrated-corporates-art-12278).

### Output-Floor Election for Unrated Corporates (Art. 122(7)–(8))

Art. 122(8) governs how **IRB firms** treat the unrated corporate exposures they weight
under the IRB Approach in the *standardised leg* of the output floor (the `S-TREA` term
of the `TREA = max{U-TREA; x × S-TREA + OF-ADJ}` formula in Art. 92(2A); Art.
92(3A)(b)(ii) points S-TREA at Art. 122(8)). The election sits alongside — but is legally
distinct from — the Art. 122(5)/(6) branch a firm uses for its regular SA application:
it carries its own PRA notification obligation and needs no permission. Art. 122(7) is
the sound-processes obligation of an Art. 122(6) permission holder.

!!! quote "Art. 122(7) — verbatim (PRA PS1/26 p. 45)"
    "An institution that has been granted permission in accordance with paragraph 6
    shall ensure it continues to have sound, effective and comprehensive strategies,
    processes, systems and risk management practices that enable it to adequately
    identify and manage its sources of credit and counterparty risk."

!!! quote "Art. 122(8) — verbatim (PRA PS1/26 p. 45)"
    "For the purposes of calculating the output floor, an institution with permission
    to use the IRB Approach shall, for exposures to which it applies the IRB Approach
    within the exposure class set out in point (g) of Article 112(1), subject to
    paragraph 11:

    (a) assign a 100% risk weight to all exposures for which a credit assessment by a
    nominated ECAI is not available; or

    (b) assign the risk weights in points (a) or (b) of paragraph 6 to all exposures
    for which a credit assessment by a nominated ECAI is not available. **An
    institution that assigns, or ceases to assign, risk weights in accordance with
    this point (b) shall give notice to the PRA.**"

**Scope.** Art. 122(8) applies only to:

- institutions with **IRB permission** for corporate exposures (Art. 112(1)(g)); and
- the S-TREA computation used in the output floor under Art. 92(2A) — it does **not**
  alter how the same exposures are risk-weighted for U-TREA (IRB) or for SA firms'
  regular SA capital.

The Art. 122(11) SME carve-out still dominates: regardless of (a) or (b), an exposure
to an SME corporate receives the 85% weight. (a)/(b) only governs the unrated
non-SME population.

**The two branches.**

| Branch | S-TREA treatment of unrated non-SME corporates | PRA notification required? |
|--------|-----------------------------------------------|----------------------------|
| Art. 122(8)(a) | Flat **100%** (mirrors the Art. 122(5) default) | No |
| Art. 122(8)(b) | **65%** IG / **135%** non-IG (the Art. 122(6)(a)/(b) split) | **Yes** — on adoption *and* on cessation |

Branch (b) **does not require the Art. 122(6) permission.** Art. 122(8)(b) borrows the
*weights* of Art. 122(6)(a)/(b), not its permission, and asks only for notice to the
PRA; Art. 122(9) and (10) set the investment-grade criteria "for the purposes of
paragraph 6 **and** point (b) of paragraph 8", treating the two as separate uses of the
same assessment. The reverse holds too: a firm with the Art. 122(6) permission that has
given no (b) notice is on branch (a), 100% in S-TREA, while its SA-branch unrated
corporates take 65% / 135%.

!!! warning "Notification obligation — Art. 122(8)(b) final sentence"
    An IRB firm that elects to use the IG/non-IG split in S-TREA **shall give notice
    to the PRA** both when it starts applying the (b) treatment and when it ceases
    applying it. This is additional to the prior-permission requirement that gates
    Art. 122(6) itself. The notification obligation is symmetric — dropping back to
    branch (a) is equally a notifiable event — so the firm must maintain a record of
    every branch switch for the output-floor population.

!!! info "Consistency requirement — 'all exposures'"
    Both (a) and (b) use the phrase "**all** exposures for which a credit assessment
    by a nominated ECAI is not available". The election is portfolio-wide within the
    output-floor corporate population; a firm cannot cherry-pick branch (b) for
    obligors it has assessed as IG while leaving non-IG obligors on branch (a). A
    firm on branch (b) that assesses no obligor as IG still applies 135% to every
    unrated non-SME corporate in S-TREA — not 100%.

**Why the election matters.** The S-TREA leg of the output floor determines the
minimum RWA for floor-binding IRB firms. Branch (a) fixes every unrated non-SME
corporate at 100%, which is conservative relative to the IG-heavy portfolio most IRB
firms hold. Branch (b) lets the firm recognise its internal IG assessment (65%) in
S-TREA, typically reducing the floor impact materially — at the cost of also taking
the 135% penalty on any obligor assessed as non-IG. Firms that expect the floor to
bind should compare the portfolio-weighted 100% against the portfolio-weighted
`w_IG × 65% + w_nonIG × 135%` before making the election.

!!! note "Implementation status"
    The two elections are separate `CalculationConfig` fields (P1.475):
    `sa_investment_grade_permission` (Art. 122(6)) and
    `output_floor_investment_grade_election` (Art. 122(8)(b)); the deprecated
    `use_investment_grade_assessment` stands in for whichever is left unstated (read
    through the config's `resolved_*` properties). The engine computes S-TREA by running
    the SA risk-weight chain over every row (`SACalculator.calculate_unified`), and
    `engine/sa/investment_grade.py` picks the election by the row's own approach:
    F-IRB / A-IRB rows read the Art. 122(8)(b) election, so it moves only their
    `sa_rwa` — including the guaranteed leg of such an exposure substituted onto an
    SA guarantor, which keeps its IRB `approach` at that stage though it is reported
    under the SA; every other row — SA-branch rows, including SA-CCR legs whose
    `approach` stays `standardised` although the floor counts them — reads the
    Art. 122(6) permission. Both combinations a single flag could not express (the
    permission without the notice, the notice without the permission) are one run.
    The outcome is sealed per row as `sa_investment_grade_assessed`, which OF 08.01
    row 0200 reads: True / False only where the paragraph 6 weight (65% / 135%) is
    the row's exposure-class weight, null where another rule sets it — Art. 122(11)
    SME, Art. 133(5) subordinated debt (Art. 112(1)(p)), Art. 127 default
    (Art. 112(1)(j)), Art. 140(2). See the
    [output floor spec](output-floor.md#unrated-corporate-election-art-1228)
    for the S-TREA linkage and notification governance note.

### Rated Corporate Due Diligence CQS Step-Up (Art. 122(4))

Basel 3.1 introduces a class-specific CQS step-up rule for **rated** corporate exposures
that sits alongside the [framework-wide Art. 110A due diligence obligation](#due-diligence-obligation-art-110a)
discussed earlier in this specification.

!!! quote "Art. 122(4) — verbatim (PRA PS1/26 p. 44)"
    "Where a credit assessment by a nominated ECAI is available, an institution shall
    conduct due diligence to ensure that the external credit assessment appropriately and
    prudently reflects the risk of the exposure. If the due diligence analysis reflects
    higher risk characteristics than that implied by the credit quality step of the
    exposure, the institution shall assign a risk weight associated with a credit quality
    step that is at least one step higher than the risk weight determined by the external
    credit assessment."

**Trigger.** Applies whenever a rated corporate exposure uses Art. 122(1) Table 6 (or the
short-term Art. 122(3) Table 6A — see [short-term corporate assessments](#short-term-corporate-ecai-art-1223-table-6a))
for its risk weight and the firm's internal due diligence reveals risk characteristics
higher than the ECAI-implied credit quality step.

**Effect.** The firm must assign the risk weight of the **next CQS step higher**. Worked
examples against Table 6:

| ECAI CQS | ECAI RW | Step-up CQS | Step-up RW | Uplift |
|----------|---------|-------------|------------|--------|
| CQS 1 | 20% | CQS 2 | 50% | +30 pp |
| CQS 2 | 50% | CQS 3 | 75% | +25 pp |
| CQS 3 | 75% | CQS 4 | 100% | +25 pp |
| CQS 4 | 100% | CQS 5 | 150% | +50 pp |
| CQS 5 | 150% | CQS 6 | 150% | 0 (already at cap) |
| CQS 6 | 150% | — | 150% | 0 (already at cap) |

Art. 122(4) is **not** a discretionary floor — it is a mandatory override where the DD
finding is triggered.

**Distinction from Art. 110A.** Art. 122(4) is a narrower, rated-exposure-only rule with a
minimum one-step uplift (at least one step, not exactly one); Art. 110A applies to every
non-exempt SA exposure (rated or unrated) and sets no risk-weight mechanic of its own. The
two rules can interact: a firm's DD finding may be satisfied by a one-step CQS uplift under
Art. 122(4) or by a larger uplift, both channelled through the `due_diligence_override_rw`
path. Where both would apply, the final RW is
`max(RW_Art_122_4, RW_Art_110A_override, RW_ECAI)`.

**Distinction from the unrated corporate IG/non-IG split.** Art. 122(4) applies to **rated**
corporates only. The Art. 122(6)(a)/(b) 65%/135% IG split applies only to **unrated**
corporates and requires separate PRA permission. A rated corporate whose DD reveals
higher-than-implied risk is stepped up one CQS band under Art. 122(4); it does not drop into
the unrated sub-category table.

**Parallel provisions.** Art. 122(4) is textually near-identical to two other class-specific
step-up rules in PS1/26:

| Provision | Obligor class | RW reference |
|-----------|---------------|--------------|
| Art. 120(4) | Rated institutions | Art. 120(1) Table 3 |
| **Art. 122(4)** | **Rated corporates** | **Art. 122(1) Table 6** |
| Art. 129(4A) | Covered bonds | Art. 129(4) Table 7 / Art. 129(5) unrated derivation |

All three share the same trigger ("DD reveals higher risk than implied by the CQS") and the
same consequence ("at least one CQS step higher"). CRR has no equivalent provision for any
of the three classes — the rules are Basel 3.1-only.

**Implementation status.** The calculator does not yet implement a dedicated Art. 122(4)
branch. Firms currently carry Art. 122(4) findings through the Art. 110A pathway: set
`due_diligence_override_rw` on the loan or contingent to the next-CQS-band weight, and the SA
calculator will apply it as a directional floor (see [Implementation](#implementation)
above). This is functionally equivalent and captured in the output via the
`due_diligence_override_applied` audit column.

!!! warning "Firm responsibility — not an engine determination"
    The engine does not evaluate whether a DD finding is material enough to trigger
    Art. 122(4). The firm determines when the step-up applies; the calculator only
    applies the resulting RW as a floor. Evidence that the step-up has been considered
    should be traceable to the firm's DD process documentation.

### Short-Term Corporate ECAI (Art. 122(3), Table 6A)

For a qualifying issue-specific short-term rating, use the [resolved Table 6A weights](../../data-model/regulatory-tables.md#b31_corporate_short_term_ecai_risk_weights). Link the assessment to the exposure with `is_short_term=True`, a `scope_type` of `facility`, `loan` or `contingent`, and the corresponding `scope_id`. The original maturity must meet Article 122(3)’s three-month limit. A rated non-retail SME uses the same table. Article 122(11)’s SME weight applies to unrated exposures.

The acceptance case follows a £1m corporate loan with a facility-specific CQS 3 assessment to its expected £1m RWA. The reporting tests also exercise rated SMEs. [Worked acceptance case](https://github.com/OpenAfterHours/rwa_calculator/blob/290856a6084f4caf5371cca624b48e63222f3268/tests/acceptance/basel31/test_p1_103_art_122_3_short_term_corporate_ecai.py) · [Rated SME checks](https://github.com/OpenAfterHours/rwa_calculator/blob/290856a6084f4caf5371cca624b48e63222f3268/tests/acceptance/basel31/test_sa_review_short_term_and_property.py)

---

## Retail Risk Weights (Art. 123)

| Category | Risk Weight | Reference |
|----------|-------------|-----------|
| Regulatory retail (non-transactor) | **75%** | Art. 123(3)(b) |
| QRRE transactors | **45%** | Art. 123(3)(a) |
| Payroll / pension loans | **35%** | Art. 123(4) |
| Non-regulatory retail | **100%** | Art. 123(3)(c) |

!!! info "CRR2 Continuity"
    The 35% payroll/pension treatment is **not new** in Basel 3.1. It was introduced by CRR2
    (Regulation (EU) 2019/876) in CRR Art. 123 second subparagraph and carried forward unchanged
    to PRA PS1/26 Art. 123(4). The four qualifying conditions (unconditional salary/pension
    deduction, insurance, payments ≤ 20% of net income, maturity ≤ 10 years) are identical.

!!! note "Condition (d) is checked; (a)–(c) are attested"
    Art. 123(4) applies the 35% "provided that all the following conditions are met", the last
    being "(d) the maximum original maturity of the loan is equal to or less than 10 years". The
    `is_payroll_loan` flag attests all four. For loan and facility input the engine checks (d)
    from the row's dates only: it withholds the 35% where `value_date` and `maturity_date` are
    both present and `maturity_date` falls after `value_date` plus ten calendar years, and keeps
    it where either date is missing. A supplied `original_maturity_years` above 10 is honoured
    only where that column reaches the SA stage — direct `calculate_branch` callers. Loan input
    has no such column, and the facility input's `original_maturity_years` does not survive the
    stage edges before SA, so **a payroll facility that gives only an explicit original
    maturity over ten years, with no dates, keeps the 35%** (an open residual). A row that fails
    (d) falls to the Art. 123(3) ladder: 45% for a qualifying transactor, 75% for other
    regulatory retail, 100% where Art. 123A is not met. The same check applies under CRR; see
    the [CRR SA spec](../crr/sa-risk-weights.md#payroll-pension-loans-crr-art-123-crr2).

!!! note "Precedence — the payroll 35% overrides the 45% transactor weight"
    Art. 123(3) opens *"Subject to paragraph 4, retail exposures shall be assigned the following
    risk weights"*, so the Art. 123(4) 35% sits above the whole paragraph-3 ladder, the (a)
    transactor weight included. A payroll / pension loan that meets (d) takes **35%** even where
    it is also a regulatory-retail transactor exposure. Two input shapes reach that case: a
    payroll drawing mapped under a transactor card or overdraft facility (the hierarchy copies
    the facility's `is_qrre_transactor` onto each child loan), and the undrawn row of a facility
    that carries both flags. Art. 123(4) speaks of *"Retail exposures"*, not regulatory retail,
    so the 35% does not depend on Art. 123A qualification either. The Basel 3.1 retail chain
    therefore runs: payroll 35% → transactor 45% (regulatory retail only) → 100% (not
    regulatory retail) → 75%. Until P1.350 the transactor limb ran first and gave the
    regulatory-retail transactor payroll loan 45%. CRR has no transactor weight, so the same
    row has always taken 35% there.

The retail threshold is changed from EUR 1m to **GBP 880,000** under PRA PS1/26 Art. 123(1)(b)(ii).

### Transactor Exposure Eligibility (Art. 123(3)(a), PRA Glossary)

The 45% preferential risk weight for regulatory retail exposures under Art. 123(3)(a) is gated
by the **"transactor exposure"** definition in the PRA Glossary (p. 9 of PRA PS1/26 Appendix 1).
An exposure qualifies as a transactor only if it meets one of two behavioural tests over the
**previous 12-month period**:

| Limb | Facility Type | Eligibility Test |
|------|---------------|------------------|
| (1) | Revolving facility (credit cards, charge cards, similar) where the balance due at each scheduled repayment date is determined as the amount drawn at a pre-defined reference date | Obligor has **repaid the balance in full at each scheduled repayment date for the previous 12-month period** (both conditions cumulative) |
| (2) | Overdraft facility | Obligor **has not drawn down over the previous 12-month period** |

Qualifying revolving retail exposures that do not satisfy either limb are classified as
**non-transactor** exposures and receive the 75% weight under Art. 123(3)(b). There is no
partial or pro-rata treatment — the test is binary on the full 12-month window.

!!! warning "12-Month History Requirement — Upstream Assessment Responsibility"
    The 12-month full-repayment (or zero-drawdown) assessment is the **reporting institution's
    responsibility**. The calculator accepts `is_qrre_transactor` as a binary input flag and
    applies the 45% weight when the flag is True — it does **not** validate the underlying
    12-month history. Mis-population of the flag (e.g., marking an account as transactor
    without the 12-month repayment history) will silently over-favour the exposure by 30
    percentage points (45% vs 75%).

    Institutions must have documented procedures to evidence that each flagged transactor
    account meets either limb (1) or limb (2) at the reporting reference date.

!!! info "IRB Consistency — Art. 154(4) Default Rule for New Accounts"
    The same "transactor exposure" definition feeds the IRB QRRE PD-floor split (0.05%
    transactor vs 0.10% non-transactor per Art. 163(1)(c)). Art. 154(4) adds an explicit
    default rule for the IRB path: *"qualifying revolving retail exposures with less than
    12 months of repayment history shall be identified as exposures that are non-transactor
    exposures"*. The same principle applies to the SA 45% weight by virtue of the PRA
    Glossary's "previous 12-month period" requirement — newly originated revolving accounts
    cannot qualify as transactors until a full 12-month history has accrued.

!!! info "CRR Comparison — No SA Transactor Concept"
    CRR SA (Art. 123 as it applied before UK revocation) assigns a flat 75% to regulatory
    retail. The 45% transactor sub-category is **new in Basel 3.1**. The transactor concept
    under CRR is only used for the IRB QRRE PD-floor distinction via Art. 154(4) — not for
    any SA risk weight. See the
    [CRR SA Risk Weights spec](../crr/sa-risk-weights.md#retail-exposures-crr-art-123)
    for the CRR retail treatment.

**Implementation fields:** The transactor flag maps to `is_qrre_transactor` in the
[counterparty schema](../../data-model/input-schemas.md#counterparty-schema). The flag is
evaluated in `engine/sa/calculator.py` (B31 branch) for the 45% weight and in
`engine/irb/formulas.py` for the PD-floor split. No 12-month history field exists in the
schema — the input flag is accepted as-is and the upstream assessment is assumed.

### Currency Mismatch Multiplier (Art. 123B)

New in Basel 3.1. For unhedged retail and residential RE exposures where the borrower's income
currency differs from the lending currency:

```
RW_adjusted = min(RW x 1.5, 150%)
```

The 1.5x multiplier is **capped at 150%** — exposures already at or above 150% RW are not
further increased by this multiplier.

Triggered by setting `cp_borrower_income_currency` in the input data to a currency different
from the exposure's lending currency (its denomination — `original_currency` after FX conversion).
Output column: `currency_mismatch_multiplier_applied`.

**Income currency unknown (Art. 123B(3)).** A null `cp_borrower_income_currency` takes the 1.5x
unless the lending currency equals the obligor's domestic currency (`cp_local_currency`, else the
domestic currency of `cp_country_code`); warning **SA010** counts the exposures. Implementation and
scope detail: [Credit Risk Mitigation, Art. 123B "Implementation Status"](credit-risk-mitigation.md).

---

## Real Estate — Framework Scope (Art. 124)

Article 124 is the **top-level scoping article** for the real-estate risk-weight framework. It sits above Art. 124A–124L and determines which sub-article each RE exposure is routed through. Per the Note at the end of Art. 124, this provision consolidates Art. 124(1), 125, and 126 of CRR as it applied immediately before revocation by the Treasury — i.e., the CRR residential and commercial RE risk-weight articles are collapsed into a single scoping rule that delegates to the new Art. 124F–124L tables.

**Regulatory Reference:** PRA PS1/26 Art. 124 (ps126app1.pdf pp. 50–51)

!!! quote "Art. 124 — Real Estate Exposures"
    1. An institution shall apply the risk weights set out in Articles 124F to 124I to regulatory real estate exposures.
    2. An institution shall apply the risk weights set out in Article 124J to other real estate exposures.
    3. An institution shall apply the risk weights set out in Article 124K to ADC exposures.
    4. An institution shall split a mixed real estate exposure into a residential real estate exposure and a commercial real estate exposure according to the ratio of the values of the residential real estate and the commercial real estate that the exposure is secured by. An institution shall assign the relevant risk weights set out in Article 124J to each part of the exposure, unless both the residential real estate exposure and the commercial real estate exposure parts of the exposure are regulatory real estate exposures, in which case an institution shall assign the relevant risk weights in Articles 124F to 124I to each part of the exposure.

    *[Note: This Article corresponds to Articles 124(1), 125 and 126 of CRR as it applied immediately before revocation by the Treasury]*

### Routing Decision Tree (Art. 124(1)–(3))

For a **single-property** RE exposure, Art. 124 paragraphs (1)–(3) route to exactly one risk-weight table:

| Exposure type | Routing | Risk-weight articles |
|---------------|---------|----------------------|
| ADC exposure (acquisition / development / construction, Art. 124K definition) | Art. 124(3) | [Art. 124K](#real-estate-adc-exposures-art-124k) — 150% standard, 100% qualifying residential |
| Regulatory RE (passes [Art. 124A six-criterion gate](#real-estate-qualifying-criteria-art-124a)) | Art. 124(1) | Art. 124F–124I (class-specific loan-splitting or income-producing tables) |
| Other RE (fails Art. 124A gate but not ADC) | Art. 124(2) | [Art. 124J](#consequence-of-failing-other-real-estate-art-124j) — 150% income-dependent, counterparty RW otherwise |

The ADC check in Art. 124(3) is evaluated **before** the Art. 124A qualifying-criteria gate — Art. 124A(1) opens "A real estate exposure is a regulatory real estate exposure if it is **not an ADC exposure** and all the following requirements are met". An ADC exposure therefore never enters the Art. 124F–124J channel regardless of the six criteria.

### Mixed Real Estate Split (Art. 124(4))

A **mixed real estate exposure** is a single exposure secured by both residential immovable property and commercial immovable property (e.g., a mixed-use building with shops on the ground floor and flats above, or a cross-collateralised facility backed by a mix of RESI and CRE). Art. 124(4) requires the exposure to be split into two notional components:

```
V_RESI = value of residential property securing the exposure
V_CRE  = value of commercial  property securing the exposure
V_total = V_RESI + V_CRE

RESI_share = V_RESI / V_total
CRE_share  = V_CRE  / V_total

EAD_RESI = EAD × RESI_share
EAD_CRE  = EAD × CRE_share
```

Each component is then risk-weighted independently using the **regulatory RE qualifying gate applied to that component's property**:

| Qualifying status of each part | Risk-weight article applied to RESI part | Risk-weight article applied to CRE part |
|--------------------------------|------------------------------------------|-----------------------------------------|
| **Both** parts regulatory RE (each meets Art. 124A against its own property) | Art. 124F or 124G (residential) | Art. 124H or 124I (commercial) |
| Either part fails Art. 124A | Art. 124J (residential) | Art. 124J (commercial) |

!!! warning "Default is the punitive branch"
    Art. 124(4) makes **Art. 124J the default** for mixed RE exposures — the preferential Art. 124F–124I tables apply **only if both the residential and the commercial part separately qualify** under Art. 124A. If either part fails any of the six Art. 124A(1) criteria (e.g., commercial part materially depends on borrower performance, or residential part's charge is unenforceable), **both parts** drop to Art. 124J. There is no partial preference where one qualifying part uses 124F–124I while the non-qualifying part uses 124J — the regulation is written as an all-or-nothing gate for the aggregate exposure.

### Worked Example — Mixed-Use Building

A GBP 2,000,000 loan is secured by a mixed-use property valued at GBP 2,500,000, comprising:

- Ground-floor retail unit: GBP 1,000,000 (commercial, owner-occupied by the obligor's business)
- Two residential flats above: GBP 1,500,000 (residential, let to third-party tenants, not materially dependent on rental cash flows — the obligor services the debt from its retail business income)

Property-value shares: RESI 60%, CRE 40%. Both parts separately qualify under Art. 124A (legal certainty met, valuation to Art. 124D, independent value, insurance). The RESI part is not materially dependent on the property's own cash flows (Art. 124E(1) default) → Art. 124F loan-splitting. The CRE part is not materially dependent (own-use test, Art. 124E(6)) → Art. 124H(1) loan-splitting.

LTV on the combined exposure: 2,000,000 / 2,500,000 = 80%. The LTV is computed at the **aggregate** level per Art. 124C, then the secured-portion split is applied separately on each notional component against its own property value.

| Component | Notional EAD | Property value | LTV on component | Risk-weight path |
|-----------|--------------|----------------|------------------|------------------|
| RESI 60% | 1,200,000 | 1,500,000 | 80% | Art. 124F: 20% on first 55% of 1,500,000 = 825,000; residual 375,000 at counterparty RW |
| CRE 40% | 800,000 | 1,000,000 | 80% | Art. 124H(1): 60% on first 55% of 1,000,000 = 550,000; residual 250,000 at counterparty RW |

If either component instead failed Art. 124A (e.g., the retail unit's income became the primary repayment source, breaching Art. 124A(1)(e) independence), **both** components would drop to Art. 124J and receive 150% (if income-dependent) or the non-income-dependent fallback weights.

### Implementation Status

The Art. 124(4) pro-rata split is **automatically applied** by the post-CRM `RealEstateSplitter` stage. Firms supply real-estate collateral as separate rows in the `collateral` input table (`property_type = "residential"` or `"commercial"`); the hierarchy resolver aggregates them into per-exposure `residential_collateral_value` and `property_collateral_value` (RRE+CRE total), and the classifier emits per-component eligibility flags consumed by the splitter.

`property_type` is matched case-insensitively, as the input contract's DQ006 check matches it: the hierarchy lowercases the exposure-level value once, so `"Commercial"` routes exactly as `"commercial"` on a row the splitter does not split too — a `retail_mortgage` row, a loan carrying its own property data, and the output-floor SA-equivalent of an IRB row — in both regimes (P1.362). Before that, such a row missed the commercial limb: a `retail_mortgage` row fell to the residential weights (understated), and a `retail_other`, `corporate_sme` or `corporate` row to the obligor's unsecured weight — overstated where the property earns the preferential weight (CRR Art. 126 50%; PS1/26 Art. 124H(1) 60%), understated where it does not (CRR Art. 124(1) 100% for an unattested or income-producing property; PS1/26 Art. 124I for an income-producing one). Every moved figure is the one the lowercase spelling already produced.

For each mixed exposure the splitter emits:

- one `secured_rre` row reclassified to `RESIDENTIAL_MORTGAGE`, EAD = `min(EAD × rre_share, 0.55 × rre_v − prior_charge_ltv × rre_v)`,
- one `secured_cre` row reclassified to `COMMERCIAL_MORTGAGE`, EAD = `min(EAD × cre_share, 0.55 × cre_v − prior_charge_ltv × cre_v)`,
- one `residual` row that keeps the parent counterparty class (Art. 124L applies via the unsecured RW chain),

all three sharing a `split_parent_id` for COREP reconciliation. The audit lazyframe `re_split_audit` carries the per-component breakdown (`rre_secured_ead`, `cre_secured_ead`, `residual_ead`, `is_mixed`).

Single-component splits (pure RRE or pure CRE) keep the legacy `secured` role (one secured + one residual row per parent) for backward compatibility — only mixed exposures use the `secured_rre` / `secured_cre` role pair.

!!! note "Known limitation: single `prior_charge_ltv` column"
    The input schema currently exposes a single `prior_charge_ltv` per exposure. v1 applies that value to **both** the RRE and CRE caps (most conservative — it reduces both `0.55` thresholds equally). Firms with materially different prior charges per property type can fork the input into two collateral rows with their own `prior_charge_ltv` values; a future schema iteration may split the column into `prior_charge_residential` / `prior_charge_commercial`. Tracked as a follow-up if customer demand warrants it.

!!! note "Known limitation: Art. 124(4) all-or-nothing fallback to Art. 124J not implemented"
    Art. 124(4) makes Art. 124J the default for mixed RE exposures — preferential Art. 124F-124I treatment applies only if **both** residential and commercial parts separately qualify under Art. 124A. v1 routes each component through the standard Art. 124F-124I path independently of `is_qualifying_re`; firms whose mixed collateral fails Art. 124A on either side should pre-mark the exposure with `is_qualifying_re = False` (which the splitter then classifies as a non-qualifying RE row at exposure level, taking the Art. 124J chain).

### CRR Comparison

CRR Art. 124 (pre-revocation) was a five-paragraph scoping article delegating to Art. 125 (residential) and Art. 126 (commercial). Neither article had an explicit "mixed RE" paragraph — mixed-use collateral was handled under general SA principles via the residential-vs-commercial classification of the predominant security interest. The Basel 3.1 Art. 124(4) mandatory proportional split is **new regulatory drafting**, although the underlying principle (apportion risk by collateral value) was implicit in prior supervisory practice.

See the [CRR Residential Mortgage spec](../crr/sa-risk-weights.md#residential-mortgage-exposures-crr-art-125) and [CRR Commercial RE spec](../crr/sa-risk-weights.md#commercial-real-estate-crr-art-126) for the legacy treatment.

---

## Real Estate — Qualifying Criteria (Art. 124A)

Each property securing the exposure must have an affirmative Article 124A assessment effective by the reporting date. If any assessment is missing, negative or future-dated, the secured exposure takes Article 124J. A mortgage product label alone leaves the exposure on its counterparty treatment.

Basel 3.1 introduces a gating requirement for preferential real estate risk weights. An
exposure is a **regulatory real estate exposure** only if it is NOT an ADC exposure
(Art. 124K) and meets **all six** criteria in Art. 124A(1). Exposures failing any criterion
are "other real estate" under Art. 124J with less favourable treatment.

**Regulatory Reference:** PRA PS1/26 Art. 124A (p.51), Art. 124D (pp.52–53)

### The Six Qualifying Criteria (Art. 124A(1))

| Criterion | Requirement | Detail |
|-----------|-------------|--------|
| **(a)** Property condition | Property is not held for development/construction, OR development is complete, OR it is a self-build exposure | Art. 124A(1)(a)(i)–(iii) |
| **(b)** Legal certainty | Charge is enforceable in all relevant jurisdictions AND institution can likely realise collateral value within a reasonable period following default | Art. 124A(1)(b)(i)–(ii) |
| **(c)** Charge conditions | One of the conditions in Art. 124A(2) is met (see below) | Art. 124A(1)(c) |
| **(d)** Valuation | Property valued per Art. 124D requirements (independent, at or below market value) | Art. 124A(1)(d) |
| **(e)** Borrower independence | Property value does NOT materially depend on borrower performance | Art. 124A(1)(e) |
| **(f)** Insurance monitoring | Institution has procedures to monitor adequate property insurance against damage | Art. 124A(1)(f) |

!!! info "Self-build as the development-phase gate (Art. 124A(1)(a)(iii))"
    Sub-point (iii) is the **only** route by which an exposure secured by land that is held for development and construction can qualify as regulatory RE before the build is complete. Without it, every pre-completion mortgage would fail criterion (a) (because (i) requires property *not* held for development and (ii) requires development *complete*) and would fall to Art. 124J (other RE) — residential at counterparty RW, CRE at max(60%, counterparty RW) — until construction finishes. The self-build carve-out preserves the preferential RE risk weight over the life of the loan in return for the stricter valuation floor in Art. 124D(9)/(10). "Self-build exposure" is a defined term in Art. 1.2 (PS1/26 Appendix 1 p. 27) and is limited to residential exposures of ≤ 4 units for the borrower's primary residence — see the [Self-Build Valuation subsection](#self-build-valuation-art-124d9-and-124d10) below for the definition quote and the Art. 124D(9)/(10) valuation formulas.

### Charge Conditions (Art. 124A(2))

Criterion (c) is satisfied if **any** of the following apply:

| Condition | Requirement |
|-----------|-------------|
| **(a)** First charge | Exposure is secured by a first-ranking charge over the property |
| **(b)** All prior charges held | Institution holds all charges ranking ahead of the exposure's charge |
| **(c)** Junior charge alternative | (i) Charge provides legally enforceable claim constituting effective CRM; (ii) each charge-holder can independently initiate sale; (iii) sale must seek fair market value or best price |

### Valuation Requirements (Art. 124D)

Criterion (d) is satisfied only if the property value has been obtained via an Art. 124D "qualifying valuation". The full valuation standard — monitoring obligation, re-valuation triggers (including the GBP 2.6m / 5% own funds threshold), qualified-valuer and statistical-method conditions, the self-build formula, and the transitional rule for pre-2027 exposures — is documented in its own section below:

→ [Real Estate — Valuation Requirements (Art. 124D)](#real-estate-valuation-requirements-art-124d)

### Consequence of Failing — Other Real Estate (Art. 124J)

Exposures that fail any Art. 124A criterion are "other real estate":

| Sub-Type | Risk Weight | Reference |
|----------|-------------|-----------|
| Income-dependent (any property type) | **150%** | Art. 124J(1) |
| Residential, not income-dependent | Counterparty RW per Art. 124L | Art. 124J(2) |
| Commercial, not income-dependent | max(60%, counterparty RW) | Art. 124J(3) |

**Counterparty RW** is the Art. 124L(1) weight: 75% for a natural person (a) or a
retail-qualifying SME (b), 85% for any other SME (c), max(75%, unsecured RW) for a
residential exposure that is a social housing exposure (d), and for every other
counterparty (e) "the risk weight that would be assigned to an unsecured exposure to that
counterparty". Limb (d) is residential only: a social housing body's commercial property
takes limb (e). For limbs (d)(ii) and (e) the engine reads that unsecured weight as
follows:

- **Leg the RE splitter re-classed** (`commercial_mortgage` whole loan,
  `residential_mortgage` / `commercial_mortgage` secured leg): the leg is priced a
  second time by the SA risk-weight pipeline itself as an unsecured loan to its obligor —
  the obligor's pre-CRM class (`pre_crm_exposure_class`) with no property — and that
  weight is carried onto the leg as `re_obligor_unsecured_rw`
  (`engine/sa/re_obligor_rw.py`). A corporate takes its Art. 122 weight (incl. the
  Art. 122(6) election and the Art. 122A-122B specialised-lending weights), an
  institution its ECRA or SCRA weight (Art. 120 / 121), a sovereign its Art. 114 weight.
  Before P5.13 the leg's own class, which has no CQS table, gave 100% whatever the
  obligor's rating.
- **Any other row** (an unsplit row in its obligor's class, e.g. income-producing or
  unvalued property, and an IRB row's SA-equivalent for the output floor): the CQS-table
  weight of the row's own class, unrated 100%. IRB rows are never re-classed, so their
  SA-equivalent is unaffected by the re-classed-leg carrier. On a corporate-class row
  that is Art. 122(2) Table 6 at the obligor's own CQS — its unsecured weight where it
  is rated and outside the retail conditions, which is why no carrier is needed there.

Worked example (400,000 loan, property worth 1,000,000, `is_qualifying_re = False`, not
income-dependent):

| Obligor | Property | Art. 124J weight | RWEA |
|---------|----------|------------------|------|
| Corporate CQS 5 (150%) | commercial | max(60%, 150%) = 150% | 600,000 |
| Corporate CQS 1 (20%) | commercial | max(60%, 20%) = 60% | 240,000 |
| Corporate CQS 1 (20%) | residential | 20% | 80,000 |
| Institution, SCRA grade A (40%) | residential | 40% | 160,000 |
| Institution, SCRA grade C (150%) | commercial | max(60%, 150%) = 150% | 600,000 |

Each previously read 100% / 400,000. Pinned end to end in
`tests/integration/test_re_other_re_obligor_weight_pipeline.py`.

#### The split `_res` leg (P1.496)

A loan above 55% of the property value is split by the `RealEstateSplitter`, on the
Art. 124F / 124H(1) path and on the Art. 124J path alike, and its `_res` leg keeps the
obligor's own class (`corporate`, `corporate_sme`, `institution`, ...). The Basel 3.1
override chain prices that leg in its class first — "the risk weight that would be
assigned to an unsecured exposure to that counterparty", since the leg carries no
property — and `with_b31_re_split_residual_rw` (`engine/sa/b31_risk_weight_tables.py`)
then re-weights it at the Art. 124L(1) weight of that class weight:

- Art. 124F(1)(b) / 124H(1)(b) (qualifying): the residual part takes the Art. 124L weight.
- Art. 124J(2) (non-qualifying residential): the whole exposure, so both legs, takes the
  Art. 124L weight.
- Art. 124J(3) (non-qualifying commercial): the whole exposure takes max(60%, Art. 124L).

Limb (d) is applied only where the split's parent is residential (or mixed residential +
commercial, where the whole residual takes it — a filed residual (P1.539), below, not an intended
reading, and conservative on its commercial share only where the commercial property is
attested not dependent; with the flag unreported the same loan is short of the rule, see
*A mixed parent with the flag unreported* below), and
the Art. 124J(3) 60% floor only where it is commercial (or mixed) and non-qualifying. A
subordinated debt instrument keeps the Art. 133(5) 150% (PS1/26 Art. 112 Table A2 ranks
it above real estate). CRR is unchanged — CRR Art. 124(1) gives the part above the
mortgage value "the risk weight applicable to the unsecured exposures of the counterparty
involved", the class weight. IRB rows are never split, so their output-floor
SA-equivalent is not reached by this step.

Three readings of Art. 124L(1), shared by every Art. 124L route (the Art. 124F / 124H(1)
loan-split weight, Art. 124J and the `_res` leg):

- **Limb (b) needs the retail conditions in full.** "An SME that would meet the qualifying
  conditions for a retail exposure if Article 123(2) was disapplied" is Art. 123(1)(b):
  (ii) the GBP 880,000 limit, residential real estate excluded (the classifier's
  `qualifies_as_retail`, where an SME auto-qualifies under Art. 123A(1)(a)), **and** (iii)
  "one of a significant number of exposures with similar characteristics" — a retail pool,
  `cp_is_managed_as_retail`, the same flag the SA ladder's SME retail 75% reads. An SME
  outside a pool is limb (c), 85%. Before P1.496 limb (b) read the limit alone, so the
  Art. 124F / 124J routes gave such an SME 75%.
- **The SME limbs come before the natural-person one.** Limb (a) is "a natural person ...
  that is not an exposure to an SME", so a sole trader who is an SME is limb (b) or (c).
- **A social housing SME takes the higher of its SME limb and limb (d)** on a residential
  exposure, wherever the engine holds its unsecured weight. Art. 124L lists (b)/(c) and
  (d) with no precedence; the higher is the reading P1.496 takes, because no limb puts it
  below the rule (testing (d) first would lower a rated CQS 1-3 non-retail one from (c)
  85% to (d) 75%; testing (b)/(c) first would lower a CQS 4-6 one from (d)(ii) 100% /
  150% to (c) 85%). It is one `max_horizontal` in `_b31_art_124l_weight`, so it is easy
  to reverse if the owner reads the article otherwise. Limb (d)(ii) reads "the risk
  weight that would be assigned to an unsecured exposure to that counterparty", so the
  higher-of is applied where the weight the helper reads is that one: the `_res` leg (its
  chain weight); on the Art. 124J route, a re-classed leg carrying
  `re_obligor_unsecured_rw` (P5.13); and, also on the Art. 124J route, a rated
  corporate-class row outside the retail conditions, whose CQS join is Art. 122(2)
  Table 6 at the obligor's own CQS (`_b31_cqs_join_is_unsecured_rw`: an IRB row's
  SA-equivalent, or an SA loan the splitter cannot cut because its property has no
  value). Elsewhere the SME limb stands, as before P1.496, because the weight read is
  not the obligor's: on a whole loan in a mortgage class — an Art. 147(5)
  `retail_mortgage`, which is never split — the row's own CQS join is absent and
  null-filled to 100% whatever the obligor; on an unrated corporate row it is the unrated
  corporate 100% where an unrated SME's own weight is 85%; and for an SME within the
  retail conditions it is the corporate table where its own weight is the Art. 123
  regulatory retail 75%. In those cases the SME limb is also the higher-of on the real
  weight. For the SME Art. 147(5) re-classes (in a retail pool, inside the limit) (b) and
  (d) both give 75% — a 900,000 loan on a 1,000,000 property takes 372,500 qualifying
  and 675,000 not, at any rating, and the same figures as the A-IRB SA-equivalent.
  Applying the higher-of there read the 100% and gave 460,000 / 900,000 (P1.496 review
  F1).

Limbs (a)-(c) do not depend on a rating, so the change moves RWEA in both directions:
up where the class weight was below the limb (a CQS 1-3 SME, a CQS 1-2 social housing
body, a high-quality operational project finance SME outside a retail pool at 80%), down
where it was above (a sole trader booked corporate at 100%, a CQS 4-6 SME outside a retail
pool at 100% / 150%, a specialised lending SME outside a retail pool at its Art. 122B
130% / 100%, and a specialised lending SME in a retail pool inside the limit at any
Art. 122B weight, 80% included, which falls to limb (b) 75%).

The falls for a sole trader (to 75%, or to 85% for a CQS 4-6 SME one) are the rule
figures only where Art. 123B does not apply. With an unhedged currency mismatch Art.
123B(1) gives the whole residential exposure, `_res` leg included, 1.5 times the Art.
124L weight; the engine gives it only to the `_sec` leg, so the falls widen an existing
shortfall, or open one — a capital-understating residual owned by P7.46, disclosed rather
than fixed here (see Known residuals below).

A specialised lending counterparty that is an SME keeps its `specialised_lending` class
on the `_res` leg, so the chain first gives it the Art. 122B weight. PS1/26 Art. 122A(1)
makes specialised lending "a corporate exposure that is not a real estate exposure": a
loan the real-estate route weighs is a real estate exposure, and Art. 124F(1)(b) /
124H(1)(b) / 124J give its residual part the Art. 124L weight of the counterparty,
whatever its project phase: limb (c) 85% for an SME outside a retail pool, and limb (b)
75% for an SME in a retail pool inside the GBP 880,000 limit (the owner approved the
limb (c) move as rule-mandated on 2026-12-01; the limb (b) move was disclosed in the
P1.496 review and put to the owner under the same approval). The pooled one
is limb (b) because the Art. 124L limbs read the Art. 123(1)(b) conditions
(`is_sme`, `qualifies_as_retail`, `cp_is_managed_as_retail`), not the exposure class; the
SA ladder's SME retail 75% gates on an SME class, so before P1.496 it never reached this
leg and the Art. 122B weight stood. A non-SME specialised lending counterparty is limb
(e) and keeps its Art. 122B weight. On a 900,000 loan against a 1,000,000 residential
property, qualifying (`_sec` 550,000 at 20%, `_res` 350,000):

| Specialised lending counterparty | Art. 122B weight | `_res` before → after | Loan RWEA before → after |
|----------------------------------|------------------|-----------------------|--------------------------|
| SME outside a pool (c), project finance, pre-operational | 130% | 455,000 → 297,500 | 565,000 → 407,500 |
| SME outside a pool (c), project finance, operational | 100% | 350,000 → 297,500 | 460,000 → 407,500 |
| SME outside a pool (c), object finance | 100% | 350,000 → 297,500 | 460,000 → 407,500 |
| SME outside a pool (c), commodities finance | 100% | 350,000 → 297,500 | 460,000 → 407,500 |
| SME outside a pool (c), project finance, high-quality operational | 80% | 280,000 → 297,500 | 390,000 → 407,500 |
| SME in a pool (b), project finance, pre-operational | 130% | 455,000 → 262,500 | 565,000 → 372,500 |
| SME in a pool (b), project finance, operational | 100% | 350,000 → 262,500 | 460,000 → 372,500 |
| SME in a pool (b), object finance | 100% | 350,000 → 262,500 | 460,000 → 372,500 |
| SME in a pool (b), commodities finance | 100% | 350,000 → 262,500 | 460,000 → 372,500 |
| SME in a pool (b), project finance, high-quality operational | 80% | 280,000 → 262,500 | 390,000 → 372,500 |
| Not an SME, project finance, pre-operational (e) | 130% | 455,000 → 455,000 | 565,000 → 565,000 |

So the high-quality operational project finance SME rises only outside a pool; in a pool
it falls, as every pooled one does. The other loan shapes, measured the same way (loan
RWEA, before → after; the three figures are pre-operational project finance / the 100%
types / high-quality operational):

| Loan | SME outside a pool (c) | SME in a pool (b) |
|------|------------------------|-------------------|
| 900,000 residential, non-qualifying (Art. 124J(2), both legs) | 867,500 / 762,500 / 692,500 → 765,000 | 867,500 / 762,500 / 692,500 → 675,000 |
| 800,000 commercial, qualifying (550,000 at 60%, `_res` 250,000) | 655,000 / 580,000 / 530,000 → 542,500 | 655,000 / 580,000 / 530,000 → 517,500 |
| 800,000 commercial, non-qualifying (Art. 124J(3), both legs) | 737,500 / 662,500 / 612,500 → 680,000 | 737,500 / 662,500 / 612,500 → 600,000 |

On the non-qualifying rows the `_sec` leg moves too: before P1.496 limb (b) read the
limit alone, so it gave every SME here 75%; the one outside a pool now takes (c) 85%,
which is why its 100%-type loans rise slightly (762,500 → 765,000, 662,500 → 680,000).
The non-SME control stays at 1,170,000 (130%) non-qualifying.

The first two readings also reach an IRB row's output-floor SA-equivalent wherever it
takes the Art. 124J route (non-qualifying property; IRB rows are never split): an F-IRB
SME outside a retail pool and inside the limit moves from (b) 75% to (c) 85% — `sa_rwa`
675,000 → 765,000 on a 900,000 residential loan, 600,000 → 680,000 on an 800,000
commercial one, and S-TREA with it. Such a row carries no `re_obligor_unsecured_rw` and
needs none: it stays in its `corporate_sme` class, whose CQS join is the obligor's own
Art. 122(2) weight, so a rated social housing SME there takes the same higher-of as the
SA split of the same loan. On a 900,000 non-qualifying residential loan (`sa_rwa`):

| F-IRB social housing SME | Art. 124L weight | `sa_rwa` | Before P1.496 |
|--------------------------|------------------|----------|---------------|
| CQS 5 | max(85%, 75%, 150%) = 150% | 1,350,000 | 675,000 |
| CQS 4 | max(85%, 75%, 100%) = 100% | 900,000 | 675,000 |
| CQS 1 | max(85%, 75%, 20%) = 85% | 765,000 | 675,000 |
| unrated | (c) 85% | 765,000 | 675,000 |

The same gate reaches an SA loan whose property has no value (Art. 124A(1)(d) fails, so
Art. 124J weighs it whole in its obligor's class): a CQS 5 social housing SME
1,350,000 where its SME limb gave 765,000; a pooled one inside the limit stays at (b)
75%, its unsecured weight being the regulatory retail 75%, not the join's 150%.

Worked example (900,000 loan, property worth 1,000,000: `_sec` 550,000, `_res` 350,000;
the commercial rows borrow 800,000, `_res` 250,000). Every figure here, and in the tables
above, is for property attested not dependent (`is_income_producing` `False`). With the
flag unreported P1.262's Art. 124E default decides first: a natural person or a social
housing body stays on the split (the sole trader and the CQS 1 social housing body below
are 372,500 either way), but an SME is materially dependent on residential property, and
commercial property is dependent for every obligor. A dependent qualifying loan is weighted
whole by Art. 124G Table 6B (residential) or Art. 124I (commercial) — the CQS 1 SME outside
a pool, qualifying: 540,000 at 60%, not 407,500 — and a dependent non-qualifying loan by
Art. 124J(1) 150% (the CQS 1 SME, residential, non-qualifying: 1,350,000, not 765,000; the
CQS 6 SME, commercial, non-qualifying, 800,000: 1,200,000, not 680,000).

| Obligor (Art. 124L limb) | Property | Qualifying | `_res` weight | RWEA | Before |
|--------------------------|----------|------------|---------------|------|--------|
| Social housing CQS 1 (d) | residential | yes | max(75%, 20%) = 75% | 372,500 | 180,000 |
| Social housing CQS 1 (d) | residential | no | 75% | 675,000 | 482,500 |
| SME outside a retail pool, CQS 1 (c) | residential | yes | 85% | 407,500 | 180,000 |
| SME outside a retail pool, CQS 1 (c) | residential | no | 85% | 765,000 | 482,500 |
| SME outside a retail pool, CQS 5 (c) | residential | yes | 85% | 407,500 | 635,000 |
| SME outside a retail pool, CQS 5 (c) | residential | no | 85% | 765,000 | 937,500 |
| SME outside a retail pool, CQS 4 (c) | commercial | yes | 85% | 542,500 | 580,000 |
| SME outside a retail pool, CQS 6 (c) | commercial | no | max(60%, 85%) = 85% | 680,000 | 787,500 |
| SME in a retail pool, CQS 1 or 5 (b) | residential | yes | 75% | 372,500 | 372,500 |
| Social housing SME, CQS 1 (c) + (d) | residential | yes | max(85%, 75%) = 85% | 407,500 | 180,000 |
| Social housing SME, CQS 5 (c) + (d) | residential | yes | max(85%, 150%) = 150% | 635,000 | 635,000 |
| Social housing SME, CQS 5 (c) + (d) | residential | no | max(85%, 150%) = 150% | 1,350,000 | 937,500 |
| Sole trader booked corporate, unrated (a), no currency mismatch | residential | yes | 75% | 372,500 | 460,000 |
| Corporate CQS 1 (e) | residential | yes | 20% | 180,000 | 180,000 |

A pooled SME inside the limit in an SME class (`corporate_sme`) is unmoved: the SA
ladder already gives its `_res` leg the SME retail 75%. A pooled specialised lending SME
is the exception (its class is `specialised_lending`, which that branch does not read),
and moves to limb (b) 75% as tabled above. Pinned end to end in
`tests/integration/test_re_split_residual_art_124l_pipeline.py` (every limb, both
property types, qualifying and not, with CRR and F-IRB controls, the specialised lending
SME `_res` legs outside and in a retail pool with a non-SME control, and the Art. 147(5)
re-classed social housing SME whole loans under SA and A-IRB, with their S-TREA).

Where a fixed limb (a)-(c) weight replaces the leg's class weight, the leg's
`sa_rw_table_key` is superseded (`supersede_key`, P5.42): its output no longer depends on
the CQS table key the ladder read. Limbs (d) and (e), and the (c)/(d) overlap, read the
class weight and keep the key.

The non-qualifying CQS 5 social housing SME moves on its `_sec` leg: Art. 124J(2) reads
its 150% from the carrier, where the old limb (b), the limit alone, gave 75%.

Known residuals (not fixed here):

- **Art. 123B misses the `_res` leg (capital-understating; OWNER: P7.46, Art. 123B
  scope; filed from the P1.496 review, 2026-12-01).** PS1/26 Art. 123B(1) applies "a 1.5
  times multiplier to the applicable risk weight, calculated according to Articles 123
  and 124F to 124L, as applicable, subject to a maximum risk weight of 150%" to an
  unhedged residential real estate exposure in the Art. 112(1)(i) class whose obligor is
  a natural person with an income currency other than the lending currency. The residual
  part of an Art. 124F / 124J split is part of that exposure, but
  `apply_currency_mismatch_multiplier` (`engine/sa/rw_adjustments.py`) scopes the
  multiplier by exposure class (`_ART_123B_CLASSES`), and the `_res` leg of a sole trader
  booked corporate keeps the `corporate` (or, for an SME, `corporate_sme`) class, so only
  its `_sec` leg (`residential_mortgage`) takes it. P1.496 lowered the `_res` leg of a
  sole trader that is not an SME from the corporate 100% to the Art. 124L(1)(a) 75%,
  which widens the shortfall from 12.5 to 37.5 percentage points of the `_res` EAD (the
  rule gives 75% × 1.5 = 112.5%), and that of a CQS 4-6 SME sole trader from 100% / 150%
  to the limb (c) 85% (the rule gives 127.5%), which turns a CQS 5 loan that was over the
  rule into one under it. The two legs of one Art. 124J(2) exposure are also left at
  different weights (112.5% / 75%, 127.5% / 85%). Measured through
  `PipelineOrchestrator`, sole trader with a euro income, unhedged sterling loan of
  900,000 on a 1,000,000 residential property:

    | Sole trader | Qualifying | Before P1.496 | Now | Rule | Short by |
    |-------------|------------|---------------|-----|------|----------|
    | not an SME, unrated (a) | yes | 515,000 | 427,500 | 558,750 (550,000 × 30% + 350,000 × 112.5%) | 131,250 |
    | not an SME, unrated (a) | no | 968,750 | 881,250 | 1,012,500 (900,000 × 112.5%) | 131,250 |
    | SME, CQS 5 (c) | yes | 690,000 | 462,500 | 611,250 (550,000 × 30% + 350,000 × 127.5%) | 148,750 |
    | SME, CQS 5 (c) | no | 1,143,750 | 998,750 | 1,147,500 (900,000 × 127.5%) | 148,750 |

    An unrated SME sole trader is unmoved by P1.496 (85% before and after, 148,750 short
    on both), and a CQS 1-3 one moves towards the rule (CQS 1, qualifying: 235,000 →
    462,500). A retail-class `_res` leg would be inside the class scope already. The owner
    chose to disclose this rather than widen the
    Art. 123B scope in P1.496; the fix (the multiplier on a split `_res` leg of a
    residential or mixed parent whose obligor is a natural person) belongs to P7.46.
    Pinned at the current figures in
    `tests/integration/test_re_split_residual_art_124l_pipeline.py::TestCurrencyMismatchMissesTheResidualLeg`.
- **Limb (d) does not reach an association or cooperative of natural persons
  (pre-existing; OWNER: P1.541, filed from the P1.496 review).** Art. 124L(1)(d) covers "residential
  real estate exposures that are social housing exposures under point (d) of Article
  124E(1), or residential real estate exposures to an association or cooperative of
  natural persons under point (e) of Article 124E(1)". The engine carries a
  social-housing flag (`cp_is_social_housing`) but none for an Art. 124E(1)(e)
  association or cooperative, so such an obligor takes limb (e), its unsecured weight,
  where limb (d) floors it at 75%. Unchanged by P1.496.
- **Limb (d) covers the commercial share of a mixed parent's `_res` leg (conservative
  only where the commercial property is attested not dependent; OWNER: P1.539, filed
  from the P1.496 review).** `with_b31_re_split_residual_rw` gates limb (d) on a
  residential or mixed parent and applies it to the whole `_res` leg, because the leg
  does not carry its residential and commercial shares separately. Art. 124(4) splits a
  mixed exposure pro rata by property value, and the commercial part of an obligor that
  is not a natural person or SME takes Art. 124H(3) whole. Measured: CQS 1 social housing
  body, qualifying, 900,000 loan on 600,000 residential + 400,000 commercial property:
  `_res` 350,000 at max(75%, 20%) = 75%, 70,000 → 262,500, the loan 268,000 → 460,500,
  against 439,500 on the pro-rata reading (residential 540,000 under Art. 124F: 330,000
  at 20% + 210,000 at 75%; commercial 360,000 at Art. 124H(3) 60%) — 21,000 over. Before
  P1.496 the same loan was 171,500 short of that figure. That is the attested-`False`
  case only. With the flag unreported the engine gives the same 460,500, but the
  commercial part is then materially dependent (Art. 124E(6) has no obligor exception)
  and takes Art. 124I(2) 110% on its 360,000: 223,500 + 396,000 = 619,500, so the loan is
  159,000 SHORT (268,000 before P1.496, 351,500 short) — the next entry.
- **A mixed parent with the flag unreported is not weighted under Art. 124(4) — short of
  it for most obligors, over it for one whose Art. 124L weight is 150% — and the `_res`
  weight moves the loan in either direction (OWNER: P1.533, the per-part dependent
  route).** With `is_income_producing` unreported on mixed residential + commercial
  security, Art. 124E(6) makes the commercial part materially dependent for every
  obligor, and Art. 124E(1) the residential part for an obligor that is neither a natural
  person nor social housing. The engine has no route that splits a mixed exposure into
  dependent parts, so P1.262 keeps the loan not dependent (`RE008`) and the splitter cuts
  it at 55% of each property's value (see *Mixed residential + commercial security* under
  the Art. 124E Known residuals). Above that, P1.496 gives the one `_res` leg the
  Art. 124L weight, which is right for a loan that is not dependent but moves this one
  wherever the limb differs from the class weight it replaced: down for an SME rated
  CQS 4-6 (limb (c) 85%, was 100% / 150%) and a sole trader unrated or rated CQS 5
  (limb (a) 75%, was 100% / 150%), up for an SME rated CQS 1-3 (85%, was 20% / 50% /
  75%), a CQS 1 sole trader and a CQS 1 social housing body (75%, was 20%). Limb (e), and
  limb (d)(ii) where the unsecured weight binds, is the class weight and does not move.
  Measured through `PipelineOrchestrator`, 900,000 qualifying on 600,000 residential +
  400,000 commercial, the flag unreported on both property rows (Art. 124(4): 540,000
  residential and 360,000 commercial, each at LTV 0.9):

    | Obligor (limb) | Before P1.496 | Now | Art. 124(4) | Now against the rule |
    |----------------|---------------|-----|-------------|----------------------|
    | SME outside a pool, CQS 5 (c) | 723,000 | 495,500 | 720,000 (540,000 × Table 6B 60% + 360,000 × Art. 124I(2) 110%) | 224,500 short (was 3,000 over) |
    | SME outside a pool, CQS 4 (c) | 548,000 | 495,500 | 720,000 | 224,500 short (was 172,000) |
    | SME outside a pool, CQS 1 (c) | 268,000 | 495,500 | 720,000 | 224,500 short (was 452,000) |
    | SME outside a pool, unrated (c) | 495,500 | 495,500 | 720,000 | 224,500 short |
    | sole trader, unrated (a) | 548,000 | 460,500 | 619,500 (330,000 × 20% + 210,000 × 75% + 396,000) | 159,000 short (was 71,500) |
    | sole trader, CQS 5 (a) | 723,000 | 460,500 | 619,500 | 159,000 short (was 103,500 over) |
    | SME sole trader, CQS 5 (c) | 723,000 | 495,500 | 640,500 (330,000 × 20% + 210,000 × 85% + 396,000) | 145,000 short (was 82,500 over) |
    | social housing, CQS 1 (d) | 268,000 | 460,500 | 619,500 | 159,000 short (was 351,500) |
    | social housing, CQS 5 (d)(ii) | 811,000 | 811,000 | 777,000 (330,000 × 20% + 210,000 × 150% + 396,000) | **34,000 over** |
    | corporate, CQS 1 (e) | 268,000 | 268,000 | 720,000 | 452,000 short |
    | corporate, unrated or CQS 4 (e) | 636,000 | 636,000 | 720,000 | 84,000 short |
    | corporate, CQS 5 or 6 (e) | 811,000 | 811,000 | 720,000 | **91,000 over** |

    A CQS 2 / 3 SME is 373,000 / 460,500 before and 495,500 now (the same 720,000 due).
    The sole traders' residential part is taken not dependent there (the lenient reading
    of a natural person whose property count is unknown), and the social housing bodies'
    on Art. 124E(1)(d). On pure residential security the engine has applied the strict
    reading since the 2026-12-01 merge with master (dependent, `RE007`); on it the sole
    traders' figure is 720,000 too, and they are 259,500 / 224,500 short. An obligor that is neither a natural person nor an SME and is weighted 100% or
    more also has its `_cre` leg at 100% (the engine's Art. 124H(3)); with its `_res` leg
    at 150% that puts the loan over the rule. The move comes from P1.496 alone: the tree with P1.262 alone gives the
    "before" figures (as does the tree with neither item) and the tree with P1.496 alone
    the "now" figures, on every row. The fix is the per-part dependent route (P1.533): a
    dependent residential part at Art. 124G and a dependent commercial part at Art. 124I
    where the property qualifies, and Art. 124J(1) 150% on both parts where it does not.
    The non-qualifying case is the residual's largest instance: 900,000 non-qualifying on
    the same 600,000 + 400,000, flag unreported, is due 1,350,000, against 324,000 for a CQS 1
    corporate (540,000 at 20% + 360,000 at 60%; 1,026,000 short), 765,000 for a CQS 5 SME
    (675,000 before P1.496; 585,000 short) and 675,000 for a sole trader or a CQS 1 social
    housing body; a CQS 5 corporate is on the rule at 1,350,000.
    It raises RWA for every row above except the two marked over, which it LOWERS (the
    CQS 5 / 6 corporate 811,000 → 720,000, the CQS 5 social housing body 811,000 →
    777,000), so it is not capital-raising throughout and needs sign-off for that slice.
    Pinned at the current figures in
    `tests/integration/test_re_split_residual_art_124l_pipeline.py::TestMixedSecurityUnreportedFlagResidualLeg`
    (the CQS 5 and CQS 1 SMEs, the unrated sole trader, the CQS 5 SME sole trader, the
    CQS 1 social housing body, and as controls the CQS 1 and CQS 5 corporates and the
    CQS 5 social housing body), with the attested-`False` twin of the CQS 1 social housing
    body (460,500, the same figure).
- **Limb (d)(ii) on a whole loan in a mortgage class reads the 100% fill (conservative;
  OWNER: P1.540, filed from the P1.496 review).** On the Art. 124F whole-loan route and the Art. 124J
  route on a mortgage-class row without the carrier, the counterparty weight is the
  row's own CQS join — absent for a mortgage class, so null-filled to 100% upstream (the `fill_null(0.75)` in
  `_b31_rre_split_terms` never sees a null) — not the obligor's unsecured weight. A
  social housing body that is not an SME, classed `retail_mortgage`, takes max(75%, 100%):
  measured 460,000 qualifying / 900,000 non-qualifying on a 900,000 loan against a
  1,000,000 property, before and after P1.496. Where its real unsecured weight is below
  100% the figure is too high.
- **An IRB row's SA-equivalent on qualifying property ignores Art. 124F (both
  directions; OWNER: P1.538, filed from the P1.496 review, pre-existing).** A qualifying RE-secured
  F-IRB row stays in its obligor's class and is never split, and the Art. 124F / 124H
  branches route on a mortgage class, so its `sa_rwa` is the class weight on the whole
  loan. Measured on a 900,000 loan against a 1,000,000 residential property (F-IRB vs the
  same loan under SA): CQS 1 SME outside a pool 180,000 vs 407,500; CQS 1 social housing
  body 180,000 vs 372,500 (both understating the output floor's S-TREA); unrated sole
  trader 900,000 vs 372,500 (overstating).
- **Limb (d) is applied to commercial property (conservative; OWNER: P1.517, filed from
  the P5.13 review).**
  `_b31_art_124l_cp_rw_expr` keys limb (d) on `cp_is_social_housing` alone, so on the
  Art. 124J(3) route a social housing obligor takes max(60%, max(75%, cp)) where limb (e)
  gives max(60%, cp). Measured: CQS 1 social housing, non-qualifying commercial 400,000
  loan, 300,000 (75%) against 240,000 (60%) due (400,000 before P5.13). The commercial
  Art. 124H routes do not reach the limb: the Art. 124H(1) residual is gated to a natural
  person or SME, whom limbs (a)-(c) catch first, and Art. 124H(3) reads its own
  counterparty weight (see Art. 124H(3) below).

!!! warning "Input Field: `is_qualifying_re`"
    The firm assesses the six criteria in Article 124A(1). Record the outcome in
    `is_qualifying_re`, with the assessment date and source reference when available.
    Article 124J applies where a required assessment is false, unknown or future-dated.


---

## Real Estate — Underwriting Standards (Art. 124B)

Article 124B is a one-paragraph **governance precondition** for originating real estate exposures: institutions must operate an underwriting policy that, at a minimum, requires assessment of the borrower's ability to repay. It sits upstream of the calculator and applies to **all** real estate exposures regardless of whether they subsequently qualify under Art. 124A — the affordability-assessment obligation is triggered at origination, not at risk-weighting.

**Regulatory Reference:** PRA PS1/26 Art. 124B (ps126app1.pdf p. 52). Effective 1 January 2027.

!!! quote "Art. 124B — Underwriting Standards for Real Estate Exposures"
    1. An institution shall have an underwriting policy for originating real estate exposures which shall, at a minimum, require the institution to assess the ability of the borrower to repay.

### Scope and Application

- **All real estate exposures in scope** — regulatory RE (Art. 124F–124I), other RE (Art. 124J), and ADC (Art. 124K). There is no exposure-type carve-out; the obligation attaches at the point an institution **originates** a real estate exposure.
- **Governance-level rule, not per-exposure calculation** — Art. 124B requires the *existence of an underwriting policy*, not a per-exposure affordability calculation surfaced through the risk-weight table. Compliance is evidenced by policy documentation, credit-committee approval records, and PRA supervisory review.
- **"Ability to repay" is the minimum standard** — Art. 124B sets a floor ("at a minimum"). Firms are expected to extend the policy to cover other prudential aspects (collateral adequacy, concentration limits, product-specific affordability tests such as interest-rate stress tests for residential mortgages) per PRA supervisory expectations and CRD Art. 79 credit-risk management obligations.

### Relationship to Other Art. 124-Series Provisions

Art. 124B is distinct from the measurement rules of Art. 124–124L. It is the **origination-side governance** counterpart to the **calculation-side** gates and tables:

| Article | Function | Calculator-visible? |
|---------|----------|---------------------|
| Art. 124 | Framework scope and mixed-RE proportional split | Yes — property-type routing |
| Art. 124A | Six-criterion qualifying gate for preferential risk weights | Yes — `is_qualifying_re` input |
| **Art. 124B** | **Origination governance — underwriting-policy obligation** | **No — firm-side** |
| Art. 124C | Regulatory LTV formula (stacked prior charges) | Yes — `property_ltv`, `prior_charge_ltv` inputs |
| Art. 124D | Valuation standard (qualifying valuation, revaluation triggers, self-build floor) | Indirect — `property_value` must already be Art. 124D-compliant |
| Art. 124E | Material-dependency classification for routing between loan-splitting and income-producing tables | Yes — `is_income_producing` / dependency flags |

A breach of Art. 124B does **not** reclassify an exposure under Art. 124J — the article is a standalone governance requirement enforced supervisorily, not a risk-weight trigger. A firm that continues to apply Art. 124F–124I preferential weights while breaching Art. 124B would face PRA enforcement (potentially a Pillar 2A capital add-on under SS31/15 ICAAP), not an automatic downgrade of the affected exposures' risk weights.

### Relationship to Art. 110A Due Diligence

Art. 124B is narrower than the framework-wide due-diligence obligation in [Art. 110A](#due-diligence-obligation-art-110a):

- **Art. 110A** applies to every SA exposure (subject to five exemptions) and requires institution-wide processes to ensure "an adequate understanding of the risk profile, creditworthiness and characteristics of exposures to individual obligors and at a portfolio level" (Art. 110A(2)).
- **Art. 124B** is specific to real-estate origination and zeros in on a single minimum test: the underwriting policy must require the institution to assess **the borrower's ability to repay**.

The two obligations are cumulative. A compliant firm will satisfy Art. 124B through policy documentation and credit-committee evidence, and satisfy Art. 110A through broader risk-governance and annual review processes covering all SA exposures (including RE).

### Implementation Status

!!! warning "Firm-governance responsibility — no calculator enforcement"
    The RWA calculator does **not** carry an "Art. 124B underwriting policy" input field and does **not** validate whether a real estate exposure was originated under an affordability-tested policy. Compliance is the firm's responsibility and sits outside the calculation pipeline. Analogous to Art. 124D valuation-governance, the calculator consumes the output of the origination process (approved facility, property value, LTV, qualifying-RE flag) as already-compliant.

    Firms integrating the calculator must ensure their origination controls satisfy Art. 124B independently — e.g., through an underwriting-policy document that meets the "assess the ability of the borrower to repay" minimum, maintained and reviewed at a frequency consistent with PRA supervisory expectations (SS20/15 Residential Mortgage Risk Weights, SS11/13 Internal Ratings Based approaches).

### CRR Comparison

CRR had **no equivalent single-article underwriting-standards provision**. Legacy CRR Art. 125 (residential) and Art. 126 (commercial) set the risk-weight mechanics but did not carry an explicit affordability-assessment obligation as part of the onshored risk-weight rulebook — borrower-repayment governance was instead delivered through:

- **CRD Art. 79** — credit-risk management, requiring institutions to have sound credit-granting criteria, including a well-defined target market;
- **PRA SS20/15** — Residential Mortgage Risk Weights, which expects firms to apply robust affordability testing at origination;
- **PRA SS11/13** — Internal Ratings Based approaches, which extends affordability-test expectations to IRB RE portfolios.

Art. 124B brings the BCBS CRE20.81 origination-standards principle ("banks must have underwriting policies … that include the assessment of the borrower's ability to repay") directly into the PRA CRR rulebook, harmonising the minimum requirement across SA and IRB portfolios at the measurement-framework level rather than leaving it to supervisory statements.

---

## Real Estate — Valuation Requirements (Art. 124D)

Article 124D defines the valuation standard that every regulatory real estate exposure must meet to satisfy Art. 124A(1)(d). It is the sole article governing **(i)** what counts as a "qualifying valuation", **(ii)** when a fresh valuation must be obtained, **(iii)** the self-build value floor, and **(iv)** the transitional rule for exposures incurred before 1 January 2027. Art. 124D applies **only** to regulatory RE exposures under the Standardised Approach — other RE (Art. 124J) and ADC (Art. 124K) are not subject to these specific mechanics, although firms typically apply equivalent internal governance.

**Regulatory Reference:** PRA PS1/26 Art. 124D (ps126app1.pdf pp. 52–53). Effective 1 January 2027.

!!! quote "Art. 124D(1) — Scope"
    This Article applies for the purpose of applying the Standardised Approach to regulatory real estate exposures only.

### Valuation Standard (Art. 124D(8))

Every valuation relied on under Art. 124D — initial, revaluation, or self-build land value — must meet all four of the following conditions simultaneously. Failing any one disqualifies the valuation from being a "qualifying valuation":

| Art. 124D(8) condition | Requirement |
|------------------------|-------------|
| **(a)** Source | Produced either by a **suitably robust statistical method**, or by an **independent valuer** who possesses the necessary qualifications, ability, and experience. |
| **(b)** No speculative uplift | **Excludes expectations on price increases.** The valuer cannot embed assumed appreciation into the present value. |
| **(c)** Market-value cap | Where a market value can be determined, the valuation **shall not exceed market value**. |
| **(d)** Purchase-price cap | Where the mortgage loan is financing the **purchase** of the property, the valuation **shall not exceed the effective purchase price**. |

Paragraphs (a)–(d) apply jointly to paragraph 3 (qualifying valuation), paragraphs 5–7 (revaluation), and paragraphs 9–11 (self-build and transitional). Conditions (c) and (d) together prevent a valuer from substituting a higher market estimate for a recent arm's-length purchase price, or from using a distressed purchase price to uplift an otherwise weaker market value — in each case the **lower** number governs.

!!! info "Statistical method as alternative to an independent valuer (Art. 124D(8)(a))"
    Art. 124D(8) expresses the statistical-method route as a peer of the independent-valuer route — both are valid sources. PRA expectations for what makes a statistical method "suitably robust" (coverage, backtesting, transparency, challenge process) are not enumerated inside Art. 124D itself and are typically sourced from supervisory guidance and SS / firm model-governance policies. A statistical valuation still must meet conditions (b)–(d) of Art. 124D(8).

### Monitoring Obligation (Art. 124D(2))

!!! quote "Art. 124D(2)"
    An institution shall monitor the market value of the property on a frequent basis. It shall carry out more frequent monitoring where the market is subject to significant changes in conditions.

Paragraph (2) imposes a **continuous, framework-wide** monitoring obligation distinct from the event-driven revaluation triggers in paragraph (5). The obligation sits upstream of the calculator: firms are expected to have a market-monitoring process (e.g., index-based tracking, portfolio-level price-series review) that can detect the >10% decline referred to in Art. 124D(5)(b) *without waiting for a revaluation event*. Frequency is not fixed in the text — "more frequent" during turbulent markets is a supervisory expectation.

### What Counts as the Value of the Property (Art. 124D(3))

!!! quote "Art. 124D(3)"
    Subject to paragraph 9, the value of the property is equal to the most recent valuation that has been obtained in accordance with paragraphs 4 to 7 and 11 (a **qualifying valuation**).

The "qualifying valuation" is the anchor used by:

- [Art. 124C](#real-estate-ltv-definition-art-124c) LTV denominator for the 55% secured-portion split
- [Art. 124F–124I](#real-estate-residential-art-124f124g) loan-splitting tables
- [Art. 124J](#consequence-of-failing-other-real-estate-art-124j) 60% floor on commercial non-income-dependent other RE

The "subject to paragraph 9" carve-out defers to the self-build formula ([see below](#self-build-valuation-art-124d9-and-124d10)) for exposures financing land-plus-construction before completion.

### Revaluation Triggers (Art. 124D(4)–(7))

#### When a new valuation is **required** (Art. 124D(4)–(5))

An institution **shall** obtain a fresh qualifying valuation in any of the following situations:

| Trigger | Article | Condition |
|---------|---------|-----------|
| **Origination** | Art. 124D(4) | Institution issues a new loan for the purchase of the property, OR otherwise issues a new loan secured on the property (including replacing an existing loan of an existing or new obligor). |
| **Event-driven impairment** | Art. 124D(5)(a) | An event occurs that results in a **likely permanent reduction** in the property's value → obtain an updated valuation confirming the decrease. |
| **Market-driven decline >10%** | Art. 124D(5)(b) | Institution estimates that the property value has decreased by more than **10%** relative to the last qualifying valuation as a result of a broader decrease in market prices → obtain an updated valuation confirming the decrease. |
| **Staleness — large exposures** | Art. 124D(5)(c) | Loan amount exceeds **GBP 2,600,000 or 5% of the institution's own funds**, whichever is higher, AND **three years** have passed since the last qualifying valuation. |
| **Staleness — all exposures** | Art. 124D(5)(d) | **Five years** have passed since the last qualifying valuation, regardless of loan size. |

!!! warning "Large-exposure threshold applies to regulatory RE in general, not only CRE"
    Art. 124D(5)(c) uses the wording "where the amount of the loan is more than GBP 2,600,000 or 5% of the own funds of the institution" without restricting the rule to commercial RE. The 3-year revaluation cycle therefore applies to **any** regulatory RE exposure exceeding the threshold — residential, commercial, owner-occupied, income-producing, and self-build alike. The smaller-exposure population (loans ≤ GBP 2.6m and ≤ 5% of own funds) is subject only to the 5-year staleness trigger in paragraph (5)(d).

!!! info "CRR comparison — no explicit revaluation cadence"
    Legacy CRR Art. 208(3) required firms to monitor property values "frequently and at least once every year for commercial immovable property and once every three years for residential immovable property", with statistical methods permitted for surveillance. Art. 124D inverts the cadence: residential and commercial are treated the same under Art. 124D(5), and the **origination** + **event** + **market-decline** legs did not appear with this specificity in the CRR text. Firms migrating from CRR governance should not rely on the 1-year / 3-year split carrying forward.

#### When a new valuation is **permitted but not required** (Art. 124D(6))

!!! quote "Art. 124D(6)"
    If modifications are made to the property that unequivocally increase its value, the institution may obtain an updated valuation to confirm the increase in value.

Paragraph (6) is an optional uplift channel — firms **may** (not shall) revalue upwards when physical property modifications (extension, refurbishment, change of use with planning consent) unequivocally raise market value. The conservative default is to retain the pre-modification qualifying valuation until the next trigger in (5) fires. If the firm exercises the (6) option, the new valuation must still meet Art. 124D(8)(a)–(d).

#### Clock-reset rule after a (5)(b) market-decline revaluation (Art. 124D(7))

!!! quote "Art. 124D(7)"
    If an institution has revalued the property in accordance with point (b) of paragraph 5, it may use the date of that valuation, or the date of the previous qualifying valuation that was not obtained in accordance with point (b) of paragraph 5, to calculate whether it has to obtain an updated valuation in accordance with points (c) or (d) of paragraph 5.

Paragraph (7) gives institutions optionality when the 3-year (c) or 5-year (d) clock would be reset by a market-decline revaluation under (5)(b). Without this relief, a firm that revalues a property downwards in response to a market shock would be forced to re-value *again* three or five years after the reactive date, potentially during another stressed period. Paragraph (7) allows the clock to continue running from the last **routine** (non-5(b)) qualifying valuation — a firm can elect whichever date yields the more prudent schedule. The choice is **per-exposure**, not portfolio-wide, and once the (c) or (d) trigger fires the new valuation becomes the anchor for all subsequent paragraph-5 calculations.

### Self-Build Valuation (Art. 124D(9) and 124D(10))

!!! quote "Art. 1.2 — Self-build exposure (PS1/26 Appendix 1 p. 27)"
    **self-build exposure** means a residential real estate exposure secured by property or land that has been acquired or held for development and construction purposes and that meets the following criteria:

    (1) the property does not, or will not, have more than four residential housing units; and

    (2) the property will be the borrower's primary residence.

Three elements of the definition matter for scope: (a) **residential only** — a mixed-use or purely commercial development cannot be a self-build exposure, so the Art. 124D(9)/(10) land-value floor is unavailable to CRE; (b) **≤ 4 housing units** — larger residential schemes fall back to the general Art. 124D(3) qualifying-valuation rule without the 0.8 self-build discount; and (c) **primary residence** — buy-to-let self-builds, second-homes, and developer-for-sale exposures are excluded. A self-build exposure is the sole category under Art. 124A(1)(a)(iii) that lets an exposure secured by land *held for development and construction* qualify as regulatory RE **before** construction is complete — the other two gates in Art. 124A(1)(a)(i)/(ii) both require finished property. The valuation anchor under Art. 124D(9)/(10) departs from the pure qualifying-valuation rule because there may be no finished building to value at origination.

!!! quote "Art. 124D(9) — Self-build at origination (or between revaluations)"
    Where an exposure is a self-build exposure, the value of the property shall, subject to paragraph 10, be the higher of:

    (a) the underlying land value obtained by the institution when the institution issued a new mortgage loan for the purchase of the property **before construction began**; and

    (b) the most recent qualifying valuation of the property multiplied by **0.8**.

!!! quote "Art. 124D(10) — Self-build after an Art. 124D(5)(a)/(b) revaluation"
    Where an institution is required to obtain an updated valuation for a self-build exposure in accordance with points (a) or (b) of paragraph 5, the value of the property shall be:

    (a) where an updated estimate of the underlying land value is **not available**, the updated property valuation multiplied by **0.8**; or

    (b) where an updated estimate of the underlying land value **is available**, the higher of:

    &nbsp;&nbsp;&nbsp;&nbsp;(i) the updated property valuation multiplied by **0.8**; and

    &nbsp;&nbsp;&nbsp;&nbsp;(ii) the updated estimate of the underlying land value.

| Lifecycle stage | Property value = | Floor mechanism |
|-----------------|------------------|-----------------|
| Origination (Art. 124D(9)) | max( land_value_at_origination , 0.8 × latest_qualifying_valuation ) | Pre-construction land anchor prevents over-reliance on projected build value |
| After (5)(a)/(b) revaluation, no new land estimate (Art. 124D(10)(a)) | 0.8 × updated_property_valuation | Haircut-only — institution has no fresh land comparable |
| After (5)(a)/(b) revaluation, with updated land estimate (Art. 124D(10)(b)) | max( 0.8 × updated_property_valuation , updated_land_value ) | Both anchors refreshed; floor remains the higher of the two |

The **0.8 multiplier** is the key prudential brake: it guarantees that at least a 20% value buffer is held over the current "completed" valuation until the loan matures or the property is sold, reflecting the residual construction / permitting / market-absorption risk that remains even after the build is complete.

!!! warning "No analogous CRR provision"
    CRR Art. 125/126 did not contain a self-build valuation formula. Self-build exposures under CRR were valued using the general "prudently conservative mortgage lending value" standard inherited from Art. 229. Art. 124D(9)–(10) is new regulatory drafting and effective from 1 January 2027.

### Transitional Rule — Pre-2027 Exposures (Art. 124D(11))

!!! quote "Art. 124D(11)"
    For the purposes of paragraph 3 in relation to exposures incurred before 1 January 2027:

    (a) paragraph 4 shall be read as if it was in force from the time the exposure was incurred;

    (b) where one or more of the following circumstances applies:

    &nbsp;&nbsp;&nbsp;&nbsp;(i) it is not reasonably practicable for the institution to identify a valuation obtained in accordance with paragraph 4;

    &nbsp;&nbsp;&nbsp;&nbsp;(ii) the amount of the loan is more than GBP 2,600,000 or 5% of the own funds of the institution, and three years have passed since a valuation was obtained in accordance with paragraph 4; or

    &nbsp;&nbsp;&nbsp;&nbsp;(iii) five years have passed since a valuation was obtained in accordance with paragraph 4,

    the most recent valuation obtained by the institution before 1 January 2027 shall be a qualifying valuation.

| Circumstance for pre-2027 exposures | Qualifying valuation = |
|-------------------------------------|------------------------|
| Art. 124D(11)(b)(i) — Paragraph-4 valuation is **not reasonably practicable to identify** | Most recent pre-2027 valuation held by the institution. |
| Art. 124D(11)(b)(ii) — Loan > GBP 2.6m (or 5% own funds) **and** 3 years since any paragraph-4 valuation | Most recent pre-2027 valuation held by the institution. |
| Art. 124D(11)(b)(iii) — 5 years since any paragraph-4 valuation | Most recent pre-2027 valuation held by the institution. |
| Otherwise | Paragraph-4 valuation deemed to apply from the date the exposure was incurred (Art. 124D(11)(a)). |

Paragraph (11) is the **grandfathering bridge** for legacy portfolios. Without it, every pre-2027 real-estate exposure would lack a "paragraph-4 valuation" on day one of the new regime and would be forced to Art. 124J (other RE) until the institution obtained a fresh valuation. Instead, Art. 124D(11)(a) deems the old valuation to have been obtained under paragraph 4 retrospectively, and (11)(b) provides three escape hatches where the institution can substitute the most recent pre-2027 valuation outright. Once the 3-year (c) / 5-year (d) clocks in paragraph (5) tick over *after* 1 January 2027, the transitional relief lapses and the firm must revalue to the forward-looking Art. 124D standard.

!!! info "Interaction with the Art. 124D(8) quality conditions"
    Art. 124D(11) deems a pre-2027 valuation to be a *qualifying* valuation, but the quality conditions in Art. 124D(8)(a)–(d) apply to any valuation that the firm relies on. Where a pre-2027 valuation was obviously substandard (e.g., a drive-by indexation with no valuer sign-off, or a purchase price exceeded by an origination valuation), firms should expect supervisory challenge under Art. 124D(8) even though paragraph (11) ostensibly accepts the valuation on date-basis grounds.

### Implementation Status

!!! warning "Revaluation triggers and self-build formula are firm-side governance, not calculator logic"
    The RWA calculator consumes a single property value per RE exposure (input field `re_split_property_value`, or legacy `property_value`) and applies it as the Art. 124C LTV denominator. **No field in the current input schema distinguishes** between:

    - Origination valuation vs. most recent revaluation
    - Independent-valuer vs. statistical-method source
    - Self-build vs. finished-property valuation
    - Pre-2027 (transitional) vs. post-2027 (paragraph-4) valuations

    The firm's valuation-governance process is expected to ensure that the `property_value` supplied to the calculator **is** the Art. 124D-compliant qualifying valuation (including: the 0.8 self-build haircut applied upstream, the revaluation cadence respected, and the pre-2027 grandfathering applied where relevant). The calculator does not validate Art. 124D compliance — it treats the supplied value as already qualifying.

    Firms failing any Art. 124D paragraph should either (a) set `is_qualifying_re = False` to route the exposure to Art. 124J, or (b) use the most recent defensible valuation floored by the Art. 124D(9)/(10) self-build formula where applicable. No dedicated input flag captures "Art. 124D non-compliance" directly.

### CRR Comparison

Legacy CRR had no single "Art. 124D". Valuation obligations were spread across:

- **Art. 208(3) CRR** — annual (CRE) / 3-year (RRE) monitoring cadence and statistical-method permission
- **Art. 229 CRR** — "prudently conservative mortgage lending value" definition (commercial valuers)
- **Art. 125(2)(a) CRR / Art. 126(2)(a) CRR** — origination valuation requirement embedded inside the residential / commercial RE criteria

The Basel 3.1 consolidation under Art. 124D: (a) aligns residential and commercial revaluation cadence, (b) introduces the explicit **GBP 2.6m / 5% own funds** large-exposure trigger (no CRR analogue), (c) introduces the explicit **>10% market-decline** trigger with a clock-reset option (Art. 124D(7)), (d) codifies the self-build valuation floor, and (e) provides express grandfathering via Art. 124D(11). The 5-year ceiling (Art. 124D(5)(d)) is **tighter** than legacy CRR's 3-year residential cadence for the subset of exposures below the large-exposure threshold — but **looser** for commercial exposures below that threshold, which under CRR required annual monitoring.

See the [CRR Residential Mortgage spec](../crr/sa-risk-weights.md#residential-mortgage-exposures-crr-art-125) and [CRR Commercial RE spec](../crr/sa-risk-weights.md#commercial-real-estate-crr-art-126) for the pre-revocation treatment.

## Real Estate — ADC Exposures (Art. 124K)

ADC (Acquisition, Development, and Construction) exposures are loans to corporates or SPEs
financing land acquisition for development and construction, or financing development and
construction of residential or commercial real estate. ADC exposures are explicitly excluded
from the regulatory real estate framework (Art. 124A) and receive standalone treatment.

**Regulatory Reference:** PRA PS1/26 Art. 124K (p.58), Glossary definition (p.3)

### Risk Weights

| Scenario | Risk Weight | Conditions | Reference |
|----------|-------------|------------|-----------|
| Standard (non-qualifying) ADC | **150%** | Default for all ADC exposures | Art. 124K(1) |
| Qualifying residential ADC | **100%** | Residential RE only, subject to both conditions below | Art. 124K(2) |

### Qualifying Conditions for 100% (Art. 124K(2))

The reduced 100% risk weight is available **only** for ADC exposures financing land
acquisition for residential RE development/construction, or financing residential RE
development/construction. **Both** of the following must be met:

**(a) Prudent underwriting** (Art. 124K(2)(a)):

- The exposure is subject to prudent underwriting standards, including for the valuation of
  any real estate used as security for the exposure.

**(b) At least one of** (Art. 124K(2)(b)):

| Condition | Requirement |
|-----------|-------------|
| **(b)(i)** Pre-sales/pre-leases | Legally binding pre-sale or pre-lease contracts, where the purchaser/tenant has made a **substantial cash deposit subject to forfeiture** if the contract is terminated, amount to a **significant portion** of total contracts |
| **(b)(ii)** Borrower equity at risk | The borrower has **substantial equity at risk** |

!!! info "Key Restrictions"
    - **Residential only:** The 100% concession is not available for commercial ADC exposures.
      Commercial ADC always receives 150%.
    - **Corporate/SPE obligors:** ADC exposures are defined as loans to corporates or SPEs —
      natural persons cannot have ADC exposures per the PRA glossary definition.
    - **No regulatory RE treatment:** ADC exposures cannot qualify for LTV-based loan-splitting
      (Art. 124F–124H) or income-producing tables (Art. 124I) regardless of collateral quality.

### CRR Comparison

Under current UK CRR (pre-2027), Art. 128 (high-risk items including speculative immovable
property financing) was omitted by SI 2021/1078 effective 1 Jan 2022. Without Art. 128,
ADC-type exposures fall to standard corporate treatment (100% unrated). Basel 3.1 Art. 124K
re-introduces explicit ADC treatment at a higher 150% default, with a 100% concession for
qualifying residential exposures.

See also: [CRR ADC treatment](../crr/sa-risk-weights.md#adc-exposures-art-124k)

### Implementation

The calculator uses two input fields:

| Field | Type | Description |
|-------|------|-------------|
| `is_adc` | Boolean | Flags the exposure as ADC — routes to Art. 124K treatment, bypassing all RE LTV-band logic. Supplied on the **collateral** row (any-True across every real-estate pledge linked to the exposure, at any level) or derived from the loan/facility `is_under_construction` flag or a development-finance `product_type`; all three sit behind the Glossary's corporate / SPE gate |
| `is_presold` | Boolean | Supplied on the **collateral** row: attests Art. 124K(2) condition (a) and limb (b)(i) — reduces a residential ADC exposure's RW from 150% to 100% |

**Code:** `b31_adc_rw_expr()` in `engine/sa/b31_risk_weight_tables.py` dispatches on `is_presold`.
ADC sits at priority 4 in the Basel 3.1 SA when-chain (`engine/sa/calculator.py`), after
subordinated debt but before all other RE branches — `is_adc=True` overrides any LTV-based
or income-producing treatment.

!!! warning "Qualifying assessment is external"
    The calculator does not validate whether Art. 124K(2) conditions are met. The reporting
    institution must pre-evaluate prudent underwriting standards and the pre-sale /
    pre-lease threshold, then set `is_presold = True` accordingly. PRA does not define
    quantitative thresholds for "substantial" or "significant portion" — these are
    institution-level judgements subject to supervisory review.

!!! note "Limb (b)(ii) — substantial equity at risk — has no input"
    No field attests "the borrower has substantial equity at risk", so a residential ADC
    exposure qualifying only through that limb stays at the conservative 150%.

Before review RE-01 / RE-02 (2026-11) the collateral `is_adc` / `is_presold` flags were
read by nothing: a corporate development loan flagged ADC only on its property was
loan-split onto Art. 124F (20% on the secured part — 100,000 instead of 750,000 on a
500,000 loan), and Art. 124K(2) could not be reached at all.

### Key Scenarios

| ID | Scenario | is_adc | is_presold | Expected RW | Reference |
|----|----------|--------|------------|-------------|-----------|
| B31-A12 | Standard ADC exposure | True | False | 150% | Art. 124K(1) |
| B31-A13 | Qualifying residential ADC (pre-sold) | True | True | 100% | Art. 124K(2) |
| B31-A14 | ADC overrides RE LTV treatment | True | False | 150% | Art. 124K(1) priority |

---

## Real Estate — LTV Definition (Art. 124C)

Art. 124C defines the regulatory loan-to-value ratio used for all LTV-based real estate
risk weights (Art. 124G income-producing residential and Art. 124I income-producing
commercial). This definition also underpins the loan-splitting threshold calculations
in Art. 124F (residential) and Art. 124H (commercial).

**Regulatory Reference:** PRA PS1/26 Art. 124C (p.52)

### LTV Formula (Art. 124C(1))

```
LTV = loan_amount / property_value
```

Where:
- `loan_amount` is defined per Art. 124C(2)–(3)
- `property_value` is determined per Art. 124D (see [Valuation Requirements](#valuation-requirements-art-124d))

### Loan Amount — Numerator (Art. 124C(2))

The loan amount includes:

| Component | Included | Reference |
|-----------|----------|-----------|
| Outstanding loan balance | Yes | Art. 124C(2) |
| Undrawn committed amount of the mortgage loan | Yes | Art. 124C(2) |
| Credit risk adjustments and other own-funds reductions | **No** — excluded | Art. 124C(2) |
| Funded or unfunded credit protection | **No** — excluded | Art. 124C(2) |
| Pledged deposit accounts (on-balance-sheet netting) | **Exception** — may be deducted | Art. 124C(2) |

The single exception to the "no CRM" rule: pledged deposit accounts with the lending
institution that meet **all** requirements for on-balance-sheet netting (Credit Risk
Mitigation Part) AND have been unconditionally and irrevocably pledged for the sole
purpose of loan repayment. These may reduce the loan amount in the LTV numerator.

### Prior Charges Stacking (Art. 124C(3))

!!! warning "Critical Classification Rule"
    The loan amount used in the LTV calculation **must include all other loans** secured
    with charges ranking **ahead of** or **pari passu** with the charge securing the
    current exposure. This is the regulatory basis for `prior_charge_ltv` in the
    calculator's input schema.

**Rules:**

1. **Identify all charges on the property** — any loan secured by a charge that ranks
   in priority ahead of the institution's charge, or ranks pari passu, must be added
   to the numerator.
2. **Insufficient ranking information** — where there is insufficient information to
   determine the ranking of other charges, the institution **must treat** those charges
   as pari passu with its own charge. This is a conservative assumption that increases
   the reported LTV.
3. **Effect on risk weights** — prior charge stacking increases LTV, which:
   - Pushes whole-loan exposures (Art. 124G/124I) into higher risk weight bands
   - Reduces the effective loan-splitting threshold (Art. 124F(2)/124H junior charges)
   - May trigger the 1.25× junior charge multiplier (Art. 124G(2)/124I(3))

**Example:**

```
Property value:             £400,000
Institution's own loan:     £200,000 (outstanding) + £20,000 (undrawn committed)
Senior charge (other lender): £100,000

LTV = (£200,000 + £20,000 + £100,000) / £400,000 = 80%
    (without prior charge stacking: LTV = £220,000 / £400,000 = 55%)
```

### Property Value — Denominator (Art. 124C(4))

The property value is determined in accordance with Art. 124D
([Valuation Requirements](#valuation-requirements-art-124d) above).

### Implementation

The calculator uses two input fields to implement Art. 124C:

| Field | Type | Description | Reference |
|-------|------|-------------|-----------|
| `property_ltv` | Float64 | The fully-stacked LTV ratio incorporating all Art. 124C components (including prior charges per para. 3) | Art. 124C(1)–(4) |
| `prior_charge_ltv` | Float64 | Legacy aggregate. Without ranked amounts, SA conservatively treats the aggregate as external and senior. | Art. 124C(3), Art. 124F(2) |
| `external_prior_charge_amount`, `own_prior_charge_amount`, `external_pari_passu_amount`, `own_pari_passu_amount` | Float64 | Other claims, in property currency. Their sum enters stacked LTV. Only external senior debt attracts the whole-loan junior rates. General RRE/CRE subtract the external senior amount from the 55% band, then subtract the external share of the equal-ranking pool applied to the band after all senior claims. | Arts. 124C, 124F(2), 124G(2), 124H(2), 124I(3) |

The reporting institution is responsible for computing the stacked LTV externally:
the calculator consumes the pre-computed `property_ltv` value and assumes it already
incorporates Art. 124C(2)–(3) components. Where a property is linked with a
`market_value` but no `property_ltv`, the hierarchy stage **derives** the LTV
(`engine/hierarchy/re_ltv.py`) as the Art. 124C(2) amount of the loan — drawn plus
accrued interest plus undrawn committed amount — over the property value, plus
`prior_charge_ltv` (Art. 124C(3)); a facility or counterparty pledge uses the total
of every exposure it secures. A `RE006` warning reports the substitution. Where
neither a linked property nor an LTV exists, the exposure is not treated as real
estate at all (see *Evidence of security* below). The separate `prior_charge_ltv` field
enables the calculator to determine the junior charge effect on the loan-splitting
threshold (55% of property value for both RRE under Art. 124F(1) and CRE under
Art. 124H(1)).

#### One property securing several loans (`collateral_links`, review CL-13 / P1.450)

Art. 124C(3) puts every loan secured by a pari passu (or prior) charge into each
exposure's LTV, and Art. 124 and 124F–124L weight **each** exposure the property
secures. Where one `real_estate` item is spread over several beneficiaries by
`collateral_links` (and `enable_collateral_link_splitting` is on), the hierarchy stage
(`engine/hierarchy/re_links.py`) builds the view its property enrichment reads with one
row per link, replacing the item row's own beneficiary:

- every linked loan takes the property's attributes and flags (type, Art. 124A
  qualifying, ADC / pre-sold, income dependence, prior charges, a supplied LTV), so a
  linked loan of an ADC, materially-dependent or non-qualifying property takes Art.
  124K / 124G / 124I / 124J as the item's own beneficiary does;
- each takes a share of the value pro rata to its Art. 124C(2) amount, capped by the
  link's `max_pledge_amount`; the shares never sum above the value;
- the derived LTV is therefore (all the loans the item secures + `prior_charge_ltv` ×
  value) / value on every linked loan. A supplied `property_ltv` is not re-derived: it
  reaches every linked loan unchanged and the 20% part is 55% / that LTV of each loan,
  so supply the pooled figure;
- a loan linked to two items takes one item's single-valued attributes (type, Art. 124A
  qualifying, income dependence, prior charges, a supplied LTV): at the most specific
  level, the first listed in the collateral table, one carrying a `property_ltv` first —
  the rule for two collateral rows naming one loan. Its share of value, derived LTV and the non-qualifying / ADC flags read
  every item. The order is fixed, so every run gives the same answer;
- a linked mortgage's share of the house takes it out of the obligor's Art.
  123A(1)(b)(ii) aggregate ("excluding all residential real estate exposures"), so a loan
  of the same obligor that no link names can fall within GBP 880,000 and become regulatory
  retail at 75% (Art. 123(3)(b)) — measured: a 50,000 loan beside 400,000 and 900,000
  mortgages linked to a 1,500,000 house moves from 100% to 75%;
- a link to a contingent says `contingent`, and the contingent's share is measured on
  its undrawn committed amount (Art. 124C(2));
- the same linked value sets the IRB retail-mortgage class (the classifier's mortgage
  flag reads it), and each linked IRB row's output-floor SA-equivalent is the weight
  above;
- the CRM stage ranks a link's beneficiaries by their SA risk weight, which now reflects
  the property, so financial collateral linked beside a property may be allocated to
  different loans (a second-order effect, not measured).

The **firm's own charges** on a property, as this measures them, are the exposures one
item secures — its link set (and, without links, the exposures a facility or
counterparty pledge secures) — measured from those exposures' Art. 124C(2) amounts;
`prior_charge_ltv` carries only the other charges and is shared with the value. A link
carries no ranking, so the link set is one pari passu pool: a junior loan of the firm's
own enters a senior one's LTV too, which is conservative for the senior loan. The Art.
124F(1)(a) / 124H(1)(a) 55% part is shared the same way: with a derived LTV each loan's
part is 55% of its share of the value, so the parts sum to at most 55% of the value.
Art. 124F(2) / 124H(2) reduce the band only for charges *not* held by the institution and
do not say how the institution's own exposures share it; the pro-rata, never-double-counted
reading is the owner-approved convention (P1.450). Whether P1.449's proposed own-prior
and own-pari-passu input amounts replace or refine this measured definition is open.

```
Natural person, LN_A 100,000; LN_B 100,000 + 20,000 interest; one property 300,000
linked to both.  LTV = 220,000 / 300,000 = 0.7333 on both loans.
Shares: 136,364 / 163,636.  20% part = 55% x share = 75,000 / 90,000 (75% of each).
RW = 0.75 x 20% + 0.25 x 75% (Art. 124L(1)(a)) = 33.75%.  RWA 74,250.
Before: LN_A 20% on its own loan, LN_B other retail 100% with RE005; RWA 140,000.

A-IRB, the same loans as TERM_LOAN products, plus an unlinked 50,000 loan:
LN_B moves from corporate to retail_mortgage; U-TREA 98,128 -> 73,757;
S-TREA 190,000 -> 124,250 (SA-equivalents 33,750 + 40,500 + 50,000);
the floor stops binding; post-floor total 107,538 -> 73,757.
```

!!! info "Relationship between `property_ltv` and `prior_charge_ltv`"
    - `property_ltv` = total regulatory LTV including all prior charges (the single
      number used for risk weight band lookup in Art. 124G/124I tables)
    - `prior_charge_ltv` = the LTV contribution of prior/pari passu charges only (used
      to reduce the **55% of property value** secured threshold under Art. 124F(2) (RRE)
      and Art. 124H(2) (CRE) junior charge treatment — note both classes share the same
      55% threshold; the difference is the secured-portion **risk weight** (20% RRE per
      Art. 124F(1)(a), 60% CRE per Art. 124H(1)(a)))
    - A first-charge exposure has `prior_charge_ltv = 0.0`
    - An exposure behind a senior lien has `prior_charge_ltv > 0.0`

### Evidence of security (review CL-08 / RE-10)

A real-estate risk weight needs evidence that the exposure is "secured by a charge on
immovable property" (PS1/26 Glossary, *real estate exposure*): a linked property (at any
level, with or without a value), or an LTV. A mortgage `product_type` alone is not evidence.

| Situation | Treatment |
|-----------|-----------|
| Valued property, `property_ltv` supplied | LTV as supplied (unchanged) |
| Valued property, no `property_ltv` | LTV derived (above), `RE006` |
| `ltv` on the loan row, no collateral link | LTV as supplied (now also when a collateral file exists that does not link to the loan) |
| Property data but no value and no LTV | Art. 124J — Art. 124A(1)(d) cannot be met |
| Mortgage label only (no property, no LTV) | Standardised Approach: the counterparty's class (e.g. regulatory retail 75%), `RE005`. IRB rows keep their IRB class; their Standardised-equivalent (output-floor) weight is the counterparty-class weight |

Before this, a null LTV was filled to 100% here (Art. 124F at 44.75% for a natural
person) whatever the loan and the property were.

---

## Real Estate — Material Dependency Classification (Art. 124E)

Art. 124E defines the test that routes residential and commercial real estate exposures
between two treatment tracks:

- **Not materially dependent** on property cash flows → loan-splitting (Art. 124F for
  residential, Art. 124H for commercial)
- **Materially dependent** on property cash flows → whole-loan LTV-band tables
  (Art. 124G Table 6B for residential, Art. 124I for commercial)

This classification is a Basel 3.1 addition with no CRR equivalent. Under CRR, the
loan-splitting / whole-loan distinction was less formally defined and did not include
quantitative thresholds such as the three-property limit.

### Residential RE — Default and Exceptions (Art. 124E(1))

A residential RE exposure is **materially dependent by default**. It is classified as
**not** materially dependent only if it falls into one of five exceptions:

| Exception | Condition | Reference |
|-----------|-----------|-----------|
| **(a) Primary residence** | Exposure to one or more natural persons, secured by a single property that is the obligor's primary residence | Art. 124E(1)(a) |
| **(b) Three-property limit** | Exposure to one or more natural persons that individually meet the three-property limit (para 2) | Art. 124E(1)(b) |
| **(c) SPE with guarantor** | Exposure to an entity created specifically to finance/operate immovable property, where one or more natural persons act as guarantor, receive sole economic benefit, and the entity meets the three-property limit (para 3) | Art. 124E(1)(c) |
| **(d) Social housing** | Exposure to a UK-regulated public housing company or not-for-profit association that exists to serve social purposes and offer tenants long-term housing | Art. 124E(1)(d) |
| **(e) Cooperative/association** | Exposure to an association or cooperative of natural persons that exists solely to grant members use of a primary residence in the securing property | Art. 124E(1)(e) |

!!! info "Three-Property Limit — Natural Persons (Art. 124E(2))"
    A natural person meets the three-property limit if they have **no more than three
    qualifying properties**. A qualifying property is one that:

    1. Is residential real estate
    2. Is **not** the natural person's primary residence
    3. Is security for a residential RE exposure to either:
        - (a) the natural person directly, or
        - (b) an SPE that the natural person guarantees and from which they receive the
          economic benefit

    Properties are counted **across all lenders**, not just the institution assessing the
    exposure.

!!! info "Three-Property Limit — SPE Entities (Art. 124E(3))"
    An SPE entity meets the three-property limit if **all** of the following are satisfied:

    1. The entity has no more than three qualifying residential properties (excluding the
       guarantor's primary residence) securing RE exposures to the entity, across all lenders
    2. The same guarantor(s) stand behind all residential RE exposures to the entity,
       regardless of lender
    3. Each guarantor individually meets the natural person three-property limit (para 2)

!!! warning "Housing Unit Counting (Art. 124E(4))"
    Each separate housing unit counts as an **individual property**, even where multiple
    units are secured by a single charge. A block of four flats under one charge = four
    properties for the three-property count. This is material for multi-unit buy-to-let
    portfolios.

!!! info "Exceptions (a) and (b) are independent (P1.473)"
    A natural person over the three-property limit fails exception (b) only. The exposure
    secured by their **single primary residence** still meets exception (a) and stays off
    the materially-dependent track — Art. 124F rather than Art. 124G, or for a
    non-qualifying ("other") residential exposure Art. 124J(2) rather than Art. 124J(1)
    150% — and the primary residence is never one of the qualifying properties
    counted under (b). The engine reads the count from counterparty
    `qualifying_property_count` (primary residence excluded, all lenders, each housing
    unit counted) and the exception from real-estate collateral `is_primary_residence`:
    exactly one linked residential property, flagged `True` (null is not an attestation;
    a commercial property is decided by Art. 124E(6), never by exception (a)). An explicit
    `is_income_producing = True` still wins.

    The exception moves RWA both ways:

    - **Down** on a first charge (Art. 124G → Art. 124F), on other RRE (Art. 124J(1)
      150% → Art. 124J(2)), on a **defaulted** exposure (Art. 127(1)(a) 150% →
      Art. 127(3) 100%: "a residential real estate exposure which is a defaulted
      exposure and is not materially dependent ... shall be assigned a risk weight of
      100%"), and on a natural person whose exposure is not already in a real-estate
      class — a sole trader booked `corporate`, for example. That exposure becomes a
      loan-split candidate, so **one input row becomes two legs**: a `_sec` leg on the
      real-estate class and a `_res` leg on the original class.
    - **Up** on a junior charge whose prior charges use up the Art. 124F(2)(a) 20% band.

    A `retail_mortgage` row is priced within the row and keeps one row. See
    [hierarchy & classification](../common/hierarchy-classification.md#art-124e-three-property-limit-for-materially-dependent).

### Reassessment Triggers — Residential RE (Art. 124E(5))

Art. 124E(5) imposes both a **mandatory reassessment trigger** and a **discretionary
update right**, and pairs the update right with an anti-gaming proviso.

!!! quote "Art. 124E(5) (PS1/26 Appendix 1, p. 54–55)"
    An institution **shall reassess** whether a residential real estate exposure meets any
    of the conditions of paragraph 1 when it issues a **new loan secured by residential real
    estate to the obligor (including for the purpose of replacing an existing loan to the
    obligor)**. An institution **may update** its assessment of whether a residential real
    estate exposure meets any of the conditions of paragraph 1 at other times, provided
    **new information is gathered and used in a consistent way across its portfolio and
    updates are not applied selectively in order to reduce own funds requirements**.

| Sentence | Voice | Scope | Effect |
|----------|-------|-------|--------|
| **First (mandatory)** | `shall reassess` | Any new residential-RE-secured loan to the same obligor — including replacement loans | Re-run Art. 124E(1)–(4) classification against the updated obligor-level exposure profile |
| **Second (discretionary + anti-gaming)** | `may update` | Any other time | Permitted only if (i) new information is gathered *and* (ii) applied consistently portfolio-wide; reassessment triggered *selectively* to reduce own-funds requirements is prohibited |

!!! warning "Obligor-level, not property-level"
    The mandatory trigger fires on any new residential-RE-secured loan to the **same
    obligor**, even if the new loan is secured by a different property. A borrower adding
    a second buy-to-let RRE loan at a different address still triggers reassessment of
    every existing RRE exposure to that borrower, because the three-property count in
    Art. 124E(2) is obligor-scoped.

### Commercial RE — Own-Use Test (Art. 124E(6))

A commercial RE exposure is **materially dependent by default**. The sole exception:
each property securing the exposure is **predominantly used by the borrower for its own
business purpose**, where the business purpose does **not** include generating income from
the property via rental agreements.

### Reassessment Trigger — Commercial RE (Art. 124E(7))

!!! quote "Art. 124E(7) (PS1/26 Appendix 1, p. 55)"
    An institution **shall reassess at least annually** whether the commercial real estate
    exposure is materially dependent on the cash-flows generated by the property.

Unlike residential RE where the mandatory trigger is event-driven (new loan to obligor),
commercial RE reassessment is **time-driven** with a minimum 12-month cadence. The
own-use determination under Art. 124E(6) can shift as tenancy structures, lease
agreements, or borrower business models change; annual reassessment ensures a commercial
RE exposure routed to Art. 124H (loan-splitting) does not silently stay there after the
own-use premise no longer holds.

!!! info "Reassessment cadence contrast"
    - **Residential RE (Art. 124E(5))** — mandatory on new loan to obligor; optional at other times subject to anti-gaming proviso.
    - **Commercial RE (Art. 124E(7))** — mandatory at least annually; no anti-gaming proviso (the annual minimum already prevents selective timing).

### Implementation

The material dependency classification is an **input-driven flag**: institutions determine
material dependency upstream and supply it via `is_income_producing` on the collateral
record (or `has_income_cover` on the loan / contingent row for property data carried
there; a value the hierarchy reads from a linked collateral row wins — see *Which
property rows are read* below). The flag is **tri-state** — the loader no longer
defaults it, so an unreported flag reaches the engine as `null`, meaning *not assessed*
(P1.262).

| Input Field | Maps To | Values |
|-------------|---------|--------|
| `is_income_producing` | Art. 124E material dependency | `True` = materially dependent (whole-loan Art. 124G / 124I, Art. 124J(1)); `False` = not materially dependent (loan-splitting Art. 124F / 124H, Art. 124H(3)); `null` = not assessed — resolved by the Art. 124E default below |

Because Art. 124E makes dependence the **default**, the classifier
(`engine/classify/re_dependence.py`, Feature `re_unassessed_material_dependence_is_dependent`)
resolves a `null` flag as follows:

| Security on the exposure | Obligor | `null` resolves to | Why | Warning |
|--------------------------|---------|--------------------|-----|---------|
| Commercial only (`property_type` commercial) | any | **materially dependent** | Art. 124E(6) has no obligor exception, only the own-business-use attestation | `RE007` |
| Property with no `property_type` (commercial by value only) | neither a natural person nor social housing | **materially dependent** | dependent whichever paragraph applies: Art. 124E(6) if commercial, Art. 124E(1) if residential (no exception can cover this obligor) | `RE007` |
| Property with no `property_type` (commercial by value only) | natural person or social housing | not dependent | the type is unknown, and an Art. 124E(1) exception can apply if the property is residential — kept not dependent (review round 9; the reading is an owner decision, P1.537) | `RE008` |
| Any security, on an exposure the classifier flags ADC (`is_adc`) | any (`is_adc` needs a corporate) | not dependent, as before P1.262 | Art. 124E does not govern an ADC exposure (Art. 124A(1)); Art. 124K weights it whatever its dependence (review round 11) | — |
| Property typed `adc` (or any type other than residential / commercial), with `is_adc` unset | any | not dependent, as before P1.262 | an ADC exposure is not a regulatory real estate exposure (Art. 124A(1)) and takes Art. 124K, so neither paragraph of Art. 124E is its rule (review round 10; see *Known residuals*). Only where the type reaches the exposure: pledged to a contingent it arrives untyped and takes the untyped rows above (P1.527) | — |
| Residential only | neither a natural person nor social housing | **materially dependent** | only Art. 124E(1)(c) (property SPV guaranteed by natural persons) or (e) (cooperative) could apply, and neither has an input carrier | `RE007` |
| Residential only | social housing (`is_social_housing`) | not dependent | exception (d) | — |
| Residential only | natural person, `qualifying_property_count` <= 3 | not dependent | exception (b) | — |
| Residential only | natural person (flag or entity type), count > 3 | materially dependent | three-property limit breached (P1.142); identified by entity type too since P1.262 review round 12 | — |
| Commercial only (`property_type` commercial) | natural person, count > 3 | **materially dependent** (the Art. 124E(6) default, not the count); an attested `False` stands | the three-property limit is an Art. 124E(1) exception for residential exposures and has no part in Art. 124E(6) (review round 13) | `RE007` |
| Residential only | natural person, single primary residence attested (`is_primary_residence`), whatever the count | not dependent | exception (a) (P1.473) | — |
| Residential only | natural person, count unknown, no primary residence attested | **materially dependent** | neither exception (a) nor (b) is shown, and Art. 124E(1) makes residential real estate dependent "unless" one applies (the strict reading master adopted, 2026-12-01; before it this row was kept not dependent with `RE008`) | `RE007` |
| Residential and commercial (mixed) | any | not dependent | no per-part dependent route yet (see *Known residuals*); not because the null is undecidable | `RE008` |
| Mixed, or property with no `property_type` | natural person, count > 3, no single primary residence | materially dependent | the breach applies to the residential part of mixed security, and to security of unknown type, where a `null` is dependent under either paragraph (review round 13); a breached row is never named by `RE008` | — |
| none | any | not dependent | not a real estate exposure | — |

A natural person is identified by `is_natural_person` **or** a natural-person `entity_type`
(`individual` / `natural_person` / `retail`), because `is_natural_person` is
loader-defaulted to `False`. That holds for the three-property breach too: before
P1.262 it read the flag alone, so an `individual` with the flag unset and four
qualifying properties kept the Art. 124F split where its flagged twin took the
Art. 124G whole-loan weight (review round 12, Basel 3.1 only). The move is **mostly up,
and down behind charges ranking ahead**, where the Art. 124F split was above the Art.
124G(2) weight (mortgage, EAD 400,000; each entity-type figure now equals its flagged
twin's on both trees):

| LTV / prior charges (share of value) | Before (Art. 124F) | Now (Art. 124G) | Direction |
|---|---|---|---|
| 0.75 / none | 165,333.33 | 200,000 (Table 6B 50%) | up |
| 0.70 / 0.50 | 377,142.86 | 200,000 (40% x 1.25) | down 47% |
| 0.90 / 0.50 | 382,222.22 | 300,000 (60% x 1.25) | down |
| 0.60 / 0.20 | 213,333.33 | 175,000 (35% x 1.25) | down |

The junior-charge reductions are the result Art. 124G(2) prescribes for a natural
person above the limit; two pre-existing defects in the "before" figures make them
larger (the Art. 124F(2) share divides by the whole LTV, and the Art. 124L(1)(a) 75%
residual reads `is_natural_person` alone, so the residual took the counterparty 100%;
P1.534). An
A-IRB `retail_mortgage` row's Standardised-equivalent (output-floor) figure moves the
same way, and so does the commercial leg below: see *IRB rows already in a real-estate
class*.

The breach is an exception for **residential** exposures only (review round 13): Art.
124E(1)(b) / (2) is part of the residential test, and a commercial exposure is decided by
Art. 124E(6) alone. It used to be OR-ed onto every row, so it overrode an attested
`False` on commercial property — a flagged natural person's commercial loan at LTV 0.5
took Art. 124I 100% (400,000) instead of Art. 124H(1) 60% (240,000), before P1.262 as
well. Pure commercial security that a `property_type` names commercial now keeps its own
flag (that leg falls to 240,000, the rule's result). The breach still applies to mixed
security, for its residential part, and to property with no `property_type`, where a
`null` is dependent under either paragraph and an attested `False` is resolved as before
P1.262 (dependent). An `individual` with the flag unset and commercial property attested
`False` takes 400,000 at LTV 0.5, not 240,000, because the Art. 124H(1)
natural-person-or-SME choice reads `is_natural_person` alone (see *Known residuals*;
OWNER: P1.534).

An explicit `False` that reaches the exposure (*Which property rows are read*, below) is
the institution's own assessment and stands, apart from the residential breach above;
where it is on residential security to an obligor that is neither a natural person nor
social housing (only exceptions (c) / (e) could support it) the run raises `RE008`.

The resolved flag flows through the pipeline as `has_income_cover` and determines the
risk weight calculation path:

- `False` → Art. 124F loan-splitting (residential) or Art. 124H loan-splitting / 124H(3)
  (commercial)
- `True` → Art. 124G Table 6B whole-loan (residential) or Art. 124I whole-loan (commercial)

A **materially dependent residential** exposure in a non-real-estate class — for
example a corporate's buy-to-let loan — is reclassified whole to `residential_mortgage`
by the RE splitter (`re_split_mode = "whole"`, Feature
`sa_re_split_income_rre_whole_loan_path_applies`), so "the entirety" of it takes
Table 6B (Art. 124G(1)) and it is reported in exposure class Art. 112(1)(i). Before
P1.262 such a row was excluded from the split and stayed at its counterparty weight.
Standardised-Approach rows only — the splitter never touches IRB rows, so their
Standardised-equivalent (output-floor) weight is unchanged by this route. A dependent
commercial exposure whose `property_type` says commercial needs no route: the
`property_type == "commercial"` limb of `is_commercial_re_class` already sends it to
Art. 124I.

**Property with no `property_type`** (review round 9). The property-value allocation
counts a `real_estate` collateral row with no `property_type` as commercial (its value is
the property value less the residential value), and so do the not-dependent loan-split and
the Art. 124J weight; but no weight keyed on `property_type` sees it. A dependent exposure
on such security in a non-real-estate class is therefore reclassified whole to
`commercial_mortgage` and typed commercial by the RE splitter (Feature
`sa_re_split_income_untyped_cre_whole_loan_path_applies`), so "the entirety" of it takes
Art. 124I. Before, it stayed at its counterparty weight — a CQS 1 corporate at 20%, below
every weight Art. 124 gives a dependent exposure. Because the type is unknown, an
unreported flag on it is resolved dependent only for an obligor that is neither a natural
person nor social housing (table above). "No `property_type`" means a **null** type: a
property typed `adc` is commercial by value to the property-value allocation too, but its type
is known and is not real estate in the Art. 124E sense (*Property typed `adc`* below).
Measured through `PipelineOrchestrator`, Basel 3.1 SA, a 400,000 loan on one untyped
property, at LTV 0.5 unless the row says otherwise:

| Obligor | Flag | Before P1.262 | P1.262 round 8 | Now |
|---------|------|---------------|----------------|-----|
| CQS 1 corporate | `null` | 240,000 (Art. 124H(3) 60%) | 80,000 (corporate 20%) | 400,000 (Art. 124I 100%, `RE007`) |
| SME | `null` | 240,000 (Art. 124H(1) 60%) | 340,000 (corporate SME 85%) | 400,000 (Art. 124I 100%, `RE007`) |
| natural person (`retail_mortgage`) | `null` | 80,000 (Art. 124F 20%) | 120,000 (Art. 124G 30%) | 80,000 (Art. 124F 20%, `RE008`) |
| CQS 1 corporate | `True` | 80,000 (corporate 20%) | 80,000 | 400,000 (Art. 124I 100%) |
| CQS 1 corporate | `False` | 240,000 (Art. 124H(3) 60%) | 240,000 | 240,000 |
| CQS 5 corporate | `True` | 600,000 (corporate 150%) | 600,000 | **400,000** (Art. 124I(1) 100%) |
| CQS 5 corporate, LTV 0.9 | `True` | 600,000 | 600,000 | **440,000** (Art. 124I(2) 110%) |
| CQS 5 corporate, LTV 0.7, prior charges 30% of the value | `True` | 600,000 | 600,000 | **500,000** (Art. 124I(3)(b) 125%) |
| CQS 6 corporate | `True` | 600,000 | 600,000 | **400,000** |
| CQS 5 SME | `True` | 600,000 (corporate SME 150%) | 600,000 | **400,000** |
| CQS 6 institution, or an unrated institution weighted 150% | `True` | 600,000 (institution 150%) | 600,000 | **400,000** |
| unrated corporate | `True` | 400,000 (corporate 100%) | 400,000 | 400,000 (440,000 at LTV 0.9) |
| CQS 5 SME, LTV 1.5 | `null` | 468,000 (Art. 124H(1) split) | — | **440,000** (Art. 124I(2) 110%, `RE007`) |

*Direction.* The route **raises** RWA for an obligor weighted below the Art. 124I weight
and **lowers** it — the rows in bold — for an obligor weighted above it: Art. 124I(1)/(2)
assign 100% / 110% "to the entirety of a regulatory commercial real estate exposure that
is materially dependent", and Art. 124I(3) 100% / 125% / 137.5% where charges held by
others rank ahead, with no counterparty term. Two populations fall:

- *An explicit `True` on untyped security of an obligor weighted above the Art. 124I
  weight* — whatever its class: a CQS 5 / 6 corporate or SME, or an institution, at 150%,
  at any LTV (137.5% is the highest Art. 124I weight). Every class Art. 112(2) Table A2
  ranks below real estate is routed (central governments and institutions included, so a
  0% sovereign rises to 400,000). Before P1.262 a `True` on untyped security left the exposure in its
  counterparty class at its own weight; a third comes off at LTV 0.5 (600,000 to
  400,000). The first three such rows are pinned in
  `tests/acceptance/test_p1_262_re_material_dependence_default.py`
  (`TestPropertyWithNoPropertyType`).
- *An unreported flag of an SME weighted 150% above LTV 1.2375*, against the pre-P1.262
  base only: there it took the uncapped Art. 124H(1) split with its 150% class weight on
  the residual part — the same move as on typed commercial security (*Direction of the
  commercial default* below; a CQS 5 SME at LTV 1.5, 468,000 to 440,000). Since P1.496
  that residual part takes the Art. 124L(1)(c) 85%, so the same loan attested not
  dependent is 303,333.33 on the current engine, and the unreported flag's 440,000 is a
  rise from it.

Art. 124I is mandatory for a dependent exposure, so these reductions are the rule, not a
defect. The route is for Standardised-Approach rows only (the splitter never touches IRB
rows), so the Standardised-equivalent (output-floor) weight of IRB rows does not move; an
SA row's fall enters U-TREA and S-TREA alike. No registered portfolio reaches the
explicit-`True` slice (all 65 registered runs measured, before and after).

**Property typed `adc` without `is_adc`** (review round 10). `adc` is a valid
`property_type` (no `DQ006`), and the property-value allocation counts such a row as
commercial by value, exactly as it counts an untyped one. Round 9's untyped test was "commercial
by value and not typed commercial", so it caught these rows too: an unreported flag was
resolved dependent (`RE007`) and a dependent row was routed whole to Art. 124I and retyped
`commercial` — a CQS 5 corporate flagged `True` fell from 600,000 to 400,000 (440,000 at
LTV 0.9) and a CQS 1 corporate with the flag unreported rose from 240,000 to 400,000. Neither
is the rule: under PS1/26 a real estate exposure is a regulatory real estate exposure only
"if it is not an ADC exposure" (Art. 124A(1)), and an ADC exposure takes Art. 124K (150%,
or 100% under Art. 124K(2)). So the untyped test now reads a **null** `property_type` only,
and P1.262 leaves a property typed anything other than residential or commercial exactly
where it was: no Art. 124E default, no dependent whole-loan route, and the pre-P1.262 flag
precedence in the hierarchy (the keep-first row of the most specific level, as for mixed
security; `engine/hierarchy/re_income_flag.py::other_typed_commercial_security_expr`).
Measured through `PipelineOrchestrator` on a 400,000 loan, before P1.262 and now alike:
Basel 3.1 SA — CQS 1 corporate, flag unreported, 240,000 (Art. 124H(3) 60% on the
commercial reading); SME, unreported, 240,000 (Art. 124H(1)); CQS 1 corporate flagged `True`,
80,000 (corporate 20%); CQS 5 corporate flagged `True`, 600,000 at LTV 0.5 and 0.9; CRR —
the counterparty weight (`RE004`). As F-IRB rows their Standardised-equivalent weights and
S-TREA (1,700,000 over the five) are unchanged too. Pinned in
`tests/acceptance/test_p1_262_re_material_dependence_default.py`
(`TestPropertyTypedAdcIsLeftWhereItWas`). That none of them takes Art. 124K is a separate,
pre-existing defect (*Known residuals*). All of this holds for property pledged to an
exposure or a loan. The hierarchy reads no property attribute through a `contingent`
pledge, so a property typed `adc` pledged to a contingent reaches it untyped and IS
resolved and routed as untyped — measured, with the reverse case of a natural person's
`commercial`-typed property, under *Property attributes on a `contingent` pledge*
(*Known residuals*, P1.527).

**An exposure flagged ADC** (review round 11). The same reading covers an exposure the
classifier flags `is_adc` (the collateral row's ADC flag, `is_under_construction` or a
development-finance product, to a corporate): Art. 124E does not govern it, so an
unreported flag reads as not dependent and neither `RE007` nor `RE008` counts it; an
explicit flag stands. Round 10 resolved such a row dependent and counted it in `RE007`
although Art. 124K(1) priced it at 150% either way (a 400,000 loan on residential property
at LTV 0.4, or on commercial property to a CQS 1 corporate at LTV 0.5: 600,000 on both
trees), so the warning told the firm that a default had moved a weight it cannot move.
Pinned in `TestAdcExposureIsOutsideTheMaterialDependenceDefault`; CRR is unchanged
(400,000 each).

CRR is unchanged (the route's Feature is off): the untyped rows fail the Art. 126(2)(d)
rental-coverage test (`RE004`) and keep the counterparty weight. A natural person's
untyped property is priced by its `retail_mortgage` class, which the residential weights
read, so it stays on the residential reading (not routed); the IRB rows' Standardised-
equivalent weight is the counterparty's (the splitter never touches IRB rows) — both
unchanged from before P1.262 and recorded below.

**Direction of the residential default.** Moving an unassessed residential exposure of
an obligor that is neither a natural person nor social housing from the Art. 124F split
to Art. 124G usually **raises** RWA (an unrated corporate at LTV 0.4: 20% to 30%, RWA
80,000 to 120,000 on 400,000), but it **lowers** it wherever the Art. 124F blend —
`cp - (cp - 20%) x s`, with `cp` the Art. 124L counterparty weight and `s` the share of
the loan inside the 20% band — is above the Art. 124G weight. Two populations:

- *High-weight obligors at a high LTV, no prior charge.* A 150% obligor (a CQS 5 / 6
  corporate) at LTV about 0.65 to 1.0: at LTV 0.9 the blend is 70.56% against Table 6B
  60% (RWA 282,222.22 to 240,000).
- *Any obligor weighted above the Art. 124G weight, behind large prior charges.*
  Art. 124F(2)(a) cuts the 20% band by the charges not held by the institution that rank
  ahead, while Art. 124G(2) only multiplies the band weight by 1.25 (LTV above 50%). At a
  whole LTV of 0.8 (Table 6B 50% x 1.25 = 62.5%) the default lowers RWA for an **unrated
  corporate** (100%) once those charges exceed about 33% of the property value, for a
  non-retail SME (85%) about 42%, and for a 75% obligor about 48%. Measured through
  `PipelineOrchestrator` on a 400,000 loan:

  | Obligor | Prior charges (share of value) | Property value | Before (Art. 124F) | After (Art. 124G) | Change |
  |---|---|---|---|---|---|
  | unrated corporate | 40% | 1,000,000 | 280,000 | 250,000 | -10.7% |
  | unrated corporate | 50% | 1,333,333.33 | 346,666.67 | 250,000 | -27.9% |
  | SME (85%) | 40% | 1,000,000 | 242,500 | 250,000 | +3.1% |
  | SME (85%) | 50% | 1,333,333.33 | 296,666.67 | 250,000 | -15.7% |

  CRR is unchanged (Art. 125 35%: 140,000; the SMEs x the Art. 501 factor 0.7619:
  106,666). The route is for Standardised-Approach rows only: an IRB row of the same
  shape is never routed, so its Standardised-equivalent weight (its part of S-TREA)
  keeps the counterparty weight and does not move; an SA row's change enters U-TREA and
  S-TREA alike.

The routing of a residential exposure already flagged dependent (above) lowers RWA for
every obligor weighted above its Table 6B band (an unrated corporate at LTV 0.4: 100% to
30%).

**Direction of the commercial default.** Treating an unassessed commercial exposure as
materially dependent — and, under *Commercial security reads each property* below, one
with a `True` beside a `False` — moves it from Art. 124H to Art. 124I (100% at LTV <= 80%,
110% above). For an obligor that is neither a natural person nor an SME, the `null`
default on security whose `property_type` says commercial never lowers RWA (the whole-loan
route for **untyped** security can: an explicit `True` there lowers RWA for any obligor
weighted above the Art. 124I weight — *Property with no `property_type`* above):
Art. 124H(3) assigns "the higher of: (a) 60%; and (b) the lower of: (i) the risk
weight of the counterparty ...; and (ii) the risk weight that would be assigned to the
exposure under Article 124I if the exposure was materially dependent". Art. 124H(1), for a
natural person or an SME, has no such cap — "(a) the part of the exposure up to 55% of the
value of the property shall be assigned a risk weight of 60%; and (b) the risk weight of
the counterparty shall be assigned to the residual part" — but "in accordance with
Article 124L", and since P1.496 the engine gives that residual part the Art. 124L(1)
weight: 75% for a natural person (limb (a)) or an SME within the retail conditions
(limb (b)), 85% for any other SME (limb (c)), whatever the rating. The split is then at
most 85%, below every Art. 124I weight (100% / 110%, and 100% / 125% / 137.5% under
Art. 124I(3)), so on the current engine treating commercial security as dependent
**never lowers** RWA for an SME or a natural person either (a natural person known by
`entity_type` alone is sent to Art. 124H(3) instead, which is capped at the Art. 124I
weight — P1.534). Against the pre-P1.262 base
it did: the base gave the residual part the SME's class weight, so an SME weighted 150%
(a CQS 5 / 6 rating) with no prior charge was above Art. 124I(2) once LTV > 1.2375
(`60% x 0.55 / LTV + 150% x (1 - 0.55 / LTV) > 110%`). Measured through
`PipelineOrchestrator` on a 400,000 loan (the first three rows pinned in
`tests/acceptance/test_p1_262_re_material_dependence_default.py`); "before P1.262" is
the base, and the last column is the same loan with its property attested not dependent
on the current engine (P1.262 and P1.496):

| Obligor | LTV | Commercial property rows | Before P1.262 (Art. 124H(1)) | Now (Art. 124I) | Attested `False` now (Art. 124H(1)) |
|---|---|---|---|---|---|
| CQS 5 SME | 1.5 | one, unreported | 468,000 | 440,000 (110%, `RE007`) | 303,333.33 |
| CQS 5 SME | 1.5 | two, `False` and `True` | 468,000 | 440,000 | — |
| CQS 6 SME | 2.0 | one, unreported | 501,000 | 440,000 (`RE007`) | 312,500 |
| CQS 5 SME | 1.0 | one, unreported | 402,000 | 440,000 (an increase) | 285,000 |

Prior charges do not change that on the current engine: Art. 124H(2) shrinks the 60% part,
which takes the split towards the 85% at most, and Art. 124I(3) weights 100% / 125% /
137.5%. Against the base they moved the crossover (not separately measured). An IRB SME's
Standardised-equivalent (output-floor) weight follows the same articles and rises with the
default: the F-IRB CQS 5 SME at LTV 1.5 has `sa_rwa` 440,000 with the flag unreported (Art. 124I(2)) against
303,333.33 attested not dependent (the Art. 124H(1) split, limb (c) 85%). The base gave
that row 278,000 either way, and the tree with P1.262 alone 278,000 attested: its
Art. 124H(1) residual read limb (b) 75% on the GBP 880,000 limit alone, which P1.496
corrected to limb (c) for an SME outside a retail pool (*The split `_res` leg (P1.496)*
above). Art. 124E(6) is mandatory, so the SA reduction against the base is the rule, not a
defect. CRR is unchanged.

**IRB rows already in a real-estate class (output floor).** The default changes the flag,
not the class, so an IRB row in `retail_mortgage` takes the dependent weights in its
Standardised-equivalent (S-TREA) figure directly, with no splitter route involved:
commercial security moves from Art. 124H(1) to Art. 124I, and residential security of an
SME (neither a natural person nor social housing) from Art. 124F to Art. 124G. The
Art. 124E default's moves measured on the registered runs (`PipelineOrchestrator`,
before -> after P1.262) are all increases:

| Run | Rows that move (`sa_rwa`) | S-TREA | Floor | Post-floor total |
|---|---|---|---|---|
| `b31/retail-cre` | natural-person and SME retail, shop 200,000 on a 300,000 loan (LTV 1.5): 208,500 -> 330,000 each (124H(1) 69.5% -> 124I 110%) | 581,500 -> 824,500 | binds (x = 60%, OF-ADJ -1,012.50) | 347,887.50 -> 493,687.50 (+145,800) |
| `b31/irb-coverage` | NP commercial 140,875 -> 230,000; SME commercial 165,375 -> 270,000; SME residential 46,708.33 -> 66,500 | 9,288,958.33 -> 9,502,500 | does not bind (threshold 5,009,988.75 -> 5,138,113.75; U-TREA 9,545,749.48) | unchanged |

The rows' own IRB RWEA does not move; on `b31/retail-cre` their `rwa_final` does, by the
floor add-on allocated to them.

The three-property breach changes (review rounds 12 and 13) reach the same figure, in
**both directions**, and no registered run carries the shapes. A natural person by
`entity_type` alone above the limit now takes Art. 124G (round 12). Commercial property
attested not dependent keeps its `False` whatever the count (round 13). Measured on five
A-IRB `retail_mortgage` loans (own LGD 20%, PD 1%, EAD 400,000 each, Basel 3.1;
`TestB31OutputFloorThreePropertyBreach`):

| Row | `sa_rwa` before P1.262 | `sa_rwa` now | Direction |
|---|---|---|---|
| `individual`, flag unset, residential LTV 0.75 | 165,333.33 (Art. 124F) | 200,000 (Art. 124G 50%) | up |
| the same at LTV 0.70 behind prior charges of 0.50 of the value | 377,142.86 (Art. 124F) | 200,000 (Art. 124G 40% x 1.25) | down |
| its `is_natural_person` twin | 200,000 | 200,000 | — |
| `is_natural_person`, commercial LTV 0.5, attested `False` | 400,000 (Art. 124I) | 240,000 (Art. 124H(1) 60%) | down |
| its entity-type twin | 400,000 (Art. 124H(3)) | 400,000 (Art. 124H(3); residual P1.534, rule 240,000) | — |

S-TREA falls 1,542,476.19 -> 1,240,000. U-TREA is 501,323.78 on both trees (the A-IRB
RWEA does not move) and OF-ADJ is -50,000 (the expected-loss shortfall). The threshold
is 60% x S-TREA + OF-ADJ: 875,485.71 -> 694,000. The floor binds, so the post-floor
total falls by 181,485.71. Both reductions are what the rule prescribes: Art. 124G(2)
for the junior charge, Art. 124E(6) for the commercial attestation.

**CRR.** CRR has no "dependent unless shown otherwise" rule — non-dependence is a
condition the firm attests (Art. 125(2)(b) / 126(2)(b)) — so with the Feature off a `null`
flag that is the only one reported still reads as not dependent.

**Level precedence (Basel 3.1 only).** Under Basel 3.1 the flag of residential security
is taken from the most specific source that reports one (commercial security reads each
property instead — *Commercial security reads each property* below): a loan-level property
row, then a facility-level one, then a counterparty-level one, then the loan row's own
`has_income_cover` — so a property
row that does not report the flag no longer **masks** a value reported elsewhere, and a
collateral frame that does not describe a loan no longer overwrites the loan row's own
`property_type` / `has_income_cover` (Feature
`re_unassessed_income_flag_defers_to_other_sources`, `engine/hierarchy/enrich.py`). For
example, a social-housing obligor's loan with a loan-level residential property row that
reports no flag and a counterparty-level property row flagged `True` is materially
dependent: Art. 124G 30% at LTV 0.4 (RWA 120,000 on 400,000), where the unreported row
used to win as `False` and give the Art. 124F 20% (80,000).

*Which property rows are read.* "A source that reports one" is scoped by what the
hierarchy reads (`engine/hierarchy/re_income_flag.py::income_flag_level_lookups`). Under
Basel 3.1 it reads every property row linked at a collateral level — at the exposure's own
level rows pledged with `beneficiary_type` `loan` (or `exposure`) **and `contingent`**;
then `facility`; then `counterparty`; rows of `collateral_type` `real_estate` or carrying
`property_ltv` — and takes the **first reported** flag of each level (a row carrying
`property_ltv` first), so an unreported row does not mask a row beside it that reports
one. A flag on a row it does not read (an unrecognised `beneficiary_type`, a non-canonical
`collateral_type` without `property_ltv`) does not reach the exposure, which is then
resolved as unassessed: `RE007` says the engine read no flag, never that none was supplied.
The `contingent` pledge is read because the property-coverage step already places that
property at the exposure (`DIRECT_BENEFICIARY_TYPES`), so the exposure is real-estate
secured by it. Until review round 7 both a `contingent` pledge's flag and a second row's
flag at the same level were dropped, so an explicit `False` was resolved as unassessed —
measured through `PipelineOrchestrator` on 400,000 of exposure to a corporate:

| Shape | Flag | Round 6 (flag dropped) | Now | Single loan-level row |
|---|---|---|---|---|
| full-risk contingent, `contingent` pledge, unrated, LTV 0.4 | `False` | 120,000 (Art. 124G 30%, `RE007`) | 80,000 (Art. 124F 20%, `RE008`); 400,000 since master's Art. 124A rule (Art. 124J(2), see below) | 80,000 |
| the same, CQS 5, LTV 0.9 | `False` | 240,000 (Art. 124G 60%, `RE007`) | 282,222.22 (Art. 124F blend 70.56%, `RE008`); 600,000 since master's Art. 124A rule | 282,222.22 |
| the same, unrated, LTV 0.4 | `True` | 120,000 (through the null default) | 120,000 (Art. 124G 30%); 600,000 since master's Art. 124A rule (Art. 124J(1)) | 120,000 |
| loan, two loan-level rows (half the value each), the one with `property_ltv` unreported, unrated, LTV 0.4 | `False` on the other | 120,000 (`RE007`) | 80,000 (`RE008`) | 80,000 |
| the same, CQS 5, LTV 0.9 | `False` on the other | 240,000 (`RE007`) | 282,222.22 (`RE008`) | 282,222.22 |

The contingent rows' *Now* figures are those of the P1.262 tree. Since the 2026-12-01 merge
with master, the Basel 3.1 preferential treatment needs an affirmative Art. 124A assessment
(`is_qualifying_re` null reads as non-qualifying), and that attribute is not read through a
`contingent` pledge either (OWNER: P1.527), so each contingent leg is non-qualifying and takes
Art. 124J on the whole exposure: the counterparty weight where the flag resolves not
dependent (Art. 124J(2)), 150% where it resolves dependent (Art. 124J(1)). The flag the leg
resolves, and its warning, are as tabled; the loan-pledged rows are unchanged.

On **mixed** security the level's keep-first row speaks, unreported included (next
paragraph), so a `True` on the commercial row beside an unreported residential row does not
reach it (240,000 on the Art. 124(4) split, not the corporate 400,000). The property's other
attributes (`property_ltv`, `property_type`, `is_qualifying_re`, `prior_charge_ltv`) are
still taken from the level's keep-first row and from `loan` / `exposure` pledges only
(*Known residuals*). CRR is unchanged: one row per level, no `contingent` pledge, a null read
as `False` (140,000 / 191,111.11 / 140,000 for the contingent rows above, 140,000 /
191,111.11 for the two-row loans).

*Commercial security reads each property.* PS1/26 Art. 124E(6): a commercial real estate
exposure "is materially dependent on the cash-flows generated by the property except where
**each property that the exposure is secured by** is predominantly used by the borrower for
its own business purpose". Under Basel 3.1 a purely commercial exposure therefore reads
every linked property row, at every level (the exposure's own, its facility's, its
counterparty's — each secures it): it is materially dependent if any row reports `True`,
unassessed if none does and any row reports nothing — the Art. 124E(6) default, dependent,
named by `RE007` — and not dependent only where every row reports `False`. An unreported
row at a less specific level counts as much as one at the loan's own level (the opposite of
the residential precedence above, where it defers to a reported flag). The loan row's
own `has_income_cover`, the institution's assessment of the exposure as a whole, fills an
unassessed flag (Feature `re_commercial_dependence_reads_each_property`,
`engine/hierarchy/re_income_flag.py::settle_income_flag_by_security`). Review round 7 took
the first reported flag, most specific level first, so a `False` on one property row
covered an unreported or `True` row of the same exposure. Measured through
`PipelineOrchestrator` on a 400,000 loan, commercial property at LTV 0.5 (two loan-level
rows of half the value each, or a loan-level row and a counterparty-level copy):

| Obligor | Property rows | Round 7 | Now | CRR (unchanged) |
|---|---|---|---|---|
| SME (Art. 124H(1)) | loan level: unreported (carries `property_ltv`), `False` | 240,000 | 400,000 (Art. 124I, `RE007`) | 152,380 |
| SME | loan level: `False` (carries `property_ltv`), unreported | 240,000 | 400,000 (`RE007`) | 152,380 |
| SME | loan level: `False`, `True` | 240,000 | 400,000 | 152,380 |
| SME | loan level: `False`, `False` | 240,000 | 240,000 (Art. 124H(1) 60%) | 152,380 |
| CQS 1 corporate (Art. 124H(3)) | loan level: unreported, `False` | 240,000 | 400,000 (`RE007`) | 200,000 |
| SME | loan level unreported, counterparty level `False` | 240,000 | 400,000 (`RE007`) | 152,380 |
| SME | loan level `False`, counterparty level `True` | 240,000 | 400,000 | 152,380 |
| SME | loan level `False`, counterparty level unreported | 240,000 | 400,000 (`RE007`) | 152,380 |
| SME | loan level `False`, facility level unreported (the loan is its facility's one, fully drawn, child) | 240,000 | 400,000 (`RE007`) | 152,380 |
| SME | loan level unreported; loan row `has_income_cover` `False` | 240,000 | 240,000 (the exposure row's own assessment) | 152,380 |

The last row is a reading, not the rule's text: the loan row's `has_income_cover` is the
institution's Art. 124E(6) conclusion for the exposure as a whole, so it is taken to cover
an unreported property row (but not to override one flagged `True`). Reading every
unreported property row as unassessed regardless would make it 400,000 with `RE007`; the
change is one argument in `re_income_flag.add_income_flag_scratch` (`exposure_flag`).

An IRB row's Standardised-equivalent weight follows: an F-IRB CQS 1 corporate with an
unreported and a `False` commercial row has `sa_rwa` 400,000 (round 7: Art. 124H(3)
240,000), so S-TREA rises with it. Residential security keeps the first reported flag: the
Art. 124E(1) exceptions turn on the obligor and the exposure, not on each property.

*Except on mixed security.* Where the exposure is secured by residential **and**
commercial property, the flag is what the keep-first row of the most specific level that
links a property reports — a missing flag included, and with no loan-row fallback
(`engine/hierarchy/re_income_flag.py::settle_income_flag_by_security`). A mixed exposure has
no materially dependent route yet (see *Known residuals*): a `True` sends it to its
counterparty weight. Letting a `True` reported at a less specific level or on the loan
row through would therefore lower RWA for obligors weighted below the not-dependent
Art. 124(4) split and raise it above, without reaching the dependent split either. So
the loan-level null stands, is kept not dependent and is named by `RE008`, exactly the
pre-P1.262 figure. For a 400,000 loan with loan-level residential and commercial
property of 1,000,000 each, neither reporting the flag (measured through
`PipelineOrchestrator`):

| Obligor | `True` reported | Pre-P1.262 | P1.262 | Without the carve-out | Dependent Art. 124(4) split |
|---|---|---|---|---|---|
| CQS 1 corporate (20%) | on the loan row | 160,000 | 160,000 | 80,000 | about 260,000 |
| CQS 1 corporate (20%) | a counterparty-level residential property, same value | 133,333.33 | 133,333.33 | 80,000 | about 213,333 |
| unrated corporate (100%) | on the loan row | 240,000 | 240,000 | 400,000 | about 260,000 |

The dependent split is the residential part at Table 6B 30% plus the commercial part at
Art. 124I 100% (second row: 266,666.67 x 30% + 133,333.33 x 100%). CRR is 140,000 in every
row (Art. 125 35%), unchanged.

Keeping the loan row's property data **lowers** RWA for an obligor weighted above the
real-estate weight. Before P1.262, a collateral file that described some *other* loan
erased a loan row's `property_type`, so the row fell back to its counterparty weight. A
CQS 5 corporate (150%) with commercial property at LTV 0.5 described on the loan row now
takes the real-estate weight — Art. 124I(1) 100% with the flag unreported, Art. 124H(3)
max(60%, min(150%, 100%)) = 100% with it `False` — so RWA falls from 600,000 to 400,000 on
400,000. The same holds for an IRB row's Standardised-equivalent weight, the output-floor
input: its `sa_rwa` falls by the same 200,000 and S-TREA with it. A CQS 1 corporate (20%)
of the same shape rises from 80,000 to 400,000. This follows Art. 124(1), which applies
Articles 124F-124I to every regulatory real estate exposure, and is the brief's "keep
loan-row property data when a collateral frame exists".

Two further moves follow from the default, both increases. *Other* (non-qualifying)
residential real estate lent to an obligor that is neither a natural person nor social
housing is now materially dependent, so it takes Art. 124J(1) 150% on the whole loan
instead of the Art. 124J(2) counterparty weight (an unrated corporate at LTV 0.4: 400,000
to 600,000 on 400,000, for an SA row and for an IRB row's `sa_rwa` alike). And a
defaulted residential exposure of such an obligor with the flag unreported loses the flat
Art. 127(3) 100%, which is only for one that is "not materially dependent", and takes the
Art. 127(1) provision test (150% where specific credit risk adjustments are below 20%).

**CRR is unchanged by P1.262**, including the precedence (the owner's sign-off). Under
CRR a linked property row's missing flag still reads as `False` at its own level and
masks a `True` reported at a less specific level or on the loan row, and a collateral
frame still replaces the loan row's `property_type` / `has_income_cover`. This is **not**
uniformly the conservative reading: CRR has no route for a materially dependent
residential exposure outside the mortgage class, which keeps its counterparty weight
instead of the CRR Art. 124(1) 100%. Surfacing those `True` flags would therefore lower
RWA where the counterparty weight is below the Art. 125 35% (a CQS 1 corporate at LTV 0.4:
140,000 to 80,000 on 400,000) and raise it elsewhere (an unrated corporate: 140,000 to
400,000; commercial security: Art. 126 50% to Art. 124(1) 100%). The CRR fix — routing a
dependent residential exposure to Art. 124(1) 100% — is a recorded P1.262 residual; until
it exists the precedence stays as it was.

**Known residuals.**

- *Property typed `adc` without `is_adc` misses Art. 124K (Basel 3.1, pre-existing).*
  The classifier's `is_adc` reads the collateral `is_adc` flag, `is_under_construction`
  and a development / construction `product_type`, never `property_type = "adc"`, so a
  corporate's term loan on property typed `adc`
  with `is_adc` unset is priced as commercial real estate or at its counterparty weight
  instead of Art. 124K's 150% (Basel 3.1; CRR has no Art. 124K). Measured on a 400,000
  loan at LTV 0.5, Basel 3.1 SA, against Art. 124K(1) 600,000: CQS 1 corporate, flag
  unreported, 240,000 (Art. 124H(3) 60%) and flagged `True` 80,000 (corporate 20%); SME,
  unreported, 240,000 (Art. 124H(1)); CQS 5 corporate flagged `True` 600,000 (equal, by
  its own 150%). Unchanged by P1.262 (review round 10 keeps these rows out of its
  default and routes); the fix — derive `is_adc` from `property_type`, or reject the type
  in favour of the flag — is its own item.
- *Two reported rows that disagree (Basel 3.1, residential).* On residential security
  the first reported flag within a level is taken (a row carrying `property_ltv` first,
  then input order); a `True` and a `False` at the same level are not reconciled.
  Unchanged from before P1.262. Commercial security reconciles them (any `True` makes it
  dependent, Art. 124E(6)); mixed security takes the keep-first row.
- *Property attributes on a `contingent` pledge, and the flag under CRR (P1.527).* A
  property pledged with `beneficiary_type = "contingent"` gives its contingent a share of
  the value and a derived LTV, and under Basel 3.1 its material-dependence flag, but not
  its `property_type`, `property_ltv`, `is_qualifying_re` or `prior_charge_ltv` (the
  attribute lookup's preserved `["exposure", "loan"]` filter in
  `engine/hierarchy/enrich.py::add_collateral_ltv`; both regimes). The missing
  `property_type` matters most since P1.262: the property reaches the contingent with a
  null type, so the untyped default above decides it whatever the firm typed it, and
  what this page says of `adc`-typed and of `commercial`-typed property holds for
  property pledged to an exposure or a loan only. Measured, Basel 3.1 SA, full-risk
  contingent, EAD 400,000, LTV 0.5 (P1.262 tree against the tree before it):
    - `adc`-typed, CQS 1 corporate, flag unreported: 240,000 -> 400,000, with `RE007`
      (dependent as untyped, whole to Art. 124I 100%, retyped `commercial`); its
      loan-pledged twin stays at 240,000 (Art. 124H(3) 60%).
    - `adc`-typed, CQS 1 corporate, flagged `True`: 240,000 -> 400,000 (twin: 80,000,
      the corporate 20%).
    - `adc`-typed, SME, flag unreported: 240,000 -> 400,000 (twin: 240,000,
      Art. 124H(1)).
    - `adc`-typed, CQS 5 corporate, flagged `True`: 400,000 on both trees (twin:
      600,000, the corporate 150%).
    - `commercial`-typed, natural person, flag unreported: 80,000 on both trees
      (`retail_mortgage` 20%, not dependent as untyped, counted in `RE008` as property
      with no `property_type`), where Art. 124E(6) makes it dependent and Art. 124I(1)
      gives 400,000 — as its loan-pledged twin `NP_CRE_NULL` now takes.

  These are the P1.262 tree's figures. Since the 2026-12-01 merge with master the
  Basel 3.1 preference needs an affirmative Art. 124A assessment, and `is_qualifying_re`
  is not read through the pledge either, so every contingent leg is non-qualifying and
  takes Art. 124J on the whole exposure: the unreported `adc` CQS 1 leg 600,000
  (Art. 124J(1) 150%, the figure Art. 124K(1) gives an ADC exposure) and the
  natural-person commercial leg 300,000 (Art. 124J(2) at the Art. 124L(1)(a) 75%,
  against the rule's 400,000).

  CRR is unchanged in every case. The `adc` CQS 1 and natural-person commercial legs
  are pinned at the post-merge figures in
  `tests/acceptance/test_p1_262_re_material_dependence_default.py` (`OWNER: P1.527`);
  reading the attributes through the pledge moves them — with the qualifying flag
  read, the `adc` ones down to their loan twins, the natural-person commercial one up
  to 400,000. Under CRR
  the flag is not read through the pledge either, nor a second row's at the same
  level: a `True` there is lost (an unrated corporate's contingent at LTV 0.4: Art. 125
  140,000, where its loan twin stays at the corporate 100%, 400,000) — the CRR side of
  the dependent-residential residual below.
- *A lower-level `False` behind an unreported row (Basel 3.1, residential).* By the same
  precedence, a loan-level residential property row with no flag plus a counterparty-level
  row flagged `False` is not dependent and raises no `RE007` — the counterparty-level
  `False` is taken as the assessment. For an obligor that is neither a natural person nor
  social housing `RE008` names it (only Art. 124E(1)(c)/(e) could support a `False`); for
  a natural person or social housing nothing does. Unchanged from before P1.262. On
  commercial security this shape is now unassessed (review round 8, above).
- *Residential property data on the loan row only.* A corporate loan carrying
  `property_type = residential` and an LTV on the loan row, with no linked property, is
  resolved dependent (`RE007`) but is not routed to Art. 124G: the splitter needs a
  linked property value, so it keeps its counterparty weight (unchanged).
- *IRB rows.* The splitter never touches IRB rows, so a dependent residential exposure
  of an IRB corporate keeps the counterparty weight as its Standardised-equivalent
  (output-floor) weight instead of Art. 124G (unchanged). The direction is **either**:
  an unrated corporate's 100% overstates the Art. 124G 30% at LTV 0.4, but a CQS 1
  corporate's 20% UNDERSTATES it, so S-TREA is too low there. Commercial security needs
  no route, so the default does move IRB rows' S-TREA from Art. 124H to Art. 124I (a
  CQS 1 corporate at LTV 0.5, Art. 124H(3): 240,000 to 400,000 on 400,000; an SME under
  Art. 124H(1) rises too, `sa_rwa` 303,333.33 attested to 440,000 unreported at LTV 1.5,
  and it rose against the pre-P1.262 base as well (278,000 -> 440,000), because the base's
  Standardised-equivalent split already put the residual part at Art. 124L 75% / 85% —
  *Direction of the commercial default* above).
- *Natural persons by entity type in the weights (Basel 3.1, pre-existing; OWNER:
  P1.534).* Art. 124E reads a natural person by flag or `entity_type`
  (`natural_person_expr`), but two readers downstream that move a figure still read
  `is_natural_person` alone, both in `engine/sa/b31_risk_weight_tables.py`: the
  Art. 124H(1) natural-person-or-SME choice (`_b31_cre_person_or_sme`) and the
  Art. 124L(1)(a) 75% limb (`_b31_art_124l_limbs`, where P1.496 moved it; it serves the
  residual of an Art. 124F / 124H(1) split and Art. 124J). An `individual` with the flag
  unset therefore takes the counterparty 100% where limb (a) gives 75%, and Art. 124H(3)
  rather than Art. 124H(1) on commercial property: at LTV 0.5, attested not dependent,
  400,000 against its flagged twin's 240,000 (EAD 400,000; unchanged by P1.262 and
  P1.496). At LTV 0.9 (400,000 now) the rule's 263,333.33 needs both readers fixed; the
  Art. 124H(1) choice alone would give 302,222.22 (derived). The RE split's `is_npsme`
  (`engine/re_split/flagging.py`) reads the flag alone too, but no figure reaches it
  today (re-measured after P1.496): an `individual` with the flag unset whose commercial
  property is pledged to the loan, the facility, the counterparty or a contingent is
  classed `retail_mortgage` (`engine/classify/subtypes.py`), which the splitter
  excludes, and the review's probes found the `natural_person` and `retail` entity types
  the same. The P1.496 `_res` leg cannot reach these obligors for the same reason.
- *Dependent residential under CRR.* See the CRR paragraph above: a materially dependent
  residential exposure outside the mortgage class keeps its counterparty weight instead
  of CRR Art. 124(1) 100% (either direction; RWA-understating below 35%).
- *Property with no `property_type` outside the splitter.* An IRB row's
  Standardised-equivalent (S-TREA) weight stays the counterparty's (an F-IRB CQS 1
  corporate, dependent: 80,000 against Art. 124I 400,000 on 400,000 — understated, as
  before P1.262; an F-IRB CQS 5 corporate flagged `True`: 600,000 against 400,000 —
  overstated, so the SA reducing slice above has no output-floor counterpart), and a
  natural person's untyped property keeps the residential reading
  of its `retail_mortgage` class whatever the hierarchy's commercial-by-value reading
  says. The fix is a `property_type` the input supplies; an engine-side one is a residual.
- *Social housing on property with no `property_type` (Basel 3.1).* An unreported flag is
  kept not dependent (`RE008`), on the residential exception (d) — but the row is then
  weighted on the commercial reading, Art. 124H(3): a CQS 1 social-housing entity at
  LTV 0.5 gets max(60%, min(20%, 100%)) = 60%, RWA 240,000 on 400,000 (unchanged from
  before P1.262). That matches neither consistent reading: commercial throughout would
  make it dependent by Art. 124E(6) and take Art. 124I 100% (400,000); residential
  throughout would keep the exception and take Art. 124F 20% (80,000). The fix is a
  `property_type` the input supplies; an engine-side one is a residual.
- *Mixed residential + commercial security (Basel 3.1): no per-part dependent route.*
  Art. 124(4) splits a mixed exposure by the ratio of the property values into a
  residential and a commercial part, each weighted by its own article. The engine's
  Art. 124G whole-loan route takes pure residential security only (`~has_cre`) —
  sending a mixed exposure whole to `residential_mortgage` would weight its commercial
  part by Table 6B too — and there is no route that splits a mixed exposure into a
  *dependent* residential part (Art. 124G) and a *dependent* commercial part
  (Art. 124I). For an unrated or CQS 1 corporate with residential and commercial
  property of 1,000,000 each and a 400,000 loan, that dependent split is 200,000 x 30%
  (part LTV 0.2) + 200,000 x 100% = 260,000. The fix is a per-part dependent route in
  the RE splitter (and a per-part flag where an institution assesses the parts
  differently) — OWNER: P1.533. Until then two cases miss the dependent split:
    - *Flag `True` at the most specific level that links a property.* Not split; it
      stays at its counterparty weight: unrated corporate
      100%, RWA 400,000 (overstated); CQS 1 corporate 20%, 80,000 (understated).
    - *Flag unreported.* For an obligor that is neither a natural person nor social
      housing **both** parts are dependent by default (Art. 124E(1) and 124E(6)), so the
      null *is* decidable part by part. It is kept not dependent (`RE008`) because
      resolving it dependent would, for want of the per-part route, send it to the
      counterparty weight as in the `True` case. It takes the not-dependent value-ratio
      split instead, 200,000 at Art. 124F 20% + 200,000 at Art. 124H(3): unrated
      corporate 240,000, CQS 1 corporate 160,000 (Art. 124H(3) 60%) — both understated
      against 260,000. Unchanged from before P1.262, and so is a mixed exposure whose
      `True` is reported only at a less specific level or on the loan row (the
      *Except on mixed security* carve-out above). Those loans sit inside 55% of each
      property's value. Above it the split has a `_res` leg, which P1.496 weights at the
      Art. 124L counterparty weight; that moves the loan wherever the limb differs from
      the class weight it replaced, in either direction (the move is P1.496's alone: the
      tree with P1.262 alone gives the pre-P1.496 figures, the tree with P1.496 alone the
      current ones). 900,000 qualifying on 600,000 residential + 400,000 commercial, flag
      unreported: a CQS 5 SME 723,000 → 495,500 against 720,000 (540,000 × Table 6B 60% +
      360,000 × Art. 124I(2) 110%), from 3,000 over to 224,500 short; an unrated sole
      trader 548,000 → 460,500 against 619,500 (its residential part not dependent on the
      lenient reading of an unknown count: 330,000 × 20% + 210,000 × 75% + 396,000; 720,000
      on the strict reading the engine has applied to pure residential security since
      2026-12-01), from 71,500 to 159,000 short; a CQS 5 SME sole trader 723,000 → 495,500 against 640,500, from 82,500 over
      to 145,000 short. A CQS 1 SME (268,000 → 495,500, 720,000 due) and a CQS 1 social
      housing body (268,000 → 460,500, 619,500 due) rise but stay short. Limb (e) does not
      move, and leaves the loan on either side of the rule: a CQS 1 corporate 268,000,
      452,000 short; a CQS 5 or 6 corporate 811,000, 91,000 **over** (and a CQS 5 social
      housing body, limb (d)(ii), 811,000 against 777,000, 34,000 over), so the per-part
      route lowers RWA there. All figures and the pins are in *The split `_res` leg
      (P1.496)* Known residuals above.
    - *Dependent, already in a real-estate class.* A natural person's mortgage is in
      `retail_mortgage` before the splitter runs, so a `True` (or a breached
      three-property limit) on mixed security is not split either: the row is weighted
      whole by the `property_type` of its keep-first property row — Art. 124G if that
      row is residential, Art. 124I if commercial. The same security therefore gives
      120,000 (Table 6B 30%) or 400,000 (Art. 124I 100%) by row order (EAD 400,000,
      LTV 0.5, a residential and a commercial property of equal value), against the
      260,000 of the dependent split. Unchanged from before P1.262.

!!! warning "Data Quality Responsibility"
    The three-property limit, SPE guarantor conditions, social housing status, and
    own-business-use test are **not validated** by the calculator beyond the inputs
    above. Incorrect classification routes exposures to the wrong risk weight track.
    Institutions must implement Art. 124E assessment procedures upstream of the
    calculator input.

---

## Real Estate — Residential (Art. 124F–124G)

All residential RE risk weights below require the exposure to meet the
[Art. 124A qualifying criteria](#real-estate-qualifying-criteria-art-124a).

### General Residential — Loan-Splitting (Art. 124F)

Not [materially dependent](#real-estate-material-dependency-classification-art-124e)
on cash flows. The exposure is split into a secured portion
(up to 55% of property value) and a residual portion:

| Portion | Risk Weight | Reference |
|---------|-------------|-----------|
| Secured (up to 55% of property value) | **20%** | Art. 124F(1) |
| Residual (above 55% of property value) | Counterparty RW | Art. 124L |

```
secured_share = min(1.0, 0.55 / LTV)
RW = 0.20 × secured_share + counterparty_RW × (1.0 - secured_share)
```

**Counterparty risk weight** (Art. 124L):

| Counterparty Type | RW |
|-------------------|----|
| SME within the Art. 123(1)(b) retail conditions, incl. a retail pool (b) | 75% |
| Other SME, rated or not (c) | 85% |
| Natural person that is not an SME (a) | 75% |
| Social housing / cooperative, residential only (d); an SME one takes the higher of this and (b)/(c) where the unsecured RW is the obligor's own (a `_res` leg, a carrier leg), else (b)/(c) | max(75%, unsecured RW) |
| Other (e) | Unsecured counterparty RW |

The SME limbs are tested first: limb (a) excludes "an exposure to an SME". Limb (d) is
reached through `cp_is_social_housing` only: the engine has no flag for the Art. 124E(1)(e)
association or cooperative of natural persons the limb also covers, so one takes limb (e)
(a pre-existing residual; see the Other Real Estate "Known residuals"). Where the
`RealEstateSplitter` cuts the loan into physical `_sec` / `_res` legs, the `_res` leg
keeps its obligor's class and takes this weight through `with_b31_re_split_residual_rw`
(P1.496; see [the split `_res` leg](#the-split-_res-leg-p1496)).

**Junior charges** (Art. 124F(2)): If a prior or pari passu charge exists that the
institution does not hold, the 55% threshold is reduced by the amount of the prior
charge. This decreases the secured portion, increasing the blended risk weight.

### Income-Producing Residential — Whole-Loan (Art. 124G, Table 6B)

[Materially dependent](#real-estate-material-dependency-classification-art-124e)
on cash flows (e.g., buy-to-let, multi-unit rental). Whole-loan approach — single
risk weight on entire exposure:

| LTV Band | Risk Weight |
|----------|-------------|
| ≤ 50% | 30% |
| 50–60% | 35% |
| 60–70% | 40% |
| 70–80% | 50% |
| 80–90% | 60% |
| 90–100% | 75% |
| > 100% | 105% |

**Junior charge multiplier** (Art. 124G(2)): Where prior-ranking charges exist that the
institution does not hold, the whole-loan risk weight is multiplied by **1.25×** for
LTV > 50%. The multiplied risk weight is **not capped** at the table maximum (105%) —
it may exceed the highest table band (e.g., 105% x 1.25 = 131.25%).

---

## Real Estate — Commercial (Art. 124H–124I)

All commercial RE risk weights below require the exposure to meet the
[Art. 124A qualifying criteria](#real-estate-qualifying-criteria-art-124a).

### CRE Loan-Splitting (Art. 124H(1))

Not [materially dependent](#real-estate-material-dependency-classification-art-124e)
on cash flows — the borrower uses the property predominantly for its own business
purpose (Art. 124E(6)).

| Portion | Risk Weight | Reference |
|---------|-------------|-----------|
| Secured (up to **55%** of property value) | **60%** | Art. 124H(1)(a) |
| Unsecured (above 55%) | Counterparty RW per Art. 124L | Art. 124H(1)(b) |

!!! warning "LTV threshold is 55%, not 60%"
    The loan-splitting threshold under PRA PS1/26 Art. 124H(1)(a) is **55%** of the
    value of the property (verified against ps126app1.pdf p.56, 17 Apr 2026). The 60%
    figure is the **risk weight** applied to the secured portion, not the LTV band.
    Junior charge adjustments in Art. 124H(2) also reduce the **55%** threshold by
    the amount of the prior charge.

### CRE Income-Producing (Art. 124I)

[Materially dependent](#real-estate-material-dependency-classification-art-124e)
on cash flows — income from the property (rental, sale proceeds) is the primary
repayment source:

**PRA Art. 124I — 2-Band Table**

| LTV | Risk Weight |
|-----|-------------|
| ≤ 80% | **100%** |
| > 80% | **110%** |

!!! warning "PRA Deviation from BCBS"
    BCBS CRE20.86 uses a 3-band table (≤60%: 70%, >60–80%: 90%, >80%: 110%).
    The PRA simplifies to 2 bands with higher weights for the lower LTV tiers.

### Junior Charge Treatment for Income-Producing CRE (Art. 124I(3))

Where there are prior-ranking charges not held by the institution, the whole-loan
risk weight is replaced by a band-dependent **absolute** weight (not a multiplier
on Art. 124I(1)/(2)):

| LTV Band | Risk Weight (Art. 124I(3)) |
|----------|----------------------------|
| ≤ 60% | **100%** (Art. 124I(3)(a)) |
| > 60% and ≤ 80% | **125%** (Art. 124I(3)(b)) |
| > 80% | **137.5%** (Art. 124I(3)(c)) |

Verified against PRA PS1/26 Art. 124I(3), ps126app1.pdf p.57 (17 Apr 2026).

### Large Corporate CRE (Art. 124H(3))

For non-natural-person, non-SME borrowers with non-cash-flow-dependent CRE:

```
RW = max(60%, min(counterparty_rw, income_producing_rw))
```

This is a distinct third path alongside loan-splitting and income-producing tables.
The real-estate splitter keeps the exposure whole (`re_split_mode = "whole"`,
class `commercial_mortgage`). Three inputs to the formula (review CL-10):

- **LTV** — the row keeps the Art. 124C LTV supplied (`property_ltv`, or the one
  derived from the loan and the property value). It includes "all other loans secured
  with charges ranking in priority ahead of or pari passu" (Art. 124C(3)) and the full
  undrawn commitment (Art. 124C(2)); it was previously overwritten with
  exposure value / property value, which dropped both. Exposure / value is the fallback
  only where no LTV exists.
- **`income_producing_rw`** — Art. 124H(3)(b)(ii) names "the risk weight that would be
  assigned to the exposure under Article 124I if the exposure was materially
  dependent", i.e. the whole article: where a charge not held by the institution ranks
  ahead (`prior_charge_ltv > 0`), the Art. 124I(3) junior weight (100% / 125% / 137.5%),
  not the Art. 124I(1)/(2) base table.
- **`counterparty_rw`** — Art. 124L(1)(e), "the risk weight that would be assigned to an
  unsecured exposure to that counterparty": the obligor's Art. 122(2) corporate weight by
  CQS. A `commercial_mortgage` row has no CQS table of its own, so the weight used to be
  the 100% null fill whatever the rating — the min() never bound on a CQS 5–6 obligor
  and the 60% floor never reached a CQS 1–2 one. This limb applies the corporate table
  to every obligor on the re-classed row (Art. 124J reads the obligor's own weight from
  the `re_obligor_unsecured_rw` carrier instead — see Other Real Estate above — but this
  limb has not been moved onto it). That is exact only for an ordinary corporate: not unrated specialised
  lending (Art. 122A-122B) and outside the Art. 122(6) investment-grade election
  (65% / 135%). An institution, sovereign or PSE with commercial security is also
  whole-loaned, and for it the corporate table is an approximation, usually at or above
  its own weight but not always (an unrated SCRA grade C institution, 150%, reads 100%).

CQS 5 corporate, 70,000 behind a 20,000 prior charge on a 100,000 property (LTV 0.9):
max(60%, min(150%, 137.5%)) = **137.5%**, RWA 96,250 (previously 70,000 at an LTV of
0.7 and a counterparty weight of 100%). CQS 1 corporate, 400,000 on 1,000,000:
max(60%, min(20%, 100%)) = **60%**, RWA 240,000 (previously 400,000). Unrated: 100%,
unchanged.

---

## SA Specialised Lending (Art. 122A–122B)

New exposure class in Basel 3.1. Art. 122A(1) defines a specialised lending exposure as a
corporate exposure that is **not** a real estate exposure and that has the structural
characteristics of project finance, object finance, or commodities finance (so income-producing
real estate is excluded — it is routed via Art. 124H–124I instead). Art. 122A(2) classifies
SA SL into the three sub-types; Art. 122B sets the risk weights.

### Rated SA SL (Art. 122B(1))

> *"Where a relevant issue-specific credit assessment by a nominated ECAI is available for a
> specialised lending exposure, an institution shall apply the risk weight treatment set out
> in Article 122(2)."*

Rated SA SL exposures fall through to the **rated corporate ECAI table** in Art. 122(2). The
type-specific weights below apply only when no eligible issue-specific assessment exists.

### Unrated SA SL Risk Weights (Art. 122B(2))

| SL Type | Risk Weight | Reference |
|---------|-------------|-----------|
| Object finance | **100%** | Art. 122B(2)(a) |
| Commodities finance | **100%** | Art. 122B(2)(b) |
| Project finance (pre-operational) | **130%** | Art. 122B(2)(c) |
| Project finance (operational) | **100%** | Art. 122B(2)(c) |
| Project finance (high-quality operational) | **80%** | Art. 122B(4) |
| IPRE (income-producing real estate) | Follows Art. 124H–124I | Art. 122A(1) (excluded) |

### Operational Phase Definition (Art. 122B(3))

For the purpose of Art. 122B(2)(c) and Art. 122B(4), a project is in the **operational phase**
when the entity created to finance the project has both:

- **(a)** a positive net cash-flow that is sufficient to cover any remaining contractual
  obligations relating to the completion of the project; and
- **(b)** declining long-term debt.

Both limbs are mandatory. Pre-operational PF — including the construction phase and any
period before declining long-term debt is established — receives the 130% weight under Art.
122B(2)(c).

!!! info "Engine treatment of the phase input"
    The phase comes from `specialised_lending.project_phase` (`pre_operational` /
    `operational` / `high_quality_operational`) and reaches the weight as `sl_project_phase`
    through the classifier's specialised-lending join. Because the operational phase is a
    condition the firm must show, a project-finance row whose phase is **null or
    unrecognised is treated as pre-operational** (130% when unrated) and raises **SA006**
    (`engine/classify/attributes.py::resolve_sl_project_phase`, gated on the Basel-3.1-only
    pack Feature `sa_pf_phase_defaults_pre_operational`). Only the two operational values
    buy the 100% / 80% weights. The same resolved phase drives the output-floor
    SA-equivalent of a slotted project-finance row and the OF 07.00 rows 0024–0026. Until
    review IV-01 the join dropped the phase, so every unrated PF row took 100%.

### Subordinated Specialised Lending (Art. 133(5))

> *"An institution shall assign a risk weight of 150% to an exposure that is a subordinated
> debt instrument, an own funds instrument or an equity instrument and is not classified as
> an equity exposure"* — Art. 133(5).

Table A2 row (3) (subordinated debt, equity and other own funds instruments) ranks above the
corporate class, of which specialised lending is a sub-class (Art. 122A). A subordinated
(`seniority = "subordinated"`) SL row therefore takes **150%**, outranking both the Art.
122B(2) type weights above and the rated-corporate table of Art. 122B(1), and keeps it when
defaulted (row (3) also outranks row (5) default). The predicate
(`engine/sa/subordinated_debt.py::is_b31_subordinated_debt`) covers institution, corporate
and specialised-lending rows; the quasi-sovereign classes remain outside it pending an owner
decision. CRR has no SA subordinated carve-out: an unrated subordinated SL row stays at the
corporate 100%.

### High-Quality Operational PF — 80% Weight (Art. 122B(4))

> *"Where a project finance exposure is in the operational phase and is considered high
> quality in accordance with the criteria in paragraph 5, an institution shall assign a risk
> weight of 80%."*

The 80% preferential weight is conditional on **both** (i) being in the operational phase per
Art. 122B(3), and (ii) satisfying every condition in Art. 122B(5). Failure of any single
condition disqualifies the exposure and reverts it to the 100% operational PF weight under
Art. 122B(2)(c).

### High-Quality PF Criteria (Art. 122B(5))

A project finance exposure is high quality only if the chapeau condition (a) **and** all
eight sub-conditions in (b)(i)–(viii) are met:

#### Art. 122B(5)(a) — Chapeau (Resilience)

> *"It is an exposure to an entity that is able to meet its financial commitments in a timely
> manner and its ability to do so is robust against adverse changes in the economic cycle and
> business conditions."*

This is a forward-looking assessment of the project entity's resilience under stress, not a
historical performance test. The PRA does not prescribe quantitative thresholds; the assessment
must be performed by the institution and documented.

#### Art. 122B(5)(b) — Eight Structural Conditions

| # | Condition | Verbatim Text (Art. 122B(5)(b)) |
|---|-----------|----------------------------------|
| (i) | **Creditor protection covenants** | "the entity is restricted from acting to the detriment of the creditors (including by not being able to issue additional debt without the consent of existing creditors)" |
| (ii) | **Reserve funds** | "the entity has sufficient reserve funds or other financial arrangements to cover the contingency funding and working capital requirements of the project" |
| (iii) | **Revenue mechanism** | "the revenues are subject to a rate-of-return regulation or take-or-pay contract or are availability-based" (see Art. 122B(6) for "availability-based" definition) |
| (iv) | **Main counterparty rating** | "the entity's revenue depends on one main counterparty and this main counterparty is one of the following:" — see counterparty sub-types below |
| (v) | **Default-protection covenants** | "the contractual provisions governing the exposure to the entity provide for a high degree of protection for creditors in case of a default of the entity" |
| (vi) | **Termination protection** | "the main counterparty or other counterparties which are included in the scope of point (iv) will protect the creditors from the losses resulting from a termination of the project" |
| (vii) | **Asset/contract pledge** | "all assets and contracts necessary to operate the project have been pledged to the creditors to the extent permitted by applicable law" |
| (viii) | **Creditor control on default** | "creditors may assume control of the entity in case of its default" |

#### Art. 122B(5)(b)(iv) — Eligible Main-Counterparty Sub-Types

The "main counterparty" in (iv) must be one of the following three categories. Counterparties
falling outside these three categories disqualify the exposure from the 80% weight irrespective
of how creditworthy they are:

| Sub-type | Eligible Counterparty | Cross-reference |
|----------|------------------------|-----------------|
| (1) | A central bank, central government, regional government, local authority, public sector entity, **or** a corporate entity that would be assigned **a risk weight of 80% or lower** under Part Three Title II Chapter 2 of the CRR (the SA chapter) | PS1/26 Part / CRR Part Three Title II Ch. 2 |
| (2) | A multilateral development bank that would be assigned a **0% risk weight** | Art. 117(2) |
| (3) | An international organisation that would be assigned a **0% risk weight** | Art. 118(1) |

!!! warning "80% Counterparty Cap is the Most Material Gating Condition"
    The (iv)(1) corporate sub-type is restricted to counterparties that themselves attract a
    risk weight of 80% **or lower** under SA. This effectively requires the off-taker to be
    investment-grade rated (CQS 1–3 corporate: 20%/50%/75%) or to qualify for the Art.
    122(6) IG corporate weight (65%). A BB-rated or unrated corporate off-taker (100% RW
    under Art. 122(2)/(5)) **disqualifies** the 80% PF weight. This single condition is the
    most common reason high-quality PF status is denied in practice.

### Availability-Based Revenues — Definition (Art. 122B(6))

For the purposes of Art. 122B(5)(b)(iii), revenues are **availability-based** only if all
three of the following hold:

- **(a)** The entity is entitled to payments from its contractual counterparties **once
  construction is completed**, as long as contract conditions are fulfilled.
- **(b)** The revenues are sized to cover **operating and maintenance costs, debt service
  costs, and equity returns** as the entity operates the project.
- **(c)** The revenues are **not subject to swings in demand**, and are adjusted only for
  lack of performance or lack of availability of the asset to the public.

Demand-risk concessions (e.g. shadow toll roads where revenue rises and falls with traffic
volume) do **not** meet condition (c) and therefore cannot satisfy Art. 122B(5)(b)(iii) via
the availability-based limb. Such projects must instead rely on rate-of-return regulation
or a take-or-pay contract to qualify.

### CRR Comparison

CRR has no SA specialised lending sub-classes. Under CRR, all unrated corporate exposures
(including SL) receive the flat **100%** corporate weight under Art. 122(2). The 130% pre-op,
100% operational, and 80% high-quality operational weights are **all** Basel 3.1 introductions.
For rated SL, both frameworks fall through to the rated corporate table — but CRR does so
implicitly (no SL distinction at all), while Art. 122B(1) makes the rule explicit.

See [CRR sa-risk-weights spec](../crr/sa-risk-weights.md) for the unchanged CRR treatment
and [framework-comparison/key-differences](../../framework-comparison/key-differences.md#high-quality-pf-criteria-art-122b45)
for the side-by-side change summary.

---

## Covered Bond Exposures (Art. 129)

PRA PS1/26 modifies Art. 129 in-place — there is no separate "Art. 129A".

### Rated Covered Bonds (Art. 129(4), Table 7)

PRA PS1/26 Art. 129(4) Table 7 values are **identical** to the CRR Table 6A values.
The PRA did **not** adopt the BCBS CRE20.28–29 reductions.

| CQS of Issuing Institution | Risk Weight |
|-----------------------------|-------------|
| CQS 1 | 10% |
| CQS 2 | **20%** |
| CQS 3 | 20% |
| CQS 4 | **50%** |
| CQS 5 | **50%** |
| CQS 6 | **100%** |

!!! warning "PRA Deviation from BCBS — PRA Table 7 Unchanged from CRR"
    BCBS CRE20.28–29 reduced certain rated covered bond risk weights (CQS 2: 20%→15%,
    CQS 4: 50%→25%, CQS 5: 50%→35%, CQS 6: 100%→50%). The PRA retained all six
    CRR values unchanged in PRA PS1/26 Art. 129(4) Table 7.

!!! success "P1.113 Fixed"
    `B31_COVERED_BOND_RISK_WEIGHTS` in `b31_risk_weights.py` now uses the correct PRA
    Table 7 values (identical to CRR). Previously used BCBS CRE20 values which
    understated capital for CQS 2 (15%→20%) and CQS 6 (50%→100%).

### Unrated Covered Bonds (Art. 129(5))

The derivation table is expanded from 4 to 7 entries to accommodate new institution
risk weights from ECRA and SCRA:

| Institution Senior Unsecured RW | Covered Bond RW | Art. 129(5) Sub-Para | Change |
|---------------------------------|-----------------|----------------------|--------|
| 20% | 10% | (a) | Unchanged |
| 30% | 15% | (aa) | **New** (ECRA CQS 2; SCRA Grade A, Art. 121(5)) |
| 40% | 20% | (ab) | **New** (SCRA Grade A) |
| 50% | 25% | (b) | ↑ from CRR 20% |
| 75% | 35% | (ba) | **New** (SCRA Grade B) |
| 100% | 50% | (c) | Unchanged |
| 150% | 100% | (d) | Unchanged |

**Where the issuer weight comes from, and in what order.** Art. 129(5) works on "the
risk weight assigned to senior unsecured exposures to the institution which issues
them", however that weight was set. The covered bond's counterparty carries the
issuer's standing in two input columns, lifted by the classifier to `cp_institution_cqs`
and `cp_scra_grade`, and `engine/sa/covered_bond.py::b31_unrated_cb_rw_expr` reads them
in this order:

1. The covered bond's **own** ECAI assessment (`cqs`), if any, takes Art. 129(4) Table 7
   and Art. 129(5) is not reached at all.
2. The issuer's ECAI step (`institution_cqs`) through Art. 120 Table 3 — CQS 2 (30%)
   and CQS 3 (50%) are where Basel 3.1 departs from CRR (15% and 25%, both 20% under
   CRR).
3. An unrated issuer's SCRA grade (`scra_grade`) through Art. 121 Table 5 and
   paragraph 5 — Art. 121(1) grades only institutions "for which a credit assessment
   by a nominated ECAI is not available", so a grade beside an ECAI step is not read.
4. Neither: the Grade C issuer weight (150%), so 100%.

**Coverage.** Two registered reporting portfolios reach this derivation through the
full pipeline. `rw-ladder` holds two unrated covered bonds whose issuers carry an ECAI
step (CQS 2 and 3), which puts figures on OF 07.00 rows 0171 (15%) and 0181 (25%) of
the covered-bond sheet (z0013) and the Total sheet, and so under the Bank's rules over
them (`boe_b0493` / `boe_b0494` on z0013, `boe_b1018` / `boe_b1019` on z0001).
`unrated-covered-bond` (`tests/fixtures/reporting_unrated_covered_bond_portfolio.py`,
in `RUNS` under both regimes, SA permission only) adds what that book does not reach:
the SCRA arm (step 3), the only registered covered bonds whose issuer carries
`scra_grade`; the precedence of steps 1-2 and the step 4 default; and the only
covered-bond-sheet figures on rows 0190 (35%), 0200 (50%) and 0230 (100%), and under
CRR on rows 0200 and 0230. Each limb is asserted per leg in both regimes. Weights:
`tests/acceptance/test_p5_12_art_129_5_unrated_covered_bond_pipeline.py`; rows and
rules: `tests/acceptance/reporting/test_of07_unrated_covered_bond_rows.py`.

### Covered Bond Due Diligence CQS Step-Up (Art. 129(4A))

**Regulatory text.** PRA PS1/26 Art. 129(4A) (p. 61) reads:

> An institution shall conduct due diligence to ensure that the external credit assessments
> appropriately and prudently reflect the creditworthiness of the eligible covered bonds to
> which the institution is exposed. If the due diligence analysis reflects higher risk
> characteristics than that implied by the credit quality step of the exposure, the
> institution shall assign a risk weight associated with a credit quality step that is at
> least one step higher than the risk weight determined by the external credit assessment.

**Trigger.** The step-up is driven by the *credit quality step* of the ECAI assessment used
under Art. 129(4) Table 7 (rated eligible covered bonds). The trigger is the firm's own DD
finding that the CQS mapping understates the bond's credit risk. For unrated covered bonds
risk-weighted via the Art. 129(5) institution-RW derivation chain, the step-up still applies
indirectly where the underlying institution exposure is itself stepped up under
Art. 120(4) — the derivation table at [Covered Bonds — Unrated](#unrated-covered-bonds-art-1295)
then yields the correspondingly higher covered-bond RW.

**Effect.** Worked one-step uplifts against Art. 129(4) Table 7 (rated covered bonds):

| Source CQS | Table 7 RW | Stepped-Up CQS | Stepped-Up RW | Change |
|------------|-----------|----------------|---------------|--------|
| CQS 1 | 10% | CQS 2 | 20% | +10pp |
| CQS 2 | 20% | CQS 3 | 20% | 0pp (plateau — CQS 2/3 both 20%) |
| CQS 3 | 20% | CQS 4 | 50% | +30pp |
| CQS 4 | 50% | CQS 5 | 50% | 0pp (plateau — CQS 4/5 both 50%) |
| CQS 5 | 50% | CQS 6 | 100% | +50pp |
| CQS 6 | 100% | — | 100% | Capped (already bottom of Table 7) |

Like Art. 120(4) for institutions, two CQS→CQS transitions (2→3 and 4→5) yield no numerical
change because Table 7 assigns identical RWs to those adjacent steps. The uplift is required
regardless — Art. 129(4A) mandates the CQS reassignment, even if the RW happens to coincide.
This matters for any downstream process that keys off CQS rather than RW (e.g. disclosure).

**Distinction from Art. 110A.** Art. 129(4A) is a narrower, rated-covered-bond-only rule with
a minimum one-step CQS uplift (at least one step, not exactly one);
[Art. 110A](#due-diligence-obligation-art-110a) applies to every non-exempt SA exposure
(including unrated covered bonds) and sets no risk-weight mechanic of its own.
Where both would apply, the final RW is
`max(RW_Art_129_4A, RW_Art_110A_override, RW_Table_7)`.

**Parallel provisions.** Art. 129(4A) is textually near-identical to two other class-specific
step-up rules in PS1/26:

| Provision | Obligor class | RW reference |
|-----------|---------------|--------------|
| Art. 120(4) | Rated institutions | Art. 120(1) Table 3 |
| Art. 122(4) | Rated corporates | Art. 122(1) Table 6 |
| **Art. 129(4A)** | **Covered bonds** | **Art. 129(4) Table 7 / Art. 129(5) unrated derivation** |

All three share the same trigger ("DD reveals higher risk than implied by the CQS") and the
same consequence ("at least one CQS step higher"). CRR has no equivalent provision for any
of the three classes — the rules are Basel 3.1-only.

**Implementation status.** The calculator does not yet implement a dedicated Art. 129(4A)
branch. Firms currently carry Art. 129(4A) findings through the Art. 110A pathway: set
`due_diligence_override_rw` on the covered-bond loan or contingent to the next-CQS-band weight (e.g.
CQS 3 → 50% to reflect a stepped-up CQS 4 treatment), and the SA calculator will apply it as
a directional floor (see [Implementation](#implementation) above). This is functionally
equivalent and captured in the output via the `due_diligence_override_applied` audit column.

!!! warning "Firm responsibility — not an engine determination"
    The engine does not evaluate whether a DD finding is material enough to trigger
    Art. 129(4A). The firm determines when the step-up applies; the calculator only
    applies the resulting RW as a floor. Evidence that the step-up has been considered
    should be traceable to the firm's DD process documentation — particularly relevant
    for covered bonds, where Art. 129(7) already requires the firm to receive semi-annual
    portfolio information on the cover pool.

---

## Defaulted Exposures (Art. 127)

See [Defaulted Exposures Specification](defaulted-exposures.md) for the full treatment.

Summary: provision-coverage split — ≥20% provisions → 100% RW, <20% → 150% RW.
Secured portion retains collateral-based RW. RESI RE non-income exception: flat 100%.

---

## High-Risk Exposures (Art. 128)

PRA PS1/26 **re-introduces** the high-risk exposure class that was previously omitted
from UK onshored CRR. An institution shall assign a **150%** risk weight to exposures
that are associated with particularly high risk (Art. 128(1)).

**Regulatory Reference:** PRA PS1/26 Art. 128 (ps126app1.pdf p. 59)

### Assessment Criteria (Art. 128(3))

When assessing whether an exposure is associated with particularly high risk, an
institution shall take into account the following risk characteristics:

- **(a)** there is a high risk of loss as a result of a default of the obligor;
- **(b)** it is impossible to assess adequately whether the exposure falls under
  point (a).

### Paragraph Status

| Paragraph | Status under PS1/26 | Note |
|-----------|---------------------|------|
| Art. 128(1) | **Active** — 150% RW | Corresponds to CRR Art. 128(1) immediately before Treasury revocation |
| Art. 128(2) | **Left blank** | The original EU CRR Art. 128(2) list of specific high-risk categories (e.g. venture capital, speculative immovable property financing) is **not carried forward** by PRA |
| Art. 128(3) | **Active** — assessment criteria | Corresponds to CRR Art. 128(3) immediately before Treasury revocation |

### Class Waterfall Position

Under the Art. 112 Table A2 exposure class waterfall, high-risk items sit at
**priority 4**, after securitisation positions (1), CIU units (2) and subordinated
debt / equity / own funds instruments (3). Equity therefore takes precedence over
high-risk treatment — venture capital and private equity exposures are classified
as equity under [Art. 133](equity-approach.md), not as high-risk items under
Art. 128, even though Art. 128(2) historically listed them.

### CRR Comparison

Under current UK CRR (pre-2027), Art. 128 was **omitted** by The Capital Requirements
Regulation (Amendment) Regulations 2021 (SI 2021/1078), reg. 6(3)(a), effective
1 January 2022. The high-risk exposure class is a **dead letter under current UK CRR**;
exposures that would otherwise be classified as high-risk fall through to their
counterparty's standard exposure class. PS1/26 reintroduces Art. 128 from
1 January 2027 with paragraphs 1 and 3 only.

See also: [CRR high-risk treatment](../crr/sa-risk-weights.md#high-risk-exposures-art-128).

!!! note "Art. 131 left blank under PS1/26"
    Article 131 of PS1/26 is titled **"Exposures to Institutions and Corporates with a
    Short-Term Credit Assessment"** and carries the marker **"[Note: Provision left
    blank]"** (ps126app1.pdf p. 62). The PS1/26 Art. 131 slot is therefore **dead
    letter** under Basel 3.1.

    Short-term ECAI assessments are no longer handled at Art. 131 under Basel 3.1 —
    short-term treatments are now embedded directly in the class-specific articles:

    - Institutions: [Art. 120(2B), Table 4A](#ecra-short-term-ecai-art-1202b-table-4a)
    - Corporates: [Art. 122(3), Table 6A](#short-term-corporate-ecai-art-1223-table-6a)

    This is a **structural simplification** vs CRR (where Art. 131 / Table 7 supplied a
    cross-class short-term CQS mapping — see
    [CRR Art. 131 short-term assessments](../crr/sa-risk-weights.md#short-term-assessments-crr-art-131-table-7)).
    High-risk treatment under PS1/26 is driven **exclusively** by the reintroduced
    Art. 128 above; it is not implied by, derived from, or routed through Art. 131.

---

## CIU Exposures (Art. 132)

Under Basel 3.1, CIU (Collective Investment Undertaking) exposures that cannot be looked
through receive a **1,250%** fallback risk weight (Art. 132(2)). This is a significant
increase from the CRR treatment and differs from the equity risk weights (250%/400%)
that might otherwise apply.

!!! warning "CIU Fallback = 1,250%"
    The 1,250% fallback applies to CIUs where the institution cannot apply the
    look-through approach (Art. 132a) or the mandate-based approach (Art. 132b).
    This is equivalent to a full capital deduction and applies regardless of the
    underlying asset composition of the fund.

---

## Equity (Art. 133)

See [Equity Approach Specification](equity-approach.md) for the full treatment.

Summary: exchange-traded/listed/unlisted 250%, higher-risk (unlisted + business < 5yr) 400%, subordinated debt 150%,
central bank 0%, government-supported 250%. Transitional phase-in 2027–2030. The end-state
risk weights apply from **1 January 2030**:

| Equity Type | End-State RW | Reference |
|-------------|-------------|-----------|
| Standard equity (listed/unlisted) | 250% | Art. 133(3) |
| Higher risk (unlisted + business < 5 years) | 400% | Art. 133(4) |
| Subordinated debt / non-equity own funds | 150% | Art. 133(5) |

---

## Basel 3.1 Changes Summary

- **Institution ECRA** (Art. 120): CQS 2 reduced to 30% — Done
- **Institution SCRA** (Art. 121): New grade-based approach with Grade A enhanced 30% — Done
- **Corporate sub-categories** (Art. 122(4)–(11)): SME 85%, IG 65%, non-IG 135% — Done
- **RE qualifying criteria** (Art. 124A): 6-criteria gate for preferential RE weights — Done
- **Other RE fallback** (Art. 124J): 150% / counterparty RW / max(60%, cpty RW) — Done
- **RRE loan-splitting** (Art. 124F–124G): Secured 20% / unsecured counterparty — Done
- **CRE loan-splitting** (Art. 124H): Secured 60% / unsecured counterparty — Done
- **CRE income-producing** (Art. 124I): PRA 2-band (100%/110%) — Done
- **SA Specialised Lending** (Art. 122A–122B): Type-specific weights, incl. 80% high-quality PF — Done
- **Currency mismatch** (Art. 123B): 1.5× multiplier, 150% cap — Done
- **Defaulted provision-coverage** (Art. 127): 100%/150% split — Done
- **High-risk re-introduced** (Art. 128): 150% RW reactivated by PS1/26 (paragraphs 1 & 3 only; para 2 left blank); reverses the SI 2021/1078 omission under UK CRR — Documented
- **Art. 131 left blank** (Short-term ECAI for institutions/corporates): PS1/26 leaves Art. 131 blank; short-term treatment is now embedded in Art. 120(2B) Table 4A and Art. 122(3) Table 6A
- **Retail threshold** (Art. 123): Changed to GBP 880,000 — Done
- **CIU fallback** (Art. 132(2)): 1,250% for non-look-through CIUs — Documented
- **Short-term ECAI** (Art. 120(2B), Art. 122(3)): Issue-specific rating rows feed Tables 4A and 6A for qualifying short-term assessments.
- **SCRA trade finance** (Art. 121(4)): ≤6m trade goods exception for short-term weights — Documented
- **Supporting factors removed** (Art. 501/501a): SME replaced by 85% class — Done
- **Covered bonds rated** (Art. 129(4), Table 7): PRA retains CRR values — spec correct; code bug P1.113
- **Covered bonds unrated** (Art. 129(5)): Expanded 7-entry derivation table for SCRA weights — Done
- **Non-UK unrated PSE/RGLA**: Sovereign CQS-derived weights apply; flat 100% incorrect — code bug P1.112

---

## Key Scenarios

| Scenario ID | Description | Expected RW |
|-------------|-------------|-------------|
| B31-A1 | UK Sovereign CQS 1 | 0% |
| B31-A2 | UK Sovereign unrated | 100% |
| B31-A3 | UK Institution CQS 2 (ECRA) | 30% |
| B31-A4 | Rated corporate CQS 3 | 75% |
| B31-A5 | Unrated corporate (general, no PRA permission) | 100% |
| B31-A6 | Residential RE, 70% LTV (loan-splitting) | Blended: 20% secured + counterparty unsecured |
| B31-A7 | Income-producing commercial RE, 75% LTV | 100% |
| B31-A8 | Retail exposure | 75% |
| B31-A9 | SME corporate (turnover ≤ £44m) | 85% |
| B31-A10 | SME retail (under GBP 880k threshold) | 85% |
| B31-A11 | Non-qualifying income-producing RE (`is_qualifying_re=False`) | 150% (Art. 124J(1)) |

## Acceptance Tests

| Group | Scenarios | Tests | Pass Rate |
|-------|-----------|-------|-----------|
| B31-A: Standardised Approach | A1–A10 | 14 | 100% (14/14) |
