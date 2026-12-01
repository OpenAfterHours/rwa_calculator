"""
Portfolio model, builder and cached runner for the property suite.

Pipeline position:
    ExposureSpec -> build_bundle -> PipelineOrchestrator -> AggregatedResultBundle
        -> (optionally) COREPGenerator / Pillar3Generator

Key responsibilities:
- Describe a portfolio as a hashable, shrinkable value (``ExposureSpec``), so a
  Hypothesis counter-example is a literal that can be pasted into a deterministic
  reproducer without a fixture build step.
- Seal it into a ``RawDataBundle`` exactly as the production loader would
  (``tests.fixtures.raw_bundle.make_raw_bundle``), so a property failure is never
  an artefact of a hand-shaped frame.
- Cache runs by ``(portfolio, regime)`` — the perturbation properties re-run the
  same baseline portfolio many times, and a pipeline run is the dominant cost.

Deliberate composition choices:
- Off-balance-sheet nominals are first-class (``off_bs_nominal``), not an
  afterthought. ``.claude/LESSONS.md`` B5 records four C 07.00 defects that
  survived for the template's entire life because the golden portfolio was 100%
  drawn and no data ever reached the conversion-factor columns.
- Retail obligors are generated below the Art. 123 GBP-equivalent EUR 1m limit,
  because above it the classifier correctly reclassifies them to corporate and
  the row is no longer about retail at all.

References:
- CRR Art. 111 / Annex I: off-balance-sheet conversion factors
- CRR Art. 123: retail exposure class limit
- docs/plans/independent-validation-system.md §C2
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.contracts.bundles import RawSFTBundle, SftTradeBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.edges import SFT_TABLE_EDGES, seal_lenient
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COLLATERAL_SCHEMA,
    CONTINGENTS_SCHEMA,
    COUNTERPARTY_SCHEMA,
    GUARANTEE_SCHEMA,
    LOAN_SCHEMA,
    PROVISION_SCHEMA,
    RATINGS_SCHEMA,
    SFT_TRADE_SCHEMA,
    SPECIALISED_LENDING_SCHEMA,
)
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from rwa_calc.reporting.pillar3.generator import Pillar3Generator, Pillar3TemplateBundle
from tests.fixtures.irb_test_helpers import create_full_irb_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: The model_id ``create_full_irb_model_permissions`` grants FIRB/AIRB/slotting for.
MODEL_ID = "TEST_FULL_IRB"

#: Origination date, comfortably before every reporting date used here.
VALUE_DATE = date(2015, 1, 1)

#: Regime name -> (framework string, reporting date). ``B31_FLOORED`` uses a
#: post-2030 date so the Art. 92(5) transitional phase-in is complete and the
#: output floor multiplier is the fully-phased-in 72.5%.
REGIMES: dict[str, tuple[str, date]] = {
    "CRR": ("CRR", date(2025, 12, 31)),
    "B31": ("BASEL_3_1", date(2027, 6, 1)),
    "B31_FLOORED": ("BASEL_3_1", date(2030, 6, 30)),
}

#: Entity types that reach a distinct SA exposure class. Kept to obligor types a
#: credit-risk portfolio actually contains; equity / CIU / CCR have their own
#: pipelines and their own fixtures.
#:
#: ``high_risk`` is DELIBERATELY absent, and its absence is a recorded finding
#: rather than a judgement about coverage: a Basel 3.1 ``high_risk`` leg reaches
#: no Pillar 3 CR4 class row, so generating it would make the CR4 footing property
#: fail on most examples instead of once, deterministically, where it is
#: explained. See ``test_template_row_axis.test_cr4_high_risk_leg_reaches_a_class_row``
#: — when that xfail flips, add ``"high_risk"`` here.
SA_ENTITY_TYPES: tuple[str, ...] = (
    "sovereign",
    "institution",
    "corporate",
    "individual",
    "rgla_sovereign",
    "rgla_institution",
    "pse_institution",
    "mdb",
    "mdb_named",
    "international_org",
    "covered_bond",
)

#: Entity types that can additionally route to an IRB approach — the classes
#: ``create_full_irb_model_permissions`` grants (``_IRB_EXPOSURE_CLASSES``).
IRB_ENTITY_TYPES: tuple[str, ...] = ("sovereign", "institution", "corporate", "individual")

#: Off-balance-sheet ``risk_type`` values, one per CRR Annex I / PS1/26 Table A1
#: conversion-factor bucket. ``None`` means the exposure has no off-BS leg.
OFF_BS_RISK_TYPES: tuple[str, ...] = ("FR", "FRC", "MR", "MR_ISSUED", "MLR", "OC", "LR")

#: Art. 123 retail limit is EUR 1m; stay well inside its GBP equivalent so a
#: retail obligor is not silently reclassified to corporate.
RETAIL_MAX_DRAWN = 700_000.0


# ---------------------------------------------------------------------------
# The portfolio value
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExposureSpec:
    """One obligor with one drawn leg and, optionally, an off-balance-sheet leg and an SFT.

    Frozen and hashable so a whole portfolio is a cache key and a Hypothesis
    counter-example prints as a literal.

    Collateral comes in TWO independent slots, and the split is by mitigation
    route rather than by count. ``collateral_value`` (+ ``collateral_type`` /
    ``collateral_property_type``) is the primary pledge; setting
    ``financial_collateral_value`` adds a SECOND pledge that is always eligible
    financial collateral. Two slots, not a list, because the shape worth
    expressing is one exposure carrying protection down two DIFFERENT routes at
    once — immovable property through the Art. 125/126 loan-split and financial
    collateral through Art. 197/223 — which is an ordinary bank exposure that a
    single-pledge builder cannot describe. It is also the only shape on which
    ``collateral_adjusted_value`` is non-zero on a leg the RE splitter emitted,
    so nothing in the estate exercised the split-then-collapse path for that
    carrier until this slot existed. ``financial_collateral_value=0.0`` (the
    default) emits no second row at all, so every existing portfolio is
    byte-identical to before.
    """

    entity_type: str = "corporate"
    drawn: float = 1_000_000.0
    interest: float | None = None
    off_bs_nominal: float = 0.0
    off_bs_risk_type: str = "MR"
    maturity_years: float = 5.0
    external_cqs: int | None = 3
    internal_pd: float | None = None
    firm_lgd: float | None = None
    annual_revenue: float | None = None
    is_defaulted: bool = False
    country_code: str = "GB"
    collateral_value: float = 0.0
    collateral_type: str = "cash"
    collateral_property_type: str | None = None
    collateral_prior_charge_ltv: float = 0.0
    collateral_rental_to_interest_ratio: float | None = None
    financial_collateral_value: float = 0.0
    financial_collateral_type: str = "cash"
    guarantee_amount: float = 0.0
    guarantor_entity_type: str = "sovereign"
    guarantor_cqs: int | None = 1
    provision_amount: float = 0.0
    is_specialised_lending: bool = False
    sl_type: str = "project_finance"
    # --- Branch-census limbs (P1.341). Every default below emits nothing, so a
    # spec that sets none of them seals exactly the tables it sealed before.
    #: Counterparty ``local_currency`` — the institution's jurisdiction currency
    #: that makes the PS1/26 Art. 121(6)(a) "not in the local currency" test
    #: DETERMINATE. Left None, the test falls back to the UK/EU domestic map and is
    #: Kleene-null for any other country (the desired-dead UNKNOWN_FALLBACK limb).
    local_currency: str | None = None
    #: Counterparty ``scra_grade`` (PS1/26 Art. 121(1) Grade A/B/C). None reads as
    #: Grade C, which no Art. 114(2) sovereign weight exceeds, so a binding
    #: Art. 121(6) floor needs Grade A or B.
    scra_grade: str | None = None
    #: Counterparty ``sovereign_cqs`` — the CQS of the jurisdiction's central
    #: government, the Art. 121(6) floor's Art. 114(2) value source.
    sovereign_cqs: int | None = None
    #: The off-balance-sheet leg is a self-liquidating trade letter of credit
    #: arising from the movement of goods (``is_short_term_trade_lc``).
    off_bs_is_short_term_trade_lc: bool = False
    #: The off-balance-sheet leg's ORIGINAL term in years. Every other leg is
    #: originated on ``VALUE_DATE``, so a date-derived original maturity is never
    #: short; setting this dates the item's origination that many years before its
    #: maturity instead. It goes through the DATES, not the ``original_maturity_years``
    #: input column, because hierarchy unification does not carry that column for
    #: contingents today (plan item P7.21), so a value supplied there never reaches
    #: the SA stage. None (the default) leaves the item originated on ``VALUE_DATE``.
    off_bs_original_maturity_years: float | None = None
    #: The drawn leg's ``seniority``.
    seniority: str = "senior"
    #: Loan ``purchased_receivables_subtype`` (CRR / PS1/26 Art. 161(1)(e)-(g)).
    purchased_receivables_subtype: str | None = None
    #: Loan ``el_estimate`` — the Art. 160(2) EL rate a purchased-receivables pool
    #: derives its PD from when the firm has none. A RATE, so ``scale_eads`` leaves
    #: it alone. Setting it also emits an internal rating carrying the model id but
    #: no PD, which is how a firm that "is not able to estimate PDs" still holds an
    #: IRB permission for the pool.
    el_estimate: float | None = None
    #: Notional of one uncollateralised FCCM SFT (repo) against this obligor, in
    #: its own netting set. 0.0 (the default) emits no SFT book at all.
    sft_notional: float = 0.0
    #: The SFT's own-estimate LGD (``ccr_modelled_lgd``, the P1.215 A-IRB carrier).
    sft_modelled_lgd: float | None = None
    #: Bank-assigned obligor grade from the same internal rating as the PD.
    internal_grade: str | None = None


#: A portfolio is an ordered tuple of specs. References are assigned positionally
#: by the builder, so two structurally equal portfolios are the same cache key.
type Portfolio = tuple[ExposureSpec, ...]


def scale_eads(portfolio: Portfolio, k: float) -> Portfolio:
    """Return ``portfolio`` with every monetary amount multiplied by ``k``.

    Collateral, guarantee and provision amounts scale with the exposure — the
    homogeneity property is about a uniformly larger book, not about a book whose
    protection stayed the same size.

    EVERY monetary field must appear below. ``interest`` was added to
    ``ExposureSpec`` and omitted here, which would have broken
    ``test_homogeneity``'s linearity assertion the moment any corpus portfolio set
    it: the on-balance-sheet gross carrier is ``drawn + interest``, so scaling one
    component and not the other makes the scaled book a different book rather than
    a larger one. It was latent only because no corpus spec sets ``interest``
    today — which is exactly what would have made it bite silently, months later,
    in a test that looks unrelated. If you add a monetary field to
    ``ExposureSpec``, add it here in the same edit.
    """
    return tuple(
        replace(
            spec,
            drawn=spec.drawn * k,
            # The second component of the on-BS gross carrier; None stays None so
            # a spec that never set it is untouched.
            interest=None if spec.interest is None else spec.interest * k,
            off_bs_nominal=spec.off_bs_nominal * k,
            collateral_value=spec.collateral_value * k,
            # Scales with the exposure for the same reason the primary pledge
            # does. A spec that never set it stays at 0.0 x k == 0.0, so no
            # existing portfolio's scaled image changes.
            financial_collateral_value=spec.financial_collateral_value * k,
            guarantee_amount=spec.guarantee_amount * k,
            provision_amount=spec.provision_amount * k,
            # The SFT leg is exposure money like any other; 0.0 x k stays 0.0.
            sft_notional=spec.sft_notional * k,
            annual_revenue=spec.annual_revenue,
        )
        for spec in portfolio
    )


# ---------------------------------------------------------------------------
# Main public entry points
# ---------------------------------------------------------------------------


def build_bundle(portfolio: Portfolio) -> RawDataBundle:
    """Seal ``portfolio`` into a loader-shaped ``RawDataBundle``."""
    counterparties: list[dict] = []
    loans: list[dict] = []
    contingents: list[dict] = []
    ratings: list[dict] = []
    collateral: list[dict] = []
    guarantees: list[dict] = []
    provisions: list[dict] = []
    specialised_lending: list[dict] = []
    sft_trades: list[dict] = []

    for i, spec in enumerate(portfolio):
        cp_ref = f"CP{i:03d}"
        loan_ref = f"LN{i:03d}"
        counterparties.append(_counterparty(cp_ref, spec))
        loans.append(_loan(loan_ref, cp_ref, spec))
        if spec.off_bs_nominal > 0.0:
            contingents.append(_contingent(f"CT{i:03d}", cp_ref, spec))
        rating = _rating(f"RT{i:03d}", cp_ref, spec)
        if rating is not None:
            ratings.append(rating)
        if spec.collateral_value > 0.0:
            collateral.append(_collateral(f"CL{i:03d}", loan_ref, spec))
        if spec.financial_collateral_value > 0.0:
            collateral.append(_financial_collateral(f"CLF{i:03d}", loan_ref, spec))
        if spec.guarantee_amount > 0.0:
            g_ref = f"GCP{i:03d}"
            counterparties.append(_guarantor_counterparty(g_ref, spec))
            guarantor_rating = _guarantor_rating(f"GRT{i:03d}", g_ref, spec)
            if guarantor_rating is not None:
                ratings.append(guarantor_rating)
            guarantees.append(_guarantee(f"GT{i:03d}", g_ref, loan_ref, spec))
        if spec.provision_amount > 0.0:
            provisions.append(_provision(f"PV{i:03d}", loan_ref, spec))
        if spec.is_specialised_lending:
            specialised_lending.append(_specialised_lending(cp_ref, spec))
        if spec.sft_notional > 0.0:
            sft_trades.append(_sft_trade(f"SFT{i:03d}", f"NS{i:03d}", cp_ref, spec))

    return make_raw_bundle(
        counterparties=pl.DataFrame(
            counterparties, schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA)
        ),
        loans=pl.DataFrame(loans, schema_overrides=dtypes_of(LOAN_SCHEMA)),
        contingents=_frame_or_none(contingents, CONTINGENTS_SCHEMA),
        ratings=_frame_or_none(ratings, RATINGS_SCHEMA),
        collateral=_frame_or_none(collateral, COLLATERAL_SCHEMA),
        guarantees=_frame_or_none(guarantees, GUARANTEE_SCHEMA),
        provisions=_frame_or_none(provisions, PROVISION_SCHEMA),
        specialised_lending=_frame_or_none(specialised_lending, SPECIALISED_LENDING_SCHEMA),
        model_permissions=create_full_irb_model_permissions(),
        sft=_sft_bundle_or_none(sft_trades),
    )


def config_for(regime: str) -> CalculationConfig:
    """The ``CalculationConfig`` for a named regime in :data:`REGIMES`.

    ``enforce_retail_granularity=False`` under Basel 3.1 for the reason the
    reporting goldens record (and the production default since RE-04): the
    optional 0.2%-of-portfolio test (BCBS CRE20.66, not a PS1/26 limb) is
    unsatisfiable for a compact portfolio. Elected, every generated retail obligor
    fails regulatory retail and the retail properties test nothing.
    """
    _framework, reporting_date = REGIMES[regime]
    if regime == "CRR":
        return CalculationConfig.crr(
            reporting_date=reporting_date, permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=reporting_date,
        permission_mode=PermissionMode.IRB,
        enforce_retail_granularity=False,
    )


@lru_cache(maxsize=96)
def run(portfolio: Portfolio, regime: str) -> AggregatedResultBundle:
    """Run ``portfolio`` under ``regime``, memoised on the pair."""
    return PipelineOrchestrator().run_with_data(build_bundle(portfolio), config_for(regime))


@lru_cache(maxsize=96)
def results_df(portfolio: Portfolio, regime: str) -> pl.DataFrame:
    """The collected aggregator-exit frame for ``portfolio`` under ``regime``."""
    return run(portfolio, regime).results.collect()


@lru_cache(maxsize=16)
def corep_bundle(portfolio: Portfolio, regime: str) -> COREPTemplateBundle:
    """The COREP template bundle for ``portfolio`` under ``regime``, memoised.

    Generation costs an order of magnitude more than a pipeline run, so the cache
    is what makes the template properties affordable in the dev loop.

    Generated with the run's own output-floor summary, as the API export paths
    do: OF 02.00 takes OF-ADJ from it and cannot state the floor without it.
    """
    framework, _reporting_date = REGIMES[regime]
    result = run(portfolio, regime)
    return COREPGenerator().generate_from_lazyframe(
        result.results, framework=framework, output_floor_summary=result.output_floor_summary
    )


@lru_cache(maxsize=16)
def pillar3_bundle(portfolio: Portfolio, regime: str) -> Pillar3TemplateBundle:
    """The Pillar 3 template bundle for ``portfolio`` under ``regime``, memoised."""
    framework, _reporting_date = REGIMES[regime]
    return Pillar3Generator().generate_from_lazyframe(
        run(portfolio, regime).results, framework=framework
    )


def total_rwa(portfolio: Portfolio, regime: str) -> float:
    """Portfolio total ``rwa_final`` — already post-floor (see LESSONS.md)."""
    return float(results_df(portfolio, regime)["rwa_final"].fill_null(0.0).sum())


def total_ead(portfolio: Portfolio, regime: str) -> float:
    """Portfolio total ``ead_final``."""
    return float(results_df(portfolio, regime)["ead_final"].fill_null(0.0).sum())


def own_funds_requirement(portfolio: Portfolio, regime: str) -> float:
    """8% of TREA plus the Art. 36(1)(d) EL-shortfall CET1 deduction.

    The COMPLETE capital quantity, and the one the monotonicity properties are
    stated on wherever the output floor is in scope. RWEA alone is not the whole
    requirement: an IRB expected-loss shortfall is taken as a CET1 deduction, and
    PS1/26 Art. 92 para 2A's OF-ADJ term subtracts 12.5x that same deduction from
    the floor threshold so the floor comparison stays like-for-like. The two
    cancel here exactly — which is why RWEA alone can FALL as PD rises while the
    capital requirement does not.
    """
    el_summary = run(portfolio, regime).el_summary
    deduction = float(el_summary.cet1_deduction) if el_summary is not None else 0.0
    return 0.08 * total_rwa(portfolio, regime) + deduction


# ---------------------------------------------------------------------------
# Row builders (private)
# ---------------------------------------------------------------------------


def _frame_or_none(rows: list[dict], schema: dict) -> pl.DataFrame | None:
    """A typed frame, or None when the table is empty (the loader's own idiom)."""
    if not rows:
        return None
    return pl.DataFrame(rows, schema_overrides=dtypes_of(schema))


def _counterparty(ref: str, spec: ExposureSpec) -> dict:
    """One obligor row.

    ``is_managed_as_retail`` is attested explicitly rather than left null. PS1/26
    Art. 123A(1)(b)(iii) requires the attestation for a non-SME retail obligor,
    and the loader edge contract gives the column a Boolean default of ``False``
    — so an unset field is a positive "not managed as retail", not the permissive
    null the classifier's own docstring describes. Without it every generated
    natural person reclassifies to corporate under Basel 3.1 and the retail
    properties would silently test corporates.
    """
    is_person = spec.entity_type in ("individual", "natural_person", "retail")
    row: dict = {
        "counterparty_reference": ref,
        "counterparty_name": ref,
        "entity_type": spec.entity_type,
        "country_code": spec.country_code,
        "annual_revenue": spec.annual_revenue,
        "is_natural_person": is_person,
        "is_managed_as_retail": is_person,
        "default_status": spec.is_defaulted,
    }
    # The Art. 121 SCRA / sovereign-floor attributes are emitted only when set,
    # so a spec that leaves them None seals the same table it always did.
    optional = {
        "local_currency": spec.local_currency,
        "scra_grade": spec.scra_grade,
        "sovereign_cqs": spec.sovereign_cqs,
    }
    return row | {key: value for key, value in optional.items() if value is not None}


def _guarantor_counterparty(ref: str, spec: ExposureSpec) -> dict:
    return {
        "counterparty_reference": ref,
        "counterparty_name": ref,
        "entity_type": spec.guarantor_entity_type,
        "country_code": "GB",
        "default_status": False,
    }


def _loan(ref: str, cp_ref: str, spec: ExposureSpec) -> dict:
    row: dict = {
        "loan_reference": ref,
        "counterparty_reference": cp_ref,
        "product_type": "term_loan",
        "drawn_amount": spec.drawn,
        "currency": "GBP",
        "value_date": VALUE_DATE,
        "maturity_date": _maturity_date(spec),
        "seniority": spec.seniority,
        "is_defaulted": spec.is_defaulted,
    }
    if spec.firm_lgd is not None:
        row["lgd"] = spec.firm_lgd
        row["has_sufficient_collateral_data"] = True
    if spec.interest is not None:
        # Only emitted when asked for. The gross on-balance-sheet carrier is
        # drawn + interest, so leaving it null keeps every pre-existing portfolio
        # byte-identical while letting a test exercise the second component.
        row["interest"] = spec.interest
    if spec.purchased_receivables_subtype is not None:
        row["purchased_receivables_subtype"] = spec.purchased_receivables_subtype
    if spec.el_estimate is not None:
        row["el_estimate"] = spec.el_estimate
    return row


def _contingent(ref: str, cp_ref: str, spec: ExposureSpec) -> dict:
    """One off-balance-sheet item.

    ``product_type`` names a documentary credit when the item is flagged as a
    self-liquidating trade letter of credit, so the row reads as the contingent
    item PS1/26 Art. 121(6)(b) describes rather than as a generic commitment.

    ``off_bs_original_maturity_years`` moves the ORIGINATION date, never the
    maturity date: the item still matures with the obligor's other legs, so its
    residual maturity is the one every other leg of the spec has, and only the
    original term — the quantity Art. 121(3)/(4)/(6)(b) key on — is short.
    """
    maturity = _maturity_date(spec)
    value_date = (
        VALUE_DATE
        if spec.off_bs_original_maturity_years is None
        else maturity - timedelta(days=int(round(365.25 * spec.off_bs_original_maturity_years)))
    )
    row: dict = {
        "contingent_reference": ref,
        "counterparty_reference": cp_ref,
        "product_type": (
            "documentary_credit" if spec.off_bs_is_short_term_trade_lc else "commitment"
        ),
        "nominal_amount": spec.off_bs_nominal,
        "risk_type": spec.off_bs_risk_type,
        "currency": "GBP",
        "value_date": value_date,
        "maturity_date": maturity,
        "bs_type": "OFB",
        "is_defaulted": spec.is_defaulted,
    }
    if spec.off_bs_is_short_term_trade_lc:
        row["is_short_term_trade_lc"] = True
    return row


def _rating(ref: str, cp_ref: str, spec: ExposureSpec) -> dict | None:
    """Internal PD (+ model_id) routes IRB; an external CQS routes SA.

    A spec carrying an Art. 160(2) ``el_estimate`` and no PD still gets an
    internal rating: it carries the model id the IRB permission is granted on,
    with a null PD, and the classifier derives the PD top-down from the EL.
    """
    if spec.internal_pd is not None or spec.el_estimate is not None:
        return {
            "rating_reference": ref,
            "counterparty_reference": cp_ref,
            "rating_type": "internal",
            "pd": spec.internal_pd,
            **(
                {"internal_rating_grade": spec.internal_grade}
                if spec.internal_grade is not None
                else {}
            ),
            "model_id": MODEL_ID,
            "rating_date": VALUE_DATE,
        }
    if spec.external_cqs is not None:
        return {
            "rating_reference": ref,
            "counterparty_reference": cp_ref,
            "rating_type": "external",
            "rating_agency": "TEST_AGENCY",
            "cqs": spec.external_cqs,
            "rating_date": VALUE_DATE,
        }
    return None


def _guarantor_rating(ref: str, cp_ref: str, spec: ExposureSpec) -> dict | None:
    if spec.guarantor_cqs is None:
        return None
    return {
        "rating_reference": ref,
        "counterparty_reference": cp_ref,
        "rating_type": "external",
        "rating_agency": "TEST_AGENCY",
        "cqs": spec.guarantor_cqs,
        "rating_date": VALUE_DATE,
    }


def _collateral(ref: str, loan_ref: str, spec: ExposureSpec) -> dict:
    """Fully eligible collateral pledged to one loan.

    Eligibility is attested on both limbs on purpose: ``is_eligible_irb_collateral``
    gates the Art. 199 non-financial route, and a fixture that leaves it unset is
    silently zeroed there (recorded in memory as the P1.235 blast radius).

    Setting ``collateral_property_type`` turns the pledge into REAL ESTATE and is
    the only way to make a generated portfolio reach the loan-splitter. The
    splitter's candidate gate needs the property attestation columns, not just a
    ``collateral_type`` string: without ``property_type`` / ``is_qualifying_re`` /
    ``property_ltv`` the classifier leaves ``re_split_mode`` NULL and the exposure
    is never flagged, so the whole split stage passes it through. That is the
    mechanical reason no pre-existing corpus portfolio — and no reporting golden
    portfolio — ever split, despite two of them pledging property.

    A property pledge is deliberately NOT eligible financial collateral: Art. 197
    is the financial-collateral list, and immovable property is recognised through
    Art. 125/126 loan-splitting (SA) or Art. 199 (IRB) instead. Attesting both
    would route one pledge down two mitigation paths at once.

    References:
    - CRR Art. 125 / Art. 126: preferential RRE / CRE treatment on the secured part
    - CRR Art. 126(2)(d): CRE rental income must cover interest costs
    - CRR Art. 199: non-financial collateral eligible under IRB
    - PS1/26 Art. 124F / 124H: Basel 3.1 loan-splitting and its prior-charge deduction
    """
    is_real_estate = spec.collateral_property_type is not None
    row = {
        "collateral_reference": ref,
        "collateral_type": "real_estate" if is_real_estate else spec.collateral_type,
        "currency": "GBP",
        "market_value": spec.collateral_value,
        "nominal_value": spec.collateral_value,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_ref,
        "issuer_cqs": 1,
        "issuer_type": "sovereign",
        "residual_maturity_years": spec.maturity_years,
        "original_maturity_years": spec.maturity_years,
        "is_eligible_financial_collateral": not is_real_estate,
        "is_eligible_irb_collateral": True,
        "valuation_date": VALUE_DATE,
        "valuation_type": "market",
    }
    if not is_real_estate:
        return row
    return row | {
        "property_type": spec.collateral_property_type,
        "property_ltv": _property_ltv(spec),
        "is_qualifying_re": True,
        "is_income_producing": False,
        "is_adc": False,
        "is_presold": False,
        "prior_charge_ltv": spec.collateral_prior_charge_ltv,
        "rental_to_interest_ratio": spec.collateral_rental_to_interest_ratio,
    }


def _financial_collateral(ref: str, loan_ref: str, spec: ExposureSpec) -> dict:
    """The SECOND pledge: always eligible financial collateral (Art. 197).

    Emitted only when ``financial_collateral_value > 0.0``, so it is purely
    additive — a spec that leaves it at the default produces exactly the
    collateral table it produced before this slot existed.

    Never real estate, whatever ``collateral_property_type`` says about the
    primary pledge. That is what makes the pair express two mitigation routes on
    one exposure: the property pledge drives the Art. 125/126 loan-split and the
    exposure CLASS, while this one drives an Art. 223 volatility-adjusted value
    (``collateral_adjusted_value``) and, under the Simple Method election, an
    Art. 222 risk-weight substitution. ``is_eligible_irb_collateral`` is False:
    Art. 199 is the *additional* IRB list for non-financial forms, and financial
    collateral is already recognised under Art. 197 on both approaches, so
    attesting the Art. 199 limb as well would route one pledge twice.

    References:
    - CRR Art. 197(1): eligible financial collateral under all methods
    - CRR Art. 223 / Art. 224: comprehensive-method volatility adjustments
    - CRR Art. 222: Simple Method risk-weight substitution (SA election)
    """
    return {
        "collateral_reference": ref,
        "collateral_type": spec.financial_collateral_type,
        "currency": "GBP",
        "market_value": spec.financial_collateral_value,
        "nominal_value": spec.financial_collateral_value,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_ref,
        "issuer_cqs": 1,
        "issuer_type": "sovereign",
        "residual_maturity_years": spec.maturity_years,
        "original_maturity_years": spec.maturity_years,
        "is_eligible_financial_collateral": True,
        "is_eligible_irb_collateral": False,
        "valuation_date": VALUE_DATE,
        "valuation_type": "market",
    }


def _property_ltv(spec: ExposureSpec) -> float | None:
    """Exposure-to-property-value ratio, or None when there is nothing to divide.

    Derived rather than taken as an input so it cannot drift out of step with the
    amounts it describes — an LTV that disagrees with ``drawn / market_value``
    would make a split allocation untraceable to the spec that produced it.
    """
    if spec.collateral_value <= 0.0:
        return None
    return (spec.drawn + spec.off_bs_nominal) / spec.collateral_value


def _guarantee(ref: str, guarantor_ref: str, loan_ref: str, spec: ExposureSpec) -> dict:
    """A fully eligible, senior, restructuring-covering guarantee on one loan."""
    return {
        "guarantee_reference": ref,
        "guarantor": guarantor_ref,
        "currency": "GBP",
        "maturity_date": _maturity_date(spec),
        "amount_covered": spec.guarantee_amount,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_ref,
        "protection_type": "guarantee",
        "includes_restructuring": True,
        "original_maturity_years": max(spec.maturity_years, 1.0),
        "guarantor_seniority": "senior",
        "is_unilaterally_cancellable": False,
        "is_unilaterally_changeable": False,
    }


def _specialised_lending(cp_ref: str, spec: ExposureSpec) -> dict:
    """Specialised-lending metadata, which moves the obligor to the SL class.

    With no internal rating on the obligor there is no ``model_id``, so the
    slotting permission cannot attach and the leg routes standardised while still
    carrying the ``specialised_lending`` class — the SA specialised-lending shape
    (PS1/26 Art. 122A/122B).
    """
    return {
        "counterparty_reference": cp_ref,
        "sl_type": spec.sl_type,
        "project_phase": "operational",
        "slotting_category": "strong",
        "is_hvcre": False,
    }


def _sft_trade(ref: str, netting_set_id: str, cp_ref: str, spec: ExposureSpec) -> dict:
    """One uncollateralised GBP repo in its own single-trade netting set.

    FCCM scope is a single-trade, single-counterparty netting set (CRR
    Art. 220(1)(a)), and with no collateral and null volatility-adjustment inputs
    E* is the notional (Art. 223(5)). ``ccr_modelled_lgd`` is the P1.215 carrier
    that lets the synthetic ``ccr__<NS>`` row reach the A-IRB own-estimate route:
    the lending ``lgd`` never exists on a CCR row.

    References:
    - CRR Art. 220(1)(a), Art. 223(5), Art. 271(2): FCCM SFT exposure value
    - CRR Art. 143 / PS1/26 Art. 147A: own-estimate LGD on the A-IRB route
    """
    return {
        "trade_id": ref,
        "netting_set_id": netting_set_id,
        "counterparty_reference": cp_ref,
        "notional": spec.sft_notional,
        "currency": "GBP",
        "maturity_date": _maturity_date(spec),
        "start_date": VALUE_DATE,
        "is_margined": False,
        "mpor_floor_category": "repo_only",
        "under_master_netting_agreement": False,
        "ccr_modelled_lgd": spec.sft_modelled_lgd,
    }


def _sft_bundle_or_none(trades: list[dict]) -> RawSFTBundle | None:
    """The SFT book sealed as the loader seals it, or None when there is none.

    None is the production idiom for a firm with no SFT book — the SFT stage
    no-ops on it — so a portfolio with no SFT leg builds the bundle it always did.
    """
    if not trades:
        return None
    frame = pl.DataFrame(trades, schema_overrides=dtypes_of(SFT_TRADE_SCHEMA))
    sealed, _missing, _lossy = seal_lenient(frame.lazy(), SFT_TABLE_EDGES["sft_trades"])
    return RawSFTBundle(trades=SftTradeBundle(sft_trades=sealed), collateral=None)


def _provision(ref: str, loan_ref: str, spec: ExposureSpec) -> dict:
    return {
        "provision_reference": ref,
        "provision_type": "scra",
        "ifrs9_stage": 3,
        "currency": "GBP",
        "amount": spec.provision_amount,
        "as_of_date": VALUE_DATE,
        "beneficiary_type": "loan",
        "beneficiary_reference": loan_ref,
    }


def _maturity_date(spec: ExposureSpec) -> date:
    """Maturity measured from the LATEST reporting date, so residual maturity is
    the same under every regime and a cross-regime comparison is like-for-like."""
    latest = max(reporting for _framework, reporting in REGIMES.values())
    return latest + timedelta(days=int(round(365.25 * spec.maturity_years)))
