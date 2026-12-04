"""Reporting input controls applied before any portfolio arithmetic.

The common file and in-memory boundary selects the provision snapshot (Art. 110),
validates the accounting balance and exchange-rate grain (Art. 111), and requires
the relationship feed used for group retail thresholds (Art. 123 / 123A).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.contracts.edges import RAW_TABLE_EDGES, brand
from rwa_calc.contracts.errors import (
    ERROR_DUPLICATE_KEY,
    ERROR_FUTURE_PROVISION,
    ERROR_INELIGIBLE_UNFUNDED_PROTECTION,
    ERROR_MISSING_FIELD,
    CalculationError,
)
from rwa_calc.domain.enums import ErrorCategory, ErrorSeverity

if TYPE_CHECKING:
    from datetime import date

    from rwa_calc.contracts.bundles import RawDataBundle


def prepare_reporting_inputs(
    data: RawDataBundle, reporting_date: date
) -> tuple[RawDataBundle, bool]:
    """Return canonical inputs and audit findings; critical findings invalidate the ledger."""
    findings: list[CalculationError] = []
    missing_link_column = any(
        error.code == ERROR_MISSING_FIELD and error.actual_value == "lending_mappings"
        for error in data.errors
    )
    if data.lending_mappings is None or missing_link_column:
        findings.append(
            CalculationError(
                code=ERROR_MISSING_FIELD,
                severity=ErrorSeverity.CRITICAL,
                category=ErrorCategory.DATA_QUALITY,
                field_name="lending_mappings",
                message="Missing or incomplete lending_mappings. Supply both relationship columns, including for an explicitly empty table with no links.",
            )
        )
    fx_rates = data.fx_rates
    if fx_rates is not None:
        keys = ["currency_from", "currency_to"]
        duplicates = (
            fx_rates.group_by(keys)
            .agg(pl.len().alias("rows"), pl.col("rate").n_unique().alias("quotes"))
            .filter(pl.col("rows") > 1)
        )
        duplicate_pairs = duplicates.sort(keys).collect()
        for source, target, count, quotes in duplicate_pairs.iter_rows():
            conflict = quotes > 1
            findings.append(
                CalculationError(
                    code=ERROR_DUPLICATE_KEY,
                    severity=ErrorSeverity.CRITICAL if conflict else ErrorSeverity.WARNING,
                    category=ErrorCategory.DATA_QUALITY,
                    field_name="rate",
                    message=f"[fx_rates] {count} rows for {source} to {target}. "
                    + (
                        "Conflicting quotes prevent conversion."
                        if conflict
                        else "Identical quotes count once."
                    ),
                )
            )
        if duplicate_pairs.height:
            fx_rates = brand(fx_rates.unique(maintain_order=True), RAW_TABLE_EDGES["fx_rates"].name)
    provisions = data.provisions
    if provisions is not None:
        provisions = _provision_snapshot(provisions, reporting_date, findings)
    guarantees = data.guarantees
    if guarantees is not None:
        guarantees = _guarantee_snapshot(guarantees, reporting_date, findings)
    prepared = replace(
        data,
        fx_rates=fx_rates,
        provisions=provisions,
        guarantees=guarantees,
        errors=[*data.errors, *findings],
    )
    return prepared, any(f.severity == ErrorSeverity.CRITICAL for f in findings)


@dataclass
class ReportingInputCheck:
    """Read principal completeness and group-table presence in the existing validation batch."""

    has_lending_links: bool = True
    missing_balances: bool = False

    def plan(self, data: RawDataBundle) -> pl.LazyFrame:
        absent = data.loans.select(
            pl.col("loan_reference")
            .filter(pl.col("drawn_amount").is_null())
            .implode()
            .alias("missing")
        )
        if data.lending_mappings is None:
            return absent.with_columns(pl.lit(False).alias("links"))
        links = data.lending_mappings.limit(1).select((pl.len() > 0).alias("links"))
        return absent.join(links, how="cross")

    def evaluate(self, data: RawDataBundle) -> list[CalculationError]:
        """Run independently if another check prevents the batch from completing."""
        return self.decode(self.plan(data).collect())

    def decode(self, frame: pl.DataFrame) -> list[CalculationError]:
        missing, self.has_lending_links = frame.row(0)
        self.missing_balances = bool(missing)
        return [
            CalculationError(
                code=ERROR_MISSING_FIELD,
                severity=ErrorSeverity.CRITICAL,
                category=ErrorCategory.DATA_QUALITY,
                field_name="drawn_amount",
                exposure_reference=ref,
                message="Loan has no sourced drawn balance. Supply the accounting amount, including an explicit zero for a zero balance.",
            )
            for ref in missing
        ]


def _provision_snapshot(
    frame: pl.LazyFrame, reporting_date: date, findings: list[CalculationError]
) -> pl.LazyFrame:
    """Latest admissible observation per ID, with each excluded future ID/date reported."""
    as_of = pl.col("as_of_date")
    ref = "provision_reference"
    needs_selection = (
        frame.select((as_of > reporting_date).any() | pl.col(ref).is_duplicated().any())
        .collect()
        .item()
    )
    if not needs_selection:
        return frame

    future = frame.filter(as_of > reporting_date).group_by(ref, "as_of_date").len()
    for provision, observed, count in future.sort(ref, "as_of_date").collect().iter_rows():
        findings.append(
            CalculationError(
                code=ERROR_FUTURE_PROVISION,
                severity=ErrorSeverity.WARNING,
                category=ErrorCategory.DATA_QUALITY,
                field_name="as_of_date",
                actual_value=str(observed),
                message=f"[provisions] Excluded {count} row(s) for {provision} dated {observed} from the {reporting_date} snapshot.",
            )
        )
    # A sole undated observation is an already-selected snapshot. If it competes
    # with a dated observation we cannot determine the applicable amount.
    eligible = frame.filter(as_of.is_null() | (as_of <= reporting_date)).unique(maintain_order=True)
    latest = eligible.filter(as_of.is_null() | (as_of == as_of.max().over(ref)))
    conflicts = latest.group_by(ref).len().filter(pl.col("len") > 1)
    for provision, count in conflicts.sort(ref).collect().iter_rows():
        findings.append(
            CalculationError(
                code=ERROR_DUPLICATE_KEY,
                severity=ErrorSeverity.CRITICAL,
                category=ErrorCategory.DATA_QUALITY,
                field_name=ref,
                actual_value=str(provision),
                message=f"[provisions] {count} competing observations for {provision} at {reporting_date}. Supply one effective provision version.",
            )
        )
    return brand(latest, RAW_TABLE_EDGES["provisions"].name)


def _guarantee_snapshot(
    frame: pl.LazyFrame, reporting_date: date, findings: list[CalculationError]
) -> pl.LazyFrame:
    """Exclude contracts entered after the return date before any CRM or ownership checks."""
    if "protection_inception_date" not in frame.collect_schema():
        return frame
    inception = pl.col("protection_inception_date")
    future = (
        frame.filter(inception > reporting_date)
        .select("guarantee_reference", "beneficiary_reference", "protection_inception_date")
        .collect()
    )
    if future.is_empty():
        return frame
    for ref, beneficiary, entered in future.iter_rows():
        findings.append(
            CalculationError(
                code=ERROR_INELIGIBLE_UNFUNDED_PROTECTION,
                severity=ErrorSeverity.WARNING,
                category=ErrorCategory.CRM,
                field_name="protection_inception_date",
                exposure_reference=beneficiary,
                actual_value=str(entered),
                message=f"Guarantee '{ref}' was entered into on {entered}, after the {reporting_date} reporting date.",
                regulatory_reference="CRR / PS1/26 Art. 213(1)(d)",
            )
        )
    return brand(
        frame.filter((inception <= reporting_date).fill_null(True)),
        RAW_TABLE_EDGES["guarantees"].name,
    )
