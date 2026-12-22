"""
F-IRB interbank on-balance-sheet netting: the IRB-side Art. 219 / 237-239 portfolio.

Pipeline position:
    build_interbank_netting_bundle(reporting_date) -> RawDataBundle
        -> PipelineOrchestrator -> AggregatedResultBundle -> COREPGenerator

Why this portfolio exists (LESSONS B5, third form). The 2026-09-05 escape — an
F-IRB institution loan fully offset by a same-day deposit inside three months
reported LGD 45% and full RWA, because the exposure residual was floored at 0.25y
before the Art. 237(1) mismatch comparison — is fixed in
``engine/crm/haircuts.py::apply_maturity_mismatch`` and pinned by the acceptance
tests over ``tests/fixtures/matched_short_netting``. But every registered netting
portfolio (``netting``, ``netting-mismatch``) is SA-only, so no IRB run in
``RUNS`` carried a netting agreement at all: CRR C 08.01 column 0180 had never
carried a netted deposit, and the supervisory register, the cell census and the
goldens were blind to the whole IRB treatment. This portfolio is the IRB twin.

One F-IRB institution obligor per leg, each with its own agreement, one loan of
GBP 1,000,000 and one deposit (a negative-drawn loan) in GBP. The deposits are
all different, so a template total moved by one leg's treatment names the leg.

One deposit, ``partial_2y_vs_3y_larger``, is LARGER than its loan, which is what
makes the Art. 239(2) cap on C_VA bind ("the volatility adjusted value of the
collateral ... or the amount of the exposure, whichever is lower"). The engine
used to scale the uncapped deposit and cap it at the exposure only after the
maturity factor, so this leg netted 953,561.43 against the 635,707.62 the rule
allows (P1.482). Every other deposit is below its loan, so its C_VA is the deposit
itself. ``test_c08_interbank_netting.py`` asserts both from the bundle's own
columns (LESSONS C11). The matched legs stay below their loans for a second
reason: a matched deposit as large as its loan would net it to LGD* 0 and RW 0,
which cannot show a basis move (LESSONS C2).

    leg                  deposit  deposit t  loan T   deposit orig.  netting
    matched_7d           400,000     7 d       7 d     207 d         full
    matched_60d          300,000    60 d      60 d     260 d         full
    matched_89d          200,000    89 d      89 d     289 d         full
    matched_past         100,000   -10 d     -10 d     190 d         full
    matched_6m           500,000   182 d     182 d     382 d         full
    past_cap_7y_vs_10y   250,000 2,557 d   3,653 d   2,957 d         full, t capped at T
    mismatch_30d_vs_2y   600,000    30 d     730 d     400 d         ZERO, Art. 237(1)
    mismatch_4m_vs_2y    900,000   120 d     730 d     340 d         ZERO, Art. 237(2)(a)
    partial_1y_vs_3y     700,000   365 d   1,096 d     730 d         scaled
    partial_2y_vs_10y    800,000   730 d   3,653 d   1,096 d         scaled, T cap
    partial_2y_vs_3y_larger
                       1,500,000   730 d   1,096 d   1,096 d         scaled, C_VA cap

``t`` and ``T`` are stated in days after the reporting date (negative = already
passed, a rolled position); the engine reads them as days / 365.25. The deposit's
ORIGINAL term (``maturity_date - value_date``, days / 365) matters only where a
mismatch exists (Art. 237(2)(a)): four of the five matched legs keep interbank
original terms under a year on purpose, to show that the one-year gate is NOT
applied without one. Every deposit is opened at least 200 days before the
reporting date, so each one exists at the prior reference date the gate's
C 08.04 run uses (six months earlier under CRR, five under Basel 3.1).

Art. 239(2): C_VAM = C_VA x (t - 0.25) / (T - 0.25), and it caps all three of
its inputs before the formula. C_VA is the deposit's volatility-adjusted value
(Art. 223(2); cash in the loan's currency, so no haircut) or the amount of the
exposure, whichever is lower — the deposit itself on every leg here but the last,
each being below its 1,000,000 loan. T is the loan's residual or five years, whichever is
lower, and t is the deposit's residual or T, whichever is lower. So the deposit
nets in full wherever t reaches T, and the formula is reached only where t falls
short of the capped T.

    matched_*            t == T: no mismatch (Art. 237(1) needs the protection
                         SHORTER), so the deposit nets in full whatever the tenor.
    past_cap_7y_vs_10y   the deposit runs seven years, shorter than the ten-year
                         loan but past the five-year cap: T = 5 and t = min(7, T)
                         = 5, so C_VAM = C_VA x (5 - 0.25) / (5 - 0.25) = 250,000.
                         The row past the clamp (LESSONS B5, fourth form): read
                         as a mismatch against the UNCAPPED T and scaled with the
                         capped one, it would net 1.42 times the deposit.
    mismatch_30d_vs_2y   t < T and t < 0.25y: ineligible (Art. 237(1)). Its
                         original term is over a year, so Art. 237(1) ALONE zeroes
                         it — Art. 237(2)(a) would let it through to the formula,
                         at a negative factor (-0.095998, i.e. -57,598.59).
    mismatch_4m_vs_2y    t < T, t >= 0.25y, original term 340 d < 1y: ineligible
                         by Art. 237(2)(a) ALONE — Art. 237(1) would let it
                         through, at (t - 0.25) / (T - 0.25) = 0.044916, i.e.
                         40,424.70. One CRM002 warning covers both zeroed legs.
    partial_1y_vs_3y     t < T, t >= 0.25y, original term 2y >= 1y, T < 5y:
                         C_VAM = C_VA x (t - 0.25) / (T - 0.25)   (Art. 239(2))
                             = 700,000 x 0.749316 / 2.750684 = 190,687.40
    partial_2y_vs_10y    as above with T capped at five years (Art. 238(1)):
                             = 800,000 x 1.748631 / 4.75     = 294,506.29
    partial_2y_vs_3y_larger
                         C_VA = min(1,500,000, 1,000,000), then the factor:
                             = 1,000,000 x 1.748631 / 2.750684 = 635,707.62

The partial legs' deposits are opened a year or more before they mature. A
deposit opened thirty days before maturity — the ``matched_short_netting`` rule —
fails Art. 237(2)(a) on any mismatch, so its "partial" leg nets nothing and cannot
be told from the 30-day mismatch leg (measured: both 0.0). For the same reason each
zeroed leg fails exactly one gate: with a single leg failing both, deleting
either gate from the engine leaves its zero standing and no cell moves
(LESSONS C11).

What the reporting templates must show (CRR C 08.01, institutions sheet):

    0020  original exposure      11,000,000.00   NOT reduced by netting (Annex II)
    0170  other funded protection    no amount   own-LGD OFCP only; netting is not
                                                 it (whether the F-IRB cell is a
                                                 zero or empty is not claimed)
    0180  financial collateral    2,870,901.31   netting "treated as cash
                                                 collateral" at C_VAM (Annex II)

CRR has no column 0035; the netted deposit is reported as cash collateral in
column 0180.

Pillar 3 UK CR7-A is frozen in the same registered golden
(``interbank_netting_crr``) but is NOT claimed here. Its foundation-IRB sheet
reports column a = 11,000,000 and column b ("part of exposures covered by
financial collaterals", a percentage) = 0.0 on row 2 (Institutions) and row 5
(Total). Column b reads ``collateral_financial_value``, whose collateral category
is "financial" only; the netted deposit is category "cash", so none of it is
there. Whether CRR CR7-A column b should count on-balance-sheet netting (26.10,
the C_VAM share of the exposure value, if it does) is open item P2.80: the CRR
disclosure instructions are not in docs/assets. The golden banks the 0.0 as the
current figure, not as a correct one (OWNER: P2.80).

The Basel 3.1 half (OF 08.01 column 0035 at the Art. 219-adjusted
value) is NOT registered yet: its expected figures rest on open item P2.75 and the
referee-differential baseline needs Arelle to re-bank. The builder is regime-
agnostic — every date is relative to ``reporting_date`` — so registering the
Basel 3.1 run is a two-line change once P2.75 is settled.

It is assembled IN MEMORY, so there is no parquet to register in
``generate_all.py``.

References:
- CRR Art. 166(3) / PS1/26 Art. 166A(3): netting of loans and deposits via CRM
- CRR Art. 219 / PS1/26 Art. 219(1)-(4): on-balance-sheet netting
- CRR Art. 223(2), 237(1)-(2), 238(1), 239(2) / PS1/26 Art. 223(2), 237-239:
  C_VA and the maturity mismatch
- CRR Annex II, C 08.01 columns 0020, 0170, 0180
- docs/development/escape-log.md, 2026-09-05 (matched short-dated pair)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COUNTERPARTY_SCHEMA,
    FACILITY_MAPPING_SCHEMA,
    LOAN_SCHEMA,
    MODEL_PERMISSIONS_SCHEMA,
    RATINGS_SCHEMA,
)
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Scenario constants — the single source of truth for test assertions.
# ---------------------------------------------------------------------------

LOAN_DRAWN: float = 1_000_000.0
MODEL_ID: str = "IBN-FIRB-INST"
INTERNAL_PD: float = 0.01

#: Days the loans were drawn before the reporting date — before every prior
#: reference date the gate uses, so the C 08.04 opening frame holds the same legs.
_LOAN_AGE_DAYS: int = 400

#: Art. 239(2) quarter-year term and the Art. 238(1) five-year cap on T. Stated
#: here, as in ``reporting_netting_mismatch_portfolio``, for the hand calculation.
_T_STAR: float = 0.25
_T_CAP: float = 5.0


@dataclass(frozen=True)
class Leg:
    """One netting leg: an institution obligor's loan and its deposit."""

    label: str
    deposit: float
    deposit_days: int
    loan_days: int
    deposit_original_days: int

    @property
    def counterparty(self) -> str:
        return f"IBN-BANK-{self.label}"

    @property
    def loan_ref(self) -> str:
        return f"IBN-LN-{self.label}"

    @property
    def deposit_ref(self) -> str:
        return f"IBN-DEP-{self.label}"

    @property
    def agreement_ref(self) -> str:
        # One agreement per leg, so the pro-rata allocation cannot pool across legs.
        return f"IBN-AGR-{self.label}"

    @property
    def mismatch_factor(self) -> float:
        """The Art. 237-239 multiplier on C_VA, by hand.

        Art. 239(2): T is the loan's residual or five years, whichever is lower,
        and t the deposit's residual or T, whichever is lower — so t reaching the
        capped T is the whole of C_VA.
        """
        big_t = min(self.loan_days / 365.25, _T_CAP)
        t = min(self.deposit_days / 365.25, big_t)
        if t >= big_t:
            return 1.0
        if t < _T_STAR or self.deposit_original_days / 365 < 1.0:
            return 0.0
        return (t - _T_STAR) / (big_t - _T_STAR)

    @property
    def cva(self) -> float:
        """C_VA: the deposit, or the amount of the exposure if lower (Art. 239(2)).

        The deposit is cash in the loan's currency, so its Art. 223(2)
        volatility-adjusted value is the deposit itself; the exposure is the
        drawn loan. The cap binds on ``partial_2y_vs_3y_larger`` only.
        """
        return min(self.deposit, LOAN_DRAWN)

    @property
    def adjusted(self) -> float:
        """C_VAM = min(C, exposure) x the maturity factor (Art. 239(2))."""
        return self.cva * self.mismatch_factor


LEGS: dict[str, Leg] = {
    leg.label: leg
    for leg in (
        Leg("matched_7d", 400_000.0, 7, 7, 207),
        Leg("matched_60d", 300_000.0, 60, 60, 260),
        Leg("matched_89d", 200_000.0, 89, 89, 289),
        Leg("matched_past", 100_000.0, -10, -10, 190),
        Leg("matched_6m", 500_000.0, 182, 182, 382),
        Leg("past_cap_7y_vs_10y", 250_000.0, 2_557, 3_653, 2_957),
        Leg("mismatch_30d_vs_2y", 600_000.0, 30, 730, 400),
        Leg("mismatch_4m_vs_2y", 900_000.0, 120, 730, 340),
        Leg("partial_1y_vs_3y", 700_000.0, 365, 1_096, 730),
        Leg("partial_2y_vs_10y", 800_000.0, 730, 3_653, 1_096),
        Leg("partial_2y_vs_3y_larger", 1_500_000.0, 730, 1_096, 1_096),
    )
}

MATCHED: tuple[str, ...] = tuple(label for label in LEGS if label.startswith("matched_"))
#: The leg whose deposit runs past the five-year cap against a longer loan: whole,
#: because Art. 239(2) caps t at T. The row past the clamp (LESSONS B5).
PAST_CAP: tuple[str, ...] = ("past_cap_7y_vs_10y",)
#: The two zeroed legs, each failing one Art. 237 gate alone: (1) and (2)(a).
INELIGIBLE: tuple[str, ...] = ("mismatch_30d_vs_2y", "mismatch_4m_vs_2y")
PARTIAL: tuple[str, ...] = ("partial_1y_vs_3y", "partial_2y_vs_10y", "partial_2y_vs_3y_larger")
#: The leg whose deposit exceeds its loan, so the Art. 239(2) cap on C_VA binds (P1.482).
LARGER_THAN_LOAN: tuple[str, ...] = ("partial_2y_vs_3y_larger",)

#: Netting per LOAN reference: the pre-haircut allocation and the adjusted C_VAM.
NETTING_ALLOCATION: dict[str, float] = {leg.loan_ref: leg.deposit for leg in LEGS.values()}
NETTING_ADJUSTED: dict[str, float] = {leg.loan_ref: leg.adjusted for leg in LEGS.values()}

GROSS: float = LOAN_DRAWN * len(LEGS)
TOTAL_NETTING_ALLOCATION: float = sum(NETTING_ALLOCATION.values())
TOTAL_NETTING_ADJUSTED: float = sum(NETTING_ADJUSTED.values())


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_interbank_netting_bundle(reporting_date: date) -> RawDataBundle:
    """Assemble the portfolio, with every date set relative to ``reporting_date``.

    Run it with ``PermissionMode.IRB`` under either regime and the SAME
    ``reporting_date`` passed here: the residual maturities, and so every figure
    in the module docstring, are stated from it. Each obligor carries an internal
    PD and the institution class has a foundation-IRB model permission, which is
    what routes every leg F-IRB.
    """
    return make_raw_bundle(
        counterparties=_counterparties(),
        loans=_loans(reporting_date),
        facility_mappings=pl.DataFrame(schema=dtypes_of(FACILITY_MAPPING_SCHEMA)),
        ratings=_ratings(reporting_date),
        model_permissions=_model_permissions(),
    )


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties() -> pl.DataFrame:
    """One UK bank per leg — a financial-sector entity, so F-IRB senior LGD 45%.

    The banks carry an internal grade only (``_ratings``) and no ECAI rating:
    ``institution_cqs`` is read only for MDB and non-QCCP counterparties
    (``engine/sa/cqs_lift.py``), so it is not set. Every loan's SA-equivalent is
    therefore the unrated-institution weight — 150% under Basel 3.1 (no SCRA
    grade is set, so the grade C fallback applies).

    The Basel 3.1 output floor does NOT bind on this book (measured 2026-12-01 at
    reporting date 2027-06-01, IRB permission): U-TREA 8,799,820.38 exceeds the
    floor 0.6 x S-TREA + OF-ADJ = 0.6 x 11,647,209.47 - 436,770.35 = 6,551,555.32
    by 2,248,265.06, and every loan's ``rwa_final`` equals its ``rwa_pre_floor``.
    S-TREA is no longer the gross 15,000,000 (1,000,000 at 150% per loan): since
    P1.474 (which absorbed P1.461) each loan's S-TREA leg recognises its netted
    deposit as SA funded CRM, the Comprehensive Method's E*, where the firm elects
    it (the default), so it is 11,647,209.47. Before P1.474 the floor sat
    236,590.74 below U-TREA (8,563,229.65). OF-ADJ is 12.5 x the 34,941.63 IRB
    expected-loss shortfall deducted from CET1. A change to OF-ADJ or to the legs
    can still flip the state: re-measure it before a Basel 3.1 registration relies
    on it either way.
    """
    rows: list[dict] = [
        {
            "counterparty_reference": leg.counterparty,
            "counterparty_name": f"Interbank netting bank ({leg.label})",
            "entity_type": "institution",
            "country_code": "GB",
            "default_status": False,
            "is_financial_sector_entity": True,
            "total_assets": 200_000_000_000.0,
            "apply_fi_scalar": False,
        }
        for leg in LEGS.values()
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA))


def _loans(reporting_date: date) -> pl.DataFrame:
    """Each leg's loan and its deposit (negative drawn), under the leg's agreement."""
    rows: list[dict] = []
    for leg in LEGS.values():
        deposit_maturity = reporting_date + timedelta(days=leg.deposit_days)
        rows.append(
            _loan_row(
                leg.deposit_ref,
                leg,
                -leg.deposit,
                deposit_maturity - timedelta(days=leg.deposit_original_days),
                deposit_maturity,
            )
        )
        rows.append(
            _loan_row(
                leg.loan_ref,
                leg,
                LOAN_DRAWN,
                reporting_date - timedelta(days=_LOAN_AGE_DAYS),
                reporting_date + timedelta(days=leg.loan_days),
            )
        )
    return pl.DataFrame(rows, schema_overrides=dtypes_of(LOAN_SCHEMA))


def _loan_row(reference: str, leg: Leg, drawn: float, value_date: date, maturity: date) -> dict:
    return {
        "loan_reference": reference,
        "counterparty_reference": leg.counterparty,
        "currency": "GBP",
        "value_date": value_date,
        "maturity_date": maturity,
        "drawn_amount": drawn,
        "interest": 0.0,
        "seniority": "senior",
        "netting_agreement_reference": leg.agreement_ref,
    }


def _ratings(reporting_date: date) -> pl.DataFrame:
    """One internal grade per obligor, all at the same PD (one C 08.02 grade row)."""
    rows: list[dict] = [
        {
            "rating_reference": f"IBN-RAT-{leg.label}",
            "counterparty_reference": leg.counterparty,
            "rating_type": "internal",
            "rating_agency": "internal",
            "rating_value": "BB",
            "pd": INTERNAL_PD,
            "rating_date": reporting_date - timedelta(days=90),
            "is_solicited": True,
            "model_id": MODEL_ID,
        }
        for leg in LEGS.values()
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(RATINGS_SCHEMA))


def _model_permissions() -> pl.DataFrame:
    return pl.DataFrame(
        [{"model_id": MODEL_ID, "exposure_class": "institution", "approach": "foundation_irb"}],
        schema=dtypes_of(MODEL_PERMISSIONS_SCHEMA),
    )
