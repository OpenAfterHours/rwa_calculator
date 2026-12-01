"""Approved first-quarter PRA001 scope for synthetic filing and permissions tests."""

from datetime import date

import polars as pl

from rwa_calc.reporting.evidence import ReportingEvidence
from rwa_calc.reporting.filing.canonical import FILING_MODULE, FILING_TAXONOMY
from rwa_filer.release import resolve_release


def quarterly_perimeter(
    entity: str, *, irb_permission: bool, filed: tuple[str, ...] = ()
) -> ReportingEvidence:
    """Only the independently specified forms apply to this test institution."""
    start = date(2027, 1, 1)
    end = date(2027, 3, 31)
    indicators = sorted(resolve_release(FILING_MODULE, FILING_TAXONOMY).pack.filing_indicators)
    return ReportingEvidence(
        reference_date=end,
        previous_submission=date(2026, 12, 31),
        entity=entity,
        basis="solo",
        effective_from=start,
        effective_to=end,
        source="Quarterly regulatory reporting schedule",
        approved_by="Test reporting officer",
        irb_permission=irb_permission,
        geography_required=False,
        ecai_mapping=False,
        annual_backtest_due=False,
        decisions=pl.DataFrame({"indicator": indicators}).with_columns(
            pl.col("indicator").is_in(filed).alias("filed"),
            pl.lit("PRA001 filing schedule").alias("rule"),
            pl.lit("Approved quarterly filing scope for the test institution").alias(
                "decision_basis"
            ),
            pl.lit("Quarterly regulatory reporting schedule").alias("source"),
            pl.lit("Test reporting officer").alias("approved_by"),
            pl.lit(start).alias("effective_from"),
            pl.lit(end).alias("effective_to"),
        ),
    )
