"""
The supervisory register's run matrix reaches every sovereign-derived risk-weight branch.

Pipeline position:
    (no pipeline stage — builds every ``RUNS`` bundle and reads its counterparty,
    loan and rating frames; nothing here runs a pipeline)
    tests/acceptance/reporting/test_supervisory_validations.py ``RUNS``

Why this exists (P5.22, LESSONS B5). The counterparty input ``sovereign_cqs``
becomes ``cp_sovereign_cqs`` by a pure alias, and seven branches price an
exposure off it. Until P5.22 no registered run set it at all (0 of 59 bundles),
so a change to any of the seven moved no golden, no register entry and no
ratchet: the register's rules are internally consistent under a flattened
sovereign ladder, and the only published rules about sovereign-derived weights
(``v4754_m``, ``boe_b0558``) read C 07.00 col 0240, which the repo reports as a
constant null. Fixture presence is therefore the only gate there is, and this
file is it, with no pipeline run.

Presence is not enough: a leg must sit at a step where its branch makes a
difference. Each family below names the steps at which deleting the branch
would change the leg's weight, computed from the article tables transcribed
here from the text (LESSONS B3: not from the pack the engine reads):

    family                       | regime | the branch               | moving steps
    -----------------------------|--------|--------------------------|-------------
    institution (CRR Table 5)    | CRR    | Art. 121(1) vs 121(2)    | 1, 2, 6
    corporate (CRR Art. 122(2))  | CRR    | max(100%, Table 1)       | 6
    rgla_sovereign, non-GB       | both   | Table 1 vs Table 1A      | 1, 2, 3
    unrated RGLA                 | both   | Table 1A vs 100%         | 1, 2, 6
    unrated PSE                  | both   | Table 2 vs 100%          | 1, 2, 6
    central bank (Art. 114(2A))  | B31    | Table 1 vs 114(1) 100%   | 1, 2, 3, 6
    institution floor (121(6))   | B31    | Table 1 vs SCRA grade A  | 3, 4, 5, 6

The verifier of the P5.22 premise audit measured why the table matters: a
non-GB ``rgla_sovereign`` at step 4, 5 or 6 takes the same weight on Table 1 and
Table 1A, so a leg there satisfies "presence" while the branch it is meant to
guard can be deleted unseen.

Each family also needs a SURVIVOR on the same run: a leg of the same family that
keeps its weight when the branch is removed (a step outside the moving set, or
no sovereign assessment; for the floor, a loan in the institution's own
currency). One moving leg alone cannot tell "the branch works" from "the branch
now fires everywhere" (LESSONS B5's two-leg shape).

A leg counts, as mover or survivor, only where nothing ahead of the branch
decides its weight first. The step alone does not show that, so ``_covers`` also
reads the loan and the obligor:

- the original maturity is more than three months (the short-term weights of
  CRR Art. 116(3) and 121(3), PS1/26 Art. 116(3) and 121(3), take no sovereign
  step), and the item is not a short-term trade item (Art. 121(4) Table 5A; the
  PS1/26 Art. 121(6)(b) carve-out from the floor);
- a PSE outside the UK states ``is_equivalent_jurisdiction``: without it CRR
  Art. 116(5) gives 100% without consulting Table 2;
- the floor's institution is SCRA grade A, the grade its moving steps are
  computed for (grade C is 150% at every step, so no floor can lift it);
- a central bank is lent to in a currency that is not its own: the UK's in
  anything but sterling, another's in sterling or in a currency other than the
  ``local_currency`` it states. In its own currency a domestic-currency weight
  (Art. 114(4); the EU limb of 114(7)) can mask the Art. 114(2A) lift.

Where a field is missing the leg does not count, so a gap reads as "not covered"
and never as "covered".

What this does NOT check: the weights themselves. Those are asserted, per leg,
by ``tests/acceptance/reporting/test_of07_sovereign_derived.py``.

References:
- CRR Art. 114(1)-(2) Table 1, 114(4)/(7), 115(1)/(2)/(4), 116(1) Table 2,
  116(3)/(5), 121(1) Table 5, 121(2)/(3)/(4), 122(2)
- PRA PS1/26 Art. 114(2) Table 1, 114(2A)/(4), 115(1)(a) Table 1A, 116(1) Table 2,
  116(3), 121(2) Table 5, 121(3)/(4), 121(6)
- tests/fixtures/reporting_sovereign_derived_portfolio.py (the legs)
"""

from __future__ import annotations

from datetime import date
from functools import cache
from typing import TYPE_CHECKING, Any, NamedTuple

import polars as pl
import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import RawDataBundle

# ---------------------------------------------------------------------------
# The article tables, transcribed from the text
# ---------------------------------------------------------------------------

#: Art. 114(2) Table 1 (CRR and PS1/26 alike): 0 / 20 / 50 / 100 / 100 / 150%.
_TABLE_1: dict[int, float] = {1: 0.00, 2: 0.20, 3: 0.50, 4: 1.00, 5: 1.00, 6: 1.50}

#: CRR Art. 121(1) Table 5 = PS1/26 Art. 115(1)(a) Table 1A = Art. 116(1) Table 2:
#: 20 / 50 / 100 / 100 / 100 / 150%.
_TABLE_5: dict[int, float] = {1: 0.20, 2: 0.50, 3: 1.00, 4: 1.00, 5: 1.00, 6: 1.50}

#: The residual where the central government is unrated, and the unrated
#: corporate / central-bank weight: CRR Art. 114(1), 121(2), 122(2); PS1/26
#: Art. 114(1), 115(1)(a)(ii), 116(1)(b).
_HUNDRED = 1.00

#: PS1/26 Art. 121(2) Table 5 grade A, the base the Art. 121(6) floor lifts.
_SCRA_GRADE_A = 0.40

#: CRR Art. 116(3), 121(3); PS1/26 Art. 116(3), 121(3): an original maturity of
#: "three months or less" takes a short-term weight with no sovereign step.
_SHORT_TERM_LIMIT = "3mo"

#: The jurisdiction whose central bank Art. 114(4) weights at 0% in its own
#: currency, and that currency. Sterling is no other obligor's domestic currency.
_UK, _STERLING = "GB", "GBP"

_INSTITUTION = "institution"


class Family(NamedTuple):
    """One sovereign-derived branch: who it reaches, in which regimes, at which steps.

    The flags narrow which legs count, each because something else would decide
    the weight before the branch could (see the module docstring).
    """

    regimes: frozenset[str]
    entity_types: frozenset[str]
    moving_steps: frozenset[int]
    non_gb_only: bool = False
    currency_split: bool = False
    equivalence_outside_gb: bool = False
    scra_grades: frozenset[str] | None = None
    foreign_denomination: bool = False


_CRR = frozenset({"crr"})
_B31 = frozenset({"b31"})
_BOTH = _CRR | _B31

FAMILIES: dict[str, Family] = {
    "crr_art_121_1_institution": Family(
        _CRR, frozenset({_INSTITUTION}), frozenset(s for s, w in _TABLE_5.items() if w != _HUNDRED)
    ),
    "crr_art_122_2_corporate": Family(
        _CRR,
        frozenset({"corporate"}),
        frozenset(s for s, w in _TABLE_1.items() if max(_HUNDRED, w) != _HUNDRED),
    ),
    "art_115_rgla_sovereign": Family(
        _BOTH,
        frozenset({"rgla_sovereign"}),
        frozenset(s for s in _TABLE_1 if _TABLE_1[s] != _TABLE_5[s]),
        non_gb_only=True,
    ),
    "art_115_1_unrated_rgla": Family(
        _BOTH,
        frozenset({"rgla_institution"}),
        frozenset(s for s, w in _TABLE_5.items() if w != _HUNDRED),
    ),
    "art_116_1_unrated_pse": Family(
        _BOTH,
        frozenset({"pse_institution"}),
        frozenset(s for s, w in _TABLE_5.items() if w != _HUNDRED),
        equivalence_outside_gb=True,
    ),
    "ps126_art_114_2a_central_bank": Family(
        _B31,
        frozenset({"central_bank"}),
        frozenset(s for s, w in _TABLE_1.items() if w != _HUNDRED),
        foreign_denomination=True,
    ),
    "ps126_art_121_6_floor": Family(
        _B31,
        frozenset({_INSTITUTION}),
        frozenset(s for s, w in _TABLE_1.items() if w > _SCRA_GRADE_A),
        currency_split=True,
        scra_grades=frozenset({"A"}),
    ),
}


#: A leg as ``_leg``'s arguments: (reference, entity type, country, step, overrides).
_LegArgs = tuple[str, str, str, int | None, dict[str, Any]]

_FLOOR_MOVER: _LegArgs = ("M", _INSTITUTION, "AR", 6, {"local_currency": "ARS", "scra_grade": "A"})
_FLOOR_SURVIVOR: _LegArgs = (
    "S",
    _INSTITUTION,
    "AR",
    6,
    {"local_currency": "ARS", "scra_grade": "A", "currency": "ARS"},
)

#: Covered (mover, survivor) pairs, and one change to the MOVING leg after which
#: something other than the sovereign step decides its weight. Each change must
#: turn the family uncovered.
_PRE_EMPTED: dict[str, tuple[str, _LegArgs, _LegArgs, dict[str, Any]]] = {
    "original maturity of three months (CRR Art. 121(3))": (
        "crr_art_121_1_institution",
        ("M", _INSTITUTION, "AR", 6, {}),
        ("S", _INSTITUTION, "SO", None, {}),
        {"maturity_date": date(2025, 3, 31)},
    ),
    "short-term trade item (Art. 121(4); PS1/26 Art. 121(6)(b))": (
        "ps126_art_121_6_floor",
        _FLOOR_MOVER,
        _FLOOR_SURVIVOR,
        {"is_short_term_trade_lc": True},
    ),
    "grade C institution (150% at every step)": (
        "ps126_art_121_6_floor",
        _FLOOR_MOVER,
        _FLOOR_SURVIVOR,
        {"scra_grade": "C"},
    ),
    "third-country PSE without equivalence (CRR Art. 116(5))": (
        "art_116_1_unrated_pse",
        ("M", "pse_institution", "ES", 2, {"is_equivalent_jurisdiction": True}),
        ("S", "pse_institution", "IT", 3, {"is_equivalent_jurisdiction": True}),
        {"is_equivalent_jurisdiction": None},
    ),
    "UK central bank in sterling (Art. 114(4))": (
        "ps126_art_114_2a_central_bank",
        ("M", "central_bank", _UK, 1, {"currency": "USD"}),
        ("S", "central_bank", "SO", None, {}),
        {"currency": _STERLING},
    ),
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_the_moving_steps_are_the_ones_the_audit_measured() -> None:
    """The steps follow from the tables; a transcription slip would hollow out every case."""
    # Arrange / Act
    steps = {name: sorted(family.moving_steps) for name, family in FAMILIES.items()}

    # Assert
    assert steps == {
        "crr_art_121_1_institution": [1, 2, 6],
        "crr_art_122_2_corporate": [6],
        "art_115_rgla_sovereign": [1, 2, 3],
        "art_115_1_unrated_rgla": [1, 2, 6],
        "art_116_1_unrated_pse": [1, 2, 6],
        "ps126_art_114_2a_central_bank": [1, 2, 3, 6],
        "ps126_art_121_6_floor": [3, 4, 5, 6],
    }


@pytest.mark.parametrize(
    ("family_name", "regime"),
    [(name, regime) for name, family in FAMILIES.items() for regime in sorted(family.regimes)],
)
def test_some_registered_run_holds_a_moving_leg_and_its_survivor(
    family_name: str, regime: str
) -> None:
    """Each branch is reached, at a step where it decides the weight, beside a twin."""
    # Arrange
    family = FAMILIES[family_name]

    # Act
    covering = [
        f"{run.regime}/{run.portfolio}"
        for run in RUNS
        if run.regime == regime and _covers(_legs(run.regime, run.portfolio), family)
    ]

    # Assert
    assert covering, (
        f"no {regime} run in RUNS holds an unrated {sorted(family.entity_types)} leg at "
        f"sovereign step {sorted(family.moving_steps)} beside a survivor: the "
        f"{family_name} branch can be deleted without any registered output moving"
    )


def test_the_predicate_tells_a_reachable_step_from_an_unreachable_one() -> None:
    """LESSONS B9: the check must go red on the shape the audit warned about.

    A non-GB ``rgla_sovereign`` at step 6 is present but unreachable (Table 1 and
    Table 1A agree there); at step 2 beside it, the family is covered.
    """
    # Arrange
    family = FAMILIES["art_115_rgla_sovereign"]
    step_6_only = _frame(
        [_leg("A", "rgla_sovereign", "AR", 6), _leg("B", "rgla_sovereign", "AR", 6)]
    )
    with_step_2 = _frame(
        [_leg("A", "rgla_sovereign", "ES", 2), _leg("B", "rgla_sovereign", "AR", 6)]
    )

    # Act / Assert
    assert not _covers(step_6_only, family)
    assert _covers(with_step_2, family)


def test_the_floor_predicate_needs_both_currencies() -> None:
    """The floor family moves on currency, so a foreign-currency leg alone is not covered."""
    # Arrange
    family = FAMILIES["ps126_art_121_6_floor"]
    foreign = _leg("A", _INSTITUTION, "AR", 6, local_currency="ARS", scra_grade="A")
    in_local = _leg(
        "B", _INSTITUTION, "AR", 6, local_currency="ARS", scra_grade="A", currency="ARS"
    )

    # Act / Assert
    assert not _covers(_frame([foreign]), family)
    assert _covers(_frame([foreign, in_local]), family)


@pytest.mark.parametrize("case", sorted(_PRE_EMPTED))
def test_the_predicate_ignores_a_leg_something_else_decides(case: str) -> None:
    """LESSONS B9: a leg whose weight is set ahead of the branch must not count as moving."""
    # Arrange
    family_name, mover, survivor, change = _PRE_EMPTED[case]
    family = FAMILIES[family_name]
    moving = _leg(*mover[:4], **mover[4])
    surviving = _leg(*survivor[:4], **survivor[4])
    pre_empted = _leg(*mover[:4], **mover[4] | change)

    # Act / Assert
    assert _covers(_frame([moving, surviving]), family)
    assert not _covers(_frame([pre_empted, surviving]), family)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


_LEG_SCHEMA: dict[str, type[pl.DataType]] = {
    "counterparty_reference": pl.String,
    "entity_type": pl.String,
    "country_code": pl.String,
    "sovereign_cqs": pl.Int32,
    "local_currency": pl.String,
    "scra_grade": pl.String,
    "is_equivalent_jurisdiction": pl.Boolean,
    "currency": pl.String,
    "value_date": pl.Date,
    "maturity_date": pl.Date,
    "is_short_term_trade_lc": pl.Boolean,
}

#: The legs' columns that come from the counterparty, and those from the item.
_OBLIGOR_COLUMNS = (
    "counterparty_reference",
    "entity_type",
    "country_code",
    "sovereign_cqs",
    "local_currency",
    "scra_grade",
    "is_equivalent_jurisdiction",
)
_ITEM_COLUMNS = (
    "counterparty_reference",
    "currency",
    "value_date",
    "maturity_date",
    "is_short_term_trade_lc",
)


@cache
def _legs(regime: str, portfolio: str) -> pl.DataFrame:
    """Every unrated counterparty of one run, one row per loan or contingent it holds."""
    run = next(r for r in RUNS if r.regime == regime and r.portfolio == portfolio)
    return _unrated_legs(run.build_bundle())


def _unrated_legs(bundle: RawDataBundle) -> pl.DataFrame:
    """Counterparties with no external rating, joined to each item they owe.

    Every ``_LEG_SCHEMA`` column is present in the result; one the bundle does not
    carry is null, which ``_covers`` reads as "does not count".
    """
    counterparties = bundle.counterparties.collect()
    rated = (
        set() if bundle.ratings is None else set(bundle.ratings.collect()["counterparty_reference"])
    )
    if "institution_cqs" in counterparties.columns:
        rated |= set(
            counterparties.filter(pl.col("institution_cqs").is_not_null())["counterparty_reference"]
        )
    items = [
        _typed(frame.collect(), _ITEM_COLUMNS)
        for frame in (bundle.loans, bundle.contingents)
        if frame is not None
    ]
    owed = pl.concat(items) if items else _typed(pl.DataFrame(), _ITEM_COLUMNS)
    return (
        _typed(counterparties, _OBLIGOR_COLUMNS)
        .filter(~pl.col("counterparty_reference").is_in(sorted(rated)))
        .join(owed, on="counterparty_reference", how="inner")
        .select(list(_LEG_SCHEMA))
    )


def _covers(legs: pl.DataFrame, family: Family) -> bool:
    """True when ``legs`` holds a moving leg of ``family`` and a survivor beside it."""
    scoped = legs.filter(
        pl.col("entity_type").is_in(sorted(family.entity_types)) & _decided_by_the_step(family)
    )
    if family.non_gb_only:
        scoped = scoped.filter(pl.col("country_code").fill_null("") != _UK)
    at_moving_step = pl.col("sovereign_cqs").is_in(sorted(family.moving_steps))
    if family.currency_split:
        in_local = pl.col("currency") == pl.col("local_currency")
        moving = scoped.filter(at_moving_step & pl.col("local_currency").is_not_null() & ~in_local)
        surviving = scoped.filter(at_moving_step & in_local)
    else:
        moving = scoped.filter(at_moving_step)
        surviving = scoped.filter(~at_moving_step.fill_null(False))
    return moving.height > 0 and surviving.height > 0


def _decided_by_the_step(family: Family) -> pl.Expr:
    """True where nothing ahead of ``family``'s branch sets the leg's weight first.

    Null-strict: a missing date, grade, flag or currency yields False, never True.
    """
    long_dated = pl.col("maturity_date") > pl.col("value_date").dt.offset_by(_SHORT_TERM_LIMIT)
    condition = (long_dated & ~pl.col("is_short_term_trade_lc").fill_null(False)).fill_null(False)
    if family.equivalence_outside_gb:
        condition &= (pl.col("country_code") == _UK) | pl.col("is_equivalent_jurisdiction")
    if family.scra_grades is not None:
        condition &= pl.col("scra_grade").is_in(sorted(family.scra_grades))
    if family.foreign_denomination:
        is_uk = pl.col("country_code") == _UK
        in_sterling = pl.col("currency") == _STERLING
        stated_other = pl.col("local_currency").is_not_null() & (
            pl.col("currency") != pl.col("local_currency")
        )
        condition &= (is_uk & ~in_sterling) | (~is_uk & (in_sterling | stated_other))
    return condition.fill_null(False)


def _typed(frame: pl.DataFrame, columns: tuple[str, ...]) -> pl.DataFrame:
    """``frame``'s ``columns`` cast to the leg schema, a missing one as a typed null."""
    return frame.select(
        [
            (pl.col(name) if name in frame.columns else pl.lit(None))
            .cast(_LEG_SCHEMA[name])
            .alias(name)
            for name in columns
        ]
    )


def _leg(
    reference: str,
    entity_type: str,
    country: str,
    step: int | None,
    **overrides: Any,
) -> dict[str, Any]:
    """One synthetic leg: unrated, long-dated, drawn in sterling unless overridden."""
    return {
        "counterparty_reference": reference,
        "entity_type": entity_type,
        "country_code": country,
        "sovereign_cqs": step,
        "local_currency": None,
        "scra_grade": None,
        "is_equivalent_jurisdiction": None,
        "currency": _STERLING,
        "value_date": date(2024, 12, 31),
        "maturity_date": date(2031, 12, 31),
        "is_short_term_trade_lc": False,
    } | overrides


def _frame(rows: list[dict[str, Any]]) -> pl.DataFrame:
    """A synthetic legs frame in ``_unrated_legs``' shape."""
    return pl.DataFrame(rows, schema=_LEG_SCHEMA)
