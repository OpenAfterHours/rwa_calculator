"""PRA001 Annex II OF07 c0230/c0235, assessment availability after substitution."""

from __future__ import annotations

import polars as pl
from watchfire import cites

from rwa_calc.reporting.corep.c07_sheet_scope import art112_sheet_key_expr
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
    # SA-CCR and FCCM both seal the counterparty's own external CQS on their
    # netting-set row. A security's rating used for an SFT haircut is separate.
    supported = (
        cls.is_in(["corporate", "corporate_sme", "institution", "central_govt_central_bank"])
        & pl.col("exposure_type").is_in(
            ["loan", "facility", "facility_undrawn", "contingent", "ccr_netting_set"]
        )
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
        outside_scope = frame.select(
            art112_sheet_key_expr("reporting_class").is_in(ECAI_EXCLUDED_SHEETS).fill_null(False)
        ).to_series()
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
