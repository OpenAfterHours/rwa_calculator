"""Reconcile externally calculated firm risks with the credit engine on the reporting basis."""

from __future__ import annotations

from math import isclose, isfinite
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from rwa_calc.reporting.evidence import ReportingEvidence

# Non-credit risk components with an explicit row in OF 02.00. Settlement is
# in "Other" on OF 02.01. Credit, CCR, CVA and securitisation belong to the
# credit-engine streams and cannot be submitted a second time here.
_EXTERNAL_RISKS = {
    "settlement": ("0490", "0070"),
    "market": ("0520", "0050"),
    "operational": ("0590", "0060"),
}


def signed_risk_sources(evidence: ReportingEvidence) -> pl.DataFrame | None:
    """Re-use the renderer’s validation and row keys for drill-down."""
    records = evidence.contributors
    if records is None or records.is_empty():
        return None
    _signed_amounts(evidence, records, [], "OF 02")
    return records.select(
        "risk",
        "reference_date",
        "entity",
        "basis",
        "source",
        "approved_by",
        "own_modelled",
        "own_standardised",
        "standardised_floor",
        *[
            pl.col("risk")
            .replace_strict({risk: refs[i] for risk, refs in _EXTERNAL_RISKS.items()})
            .alias(label)
            for i, label in enumerate(("own_row", "floor_row"))
        ],
    )


def apply_external_contributions(
    own: pl.DataFrame | None,
    floor: pl.DataFrame | None,
    evidence: ReportingEvidence,
    errors: list[str],
) -> tuple[pl.DataFrame | None, pl.DataFrame | None]:
    records = evidence.contributors
    if records is None:
        errors.append("OF 02: signed external risk contributions or explicit nil unavailable")
    if own is None or records is None:
        return own, floor
    signed = _signed_amounts(evidence, records, errors, "OF 02")
    adds = {_EXTERNAL_RISKS[risk][0]: amounts for risk, amounts in signed.items()}
    for row in adds:
        if own.filter(pl.col("row_ref") == row)["0010"].item() not in (None, 0):
            raise ValueError(f"{row}: external risk already included by the engine")

    def get(frame, ref, col):
        return frame.filter(pl.col("row_ref") == ref)[col].item()

    totals = tuple(sum(amount[i] for amount in adds.values()) for i in range(3))
    model, sa, sta = totals
    modifications: dict[tuple[str, str], float | None] = {
        (row, "0010"): v[0] + v[1] for row, v in adds.items()
    }
    if "0520" in adds:
        modifications[("0520", "0020")] = adds["0520"][2]
    new_own = (get(own, "0010", "0010") or 0.0) + model + sa
    modifications[("0010", "0010")] = new_own
    if floor is not None:
        floor_updates = {}
        for row, ofrow in _EXTERNAL_RISKS.values():
            if row in adds:
                m, s, f = adds[row]
                for col, v in zip(("0010", "0020", "0030", "0040"), (m, s, m + s, f), strict=True):
                    floor_updates[(ofrow, col)] = (get(floor, ofrow, col) or 0.0) + v
        for col, v in zip(
            ("0010", "0020", "0030", "0040"), (model, sa, model + sa, sta), strict=True
        ):
            floor_updates[("0080", col)] = (get(floor, "0080", col) or 0.0) + v
        floor = _cells(floor, floor_updates)
        new_standardised = get(floor, "0080", "0040")
        if evidence.expected_s_trea is not None and not isclose(
            new_standardised, evidence.expected_s_trea, rel_tol=0, abs_tol=0.01
        ):
            raise ValueError("Approved firm S-TREA does not reconcile to the same-basis components")
        multiplier = get(own, "0035", "0030")
        if multiplier is not None and (model + sa or sta):
            adjustment = evidence.floor_adjustment
            calculated = None if adjustment is None else multiplier * new_standardised + adjustment
            modifications.update(
                {
                    ("0036", "0030"): adjustment,
                    ("0010", "0030"): calculated,
                    ("0034", "0030"): None if calculated is None else float(calculated >= new_own),
                }
            )
            if adjustment is None:
                errors.append("OF 02: signed firm-wide OF-ADJ required for external contributions")
    if floor is None and evidence.expected_s_trea is not None:
        errors.append("OF 02: signed firm S-TREA has no calculated same-basis comparison")
    if evidence.expected_u_trea is None or (floor is not None and evidence.expected_s_trea is None):
        errors.append(
            "OF 02: independent approved firm U-TREA and, where applicable, S-TREA reconciliation unavailable"
        )
    if evidence.expected_u_trea is not None and not isclose(
        new_own, evidence.expected_u_trea, rel_tol=0, abs_tol=0.01
    ):
        raise ValueError("Approved firm U-TREA does not reconcile to the same-basis components")
    return _cells(own, modifications), floor


def apply_disclosed_contributions(
    cms: pl.DataFrame, evidence: ReportingEvidence, errors: list[str]
) -> pl.DataFrame:
    """Add the same approved money to the risk rows and grand total in UKB CMS1."""
    if evidence.contributors is None:
        return cms
    amounts = _signed_amounts(evidence, evidence.contributors, errors, "UKB CMS1")
    updates = {}
    totals = [0.0, 0.0, 0.0, 0.0]
    for risk, (model, sa, sta) in amounts.items():
        ref = _EXTERNAL_RISKS[risk][1]
        previous = cms.filter(pl.col("row_ref") == ref).row(0, named=True)
        for i, (col, value) in enumerate(
            zip(("a", "b", "c", "d"), (model, sa, model + sa, sta), strict=True)
        ):
            updates[(ref, col)] = (previous[col] or 0.0) + value
            totals[i] += value
    base = cms.filter(pl.col("row_ref") == "0080").row(0, named=True)
    for col, value in zip(("a", "b", "c", "d"), totals, strict=True):
        updates[("0080", col)] = (base[col] or 0.0) + value
    for col, approved in (("c", evidence.expected_u_trea), ("d", evidence.expected_s_trea)):
        if approved is None:
            errors.append(f"UKB CMS1: missing independent approval for total column {col}")
        elif not isclose(updates[("0080", col)], approved, rel_tol=0, abs_tol=0.01):
            raise ValueError(f"Approved firm TREA does not reconcile to CMS1 column {col}")
    return _cells(cms, updates)


def _signed_amounts(
    evidence: ReportingEvidence, records: pl.DataFrame, errors: list[str], label: str
) -> dict[str, tuple[float, float, float]]:
    adds = {}
    seen = set()
    fields = (
        "risk",
        "reference_date",
        "entity",
        "basis",
        "source",
        "approved_by",
        "own_modelled",
        "own_standardised",
        "standardised_floor",
    )
    for risk, dt, entity, basis, source, approval, model, sa, sta in records.select(
        fields
    ).iter_rows():
        if (
            (dt, entity, basis) != (evidence.reference_date, evidence.entity, evidence.basis)
            or not source
            or not approval
        ):
            raise ValueError(
                f"{risk}: contribution date, entity, basis and sign-off must match the reporting scope"
            )
        if (
            risk not in _EXTERNAL_RISKS
            or risk in seen
            or any(v is None or not isfinite(v) or v < 0 for v in (model, sa, sta))
        ):
            raise ValueError(
                f"{risk}: duplicate or unsupported external contribution, or invalid RWA"
            )
        seen.add(risk)
        adds[risk] = (model, sa, sta)
    if set(seen) != set(_EXTERNAL_RISKS):
        errors.append(
            f"{label}: missing signed external risk or explicit nil: "
            + ", ".join(sorted(set(_EXTERNAL_RISKS) - seen))
        )

    return adds


def _cells(frame, updates):
    return frame.with_columns(
        pl.Series(
            col,
            [
                updates.get((row, col), old)
                for row, old in zip(frame["row_ref"], frame[col], strict=True)
            ],
            dtype=pl.Float64,
        )
        for col in {key[1] for key in updates}
    )
