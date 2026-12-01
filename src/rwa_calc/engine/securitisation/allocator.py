"""
Securitisation pool allocator stage.

Pipeline position:
    Loader -> SecuritisationAllocator -> HierarchyResolver -> ...

The user supplies a many-rows-per-exposure
``securitisation_allocations`` table mapping each securitised exposure (loan,
contingent, or facility-undrawn parent) to one or more pools with a fractional
allocation. This stage resolves the table into a per-exposure lookup carrying:

- ``securitisation_residual_pct`` -- ``1 - sum(allocation_pct)``, clipped to
  ``[0, 1]``. Defaults to 1.0 for exposures with no allocations (entirely
  on-balance-sheet).
- ``securitisation_pool_allocations`` -- list of struct ``{pool_reference,
  allocation_pct}`` rows. Empty list when no allocations.

The lookup is joined onto the unified exposures frame by the
HierarchyResolver, so the two columns ride through CRM and the calculators
unchanged. The aggregator then multiplies any money column by the residual
pct to produce the on-balance-sheet view, and explodes the struct list to
build the per-pool summary.

Validation codes (see contracts/errors.py for canonical strings):

- SEC001 OVER_ALLOCATED: per-exposure sum > 1.0 -- drop all pool slices,
  keep exposure fully on-balance-sheet (residual_pct = 1.0).
- SEC002 INVALID_PCT: an individual allocation_pct is <= 0 or > 1 -- row
  dropped before per-exposure aggregation.
- SEC003 UNKNOWN_REFERENCE: ``exposure_reference`` does not resolve to any
  loan / contingent / facility -- row dropped.
- SEC004 DUPLICATE: two rows share the same ``(exposure_reference,
  pool_reference)`` -- first row kept, others dropped.
- SEC005 FULLY_SECURITISED: per-exposure carved-out sum == 1.0
  (residual = 0) -- informational only; exposure flows through pipeline with
  zero on-balance-sheet contribution.
- SEC006: an allocation with no evidenced recognition route and complete
  retained inventory stays on the underlying book. Art. 244(1) / 245(1)
  permit eligible transfers under limb (a), or the 1,250%-weight / full CET1
  deduction route for every retained position under limb (b).

References:
- CRR Art. 109: gateway to securitisation framework
- CRR Art. 244-246: significant risk transfer
- PRA PS1/26 Art. 147A(1)(j): securitisation positions excluded from IRB

Classes:
    SecuritisationAllocator: implements SecuritisationAllocatorProtocol.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    ERROR_SEC_DUPLICATE,
    ERROR_SEC_FULLY_SECURITISED,
    ERROR_SEC_INVALID_PCT,
    ERROR_SEC_NO_SIGNIFICANT_RISK_TRANSFER,
    ERROR_SEC_OVER_ALLOCATED,
    ERROR_SEC_UNKNOWN_REFERENCE,
    CalculationError,
    securitisation_warning,
)
from rwa_calc.data.schemas import VALID_TRANSFER_TYPES
from rwa_calc.domain.enums import ErrorSeverity
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.compile import scalar_value

if TYPE_CHECKING:
    from datetime import date

    from polars._typing import PolarsDataType

    from rwa_calc.contracts.bundles import RawDataBundle
    from rwa_calc.contracts.config import CalculationConfig

logger = logging.getLogger(__name__)

# Regulatory reference for securitisation significant risk transfer criteria
CRR_ART_244 = "CRR Art. 244"
CRR_ART_244_245_EXCLUSION = "CRR Art. 244(1) / 245(1)"

# Schema of the resolved lookup frame returned by ``allocate``. Centralised
# here so the hierarchy resolver and aggregator can build empty placeholder
# frames with matching dtypes when no allocations are supplied.
RESOLVED_SECURITISATION_SCHEMA: dict[str, PolarsDataType] = {
    "exposure_reference": pl.String,
    "exposure_type": pl.String,
    "securitisation_residual_pct": pl.Float64,
    "securitisation_pool_allocations": pl.List(
        pl.Struct(
            {
                "pool_reference": pl.String,
                "allocation_pct": pl.Float64,
            }
        )
    ),
    "total_allocated_pct": pl.Float64,
    "audit_status": pl.String,
}


def empty_resolved_lookup() -> pl.LazyFrame:
    """Return an empty resolved-lookup LazyFrame with the canonical schema.

    Used by the hierarchy resolver / aggregator as a safe default when no
    securitisation allocations were supplied. Matching dtypes prevent
    surprises in downstream joins and explodes.
    """
    return pl.LazyFrame(schema=RESOLVED_SECURITISATION_SCHEMA)


class SecuritisationAllocator:
    """Resolve the securitisation_allocations input into a per-exposure lookup.

    Implements ``SecuritisationAllocatorProtocol`` from
    ``contracts/protocols.py``. Pure pass-through on the raw bundle; the
    resolved lookup is returned alongside for the orchestrator to attach
    via ResolvedHierarchyBundle.
    """

    @cites("CRR Art. 109")
    @cites(CRR_ART_244)
    @cites("PS1/26, paragraph 147A")
    def allocate(
        self,
        data: RawDataBundle,
        config: CalculationConfig,
    ) -> tuple[RawDataBundle, pl.LazyFrame | None, list[CalculationError]]:
        """Resolve allocations into a per-exposure lookup.

        Args:
            data: Raw data bundle from loader.
            config: Reporting date and rulepack for the retained-position assessment.

        Returns:
            Tuple of (original raw bundle, resolved lookup or None, list
            of validation errors). The lookup is None when no allocations
            were supplied; an empty input frame returns an empty lookup.
        """
        if data.securitisation_allocations is None:
            return data, None, []

        # Materialise once -- the allocator runs row-level validation that
        # is far easier to reason about on a concrete frame than on a
        # lazy plan, and the input table is by definition small (one row
        # per exposure-pool pair).
        pack = RulepackV0.from_config(config).pack
        full_weight = scalar_value(pack.scalar_param("securitisation_retained_full_rw"))
        raw = _with_recognition_evidence(
            data.securitisation_allocations.collect(),
            data.securitisation_positions,
            config.reporting_date,
            full_weight,
        )

        if raw.height == 0:
            return data, empty_resolved_lookup(), []

        errors: list[CalculationError] = []

        # ------------------------------------------------------------------
        # Step 1: SEC002 -- drop rows with invalid allocation_pct.
        # ------------------------------------------------------------------
        invalid_pct = raw.filter(
            (pl.col("allocation_pct").is_null())
            | (pl.col("allocation_pct") <= 0.0)
            | (pl.col("allocation_pct") > 1.0)
        )
        if invalid_pct.height > 0:
            errors.append(
                securitisation_warning(
                    code=ERROR_SEC_INVALID_PCT,
                    message=(
                        f"{invalid_pct.height} securitisation allocation row(s) had "
                        "allocation_pct outside (0, 1] or null; rows dropped."
                    ),
                    severity=ErrorSeverity.ERROR,
                    regulatory_reference=CRR_ART_244,
                )
            )
        raw = raw.filter(
            (pl.col("allocation_pct").is_not_null())
            & (pl.col("allocation_pct") > 0.0)
            & (pl.col("allocation_pct") <= 1.0)
        )

        if raw.height == 0:
            return data, empty_resolved_lookup(), errors

        # ------------------------------------------------------------------
        # Step 2: SEC003 -- orphan exposure_reference (unknown to any of
        # loans / contingents / facilities). Each row is checked against
        # the source table matching its exposure_type to keep the lookup
        # surface narrow.
        # ------------------------------------------------------------------
        known_refs = _collect_known_references(data)
        raw = raw.with_columns(
            pl.struct(["exposure_reference", "exposure_type"])
            .map_elements(
                lambda row: (row["exposure_reference"], row["exposure_type"]) in known_refs,
                return_dtype=pl.Boolean,
            )
            .alias("_is_known"),
        )
        unknown = raw.filter(~pl.col("_is_known"))
        if unknown.height > 0:
            errors.append(
                securitisation_warning(
                    code=ERROR_SEC_UNKNOWN_REFERENCE,
                    message=(
                        f"{unknown.height} securitisation allocation row(s) referenced "
                        "an exposure that does not exist in loans / contingents / "
                        "facilities; rows dropped."
                    ),
                    severity=ErrorSeverity.WARNING,
                    regulatory_reference=CRR_ART_244,
                )
            )
        raw = raw.filter(pl.col("_is_known")).drop("_is_known")

        if raw.height == 0:
            return data, empty_resolved_lookup(), errors

        # ------------------------------------------------------------------
        # Step 3: SEC004 -- duplicate (exposure_reference, pool_reference).
        # Keep first, drop subsequent.
        # ------------------------------------------------------------------
        before_dedup = raw.height
        raw = raw.unique(
            subset=["exposure_reference", "exposure_type", "pool_reference"],
            keep="first",
        )
        dropped = before_dedup - raw.height
        if dropped > 0:
            errors.append(
                securitisation_warning(
                    code=ERROR_SEC_DUPLICATE,
                    message=(
                        f"{dropped} duplicate (exposure_reference, pool_reference) "
                        "securitisation allocation row(s) dropped; first row kept."
                    ),
                    severity=ErrorSeverity.WARNING,
                    regulatory_reference=CRR_ART_244,
                )
            )

        # ------------------------------------------------------------------
        # Step 3b: keep unevidenced pools on the underlying book (SEC006).
        # ------------------------------------------------------------------
        is_carve_out = pl.col("_recognised")
        retained = raw.filter(~is_carve_out)
        if retained.height > 0:
            errors.append(_no_srt_warning(retained))

        # ------------------------------------------------------------------
        # Step 4: per-exposure aggregation. Group into struct list and
        # compute total_allocated_pct (every valid row, for SEC001) and the
        # carved-out pct (recognised pool rows only, for the residual).
        # ------------------------------------------------------------------
        aggregated = raw.group_by(["exposure_reference", "exposure_type"]).agg(
            [
                pl.struct(
                    [
                        pl.col("pool_reference"),
                        pl.col("allocation_pct"),
                    ]
                )
                .filter(is_carve_out)
                .alias("securitisation_pool_allocations"),
                pl.col("allocation_pct").sum().alias("total_allocated_pct"),
                pl.col("allocation_pct").filter(is_carve_out).sum().alias("_carved_out_pct"),
                (~is_carve_out).any().alias("_has_retained_row"),
            ]
        )

        # ------------------------------------------------------------------
        # Step 5: SEC001 -- per-exposure sum > 1. Drop the allocations
        # entirely for those rows; the exposure is treated as fully
        # on-balance-sheet (residual_pct = 1.0) with audit_status =
        # "over_allocated" so the audit row still surfaces the issue.
        # ------------------------------------------------------------------
        # Use a small tolerance to absorb floating-point summation noise --
        # ``0.4 + 0.3 + 0.3`` is not exactly 1.0 in IEEE-754.
        _SUM_TOLERANCE = 1e-9
        over = aggregated.filter(pl.col("total_allocated_pct") > 1.0 + _SUM_TOLERANCE)
        if over.height > 0:
            errors.append(
                securitisation_warning(
                    code=ERROR_SEC_OVER_ALLOCATED,
                    message=(
                        f"{over.height} exposure(s) had securitisation allocations "
                        "summing to > 1.0; all pool slices dropped, exposure(s) "
                        "kept fully on-balance-sheet."
                    ),
                    severity=ErrorSeverity.ERROR,
                    regulatory_reference=CRR_ART_244,
                )
            )

        # ------------------------------------------------------------------
        # Step 6: SEC005 -- per-exposure CARVED-OUT sum == 1 (residual = 0).
        # Informational only -- the exposure flows through the pipeline
        # with zero on-balance-sheet contribution. A row refused under
        # SEC006 is not carved out, so it cannot make an exposure "fully
        # securitised".
        # ------------------------------------------------------------------
        is_over = pl.col("total_allocated_pct") > 1.0 + _SUM_TOLERANCE
        is_fully = ~is_over & (pl.col("_carved_out_pct") >= 1.0 - _SUM_TOLERANCE)
        fully = aggregated.filter(is_fully)
        if fully.height > 0:
            errors.append(
                securitisation_warning(
                    code=ERROR_SEC_FULLY_SECURITISED,
                    message=(
                        f"{fully.height} exposure(s) fully securitised "
                        "(residual = 0); zero on-balance-sheet contribution."
                    ),
                    severity=ErrorSeverity.WARNING,
                    regulatory_reference=CRR_ART_244,
                )
            )

        # ------------------------------------------------------------------
        # Step 7: build the resolved lookup. Over-allocated rows keep
        # residual_pct = 1.0 and an empty pool_allocations list so the
        # aggregator does not double-count them.
        # ------------------------------------------------------------------
        empty_struct_list = pl.lit([]).cast(
            pl.List(
                pl.Struct(
                    {
                        "pool_reference": pl.String,
                        "allocation_pct": pl.Float64,
                    }
                )
            )
        )

        resolved = aggregated.with_columns(
            [
                pl.when(is_over)
                .then(pl.lit(1.0))
                .otherwise((pl.lit(1.0) - pl.col("_carved_out_pct")).clip(lower_bound=0.0))
                .alias("securitisation_residual_pct"),
                pl.when(is_over)
                .then(empty_struct_list)
                .otherwise(pl.col("securitisation_pool_allocations"))
                .alias("securitisation_pool_allocations"),
                pl.when(is_over)
                .then(pl.lit("over_allocated"))
                .when(pl.col("_has_retained_row"))
                .then(pl.lit("no_significant_risk_transfer"))
                .when(is_fully)
                .then(pl.lit("fully_securitised"))
                .otherwise(pl.lit("ok"))
                .alias("audit_status"),
            ]
        ).select(list(RESOLVED_SECURITISATION_SCHEMA.keys()))

        logger.info(
            "securitisation_allocator resolved %d exposure(s); %d error(s)",
            resolved.height,
            len(errors),
        )

        return data, resolved.lazy(), errors


def attach_securitisation_lookup(
    exposures: pl.LazyFrame,
    lookup: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """Join the resolved securitisation lookup onto the unified exposures frame.

    Adds two columns to every row:

    - ``securitisation_residual_pct``: 1.0 when no allocation was supplied.
    - ``securitisation_pool_allocations``: empty list when no allocations.

    Join keys differ by exposure type:

    - ``loan`` / ``contingent`` rows: key = (exposure_reference, exposure_type).
    - ``facility_undrawn`` rows: key = (source_facility_reference,
      ``"facility"``) -- the user supplies allocations against the parent
      facility reference, and the synthetic undrawn row inherits the same
      ratio.

    When ``lookup`` is None, returns the exposures frame with the two
    columns added at their canonical defaults so downstream code can
    assume both are always present.
    """
    empty_struct_list = pl.lit([]).cast(
        pl.List(
            pl.Struct(
                {
                    "pool_reference": pl.String,
                    "allocation_pct": pl.Float64,
                }
            )
        )
    )

    if lookup is None:
        return exposures.with_columns(
            [
                pl.lit(1.0).alias("securitisation_residual_pct"),
                empty_struct_list.alias("securitisation_pool_allocations"),
            ]
        )

    schema_names = set(exposures.collect_schema().names())
    if "exposure_type" not in schema_names or "exposure_reference" not in schema_names:
        # Schema doesn't carry the columns we need to join on -- bail out
        # with defaults so the downstream contract still holds.
        return exposures.with_columns(
            [
                pl.lit(1.0).alias("securitisation_residual_pct"),
                empty_struct_list.alias("securitisation_pool_allocations"),
            ]
        )

    # Build per-row join keys. facility_undrawn rows redirect to the
    # parent facility's allocation entry.
    source_facility_expr = (
        pl.col("source_facility_reference")
        if "source_facility_reference" in schema_names
        else pl.lit(None).cast(pl.String)
    )
    is_facility_undrawn = pl.col("exposure_type") == "facility_undrawn"

    keyed = exposures.with_columns(
        [
            pl.when(is_facility_undrawn)
            .then(source_facility_expr)
            .otherwise(pl.col("exposure_reference"))
            .alias("_sec_join_ref"),
            pl.when(is_facility_undrawn)
            .then(pl.lit("facility"))
            .otherwise(pl.col("exposure_type"))
            .alias("_sec_join_type"),
        ]
    )

    # Pre-select the lookup columns we need so the join surface stays
    # narrow and we don't pull total_allocated_pct / audit_status onto
    # every exposure row.
    lookup_slim = lookup.select(
        [
            pl.col("exposure_reference").alias("_sec_lookup_ref"),
            pl.col("exposure_type").alias("_sec_lookup_type"),
            pl.col("securitisation_residual_pct"),
            pl.col("securitisation_pool_allocations"),
        ]
    )

    joined = keyed.join(
        lookup_slim,
        left_on=["_sec_join_ref", "_sec_join_type"],
        right_on=["_sec_lookup_ref", "_sec_lookup_type"],
        how="left",
    )

    # Coalesce nulls to canonical defaults. Polars' fill_null doesn't
    # handle list-of-struct cleanly, so use a when/then chain.
    return joined.with_columns(
        [
            pl.col("securitisation_residual_pct").fill_null(1.0),
            pl.when(pl.col("securitisation_pool_allocations").is_null())
            .then(empty_struct_list)
            .otherwise(pl.col("securitisation_pool_allocations"))
            .alias("securitisation_pool_allocations"),
        ]
    ).drop(["_sec_join_ref", "_sec_join_type"])


def _collect_known_references(data: RawDataBundle) -> set[tuple[str, str]]:
    """Collect the universe of valid (exposure_reference, exposure_type) pairs.

    Used by SEC003 to drop allocations that reference exposures absent from
    every input table. Returns a Python set so the per-row lookup is O(1)
    -- the alternative (a lazy join) would require materialising the join
    key columns from three different frames and is no cheaper at this
    scale (allocations tables are typically very small).
    """
    known: set[tuple[str, str]] = set()
    sources = (
        ("loan", data.loans, "loan_reference"),
        ("contingent", data.contingents, "contingent_reference"),
        ("facility", data.facilities, "facility_reference"),
    )
    for exposure_type, frame, ref_col in sources:
        if frame is None:
            continue
        try:
            df = frame.select(pl.col(ref_col)).collect()
        except Exception:
            # If the source table does not expose the reference column
            # (badly shaped fixtures, partial loads), treat it as having
            # no known references rather than failing the whole stage.
            continue
        for ref in df[ref_col].drop_nulls().to_list():
            known.add((str(ref), exposure_type))
    return known


@cites("CRR Art. 244(1)")
@cites("CRR Art. 245(1)")
def _with_recognition_evidence(
    allocations: pl.DataFrame, positions: pl.LazyFrame | None, as_of: date, full_weight: float
) -> pl.DataFrame:
    """Apply Arts. 244(1)/245(1) per pool at the reporting date, with a complete inventory."""
    srt = pl.col("significant_risk_transfer").eq_missing(True)
    alternate = pl.col("all_retained_1250_or_deducted").eq_missing(True)
    no_retained = pl.col("no_retained_positions").eq_missing(True)
    current = pl.col("effective_date").is_null() | (pl.col("effective_date") <= as_of)
    # Evaluate declarations on current allocations only. A future sale cannot
    # replace the position at this reporting date.
    allocations = allocations.with_columns(current.alias("_current"))
    if positions is None:
        recognised = no_retained & (srt | alternate)
    else:
        current_positions = positions.filter(pl.col("reporting_date") == as_of).collect()
        amount, own, standardised, deduction = (
            pl.col(c) for c in ("exposure_value", "own_rwea", "standardised_rwea", "cet1_deduction")
        )
        treatment = pl.col("treatment")
        complete = pl.col("inventory_complete").eq_missing(True)
        valid_amounts = pl.all_horizontal(
            e.is_finite() & (e >= 0.0) for e in (amount, own, standardised, deduction)
        )
        valid_1250 = (
            (treatment == "1250")
            & own.is_close(amount * full_weight, rel_tol=0.0, abs_tol=0.005)
            & (standardised == own)
            & (deduction == 0)
        )
        valid_deduction = (
            (treatment == "deducted") & (deduction == amount) & (own == 0) & (standardised == 0)
        )
        risk_weighted = treatment.is_in(["sec_irba", "sec_iaa", "sec_sa", "sec_erba"]) & (
            deduction == 0
        )
        consistent = treatment.is_in(["sec_irba", "sec_iaa"]) | (standardised == own)
        valid = (
            complete
            & valid_amounts
            & ((amount > 0) | ((own == 0) & (standardised == 0) & (deduction == 0)))
            & (pl.col("position_reference").str.len_chars() > 0)
            & ((risk_weighted & consistent) | valid_1250 | valid_deduction)
        )
        inventory = (
            current_positions.with_columns(
                valid.eq_missing(True).alias("_valid"),
                (valid_1250 | valid_deduction).eq_missing(True).alias("_penalised"),
            )
            .group_by("pool_reference")
            .agg(
                (
                    pl.col("_valid").all() & (pl.col("position_reference").n_unique() == pl.len())
                ).alias("_valid_inventory"),
                pl.col("_penalised").all().alias("_all_penalised"),
            )
        )
        allocations = allocations.join(inventory, on="pool_reference", how="left")
        empty = no_retained & pl.col("_valid_inventory").is_null()
        documented = ~no_retained & pl.col("_valid_inventory").eq_missing(True)
        recognised = (empty & (srt | alternate)) | (
            documented & (srt | (alternate & pl.col("_all_penalised")))
        )
    current_pool_forms = pl.col("transfer_type").filter(pl.col("_current"))
    recognised = recognised & pl.col("transfer_type").is_in(sorted(VALID_TRANSFER_TYPES))
    return allocations.with_columns(
        (
            (pl.col("pool_reference").str.len_chars() > 0).eq_missing(True)
            & pl.col("_current")
            & (current_pool_forms.n_unique().over("pool_reference") == 1)
            & recognised.eq_missing(True).filter(pl.col("_current")).all().over("pool_reference")
        ).alias("_recognised")
    )


def _no_srt_warning(retained: pl.DataFrame, *, sample: int = 5) -> CalculationError:
    """SEC006: allocation rows without an evidenced recognition route and inventory.

    Names up to ``sample`` distinct exposure references, then counts the rest.
    """
    refs = retained.get_column("exposure_reference").unique(maintain_order=True).to_list()
    named = ", ".join(str(ref) for ref in refs[:sample])
    more = f" (+{len(refs) - sample} more)" if len(refs) > sample else ""
    return securitisation_warning(
        code=ERROR_SEC_NO_SIGNIFICANT_RISK_TRANSFER,
        message=(
            f"{retained.height} securitisation allocation row(s) "
            "lack consistent, effective evidence of a recognition route and retained-position inventory; no carve-out applied, so the "
            "allocated share stays on balance sheet at its full risk weight "
            f"(exposures: {named}{more}). The originator may exclude underlying "
            "exposures only where significant credit risk has been transferred or "
            "every retained securitisation position takes 1,250% / is deducted."
        ),
        severity=ErrorSeverity.WARNING,
        regulatory_reference=CRR_ART_244_245_EXCLUSION,
    )
