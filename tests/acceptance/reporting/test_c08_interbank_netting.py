"""
C 08.01 / C 08.02 report F-IRB interbank netting as cash collateral at C_VAM.

Pipeline position:
    reporting_interbank_netting_portfolio (registered in ``RUNS``)
        -> PipelineOrchestrator -> COREPGenerator -> C 08.01 / C 08.02

Why this exists (LESSONS B5, third form). The 2026-09-05 escape — an F-IRB
institution loan fully offset by a same-day deposit inside three months reported
LGD 45% and full RWA, because the exposure residual was floored at 0.25 years
before the Art. 237(1) comparison — was fixed in
``engine/crm/haircuts.py::apply_maturity_mismatch`` and pinned on the ledger. But
every registered netting portfolio was SA-only, so no IRB run in ``RUNS`` carried
a netting agreement at all, and CRR C 08.01 column 0180 had never carried a
netted deposit. The supervisory register, the cell census and the goldens could
not see the IRB treatment. This module asserts three things:

1. REGISTRATION. Some IRB-permission run in ``RUNS`` holds the escape's shape: an
   F-IRB loan netted, after the maturity mismatch, against a deposit under the
   same agreement that matures inside three months of the reporting date and no
   earlier than the loan (t >= T, so no mismatch). A deposit inside three months
   against a LONGER loan is the correctly zeroed Art. 237(1) case, not the
   escape, and does not count. Parametrised over both regimes; the Basel 3.1 arm
   is a strict xfail, because the brief holds that registration back (see
   below). A second test pins which legs of the registered run the guard admits.
2. THE LEGS, on the ledger. Art. 237-239 read the same in CRR and PS1/26 for
   this book, so each leg's Art. 219(1)(b)(ii) adjusted deposit
   (``on_bs_netting_adjusted_value``) is the same figure in both regimes. It is
   C_VAM = min(C, exposure) x (t - 0.25) / (T - 0.25) (Art. 239(2)), and every
   deposit is below its loan, so C_VA is the deposit: the book never reaches the
   exposure cap, which the engine applies only after the factor (open item
   P1.482, OWNER: P1.482). Each test that compares the engine to the hand C_VAM
   first asserts that adequacy from the bundle (LESSONS C11). By leg:
   matched legs net in full whatever the tenor (Art. 237(1) needs the protection
   SHORTER); the seven-year deposit against a ten-year loan nets in full too,
   because Art. 239(2) caps T at five years and t at T, so t reaches T (the row
   past the clamp, LESSONS B5 fourth form); the 30-day deposit against a two-year
   loan nets nothing (under three months and shorter, Art. 237(1)); the
   four-month deposit with a 340-day original term against a two-year loan nets
   nothing (mismatch and an original term under one year, Art. 237(2)(a)); and
   the two partial legs are scaled by (t - 0.25) / (T - 0.25), T capped at five
   years (Art. 238(1), 239(2)). Each
   zeroed leg fails one gate alone, so the loss of either gate moves a cell.
   The LGD* carrier ``reporting_crm_lgd_financial`` is checked on CRR only: on
   Basel 3.1 it is OF 08.01 column 0180, whose netted deposit is open item P2.75.
3. THE CELLS, on the registered CRR run. CRR Annex II, C 08.01:
   - column 0020: "The effect resulting from Article 166(3) CRR (effect of on
     balance sheet netting of loans and deposits) shall be reported separately
     as Funded Credit Protection and shall therefore not reduce the Original
     Exposure."
   - column 0170: "OWN ESTIMATES OF LGDS ARE USED: OTHER FUNDED CREDIT
     PROTECTION" — the netting must not land there. The F-IRB sheet reports
     0.0 in column 0170 today; whether that zero or an empty cell belongs there
     is not this module's claim, so the tests accept either.
   - column 0180: "Credit linked notes and on-balance sheet netting ... shall be
     treated as cash collateral. Where own estimates of LGD are not used ... the
     adjusted value (Cvam) as set out in Article 223(2) CRR shall be reported."
   CRR C 08.01 has no column 0035. The netting reaches capital through LGD*
   (Art. 228(2)), not the exposure value, so column 0110 stays gross too.

Every deposit differs, so a column 0180 total moved by one leg's treatment names
the leg: the 30-day leg netted in full would add 600,000, and with only the
Art. 237(1) gate lost it reaches the scaling formula at t < 0.25 and subtracts
57,598.59; the four-month leg netted in full would add 900,000, or 40,424.70 with
only the Art. 237(2)(a) gate lost; a partial leg netted unscaled would add
509,312.60 or 505,493.71; and the past-cap leg read as a mismatch against the
UNCAPPED T, then scaled with the capped one, would add 105,299.18. (The two
single-gate figures and the past-cap one are measured: each mutation of
``apply_maturity_mismatch`` on a scratch copy moves column 0180 by exactly that.)

The Basel 3.1 REPORTING half is NOT asserted here: only its ledger adjusted
value (2 above) and its held registration (1). Its OF 08.01 column 0035 sums the
pre-mismatch allocation (-4,750,000 on this book, against 2,235,193.69 adjusted),
column 0180 carries the deposit as well, and column 0110 is not net of column
0035 — all open item P2.75, which also holds the owner decision on whether IRB
netting reduces the exposure value under PS1/26 Art. 219(4). Registering the
Basel 3.1 run also needs the referee-differential baseline re-banked with Arelle.
One Basel 3.1 fact that registration will rely on IS asserted: the output floor
does not bind on this book (U-TREA 8,799,820.38 against a floor of 8,563,229.65),
so no cell of that run will be floor-dependent until something moves it.

References:
- CRR Art. 166(3), 219, 223(2), 228(2), 237(1)-(2), 238(1), 239(2)
- PS1/26 Art. 219(1)-(4), 237-239 (the ledger figures; the Basel 3.1 reporting
  half, held)
- CRR Annex II, C 08.01 columns 0020, 0110, 0170, 0180
- docs/development/escape-log.md, 2026-09-05 (matched short-dated pair)
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache

import polars as pl
import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS, GateInput
from tests.fixtures import reporting_interbank_netting_portfolio as ibn

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import ERROR_MATURITY_MISMATCH
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator

#: The portfolio's name in ``RUNS``.
PORTFOLIO: str = "interbank-netting"

_REPORTING_DATE: dict[str, date] = {"crr": date(2025, 12, 31), "b31": date(2027, 6, 1)}

#: Three months, Art. 237(1): a deposit maturing inside this window is the
#: escape's shape. 0.25 years at the engine's 365.25-day year.
_THREE_MONTHS: timedelta = timedelta(days=91)

#: F-IRB senior unsecured LGD for a financial-sector obligor (CRR Art. 161(1)(a)).
_SENIOR_LGD: float = 0.45

#: Each loan's deposit after the maturity mismatch, by hand from the articles —
#: stated as literals rather than read back from the fixture's own helper, so the
#: fixture's arithmetic is checked rather than shared (LESSONS B3).
_EXPECTED_CVAM: dict[str, float] = {
    "matched_7d": 400_000.0,
    "matched_60d": 300_000.0,
    "matched_89d": 200_000.0,
    "matched_past": 100_000.0,
    "matched_6m": 500_000.0,
    # 2,557 d against 3,653 d: T = min(10y, 5y) = 5 and t = min(7y, T) = 5, so the
    # formula is (5 - 0.25) / (5 - 0.25) = 1 (Art. 239(2) caps t at T)
    "past_cap_7y_vs_10y": 250_000.0,
    # 30 d < 0.25y and shorter than the loan: Art. 237(1)
    "mismatch_30d_vs_2y": 0.0,
    # 120 d >= 0.25y but shorter than the loan, original term 340 d: Art. 237(2)(a)
    "mismatch_4m_vs_2y": 0.0,
    # 700,000 x (365/365.25 - 0.25) / (1,096/365.25 - 0.25)
    "partial_1y_vs_3y": 190_687.40,
    # 800,000 x (730/365.25 - 0.25) / (5 - 0.25): T capped at five years
    "partial_2y_vs_10y": 294_506.29,
}
_TOTAL_CVAM: float = 2_235_193.69
_GROSS: float = 10_000_000.0

_MONEY_TOLERANCE: float = 0.01


# ---------------------------------------------------------------------------
# 1. Registration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "regime",
    [
        "crr",
        pytest.param(
            "b31",
            marks=pytest.mark.xfail(
                strict=True,
                reason=(
                    "Basel 3.1 registration held by the netting-RUNS sign-off: its OF 08.01 col "
                    "0035 / 0180 / 0110 figures rest on open item P2.75 (OWNER: P2.75), "
                    "and a new Basel 3.1 run needs referee_differential_baseline.json "
                    "re-banked with Arelle. Strict, so registering it turns this red."
                ),
            ),
        ),
    ],
)
def test_runs_registers_an_firb_loan_netted_against_a_sub_three_month_deposit(
    regime: str,
) -> None:
    """Some IRB run in ``RUNS`` carries the 2026-09-05 escape's shape.

    The shape is the MATCHED short-dated pair: a deposit maturing inside three
    months of the reporting date and a loan under the same agreement maturing no
    later than it (t >= T). A sub-three-month deposit against a longer loan is
    the correctly zeroed Art. 237(1) mismatch, and admitting it would let this
    guard stay green on a ``RUNS`` that never reaches the escaped branch.

    Arrange: every IRB-permission run of the regime in ``RUNS``; the loans in its
             raw bundle that a deposit under the same agreement matches inside
             three months of the run's reporting date.
    Act:     run the pipeline on each run that has one.
    Assert:  at least one such F-IRB loan is netted after the maturity mismatch
             (``on_bs_netting_adjusted_value`` > 0).
    """
    # Arrange
    irb_runs = [
        run
        for run in RUNS
        if run.regime == regime and run.build_config().permission_mode == PermissionMode.IRB
    ]
    assert irb_runs, f"{regime}: RUNS holds no IRB-permission run at all"
    candidates = [run for run in irb_runs if _matched_short_dated_loans(run)]

    # Act
    netted = [
        f"{run.portfolio}/{reference}"
        for run in candidates
        for reference in _escape_shaped_netted_loans(run)
    ]

    # Assert
    assert netted, (
        f"{regime}: no IRB run in RUNS nets an F-IRB loan against a deposit that matches "
        f"it inside three months (IRB runs: {sorted(run.portfolio for run in irb_runs)}; "
        f"with a matched short-dated pair: {sorted(run.portfolio for run in candidates)})."
        " The Art. 237(1) matched-pair treatment is invisible to the register, the census "
        "and the goldens (LESSONS B5)."
    )


def test_the_registration_guard_admits_only_the_matched_short_dated_legs() -> None:
    """The guard above admits the four matched short legs, not the zeroed mismatch.

    ``mismatch_30d_vs_2y`` holds a 30-day deposit (inside the three-month
    horizon) against a two-year loan; its pre-mismatch allocation is the whole
    deposit and its adjusted value is 0. A guard keyed on the deposit's date and
    the allocation alone admits it, and would stay green on a ``RUNS`` whose only
    sub-three-month deposit is that correctly zeroed leg — not the escape's
    matched pair. ``matched_6m`` is matched but outside the horizon.

    Arrange: the registered ``crr/interbank-netting`` run.
    Act:     apply the registration test's selection to it.
    Assert:  exactly the 7-day, 60-day, 89-day and past-dated matched loans.
    """
    # Arrange
    run = _registered_crr_run()

    # Act
    admitted = set(_escape_shaped_netted_loans(run))

    # Assert
    assert admitted == {
        "IBN-LN-matched_7d",
        "IBN-LN-matched_60d",
        "IBN-LN-matched_89d",
        "IBN-LN-matched_past",
    }, sorted(admitted)


# ---------------------------------------------------------------------------
# 2. The legs, on the ledger, both regimes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_every_leg_nets_its_deposit_at_the_mismatch_adjusted_value(regime: str) -> None:
    """Full on the matched legs, zero on the two ineligible legs, scaled on the partials.

    The carrier is ``on_bs_netting_adjusted_value``: the Art. 219(1)(b)(ii) total
    of deposits "adjusted for any currency and maturity mismatches", the same
    figure under CRR and PS1/26 Art. 237-239.

    Arrange: the interbank netting portfolio, IRB permission, at the regime's
             reporting date.
    Act:     run the pipeline.
    Assert:  every loan is F-IRB with the whole deposit allocated, and its
             adjusted deposit is the hand C_VAM.
    """
    # Arrange
    _assert_no_leg_reaches_the_cva_cap(regime)

    # Act
    ledger = _ledger(regime).results.collect()

    # Assert
    for label, leg in ibn.LEGS.items():
        row = ledger.filter(pl.col("exposure_reference") == leg.loan_ref)
        assert row.height == 1, f"{regime} {label}: {row.height} ledger rows for the loan"
        assert row["approach_applied"][0] == "foundation_irb", f"{regime} {label}"
        assert row["exposure_class"][0] == "institution", f"{regime} {label}"
        assert row["on_bs_netting_amount"][0] == pytest.approx(leg.deposit), f"{regime} {label}"
        assert row["on_bs_netting_adjusted_value"][0] == pytest.approx(
            _EXPECTED_CVAM[label], abs=_MONEY_TOLERANCE
        ), f"{regime} {label}"


def test_crr_every_leg_carries_its_cvam_as_lgd_star_financial_collateral() -> None:
    """CRR: each loan's LGD* financial-collateral carrier is its deposit's C_VAM.

    ``reporting_crm_lgd_financial`` is reporting-only: it is C 08.01 column 0180,
    where CRR Annex II has on-balance-sheet netting "treated as cash collateral"
    at Cvam. CRR only — on Basel 3.1 the same carrier is OF 08.01 column 0180,
    and whether the netted deposit belongs there (or only in column 0035) is open
    item P2.75, so this module does not pin it (OWNER: P2.75).

    Arrange: the interbank netting portfolio under CRR, IRB permission.
    Act:     run the pipeline.
    Assert:  every loan's ``reporting_crm_lgd_financial`` is the hand C_VAM.
    """
    # Arrange
    _assert_no_leg_reaches_the_cva_cap("crr")

    # Act
    ledger = _ledger("crr").results.collect()

    # Assert
    for label, leg in ibn.LEGS.items():
        row = ledger.filter(pl.col("exposure_reference") == leg.loan_ref)
        assert row.height == 1, f"crr {label}: {row.height} ledger rows for the loan"
        assert row["reporting_crm_lgd_financial"][0] == pytest.approx(
            _EXPECTED_CVAM[label], abs=_MONEY_TOLERANCE
        ), f"crr {label}"


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_the_partial_legs_are_neither_the_mismatch_nor_the_matched_treatment(
    regime: str,
) -> None:
    """LESSONS C11: each partial leg's C_VAM lies strictly inside (0, deposit).

    A deposit opened thirty days before it matures fails Art. 237(2)(a) on any
    mismatch and nets nothing — indistinguishable from the mismatch leg. This
    guards the fixture's one-year-plus original terms.

    Arrange: the interbank netting portfolio under the regime.
    Act:     run the pipeline.
    Assert:  0 < adjusted < allocation on both partial legs; the rolled-up
             Art. 237 maturity-mismatch warning (CRM002, one per run whatever the
             row count) is raised once — the two zeroed legs are not silent.
    """
    # Arrange + Act
    result = _ledger(regime)
    ledger = result.results.collect()

    # Assert
    for label in ibn.PARTIAL:
        leg = ibn.LEGS[label]
        row = ledger.filter(pl.col("exposure_reference") == leg.loan_ref)
        adjusted = row["on_bs_netting_adjusted_value"][0]
        assert 0.0 < adjusted < leg.deposit, f"{regime} {label}: adjusted {adjusted:,.2f}"
    assert [e.code for e in result.errors].count(ERROR_MATURITY_MISMATCH) == 1, [
        (e.code, e.message) for e in result.errors
    ]


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_each_ineligible_leg_fails_exactly_one_art_237_gate(regime: str) -> None:
    """LESSONS C11: each zeroed leg's zero has one cause, read from its own dates.

    A leg failing both Art. 237(1) and Art. 237(2)(a) keeps its zero when either
    gate is deleted from the engine, so no cell could see the loss. Derived from
    the bundle's date columns, not from the fixture's docstring or its helper.

    Arrange: the raw bundle at the regime's reporting date.
    Act:     read each ineligible leg's deposit and loan dates.
    Assert:  the 30-day leg is under three months with an original term of a year
             or more; the four-month leg is three months or more with an original
             term under a year; both are shorter than their loan.
    """
    # Arrange
    reporting_date = _REPORTING_DATE[regime]
    loans = ibn.build_interbank_netting_bundle(reporting_date).loans
    assert loans is not None
    dates = loans.collect()

    def _dates(reference: str) -> tuple[date, date]:
        row = dates.filter(pl.col("loan_reference") == reference)
        assert row.height == 1, reference
        return row["value_date"][0], row["maturity_date"][0]

    # Act
    causes: dict[str, tuple[bool, bool]] = {}
    for label in ibn.INELIGIBLE:
        leg = ibn.LEGS[label]
        opened, deposit_maturity = _dates(leg.deposit_ref)
        _, loan_maturity = _dates(leg.loan_ref)
        assert deposit_maturity < loan_maturity, f"{label}: no mismatch, so no gate applies"
        under_three_months = (deposit_maturity - reporting_date).days / 365.25 < 0.25
        original_under_a_year = (deposit_maturity - opened).days / 365 < 1.0
        causes[label] = (under_three_months, original_under_a_year)

    # Assert
    assert causes == {
        "mismatch_30d_vs_2y": (True, False),
        "mismatch_4m_vs_2y": (False, True),
    }, causes


@pytest.mark.parametrize("regime", ["crr", "b31"])
def test_the_past_cap_leg_is_a_mismatch_whose_deposit_runs_past_the_five_year_cap(
    regime: str,
) -> None:
    """LESSONS B5 fourth form / C11: the past-cap leg really is past the clamp.

    Art. 239(2) caps T at five years and t at T. The leg proves that only if the
    deposit is SHORTER than the loan (a mismatch on the raw residuals), runs
    past five years, and clears every Art. 237 gate, so that a comparison made
    against the uncapped T would reach the scaling formula with t > T. Derived
    from the bundle's date columns, not from the fixture's docstring or helper.

    Arrange: the raw bundle at the regime's reporting date.
    Act:     read the past-cap leg's deposit and loan dates.
    Assert:  5y < t < T raw, original term of a year or more.
    """
    # Arrange
    reporting_date = _REPORTING_DATE[regime]
    loans = ibn.build_interbank_netting_bundle(reporting_date).loans
    assert loans is not None
    dates = loans.collect()
    leg = ibn.LEGS[ibn.PAST_CAP[0]]

    # Act
    deposit = dates.filter(pl.col("loan_reference") == leg.deposit_ref)
    loan = dates.filter(pl.col("loan_reference") == leg.loan_ref)
    t = (deposit["maturity_date"][0] - reporting_date).days / 365.25
    big_t = (loan["maturity_date"][0] - reporting_date).days / 365.25
    original = (deposit["maturity_date"][0] - deposit["value_date"][0]).days / 365

    # Assert
    assert 5.0 < t < big_t, f"t {t:.4f}, T {big_t:.4f}: not a mismatch past the cap"
    assert original >= 1.0, f"original term {original:.4f}y: Art. 237(2)(a) would zero it"


def test_b31_output_floor_does_not_bind_on_this_book() -> None:
    """Basel 3.1: U-TREA stays above the floor, so every loan keeps its own RWA.

    The fixture states this, and the held Basel 3.1 registration will lean on it:
    whether the book binds decides which of its cells are floor-dependent (P1.461,
    P3.8) and whether it joins the binding set the floor-state census banks
    (P5.64). Measured 2026-12-01: U-TREA 8,799,820.38 against 0.6 x S-TREA +
    OF-ADJ = 0.6 x 11,647,209.47 - 436,770.35 = 6,551,555.32. S-TREA itself is not
    asserted here: since P1.474 (which absorbed P1.461) each loan's S-TREA leg nets
    its deposit through the Comprehensive Method's E* where the firm elects SA
    funded CRM (the default), so it is below the gross 15,000,000 it was before
    (threshold then 8,563,229.65, 236,590.74 under U-TREA). A change that flips
    the state fails here.

    Arrange: the interbank netting portfolio under Basel 3.1, IRB permission.
    Act:     run the pipeline.
    Assert:  the floor is not binding, U-TREA exceeds the floor threshold, and
             every loan's ``rwa_final`` equals its ``rwa_pre_floor``.
    """
    # Arrange + Act
    result = _ledger("b31")
    summary = result.output_floor_summary
    loans = (
        result.results.filter(pl.col("exposure_reference").str.starts_with("IBN-LN-"))
        .select("exposure_reference", "rwa_pre_floor", "rwa_final")
        .collect()
    )

    # Assert
    assert summary is not None, "Basel 3.1 run carries no output-floor summary"
    assert summary.portfolio_floor_binding is False, summary
    assert summary.u_trea == pytest.approx(8_799_820.38, abs=_MONEY_TOLERANCE)
    assert summary.u_trea > summary.floor_threshold, summary
    assert loans.height == len(ibn.LEGS), loans
    for row in loans.iter_rows(named=True):
        assert row["rwa_final"] == pytest.approx(row["rwa_pre_floor"]), row


def test_the_fixture_constants_agree_with_the_hand_calculation() -> None:
    """The fixture's own totals are the article hand calculation, to the penny."""
    # Arrange / Act
    adjusted = {label: ibn.NETTING_ADJUSTED[leg.loan_ref] for label, leg in ibn.LEGS.items()}

    # Assert
    assert adjusted == pytest.approx(_EXPECTED_CVAM, abs=_MONEY_TOLERANCE)
    assert pytest.approx(_TOTAL_CVAM, abs=_MONEY_TOLERANCE) == ibn.TOTAL_NETTING_ADJUSTED
    assert ibn.GROSS == _GROSS


# ---------------------------------------------------------------------------
# 3. The cells, on the registered CRR run
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("row_ref", ["0010", "0020", "0070"])
def test_crr_c08_01_reports_the_netted_deposits_as_cash_collateral_at_cvam(
    row_ref: str,
) -> None:
    """C 08.01 institutions sheet: 0020 gross, 0180 = sum of C_VAM, no amount in 0170.

    Every leg is a drawn on-balance-sheet loan assigned to an obligor grade, so
    the three rows hold the same ten loans (CRR Annex II, C 08.01 rows).

    Arrange: the registered ``crr/interbank-netting`` run.
    Act:     generate C 08.01.
    Assert:  rows 0010 ("TOTAL EXPOSURES"), 0020 ("On balance sheet items
             subject to credit risk") and 0070 ("EXPOSURES ASSIGNED TO OBLIGOR
             GRADES OR POOLS: TOTAL") report column 0020 = 10,000,000, column
             0180 = 2,235,193.69, no amount in column 0170 (0.0 or empty), no
             column 0035, and columns 0090 / 0110 gross.
    """
    # Arrange
    _assert_no_leg_reaches_the_cva_cap("crr")

    # Act
    sheet = _crr_sheets("c08_01")["institution"]

    # Assert
    assert "0035" not in sheet.columns, "CRR C 08.01 has no column 0035"
    assert _cell(sheet, row_ref, "0020") == pytest.approx(_GROSS)
    assert _cell(sheet, row_ref, "0180") == pytest.approx(_TOTAL_CVAM, abs=_MONEY_TOLERANCE)
    assert not _cell(sheet, row_ref, "0170"), "netting is not other funded credit protection"
    assert _cell(sheet, row_ref, "0090") == pytest.approx(_GROSS)
    assert _cell(sheet, row_ref, "0110") == pytest.approx(_GROSS)


def test_crr_c08_01_lgd_reflects_the_netting_through_lgd_star() -> None:
    """Column 0230: the exposure-weighted LGD* is 45% on the un-netted remainder.

    With every leg's exposure value at 1,000,000 and LGD* = 45% x (E - C_VAM) / E
    (CRR Art. 228(2), cash at 0% haircut), the sheet's exposure-weighted LGD is
    45% x (10,000,000 - 2,235,193.69) / 10,000,000.

    Arrange: the registered ``crr/interbank-netting`` run.
    Act:     generate C 08.01.
    Assert:  row 0010 column 0230 is that figure.
    """
    # Arrange
    _assert_no_leg_reaches_the_cva_cap("crr")

    # Act
    sheet = _crr_sheets("c08_01")["institution"]

    # Assert
    expected = _SENIOR_LGD * (_GROSS - _TOTAL_CVAM) / _GROSS
    assert _cell(sheet, "0010", "0230") == pytest.approx(expected, abs=1e-6)


def test_crr_c08_02_grade_row_reports_the_same_cash_collateral() -> None:
    """C 08.02: the one obligor grade carries the same 0020 / 0180 / 0170.

    Arrange: the registered ``crr/interbank-netting`` run (one PD, one grade).
    Act:     generate C 08.02.
    Assert:  one grade row; 0020 = 10,000,000, 0180 = 2,235,193.69, no amount in
             0170 (0.0 or empty).
    """
    # Arrange
    _assert_no_leg_reaches_the_cva_cap("crr")

    # Act
    sheet = _crr_sheets("c08_02")["institution"]

    # Assert
    assert sheet.height == 1, sheet
    row = sheet.row(0, named=True)
    assert row["0020"] == pytest.approx(_GROSS)
    assert row["0180"] == pytest.approx(_TOTAL_CVAM, abs=_MONEY_TOLERANCE)
    assert not row.get("0170"), "netting is not other funded credit protection"


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _matched_short_dated_loans(run: GateInput) -> list[str]:
    """Loans a deposit under the same agreement matches inside three months.

    The deposit (a negative-drawn loan) matures inside three months of the run's
    reporting date, and the loan matures no later than it — t >= T, so Art.
    237(1) finds no mismatch and the deposit must net in full.
    """
    loans = run.build_bundle().loans
    if loans is None:
        return []
    horizon = run.build_config().reporting_date + _THREE_MONTHS
    deposits = loans.filter(
        (pl.col("drawn_amount") < 0.0)
        & pl.col("netting_agreement_reference").is_not_null()
        & (pl.col("maturity_date") < horizon)
    ).select("netting_agreement_reference", pl.col("maturity_date").alias("_deposit_maturity"))
    return (
        loans.filter(pl.col("drawn_amount") > 0.0)
        .join(deposits, on="netting_agreement_reference")
        .filter(pl.col("maturity_date") <= pl.col("_deposit_maturity"))
        .select(pl.col("loan_reference").unique())
        .collect()
        .to_series()
        .to_list()
    )


def _escape_shaped_netted_loans(run: GateInput) -> list[str]:
    """The run's matched short-dated F-IRB loans that net after the mismatch."""
    loans = _matched_short_dated_loans(run)
    if not loans:
        return []
    ledger = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    return (
        ledger.results.filter(
            (pl.col("approach_applied") == "foundation_irb")
            & pl.col("exposure_reference").is_in(loans)
            & (pl.col("on_bs_netting_amount") > 0.0)
            & (pl.col("on_bs_netting_adjusted_value") > 0.0)
        )
        .select("exposure_reference")
        .collect()
        .to_series()
        .to_list()
    )


def _assert_no_leg_reaches_the_cva_cap(regime: str) -> None:
    """LESSONS C11: every deposit is below its loan, so C_VA is the deposit.

    Art. 239(2) caps C_VA at the amount of the exposure before the maturity
    factor; the engine caps only after it (open item P1.482). The hand C_VAM in
    ``_EXPECTED_CVAM`` is the capped figure only while no deposit reaches its
    loan, so this is read from the bundle's own drawn amounts, not the fixture's
    constants.
    """
    loans = ibn.build_interbank_netting_bundle(_REPORTING_DATE[regime]).loans
    assert loans is not None
    drawn = dict(loans.select("loan_reference", "drawn_amount").collect().iter_rows())
    reached = {
        label: (-drawn[leg.deposit_ref], drawn[leg.loan_ref])
        for label, leg in ibn.LEGS.items()
        if -drawn[leg.deposit_ref] >= drawn[leg.loan_ref]
    }
    assert not reached, (
        f"{regime}: deposit >= loan on {reached} - Art. 239(2) caps C_VA at the exposure "
        "there and the engine does not (OWNER: P1.482), so the engine's figure is no "
        "longer the rule's and a hand C_VAM matched to it would pin the defect"
    )


def _config(regime: str) -> CalculationConfig:
    """IRB permission at the regime's reporting date, as ``_irb_config`` builds it."""
    if regime == "crr":
        return CalculationConfig.crr(
            reporting_date=_REPORTING_DATE[regime], permission_mode=PermissionMode.IRB
        )
    return CalculationConfig.basel_3_1(
        reporting_date=_REPORTING_DATE[regime],
        permission_mode=PermissionMode.IRB,
        enforce_retail_granularity=False,
    )


@cache
def _ledger(regime: str) -> AggregatedResultBundle:
    bundle = ibn.build_interbank_netting_bundle(_REPORTING_DATE[regime])
    return PipelineOrchestrator().run_with_data(bundle, _config(regime))


@cache
def _registered_crr_run() -> GateInput:
    runs = [run for run in RUNS if run.regime == "crr" and run.portfolio == PORTFOLIO]
    assert len(runs) == 1, f"crr/{PORTFOLIO} is registered {len(runs)} times in RUNS"
    return runs[0]


@cache
def _crr_sheets(template: str) -> dict[str, pl.DataFrame]:
    run = _registered_crr_run()
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework=run.framework, output_floor_summary=result.output_floor_summary
    )
    sheets = getattr(corep, template)
    assert sheets and "institution" in sheets, f"crr/{PORTFOLIO}: no {template} institution sheet"
    return sheets


def _cell(sheet: pl.DataFrame, row_ref: str, col: str) -> float | None:
    row = sheet.filter(pl.col("row_ref") == row_ref)
    assert row.height == 1, f"row {row_ref}: {row.height} rows"
    return row[col][0] if col in sheet.columns else None
