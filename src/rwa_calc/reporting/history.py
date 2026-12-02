"""Opening IRB obligor cohorts, dated default events and effective ECAI mappings.

PRA reporting Annex II sections 3.3.7 and 3.3.8. Each annual numerator is
drawn from its own opening performing cohort, retaining obligors that exit.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import mean
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.corep.irb_sheets import B31_CLASS_SHEETS, sheet_key_expr
from rwa_calc.reporting.corep.templates import B31_C08_03_PD_RANGES
from rwa_calc.reporting.evidence import anniversary
from rwa_calc.reporting.pillar3.templates import CR6_PD_RANGES

if TYPE_CHECKING:
    from rwa_calc.reporting.evidence import ReportingEvidence

_SHEETS = {s.key: s for s in B31_CLASS_SHEETS}
_MEASURES = ("0010", "0020", "0030", "0040", "0050")


def backtesting_tables(
    evidence: ReportingEvidence, *, disclosure: bool = False, findings: list[str] | None = None
) -> tuple[dict[str, pl.DataFrame], dict[str, pl.DataFrame], dict[str, pl.DataFrame]]:
    """Build the fixed backtest and the separate range and rating-equivalent tables."""
    if not evidence.irb_permission or evidence.cohorts is None:
        return {}, {}, {}
    closing = evidence.reference_date
    openings = {
        anniversary(closing, n): anniversary(closing, n - 1)
        for n in range(1, evidence.history_years + 1)
    }
    prescribed = set(openings)
    confirmed = set()
    if evidence.observations is not None:
        coverage = evidence.observations.select(
            "period_start", "period_end", "complete", "source", "approved_by"
        ).unique()
        if coverage.select("period_start", "period_end").is_duplicated().any():
            raise ValueError("Competing sign-offs for an annual default observation")
        for start, end, complete, source, approval in coverage.iter_rows():
            if (
                not isinstance(start, date)
                or not isinstance(end, date)
                or end <= start
                or not source
                or not approval
                or type(complete) is not bool
            ):
                raise ValueError(
                    "Annual observations require dates, completeness, source and approval"
                )
            if complete and disclosure and end <= closing:
                if start != anniversary(end, 1) and end != anniversary(start, -1):
                    raise ValueError("An approved observed default rate must span one year")
                openings[start] = end
            if complete and openings.get(start) == end:
                confirmed.add(start)
    last_open = anniversary(closing, 1)
    if findings is not None and (len(confirmed) < len(openings) or evidence.defaults is None):
        findings.append(
            "OF 08.05: missing complete annual default observation coverage or event ledger"
        )
    events: dict[str, set[date]] = defaultdict(set)
    if evidence.defaults is not None:
        for obligor, when in evidence.defaults.select("obligor", "event_date").iter_rows():
            if not obligor or not isinstance(when, date):
                raise ValueError("Default event requires an obligor and event date")
            events[obligor].add(when)

    columns = (
        "opening_date",
        "obligor",
        "sheet",
        "model",
        "pd_pre",
        "pd_post",
        "opening_default",
        "grade",
    )
    cohorts = evidence.cohorts.select(columns).unique()
    # Multiple facilities can describe the same opening obligor. Different
    # snapshots for its grade or PD within one sheet/model are ambiguous.
    if cohorts.select("opening_date", "obligor", "sheet", "model").is_duplicated().any():
        raise ValueError("Conflicting opening history for one obligor, model and class")
    mappings = (
        []
        if not evidence.ecai_mapping or evidence.ratings is None
        else list(
            evidence.ratings.select(
                "model",
                "grade",
                "range_id",
                "pd_lower",
                "pd_upper",
                "agency",
                "rating",
                "effective_from",
                "effective_to",
            ).iter_rows(named=True)
        )
    )
    mapped_models = (
        set(evidence.mapped_models)
        if evidence.mapped_models is not None
        else {m["model"] for m in mappings}
    )
    maps_by_grade = defaultdict(list)
    for mapping in mappings:
        if (
            not all(mapping[field] for field in ("model", "grade", "range_id", "agency", "rating"))
            or not isinstance(mapping["effective_from"], date)
            or not isinstance(mapping["effective_to"], date)
            or mapping["effective_from"] > mapping["effective_to"]
            or mapping["pd_lower"] is None
            or mapping["pd_upper"] is None
            or not 0 <= mapping["pd_lower"] < mapping["pd_upper"] <= 1
        ):
            raise ValueError("Invalid ECAI range, external rating or approval interval")
        maps_by_grade[(mapping["model"], mapping["grade"])].append(mapping)
    # A missing grade-agency cross is not a blank rating equivalent. An explicit
    # nomination can identify an agency entirely absent from the grade feed.
    roster: dict[tuple[str, date], set[str]] = defaultdict(set)
    if evidence.nominations is not None and evidence.ecai_mapping:
        for record in evidence.nominations.select(
            "model", "agency", "effective_from", "effective_to", "source", "approved_by"
        ).iter_rows(named=True):
            if (
                not record["source"]
                or not record["approved_by"]
                or not record["model"]
                or not record["agency"]
                or not isinstance(record["effective_from"], date)
                or not isinstance(record["effective_to"], date)
                or record["effective_to"] < record["effective_from"]
            ):
                raise ValueError("Invalid ECAI nomination, approval or effective dates")
            for opened in openings:
                if record["effective_from"] <= opened <= record["effective_to"]:
                    roster[(record["model"], opened)].add(record["agency"])
    else:
        for record in mappings:
            for opened in openings:
                if record["effective_from"] <= opened <= record["effective_to"]:
                    roster[(record["model"], opened)].add(record["agency"])
    missing_equivalents = set()
    groups: dict[tuple[str, str, str, str], dict[date, dict[str, tuple[float, bool, bool]]]] = (
        defaultdict(lambda: defaultdict(dict))
    )
    equivalents = {}
    missing_mappings = set()
    for opened, obligor, sheet, model, pd_pre, pd_post, already, grade in cohorts.iter_rows():
        if opened not in openings:
            continue
        if (
            sheet not in _SHEETS
            or not obligor
            or not model
            or type(already) is not bool
            or pd_pre is None
            or pd_post is None
            or not (0 <= pd_pre <= 1 and 0 <= pd_post <= 1)
            or (already and pd_post != 1)
        ):
            raise ValueError("Invalid IRB opening cohort, PD or class")
        new = any(opened < dt <= openings[opened] for dt in events.get(obligor, ()))
        opening_pd = 1.0 if already else pd_pre
        bands = CR6_PD_RANGES if disclosure else B31_C08_03_PD_RANGES
        membership = [
            ("fixed", ref, label)
            for lower, upper, ref, label in bands
            if lower <= opening_pd < upper
        ]
        if disclosure:
            membership.append(("fixed", "18", "Total"))
        agency_mapping_required = model in mapped_models or (
            evidence.mapped_models is None and bool(roster.get((model, opened)))
        )
        mapped = [
            m
            for m in maps_by_grade[(model, grade)]
            if agency_mapping_required and m["effective_from"] <= opened <= m["effective_to"]
        ]
        if evidence.ecai_mapping and agency_mapping_required and not mapped:
            missing_mappings.add((model, grade, opened))
        if any(
            not (m["pd_lower"] <= opening_pd < m["pd_upper"] or opening_pd == m["pd_upper"] == 1)
            for m in mapped
        ):
            raise ValueError("Opening pre-floor PD is outside its approved mapped range")
        if agency_mapping_required:
            required = roster[(model, opened)]
            delivered = {m["agency"] for m in mapped}
            if delivered - required:
                raise ValueError(
                    f"{model}: supplied grade maps to an agency without an effective nomination"
                )
            missing_equivalents.update(
                (model, grade, agency, opened) for agency in required - delivered
            )
        ranges = {m["range_id"] for m in mapped}
        if len(ranges) > 1:
            raise ValueError("One opening grade maps to competing PD ranges")
        sheets = (sheet,) if disclosure else (sheet, _SHEETS[sheet].total)
        if ranges:
            key = ranges.pop()
            if not key:
                raise ValueError("A mapped internal PD range requires its firm identifier")
            membership.append(("mapped", key, key))
            if disclosure:
                membership.append(("mapped", "Total", "Total"))
            if opened == anniversary(closing, 1):
                for m in mapped:
                    for member_sheet in sheets:
                        address = (member_sheet, m["agency"], key)
                        if address in equivalents and equivalents[address] != m["rating"]:
                            raise ValueError(
                                "Competing external equivalents for one range and agency"
                            )
                        equivalents[address] = m["rating"]
        for family, ref, label in membership:
            for member_sheet in sheets:
                k = (family, member_sheet, ref, label)
                members = groups[k][opened]
                values = (pd_post, already, new and not already)
                if obligor in members and members[obligor] != values:
                    raise ValueError(
                        "Distinct opening PDs for the same obligor in a reported bucket"
                    )
                members[obligor] = values
    if missing_equivalents and findings is not None:
        for model, grade, agency, opened in sorted(missing_equivalents):
            findings.append(
                f"OF 08.05.1: no external equivalent for {model}/{grade}/{agency} on {opened}"
            )
    if missing_mappings and findings is not None:
        findings.append(
            f"OF 08.05.1: {len(missing_mappings)} opening model/grade/date combinations lack effective mapping evidence"
        )
    fixed = defaultdict(list)
    graded = defaultdict(list)
    for (family, sheet, ref, label), years in sorted(groups.items()):
        members = years.get(anniversary(closing, 1))
        if not members:
            continue
        period_rates = {}
        for opened in openings:
            cohort = years.get(opened, {})
            performing = sum(not already for _, already, _ in cohort.values())
            if performing and evidence.defaults is not None and opened in confirmed:
                period_rates[opened] = sum(new for _, _, new in cohort.values()) / performing
        performing = sum(not already for _, already, _ in members.values())
        defaults = (
            sum(new for _, _, new in members.values())
            if evidence.defaults is not None and last_open in confirmed
            else None
        )
        row = {
            "row_ref": ref,
            "row_name": label,
            "0010": mean(pd for pd, _, _ in members.values()),
            "0020": float(len(members)),
            "0030": None if defaults is None else float(defaults),
            "0040": None if defaults is None or not performing else defaults / performing,
            "0050": mean(period_rates[dt] for dt in prescribed)
            if prescribed <= period_rates.keys()
            else None,
        }
        if disclosure:
            mean_default_pd = [pd for pd, _, new in members.values() if new]
            row = {
                "row_ref": ref,
                "row_name": label,
                "a": sheet,
                "b": label,
                "c": row["0020"],
                "d": row["0030"],
                "e": mean(period_rates.values()) * 100 if period_rates else None,
                "f": None,
                "g": mean(mean_default_pd) * 100
                if mean_default_pd and defaults is not None
                else None,
                "h": row["0050"] * 100 if row["0050"] is not None else None,
            }
        if family == "fixed":
            fixed[sheet].append(row)
        else:
            graded[sheet].append({**row, "0005": ref})
    agencies = defaultdict(list)
    for (sheet, agency, ref), rating in sorted(equivalents.items()):
        agencies[f"{sheet}|{agency}"].append(
            {"row_ref": ref, "row_name": ref, "0005": ref, "0006": rating}
        )

    if findings is not None and any(
        row["0050"] is None
        for rows in fixed.values()
        for row in rows
        if "0050" in row and row["0040"] is not None
    ):
        findings.append(
            f"OF 08.05: fewer than {len(openings)} valid annual observations for at least one reported PD range"
        )

    def frames(rows):
        return {
            key: pl.from_dicts(
                values,
                schema_overrides={
                    col: pl.Float64
                    for col in (*_MEASURES, "c", "d", "e", "f", "g", "h")
                    if col in values[0]
                },
            )
            for key, values in rows.items()
        }

    return frames(fixed), frames(graded), frames(agencies)


def disclosure_backtests(
    evidence: ReportingEvidence,
    closing_cr9: dict[str, pl.DataFrame],
    closing: pl.LazyFrame | None = None,
    findings: list[str] | None = None,
) -> tuple[dict[str, pl.DataFrame], dict[str, pl.DataFrame]]:
    """UKB CR9/9.1 use percentage points and opening class/PD bands.

    Column f is the exposure-weighted PD at disclosure (CR6). Only that
    measure is read from the closing exposure ledger.
    """
    fixed, graded, agencies = backtesting_tables(evidence, disclosure=True, findings=findings)
    replacements = {
        "corporate_non_sme": "corporate_other_non_sme",
        "retail_residential_re": "retail_rre",
        "retail_commercial_re": "retail_cre",
        "specialised_lending_firb": "specialised_lending",
    }

    def key_for(sheet):
        if sheet not in _SHEETS:
            return sheet
        leaf, _, _ = sheet.rpartition("_")
        for old, new in replacements.items():
            leaf = leaf.replace(old, new)
        return f"{_SHEETS[sheet].approach} - {leaf}"

    regular = dict(closing_cr9)
    for sheet, frame in fixed.items():
        key = key_for(sheet)
        if key in closing_cr9:
            current = closing_cr9[key]
            remaining = current.join(frame.select("row_ref"), on="row_ref", how="anti")
            frame = frame.drop("f").join(
                current.select("row_ref", "f"), on="row_ref", how="left", validate="1:1"
            )
            frame = pl.concat([frame, remaining.select(frame.columns)], how="vertical_relaxed")
        regular[key] = frame
    mapped = {}
    weighted = _closing_mapped_pds(evidence, closing)
    for sheet, frame in graded.items():
        equivalents = {
            pair.partition("|")[2]: values
            for pair, values in agencies.items()
            if pair.partition("|")[0] == sheet
        }
        for agency, values in sorted(equivalents.items()):
            frame = frame.join(
                values.select("0005", pl.col("0006").alias(f"ecai_{agency}")),
                on="0005",
                how="left",
                validate="1:1",
            )
        frame = frame.with_columns(
            pl.Series("f", [weighted.get((sheet, ref)) for ref in frame["0005"]], dtype=pl.Float64)
        ).drop("0005")
        mapped[key_for(sheet)] = frame
    return regular, mapped


def _closing_mapped_pds(
    evidence: ReportingEvidence, closing: pl.LazyFrame | None
) -> dict[tuple[str, str], float]:
    """UKB CR9.1 f uses the CR6 closing EAD/PD for the mapped estimates only."""
    if closing is None or evidence.ratings is None or not evidence.ecai_mapping:
        return {}
    cols = set(closing.collect_schema().names())
    required = {
        "model_id",
        "internal_rating_grade",
        "reporting_ead",
        "reporting_class_origin",
        "reporting_approach_origin",
    }
    if not required <= cols or not ({"pd_floored", "pd"} & cols):
        return {}
    pd = "pd_floored" if "pd_floored" in cols else "pd"
    mapping = (
        evidence.ratings.filter(
            pl.lit(evidence.reference_date).is_between("effective_from", "effective_to")
        )
        .select(
            pl.col("model").alias("model_id"),
            pl.col("grade").alias("internal_rating_grade"),
            "range_id",
        )
        .unique()
    )
    if evidence.mapped_models is not None:
        mapping = mapping.filter(pl.col("model_id").is_in(evidence.mapped_models))
    book = closing.filter(
        pl.col("reporting_approach_origin").is_in(["advanced_irb", "foundation_irb"])
    )
    if "risk_type" in cols:
        book = book.filter(~pl.col("risk_type").fill_null("").str.starts_with("ccr"))
    legs = (
        book.with_columns(
            sheet_key_expr(
                cols, pl.col("reporting_approach_origin"), pl.col("reporting_class_origin")
            ).alias("sheet")
        )
        .select(
            "sheet",
            "model_id",
            "internal_rating_grade",
            pl.col(pd).alias("pd"),
            pl.col("reporting_ead").alias("ead"),
        )
        .collect()
        .join(mapping, on=["model_id", "internal_rating_grade"], how="inner", validate="m:1")
    )
    legs = legs.filter(pl.col("pd").is_not_null() & pl.col("ead").is_not_null())
    by = (
        pl.concat([legs, legs.with_columns(pl.lit("Total").alias("range_id"))])
        .group_by("sheet", "range_id")
        .agg((pl.col("pd") * pl.col("ead")).sum().alias("weighted"), pl.col("ead").sum())
    )
    return {
        (sheet, band): 100 * weighted / ead
        for sheet, band, weighted, ead in by.iter_rows()
        if ead > 0
    }
