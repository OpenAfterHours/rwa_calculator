"""PRA001 Annex II pp. 86–87, assessment availability for OF07 lending RWEA."""

from __future__ import annotations

import polars as pl
from watchfire import cites

from rwa_calc.reporting.corep.templates import C07_00_SA_SHEET_MAP
from rwa_calc.reporting.kernel.columns import own_rwea

# Annex II pp. 86–87 lists Art. 112(1)(a–d, f, g, l, o, q). These are the
# other represented class sheets. An unknown class still requires investigation.
ECAI_EXCLUDED_SHEETS = frozenset(
    {
        "international_organisation",
        "retail",
        "real_estate",
        "defaulted",
        "high_risk",
        "equity",
    }
)


@cites("PS1/26 Art. 112")
def lending_assessments(frame: pl.DataFrame) -> pl.DataFrame:
    """Resolve the post-CRM ECAI split when this book's lending evidence is complete.

    A central government's assessment can price another borrower. An issue-specific
    short-term assessment can also spill over to another facility. Neither proves
    that the second borrower or instrument has an assessment of its own. Leave the
    determinants empty if a leg still needs attribution. OF07 adds class sheets
    into its Total, so reporting only the known legs would misstate that Total.
    """
    required = {
        "reporting_class",
        "exposure_type",
        "external_cqs",
        "exposure_security_cqs",
        "cp_institution_cqs",
        "cp_sovereign_cqs",
        "has_short_term_ecai",
    }
    if not required.issubset(frame.columns) or frame.is_empty():
        return frame

    def flag(name: str) -> pl.Expr:
        return pl.col(name).fill_null(False) if name in frame.columns else pl.lit(False)

    cls = pl.col("reporting_class")
    own = pl.coalesce(
        "external_cqs",
        pl.when(cls == "institution").then(pl.col("cp_institution_cqs")),
    )
    supported = (
        cls.is_in(["corporate", "corporate_sme", "institution", "central_govt_central_bank"])
        & pl.col("exposure_type").is_in(["loan", "facility", "facility_undrawn", "contingent"])
        & ~flag("fcsm_substitution_applied")
        & pl.col("exposure_security_cqs").is_null()
    )
    # The rating belongs to the provider only on a leg whose protection was used.
    # An unrated provider may take its weight from another source, which needs its
    # own evidence before this helper can report an assessment basis for the leg.
    provider = pl.col("guarantor_cqs") if "guarantor_cqs" in frame.columns else pl.lit(None)
    assessment = (
        pl.when(~supported.fill_null(False))
        .then(None)
        .when(flag("is_guarantee_beneficial"))
        .then(pl.when(provider.is_between(1, 6)).then(True))
        .when(own.is_between(1, 6))
        .then(True)
        .when(
            flag("has_short_term_ecai")
            | ((cls == "central_govt_central_bank") & pl.col("cp_sovereign_cqs").is_not_null())
        )
        .then(None)
        .otherwise(False)
        .alias("c07_rated")
    )
    resolved = frame.select(assessment).to_series()
    if resolved.null_count():
        outside_scope = (
            frame["reporting_class"]
            .replace(C07_00_SA_SHEET_MAP)
            .is_in(ECAI_EXCLUDED_SHEETS)
            .fill_null(False)
        )
        if outside_scope.all():
            return frame
        unresolved = resolved.is_null() & ~outside_scope
        # An unresolved assessment contributes to neither monetary subtotal when
        # its reported own-approach RWEA is exactly zero. Keep its flag null.
        rwa = own_rwea(set(frame.columns), "rwa_final", "rwa_post_factor", "rwa")
        if rwa is not None:
            unresolved = unresolved & frame[rwa].ne(0).fill_null(True)
        if unresolved.any():
            return frame
    return frame.with_columns(resolved)
