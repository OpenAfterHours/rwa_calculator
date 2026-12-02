"""
Slotting Calculator for Specialised Lending RWA and Expected Loss.

Implements CRR Art. 153(5) for supervisory slotting approach (risk weights)
and CRR Art. 158(6) Table B for expected loss rates.

Pipeline position:
    CRMProcessor -> SlottingCalculator -> Aggregation

Key responsibilities:
- Map slotting categories to risk weights (Art. 153(5))
- Map slotting categories to expected loss rates (Art. 158(6) Table B)
- Handle HVCRE (High Volatility Commercial Real Estate) distinction
- Handle maturity-based splits (CRR: <2.5yr / >=2.5yr, mandatory Table 1 rows;
  Basel 3.1: Table A column A/C only on the firm's Art. 153(5)(d) election,
  ``CalculationConfig.slotting_short_maturity_election``, else column B/D)
- Calculate RWA = EAD x RW
- Apply supporting factors (CRR Art. 501/501a: SME + infrastructure)
- Calculate EL = EL_rate x EAD
- Compute EL shortfall/excess for T2 credit cap and CET1/T2 deductions
- Build audit trail of calculations

Specialised Lending Types:
- Project Finance (PF)
- Object Finance (OF)
- Commodities Finance (CF)
- Income-Producing Real Estate (IPRE)
- High Volatility Commercial Real Estate (HVCRE)

References:
- CRR Art. 153(5): Supervisory slotting approach (Tables 1 & 2)
- CRR Art. 147(8): Specialised lending definition
- CRR Art. 158(6), Table B: Expected loss rates for slotting
- CRR Art. 159: EL shortfall/excess treatment
- CRR Art. 501a: Infrastructure supporting factor (0.75)
- BCBS CRE33: Basel 3.1 specialised lending slotting
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import CalculationError
from rwa_calc.engine.slotting.transforms import (
    apply_el_rates,
    apply_guarantee_substitution,
    apply_slotting_adjustments,
    apply_slotting_weights,
    calculate_rwa,
    compute_el_shortfall_excess,
    prepare_columns,
    zero_covered_expected_loss,
)
from rwa_calc.engine.supporting_factors import SupportingFactorCalculator
from rwa_calc.rulebook import RulepackV0

if TYPE_CHECKING:
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)


class SlottingCalculator:
    """
    Calculate RWA using supervisory slotting approach for specialised lending.

    Implements SlottingCalculatorProtocol for CRR Art. 153(5).

    The slotting approach maps exposures to five categories with framework-specific weights:

    UK CRR (Art. 153(5)) — single table, weights depend on maturity (>=2.5yr shown):
    - All SL (HVCRE flag ignored): Strong=70%, Good=90%, Satisfactory=115%, Weak=250%, Default=0%
    Note: The EU CRR HVCRE Table 2 was not onshored into UK CRR, so is_hvcre
    is preserved for audit but does not change the risk weight under CRR.

    Basel 3.1 (PRA PS1/26 Art. 153(5) Table A, column B/D default per (c)):
    - All SL (incl. PF pre-op): Strong=70%, Good=90%, Satisfactory=115%, Weak=250%, Default=0%
    - HVCRE: Strong=95%, Good=120%, Satisfactory=140%, Weak=250%, Default=0%
    Column A/C (Strong 50% / Good 70%; HVCRE 70% / 95%) applies to a leg with
    < 2.5 years to maturity only on the firm's Art. 153(5)(d) election.
    Note: PRA did not adopt the BCBS CRE33 separate pre-operational PF table.

    Usage:
        calculator = SlottingCalculator()
        result = calculator.calculate_branch(exposures, config)
    """

    def __init__(self) -> None:
        """Initialize slotting calculator."""

    @cites("CRR Art. 153(5)")
    def calculate_branch(
        self,
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        *,
        errors: list[CalculationError] | None = None,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """
        Calculate Slotting RWA and Expected Loss on pre-filtered slotting-only rows.

        Computes risk weights (Art. 153(5)), RWA, supporting factors (Art. 501/501a),
        expected loss rates (Art. 158(6) Table B), and EL shortfall/excess for the
        portfolio EL summary.

        Args:
            exposures: Pre-filtered slotting rows only
            config: Calculation configuration
            errors: Optional error accumulator for data quality warnings

        Returns:
            LazyFrame with slotting RWA, expected_loss, el_shortfall, el_excess
        """
        exposures = (
            exposures.pipe(prepare_columns, config)
            .pipe(apply_slotting_weights, config, pack=pack)
            # RWSM (Art. 235(1)): the covered __G_ leg takes the guarantor's
            # SA RW when beneficial — BEFORE calculate_rwa (so rwa reflects
            # the substituted RW) and BEFORE supporting factors / the floor
            # (the F8 guarantee_benefit_rw snapshot basis).
            .pipe(apply_guarantee_substitution, config, pack=pack)
            .pipe(calculate_rwa)
        )

        # Apply supporting factors (CRR Art. 501/501a) — same pattern as IRB
        exposures = self._apply_supporting_factors(exposures, config, errors=errors, pack=pack)

        exposures = (
            exposures.pipe(apply_el_rates, config, pack=pack)
            # Art. 235(1A): the substituted covered part carries no slotting
            # EL — zero it before the Art. 159 shortfall pool sees it.
            .pipe(zero_covered_expected_loss, config, pack=pack)
            .pipe(apply_slotting_adjustments, config, pack=pack)
            .pipe(compute_el_shortfall_excess, errors=errors)
        )

        # Standardize output for aggregator
        schema = exposures.collect_schema()
        rwa_col = "rwa_final" if "rwa_final" in schema.names() else "rwa"
        return exposures.with_columns(
            pl.col("approach").alias("approach_applied"),
            pl.col(rwa_col).alias("rwa_final"),
        )

    def _apply_supporting_factors(
        self,
        exposures: pl.LazyFrame,
        config: CalculationConfig,
        *,
        errors: list[CalculationError] | None = None,
        pack: ResolvedRulepack | None = None,
    ) -> pl.LazyFrame:
        """
        Apply SME and infrastructure supporting factors (CRR Art. 501/501a).

        Infrastructure project finance in slotting can qualify for the 0.75
        infrastructure supporting factor. Under Basel 3.1, supporting factors
        are disabled.

        Args:
            exposures: Exposures with rwa computed
            config: Calculation configuration
            errors: Optional error accumulator for data quality warnings

        Returns:
            Exposures with supporting factors applied
        """
        resolved_pack = pack if pack is not None else RulepackV0.from_config(config).pack
        if not resolved_pack.feature("supporting_factors"):
            return exposures.with_columns(pl.lit(1.0).alias("supporting_factor"))

        # Rename rwa to rwa_pre_factor for the SupportingFactorCalculator
        exposures = exposures.with_columns(pl.col("rwa").alias("rwa_pre_factor"))

        sf_calc = SupportingFactorCalculator()
        exposures = sf_calc.apply_factors(exposures, config, errors=errors, pack=resolved_pack)

        # Update rwa and rwa_final with post-factor values
        if "rwa_post_factor" in exposures.collect_schema().names():
            exposures = exposures.with_columns(
                pl.col("rwa_post_factor").alias("rwa"),
                pl.col("rwa_post_factor").alias("rwa_final"),
            )

        return exposures


def create_slotting_calculator() -> SlottingCalculator:
    """
    Create a slotting calculator instance.

    Returns:
        SlottingCalculator ready for use
    """
    return SlottingCalculator()
