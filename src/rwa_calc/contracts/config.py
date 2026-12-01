"""
Configuration contracts for RWA calculator.

Provides immutable configuration dataclasses for dual-framework support:
- OutputFloorConfig: 72.5% output floor (Basel 3.1 only)
- CalculationConfig: Master configuration with factory methods

Regulatory VALUES (PD/LGD floors, supporting factors, monetary thresholds, ...)
live in the rulepack (rwa_calc.rulebook), not here — RunConfig carries firm
inputs and elections only (Phase 5).

Factory methods .crr() and .basel_3_1() provide self-documenting
configuration that automatically sets correct values for each framework.
"""

from __future__ import annotations

import dataclasses
import inspect
import warnings
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from watchfire import cites

from rwa_calc.domain.enums import (
    AIRBCollateralMethod,
    ApproachType,
    CRMCollateralMethod,
    ExposureClass,
    InstitutionType,
    PermissionMode,
    RegulatoryFramework,
    ReportingBasis,
)

if TYPE_CHECKING:
    from types import CodeType

# Type alias for Polars collection engine
PolarsEngine = Literal["cpu", "gpu", "streaming"]

# The two PS1/26 Art. 122 investment-grade elections the deprecated
# ``use_investment_grade_assessment`` alias stands in for when left unstated
# (P1.475): the Art. 122(6) SA permission and the Art. 122(8)(b) floor election.
_INVESTMENT_GRADE_ELECTIONS: tuple[str, str] = (
    "sa_investment_grade_permission",
    "output_floor_investment_grade_election",
)

# The default of the S-TREA SA funded-CRM election (``OutputFloorConfig.
# recognise_sa_funded_crm``; PS1/26 Art. 108(1), 111(3), 191A(2)). OWNER
# DECISION (P1.474, 2026-11-30): True for every SA CRM method — S-TREA recognises
# SA funded CRM on IRB / slotting rows as the firm's SA book does, the RWA-reducing
# state. Every default below reads this one line, so flipping it is a one-line
# change.
_DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM: bool = True

# Source files of the frames that build a config — this module (factories,
# ``__post_init__``, ``with_fx_rate``) and ``dataclasses`` (``replace``) — which a
# construction-time warning skips to land on the caller's own line.
_CONSTRUCTION_FILES: frozenset[str] = frozenset({__file__, dataclasses.__file__})

# Regime identifier ("crr" | "b31") → the legacy RegulatoryFramework enum. The
# regime is carried on RunConfig as the ``regime_id`` string (Phase 5 S11e); the
# ``framework`` property derives the enum from it for the enum-typed read sites.
_REGIME_ID_TO_FRAMEWORK = {
    "crr": RegulatoryFramework.CRR,
    "b31": RegulatoryFramework.BASEL_3_1,
}


@dataclass(frozen=True)
class OutputFloorConfig:
    """
    Output floor configuration for Basel 3.1.

    The output floor (CRE99.1-8, PS1/26 Ch.12) requires IRB RWAs
    to be at least 72.5% of the equivalent SA RWAs.

    Not applicable under CRR.

    Entity-type carve-outs (Art. 92 para 2A):
        The floor applies only to specific (institution_type, reporting_basis)
        combinations. When institution_type and reporting_basis are set, the
        ``is_floor_applicable()`` method checks Art. 92 para 2A rules. When
        not set (None), the floor defaults to applicable if enabled — backward
        compatible with existing configurations.

    Art. 92 para 2A applicability:
        (a)(i)   stand-alone UK institution on individual basis → FLOOR
        (a)(ii)  ring-fenced body on sub-consolidated basis → FLOOR
        (a)(iii) non-international-subsidiary CRR consolidation entity
                 on consolidated basis → FLOOR
        (b)      non-ring-fenced on sub-consolidated basis → EXEMPT
        (c)      ring-fenced body at individual level / non-stand-alone → EXEMPT
        (d)      international subsidiary → EXEMPT

    Art. 92 para 5 optionality:
        Transitional floor rates (60/65/70%) are permissive — institutions
        may voluntarily apply the full 72.5% from day one.

    Art. 122(8) corporate SA treatment for S-TREA:
        For the unrated corporates an IRB institution weights under the IRB
        Approach, S-TREA uses either Art. 122(8)(a) 100% or Art. 122(8)(b) the
        Art. 122(6) 65% / 135% split from the firm's own investment-grade
        assessment ((b) needs notice to the PRA, not permission). The choice is
        ``CalculationConfig.output_floor_investment_grade_election`` — separate
        from the Art. 122(6) SA permission — and flows to the SA calculator's
        unified path, which produces ``sa_rwa`` for the floor.
    """

    enabled: bool = False
    floor_percentage: Decimal = Decimal("0.725")  # 72.5%
    transitional_start_date: date | None = None
    transitional_end_date: date | None = None
    transitional_floor_schedule: dict[date, Decimal] = field(default_factory=dict)
    institution_type: InstitutionType | None = None
    reporting_basis: ReportingBasis | None = None

    # OF-ADJ capital-tier inputs (Art. 92 para 2A)
    # These are institution-level capital parameters that cannot be derived
    # from exposure-level data.  When all are zero (default), OF-ADJ = 0
    # and the floor formula simplifies to max(U-TREA, x * S-TREA).
    gcra_amount: float = 0.0
    """General credit risk adjustments, gross of tax effects.
    Capped internally at 1.25% of the paragraph-3A risk-weighted exposure amounts
    (the whole book's credit and CCR RWEA at its standardised value, Art. 378 DvP
    settlement lines excluded) per Art. 92 para 2A."""
    sa_t2_credit: float = 0.0
    """Art. 62(c) SA T2 credit for general credit risk adjustments."""
    art_40_deductions: float = 0.0
    """Art. 40 additional CET1 deductions (supervisory add-on beyond Art. 36(1)(d))."""

    # Firm election (Art. 92 para 5): voluntarily apply the full 72.5% floor from
    # day one rather than the transitional phase-in. Engine-read (Phase 5 S11e-v1)
    # alongside the pack output-floor percentages (output_floor_pct Schedule +
    # output_floor_pct_full scalar). The floor_percentage / transitional_* fields
    # below remain for the config-side get_floor_percentage method until the
    # S11e carve deletes them.
    skip_transitional: bool = False

    # Firm election (PS1/26 Art. 108(1) "may take into account credit risk
    # mitigation", Art. 111(3) "may be amended", Art. 191A(2) "chooses to take into
    # account"): whether the S-TREA leg of an IRB / slotting LOAN-BOOK row (Art.
    # 111(3)'s scope: "not in scope of paragraph 2 or 2A") recognises SA funded
    # credit protection. True follows the firm's own SA CRM method
    # (``crm_collateral_method``) on every funded route such a row can take, at
    # once — the Comprehensive Method's E* (which carries Art. 219 on-balance-
    # sheet netting), the Simple Method's Art. 222 substitution, the Art. 232(2)
    # life-insurance mapping, and on a SLOTTING row the Art. 232(1) third-party-
    # deposit substitution (an F-IRB / A-IRB row never has one to recognise:
    # ``engine/crm/third_party_deposit.py`` zeroes its deposit value upstream, so
    # S-TREA prices that row unmitigated, conservatively, in either state) — as
    # Annex II OF 08.01 col 0275 reports it ("after taking into account ... all
    # credit risk mitigants"). False prices S-TREA on the unmitigated Art. 111(1)
    # exposure value of those rows: conservative, and RWA-INCREASING against True
    # wherever the floor binds. Neither state reaches a derivative or SFT row
    # (Art. 111(2) / (2A)): its S-TREA leg is the CCR-Part exposure value its own
    # capital uses, an SFT's including the collateral of the SFT method the firm
    # chose. Where pooled collateral is shared, S-TREA keeps the IRB run's
    # allocation of it (docs/specifications/basel31/output-floor.md, "Known
    # residuals"). Engine-read by ``engine/crm/sa_equivalent.py`` and
    # ``engine/sa/calculator.py``; inert under CRR, where the ``output_floor`` pack
    # Feature is off (P1.474).
    recognise_sa_funded_crm: bool = _DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM

    # Art. 92 para 2A(a): combinations where the output floor applies
    _FLOOR_APPLICABLE_COMBINATIONS: frozenset[tuple[InstitutionType, ReportingBasis]] = field(
        default=frozenset(
            {
                (InstitutionType.STANDALONE_UK, ReportingBasis.INDIVIDUAL),
                (InstitutionType.RING_FENCED_BODY, ReportingBasis.SUB_CONSOLIDATED),
                (InstitutionType.CRR_CONSOLIDATION_ENTITY, ReportingBasis.CONSOLIDATED),
            }
        ),
        init=False,
        repr=False,
    )

    def is_entity_in_scope(self) -> bool:
        """Art. 92 para 2A(a) entity-scope test, independent of the enabled gate.

        Returns True when the entity type / reporting basis bring the firm into
        output-floor scope — either because they are not set (backward compatible
        default: caller has already determined applicability) or because the
        ``(institution_type, reporting_basis)`` pair is in the Art. 92 para 2A(a)
        applicability set. Returns False for the para 2A(b)-(d) exempt entities.

        This is the firm-election half of :meth:`is_floor_applicable`: the regime
        on/off GATE is sourced from the ``output_floor`` rulepack Feature engine-
        side (Phase 5 S11d), so the engine composes
        ``pack.feature("output_floor") and config.output_floor.is_entity_in_scope()``.
        """
        # Backward compatible: when entity type not specified, default to applicable
        if self.institution_type is None or self.reporting_basis is None:
            return True
        return (self.institution_type, self.reporting_basis) in self._FLOOR_APPLICABLE_COMBINATIONS

    def is_floor_applicable(self) -> bool:
        """Determine if the output floor applies per Art. 92 para 2A.

        Returns True when:
        - Floor is enabled, AND
        - Either institution_type/reporting_basis are not set (backward compatible
          default: assumes user has already determined applicability), OR
        - The (institution_type, reporting_basis) pair is in the Art. 92 para 2A(a)
          applicability set.

        Returns False when:
        - Floor is disabled (CRR), OR
        - The entity is exempt under Art. 92 para 2A(b)-(d): non-ring-fenced
          institutions on sub-consolidated basis, ring-fenced bodies at individual
          level, international subsidiaries.
        """
        return self.enabled and self.is_entity_in_scope()

    def get_floor_percentage(self, calculation_date: date) -> Decimal:
        """Get the applicable floor percentage for a given date.

        Returns 0% if floor is disabled or the calculation date precedes the
        transitional start date (PS1/26: 1 Jan 2027 for UK firms).
        """
        if not self.enabled:
            return Decimal("0.0")

        # Before the transitional period starts, no floor applies
        if self.transitional_start_date and calculation_date < self.transitional_start_date:
            return Decimal("0.0")

        # Check transitional schedule
        if self.transitional_floor_schedule:
            applicable_floor = Decimal("0.0")
            for schedule_date, floor in sorted(self.transitional_floor_schedule.items()):
                if calculation_date >= schedule_date:
                    applicable_floor = floor
            if applicable_floor > Decimal("0.0"):
                return applicable_floor

        return self.floor_percentage

    @classmethod
    def crr(cls) -> OutputFloorConfig:
        """CRR: No output floor."""
        return cls(enabled=False)

    @classmethod
    def basel_3_1(
        cls,
        institution_type: InstitutionType | None = None,
        reporting_basis: ReportingBasis | None = None,
        gcra_amount: float = 0.0,
        sa_t2_credit: float = 0.0,
        art_40_deductions: float = 0.0,
        skip_transitional: bool = False,
        recognise_sa_funded_crm: bool = _DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM,
    ) -> OutputFloorConfig:
        """Basel 3.1 output floor configuration with transitional period.

        Art. 92 para 5 optionality:
            The transitional floor rates (60%/65%/70%) are *permissive*, not
            mandatory. Institutions may voluntarily apply the full 72.5% floor
            from day one by passing ``skip_transitional=True``.  When skipped,
            ``get_floor_percentage()`` returns 72.5% regardless of reporting date.

        Args:
            institution_type: Entity type per Art. 92 para 2A. When set, floor
                applicability is checked against the regulatory carve-outs.
                When None, the floor is assumed applicable (backward compatible).
            reporting_basis: Basis of calculation per Rule 2.2A. Required with
                institution_type for floor applicability determination.
            gcra_amount: General credit risk adjustments for OF-ADJ (Art. 92 para 2A).
            sa_t2_credit: Art. 62(c) SA T2 credit for general CRAs (OF-ADJ input).
            art_40_deductions: Art. 40 additional CET1 deductions (OF-ADJ input).
            skip_transitional: When True, bypass the PRA transitional schedule
                and apply the full 72.5% floor immediately (Art. 92 para 5).
            recognise_sa_funded_crm: Art. 108(1) / 191A firm election — whether
                S-TREA recognises SA funded credit protection on IRB / slotting
                loan-book rows (see the field). True follows the firm's SA CRM
                method; False prices their S-TREA leg unmitigated. The default is
                ``_DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM`` (True, the owner's
                decision of 2026-11-30).
        """
        # PRA PS1/26 Art. 92(5) transitional schedule
        # NOTE: PRA compressed the BCBS 6-year phase-in to 4 years (2027-2030).
        # Art. 92 para 5: institutions "may apply" these rates — they are
        # permissive.  Firms can voluntarily use 72.5% from day one.
        if skip_transitional:
            transitional_schedule: dict[date, Decimal] = {}
        else:
            transitional_schedule = {
                date(2027, 1, 1): Decimal("0.60"),  # 60%
                date(2028, 1, 1): Decimal("0.65"),  # 65%
                date(2029, 1, 1): Decimal("0.70"),  # 70%
                date(2030, 1, 1): Decimal("0.725"),  # 72.5% (fully phased)
            }
        return cls(
            enabled=True,
            floor_percentage=Decimal("0.725"),
            transitional_start_date=None if skip_transitional else date(2027, 1, 1),
            transitional_end_date=None if skip_transitional else date(2030, 1, 1),
            transitional_floor_schedule=transitional_schedule,
            institution_type=institution_type,
            reporting_basis=reporting_basis,
            gcra_amount=gcra_amount,
            sa_t2_credit=sa_t2_credit,
            art_40_deductions=art_40_deductions,
            skip_transitional=skip_transitional,
            recognise_sa_funded_crm=recognise_sa_funded_crm,
        )


@dataclass(frozen=True)
class EquityTransitionalConfig:
    """
    Equity transitional configuration for Basel 3.1 (PS1/26 Credit Risk: General
    Provisions rules 4.1-4.10).

    Two regimes, split by one firm fact — whether the firm had IRB permission
    under Art. 143 of CRR on 31 December 2026:

    - Without it (rules 4.1-4.3, the Standardised Transitional Approach), equity
      exposures are ASSIGNED 160% / 190% / 220% (higher risk 220% / 280% / 340%)
      in 2027 / 2028 / 2029 in place of the Art. 133(3) / (4) 250% / 400%. These
      replace the end-state weights; they are not a floor under them.
    - With it (rules 4.4-4.6), equity the firm held under Standardised
      permission on that date takes the rule 4.2 / 4.3 weights (rule 4.5(1)),
      and equity it held under the IRB Approach the higher of its legacy
      Art. 155 weight and the rule 4.2 / 4.3 weight (rules 4.5(2), 4.6). The
      engine implements neither: such a firm keeps the Art. 133 weights (the
      rule 4.9 election) and the run carries a CFG003 warning unless
      ``opt_out`` is set.

    ``opt_out`` is the rule 4.9 election, notified under rule 4.10. It exists
    only for a firm that had IRB permission: rule 4.9 replaces "the alternative
    approaches set out in 4.5, 4.6 and 4.8". For direct equity it selects the
    Art. 133 weights (the treatment the engine already gives such a firm); it
    also suppresses the Rule 4.8 higher-of on CIU underlyings. A firm without
    IRB permission has nothing to elect: setting it leaves the rule 4.2 / 4.3
    weights on direct equity in place and is warned (CFG003).

    The VALUES of the schedule are read from the rulepack (Schedules
    ``equity_transitional_std_rw`` / ``equity_transitional_hr_rw``); ``schedule``
    here mirrors them for ``get_transitional_rw``.
    """

    enabled: bool = False
    schedule: dict[date, tuple[Decimal, Decimal]] = field(default_factory=dict)
    # (standard_rw, higher_risk_rw) keyed by effective date
    opt_out: bool = False
    # Rules 4.9-4.10: the irrevocable election, for a firm that had IRB permission.
    irb_permission_at_2026_year_end: bool | None = None
    # Rule 4.1's firm fact: "permission to use the Internal Ratings Based Approach
    # under Article 143 of CRR on 31 December 2026" (rule 4.4 is its converse).
    # None derives it from the run's own permissions (any F-IRB, A-IRB or
    # slotting: Art. 143(2A) names all three as IRB Approaches); state it when
    # they differ from that date's — a Standardised shadow run of an IRB firm,
    # or a permission granted after it.

    def get_transitional_rw(
        self,
        reporting_date: date,
        is_higher_risk: bool = False,
    ) -> Decimal | None:
        """Get the transitional RW for a given date, or None if not in transition."""
        if not self.enabled or not self.schedule:
            return None

        applicable: tuple[Decimal, Decimal] | None = None
        for schedule_date, rws in sorted(self.schedule.items()):
            if reporting_date >= schedule_date:
                applicable = rws

        if applicable is None:
            return None

        return applicable[1] if is_higher_risk else applicable[0]

    @classmethod
    def basel_3_1(cls) -> EquityTransitionalConfig:
        """PRA Rules 4.1-4.3: SA transitional equity risk weights (2027-2029)."""
        return cls(
            enabled=True,
            schedule={
                date(2027, 1, 1): (Decimal("1.60"), Decimal("2.20")),
                date(2028, 1, 1): (Decimal("1.90"), Decimal("2.80")),
                date(2029, 1, 1): (Decimal("2.20"), Decimal("3.40")),
                date(2030, 1, 1): (Decimal("2.50"), Decimal("4.00")),
            },
        )


@dataclass(frozen=True)
class PostModelAdjustmentConfig:
    """
    Post-model adjustment configuration for Basel 3.1 IRB.

    PRA PS1/26 Art. 153(5A), 154(4A), 158(6A) require firms to apply
    post-model adjustments (PMAs) to IRB model outputs for known deficiencies.
    These adjustments increase RWEA and EL to compensate for model limitations.

    Components:
    - General PMAs: Firm-level scalar applied to the modelled RWEA/EL (supervisory add-on)
    - Mortgage RW floor: Minimum risk weight for residential mortgage IRB exposures
    - Unrecognised exposure adjustment: Scalar for exposures not captured in exposure
      values (Art. 166D(6)); applied to **Advanced IRB legs only**, because the
      paragraph covers facilities where the firm "would have applied the Advanced
      IRB Approach" — an F-IRB leg's RWEA is not uplifted by it (P1.399)

    Adjustment sequencing per Art. 154(4A) (see
    ``engine/irb/adjustments.py::apply_post_model_adjustments``): limbs (a), (b)
    and (c) are three additive increases to one common modelled base; the
    mortgage floor (b) is tested against the base plus limb (a) only (P1.325).

    Art. 158(6A): PMA EL adjustments can only increase EL, never decrease.
    Negative scalars are rejected at construction time.

    CRR has no post-model adjustment framework.
    """

    enabled: bool = False
    pma_rwa_scalar: Decimal = Decimal("0.0")  # Additive % of modelled RWEA (e.g., 0.05 = 5%)
    pma_el_scalar: Decimal = Decimal("0.0")  # Additive % of base EL (must be >= 0)
    mortgage_rw_floor: Decimal = Decimal("0.0")  # Min RW for residential mortgages (e.g., 0.10)
    unrecognised_exposure_scalar: Decimal = Decimal("0.0")  # % of A-IRB modelled RWEA

    # None inherits the applicable general assessment; zero excludes slotting.
    slotting_pma_rwa_scalar: Decimal | None = None
    slotting_pma_el_scalar: Decimal | None = None

    def __post_init__(self) -> None:
        """Validate PMA scalars per Art. 158(6A) — PMAs can only increase, not decrease."""
        for name in ("slotting_pma_rwa_scalar", "slotting_pma_el_scalar"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must be >= 0 (got {value})")
        if self.pma_rwa_scalar < 0:
            msg = f"pma_rwa_scalar must be >= 0 (got {self.pma_rwa_scalar})"
            raise ValueError(msg)
        if self.pma_el_scalar < 0:
            msg = (
                f"pma_el_scalar must be >= 0 per Art. 158(6A) — PMAs cannot decrease EL "
                f"(got {self.pma_el_scalar})"
            )
            raise ValueError(msg)
        if self.unrecognised_exposure_scalar < 0:
            msg = (
                f"unrecognised_exposure_scalar must be >= 0 "
                f"(got {self.unrecognised_exposure_scalar})"
            )
            raise ValueError(msg)
        if self.mortgage_rw_floor < 0:
            msg = f"mortgage_rw_floor must be >= 0 (got {self.mortgage_rw_floor})"
            raise ValueError(msg)

    @classmethod
    def crr(cls) -> PostModelAdjustmentConfig:
        """CRR: No post-model adjustments."""
        return cls(enabled=False)

    @classmethod
    def basel_3_1(
        cls,
        pma_rwa_scalar: Decimal = Decimal("0.0"),
        pma_el_scalar: Decimal = Decimal("0.0"),
        mortgage_rw_floor: Decimal = Decimal("0.10"),
        unrecognised_exposure_scalar: Decimal = Decimal("0.0"),
        *,
        slotting_pma_rwa_scalar: Decimal | None = None,
        slotting_pma_el_scalar: Decimal | None = None,
    ) -> PostModelAdjustmentConfig:
        """
        Basel 3.1 post-model adjustment configuration.

        Args:
            pma_rwa_scalar: General PMA as fraction of base RWEA (default 0%)
            pma_el_scalar: General PMA as fraction of base EL (default 0%)
            mortgage_rw_floor: Minimum RW for residential mortgages (default 10%, Art. 154(4A)(b))
            unrecognised_exposure_scalar: Unrecognised exposure add-on on Advanced
                IRB legs (default 0%, Art. 166D(6)). It is a fraction of each A-IRB
                leg's base RWEA, so a book with no A-IRB legs gets no adjustment at
                any scalar; calibrate it against A-IRB RWEA, not total IRB RWEA.
        """
        return cls(
            enabled=True,
            slotting_pma_rwa_scalar=slotting_pma_rwa_scalar,
            slotting_pma_el_scalar=slotting_pma_el_scalar,
            pma_rwa_scalar=pma_rwa_scalar,
            pma_el_scalar=pma_el_scalar,
            mortgage_rw_floor=mortgage_rw_floor,
            unrecognised_exposure_scalar=unrecognised_exposure_scalar,
        )


@dataclass(frozen=True)
class IRBPermissions:
    """
    IRB approach permissions by exposure class.

    Tracks which approaches are permitted for each class.
    Must align with PRA permissions granted to the firm.
    """

    permissions: dict[ExposureClass, set[ApproachType]] = field(default_factory=dict)

    # Art. 236(1)(a)(i) (PRA PS1/26): PSM LGD source choice for IRB guarantee
    # parameter substitution. "option_ii" (default) uses the F-IRB supervisory
    # LGD keyed on the GUARANTOR's seniority/FSE status (i.e. the LGD that would
    # apply to a direct exposure to the guarantor). "option_i" uses the
    # borrower's own unprotected (pre-CRM) LGD. The "no better than direct"
    # floor (Art. 160(4)) continues to use the option_ii guarantor scalar so
    # the comparison stays meaningful regardless of this switch.
    psm_lgd_source: Literal["option_i", "option_ii"] = "option_ii"

    def is_permitted(self, exposure_class: ExposureClass, approach: ApproachType) -> bool:
        """Check if an approach is permitted for an exposure class."""
        if exposure_class not in self.permissions:
            # Default to SA only if no permissions defined
            return approach == ApproachType.SA
        return approach in self.permissions[exposure_class]

    def get_permitted_approaches(self, exposure_class: ExposureClass) -> set[ApproachType]:
        """Get all permitted approaches for an exposure class."""
        return self.permissions.get(exposure_class, {ApproachType.SA})

    @classmethod
    def sa_only(cls) -> IRBPermissions:
        """SA only - no IRB permissions."""
        return cls(permissions={})

    @classmethod
    def full_irb(cls) -> IRBPermissions:
        """Full IRB permissions for all applicable classes."""
        return cls(
            permissions={
                ExposureClass.CENTRAL_GOVT_CENTRAL_BANK: {
                    ApproachType.SA,
                    ApproachType.FIRB,
                    ApproachType.AIRB,
                },
                ExposureClass.INSTITUTION: {ApproachType.SA, ApproachType.FIRB, ApproachType.AIRB},
                ExposureClass.CORPORATE: {ApproachType.SA, ApproachType.FIRB, ApproachType.AIRB},
                ExposureClass.CORPORATE_SME: {
                    ApproachType.SA,
                    ApproachType.FIRB,
                    ApproachType.AIRB,
                },
                ExposureClass.RETAIL_MORTGAGE: {ApproachType.SA, ApproachType.AIRB},
                ExposureClass.RETAIL_QRRE: {ApproachType.SA, ApproachType.AIRB},
                ExposureClass.RETAIL_OTHER: {ApproachType.SA, ApproachType.AIRB},
                ExposureClass.SPECIALISED_LENDING: {
                    ApproachType.SA,
                    ApproachType.SLOTTING,
                    ApproachType.FIRB,
                    ApproachType.AIRB,
                },
                ExposureClass.EQUITY: {ApproachType.SA},  # IRB for equity removed under Basel 3.1
                ExposureClass.COVERED_BOND: {ApproachType.SA},  # SA-only (Art. 129)
            }
        )

    @classmethod
    def full_irb_b31(cls) -> IRBPermissions:
        """Full IRB permissions with Basel 3.1 Art. 147A approach restrictions.

        Art. 147A mandates:
        - Central governments, central banks and quasi-sovereigns (PS1/26
          Art. 147(3)(a)-(g): every RGLA, local authority, PSE and MDB, and the
          0%-weighted international organisations): SA only. Enforced at
          classifier level by an entity-type check (``b31_sa_only``), which also
          catches the institution-typed RGLAs / PSEs — under Basel 3.1 their IRB
          class is central government too (P1.303), not institutions.
        - Institution: F-IRB only (no A-IRB).
        - IPRE/HVCRE: Slotting only (enforced at classifier level)
        - FSE corporate: F-IRB only (enforced at classifier level)
        - Large corporate (>GBP 440m): F-IRB only (enforced at classifier level)
        - Equity: SA only
        - Other SL (PF/OF/CF): Slotting default, F-IRB/A-IRB with permission
        - Other corporate: F-IRB default, A-IRB with explicit permission
        - Retail: A-IRB (if approved)

        Note: FSE and large corporate AIRB restrictions are enforced at
        classifier level using counterparty attributes, not here, because
        they depend on per-exposure data (revenue, entity flags).

        The RGLA / PSE / MDB entries below are defensive defaults. Permission
        lookup keys on exposure_class_irb, which is central government for every
        one of those entity types under Basel 3.1, so none of them hits these
        entries.
        """
        return cls(
            permissions={
                # SA only — Art. 147A(1)(a): sovereign and quasi-sovereigns
                ExposureClass.CENTRAL_GOVT_CENTRAL_BANK: {ApproachType.SA},
                ExposureClass.PSE: {ApproachType.SA},
                ExposureClass.MDB: {ApproachType.SA},
                ExposureClass.RGLA: {ApproachType.SA},
                # F-IRB only — Art. 147A(1)(b): institutions
                ExposureClass.INSTITUTION: {ApproachType.SA, ApproachType.FIRB},
                # Corporate — Art. 147A(1)(f): F-IRB default, A-IRB with permission
                # (FSE/large corp AIRB restriction enforced at classifier level)
                ExposureClass.CORPORATE: {
                    ApproachType.SA,
                    ApproachType.FIRB,
                    ApproachType.AIRB,
                },
                ExposureClass.CORPORATE_SME: {
                    ApproachType.SA,
                    ApproachType.FIRB,
                    ApproachType.AIRB,
                },
                # Retail — Art. 147A(3): A-IRB (if approved)
                ExposureClass.RETAIL_MORTGAGE: {ApproachType.SA, ApproachType.AIRB},
                ExposureClass.RETAIL_QRRE: {ApproachType.SA, ApproachType.AIRB},
                ExposureClass.RETAIL_OTHER: {ApproachType.SA, ApproachType.AIRB},
                # SL — Art. 147A(1)(c)/(d): IPRE/HVCRE slotting-only at classifier
                # Other SL (PF/OF/CF) may use F-IRB/A-IRB with explicit permission
                ExposureClass.SPECIALISED_LENDING: {
                    ApproachType.SA,
                    ApproachType.SLOTTING,
                    ApproachType.FIRB,
                    ApproachType.AIRB,
                },
                # SA only
                ExposureClass.EQUITY: {ApproachType.SA},
                ExposureClass.COVERED_BOND: {ApproachType.SA},
            }
        )


@cites("CRR Art. 274(2)")
@dataclass(frozen=True)
class CCRConfig:
    """
    Counterparty Credit Risk configuration.

    References:
    - CRR Art. 271(2) — SFT EAD routing (FCCM, not SA-CCR Art. 274)
    - CRR Art. 274(2) — α = 1.4 default for SA-CCR EAD formula
    - CRR Art. 285(2)(b) — 10 business day MPOR floor for non-SFT netting sets
    - CRR Art. 285(1)(b)(ii) — initial margin recognition
    - CRR Art. 273a — small/non-complex derivatives portfolio carve-out

    ``sft_method`` is **deprecated** (SFT/FCCM separation, Phase 3): the SFT EAD
    method now lives on the peer :class:`SFTConfig` (``CalculationConfig.sft``).
    The engine reads ``SFTConfig.method``; this field is retained for one release
    so existing ``CCRConfig(sft_method=...)`` construction sites keep working, but
    it is no longer consulted by the pipeline. ``CCRConfig`` is frozen and holds
    no reference to ``SFTConfig``, so this cannot be a read-through property —
    migrate callers to ``CalculationConfig.sft`` / ``SFTConfig.method``.
    """

    method: Literal["sa_ccr"] = "sa_ccr"
    sft_method: Literal["fccm", "var", "imm"] = "fccm"  # deprecated — see SFTConfig
    alpha: Decimal = Decimal("1.4")
    enable_ccp_exposures: bool = True
    mpor_floor_days: int = 10
    recognise_im: bool = True
    # PRA CVA Risk Part 4.3: firms with Article 283 permission use DF_NS = 1.
    cva_has_imm_permission: bool = False


@cites("CRR Art. 220")
@cites("CRR Art. 221")
@cites("CRR Art. 222")
@cites("CRR Art. 223")
@cites("CRR Art. 271(2)")
@dataclass(frozen=True)
class SFTConfig:
    """
    Securities Financing Transaction (SFT) configuration.

    Peer to :class:`CCRConfig` (SFT/FCCM separation — promotes the FCCM SFT EAD
    treatment to its own subsystem). ``method`` selects the SFT EAD method per
    CRR Art. 271(2):

    - ``"fccm"`` (default) — Financial Collateral Comprehensive Method
      (Art. 220-223). The only method implemented today.
    - ``"var"`` (Art. 221) and ``"imm"`` (Art. 283) — reserved literals,
      unimplemented. The engine fails loud (``NotImplementedError``) rather than
      silently dropping SFT rows when either is selected.

    References:
    - CRR Art. 220-223 — Financial Collateral Comprehensive Method.
    - CRR Art. 271(2) — SFT EAD routing (FCCM, not SA-CCR Art. 274).
    """

    method: Literal["fccm", "var", "imm"] = "fccm"


@dataclass(frozen=True)
class CalculationConfig:
    """
    Master configuration for RWA calculations.

    Immutable configuration container that bundles all framework-specific
    settings. Use factory methods .crr() and .basel_3_1() to create
    correctly configured instances.

    Attributes:
        regime_id: Regime identifier ("crr" | "b31") — the regime carrier
        reporting_date: As-of date for the calculation
        base_currency: Currency for reporting (default GBP)
        apply_fx_conversion: Whether to convert exposures to base_currency
        reporting_entity: Optional entity_reference selecting the reporting scope
            (multi-entity submissions). None = un-scoped single run.
        reporting_basis: Optional consolidation basis of the submission
            (individual / sub_consolidated / consolidated). Required whenever
            reporting_entity is set.
        output_floor: Output floor configuration
        post_model_adjustments: Post-model adjustments (Basel 3.1 only)
        permission_mode: STANDARDISED (all SA) or IRB (model permissions drive routing)
        slotting_short_maturity_election: PS1/26 Art. 153(5)(d) election — slotting
            column A/C (instead of the default B/D) where < 2.5 years remain
        sa_investment_grade_permission: Art. 122(6) PRA permission — SA-branch
            unrated non-SME corporates take IG=65% / non-IG=135% (else 100%).
            ``None`` = not stated; read ``resolved_sa_investment_grade_permission``.
        output_floor_investment_grade_election: Art. 122(8)(b) notice — the
            S-TREA weight of unrated non-SME corporates on the IRB Approach is
            IG=65% / non-IG=135% (else Art. 122(8)(a) 100%). ``None`` = not
            stated; read ``resolved_output_floor_investment_grade_election``.
        use_investment_grade_assessment: DEPRECATED alias standing in for each
            election left unstated
        collect_engine: Polars engine for .collect() - 'cpu' (default) for
            in-memory processing, 'streaming' for batched lower-memory execution.
        spill_dir: Directory for temp parquet files during streaming materialization.
            None uses system temp directory.
    """

    regime_id: str  # "crr" | "b31" — the regime carrier (Phase 5 S11e)
    reporting_date: date
    base_currency: str = "GBP"
    apply_fx_conversion: bool = True  # Convert exposures to base_currency using fx_rates
    # Reporting scope for multi-entity submissions (group / sub-consolidated /
    # solo). ``reporting_entity`` is an ``entity_reference`` into the
    # reporting-entities registry; ``reporting_basis`` is the consolidation
    # basis of the submission. Both default to None — an un-scoped run that is
    # byte-identical to today. ``reporting_entity`` set without
    # ``reporting_basis`` is a configuration error (see ``__post_init__``).
    reporting_entity: str | None = None
    reporting_basis: ReportingBasis | None = None
    output_floor: OutputFloorConfig = field(default_factory=OutputFloorConfig.crr)
    post_model_adjustments: PostModelAdjustmentConfig = field(
        default_factory=PostModelAdjustmentConfig.crr
    )
    ccr: CCRConfig = field(default_factory=CCRConfig)
    sft: SFTConfig = field(default_factory=SFTConfig)
    permission_mode: PermissionMode = PermissionMode.STANDARDISED
    # Firm-level disclosures can include internal model permissions outside this
    # credit calculator (e.g. market risk), including portfolios with no modelled legs.
    uses_non_credit_internal_models: bool = False
    # Optional explicit IRBPermissions override. When None (default) the value
    # is derived in __post_init__ from permission_mode and regime_id. Passing a
    # non-None value (or replacing via ``dataclasses.replace``) lets callers
    # customise IRB-permission flags such as ``psm_lgd_source`` without having
    # to reconstruct the master config from scratch.
    irb_permissions: IRBPermissions | None = None
    equity_transitional: EquityTransitionalConfig = field(default_factory=EquityTransitionalConfig)
    eur_gbp_rate: Decimal = Decimal("0.8732")  # FX rate for EUR threshold conversion
    # When True, the pipeline replaces eur_gbp_rate (and rebuilds thresholds)
    # with the (EUR, GBP) row from the loaded fx_rates table, if present.
    # Set False to force the passed-in / default rate regardless of input data.
    sync_eur_gbp_rate_from_fx_table: bool = True
    enable_double_default: bool = False  # CRR Art. 153(3) double default treatment
    # CRR Art. 162(1): firm-level Art. 143 permission election for the FIXED F-IRB
    # supervisory maturity. Art. 162(1) first sentence assigns M = 0.5y to repo-style
    # exposures and M = 2.5y to all other exposures for an institution WITHOUT
    # own-LGD/own-CF permission; the second sentence makes the per-exposure Art. 162(2)
    # M available "as part of the permission referred to in Article 143". Which limb
    # applies is therefore a fact about the firm's permission, not about the regime —
    # hence a config field, with the regulatory values (0.5y / 2.5y) in the rulepack.
    # When True, F-IRB non-repo-style rows are pinned to 2.5y (repo-style stays 0.5y);
    # the Art. 162(3) one-day carve-out and an explicit ``effective_maturity`` input
    # still outrank both. Default False keeps the historic date-derived Art. 162(2) M.
    # Inert under Basel 3.1 — PS1/26 Art. 162(1) is "[Note: Provision left blank]", so
    # the pack Feature ``firb_fixed_supervisory_maturity`` is off there.
    firb_fixed_maturity: bool = False
    # CRR Art. 155(3): firm election (a ``crr()`` keyword) between the Art. 155(3)
    # PD/LGD approach (Art. 165 supervisory parameters) and the Art. 155(2) simple
    # risk weights. It takes effect only for a firm with F-IRB or A-IRB permission
    # (slotting alone does not count; an SA-only firm stays on Art. 133), and only
    # for rows on the ``equity_exposures`` input table — main-table equity-class
    # rows route to ApproachType.EQUITY and are weighted by engine/sa regardless.
    # It is one firm-wide switch, a simplification of Art. 155(1)'s per-portfolio
    # choice. Inert under Basel 3.1 at present (PS1/26 Art. 155 is "[Note:
    # Provision left blank]", so the ``equity_irb_approaches_available`` pack
    # Feature is off) — but the legacy Art. 155 method is still the PS1/26 General
    # Provisions rule 4.6(1) input for an IRB firm in 2027-2029 (P1.389, open).
    equity_pd_lgd: bool = False
    # OPTIONAL firm method (RE-04): the BCBS CRE20.66 0.2%-of-portfolio test as a
    # quantitative way of evidencing PS1/26 Art. 123A(1)(b)(iii) ("one of a
    # significant number of exposures with similar characteristics"). PS1/26 has
    # NO 0.2% limb — Art. 123A(1)(b)(ii) is the GBP 880,000 aggregate test alone —
    # so it is off by default. When True, a natural person whose aggregate exceeds
    # 0.2% of the candidate-retail portfolio is not regulatory retail and takes the
    # Art. 123(3)(c) 100% weight (it stays in the retail class, Art. 123(1)(a)).
    # No effect under CRR (Basel-3.1 qualification path only).
    enforce_retail_granularity: bool = False
    # Firm election for the facility-share allocation metric (design of record:
    # docs/plans/facility-share-riskiest-member.md, decision D2). A shared
    # facility's undrawn commitment is capitalised against its riskiest member;
    # under the Basel 3.1 output floor "riskiest" is state-dependent, because
    # TREA is a portfolio max. "floor_aware" (default) evaluates both whole-book
    # assignments end to end and keeps the larger; "own_approach" pins the
    # un-floored rule for firms whose reporting or reconciliation cannot
    # tolerate attribution moving with the floor state. It LOWERS RWA wherever
    # the floor binds, which is why it is opt-in.
    #
    # This is a firm choice, like OutputFloorConfig.skip_transitional, so it
    # lives on the config and not in the rulepack; the REGIME gate is the
    # existing ``output_floor`` pack Feature (arch_check check 17). Accepted and
    # inert under CRR, where that Feature is off and P0 applies either way.
    facility_share_metric: Literal["floor_aware", "own_approach"] = "floor_aware"
    # PS1/26 Art. 153(5)(d): firm election to weight a slotting exposure with
    # less than 2.5 years to maturity on Table A column A ('Strong') / column C
    # ('Good') instead of the Art. 153(5)(c) default, column B / column D. The
    # default is False because (c) is a "shall" and (d) only a "may" — the
    # rule's own default, not a direction-of-RWA choice. When True it covers
    # every specialised-lending category, HVCRE included, and the Art. 158(6)
    # EL rate follows the column applied; 'Satisfactory' / 'Weak' / 'Default'
    # have one Table A column each and are unaffected. A firm choice, so it
    # lives here and not in the rulepack; the REGIME gate is the existing
    # ``slotting_revised_tables`` pack Feature (arch_check check 17). Inert
    # under CRR, whose Art. 153(5) Table 1 maturity rows are mandatory either
    # way. Electing lowers U-TREA and EL, but NOT necessarily TREA: the lower EL
    # raises OF-ADJ by 12.5 x the EL saved, so where the output floor binds the
    # election can RAISE the floored TREA (a binding pre-operational PF case
    # pinned in the P1.204 acceptance test goes 7,300,000 -> 7,800,000).
    slotting_short_maturity_election: bool = False
    # PS1/26 Art. 122 holds TWO investment-grade elections for unrated non-SME
    # corporates, and neither implies the other (P1.475):
    #   - Art. 122(6) is a PRA PERMISSION for the Standardised Approach: with it
    #     an unrated corporate the firm assesses as investment grade takes 65%,
    #     one assessed as not investment grade 135%; without it Art. 122(5)
    #     gives 100%. It governs SA-branch rows only.
    #   - Art. 122(8) is an output-floor choice for the corporates the firm
    #     weights under the IRB Approach: (a) 100%, or (b) the paragraph 6
    #     weights. (b) needs NOTICE to the PRA, not permission. Art. 92(3A)(b)(ii)
    #     routes S-TREA to it, so it governs ``sa_rwa`` on IRB rows only.
    # Para 11 (non-retail SME, 85%) overrides both. Firm facts, so they live on
    # the config; the regime gate is the ``sa_revised_risk_weight_overrides``
    # pack Feature (CRR Art. 122 has no investment-grade approach), never a
    # ``config.is_crr`` branch (arch_check check 17).
    #
    # The fields hold what the caller STATED; ``None`` means "not stated" and is
    # kept as ``None`` — never resolved in place — so that ``dataclasses.replace``
    # of the deprecated alias still reaches an unstated election, in both
    # directions. The engine reads ``resolved_sa_investment_grade_permission`` /
    # ``resolved_output_floor_investment_grade_election``: a stated election
    # wins, an unstated one follows the alias (default False, i.e. not held).
    sa_investment_grade_permission: bool | None = None
    output_floor_investment_grade_election: bool | None = None
    # DEPRECATED (P1.475): one flag that drove both elections above. True stands
    # in for each election left unstated (and warns); False for neither.
    use_investment_grade_assessment: bool = False
    crm_collateral_method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE
    # Art. 191A: Firm-wide election for financial collateral recognition.
    # COMPREHENSIVE (default): EAD reduction via supervisory haircuts (Art. 223-224).
    # SIMPLE: SA-only risk weight substitution (Art. 222), 20% RW floor on secured portion.
    # IRB exposures always use Foundation Collateral Method regardless of this election.
    airb_collateral_method: AIRBCollateralMethod | None = None
    # Art. 169A/169B: A-IRB collateral recognition method (Basel 3.1 only).
    # LGD_MODELLING (default under B31): own LGD captures collateral effects;
    #   Art. 169B fallback uses Foundation formula with own unsecured LGD.
    # FOUNDATION: uses supervisory LGDS/LGDU, same as F-IRB.
    # None: not applicable under CRR (A-IRB is free-form).
    # Enable splitting one finite collateral item across multiple beneficiaries
    # via the optional collateral_links table (CRR Art. 230-231). When True
    # (default) and a collateral_links table is supplied, the CRM stage splits
    # each finite value across the linked beneficiaries for the most beneficial
    # RWA impact. No-op when no collateral_links table is present; acts as an
    # A/B kill-switch against the single-beneficiary path.
    enable_collateral_link_splitting: bool = True
    # DEPRECATED: collect_engine="streaming" is the legacy spelling of
    # spill_edges=True (accept-and-warn for one release; see
    # docs/plans/target-architecture-migration.md Phase 1). There is one
    # execution semantics: stages exchange materialised frames, in-memory by
    # default, spilled to parquet when spill_edges is set.
    collect_engine: PolarsEngine = "cpu"
    # Spill stage-edge materialisations to parquet instead of holding them
    # in memory (out-of-core mode for very large datasets). A sink failure
    # raises SpillError — never a silent in-memory fallback.
    spill_edges: bool = False
    spill_dir: Path | None = None  # Directory for disk-spill temp files (None = system temp)
    log_level: str = "INFO"  # stdlib logging level for the rwa_calc namespace
    log_format: Literal["text", "json"] = "text"  # "text" for humans, "json" for audit ingestion
    # Opt-in audit cache (see docs/specifications/audit-cache.md). When set, the
    # pipeline persists intermediate CRM frames as parquet under
    # ``<audit_cache_dir>/<run_id>/`` so users can diff or grep ``fx_haircut``,
    # ``collateral_haircut`` and the per-row ``value_after_haircut`` without
    # re-running ``HaircutCalculator`` manually. Default ``None`` = feature off,
    # zero overhead. ``audit_cache_max_runs`` (optional) retains only the N most
    # recent run subdirectories, deleting older ones at the start of each run.
    audit_cache_dir: Path | None = None
    audit_cache_max_runs: int | None = None

    def __post_init__(self) -> None:
        """Validate the reporting scope, then derive internal irb_permissions.

        ``reporting_entity`` selects a scope in the reporting-entities registry;
        it is meaningless without a ``reporting_basis`` to consolidate on, so
        that combination is rejected here (a configuration error — an exception
        is the correct channel, not the CalculationError list).

        irb_permissions derivation is skipped when an explicit ``irb_permissions``
        was supplied so callers can override flags like ``psm_lgd_source``
        without losing the permission map.
        """
        if self.reporting_entity is not None and self.reporting_basis is None:
            msg = "reporting_entity requires reporting_basis to be set"
            raise ValueError(msg)
        self._warn_deprecated_investment_grade_alias()
        if self.irb_permissions is not None:
            return
        if self.permission_mode == PermissionMode.IRB:
            if self.regime_id == "b31":
                object.__setattr__(self, "irb_permissions", IRBPermissions.full_irb_b31())
            else:
                object.__setattr__(self, "irb_permissions", IRBPermissions.full_irb())
        else:
            object.__setattr__(self, "irb_permissions", IRBPermissions.sa_only())

    def _warn_deprecated_investment_grade_alias(self) -> None:
        """Warn that ``use_investment_grade_assessment`` is deprecated, saying what it set.

        The alias sets each Art. 122 election the caller left unstated, so the
        message names exactly those — or says it had no effect when both are
        stated. Fires on every construction that carries the alias, including
        ``dataclasses.replace``, and is attributed to the caller's own line
        (``_caller_stacklevel``) so Python's default filter shows it in a script.
        """
        if not self.use_investment_grade_assessment:
            return
        unstated = [name for name in _INVESTMENT_GRADE_ELECTIONS if getattr(self, name) is None]
        if unstated:
            effect = "here it sets " + " and ".join(f"{name} to True" for name in unstated)
        else:
            effect = "it has no effect here, because both elections are stated explicitly"
        warnings.warn(
            f"CalculationConfig.use_investment_grade_assessment is deprecated; {effect}. "
            "State the election the firm holds instead: sa_investment_grade_permission "
            "(the PS1/26 Art. 122(6) permission) and/or "
            "output_floor_investment_grade_election (the Art. 122(8)(b) notice).",
            DeprecationWarning,
            stacklevel=_caller_stacklevel(type(self).__init__.__code__),
        )

    @property
    def resolved_sa_investment_grade_permission(self) -> bool:
        """Whether the firm holds the PS1/26 Art. 122(6) SA investment-grade permission.

        The stated ``sa_investment_grade_permission``, or — when it was not stated —
        the deprecated ``use_investment_grade_assessment`` alias. The engine reads
        this, never the raw field (``engine/sa/investment_grade.py``).
        """
        if self.sa_investment_grade_permission is None:
            return self.use_investment_grade_assessment
        return self.sa_investment_grade_permission

    @property
    def resolved_output_floor_investment_grade_election(self) -> bool:
        """Whether the firm has made the PS1/26 Art. 122(8)(b) output-floor election.

        The stated ``output_floor_investment_grade_election``, or — when it was not
        stated — the deprecated ``use_investment_grade_assessment`` alias. ``False``
        is Art. 122(8)(a). The engine reads this, never the raw field.
        """
        if self.output_floor_investment_grade_election is None:
            return self.use_investment_grade_assessment
        return self.output_floor_investment_grade_election

    @property
    def framework(self) -> RegulatoryFramework:
        """The RegulatoryFramework enum derived from ``regime_id`` (back-compat).

        ``regime_id`` is the stored regime carrier (Phase 5 S11e); this property
        keeps the enum-typed read sites (logging, COREP, comparison) unchanged.
        """
        return _REGIME_ID_TO_FRAMEWORK[self.regime_id]

    @property
    def is_crr(self) -> bool:
        """Check if using CRR framework."""
        return self.regime_id == "crr"

    @property
    def is_basel_3_1(self) -> bool:
        """Check if using Basel 3.1 framework."""
        return self.regime_id == "b31"

    def get_output_floor_percentage(self) -> Decimal:
        """Get the applicable output floor percentage."""
        return self.output_floor.get_floor_percentage(self.reporting_date)

    def with_fx_rate(self, eur_gbp_rate: Decimal) -> CalculationConfig:
        """Return a new CRR config with ``eur_gbp_rate`` updated.

        Only the rate is carried: the engine derives GBP thresholds from the pack
        EUR bases × ``eur_gbp_rate`` at read time (engine/thresholds.py), so there
        is no config-side threshold to rebuild. No-op for Basel 3.1 (GBP-native
        thresholds; eur_gbp_rate is unused by the B3.1 SME correlation branch per
        PRA PS1/26 Art. 153(4)).
        """
        if self.regime_id != "crr":
            return self
        if eur_gbp_rate == self.eur_gbp_rate:
            return self
        return replace(self, eur_gbp_rate=eur_gbp_rate)

    @classmethod
    def crr(
        cls,
        reporting_date: date,
        permission_mode: PermissionMode = PermissionMode.STANDARDISED,
        base_currency: str = "GBP",
        eur_gbp_rate: Decimal = Decimal("0.8732"),
        enable_double_default: bool = False,
        firb_fixed_maturity: bool = False,
        equity_pd_lgd: bool = False,
        crm_collateral_method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
        airb_collateral_method: AIRBCollateralMethod = AIRBCollateralMethod.LGD_MODELLING,
        enable_collateral_link_splitting: bool = True,
        facility_share_metric: Literal["floor_aware", "own_approach"] = "floor_aware",
        collect_engine: PolarsEngine = "cpu",
        spill_dir: Path | None = None,
        log_level: str = "INFO",
        log_format: Literal["text", "json"] = "text",
        audit_cache_dir: Path | None = None,
        audit_cache_max_runs: int | None = None,
        ccr_alpha: Decimal = Decimal("1.4"),
        enable_ccp_exposures: bool = True,
        mpor_floor_days: int = 10,
        recognise_im: bool = True,
        sft_method: Literal["fccm", "var", "imm"] = "fccm",
        reporting_entity: str | None = None,
        reporting_basis: ReportingBasis | None = None,
    ) -> CalculationConfig:
        """
        Create CRR (Basel 3.0) configuration.

        CRR characteristics:
        - Single PD floor (0.03%) for all classes
        - No LGD floors for A-IRB
        - SME supporting factor (0.7619/0.85)
        - Infrastructure supporting factor (0.75)
        - No output floor
        - No post-model adjustments
        - 1.06 scaling factor for IRB K
        - Optional double default treatment (Art. 153(3), 202-203)
        - Optional Art. 155(3) PD/LGD approach for IRB equity (``equity_pd_lgd``)

        Args:
            reporting_date: As-of date for calculation
            permission_mode: STANDARDISED (all SA) or IRB (model permissions drive routing)
            eur_gbp_rate: EUR/GBP exchange rate for threshold conversion
            enable_double_default: Enable double default treatment for eligible guarantees
            firb_fixed_maturity: Art. 162(1) election — when True, F-IRB non-repo-style
                exposures take the fixed supervisory M of 2.5y (repo-style stays 0.5y)
                instead of the per-exposure Art. 162(2) derivation. Set it only for a
                firm whose Art. 143 permission does not require the Art. 162(2) M.
            equity_pd_lgd: Art. 155(3) election — when True, equity on the
                ``equity_exposures`` input table takes the PD/LGD approach (Art. 153(1)
                formula with the Art. 165 PD floors / LGDs and M = 5y) instead of the
                Art. 155(2) simple risk weights. One firm-wide switch (Art. 155(1)
                allows a per-portfolio choice). It needs F-IRB or A-IRB permission
                (``permission_mode=PermissionMode.IRB`` here, or an explicit
                ``irb_permissions``); an SA-only firm stays on Art. 133. Main-table
                equity-class rows are weighted by the SA branch whatever it says.
            facility_share_metric: firm election for the facility-share allocation
                metric. Inert under CRR (the output-floor Feature is off, so the
                un-floored rule applies either way) and accepted here so a firm can
                set it once and run both regimes.
            collect_engine: Polars engine for .collect() - 'cpu' (default) for
                in-memory processing, 'streaming' for batched lower-memory execution.
            sft_method: SFT EAD method (CRR Art. 271(2)). "fccm" (default,
                Art. 220-223) is implemented; "var"/"imm" are reserved and fail
                loud in the engine. Sets ``SFTConfig.method`` on the returned config.
            reporting_entity: Optional reporting-scope entity_reference. Requires
                reporting_basis to be set (a ValueError otherwise).
            reporting_basis: Optional consolidation basis of the submission.

        Returns:
            Configured CalculationConfig for CRR
        """
        return cls(
            regime_id="crr",
            reporting_date=reporting_date,
            base_currency=base_currency,
            reporting_entity=reporting_entity,
            reporting_basis=reporting_basis,
            output_floor=OutputFloorConfig.crr(),
            post_model_adjustments=PostModelAdjustmentConfig.crr(),
            ccr=CCRConfig(
                method="sa_ccr",
                alpha=ccr_alpha,
                enable_ccp_exposures=enable_ccp_exposures,
                mpor_floor_days=mpor_floor_days,
                recognise_im=recognise_im,
            ),
            sft=SFTConfig(method=sft_method),
            permission_mode=permission_mode,
            eur_gbp_rate=eur_gbp_rate,
            enable_double_default=enable_double_default,
            firb_fixed_maturity=firb_fixed_maturity,
            equity_pd_lgd=equity_pd_lgd,
            crm_collateral_method=crm_collateral_method,
            airb_collateral_method=airb_collateral_method,
            enable_collateral_link_splitting=enable_collateral_link_splitting,
            facility_share_metric=facility_share_metric,
            collect_engine=collect_engine,
            spill_dir=spill_dir,
            log_level=log_level,
            log_format=log_format,
            audit_cache_dir=audit_cache_dir,
            audit_cache_max_runs=audit_cache_max_runs,
        )

    @classmethod
    def basel_3_1(
        cls,
        reporting_date: date,
        permission_mode: PermissionMode = PermissionMode.STANDARDISED,
        base_currency: str = "GBP",
        post_model_adjustments: PostModelAdjustmentConfig | None = None,
        sa_investment_grade_permission: bool | None = None,
        output_floor_investment_grade_election: bool | None = None,
        use_investment_grade_assessment: bool = False,
        institution_type: InstitutionType | None = None,
        reporting_basis: ReportingBasis | None = None,
        gcra_amount: float = 0.0,
        sa_t2_credit: float = 0.0,
        art_40_deductions: float = 0.0,
        skip_transitional_floor: bool = False,
        floor_recognises_sa_funded_crm: bool = _DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM,
        crm_collateral_method: CRMCollateralMethod = CRMCollateralMethod.COMPREHENSIVE,
        airb_collateral_method: AIRBCollateralMethod = AIRBCollateralMethod.LGD_MODELLING,
        enforce_retail_granularity: bool = False,
        enable_collateral_link_splitting: bool = True,
        facility_share_metric: Literal["floor_aware", "own_approach"] = "floor_aware",
        slotting_short_maturity_election: bool = False,
        collect_engine: PolarsEngine = "cpu",
        spill_dir: Path | None = None,
        log_level: str = "INFO",
        log_format: Literal["text", "json"] = "text",
        audit_cache_dir: Path | None = None,
        audit_cache_max_runs: int | None = None,
        ccr_alpha: Decimal = Decimal("1.4"),
        enable_ccp_exposures: bool = True,
        mpor_floor_days: int = 10,
        recognise_im: bool = True,
        sft_method: Literal["fccm", "var", "imm"] = "fccm",
        reporting_entity: str | None = None,
        uses_non_credit_internal_models: bool = False,
    ) -> CalculationConfig:
        """
        Create Basel 3.1 (PRA PS1/26) configuration.

        Basel 3.1 characteristics:
        - Differentiated PD floors by exposure class
        - LGD floors for A-IRB by collateral type
        - No supporting factors (SME/infrastructure)
        - Output floor (72.5%, transitional) with OF-ADJ
        - 1.06 scaling factor removed (PRA PS1/26 confirms)
        - Post-model adjustments (mortgage RW floor, PMAs)

        Args:
            reporting_date: As-of date for calculation
            permission_mode: STANDARDISED (all SA) or IRB (model permissions drive routing)
            post_model_adjustments: PMA configuration (optional, defaults to B3.1)
            sa_investment_grade_permission: Art. 122(6) PRA permission — when
                True, unrated non-SME corporates on the SA branch take 65% if the
                firm assesses them investment grade and 135% if not; otherwise
                (default) Art. 122(5) 100%. Needs prior PRA permission.
            output_floor_investment_grade_election: Art. 122(8)(b) — when True,
                the S-TREA (output floor) weight of unrated non-SME corporates the
                firm weights under F-IRB / A-IRB is 65% / 135% from its own
                investment-grade assessment; otherwise (default) Art. 122(8)(a)
                100%. Needs notice to the PRA, not permission, and is independent
                of ``sa_investment_grade_permission``.
            use_investment_grade_assessment: DEPRECATED — True stands in for each
                election above left unstated (``None``), also through
                ``dataclasses.replace``; a stated election wins. DeprecationWarning.
            institution_type: Entity type per Art. 92 para 2A for output floor
                applicability. When None, floor is assumed applicable. Also
                propagated into the OutputFloorConfig (see below).
            reporting_basis: Calculation basis per Rule 2.2A. Required with
                institution_type for floor applicability check. Set both as the
                top-level reporting scope AND propagated into the
                OutputFloorConfig so Art. 92 para 2A applicability keeps working.
                Required whenever reporting_entity is set (a ValueError otherwise).
            reporting_entity: Optional reporting-scope entity_reference.
            gcra_amount: General credit risk adjustments for OF-ADJ (Art. 92 para 2A).
                Capped at 1.25% of the paragraph-3A risk-weighted exposure amounts.
            sa_t2_credit: Art. 62(c) SA T2 credit for general CRAs (OF-ADJ input).
            art_40_deductions: Art. 40 additional CET1 deductions (OF-ADJ input).
            skip_transitional_floor: When True, bypass the PRA 4-year transitional
                schedule (60%/65%/70%/72.5%) and apply the full 72.5% floor from
                day one. Art. 92 para 5 says institutions "may apply" the transitional
                rates — they are permissive, not mandatory.
            floor_recognises_sa_funded_crm: PS1/26 Art. 108(1) / 111(3) / 191A
                firm election, ``OutputFloorConfig.recognise_sa_funded_crm``:
                whether the S-TREA leg of IRB / slotting loan-book rows recognises
                SA funded credit protection under the firm's own SA CRM method.
                True as Annex II OF 08.01 col 0275 reports it; False prices it on
                the unmitigated Art. 111(1) exposure value. Default
                ``_DEFAULT_FLOOR_RECOGNISES_SA_FUNDED_CRM`` (True; the owner's
                decision of 2026-11-30, P1.474).
                Derivative and SFT rows (Art. 111(2) / (2A)) are not reached.
            enforce_retail_granularity: optional firm method (RE-04) — when True the
                BCBS CRE20.66 0.2%-of-portfolio test is used to evidence PS1/26
                Art. 123A(1)(b)(iii), and an obligor above it is non-regulatory
                retail (Art. 123(3)(c), 100%). Default False: PS1/26 Art. 123A has
                no 0.2% limb ((1)(b)(ii) is the GBP 880,000 test alone).
            facility_share_metric: firm election for the facility-share allocation
                metric — "floor_aware" (default) evaluates both whole-book
                assignments end to end and keeps the larger; "own_approach" pins
                the un-floored rule. The election LOWERS RWA wherever the floor
                binds and is opt-in for that reason.
            slotting_short_maturity_election: PS1/26 Art. 153(5)(d) election —
                when True, a slotting exposure with less than 2.5 years to
                maturity takes Table A column A ('Strong') / column C ('Good'),
                and its Art. 158(6) EL rate the matching Table B cell. When
                False (default) it takes the Art. 153(5)(c) column B / column D,
                whatever its maturity. Applies to every specialised-lending
                category, HVCRE included; 'Satisfactory' / 'Weak' / 'Default'
                have one column each and do not move. Off by default because
                (c) is a "shall" and (d) a "may". It lowers U-TREA and EL but
                can RAISE the floored TREA where the output floor binds (the
                lower EL raises OF-ADJ).
            collect_engine: Polars engine for .collect() - 'cpu' (default) for
                in-memory processing, 'streaming' for batched lower-memory execution.
            sft_method: SFT EAD method (CRR Art. 271(2)). "fccm" (default,
                Art. 220-223) is implemented; "var"/"imm" are reserved and fail
                loud in the engine. Sets ``SFTConfig.method`` on the returned config.

        Returns:
            Configured CalculationConfig for Basel 3.1
        """
        return cls(
            regime_id="b31",
            reporting_date=reporting_date,
            base_currency=base_currency,
            reporting_entity=reporting_entity,
            reporting_basis=reporting_basis,
            # The floor config takes institution_type / reporting_basis directly
            # from the top-level args here, so the top-level scope is propagated
            # into it (Art. 92 para 2A applicability). When neither is given the
            # floor's own fields stay None (backward compatible: floor assumed
            # applicable).
            output_floor=OutputFloorConfig.basel_3_1(
                institution_type=institution_type,
                reporting_basis=reporting_basis,
                gcra_amount=gcra_amount,
                sa_t2_credit=sa_t2_credit,
                art_40_deductions=art_40_deductions,
                skip_transitional=skip_transitional_floor,
                recognise_sa_funded_crm=floor_recognises_sa_funded_crm,
            ),
            post_model_adjustments=(
                post_model_adjustments or PostModelAdjustmentConfig.basel_3_1()
            ),
            ccr=CCRConfig(
                method="sa_ccr",
                alpha=ccr_alpha,
                enable_ccp_exposures=enable_ccp_exposures,
                mpor_floor_days=mpor_floor_days,
                recognise_im=recognise_im,
            ),
            sft=SFTConfig(method=sft_method),
            permission_mode=permission_mode,
            uses_non_credit_internal_models=uses_non_credit_internal_models,
            equity_transitional=EquityTransitionalConfig.basel_3_1(),
            eur_gbp_rate=Decimal("0.8732"),  # Used only to derive sme_balance_sheet_threshold
            sa_investment_grade_permission=sa_investment_grade_permission,
            output_floor_investment_grade_election=output_floor_investment_grade_election,
            use_investment_grade_assessment=use_investment_grade_assessment,
            crm_collateral_method=crm_collateral_method,
            airb_collateral_method=airb_collateral_method,
            enable_collateral_link_splitting=enable_collateral_link_splitting,
            enforce_retail_granularity=enforce_retail_granularity,
            facility_share_metric=facility_share_metric,
            slotting_short_maturity_election=slotting_short_maturity_election,
            collect_engine=collect_engine,
            spill_dir=spill_dir,
            log_level=log_level,
            log_format=log_format,
            audit_cache_dir=audit_cache_dir,
            audit_cache_max_runs=audit_cache_max_runs,
        )


# =============================================================================
# RunConfig (Phase 5 S11) — the canonical name for the per-run configuration.
# Currently a transparent alias of CalculationConfig (zero behaviour change); in
# S11e the dataclass is carved into a regime-agnostic RunConfig (zero regulatory
# values) and the alias direction flips (CalculationConfig = RunConfig back-compat).
# See .claude/state/phase5-s11-plan.md.
# =============================================================================
RunConfig = CalculationConfig

# Parallel-run reconciliation configuration (ComponentMapping / LegacyColumnMapping)
# moved to rwa_calc.analysis.recon_registry (migration Phase 6 - analysis layer).


def _caller_stacklevel(init_code: CodeType) -> int:
    """The ``warnings.warn`` stacklevel of the first frame outside config construction.

    Counted from the function that calls this helper (level 1). It skips this
    module's frames (``__post_init__``, the factories, ``with_fx_rate``), the
    dataclass-generated ``__init__`` (``init_code``) and ``dataclasses.replace``.
    Their depth differs by path — direct construction, a factory, ``replace`` — so
    no fixed stacklevel lands on the caller from all three, and a warning that
    lands inside this module is hidden by Python's default filter, which shows a
    ``DeprecationWarning`` only when attributed to ``__main__``.
    """
    frame = inspect.currentframe()
    frame = frame.f_back if frame is not None else None
    level = 1
    while frame is not None and (
        frame.f_code is init_code or frame.f_code.co_filename in _CONSTRUCTION_FILES
    ):
        frame = frame.f_back
        level += 1
    return level
