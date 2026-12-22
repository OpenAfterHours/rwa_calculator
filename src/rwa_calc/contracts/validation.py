"""
Input-domain and output-bound validation for the RWA calculator.

Pipeline position:
    Both pipeline entries and the pipeline exit. ``scrub_non_finite_values``
    and ``validate_bundle_values`` gate the raw input bundle (the file loader
    calls the latter at load; ``engine/pipeline.py::run_with_data`` calls both
    so the in-memory entry path is covered identically);
    ``validate_aggregated_bundle`` gates the aggregated results frame at the
    pipeline exit.

Key responsibilities:
- Declared input domains — ``_validate_declared_domains`` reads every
  ``ColumnSpec.domain`` in ``data/schemas.py`` (numeric intervals AND
  categorical value sets) and emits one row-named error per offending value
- Categorical input domains — ``validate_bundle_values`` /
  ``validate_column_values`` against ``COLUMN_VALUE_CONSTRAINTS``, which is
  itself derived from the same declarations
- Non-finite (NaN / +-inf) input scrubbing
- Values supplied but not applied (DQ025) and empty values the run fills in itself
  (DQ027), ``contracts/input_value_checks.py``
- Declared referential integrity — single-parent links and the polymorphic
  ``beneficiary_type`` / ``beneficiary_reference`` links of collateral,
  guarantees and provisions (DQ005 / DQ001), and the collateral-link table's
  own CRM009-CRM011, all resolved by one per-table universe builder
- SA-CCR trade inputs priced with a conservative fallback (CCR021-CCR023,
  CCR037), on the Art. 279b(1)(c) notional limb (CCR035) or with no adjusted
  notional at all (CCR038), or as an FX transaction of one payment leg
  (CCR036), ``contracts/ccr_input_checks.py``
- Regulatory output bounds on the aggregated results frame
- Branch-reason findings at the pipeline exit: BR001 (a row on
  ``UNKNOWN_FALLBACK``) and IRB009 (a retail IRB row priced on an Art. 161(1)
  corporate supervisory LGD)

Every per-table check in the bundle gate is a ``_TableCheck`` — a lazy plan
plus the reader that turns its frame into errors — and
``validate_bundle_values`` executes all of them in ONE ``pl.collect_all``.
The gate ran ~26 separate collects per run (one per table per check) before
that; the count, not the plans, was the cost (test-suite runtime proposal,
Lever 2 item 3), and the ratchet in
``tests/contracts/test_pipeline_collect_budget.py`` is what keeps it down.

Schema shape is NOT validated here. Every ``RawDataBundle`` frame carries a
loader edge brand (``contracts/edges.py``, ``contracts.bundles``
``SEALED_FRAME_FIELDS``), and the seal that grants the brand already injects
missing required columns (reported as DQ001 by the loader) and casts declared
columns to their declared dtype. A schema-shape check downstream of that seal
is structurally incapable of firing.

References:
- CRR Art. 160/163: PD; Art. 161/164: LGD; Art. 166(8)/(10): own-estimate CCF
- CRR Art. 111 (SA) / Art. 166 (IRB): exposure value
- CRR Art. 92(3); CRE31.5: the 1250% risk-weight cap
- docs/plans/test-space-correctness-proposal.md (Phases 0 and 1)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import polars as pl
from watchfire import cites

from rwa_calc.contracts.ccr_input_checks import (
    ccr_fx_second_leg_errors,
    ccr_fx_second_leg_findings,
    ccr_missing_notional_errors,
    ccr_missing_notional_findings,
    ccr_notional_limb_errors,
    ccr_notional_limb_findings,
    ccr_trade_errors,
    ccr_trade_findings,
)
from rwa_calc.contracts.errors import (
    ERROR_CCF_OUT_OF_RANGE,
    ERROR_COLLATERAL_LINK_DUPLICATE,
    ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY,
    ERROR_COLLATERAL_LINK_UNKNOWN_COLLATERAL,
    ERROR_EAD_NULL,
    ERROR_INPUT_OUT_OF_DOMAIN,
    ERROR_INVALID_COLUMN_VALUE,
    ERROR_INVALID_VALUE,
    ERROR_LGD_OUT_OF_RANGE,
    ERROR_MATURITY_INVALID,
    ERROR_MISSING_FIELD,
    ERROR_NEGATIVE_AMOUNT,
    ERROR_ORPHAN_REFERENCE,
    ERROR_PD_OUT_OF_RANGE,
    ERROR_RW_ABOVE_CAP,
    ERROR_RW_NEGATIVE,
    ERROR_RWA_NEGATIVE,
    ERROR_RWA_NULL,
    ERROR_UNAUTHORISED_RETAIL_SUPERVISORY_LGD,
    ERROR_UNKNOWN_BRANCH_FALLBACK,
    CalculationError,
    ErrorCategory,
    ErrorSeverity,
    absent_beneficiary_type_error,
    absent_reference_error,
    dfc_allocation_input_missing_error,
    duplicate_collateral_reference_error,
    duplicate_input_key_error,
    engine_only_risk_type_error,
    exposure_reference_collision_error,
    failed_trade_side_unknown_warning,
    fx_rate_missing_error,
    issued_item_on_commitment_risk_type_warning,
    negative_amount_without_netting_warning,
    non_finite_raw_input_error,
    orphan_beneficiary_error,
    orphan_reference_error,
    repeated_input_row_error,
    unconfirmed_undrawn_beneficiary_warning,
    unresolved_beneficiary_type_error,
    unresolved_obs_risk_type_warning,
    unsupported_ciu_holding_class_warning,
)
from rwa_calc.contracts.input_value_checks import input_value_check
from rwa_calc.contracts.reporting_scope import analyse_mapping, analyse_registry, membership
from rwa_calc.data.column_spec import PolymorphicForeignKey
from rwa_calc.domain.branch_reasons import (
    BRANCH_REASON_VOCABULARIES,
    IRB_LGD_BRANCH_REASON,
    UNKNOWN_FALLBACK,
    IrbLgdReason,
)
from rwa_calc.domain.enums import ExposureClass, ReportingBasis

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from rwa_calc.contracts.bundles import AggregatedResultBundle, RawDataBundle
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.contracts.reporting_intake import ReportingInputCheck
    from rwa_calc.data.column_spec import (
        ColumnDomain,
        ForeignKey,
        OwnPairReader,
        Reference,
        ReferenceTarget,
        SupersedingTable,
    )

# Regulatory reference for collateral link validation (CRM)
COLLATERAL_LINK_CRM_REFERENCE = "CRR Art. 193/194"

#: Below this magnitude an amount counts as zero. Not a regulatory value — the
#: currency-unit scale of these columns puts any real balance many orders above
#: it. Kept identical to ``engine/ccf.py``'s ``_nominal_is_zero`` threshold so
#: the DQ016 gate and the CCF rule it reports on cannot disagree about which
#: rows carry an amount; duplicated rather than imported because check 12 bars
#: ``contracts/`` from importing ``engine/``.
_ZERO_AMOUNT_TOLERANCE = 1e-10

#: The categorical columns whose engine-only values report as DQ023, not DQ006.
_RISK_TYPE_COLUMNS: frozenset[str] = frozenset({"risk_type", "underlying_risk_type"})


# =============================================================================
# DECLARED INPUT-DOMAIN GATE
# =============================================================================
#
# Phase 1 of docs/plans/test-space-correctness-proposal.md. Phase 0 shipped
# this gate as a collector over FOUR hand-written range validators
# (``validate_pd_range``, ``validate_lgd_range``, ``validate_ccf_modelled``,
# ``validate_non_negative_amounts``), so a column got validation only when
# somebody remembered to add a branch for it. Those four are gone: the domain
# now lives on the column declaration (``data/schemas.py``
# ``ColumnSpec.domain``) and this reads every declaration generically. Their
# pins were removed from ``CONTRACTS_GUARD_SURFACE`` in the same change, which
# is the documented path for deliberately retiring a guard.
#
# What the declaration does NOT carry is the error TAXONOMY. Which code and
# severity an out-of-domain value publishes is a contracts-layer concern (and
# ``data/`` may not import ``contracts/`` — arch_check check 12), so the
# legacy pins live here.

#: Columns whose out-of-domain error code the estate already publishes, and
#: which therefore may not change. A NEW declared domain needs no entry — it
#: reports as ``DQ013`` / ERROR. This is an error-taxonomy compatibility table,
#: NOT a second home for the domains themselves.
_DOMAIN_REPORTING: dict[str, tuple[str, ErrorSeverity]] = {
    "pd": (ERROR_PD_OUT_OF_RANGE, ErrorSeverity.ERROR),
    "lgd": (ERROR_LGD_OUT_OF_RANGE, ErrorSeverity.ERROR),
    "lgd_unsecured": (ERROR_LGD_OUT_OF_RANGE, ErrorSeverity.ERROR),
    "ccr_modelled_lgd": (ERROR_LGD_OUT_OF_RANGE, ErrorSeverity.ERROR),
    "wwr_lgd_override": (ERROR_LGD_OUT_OF_RANGE, ErrorSeverity.ERROR),
    "ccf_modelled": (ERROR_CCF_OUT_OF_RANGE, ErrorSeverity.ERROR),
    # WARNING, not ERROR, and deliberately so: the engine CLIPS effective
    # maturity to [1/365, 5.0] downstream, so an out-of-range value still
    # produces a calculable row. Severity is the estate's existing IRB003
    # contract (tests/unit/test_effective_maturity.py) and changing it is a
    # separate decision from declaring the domain.
    "effective_maturity": (ERROR_MATURITY_INVALID, ErrorSeverity.WARNING),
}

#: Monetary columns Phase 0 already published under DQ012. Grouped rather than
#: listed one-per-entry above because they share one domain
#: (``_NON_NEGATIVE_AMOUNT_DOMAIN``) and one code.
_NEGATIVE_AMOUNT_COLUMNS: frozenset[str] = frozenset(
    {
        "limit",
        "nominal_amount",
        "market_value",
        "nominal_value",
        "max_pledge_amount",
        "amount_covered",
        "amount",
        "carrying_value",
        "fair_value",
    }
)


@dataclass(frozen=True)
class _DomainSpec:
    """One declared (column, domain) pair to report on, and how to report it."""

    column: str
    domain: ColumnDomain
    code: str
    severity: ErrorSeverity


@dataclass(frozen=True)
class _TableCheck:
    """One per-table input check, split into its plan and the reader of its result.

    ``validate_bundle_values`` gathers every table's checks and executes their
    plans in ONE ``pl.collect_all`` — a shared source frame is scanned once —
    then calls each ``decode`` on its frame in the order the checks were
    built, so the error list reads exactly as it did when every check
    collected for itself.

    ``fallback`` is the check's own recovery when its plan cannot be executed
    at all. Only the categorical batch carries one (per-column
    ``validate_column_values``, the behaviour it always had); a check without
    one re-raises, exactly as its standalone collect did.
    """

    plan: pl.LazyFrame
    decode: Callable[[pl.DataFrame], list[CalculationError]]
    fallback: Callable[[], list[CalculationError]] | None = None


def _validate_declared_domains(
    lf: pl.LazyFrame,
    table_name: str,
    present: frozenset[str],
    sample_cap: int = 5,
) -> _TableCheck | None:
    """Flag input values outside the domain their column DECLARES.

    The generic reader of ``ColumnSpec.domain``. For every column the table's
    schema declares a domain for and the frame actually carries, this builds
    the domain's own violation predicate into ONE aggregate plan per table —
    whatever the number of validated columns — whose single row
    ``_domain_violation_errors`` turns into row-named ``CalculationError``s.

    Severity is ERROR unless ``_DOMAIN_REPORTING`` pins otherwise: an
    out-of-domain PD, LGD, CQS or amount does not degrade, it produces a
    plausible and wrong capital number in silence. A feed expressing PD in
    percent rather than as a fraction (``1.5`` for 1.5%) understates a
    GBP 1m senior corporate F-IRB exposure's RWA by 99.95% with no other
    signal; a CQS of 0, 7 or 99 silently takes the unrated 100% branch.

    The bounds themselves, and the justification for each, live on the
    declarations in ``data/schemas.py`` — deliberately not restated here,
    because a bound with two homes is a bound that drifts.

    Null is never a domain violation: a MISSING PD/LGD is IRB004/IRB005's
    business and a missing amount is the loader's.

    Args:
        lf: The table's LazyFrame.
        table_name: ``TABLE_SCHEMAS`` key — resolves the declaring schema,
            the natural key, and the message prefix.
        present: ``lf``'s column names, resolved once by :func:`_table_checks`
            for every check it builds off the same frame object.
        sample_cap: Maximum per-row errors emitted per column (default 5);
            a single summary error carries the truthful omitted count.

    Returns:
        The table's check, or None when its schema declares no domain the
        frame carries (nothing to run).
    """
    from rwa_calc.data.schemas import TABLE_KEY_COLUMNS, TABLE_SCHEMAS

    schema = TABLE_SCHEMAS.get(table_name)
    if schema is None:
        return None

    specs: list[_DomainSpec] = []
    for column, spec in schema.items():
        if spec.domain is None or column not in present:
            continue
        code, severity = _reporting_for(column)
        specs.append(_DomainSpec(column=column, domain=spec.domain, code=code, severity=severity))
    if not specs:
        return None

    key_column = TABLE_KEY_COLUMNS.get(table_name)
    if key_column not in present:
        key_column = None

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        return _domain_violation_errors(
            frame.row(0, named=True), key_column, specs, table_name, sample_cap
        )

    return _TableCheck(
        plan=lf.select(_domain_violation_exprs(key_column, specs, sample_cap)), decode=decode
    )


def _reporting_for(column: str) -> tuple[str, ErrorSeverity]:
    """The error code and severity a domain violation on ``column`` publishes."""
    if column in _NEGATIVE_AMOUNT_COLUMNS:
        return ERROR_NEGATIVE_AMOUNT, ErrorSeverity.ERROR
    return _DOMAIN_REPORTING.get(column, (ERROR_INPUT_OUT_OF_DOMAIN, ErrorSeverity.ERROR))


def _domain_violation_exprs(
    key_column: str | None,
    specs: list[_DomainSpec],
    sample_cap: int,
) -> list[pl.Expr]:
    """The aggregate expressions behind every declared domain's violation predicate.

    Per spec three length-1 outputs — the violation count, up to
    ``sample_cap`` offending keys, and their values — so the whole table is
    one aggregate row however many columns were validated.

    ``key_column`` may be None for a table with no single-column identity; the
    per-row errors then carry no ``exposure_reference`` rather than the table
    being skipped. Skipping was Phase 0's behaviour and it silently excluded
    every table absent from the key registry — including ``counterparties``,
    which owns the CQS columns.
    """
    exprs: list[pl.Expr] = []
    for spec in specs:
        invalid = spec.domain.violation_expr(spec.column)
        exprs.append(invalid.sum().alias(f"n_{spec.column}"))
        if key_column is not None:
            exprs.append(
                pl.col(key_column)
                .cast(pl.String)
                .filter(invalid)
                .head(sample_cap)
                .implode()
                .alias(f"k_{spec.column}")
            )
        exprs.append(
            pl.col(spec.column).filter(invalid).head(sample_cap).implode().alias(f"v_{spec.column}")
        )
    return exprs


def _domain_violation_errors(
    row: dict[str, Any],
    key_column: str | None,
    specs: list[_DomainSpec],
    table_name: str,
    sample_cap: int,
) -> list[CalculationError]:
    """Read the aggregate row ``_domain_violation_exprs`` produced into errors.

    Up to ``sample_cap`` row-named errors per column, then one summary
    carrying the truthful omitted count.
    """
    errors: list[CalculationError] = []
    for spec in specs:
        total = int(row[f"n_{spec.column}"] or 0)
        if total == 0:
            continue
        values = list(row[f"v_{spec.column}"] or [])
        keys: list[str | None] = (
            list(row[f"k_{spec.column}"] or []) if key_column is not None else [None] * len(values)
        )
        expected = spec.domain.describe()
        message = (
            f"[{table_name}] '{spec.column}' outside its declared domain "
            f"{expected} — {total} row(s)"
        )
        errors.extend(
            CalculationError(
                code=spec.code,
                message=f"{message} (value={value})",
                severity=spec.severity,
                category=ErrorCategory.DATA_QUALITY,
                exposure_reference=reference,
                regulatory_reference=spec.domain.reason,
                field_name=spec.column,
                expected_value=expected,
                actual_value=str(value),
            )
            for reference, value in zip(keys, values, strict=False)
        )
        if total > len(values):
            errors.append(
                CalculationError(
                    code=spec.code,
                    message=(
                        f"{message}: {total - len(values)} additional row(s) omitted "
                        f"beyond sample_cap={sample_cap}"
                    ),
                    severity=spec.severity,
                    category=ErrorCategory.DATA_QUALITY,
                    regulatory_reference=spec.domain.reason,
                    field_name=spec.column,
                    expected_value=expected,
                )
            )
    return errors


# =============================================================================
# COLUMN VALUE VALIDATORS
# =============================================================================


def _invalid_value_expr(
    context: str, column: str, valid_values: set[str], columns: frozenset[str]
) -> pl.Expr:
    """Apply the same row-level issuer rule in batched and fallback checks."""
    value = pl.col(column).str.to_lowercase()
    valid = value.is_in({v.lower() for v in valid_values})
    if (
        context == "collateral"
        and column == "issuer_type"
        and {"collateral_type", "held_by_counterparty_reference"} <= columns
    ):
        from rwa_calc.data.schemas import (
            INSTITUTION_DEPOSIT_HOLDER_TYPES,
            THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES,
            VALID_ISSUER_TYPES,
        )

        # On third-party deposits the issuer describes the holding bank.
        # Preserve the ordinary securities domain and explicit custom constraints.
        if valid_values == VALID_ISSUER_TYPES:
            held_deposit = (
                pl.col("collateral_type")
                .cast(pl.String)
                .str.to_lowercase()
                .is_in(THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES)
                & (pl.col("held_by_counterparty_reference").cast(pl.String).str.strip_chars() != "")
                & value.is_in(INSTITUTION_DEPOSIT_HOLDER_TYPES)
            )
            valid = valid | held_deposit.fill_null(False)
    return pl.col(column).is_not_null() & ~valid


def validate_column_values(
    lf: pl.LazyFrame,
    column: str,
    valid_values: set[str],
    context: str = "",
) -> list[CalculationError]:
    """
    Validate that all non-null values in a column are in the valid set.

    Case-insensitive comparison. Null values are skipped (treated as
    missing data, not invalid values).

    Args:
        lf: LazyFrame to validate
        column: Column name to check
        valid_values: Set of allowed lowercase string values
        context: Context string for error messages (e.g. table name)

    Returns:
        List of CalculationError objects for invalid values found
    """
    schema = lf.collect_schema()
    if column not in schema.names():
        return []

    # Find distinct invalid values with counts
    invalid_df = (
        lf.filter(_invalid_value_expr(context, column, valid_values, frozenset(schema.names())))
        .group_by(column)
        .len()
        .collect()
    )

    return [
        _invalid_column_value_error(context, column, row[column], row["len"], valid_values)
        for row in invalid_df.iter_rows(named=True)
    ]


def _invalid_column_value_error(
    context: str,
    column: str,
    bad_value: object,
    count: int,
    valid_values: set[str],
) -> CalculationError:
    """The error for one distinct out-of-set value of a categorical column.

    DQ006 WARNING, except for an engine-only risk type (``data/schemas.py::
    ENGINE_ONLY_RISK_TYPES``) on a lending table's risk-type column: that value
    is outside the lending domain for a reason the generic code cannot say —
    the row would be routed to a counterparty-credit-risk treatment it is not
    priced under — so it is reported once, as DQ023 ERROR (review finding
    CC-19), saying whether the hierarchy stage disregards it.
    """
    from rwa_calc.data.schemas import DISREGARDED_ENGINE_ONLY_RISK_TYPES, ENGINE_ONLY_RISK_TYPES

    canonical = str(bad_value).strip().upper()
    if column in _RISK_TYPE_COLUMNS and canonical in ENGINE_ONLY_RISK_TYPES:
        return engine_only_risk_type_error(
            table=context,
            column=column,
            value=str(bad_value),
            count=count,
            disregarded=canonical in DISREGARDED_ENGINE_ONLY_RISK_TYPES,
        )
    sorted_valid = sorted(valid_values)
    return CalculationError(
        code=ERROR_INVALID_COLUMN_VALUE,
        message=(
            f"[{context}] Invalid value '{bad_value}' for column '{column}' "
            f"({count} row(s)). "
            f"Valid values: {sorted_valid}"
        ),
        severity=ErrorSeverity.WARNING,
        category=ErrorCategory.DATA_QUALITY,
        field_name=column,
        expected_value=", ".join(sorted_valid),
        actual_value=str(bad_value),
    )


def bundle_frames(bundle: RawDataBundle) -> dict[str, pl.LazyFrame | None]:
    """Every input frame the domain gate visits, keyed by ``TABLE_SCHEMAS`` name.

    Hoisted out of :func:`validate_bundle_values` so it is a fact a checker can
    read rather than a literal buried in a loop:
    ``scripts/check_input_domains.py`` asserts that every schema carrying a
    declared domain appears here. A domain nobody validates is guard-shaped
    code that reads as coverage — the same failure ``arch_check`` check 20
    stops on the function side, one level down at the declaration.

    The nested CCR / SFT leaves are reached through their composite bundles
    (``RawDataBundle.ccr`` / ``.sft``), which are None for firms with no
    derivative or SFT book.
    """
    frames: dict[str, pl.LazyFrame | None] = {
        "facilities": bundle.facilities,
        "loans": bundle.loans,
        "contingents": bundle.contingents,
        "counterparties": bundle.counterparties,
        "collateral": bundle.collateral,
        "collateral_links": bundle.collateral_links,
        "guarantees": bundle.guarantees,
        "provisions": bundle.provisions,
        "ratings": bundle.ratings,
        "specialised_lending": bundle.specialised_lending,
        "equity_exposures": bundle.equity_exposures,
        "ciu_holdings": bundle.ciu_holdings,
        "fx_rates": bundle.fx_rates,
        "facility_mappings": bundle.facility_mappings,
        "model_permissions": bundle.model_permissions,
        "securitisation_allocations": bundle.securitisation_allocations,
        "securitisation_positions": bundle.securitisation_positions,
        "cva_counterparties": bundle.cva_counterparties,
        "cva_hedges": bundle.cva_hedges,
    }
    if bundle.ccr is not None:
        frames["ccr.trades"] = bundle.ccr.trades.trades
        frames["ccr.netting_sets"] = bundle.ccr.netting_sets.netting_sets
        frames["ccr.margin_agreements"] = bundle.ccr.margin_agreements.margin_agreements
        frames["ccr.ccr_collateral"] = bundle.ccr.ccr_collateral.ccr_collateral
        if bundle.ccr.failed_trades is not None:
            frames["ccr.failed_trades"] = bundle.ccr.failed_trades.failed_trades
        frames["ccr.default_fund_contributions"] = bundle.ccr.default_fund_contributions
    if bundle.sft is not None:
        frames["sft.trades"] = bundle.sft.trades.sft_trades
        if bundle.sft.collateral is not None:
            frames["sft.collateral"] = bundle.sft.collateral.sft_collateral
    return frames


def validate_bundle_values(
    bundle: RawDataBundle,
    constraints: dict[str, dict[str, set[str]]] | None = None,
    *,
    config: CalculationConfig | None = None,
    reporting_input: ReportingInputCheck | None = None,
) -> list[CalculationError]:
    """
    Validate the input domain of every column in a RawDataBundle.

    The whole-bundle input gate. Iterates over every table in the bundle
    (:func:`bundle_frames`) and, per table, checks:

    - **Declared domains** — every ``ColumnSpec.domain`` the table's schema
      declares and the frame carries (:func:`_validate_declared_domains`),
      one aggregate plan per table, with the offending row named.
    - **Categorical domains** against the constraints registry (DQ006, or
      DQ023 for an engine-only risk type on a lending table), all columns
      batched into a single plan.
    - **Exposure-table rules** — unreferenced negative on-balance amounts
      (DQ010).
    - **Ratings** — the short-term rating scope contract (DQ002).
    - **SA-CCR trades** — inputs engine/ccr prices with a conservative fallback:
      unrecognised risk category (CCR021), credit quality / commodity type
      (CCR022), netting set missing from the netting-set table (CCR023); and
      equity / commodity trades priced on their notional because market price x
      units is not supplied (CCR035), or at zero because that notional is 0 or
      null too (CCR038); FX trades with no second-leg notional, read as one
      payment leg (CCR036) or with a stated second leg whose notional the rule
      needs (CCR037, configuration-dependent — see below)
      (:mod:`rwa_calc.contracts.ccr_input_checks`).

    And, when ``config`` is supplied, the checks that need the run's
    ``base_currency``: every amount in a currency with no FX rate into the
    reporting currency (DQ020, :func:`_validate_missing_fx_rates`, which also
    reads ``apply_fx_conversion``), and CCR037 (a stated second FX leg in the
    reporting currency needs no notional, Art. 279b(1)(b)(ii)). Both are
    therefore skipped by the configless file-loader call and raised by the
    pipeline entry.

    Every per-table check is a :class:`_TableCheck`; all of them are executed
    in ONE ``pl.collect_all`` (:func:`_run_table_checks`) and decoded in
    build order, so the error list is what the per-check collects produced,
    at one materialisation instead of one per table per check.

    Then, cross-table, the collateral-link referential integrity checks.

    Called from both pipeline entries: ``engine/loader.py::_build_bundle``
    for the file path (so the returned bundle carries its own errors) and
    ``engine/pipeline.py::run_with_data`` for the in-memory path, which
    de-duplicates against the errors already on the bundle so the file path
    never double-reports.

    Args:
        bundle: RawDataBundle to validate
        constraints: Override constraints dict; defaults to COLUMN_VALUE_CONSTRAINTS
        config: The run's configuration; enables the configuration-dependent
            checks (DQ020, and the protection-link findings that turn on link
            splitting or FX conversion, ``_CONFIG_BOUND``). None skips them.

    Returns:
        List of CalculationError objects for any invalid values found
    """
    if constraints is None:
        from rwa_calc.data.schemas import COLUMN_VALUE_CONSTRAINTS

        constraints = COLUMN_VALUE_CONSTRAINTS

    frames = bundle_frames(bundle)
    columns = _table_column_names(frames)

    checks: list[_TableCheck] = []
    if reporting_input is not None:
        checks.append(_TableCheck(plan=reporting_input.plan(bundle), decode=reporting_input.decode))
    supplied = {table_name for table_name, lf in frames.items() if lf is not None}
    for table_name, lf in frames.items():
        if lf is None:
            continue
        checks.extend(
            _table_checks(lf, table_name, constraints.get(table_name, {}), columns[table_name])
        )
        # Values supplied but not applied (DQ025), and empty values the run fills in
        # with a reading of its own (DQ027).
        value_check = input_value_check(lf, table_name, columns[table_name], supplied=supplied)
        if value_check is not None:
            checks.append(_TableCheck(plan=value_check.plan, decode=value_check.decode))
    # SA-CCR trade inputs that engine/ccr prices with a conservative fallback
    # (CCR021 risk category, CCR022 risk factor, CCR023 orphan trade). A
    # cross-table plan (trades + netting sets) riding the same single collect.
    ccr_findings = ccr_trade_findings(bundle, columns.get("ccr.trades", frozenset()))
    if ccr_findings is not None:
        checks.append(_TableCheck(plan=ccr_findings, decode=ccr_trade_errors))
    # Equity / commodity trades engine/ccr prices on the Art. 279b(1)(c) notional
    # limb because market price x units is not supplied (CCR035), or at zero
    # because that notional is 0 / null too (CCR038), P1.406.
    limb_findings = ccr_notional_limb_findings(bundle, columns.get("ccr.trades", frozenset()))
    if limb_findings is not None:
        checks.append(_TableCheck(plan=limb_findings, decode=ccr_notional_limb_errors))
    # FX trades engine/ccr prices with no second-leg notional and makes their own
    # hedging set: read as one payment leg (CCR036) or a stated second leg whose
    # notional the rule needs (CCR037), P1.406. CCR037 reads the reporting
    # currency (a stated reporting-currency second leg needs no notional, rule
    # (ii)), so the configless call plans CCR036 only.
    fx_leg_findings = ccr_fx_second_leg_findings(
        bundle,
        columns.get("ccr.trades", frozenset()),
        base_currency=None if config is None else config.base_currency,
    )
    if fx_leg_findings is not None:
        checks.append(_TableCheck(plan=fx_leg_findings, decode=ccr_fx_second_leg_errors))
    # Interest-rate, credit, FX and other-risks trades with no notional to form an
    # Art. 279b(1) adjusted notional from: a zero add-on (CCR038), P1.506.
    missing_notional = ccr_missing_notional_findings(
        bundle,
        columns.get("ccr.trades", frozenset()),
        base_currency=None if config is None else config.base_currency,
    )
    if missing_notional is not None:
        checks.append(_TableCheck(plan=missing_notional, decode=ccr_missing_notional_errors))
    if config is not None:
        fx_check = _validate_missing_fx_rates(frames, columns, config)
        if fx_check is not None:
            checks.append(fx_check)
    # The facility-to-facility edges the referential checks resolve a facility's
    # undrawn rows on: a handful of rows, collected in the same batch rather than
    # by a collect of their own (the hierarchy stage collects them eagerly too).
    collected_forest: list[_FacilityForest] = []
    edge_plan = _facility_edge_plan(frames, columns)
    if edge_plan is not None:
        checks.append(_TableCheck(plan=edge_plan, decode=_facility_forest_reader(collected_forest)))
    all_errors = _run_table_checks(checks)
    forest = collected_forest[0] if collected_forest else _NO_FACILITY_FOREST

    # Cross-table referential integrity for the M:N collateral-links table.
    all_errors.extend(
        validate_collateral_links(bundle, columns=columns, config=config, forest=forest)
    )

    # Declared foreign keys (DQ005 / DQ001) and natural-key uniqueness (DQ004).
    # Both are cross-row / cross-table facts, so they follow the per-table pass.
    all_errors.extend(
        validate_referential_integrity(bundle, columns=columns, config=config, forest=forest)
    )
    all_errors.extend(validate_duplicate_keys(bundle, columns=columns))

    return all_errors


def _table_column_names(
    frames: Mapping[str, pl.LazyFrame | None],
) -> dict[str, frozenset[str]]:
    """Resolve every supplied frame's column names ONCE, keyed by table name.

    ``LazyFrame.collect_schema()`` walks the whole plan, so it is O(plan
    NODES) and a fixed per-run tax a big book never outgrows. The input gate
    asks the same handful of raw frames "which columns do you carry?" from a
    dozen places — every per-table check builder, every declared foreign key,
    every unique key — and each ask used to re-walk the plan.

    Safe by CONSTRUCTION rather than by assumption, which is the whole point
    of resolving here: the returned names describe the exact ``LazyFrame``
    OBJECTS in ``frames``, and every consumer is handed the entry for the
    object it was already given. A LazyFrame is immutable, so a name resolved
    off one cannot go stale while that object is the one being tested — the
    staleness trap that makes a threaded column set dangerous elsewhere
    (see ``data/column_spec.py::ensure_columns``) cannot arise.

    Absent tables map to an empty set, so a caller can look up any
    ``TABLE_SCHEMAS`` key without a presence dance; ``frames[name] is None``
    remains the test for "table not supplied".
    """
    return {
        name: frozenset(lf.collect_schema().names()) if lf is not None else frozenset()
        for name, lf in frames.items()
    }


def _table_checks(
    lf: pl.LazyFrame,
    table_name: str,
    table_constraints: dict[str, set[str]],
    columns: frozenset[str],
) -> list[_TableCheck]:
    """The per-table checks for one bundle frame, in the order their errors are emitted.

    ``columns`` is ``lf``'s resolved column names — every builder below reads
    the SAME frame object, so the set is resolved once here and threaded
    rather than re-walked per check.
    """
    checks: list[_TableCheck | None] = []
    if table_constraints:
        checks.append(_validate_table_columns_batched(lf, table_constraints, table_name, columns))

    # Declared input domains; a no-op for a table whose schema declares none.
    checks.append(_validate_declared_domains(lf, table_name, columns))

    # A negative on-balance amount is the Art. 195/219 netting convention,
    # so it is NOT a declared-domain violation — only an UNREFERENCED one
    # is, and that needs a second column to decide.
    if table_name in {"facilities", "loans", "contingents"}:
        checks.append(_validate_negative_amounts_without_netting(lf, table_name, columns))

    # CRR Art. 111 Annex I / PS1/26 Table A1: an OBS amount with neither a
    # risk_type nor an obs_product is priced on the regime's residual limb
    # with no signal of any kind today — DQ006 filters nulls out before its
    # domain test (P1.267).
    if table_name in {"facilities", "contingents"}:
        checks.append(_validate_unresolved_obs_risk_type(lf, table_name, columns))

    # CRR Art. 166(8)(d) vs 166(10)(b): a contingent on a commitment bucket that
    # is still marked as an issued item (the contingent default) — CM-09.
    if table_name == "contingents":
        checks.append(_validate_issued_item_on_commitment_risk_type(lf, table_name, columns))

    # PRA PS1/26 Art. 120(2B) / Art. 122(3): short-term rating rows must
    # carry a scope (which exposure they attach to). Flag rows that violate
    # the is_short_term ↔ scope_type/scope_id contract.
    if table_name == "ratings":
        checks.append(_validate_short_term_rating_scope(lf, columns))

    # PS1/26 Art. 132A(1): a look-through holding is weighted "as if directly
    # held"; a class outside the ExposureClass vocabulary cannot be, and the
    # engine weights it at the Art. 132(2) 1,250% fall-back (SA008).
    if table_name == "ciu_holdings":
        checks.append(_validate_ciu_holding_classes(lf, columns))
    # CRR Art. 378: a DvP failed trade's loss depends on its side (CC-09).
    if table_name == "ccr.failed_trades":
        checks.append(_validate_failed_trade_side(lf, columns))

    # CCR (CRR) Part Art. 308(2): a QCCP pre-funded contribution needs K_CCP and
    # DF_CM to be allocated its share (CC-10).
    if table_name == "ccr.default_fund_contributions":
        checks.append(_validate_dfc_allocation_inputs(lf, columns))
    return [check for check in checks if check is not None]


def _run_table_checks(checks: list[_TableCheck]) -> list[CalculationError]:
    """Execute every check's plan in one ``pl.collect_all`` and decode in order.

    When the batch cannot be executed, each plan is collected on its own so a
    check that fails alone reaches its own ``fallback`` — or re-raises, as it
    would have standalone — while every other check still reports normally.
    That is the behaviour the per-check collects had; only the cost of the
    failure path differs.
    """
    if not checks:
        return []
    try:
        frames: list[pl.DataFrame] | None = pl.collect_all([check.plan for check in checks])
    except Exception:
        frames = None

    errors: list[CalculationError] = []
    if frames is not None:
        for check, frame in zip(checks, frames, strict=True):
            errors.extend(check.decode(frame))
        return errors

    for check in checks:
        try:
            frame = check.plan.collect()
        except Exception:
            if check.fallback is None:
                raise
            errors.extend(check.fallback())
            continue
        errors.extend(check.decode(frame))
    return errors


def scrub_non_finite_values(bundle: RawDataBundle) -> RawDataBundle:
    """Null out non-finite (NaN / ±inf) float values in every raw input table.

    The pipeline-entry gate for the DQ011 error family: a NaN in any float
    input column (a guarantee ``amount_covered``, a loan ``drawn_amount`` /
    ``effective_maturity``, a rating ``pd``, ...) survives every downstream
    arithmetic step — Polars ``.sum()`` propagates NaN — poisoning the
    affected exposure's ``rwa_final`` (surfacing only later as an aggregator
    AGG001 error) and, through the Basel 3.1 portfolio output floor, every
    other row's post-floor RWA. Null is the documented degradation value
    (see ``missing_required_column_error``): downstream null semantics
    exclude the value instead of blanking totals.

    Iterates the ``RAW_TABLE_EDGES`` frames (the ``RawDataBundle`` LazyFrame
    fields; the nested CCR/SFT composite bundles are out of scope here — the
    aggregator AGG001 scan still nets any non-finite they produce). Per
    table: one aggregate pass counts non-finite values per float column;
    clean tables pass through untouched (a fully clean bundle is returned
    identically). Dirty columns are nulled, the frame is re-branded for its
    loader edge, and one :func:`non_finite_raw_input_error` per (table,
    column) — carrying up to five affected row references — is appended to
    the bundle's error list.

    Called by ``PipelineOrchestrator.run_with_data`` so both entry paths
    (file loader and in-memory bundles) are covered.
    """
    from rwa_calc.contracts.edges import RAW_TABLE_EDGES, brand

    replacements: dict[str, pl.LazyFrame] = {}
    new_errors: list[CalculationError] = []

    for field_name, edge in RAW_TABLE_EDGES.items():
        # The mandatory group-feed contract contains only two string IDs.
        if field_name == "lending_mappings":
            continue
        frame = getattr(bundle, field_name, None)
        if frame is None:
            continue
        scrubbed = _scrub_table_non_finite(frame, field_name, new_errors)
        if scrubbed is not None:
            replacements[field_name] = brand(scrubbed, edge.name)

    if not replacements:
        return bundle

    from dataclasses import replace

    return replace(bundle, errors=list(bundle.errors) + new_errors, **replacements)


def _scrub_table_non_finite(
    lf: pl.LazyFrame,
    table_name: str,
    errors: list[CalculationError],
) -> pl.LazyFrame | None:
    """Null non-finite values in ``lf``'s float columns; ``None`` when clean.

    One aggregate ``.collect()`` counts non-finite values per float column
    (``is_finite()`` is null on null, so nulls are never counted); a second,
    dirty-tables-only collect samples up to five row references per affected
    column for the DQ011 message. The reference column is the first String
    column named ``*_reference`` in table order (``loan_reference``,
    ``guarantee_reference``, ...); tables without one emit no samples.
    """
    schema = lf.collect_schema()
    float_cols = [c for c, dt in schema.items() if dt in (pl.Float32, pl.Float64)]
    if not float_cols:
        return None

    counts = (
        lf.select(
            [(~pl.col(c).is_finite()).fill_null(value=False).sum().alias(c) for c in float_cols]
        )
        .collect()
        .row(0, named=True)
    )
    dirty = [c for c in float_cols if counts[c]]
    if not dirty:
        return None

    ref_col = next(
        (c for c in schema.names() if c.endswith("_reference") and schema[c] == pl.String),
        None,
    )
    samples: dict[str, list[str]] = {}
    if ref_col is not None:
        non_finite = [(~pl.col(c).is_finite()).fill_null(value=False) for c in dirty]
        sample_df = (
            lf.filter(pl.any_horizontal(non_finite))
            .select([pl.col(ref_col), *(pl.col(c) for c in dirty)])
            .head(100)
            .collect()
        )
        for c in dirty:
            mask = (~sample_df.get_column(c).is_finite()).fill_null(value=False)
            refs = sample_df.filter(mask).get_column(ref_col).cast(pl.String).to_list()
            samples[c] = list(dict.fromkeys(refs))[:5]

    errors.extend(
        non_finite_raw_input_error(
            table=table_name,
            column=c,
            count=int(counts[c]),
            references=samples.get(c),
        )
        for c in dirty
    )
    return lf.with_columns(
        [pl.when(pl.col(c).is_finite()).then(pl.col(c)).otherwise(None).alias(c) for c in dirty]
    )


def validate_collateral_links(
    bundle: RawDataBundle,
    *,
    columns: Mapping[str, frozenset[str]] | None = None,
    config: CalculationConfig | None = None,
    forest: _FacilityForest | None = None,
) -> list[CalculationError]:
    """Referential-integrity checks for the M:N collateral-links table.

    The collateral_links table lets one finite collateral item be pledged
    against multiple beneficiaries. Before the CRM stage splits the value, this
    validates that:

    - Every ``collateral_reference`` resolves to a real collateral item
      (``CRM009``).
    - Every ``(beneficiary_type, beneficiary_reference)`` resolves to a real
      exposure / facility / counterparty (``CRM010``), read as the link
      allocator reads it (``data/schemas.py::COLLATERAL_LINK_BENEFICIARY``,
      resolved by :func:`_reference_universe`): a direct type against the loan
      AND contingent references, type-agnostically except at a DQ019-colliding
      reference, where a ``loan`` / ``contingent``-typed link (its type read
      stripped) is re-keyed to ``<reference>#<type>`` first and reaches only
      the row of that type (:func:`_with_engine_key`); a null or unrecognised
      type, read unstripped, as a direct pointer; ``facility``
      and ``counterparty`` against their tables. A ``guarantee``-typed link is
      reported: the look-through that honours that type re-anchors the
      collateral TABLE only, before links are expanded, so such a link reaches
      no exposure. So is a link at a counterparty-credit-risk netting set
      (``ccr__<netting_set_id>``): the allocator gives a CCR row no demand, so
      the link takes no share — and, unlike a collateral-table pointer there,
      no CRM025 says so. A link at a facility's undrawn row
      (``<facility>_UNDRAWN``, a Facility Share's ``_UNDRAWN@<member>``, a
      Multiple Option Facility's ``_UNDRAWN_<sub>`` / ``_UNDRAWN_RESIDUAL``)
      resolves only where the input shows the engine will mint that row
      (:func:`_facility_undrawn_rows`); a fully drawn facility's is reported.
      Where the input cannot settle it (a drawing mapped under another root as
      well, or on a mapping pair that carries more than one ``child_type``
      among the rows the hierarchy stage keeps,
      netted at the run's FX rates, or an umbrella's headroom the sub-lines'
      conversion-factor order decides), the finding is a CRM010 WARNING, not an
      ERROR. A link whose outcome turns on the configuration
      (``apply_fx_conversion``, the reporting scope) is reported by the
      configured call only, in a CRM010 of its own.
    - No ``(collateral_reference, beneficiary_type, beneficiary_reference)``
      triple is duplicated (``CRM011``).

    Returns an empty list when no collateral_links table is supplied (the
    single-beneficiary path is unaffected). Never raises — all issues are
    accumulated as CalculationError.

    Args:
        bundle: RawDataBundle to validate.
        columns: Pre-resolved column names per table (:func:`_table_column_names`),
            supplied by :func:`validate_bundle_values`. Omitted, they are
            resolved here.
        config: The run's configuration, read only for whether drawings are
            netted at FX rates and for the reporting scope, which drops lending
            rows before any headroom is netted (:func:`_facility_undrawn_rows`).
            None (the configless loader call) reports no link whose outcome
            turns on either.
        forest: The facility forest, already collected in the input gate's
            batch by :func:`validate_bundle_values`. Omitted, it is collected
            here if a link needs it (:func:`_facility_forest_of`).

    References:
    - CRR Art. 193/194/207: CRM eligibility and recognition conditions
    """
    from rwa_calc.data.schemas import COLLATERAL_LINK_BENEFICIARY

    links = bundle.collateral_links
    if links is None:
        return []

    link_cols = set(links.collect_schema().names())
    required = {"collateral_reference", "beneficiary_type", "beneficiary_reference"}
    if not required.issubset(link_cols):
        # Missing required columns are reported by schema validation.
        return []

    errors: list[CalculationError] = []

    norm = links.select(
        pl.col("collateral_reference").cast(pl.String),
        pl.col("beneficiary_type").cast(pl.String).str.to_lowercase().alias("_bt"),
        pl.col("beneficiary_reference").cast(pl.String),
    )

    # --- CRM009: unknown collateral reference ---------------------------------
    # An absent collateral table yields an empty valid set, so the anti-join
    # flags every linked collateral_reference (a single linear code path).
    if bundle.collateral is not None and (
        "collateral_reference" in bundle.collateral.collect_schema().names()
    ):
        valid_coll = (
            bundle.collateral.select(pl.col("collateral_reference").cast(pl.String))
            .unique()
            .drop_nulls()
        )
    else:
        valid_coll = pl.LazyFrame(schema={"collateral_reference": pl.String})
    unknown_coll = (
        norm.select("collateral_reference")
        .unique()
        .join(valid_coll, on="collateral_reference", how="anti")
        .collect()["collateral_reference"]
        .to_list()
    )
    if unknown_coll:
        errors.append(
            CalculationError(
                code=ERROR_COLLATERAL_LINK_UNKNOWN_COLLATERAL,
                message=(
                    f"[collateral_links] {len(unknown_coll)} collateral_reference value(s) "
                    f"do not resolve to a collateral item: {sorted(unknown_coll)[:5]}. "
                    "Each link must reference a row in the collateral table."
                ),
                severity=ErrorSeverity.ERROR,
                category=ErrorCategory.CRM,
                field_name="collateral_reference",
                regulatory_reference=COLLATERAL_LINK_CRM_REFERENCE,
            )
        )

    # --- CRM010: unknown beneficiary (type, reference) ------------------------
    frames = bundle_frames(bundle)
    names = _table_column_names(frames) if columns is None else columns
    collided = _colliding_references(frames, names)
    universe, checkable = _reference_universe(
        frames,
        names,
        COLLATERAL_LINK_BENEFICIARY,
        collided,
        _UndrawnBasis(config=config, scope=_run_scope(bundle, config), forest=forest),
    )
    # One collect: a link that matches nothing (``_confirmed`` null) and one
    # that matches only a row the input cannot settle (``_confirmed`` False).
    # Matched on the link allocator's reading of the type (``_read_as``) and on
    # the key the DQ019 re-key gives the link (``_key``), as for the DQ005 gate.
    links_read = norm.select(
        "_bt",
        "beneficiary_reference",
        _read_as_expr(COLLATERAL_LINK_BENEFICIARY, pl.col("_bt")).alias("_read_as"),
    ).unique()
    unresolved = (
        _with_engine_key(
            links_read.filter(pl.col("_read_as").is_in(sorted(checkable))),
            "beneficiary_reference",
            pl.col("_bt"),
            collided,
        )
        .join(universe.rename({"_value": "_key"}), on=["_read_as", "_key"], how="left")
        .filter(pl.col("_confirmed").is_null() | ~pl.col("_confirmed"))
        .select(
            "_bt",
            "beneficiary_reference",
            "_key",
            "_rekeyed_as",
            "_confirmed",
            pl.col("_target_bound").fill_null(value=False),
        )
        .sort("_bt", "beneficiary_reference", nulls_last=True)
        .collect()
    )
    # A configuration-bound link is reported in a CRM010 of its own, so the
    # configless loader call (which leaves it out) and the pipeline call count
    # and sample every other link identically (``_CONFIG_BOUND``).
    for bound in (False, True):
        errors.extend(_unresolved_link_errors(unresolved.filter(pl.col("_target_bound") == bound)))

    # --- CRM011: duplicate links ---------------------------------------------
    dups = (
        norm.group_by(["collateral_reference", "_bt", "beneficiary_reference"])
        .len()
        .filter(pl.col("len") > 1)
        .collect()
    )
    if dups.height > 0:
        sample = (
            dups.head(5)
            .select(
                pl.concat_str(
                    ["collateral_reference", "_bt", "beneficiary_reference"], separator=":"
                ).alias("s")
            )["s"]
            .to_list()
        )
        errors.append(
            CalculationError(
                code=ERROR_COLLATERAL_LINK_DUPLICATE,
                message=(
                    f"[collateral_links] {dups.height} duplicated "
                    f"(collateral_reference, beneficiary_type, beneficiary_reference) "
                    f"triple(s): {sample}. Each link must be unique."
                ),
                severity=ErrorSeverity.ERROR,
                category=ErrorCategory.CRM,
                field_name="beneficiary_reference",
                regulatory_reference=COLLATERAL_LINK_CRM_REFERENCE,
            )
        )

    return errors


def _unresolved_link_errors(unresolved: pl.DataFrame) -> list[CalculationError]:
    """The CRM010 ERROR (links that match nothing) and WARNING (links unsettled) for a set.

    ``unresolved`` holds one row per distinct ``(_bt, beneficiary_reference)``
    link that does not resolve, with ``_confirmed`` null where it matches
    nothing and False where it names a facility undrawn row the input cannot
    confirm will be minted.
    """
    errors: list[CalculationError] = []
    unknown = unresolved.filter(pl.col("_confirmed").is_null())
    if unknown.height > 0:
        rekeyed = (
            " A link typed 'loan' or 'contingent' at a reference more than one "
            "exposure namespace claims (DQ019) is re-keyed by its type to "
            "'<reference>#<type>' before the links are allocated, so it reaches only "
            "the row of that type, never a row the engine mints under the bare "
            "reference (shown as 'type:reference -> key')."
            if unknown["_rekeyed_as"].is_not_null().any()
            else ""
        )
        errors.append(
            CalculationError(
                code=ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY,
                message=(
                    f"[collateral_links] {unknown.height} beneficiary link(s) do not "
                    f"resolve to an exposure, facility or counterparty the link allocator "
                    f"can secure: {_link_sample(unknown)}. A direct link resolves "
                    "against a loan or contingent reference, or against a facility's "
                    "undrawn row only where the engine will mint it: "
                    "'<facility_reference>_UNDRAWN' for a root or standalone facility "
                    "with headroom left after its drawings, '_UNDRAWN@<member>' per "
                    "member of such a facility drawn by more than one counterparty (a "
                    "Facility Share, which mints no plain row), and '_UNDRAWN_<sub>' / "
                    "'_UNDRAWN_RESIDUAL' for a Multiple Option Facility's sub-lines and "
                    "residual while its headroom reaches them; "
                    "a counterparty-credit-risk netting set ('ccr__<netting_set_id>') "
                    "takes no share of a finite item, because its exposure value already "
                    "reflects its collateral (CRR Art. 223(5A) / PS1/26 Art. 191A(4))."
                    f"{rekeyed}"
                ),
                severity=ErrorSeverity.ERROR,
                category=ErrorCategory.CRM,
                field_name="beneficiary_reference",
                regulatory_reference=COLLATERAL_LINK_CRM_REFERENCE,
            )
        )
    unconfirmed = unresolved.filter(pl.col("_confirmed").is_not_null())
    if unconfirmed.height > 0:
        errors.append(
            CalculationError(
                code=ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY,
                message=(
                    f"[collateral_links] {unconfirmed.height} beneficiary link(s) name a "
                    f"facility's undrawn row the input cannot confirm will be minted: "
                    f"{_link_sample(unconfirmed)}. The engine mints it only while there "
                    "is headroom for it, and a drawing or sub-facility in another "
                    "currency than the facility (netted at the run's FX rates), a drawing "
                    "mapped under another facility as well or on a (child, parent) pair "
                    "that carries more than one child_type among the facility_mappings "
                    "rows the hierarchy stage keeps, or a Multiple Option Facility "
                    "whose headroom does not cover its sub-lines together (which of them "
                    "it reaches turns on their conversion factors) leaves that open. "
                    "Where no row is minted the link takes no share of the item. "
                    "Link the facility instead (beneficiary_type 'facility')."
                ),
                severity=ErrorSeverity.WARNING,
                category=ErrorCategory.CRM,
                field_name="beneficiary_reference",
                regulatory_reference=COLLATERAL_LINK_CRM_REFERENCE,
            )
        )
    return errors


def _link_sample(links: pl.DataFrame) -> list[str]:
    """Up to five ``type:reference`` strings naming collateral-link rows, for a message.

    A link the DQ019 re-key changed reads ``type:reference -> key``
    (:func:`_with_engine_key`).
    """
    named = pl.concat_str(
        [pl.col("_bt").fill_null("null"), pl.col("beneficiary_reference")], separator=":"
    )
    return (
        links.head(5)
        .select(
            pl.when(pl.col("_rekeyed_as").is_not_null())
            .then(pl.concat_str([named, pl.lit(" -> "), pl.col("_key")]))
            .otherwise(named)
            .alias("s")
        )["s"]
        .to_list()
    )


# =============================================================================
# DECLARED REFERENTIAL INTEGRITY
# =============================================================================
#
# The cross-table half of the input gate. ``_validate_declared_domains`` above
# asks whether a value is admissible on its own; this asks whether it RESOLVES.
#
# Why reporting and not rejecting. Every counterparty-attribute join in the
# hierarchy stage is ``how="left"`` and has to stay that way: an inner join
# would drop the exposure, and an exposure that has left the portfolio is worse
# than one priced off a fallback — its capital is simply gone and no total says
# so. So the row survives, takes the fallback treatment its declaration names,
# and this gate is what makes the substitution visible. Nothing here changes a
# number; it changes what the run says about the number.
#
# Why the input gate and not the join. The information is richer here. At the
# join the miss is a null obligor attribute, indistinguishable from an obligor
# row that exists and simply has no rating — and the reference that was
# supplied, which is what an operator needs to repair the feed, has already
# been consumed. The gate also runs on BOTH pipeline entries (the file loader
# and ``run_with_data``), where a detector inside a stage would additionally
# have to survive every future re-ordering of the fold.

#: Kind labels for the two referential findings, carried through the single
#: collect below rather than evaluated as two separate queries.
_KIND_ORPHAN = "orphan"
_KIND_ABSENT = "absent"
#: A polymorphic pointer at a minted row the input cannot settle (a facility's
#: undrawn row whose headroom turns on the run's FX rates, say) — a WARNING.
_KIND_UNCONFIRMED = "unconfirmed"
#: The column a polymorphic plan carries the reasons in when a side table lists
#: the row but an earlier engine step still reads its own pair (``_unsuperseded``).
_STILL_READ = "_still_read"
#: True on a row whose finding — whether there is one, its wording or its
#: severity — turns on the run's configuration: a row a switchable side table
#: lists (``SupersedingTable.switch``), or a pointer at a facility's undrawn row
#: whose headroom turns on ``apply_fx_conversion`` or on the reporting scope (a
#: drawing or sub-facility the scope stage could drop while it keeps the
#: facility, ``_scope_sensitive``). The configless loader call
#: reports none of them; the pipeline call reports them in groups of their own,
#: so the rows both calls report are sampled, counted and worded identically and
#: the pipeline's de-duplication against the loader's errors is exact.
_CONFIG_BOUND = "_config_bound"
#: How many levels the hierarchy stage's root lookup walks from a sub-facility
#: (``engine/hierarchy/graph.py::build_facility_root_lookup``'s ``max_depth``):
#: a deeper sub-facility's root is the ancestor at that depth.
_FACILITY_ROOT_DEPTH = 10
#: The suffix grammar of the facility undrawn rows beyond the base
#: ``<facility>_UNDRAWN`` (``engine/hierarchy/facility_undrawn.py::
#: _undrawn_select_expressions``): a Facility Share candidate is
#: ``<facility>_UNDRAWN@<member>``, a Multiple Option Facility's rows are
#: ``<root>_UNDRAWN_<sub>`` and ``<root>_UNDRAWN_RESIDUAL``.
_SHARE_MEMBER_SEPARATOR = "@"
_MOF_RESIDUAL_SUFFIX = "_RESIDUAL"
#: Relative tolerance on a Multiple Option Facility's waterfall sums. The
#: engine spreads an umbrella's headroom over its sub-lines with a running sum
#: (``facility_undrawn.py::_expand_mof_facility_undrawn``), so where the
#: umbrella's headroom lies at or below its sub-lines' together, what the
#: residual row keeps is floating-point dust the engine may or may not mint.
#: Within this band of the boundary the gate does not decide. Not a regulatory
#: value: a numerical margin, far below any currency unit at these magnitudes.
_WATERFALL_TOLERANCE = 1e-9
#: And for the two key findings of ``validate_duplicate_keys`` (DQ004 / DQ019).
_KIND_DUPLICATE = "duplicate"
_KIND_COLLISION = "collision"


@dataclass(frozen=True, slots=True)
class _RunScope:
    """The lending rows a scoped run keeps, as ``engine/scope/resolver.py::_filter_bundle`` keeps them.

    The scope stage runs before the hierarchy stage nets any facility headroom,
    so a run with a ``reporting_entity`` nets each facility over the drawings it
    keeps. Built by :func:`_run_scope` from the same membership helpers the
    scope stage uses (``contracts/reporting_scope.py``).

    Attributes:
        books: The booking books mapped to a member entity; a row whose
            ``book_code`` is not one of them is dropped.
        members: The member entities.
        drop_intragroup: True on every basis but individual: a row tagged
            intragroup (``intragroup_entity_reference``) to a member is dropped.
    """

    books: tuple[str, ...]
    members: tuple[str, ...]
    drop_intragroup: bool

    def keeps(self, book: pl.Expr, tag: pl.Expr) -> pl.Expr:
        """True on a lending row the scope stage keeps (never null)."""
        keep = pl.lit(value=False) if not self.books else book.is_in(list(self.books))
        if self.drop_intragroup:
            keep = keep & (tag.is_null() | ~tag.is_in(list(self.members)))
        return keep.fill_null(value=False)


def _run_scope(bundle: RawDataBundle, config: CalculationConfig | None) -> _RunScope | None:
    """The run's reporting scope, or None for an unscoped run (or no configuration).

    Exactly ``engine/scope/resolver.py::resolve_scope``'s selection: an invalid
    registry or an entity it does not hold selects nothing (SCP004 / SCP006);
    otherwise the membership is the entity's subtree, or the entity alone on an
    individual basis, and the books are those the book mapping assigns to a
    member. The two frames are tiny (one row per legal entity / booking book)
    and are collected here, as the scope stage collects them; no exposure frame
    is.
    """
    if config is None or config.reporting_entity is None:
        return None
    registry = _small_frame(
        bundle.reporting_entities, ("entity_reference", "parent_entity_reference")
    )
    mapping = _small_frame(bundle.book_entity_mappings, ("book_code", "reporting_entity_reference"))
    entity_set, children, fault = analyse_registry(registry)
    requested = config.reporting_entity
    if fault is not None or requested not in entity_set:
        return _RunScope(books=(), members=(), drop_intragroup=False)
    members = membership(requested, config.reporting_basis, children)
    valid_map, _all_books, _unknown = analyse_mapping(mapping, entity_set)
    return _RunScope(
        books=tuple(sorted(book for book, entity in valid_map.items() if entity in members)),
        members=tuple(sorted(members)),
        drop_intragroup=config.reporting_basis is not ReportingBasis.INDIVIDUAL,
    )


def _small_frame(frame: pl.LazyFrame | None, columns: tuple[str, ...]) -> pl.DataFrame:
    """``columns`` of a tiny registry frame as String, collected; empty when absent."""
    if frame is None:
        return pl.DataFrame(schema=dict.fromkeys(columns, pl.String))
    present = set(frame.collect_schema().names())
    return frame.select(
        _column_or_null(frozenset(present), column).alias(column) for column in columns
    ).collect()


@dataclass(slots=True)
class _UndrawnBasis:
    """What the facility-undrawn mirror reads beyond the frames, for one validator call.

    The run's configuration (FX conversion), its reporting scope
    (:func:`_run_scope`) and the facility forest. The forest is collected on
    first use (:meth:`facility_forest`) when the caller did not supply one — a
    bundle no pointer at an undrawn row reads pays nothing for it. Not frozen
    for that one memo; it lives for a single validator call.
    """

    config: CalculationConfig | None
    scope: _RunScope | None
    forest: _FacilityForest | None

    def facility_forest(
        self,
        frames: Mapping[str, pl.LazyFrame | None],
        names: Mapping[str, frozenset[str]],
    ) -> _FacilityForest:
        """The supplied forest, or the bundle's, collected once."""
        if self.forest is None:
            self.forest = _facility_forest_of(frames, names)
        return self.forest


def validate_referential_integrity(
    bundle: RawDataBundle,
    sample_cap: int = 5,
    *,
    columns: Mapping[str, frozenset[str]] | None = None,
    config: CalculationConfig | None = None,
    forest: _FacilityForest | None = None,
) -> list[CalculationError]:
    """Flag input rows whose DECLARED foreign key is broken or never supplied.

    The generic reader of ``data/schemas.py``'s ``TABLE_FOREIGN_KEYS``. For
    every declared link whose child column and parent key are both present, an
    anti-join finds the values that resolve to nothing (``DQ005``) and a null
    filter finds the rows that assert no link at all (``DQ001``). Both are
    expressed lazily and unioned, so the whole registry costs ONE ``.collect()``
    however many links are declared. Two small reads come before it where
    needed: the facility-to-facility edges a facility's undrawn rows are
    resolved on (``forest``, which :func:`validate_bundle_values` collects in
    its batch and passes in), and, on a run with a reporting scope, the
    registry and book mapping (:func:`_run_scope`).

    A :class:`~rwa_calc.data.column_spec.PolymorphicForeignKey` (the
    ``beneficiary_type`` / ``beneficiary_reference`` pairs) resolves each row
    against the universe of the level its type names, built by
    :func:`_reference_universe` and read the way that table's engine consumer
    reads it (:func:`_polymorphic_plans`); its findings ride the same collect.
    Rows a side table resolves in place of their own pointer
    (``PolymorphicForeignKey.superseded_by``: a collateral item listed in
    ``collateral_links``) are left out while the engine uses that table
    (:func:`_unsuperseded`) — their links are CRM010's to check — except where
    an engine step that runs before the links are expanded still reads the
    row's own pair (``SupersedingTable.still_read_by``: the third-party-deposit
    split; a linked item's property and its issuer are read through its links,
    P1.450 and P1.501). Those rows are checked, and the finding names that step.
    One polymorphic finding is a WARNING, because the input cannot settle the
    loss: a pointer at a facility's undrawn row — plain, a Facility Share
    candidate or a Multiple Option Facility's sub-line or residual — the input
    cannot confirm will be minted (:func:`_facility_undrawn_rows`).

    The gate runs twice on the file path: configless in the loader, then with
    the run's configuration at the pipeline entry, which keeps only the errors
    not already on the bundle. So a finding that turns on the configuration
    (:data:`_CONFIG_BOUND`) is raised by the configured call only, exactly as
    DQ020 is: whether a row a switchable side table lists is superseded,
    whether a foreign drawing is netted at FX rates, and which drawings a
    facility nets when the run has a reporting scope. ``config`` None leaves
    those rows out; with a configuration they are sampled and summarised in
    groups of their own, so every other group is identical in both calls.

    The two findings are deliberately not merged. They reach the same engine
    fallback, but they are repaired in different files — an orphan needs the
    PARENT feed extended or corrected, an absent reference needs this row's
    column populated — and downstream they are indistinguishable, so the
    distinction has to be drawn here or not at all. See
    :func:`~rwa_calc.contracts.errors.absent_reference_error`.

    Follows the sampling contract of :func:`_collect_domain_violations` exactly:
    up to ``sample_cap`` row-named errors per (table, column, kind), then one
    summary carrying the truthful omitted count. A broken parent feed makes
    EVERY child row an orphan, and one error per row would bury the finding it
    is reporting.

    A link whose parent frame is absent from the bundle is skipped rather than
    reported as wholly orphaned: "no counterparties table was supplied" is a
    statement about the load, which the loader already makes, and re-reporting
    it once per exposure row would be the loudest possible way to say it.

    Args:
        bundle: RawDataBundle to validate.
        sample_cap: Maximum row-named errors per (table, column, kind), and per
            whether the finding is :data:`_CONFIG_BOUND`.
        columns: Pre-resolved column names per table (:func:`_table_column_names`),
            supplied by :func:`validate_bundle_values` so the shared frames are
            walked once for the whole input gate. Omitted, they are resolved
            here exactly as before.
        config: The run's configuration, read only for the switch of a
            superseding side table (``enable_collateral_link_splitting``), for
            whether drawings are netted at FX rates (``apply_fx_conversion``)
            and for the reporting scope (``reporting_entity`` /
            ``reporting_basis``, :func:`_run_scope`). None (the configless
            loader call) reports no finding that turns on any of them.
        forest: The facility forest, already collected in the input gate's
            batch by :func:`validate_bundle_values`. Omitted, it is collected
            here if a pointer needs it (:func:`_facility_forest_of`).

    Returns:
        List of CalculationError objects (empty when every link resolves).
    """
    from rwa_calc.data.schemas import TABLE_FOREIGN_KEYS, TABLE_KEY_COLUMNS

    frames = bundle_frames(bundle)
    names = _table_column_names(frames) if columns is None else columns
    plans: list[pl.LazyFrame] = []
    declarations: dict[tuple[str, str], Reference] = {}
    collided = _colliding_references(frames, names)
    undrawn: dict[ReferenceTarget, pl.LazyFrame] = {}
    scope = _run_scope(bundle, config)
    known = _UndrawnBasis(config=config, scope=scope, forest=forest)

    for table, foreign_keys in TABLE_FOREIGN_KEYS.items():
        child = frames.get(table)
        if child is None:
            continue
        child_columns = names[table]
        key_column = TABLE_KEY_COLUMNS.get(table)
        if key_column not in child_columns:
            key_column = None
        for foreign_key in foreign_keys:
            if isinstance(foreign_key, PolymorphicForeignKey):
                if not {foreign_key.column, foreign_key.discriminator} <= child_columns:
                    continue
                declarations[table, foreign_key.column] = foreign_key
                declarations[table, foreign_key.discriminator] = foreign_key
                rows = _unsuperseded(
                    child, child_columns, foreign_key.superseded_by, frames, names, config
                )
                plans.extend(
                    _polymorphic_plans(
                        rows,
                        key_column,
                        table,
                        foreign_key,
                        frames,
                        names,
                        collided,
                        known,
                        undrawn,
                    )
                )
                continue
            parent = _checkable_parent(frames, names, child_columns, foreign_key)
            if parent is None:
                continue
            declarations[table, foreign_key.column] = foreign_key
            plans.extend(_referential_plans(child, key_column, parent, table, foreign_key))

    if not plans:
        return []

    # Diagonal: a polymorphic plan also carries the type as declared and as read.
    found = pl.concat(plans, how="diagonal").collect()
    if found.height == 0:
        return []

    # A single-parent plan carries no ``_CONFIG_BOUND``: it is never bound.
    if _CONFIG_BOUND not in found.columns:
        found = found.with_columns(pl.lit(value=False).alias(_CONFIG_BOUND))
    groups = (
        found.with_columns(pl.col(_CONFIG_BOUND).fill_null(value=False))
        .sort(["_table", "_column", "_kind", _CONFIG_BOUND, "_reference"])
        .partition_by(
            ["_table", "_column", "_kind", _CONFIG_BOUND], as_dict=True, maintain_order=True
        )
    )
    errors: list[CalculationError] = []
    for (table, column, kind, _bound), rows in groups.items():
        declaration = declarations[table, column]
        if isinstance(declaration, PolymorphicForeignKey):
            errors.extend(
                _polymorphic_errors(
                    declaration=declaration,
                    table=table,
                    column=column,
                    kind=kind,
                    rows=rows,
                    sample_cap=sample_cap,
                )
            )
            continue
        errors.extend(
            _referential_errors(
                declaration=declaration,
                table=table,
                kind=kind,
                rows=rows,
                sample_cap=sample_cap,
            )
        )
    return errors


def validate_duplicate_keys(
    bundle: RawDataBundle,
    *,
    columns: Mapping[str, frozenset[str]] | None = None,
) -> list[CalculationError]:
    """Flag natural keys naming more than one row (``DQ004``) or namespace (``DQ019``).

    Reads ``data/schemas.py``'s ``TABLE_UNIQUE_KEYS`` — the tables where a
    repeated key is silent data loss or silent double-counting rather than a
    visible fan-out (a repeated ``collateral_reference`` credits one item once
    per row, PS1/26 Art. 193(7)(b), except where the link allocator limits
    the value or the CRM gate disregards a duplicate third-party deposit;
    this finding names the collateral, not an exposure) — and its
    ``EXPOSURE_REFERENCE_NAMESPACES``: uniqueness WITHIN a table is not enough,
    because every input that becomes an exposure row shares one
    ``exposure_reference`` space, and a loan and a contingent (or a user row
    and an engine-minted ``ccr__`` / ``ft__`` / ``dfc__`` / ``<facility>_UNDRAWN``
    row, or an equity exposure) sharing a reference merged in every join keyed
    on it (review finding RC-10). One ``.collect()`` for both registries.

    **Uncapped, one error per duplicated key**, breaking with the ``sample_cap``
    contract the rest of this module follows. The reason is that the two other
    gates sample a property of a COLUMN — "this column held 900 out-of-domain
    values" locates the repair whichever 5 rows are named — whereas a duplicate
    key is a property of a ROW, and a sampled duplicate leaves every un-sampled
    row exactly as unaccounted-for as it was before this gate existed. The
    population is bounded by the number of DISTINCT duplicated keys, which is
    zero on well-formed input and equals the corruption on broken input, so the
    cost scales with the fault rather than with the portfolio.

    Args:
        bundle: RawDataBundle to validate.
        columns: Pre-resolved column names per table (:func:`_table_column_names`),
            supplied by :func:`validate_bundle_values` so the shared frames are
            walked once for the whole input gate. Omitted, they are resolved
            here exactly as before.

    Returns:
        List of CalculationError objects (empty when every key is unique).
    """
    from rwa_calc.data.schemas import (
        OBLIGOR_KEYED_TABLES,
        TABLE_UNIQUE_KEYS,
        TABLES_COUNTED_PER_ROW,
    )

    frames = bundle_frames(bundle)
    names = _table_column_names(frames) if columns is None else columns
    plans: list[pl.LazyFrame] = []
    for table, key_columns in TABLE_UNIQUE_KEYS.items():
        lf = frames.get(table)
        if lf is None or not names[table].issuperset(key_columns):
            continue
        key = pl.concat_str([pl.col(name).cast(pl.String) for name in key_columns], separator=" / ")
        plans.append(
            lf.select(key.alias("_value"))
            .drop_nulls()
            .group_by("_value")
            .len("_count")
            .filter(pl.col("_count") > 1)
            .with_columns(
                pl.lit(table).alias("_table"),
                pl.lit(" / ".join(key_columns)).alias("_column"),
                pl.lit(_KIND_DUPLICATE).alias("_kind"),
            )
        )
    collisions = _namespace_collision_plan(frames, names)
    if collisions is not None:
        plans.append(collisions)

    if not plans:
        return []

    # Ordered in the plan and split in Python: an eager DataFrame filter / sort
    # runs a lazy collect of its own, a materialisation per kind for nothing.
    found = pl.concat(plans, how="vertical").sort(["_kind", "_table", "_value"]).collect()
    errors: list[CalculationError] = []
    collisions: list[CalculationError] = []
    for row in found.iter_rows(named=True):
        if row["_kind"] == _KIND_COLLISION:
            collisions.append(_namespace_collision_error(row["_value"], row["_table"].split(", ")))
            continue
        if row["_table"] == "collateral":
            # The key names an item of collateral, not an exposure or obligor.
            errors.append(
                duplicate_collateral_reference_error(value=row["_value"], count=int(row["_count"]))
            )
            continue
        duplicate_key_error = (
            repeated_input_row_error
            if row["_table"] in TABLES_COUNTED_PER_ROW
            else duplicate_input_key_error
        )
        errors.append(
            duplicate_key_error(
                table=row["_table"],
                column=row["_column"],
                value=row["_value"],
                count=int(row["_count"]),
                names_a_counterparty=row["_table"] in OBLIGOR_KEYED_TABLES,
            )
        )
    return errors + collisions


def _namespace_collision_plan(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
) -> pl.LazyFrame | None:
    """Every exposure_reference two namespaces claim, shaped as a duplicate-key row.

    Each namespace of ``EXPOSURE_REFERENCE_NAMESPACES`` contributes its keys
    (with the prefix the engine puts on a minted one), and a facility claims
    every user reference shaped ``<facility>_UNDRAWN[_<x>|@<x>]`` — the
    references its undrawn rows are minted under. ``_table`` carries the sorted
    claimants, ``_count`` how many, ``_kind`` the collision marker, so the plan
    unions into the duplicate-key concat and costs no collect of its own.
    """
    from rwa_calc.data.schemas import (
        EXPOSURE_REFERENCE_NAMESPACES,
        FACILITY_UNDRAWN_REFERENCE_INFIX,
    )

    claims: list[pl.LazyFrame] = []
    user_references: list[pl.LazyFrame] = []
    for namespace, (key_column, prefix) in EXPOSURE_REFERENCE_NAMESPACES.items():
        lf = frames.get(namespace)
        if lf is None or key_column not in names.get(namespace, frozenset()):
            continue
        reference = pl.col(key_column).cast(pl.String)
        if prefix:
            reference = pl.lit(prefix) + reference
        claim = lf.select(reference.alias("_value"), pl.lit(namespace).alias("_namespace"))
        claims.append(claim)
        if not prefix:
            user_references.append(claim.select("_value"))

    facilities = frames.get("facilities")
    if facilities is not None and user_references and "facility_reference" in names["facilities"]:
        minted = re.escape(FACILITY_UNDRAWN_REFERENCE_INFIX)
        stems = facilities.select(
            pl.col("facility_reference").cast(pl.String).alias("_stem")
        ).unique()
        claims.append(
            pl.concat(user_references, how="vertical")
            .with_columns(
                pl.col("_value").str.extract(rf"^(.*){minted}(?:[_@].*)?$", 1).alias("_stem")
            )
            .join(stems, on="_stem", how="semi")
            .select(pl.col("_value"), pl.lit("facilities").alias("_namespace"))
        )

    if not claims:
        return None
    return (
        pl.concat(claims, how="vertical")
        .drop_nulls("_value")
        .unique()
        .group_by("_value")
        .agg(
            pl.col("_namespace").sort().str.join(", ").alias("_table"),
            pl.len().cast(pl.UInt32).alias("_count"),
        )
        .filter(pl.col("_count") > 1)
        .select(
            pl.col("_value"),
            pl.col("_count"),
            pl.col("_table"),
            pl.lit("exposure_reference").alias("_column"),
            pl.lit(_KIND_COLLISION).alias("_kind"),
        )
    )


def _namespace_collision_error(reference: str, namespaces: list[str]) -> CalculationError:
    """The DQ019 for one colliding reference, naming the keys it is re-keyed to.

    Only a loan or contingent row is re-keyed (``engine/hierarchy/namespace.py``);
    an equity exposure or an engine-minted row keeps its reference.
    """
    from rwa_calc.data.schemas import EXPOSURE_REFERENCE_QUALIFIER

    qualified = [
        f"{reference}{EXPOSURE_REFERENCE_QUALIFIER}{exposure_type}"
        for table, exposure_type in (("contingents", "contingent"), ("loans", "loan"))
        if table in namespaces
    ]
    return exposure_reference_collision_error(
        reference=reference, namespaces=namespaces, qualified=qualified
    )


def _checkable_parent(
    frames: dict[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    child_columns: frozenset[str],
    foreign_key: ForeignKey,
) -> pl.LazyFrame | None:
    """The parent frame a declared link can actually be checked against.

    None means "not checkable on this bundle", which is a SKIP rather than a
    finding, for the reason the public docstring gives: an absent parent table
    is a statement about the load that the loader already makes, and turning it
    into one orphan error per child row would be the loudest possible way to
    repeat it. The same holds for the columns — a link whose child or parent
    column was never supplied has nothing to resolve.

    ``names`` is the caller's per-table column map (:func:`_table_column_names`),
    so the parent frame is not re-walked once per declared link that points at
    it — the ``counterparties`` table is a parent five times over.
    """
    parent = frames.get(foreign_key.parent_table)
    if parent is None or foreign_key.column not in child_columns:
        return None
    if foreign_key.parent_column not in names[foreign_key.parent_table]:
        return None
    return parent


def _referential_plans(
    child: pl.LazyFrame,
    key_column: str | None,
    parent: pl.LazyFrame,
    table: str,
    foreign_key: ForeignKey,
) -> list[pl.LazyFrame]:
    """The orphan and absent-reference plans for one declared link.

    Both carry their own ``(_table, _column, _kind)`` labels so the caller can
    union every declared link into a single frame and pay for one collect.
    ``key_column`` may be None for a table with no single-column identity; the
    per-row errors then carry no ``exposure_reference`` rather than the link
    being skipped.
    """
    reference = (
        pl.col(key_column).cast(pl.String)
        if key_column is not None
        else pl.lit(None, dtype=pl.String)
    )
    pairs = child.select(
        reference.alias("_reference"),
        pl.col(foreign_key.column).cast(pl.String).alias("_value"),
    )
    parent_keys = (
        parent.select(pl.col(foreign_key.parent_column).cast(pl.String).alias("_value"))
        .drop_nulls()
        .unique()
    )
    labels = (pl.lit(table).alias("_table"), pl.lit(foreign_key.column).alias("_column"))
    orphans = (
        pairs.filter(pl.col("_value").is_not_null())
        .join(parent_keys, on="_value", how="anti")
        .with_columns(*labels, pl.lit(_KIND_ORPHAN).alias("_kind"))
    )
    absent = pairs.filter(pl.col("_value").is_null()).with_columns(
        *labels, pl.lit(_KIND_ABSENT).alias("_kind")
    )
    return [orphans, absent]


def _referential_errors(
    *,
    declaration: ForeignKey,
    table: str,
    kind: str,
    rows: pl.DataFrame,
    sample_cap: int,
) -> list[CalculationError]:
    """Turn one (table, column, kind) group of offending rows into errors."""
    names_counterparty = declaration.parent_table == "counterparties"
    sampled = rows.head(sample_cap)
    errors: list[CalculationError] = [
        orphan_reference_error(
            table=table,
            column=declaration.column,
            parent_table=declaration.parent_table,
            value=row["_value"],
            reference=row["_reference"],
            counterparty_reference=row["_value"] if names_counterparty else None,
            reason=declaration.reason,
        )
        if kind == _KIND_ORPHAN
        else absent_reference_error(
            table=table,
            column=declaration.column,
            parent_table=declaration.parent_table,
            reference=row["_reference"],
            reason=declaration.reason,
        )
        for row in sampled.iter_rows(named=True)
    ]

    omitted = rows.height - sampled.height
    if omitted:
        detail = (
            f"resolve to no row in '{declaration.parent_table}'"
            if kind == _KIND_ORPHAN
            else f"assert no link to '{declaration.parent_table}'"
        )
        errors.append(
            CalculationError(
                code=ERROR_ORPHAN_REFERENCE if kind == _KIND_ORPHAN else ERROR_MISSING_FIELD,
                message=(
                    f"[{table}] '{declaration.column}': {omitted} additional row(s) "
                    f"that {detail} omitted beyond sample_cap={sample_cap}"
                ),
                severity=ErrorSeverity.ERROR,
                category=ErrorCategory.DATA_QUALITY,
                regulatory_reference=declaration.reason,
                field_name=declaration.column,
                expected_value=f"a {declaration.parent_table} reference",
            )
        )
    return errors


def _colliding_references(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
) -> pl.LazyFrame | None:
    """Every exposure_reference two namespaces claim (DQ019), as a ``_value`` column.

    The references the hierarchy stage re-keys by type
    (``engine/hierarchy/namespace.py``), read off the same plan DQ019 reports
    from so the two cannot disagree. None when no namespace is supplied.
    """
    collisions = _namespace_collision_plan(frames, names)
    return None if collisions is None else _collected_once(collisions.select("_value"))


def _collected_once(plan: pl.LazyFrame) -> pl.LazyFrame:
    """Run a sub-plan that several later plans read, and hand back its rows.

    Polars does not reliably share a sub-plan that each reader derives again, and
    ``.cache()`` still leaves the plan inside every reader: the referential
    integrity plan had grown to 1,028 joins over the same few input tables. The
    rows kept are a few narrow key columns. ``engine.materialise`` holds the
    pipeline's own form of this; ``contracts`` may not import ``engine``.
    """
    return pl.collect_all([plan])[0].lazy()


def _unsuperseded(
    child: pl.LazyFrame,
    child_columns: frozenset[str],
    side: SupersedingTable | None,
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    config: CalculationConfig | None,
) -> pl.LazyFrame:
    """``child`` less the rows a side table resolves in place of their own pointer.

    Mirrors the engine's own test for using the side table
    (``engine/crm/processor.py::_apply_collateral_links`` and
    ``link_allocation.py::allocate_links``): it is supplied, carries every
    required column, the child carries the shared key, and the configuration
    switch (when there is one) is on. Then a child row
    whose key the side table names is dropped — the link allocator rebuilds it
    from the side table — UNLESS a step in ``side.still_read_by`` reads it: the
    third-party-deposit split takes a deposit out by its own pair before the
    links are expanded, so such a row is kept and :data:`_STILL_READ` carries
    that step's reason. The property enrichment and the own-issue gate read a
    linked item through its links (P1.450, P1.501), so they keep no row.
    :data:`_STILL_READ` is null on every row read as a plain pointer — one the
    side table does not name, or every row when the side table is off.

    A switched side table makes every row it names :data:`_CONFIG_BOUND`: with
    the switch off the row is a plain pointer, with it on it is superseded or
    still read, and the reason differs. So ``config`` None (the configless
    loader call) drops every named row, leaving it to the configured call, and
    a configuration marks the rows it keeps as bound.
    """
    plain = child.with_columns(
        pl.lit(None, dtype=pl.String).alias(_STILL_READ),
        pl.lit(value=False).alias(_CONFIG_BOUND),
    )
    if side is None or side.key not in child_columns:
        return plain
    table = frames.get(side.table)
    if table is None or not side.required <= names.get(side.table, frozenset()):
        return plain
    named = (
        table.select(pl.col(side.key).cast(pl.String).alias("_superseded"))
        .unique()
        .with_columns(pl.lit(value=True).alias("_listed"))
    )
    key = pl.col(side.key).cast(pl.String)
    bound = side.switch is not None
    if bound and config is None:
        return plain.join(named, left_on=key, right_on="_superseded", how="anti")
    if bound and not getattr(config, side.switch):
        return (
            plain.join(named, left_on=key, right_on="_superseded", how="left")
            .with_columns(pl.col("_listed").is_not_null().alias(_CONFIG_BOUND))
            .drop("_listed", "_superseded", strict=False)
        )
    readers = [
        (reader, read.fill_null(value=False))
        for reader in side.still_read_by
        if (read := _reader_expr(reader, child_columns)) is not None
    ]
    still_read = pl.lit(None, dtype=pl.String)
    if readers:
        joined = pl.concat_str(
            [pl.when(read).then(pl.lit(reader.reason)) for reader, read in readers],
            separator=" ",
            ignore_nulls=True,
        )
        still_read = pl.when(pl.col("_listed") & (joined != "")).then(joined)
    return (
        child.join(named, left_on=key, right_on="_superseded", how="left")
        .with_columns(
            still_read.alias(_STILL_READ),
            (pl.lit(bound) & pl.col("_listed").is_not_null()).alias(_CONFIG_BOUND),
        )
        .filter(pl.col("_listed").is_null() | pl.col(_STILL_READ).is_not_null())
        .drop("_listed", "_superseded", strict=False)
    )


def _reader_expr(reader: OwnPairReader, columns: frozenset[str]) -> pl.Expr | None:
    """True on the rows ``reader``'s step reads; None when the table lacks a tested column.

    Each :class:`~rwa_calc.data.column_spec.RowTest` is "is not null" or a
    lower-cased membership, as the engine step tests it; a column the table does
    not carry means the step never runs on it (its own presence guard).
    """
    tests: list[pl.Expr] = []
    for test in reader.when:
        if test.column not in columns:
            return None
        column = pl.col(test.column)
        if test.values is None:
            tests.append(column.is_not_null())
            continue
        tests.append(column.cast(pl.String).str.to_lowercase().is_in(sorted(test.values)))
    return pl.all_horizontal(tests)


def _reference_universe(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    declaration: PolymorphicForeignKey,
    collided: pl.LazyFrame | None,
    known: _UndrawnBasis,
    undrawn: dict[ReferenceTarget, pl.LazyFrame] | None = None,
) -> tuple[pl.LazyFrame, frozenset[str]]:
    """The ``(_read_as, _value, _confirmed, _target_bound)`` rows, and the checkable types.

    For every level, every type it holds pairs with every key of every target
    table supplied with its key column — so a direct pointer of any direct type
    resolves against loans and contingents alike, as the engine's join on the
    unified ``exposure_reference`` does, and against the references the engine
    mints for CCR / SFT netting sets (a target's ``prefix``), which that join
    reaches too.

    ``_value`` is the key the CRM stage joins on, which is not always the
    reference as supplied. At a reference in ``collided`` (DQ019) the hierarchy
    stage re-keys an input loan or contingent row to
    ``<reference>#<exposure_type>`` (``ReferenceTarget.exposure_type``), so the
    universe holds that row under the re-keyed key. The caller re-keys each
    pointer the same way, by its own declared type (:func:`_with_engine_key`),
    and joins on the result, so a ``loan``- or ``contingent``-typed pointer there
    reaches the row of its own type and nothing else. A minted target — a
    facility's undrawn row, a netting set — is never re-keyed and keeps the bare
    reference, so at a colliding reference only a pointer the re-key leaves
    alone reaches it: an ``exposure``-typed, untyped or otherwise-typed one,
    which in turn reaches no input row there.

    A ``requires_headroom`` target (a facility's undrawn rows:
    ``<facility>_UNDRAWN``, ``_UNDRAWN@<member>``, ``_UNDRAWN_<sub>``,
    ``_UNDRAWN_RESIDUAL``) holds only the rows :func:`_facility_undrawn_rows`
    finds the engine will mint, plus those that turn on the configuration
    (FX conversion, the reporting scope, ``scope``). ``_confirmed`` is
    True on a row that resolves, False on one the input cannot settle (a
    WARNING), and null on a configuration-bound undrawn row the run will not
    mint (an orphan, reported in a bound group); ``_target_bound`` marks the
    configuration-bound ones (:data:`_CONFIG_BOUND`). One row per
    ``(_read_as, _value)``: a pair any target confirms is confirmed.

    A type is CHECKABLE when at least one of its level's targets was supplied.
    Rows of an uncheckable type are skipped rather than reported, for the
    reason :func:`_checkable_parent` gives: an absent parent table is a
    statement about the load.

    Shared by the DQ005 gate and CRM010 (:func:`validate_collateral_links`);
    ``data/schemas.py`` holds one declaration per table it serves. ``undrawn``
    memoises the undrawn rows per target across the declarations of one
    collect: they are collected when first needed (:func:`_collected_once`), so
    the facility-forest walk runs once however many tables point at undrawn rows.
    """
    undrawn = {} if undrawn is None else undrawn
    parts: list[pl.LazyFrame] = []
    checkable: set[str] = set()
    for level in declaration.levels:
        for target in level.targets:
            parent = frames.get(target.table)
            if parent is None or target.column not in names.get(target.table, frozenset()):
                continue
            checkable |= level.values
            if target.requires_headroom:
                if target not in undrawn:
                    undrawn[target] = _collected_once(
                        _facility_undrawn_rows(
                            frames,
                            names,
                            target,
                            known.config,
                            known.scope,
                            known.facility_forest(frames, names),
                            collided,
                        )
                    )
                keys = undrawn[target]
            else:
                key = pl.col(target.column).cast(pl.String)
                if target.minted:
                    key = pl.lit(target.prefix) + key + pl.lit(target.suffix)
                keys = parent.select(key.alias("_value")).drop_nulls().unique()
                if target.exposure_type is not None:
                    keys = _with_engine_key(
                        keys, "_value", pl.lit(target.exposure_type), collided
                    ).select(pl.col("_key").alias("_value"))
                keys = keys.with_columns(
                    pl.lit(value=True).alias("_confirmed"),
                    pl.lit(value=False).alias("_target_bound"),
                )
            parts.extend(
                keys.with_columns(pl.lit(value).alias("_read_as")) for value in sorted(level.values)
            )
    if not parts:
        empty = pl.LazyFrame(
            schema={
                "_read_as": pl.String,
                "_value": pl.String,
                "_confirmed": pl.Boolean,
                "_target_bound": pl.Boolean,
            }
        )
        return empty, frozenset()
    # ``max`` over a Boolean ranks True > False > null: confirmed by any target
    # wins, then unsettled, and null only where every target says "not minted".
    universe = (
        pl.concat(parts, how="vertical")
        .group_by("_read_as", "_value")
        .agg(pl.col("_confirmed").max(), pl.col("_target_bound").any())
    )
    return universe, frozenset(checkable)


def _facility_undrawn_rows(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    target: ReferenceTarget,
    config: CalculationConfig | None,
    scope: _RunScope | None,
    forest: _FacilityForest,
    collided: pl.LazyFrame | None,
) -> pl.LazyFrame:
    """The facility undrawn rows the engine will mint: ``_value`` / ``_confirmed`` / ``_target_bound``.

    Mirrors ``engine/hierarchy/facility_undrawn.py::calculate_facility_undrawn``
    for every undrawn reference a direct pointer can name. On the facility
    FOREST the hierarchy stage repairs the mappings into
    (:class:`_FacilityForest`), the engine mints:

    - ``<facility>_UNDRAWN`` for a root or standalone facility that is not a
      Facility Share and whose limit exceeds what it uses: its loans' drawn
      amounts (a negative one only under a netting agreement) plus its
      contingents' nominal amounts (floored at 0);
    - ``<facility>_UNDRAWN@<member>`` for each member of a Facility Share — a
      root or standalone facility whose owner and the counterparties of its
      loans and contingents number more than one — on the same headroom test
      (:func:`_standalone_undrawn_candidates`);
    - ``<root>_UNDRAWN_<sub>`` and ``<root>_UNDRAWN_RESIDUAL`` for a Multiple
      Option Facility, a root with sub-facilities, by the waterfall that spreads
      its headroom over its sub-lines (:func:`_mof_undrawn_candidates`).

    A sub-facility mints nothing of its own. ``_confirmed`` is True on a row the
    input shows will be minted and False where the gate does not settle that: a
    drawing also mapped under another root, which the hierarchy stage keeps
    under one root only (review finding RC-01) and which the gate does not net
    under that root alone (:func:`_drawing_ambiguity`); a drawing on a mapping
    pair that carries more than one ``child_type`` among the rows the hierarchy
    stage keeps, which it may read either way (:func:`_facility_mapping_edges`);
    or an umbrella's headroom too close to, or below, its sub-lines' together
    for the gate to say which of them the waterfall reaches
    (:data:`_WATERFALL_TOLERANCE`). A row certainly not minted is absent, so a
    pointer at it is an orphan. ``collided`` is the DQ019 references
    (:func:`_colliding_references`), which the hierarchy stage re-keys by type
    before it reads any mapping.

    Two settings of the run decide some rows, which are therefore
    ``_target_bound`` (:data:`_CONFIG_BOUND`), and :func:`_settled_undrawn_rows`
    settles them:

    - ``apply_fx_conversion``: a drawing or sub-facility in another currency is
      netted at the run's FX rates when it is on, so the row is unsettled, and
      at face value when it is off, when the amounts decide;
    - the reporting scope (``reporting_entity``): the scope stage drops the
      lending rows outside the submission before the hierarchy stage nets any
      headroom (``engine/scope/resolver.py::_filter_bundle``), so a facility
      whose drawings or sub-facilities are booked or tagged differently from
      it is netted over the ones the run keeps (``scope``, :class:`_RunScope`).

    A configuration-bound row the run will not mint is kept with ``_confirmed``
    null, so its orphan is reported in a bound group, and ``config`` None (the
    configless loader call) confirms every bound row, leaving the finding to the
    configured call.

    The mapping edges are collected here (:func:`_collected_once`) because the
    drawings, the ambiguity test and the rooted pairs all read them. The rest is
    lazy: a few joins over the facility, loan and contingent frames, those edges
    and the (already collected) forest.
    """
    empty = pl.LazyFrame(
        schema={"_value": pl.String, "_confirmed": pl.Boolean, "_target_bound": pl.Boolean}
    )
    facilities = frames["facilities"]
    assert facilities is not None  # the caller checked the target table is supplied
    fac_cols = names["facilities"]
    if "limit" not in fac_cols:  # no limit, no headroom: the engine mints no row
        return empty
    facility = _facility_attributes(facilities, fac_cols, target, scope)
    roots = forest.root_frame()
    edges = _collected_once(_facility_mapping_edges(frames, names, collided, forest))
    ambiguity = _drawing_ambiguity(edges, roots)
    direct = _facility_drawings(frames, names, edges).join(
        ambiguity, on=["_type", "_child"], how="left"
    )
    candidates = [
        _standalone_undrawn_candidates(facility, forest.tree_frame(), direct, target, scope)
    ]
    if forest.roots:  # a Multiple Option Facility needs a sub-facility
        rooted = _facility_drawings(frames, names, _rooted_pairs(edges, roots)).join(
            ambiguity, on=["_type", "_child"], how="left"
        )
        candidates.append(_mof_undrawn_candidates(facility, roots, direct, rooted, target, scope))
    return _settled_undrawn_rows(pl.concat(candidates, how="vertical"), config)


def _settled_undrawn_rows(
    candidates: pl.LazyFrame, config: CalculationConfig | None
) -> pl.LazyFrame:
    """Turn candidate undrawn rows into ``_value`` / ``_confirmed`` / ``_target_bound``.

    Each candidate carries ``_minted`` (True / False / null = the input cannot
    settle it), ``_foreign`` (its amounts include one in another currency, so
    ``apply_fx_conversion`` decides how they net) and ``_scoped`` (the reporting
    scope can drop some of them). Either makes the row ``_target_bound``. With no
    configuration a bound row is confirmed — the configured call decides it.
    With FX conversion on, a foreign row is unsettled; off, its face-value
    verdict stands. A row certainly not minted is dropped, unless bound: then it
    is kept with ``_confirmed`` null (a bound orphan).
    """
    foreign = pl.col("_foreign").fill_null(value=False)
    bound = foreign | pl.col("_scoped").fill_null(value=False)
    minted = pl.col("_minted")
    if config is not None and config.apply_fx_conversion:
        minted = pl.when(foreign).then(pl.lit(None, dtype=pl.Boolean)).otherwise(minted)
    confirmed = (
        pl.when(minted)
        .then(pl.lit(value=True))
        .when(minted.is_null())
        .then(pl.lit(value=False))
        .otherwise(pl.lit(None, dtype=pl.Boolean))
    )
    if config is None:
        confirmed = pl.when(bound).then(pl.lit(value=True)).otherwise(confirmed)
    # ``max`` over a Boolean ranks True > False > null.
    return (
        candidates.select("_value", confirmed.alias("_confirmed"), bound.alias("_target_bound"))
        .filter(pl.col("_confirmed").is_not_null() | pl.col("_target_bound"))
        .group_by("_value")
        .agg(pl.col("_confirmed").max(), pl.col("_target_bound").any())
    )


def _standalone_undrawn_candidates(
    facility: pl.LazyFrame,
    tree: pl.LazyFrame,
    direct: pl.LazyFrame,
    target: ReferenceTarget,
    scope: _RunScope | None,
) -> pl.LazyFrame:
    """Candidate rows of each facility outside the forest: its own row, or its share fan-out.

    A facility outside the forest is its own root, so the drawings mapped to it
    are all it nets. Its owner and the counterparties of those drawings are its
    members (``facility_undrawn.py::_derive_facility_share_members``). With one
    member the engine mints ``<facility>_UNDRAWN``; with more it is a Facility
    Share and mints ``<facility>_UNDRAWN@<member>`` per member instead — each
    carrying the whole headroom, so each exists exactly when the plain row
    would. A Facility Share mints no plain row; only a shared drawing (RC-01)
    could leave it one member's, so only then is that unsettled.

    Under a reporting scope a drawing the run drops nets nothing and is no
    member, unless the facility is dropped too: then the facility's rows are out
    of the run, and the full input is read, as for any input row out of scope.
    """
    rows = direct.join(
        facility.select("_facility", "_f_currency", "_f_book", "_f_tag", "_f_kept").unique(
            subset="_facility", keep="first", maintain_order=True
        ),
        on="_facility",
        how="inner",
    ).with_columns(
        _in_view(scope, pl.col("_book"), pl.col("_tag"), pl.col("_f_kept")).alias("_in_view")
    )
    in_view = pl.col("_in_view")
    usage = rows.group_by("_facility").agg(
        pl.col("_amount").filter(in_view).sum().alias("_used"),
        pl.col("_ambiguous").filter(in_view).any().alias("_ambiguous"),
        _differs(pl.col("_currency"), pl.col("_f_currency")).filter(in_view).any().alias("_fx"),
        _scope_sensitive(pl.col("_book"), pl.col("_tag"), pl.col("_f_book"), pl.col("_f_tag"))
        .any()
        .alias("_scoped"),
    )
    member_rows = (
        pl.concat(
            [
                facility.select(
                    "_facility",
                    pl.col("_owner").alias("_member"),
                    pl.lit(value=True).alias("_member_in_view"),
                ),
                rows.select(
                    "_facility",
                    pl.col("_counterparty").alias("_member"),
                    in_view.alias("_member_in_view"),
                ),
            ]
        )
        .drop_nulls("_member")
        .group_by("_facility", "_member")
        .agg(pl.col("_member_in_view").any())
    )
    members = member_rows.group_by("_facility").agg(
        pl.col("_member_in_view").sum().alias("_members")
    )
    base = (
        facility.select("_facility", "_limit")
        .join(tree, on="_facility", how="left")
        .join(usage, on="_facility", how="left")
        .join(members, on="_facility", how="left")
        .filter(~pl.col("_in_tree").fill_null(value=False))
    )
    no_limit = pl.col("_limit").is_null()
    ambiguous = pl.col("_ambiguous").fill_null(value=False)
    unsettled = ambiguous
    is_share = pl.col("_members").fill_null(0) > 1
    headroom = ((pl.col("_limit") - pl.col("_used").fill_null(0.0)) > 0).fill_null(value=False)
    fx = pl.col("_fx").fill_null(value=False)
    scoped = pl.col("_scoped").fill_null(value=False)
    unknown = pl.lit(None, dtype=pl.Boolean)
    plain = base.select(
        (pl.col("_facility") + pl.lit(target.suffix)).alias("_value"),
        pl.when(no_limit | (is_share & ~ambiguous))
        .then(pl.lit(value=False))
        .when(unsettled)
        .then(unknown)
        .otherwise(headroom)
        .alias("_minted"),
        (fx & ~no_limit & ~unsettled & ~is_share).alias("_foreign"),
        scoped.alias("_scoped"),
    )
    member_in_view = pl.col("_member_in_view")
    fan_out = base.join(member_rows, on="_facility", how="inner").select(
        (
            pl.col("_facility")
            + pl.lit(target.suffix + _SHARE_MEMBER_SEPARATOR)
            + pl.col("_member")
        ).alias("_value"),
        pl.when(no_limit)
        .then(pl.lit(value=False))
        .when(unsettled)
        .then(unknown)
        .when(~is_share | ~member_in_view)
        .then(pl.lit(value=False))
        .otherwise(headroom)
        .alias("_minted"),
        (fx & ~no_limit & ~unsettled & is_share & member_in_view).alias("_foreign"),
        scoped.alias("_scoped"),
    )
    return pl.concat([plain, fan_out], how="vertical")


def _mof_undrawn_candidates(
    facility: pl.LazyFrame,
    roots: pl.LazyFrame,
    direct: pl.LazyFrame,
    rooted: pl.LazyFrame,
    target: ReferenceTarget,
    scope: _RunScope | None,
) -> pl.LazyFrame:
    """Candidate rows of each Multiple Option Facility: ``_UNDRAWN_<sub>`` and ``_UNDRAWN_RESIDUAL``.

    Mirrors ``facility_undrawn.py::_expand_mof_facility_undrawn``. A root with
    sub-facilities has headroom ``P`` = its limit less every drawing rolled up
    to it (once per drawing, floored at 0; null with no limit). A sub-line takes
    part when its facility row exists, it has a risk type (an uncommitted one is
    priced as ``LR``), and it is committed or its umbrella is uncommitted or has
    no limit. Its own headroom ``h`` is its limit less the drawings mapped to it
    directly, floored at 0. The waterfall orders the sub-lines by their SA
    conversion factor, a regime value the gate does not read, and gives each
    ``min(h, P - what earlier sub-lines took)``; the residual row carries what is
    left of ``P``. So, with ``H`` the sub-lines' headroom together:

    - a sub-line with no headroom, or an umbrella with none, mints nothing;
    - with no limit on the umbrella every sub-line with headroom is minted in
      full and there is no residual;
    - a sub-line is certainly reached when ``P`` exceeds the other sub-lines'
      headroom together, so it gets something even if ordered last; otherwise
      which sub-lines are reached turns on the order, and it is unsettled;
    - the residual is minted when ``P`` exceeds ``H``, and not when a single
      sub-line takes it all (``min(h, P)`` is then ``P`` exactly); when several
      sub-lines take it, what is left is floating-point dust in general, which
      the gate does not decide.

    A root the lookup reaches by truncation — the ancestor at
    :data:`_FACILITY_ROOT_DEPTH` of a deeper chain — is itself a sub-facility
    and mints nothing.

    Under a reporting scope a sub-facility or drawing the run drops takes no
    part, unless the umbrella is dropped too (the full input is then read).
    """
    unknown = pl.lit(None, dtype=pl.Boolean)
    attrs = facility.unique(subset="_facility", keep="first", maintain_order=True)
    root_attrs = attrs.select(
        pl.col("_facility").alias("_root"),
        pl.col("_limit").alias("_r_limit"),
        pl.col("_f_currency").alias("_r_currency"),
        pl.col("_committed").alias("_r_committed"),
        pl.col("_f_book").alias("_r_book"),
        pl.col("_f_tag").alias("_r_tag"),
        pl.col("_f_kept").alias("_r_kept"),
        pl.lit(value=True).alias("_r_exists"),
    )
    sub_attrs = attrs.select(
        pl.col("_facility").alias("_sub"),
        pl.col("_limit").alias("_s_limit"),
        pl.col("_f_currency").alias("_s_currency"),
        pl.col("_committed").alias("_s_committed"),
        pl.col("_risk_type").alias("_s_risk_type"),
        pl.col("_f_book").alias("_s_book"),
        pl.col("_f_tag").alias("_s_tag"),
        pl.col("_f_kept").alias("_s_kept"),
        pl.lit(value=True).alias("_s_exists"),
    )
    settled = roots
    root_kept = root_attrs.select("_root", "_r_kept")

    # The umbrella's own netting: every drawing rolled up to it, in its currency.
    umbrella = (
        rooted.join(
            root_attrs.select("_root", "_r_currency", "_r_book", "_r_tag", "_r_kept"),
            left_on="_facility",
            right_on="_root",
            how="inner",
        )
        .with_columns(
            _in_view(scope, pl.col("_book"), pl.col("_tag"), pl.col("_r_kept")).alias("_in_view")
        )
        .group_by(pl.col("_facility").alias("_root"))
        .agg(
            pl.col("_amount").filter(pl.col("_in_view")).sum().alias("_used"),
            pl.col("_ambiguous").filter(pl.col("_in_view")).any().alias("_r_ambiguous"),
            _differs(pl.col("_currency"), pl.col("_r_currency"))
            .filter(pl.col("_in_view"))
            .any()
            .alias("_r_draw_fx"),
            _scope_sensitive(pl.col("_book"), pl.col("_tag"), pl.col("_r_book"), pl.col("_r_tag"))
            .any()
            .alias("_r_draw_scoped"),
        )
    )
    # Each sub-line's own netting: the drawings mapped to it directly.
    sub_usage = (
        direct.join(settled, left_on="_facility", right_on="_sub", how="inner")
        .join(root_kept, on="_root", how="left")
        .join(sub_attrs.select("_sub", "_s_currency"), left_on="_facility", right_on="_sub")
        .with_columns(
            _in_view(
                scope, pl.col("_book"), pl.col("_tag"), pl.col("_r_kept").fill_null(value=True)
            ).alias("_in_view")
        )
        .group_by(pl.col("_facility").alias("_sub"))
        .agg(
            pl.col("_amount").filter(pl.col("_in_view")).sum().alias("_s_drawn"),
            _differs(pl.col("_currency"), pl.col("_s_currency"))
            .filter(pl.col("_in_view"))
            .any()
            .alias("_s_draw_fx"),
        )
    )
    no_umbrella_limit = pl.col("_r_limit").is_null()
    sub_in_view = _in_view(
        scope, pl.col("_s_book"), pl.col("_s_tag"), pl.col("_r_kept").fill_null(value=True)
    )
    s_exists = pl.col("_s_exists").fill_null(value=False)
    subs = (
        settled.join(sub_attrs, on="_sub", how="left")
        .join(root_attrs, on="_root", how="left")
        .join(sub_usage, on="_sub", how="left")
        .with_columns(
            (
                s_exists
                & sub_in_view
                & (pl.col("_s_risk_type").is_not_null() | pl.col("_s_committed").eq_missing(False))
                & (
                    pl.col("_s_committed").ne_missing(False)
                    | pl.col("_r_committed").eq_missing(False)
                    | no_umbrella_limit
                )
            ).alias("_eligible"),
            (pl.col("_s_limit") - pl.col("_s_drawn").fill_null(0.0))
            .clip(lower_bound=0.0)
            .alias("_h"),
            (
                s_exists
                & sub_in_view
                & (
                    _differs(pl.col("_s_currency"), pl.col("_r_currency"))
                    | pl.col("_s_draw_fx").fill_null(value=False)
                )
            ).alias("_s_fx"),
            (
                s_exists
                & _scope_sensitive(
                    pl.col("_s_book"), pl.col("_s_tag"), pl.col("_r_book"), pl.col("_r_tag")
                )
            ).alias("_s_scoped"),
        )
        .with_columns(
            (pl.col("_eligible") & (pl.col("_h") > 0).fill_null(value=False)).alias("_positive")
        )
    )
    # A root that is itself a sub-facility (a truncated chain) mints nothing.
    is_sub = settled.select(pl.col("_sub").alias("_root"), pl.lit(value=True).alias("_r_is_sub"))
    umbrellas = (
        settled.select("_root")
        .unique()
        .join(root_attrs, on="_root", how="left")
        .join(umbrella, on="_root", how="left")
        .join(
            subs.group_by("_root").agg(
                pl.col("_h").filter(pl.col("_positive")).sum().alias("_H"),
                pl.col("_positive").sum().alias("_n_positive"),
                pl.col("_s_fx").any().alias("_subs_fx"),
                pl.col("_s_scoped").any().alias("_subs_scoped"),
            ),
            on="_root",
            how="left",
        )
        .join(is_sub, on="_root", how="left")
        .select(
            "_root",
            (
                pl.col("_r_exists").fill_null(value=False)
                & ~pl.col("_r_is_sub").fill_null(value=False)
            ).alias("_r_exists"),
            (pl.col("_r_limit") - pl.col("_used").fill_null(0.0)).clip(lower_bound=0.0).alias("_P"),
            pl.col("_H").fill_null(0.0),
            pl.col("_n_positive").fill_null(0),
            pl.col("_r_ambiguous").fill_null(value=False).alias("_r_unsettled"),
            (
                pl.col("_r_exists").fill_null(value=False)
                & (
                    pl.col("_r_draw_fx").fill_null(value=False)
                    | pl.col("_subs_fx").fill_null(value=False)
                )
            ).alias("_foreign"),
            (
                pl.col("_r_draw_scoped").fill_null(value=False)
                | pl.col("_subs_scoped").fill_null(value=False)
            ).alias("_scoped"),
        )
    )
    umbrella_headroom = pl.col("_P")
    total = pl.col("_H")
    tolerance = _WATERFALL_TOLERANCE * (umbrella_headroom.abs() + total.abs() + 1.0)
    sub_rows = (
        subs.select("_sub", "_root", "_h", "_positive")
        .join(umbrellas, on="_root", how="inner")
        .select(
            (pl.col("_root") + pl.lit(target.suffix + "_") + pl.col("_sub")).alias("_value"),
            pl.when(~pl.col("_r_exists"))
            .then(pl.lit(value=False))
            .when(pl.col("_r_unsettled"))
            .then(unknown)
            .when(~pl.col("_positive"))
            .then(pl.lit(value=False))
            .when(umbrella_headroom.is_null())
            .then(pl.lit(value=True))
            .when(umbrella_headroom <= 0)
            .then(pl.lit(value=False))
            .when(umbrella_headroom - (total - pl.col("_h")) > tolerance)
            .then(pl.lit(value=True))
            .otherwise(unknown)
            .alias("_minted"),
            "_foreign",
            "_scoped",
        )
    )
    residual_rows = umbrellas.select(
        (pl.col("_root") + pl.lit(target.suffix + _MOF_RESIDUAL_SUFFIX)).alias("_value"),
        pl.when(~pl.col("_r_exists"))
        .then(pl.lit(value=False))
        .when(pl.col("_r_unsettled"))
        .then(unknown)
        .when(umbrella_headroom.is_null() | (umbrella_headroom <= 0))
        .then(pl.lit(value=False))
        .when((pl.col("_n_positive") == 0) | (umbrella_headroom - total > tolerance))
        .then(pl.lit(value=True))
        .when((pl.col("_n_positive") == 1) & (umbrella_headroom <= total))
        .then(pl.lit(value=False))
        .otherwise(unknown)
        .alias("_minted"),
        "_foreign",
        "_scoped",
    )
    return pl.concat([sub_rows, residual_rows], how="vertical")


def _facility_attributes(
    facilities: pl.LazyFrame,
    columns: frozenset[str],
    target: ReferenceTarget,
    scope: _RunScope | None,
) -> pl.LazyFrame:
    """The facility columns the undrawn mirror reads, under ``_``-prefixed names.

    ``_f_kept`` is whether the reporting scope keeps the facility (True with no
    scope). A column the frame lacks reads as null, as the loader's seal would
    leave an optional one.
    """
    book = _column_or_null(columns, "book_code")
    tag = _column_or_null(columns, "intragroup_entity_reference")
    kept = pl.lit(value=True) if scope is None else scope.keeps(book, tag)
    return facilities.select(
        pl.col(target.column).cast(pl.String).alias("_facility"),
        pl.col("limit").cast(pl.Float64).alias("_limit"),
        _column_or_null(columns, "currency").alias("_f_currency"),
        _column_or_null(columns, "counterparty_reference").alias("_owner"),
        _column_or_null(columns, "committed", pl.Boolean).alias("_committed"),
        _column_or_null(columns, "risk_type").alias("_risk_type"),
        book.alias("_f_book"),
        tag.alias("_f_tag"),
        kept.alias("_f_kept"),
    ).filter(pl.col("_facility").is_not_null())


def _in_view(scope: _RunScope | None, book: pl.Expr, tag: pl.Expr, anchor_kept: pl.Expr) -> pl.Expr:
    """True on a lending row the run nets: no scope, the scope keeps it, or drops its anchor.

    The anchor is the facility whose rows the row feeds (the standalone facility
    or the MOF umbrella). An anchor the scope drops is out of the run, and its
    rows are read off the full input, as any out-of-scope input row is.
    """
    if scope is None:
        return pl.lit(value=True)
    return scope.keeps(book, tag) | ~anchor_kept


def _scope_sensitive(
    book: pl.Expr, tag: pl.Expr, anchor_book: pl.Expr, anchor_tag: pl.Expr
) -> pl.Expr:
    """True where a reporting scope could drop the row but keep its anchor facility.

    The scope stage keeps a lending row by its ``book_code`` and drops one
    tagged intragroup to a member (``engine/scope/resolver.py::_filter_bundle``),
    so a row booked differently from its anchor, or tagged intragroup to an
    entity its anchor is not, can leave the run while the anchor stays. A row
    that matches its anchor on both shares its fate.
    """
    return book.ne_missing(anchor_book) | (tag.is_not_null() & tag.ne_missing(anchor_tag))


def _differs(currency: pl.Expr, anchor_currency: pl.Expr) -> pl.Expr:
    """True where both currencies are known and differ (``facility_fx``: null nets at 1.0)."""
    return currency.is_not_null() & anchor_currency.is_not_null() & (currency != anchor_currency)


@dataclass(frozen=True, slots=True)
class _FacilityForest:
    """The facility forest the hierarchy stage repairs the mappings into.

    Built from the facility-to-facility mappings exactly as
    ``engine/hierarchy/graph.py`` builds it before any undrawn row is minted
    (``collect_facility_graph`` -> ``_resolve_facility_forest``, then
    ``build_facility_root_lookup``): a sub-facility keeps only its
    LOWEST-referenced parent (DQ021); every member of a cycle of the resulting
    one-parent graph loses its own parent edge and becomes a root (DQ022),
    while an edge into a cycle member from outside the cycle is kept; and each
    sub-facility's root is the facility its kept edges lead to, walked at most
    :data:`_FACILITY_ROOT_DEPTH` levels. The engine collects these edges eagerly
    because they are few (one per sub-facility); so does the gate, inside the
    input gate's single ``collect_all`` (:func:`_facility_edge_plan`).

    Attributes:
        in_tree: Every facility that keeps an edge — a sub-facility, or the
            parent of one — and so mints no plain undrawn row.
        roots: Each sub-facility's root.
        kept: Each sub-facility's one kept parent: the forest's edges, which
            ``graph.py::resolve_exposure_mappings`` puts in place of every
            facility-typed mapping row before any consumer reads the mappings
            (:func:`_facility_mapping_edges`).
    """

    in_tree: frozenset[str]
    roots: Mapping[str, str]
    kept: Mapping[str, str]

    @classmethod
    def from_edges(cls, edges: pl.DataFrame) -> _FacilityForest:
        """Repair ``_child`` / ``_parent`` facility edges into the engine's forest."""
        parents: dict[str, list[str]] = {}
        for child, parent in sorted(
            zip(edges["_child"].to_list(), edges["_parent"].to_list(), strict=True)
        ):
            parents.setdefault(child, []).append(parent)
        parent_of = {child: listed[0] for child, listed in parents.items()}
        on_cycle = _facility_cycle_members(parent_of)
        kept = {child: parent for child, parent in parent_of.items() if child not in on_cycle}
        roots: dict[str, str] = {}
        for sub in kept:
            current, depth, visited = sub, 0, {sub}
            while current in kept and depth < _FACILITY_ROOT_DEPTH:
                parent = kept[current]
                if parent in visited:
                    break
                visited.add(parent)
                current = parent
                depth += 1
            roots[sub] = current
        return cls(in_tree=frozenset(kept) | frozenset(kept.values()), roots=roots, kept=kept)

    def tree_frame(self) -> pl.LazyFrame:
        """``_facility`` / ``_in_tree`` (True) for every facility in the tree."""
        return pl.LazyFrame(
            {"_facility": sorted(self.in_tree)}, schema={"_facility": pl.String}
        ).with_columns(pl.lit(value=True).alias("_in_tree"))

    def root_frame(self) -> pl.LazyFrame:
        """``_sub`` / ``_root`` for every sub-facility."""
        subs = sorted(self.roots)
        return pl.LazyFrame(
            {"_sub": subs, "_root": [self.roots[sub] for sub in subs]},
            schema={"_sub": pl.String, "_root": pl.String},
        )

    def edge_frame(self) -> pl.LazyFrame:
        """``_parent`` / ``_child`` for every kept facility edge."""
        subs = sorted(self.kept)
        return pl.LazyFrame(
            {"_parent": [self.kept[sub] for sub in subs], "_child": subs},
            schema={"_parent": pl.String, "_child": pl.String},
        )


_NO_FACILITY_FOREST = _FacilityForest(in_tree=frozenset(), roots={}, kept={})


def _facility_edge_plan(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
) -> pl.LazyFrame | None:
    """The facility-to-facility mapping edges, as ``_child`` / ``_parent``; None without mappings.

    Read as ``engine/hierarchy/graph.py::collect_facility_graph`` reads them:
    ``child_type`` lower-cased equal to ``facility``, both references non-null,
    each pair once.
    """
    mappings = frames.get("facility_mappings")
    columns = names.get("facility_mappings", frozenset())
    if mappings is None or not {"parent_facility_reference", "child_reference"} <= columns:
        return None
    is_facility = _column_or_null(columns, "child_type").fill_null("").str.to_lowercase()
    return (
        mappings.filter(is_facility == "facility")
        .select(
            pl.col("child_reference").cast(pl.String).alias("_child"),
            pl.col("parent_facility_reference").cast(pl.String).alias("_parent"),
        )
        .drop_nulls()
        .unique()
    )


def _facility_forest_of(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
) -> _FacilityForest:
    """The forest of a bundle whose edges the input gate's batch did not collect.

    A validator called on its own (not through :func:`validate_bundle_values`)
    pays one small collect for it here.
    """
    plan = _facility_edge_plan(frames, names)
    return _NO_FACILITY_FOREST if plan is None else _FacilityForest.from_edges(plan.collect())


def _facility_forest_reader(
    sink: list[_FacilityForest],
) -> Callable[[pl.DataFrame], list[CalculationError]]:
    """A :class:`_TableCheck` reader that keeps the collected forest and reports nothing."""

    def decode(edges: pl.DataFrame) -> list[CalculationError]:
        sink.append(_FacilityForest.from_edges(edges))
        return []

    return decode


def _facility_cycle_members(parent_of: Mapping[str, str]) -> set[str]:
    """Every facility on a cycle of a one-parent graph (``graph.py::_find_cycles``).

    A walk from each facility, in sorted order, follows parents until it
    reaches a root, a facility an earlier walk finished, or one already on THIS
    walk — the last is a cycle, made of the walk from that facility on. A
    self-loop is a cycle of one.
    """
    finished: set[str] = set()
    members: set[str] = set()
    for start in sorted(parent_of):
        path: list[str] = []
        on_path: set[str] = set()
        node = start
        while node in parent_of and node not in finished and node not in on_path:
            path.append(node)
            on_path.add(node)
            node = parent_of[node]
        if node in on_path:
            members.update(path[path.index(node) :])
        finished.update(path)
    return members


def _rooted_pairs(edges: pl.LazyFrame, roots: pl.LazyFrame) -> pl.LazyFrame:
    """Each loan / contingent mapping rolled up to its root: ``_parent`` / ``_child`` / ``_type``.

    ``facility_undrawn.py::facility_utilisation_rows(to_root=True)``: a drawing
    reduces its ROOT's headroom, once however many of that root's facilities it
    is mapped under (SF-03). ``roots`` is :meth:`_FacilityForest.root_frame`.
    """
    return (
        edges.filter(pl.col("_type").is_in(["loan", "contingent"]))
        .join(roots.rename({"_sub": "_parent"}), on="_parent", how="left")
        .select(pl.coalesce("_root", "_parent").alias("_parent"), "_child", "_type")
        .unique(subset=["_type", "_child", "_parent"], keep="first", maintain_order=True)
    )


def _drawing_ambiguity(edges: pl.LazyFrame, roots: pl.LazyFrame) -> pl.LazyFrame:
    """``_type`` / ``_child`` / ``_ambiguous`` for every mapped loan and contingent.

    ``engine/hierarchy/graph.py::resolve_exposure_mappings`` keeps a drawing
    mapped under facilities of more than one ROOT under one of them only
    (review finding RC-01): the root of its lowest-referenced parent. The
    engine's choice is fixed by the input, but the gate does not net the drawing
    under that root alone — it treats such a drawing as ambiguous, so a pointer
    at a row either root mints is a WARNING rather than an ERROR or a pass (a
    conservative reading, not a mirror; :func:`_resolved_mapping_pairs` does
    mirror the choice, for counting a pair's types only). A drawing mapped under
    several facilities of one root reduces each of them as mapped (an
    overlapping sub-limit) and is not ambiguous.
    """
    return (
        edges.filter(pl.col("_type").is_in(["loan", "contingent"]))
        .join(roots.rename({"_sub": "_parent"}), on="_parent", how="left")
        .group_by("_type", "_child")
        .agg(
            ((pl.coalesce("_root", "_parent").n_unique() > 1) | pl.col("_unsettled").any()).alias(
                "_ambiguous"
            )
        )
    )


def _facility_mapping_edges(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    collided: pl.LazyFrame | None,
    forest: _FacilityForest,
) -> pl.LazyFrame:
    """``facility_mappings`` as ``_parent`` / ``_child`` / ``_type`` / ``_unsettled``, each once.

    ``_type`` is ``child_type`` lower-cased, a null read as ``""`` (no type).
    The rows are de-duplicated on ``(parent, child, type)`` and every consumer
    reads one type at a time (:func:`_facility_drawings` joins loan-typed rows
    to loans only, contingent-typed rows to contingents only). That is the
    hierarchy stage's reading wherever a ``(child, parent)`` pair carries ONE
    type, and the gate cannot do better where it carries more.

    ``engine/hierarchy/graph.py::filter_mappings_by_child_type`` reads a type's
    mappings as a ``unique`` on ``(child, parent)`` (``keep="any"``) and then a
    filter on the type. Where a pair sits on rows of two types — a typed row and
    a null- or unknown-typed copy, a loan and a contingent row, a loan and a
    sub-facility row — which row survives is not fixed by the input. Polars'
    optimiser may push the filter below the ``unique`` (``keep="any"`` licenses
    it), and then every type is read; or it may not, and then one row is.
    Measured on one book (review round 3): a 100,000 guarantee on a Facility
    Share candidate whose drawing's mapping is listed again with a null type
    reads the typed row (the share is minted, RWA 2,175,000), while the same
    mappings under a cash link read the null copy (no share, no member row,
    2,500,000); unoptimised, both read the null copy. So such a pair is
    ``_unsettled``, and :func:`_drawing_ambiguity` makes every drawing on it
    ambiguous: a pointer at a row its facility mints is a WARNING, never an
    ERROR nor a pass.

    The types are counted on the rows that ``unique`` actually sees, which are
    not the raw mappings (:func:`_resolved_mapping_pairs`):

    - The pair is the one the hierarchy stage sees after the DQ019 re-key
      (``engine/hierarchy/namespace.py::qualify_colliding_references``): at a
      reference two exposure namespaces claim (``collided``), a loan- or
      contingent-typed row — its type stripped and lower-cased, as the re-key
      reads it (:func:`_with_engine_key`) — becomes ``<reference>#<type>``, and
      the loan or contingent row the same key. A loan and a contingent sharing
      such a reference under one facility are therefore two settled pairs, and
      both net against it; a null- or unknown-typed row there stays on the bare
      reference, which names no row.
    - ``graph.py::resolve_exposure_mappings`` has already replaced every
      facility-typed row by the repaired forest's edges (``forest``), so a
      facility row the forest drops — a sub-facility's second parent (DQ021),
      a cycle member's own edge (DQ022) — is not there to make a pair
      unsettled.
    - It has also kept each loan or contingent mapped under more than one root
      under ONE root only (RC-01: the root of its lowest-referenced parent), so
      its rows under any other root are not there either.

    ``_child`` keeps the bare reference: matching each type to its own table, as
    :func:`_facility_drawings` does, pairs exactly the rows the re-key pairs.
    The rows returned are the mappings as supplied (with their flag), not the
    resolved ones, because :func:`_drawing_ambiguity` reads a drawing's every
    root.

    A row with a null reference on either side is dropped: it reaches no drawing
    and no facility, and ``resolve_exposure_mappings`` leaves it out of its
    choice of a drawing's root (RC-01). Empty when no usable mapping frame was
    supplied.
    """
    mappings = frames.get("facility_mappings")
    columns = names.get("facility_mappings", frozenset())
    if mappings is None or not {"parent_facility_reference", "child_reference"} <= columns:
        return pl.LazyFrame(
            schema={
                "_parent": pl.String,
                "_child": pl.String,
                "_type": pl.String,
                "_unsettled": pl.Boolean,
            }
        )
    declared = _column_or_null(columns, "child_type")
    rows = _with_engine_key(
        mappings.select(
            pl.col("parent_facility_reference").cast(pl.String).alias("_parent"),
            pl.col("child_reference").cast(pl.String).alias("_child"),
            declared.fill_null("").str.to_lowercase().alias("_type"),
            declared.alias("_declared"),
        ).drop_nulls(["_parent", "_child"]),
        "_child",
        pl.col("_declared"),
        collided,
    )
    unsettled = (
        _resolved_mapping_pairs(rows, forest)
        .group_by("_parent", "_key")
        .agg((pl.col("_type").n_unique() > 1).alias("_unsettled"))
    )
    return (
        rows.join(unsettled, on=["_parent", "_key"], how="left")
        .select("_parent", "_child", "_type", pl.col("_unsettled").fill_null(value=False))
        .unique(maintain_order=True)
    )


def _resolved_mapping_pairs(rows: pl.LazyFrame, forest: _FacilityForest) -> pl.LazyFrame:
    """The rows ``graph.py::resolve_exposure_mappings`` returns: ``_parent`` / ``_key`` / ``_type``.

    ``rows`` are :func:`_facility_mapping_edges`' keyed rows. Mirrored part by
    part:

    - a facility-typed row is replaced by the forest's kept edges
      (:attr:`_FacilityForest.kept`);
    - a loan- or contingent-typed row survives only under its drawing's
      primary root — the root of its lowest-referenced parent — grouped, as the
      engine groups it, by type and RE-KEYED reference;
    - every other row (a null, ``''`` or unrecognised type) passes unchanged.

    The types are those ``filter_mappings_by_child_type`` compares: lower-cased,
    not stripped, so ``' loan'`` is not a loan row there and passes unchanged.
    """
    from rwa_calc.data.schemas import VALID_CHILD_TYPES

    drawing = pl.col("_type").is_in(sorted(VALID_CHILD_TYPES - {"facility"}))
    others = rows.filter(~drawing & (pl.col("_type") != "facility")).select(
        "_parent", "_key", "_type"
    )
    edges = forest.edge_frame().select(
        "_parent", pl.col("_child").alias("_key"), pl.lit("facility").alias("_type")
    )
    drawings = (
        rows.filter(drawing)
        .join(forest.root_frame().rename({"_sub": "_parent"}), on="_parent", how="left")
        .with_columns(pl.coalesce("_root", "_parent").alias("_root"))
    )
    primary = drawings.group_by("_type", "_key").agg(
        pl.col("_root").sort_by("_parent").first().alias("_primary")
    )
    kept = (
        drawings.join(primary, on=["_type", "_key"], how="inner")
        .filter(pl.col("_root") == pl.col("_primary"))
        .select("_parent", "_key", "_type")
    )
    return pl.concat([others, edges, kept], how="vertical")


def _facility_drawings(
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    pairs: pl.LazyFrame,
) -> pl.LazyFrame:
    """Every loan and contingent ``pairs`` maps to a facility, with the amount it uses of it.

    The amount is the one headroom netting reads
    (``engine/hierarchy/facility_undrawn.py::facility_utilisation_rows``): a
    loan's ``drawn_amount``, a negative one counting only under a
    ``netting_agreement_reference``; a contingent's ``nominal_amount`` floored at
    0. Columns: ``_facility``, ``_type``, ``_child``, ``_amount``, ``_currency``,
    ``_counterparty``, ``_book``, ``_tag`` (the row's ``book_code`` and
    ``intragroup_entity_reference``, which a reporting scope filters it on).
    """
    parts: list[pl.LazyFrame] = []
    for table, child_type, key in (
        ("loans", "loan", "loan_reference"),
        ("contingents", "contingent", "contingent_reference"),
    ):
        frame = frames.get(table)
        columns = names.get(table, frozenset())
        if frame is None or key not in columns:
            continue
        if child_type == "loan":
            drawn = _column_or_null(columns, "drawn_amount", pl.Float64)
            netted = _column_or_null(columns, "netting_agreement_reference").is_not_null()
            amount = pl.when((drawn < 0) & ~netted).then(pl.lit(0.0)).otherwise(drawn)
        else:
            amount = _column_or_null(columns, "nominal_amount", pl.Float64).clip(lower_bound=0.0)
        rows = frame.select(
            pl.col(key).cast(pl.String).alias("_child"),
            amount.alias("_amount"),
            _column_or_null(columns, "currency").alias("_currency"),
            _column_or_null(columns, "counterparty_reference").alias("_counterparty"),
            _column_or_null(columns, "book_code").alias("_book"),
            _column_or_null(columns, "intragroup_entity_reference").alias("_tag"),
        )
        parts.append(
            pairs.filter(pl.col("_type") == child_type)
            .join(rows, on="_child", how="inner")
            .select(
                pl.col("_parent").alias("_facility"),
                "_type",
                "_child",
                "_amount",
                "_currency",
                "_counterparty",
                "_book",
                "_tag",
            )
        )
    if not parts:
        return pl.LazyFrame(
            schema={
                "_facility": pl.String,
                "_type": pl.String,
                "_child": pl.String,
                "_amount": pl.Float64,
                "_currency": pl.String,
                "_counterparty": pl.String,
                "_book": pl.String,
                "_tag": pl.String,
            }
        )
    return pl.concat(parts, how="vertical")


def _column_or_null(
    columns: frozenset[str], name: str, dtype: type[pl.DataType] = pl.String
) -> pl.Expr:
    """``name`` cast to ``dtype``, or a typed null where the frame lacks it."""
    if name in columns:
        return pl.col(name).cast(dtype)
    return pl.lit(None, dtype=dtype)


def _read_as_expr(declaration: PolymorphicForeignKey, declared: pl.Expr) -> pl.Expr:
    """The level a row is resolved at: its type lower-cased, else the fallback.

    Exactly ``engine/kernels/allocation.py::beneficiary_level_expr``'s reading:
    a value the table resolves stands; a null or unrecognised one becomes the
    declaration's ``fallback`` — a direct pointer for collateral, null (the row
    is dropped) for guarantees and provisions. Lower-cased and NOT stripped, as
    the CRM stage reads it, so ``' loan'`` is unrecognised here. The DQ019
    re-key reads the same column stripped, so it is decided apart
    (:func:`_with_engine_key`).
    """
    lowered = declared.str.to_lowercase()
    return (
        pl.when(lowered.is_in(sorted(declaration.values)))
        .then(lowered)
        .otherwise(pl.lit(declaration.fallback, dtype=pl.String))
    )


def _with_engine_key(
    rows: pl.LazyFrame, value: str, declared: pl.Expr, collided: pl.LazyFrame | None
) -> pl.LazyFrame:
    """``rows`` with ``_key``, the reference the engine joins on, ``_rekeyed_as`` and ``_collided``.

    Exactly ``engine/hierarchy/namespace.py``'s re-key of a reference two
    exposure namespaces claim (DQ019, ``collided``). A row whose declared type,
    STRIPPED and lower-cased, is ``loan`` or ``contingent`` (a typed pointer, or
    an input loan or contingent row read with its table's type) becomes
    ``<reference>#<type>``; a row of any other type, or with none, keeps its
    reference. ``_qualify_pointers`` strips the type and the CRM stage does not
    (:func:`_read_as_expr`), so ``' loan'`` is re-keyed to ``X#loan`` and then
    read as an unrecognised type — on collateral, a direct pointer at
    ``X#loan``. ``_collided`` marks a row whose reference collides at all, for a
    finding to say why the bare reference reaches nothing; ``_rekeyed_as`` is
    the type a re-keyed row was re-keyed by, null on every other row.

    Args:
        rows: The rows to key.
        value: The column holding the reference as supplied.
        declared: The type the row declares.
        collided: :func:`_colliding_references`, or None (nothing collides).
    """
    from rwa_calc.data.schemas import EXPOSURE_REFERENCE_QUALIFIER, VALID_CHILD_TYPES

    if collided is None:
        return rows.with_columns(
            pl.col(value).alias("_key"),
            pl.lit(None, dtype=pl.String).alias("_rekeyed_as"),
            pl.lit(value=False).alias("_collided"),
        )
    qualifier = declared.str.strip_chars().str.to_lowercase()
    rekeyed = pl.col("_collided") & qualifier.is_in(
        sorted(VALID_CHILD_TYPES - {"facility"})
    ).fill_null(value=False)
    marked = rows.join(
        collided.select(pl.col("_value").alias(value))
        .unique()
        .with_columns(pl.lit(value=True).alias("_collided")),
        on=value,
        how="left",
    ).with_columns(pl.col("_collided").fill_null(value=False))
    return marked.with_columns(
        pl.when(rekeyed)
        .then(pl.col(value) + pl.lit(EXPOSURE_REFERENCE_QUALIFIER) + qualifier)
        .otherwise(pl.col(value))
        .alias("_key"),
        pl.when(rekeyed).then(qualifier).alias("_rekeyed_as"),
    )


def _polymorphic_plans(
    child: pl.LazyFrame,
    key_column: str | None,
    table: str,
    declaration: PolymorphicForeignKey,
    frames: Mapping[str, pl.LazyFrame | None],
    names: Mapping[str, frozenset[str]],
    collided: pl.LazyFrame | None,
    known: _UndrawnBasis,
    undrawn: dict[ReferenceTarget, pl.LazyFrame],
) -> list[pl.LazyFrame]:
    """The five finding plans of one polymorphic link, labelled for the shared collect.

    - orphan on ``column``: the row's level holds no such reference (DQ005);
    - unconfirmed on ``column``: the reference names only a minted row whose
      existence the input cannot settle (DQ005 WARNING);
    - orphan on ``discriminator``: the type names no level and there is no
      fallback, so the engine drops the row (DQ005);
    - absent on ``column``: no reference (DQ001);
    - absent on ``discriminator``: no type and no fallback (DQ001).

    A row is matched on its level (``_read_as``, the CRM stage's reading of the
    type) and on the key the engine joins it on (``_key``,
    :func:`_with_engine_key`): at a DQ019 reference a ``loan``- or
    ``contingent``-typed pointer is re-keyed by its type, read stripped, before
    any CRM step sees it. The two readings of the one column differ, and each is
    the engine's.

    ``child`` comes from :func:`_unsuperseded`, and each plan keeps its
    :data:`_STILL_READ` column so a row a side table lists is reported with the
    reason of the step that still reads it. :data:`_CONFIG_BOUND` is the row's own (a row a switched side table
    lists) or its target's (an undrawn row whose headroom turns on the FX switch).
    """
    universe, checkable = _reference_universe(frames, names, declaration, collided, known, undrawn)
    reference = (
        pl.col(key_column).cast(pl.String)
        if key_column is not None
        else pl.lit(None, dtype=pl.String)
    )
    declared = pl.col(declaration.discriminator).cast(pl.String)
    rows = child.select(
        reference.alias("_reference"),
        pl.col(declaration.column).cast(pl.String).alias("_value"),
        declared.alias("_type"),
        _read_as_expr(declaration, declared).alias("_read_as"),
        pl.col(_STILL_READ),
        pl.col(_CONFIG_BOUND),
    )
    supplied = rows.filter(pl.col("_value").is_not_null())
    dropped = supplied.filter(pl.col("_read_as").is_null())
    matched = _collected_once(
        _with_engine_key(
            supplied.filter(pl.col("_read_as").is_in(sorted(checkable))),
            "_value",
            pl.col("_type"),
            collided,
        )
        .join(universe.rename({"_value": "_key"}), on=["_read_as", "_key"], how="left")
        .with_columns(
            (pl.col(_CONFIG_BOUND) | pl.col("_target_bound").fill_null(value=False)).alias(
                _CONFIG_BOUND
            )
        )
        .drop("_target_bound")
    )

    def labelled(plan: pl.LazyFrame, column: str, kind: str) -> pl.LazyFrame:
        return plan.with_columns(
            pl.lit(table).alias("_table"),
            pl.lit(column).alias("_column"),
            pl.lit(kind).alias("_kind"),
        )

    return [
        labelled(
            matched.filter(pl.col("_confirmed").is_null()).drop("_confirmed"),
            declaration.column,
            _KIND_ORPHAN,
        ),
        labelled(
            matched.filter(~pl.col("_confirmed")).drop("_confirmed"),
            declaration.column,
            _KIND_UNCONFIRMED,
        ),
        labelled(
            dropped.filter(pl.col("_type").is_not_null()), declaration.discriminator, _KIND_ORPHAN
        ),
        labelled(rows.filter(pl.col("_value").is_null()), declaration.column, _KIND_ABSENT),
        labelled(
            dropped.filter(pl.col("_type").is_null()), declaration.discriminator, _KIND_ABSENT
        ),
    ]


def _polymorphic_errors(
    *,
    declaration: PolymorphicForeignKey,
    table: str,
    column: str,
    kind: str,
    rows: pl.DataFrame,
    sample_cap: int,
) -> list[CalculationError]:
    """Turn one (table, column, kind) group of a polymorphic link into errors.

    Each row's reason is the declaration's, or — for a row a side table lists
    but an earlier step still reads by its own pair — :func:`_still_read_reason`.
    A finding is a WARNING where the loss is not certain: an unconfirmed minted row.
    """
    resolvable = ", ".join(sorted(declaration.values))
    on_type = column == declaration.discriminator
    sampled = rows.head(sample_cap)
    errors: list[CalculationError] = []
    for row in sampled.iter_rows(named=True):
        reason = _still_read_reason(declaration, row.get(_STILL_READ))
        if kind == _KIND_UNCONFIRMED:
            errors.append(
                unconfirmed_undrawn_beneficiary_warning(
                    table=table,
                    column=column,
                    discriminator=declaration.discriminator,
                    declared_type=row["_type"],
                    value=row["_value"],
                    reference=row["_reference"],
                    reason=reason,
                )
            )
            continue
        errors.append(
            _polymorphic_error(
                declaration=declaration,
                table=table,
                column=column,
                kind=kind,
                row=row,
                resolvable=resolvable,
                reason=reason,
            )
        )

    omitted = rows.slice(sampled.height)
    if omitted.height:
        if kind == _KIND_ABSENT:
            detail = "are null"
        elif kind == _KIND_UNCONFIRMED:
            detail = "name a facility undrawn row the input cannot confirm"
        elif on_type:
            detail = "name no level this table resolves"
        else:
            detail = "resolve to no row of their level"
        errors.append(
            CalculationError(
                code=ERROR_MISSING_FIELD if kind == _KIND_ABSENT else ERROR_ORPHAN_REFERENCE,
                message=(
                    f"[{table}] '{column}': {omitted.height} additional row(s) that {detail} "
                    f"omitted beyond sample_cap={sample_cap}"
                ),
                severity=(
                    ErrorSeverity.WARNING if kind == _KIND_UNCONFIRMED else ErrorSeverity.ERROR
                ),
                category=ErrorCategory.DATA_QUALITY,
                regulatory_reference=declaration.reason,
                field_name=column,
                expected_value=f"a {declaration.discriminator} in {resolvable} naming a row",
            )
        )
    return errors


def _polymorphic_error(
    *,
    declaration: PolymorphicForeignKey,
    table: str,
    column: str,
    kind: str,
    row: dict[str, Any],
    resolvable: str,
    reason: str,
) -> CalculationError:
    """The ERROR one sampled orphan or absent row of a polymorphic link raises."""
    if kind == _KIND_ABSENT and column == declaration.discriminator:
        return absent_beneficiary_type_error(
            table=table,
            discriminator=column,
            value=row["_value"],
            resolvable=resolvable,
            reference=row["_reference"],
            reason=reason,
        )
    if kind == _KIND_ABSENT:
        return absent_reference_error(
            table=table,
            column=column,
            parent_table="/".join(declaration.input_tables),
            reference=row["_reference"],
            reason=reason,
        )
    if column == declaration.discriminator:
        return unresolved_beneficiary_type_error(
            table=table,
            discriminator=column,
            declared_type=row["_type"],
            value=row["_value"],
            resolvable=resolvable,
            reference=row["_reference"],
            reason=reason,
        )
    level = declaration.level_of(row["_read_as"])
    names_counterparty = level is not None and any(
        target.table == "counterparties" for target in level.targets
    )
    return orphan_beneficiary_error(
        table=table,
        column=column,
        discriminator=declaration.discriminator,
        declared_type=row["_type"],
        read_as=row["_read_as"],
        value=row["_value"],
        targets=declaration.describe_targets(row["_read_as"]),
        reference=row["_reference"],
        counterparty_reference=row["_value"] if names_counterparty else None,
        reason=reason,
        collided=bool(row.get("_collided")),
        rekeyed_to=row["_key"] if row.get("_rekeyed_as") is not None else None,
        rekeyed_as=row.get("_rekeyed_as"),
    )


def _still_read_reason(declaration: PolymorphicForeignKey, still_read: str | None) -> str:
    """The reason a finding carries: the declaration's, unless a side table lists the row.

    A listed row is reported only because a step that runs before the side table
    is expanded still reads its own pair (``SupersedingTable.still_read_by``), so
    its reason says the side table allocates the item AND names that step — the
    declaration's own reason (no relief at all) would be false for it.
    """
    side = declaration.superseded_by
    if still_read is None or side is None:
        return declaration.reason
    return (
        f"The item is listed in {side.table}, whose rows allocate its value, but its "
        f"own {declaration.discriminator} / {declaration.column} is still read. "
        f"{still_read}"
    )


def _validate_short_term_rating_scope(
    lf: pl.LazyFrame,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Flag short-term rating rows that violate the scope contract.

    Three violations are detected and reported via ``DQ002``:

    - **Missing scope**: ``is_short_term=True`` with null ``scope_type`` or
      null ``scope_id``. Short-term rating rows must identify the exposure they
      attach to.
    - **Stray scope**: ``is_short_term=False`` (or null) with a non-null
      ``scope_type``/``scope_id``. Scope columns are only meaningful for
      short-term rows; populated values on a long-term row indicate a
      data-entry error.

    ``scope_type`` value-set validation (must be one of
    ``VALID_RATING_SCOPE_TYPES``) is handled by the generic categorical-value
    pass via ``COLUMN_VALUE_CONSTRAINTS``.

    ``schema_names`` is ``lf``'s resolved column names, threaded in by
    :func:`_table_checks` (see :func:`_table_column_names`).
    """
    if "is_short_term" not in schema_names:
        return None
    if "scope_type" not in schema_names or "scope_id" not in schema_names:
        return None

    is_st = pl.col("is_short_term").fill_null(False)
    scope_t = pl.col("scope_type")
    scope_id = pl.col("scope_id")

    plan = lf.select(
        [
            (is_st & (scope_t.is_null() | scope_id.is_null())).sum().alias("missing"),
            (~is_st & (scope_t.is_not_null() | scope_id.is_not_null())).sum().alias("stray"),
        ]
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        bad = frame.row(0, named=True)
        errors: list[CalculationError] = []
        if bad["missing"]:
            errors.append(
                CalculationError(
                    code=ERROR_INVALID_VALUE,
                    message=(
                        f"[ratings] {bad['missing']} row(s) have is_short_term=True "
                        "but null scope_type or scope_id. Short-term rating rows must "
                        "identify the exposure they attach to (PRA PS1/26 Art. 120(2B))."
                    ),
                    severity=ErrorSeverity.ERROR,
                    category=ErrorCategory.DATA_QUALITY,
                    field_name="scope_type",
                    regulatory_reference="PRA PS1/26 Art. 120(2B)",
                )
            )
        if bad["stray"]:
            errors.append(
                CalculationError(
                    code=ERROR_INVALID_VALUE,
                    message=(
                        f"[ratings] {bad['stray']} row(s) have is_short_term=False "
                        "but populated scope_type/scope_id. Scope columns apply only "
                        "to short-term rating rows."
                    ),
                    severity=ErrorSeverity.WARNING,
                    category=ErrorCategory.DATA_QUALITY,
                    field_name="scope_type",
                )
            )
        return errors

    return _TableCheck(plan=plan, decode=decode)


def _validate_ciu_holding_classes(
    lf: pl.LazyFrame,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Flag CIU holdings whose ``exposure_class`` the engine cannot identify (SA008).

    ``ciu_holdings.exposure_class`` has no categorical domain declared, so the
    DQ006 pass never sees it. A null, or a value outside the ``ExposureClass``
    vocabulary (compared case-insensitively -- the engine upper-cases before its
    risk-weight join), is weighted at the Art. 132(2) 1,250% fall-back by
    ``engine/equity/calculator.py::_holding_rw_expr``, because PS1/26
    Art. 132A(1) weights each underlying "as if directly held" and an
    unidentified one cannot be. One rolled-up warning naming the distinct
    values (null spelled ``null``).

    ``schema_names`` is ``lf``'s resolved column names, threaded in by
    :func:`_table_checks` (see :func:`_table_column_names`).
    """
    if "exposure_class" not in schema_names:
        return None

    vocabulary = [member.value for member in ExposureClass]
    holding_class = pl.col("exposure_class").cast(pl.String, strict=False)
    unsupported = holding_class.is_null() | ~holding_class.str.to_lowercase().is_in(vocabulary)
    plan = lf.filter(unsupported).select(
        pl.len().alias("n"),
        holding_class.fill_null("null").unique().sort().implode().alias("values"),
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        n = frame.item(0, "n")
        if not n:
            return []
        values = [str(value) for value in frame.item(0, "values")]
        return [unsupported_ciu_holding_class_warning(n=n, values=values)]

    return _TableCheck(plan=plan, decode=decode)


def _validate_negative_amounts_without_netting(
    lf: pl.LazyFrame,
    context: str,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Flag negative ``drawn_amount`` / ``interest`` rows that carry no netting.

    A negative on-balance amount is the deliberate on-balance-sheet netting
    convention (CRR Art. 195/219): a deposit / credit balance offsets the loans
    that share its ``netting_agreement_reference``. A negative amount WITHOUT a
    reference cannot net against anything, so it is a data error — the value is
    floored at 0 downstream (for EAD and the gross-exposure reporting carriers),
    never consumed as negative. One aggregate DQ010 warning per offending
    column. When the table carries no ``netting_agreement_reference`` column,
    every negative is unreferenced by definition and flagged.

    References:
    - CRR Art. 111 (SA gross exposure value); Art. 166 (IRB exposure value)
    - CRR Art. 195/219 (on-balance-sheet netting)

    ``schema_names`` is ``lf``'s resolved column names, threaded in by
    :func:`_table_checks` (see :func:`_table_column_names`).
    """
    amount_cols = [c for c in ("drawn_amount", "interest") if c in schema_names]
    if not amount_cols:
        return None

    if "netting_agreement_reference" in schema_names:
        unreferenced = pl.col("netting_agreement_reference").is_null()
    else:
        unreferenced = pl.lit(value=True)

    plan = lf.select([((pl.col(c) < 0) & unreferenced).sum().alias(c) for c in amount_cols])

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        counts = frame.row(0, named=True)
        return [
            negative_amount_without_netting_warning(context=context, column=c, n=counts[c])
            for c in amount_cols
            if counts[c]
        ]

    return _TableCheck(plan=plan, decode=decode)


def _validate_missing_fx_rates(
    frames: Mapping[str, pl.LazyFrame | None],
    columns: Mapping[str, frozenset[str]],
    config: CalculationConfig,
) -> _TableCheck | None:
    """Report every currency the FX conversion has no rate for (DQ020).

    ``engine/fx`` converts an amount only where ``fx_rates`` holds a
    ``currency -> base_currency`` rate; every other amount passes through in its
    source currency's units, keeps its currency code, and is read as reporting
    currency by every threshold, total and template downstream (review finding
    RC-11 - a 1:1 that understates or overstates by currency). This mirrors the
    converter exactly: its exact-match ``currency == base_currency`` test, its
    ``currency_to == base_currency`` rate rows, a null rate counting as none,
    and no table at all meaning no rate for anything. A null currency is not
    reported - there is no mismatch to measure and the converter leaves the
    row alone for that reason, not for want of a rate. With conversion switched
    off nothing is converted on purpose and nothing is reported.

    The tables and amounts are ``data/schemas.py::FX_CONVERTED_AMOUNT_COLUMNS``
    (a facility's currency is its undrawn rows'). One ERROR per currency,
    naming rows and amounts per table; the amounts are left as they are - the
    engine has no rate and must not invent one.
    """
    from rwa_calc.data.schemas import FX_CONVERTED_AMOUNT_COLUMNS

    if not config.apply_fx_conversion:
        return None
    base = config.base_currency
    plans: list[pl.LazyFrame] = []
    for table, amount_columns in FX_CONVERTED_AMOUNT_COLUMNS.items():
        frame = frames.get(table)
        table_columns = columns.get(table, frozenset())
        present = [c for c in amount_columns if c in table_columns]
        if frame is None or "currency" not in table_columns or not present:
            continue
        # ``sum_horizontal`` ignores a null amount rather than nulling the sum.
        amount = pl.sum_horizontal([pl.col(c).cast(pl.Float64, strict=False) for c in present])
        plans.append(
            frame.filter(pl.col("currency").is_not_null() & (pl.col("currency") != base)).select(
                pl.col("currency").cast(pl.String).alias("_currency"),
                amount.alias("_amount"),
                pl.lit(table).alias("_table"),
            )
        )
    if not plans:
        return None

    unconverted = pl.concat(plans, how="vertical")
    fx_rates = frames.get("fx_rates")
    if fx_rates is not None:
        rated = (
            fx_rates.filter((pl.col("currency_to") == base) & pl.col("rate").is_not_null())
            .select(pl.col("currency_from").cast(pl.String).alias("_currency"))
            .unique()
        )
        unconverted = unconverted.join(rated, on="_currency", how="anti")
    plan = (
        unconverted.group_by(["_currency", "_table"])
        .agg(pl.len().alias("_rows"), pl.col("_amount").sum().alias("_amount"))
        .sort(["_currency", "_table"])
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        by_currency: dict[str, list[dict[str, Any]]] = {}
        for row in frame.iter_rows(named=True):
            by_currency.setdefault(str(row["_currency"]), []).append(row)
        return [
            fx_rate_missing_error(
                currency=currency,
                base_currency=base,
                rows=sum(int(row["_rows"]) for row in rows),
                detail="; ".join(
                    f"{row['_table']}: {row['_rows']} row(s), {float(row['_amount']):,.2f}"
                    for row in rows
                ),
            )
            for currency, rows in by_currency.items()
        ]

    return _TableCheck(plan=plan, decode=decode)


def _validate_unresolved_obs_risk_type(
    lf: pl.LazyFrame,
    context: str,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Flag OBS rows carrying an amount but no resolvable Annex I risk category.

    ``risk_type`` is optional and the DQ006 domain test filters
    ``is_not_null()`` before it runs, so a NULL ``risk_type`` is schema-valid,
    raises nothing and silently takes the CCF residual limb. That is
    well-formed input producing a capital number the preparer never chose —
    CRR Annex I item 1(k)'s 100%, or PS1/26 Table A1 Row 5's 40% / Row 3's 50%.

    ``obs_product`` is the second route to a category
    (``engine/ccf.py::build_product_to_risk_type_expr``), so a row is only
    unresolved when BOTH are absent. The test is *absence*, not
    unmappability: every accepted ``obs_product`` spelling maps to a bucket in
    BOTH regime packs' ``obs_product_to_risk_type`` CategoryMap (the maps are
    regime-specific — CM-07), so a NON-null ``obs_product`` either resolves or
    already draws a DQ006 for failing its declared domain. Reading the
    CategoryMap here would need ``contracts/`` -> ``rwa_calc.rulebook``, which
    check 12 forbids; the equivalence is pinned instead by
    ``tests/unit/test_ccf_obs_product_regime_map.py`` (both regimes) and
    ``tests/unit/test_p1_267_sa_ccf_residual.py``.

    The check is confined to rows with a non-zero off-balance amount: at zero
    the CCF term vanishes (``_nominal_is_zero`` forces 0.0) and the category
    cannot affect capital, which is why on-balance rows — nominal 0,
    ``risk_type`` null by nature — raise nothing.

    References:
    - CRR Art. 111, Annex I item 1(k)
    - PRA PS1/26 Art. 111, Table A1 Rows 3 and 5

    ``schema_names`` is ``lf``'s resolved column names, threaded in by
    :func:`_table_checks` (see :func:`_table_column_names`).
    """
    if "risk_type" not in schema_names:
        return None

    amount_column = next((c for c in ("nominal_amount", "limit") if c in schema_names), None)
    if amount_column is None:
        return None

    unresolved = pl.col("risk_type").is_null()
    if "obs_product" in schema_names:
        product = pl.col("obs_product").cast(pl.Utf8, strict=False).fill_null("")
        unresolved = unresolved & (product.str.strip_chars() == "")
    # An uncommitted facility is an accepted unconditionally cancellable
    # commitment, priced in the UCC bucket LR by the hierarchy stage whatever its
    # risk_type (PS1/26 Table A1 row (7); CRR Annex I 4(a); review finding
    # CM-01) - it never reaches the residual this warning reports on.
    if "committed" in schema_names:
        unresolved = unresolved & ~pl.col("committed").eq_missing(other=False)

    # Mirrors ``engine/ccf.py``'s ``_nominal_is_zero`` predicate rather than
    # testing ``!= 0.0``: that is the expression which decides whether the CCF
    # can affect capital at all, so the gate and the rule agree on what "no
    # amount" means. Float equality would also disagree with itself on a value
    # that survived an FX conversion.
    has_amount = (
        pl.col(amount_column).cast(pl.Float64, strict=False).fill_null(0.0).abs()
        >= _ZERO_AMOUNT_TOLERANCE
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        n = frame.item()
        if not n:
            return []
        return [unresolved_obs_risk_type_warning(context=context, amount_column=amount_column, n=n)]

    return _TableCheck(plan=lf.select((unresolved & has_amount).sum().alias("n")), decode=decode)


def _validate_issued_item_on_commitment_risk_type(
    lf: pl.LazyFrame,
    context: str,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Flag contingents booked on a COMMITMENT bucket while marked as issued items.

    ``MR`` is the NIF / RUF commitment bucket and ``OC`` "other commitments", but
    a contingent defaults to ``is_obs_commitment = False`` (an issued item), so a
    NIF booked as a contingent without the flag takes the CRR Art. 166(10)(b) 50%
    under F-IRB instead of the Art. 166(8)(d) 75% — with no signal. Every
    spelling ``RISK_TYPE_SYNONYMS`` resolves to MR or OC is matched; an absent
    ``is_obs_commitment`` column is the loader default False. Confined to rows
    with a non-zero ``nominal_amount``, like DQ016, because at zero the CCF
    cannot affect capital (CM-09).

    References:
    - CRR Art. 166(8)(d), Art. 166(10)(b)
    """
    if "risk_type" not in schema_names or "nominal_amount" not in schema_names:
        return None

    from rwa_calc.data.schemas import RISK_TYPE_SYNONYMS

    commitment_spellings = sorted(
        spelling for spelling, code in RISK_TYPE_SYNONYMS.items() if code in {"MR", "OC"}
    )
    on_commitment_bucket = (
        pl.col("risk_type")
        .cast(pl.Utf8, strict=False)
        .str.to_lowercase()
        .is_in(commitment_spellings)
    )
    marked_issued = (
        ~pl.col("is_obs_commitment").fill_null(value=False)
        if "is_obs_commitment" in schema_names
        else pl.lit(value=True)
    )
    has_amount = (
        pl.col("nominal_amount").cast(pl.Float64, strict=False).fill_null(0.0).abs()
        >= _ZERO_AMOUNT_TOLERANCE
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        n = frame.item()
        if not n:
            return []
        return [issued_item_on_commitment_risk_type_warning(context=context, n=n)]

    flagged = (on_commitment_bucket & marked_issued & has_amount).fill_null(value=False)
    return _TableCheck(plan=lf.select(flagged.sum().alias("n")), decode=decode)


def _validate_failed_trade_side(
    lf: pl.LazyFrame,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Name each DvP failed trade whose unknown side changes its charge (CCR031).

    CRR Art. 378 charges the price difference "where the difference could
    involve a loss for the credit institution", which is ``agreed - MV`` for a
    sale and ``MV - agreed`` for a purchase. ``engine/ccr/failed_trades.py``
    charges the absolute difference when ``is_purchase`` is null. A trade whose
    agreed price equals its market value is charged nothing either way, so only
    a DvP row with a null side AND a difference is named — one warning per
    trade, keyed on its ``ft__`` exposure reference. A table that omits the
    ``is_purchase`` column altogether leaves every side unknown, exactly as a
    null does. Runs inside the batched input gate, so it adds no collect of its
    own.

    References:
    - CRR Art. 378 (PS1/26 Art. 92(3)(ca) keeps Title V in CRR)
    """
    required = {"failed_trade_id", "settlement_type"}
    required |= {"agreed_settlement_price", "current_market_value"}
    if not required <= schema_names:
        return None
    side_unknown = (
        pl.col("is_purchase").is_null() if "is_purchase" in schema_names else pl.lit(value=True)
    )
    plan = (
        lf.filter(
            pl.col("settlement_type").str.to_lowercase().eq_missing("dvp")
            & side_unknown
            & (pl.col("agreed_settlement_price") != pl.col("current_market_value"))
        )
        .select("failed_trade_id")
        .sort("failed_trade_id")
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        return [
            failed_trade_side_unknown_warning(failed_trade_id=ref)
            for ref in frame["failed_trade_id"].to_list()
        ]

    return _TableCheck(plan=plan, decode=decode)


def _validate_dfc_allocation_inputs(
    lf: pl.LazyFrame,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """Name each QCCP pre-funded contribution missing K_CCP or DF_CM (CCR032).

    CCR (CRR) Part Art. 308(2) allocates ``K_CCP x DF_i / (DF_CCP + DF_CM)``
    to the clearing member, floored at ``8% x 2% x DF_i``.
    ``engine/ccr/default_fund.py`` charges the floor when either input is null;
    this names every such row — one ERROR per contribution, keyed on its
    ``dfc__`` exposure reference — because the floor is a lower bound, not the
    requirement. Unfunded contributions (Art. 310) and non-QCCP rows (Art.
    309(1), K = DF + UC) read neither input and are not named. Runs inside the
    batched input gate, so it adds no collect of its own.

    References:
    - CRR Art. 308(2) (PRA CCR (CRR) Part; PS1/26 Annex R leaves it unamended)
    """
    required = {"contribution_id", "is_qccp_ccp", "k_ccp_published", "df_cm_total_contributions"}
    if not required <= schema_names:
        return None
    is_unfunded = (
        pl.col("is_unfunded_commitment").eq_missing(True)
        if "is_unfunded_commitment" in schema_names
        else pl.lit(value=False)
    )
    no_k_ccp = pl.col("k_ccp_published").is_null()
    no_df_cm = pl.col("df_cm_total_contributions").is_null()
    plan = (
        lf.filter(pl.col("is_qccp_ccp").eq_missing(True) & ~is_unfunded & (no_k_ccp | no_df_cm))
        .select("contribution_id", no_k_ccp.alias("no_k_ccp"), no_df_cm.alias("no_df_cm"))
        .sort("contribution_id")
    )

    def decode(frame: pl.DataFrame) -> list[CalculationError]:
        return [
            dfc_allocation_input_missing_error(
                contribution_id=row["contribution_id"],
                missing=[
                    name
                    for name, absent in (
                        ("k_ccp_published", row["no_k_ccp"]),
                        ("df_cm_total_contributions", row["no_df_cm"]),
                    )
                    if absent
                ],
            )
            for row in frame.iter_rows(named=True)
        ]

    return _TableCheck(plan=plan, decode=decode)


def _validate_table_columns_batched(
    lf: pl.LazyFrame,
    table_constraints: dict[str, set[str]],
    context: str,
    schema_names: frozenset[str],
) -> _TableCheck | None:
    """
    Validate multiple columns in a single table with one plan.

    Builds a single LazyFrame query that checks all constrained columns at once
    — one frame of (column_name, bad_value, count) rows for the whole table —
    and returns it as a check for ``validate_bundle_values``'s shared
    ``collect_all``. The check's ``fallback`` is per-column
    ``validate_column_values``, used only if the batched plan cannot run.

    Args:
        lf: LazyFrame for the table
        table_constraints: Mapping of column name -> valid values
        context: Table name for error messages
        schema_names: ``lf``'s resolved column names, threaded in by
            :func:`_table_checks` (see :func:`_table_column_names`).

    Returns:
        The table's check, or None when it carries no constrained column.
    """
    columns_to_check = [col for col in table_constraints if col in schema_names]

    if not columns_to_check:
        return None

    # Build a single query that finds invalid values for all columns at once.
    # For each column, select rows where the value is not in the valid set,
    # then union them into a single frame with (column_name, bad_value, count).
    invalid_queries: list[pl.LazyFrame] = []
    for col_name in columns_to_check:
        valid_values = table_constraints[col_name]
        q = (
            lf.filter(_invalid_value_expr(context, col_name, valid_values, schema_names))
            .group_by(pl.col(col_name).alias("bad_value"))
            .len()
            .with_columns(pl.lit(col_name).alias("column_name"))
        )
        invalid_queries.append(q)

    def decode(invalid_df: pl.DataFrame) -> list[CalculationError]:
        return [
            _invalid_column_value_error(
                context,
                row["column_name"],
                row["bad_value"],
                row["len"],
                table_constraints[row["column_name"]],
            )
            for row in invalid_df.iter_rows(named=True)
        ]

    def fallback() -> list[CalculationError]:
        errors: list[CalculationError] = []
        for col_name in columns_to_check:
            errors.extend(
                validate_column_values(lf, col_name, table_constraints[col_name], context=context)
            )
        return errors

    return _TableCheck(
        plan=pl.concat(invalid_queries, how="diagonal_relaxed"), decode=decode, fallback=fallback
    )


# =============================================================================
# AGGREGATED OUTPUT BOUNDS VALIDATOR
# =============================================================================


# Per-bound configuration: (column, predicate-builder, error code, category, ref, message)
_AGG_BOUND_SPECS: tuple[
    tuple[str, str, ErrorCategory, str | None, str],
    ...,
] = (
    (
        "risk_weight",
        ERROR_RW_ABOVE_CAP,
        ErrorCategory.BUSINESS_RULE,
        "CRR Art. 92(3); CRE31.5 (RW <= 1250%)",
        "risk_weight exceeds 1250% cap (12.5)",
    ),
    (
        "risk_weight",
        ERROR_RW_NEGATIVE,
        ErrorCategory.BUSINESS_RULE,
        "CRR Art. 153; CRE31",
        "risk_weight is negative",
    ),
    (
        "rwa_final",
        ERROR_RWA_NEGATIVE,
        ErrorCategory.BUSINESS_RULE,
        "CRR Art. 92(3)",
        "rwa_final is negative beyond float64 round-off (< -1e-9)",
    ),
    (
        "ead_final",
        ERROR_EAD_NULL,
        ErrorCategory.DATA_QUALITY,
        None,
        "ead_final is null",
    ),
    (
        "rwa_final",
        ERROR_RWA_NULL,
        ErrorCategory.DATA_QUALITY,
        None,
        "rwa_final is null",
    ),
)

#: CRR / PS1/26 Art. 147(2)(d): the IRB retail classes, keyed on the enum so a
#: string the classifier never writes cannot silently never match (LESSONS B2).
_RETAIL_IRB_CLASSES: tuple[str, ...] = (
    ExposureClass.RETAIL_MORTGAGE.value,
    ExposureClass.RETAIL_QRRE.value,
    ExposureClass.RETAIL_OTHER.value,
)

#: Art. 164(1): the one purchased-receivables subtype whose supervisory LGD is a
#: retail rate (dilution risk). Spelled exactly as the engine dispatch matches it
#: (``engine/irb/transforms.py::apply_firb_lgd``, a case-sensitive ``==``): any
#: other value on the ``supervisory_subtype`` branch was priced on an Art. 161(1)
#: corporate rate, whether (e)/(f) or the (a)/(b) seniority fallback.
_RETAIL_SUPERVISORY_SUBTYPE = "dilution_risk"


def validate_aggregated_bundle(
    bundle: AggregatedResultBundle,
    sample_cap: int = 5,
) -> list[CalculationError]:
    """
    Validate regulatory output bounds on AggregatedResultBundle.results.

    Checks five bound violations per the architect's spec:

    - OUT001: ``risk_weight > 12.5`` (1250% cap; CRR Art. 92(3); CRE31.5)
    - OUT002: ``risk_weight < 0``    (CRR Art. 153; CRE31)
    - OUT003: ``rwa_final < -1e-9``  (float64 round-off tolerance; CRR Art. 92(3))
    - OUT004: ``ead_final`` is null   (data quality)
    - OUT005: ``rwa_final`` is null   (data quality; P1.345 — the twin of OUT004
      on the capital carrier. P1.317 published a populated ``ead_final`` and a
      null ``rwa_final``, and nothing production-side noticed.)

    For each bound, up to ``sample_cap`` per-row errors are emitted with
    ``exposure_reference`` populated. If the violation count exceeds the
    cap, a single summary error is appended noting the omitted-row count.

    Missing target columns are silently skipped; an empty results frame
    returns ``[]``. Never raises — errors are accumulated, not thrown.

    Args:
        bundle: AggregatedResultBundle to inspect.
        sample_cap: Maximum per-row errors emitted per bound (default 5).

    Returns:
        List of CalculationError objects (empty if all bounds satisfied).
    """
    results_lf = bundle.results
    schema_names = set(results_lf.collect_schema().names())

    errors: list[CalculationError] = []
    for column, code, category, regulatory_reference, message in _AGG_BOUND_SPECS:
        if column not in schema_names:
            continue
        if "exposure_reference" not in schema_names:
            continue

        predicate = _bound_predicate(column, code)
        offending = (
            results_lf.filter(predicate)
            .select("exposure_reference", pl.col(column).alias("_bound_value"))
            .collect()
        )
        total = offending.height
        if total == 0:
            continue

        sampled = offending.head(sample_cap)
        for row in sampled.iter_rows(named=True):
            errors.append(
                CalculationError(
                    code=code,
                    message=f"{message} (value={row['_bound_value']})",
                    severity=ErrorSeverity.ERROR,
                    category=category,
                    exposure_reference=row["exposure_reference"],
                    regulatory_reference=regulatory_reference,
                    field_name=column,
                    actual_value=str(row["_bound_value"]),
                )
            )

        if total > sample_cap:
            omitted = total - sample_cap
            errors.append(
                CalculationError(
                    code=code,
                    message=(
                        f"{message}: {omitted} additional row(s) omitted beyond "
                        f"sample_cap={sample_cap}"
                    ),
                    severity=ErrorSeverity.ERROR,
                    category=category,
                    regulatory_reference=regulatory_reference,
                    field_name=column,
                )
            )

    return errors


def validate_branch_reasons(
    bundle: AggregatedResultBundle,
    sample_cap: int = 5,
) -> list[CalculationError]:
    """Name the rows whose branch reason the engine could not, or may not, justify.

    Two codes, one scan of each reason column:

    - **BR001** for every row whose branch reason reads ``UNKNOWN_FALLBACK``.
    - **IRB009** for every retail IRB row priced on an Art. 161(1) corporate
      supervisory LGD (:func:`_retail_corporate_supervisory_lgd_finding`).

    BR001 is the enforcement half of
    ``docs/plans/test-space-correctness-proposal.md`` Phase 3. Emitting a
    ``*_branch_reason`` column beside the value only *records* that the engine
    could not justify a row's treatment; it takes an error to make the record
    reach anyone. The invariant — **no row lands on ``UNKNOWN_FALLBACK``
    without an accompanying error** — is therefore established here at the
    pipeline exit rather than asserted in a test, so it holds on customer data
    and not merely on ours.

    Runs at the exit rather than inside each producing stage on purpose: the
    exit already materialises the results frame for
    :func:`validate_aggregated_bundle`, so the scan is folded into a collect
    that is already paid for. Instrumenting inside a lazy stage would have cost
    one extra materialisation per instrumented path.

    Severity is WARNING, deliberately. An ``UNKNOWN_FALLBACK`` row is not
    provably wrong — the fallback value may well be the right answer — it is
    *unjustified*, which is a different claim. ERROR here would have made the
    two known-open defects this instrument was built to expose (P1.333, and
    the A-IRB rows carrying no LGD from any source) fail every run that touches
    them, and a gate that reddens on a pre-existing defect gets switched off
    rather than fixed. The census (``scripts/check_branch_census.py``) is what
    ratchets the population; this error is what names the rows.

    Both codes follow :func:`validate_aggregated_bundle`'s sampling contract
    exactly: up to ``sample_cap`` row-named errors per finding, then one
    summary carrying the omitted count. ``tests/robustness/harness.py`` clause
    (c) already depends on that shape, so a new code that named every row would
    change the triage arithmetic of a suite that has nothing to do with this
    one. Each reason column costs ONE collect whatever the number of findings
    on it — the sample and the total of every finding come back as a single
    aggregated row — because ``tests/contracts/test_pipeline_collect_budget.py``
    ratchets the run's collect count.

    Args:
        bundle: AggregatedResultBundle to inspect.
        sample_cap: Maximum per-row errors emitted per finding (default 5).

    Returns:
        List of CalculationError objects (empty when every row is justified).
    """
    results_lf = bundle.results
    schema_names = set(results_lf.collect_schema().names())
    if "exposure_reference" not in schema_names:
        return []

    errors: list[CalculationError] = []
    for column in BRANCH_REASON_VOCABULARIES:
        if column not in schema_names:
            continue
        findings = [_unknown_fallback_finding(column)]
        if column == IRB_LGD_BRANCH_REASON:
            findings.extend(_retail_corporate_supervisory_lgd_finding(schema_names))
        errors.extend(_collect_row_findings(results_lf, findings, sample_cap))

    return errors


@dataclass(frozen=True, eq=False)
class _RowFinding:
    """One row-level finding at the pipeline exit: which rows, and how to name each.

    ``predicate`` selects the offending rows (a null counts as not offending);
    ``actual`` is the per-row value the error reports as ``actual_value``.
    """

    code: str
    predicate: pl.Expr
    actual: pl.Expr
    message: str
    field_name: str
    regulatory_reference: str | None = None


def _unknown_fallback_finding(column: str) -> _RowFinding:
    """BR001: the row's ``column`` reads ``UNKNOWN_FALLBACK``."""
    return _RowFinding(
        code=ERROR_UNKNOWN_BRANCH_FALLBACK,
        predicate=pl.col(column).cast(pl.String) == UNKNOWN_FALLBACK,
        actual=pl.lit(UNKNOWN_FALLBACK),
        message=(
            f"{column} is {UNKNOWN_FALLBACK}: the deciding predicate could not be "
            "evaluated, or a value was substituted for absent input, so this row's "
            "treatment is unjustified rather than merely defaulted"
        ),
        field_name=column,
    )


@cites("CRR Art. 151(7)")
@cites("CRR Art. 164(1)")
@cites("PS1/26, paragraph 164")
def _retail_corporate_supervisory_lgd_finding(schema_names: set[str]) -> list[_RowFinding]:
    """IRB009: a retail IRB row priced on an Art. 161(1) corporate supervisory LGD.

    Art. 161(1) is a corporates / institutions article in both regimes — PS1/26
    heads it "CORPORATES AND INSTITUTIONS" and opens it "An institution using
    the Foundation IRB Approach"; CRR Art. 151(8) applies it to the classes of
    Art. 147(2)(a)-(c) only. Retail IRB takes own LGD estimates (CRR
    Art. 151(7), Art. 164(1); PS1/26 Art. 147A(1)(g), Art. 164(1)(a)). The one
    supervisory retail LGD is for dilution risk of purchased receivables
    (Art. 164(1); PS1/26 Art. 164(1)(b)). So a retail row fires when it took:

    - ``supervisory_firb`` — the Art. 161(1)(a)/(aa)/(b) seniority fallback; or
    - ``supervisory_subtype`` with any subtype other than exactly
      ``dilution_risk`` — Art. 161(1)(e)/(f) for ``senior`` / ``subordinated``,
      the (a)/(b) seniority fallback for every other spelling.

    The subtype test mirrors the engine dispatch, which matches the subtype
    exactly and has no other branch: a row on ``supervisory_subtype`` whose
    subtype is not exactly ``dilution_risk`` was not priced on the Art. 164(1)
    retail rate, so naming it cannot be a false positive. An allowlist of
    ``senior`` / ``subordinated`` would let a respelled subtype through in
    silence: the input gate's DQ006 lower-cases both sides before checking, so
    ``Subordinated`` or ``Dilution_Risk`` passes it, while the dispatch prices
    the row on the seniority fallback. Nothing but this finding names such a
    row. A frame without the subtype column cannot show the rate missed, so its
    ``supervisory_subtype`` rows are not named.

    The class is read from ``exposure_class_irb`` (the IRB class, as the PD-side
    sibling in ``engine/classify/subtypes.py`` reads it), never from
    ``exposure_class``, whose null reads as corporate in
    ``engine/irb/formulas.py``. A null class is not shown to be retail and is
    not named. Nothing is revalued: which treatment such a row should get (SA,
    refusal, or the firm's own estimate) is a separate decision, so the code
    is a WARNING on the error channel only.

    Returns:
        The finding, or an empty list when the frame lacks the IRB class.
    """
    if "exposure_class_irb" not in schema_names:
        return []
    reason = pl.col(IRB_LGD_BRANCH_REASON).cast(pl.String)
    # ``ne_missing`` mirrors the dispatch's ``when(subtype == "dilution_risk")``:
    # a null subtype is not the dilution rate there either.
    subtype_off_dilution_rate = (
        (reason == IrbLgdReason.SUPERVISORY_SUBTYPE.value)
        & pl.col("purchased_receivables_subtype")
        .cast(pl.String)
        .ne_missing(_RETAIL_SUPERVISORY_SUBTYPE)
        if "purchased_receivables_subtype" in schema_names
        else pl.lit(False)
    )
    is_retail = pl.col("exposure_class_irb").cast(pl.String).is_in(_RETAIL_IRB_CLASSES)
    return [
        _RowFinding(
            code=ERROR_UNAUTHORISED_RETAIL_SUPERVISORY_LGD,
            predicate=is_retail
            & ((reason == IrbLgdReason.SUPERVISORY_FIRB.value) | subtype_off_dilution_rate),
            actual=reason,
            message=(
                "retail IRB exposure priced on an Art. 161(1) corporate supervisory "
                "LGD: retail IRB requires own LGD estimates, and the only supervisory "
                "retail LGD is for dilution risk of purchased receivables. The value "
                "is unchanged; the IRB permission for this retail class needs review"
            ),
            field_name=IRB_LGD_BRANCH_REASON,
            regulatory_reference=(
                "CRR Art. 151(7), Art. 161(1), Art. 164(1); "
                "PS1/26 Art. 147A(1)(g), Art. 161(1), Art. 164(1)"
            ),
        )
    ]


def _collect_row_findings(
    results_lf: pl.LazyFrame, findings: list[_RowFinding], sample_cap: int
) -> list[CalculationError]:
    """Evaluate every finding in ONE collect and turn each into sampled errors.

    The collect returns a single row: per finding, its first ``sample_cap``
    offending rows (in frame order, as a list of ``{ref, actual}`` structs) and
    its total. No eager frame operation follows, because each one is a lazy
    collect of its own and would count against the collect budget.
    """
    sampled = results_lf.select(
        *(
            pl.struct(
                pl.col("exposure_reference").alias("ref"),
                finding.actual.cast(pl.String).alias("actual"),
            )
            .filter(finding.predicate)
            .head(sample_cap)
            .implode()
            .alias(f"_rows_{index}")
            for index, finding in enumerate(findings)
        ),
        *(
            finding.predicate.sum().alias(f"_total_{index}")
            for index, finding in enumerate(findings)
        ),
    ).collect()
    values = sampled.row(0, named=True)

    errors: list[CalculationError] = []
    for index, finding in enumerate(findings):
        errors.extend(
            CalculationError(
                code=finding.code,
                message=finding.message,
                severity=ErrorSeverity.WARNING,
                category=ErrorCategory.DATA_QUALITY,
                exposure_reference=row["ref"],
                regulatory_reference=finding.regulatory_reference,
                field_name=finding.field_name,
                actual_value=row["actual"],
            )
            for row in values[f"_rows_{index}"]
        )
        omitted = (values[f"_total_{index}"] or 0) - sample_cap
        if omitted > 0:
            errors.append(
                CalculationError(
                    code=finding.code,
                    message=(
                        f"{finding.message}: {omitted} additional row(s) omitted "
                        f"beyond sample_cap={sample_cap}"
                    ),
                    severity=ErrorSeverity.WARNING,
                    category=ErrorCategory.DATA_QUALITY,
                    regulatory_reference=finding.regulatory_reference,
                    field_name=finding.field_name,
                )
            )
    return errors


def _bound_predicate(column: str, code: str) -> pl.Expr:
    """Build the Polars predicate that flags rows violating a given bound."""
    if code == ERROR_RW_ABOVE_CAP:
        return pl.col(column).is_not_null() & (pl.col(column) > 12.5)
    if code == ERROR_RW_NEGATIVE:
        return pl.col(column).is_not_null() & (pl.col(column) < 0.0)
    if code == ERROR_RWA_NEGATIVE:
        return pl.col(column).is_not_null() & (pl.col(column) < -1e-9)
    if code in (ERROR_EAD_NULL, ERROR_RWA_NULL):
        return pl.col(column).is_null()
    raise ValueError(f"Unknown bound code: {code}")
