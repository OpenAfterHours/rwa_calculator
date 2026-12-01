"""OF 08.02 grade identities and per-sheet row identifiers (PRA Annex II §3.3.4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.corep.c08_sheets import BASIS
from rwa_calc.reporting.corep.crm_substitution import IRB_BLOCK_COL, IRB_UNFUNDED_COL

if TYPE_CHECKING:
    from rwa_calc.reporting.plans import SheetPlan

MISSING_GRADE = "Unassigned"
DEFAULT_GRADE = "Default (100%)"
CCF_COLUMNS = {
    "0101": "0031",
    "0102": "0032",
    "0103": "0001",
    "0104": "0033",
    "0105": "0034",
    "0106": "0035",
}


def assigned_grades(data: pl.DataFrame) -> tuple[list[str], pl.DataFrame]:
    """Identify both parties' model/grade and pre-floor PD on each reporting leg.

    A substituted leg changes grade even when the protection provider sits in
    the same exposure class as the borrower. A missing provider grade stays
    identifiable as a data gap even when the borrower has a grade.
    """
    cols = set(data.columns)
    pd = pl.coalesce(
        pl.selectors.by_name("pd", require_all=False),
        pl.selectors.by_name("internal_pd", require_all=False),
        pl.lit(None, dtype=pl.Float64),
    )
    default = pl.col("c08_defaulted") if "c08_defaulted" in cols else pd.eq_missing(1.0)
    dest_pd = pl.coalesce(
        pl.selectors.by_name("reporting_pd_post_crm_pre_floor", require_all=False),
        pl.selectors.by_name("guarantor_pd", require_all=False),
        pl.lit(None, dtype=pl.Float64),
    )
    migrated = ~pl.col(BASIS.basis_origin) & pl.col(BASIS.basis_post)
    if {IRB_UNFUNDED_COL, "post_crm_exposure_class_guaranteed"} <= cols:
        migrated |= (pl.col(IRB_UNFUNDED_COL).fill_null(0) > 0) & pl.col(
            "post_crm_exposure_class_guaranteed"
        ).is_not_null()
    origin = _grade(cols, "cp_internal_rating_grade", "cp_grade_model_id", default)
    # The published default grade is the exact 100% endpoint; a near-default
    # provider retains its own grade. Null is not evidence of default.
    provider = _grade(
        cols, "guarantor_internal_grade", "guarantor_grade_model_id", dest_pd.eq_missing(1.0)
    )
    keyed = data.with_columns(
        origin.alias("c08_02_key"),
        pl.when(migrated).then(provider).otherwise(origin).alias("c08_02_key_post"),
        pl.when(default).then(1.0).otherwise(pd).alias("c08_grade_pd"),
        pl.when(migrated)
        .then(dest_pd)
        .when(default)
        .then(1.0)
        .otherwise(pd)
        .alias("c08_grade_pd_post"),
        (
            pl.when(migrated).then(pl.col(IRB_UNFUNDED_COL)).otherwise(0.0)
            if IRB_UNFUNDED_COL in cols
            else pl.lit(0.0)
        ).alias("c08_grade_inflow"),
    )
    if "reporting_gross_off_bs" in cols:
        outflow = pl.col(IRB_BLOCK_COL).fill_null(0.0) if IRB_BLOCK_COL in cols else pl.lit(0.0)
        keyed = keyed.with_columns(
            pl.when(pl.col("reporting_gross_off_bs").is_not_null())
            .then(pl.col("reporting_gross_off_bs") - outflow + pl.col("c08_grade_inflow"))
            .otherwise(0.0)
            .alias("c08_grade_off_net")
        )
    labels = grade_order(keyed)
    return list(labels), keyed


def grade_order(data: pl.DataFrame) -> dict[str, float | None]:
    """Assigned pre-floor PD defines order; defaults follow the performing grades."""
    populations = []
    for key, pd, basis in (
        ("c08_02_key", "c08_grade_pd", BASIS.basis_origin),
        ("c08_02_key_post", "c08_grade_pd_post", BASIS.basis_post),
    ):
        populations.append(
            data.filter(pl.col(basis)).select(pl.col(key).alias("key"), pl.col(pd).alias("pd"))
        )
    ranks = (
        pl.concat(populations)
        .group_by("key")
        .agg(pl.col("pd").min())
        .sort("pd", "key", nulls_last=True)
    )
    return dict(ranks.iter_rows())


def number_grades(
    sheets: dict[str, pl.DataFrame], plans: dict[str, SheetPlan], errors: list[str]
) -> dict[str, pl.DataFrame]:
    """Number the eligible rows after each class/approach and total have been built."""
    orders = {sheet: grade_order(plan.frame) for sheet, plan in plans.items()}
    for sheet, frame in sheets.items():
        if sheet in orders:
            ranks = orders[sheet]
        else:
            airb = sheet == "total_airb"
            ranks = {}
            for name, members in orders.items():
                if name.endswith("_airb") == airb:
                    for key, pd in members.items():
                        if pd is not None:
                            ranks[key] = min(ranks.get(key, pd), pd)
        ordered = sorted(
            (pd, grade)
            for grade in frame["row_ref"]
            if grade != MISSING_GRADE and (pd := ranks.get(grade)) is not None
        )
        identifiers = {grade: i for i, (_, grade) in enumerate(ordered, 1)}
        frame = frame.with_columns(
            pl.col("row_ref")
            .replace_strict(identifiers, default=None, return_dtype=pl.Int64)
            .alias("0005")
        )
        if frame["0005"].null_count():
            errors.append(
                f"OF08.02 {sheet}: grade or pre-floor PD missing; the affected exposure cannot be filed."
            )
        sheets[sheet] = frame.sort("0005", nulls_last=True)
    return sheets


def _grade(cols: set[str], grade: str, model: str, default: pl.Expr) -> pl.Expr:
    name = pl.col(grade).str.strip_chars() if grade in cols else pl.lit(None, dtype=pl.String)
    scale = pl.col(model) if model in cols else pl.lit(None, dtype=pl.String)
    # A model identifies its own scale. Equal grade names on two model scales
    # are distinct on a total or class sheet; JSON escapes punctuation in either.
    label = pl.when(default).then(pl.lit(DEFAULT_GRADE)).otherwise(name)
    return (
        pl.when(label.is_null() | (label == ""))
        .then(pl.lit(MISSING_GRADE))
        .when(scale.is_not_null())
        .then(pl.struct(scale.alias("model"), label.alias("grade")).struct.json_encode())
        .otherwise(label)
    )
