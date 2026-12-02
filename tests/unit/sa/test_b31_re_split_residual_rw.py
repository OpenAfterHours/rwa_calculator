"""
Unit tests: the gates of the Basel 3.1 split ``_res`` leg re-weighting (P1.496), and
where a social housing SME takes the higher of its Art. 124L limbs.

Pipeline position:
    RealEstateSplitter -> SACalculator
    (engine/sa/b31_risk_weight_tables.py::with_b31_re_split_residual_rw,
    b31_other_re_rw_expr, b31_residential_rw_expr)

The pipeline test (``tests/integration/test_re_split_residual_art_124l_pipeline.py``)
pins the Art. 124L limbs on the legs the splitter emits. Some gates guard shapes
the splitter does not emit today - a commercial-only residual for a social housing
body (Art. 124H(3) takes such a loan whole) and a mixed residential + commercial
parent - and the table-key record is not on the results ledger, so they are pinned
here on hand-built legs, through the function itself.

Rule text relied on (verbatim, ``ps126app1.pdf`` pp. 47-58):
- Art. 124L(1)(a): "for an exposure to a natural person or persons that is not an
  exposure to an SME, 75%"; (b): "for an exposure to an SME that would meet the
  qualifying conditions for a retail exposure if Article 123(2) was disapplied,
  75%"; (c): "for an exposure to an SME that does not satisfy the criteria in point
  (b) of this paragraph, 85%"; (d): "for residential real estate exposures that are
  social housing exposures ..., the higher of: (i) 75%; and (ii) the risk weight
  that would be assigned to an unsecured exposure to that counterparty"; (e): "for
  exposures to other counterparties, the risk weight that would be assigned to an
  unsecured exposure to that counterparty".
- Art. 123(1)(b): an exposure to an SME is a retail exposure if "(ii) the total
  amount ... does not exceed GBP 880,000; and (iii) the exposure is one of a
  significant number of exposures with similar characteristics" - the limit is
  ``qualifies_as_retail``, the pool ``cp_is_managed_as_retail``.
- Art. 124J(3): a non-qualifying commercial exposure takes "the higher of: (a) 60%;
  and (b) the risk weight of the counterparty in accordance with Article 124L."
- Art. 133(5): a subordinated debt instrument takes 150%.

Art. 124L states no precedence between limbs (b)/(c) and (d); a social housing body
that is an SME takes the higher of the two on a residential exposure (the reading
P1.496 takes - no limb puts it below the rule). Limb (d)(ii) reads "the risk weight
that would be assigned to an unsecured exposure to that counterparty", so the higher-of
needs that weight: the ``_res`` leg's chain weight, the ``re_obligor_unsecured_rw``
carrier on a re-classed leg, or a rated corporate-class row's CQS join (Art. 122(2)
Table 6 at the obligor's own CQS) outside the retail conditions. A whole loan in a
mortgage class (an Art. 147(5) ``retail_mortgage``) has none of them - its counterparty
weight column is the 100% null-fill - so there the SME limb stands (P1.496 review F1).

References:
- PS1/26 Art. 123(1)(b), 124F(1)(b), 124J(2)-(3), 124L(1)(a)-(e), 133(5)
- engine/sa/table_key_provenance.py::supersede_key (P5.42)
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.domain.table_keys import (
    B31_ART_122_2_CORPORATE,
    NOT_TABLE_KEYED,
    SA_RW_TABLE_KEY,
    table_key_dtype,
)
from rwa_calc.engine.sa.b31_risk_weight_tables import (
    b31_other_re_rw_expr,
    b31_residential_rw_expr,
    with_b31_re_split_residual_rw,
)
from rwa_calc.engine.sa.re_obligor_rw import RE_OBLIGOR_UNSECURED_RW_COL
from rwa_calc.rulebook.resolve import resolve

_B31 = resolve("b31", date(2027, 3, 31))
_NATURAL_PERSON = float(_B31.scalar("b31_rre_residual_rw_natural_person"))
_RETAIL_SME = float(_B31.scalar("b31_rre_residual_rw_retail_sme"))
_OTHER_SME = float(_B31.scalar("b31_rre_residual_rw_other_sme"))
_SOCIAL_HOUSING_FLOOR = float(_B31.scalar("b31_rre_residual_rw_social_housing_floor"))
_CRE_FLOOR = float(_B31.scalar("b31_other_re_cre_floor_rw"))
_RRE_SECURED_RW = float(_B31.scalar("b31_residential_general_secured_rw"))
_SECURED_RATIO = float(_B31.scalar("b31_residential_general_max_secured_ratio"))
_CORPORATE_RW = {k: float(v) for k, v in _B31.lookup("b31_corporate_risk_weights").entries.items()}
#: Art. 122(2): an unrated corporate, the CQS join of an unrated SME's corporate row.
_UNRATED_CORPORATE_RW = _CORPORATE_RW[None]
#: Art. 123: regulatory retail, the unsecured weight of an SME within the retail conditions.
_RETAIL_RW = float(_B31.scalar("retail_risk_weight"))
#: The class weight the chain priced the leg at: a CQS 1 corporate's 20%.
_CLASS_RW = _CORPORATE_RW[1]
#: Art. 133(5): subordinated debt.
_SUB_DEBT_RW = float(_B31.scalar("b31_subordinated_debt_rw"))
#: The table key the chain read for that 20%.
_LADDER_KEY = B31_ART_122_2_CORPORATE.key_id(1)


def _leg(**overrides: Any) -> dict[str, Any]:
    """A CQS 1 corporate ``_res`` leg of a qualifying residential split, priced at 20%."""
    row: dict[str, Any] = {
        "exposure_class": "corporate",
        "re_split_role": "residual",
        "re_split_property_type": "residential",
        "is_qualifying_re": True,
        "cp_is_natural_person": False,
        "is_sme": False,
        "qualifies_as_retail": False,
        "cp_is_managed_as_retail": False,
        "cp_is_social_housing": False,
        "seniority": "senior",
        "risk_weight": _CLASS_RW,
        SA_RW_TABLE_KEY: _LADDER_KEY,
    }
    row.update(overrides)
    return row


def _run(*rows: dict[str, Any]) -> pl.DataFrame:
    frame = pl.DataFrame(list(rows)).with_columns(pl.col(SA_RW_TABLE_KEY).cast(table_key_dtype()))
    uc = pl.col("exposure_class").str.to_uppercase()
    return with_b31_re_split_residual_rw(frame.lazy(), uc).collect()


def _weigh(*rows: dict[str, Any]) -> list[float]:
    return _run(*rows)["risk_weight"].to_list()


class TestSocialHousingLimbIsResidentialOnly:
    """Art. 124L(1)(d) covers residential real estate exposures only."""

    @pytest.mark.parametrize(
        ("parent_property", "expected_rw"),
        [
            ("residential", _SOCIAL_HOUSING_FLOOR),  # (d)(i): max(75%, 20%)
            ("mixed", _SOCIAL_HOUSING_FLOOR),  # part residential: (d) on all of it
            ("commercial", _CLASS_RW),  # (e): the unsecured weight
        ],
    )
    def test_limb_d_gate(self, parent_property: str, expected_rw: float) -> None:
        # Arrange
        leg = _leg(cp_is_social_housing=True, re_split_property_type=parent_property)

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(expected_rw)


class TestArt124j3FloorOnNonQualifyingCommercial:
    """Art. 124J(3): max(60%, Art. 124L) where the parent is commercial and non-qualifying."""

    @pytest.mark.parametrize(
        ("parent_property", "qualifying", "expected_rw"),
        [
            ("commercial", False, _CRE_FLOOR),  # max(60%, 20%)
            ("mixed", False, _CRE_FLOOR),  # part commercial: the floor on all of it
            ("commercial", True, _CLASS_RW),  # Art. 124H(1)(b): no floor
            ("residential", False, _CLASS_RW),  # Art. 124J(2): no floor
            ("commercial", None, _CLASS_RW),  # null reads as qualifying
        ],
    )
    def test_floor_gate(
        self, parent_property: str, qualifying: bool | None, expected_rw: float
    ) -> None:
        # Arrange
        leg = _leg(re_split_property_type=parent_property, is_qualifying_re=qualifying)

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(expected_rw)


class TestSmeRetailLimbNeedsTheRetailConditions:
    """Art. 124L(1)(b) needs Art. 123(1)(b)(ii) (the limit) AND (iii) (a retail pool)."""

    @pytest.mark.parametrize(
        ("within_limit", "in_pool", "expected_rw"),
        [
            (True, True, _RETAIL_SME),  # (b)
            (True, False, _OTHER_SME),  # (c): fails (iii)
            (False, True, _OTHER_SME),  # (c): fails (ii)
            (True, None, _OTHER_SME),  # (c): an unknown pool is not a pool
        ],
    )
    def test_sme_limb(self, within_limit: bool, in_pool: bool | None, expected_rw: float) -> None:
        # Arrange: a CQS 5 SME, so neither limb is the class weight (150%).
        leg = _leg(
            is_sme=True,
            qualifies_as_retail=within_limit,
            cp_is_managed_as_retail=in_pool,
            risk_weight=_CORPORATE_RW[5],
        )

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(expected_rw)


class TestSmeLimbsComeBeforeTheNaturalPersonLimb:
    """Art. 124L(1)(a) is for a natural person 'that is not an exposure to an SME'."""

    @pytest.mark.parametrize(
        ("is_sme", "in_pool", "expected_rw"),
        [
            (False, False, _NATURAL_PERSON),  # (a)
            (True, True, _RETAIL_SME),  # (b): 75%, the same figure
            (True, False, _OTHER_SME),  # (c), not (a)
        ],
    )
    def test_natural_person_sme(self, is_sme: bool, in_pool: bool, expected_rw: float) -> None:
        # Arrange
        leg = _leg(
            cp_is_natural_person=True,
            is_sme=is_sme,
            qualifies_as_retail=True,
            cp_is_managed_as_retail=in_pool,
        )

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(expected_rw)


class TestSocialHousingSmeTakesTheHigherLimb:
    """A social housing SME meets (b)/(c) and, on residential property, (d): the higher."""

    @pytest.mark.parametrize(
        ("parent_property", "chain_rw", "in_pool", "expected_rw"),
        [
            ("residential", _CORPORATE_RW[5], False, _CORPORATE_RW[5]),  # (d)(ii) over (c)
            ("residential", _CORPORATE_RW[1], False, _OTHER_SME),  # (c) 85% over (d)(i) 75%
            # A pooled SME's chain weight is the ladder's SME retail 75% whatever its
            # rating (LESSONS C11(c)): (b) and (d) agree at 75%.
            ("residential", _RETAIL_RW, True, _SOCIAL_HOUSING_FLOOR),
            ("commercial", _CORPORATE_RW[5], False, _OTHER_SME),  # (d) does not apply: (c)
        ],
    )
    def test_overlap(
        self, parent_property: str, chain_rw: float, in_pool: bool, expected_rw: float
    ) -> None:
        # Arrange
        leg = _leg(
            cp_is_social_housing=True,
            is_sme=True,
            qualifies_as_retail=True,
            cp_is_managed_as_retail=in_pool,
            re_split_property_type=parent_property,
            risk_weight=chain_rw,
        )

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(expected_rw)


def _whole_loan(**overrides: Any) -> dict[str, Any]:
    """A social housing SME's unsplit residential loan whose CQS join is the 100% null-fill."""
    row: dict[str, Any] = {
        "ltv": 0.90,
        "has_income_cover": False,
        "prior_charge_ltv": 0.0,
        "property_type": "residential",
        "cp_is_natural_person": False,
        "is_sme": True,
        "qualifies_as_retail": True,
        "cp_is_managed_as_retail": True,
        "cp_is_social_housing": True,
        "_cqs_risk_weight": 1.0,
    }
    row.update(overrides)
    return row


#: Columns the pipeline always carries that the Basel 3.1 loan-split weight reads: the
#: ranked-charge shares (``hierarchy/enrich.py``), the split role and the property values
#: (``re_split``) and the exposure value. Null here (an unsplit row with no prior charge),
#: so the split share is the 55% cap over the row's own LTV.
_RANKED_CHARGE_COLUMNS = (
    "external_prior_charge_ltv",
    "own_prior_charge_ltv",
    "external_pari_passu_ltv",
    "residential_collateral_value_uncapped",
    "commercial_collateral_value_uncapped",
    "ead_final",
)


def _whole_loan_rw(expr: pl.Expr, **overrides: Any) -> float:
    frame = pl.DataFrame(
        [
            {
                **dict.fromkeys(_RANKED_CHARGE_COLUMNS),
                "re_split_role": None,
                **_whole_loan(**overrides),
            }
        ],
        schema_overrides={
            "re_split_role": pl.String,
            "_cqs_risk_weight": pl.Float64,
            RE_OBLIGOR_UNSECURED_RW_COL: pl.Float64,
            "cqs": pl.Int8,
            **dict.fromkeys(_RANKED_CHARGE_COLUMNS, pl.Float64),
        },
    )
    return float(frame.select(expr.alias("rw"))["rw"][0])


class TestSocialHousingSmeHigherOfNeedsTheObligorsOwnWeight:
    """Limb (d)(ii) needs the obligor's unsecured weight; the 100% null-fill is not it (F1)."""

    @pytest.mark.parametrize(
        ("in_pool", "carried_rw", "expected_rw"),
        [
            (True, None, _RETAIL_SME),  # no carrier: (b), not max(75%, the 100% fill)
            (False, None, _OTHER_SME),  # no carrier: (c), not the 100% fill
            (False, _CORPORATE_RW[5], _CORPORATE_RW[5]),  # carrier: (d)(ii) 150% over (c)
            (False, _CORPORATE_RW[1], _OTHER_SME),  # carrier: (c) 85% over (d)(i) 75%
            (True, _RETAIL_SME, _RETAIL_SME),  # carrier: (b) and (d) agree at 75%
        ],
    )
    def test_art_124j_2_route(
        self, in_pool: bool, carried_rw: float | None, expected_rw: float
    ) -> None:
        # Act: Art. 124J(2), a non-qualifying residential exposure weighed whole.
        rw = _whole_loan_rw(
            b31_other_re_rw_expr(),
            cp_is_managed_as_retail=in_pool,
            **{RE_OBLIGOR_UNSECURED_RW_COL: carried_rw},
        )

        # Assert
        assert rw == pytest.approx(expected_rw)

    @pytest.mark.parametrize(("in_pool", "residual_rw"), [(True, _RETAIL_SME), (False, _OTHER_SME)])
    def test_art_124f_whole_loan(self, in_pool: bool, residual_rw: float) -> None:
        # Arrange: 900k on a 1m property - 55/90 at 20%, the rest at the SME limb.
        share = _SECURED_RATIO / 0.90
        expected = share * _RRE_SECURED_RW + (1.0 - share) * residual_rw

        # Act: Art. 124F(1), the qualifying residential exposure blended whole.
        rw = _whole_loan_rw(b31_residential_rw_expr(), cp_is_managed_as_retail=in_pool)

        # Assert: (b) 0.413889 pooled - not the higher-of's 0.511111 on the 100% fill.
        assert rw == pytest.approx(expected)


class TestSocialHousingSmeHigherOfReadsARatedCorporateJoin:
    """Art. 124J(2) on a corporate-class row: the CQS join is (d)(ii)'s weight if rated.

    Review F1 of P1.496. On a corporate-class row the join is Art. 122(2) Table 6 at the
    obligor's own CQS - for a rated SME outside the retail conditions, its unsecured
    weight - so (c) and (d) both apply and the higher binds, as the SA split of the same
    loan takes through the carrier. The join is not that weight for an unrated SME (the
    unrated corporate 100% against its own 85%), for one within the retail conditions (the
    Art. 123 regulatory retail 75%), or on a mortgage-class row (the 100% null-fill); there
    the SME limb stands. Each case flips one clause of the gate. The pipeline pins
    (``TestIrbRowsAreNotSplit``, ``TestUnvaluedPropertySocialHousingSme``) reach every
    clause but the class one, which no pipeline row isolates: a mortgage-class SME row with
    no carrier is an Art. 147(5) re-class, which needs the retail pool.
    """

    @pytest.mark.parametrize(
        ("exposure_class", "cqs", "join_rw", "in_pool", "expected_rw"),
        [
            ("corporate_sme", 5, _CORPORATE_RW[5], False, _CORPORATE_RW[5]),  # (d)(ii) 150%
            ("corporate_sme", 4, _CORPORATE_RW[4], False, _CORPORATE_RW[4]),  # (d)(ii) 100%
            ("corporate_sme", 1, _CORPORATE_RW[1], False, _OTHER_SME),  # (c) 85% over 75%
            ("corporate_sme", None, _UNRATED_CORPORATE_RW, False, _OTHER_SME),  # unrated: (c)
            ("corporate_sme", 5, _CORPORATE_RW[5], True, _RETAIL_SME),  # retail: (b)
            ("retail_mortgage", 5, 1.0, False, _OTHER_SME),  # no join: (c)
        ],
    )
    def test_art_124j_2_route(
        self,
        exposure_class: str,
        cqs: int | None,
        join_rw: float,
        in_pool: bool,
        expected_rw: float,
    ) -> None:
        # Act: Art. 124J(2), a non-qualifying residential exposure weighed whole, no carrier.
        rw = _whole_loan_rw(
            b31_other_re_rw_expr(),
            exposure_class=exposure_class,
            cqs=cqs,
            _cqs_risk_weight=join_rw,
            cp_is_managed_as_retail=in_pool,
        )

        # Assert
        assert rw == pytest.approx(expected_rw)


class TestTableKeyIsSupersededOnlyByAFixedWeight:
    """A fixed (a)-(c) weight does not read the class weight, so its table key goes (P5.42)."""

    @pytest.mark.parametrize(
        ("overrides", "expected_key"),
        [
            ({"cp_is_natural_person": True}, NOT_TABLE_KEYED),  # (a)
            ({"is_sme": True, "qualifies_as_retail": True}, NOT_TABLE_KEYED),  # (c)
            (  # (c) with the Art. 124J(3) 60% floor: still does not read the key
                {"is_sme": True, "re_split_property_type": "commercial", "is_qualifying_re": False},
                NOT_TABLE_KEYED,
            ),
            ({"cp_is_social_housing": True}, _LADDER_KEY),  # (d): max(75%, the weight)
            ({}, _LADDER_KEY),  # (e): the weight itself
            ({"cp_is_social_housing": True, "is_sme": True}, _LADDER_KEY),  # (c)/(d) overlap
            ({"re_split_role": "secured", "cp_is_natural_person": True}, _LADDER_KEY),
        ],
    )
    def test_key(self, overrides: dict[str, Any], expected_key: str) -> None:
        # Arrange
        leg = _leg(**overrides)

        # Act
        out = _run(leg)

        # Assert
        assert out[SA_RW_TABLE_KEY].cast(pl.String).to_list() == [expected_key]


class TestRowsThatKeepTheChainWeight:
    """Only a split's residual leg is re-weighted, and never a subordinated debt instrument."""

    @pytest.mark.parametrize("role", ["secured", "whole", None])
    def test_other_roles_untouched(self, role: str | None) -> None:
        # Arrange: a natural person, so the residual limb would give 75%.
        leg = _leg(re_split_role=role, cp_is_natural_person=True)

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(_CLASS_RW)

    def test_subordinated_debt_keeps_art_133_5(self) -> None:
        # Arrange: an SME whose residual limb would give 85%.
        leg = _leg(seniority="subordinated", is_sme=True, risk_weight=_SUB_DEBT_RW)

        # Act
        out = _run(leg)

        # Assert
        assert out["risk_weight"][0] == pytest.approx(_SUB_DEBT_RW)
        assert out[SA_RW_TABLE_KEY].cast(pl.String)[0] == _LADDER_KEY

    def test_frame_without_split_columns_is_untouched(self) -> None:
        # Arrange: a frame that never passed the splitter.
        leg = _leg(cp_is_natural_person=True)
        for column in ("re_split_role", "re_split_property_type", "is_qualifying_re"):
            del leg[column]

        # Act
        (rw,) = _weigh(leg)

        # Assert
        assert rw == pytest.approx(_CLASS_RW)
