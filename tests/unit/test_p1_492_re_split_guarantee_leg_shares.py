"""
P1.492 — the RE splitter gives each guarantee leg its share of the property, not all of it.

Pipeline position under test:
    CRMProcessor (guarantee split) -> RealEstateSplitter -> SA Calculator

The CRM guarantee split has already divided a guaranteed parent into legs
(``<parent>__G_<guarantor>`` and ``<parent>__REM``, each carrying
``parent_exposure_reference``) when the splitter runs, and every leg inherits the
parent's property value. The splitter now sizes each leg against its share of
that value in proportion to its exposure value. Every allocation branch the
splitter has is positively homogeneous in (EAD, property value) — a min of the
EAD and a fraction of the value, pro-rata shares that are ratios of values, a
prior-charge reduction that is an LTV — so a leg's secured part is EXACTLY its
share of what the whole loan receives.

These tests build the post-CRM frame directly and compare, branch by branch, the
legs of a parent split at 40% / 60% with the same parent unsplit.

References:
- CRR Art. 124(1): the secured part "shall not be greater than the pledged amount
  of the market value"; Art. 125(2)(d) 80%, Art. 126(2)(d) 50% of it.
- PS1/26 Art. 124F(1)(a) / 124H(1)(a): "the part of the exposure up to 55% of the
  value of the property"; 124F(2) / 124H(2) prior charges; Art. 124(4) mixed RE
  pro-rata and its all-or-nothing gate (Art. 124J).
- CRR / PS1/26 Art. 235(1): a guarantee divides the exposure, not the property.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import ERROR_RE_ZERO_EFFECTIVE_CAP
from rwa_calc.engine.re_split import RealEstateSplitter
from tests.fixtures.resolved_bundle import make_crm_bundle

_REPORTING_DATE = date(2026, 12, 31)
_PARENT = "P"
_EAD = 100.0
#: The guarantor leg's and the remainder leg's share of the parent's EAD.
_LEG_SHARES: dict[str, float] = {f"{_PARENT}__G_GX": 0.4, f"{_PARENT}__REM": 0.6}
_SECURED_ROLES = ("secured", "secured_rre", "secured_cre")


def _row(**overrides: Any) -> dict[str, Any]:
    """One SA exposure flagged for the RE split, with every per-component column set."""
    row: dict[str, Any] = {
        "exposure_reference": _PARENT,
        "parent_exposure_reference": _PARENT,
        "counterparty_reference": "CP1",
        "exposure_class": "corporate",
        "approach": "standardised",
        "ead_final": _EAD,
        "provision_allocated": 0.0,
        "re_split_target_class": "residential_mortgage",
        "re_split_mode": "split",
        "re_split_property_type": "residential",
        "re_split_property_value": 0.0,
        "re_split_residential_value": 0.0,
        "re_split_commercial_value": 0.0,
        "re_split_residential_eligible": False,
        "re_split_commercial_eligible": False,
        "re_split_cre_rental_coverage_met": True,
        "re_split_force_other_re": False,
        "is_qualifying_re": None,
        "ltv": None,
        "property_type": None,
        "has_income_cover": False,
        "prior_charge_ltv": 0.0,
        "property_collateral_value": 0.0,
        "residential_collateral_value": 0.0,
        "cp_is_natural_person": True,
        "is_sme": False,
    }
    row.update(overrides)
    return row


def _component_row(*, rre: float, cre: float, **overrides: Any) -> dict[str, Any]:
    """A parent with ``rre`` of residential and ``cre`` of commercial property value."""
    mixed = rre > 0.0 and cre > 0.0
    prop_type = "mixed" if mixed else ("residential" if rre > 0.0 else "commercial")
    return _row(
        re_split_target_class=None
        if mixed
        else ("residential_mortgage" if rre > 0.0 else "commercial_mortgage"),
        re_split_property_type=prop_type,
        re_split_property_value=rre + cre,
        re_split_residential_value=rre,
        re_split_commercial_value=cre,
        re_split_residential_eligible=rre > 0.0,
        re_split_commercial_eligible=cre > 0.0,
        property_collateral_value=rre + cre,
        residential_collateral_value=rre,
        **overrides,
    )


def _crr() -> CalculationConfig:
    return CalculationConfig.crr(reporting_date=_REPORTING_DATE)


def _b31() -> CalculationConfig:
    return CalculationConfig.basel_3_1(reporting_date=_REPORTING_DATE)


#: (branch id, config factory, parent row). Each is one allocation branch of
#: ``splitter._allocation_exprs``; the comment gives the whole loan's secured parts.
_BRANCHES: list[tuple[str, Any, dict[str, Any]]] = [
    # CRR Art. 125(2)(d): min(100, 80% x 100) = 80.
    ("crr_rre", _crr, _component_row(rre=100.0, cre=0.0)),
    # CRR Art. 124(1), conditions attested unmet: up to 100% of the value, 100.
    (
        "crr_rre_non_qualifying",
        _crr,
        _component_row(rre=100.0, cre=0.0, ead_final=120.0, is_qualifying_re=False),
    ),
    # CRR Art. 126(2)(d): min(100, 50% x 100) = 50.
    ("crr_cre", _crr, _component_row(rre=0.0, cre=100.0)),
    # CRR RRE-first sequential: RRE min(100, 40) = 40, CRE min(60, 50) = 50.
    ("crr_mixed_sequential", _crr, _component_row(rre=50.0, cre=100.0)),
    # PS1/26 Art. 124F(1)(a): min(100, 55) = 55.
    ("b31_rre", _b31, _component_row(rre=100.0, cre=0.0)),
    # PS1/26 Art. 124F(2): (55% - 10%) x 100 = 45.
    ("b31_rre_prior_charge", _b31, _component_row(rre=100.0, cre=0.0, prior_charge_ltv=0.10)),
    # PS1/26 Art. 124H(1)(a): min(100, 55) = 55.
    ("b31_cre", _b31, _component_row(rre=0.0, cre=100.0)),
    # PS1/26 Art. 124(4) pro-rata: RRE min(60, 33) = 33, CRE min(40, 22) = 22.
    ("b31_mixed_pro_rata", _b31, _component_row(rre=60.0, cre=40.0)),
    # The same with a prior charge: RRE 0.45 x 80 = 36, CRE 0.45 x 20 = 9.
    (
        "b31_mixed_prior_charge",
        _b31,
        _component_row(rre=80.0, cre=20.0, prior_charge_ltv=0.10),
    ),
    # PS1/26 Art. 124(4) all-or-nothing gate (Art. 124J): uncapped 60 / 40. Its EAD
    # never read the value cap, so only the value and LTV tests were red here.
    (
        "b31_mixed_all_or_nothing",
        _b31,
        _component_row(rre=60.0, cre=40.0, re_split_force_other_re=True),
    ),
]


def _split(rows: list[dict[str, Any]], config: CalculationConfig) -> pl.DataFrame:
    bundle = make_crm_bundle(exposures=pl.DataFrame(rows).lazy())
    return RealEstateSplitter().split(bundle, config).exposures.collect()


def _legs_of(parent: dict[str, Any]) -> list[dict[str, Any]]:
    """The parent divided into a 40% guarantor leg and a 60% remainder leg."""
    return [
        {**parent, "exposure_reference": ref, "ead_final": parent["ead_final"] * share}
        for ref, share in _LEG_SHARES.items()
    ]


def _secured_by_class(df: pl.DataFrame, leg: str) -> dict[str, float]:
    """Secured EAD per target class for the rows split from ``leg``."""
    parts = df.filter(
        (pl.col("split_parent_id") == leg) & pl.col("re_split_role").is_in(_SECURED_ROLES)
    )
    return dict(parts.group_by("exposure_class").agg(pl.col("ead_final").sum()).iter_rows())


@pytest.mark.parametrize(("branch", "config", "parent"), _BRANCHES, ids=[b[0] for b in _BRANCHES])
def test_each_leg_takes_its_share_of_the_whole_loans_secured_parts(
    branch: str, config: Any, parent: dict[str, Any]
) -> None:
    """Leg secured part = leg share x the whole loan's, per component, on every branch."""
    whole = _secured_by_class(_split([parent], config()), _PARENT)
    split = _split(_legs_of(parent), config())

    assert whole, f"{branch}: adequacy - the whole loan has no secured part"
    for leg, share in _LEG_SHARES.items():
        expected = {cls: ead * share for cls, ead in whole.items()}
        assert _secured_by_class(split, leg) == pytest.approx(expected, rel=1e-12), (
            f"{branch}/{leg}"
        )


@pytest.mark.parametrize(("branch", "config", "parent"), _BRANCHES, ids=[b[0] for b in _BRANCHES])
def test_the_legs_claim_the_property_value_once(
    branch: str, config: Any, parent: dict[str, Any]
) -> None:
    """Raw-carrier conservation: the legs' secured parts carry the property value once.

    ``property_collateral_value`` is the value a secured part was sized against;
    before the fix each leg carried all of it, so the legs summed to twice the
    property in every branch and in both regimes.
    """
    split = _split(_legs_of(parent), config())

    claimed = split.filter(pl.col("re_split_role").is_in(_SECURED_ROLES))[
        "property_collateral_value"
    ].sum()

    assert claimed == pytest.approx(parent["re_split_property_value"], rel=1e-12), branch


@pytest.mark.parametrize(("branch", "config", "parent"), _BRANCHES, ids=[b[0] for b in _BRANCHES])
def test_a_legs_secured_ltv_is_the_whole_loans(
    branch: str, config: Any, parent: dict[str, Any]
) -> None:
    """The secured part's LTV is secured / value on the whole loan, not on one leg's EAD."""
    whole = _split([parent], config())
    split = _split(_legs_of(parent), config())

    def _ltv(df: pl.DataFrame) -> dict[str, float]:
        rows = df.filter(pl.col("re_split_role").is_in(_SECURED_ROLES))
        return dict(rows.group_by("exposure_class").agg(pl.col("ltv").first()).iter_rows())

    expected = _ltv(whole)
    for leg in _LEG_SHARES:
        assert _ltv(split.filter(pl.col("split_parent_id") == leg)) == pytest.approx(expected), (
            f"{branch}/{leg}"
        )


@pytest.mark.parametrize("config", [_crr, _b31], ids=["crr", "b31"])
def test_an_unguaranteed_exposure_is_split_as_before(config: Any) -> None:
    """A parent with no legs keeps the whole property: CRR 80, Basel 3.1 55."""
    parent = _component_row(rre=100.0, cre=0.0)
    expected = {"crr": 80.0, "b31": 55.0}["crr" if config is _crr else "b31"]

    split = _split([parent], config())

    assert _secured_by_class(split, _PARENT) == pytest.approx({"residential_mortgage": expected})


@pytest.mark.parametrize("config", [_crr, _b31], ids=["crr", "b31"])
def test_an_empty_leg_is_left_whole_and_raises_no_zero_cap_warning(config: Any) -> None:
    """A remainder leg with no exposure (cover >= E) is not split and is not RE002.

    The guarantor leg is the whole exposure, so it takes the whole property.
    """
    parent = _component_row(rre=100.0, cre=0.0)
    rows = [
        {**parent, "exposure_reference": f"{_PARENT}__G_GX"},
        {**parent, "exposure_reference": f"{_PARENT}__REM", "ead_final": 0.0},
    ]
    expected = {"crr": 80.0, "b31": 55.0}["crr" if config is _crr else "b31"]

    result = RealEstateSplitter().split(
        make_crm_bundle(exposures=pl.DataFrame(rows).lazy()), config()
    )
    df = result.exposures.collect()

    empty = df.filter(pl.col("exposure_reference") == f"{_PARENT}__REM")
    assert empty.height == 1 and empty["re_split_role"].to_list() == [None]
    assert _secured_by_class(df, f"{_PARENT}__G_GX") == pytest.approx(
        {"residential_mortgage": expected}
    )
    assert not any(e.code == ERROR_RE_ZERO_EFFECTIVE_CAP for e in result.crm_errors)


#: A row with exposure value and a zero effective secured cap, per regime: under
#: CRR no eligible property value; under Basel 3.1 a prior charge of 60% of the
#: value, above the Art. 124F(1)(a) 55% (PS1/26 Art. 124F(2) reduces the 55% by it).
_ZERO_CAP_PARENTS: dict[str, tuple[Any, dict[str, Any]]] = {
    "crr": (_crr, _row()),
    "b31": (_b31, _component_row(rre=100.0, cre=0.0, prior_charge_ltv=0.60)),
}


@pytest.mark.parametrize("regime", list(_ZERO_CAP_PARENTS))
def test_a_leg_with_exposure_and_no_cap_still_raises_the_zero_cap_warning(regime: str) -> None:
    """RE002 still fires for a split leg that has exposure value and nothing secured.

    The narrowing excludes only a leg with no exposure value. Here the guarantor
    leg is the whole exposure and the remainder leg is empty, so exactly one row
    counts: the warning must be raised (it is not silenced) and must count one
    exposure (the empty leg is not counted).
    """
    config, parent = _ZERO_CAP_PARENTS[regime]
    rows = [
        {**parent, "exposure_reference": f"{_PARENT}__G_GX"},
        {**parent, "exposure_reference": f"{_PARENT}__REM", "ead_final": 0.0},
    ]

    result = RealEstateSplitter().split(
        make_crm_bundle(exposures=pl.DataFrame(rows).lazy()), config()
    )
    df = result.exposures.collect()

    re002 = [e for e in result.crm_errors if e.code == ERROR_RE_ZERO_EFFECTIVE_CAP]
    assert df.filter(pl.col("re_split_role").is_not_null()).height == 0, "adequacy: no cap"
    assert len(re002) == 1, f"{regime}: {[e.message for e in result.crm_errors]}"
    assert re002[0].message.startswith("1 exposure(s) "), re002[0].message
