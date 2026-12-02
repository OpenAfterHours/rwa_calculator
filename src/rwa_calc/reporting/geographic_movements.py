"""Quarterly defaults, write-offs and associated credit adjustments for OF 09.

Reporting Annex II 3.4.1 and 3.4.2 use immediate-obligor geography and
original class for the new-default exposure. Events carry their own original
classification so a disposal or a cure does not erase the flow.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from math import isfinite
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.corep.templates import (
    B31_C09_01_COLUMNS,
    B31_C09_01_ROWS,
    B31_C09_02_COLUMNS,
    B31_C09_02_ROWS,
)

if TYPE_CHECKING:
    from rwa_calc.reporting.evidence import ReportingEvidence


def apply_geographic_movements(
    sa: dict[str, pl.DataFrame], irb: dict[str, pl.DataFrame], evidence: ReportingEvidence
) -> tuple[dict[str, pl.DataFrame], dict[str, pl.DataFrame]]:
    if evidence.movements is None:
        return (_scope(sa, evidence.geography_required), _scope(irb, evidence.geography_required))
    fields = (
        "event_id",
        "exposure",
        "event_date",
        "kind",
        "amount",
        "country",
        "approach",
        "original_class",
    )
    # Identical deliveries are idempotent. Conflicting versions are not additive.
    rows = evidence.movements.select(fields).unique()
    if rows["event_id"].is_duplicated().any():
        raise ValueError("Conflicting geographic movements share an event_id")
    admitted = []
    types = {"default", "write_off", "credit_adjustment", "additional_value_adjustment"}
    for record in rows.iter_rows(named=True):
        if (
            not isinstance(record["event_date"], date)
            or not record["event_id"]
            or not record["exposure"]
        ):
            raise ValueError("A geographic movement requires an event ID, exposure and date")
        if not evidence.previous_submission < record["event_date"] <= evidence.reference_date:
            continue
        if (
            record["kind"] not in types
            or record["approach"] not in ("sa", "irb")
            or not record["country"]
            or record["country"] == "TOTAL"
            or record["amount"] is None
            or not isfinite(record["amount"])
            or record["amount"] < 0
        ):
            raise ValueError("Invalid geographic movement kind, country, approach or amount")
        admitted.append(record)
    by_exposure = {}
    for row in sorted(admitted, key=lambda x: (x["event_date"], x["event_id"])):
        if row["kind"] == "default":
            by_exposure.setdefault(row["exposure"], row["event_id"])
    outputs = []
    for approach, old, defs, columns in (
        ("sa", sa, B31_C09_01_ROWS, B31_C09_01_COLUMNS),
        ("irb", irb, B31_C09_02_ROWS, B31_C09_02_COLUMNS),
    ):
        measures = (
            ("0040", "0060", "0061", "0070") if approach == "sa" else ("0040", "0060", "0070")
        )
        keys = {r.exposure_class_value: r.ref for r in defs}
        figures = defaultdict(float)
        countries = set(old)
        # The published class order groups "of which" memo lines beneath their parent.
        parents = {}
        parent = None
        for item in defs:
            if item.name.startswith("  "):
                parents[item.ref] = parent
            else:
                parent = item.ref
        for row in admitted:
            if row["approach"] != approach:
                continue
            country = row["country"]
            if row["original_class"] not in keys or row["original_class"] is None:
                raise ValueError("Unknown geographic movement original exposure class")
            countries.update((country, "TOTAL"))
            kind = row["kind"]
            cols = []
            if kind == "default" and by_exposure[row["exposure"]] == row["event_id"]:
                cols.append("0040")
            if kind == "write_off":
                cols.append("0060")
            if (
                kind == "additional_value_adjustment"
                and approach == "sa"
                and row["event_date"] == evidence.reference_date
            ):
                cols.append("0061")
            if kind in ("write_off", "credit_adjustment") and row["exposure"] in by_exposure:
                cols.append("0070")
            for c in (country, "TOTAL"):
                ref = keys[row["original_class"]]
                for r in {ref, parents.get(ref, ref), keys[None]}:
                    for col in cols:
                        figures[(c, r, col)] += row["amount"]
        out = {}
        for country in sorted(countries):
            frame = old.get(country)
            if frame is None:
                frame = pl.DataFrame(
                    {"row_ref": [r.ref for r in defs], "row_name": [r.name for r in defs]}
                ).with_columns(pl.lit(None, pl.Float64).alias(c.ref) for c in columns)
            out[country] = frame.with_columns(
                pl.Series(
                    col,
                    [figures.get((country, ref, col), 0.0) for ref in frame["row_ref"]],
                    dtype=pl.Float64,
                )
                for col in measures
            )
        outputs.append(_scope(out, evidence.geography_required))
    return outputs[0], outputs[1]


def _scope(frames: dict[str, pl.DataFrame], breakdown: bool) -> dict[str, pl.DataFrame]:
    """Annex II paragraph 85: the total applies below the country threshold too."""
    return frames if breakdown else {key: frame for key, frame in frames.items() if key == "TOTAL"}
