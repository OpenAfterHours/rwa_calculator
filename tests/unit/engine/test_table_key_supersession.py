"""
P5.42 — a post-ladder step that replaces the whole weight without reading it clears the key.

The table-key census counts a key as REACHED only while the row's output still
depends on it. Measured before this rule: the only registered rows reaching the
unrated PSE / RGLA residuals were defaulted and unsecured, Art. 127 discarded the
residual, and a wrong value at it moved nothing in any of the 71 census runs —
yet the census banked both residuals as covered in both regimes.

These tests pin each superseding step on a frame that carries a key, so each can
fail on its own, and pin the steps that READ the base weight as keeping it:

- Art. 140(2)(a)'s 150% broadcast supersedes; Art. 140(2)(b)'s ``max(rw, 100%)``
  reads the base and keeps it (``risk_weights._apply_obligor_st_contamination_override``).
- Art. 113(6)'s intragroup 0% supersedes on an eligible SA row; an ineligible or
  IRB-routed row keeps its key; a frame that never ran the ladder is untouched
  (``rw_adjustments.apply_intragroup_zero_rw``).
- ``supersede_key`` itself: a NULL predicate keeps the key, exactly as
  ``when(null)`` keeps the weight in the value chain.

The Art. 127 defaulted path is pinned end to end, both regimes, in
``tests/integration/test_sa_table_key_provenance.py``.

References:
- CRR / PS1/26 Art. 140(2)(a)/(b), Art. 113(6), Art. 127
- src/rwa_calc/engine/sa/table_key_provenance.py — "What reached means here"
- IMPLEMENTATION_PLAN.md P5.42
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ApproachType, ReportingBasis
from rwa_calc.domain.table_keys import (
    CRR_ART_116_1_PSE_UNRATED,
    CRR_ART_122_2_CORPORATE_UNRATED,
    NOT_TABLE_KEYED,
    SA_RW_TABLE_KEY,
    table_key_dtype,
)
from rwa_calc.engine.sa.risk_weights import _apply_obligor_st_contamination_override
from rwa_calc.engine.sa.rw_adjustments import apply_intragroup_zero_rw
from rwa_calc.engine.sa.table_key_provenance import supersede_key
from rwa_calc.rulebook import RulepackV0

#: The key every row arrives with — an unrated corporate floored on its sovereign.
_LADDER_KEY = CRR_ART_122_2_CORPORATE_UNRATED.key_id(4)


def _keys(frame: pl.DataFrame) -> list[str | None]:
    return frame[SA_RW_TABLE_KEY].cast(pl.String).to_list()


def _keyed_frame(n: int, **columns: list[Any]) -> pl.DataFrame:
    """``n`` rows weighted 100% on the ladder key, plus the step's own inputs."""
    return pl.DataFrame(
        {
            "risk_weight": [1.0] * n,
            SA_RW_TABLE_KEY: pl.Series([_LADDER_KEY] * n, dtype=table_key_dtype()),
            **columns,
        }
    )


class TestArt1402ObligorContamination:
    """Limb (a) replaces the weight outright; limb (b) floors it, reading it."""

    @pytest.fixture(scope="class")
    def out(self) -> pl.DataFrame:
        frame = _keyed_frame(
            4,
            cqs=pl.Series([None] * 4, dtype=pl.Int8),
            has_own_short_term_ecai=[False] * 4,
            has_short_term_ecai=[False] * 4,
            # (a) 150% | (b) floor | not contaminated | (a) on a guaranteed leg
            obligor_st_150_contamination=[True, False, False, True],
            obligor_st_50_floor=[False, True, False, False],
            is_guaranteed=[False, False, False, True],
            original_maturity_years=[0.2] * 4,
            is_short_term_trade_lc=[False] * 4,
        )
        return _apply_obligor_st_contamination_override(frame.lazy()).collect()

    def test_limb_a_supersedes_the_key_it_does_not_read(self, out: pl.DataFrame) -> None:
        """Arrange: an unsecured target of a 150%-rated obligor. Assert: 150%, no key."""
        assert out["risk_weight"][0] == pytest.approx(1.50)
        assert _keys(out)[0] == NOT_TABLE_KEYED

    def test_limb_b_and_untouched_rows_keep_the_key(self, out: pl.DataFrame) -> None:
        """Limb (b) is ``max(rw, 100%)`` — it reads the base — and the rest are untouched."""
        assert _keys(out)[1:] == [_LADDER_KEY, _LADDER_KEY, _LADDER_KEY]


class TestArt1136IntragroupZero:
    """The 0% is a hard override: it supersedes on the rows it zeroes, nowhere else."""

    @pytest.fixture(scope="class")
    def config(self) -> CalculationConfig:
        return CalculationConfig.crr(
            reporting_date=date(2024, 12, 31),
            reporting_entity="BANK_A",
            reporting_basis=ReportingBasis.INDIVIDUAL,
        )

    def test_an_eligible_sa_row_is_zeroed_and_loses_its_key(
        self, config: CalculationConfig
    ) -> None:
        """Arrange: eligible SA, ineligible SA, eligible IRB. Assert: only the first moves."""
        # Arrange
        frame = _keyed_frame(
            3,
            seniority=["senior"] * 3,
            intragroup_zero_rw_eligible=[True, False, True],
            approach=[ApproachType.SA.value, ApproachType.SA.value, ApproachType.FIRB.value],
        )

        # Act
        out = apply_intragroup_zero_rw(
            frame.lazy(), config, pack=RulepackV0.from_config(config).pack
        ).collect()

        # Assert
        assert out["risk_weight"].to_list() == [0.0, 1.0, 1.0]
        assert _keys(out) == [NOT_TABLE_KEYED, _LADDER_KEY, _LADDER_KEY]

    def test_a_frame_that_never_ran_the_ladder_gains_no_key(
        self, config: CalculationConfig
    ) -> None:
        """The column is genuinely ABSENT here, not a typed null (LESSONS B1's mirror)."""
        # Arrange
        frame = pl.DataFrame(
            {
                "risk_weight": [1.0],
                "seniority": ["senior"],
                "intragroup_zero_rw_eligible": [True],
                "approach": [ApproachType.SA.value],
            }
        )

        # Act
        out = apply_intragroup_zero_rw(
            frame.lazy(), config, pack=RulepackV0.from_config(config).pack
        ).collect()

        # Assert
        assert out["risk_weight"].to_list() == [0.0]
        assert SA_RW_TABLE_KEY not in out.columns


def test_a_null_predicate_keeps_the_key_as_the_value_chain_keeps_the_weight() -> None:
    """``when(null)`` falls through in both chains; only a TRUE predicate supersedes."""
    # Arrange
    site_key = CRR_ART_116_1_PSE_UNRATED.default_id
    frame = pl.DataFrame(
        {
            SA_RW_TABLE_KEY: pl.Series([site_key] * 3, dtype=table_key_dtype()),
            "replaced": [True, None, False],
        }
    )

    # Act
    out = frame.select(supersede_key(pl.col("replaced")))

    # Assert
    assert _keys(out) == [NOT_TABLE_KEYED, site_key, site_key]
