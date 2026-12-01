"""
P1.462: the Simple Method's maturity gate, and on-balance-sheet netting under it.

Two defects on the Art. 222 Financial Collateral Simple Method path, each with
its own direction. Every test runs the real pipeline (``PipelineOrchestrator``)
on a tiny in-memory bundle, because both defects lived in what the CRM stage is
HANDED rather than in what it computes (LESSONS C9 / C11(c)).

(B) Both regimes: the Art. 239(1) gate was dead in production.
    CRR Art. 239(1): "For transactions subject to funded credit protection under
    the Financial Collateral Simple Method, where there is a mismatch between the
    maturity of the exposure and the maturity of the protection, the collateral
    does not qualify as eligible funded credit protection." PS1/26 Art. 239(1):
    "For transactions subject to funded credit protection where there is a
    mismatch between the maturity of the exposure and the maturity of the credit
    protection, an institution using the Financial Collateral Simple Method shall
    not use the collateral as eligible funded credit protection." CRR / PS1/26
    Art. 237(1): "a maturity mismatch occurs when the residual maturity of the
    credit protection is less than that of the protected exposure."

    The gate compared the collateral with an EXPOSURE ``residual_maturity_years``
    that no frame reaching the CRM stage carries (it first appears on the SA
    branch edge, after CRM), so it never fired. It now derives the loan's
    residual from ``maturity_date`` and the pledge's from ``residual_maturity_years``
    or, failing that, its ``maturity_date`` (the verifier's date-only leg: fixing
    the exposure side alone still recognised a pledge stated by date). RWA rises
    where the rejected item is weighted below the obligor, and FALLS, in both
    regimes, where it is weighted above it: Art. 222(3) sets no ceiling, so such
    an item raised its covered part, or dragged the whole leg into the Art. 193
    decline. Equal maturities are no mismatch ("less than"; a 1e-9-year
    tolerance absorbs the one-ulp float dust Polars' division can leave between
    two frames). The gate is not confined to SA rows: it also reaches an IRB
    row's SA-equivalent, so under Basel 3.1 the output-floor S-TREA - and with
    it the floor threshold - moves the same ways for an ordinary pledge (not for
    a netted deposit, see (A)). The IRB row's own RWEA does not.

    The loan's residual is regime-specific (pack Feature
    ``fcsm_maturity_gate_caps_underlying_maturity``), and the ``test_policy_*``
    tests pin each reading in both regimes so they are easy to find:
    - CRR caps it at five years. CRR Art. 238(1): "Subject to a maximum of five
      years, the effective maturity of the underlying shall be the longest
      possible remaining time before the obligor is scheduled to fulfil its
      obligations" - unscoped, so it reaches the Simple-Method gate. A loan with
      NO maturity date has an unbounded longest remaining time, taken at the cap.
      Both are the text.
    - Basel 3.1 does not cap it. PS1/26 Art. 238(1) binds only "An institution
      using any of the methods set out in paragraph 1A", and 238(1A) (like 237
      A1) leaves the Simple Method out - also the text. A loan with NO maturity
      date is taken as outliving every dated pledge (+infinity), which through
      the pool MAX also disqualifies a dated pool pledge for every member of a
      pool holding one. That is an OWNER-POLICY reading (plan_note), not the
      text, and it is not "conservative": it raises RWA where the rejected
      pledge is weighted below the obligor and LOWERS it where the pledge is
      weighted above (675 -> 400 below).

(A) Basel 3.1 only: netting is not Simple-Method collateral.
    PS1/26 Art. 222(3A): "For the purposes of paragraph 3, the institution
    shall: (a) for an on-balance sheet exposure: (i) where Article 219 applies,
    use the exposure value calculated in accordance with that Article".
    Appendix 1 Part Two asks "Is the funded credit protection on-balance sheet
    netting?" FIRST, and on YES: "Institution shall determine the exposure value
    in accordance with Article 219" - before the Simple Method question. Art.
    219(1)(b)(ii) nets the deposit "adjusted for any currency and maturity
    mismatches", Art. 219(2) applies "the appropriate volatility adjustment
    specified in Table 4 ... a 10 business day liquidation period", and Art.
    219(3) reflects a maturity mismatch "in accordance with paragraph 2 of Article
    239". So under a Simple Method election a netted deposit REDUCES the exposure
    value (scaled, haircut) instead of being 0%-weighted cash. CRR Art. 219 makes
    it "cash collateral", so CRR keeps the Simple-Method treatment: pack Feature
    ``on_bs_netting_sets_exposure_value_under_fcsm`` (B31 on, CRR off). The
    reroute is confined to SA rows: an IRB row's output-floor S-TREA keeps the
    netted deposit in the Simple-Method pool (see P2.27), outside the Art. 239(1)
    gate - Art. 219(3) gives netting the Art. 239(2) scaling, never the binary
    gate - so IRB S-TREA does not rise for it.

Hand calculations (one unrated large GB corporate, SA RW 100%; loan 6,000; a
netted deposit 4,000 under the same agreement; harness reporting dates CRR
2026-06-30, B31 2027-06-30; residuals days / 365.25):
    2y GBP deposit, 6y loan:
        CRR  t 2.0014 < T 6.0 -> Art. 239(1) ineligible -> RWA 6,000 (HEAD 2,000).
        B31  CVAM = 4,000 x (2.0014 - 0.25) / (5 - 0.25) = 1,474.84;
             EAD = 6,000 - 1,474.84 = 4,525.16 = RWA (HEAD 2,000); the
             Comprehensive run on the same bundle gives the same figure.
    8y EUR deposit (at par), 6y loan:
        B31  4,000 x (1 - 8%) = 3,680 nets; EAD = RWA 2,320 (HEAD 2,800: the
             Simple Method's 20% floor on 4,000 of cross-currency cash). This
             leg REDUCES RWA - owner sign-off received for P1.462.
        CRR  not netted at all (Art. 219 "denominated in the same currency"):
             6,000, unchanged.
    8y GBP deposit (outlives the loan): RWA 2,000 in both regimes, unchanged
        (CRR as 0% Simple-Method cash, B31 as a 4,000 Art. 219 reduction).
    8y GBP deposit plus a CQS 2 corporate bond (7y, 50%) of 4,000:
        B31  EV 6,000 - 4,000 = 2,000, all covered by the bond: RWA 1,000 (HEAD
             1,500: 8,000 of collateral blended at 25% over the gross 6,000).
             The second leg that REDUCES RWA - owner sign-off received.
        CRR  both items Simple-Method collateral, pro rata: 1,500, unchanged.
        With a 1,000 bond (no over-collateralisation): B31 1,500, unchanged.
    8y GBP deposit plus main-index equity (Basel 3.1 160% in 2027, CRR 100%):
        B31  deposit 2,000 + equity 2,000: EV 4,000, the equity alone outweighs
             the 100% obligor and is declined (Art. 193(2A)): RWA 4,000 (HEAD
             5,200, the deposit's 0% kept the blend at 80%). Deposit 4,000 +
             equity 2,000: 2,000 (HEAD 3,200). Deposit 500 + equity 3,000: the
             HEAD blend (137%) was declined with the deposit in it, 6,000; now
             EV 5,500 at 100% = 5,500. The third limb that REDUCES RWA.
        CRR  equity 100% equals the obligor, the blend stands: 4,000 / 5,500,
             unchanged.
    On-demand deposit (no maturity date), 6y loan: t = 0 < T -> RWA 6,000 in
        both regimes (HEAD 2,000).
    8y GBP deposit plus a 3,000 guarantee from a 100% corporate:
        B31  EV 2,000 at 100% -> RWA 2,000, as Comprehensive (HEAD 0: the 4,000
             of Simple-Method cash was copied onto both guarantee legs).
    F-IRB loan (1% PD), B31 output floor: the netting reroute stays off IRB
        rows (P2.27) and the Art. 239(1) gate does not reach their netted
        deposit (PS1/26 Art. 219(3) scales it under Art. 239(2) instead), so the
        IRB row's sa_rwa and S-TREA stay 2,000 - as at HEAD - for an 8y or a 2y
        deposit against a 6y loan, and for an on-demand, 8y or 3y deposit
        against an undated loan (Art. 219 would give 4,525.16 and 3,683.63 on the
        two shorter deposits: the P2.27 gap, not widened).
Non-netting gate (loan 6,000 maturing in 5y; CQS 1 sovereign GBP bond, market
value 4,000, Art. 222(6)(b) 20% discount -> 3,200 at 0%):
    bond matures in 3y (by date, or by residual): ineligible -> RWA 6,000
        (HEAD 2,800); bond matures in 7y: recognised -> RWA 2,800, unchanged.
    The 3y bond on an F-IRB loan, B31: sa_rwa and S-TREA 6,000 (HEAD 2,800);
        the IRB row's own RWEA, 4,112.82, does not move.
    Bond and loan maturing the same day (6y), alone or beside 1,000 of cash:
        recognised, RWA 2,800 / 1,800 in both regimes.
Rejected pledge weighted ABOVE the obligor (loan 6,000 maturing in 5y to a CQS 1
corporate, SA RW 20%; GBP cash at 0% maturing in 7y; a CQS 3 corporate bond,
CRR 100% / Basel 3.1 75%, maturing in 3y), both regimes:
    cash 1,000 + bond 3,000: HEAD blend 75% / 56.25% > 20%, whole leg declined,
        1,200; the bond rejected, 5,000 x 20% = 1,000.
    cash 4,000 + bond 500: HEAD 500 x 100% / 75% + 1,500 x 20% = 800 / 675; the
        bond rejected, 2,000 x 20% = 400.
    On an F-IRB loan, B31: sa_rwa and S-TREA 1,200 -> 1,000 and 675 -> 400.
The five-year cap and the undated loan (``test_policy_*``):
    loan 8y, CQS 1 sovereign bond 4,000 (100% obligor): bond 6y -> CRR T = 5 <= 6,
        recognised, 2,800; B31 T = 8 > 6, rejected, 6,000 (HEAD 2,800). Bond 4y ->
        CRR 4 < 5, rejected, 6,000 (HEAD 2,800).
    loan 8y to the CQS 1 (20%) corporate, cash 4,000 (9y) + CQS 3 bond 500 (6y):
        CRR recognised, 800 (= HEAD, and = the 9y-bond control); B31 rejected,
        2,000 x 20% = 400 (HEAD 675) - the text lowers B31 RWA here.
    undated loan, sovereign bond: CRR T = 5; bond 7y recognised, 2,800; bond 3y
        rejected, 6,000. B31 T = +inf; bond 7y rejected, 6,000 (HEAD 2,800).
    undated loan to the CQS 1 corporate, undated cash 4,000 + CQS 3 bond 500
        (6y): CRR recognised, 800 (= HEAD); B31 rejected by POLICY, 400 (HEAD
        675) - the B31 undated-loan policy LOWERS RWA here.
    counterparty-level 7y sovereign bond, loans 6,000 (5y) + 2,000 undated: CRR
        pool T = 5, recognised pro rata (2,400 / 800), 3,600 + 1,200 = 4,800 (=
        HEAD); B31 pool T = +inf, rejected for both, 8,000.

References:
- CRR Art. 219, 222, 237(1), 238(1), 239(1)
- PS1/26 Art. 219(1)-(3), 222(3A), 237 A1, 238(1)/(1A), 239(1)-(2), Appendix 1 Part Two
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest
from tests.unit.crm import _pipeline_harness as harness

from rwa_calc.contracts.bundles import AggregatedResultBundle
from rwa_calc.domain.enums import CRMCollateralMethod

_REGIMES = ("crr", "b31")
_SIMPLE = CRMCollateralMethod.SIMPLE
_COMPREHENSIVE = CRMCollateralMethod.COMPREHENSIVE

_LOAN = 6_000.0
_DEPOSIT = 4_000.0
#: The CQS 1 sovereign bond after the Art. 222(6)(b) 20% market-value discount.
_DISCOUNTED_BOND = 3_200.0

#: A second large unrated GB corporate (SA RW 100%): a guarantor that brings no benefit.
_GUARANTOR = "GUAR"

_EUR_AT_PAR = pl.DataFrame([{"currency_from": "EUR", "currency_to": "GBP", "rate": 1.0}])


def _years_on(regime: str, years: int) -> date:
    """The regime's reporting date moved forward by whole calendar years."""
    reporting = harness.REPORTING_DATES[regime]
    return reporting.replace(year=reporting.year + years)


def _years_on_or_none(regime: str, years: int | None) -> date | None:
    """``_years_on``, or no date at all when ``years`` is None."""
    return None if years is None else _years_on(regime, years)


def _netted(
    regime: str,
    *,
    method: CRMCollateralMethod = _SIMPLE,
    deposit_maturity: date | None,
    deposit_currency: str = "GBP",
    deposit: float = _DEPOSIT,
    loan_years: int | None = 6,
    firb: bool = False,
    collateral: pl.DataFrame | None = None,
) -> dict[str, Any]:
    """The loan's result row: 6,000 loan netted against a deposit (4,000 unless given).

    ``loan_years=None`` gives the loan no maturity date; ``collateral`` adds
    ordinary pledges beside the netted deposit.
    """
    bundle = _netted_bundle(
        regime,
        method=method,
        deposit_maturity=deposit_maturity,
        deposit_currency=deposit_currency,
        deposit=deposit,
        loan_years=loan_years,
        firb=firb,
        collateral=collateral,
    )
    return harness.row(bundle.results.collect(), "LN")


def _netted_bundle(
    regime: str,
    *,
    method: CRMCollateralMethod = _SIMPLE,
    deposit_maturity: date | None,
    deposit_currency: str = "GBP",
    deposit: float = _DEPOSIT,
    loan_years: int | None = 6,
    firb: bool = False,
    collateral: pl.DataFrame | None = None,
    guarantees: pl.DataFrame | None = None,
) -> AggregatedResultBundle:
    """The whole result of ``_netted``'s bundle; ``guarantees`` adds guarantees on LN."""
    loan_maturity = _years_on(regime, loan_years) if loan_years is not None else None
    frames: dict[str, Any] = {} if collateral is None else {"collateral": collateral}
    counterparty_refs: tuple[str, ...] = ("CP1",)
    if guarantees is not None:
        frames["guarantees"] = guarantees
        counterparty_refs = ("CP1", _GUARANTOR)
    return harness.run_bundle(
        regime,
        firb=firb,
        collateral_method=method,
        counterparty_refs=counterparty_refs,
        **frames,
        loans=harness.loans(
            [
                {
                    "loan_reference": "LN",
                    "counterparty_reference": "CP1",
                    "drawn_amount": _LOAN,
                    "maturity_date": loan_maturity,
                    "netting_agreement_reference": "AGR",
                },
                {
                    "loan_reference": "DEP",
                    "counterparty_reference": "CP1",
                    "drawn_amount": -deposit,
                    "maturity_date": deposit_maturity,
                    "currency": deposit_currency,
                    "netting_agreement_reference": "AGR",
                },
            ]
        ),
        fx_rates=_EUR_AT_PAR,
    )


def _corporate_bond(regime: str, market_value: float) -> pl.DataFrame:
    """A CQS 2 corporate GBP bond pledged to LN, maturing in 7y (after the 6y loan)."""
    return pl.DataFrame(
        [
            {
                "collateral_reference": "CB",
                "collateral_type": "corporate_bond",
                "issuer_type": "corporate",
                "issuer_cqs": 2,
                "market_value": market_value,
                "currency": "GBP",
                "maturity_date": _years_on(regime, 7),
                "liquidation_period_days": 10,
                "beneficiary_type": "loan",
                "beneficiary_reference": "LN",
                "is_eligible_financial_collateral": True,
            }
        ]
    )


def _main_index_equity(market_value: float) -> pl.DataFrame:
    """Main-index listed equity pledged to LN; it states no maturity, so no gate reaches it."""
    return pl.DataFrame(
        [
            {
                "collateral_reference": "EQ",
                "collateral_type": "equity",
                "is_main_index": True,
                "is_listed": True,
                "market_value": market_value,
                "currency": "GBP",
                "maturity_date": None,
                "liquidation_period_days": 10,
                "beneficiary_type": "loan",
                "beneficiary_reference": "LN",
                "is_eligible_financial_collateral": True,
            }
        ],
        schema_overrides={"maturity_date": pl.Date},
    )


def _cash_and_bond_bundle(
    regime: str,
    *,
    cash: float,
    bond: float,
    bond_years: int,
    firb: bool = False,
    loan_years: int | None = 5,
    cash_years: int | None = 7,
) -> AggregatedResultBundle:
    """6,000 loan (5y unless given) to a CQS 1 corporate (SA RW 20%), with two pledges.

    GBP cash maturing in 7y unless given (Art. 222(6)(a): 0%) and a CQS 3
    corporate GBP bond maturing in ``bond_years`` - weighted ABOVE the obligor's
    20% (Art. 122 Table 6). ``None`` for ``loan_years`` / ``cash_years`` gives
    that side no maturity date. Under ``firb`` the loan is F-IRB (1% PD) and
    keeps its CQS 1 SA weight for the output floor's SA-equivalent.
    """
    pledge = {"beneficiary_type": "loan", "beneficiary_reference": "LN"}
    return harness.run_bundle(
        regime,
        firb=firb,
        obligor_cqs=1,
        collateral_method=_SIMPLE,
        loans=harness.loans(
            [
                {
                    "loan_reference": "LN",
                    "counterparty_reference": "CP1",
                    "drawn_amount": _LOAN,
                    "maturity_date": _years_on_or_none(regime, loan_years),
                }
            ]
        ),
        collateral=harness.collateral(
            [
                {
                    **pledge,
                    "collateral_reference": "CASH",
                    "collateral_type": "cash",
                    "market_value": cash,
                    "maturity_date": _years_on_or_none(regime, cash_years),
                    "is_eligible_financial_collateral": True,
                },
                {
                    **pledge,
                    "collateral_reference": "CB",
                    "collateral_type": "corporate_bond",
                    "issuer_type": "corporate",
                    "issuer_cqs": 3,
                    "market_value": bond,
                    "maturity_date": _years_on(regime, bond_years),
                    "is_eligible_financial_collateral": True,
                },
            ]
        ),
    )


def _pledged(
    regime: str,
    *,
    loan_maturity: date | None,
    bond_maturity: date | None,
    bond_residual: float | None = None,
    collateral_type: str = "government_bond",
    extra_cash: float = 0.0,
) -> dict[str, Any]:
    """The loan's result row: 6,000 loan with one 4,000 CQS 1 sovereign GBP pledge."""
    bundle = _pledged_bundle(
        regime,
        loan_maturity=loan_maturity,
        bond_maturity=bond_maturity,
        bond_residual=bond_residual,
        collateral_type=collateral_type,
        extra_cash=extra_cash,
    )
    return harness.row(bundle.results.collect(), "LN")


def _pledged_bundle(
    regime: str,
    *,
    loan_maturity: date | None,
    bond_maturity: date | None,
    bond_residual: float | None = None,
    collateral_type: str = "government_bond",
    firb: bool = False,
    extra_cash: float = 0.0,
) -> AggregatedResultBundle:
    """The whole result: 6,000 loan with one 4,000 CQS 1 sovereign GBP pledge.

    ``extra_cash`` adds a second pledge beside it: GBP cash maturing in 7y.
    """
    pledge: dict[str, Any] = {
        "collateral_reference": "C1",
        "collateral_type": collateral_type,
        "issuer_type": "sovereign",
        "issuer_cqs": 1,
        "market_value": _DEPOSIT,
        "beneficiary_type": "loan",
        "beneficiary_reference": "LN",
        "is_eligible_financial_collateral": True,
        "maturity_date": bond_maturity,
        "residual_maturity_years": bond_residual,
    }
    return harness.run_bundle(
        regime,
        firb=firb,
        collateral_method=_SIMPLE,
        loans=harness.loans(
            [
                {
                    "loan_reference": "LN",
                    "counterparty_reference": "CP1",
                    "drawn_amount": _LOAN,
                    "maturity_date": loan_maturity,
                }
            ]
        ),
        collateral=pl.DataFrame(
            [
                {"currency": "GBP", "liquidation_period_days": 10, **pledge},
                *_cash_beside(regime, extra_cash),
            ],
            schema_overrides={"maturity_date": pl.Date, "residual_maturity_years": pl.Float64},
        ),
    )


def _cash_beside(regime: str, amount: float) -> list[dict[str, Any]]:
    """A GBP cash pledge to LN maturing in 7y, or nothing when ``amount`` is zero."""
    if not amount:
        return []
    return [
        {
            "currency": "GBP",
            "liquidation_period_days": 10,
            "collateral_reference": "C2",
            "collateral_type": "cash",
            "issuer_type": None,
            "issuer_cqs": None,
            "market_value": amount,
            "beneficiary_type": "loan",
            "beneficiary_reference": "LN",
            "is_eligible_financial_collateral": True,
            "maturity_date": _years_on(regime, 7),
            "residual_maturity_years": None,
        }
    ]


# =============================================================================
# (B) the Art. 239(1) gate, on a netted deposit (CRR keeps netting as FCSM cash)
# =============================================================================


def test_crr_simple_method_rejects_a_netted_deposit_that_matures_before_the_loan() -> None:
    """CRR Art. 219 + 239(1): a 2y deposit is ineligible cash against a 6y loan.

    Arrange: 6,000 loan maturing in 6y, 4,000 GBP deposit maturing in 2y, one agreement.
    Act:     run the pipeline under CRR with the Simple Method elected.
    Assert:  no Simple-Method collateral, loan RWA 6,000 (HEAD: 4,000 at 0%, RWA 2,000).
    """
    # Arrange + Act
    loan = _netted("crr", deposit_maturity=_years_on("crr", 2))

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(0.0)
    assert loan["rwa_final"] == pytest.approx(_LOAN)


@pytest.mark.parametrize("regime", _REGIMES)
def test_simple_method_gives_an_on_demand_deposit_no_relief_against_a_term_loan(
    regime: str,
) -> None:
    """Art. 237(1) / 238(1): an undated deposit can be withdrawn now, t = 0 < T.

    CRR reaches it through the Art. 239(1) gate (the netting row states t = 0);
    Basel 3.1 through Art. 219(3)'s Art. 237(1) three-month gate. Each regime is
    red at HEAD on its own (2,000 in both).

    Arrange: 6,000 loan maturing in 6y, 4,000 GBP deposit with no maturity date.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  loan RWA 6,000 and nothing recognised either way.
    """
    # Arrange + Act
    loan = _netted(regime, deposit_maturity=None)

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(0.0)
    assert loan["on_bs_netting_adjusted_value"] == pytest.approx(0.0)
    assert loan["rwa_final"] == pytest.approx(_LOAN)


# =============================================================================
# (A) Basel 3.1: netting sets the exposure value even under the Simple Method
# =============================================================================


def test_b31_simple_method_nets_a_shorter_deposit_through_the_art_219_scaling() -> None:
    """PS1/26 Art. 222(3A)(a)(i) + 219(3): the scaled deposit comes off the EAD.

    Arrange: 6,000 loan maturing in 6y, 4,000 GBP deposit maturing in 2y.
    Act:     run the pipeline under Basel 3.1, Simple and Comprehensive elections.
    Assert:  the netting carrier is CVAM 1,474.84 (Art. 239(2), T capped at 5y),
             the EAD and RWA are 4,525.16 - the Comprehensive figure on the same
             bundle - and the deposit is NOT Simple-Method collateral.
    """
    # Arrange + Act
    simple = _netted("b31", deposit_maturity=_years_on("b31", 2))
    comprehensive = _netted("b31", method=_COMPREHENSIVE, deposit_maturity=_years_on("b31", 2))

    # Assert
    t = (_years_on("b31", 2) - harness.REPORTING_DATES["b31"]).days / 365.25
    cvam = _DEPOSIT * (t - 0.25) / (5.0 - 0.25)
    assert cvam == pytest.approx(1_474.84, abs=0.01)
    assert simple["fcsm_collateral_value"] == pytest.approx(0.0)
    assert simple["on_bs_netting_adjusted_value"] == pytest.approx(cvam)
    assert simple["ead_final"] == pytest.approx(_LOAN - cvam)
    assert simple["risk_weight"] == pytest.approx(1.0)
    assert simple["rwa_final"] == pytest.approx(4_525.16, abs=0.01)
    assert simple["ead_final"] == pytest.approx(comprehensive["ead_final"])


def test_b31_simple_method_nets_a_cross_currency_deposit_net_of_the_fx_haircut() -> None:
    """PS1/26 Art. 219(2): 8% Table 4 H_fx at 10 days, not the Art. 222(3) 20% floor.

    The RWA-REDUCING limb of P1.462 (owner sign-off received): under the Simple
    Method the EUR deposit was 0%-weighted cash floored at 20% (RWA 2,800);
    Art. 219 nets it at 92% instead.

    Arrange: 6,000 GBP loan maturing in 6y, 4,000 EUR deposit (at par) maturing in 8y.
    Act:     run the pipeline under Basel 3.1 with the Simple Method elected.
    Assert:  carrier 3,680, EAD and RWA 2,320, no Simple-Method collateral.
    """
    # Arrange + Act
    loan = _netted("b31", deposit_maturity=_years_on("b31", 8), deposit_currency="EUR")

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(0.0)
    assert loan["on_bs_netting_adjusted_value"] == pytest.approx(_DEPOSIT * 0.92)
    assert loan["ead_final"] == pytest.approx(2_320.0)
    assert loan["rwa_final"] == pytest.approx(2_320.0)


def test_crr_simple_method_does_not_net_a_cross_currency_deposit() -> None:
    """CRR Art. 219 nets only loans and deposits "denominated in the same currency".

    The CRR control for the cross-currency leg: unchanged by P1.462.

    Arrange: 6,000 GBP loan, 4,000 EUR deposit (at par) maturing after the loan.
    Act:     run the pipeline under CRR with the Simple Method elected.
    Assert:  nothing recognised, loan RWA 6,000.
    """
    # Arrange + Act
    loan = _netted("crr", deposit_maturity=_years_on("crr", 8), deposit_currency="EUR")

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(0.0)
    assert loan["rwa_final"] == pytest.approx(_LOAN)


@pytest.mark.parametrize(
    ("regime", "fcsm", "carrier", "ead"),
    [("crr", _DEPOSIT, 0.0, _LOAN), ("b31", 0.0, _DEPOSIT, _LOAN - _DEPOSIT)],
)
def test_a_deposit_that_outlives_the_loan_nets_in_full_under_the_simple_method(
    regime: str, fcsm: float, carrier: float, ead: float
) -> None:
    """The surviving leg (LESSONS B5): the matched deposit keeps its full relief.

    CRR recognises it as 0%-weighted Simple-Method cash (Art. 219 / 222(6)), Basel
    3.1 as a 4,000 reduction in the exposure value (Art. 219 / 222(3A)); both give
    RWA 2,000, before and after P1.462. A fix that dropped every netted deposit
    would fail here.

    Arrange: 6,000 loan maturing in 6y, 4,000 GBP deposit maturing in 8y.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  RWA 2,000, carried where the regime carries it.
    """
    # Arrange + Act
    loan = _netted(regime, deposit_maturity=_years_on(regime, 8))

    # Assert
    assert loan["rwa_final"] == pytest.approx(_LOAN - _DEPOSIT)
    assert loan["fcsm_collateral_value"] == pytest.approx(fcsm)
    assert loan["on_bs_netting_adjusted_value"] == pytest.approx(carrier)
    assert loan["ead_final"] == pytest.approx(ead)


@pytest.mark.parametrize(
    ("regime", "bond", "ead", "fcsm", "rwa"),
    [
        # B31: the RWA-REDUCING second limb. EV 6,000 - 4,000 = 2,000 (Art. 219),
        # all of it covered by the bond at 50%: 1,000 (base 1,500, -500).
        ("b31", 4_000.0, 2_000.0, 2_000.0, 1_000.0),
        # B31 surviving leg: the bond covers only 1,000 of the 2,000 EV, so
        # 1,000 x 50% + 1,000 x 100% = 1,500 - the base figure, unchanged.
        ("b31", 1_000.0, 2_000.0, 1_000.0, 1_500.0),
        # CRR control (Art. 219 cash collateral): 4,000 cash at 0% and 4,000 bond
        # at 50% over the 6,000 gross, blended pro rata at 25%: 1,500, unchanged.
        ("crr", 4_000.0, _LOAN, _LOAN, 1_500.0),
    ],
    ids=["b31-bond-4000", "b31-bond-1000", "crr-bond-4000"],
)
def test_simple_method_weights_other_collateral_against_the_netted_exposure_value(
    regime: str, bond: float, ead: float, fcsm: float, rwa: float
) -> None:
    """PS1/26 Art. 222(3A)(a)(i): the netted deposit comes off the EV first.

    The second Basel 3.1 limb where RWA FALLS (owner sign-off received for
    P1.462). Before P1.462 the netted deposit was averaged at 0% against the
    higher-weighted pledge over the GROSS value: 8,000 of collateral on a 6,000
    loan at a blended (4,000 x 0% + 4,000 x 50%) / 8,000 = 25%, RWA 1,500. Art.
    222(3A): "For the purposes of paragraph 3, the institution shall: (a) for an
    on-balance sheet exposure: (i) where Article 219 applies, use the exposure
    value calculated in accordance with that Article"; Art. 222(3) then weights
    "those portions of exposure values that are collateralised by the market
    value of eligible collateral". So the exposure value is 2,000, and 2,000 of
    the CQS 2 corporate bond (Art. 122 Table 6: 50%) covers it: RWA 1,000. The
    fall needs the deposit and the pledge together to exceed the gross value -
    the 1,000-bond leg does not, and is unchanged at 1,500.

    CRR is the control: Art. 219 makes the netted deposit "cash collateral", so
    both items are Simple-Method collateral over the gross value, and the
    existing pro-rata blend of an over-collateralised pool (not changed here)
    gives 1,500 before and after P1.462.

    Arrange: 6,000 loan maturing in 6y; 4,000 GBP deposit maturing in 8y under
             the same agreement; a CQS 2 corporate GBP bond maturing in 7y.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  EAD, Simple-Method collateral and RWA at the hand-calculated values.
    """
    # Arrange + Act
    loan = _netted(
        regime, deposit_maturity=_years_on(regime, 8), collateral=_corporate_bond(regime, bond)
    )

    # Assert
    assert loan["rwa_final"] == pytest.approx(rwa)
    assert loan["ead_final"] == pytest.approx(ead)
    assert loan["fcsm_collateral_value"] == pytest.approx(fcsm)


@pytest.mark.parametrize(
    ("regime", "deposit", "equity", "rwa", "applied"),
    [
        # B31, the deposit's 0% kept the blend under the obligor's 100%: base
        # (2,000 x 0% + 2,000 x 160%) / 4,000 = 80%, RWA 5,200. Netted, the equity
        # stands alone at 160% and is declined: EV 4,000 x 100% = 4,000.
        ("b31", 2_000.0, 2_000.0, 4_000.0, False),
        # B31, deposit + equity EQUAL the loan (no over-collateralisation): base
        # (4,000 x 0% + 2,000 x 160%) = 3,200; netted EV 2,000 x 100% = 2,000.
        ("b31", 4_000.0, 2_000.0, 2_000.0, False),
        # B31, the base blend was already above 100% ((500 x 0% + 3,000 x 160%) /
        # 3,500 = 137%), so the whole leg - the deposit with it - was declined:
        # 6,000. The deposit now nets through Art. 219 whatever the equity does:
        # EV 5,500 x 100% = 5,500.
        ("b31", 500.0, 3_000.0, 5_500.0, False),
        # CRR controls: equity weighs 100%, EQUAL to the obligor, so the blend
        # stands (P1.346: equality is not "higher") and P1.462 changes nothing.
        ("crr", 2_000.0, 2_000.0, 4_000.0, True),
        ("crr", 500.0, 3_000.0, 5_500.0, True),
    ],
    ids=["b31-dep2000-eq2000", "b31-dep4000-eq2000", "b31-dep500-eq3000", "crr-2000", "crr-500"],
)
def test_simple_method_declines_a_pledge_the_netted_deposit_no_longer_dilutes(
    regime: str, deposit: float, equity: float, rwa: float, applied: bool
) -> None:
    """PS1/26 Art. 222(3A)(a)(i) + 193(2A): the third Basel 3.1 limb where RWA FALLS.

    Netting no longer sits in the Simple-Method blend as 0% cash, so a pledge
    weighted ABOVE the obligor's own weight - main-index equity at 160% in 2027
    (General Provisions rule 4.2, P1.392) on a 100% corporate - is left alone on
    the netted exposure value and the Art. 193(2A) decline (pack Feature
    ``fcsm_decline_non_beneficial``, P1.346) disregards it. No
    over-collateralisation is needed. Where the base blend was declined anyway,
    the deposit had been discarded with it; Art. 219 now nets it regardless. Owner
    sign-off for P1.462 is "Either direction"; the brief named only the currency
    fall, so this limb is flagged to the orchestrator for confirmation.

    Base (23f47ed9) measured on these bundles: 5,200 / 3,200 / 6,000 under Basel
    3.1, each with the substitution applied in the first two; 4,000 / 5,500 under
    CRR. Each B31 case is red at base on its own.

    Arrange: 6,000 loan (6y) to a 100% corporate; a GBP deposit maturing in 8y
             under the same agreement; main-index listed equity pledged to the loan.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  RWA at the hand-calculated value and the decline flag; under Basel
             3.1 the exposure value is the netted value.
    """
    # Arrange + Act
    loan = _netted(
        regime,
        deposit=deposit,
        deposit_maturity=_years_on(regime, 8),
        collateral=_main_index_equity(equity),
    )

    # Assert
    assert loan["rwa_final"] == pytest.approx(rwa)
    assert loan["fcsm_substitution_applied"] is applied
    expected_ead = _LOAN - deposit if regime == "b31" else _LOAN
    assert loan["ead_final"] == pytest.approx(expected_ead)


def test_b31_simple_method_nets_the_deposit_before_a_guarantee_split() -> None:
    """PS1/26 Art. 222(3A)(a)(i) on a guaranteed loan: RWA 2,000, as Comprehensive.

    A third Basel 3.1 RISE. Before P1.462 the netted deposit was Simple-Method
    cash, and the guarantee split copied its 4,000 ``fcsm_collateral_value``
    onto BOTH legs (the pre-existing duplication defect recorded in the P1.462
    plan note, not changed here), so each leg read fully secured at 0%: RWA 0.
    Netting now reduces the exposure value instead (6,000 - 4,000 = 2,000), the
    netting row is out of the Simple-Method pool, and the guarantor - a 100%
    corporate, no better than the obligor - leaves 2,000 at 100%. The
    Comprehensive run on the same bundle gives the same 2,000.

    CRR is not parametrised here: it keeps the deposit as Simple-Method cash, a
    different path with its own test below (P1.493 removed the duplication there:
    ``test_crr_simple_method_deposit_covers_before_a_declined_guarantee``).

    Arrange: 6,000 loan maturing in 6y; 4,000 GBP deposit maturing in 8y under
             the same agreement; a 3,000 guarantee from a 100%-weighted corporate.
    Act:     run the pipeline under Basel 3.1 with the Simple Method elected.
    Assert:  the loan's legs carry no Simple-Method collateral and RWA 2,000.
    """
    # Arrange
    guarantee = pl.DataFrame(
        [
            {
                "guarantee_reference": "G1",
                "guarantee_type": "guarantee",
                "guarantor": _GUARANTOR,
                "currency": "GBP",
                "maturity_date": _years_on("b31", 10),
                "amount_covered": 3_000.0,
                "percentage_covered": None,
                "beneficiary_type": "loan",
                "beneficiary_reference": "LN",
            }
        ],
        schema_overrides={"percentage_covered": pl.Float64},
    )

    # Act
    bundle = _netted_bundle("b31", deposit_maturity=_years_on("b31", 8), guarantees=guarantee)

    # Assert
    legs = bundle.results.collect().filter(pl.col("exposure_reference").str.starts_with("LN__"))
    assert legs.height == 2, "the guarantee did not split the loan - the duplication is not reached"
    assert legs["fcsm_collateral_value"].sum() == pytest.approx(0.0)
    assert legs["rwa_final"].sum() == pytest.approx(_LOAN - _DEPOSIT)


def test_crr_simple_method_deposit_covers_before_a_declined_guarantee() -> None:
    """CRR twin of the Basel 3.1 test above: RWA 2,000 through the Simple Method (P1.493).

    CRR keeps the netted deposit as Simple-Method cash (Art. 219 makes it cash
    collateral). The guarantee split copied its 4,000 ``fcsm_collateral_value``
    onto both legs, so each read fully secured at 0%: RWA 0 (measured on HEAD
    6265ce4b). Now the 4,000 stays on the uncovered leg only, and the guarantor -
    a 100% corporate, no better than the obligor, so declined - must not strand
    it: the deposit covers 4,000 at 0% and the 2,000 it leaves takes the
    obligor's 100% (CRR Art. 193(5), 222(3); P1.493 owner decision: the lower
    weight covers first, a declined guarantee at the obligor's weight).

    Arrange: the 6,000 loan netted against a 4,000 GBP deposit maturing after it;
             a 3,000 guarantee from a 100%-weighted corporate.
    Act:     run the pipeline under CRR with the Simple Method elected.
    Assert:  the deposit is on the uncovered leg only, and RWA is 2,000.
    """
    # Arrange
    guarantee = pl.DataFrame(
        [
            {
                "guarantee_reference": "G1",
                "guarantee_type": "guarantee",
                "guarantor": _GUARANTOR,
                "currency": "GBP",
                "maturity_date": _years_on("crr", 10),
                "amount_covered": 3_000.0,
                "percentage_covered": None,
                "beneficiary_type": "loan",
                "beneficiary_reference": "LN",
            }
        ],
        schema_overrides={"percentage_covered": pl.Float64},
    )

    # Act
    bundle = _netted_bundle("crr", deposit_maturity=_years_on("crr", 8), guarantees=guarantee)

    # Assert
    legs = bundle.results.collect().filter(pl.col("exposure_reference").str.starts_with("LN__"))
    assert legs.height == 2, "the guarantee did not split the loan - the duplication is not reached"
    guarantor_leg = legs.filter(pl.col("exposure_reference").str.contains("__G_"))
    assert guarantor_leg["is_guarantee_beneficial"].to_list() == [False]
    assert legs["fcsm_collateral_value"].sum() == pytest.approx(_DEPOSIT)
    assert guarantor_leg["fcsm_collateral_value"].sum() == pytest.approx(0.0)
    assert legs["rwa_final"].sum() == pytest.approx(_LOAN - _DEPOSIT)


def test_b31_irb_output_floor_basis_keeps_the_netted_deposit_under_the_simple_method() -> None:
    """The Basel 3.1 reroute is confined to SA rows (sign-off condition).

    An F-IRB row's SA-equivalent RWA (``sa_rwa``, the output-floor S-TREA) is
    computed with the Simple-Method substitution, and the IRB exposure value is
    not netted for the floor (P2.27). Dropping the netted deposit from the
    Simple-Method pool for IRB rows too would raise S-TREA from 2,000 to 6,000.

    Arrange: the matched 8y deposit on an F-IRB loan (1% PD).
    Act:     run the pipeline under Basel 3.1 with the Simple Method elected.
    Assert:  the row is F-IRB and its sa_rwa stays 2,000.
    """
    # Arrange + Act
    loan = _netted("b31", deposit_maturity=_years_on("b31", 8), firb=True)

    # Assert
    assert loan["approach"] == "foundation_irb"
    assert loan["sa_rwa"] == pytest.approx(_LOAN - _DEPOSIT)


def test_b31_irb_output_floor_basis_applies_the_maturity_gate_to_a_pledge() -> None:
    """Art. 239(1) reaches the output floor: IRB S-TREA RISES under the Simple Method.

    The gate is NOT confined to SA rows (only the netting reroute is). An F-IRB
    row's SA-equivalent (``sa_rwa``) is weighted with the Simple-Method
    substitution, so a pledge that matures before the loan no longer lowers it.
    PS1/26 Art. 239(1): "an institution using the Financial Collateral Simple
    Method shall not use the collateral as eligible funded credit protection".
    The IRB row's own RWEA (U-TREA) does not move; S-TREA, and with it the floor
    threshold, does. Base (HEAD) measured on the same bundle: sa_rwa and S-TREA
    2,800. (An IRB row's NETTED deposit is not gated:
    ``test_b31_irb_output_floor_basis_keeps_a_netted_deposit_out_of_the_maturity_gate``.)

    Arrange: an F-IRB loan of 6,000 (1% PD) maturing in 5y with a CQS 1 sovereign
             GBP bond of 4,000 stated by maturity date only (3y).
    Act:     run the pipeline under Basel 3.1 with the Simple Method elected.
    Assert:  nothing recognised on the IRB row; sa_rwa 6,000; S-TREA 6,000.
    """
    # Arrange + Act
    bundle = _pledged_bundle(
        "b31",
        loan_maturity=_years_on("b31", 5),
        bond_maturity=_years_on("b31", 3),
        firb=True,
    )

    # Assert
    loan = harness.row(bundle.results.collect(), "LN")
    floor = bundle.output_floor_summary
    assert loan["approach"] == "foundation_irb"
    assert loan["fcsm_collateral_value"] == pytest.approx(0.0)
    assert loan["sa_rwa"] == pytest.approx(_LOAN)
    assert floor is not None, "no output floor summary - S-TREA was not computed"
    assert floor.s_trea == pytest.approx(_LOAN)


@pytest.mark.parametrize(
    ("loan_years", "deposit_years"),
    [(6, 2), (None, None), (None, 8), (None, 3)],
    ids=[
        "6y-loan-2y-deposit",
        "undated-loan-on-demand-deposit",
        "undated-loan-8y-deposit",
        "undated-loan-3y-deposit",
    ],
)
def test_b31_irb_output_floor_basis_keeps_a_netted_deposit_out_of_the_maturity_gate(
    loan_years: int | None, deposit_years: int | None
) -> None:
    """Basel 3.1: an IRB row's netted deposit keeps its floor relief (sign-off condition).

    The netting reroute is confined to SA rows, so an F-IRB row's netted deposit
    stays in the Simple-Method pool as the output floor's stand-in for an Art.
    219 reduction the floor does not yet apply to an IRB exposure value (P2.27).
    PS1/26 never sends netting through the Art. 239(1) binary gate: Art.
    222(3A)(a)(i) makes it an Art. 219 exposure value, and Art. 219(3) reflects
    its maturity mismatch "in accordance with paragraph 2 of Article 239" - a
    scaling with T capped at five years. Gating the stand-in with the uncapped
    Simple-Method comparison (an undated loan at +infinity) inverted the relief:
    a dated term deposit on an undated loan lost it all (S-TREA 6,000; 8y and 3y
    legs) while an on-demand one, whose netting row states no maturity, kept it
    (2,000). So the stand-in is ungated, and S-TREA is what it was before P1.462
    - 2,000 on every leg - as the brief asked ("so IRB S-TREA does not rise").
    That is short of the Art. 219 text where the deposit matures first (6y loan,
    2y deposit: 4,525.16; undated loan, 3y deposit: 3,683.63) - the existing P2.27
    gap, not widened here. Base 240ecc03 gives 2,000 on every leg; the previous
    P1.462 attempt gave 6,000 on all but the on-demand leg.

    Arrange: an F-IRB loan of 6,000 (1% PD), dated or not, netted against a 4,000
             GBP deposit, dated or on demand, under one agreement.
    Act:     run the pipeline under Basel 3.1 with the Simple Method elected.
    Assert:  the row is F-IRB; the deposit is recognised in full as Simple-Method
             cash; sa_rwa and S-TREA 2,000.
    """
    # Arrange
    deposit_maturity = _years_on_or_none("b31", deposit_years)

    # Act
    bundle = _netted_bundle(
        "b31", deposit_maturity=deposit_maturity, loan_years=loan_years, firb=True
    )

    # Assert
    loan = harness.row(bundle.results.collect(), "LN")
    floor = bundle.output_floor_summary
    assert loan["approach"] == "foundation_irb"
    assert loan["fcsm_collateral_value"] == pytest.approx(_DEPOSIT)
    assert loan["sa_rwa"] == pytest.approx(_LOAN - _DEPOSIT)
    assert floor is not None, "no output floor summary - S-TREA was not computed"
    assert floor.s_trea == pytest.approx(_LOAN - _DEPOSIT)


@pytest.mark.parametrize(
    ("cash", "bond", "s_trea"),
    [(1_000.0, 3_000.0, 1_000.0), (4_000.0, 500.0, 400.0)],
    ids=["decline-lifted", "blend"],
)
def test_b31_irb_output_floor_basis_falls_where_the_rejected_pledge_outweighs_the_obligor(
    cash: float, bond: float, s_trea: float
) -> None:
    """The gate moves IRB S-TREA BOTH ways: down where the rejected pledge outweighs.

    The SA-row legs of
    ``test_simple_method_gate_lowers_rwa_where_the_rejected_pledge_outweighs_the_obligor``
    on an F-IRB loan: its SA-equivalent (``sa_rwa``, summed into S-TREA) takes
    the Simple-Method substitution and the Art. 193 decline, so rejecting the 3y
    CQS 3 bond lowers S-TREA (and the floor threshold) from 1,200 to 1,000 and
    from 675 to 400 (base measured on the same bundles). The IRB row's own RWEA
    does not move.

    Arrange: an F-IRB loan of 6,000 (5y, 1% PD) to a CQS 1 corporate; GBP cash
             (7y) and a CQS 3 corporate GBP bond maturing in 3y.
    Act:     run the pipeline under Basel 3.1 with the Simple Method elected.
    Assert:  the row is F-IRB; sa_rwa and S-TREA at the hand-calculated value.
    """
    # Arrange + Act
    bundle = _cash_and_bond_bundle("b31", cash=cash, bond=bond, bond_years=3, firb=True)

    # Assert
    loan = harness.row(bundle.results.collect(), "LN")
    floor = bundle.output_floor_summary
    assert loan["approach"] == "foundation_irb"
    assert loan["sa_rwa"] == pytest.approx(s_trea)
    assert floor is not None, "no output floor summary - S-TREA was not computed"
    assert floor.s_trea == pytest.approx(s_trea)


# =============================================================================
# (B) the Art. 239(1) gate on ordinary Simple-Method collateral, both regimes
# =============================================================================


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("stated_by", ["maturity_date", "residual_maturity_years"])
def test_simple_method_rejects_a_pledge_that_matures_before_the_loan(
    regime: str, stated_by: str
) -> None:
    """Art. 239(1): a 3y bond does not qualify against a 5y loan.

    Both ways a pledge states its maturity are covered: by date only (the input
    shape CL-02 was opened for, which an exposure-side-only fix still
    recognised) and by supplied residual.

    Arrange: 6,000 loan maturing in 5y; CQS 1 sovereign bond 4,000 maturing in 3y.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  nothing recognised, loan RWA 6,000 (HEAD: 3,200 at 0%, RWA 2,800).
    """
    # Arrange
    by_date = stated_by == "maturity_date"

    # Act
    loan = _pledged(
        regime,
        loan_maturity=_years_on(regime, 5),
        bond_maturity=_years_on(regime, 3) if by_date else None,
        bond_residual=None if by_date else 3.0,
    )

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(0.0)
    assert loan["rwa_final"] == pytest.approx(_LOAN)


@pytest.mark.parametrize("regime", _REGIMES)
def test_simple_method_keeps_a_pledge_that_outlives_the_loan(regime: str) -> None:
    """The surviving leg: a 7y bond against a 5y loan has no mismatch.

    Arrange: 6,000 loan maturing in 5y; CQS 1 sovereign bond 4,000 maturing in 7y.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  3,200 recognised at 0% (Art. 222(6)(b)), RWA 2,800.
    """
    # Arrange + Act
    loan = _pledged(regime, loan_maturity=_years_on(regime, 5), bond_maturity=_years_on(regime, 7))

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(_DISCOUNTED_BOND)
    assert loan["rwa_final"] == pytest.approx(_LOAN - _DISCOUNTED_BOND)


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("collateral", ["pledge", "pledge-beside-cash", "netted-deposit"])
def test_simple_method_keeps_collateral_that_matures_with_the_loan(
    regime: str, collateral: str
) -> None:
    """Art. 237(1): equal maturities are no mismatch - "less than", not "no more than".

    Both residuals come from dates on one days / 365.25 count (a pledge's via
    ``haircuts.with_derived_residual_maturity``, a netted deposit's from
    ``netting.py``, the loan's from ``_exposure_residual_years_expr``). Polars
    divides a column by a scalar either exactly or as a multiply by its
    reciprocal, depending on the frame (a one-row frame and a two-row frame
    differ), so ONE date can land one ulp apart on the two sides: 2,192 days gives
    6.0013689253935665 on the one-row loan frame and 6.001368925393566 on the
    two-row collateral frame of the ``pledge-beside-cash`` leg. Compared exactly,
    that phantom mismatch removed the bond (Simple-Method collateral 1,000
    instead of 4,200 - measured before the gate's tolerance). Also guards a
    ``<=`` gate (the ``pledge`` legs) and a /365 count on the exposure side
    alone (both pledge legs and the CRR netted deposit).

    Arrange: a 6,000 loan maturing in 6y with either a CQS 1 sovereign GBP bond
             of 4,000 maturing the same day - alone, or beside 1,000 GBP cash
             maturing in 7y - or a 4,000 GBP deposit netted against it, also
             maturing the same day.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  the collateral counts in full: the bond 3,200 at 0% (Art. 222(6)(b))
             plus any cash; the deposit 4,000 (CRR as Simple-Method cash, Basel
             3.1 through Art. 219).
    """
    # Arrange
    loan_maturity = _years_on(regime, 6)
    cash = 1_000.0 if collateral == "pledge-beside-cash" else 0.0

    # Act
    if collateral == "netted-deposit":
        loan = _netted(regime, deposit_maturity=loan_maturity, loan_years=6)
        carrier = "on_bs_netting_adjusted_value" if regime == "b31" else "fcsm_collateral_value"
        recognised, expected = loan[carrier], _DEPOSIT
    else:
        loan = _pledged(
            regime,
            loan_maturity=loan_maturity,
            bond_maturity=loan_maturity,
            extra_cash=cash,
        )
        recognised, expected = loan["fcsm_collateral_value"], _DISCOUNTED_BOND + cash

    # Assert
    assert recognised == pytest.approx(expected)
    assert loan["rwa_final"] == pytest.approx(_LOAN - expected)


@pytest.mark.parametrize(
    ("regime", "cash", "bond", "bond_years", "rwa", "applied"),
    [
        # The gate lifts the decline: base blend (1,000 x 0% + 3,000 x 100%/75%) /
        # 4,000 = 75% / 56.25% > 20%, whole leg declined, 6,000 x 20% = 1,200.
        # The 3y bond is ineligible, the cash stands: 5,000 x 20% = 1,000.
        ("crr", 1_000.0, 3_000.0, 3, 1_000.0, True),
        ("b31", 1_000.0, 3_000.0, 3, 1_000.0, True),
        # The gate removes the bond from a blend that stood: base 500 x 100% (CRR)
        # / 75% (B31) + 1,500 x 20% = 800 / 675; now 2,000 x 20% = 400.
        ("crr", 4_000.0, 500.0, 3, 400.0, True),
        ("b31", 4_000.0, 500.0, 3, 400.0, True),
        # Controls: a 7y bond outlives the loan, nothing moves (base figures).
        ("crr", 1_000.0, 3_000.0, 7, 1_200.0, False),
        ("b31", 1_000.0, 3_000.0, 7, 1_200.0, False),
        ("crr", 4_000.0, 500.0, 7, 800.0, True),
        ("b31", 4_000.0, 500.0, 7, 675.0, True),
    ],
    ids=[
        "crr-decline-lifted",
        "b31-decline-lifted",
        "crr-blend",
        "b31-blend",
        "crr-decline-7y",
        "b31-decline-7y",
        "crr-blend-7y",
        "b31-blend-7y",
    ],
)
def test_simple_method_gate_lowers_rwa_where_the_rejected_pledge_outweighs_the_obligor(
    regime: str, cash: float, bond: float, bond_years: int, rwa: float, applied: bool
) -> None:
    """Art. 239(1) in BOTH regimes LOWERS RWA when it rejects an above-obligor pledge.

    Art. 222(3) gives the covered portion the collateral's weight and sets no
    ceiling, so a pledge weighted above the obligor's own weight raises the
    covered part; the Art. 193 decline (CRR 193(1) mandatory, PS1/26 193(2A)
    elected; P1.346) acts only on the WHOLE leg's average. Removing such a pledge
    as ineligible therefore lowers RWA - whether it was raising a blend that
    stood, or dragging the whole leg (the cash with it) into the decline. So the
    gate is not only RWA-increasing, contrary to the P1.462 brief's "the CRR-only
    half (B) only raises RWA": these legs are flagged to the orchestrator for
    sign-off confirmation. The figures are what Art. 239(1) gives - the
    ineligible bond is simply not credit protection.

    Arrange: 6,000 loan (5y) to a CQS 1 corporate (20%); GBP cash maturing in
             7y; a CQS 3 corporate GBP bond (CRR 100%, Basel 3.1 75%) maturing
             in ``bond_years``.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  RWA and the decline flag at the hand-calculated values.
    """
    # Arrange + Act
    bundle = _cash_and_bond_bundle(regime, cash=cash, bond=bond, bond_years=bond_years)

    # Assert
    loan = harness.row(bundle.results.collect(), "LN")
    assert loan["risk_weight"] <= 0.2 + 1e-12, "the obligor is not the CQS 1 corporate"
    assert loan["rwa_final"] == pytest.approx(rwa)
    assert loan["fcsm_substitution_applied"] is applied


@pytest.mark.parametrize(
    ("regime", "bond_years", "fcsm", "rwa"),
    [
        # CRR Art. 238(1): T = min(8, 5) = 5 <= 6 - the 6y bond qualifies.
        ("crr", 6, _DISCOUNTED_BOND, _LOAN - _DISCOUNTED_BOND),
        # ... but the gate is live under the cap: 4 < 5, rejected (HEAD 2,800).
        ("crr", 4, 0.0, _LOAN),
        # PS1/26: no cap reaches the Simple Method, T = 8 > 6 (HEAD 2,800).
        ("b31", 6, 0.0, _LOAN),
    ],
    ids=["crr-bond-6y-capped", "crr-bond-4y-capped", "b31-bond-6y-uncapped"],
)
def test_policy_the_simple_gate_caps_the_loan_maturity_at_five_years_under_crr_only(
    regime: str, bond_years: int, fcsm: float, rwa: float
) -> None:
    """The Art. 238(1) five-year cap: CRR applies it to the Simple gate, PS1/26 does not.

    CRR Art. 238(1): "Subject to a maximum of five years, the effective maturity
    of the underlying shall be the longest possible remaining time before the
    obligor is scheduled to fulfil its obligations." CRR Art. 238 is not scoped
    to any method, so Art. 239(1)'s Simple-Method gate compares with the capped
    maturity (pack Feature ``fcsm_maturity_gate_caps_underlying_maturity`` on).
    PS1/26 Art. 238(1) binds only "An institution using any of the methods set
    out in paragraph 1A", and 238(1A) does not list the Simple Method (Feature
    off), so PS1/26 Art. 239(1) compares the plain maturities. Both are the text.
    The two CRR legs together place the cap between 4y and 6y: an uncapped gate
    fails the 6y leg, a dead gate (HEAD) the 4y leg.

    Arrange: 6,000 loan maturing in 8y; CQS 1 sovereign bond 4,000 maturing in ``bond_years``.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  Simple-Method collateral and RWA at the hand-calculated values.
    """
    # Arrange + Act
    loan = _pledged(
        regime, loan_maturity=_years_on(regime, 8), bond_maturity=_years_on(regime, bond_years)
    )

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(fcsm)
    assert loan["rwa_final"] == pytest.approx(rwa)


@pytest.mark.parametrize(
    ("regime", "bond_years", "rwa"),
    [
        # CRR: T = 5 <= 6, the bond qualifies: 500 x 100% + 1,500 x 20% = 800 (=
        # HEAD; = the 9y-bond control). The uncapped reading gave 400 here.
        ("crr", 6, 800.0),
        ("crr", 9, 800.0),
        # B31: T = 8 > 6, the bond is rejected: 2,000 x 20% = 400 (HEAD 675).
        ("b31", 6, 400.0),
        ("b31", 9, 675.0),
    ],
    ids=["crr-bond-6y", "crr-bond-9y-control", "b31-bond-6y", "b31-bond-9y-control"],
)
def test_policy_the_five_year_cap_moves_rwa_where_the_pledge_outweighs_the_obligor(
    regime: str, bond_years: int, rwa: float
) -> None:
    """The cap reading on a pledge weighted ABOVE the obligor: B31 RWA falls, by the text.

    A rejected pledge weighted above the obligor's own weight LOWERS RWA (Art.
    222(3) sets no ceiling on the collateral's weight). So the uncapped reading
    is not "the conservative one": applied to CRR it cut this loan's RWA from
    800 to 400, below what CRR Art. 238(1)'s cap gives. With the cap CRR gives
    800, exactly the control whose bond outlives the loan. Under Basel 3.1 the
    uncapped comparison IS the text (PS1/26 Art. 238(1A)), and the 6y CQS 3 bond
    (75%) is rejected against the 8y loan: 675 -> 400 - a fall the rule drives,
    recorded in rwa_effect.

    Arrange: 6,000 loan maturing in 8y to a CQS 1 corporate (20%); 4,000 GBP cash
             maturing in 9y; a 500 CQS 3 corporate GBP bond maturing in ``bond_years``.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  the obligor is at 20% or below; loan RWA at the hand-calculated value.
    """
    # Arrange + Act
    bundle = _cash_and_bond_bundle(
        regime, cash=_DEPOSIT, bond=500.0, bond_years=bond_years, loan_years=8, cash_years=9
    )

    # Assert
    loan = harness.row(bundle.results.collect(), "LN")
    assert loan["risk_weight"] <= 0.2 + 1e-12, "the obligor is not the CQS 1 corporate"
    assert loan["rwa_final"] == pytest.approx(rwa)


@pytest.mark.parametrize(
    ("regime", "bond_years", "fcsm", "rwa"),
    [
        # CRR: the undated loan is taken at the cap, T = 5. 7 >= 5 qualifies.
        ("crr", 7, _DISCOUNTED_BOND, _LOAN - _DISCOUNTED_BOND),
        # ... 3 < 5 does not (HEAD 2,800: the gate was dead).
        ("crr", 3, 0.0, _LOAN),
        # B31 owner policy: T = +infinity, every dated pledge is shorter (HEAD 2,800).
        ("b31", 7, 0.0, _LOAN),
    ],
    ids=["crr-bond-7y", "crr-bond-3y", "b31-bond-7y"],
)
def test_policy_a_loan_with_no_maturity_date_is_capped_under_crr_and_outlives_under_b31(
    regime: str, bond_years: int, fcsm: float, rwa: float
) -> None:
    """A loan with no maturity date: the CRR text, and a Basel 3.1 owner-policy reading.

    CRR Art. 238(1) takes "the longest possible remaining time before the
    obligor is scheduled to fulfil its obligations", "Subject to a maximum of
    five years". An undated loan has no scheduled end, so that time is
    unbounded and the cap takes it at five years - the text, under the same
    pack Feature as the cap. PS1/26 gives the Simple Method neither a cap nor a
    maturity for such a loan; it is taken as outliving every dated pledge
    (+infinity). That B31 reading is OWNER POLICY (decided 2026-11-30, P1.462),
    and it raises RWA here because the rejected sovereign bond (0%) is weighted
    below the obligor.

    Arrange: 6,000 loan with no maturity date; CQS 1 sovereign bond 4,000 maturing in ``bond_years``.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  Simple-Method collateral and RWA at the hand-calculated values.
    """
    # Arrange + Act
    loan = _pledged(regime, loan_maturity=None, bond_maturity=_years_on(regime, bond_years))

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(fcsm)
    assert loan["rwa_final"] == pytest.approx(rwa)


@pytest.mark.parametrize(("regime", "rwa"), [("crr", 800.0), ("b31", 400.0)])
def test_policy_the_b31_undated_loan_reading_lowers_rwa_where_the_pledge_outweighs_the_obligor(
    regime: str, rwa: float
) -> None:
    """OWNER POLICY (P1.462, decided 2026-11-30): the Basel 3.1 undated-loan reading can LOWER RWA.

    The same +infinity that raises RWA on a sovereign bond rejects a 6y CQS 3
    corporate bond (75%) weighted above the 20% obligor, and that lowers it:
    Basel 3.1 675 -> 400. This fall is driven by the POLICY choice, not by the
    rule text (PS1/26 gives an undated loan no maturity for the Simple Method),
    and is listed as such in rwa_effect for the owner. Under CRR the undated
    loan is taken at the five-year cap (Art. 238(1), the text), so the 6y bond
    qualifies and RWA stays 800, as at HEAD.

    Arrange: 6,000 loan with no maturity date to a CQS 1 corporate (20%); 4,000
             GBP cash with no maturity date; a 500 CQS 3 corporate GBP bond (6y).
    Act:     run the pipeline with the Simple Method elected.
    Assert:  the obligor is at 20% or below; loan RWA at the hand-calculated value.
    """
    # Arrange + Act
    bundle = _cash_and_bond_bundle(
        regime, cash=_DEPOSIT, bond=500.0, bond_years=6, loan_years=None, cash_years=None
    )

    # Assert
    loan = harness.row(bundle.results.collect(), "LN")
    assert loan["risk_weight"] <= 0.2 + 1e-12, "the obligor is not the CQS 1 corporate"
    assert loan["rwa_final"] == pytest.approx(rwa)


@pytest.mark.parametrize("regime", _REGIMES)
def test_an_undated_pledge_still_protects_an_undated_loan(regime: str) -> None:
    """The surviving leg of the undated-loan readings: neither side can be shorter.

    Cash on deposit with no maturity date states no date at which the
    protection terminates; against a loan with none either, Art. 237(1) finds
    no mismatch and Art. 222(6)(a) gives the same-currency cash 0%.

    Arrange: 6,000 loan with no maturity date; 4,000 GBP cash with no maturity date.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  4,000 recognised at 0%, RWA 2,000.
    """
    # Arrange + Act
    loan = _pledged(regime, loan_maturity=None, bond_maturity=None, collateral_type="cash")

    # Assert
    assert loan["fcsm_collateral_value"] == pytest.approx(_DEPOSIT)
    assert loan["rwa_final"] == pytest.approx(_LOAN - _DEPOSIT)


@pytest.mark.parametrize(
    ("regime", "fcsm", "rwa"),
    [
        # CRR: the pool's longest maturity is the cap, 5 <= 7 - the bond is shared
        # pro rata by EAD (2,400 / 800): RWA 3,600 / 1,200, as at HEAD.
        ("crr", {"LA": 2_400.0, "LB": 800.0}, {"LA": 3_600.0, "LB": 1_200.0}),
        # B31 owner policy: LB's +infinity is the pool MAX, the bond fails for both.
        ("b31", {"LA": 0.0, "LB": 0.0}, {"LA": _LOAN, "LB": 2_000.0}),
    ],
    ids=["crr-no-contagion", "b31-contagion"],
)
def test_policy_an_undated_loan_disqualifies_a_dated_pool_pledge_only_under_b31(
    regime: str, fcsm: dict[str, float], rwa: dict[str, float]
) -> None:
    """The undated-loan readings at pool level, through the existing pool MAX.

    A facility- or counterparty-level pledge is compared with the LONGEST
    maturity in its pool. Under Basel 3.1 an undated loan counts as +infinity
    (OWNER POLICY, plan_note), so one undated member disqualifies a dated pool
    pledge for EVERY member - including the 5y loan the 7y bond outlives: RWA
    8,000 (HEAD 4,800; a gate applied per exposure would give 5,600). It raises
    RWA here (a 0% sovereign bond). Under CRR the undated loan counts at the
    Art. 238(1) five-year cap, as any loan of five years or more does, so the 7y
    bond still qualifies for the whole pool: 4,800, as at HEAD.

    Arrange: counterparty-level CQS 1 sovereign GBP bond, 4,000, maturing in 7y;
             loans LA 6,000 maturing in 5y and LB 2,000 with no maturity date.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  Simple-Method collateral and RWA per loan at the hand-calculated values.
    """
    # Arrange
    bond = {
        "collateral_reference": "G",
        "collateral_type": "government_bond",
        "issuer_type": "sovereign",
        "issuer_cqs": 1,
        "market_value": _DEPOSIT,
        "currency": "GBP",
        "maturity_date": _years_on(regime, 7),
        "liquidation_period_days": 10,
        "beneficiary_type": "counterparty",
        "beneficiary_reference": "CP1",
        "is_eligible_financial_collateral": True,
    }
    loans = [
        {"loan_reference": "LA", "drawn_amount": _LOAN, "maturity_date": _years_on(regime, 5)},
        {"loan_reference": "LB", "drawn_amount": 2_000.0, "maturity_date": None},
    ]

    # Act
    results, _errors = harness.run(
        regime,
        collateral_method=_SIMPLE,
        loans=harness.loans([{"counterparty_reference": "CP1", **r} for r in loans]),
        collateral=pl.DataFrame([bond]),
    )

    # Assert
    for ref in ("LA", "LB"):
        loan = harness.row(results, ref)
        assert loan["fcsm_collateral_value"] == pytest.approx(fcsm[ref]), ref
        assert loan["rwa_final"] == pytest.approx(rwa[ref]), ref


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("deposit_years", [None, 8], ids=["on-demand", "8y"])
def test_an_undated_loan_keeps_full_relief_from_a_netted_deposit(
    regime: str, deposit_years: int | None
) -> None:
    """An undated loan netted against an on-demand or a term deposit: RWA 2,000 throughout.

    Under CRR the netted deposit is Simple-Method cash and meets the Art. 239(1)
    gate. Against an ON-DEMAND deposit the netting row states no maturity (NT-03:
    both legs can be called today), so it is not mismatched; against an 8y TERM
    deposit the undated loan is taken at the Art. 238(1) five-year cap, and 8 >=
    5. (The uncapped +infinity reading gave the term deposit no relief at all -
    6,000 - inverting the relief against the more durable protection.) Basel
    3.1 nets both through Art. 219 (PS1/26 Art. 222(3A)) and the Simple-Method
    gate does not reach an SA row's netting (nor an IRB row's, for the output
    floor: ``test_b31_irb_output_floor_basis_keeps_a_netted_deposit_out_of_the_maturity_gate``).
    2,000 in every leg, as at HEAD.

    Arrange: 6,000 loan with no maturity date; 4,000 GBP deposit, on demand or
             maturing in 8y, under the same agreement.
    Act:     run the pipeline with the Simple Method elected.
    Assert:  loan RWA 2,000.
    """
    # Arrange
    deposit_maturity = None if deposit_years is None else _years_on(regime, deposit_years)

    # Act
    loan = _netted(regime, deposit_maturity=deposit_maturity, loan_years=None)

    # Assert
    assert loan["rwa_final"] == pytest.approx(_LOAN - _DEPOSIT)
