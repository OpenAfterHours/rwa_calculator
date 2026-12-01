"""
Rich multi-class portfolio for the reporting golden gate (migration Phase 7 S0).

Pipeline position:
    build_reporting_bundle() -> RawDataBundle -> PipelineOrchestrator
        -> AggregatedResultBundle -> COREPGenerator / Pillar3Generator

Key responsibilities:
- Hand-author a single compact portfolio that, when run under BOTH
  ``CalculationConfig.crr`` and ``CalculationConfig.basel_3_1`` (IRB permission
  mode), populates the full COREP + Pillar 3 template surface: at least one
  exposure in every loan-based reporting bucket.
- Serve as the *oracle portfolio* for ``tests/test_reporting_golden.py``: the
  declarative-reporting strangler (Phase 7 S4..N) diffs each migrated template
  against frozen goldens captured from this portfolio, so it must exercise every
  template that will be migrated.

Coverage (one exposure each unless noted):
    SA          sovereign, institution, corporate (rated + unrated), corporate-SME,
                retail, residential real estate (RRE), commercial real estate (CRE),
                defaulted, other items
    IRB         F-IRB corporate, A-IRB corporate, A-IRB retail
    Slotting    specialised lending (project finance, strong)
    Equity      one listed equity holding (Art. 133 SA / Art. 155 IRB simple)
    CIU         two collective investment undertakings, booked as
                ``equity_type='ciu'``. Art. 132 fall-back and Art. 132A
                mandate-based under Basel 3.1; both fall to the Art. 155(2)(c)
                IRB-simple residual under CRR — see ``_equity_exposures``
    SF overlap  two performing corporate-SMEs on an infrastructure product —
                one SA, one A-IRB — so Art. 501 and Art. 501a are BOTH eligible
                on one row, on both the SA and the IRB template families
                (CRR only; supporting factors are withdrawn under Basel 3.1)

Supporting-factor overlap (P1.373): before ``LN_SME_INFRA`` / ``LN_AIRB_INFRA``
were added, no registered reporting portfolio set ``product_type`` at all, so
``is_infrastructure`` was null on every row that reached ``apply_factors`` and the
CRR supporting-factor adjustment columns keyed on it — C 07.00 col 0217, C 08.01
col 0257, C 09.01 col 0082, C 09.02 col 0122 — could not be reached from any
golden or from the supervisory validation register. C 07.00 row 0035 ("of which:
Exposures subject to infrastructure supporting factor") was all-null in every
golden in the estate's history.

Each overlap row carries ``is_sme`` AND ``is_infrastructure``, which is the state
in which the engine's single generic ``supporting_factor_applied`` flag gets
attributed to the SME and the infrastructure column at once. Two arms rather than
one because a leg is either SA or IRB, and the same ``_sf_adjustment_cell`` shape
is written four times — ``reporting/corep/c07.py``, ``c08.py`` and ``c09.py``
twice — so an SA-only leg leaves half of it uncovered.

``LN_SME`` (SA) and ``LN_AIRB`` (IRB) are deliberately left SME-ONLY: each is the
surviving contributor to its template's SME adjustment column (C 07.00 col 0216,
C 08.01 col 0256, C 09.01 col 0081, C 09.02 col 0121), so those cells stay
non-zero once the attribution is corrected and a golden over them can tell "the
fix worked" from "the fix zeroed the cell" (LESSONS B5).

Published backing (all six currently enforced — note that ``is_currently_enforced``
in ``rwa_filer/rules/catalogue.py`` counts a ``deactivated`` rule carrying a
``reactivated_on`` date as in force):
    {c0215}+{c0216}+{c0217}={c0220}   v09747_m (C 07.00.c), v0329_m (C 07.00.a)
    {c0260}={c0255}+{c0256}+{c0257}   v0348_m  (C 08.02),   v0341_m (C 08.01.a)
    {c0080}+{c0081}+{c0082}={c0090}   v0407_m  (C 09.01.a)
    {c0110}+{c0121}+{c0122}={c0125}   v4785_m  (C 09.02)
The BoE Basel 3.1 catalogue has no member of this family — cols 0215-0217 do not
exist under Basel 3.1.

Equity (added Phase 7 S1): equity flows through the separate
``get_equity_result_bundle`` path, but the aggregator already concatenates the
prepared equity frame into ``combined_unmultiplied`` BEFORE the
``AGGREGATOR_EXIT`` seal (``aggregator.py``), so an equity row DOES reach
``result.results`` with ``approach_applied='equity'`` / ``exposure_class='equity'``.
The earlier "equity does not reach results" belief was stale — verified against
the wiring this slice. The equity exposure here surfaces equity in the reporting
templates that filter on the equity class/approach.

Templates reconciled in Phase 7 S1 (Option B — reporting reads the sealed
canonical names): C 08.02 / C 08.03 / C 08.05 and Pillar 3 CR6 / CR9 now POPULATE
from real sealed output. The generators previously probed the fictional
``irb_pd_floored`` / ``irb_pd_original`` (and LGD equivalents); the sealed
``aggregator_exit`` provides ``pd_floored`` / ``pd`` / ``lgd_floored`` /
``lgd_input``, which the generators now read directly. CR9.1 remains EMPTY — it
is gated on ``ecai_pd_mapping`` / ``external_rating_equivalent`` (an ECAI PD-
mapping disclosure the engine does not produce), an accept-empty decision out of
S1 scope.

Routing is driven entirely by input columns (no config branching):
- SA vs IRB:  an exposure routes IRB only when its inherited rating carries an
  internal PD *and* a matching ``model_permissions`` row exists *and* the config
  permits IRB. SA exposures carry external/no rating (no internal PD).
- F-IRB vs A-IRB:  A-IRB requires a firm LGD estimate
  (``lgd`` set + ``has_sufficient_collateral_data=True``, CRR Art. 169A/169B);
  F-IRB otherwise.
- Slotting:  a ``specialised_lending`` row + slotting permission, and *no*
  internal PD (so F-IRB/A-IRB are unavailable and the SL exposure falls to
  slotting, CRR Art. 153(5)).
- Defaulted:  ``is_defaulted`` / counterparty ``default_status`` forces SA.

All internal ratings carry ``model_id = "TEST_FULL_IRB"`` to match
``create_full_irb_model_permissions`` (FIRB + AIRB + slotting for every class).

References:
- tests/fixtures/acceptance_pipeline.py: the run_parquet_pipeline pattern this mirrors in-code
- tests/fixtures/irb_test_helpers.py: create_full_irb_model_permissions
- src/rwa_calc/data/schemas.py: COUNTERPARTY/LOAN/RATINGS/SPECIALISED_LENDING schemas
- .claude/state/phase7-plan.md: S0 locked harness design
"""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from tests.fixtures.irb_test_helpers import create_full_irb_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.fixtures.reporting_grade_scale import TEST_GRADE

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MODEL_ID = "TEST_FULL_IRB"  # must match create_full_irb_model_permissions
_MATURITY = date(2031, 12, 31)  # > both reporting dates (CRR 2025, B31 2027)

# Counterparty references
CP_SOV = "RP-CP-SOV"
CP_INST = "RP-CP-INST"
CP_CORP_RATED = "RP-CP-CORP-RATED"
CP_CORP_UNRATED = "RP-CP-CORP-UNRATED"
CP_SME = "RP-CP-SME"
CP_SME_INFRA = "RP-CP-SME-INFRA"
CP_RETAIL = "RP-CP-RETAIL"
CP_RRE = "RP-CP-RRE"
CP_CRE = "RP-CP-CRE"
CP_DEFAULT = "RP-CP-DEFAULT"
CP_OTHER = "RP-CP-OTHER"
CP_FIRB = "RP-CP-FIRB"
CP_AIRB = "RP-CP-AIRB"
CP_AIRB_INFRA = "RP-CP-AIRB-INFRA"
CP_AIRB_RET = "RP-CP-AIRB-RET"
CP_SL = "RP-CP-SL"
CP_EQUITY = "RP-CP-EQUITY"

# Equity exposure references (separate equity input table, not loans)
EQ_LISTED = "RP-EQ-LISTED"
EQ_CIU_FALLBACK = "RP-EQ-CIU-FALLBACK"
EQ_CIU_MANDATE = "RP-EQ-CIU-MANDATE"

# Every equity-table reference, for smoke / adequacy assertions. A test keyed on
# "the equity leg" singular is stale: there are three, of which two are CIUs.
ALL_EQUITY_REFERENCES = (EQ_LISTED, EQ_CIU_FALLBACK, EQ_CIU_MANDATE)

# The mandate-based CIU's weighted-average risk weight, as the FIRM reports it
# under Art. 132A(2) — a fixture INPUT, not a regulatory scalar. The engine reads
# it verbatim (``_ciu_computed_rw_expr("ciu_mandate_rw")``), so it is the one
# equity risk weight in this portfolio that does not come from the pack. Set at
# 75% so that on the Basel 3.1 arm the two CIU legs span the extremes of the
# Art. 132 ladder (1,250% fall-back against this) and a sign or mapping error
# cannot hide in a small difference. Not read at all on the CRR arm — see
# ``_equity_exposures``.
CIU_MANDATE_RW_INPUT = 0.75

# Loan references
LN_SOV = "RP-LN-SOV"
LN_INST = "RP-LN-INST"
LN_CORP_RATED = "RP-LN-CORP-RATED"
LN_CORP_UNRATED = "RP-LN-CORP-UNRATED"
LN_SME = "RP-LN-SME"
LN_SME_INFRA = "RP-LN-SME-INFRA"
LN_RETAIL = "RP-LN-RETAIL"
LN_RRE = "RP-LN-RRE"
LN_CRE = "RP-LN-CRE"
LN_DEFAULT = "RP-LN-DEFAULT"
LN_OTHER = "RP-LN-OTHER"
LN_FIRB = "RP-LN-FIRB"
LN_AIRB = "RP-LN-AIRB"
LN_AIRB_INFRA = "RP-LN-AIRB-INFRA"
LN_AIRB_RET = "RP-LN-AIRB-RET"
LN_SL = "RP-LN-SL"


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_reporting_bundle() -> RawDataBundle:
    """Assemble the rich reporting portfolio as a sealed ``RawDataBundle``.

    The bundle is sealed against the loader edge contracts by ``make_raw_bundle``,
    so it is shape-identical to a parquet-loaded production bundle. Run it through
    ``PipelineOrchestrator().run_with_data`` under a CRR or Basel 3.1 config.
    """
    return make_raw_bundle(
        counterparties=_counterparties(),
        loans=_loans(),
        ratings=_ratings(),
        model_permissions=create_full_irb_model_permissions(),
        specialised_lending=_specialised_lending(),
        collateral=_collateral(),
        equity_exposures=_equity_exposures(),
    )


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties() -> pl.DataFrame:
    """Counterparties — one per exposure-class/approach bucket."""
    rows: list[dict] = [
        {"counterparty_reference": CP_SOV, "entity_type": "sovereign", "country_code": "GB"},
        {"counterparty_reference": CP_INST, "entity_type": "institution", "country_code": "GB"},
        {
            "counterparty_reference": CP_CORP_RATED,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 100_000_000.0,
        },
        {
            "counterparty_reference": CP_CORP_UNRATED,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 60_000_000.0,
        },
        {
            "counterparty_reference": CP_SME,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 30_000_000.0,
        },
        # SME + infrastructure OVERLAP leg (P1.373). Same revenue as CP_SME so
        # both are corporate-SME under the CRR EUR 50m and the Basel 3.1 GBP 44m
        # turnover tests; the discriminator between the two legs is the loan's
        # ``product_type``, not the counterparty.
        {
            "counterparty_reference": CP_SME_INFRA,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 30_000_000.0,
        },
        {
            "counterparty_reference": CP_RETAIL,
            "entity_type": "individual",
            "country_code": "GB",
            "is_natural_person": True,
            "is_managed_as_retail": True,
        },
        {
            "counterparty_reference": CP_RRE,
            "entity_type": "individual",
            "country_code": "GB",
            "is_natural_person": True,
            "is_managed_as_retail": True,
        },
        {
            "counterparty_reference": CP_CRE,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 200_000_000.0,
        },
        {
            "counterparty_reference": CP_DEFAULT,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 50_000_000.0,
            "default_status": True,
        },
        {
            "counterparty_reference": CP_OTHER,
            "entity_type": "other_items_in_collection",
            "country_code": "GB",
        },
        {
            "counterparty_reference": CP_FIRB,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 100_000_000.0,
        },
        {
            "counterparty_reference": CP_AIRB,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 30_000_000.0,
        },
        # IRB arm of the SME + infrastructure OVERLAP (P1.373). Same revenue as
        # CP_AIRB so both are corporate-SME; CP_AIRB stays SME-ONLY and is the
        # surviving contributor to C 08.01 col 0256 / C 09.02 col 0121.
        {
            "counterparty_reference": CP_AIRB_INFRA,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 30_000_000.0,
        },
        {
            "counterparty_reference": CP_AIRB_RET,
            "entity_type": "individual",
            "country_code": "GB",
            "is_natural_person": True,
            "is_managed_as_retail": True,
        },
        {
            "counterparty_reference": CP_SL,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 200_000_000.0,
        },
        {
            "counterparty_reference": CP_EQUITY,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": 200_000_000.0,
        },
    ]
    return pl.DataFrame(rows)


def _equity_exposures() -> pl.DataFrame:
    """One listed equity holding plus two CIUs — the separate equity calculator path.

    Equity routes via the ``equity_exposures`` input table (not loans). The
    aggregator concatenates the prepared equity frame into ``result.results``
    before the seal, so these rows reach the sealed ledger with
    ``approach_applied='equity'`` and surface in the reporting templates. All
    three share ``CP_EQUITY``.

    CIUs (P2.54) are modelled as ``equity_type='ciu'`` through the same
    calculator — there is no separate CIU input table, and ``equity_type`` is the
    only thing that distinguishes one, never the counterparty's ``entity_type``.
    Art. 112(1)(o) makes a CIU its own reporting class, so these two legs are
    what makes that axis reachable at all: before them the estate held no CIU row
    anywhere, and every supervisory rule over the CIU sheet evaluated as
    NOT_EVALUATED, which is indistinguishable from a clean estate
    (``.claude/LESSONS.md`` B5).

    Why TWO CIU legs on DIFFERENT approaches rather than one: C 07.00 decomposes
    row 0010 into the "of which" rows 0281 (look-through) / 0282 (mandate-based)
    / 0283 (fall-back), and ``boe_b0728`` / ``v09743_m`` both state
    ``r0010 = r0281 + r0282 + r0283``. A single leg makes that a one-term
    tautology that holds under any mapping; two legs on two approaches make it a
    genuine two-term identity.

    Three input details that each change the arithmetic, all measured:

    - ``ciu_approach`` is matched against exactly ``fallback`` /
      ``mandate_based`` / ``look_through``
      (``engine/equity/calculator.py::_append_ciu_branches``, validated against
      ``VALID_CIU_APPROACHES``). Any other value — **including null** — falls
      through to the 1,250% fall-back, so a misspelling degrades silently to a
      number that looks deliberate.
    - ``ciu_third_party_calc`` is left defaulted (False). True applies
      Art. 132(4)'s 1.2x uplift, which would make the mandate leg 90% not 75%.
    - neither leg carries a ``ciu_holdings`` row, and neither needs one: only
      ``look_through`` reads that table (``tests/fixtures/p2_15`` holds the shape
      to copy if a look-through leg is ever added here).

    Measured on this portfolio under both ``RUNS`` configs. ``ead_final`` equals
    the carrying/fair value with no conversion — an equity holding is wholly
    drawn, so no CCF applies:

    ======================  ==========  ==========  ===========  ==========  ===========
    leg                            EAD     B31 RW     B31 RWEA      CRR RW     CRR RWEA
    ======================  ==========  ==========  ===========  ==========  ===========
    ``RP-EQ-LISTED``         1,000,000       2.50     2,500,000        2.90    2,900,000
    ``RP-EQ-CIU-FALLBACK``   2,000,000      12.50    25,000,000        3.70    7,400,000
    ``RP-EQ-CIU-MANDATE``    4,000,000       0.75     3,000,000        3.70   14,800,000
    ======================  ==========  ==========  ===========  ==========  ===========

    CIU subtotal: 6,000,000 EAD against 28,000,000 RWEA (B31) / 22,200,000 (CRR).

    **Every weight moves by regime, and the CIU legs move for a reason that is
    not the Art. 132 ladder.** Both ``RUNS`` configs for this portfolio carry IRB
    permission, so under CRR the equity calculator takes the Art. 155(2) IRB
    simple-risk-weight path and seals ``equity_method='irb_simple'``. That path
    has no CIU branch at all: ``_apply_equity_weights_irb_simple`` sorts on
    ``equity_type`` and a ``ciu`` falls to its Art. 155(2)(c) "all other equity"
    residual, 370%. So ``ciu_approach`` is read only under Basel 3.1 here, where
    the SA path (``equity_method='sa'``) applies Art. 132's ladder and gives the
    12.50 / 0.75 pair the two legs were chosen for.

    Two consequences worth stating before asserting on this fixture:

    - the CRR figures are NOT an Art. 132/152 CIU treatment, and a test must not
      read them as one;
    - the CRR legs are excluded from C 07.00 altogether, because
      ``c07.py::_equity_admission`` drops any leg whose ``equity_method`` is an
      ``EQUITY_IRB_METHODS`` member (COREP Annex II ¶50 scopes that template to
      Chapter 2 of Title II Part Three). Measured: no ``ciu`` — and no
      ``equity`` — sheet is emitted on the CRR arm, and the CIU RWEA lands in
      C 02.00 r0420 "Equity IRB" instead. **A CIU assertion over C 07.00 must be
      Basel-3.1-only on this portfolio**; the CRR half of that axis needs a
      CIU portfolio run under an SA config, which this one is not.
    """
    return pl.DataFrame(
        [
            {
                "exposure_reference": EQ_LISTED,
                "counterparty_reference": CP_EQUITY,
                "equity_type": "listed",
                "currency": "GBP",
                "carrying_value": 1_000_000.0,
                "fair_value": 1_000_000.0,
            },
            {
                "exposure_reference": EQ_CIU_FALLBACK,
                "counterparty_reference": CP_EQUITY,
                "equity_type": "ciu",
                "currency": "GBP",
                "carrying_value": 2_000_000.0,
                "fair_value": 2_000_000.0,
                "ciu_approach": "fallback",
            },
            {
                "exposure_reference": EQ_CIU_MANDATE,
                "counterparty_reference": CP_EQUITY,
                "equity_type": "ciu",
                "currency": "GBP",
                "carrying_value": 4_000_000.0,
                "fair_value": 4_000_000.0,
                "ciu_approach": "mandate_based",
                "ciu_mandate_rw": CIU_MANDATE_RW_INPUT,
            },
        ],
        # The listed row omits both CIU columns, so without an explicit schema
        # Polars would infer them from the later rows alone; pinning them keeps
        # the frame's dtypes independent of row order.
        schema_overrides={"ciu_approach": pl.String, "ciu_mandate_rw": pl.Float64},
    )


def _loans() -> pl.DataFrame:
    """Loans — one drawn exposure per bucket. EAD = drawn_amount (+interest)."""
    rows: list[dict] = [
        _loan(LN_SOV, CP_SOV, 1_000_000.0),
        _loan(LN_INST, CP_INST, 2_000_000.0),
        _loan(LN_CORP_RATED, CP_CORP_RATED, 5_000_000.0),
        _loan(LN_CORP_UNRATED, CP_CORP_UNRATED, 3_000_000.0),
        _loan(LN_SME, CP_SME, 500_000.0),
        # P1.373 overlap leg: a PERFORMING corporate-SME on an infrastructure
        # product, so the classifier sets is_sme AND is_infrastructure on the
        # same row and both CRR supporting factors are eligible at once.
        #
        # Eligible under Art. 501a(1)(a) as read from docs/assets/crr.pdf p.418:
        # "the exposure is included either in the corporate exposure class or in
        # the specialised lending exposures class, with the exclusion of
        # exposures in default" — this row is corporate_sme and performing, so
        # the Art. 501a class/default eligibility gate admits it.
        #
        # Drawn 1,500,000 sits below the Art. 501 tier threshold
        # (``sme_exposure_threshold`` EUR 2.5m x eur_gbp_rate), so E* is
        # tier-1 only and the SME factor is the pack's
        # ``sme_factor_under_threshold``; the flat Art. 501a
        # ``infrastructure_factor`` is lower, so ``min_horizontal`` binds on
        # infrastructure and the engine emits ONE relief. LN_SME above stays
        # SME-only and is the surviving contributor to C 07.00 col 0216, so the
        # cell cannot go dead when the attribution is corrected (LESSONS B5).
        _loan(
            LN_SME_INFRA,
            CP_SME_INFRA,
            1_500_000.0,
            product_type="INFRASTRUCTURE_LOAN",
        ),
        _loan(LN_RETAIL, CP_RETAIL, 250_000.0),
        # Residential real estate: property on the loan row drives the RE branch.
        _loan(
            LN_RRE,
            CP_RRE,
            400_000.0,
            property_type="residential",
            ltv=0.60,
        ),
        # Income-producing commercial real estate (has_income_cover = materially
        # dependent on the property's cash flows): Basel 3.1 Art. 124I 100%; CRR
        # Art. 126(2)(b) fails, so Art. 124(1) 100%. Until review RE-17 / P1.263
        # the inverted CRR gate gave this leg the 50% preferential weight; the
        # CRR 50% real-estate row is kept live by the re-split portfolio's
        # LN_CRE_CORP (not property-dependent, LTV 0.5).
        _loan(
            LN_CRE,
            CP_CRE,
            10_000_000.0,
            property_type="commercial",
            ltv=0.50,
            has_income_cover=True,
        ),
        # Defaulted -> forced SA regardless of permissions.
        _loan(LN_DEFAULT, CP_DEFAULT, 1_000_000.0, is_defaulted=True),
        _loan(LN_OTHER, CP_OTHER, 100_000.0),
        # F-IRB corporate: internal PD, NO firm LGD -> foundation.
        _loan(LN_FIRB, CP_FIRB, 50_000_000.0),
        # A-IRB corporate: firm LGD estimate -> advanced.
        _loan(
            LN_AIRB,
            CP_AIRB,
            20_000_000.0,
            lgd=0.30,
            has_sufficient_collateral_data=True,
        ),
        # P1.373 overlap leg, IRB arm: same A-IRB corporate-SME shape as
        # LN_AIRB above (firm LGD, same PD grade so it shares LN_AIRB's C 08.02
        # / C 08.03 PD band rather than opening a new one) plus the
        # infrastructure product_type. Art. 501a(1)(a) admits it on the same
        # grounds as LN_SME_INFRA: corporate exposure class, performing.
        #
        # Reaches C 08.01 cols 0256/0257 and C 09.02 cols 0121/0122, which the
        # SA overlap leg structurally cannot — a leg is either SA or IRB, and
        # those two columns are where the identical ``_sf_adjustment_cell``
        # shape lives in ``reporting/corep/{c08,c09}.py``.
        #
        # Deliberately a SEPARATE counterparty rather than a product_type on
        # LN_AIRB: that would consume the only SME-only IRB contributor to
        # C 08.01 col 0256, leaving nothing to distinguish "attribution
        # corrected" from "cell zeroed" (LESSONS B5), and would swing a
        # 20,000,000-EAD row's factor from the blended SME rate to the flat
        # Art. 501a one.
        _loan(
            LN_AIRB_INFRA,
            CP_AIRB_INFRA,
            2_000_000.0,
            lgd=0.30,
            has_sufficient_collateral_data=True,
            product_type="INFRASTRUCTURE_LOAN",
        ),
        # A-IRB retail: firm LGD estimate, retail obligor -> advanced.
        _loan(
            LN_AIRB_RET,
            CP_AIRB_RET,
            100_000.0,
            lgd=0.20,
            has_sufficient_collateral_data=True,
        ),
        # Slotting: SL row + slotting permission + no internal PD.
        _loan(LN_SL, CP_SL, 75_000_000.0),
    ]
    return pl.DataFrame(rows)


def _ratings() -> pl.DataFrame:
    """Ratings — external CQS for SA, internal PD (+ model_id) for IRB.

    Slotting (CP_SL) intentionally has NO rating: with no internal PD the
    F-IRB/A-IRB branches are unavailable, so the SL exposure falls to slotting.
    """
    rows: list[dict] = [
        # External ECAI ratings (CQS) -> SA risk-weight lookup, no internal PD.
        _external(CP_SOV, cqs=1),
        _external(CP_INST, cqs=2),
        _external(CP_CORP_RATED, cqs=3),
        _external(CP_CRE, cqs=3),
        # Internal PD ratings -> IRB routing (model_id matches the permissions).
        _internal(CP_FIRB, pd=0.0075),
        _internal(CP_AIRB, pd=0.0100),
        # Same PD as CP_AIRB so the IRB overlap leg shares its PD band.
        _internal(CP_AIRB_INFRA, pd=0.0100),
        _internal(CP_AIRB_RET, pd=0.0050),
        # Slotting: model_id (for the permission match) but NO PD, so the
        # F-IRB/A-IRB SL branches are unavailable and the exposure falls to
        # slotting (CRR Art. 153(5)).
        _internal_no_pd(CP_SL),
    ]
    return pl.DataFrame(rows)


def _specialised_lending() -> pl.DataFrame:
    """One project-finance slotting exposure (strong category)."""
    return pl.DataFrame(
        [
            {
                "counterparty_reference": CP_SL,
                "sl_type": "project_finance",
                "slotting_category": "strong",
                "is_hvcre": False,
            }
        ]
    )


def _collateral() -> pl.DataFrame:
    """Real-estate collateral that drives the SA RE loan-split.

    The RE branch fires only when a property ``collateral`` row is linked to the
    loan (``beneficiary_type='loan'``) so the HierarchyResolver populates the
    residential/commercial collateral-value columns the splitter reads — the
    loan-level ``property_type``/``ltv`` alone are not sufficient. Both synthetic
    properties have a positive Art. 124A assessment at the reporting dates.
    """
    return pl.DataFrame(
        [
            # Residential mortgage: 400k loan / 666,667 value -> 60% LTV
            # (Basel 3.1 Art. 124F recognises up to 55% of property value).
            {
                "collateral_reference": "RP-COLL-RRE",
                "is_qualifying_re": True,
                "qualification_assessment_date": date(2024, 12, 31),
                "qualification_evidence_reference": "RP-COLL-RRE-124A",
                "collateral_type": "real_estate",
                "property_type": "residential",
                "market_value": 666_667.0,
                "property_ltv": 0.60,
                "beneficiary_type": "loan",
                "beneficiary_reference": LN_RRE,
            },
            # Commercial RE: 10m loan / 20m value -> 50% LTV, income-producing
            # and materially dependent on rents (Basel 3.1 Art. 124I).
            {
                "collateral_reference": "RP-COLL-CRE",
                "is_qualifying_re": True,
                "qualification_assessment_date": date(2024, 12, 31),
                "qualification_evidence_reference": "RP-COLL-CRE-124A",
                "collateral_type": "real_estate",
                "property_type": "commercial",
                "market_value": 20_000_000.0,
                "property_ltv": 0.50,
                "is_income_producing": True,
                "rental_to_interest_ratio": 1.8,
                "beneficiary_type": "loan",
                "beneficiary_reference": LN_CRE,
            },
        ]
    )


# ---------------------------------------------------------------------------
# Row helpers (private)
# ---------------------------------------------------------------------------


def _loan(
    loan_reference: str,
    counterparty_reference: str,
    drawn_amount: float,
    *,
    lgd: float | None = None,
    has_sufficient_collateral_data: bool = False,
    is_defaulted: bool = False,
    property_type: str | None = None,
    ltv: float | None = None,
    has_income_cover: bool = False,
    product_type: str | None = None,
) -> dict:
    """Build one loan row dict (unset optional columns seal to schema defaults)."""
    row: dict = {
        "loan_reference": loan_reference,
        "counterparty_reference": counterparty_reference,
        "drawn_amount": drawn_amount,
        "currency": "GBP",
        "maturity_date": _MATURITY,
        "seniority": "senior",
        "has_sufficient_collateral_data": has_sufficient_collateral_data,
        "is_defaulted": is_defaulted,
        "has_income_cover": has_income_cover,
    }
    if lgd is not None:
        row["lgd"] = lgd
    if property_type is not None:
        row["property_type"] = property_type
    if ltv is not None:
        row["ltv"] = ltv
    if product_type is not None:
        row["product_type"] = product_type
    return row


def _external(counterparty_reference: str, *, cqs: int) -> dict:
    """External ECAI rating row (CQS, no internal PD)."""
    return {
        "rating_reference": f"RT-EXT-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "external",
        "rating_agency": "TEST_AGENCY",
        "cqs": cqs,
    }


def _internal(counterparty_reference: str, *, pd: float) -> dict:
    """Internal model rating row (PD + model_id for IRB routing)."""
    return {
        "rating_reference": f"RT-INT-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "internal",
        "internal_rating_grade": TEST_GRADE[pd],
        "pd": pd,
        "model_id": _MODEL_ID,
    }


def _internal_no_pd(counterparty_reference: str) -> dict:
    """Internal rating carrying only ``model_id`` (no PD) — for slotting routing."""
    return {
        "rating_reference": f"RT-INT-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "internal",
        "model_id": _MODEL_ID,
    }


# ---------------------------------------------------------------------------
# Smoke verification (run directly: python -m tests.fixtures.reporting_portfolio)
# ---------------------------------------------------------------------------


def _smoke() -> None:
    """Run the portfolio through both regimes and print routing coverage."""
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.domain.enums import PermissionMode
    from rwa_calc.engine.pipeline import PipelineOrchestrator

    for label, config in (
        (
            "CRR",
            CalculationConfig.crr(
                reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
            ),
        ),
        (
            "BASEL_3_1",
            CalculationConfig.basel_3_1(
                reporting_date=date(2027, 6, 1),
                permission_mode=PermissionMode.IRB,
                enforce_retail_granularity=False,
            ),
        ),
    ):
        bundle = build_reporting_bundle()
        result = PipelineOrchestrator().run_with_data(bundle, config)
        df = result.results.collect()
        ref_col = "loan_reference" if "loan_reference" in df.columns else "exposure_reference"
        cols = [
            c
            for c in (ref_col, "exposure_class", "approach_applied", "rwa_final")
            if c in df.columns
        ]
        rep = df.select(cols).sort(ref_col)
        print(f"\n===== {label} =====")
        print(rep)
        print(
            "exposure_class counts:",
            df["exposure_class"].value_counts().sort("exposure_class").to_dicts(),
        )
        if "approach_applied" in df.columns:
            print(
                "approach counts:",
                df["approach_applied"].value_counts().sort("approach_applied").to_dicts(),
            )


if __name__ == "__main__":
    _smoke()
