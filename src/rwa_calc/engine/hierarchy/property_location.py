"""
Property location for the PS1/26 Art. 154(4A)(b) UK residential mortgage floor.

Pipeline position:
    Loader -> HierarchyResolver [unify -> FX -> property location -> LTV ->
    property coverage] -> Classifier -> CRMProcessor -> IRB post-model adjustments
    Sub-module of the hierarchy stage package, called by ``resolver``.

Key responsibilities:
- Reduce the collateral rows' ``property_country_code`` to one per-exposure
  boolean, ``re_collateral_residential_non_uk_only`` (named once in
  ``contracts/edges.py``). The IRB post-model adjustments read it to keep the 10%
  mortgage RWEA floor off an exposure that is not "secured by UK residential
  immovable property" (``engine/irb/adjustments.py``).
- True only on POSITIVE evidence, and only where nothing that is, or may be, UK
  residential property secures the exposure. The two halves are read on
  DIFFERENT populations, and each difference errs toward keeping the floor on:

  * What KEEPS THE FLOOR ON is read wide, on every route by which the CRM stage
    attaches real estate to an exposure. That is any possibly-residential
    real-estate row located in the UK or not located at all, reached:
    through its own beneficiary or any ``collateral_links`` edge; pledged to
    the exposure, to ANY ancestor facility or to the counterparty; and under
    any ``REAL_ESTATE_COLLATERAL_TYPES`` alias. It also covers a possibly-
    residential property described only on the exposure's own row (a
    ``property_type`` that is not commercial, or an ``ltv`` with no type),
    which carries no location.
  * What RELEASES THE FLOOR is read narrow, on the hierarchy's property-coverage
    path only: a ``real_estate`` row positively located outside the UK and
    pledged, through its own beneficiary, to the exposure, its immediate parent
    facility or its counterparty. "Positively located" means an officially
    assigned ISO 3166-1 alpha-2 code other than ``GB``
    (``data/schemas.py::ISO_3166_1_ALPHA2_ASSIGNED``); a placeholder such as
    ``ZZ`` / ``XX`` or a user-assigned code is an unknown location.

  This separation is deliberate. The carrier used to ride the property-coverage
  aggregate in ``enrich.py`` and so inherited that sibling's narrower idea of
  "secured by". A UK property linked through ``collateral_links``, pledged to a
  grandparent facility, or typed ``rre`` then went unseen beside a direct non-UK
  pledge, and the floor was released on an exposure the CRM itself counted as
  secured by UK property (review F1, 2026-11-24). Review round 3 closed two
  more ways an unknown location released the floor: a correctly shaped
  placeholder code (F1) and an LTV-only loan row (F2).

References:
- PRA PS1/26 Art. 154(4A)(b): the 10% RWEA floor for non-defaulted retail
  exposures secured by UK residential immovable property
- CRR Art. 230-231: one collateral item pledged to several beneficiaries
  (``collateral_links``)
"""

from __future__ import annotations

import logging

import polars as pl
from watchfire import cites

from rwa_calc.contracts.edges import NON_UK_RESIDENTIAL_SECURITY_COL
from rwa_calc.data.schemas import ISO_3166_1_ALPHA2_ASSIGNED, REAL_ESTATE_COLLATERAL_TYPES
from rwa_calc.engine.kernels.allocation import beneficiary_level_expr
from rwa_calc.engine.utils import has_required_columns

logger = logging.getLogger(__name__)


@cites("PS1/26, paragraph 154")
def derive_property_location_security(
    exposures: pl.LazyFrame,
    collateral: pl.LazyFrame | None,
    collateral_links: pl.LazyFrame | None = None,
) -> pl.LazyFrame:
    """Add ``re_collateral_residential_non_uk_only`` to the unified exposure frame.

    PS1/26 Art. 154(4A)(b) floors "non-defaulted exposures which are retail
    exposures secured by UK residential immovable property". The carrier is True
    only where some possibly-residential property securing the exposure is
    positively located outside the UK AND no property securing it is, or may be,
    UK residential property. The module docstring sets out the two populations.

    A property is "possibly residential" unless its ``property_type`` is
    commercial: a null type counts, because an untyped property may be the UK
    residential property the article names. A location is evidence only when it
    is an officially assigned non-GB code (:func:`_located_outside_uk_expr`), so
    null, ``GB``/``UK``, malformed values and placeholders (``ZZ``, ``XX``) all
    keep the floor on.

    Property data on the exposure's own row describes a property with no
    location: a ``property_type`` that is not commercial, or an ``ltv`` with no
    ``property_type`` (LOAN_SCHEMA carries both for property data supplied
    without a collateral row, and ``classify/re_evidence.py`` reads either as
    evidence of property security; an untyped property may be residential). It
    keeps the floor on unless a possibly-residential real-estate row is pledged
    to the exposure ITSELF, through its own beneficiary or a link. In that case
    the two are read as one property: the engine's LTV lookup lets the
    collateral row's attributes stand for the loan's. That reading of the loan row
    is why this runs BEFORE ``add_collateral_ltv``, which overwrites the loan
    row's ``property_type`` and ``ltv``.

    Every input is a flag, never a value: a facility's undrawn headroom row is
    allocated no collateral value, but it is secured by its facility's property
    all the same.

    Args:
        exposures: Unified exposures carrying ``exposure_reference``,
            ``parent_facility_reference``, ``ancestor_facilities`` (``unify``),
            ``counterparty_reference`` and the loan row's own ``property_type``
            and ``ltv``.
        collateral: Sealed collateral (``property_country_code`` included).
            Absent, or without its beneficiary columns, the carrier is False.
        collateral_links: Optional sealed M:N links. Each link's beneficiary is
            secured by the linked item, whether or not the CRM's split gives it
            a slice, and whether or not splitting is enabled (conservative).

    Returns:
        ``exposures`` with ``re_collateral_residential_non_uk_only`` (Boolean,
        never null) added.
    """
    collateral_columns = {
        "collateral_reference",
        "collateral_type",
        "property_type",
        "property_country_code",
        "beneficiary_type",
        "beneficiary_reference",
    }
    if not has_required_columns(collateral, collateral_columns):
        return exposures.with_columns(pl.lit(False).alias(NON_UK_RESIDENTIAL_SECURITY_COL))

    properties = _possibly_residential_properties(collateral)
    routes = [
        properties.select(
            beneficiary_level_expr(unknown="direct").alias("_level"),
            pl.col("beneficiary_reference").alias("_ref"),
            "_keeps_floor",
            "_releases_floor",
        )
    ]
    link_columns = {"collateral_reference", "beneficiary_type", "beneficiary_reference"}
    if has_required_columns(collateral_links, link_columns):
        routes.append(_linked_routes(collateral_links, properties))

    hits = _hits_per_exposure(exposures, pl.concat(routes, how="vertical"))
    loan_property_type = pl.col("property_type").cast(pl.String)
    loan_row_property = (
        loan_property_type.is_not_null() & (loan_property_type.str.to_lowercase() != "commercial")
    ) | (loan_property_type.is_null() & pl.col("ltv").is_not_null())
    unlocated_loan_row_property = loan_row_property & ~pl.col("_pledged_directly").eq_missing(True)
    return (
        exposures.join(hits, on="exposure_reference", how="left")
        .with_columns(
            (
                pl.col("_releases_floor").eq_missing(True)
                & ~pl.col("_keeps_floor").eq_missing(True)
                & ~unlocated_loan_row_property
            ).alias(NON_UK_RESIDENTIAL_SECURITY_COL)
        )
        .drop("_keeps_floor", "_releases_floor", "_pledged_directly")
    )


def _possibly_residential_properties(collateral: pl.LazyFrame) -> pl.LazyFrame:
    """The possibly-residential real-estate rows, each flagged for both halves.

    ``_keeps_floor`` is every such row not positively located outside the UK,
    under any real-estate alias. ``_releases_floor`` is a ``real_estate`` row
    positively located outside the UK, the property-coverage path's type.
    """
    collateral_type = pl.col("collateral_type").cast(pl.String).str.to_lowercase()
    possibly_residential = collateral_type.is_in(REAL_ESTATE_COLLATERAL_TYPES) & (
        _possibly_residential_expr()
    )
    located_outside_uk = _located_outside_uk_expr()
    return collateral.filter(possibly_residential).select(
        pl.col("collateral_reference").cast(pl.String),
        "beneficiary_type",
        pl.col("beneficiary_reference").cast(pl.String),
        (~located_outside_uk).alias("_keeps_floor"),
        ((collateral_type == "real_estate") & located_outside_uk).alias("_releases_floor"),
    )


def _linked_routes(collateral_links: pl.LazyFrame, properties: pl.LazyFrame) -> pl.LazyFrame:
    """One route per ``collateral_links`` edge to a possibly-residential property.

    A link only ever keeps the floor on; it never releases it (the release half
    is read on each row's own beneficiary only).
    """
    return (
        collateral_links.select(
            pl.col("collateral_reference").cast(pl.String),
            beneficiary_level_expr(unknown="direct").alias("_level"),
            pl.col("beneficiary_reference").cast(pl.String).alias("_ref"),
        )
        .join(
            properties.select("collateral_reference", "_keeps_floor"),
            on="collateral_reference",
            how="inner",
        )
        .select(
            "_level",
            "_ref",
            "_keeps_floor",
            pl.lit(False).alias("_releases_floor"),
        )
    )


def _hits_per_exposure(exposures: pl.LazyFrame, routes: pl.LazyFrame) -> pl.LazyFrame:
    """Resolve each route to the exposures it secures; one row per exposure hit.

    Direct routes match ``exposure_reference``; counterparty routes match
    ``counterparty_reference``; facility routes match ANY ancestor facility for
    the keep-on half (the CRM's facility cascade) but only the immediate parent
    for the release half (the property-coverage path).
    """
    keys = exposures.select(
        "exposure_reference",
        "parent_facility_reference",
        "counterparty_reference",
        pl.col("ancestor_facilities").alias("_ancestor"),
    )
    direct = keys.join(
        routes.filter(pl.col("_level") == "direct"),
        left_on="exposure_reference",
        right_on="_ref",
        how="inner",
    ).select("exposure_reference", "_keeps_floor", "_releases_floor", pl.lit(True).alias("_direct"))
    counterparty = keys.join(
        routes.filter(pl.col("_level") == "counterparty"),
        left_on="counterparty_reference",
        right_on="_ref",
        how="inner",
    ).select(
        "exposure_reference", "_keeps_floor", "_releases_floor", pl.lit(False).alias("_direct")
    )
    facility = (
        keys.explode("_ancestor", empty_as_null=False, keep_nulls=False)
        .join(
            routes.filter(pl.col("_level") == "facility"),
            left_on="_ancestor",
            right_on="_ref",
            how="inner",
        )
        .select(
            "exposure_reference",
            "_keeps_floor",
            (
                pl.col("_releases_floor")
                & (pl.col("_ancestor") == pl.col("parent_facility_reference"))
            ).alias("_releases_floor"),
            pl.lit(False).alias("_direct"),
        )
    )
    return (
        pl.concat([direct, counterparty, facility], how="vertical")
        .group_by("exposure_reference")
        .agg(
            pl.col("_keeps_floor").any(),
            pl.col("_releases_floor").any(),
            pl.col("_direct").any().alias("_pledged_directly"),
        )
    )


def _possibly_residential_expr() -> pl.Expr:
    """True on a real-estate row that may be residential immovable property.

    Every ``property_type`` but commercial counts: residential, ADC (Art. 124K(2)
    ADC financing may be residential development) and a null type alike. The
    PS1/26 Art. 154(4A)(b) floor must not be released on the strength of a row
    whose type cannot rule out UK residential property. Never null: a null type
    short-circuits the OR to True.
    """
    property_type = pl.col("property_type").cast(pl.String)
    return property_type.is_null() | (property_type.str.to_lowercase() != "commercial")


@cites("PS1/26, paragraph 154")
def _located_outside_uk_expr() -> pl.Expr:
    """True only where ``property_country_code`` positively locates a property outside the UK.

    PS1/26 Art. 154(4A)(b) floors "retail exposures secured by UK residential
    immovable property", so only positive evidence of a non-UK location may take an
    exposure out of it. The code is trimmed and upper-cased. It is evidence only
    when it is an officially assigned ISO 3166-1 alpha-2 code
    (``ISO_3166_1_ALPHA2_ASSIGNED``) other than ``GB``. Everything else reads
    False — location unknown, the floor applies: a null, an empty string, a
    malformed value (``GBR``, ``United Kingdom``), the alias ``UK`` (which is
    ``GB``), and a correctly shaped code that names no place (the user-assigned
    ``AA``, ``QM``-``QZ``, ``XA``-``XZ`` and ``ZZ``, which hold placeholders such
    as ``XX`` and CLDR's "Unknown Region" ``ZZ``). Crown Dependencies (``JE``,
    ``GG``, ``IM``) are not the United Kingdom and read True.

    Never null (``fill_null(False)``): a null here would vanish from the caller's
    ``.any()`` and stop an unlocated row from keeping the floor on.
    """
    code = pl.col("property_country_code").cast(pl.String).str.strip_chars().str.to_uppercase()
    non_uk_codes = sorted(ISO_3166_1_ALPHA2_ASSIGNED - {"GB"})
    return code.is_in(non_uk_codes).fill_null(False)
