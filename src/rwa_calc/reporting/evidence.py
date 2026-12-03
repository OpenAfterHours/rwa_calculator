"""Approved, dated evidence accompanying a UK Basel 3.1 regulatory return."""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, fields
from datetime import date
from math import isfinite
from pathlib import Path

import polars as pl

# Typed source identifiers prevent CSV readers from changing "001" into "1".
LEDGER_SCHEMAS = {
    "cohorts": {
        "opening_date": pl.Date,
        "obligor": pl.String,
        "sheet": pl.String,
        "model": pl.String,
        "grade": pl.String,
        "pd_pre": pl.Float64,
        "pd_post": pl.Float64,
        "opening_default": pl.Boolean,
    },
    "defaults": {"obligor": pl.String, "event_date": pl.Date},
    "observations": {
        "period_start": pl.Date,
        "period_end": pl.Date,
        "complete": pl.Boolean,
        "source": pl.String,
        "approved_by": pl.String,
    },
    "ratings": {
        "model": pl.String,
        "grade": pl.String,
        "range_id": pl.String,
        "pd_lower": pl.Float64,
        "pd_upper": pl.Float64,
        "agency": pl.String,
        "rating": pl.String,
        "effective_from": pl.Date,
        "effective_to": pl.Date,
    },
    "nominations": {
        "model": pl.String,
        "agency": pl.String,
        "effective_from": pl.Date,
        "effective_to": pl.Date,
        "source": pl.String,
        "approved_by": pl.String,
    },
    "movements": {
        "event_id": pl.String,
        "exposure": pl.String,
        "event_date": pl.Date,
        "kind": pl.String,
        "amount": pl.Float64,
        "country": pl.String,
        "approach": pl.String,
        "original_class": pl.String,
    },
    "contributors": {
        "risk": pl.String,
        "reference_date": pl.Date,
        "entity": pl.String,
        "basis": pl.String,
        "source": pl.String,
        "approved_by": pl.String,
        "own_modelled": pl.Float64,
        "own_standardised": pl.Float64,
        "standardised_floor": pl.Float64,
    },
    "decisions": {
        "indicator": pl.String,
        "filed": pl.Boolean,
        "rule": pl.String,
        "decision_basis": pl.String,
        "source": pl.String,
        "approved_by": pl.String,
        "effective_from": pl.Date,
        "effective_to": pl.Date,
    },
}


@dataclass(frozen=True)
class ReportingEvidence:
    """One firm's reporting perimeter and ledgers at a specified consolidation level.

    The scope applies to the whole firm. A missing ledger is unknown, while a
    supplied empty ledger explicitly attests no events for its signed interval.
    """

    reference_date: date
    previous_submission: date
    entity: str
    basis: str
    effective_from: date
    effective_to: date
    source: str
    approved_by: str
    irb_permission: bool
    geography_required: bool
    ecai_mapping: bool
    cohorts: pl.DataFrame | None = None
    defaults: pl.DataFrame | None = None
    observations: pl.DataFrame | None = None
    ratings: pl.DataFrame | None = None
    nominations: pl.DataFrame | None = None
    movements: pl.DataFrame | None = None
    contributors: pl.DataFrame | None = None
    decisions: pl.DataFrame | None = None
    filing_identifier: str | None = None
    currency: str = "GBP"
    history_years: int = 5
    annual_backtest_due: bool = True
    mapped_models: tuple[str, ...] | None = None
    floor_adjustment: float | None = None
    expected_u_trea: float | None = None
    expected_s_trea: float | None = None

    def __post_init__(self) -> None:
        if not (self.effective_from <= self.reference_date <= self.effective_to):
            raise ValueError("Reporting perimeter approval is outside its effective dates")
        if not (self.entity and self.basis and self.approved_by and self.source):
            raise ValueError("Reporting perimeter requires an entity, basis, source and approval")
        if (
            len(self.currency) != 3
            or not self.currency.isascii()
            or not self.currency.isupper()
            or not self.currency.isalpha()
        ):
            raise ValueError("The signed reporting currency must be a three-letter ISO code")
        if any(
            value is not None and (not isfinite(value) or value < 0)
            for value in (self.expected_u_trea, self.expected_s_trea)
        ):
            raise ValueError("Approved TREA must be finite and nonnegative")
        if self.floor_adjustment is not None and not isfinite(self.floor_adjustment):
            raise ValueError("Approved floor adjustment must be finite")
        if self.previous_submission >= self.reference_date or self.history_years < 5:
            raise ValueError("Invalid reporting interval or historical observation window")
        if any(
            type(x) is not bool
            for x in (
                self.irb_permission,
                self.geography_required,
                self.ecai_mapping,
                self.annual_backtest_due,
            )
        ):
            raise ValueError(
                "Reporting scope requires explicit permission, geographic and mapping decisions"
            )
        if self.movements is not None:
            quarter_month = (self.reference_date.month - 4) % 12 + 1
            quarter_year = self.reference_date.year - (self.reference_date.month <= 3)
            last_quarter = date(
                quarter_year, quarter_month, calendar.monthrange(quarter_year, quarter_month)[1]
            )
            if self.previous_submission != last_quarter:
                raise ValueError(
                    "Quarterly movements require the immediately preceding quarter-end submission"
                )
        if self.ecai_mapping and not self.irb_permission:
            raise ValueError("Article 180(1)(f) mapping requires an IRB permission")

    def check_scope(self, reference_date: date, entity: str | None, basis: str | None) -> None:
        if (
            reference_date != self.reference_date
            or (entity is not None and self.entity != entity)
            or (basis is not None and self.basis != basis)
        ):
            raise ValueError(
                "Reporting evidence and calculation must share reference date, entity and consolidation basis"
            )

    def indicator_decisions(self) -> dict[str, bool]:
        """Approved filing decisions for this return, including explicit negatives."""
        if self.decisions is None:
            return {}
        decisions = {}
        fields = (
            "indicator",
            "filed",
            "rule",
            "decision_basis",
            "source",
            "approved_by",
            "effective_from",
            "effective_to",
        )
        records = (
            self.decisions
            if "nil_return" in self.decisions.columns
            else self.decisions.with_columns(pl.lit(False).alias("nil_return"))
        )
        for code, filed, rule, basis, source, approval, start, end, nil in (
            records.select(*fields, "nil_return").unique().iter_rows()
        ):
            if type(nil) is not bool or (nil and filed is not True):
                raise ValueError(
                    f"{code}: an explicit nil return requires a positive filing indicator"
                )
            if not isinstance(start, date) or not isinstance(end, date) or end < start:
                raise ValueError("Invalid filing decision effective dates")
            if not start <= self.reference_date <= end:
                continue
            if (
                not all(
                    isinstance(value, str) and value.strip()
                    for value in (code, rule, basis, source, approval)
                )
                or type(filed) is not bool
            ):
                raise ValueError(
                    "Filing decisions require a published indicator, decision, rule, supporting basis, source and approval"
                )
            if code in decisions:
                raise ValueError(f"{code}: competing effective filing decisions")
            decisions[code] = filed
        return decisions

    @classmethod
    def from_source(
        cls, response: object, override: ReportingEvidence | None
    ) -> ReportingEvidence | None:
        evidence = override or getattr(response, "reporting_evidence", None)
        reference = getattr(response, "reporting_date", None)
        if evidence is not None and isinstance(reference, date):
            evidence.check_scope(
                reference,
                getattr(response, "reporting_entity", None),
                getattr(response, "reporting_basis", None),
            )
        return evidence

    def write_snapshot(self, directory: Path) -> None:
        """Write a self-contained copy of the evidence used by this run."""
        manifest = {}
        ledgers = []
        for field in fields(self):
            value = getattr(self, field.name)
            if field.name in LEDGER_SCHEMAS:
                if value is not None:
                    value.write_parquet(directory / f"{field.name}.parquet")
                    ledgers.append(field.name)
            else:
                manifest[field.name] = value.isoformat() if isinstance(value, date) else value
        manifest["snapshot_ledgers"] = ledgers
        (directory / "perimeter.json").write_text(json.dumps(manifest), encoding="utf-8")

    @classmethod
    def from_directory(
        cls, directory: str | Path, *, data_format: str = "parquet"
    ) -> ReportingEvidence:
        """Read perimeter.json and optional named ledgers from one approved reporting snapshot."""
        directory = Path(directory)
        if data_format not in {"parquet", "csv"}:
            raise ValueError("Reporting ledgers must be Parquet or CSV")
        with (directory / "perimeter.json").open() as manifest:
            values = json.load(manifest)
        for key in ("reference_date", "previous_submission", "effective_from", "effective_to"):
            values[key] = date.fromisoformat(values[key])
        if values.get("mapped_models") is not None:
            values["mapped_models"] = tuple(values["mapped_models"])
        required_ledgers = set(values.pop("snapshot_ledgers", ()))
        for table, schema in LEDGER_SCHEMAS.items():
            file = directory / f"{table}.{data_format}"
            if file.exists():
                ledger = (
                    pl.read_parquet(file)
                    if data_format == "parquet"
                    else pl.read_csv(file, schema_overrides=schema, try_parse_dates=True)
                )
                if missing := set(schema) - set(ledger.columns):
                    raise ValueError(
                        f"{table}: missing reporting evidence columns {sorted(missing)}"
                    )
                values[table] = ledger.cast(pl.Schema(schema))
                required_ledgers.discard(table)
        if required_ledgers:
            raise ValueError(f"Missing reporting snapshot ledgers: {sorted(required_ledgers)}")
        return cls(**values)


def anniversary(day: date, years: int) -> date:
    year = day.year - years
    return day.replace(year=year, day=min(day.day, calendar.monthrange(year, day.month)[1]))
