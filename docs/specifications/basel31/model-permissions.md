# Model Permissions Specification

Basel 3.1 approach restrictions under Art. 147A limiting which exposure classes may use A-IRB,
and routing exposures to F-IRB, slotting, or SA based on regulatory constraints.

**Regulatory Reference:** PRA PS1/26 Art. 147A; PS1/26 Glossary p. 78 (LFSE definition, corresponds to CRR Art. 142(1)(4))
**Test Group:** B31-M

---

## Requirements Status

| ID | Requirement | Priority | Status |
|----|-------------|----------|--------|
| FR-11.1 | Art. 147A approach restriction routing | P0 | Done |
| FR-11.2 | FSE restriction: all FSEs → F-IRB only (Art. 147A(1)(e)) | P0 | Done |
| FR-11.3 | Large corporate restriction: revenue >£440m → F-IRB only (Art. 147A(1)(e)) | P0 | Done |
| FR-11.4 | Institution exposure → F-IRB only, Art. 147A(1)(b) (no A-IRB) | P0 | Done |
| FR-11.5 | Equity exposure → SA only (Art. 147A(1)(h) per Art. 147(2)(e)) | P0 | Done |
| FR-11.6 | Sovereign + all quasi-sovereigns (RGLA, PSE, MDB per Art. 117, Int'l Org per Art. 118) → SA only (Art. 147A(1)(a)) | P0 | Done |
| FR-11.7 | IPRE/HVCRE → Slotting only, Art. 147A(1)(c), where an IRB permission covers the exposure; SA with no IRB permission (Art. 107(1)) or with an Art. 148 / 150 SA permission | P0 | Done |
| FR-11.8 | Model permissions config and fallback logic | P0 | Done |

---

## Overview

Art. 147A introduces **mandatory approach restrictions** that limit which exposure classes may use
the Advanced IRB (A-IRB) approach under Basel 3.1. These restrictions address concerns about
model risk in areas where internal estimates have proven unreliable or insufficiently validated.

The restrictions are enforced in the classifier stage of the pipeline, after hierarchy resolution
and before calculation. Exposures that fail the Art. 147A check are routed to a permitted approach.

## Art. 147A Approach Restrictions

### Restriction Table

The letter scheme in Art. 147A(1) points to sub-classes in **Art. 147(2)**
(verified against PRA PS1/26 ps126app1.pdf pp.88, 92–93, 17 Apr 2026). Financial
corporates and large corporates are **grouped together** under point (c)(ii) of
Art. 147(2) — both are handled by Art. 147A(1)(**e**), not by separate letters.

| Exposure Class | Permitted Approaches | Restriction | Reference |
|---------------|---------------------|-------------|-----------|
| Sovereign (incl. central banks and quasi-sovereigns: RGLA, PSE, MDB, Int'l Org with 0% RW) | SA only | No IRB permission | Art. 147A(1)(a) → Art. 147(2)(a) |
| Institution | F-IRB only (SA with permission) | A-IRB not permitted | Art. 147A(1)(b) → Art. 147(2)(b) |
| SL IPRE / HVCRE | SA or Slotting only | No F-IRB or A-IRB | Art. 147A(1)(c) → Art. 147(2)(c)(i) |
| SL — OF / PF / CF | SA, F-IRB, A-IRB or Slotting | Subject to granted permission | Art. 147A(1)(d) → Art. 147(2)(c)(i) |
| **Financial corporate (all FSEs) AND Large corporate (revenue > £440m)** | **F-IRB only** (SA with permission) | A-IRB not permitted — both sub-classes share one rule under Art. 147(2)(c)(ii) | **Art. 147A(1)(e)** → Art. 147(2)(c)(ii) |
| Other general corporate (non-FSE, revenue ≤ £440m) | F-IRB (default); A-IRB with Art. 143(2A)/(2B) permission | A-IRB available only with explicit permission | Art. 147A(1)(f) → Art. 147(2)(c)(iii) |
| Retail (mortgage, QRRE, other) | A-IRB (SA with permission) | **Carry-forward from CRR** — retail has always been A-IRB-only (CRR Art. 151(7) mandated own-LGD/own-CCF for retail; F-IRB was only available for sovereign/institution/corporate under CRR Art. 151(8)). Not a new B31 restriction. | Art. 147A(1)(g) → Art. 147(2)(d); cf. CRR Art. 151(7) |
| Equity | SA only | IRB equity approaches removed (Art. 155 left blank) | Art. 147A(1)(h) → Art. 147(2)(e) |

!!! info "Art. 147A(1)(a) Scope — All 0% RW Quasi-Sovereigns Are SA-Only"
    Art. 147A(1)(a) restricts the whole of Art. 147(2)(a) — "central governments, central
    banks **or quasi-sovereigns**" — to the Standardised Approach. The "quasi-sovereign"
    scope captures every SA exposure that the Part routes to a 0% sovereign-equivalent
    risk weight, including:

    - **UK / third-country RGLAs** treated as central government (Art. 115(1)-(2), Art. 115(3A));
    - **Public sector entities (PSEs)** treated as central government (Art. 116(1)-(2),
      Art. 116(3A)) or assigned 0% by the competent authority (Art. 116(4), not retained
      under PS1/26);
    - **Multilateral development banks (MDBs)** listed in Art. 117(2) — IBRD, IFC, IADB,
      ADB, AfDB, CoE Development Bank, Nordic Investment Bank, Caribbean Development Bank,
      EBRD, EIB, EIF, MIGA, IFFIm, IsDB, IDA, AIIB. Other (rated) MDBs under Art. 117(1)
      also fall within Art. 147(2)(a) for approach-routing purposes even when their SA
      weight is not 0%;
    - **International organisations** listed in Art. 118(1) — European Union, IMF, BIS,
      and the other named bodies.

    All of the above are therefore **excluded from any IRB approach** regardless of the
    firm's model permissions. This mirrors the classifier rule in
    [`../common/hierarchy-classification.md#basel-31-approach-restrictions-art-147a`](../common/hierarchy-classification.md#basel-31-approach-restrictions-art-147a).

!!! note "Art. 147A(1)(e) — FSEs and Large Corporates Share One Restriction"
    Under PRA PS1/26, **Art. 147A(1)(e)** covers both financial sector entities (FSEs,
    defined in Art. 4(1)(27)) and large corporates (revenue > £440m) because Art. 147(2)(c)(ii)
    groups them into the single sub-class "financial corporates and large corporates".
    Both are restricted to **F-IRB** (or SA with permission) — A-IRB is not available.
    The LFSE **total-assets** threshold — **GBP 79 billion** under PS1/26 Glossary p. 78
    (corresponds to CRR Art. 142(1)(4), which sets **EUR 70 billion** under CRR) — is a
    **separate** provision that drives the 1.25× correlation multiplier (Art. 153(2));
    it does NOT determine the approach restriction in Art. 147A(1)(e). Small FSEs below
    the LFSE threshold are still restricted to F-IRB under Art. 147A(1)(e).

!!! note "Earlier drafts incorrectly cited Art. 147A(1)(d) for large corporates"
    Previous versions of this spec cited "Art. 147A(1)(d)" for the large-corporate
    F-IRB restriction. That letter actually covers object/project/commodities finance
    under Art. 147(2)(c)(i). The authoritative rule for both large corporates and FSEs
    is Art. 147A(1)(**e**), verified against ps126app1.pdf p.92.

!!! info "Retail A-IRB-Only Is a CRR Carry-Forward, Not a New B31 Restriction"
    Art. 147A(1)(g) formalises — in the new structured Basel 3.1 wording — a rule that
    has been in force since the original CRR. Under **CRR Art. 151(7)**, firms applying
    IRB to retail (Art. 147(2)(d)) were **required** to provide own estimates of LGDs
    and conversion factors, i.e. A-IRB. **CRR Art. 151(8)** restricted F-IRB (supervisory
    LGDs under Art. 161(1) and supervisory CCFs under Art. 166(8)(a)–(d)) to exposure
    classes (a)–(c) — sovereigns, institutions, and corporates — with retail explicitly
    excluded from that list.

    The Basel 3.1 changes for retail are **not** about removing F-IRB (it was never
    available) — they are:

    - **New input floors**: PD floor 0.05% QRRE transactor / 0.10% non-transactor / 0.05% mortgage /
      0.10% other retail (Art. 160(1a)/(2)); LGD floors per Art. 164(4); EAD floors per
      Art. 166 — see [`airb-calculation.md`](airb-calculation.md).
    - **Subclass redefinition**: QRRE transactor/non-transactor split (PRA Glossary p.9);
      £90k single-obligor threshold in Art. 147(5A)(c).
    - **Maturity parameter unchanged**: `M = 1` continues to apply to retail under
      Art. 154(1)(c), as it did under CRR. This is a property of the retail IRB formula,
      not an Art. 147A restriction.

    See [`../../framework-comparison/key-differences.md#irb-approach-restrictions`](../../framework-comparison/key-differences.md#irb-approach-restrictions)
    for the full CRR-vs-B31 approach matrix, where the retail row correctly shows "A-IRB | A-IRB".

### Large Corporate Definition

**Art. 147A(1)(e) via Art. 147(2)(c)(ii):** A corporate exposure is classified as
"large corporate" if:

- The obligor's **consolidated annual revenue** exceeds **£440 million** (GBP)
  (Art. 147(4C)(b)(ii)), and
- the exposure is **not** in the specialised-lending subclass (Art. 147(4C)(a)).

Limb (a) qualifies the FSE limb (b)(i) as well: a specialised-lending row (one with an
`sl_type` from the specialised-lending table) is routed by Art. 147A(1)(c)/(d), so an
object / project / commodities-finance row with an A-IRB permission keeps its own LGD
whatever its obligor's revenue or FSE flag.

The revenue test reads the entity types `corporate` and `company` (the documented alias;
`LARGE_CORPORATE_TEST_ENTITY_TYPES` in `data/schemas.py`). Before P1.321 it read only the
literal `corporate`, so a large `company` escaped to A-IRB. A null-revenue `corporate` /
`company` with no SME-confirming group assets is treated as large (an engine convention,
the conservative direction) and raises CLS008. How to route a `specialised_lending`-typed
obligor with no specialised-lending record is an open owner decision — see
[the classification spec](../common/hierarchy-classification.md#large-corporate-revenue-threshold-basel-31).

!!! warning "Distinct Thresholds — Approach Restriction vs Correlation Multiplier"
    The **£440m revenue** threshold (Art. 147A(1)(e), via Art. 147(2)(c)(ii)) for the
    large-corporate approach restriction is entirely distinct from the LFSE
    **total-assets** threshold (**GBP 79 billion** under PS1/26 Glossary p. 78;
    EUR 70 billion under CRR Art. 142(1)(4)) for the FSE correlation multiplier.
    They target different populations and use different metrics:

    - **Art. 147A(1)(e)**: revenue-based (large corporates) and entity-type based (all FSEs),
      restricts A-IRB → F-IRB.
    - **LFSE threshold** (PS1/26 Glossary / CRR Art. 142(1)(4)): asset-based, applies 1.25×
      correlation uplift under Art. 153(2).

### Financial Sector Entity (FSE) Definition

**Art. 4(1)(27), Art. 147A(1)(e):** An FSE is an entity whose primary business involves:

- Banking, insurance, asset management, or financial intermediation

**All FSEs** (regardless of size) are restricted to F-IRB under Art. 147A(1)(e). This includes
both regulated and unregulated financial entities.

Separately, a **large FSE (LFSE)** — total assets ≥ **GBP 79 billion** under PS1/26 Glossary
p. 78 (CRR equivalent: ≥ EUR 70 billion per Art. 142(1)(4)) — receives the 1.25x correlation
multiplier under Art. 153(2). This correlation uplift is distinct from the approach restriction —
even small FSEs that do not trigger the correlation multiplier are still restricted to F-IRB.

### IPRE/HVCRE Routing

**Art. 147A(1)(c)** (via Art. 147(2)(c)(i)): Income-producing real estate (IPRE) and
high-volatility commercial real estate (HVCRE) exposures must use either the
**Standardised Approach** (with Art. 148 / Art. 150 permission) or the **Slotting Approach**.
F-IRB and A-IRB are **not** available for IPRE/HVCRE. In practice, most firms without
an Art. 148/150 SA permission for these sub-classes will route to slotting.

Art. 147A sits in the IRB Part and binds only a firm permitted to use IRB: PS1/26 Art.
107(1) — institutions *"shall apply either the Standardised Approach ... or, if permitted by
the PRA in accordance with ... Article 143, the IRB Approach"* — and the Slotting Approach is
one of the Art. 143(2A) IRB approaches. The classifier therefore forces an IPRE / HVCRE row
onto slotting only when a permission covering it exists
(`engine/classify/permissions.py::build_sl_irb_permission_expr`):

| Permission source | Forced slotting when | Otherwise |
|---|---|---|
| `PermissionMode.STANDARDISED`, default (SA-only) map | never | SA |
| Org-wide `irb_permissions` map | the `specialised_lending` class grants slotting, F-IRB or A-IRB | SA |
| `PermissionMode.IRB` with `model_permissions` | a slotting / F-IRB / A-IRB row for `specialised_lending` matches the exposure (model_id, geography, book) **and** no matching `standardised` row exists (Art. 148 / 150 — limb (i)) | SA |
| `PermissionMode.IRB` without `model_permissions` | never | SA |

An F-IRB or A-IRB permission covering IPRE still yields slotting, never F-IRB / A-IRB. Before
review IV-02 / RG-01 the forcing fired with no permission at all — including on the default
SA-only factory — and over an Art. 150 standardised row.

## Permission Configuration

Model permissions are configured via the `model_permissions` input data source, which specifies
per-exposure-class and per-model approach permissions:

```python
config = CalculationConfig.basel_3_1(
    irb_approach_permissions={
        ExposureClass.CORPORATE: ApproachType.AIRB,
        ExposureClass.RETAIL: ApproachType.AIRB,
        ExposureClass.INSTITUTION: ApproachType.FIRB,  # A-IRB not permitted
    }
)
```

### Routing Precedence

The classifier applies restrictions in the following order:

1. **Art. 147A hard constraints** — exposure class-level restrictions (equity→SA,
   sovereign/RGLA/PSE/MDB/international organisation→SA, institution→F-IRB, all FSEs→F-IRB,
   IPRE/HVCRE→slotting where an IRB permission covers them, retail→A-IRB) override
   any permission
2. **Threshold-based restrictions** — large corporate (>£440m revenue) overrides A-IRB permission
   to F-IRB
3. **Model permissions** — firm-specific approach permissions from the `model_permissions` table
4. **Fallback** — exposures with no valid permission fall back to SA

!!! note "Implementation"
    Art. 147A routing is implemented in the classify stage package
    `src/rwa_calc/engine/classify/` (specifically `approach.py` / `permissions.py`).
    Model permissions are loaded from the `model_permissions` data source and resolved
    at the exposure level. Invalid `model_id` values fall back to SA silently.

## Art. 143(2A)/(2B) — A-IRB Permission Conditions for Other General Corporates

For "other general corporates" (Art. 147(2)(c)(iii) — non-FSE corporates with consolidated
revenue ≤ £440m), Art. 147A(1)(f) makes the **Foundation IRB Approach the default** IRB
treatment, and the **Advanced IRB Approach is available only where the PRA has granted
permission under Art. 143(2A) or Art. 143(2B)**. This subsection documents the substantive
conditions a firm must satisfy to obtain that A-IRB permission.

### Routing Reminder (Art. 147A(1)(f))

| Condition | Approach used |
|-----------|---------------|
| SA permission granted under Art. 148 or Art. 150 | Standardised Approach |
| **A-IRB permission granted under Art. 143(2A) or (2B)** | **Advanced IRB Approach** |
| All other other-general-corporate exposures | Foundation IRB Approach (default) |

> **Verbatim source:** PRA PS1/26 Appendix 1, p. 92 (Art. 147A(1)(f)).

### When Each Permission Article Applies

| Article | Trigger | Object of the application |
|---------|---------|---------------------------|
| **Art. 143(2A)** | Initial IRB permission application (firm has no current IRB permission for the class/subclass/type) | Firm declares, **per exposure class / subclass / type**, whether it proposes to adopt the Slotting Approach, the Foundation IRB Approach, or the Advanced IRB Approach **instead of the Standardised Approach** |
| **Art. 143(2B)** | Subsequent application by a firm that already has an IRB permission, seeking to **move up the IRB hierarchy** (e.g. SA → IRB, Slotting → F-IRB, Slotting → A-IRB, **F-IRB → A-IRB**) | The "more sophisticated" approach for the chosen exposure class / subclass / type |

For other general corporates, an A-IRB application will be **Art. 143(2B)** in the typical
case — the firm is already running F-IRB (the Art. 147A(1)(f)(iii) default) on those
exposures and is now applying for A-IRB on top.

### Substantive Permission Test — "Materially Comply With This Part"

Both Art. 143(2A) and Art. 143(2B) gate permission on the same substantive standard: the
applicant must **demonstrate to the satisfaction of the PRA** that its proposed
arrangements **materially comply with Part 3 (Credit Risk: IRB)**. The two paragraphs
operationalise that test slightly differently:

**Art. 143(1)(b) standard (referenced by Art. 143(2A) initial applications):**

> "An institution shall be considered to materially comply with this Part if:
> (i) the effect of any non-compliance is immaterial for each of its rating systems; and
> (ii) the overall effect of any non-compliance is immaterial."
>
> — PRA PS1/26 Appendix 1, p. 81 (Art. 143(1)(b))

**Art. 143(2C) standard (referenced by Art. 143(2B) sophistication applications):**

> "The change proposed in an application shall be considered to materially comply with
> this Part if it fully complies with this Part or if both of the following conditions
> are met:
> (a) the effect of any non-compliance for each of the institution's relevant rating
> systems would be immaterial if the institution made the proposed change; and
> (b) the overall effect of the non-compliance would be immaterial if the institution
> made the proposed change."
>
> — PRA PS1/26 Appendix 1, p. 82 (Art. 143(2C))

Both tests apply at **two levels**: the individual rating system, and the overall IRB
permission perimeter. Material non-compliance at either level is sufficient to deny
permission.

### High-Level Requirements the Rating System Must Meet (Art. 144(1))

"Materially comply with this Part" is a forward-reference to the substantive minimum
requirements in Article 144 onwards. For an A-IRB other-general-corporate application,
each rating system in scope must satisfy **all** of the following (PRA PS1/26 Appendix 1,
pp. 86–87, Art. 144(1)):

| Letter | Requirement (paraphrased; see PDF for verbatim text) |
|--------|--------------------------------------------------------|
| (a) | Meaningful assessment of obligor and transaction characteristics, meaningful differentiation of risk, accurate and consistent quantitative estimates of risk |
| (b) | **Use test** — internal ratings, default and loss estimates play an *essential role* in risk management, decision-making, credit approval, internal capital allocation and corporate governance |
| (c) | **Independent credit risk control unit** responsible for each rating system, free from undue influence |
| (d) | All relevant data collected and stored to support credit risk measurement and management |
| (e) | Each rating system **documented** (design rationale) and **validated** |
| (f) | Each rating system has been validated **prior to permission** for an appropriate time period, with assessed suitability for the rating system's range of application and any necessary changes made |
| (g) | Firm has computed IRB own-funds requirements and can submit Reporting (CRR) Part Article 430 returns |
| (h) | Each exposure in the rating system's range of application has been (and continues to be) assigned to a rating grade or pool |

Article 144(1A) extends each of these obligations to **third-party (vendor) rating
systems and models** — the firm cannot offload compliance to a vendor.

### Minimum Data History — Art. 145

Article 145 sets the minimum **prior experience** thresholds. For A-IRB on
other general corporates, the relevant requirements are (PRA PS1/26 Appendix 1, pp. 87–88):

| Paragraph | Requirement |
|-----------|-------------|
| **Art. 145(1)** | The applicant must demonstrate it has been using rating systems "broadly in line with the requirements set out in Section 6 for internal risk measurement and management purposes for **at least three years** prior to its qualification to use the IRB Approach" — for the IRB exposure classes in question. |
| **Art. 145(2)** | A firm applying for A-IRB on **non-retail** exposures (which includes other general corporates) must demonstrate that it "has been **estimating and employing own estimates of LGDs, and conversion factors or EADs**, in a manner that is broadly consistent with the requirements for use of own estimates of those parameters set out in Section 6 for **at least three years** prior to qualification to use the Advanced IRB Approach for non-retail exposures." |
| **Art. 145(3)** | When extending an existing IRB permission to additional exposures, the firm must demonstrate that its prior experience is sufficient for the additional scope. If the new exposures are *significantly different* from the existing coverage, the firm must submit fresh documentary evidence that the three-year tests in (1) and (2) are met for the new scope. |

The Art. 145(2) three-year own-estimate track record is the **A-IRB-specific gate** —
F-IRB applicants need only the (1) three-year IRB-broadly-consistent track record, while
A-IRB applicants must also evidence three years of own-LGD and own-CCF/EAD estimation.

> **Cross-reference to Section 6 minimum requirements.** Art. 144(1) and Art. 145 both
> point to the detailed minimum requirements in Section 6 of Part 3 (Articles 169–191 in
> the PS1/26 numbering — rating system structure, risk quantification, validation, use
> test, data maintenance, internal governance, and the Article 181 / Article 182
> requirements specific to **own estimates of LGD** and **own estimates of conversion
> factors**). Those articles are the substantive content the PRA tests against the
> "materially complies" standard. They are out of scope for this routing-focused page.

### Application Process (PS1/26 / FSMA Framework)

The mechanical process for lodging an Art. 143(2A) or (2B) application is governed by
the FSMA permission framework rather than by Art. 143 itself:

- **Permission instrument:** Art. 143(1) and (2A), and Art. 143(2B) together with (2C),
  are each flagged as *"a permission under sections 144G and 192XC of FSMA to which
  Part 8 of the Capital Requirements Regulations applies"* (PS1/26 Appendix 1, pp. 81–82).
  The Capital Requirements Regulations Part 8 sets out the procedural rules (form of
  application, fees, PRA decision timetable, modification powers).
- **Per-class declaration (Art. 143(2A)):** The application must "make clear in relation
  to each exposure class, exposure subclass or type of exposures, as the case may be,
  its proposal to adopt one or more of [the Slotting Approach, F-IRB, A-IRB] instead of
  the Standardised Approach" (PS1/26 Appendix 1, p. 81). For other general corporates
  the relevant subclass is Art. 147(2)(c)(iii).
- **Documentation requirements:** Article 143E (PS1/26 Appendix 1, p. 86) prescribes
  the documentation that must accompany any change requiring PRA permission — including
  (a) description of the change, its rationale and objective, (d) technical and process
  documents, (e) reports of the institution's independent review or validation,
  (f) confirmation of management body approval under Article 189(1), and (g) the
  quantitative impact on RWA / EL where applicable.
- **Annual confirmation (Art. 143(4)(a)):** Once permission is granted, the firm must
  "at least annually, submit details to the PRA of all rating systems that are included
  within the scope of its IRB permission" (PS1/26 Appendix 1, p. 83).

### Ongoing Obligations After Permission Is Granted

Permission is not a one-shot event. Three articles impose continuing duties on a firm
holding A-IRB permission for other general corporates:

| Article | Continuing obligation |
|---------|------------------------|
| Art. 143(3) | **Material changes** to the range of application of a rating system, or to the rating system itself, require fresh PRA permission. The thresholds for "material" are quantified in Art. 143C — primarily a 1.5% change in group-level RWA or a 15% change in the rating system's own RWA range. |
| Art. 143(4) | Annual rating-system inventory submission and notification of all non-material changes via Art. 143D. |
| Art. 146 | If the firm **ceases to comply** with the requirements, it must notify the PRA "promptly" and either (a) demonstrate that the non-compliance is immaterial, or (b) submit and execute a remediation plan. Where the non-compliance results in a material RWA / EL reduction, **post-model adjustments** under Art. 146(3) must offset the impact. |

> **Stress testing and model risk management** are not addressed substantively in
> Art. 143 itself. The PRA's stress-testing obligations for IRB models flow from
> Section 6 (Art. 177 — stress tests used in assessment of capital adequacy) and from
> SS1/23 *Model risk management principles for banks* (which sits outside the CRR
> rulebook but applies to all PRA-authorised firms running internal models). Both apply
> to A-IRB models for other general corporates as for any other IRB rating system.

### Worked Routing Example

A firm with the following position:

- Has F-IRB permission for the corporate exposure class.
- Has not previously held A-IRB permission for any corporate subclass.
- Wishes to use A-IRB on other general corporates only (revenue ≤ £440m, non-FSE).

Submits an **Art. 143(2B)** application (existing IRB permission → more sophisticated
approach within the same class) for the *other general corporates* subclass under
Art. 147(2)(c)(iii). The application must:

1. Demonstrate at least **three years** of own-LGD and own-CCF/EAD estimates broadly
   consistent with Section 6 for the corporate population in scope (Art. 145(2)).
2. Show that each rating system in the proposed perimeter satisfies all eight
   high-level requirements in Art. 144(1)(a)–(h), including the use test and an
   independent credit risk control unit.
3. Pass the Art. 143(2C) materiality test — non-compliance immaterial both per rating
   system and overall.
4. Include the Art. 143E documentation pack (rationale, scope, technical docs, validation
   reports, management body approval, quantitative impact).

Until PRA permission is granted, **the classifier continues to route the relevant
exposures via Art. 147A(1)(f)(iii) to the Foundation IRB Approach** — the calculator
treats absence of an A-IRB `model_permissions` record exactly as the regulation does:
F-IRB by default for other general corporates, A-IRB only with explicit permission.

> **Implementation note.** The calculator does **not** evaluate any of the substantive
> Art. 143(2A)/(2B) gating criteria above; it trusts the `model_permissions` table as
> evidence that the firm holds the relevant PRA permission. See [Permission
> Configuration](#permission-configuration) for the data model and
> [`hierarchy-classification.md`](../common/hierarchy-classification.md#basel-31-approach-restrictions-art-147a)
> for the runtime routing logic.

## Art. 143(6)–(8) — Overseas Model Approach

Basel 3.1 introduces a structured **Overseas Model Approach** at Art. 143(6), with a
transitional grandfathering rule at Art. 143(7) for firms that already had a CRR
Art. 143 permission for the same approach as at 31 December 2026, and an ongoing
compliance requirement at Art. 143(8). This is a UK-specific addition — **CRR
Art. 143 contained no equivalent structured Overseas Model Approach**; PS1/26
codifies the substantive conditions and the eligible scope.

The "Overseas Model Approach" is defined in PS1/26 Glossary p. 79 as:

> "the use of non-UK rating systems developed to meet non-UK IRB requirements, in
> the calculation of UK consolidated capital requirements in accordance with a
> permission granted under Article 143(6)."
>
> — PRA PS1/26 Appendix 1, p. 79 (Glossary, "Overseas Model Approach")

!!! warning "Plan paraphrase correction"
    `DOCS_IMPLEMENTATION_PLAN.md` item D4.60 paraphrased Art. 143(7) as "institutions
    may continue using IRB approaches previously approved by an overseas regulator,
    subject to PRA notification". The actual rule is narrower: Art. 143(7) is a
    **transitional grandfathering** for firms that **already held a PRA permission**
    under CRR Art. 143 (as it stood on 31 December 2026) to use the Overseas Model
    Approach. After 31 December 2026 those firms are deemed to hold a permission
    under the new Art. 143(6); a fresh PRA application is **not** required, and the
    mechanism is **not** a unilateral notification by the firm. The substantive
    permission framework for the Overseas Model Approach itself sits in Art. 143(6),
    and the eligible scope is restricted to retail and SME corporate exposures of
    overseas subsidiaries in equivalent jurisdictions, capped at 7.5% of group RWA
    and 7.5% of group exposure value.

### Art. 143(6) — Substantive Permission to Use the Overseas Model Approach

Verbatim opening of Art. 143(6) (PS1/26 Appendix 1, p. 83):

> "An institution may, with the prior permission of the PRA, use the Overseas Model
> Approach, if it can demonstrate to the satisfaction of the PRA that its use of
> the Overseas Model Approach complies with the following conditions: …"

Conditions (a)–(k) (paraphrased; verbatim text on p. 83):

| Condition | Requirement |
|-----------|-------------|
| **(a) Aggregate cap** | Risk-weighted exposure amounts calculated under the Overseas Model Approach must be **≤ 7.5% of group credit-risk RWA** *and* the aggregate exposure value must be **≤ 7.5% of the group's total exposure value**, both measured on a consolidated basis **before** the output floor. |
| **(b) Equivalent-jurisdiction subsidiary** | The rating system's scope is limited to exposures **located within a subsidiary in an equivalent jurisdiction** (as determined under CRR Art. 114(7)); the model has been **reviewed and approved by the relevant overseas regulator** for the institution to calculate its **local** capital requirements; and the institution actually uses that model to calculate local capital requirements in that jurisdiction. |
| **(c) Eligible exposure types** | Only one or both of: (i) **retail exposures**; or (ii) **exposures to SMEs in the corporate exposure class** (Art. 147(5)(a)(ii)). |
| **(d) Empirical estimation** | PD / LGD / CCF / EAD outputs are derived using historical experience and empirical evidence, not purely judgement; estimates plausible, intuitive, and based on material drivers. |
| **(e) Comparable population** | Estimation data population, lending standards, and other relevant characteristics are comparable with the institution's exposures. |
| **(f) Sufficient sample / data period** | Sample size and data history sufficient to give confidence in accuracy and robustness. |
| **(g) Risk differentiation** | Rating system gives meaningful differentiation of risk and produces accurate, consistent quantitative estimates. |
| **(h) Compensating adjustments** | Material weaknesses adequately compensated by parameter-estimate adjustments. |
| **(i) Internal governance** | Appropriate internal governance, with overseas-subsidiary senior management possessing a general understanding of the rating system and detailed comprehension of its management reports. |
| **(j) Validation** | Subject to an objective, consistent, accurate validation-of-internal-estimates process. |
| **(k) Use** | Used to inform credit-risk decisions. |

> Art. 143(6) is flagged in the PS1/26 note as "a permission under sections 144G
> and 192XC of FSMA to which Part 8 of the Capital Requirements Regulations
> applies" — i.e. the same FSMA / Capital Requirements Regulations Part 8
> permission framework that governs Art. 143(1) and Art. 143(2A)/(2B) applications
> (see [Art. 143(2A)/(2B) — Application Process](#application-process-ps126--fsma-framework)).

### Art. 143(7) — Transitional Grandfathering

Verbatim text (PS1/26 Appendix 1, p. 84):

> "Where, on 31 December 2026, an institution had PRA permission to use the
> Overseas Model Approach as part of its IRB permission under Article 143 of CRR,
> as that provision existed on 31 December 2026, the institution shall, after
> 31 December 2026, be treated as having permission under paragraph 6."
>
> — PRA PS1/26 Appendix 1, p. 84 (Article 143(7))

Plain-English summary:

- **Trigger**: the firm already held a **PRA-granted** permission under CRR
  Art. 143 (as that article stood at 31 December 2026) for use of the Overseas
  Model Approach as **part of its IRB permission**. The grandfathering pivots on
  an existing **PRA** permission, not on a standalone overseas-regulator approval.
- **Effect**: from 1 January 2027 onwards the firm is **automatically treated as
  having permission under Art. 143(6)**. No fresh application or PRA decision is
  required for continuity; the existing CRR permission is mapped across.
- **No firm-side notification step**: Art. 143(7) does **not** itself impose a
  notification obligation on the firm. The plan-item paraphrase ("subject to PRA
  notification") was incorrect — the rule is a deeming provision, not a
  notification gate.
- **Time-limit**: Art. 143(7) does not impose a sunset on the grandfathering. The
  firm continues to hold the deemed permission indefinitely, **provided** it
  satisfies the ongoing-compliance test in Art. 143(8) below. Material changes to
  the grandfathered rating system would still trigger Art. 143(3) / Art. 143C in
  the normal way.

### Art. 143(8) — Ongoing Compliance

Verbatim text (PS1/26 Appendix 1, p. 84):

> "An institution with PRA permission to use the Overseas Model Approach shall
> ensure that its use of the Overseas Model Approach complies with each of the
> conditions in paragraph 6 on an ongoing basis."
>
> — PRA PS1/26 Appendix 1, p. 84 (Article 143(8))

Art. 143(8) applies to **all** holders of an Overseas Model Approach permission —
both fresh Art. 143(6) permissions and Art. 143(7) grandfathered permissions. If
the firm ceases to comply with any of the (a)–(k) conditions (e.g. the aggregate
breaches the 7.5% cap, the overseas regulator withdraws its approval, the
subsidiary's jurisdiction loses CRR Art. 114(7) equivalence, the rating system
extends beyond retail / SME corporate scope), the firm is in breach of Art. 143(8)
and Art. 146 (cessation of compliance) is engaged — see the
[Ongoing Obligations](#ongoing-obligations-after-permission-is-granted) section
above for Art. 146 mechanics.

### Interaction With Other Articles

| Other rule | Interaction |
|------------|-------------|
| **Art. 143(1) / (2A) / (2B)** | The Overseas Model Approach is a **distinct** permission track. A firm without a UK Art. 143(2A)/(2B) IRB permission for the underlying exposure class can still hold an Art. 143(6) permission, provided the exposures sit in an equivalent-jurisdiction overseas subsidiary and fall within the retail / SME-corporate scope. The aggregate cap (7.5% of group RWA / 7.5% of group exposure value) is measured at the consolidated UK level. |
| **Art. 147A approach restrictions** | Art. 147A routes **UK-level** exposures by class. The Overseas Model Approach addresses overseas-subsidiary exposures consolidated up to the UK parent. Where Art. 147A would restrict an exposure class to F-IRB / SA at the UK level (e.g. institutions, FSEs, large corporates), the Overseas Model Approach does **not** override that restriction — Art. 143(6)(c) limits eligible scope to retail and SME corporate, which are unaffected by the headline Art. 147A(1)(b)/(e) F-IRB-only restrictions. |
| **Art. 150(1A) materiality / PPU** | The Art. 143(6)(a) **7.5% cap** is a separate ceiling specifically on the Overseas Model Approach, measured before the output floor. It is **not** the same as the Art. 150(1A) Permanent Partial Use materiality thresholds (which gate permanent SA use of an IRB-eligible class) — see [Permanent Partial Use Materiality Thresholds (Art. 150(1A))](#permanent-partial-use-materiality-thresholds-art-1501a) below. A firm could in principle be subject to both ceilings simultaneously. |
| **Output floor (Art. 92(5))** | The Art. 143(6)(a) 7.5% cap is measured **before** the output floor. The Overseas Model Approach RWAs themselves still feed into the IRB-RWA leg of the output-floor comparison. |

### CRR vs Basel 3.1 Delta

| Aspect | CRR Art. 143 (pre-1 Jan 2027) | PS1/26 Art. 143(6)–(8) |
|--------|-------------------------------|-------------------------|
| Concept of "Overseas Model Approach" | Not a defined / structured concept in the Article. Use of overseas-regulator-approved rating systems was negotiated case-by-case as part of a CRR Art. 143(2) IRB permission. | New, defined Glossary term; structured permission framework. |
| Eligible scope | Not codified | Retail + SME corporate only (Art. 143(6)(c)) |
| Aggregate cap | Not codified | 7.5% of group RWA *and* 7.5% of group exposure value, pre-output-floor (Art. 143(6)(a)) |
| Equivalent-jurisdiction subsidiary | Not codified | Required (Art. 143(6)(b)) |
| Substantive conditions | None codified | Eleven conditions (a)–(k) |
| Grandfathering | n/a | Art. 143(7) deems pre-existing CRR Art. 143 permissions across to Art. 143(6) automatically |
| Ongoing compliance test | Implicit via general Art. 144 / Art. 146 | Explicit at Art. 143(8) |

> **Implementation note.** The calculator does **not** currently model the
> Overseas Model Approach as a distinct approach type. Exposures of UK firms'
> overseas subsidiaries that are in scope of an Art. 143(6) / 143(7) permission
> are expected to be loaded through the standard `model_permissions` data
> source with the underlying retail / SME-corporate IRB approach
> (typically A-IRB for retail, A-IRB or F-IRB for SME corporate). The
> aggregate 7.5% cap in Art. 143(6)(a) and the Art. 143(8) ongoing-compliance
> test are **not** validated by the engine — they are firm-level governance
> obligations outside the per-exposure RWA pipeline. See [Permission
> Configuration](#permission-configuration).

## Permanent Partial Use Materiality Thresholds (Art. 150(1A))

Art. 150(1A) permits firms to use the Standardised Approach permanently for certain exposure
classes or types, subject to materiality thresholds:

| Threshold | Condition | Reference |
|-----------|-----------|-----------|
| Significantly lower capital | SA RWA < 95% of IRB RWA for the roll-out class | Art. 150(1A)(a) |
| Immaterial | SA RWA <= 5% of total group credit risk RWA | Art. 150(1A)(b) |
| Type-level immateriality | All SA types within the class <= 5% of IRB-eligible total group RWA | Art. 150(1A)(c) |
| Majority | SA must not exceed 50% of RWA within a roll-out class | Art. 150(1A)(d) |

!!! warning "Not Yet Implemented"
    Art. 150(1A) materiality thresholds are not enforced in the calculator. The calculator
    routes exposures based on Art. 147A approach restrictions and model permissions, but does
    not validate that the aggregate SA usage is within the above thresholds. This is a
    firm-level portfolio constraint, not an exposure-level calculation.

---

## Fallback Behaviour

When no model permission matches an exposure:

- The exposure is routed to the **Standardised Approach** (SA)
- No error is raised (this is expected for exposures not covered by IRB approval)
- The fallback is logged as a data quality note, not an error

### A-IRB permission, no own LGD

PS1/26 Art. 151(7)(b): an institution permitted to use the Advanced IRB Approach "shall,
for exposures within the scope of the permission, provide its own estimates of LGDs in
accordance with Section 6, except where the institution uses LGD values in accordance with
Article 161(2) or points (b) or (c) of Article 164(1)" (CRR Art. 151(7) retail, 151(9)
non-retail). On the model-permission path the A-IRB rung therefore needs an A-IRB LGD —
an own estimate on `lgd` (or `ccr_modelled_lgd` for a CCR row), or one of the rule-set
values below. A row with neither:

- **Is routed as before**: to F-IRB where an F-IRB permission row also matches (the
  A-IRB + F-IRB convention, Art. 161(1) supervisory LGDs), otherwise to SA — or to slotting
  for specialised lending. Art. 149(1)/(2) govern a firm stopping an approach for a roll-out
  class or type of exposures; no article prescribes a per-row fallback for a missing
  estimate, and the candidate routes move RWA in a direction that depends on PD, so the
  route is left unchanged (P1.348).
- **Is no longer silent**: one **CLS017** warning per landed approach carries the count.
  It is a counterfactual — the row would have taken the A-IRB rung had an LGD been present
  — so rows that land the same way whatever their LGD (CCP, own-funds lines, the Art. 147A
  restrictions and the IPRE / HVCRE forced slotting, no internal rating) never count. The
  counterfactual row is the one the classifier would have built with an own LGD, so where
  the LGD also changes the class — an SME managed as retail is reclassified to retail
  (`reclassify_corporate_to_retail`) — the A-IRB rung is judged on that class (next
  section). The managed-as-retail-without-LGD rung is counted on both permission sources,
  and so is the specialised-lending A-IRB rung, whose LGD term applies on both: an SL row
  without an LGD falls to slotting and draws CLS017 (`slotting`), except an IPRE / HVCRE row
  under Art. 147A(1)(c), which is slotted whatever its LGD. On the org-wide path the
  A-IRB rung itself has no LGD term, so a non-SL row not caught by the managed-as-retail
  rung stays on A-IRB: with
  no `purchased_receivables_subtype` it is priced on the fallback LGD and named by BR001 at
  the pipeline exit; **with** a subtype it is priced at the supervisory subtype LGD and named
  by nothing — residual (d) below.

**Rule-set LGDs take the rule's route.** The populations below need no own estimate, and
`engine/irb/transforms.py::apply_firb_lgd` prices them at the supervisory value. The rule is
the same in both regimes: PS1/26 Art. 151(7)(b) excepts the Art. 161(2) / 164(1)(b)-(c)
values from the own-estimate requirement, and CRR Art. 161(2) is its counterpart — an
institution permitted own LGDs for corporates "may" use its own LGD for purchased
corporate receivables only where it "can decompose its EL estimates for purchased
corporate receivables into PDs and LGDs in a manner the competent authority considers to be
reliable"; otherwise the Art. 161(1)(e)-(g) value stands (CRR Art. 164(1) the same for
retail dilution).

| Population | LGD | A-IRB route (both regimes) |
|---|---|---|
| Purchased corporate receivable (`exposure_class_irb` corporate / corporate SME), subtype exactly `senior` / `subordinated`, PD **derived** by Art. 160(2)(a)/(b) from `el_estimate` | Art. 161(1)(e) / (f) | A-IRB (PS1/26 Art. 161(2)(a)(i)/(ii); CRR Art. 161(2)) |
| Purchased corporate receivable, subtype exactly `dilution_risk`, PD **derived** by the Art. 160(6) first sentence from `el_dilution_estimate` | Art. 161(1)(g): 100% / CRR 75% | A-IRB (PS1/26 Art. 161(2)(a)(iii); CRR Art. 161(2) with 160(6)) |
| Retail dilution risk (a retail `exposure_class_irb`, subtype exactly `dilution_risk`) | Art. 164(1)(b) 100% / CRR Art. 164(1) 75% | A-IRB only on a PD set equal to the EL estimates for dilution risk (PS1/26 Art. 163(3)(a); CRR Art. 163(3)). No retail PD is derived, so today **none**: on the model path, and on the org-wide path for an obligor managed as retail, the row keeps its route (SA) and draws CLS017 (org-wide, not managed as retail: residual (d)) |

- **The PD must be the derived one, both regimes.** PS1/26 Art. 161(2)(a)(i)/(ii)/(iii)
  supply the senior, subordinated and dilution LGDs only where PD is determined by
  Art. 160(2)(a), 160(2)(b) or the first sentence of Art. 160(6) (PD = the EL estimate for
  dilution risk). CRR attaches the same pairing: Art. 161(1)(e)/(f) apply "where an
  institution is not able to estimate PDs", Art. 160(6) sets the dilution PD "equal to the
  EL estimate of the institution for dilution risk", and Art. 161(2)'s decomposition is the
  only way out of either. The engine knows the PD is derived only where
  `derive_purchased_receivables_pd` supplied it (`_pr_pd_derived`). Any PD already on the
  row wins that derivation's coalesce: the firm's, **or the obligor's own default PD
  inherited from the counterparty ratings join** (`hierarchy/ratings.py`, "own or
  inherited from parent"). Neither is evidence of the method, however the row's
  `el_estimate` / `el_dilution_estimate` reads, so such a row needs an own LGD for A-IRB
  and without one is demoted and named by CLS017. Measured: a rated pool counterparty with
  PD 0.1% and `el_dilution_estimate` 1% that took the dilution route would sit at
  414,889.40 pre-floor / 587,500.00 post-floor under Basel 3.1, 41% below SA and 75% below
  its own rule route (PD 1%, 1,628,408.48); under CRR at 329,837.08, 67% below SA and 75%
  below its rule route (PD 1%, 1,294,584.74). It stays on SA at 1,000,000 with CLS017.
- **An obligor in default is excluded, both regimes.** PS1/26 Art. 160(3) reads "An
  institution shall use a PD of 100% for obligors in default" (CRR Art. 160(3) the same).
  `derive_purchased_receivables_pd` still fills a defaulted obligor's PD — the F-IRB rung
  needs one — but the IRB stage replaces it with 100%, which is not a PD "determined in
  accordance with" Art. 160(2)(a)/(b) or 160(6) (CRR Art. 161(1)(e)/(f): "where an
  institution is not able to estimate PDs"). So the rule supplies no A-IRB LGD, and an
  A-IRB institution owes an own LGD-in-default and ELBE (Art. 181(1)(h)).
  `engine/classify/approach.py::_rule_paired_pd_expr` reads `_pr_pd_derived` only
  together with `~is_defaulted` (counterparty `default_status` or the row's own flag; a
  null reads as performing). Without an own LGD a defaulted receivable keeps its pre-P1.348
  route — SA on an A-IRB-only map, F-IRB beside an F-IRB permission — and draws CLS017 on
  both. The F-IRB landing is named because its derived PD is not the one the Art.
  161(1)(e)-(g) value pairs with, exactly as for any defaulted row without an own LGD; the
  one exception is a CRR **dilution** row, whose F-IRB 75% carries no PD condition (next
  bullet). Measured, senior receivable, EAD 1,000,000, `el_estimate` 30%, no PD, no LGD,
  counterparty in default: SA 1,500,000 (150%) on the A-IRB-only map; F-IRB 0 with expected
  loss 450,000 (CRR, LGD 45%) / 400,000 (Basel 3.1, LGD 40%) on the A-IRB + F-IRB map.
  (Round 6 of this item omitted the default test, and the row reached A-IRB at the
  supervisory LGD with the null BEEL read as 0 — K = LGD, EL 0, no error: CRR 5,625,000 /
  EL 0 and Basel 3.1 5,000,000 / EL 0 on both maps, U-TREA 5,000,000 above S-TREA
  1,500,000. The expected-loss fall took the Art. 159 shortfall deduction with it.) The
  org-wide path is residual (f).
- **On F-IRB the regimes differ on the dilution LGD alone.** CRR Art. 161(1)(g) reads "for
  dilution risk of purchased corporate receivables: 75 %" — points (e)/(f) carry a PD
  condition, (g) does not — so a CRR corporate dilution row that lands on F-IRB (an
  A-IRB + F-IRB map, PD not derived) holds the rule's LGD whatever supplied its PD and draws
  no CLS017. PS1/26 Art. 161(1)(g) gives the 100% only "where PD is determined in
  accordance with the first sentence of Article 160(6)", so the Basel 3.1 row is named. The
  regime difference is the `purchased_dilution_supervisory_lgd_requires_el_pd` pack Feature
  (on under Basel 3.1, off under CRR); it reads only that F-IRB landing. No PD condition
  means no default condition either: a CRR defaulted dilution row on F-IRB is not named,
  the Basel 3.1 one is.
- **Retail dilution follows the same rule, both regimes.** PS1/26 Art. 164(1)(b) gives
  retail dilution its 100% "where PD is determined in accordance with point (a) of
  Article 163(3)", and Art. 163(3)(a) reads "set PD equal to EL estimates for dilution
  risk". CRR Art. 163(3) sets the PD the same way, and CRR Art. 164(1)'s 75% goes with it
  (an own LGD only on a reliable decomposition). `derive_purchased_receivables_pd` derives
  no retail PD, so a retail row's `internal_pd` can only be the obligor's rating PD from the
  ratings join (`LOAN_SCHEMA`, the facility and contingent schemas carry no PD) — not the
  Art. 163(3) PD — and `_pr_pd_derived` is never True on a retail row. A retail dilution
  row without an own LGD therefore keeps its route and draws CLS017, in both regimes, on the
  model path (SA, or wherever its other permissions send it) and on an org-wide permission
  where the obligor is managed as retail (SA, via the managed-as-retail rung). The org-wide
  row whose obligor is not managed as retail is residual (d). A retail Art. 163(3)
  derivation would open the limb with no further change. (Round 4 of
  this item routed the CRR row to A-IRB at 75% on its rating PD — 32,983.71 at PD 0.1%,
  with no error, against 129,458.47 at PD = a 1% dilution EL and SA 75,000 — which CRR
  Art. 163(3) does not allow.)
- **The `airb_purchased_corporate_receivables_supervisory_lgd` pack Feature** (on in both
  regimes; PS1/26 Art. 161(2)(a), CRR Art. 161(2)) gates the corporate limb, on the A-IRB
  rung of the model-permission path (the org-wide A-IRB rung has no LGD term). It is the one
  switch that would reverse the route.
- **The managed-as-retail-without-LGD rung, both regimes.** The rung stops a row whose
  obligor is managed as retail and qualifies as retail and that has no lending `lgd`, on
  either permission source, and sends it to SA; it sits above the F-IRB and A-IRB rungs.
  Its reason is that a retail-eligible exposure takes an own LGD for default risk (PS1/26
  Art. 164(1)(a): "An institution shall provide own estimates of LGDs ..."; CRR
  Art. 164(1)). But its conditions carry no natural-person / SME limb, and retail is only
  "(i) exposures to one or more natural persons; or (ii) exposures to an SME" (PS1/26
  Art. 147(5)(a); CRR Art. 147(5)(a)); any other credit obligation is corporate ("Any
  credit obligation not assigned to an exposure class referred to in points (a), (b), (d)
  ... shall be assigned to the corporate exposure class", PS1/26 Art. 147(4A); CRR
  Art. 147(7)). `qualifies_as_retail` is the SA regulatory-retail test and does not supply
  the limb: under Basel 3.1 it admits a non-SME through `is_managed_as_retail`, and under
  CRR it reads the exposure threshold alone. So a derived-PD receivable whose obligor is
  managed as retail splits on the obligor:
    - **A non-SME obligor** (GBP 100m turnover; under CRR also no turnover and no balance
      sheet, which the CRR SME test reads as not an SME) fails (a)(ii). The receivable is
      a purchased corporate receivable with an own LGD or without
      (`reclassify_corporate_to_retail` refuses it on `is_sme_by_size`), and its A-IRB LGD
      is the rule's. It passes the rung (`engine/classify/approach.py::_retail_rung_exempt_expr`)
      wherever the A-IRB rung takes it, and lands where the same receivable of an obligor
      not managed as retail lands: A-IRB at 45% (CRR) / 40% (Basel 3.1), with no CLS017.
      Measured through `PipelineOrchestrator`, EAD 100,000, senior, EL 0.04%, M = 1, on the
      A-IRB-only and A-IRB + F-IRB model maps and the org-wide full-IRB map: CRR SA
      100,000.00 → 18,187.68; Basel 3.1 SA 100,000.00 → 16,595.58 pre-floor, 59,500.00
      post-floor (the floor binds: 60% × S-TREA 100,000 + OF-ADJ −500). Before, CLS017
      told the firm to supply an LGD that Art. 151(7)(b) does not require.
    - **Only where the A-IRB rung takes it** (the sign-off brief: general routing
      unchanged). On an F-IRB-only map, or
      where Art. 147A(1)(e) blocks A-IRB (a large corporate, or a null turnover — CLS008),
      the non-SME's receivable keeps its pre-P1.348 SA route, and CLS017 stays silent
      because an own LGD would not reach A-IRB either. The rung's missing SME limb holds
      every non-SME row managed as retail on SA there, whatever supplied its PD; that
      general routing is left for its own item (residual (g)). Opening the F-IRB-only map too was
      measured and not adopted: SA → F-IRB at the Art. 161(1)(e) LGD, CRR 100,000.00 →
      18,187.68, Basel 3.1 100,000.00 → 59,500.00 post-floor. A non-SME's receivable on a
      firm PD, or in default, has no rule-set LGD: the rung holds it on SA, and CLS017
      names it where an own LGD would have reached A-IRB.
    - **An SME obligor** meets (a)(ii), so `reclassify_corporate_to_retail` puts the row
      in retail as soon as it carries an own LGD. It is not a purchased **corporate**
      receivable, which is all that Art. 160(2), 161(1)(e)-(g) and 161(2) govern. Without
      an own LGD the rung therefore holds it on SA on every permission map, F-IRB-only
      maps included, as before P1.348. CLS017 names it only where an own LGD would have
      taken it to A-IRB, judged on RETAIL_OTHER (RETAIL_MORTGAGE where property secures
      it), the class that LGD gives it, where no receivables PD is derived and Basel 3.1
      does not read `apply_fi_scalar` as FSE status. So an SME's derived-PD receivable is
      not named, and a firm-PD row is named only where the retail class holds an A-IRB
      permission — on a RETAIL_OTHER A-IRB model map or the org-wide full-IRB map, not on
      a CORPORATE_SME A-IRB map, where the LGD would have moved the row out of the
      permission's class (the CLS017 message names the managed-as-retail rung, and the
      class it withheld, as possible causes of an SA landing; CLS006 may also call the
      retail permission filtered out by class). Measured, GBP 5m-turnover SME, EAD
      100,000, senior: CRR SA 57,142.50, Basel 3.1 SA 75,000.00, on the A-IRB-only,
      A-IRB + F-IRB and F-IRB-only model maps and the org-wide full-IRB and F-IRB-only
      maps alike. (An earlier attempt let the SME's derived PD pass the rung: CRR
      57,142.50 → 10,926.96 at EL 0.04% (−80.9%), Basel 3.1 75,000.00 → 13,089.57
      pre-floor / 44,500.00 post-floor (−40.7%), on F-IRB where the map held no A-IRB.
      Not adopted.)
    - Neither is P1.278's org-wide receivable: that obligor is not managed as retail, so
      it fails Art. 147(5)(b)-(d), is a corporate receivable, and never meets the rung.
- **Residual (a) — the dilution PD itself, both regimes.** Art. 160(6) (CRR and PS1/26) sets
  the dilution PD equal to the EL estimate for dilution risk, with the decomposition as the
  only alternative; it is not conditioned on the institution being unable to estimate PDs,
  as Art. 160(2) is. `derive_purchased_receivables_pd` nevertheless lets a PD already on
  the row win over `el_dilution_estimate`, so a rated pool counterparty's obligor PD is used
  as the dilution PD wherever the row lands. This item keeps such a row off A-IRB in both
  regimes, but on F-IRB a CRR row keeps the Art. 161(1)(g) 75% at the obligor PD —
  329,837.08 at PD 0.1% against 1,294,584.74 at PD = the 1% dilution EL — and a Basel 3.1
  row keeps the (g) 100%. Refiled separately; no test pins the residual figures.
- **Residual (b) — the retail Art. 163(3) PD.** No retail PD is derived at all, so
  `el_dilution_estimate` is **ignored** on a retail row rather than merely outranked. On
  the model path, and for an obligor managed as retail on the org-wide path, the row stays
  on SA with CLS017; the org-wide row whose obligor is not managed as retail is residual (d).
- **Residual (c) — ordinary rows without an LGD.** Which approach an A-IRB-covered row with
  no own LGD and no rule-set LGD should land on is an owner decision (F-IRB lowers RWA at low
  PD and raises it at high PD); the route is unchanged and named by CLS017.
- **Residual (d) — the org-wide permission path.** Owner: a new Tier 1 plan item filed with
  P1.348's merge, sequenced after it (`engine/classify/permissions.py` and
  `engine/irb/transforms.py`). It is not P1.299, whose do-not-refile entry covers only the
  org-wide row with **no** subtype, which BR001 names. `_build_orgwide_permission_exprs`
  grants A-IRB with no LGD term, so neither the routing in this section nor CLS017 reaches
  an org-wide row that the managed-as-retail rung does not catch, and `engine/irb/transforms.py::apply_firb_lgd`
  prices a row with a `purchased_receivables_subtype` and no own LGD at the supervisory
  subtype LGD (`supervisory_subtype`) without checking that the PD is the derived one, so
  BR001 does not fire either. Measured through `PipelineOrchestrator`, identical before and
  after P1.348, no error raised: CRR dilution on an obligor (individual) not managed as
  retail, rating PD 0.1%, EAD 100,000: A-IRB 32,983.71 at LGD 75% (SA 75,000); CRR corporate
  dilution on the obligor PD 0.1%, EAD 1,000,000: 329,837.08 (SA 1,000,000); CRR senior on a
  firm PD 0.1%: 197,902.25 at LGD 45% (the model path gives SA 1,000,000 + CLS017); Basel
  3.1 corporate dilution on the obligor PD 0.1% (also the individual not managed as retail,
  which is IRB-classed corporate): 414,889.40 pre-floor / 587,500.00 post-floor at LGD 100%
  (SA 1,000,000); Basel 3.1 senior on a firm PD 0.1%: 165,955.76 pre-floor / 595,000.00
  post-floor at LGD 40%. Each sits below its SA amount, and each uses the supervisory
  receivables LGD on a PD the rule does not pair it with.
- **Residual (e) — CRR reporting placement.** Under CRR, a purchased corporate receivable
  on a derived PD that now takes the A-IRB rung at the Art. 161(1)(e)-(g) supervisory value
  carries `approach_applied = advanced_irb`, and `reporting/corep/irb_sheets.py` places IRB
  rows by that label, so it reports in the own-estimates total. On an A-IRB + F-IRB map it
  was `foundation_irb` at identical RWA (without the Art. 162(1) fixed-maturity election;
  with it, the RWA moves too — see the measured table), so it moves (C 02.00 r0300 → r0360; C 08.01 F-IRB
  → A-IRB sheet); on an A-IRB-only map it was on SA.
  CRR Annex II para 75 reads: '"NO" = in case the supervisory estimates of LGD and credit
  conversion factors are used (Foundation IRB)' and '"YES" = in case own estimates of LGD
  and credit conversion factors are used (Advanced IRB) ... an CR IRB Total for F-IRB
  positions and one CR IRB Total for A-IRB positions has to be reported', and C 02.00 r0250
  is "IRB Approaches when neither own estimates of LGD nor Conversion Factors are used"
  against r0310 "... when own estimates of LGD and/or Conversion Factor are used". A row
  priced at a supervisory LGD is therefore arguably an F-IRB position for CRR reporting,
  whichever rung priced it. The CRR org-wide path (P1.278) already reports these rows as
  A-IRB. Basel 3.1 is unaffected: PS1/26 Art. 161(2)(a) applies the value under the
  Advanced IRB Approach, and its Annex II places rows by the approach applied. Owner
  decision; no registered portfolio carries the population, so no ratchet sees it.
- **Residual (f) — a defaulted receivable on the org-wide path, both regimes.** The
  org-wide A-IRB rung has no LGD term, so the default exclusion above does not reach it: a
  purchased corporate receivable on a derived PD whose obligor is in default stays on A-IRB
  at the supervisory subtype LGD, where the defaulted-exposure formula reads the null BEEL
  as 0 — K = LGD and expected loss 0, with no error. Measured (senior, EAD 1,000,000,
  `el_estimate` 30%, org-wide full IRB), identical before and after P1.348: CRR 5,625,000 /
  EL 0, Basel 3.1 5,000,000 / EL 0 (U-TREA 5,000,000, S-TREA 1,500,000), against SA
  1,500,000 or F-IRB 0 with EL 450,000 / 400,000. RWA is above SA, but the expected loss
  — and with it the Art. 159 shortfall deduction — falls by the whole LGD × EAD. Owner: a
  new plan item filed with P1.348's merge; `tests/acceptance/test_p1_348_airb_rule_set_lgd_route.py`
  deliberately asserts no route, RWA or EL for it.
- **Residual (g) — the managed-as-retail rung's missing SME limb, both regimes.** The
  rung holds every row whose obligor is managed as retail and that qualifies as retail on
  SA when `lgd` is null, but retail is natural persons or SMEs only (Art. 147(5)(a)), so a
  non-SME's row is a corporate exposure the rung should not hold. P1.348 lets only the
  non-SME's derived-PD receivable past, and only to A-IRB. Every other non-SME row managed
  as retail without an `lgd` — any PD, any exposure — is still held on SA where an F-IRB
  permission would take it (F-IRB needs no own LGD): an F-IRB-only map, an A-IRB + F-IRB
  map (a firm-PD row, or one where Art. 147A(1)(e) blocks A-IRB). Measured on the P1.348
  receivable (GBP 100m turnover, EAD 100,000, EL 0.04%) on an F-IRB-only map: SA 100,000.00
  against F-IRB 18,187.68 (CRR) / 59,500.00 post-floor (Basel 3.1) — where the same row not
  flagged `is_managed_as_retail` lands. RWA-reducing to fix; an owner decision, filed with
  P1.348's merge.
- A retail `senior` / `subordinated` subtype has no retail rate (Art. 161(1)(e)/(f) are
  corporate rates), and a respelled subtype is priced on the generic seniority fallback, so
  neither is a rule-set population: such a row still needs an own LGD and draws CLS017.

**Measured** through `PipelineOrchestrator` (GBP, residual maturity exactly 1.0 year, so
the maturity adjustment is 1; `tests/acceptance/test_p1_348_airb_rule_set_lgd_route.py`):

| Scenario | Before | After |
|---|---|---|
| B31 senior receivable, EL 0.04% → PD 0.10%, A-IRB-only, EAD 1,000,000 | SA 1,000,000 | A-IRB 165,955.76 pre-floor; 595,000.00 post-floor (S-TREA 1,000,000, 60% transitional floor) |
| B31 senior receivable, EL 0.90% → PD 2.25%, A-IRB-only | SA 1,000,000 | A-IRB 886,347.61 (floor not binding) |
| B31 senior receivable, A-IRB + F-IRB | F-IRB, same RWA | A-IRB, same RWA (reporting moves F-IRB → A-IRB, as PS1/26 Art. 161(2)(a) places it) |
| CRR senior receivable, EL 0.04% → PD 0.0889% / EL 0.90% → PD 2.00%, A-IRB-only | SA 1,000,000 | A-IRB 181,876.79 / 1,015,169.41 (LGD 45%; CRR has no output floor) |
| CRR senior receivable, A-IRB + F-IRB | F-IRB 181,876.79 / 1,015,169.41 | A-IRB, same RWA (reporting moves F-IRB → A-IRB; see residual (e)). Not under the Art. 162(1) election — next row |
| CRR senior receivable, EL 0.04%, A-IRB + F-IRB, `firb_fixed_maturity=True` (CRR Art. 162(1)), residual maturity 4 years / 1 year | F-IRB at the fixed M = 2.5: 293,390.18 at either maturity | A-IRB at the Art. 162(2) M: 404,903.56 at 4 years (+38.0%) / 181,876.79 at 1 year (−38.0%) |
| Senior receivable on a derived PD, obligor managed as retail (GBP 5m SME, EAD 100,000), EL 0.04% / 0.9%, CORPORATE_SME A-IRB-only or A-IRB + F-IRB, or RETAIL_OTHER A-IRB, model map, or org-wide full IRB, both regimes | SA 57,142.50 (CRR) / 75,000.00 (B31), silent (managed-as-retail rung) | unchanged, no CLS017 (with an own LGD the row is retail, where no PD is derived, so it stays on SA) |
| The same on an F-IRB-only map (model, or org-wide corporate {SA, F-IRB}), both regimes | SA 57,142.50 / 75,000.00, silent | unchanged, no CLS017 (no A-IRB route was within reach) |
| The same on a firm PD 0.1% / 1%, RETAIL_OTHER A-IRB model map or org-wide full IRB, both regimes | SA, silent | unchanged, plus CLS017 (`standardised`); with an own LGD: retail A-IRB, CRR 9,015.34 / 36,966.69, Basel 3.1 11,162.93 pre-floor (44,437.50 post-floor) / 45,772.72 |
| The same on a firm PD, CORPORATE_SME A-IRB model map (alone or with F-IRB), both regimes | SA, silent | unchanged, no CLS017 (an own LGD reclassifies it out of the permission's class: still SA) |
| Senior receivable on a derived PD, obligor managed as retail but **not an SME** (GBP 100m turnover; under CRR also no turnover and no balance sheet), EAD 100,000, EL 0.04%, A-IRB-only or A-IRB + F-IRB model map, or org-wide full IRB, both regimes | SA 100,000.00, silent (no warning) | A-IRB at 45% / 40%, no CLS017: CRR 18,187.68 (−81.8%); Basel 3.1 16,595.58 pre-floor, 59,500.00 post-floor (−40.5%; S-TREA 100,000, the floor binds) |
| The same non-SME receivable on an F-IRB-only map (model, or org-wide corporate {SA, F-IRB}), or Basel 3.1 where Art. 147A(1)(e) blocks A-IRB (GBP 500m or a null turnover), both regimes | SA 100,000.00, silent | unchanged (the rung is passed only where the A-IRB rung takes the row — residual (g); F-IRB would have given CRR 18,187.68 / Basel 3.1 59,500.00 post-floor) |
| The same non-SME receivable in default, or on a firm PD, A-IRB map, both regimes | SA, plus CLS017 (`standardised`) | unchanged (no rule-set LGD) |
| A specialised-lending row (project / object finance; CRR IPRE too), internal PD, no own LGD, org-wide full IRB, both regimes | slotting, silent | unchanged, plus CLS017 (`slotting`); Basel 3.1 IPRE / HVCRE: slotting whatever the LGD, no CLS017 |
| Senior receivable with a firm PD (0.1% or 2%), no EL, no LGD, A-IRB-only, both regimes | SA 1,000,000, silent | unchanged, plus CLS017 |
| B31 corporate dilution, `el_dilution_estimate` 0.1% → PD 0.1%, A-IRB-only, EAD 1,000,000 | SA 1,000,000 | A-IRB 414,889.40 pre-floor; 587,500.00 post-floor |
| B31 corporate dilution, `el_dilution_estimate` 1% → PD 1%, A-IRB-only | SA 1,000,000 | A-IRB 1,628,408.48 (floor not binding) |
| B31 corporate dilution, `el_dilution_estimate` 3% → PD 3%, A-IRB-only | SA 1,000,000 | A-IRB 2,441,124.48 |
| CRR corporate dilution, `el_dilution_estimate` 1% → PD 1%, A-IRB-only | SA 1,000,000 | A-IRB 1,294,584.74 (LGD 75%) |
| Corporate dilution, derived PD, A-IRB + F-IRB, both regimes | F-IRB at the (g) LGD, same RWA | A-IRB, same RWA (reporting moves F-IRB → A-IRB; CRR under the Art. 162(1) election: the maturity moves as for the senior row) |
| Corporate dilution, obligor PD 0.1% from the rating, `el_dilution_estimate` none or 1%, A-IRB-only, both regimes | SA 1,000,000, silent | unchanged, plus CLS017 |
| B31 corporate dilution, obligor PD 0.1%, A-IRB + F-IRB | F-IRB 414,889.40 pre-floor / 587,500.00 post-floor, silent | unchanged, plus CLS017 (`foundation_irb`) |
| CRR corporate dilution, obligor PD 0.1%, A-IRB + F-IRB | F-IRB at LGD 75% (329,837.08; residual) | unchanged, no CLS017 |
| Retail dilution receivable, rating PD 0.1% / 2%, `el_dilution_estimate` none or 1%, EAD 100,000, obligor managed as retail, model path or org-wide full IRB, both regimes | SA 75,000, silent | unchanged, plus CLS017 (`standardised`) |
| Org-wide full IRB, a subtype, no own LGD, a non-derived PD, obligor not managed as retail (residual (d)) | A-IRB at the subtype LGD, silent | unchanged |
| Senior receivable, `el_estimate` 30%, no PD, no LGD, obligor in default (counterparty or row flag), A-IRB-only, both regimes | SA 1,500,000, silent | unchanged, plus CLS017 (`standardised`) |
| The same, A-IRB + F-IRB, both regimes | F-IRB 0, expected loss 450,000 (CRR) / 400,000 (B31), silent | unchanged, plus CLS017 (`foundation_irb`) |
| Corporate dilution, `el_dilution_estimate` 30%, obligor in default, A-IRB + F-IRB | F-IRB, silent | unchanged; CLS017 under Basel 3.1 only (CRR (g) has no PD condition) |
| The defaulted senior receivable on the org-wide full-IRB map (residual (f)) | A-IRB, K = LGD, EL 0, silent | unchanged |

The direction depends on the route, and on the PD for all but the Basel 3.1 senior route,
which reduces RWA at both measured PDs:

- **Basel 3.1 corporate receivables**: senior −83.4% pre-floor / −40.5% post-floor at PD
  0.10%, −11.4% at PD 2.25%; dilution −58.5% pre-floor / −41.25% post-floor at PD 0.1%,
  +62.8% at PD 1%, +144.1% at PD 3%. The A-IRB + F-IRB rows only change reporting sheet.
- **CRR corporate receivables (A-IRB-only map)**: senior −81.8% at PD 0.0889%, +1.5% at
  PD 2.00%; dilution +29.5% at PD 1%. The A-IRB + F-IRB rows change the reported approach
  (C 08.01 and C 02.00 move the row from F-IRB to A-IRB, r0300 → r0360) — which CRR Annex
  II para 75 may not support for a supervisory-LGD row (residual (e)). They move no RWA
  only where both approaches derive the same maturity, which is the default. Under the CRR
  Art. 162(1) fixed-maturity election (`firb_fixed_maturity=True`) the F-IRB row took
  M = 2.5 years and the A-IRB row now takes the Art. 162(2) M an own-LGD institution "shall
  calculate ... for each of these exposures", so RWA follows the maturity: EAD 1,000,000,
  EL 0.04%, 293,390.18 → 404,903.56 at 4 years (+38.0%) and → 181,876.79 at 1 year
  (−38.0%). Basel 3.1 has no such election (PS1/26 Art. 162(1) is left blank).
- **Receivables whose obligor is managed as retail**: an SME's moves no RWA in either
  regime, on any permission map (it stays on SA). A non-SME's derived-PD receivable leaves
  SA for A-IRB on every map that grants A-IRB, both regimes: EAD 100,000, EL 0.04%, CRR
  100,000.00 → 18,187.68 (−81.8%); Basel 3.1 100,000.00 → 16,595.58 pre-floor, 59,500.00
  post-floor (−40.5%) — 0.60 × S-TREA 100,000 − 12.5 × EL 40. On an F-IRB-only map, or
  where Basel 3.1 Art. 147A blocks A-IRB, it stays on SA.
- **Retail dilution**: no RWA moves in either regime.
- **Output floor (Basel 3.1)**: these rows feed U-TREA at their IRB amount and S-TREA at
  their SA amount (unchanged). The floor rows above are single-row books at the 2027
  transitional 60% (PS1/26 Art. 92(5)): 0.60 × S-TREA plus the Art. 92(2A) OF-ADJ, here
  −12.5 × the IRB expected loss with no provisions — 0.60 × 1,000,000 − 12.5 × 1,000 =
  587,500.00 for the PD 0.1% corporate dilution row on an EL-derived PD. In a whole book
  the floor binds on the book, not the row, so the post-floor effect of these rows depends
  on the rest of the portfolio. CRR has no output floor.

---

## Key Scenarios

| Scenario ID | Description | Expected Routing |
|-------------|-------------|------------------|
| B31-M1 | Corporate with AIRB permission, revenue < £440m | A-IRB |
| B31-M2 | Corporate with AIRB permission, revenue > £440m (large corporate) | F-IRB (Art. 147A(1)(e)) |
| B31-M3 | Large FSE with total assets ≥ GBP 79bn (PS1/26 Glossary) | F-IRB (Art. 147A(1)(e)) |
| B31-M3a | Small FSE with total assets < GBP 79bn | F-IRB (Art. 147A(1)(e) — all FSEs, not just large) |
| B31-M4 | Institution with AIRB permission | F-IRB (Art. 147A(1)(b)) |
| B31-M5 | Equity exposure | SA (Art. 147A(1)(h)) |
| B31-M6 | Sovereign exposure (central government or central bank) | SA (Art. 147A(1)(a)) |
| B31-M7 | Quasi-sovereign exposure — PSE / RGLA / MDB (Art. 117) / Int'l Org (Art. 118) | SA (Art. 147A(1)(a)) |
| B31-M8 | IPRE with no A-IRB permission | Slotting (Art. 147A(1)(c)) |
| B31-M9 | HVCRE with no A-IRB permission | Slotting (Art. 147A(1)(c)) |
| B31-M8a | IPRE / HVCRE, SA-only firm, or an Art. 150 `standardised` row | SA (Art. 107(1); Art. 147A(1)(c)(i)) |
| B31-M10 | PF with A-IRB permission | A-IRB (no restriction) |
| B31-M11 | Corporate at £440m boundary (exact threshold) | F-IRB (≥ £440m triggers Art. 147A(1)(e)) |
| B31-M12 | Exposure with no model permission | SA (fallback) |
| P1.348 | A-IRB permission (only), internal PD, no own LGD | SA, plus CLS017 (`standardised`) |
| P1.348 | A-IRB + F-IRB permissions, internal PD, no own LGD | F-IRB, plus CLS017 (`foundation_irb`) |
| P1.348 | Purchased corporate receivable (subtype, EL estimate, no PD / LGD), A-IRB permission | A-IRB at the Art. 161(1)(e)-(g) LGD, no CLS017, both regimes |
| P1.348 | Purchased corporate receivable with a firm PD, no EL / LGD, A-IRB-only | SA, plus CLS017 (`standardised`) |
| P1.348 | Purchased receivable on a derived PD, obligor managed as retail (SME), no LGD, any permission map (model path or org-wide) | SA via the managed-as-retail rung (unchanged), no CLS017, both regimes — an own LGD makes it retail, where no PD is derived |
| P1.348 | The same on a firm PD, RETAIL_OTHER A-IRB model map or org-wide full IRB | SA via the managed-as-retail rung, plus CLS017 (`standardised`), both regimes |
| P1.348 | The same on a firm PD, CORPORATE_SME A-IRB model map or an F-IRB-only map | SA via the managed-as-retail rung, no CLS017, both regimes |
| P1.348 | Purchased receivable on a derived PD, obligor managed as retail but not an SME, no LGD, A-IRB-only / A-IRB + F-IRB model map or org-wide full IRB | A-IRB at the Art. 161(1)(e) LGD (passes the managed-as-retail rung), no CLS017, both regimes — the obligor fails Art. 147(5)(a)(ii), so the row is corporate with an own LGD or without |
| P1.348 | The same non-SME receivable on an F-IRB-only map, or Basel 3.1 with Art. 147A(1)(e) blocking A-IRB | SA via the managed-as-retail rung (unchanged), no CLS017, both regimes |
| P1.348 | Specialised lending (not Basel 3.1 IPRE / HVCRE), internal PD, no own LGD, org-wide full IRB | Slotting, plus CLS017 (`slotting`), both regimes |
| P1.348 | CRR, `firb_fixed_maturity=True`, derived-PD senior receivable, A-IRB + F-IRB | A-IRB at the Art. 162(2) M (was F-IRB at M = 2.5) |
| P1.348 | Corporate dilution receivable, obligor PD from the rating (with or without `el_dilution_estimate`), no LGD, A-IRB-only / A-IRB + F-IRB | SA / F-IRB, plus CLS017 |
| P1.348 | Retail dilution receivable on a rating PD, no own LGD, A-IRB retail permission (model path; or org-wide with the obligor managed as retail) | SA, plus CLS017 (`standardised`), both regimes — the supervisory dilution LGD needs PD = the dilution EL (PS1/26 Art. 163(3)(a) / 164(1)(b); CRR Art. 163(3) / 164(1)) |

## Acceptance Tests

| Group | Scenarios | Tests | Pass Rate |
|-------|-----------|-------|-----------|
| B31-M: Model Permissions | M1–M12 | 16 | 100% (16/16) |
