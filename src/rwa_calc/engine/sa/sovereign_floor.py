"""
Art. 121(6) sovereign risk-weight floor for FX unrated institution exposures.

Pipeline position:
    ``engine/sa/risk_weights.py::apply_risk_weights`` -> here, after the
    framework override chain and the Art. 140(2) short-term contamination
    override, before the Art. 127 defaulted blend.

Key responsibilities:
- Floor an unrated institution's risk weight at its jurisdiction's sovereign
  risk weight when the exposure is NOT in the institution's domestic currency.
- Emit ``sa_risk_weight_branch_reason`` beside the value, naming which limb of
  the rule decided the row — and, where the domesticity test is itself
  indeterminate, saying so instead of silently leaving the row unfloored.

Why this rule has its own module
--------------------------------
It was extracted from ``risk_weights.py`` when Phase 3 instrumented it: that
file sits on the ``max_engine_module_loc`` ratchet with single-digit headroom,
so the instrument had nowhere to go (`.claude/LESSONS.md` G — extract as you
go). The rule is a self-contained article with one entry point, so the seam is
natural rather than forced.

References:
- PRA PS1/26 Art. 121(6) — the floor. UK CRR Art. 121 has four paragraphs and
  no (5) or (6), so the rule is Basel 3.1 only; the regime decision reads the
  cited pack Feature ``sa_unrated_institution_sovereign_floor_applies``
  (P1.334, closed).
- PRA PS1/26 Art. 114(1)-(2) — the floor's value source
- CRE20.22 + footnote 13 — Basel 3.1 SCRA sovereign floor and its trade carve-out
- docs/plans/test-space-correctness-proposal.md — Phase 3
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.domain.branch_reasons import (
    SA_RISK_WEIGHT_BRANCH_REASON,
    SovereignFloorReason,
    reason_dtype,
)
from rwa_calc.domain.enums import CQS
from rwa_calc.engine.branch_reason import BranchCase, decide
from rwa_calc.engine.sa.ccp_exposures import qccp_trade_exposure_expr
from rwa_calc.engine.sa.crr_risk_weight_tables import CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS
from rwa_calc.engine.sa.sovereign_derived import cqs_table_lookup_expr

if TYPE_CHECKING:
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


@cites("CRR Art. 121")
@cites("PS1/26, paragraph 121")
def apply_sovereign_floor_for_institutions(
    exposures: pl.LazyFrame,
    is_domestic_currency_expr: pl.Expr,
    *,
    pack: ResolvedRulepack,
) -> pl.LazyFrame:
    """Apply sovereign RW floor for FX unrated institution exposures.

    PS1/26 Art. 121(6) / CRE20.22: The risk weight for an unrated institution
    exposure not denominated in the institution's domestic currency cannot be
    lower than the sovereign risk weight of the institution's jurisdiction.

    **The provision is Basel 3.1 only.** UK CRR Art. 121 has FOUR paragraphs —
    (1) Table 5, (2) unrated-sovereign 100%, (3) <=3-month 20%, (4) trade
    finance — and no (5) or (6) (verified verbatim, ``docs/assets/crr.pdf``
    PAGE_INDEX 119). PS1/26 Art. 121(6) opens "Notwithstanding paragraphs 2 to
    5", modifying an SCRA Grade A/B/C ladder CRR does not have; CRR instead
    handles the same concern structurally, since Art. 121(1) already derives
    the unrated institution's weight from its central government's credit
    quality step. The regime decision reads the cited pack Feature
    ``sa_unrated_institution_sovereign_floor_applies`` from ``pack`` (arch_check
    check 17); when it is False every row is named
    ``REGIME_NOT_APPLICABLE`` and no risk weight is touched (P1.334).

    Exception: Self-liquidating trade-related contingent items arising
    from the movement of goods with an original maturity of LESS THAN one
    year are not subject to this floor (PS1/26 Art. 121(6)(b); CRE20.22
    footnote 13); see :func:`art_121_6_b_exempt_expr`.

    Exception: QCCP **trade** exposures, which CRR Art. 306 pins at 2%
    (clearing member's own) / 4% (client-cleared) as lex specialis. CRR
    Art. 107(2) sends only trade exposures and default fund contributions
    to Chapter 6 Section 9; "all other types of exposures to a qualifying
    CCP" are treated as exposures to an institution and stay inside this
    floor, so the carve-out is gated on the CCR trade ``risk_type`` and not
    on the counterparty being a QCCP alone (P1.342).

    The floor is defined by reference to Art. 114(1) **and** (2), so an
    unrated sovereign does not escape it: Art. 114(2) Table 1 prices the
    rated ladder and Art. 114(1) supplies the 100% residual for a central
    government with no ECAI assessment. A null ``cp_sovereign_cqs``
    therefore floors at 100%, not at nothing (P1.254). Art. 121(6) cites
    only paragraphs (1) and (2) of Art. 114, so the ECB 0% relief and the
    UK-sterling 0% relief sit deliberately outside the cross-reference and
    are not consulted here — the floor exists precisely for exposures that
    are NOT in the local currency.

    Asymmetry, recorded rather than papered over: a frame that never
    carries ``cp_sovereign_cqs`` **at all** is still left unfloored, as
    ``test_missing_columns_backward_compat`` pins. That shape only arises
    in synthetic unit frames — production rows always carry the column
    (nullable) off the sealed ``crm_exit`` edge — so no capital number
    depends on it. Do not "fix" it by asserting the contract null-fill
    covers the case; it demonstrably does not. See P1.312.
    ``cp_local_currency`` enables accurate FX detection; when absent,
    falls back to the UK/EU domestic currency expression.

    References:
    - CRR Art. 121(6)
    - PRA PS1/26 Art. 121(6)
    - PRA PS1/26 Art. 114(1)-(2) — the floor's value source
    - CRE20.22 (Basel 3.1 SCRA sovereign floor)
    - CRR Art. 306(1)(a)/(c), Art. 307 — the QCCP trade-exposure weights the
      carve-out protects. No ``@cites`` decorator: watchfire's bundled CRR
      index does not cover Arts. 300-311 (omitted from the onshored
      consolidation by SI 2021/1078), so the attribution is a docstring one.
    - CRR Art. 107(2) — only trade exposures and default fund contributions
      reach the Chapter 6 Section 9 regime
    """
    if not pack.feature("sa_unrated_institution_sovereign_floor_applies"):
        # No value leg at all — every ``risk_weight`` passes through untouched.
        # The reason column is still emitted so the census can see that the rule
        # abstained for a regime reason rather than silently not running.
        return exposures.with_columns(
            pl.lit(
                SovereignFloorReason.REGIME_NOT_APPLICABLE.value,
                dtype=reason_dtype(SovereignFloorReason),
            ).alias(SA_RISK_WEIGHT_BRANCH_REASON)
        )

    _uc = pl.col("_upper_class")

    # Art. 114(1) residual for a central government with no ECAI assessment —
    # the value the floor falls back to so an unrated sovereign does not escape
    # it (P1.254). Read inside the function, from the same pack-bound table the
    # direct CGCB ladder uses, so this module declares no regulatory literal at
    # module scope (arch_check check 5) and none of its own anywhere.
    cgcb_unrated_rw = float(CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS[CQS.UNRATED])

    # Sovereign CQS → risk weight mapping (Art. 114(2) Table 1 —
    # CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS), falling back to the
    # Art. 114(1) unrated-sovereign residual so the floor still binds when
    # the jurisdiction's central government carries no ECAI assessment.
    _sovereign_rw = cqs_table_lookup_expr(
        "cp_sovereign_cqs",
        CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS,
        cgcb_unrated_rw,
    )

    # Compute sovereign RW as a temporary column
    exposures = exposures.with_columns(_sovereign_rw.alias("_sovereign_rw"))

    # FX detection: exposure currency != institution's domestic currency.
    # Use cp_local_currency if available; fall back to UK/EU domestic check.
    _is_fx = (
        pl.when(pl.col("cp_local_currency").is_not_null())
        .then(pl.col("currency").fill_null("") != pl.col("cp_local_currency"))
        .otherwise(~is_domestic_currency_expr)
    )

    _is_trade_exempt = art_121_6_b_exempt_expr(
        trade_lc=pl.col("is_short_term_trade_lc"),
        nominal_amount=pl.col("nominal_amount"),
        original_maturity_years=pl.col("original_maturity_years"),
        pack=pack,
    )

    # Exception: QCCP TRADE exposures (CRR Art. 306 / CRE54.14-15), which the
    # risk-weight chain pins at 2% (proprietary) / 4% (client-cleared). Art. 306
    # is lex specialis and admits no Art. 121(6) floor; flooring a 2% pin to the
    # Art. 114(1) unrated-sovereign residual overstates the leg 50x.
    #
    # The predicate is the SAME one the pin in ``risk_weights.py`` uses
    # (``engine/sa/ccp_exposures.py``), trade-exposure term included. CRR Art.
    # 107(2) sends only trade exposures and default fund contributions to Chapter
    # 6 Section 9; "all other types of exposures to a qualifying CCP" are treated
    # "as exposures to an institution", so an ordinary loan to a QCCP stays
    # squarely inside Art. 121(6). Sharing one predicate (CC-11) keeps the floor's
    # carve-out and the pin it protects from drifting apart again.
    #
    # Null-safe on every term WITHOUT a ``fill_null``: this case sits FIRST in the
    # chain below, and ``decide`` names a row UNKNOWN_FALLBACK the moment a
    # predicate ahead of it is indeterminate — so a null here would relabel the
    # whole estate. The shared predicate is total by construction.
    _is_qccp_trade_exposure = qccp_trade_exposure_expr()

    # Floor applies to every unrated institution exposure in FX, excluding
    # trade-exempt items. No sovereign-CQS gate: ``_sovereign_rw`` is total
    # over the Art. 114(1)+(2) domain, so an unrated sovereign floors at 100%.
    _is_unrated = pl.col("cqs").is_null() | (pl.col("cqs") <= 0)
    _is_institution = _uc.str.contains("INSTITUTION", literal=True)

    _floor_applies = _is_institution & _is_unrated & _is_fx & ~_is_trade_exempt

    # Instrumented (Phase 3): the reason is emitted beside the value from the
    # SAME predicates, so the two cannot drift.
    #
    # VALUE EQUIVALENCE, discharged rather than assumed. Every case below but
    # FLOOR_BOUND yields the incumbent ``risk_weight``, as does ``otherwise``,
    # so the only case that can move a number is FLOOR_BOUND — and its
    # predicate is the ORIGINAL ``_floor_applies`` conjunction, merely ANDed
    # with the condition under which ``max_horizontal`` would have picked the
    # sovereign leg. Hence: floor applies and binds -> sovereign RW (as
    # before); floor applies and does not bind -> ``risk_weight`` (as before,
    # since ``max`` would have returned it); floor does not apply, or is
    # indeterminate -> ``risk_weight`` (as before, since ``pl.when`` sends both
    # False and null to ``otherwise``). Splitting the conjunction into ordered
    # cases WITHOUT this discipline would arm the floor on rows where a null
    # term currently disarms it — a live RWA change wearing an instrument's
    # clothes. See ``engine/branch_reason.py``.
    #
    # The DOMESTIC_CURRENCY case is where P1.333 surfaces: for a counterparty
    # outside the UK/EU domestic-currency map with no ``cp_local_currency``,
    # ``is_domestic_currency_expr`` is null, so ``~_is_fx`` is null and the row
    # is named UNKNOWN_FALLBACK instead of silently keeping an unfloored RW.
    #
    # The Art. 306 carve-out sits FIRST: it is lex specialis, so a QCCP trade
    # exposure is out of the floor's scope whatever the later limbs say about
    # its rating or its domesticity. Its value leg is the untouched incumbent
    # ``risk_weight``, so it moves no number that was not already going to be
    # left alone — the equivalence argument above is unchanged by it, and the
    # rows it newly NAMES are exactly the rows leg 2 newly takes off
    # UNKNOWN_FALLBACK.
    _rw = pl.col("risk_weight")
    floor_value, floor_reason = decide(
        (
            BranchCase(SovereignFloorReason.QCCP_TRADE_EXPOSURE, _is_qccp_trade_exposure, _rw),
            BranchCase(SovereignFloorReason.NOT_INSTITUTION, ~_is_institution, _rw),
            BranchCase(SovereignFloorReason.RATED, ~_is_unrated, _rw),
            BranchCase(SovereignFloorReason.TRADE_EXEMPT, _is_trade_exempt, _rw),
            BranchCase(SovereignFloorReason.DOMESTIC_CURRENCY, ~_is_fx, _rw),
            BranchCase(
                SovereignFloorReason.FLOOR_BOUND,
                _floor_applies & (pl.col("_sovereign_rw") > _rw),
                pl.max_horizontal(_rw, pl.col("_sovereign_rw")),
            ),
        ),
        otherwise=_rw,
        otherwise_reason=SovereignFloorReason.FLOOR_NOT_BINDING,
        vocabulary=SovereignFloorReason,
    )

    return exposures.with_columns(
        floor_value.alias("risk_weight"),
        floor_reason.alias(SA_RISK_WEIGHT_BRANCH_REASON),
    )


@cites("PS1/26, paragraph 121")
def art_121_6_b_exempt_expr(
    *,
    trade_lc: pl.Expr,
    nominal_amount: pl.Expr,
    original_maturity_years: pl.Expr,
    pack: ResolvedRulepack,
) -> pl.Expr:
    """True on "a self-liquidating, trade-related contingent item"; never null.

    PS1/26 Art. 121(6)(b) takes out of the floor "a self-liquidating, trade-related
    contingent item arising from the movement of goods with an original maturity of
    less than one year". Three tests, and a fact that is not known proves no exemption:

    - trade-related: the trade letter-of-credit flag. A loan inherits it from its
      facility, so the flag alone does not say that the item is contingent (P1.505);
    - contingent: the row carries an off-balance-sheet ``nominal_amount``. A drawn
      loan, and a contingent booked on balance sheet, carry their amount in
      ``drawn_amount`` and are not contingent items;
    - ORIGINAL maturity under the pack's
      ``sa_sovereign_floor_trade_exemption_original_maturity_years``. The comparison
      is strict: a 365-day item is floored (review TR-10).

    Read by the direct floor above and by the floor on an exposure to an institution
    guarantor (``guarantor_sovereign.py``, P1.335), so the two cannot differ.
    """
    bound = float(pack.scalar("sa_sovereign_floor_trade_exemption_original_maturity_years"))
    return (
        trade_lc.eq_missing(True)
        & (nominal_amount > 0.0).eq_missing(True)
        & (original_maturity_years < bound).eq_missing(True)
    )
