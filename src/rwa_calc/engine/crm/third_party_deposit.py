"""
Third-Party Deposit Method (Art. 200(a)/232(1) with Art. 212(1)).

Pipeline position:
    CRMProcessor (Step 3.65 split, Step 3.7 link filter, Step 4c compute)
        -> SACalculator.apply_third_party_deposit_rw_mapping

Key responsibilities:
- Identify cash on deposit held at a THIRD-PARTY institution (the collateral row
  carries ``held_by_counterparty_reference``); such deposits are "other funded
  credit protection" treated as a GUARANTEE by the holder institution (Art.
  232(1)) — the holder's own SA risk weight substitutes on the covered part —
  NOT own-bank cash at a 0% haircut.
- Partition them out of the ordinary collateral frame so they contribute to NO
  cash-collateral value channel (SA E*, FIRB LGD*), then aggregate per exposure
  into ``third_party_deposit_value`` + ``third_party_deposit_secured_rw`` for the
  SA calculator's risk-weight blend.
- A deposit is read through its OWN beneficiary pair only. The
  ``collateral_links`` rows of a reference whose every row is such a deposit
  are taken out before the link allocator runs and reported (CRM032, one per
  deposit): the firm may disregard an item of protection (PS1/26 Art.
  193(2A)), and splitting the deposit across its links (PS1/26 Art. 193(7))
  would lower RWA — an owner question (P1.494). A reference that also has an
  own-bank row (DQ004) keeps its links for that row. A repeated reference
  is ambiguous and contributes no third-party deposit value (CRM034).
- Under F-IRB the substitution analogue is deferred: a third-party deposit gives
  NO benefit (conservative) and raises CRM017.
- A counterparty-credit-risk row takes no third-party deposit (CRR Art. 223(5A) /
  PS1/26 Art. 191A(4)).

The holder institution's risk weight is derived from the deposit row's
``issuer_cqs`` (a cash deposit is a claim on the institution holding it, so its
issuer IS the holder) via the same Art. 120/121 (CRR) / Art. 120A ECRA (Basel
3.1) institution tables the SA calculator and FCSM use — no invented values.

References:
- CRR Art. 200(a): eligibility of third-party deposits as other funded protection
- CRR Art. 232(1): third-party deposit treated as a guarantee by the holder
- CRR Art. 212(1): operational requirements
- PS1/26 Art. 200(1)(a)/232(1): retained equivalents; Art. 193(2A): an item of
  protection may be disregarded
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.contracts.errors import (
    ERROR_THIRD_PARTY_DEPOSIT_FIRB_DEFERRED,
    crm_warning,
    duplicate_third_party_deposit_error,
    third_party_deposit_links_not_used_warning,
)
from rwa_calc.data.column_spec import ColumnSpec, ensure_columns
from rwa_calc.data.schemas import (
    INSTITUTION_DEPOSIT_HOLDER_TYPES,
    THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES,
)
from rwa_calc.domain.enums import ApproachType
from rwa_calc.engine.crm.expressions import ccr_engine_row_expr
from rwa_calc.engine.sa.guarantor_rw import build_institution_guarantor_rw_expr

if TYPE_CHECKING:
    from collections.abc import Collection

    from rwa_calc.contracts.errors import CalculationError

logger = logging.getLogger(__name__)


def _is_third_party_deposit_expr() -> pl.Expr:
    """A cash/deposit collateral row that carries a third-party holder reference."""
    return (
        pl.col("collateral_type").str.to_lowercase().is_in(THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES)
        & pl.col("held_by_counterparty_reference").is_not_null()
    )


def split_third_party_deposits(
    collateral: pl.LazyFrame | None,
) -> tuple[pl.LazyFrame | None, pl.LazyFrame | None]:
    """Partition third-party deposits out of the ordinary collateral frame.

    Returns ``(collateral_without_third_party_deposits, third_party_deposits)``.
    The first feeds the normal haircut / EAD / LGD* machinery (so third-party
    deposits contribute to no cash-collateral value channel); the second feeds
    ``compute_third_party_deposit_columns``. Either may be None.
    """
    if collateral is None:
        return None, None
    names = collateral.collect_schema().names()
    if "held_by_counterparty_reference" not in names or "collateral_type" not in names:
        return collateral, None
    is_tpd = _is_third_party_deposit_expr()
    return collateral.filter(~is_tpd), collateral.filter(is_tpd)


@cites("CRR Art. 193")
@cites("PS1/26, paragraph 193")
def _ambiguous_deposit_references(deposits: pl.LazyFrame, collateral: pl.LazyFrame) -> pl.LazyFrame:
    """Find deposits whose source reference is repeated, independently of CRM filtering."""
    ref = "collateral_reference"
    return (
        collateral.select(ref)
        .filter(pl.col(ref).is_not_null())
        .group_by(ref)
        .len()
        .filter(pl.col("len") > 1)
        .select(ref)
        .join(deposits.select(ref).unique(), on=ref, how="semi")
        .sort(ref)
    )


@cites("CRR Art. 232")
@cites("PS1/26, paragraph 193")
def drop_third_party_deposit_links(
    collateral_links: pl.LazyFrame,
    third_party_deposits: pl.LazyFrame | None,
    collateral: pl.LazyFrame,
    errors: list[CalculationError],
) -> pl.LazyFrame:
    """Take the ``collateral_links`` rows naming only a third-party deposit out of the split.

    A deposit held by a third-party institution is treated as a guarantee by the
    holder (CRR / PS1/26 Art. 232(1)) through its own beneficiary pair, in
    ``compute_third_party_deposit_columns``; it has already left ``collateral``,
    the frame the link allocator splits (``split_third_party_deposits``). A link
    naming a reference with no row left in ``collateral`` and a row among the
    deposits is therefore not used: it is removed here, and one CRM032 WARNING
    per such deposit says so and names the pair that is read. Disregarding it is
    the conservative reading PS1/26 Art. 193(2A) allows ("may choose to
    disregard any item of credit protection"); honouring it (the Art. 193(7)
    subdivision) would lower RWA and is an owner question (P1.494, decision
    2026-11-30).

    A reference that still has a row in ``collateral`` - one stated on an
    own-bank row as well as a deposit row (DQ004) - keeps its links, which the
    allocator splits from that row exactly as it would without the deposit row.

    Returns ``collateral_links`` without the removed rows, unchanged when there
    are no deposits. The one ``collect`` is over the deposits the links name - a
    handful of rows - and runs only when collateral-link splitting is on.
    """
    if third_party_deposits is None:
        return collateral_links
    linked = collateral_links.select(pl.col("collateral_reference").cast(pl.String))
    still_split = collateral.select(pl.col("collateral_reference").cast(pl.String)).unique()
    named = (
        third_party_deposits.select(
            pl.col("collateral_reference").cast(pl.String),
            pl.col("held_by_counterparty_reference").cast(pl.String),
            pl.col("beneficiary_type").cast(pl.String),
            pl.col("beneficiary_reference").cast(pl.String),
        )
        .join(linked.group_by("collateral_reference").len("_link_rows"), on="collateral_reference")
        .join(still_split, on="collateral_reference", how="anti")
        .unique(subset=["collateral_reference"], keep="first", maintain_order=True)
        .sort("collateral_reference")
        .collect()  # the linked deposits only: a few rows, for the warnings
    )
    for row in named.iter_rows(named=True):
        errors.append(
            third_party_deposit_links_not_used_warning(
                collateral_reference=row["collateral_reference"],
                holder=row["held_by_counterparty_reference"],
                link_rows=row["_link_rows"],
                beneficiary_type=row["beneficiary_type"],
                beneficiary_reference=row["beneficiary_reference"],
            )
        )
    return collateral_links.join(
        named.lazy().select("collateral_reference"), on="collateral_reference", how="anti"
    )


@cites("CRR Art. 232")
def compute_third_party_deposit_columns(
    exposures: pl.LazyFrame,
    third_party_deposits: pl.LazyFrame | None,
    *,
    is_basel_3_1: bool,
    errors: list[CalculationError] | None = None,
    present: Collection[str] | None = None,
    gate_frame: pl.LazyFrame | None = None,
    source_collateral: pl.LazyFrame | None = None,
) -> pl.LazyFrame:
    """Set SA third-party-deposit CRM columns on the exposure frame.

    Aggregates the third-party deposits per beneficiary exposure and sets:
    - third_party_deposit_value: total INSTITUTION-held deposit value (capped at EAD)
    - third_party_deposit_secured_rw: value-weighted holder institution RW

    Only deposits held by an INSTITUTION (Art. 232(1)) drive the substitution; the
    holder RW is looked up via the shared ``build_institution_guarantor_rw_expr``
    (CRR Art. 120 / PS1/26 Art. 120A ECRA, with the CRE20.21 SCRA Grade-C 150%
    fallback for an unrated Basel 3.1 holder — the deposit carries no SCRA grade,
    so the conservative fallback binds). A populated NON-institution holder is out
    of scope: no benefit (it is already excluded from the 0% cash path) + CRM017.
    Under F-IRB the substitution is deferred: no benefit + CRM017. A deposit
    pledged to a counterparty-credit-risk row (``ccr_engine_row_expr``) gives it
    nothing: its exposure value already reflects its collateral under the CCR
    Part (CRR Art. 223(5A) / PS1/26 Art. 191A(4); review CL-04 / CC-07).

    ``gate_frame`` is the frame the CRM017 gate is evaluated on: an already
    materialised frame with the same rows, reference and ``approach`` as
    ``exposures`` — the CRM processor passes its ``crm_post_ead`` checkpoint. At
    this step ``exposures`` is the whole collateral chain, and filtering that plan
    for the handful of warning rows re-executed it (55-98 ms of a 150-row run,
    the single largest recorder). Omitted, the gate reads ``exposures`` as before;
    the reported rows are identical either way, since the gate reads only
    ``approach`` and the deposit aggregate, neither of which the chain changes.
    """
    if third_party_deposits is None:
        return _add_default_columns(exposures)

    # Use the pre-CRM collateral table: dropping a row earlier in CRM does not
    # make a shared source reference trustworthy. Only the deposit side is removed.
    ambiguous = (
        _ambiguous_deposit_references(third_party_deposits, source_collateral)
        if source_collateral is not None
        else None
    )
    if ambiguous is not None:
        third_party_deposits = third_party_deposits.join(
            ambiguous, on="collateral_reference", how="anti"
        )

    is_inst = pl.col("issuer_type").str.to_lowercase().is_in(INSTITUTION_DEPOSIT_HOLDER_TYPES)
    tpd = third_party_deposits.with_columns(
        is_inst.alias("_tpd_is_inst"),
        # A null SCRA-grade column so build_institution_guarantor_rw_expr routes an
        # unrated B31 holder to the CRE20.21 Grade-C conservative fallback.
        pl.lit(None).cast(pl.String).alias("_tpd_scra_grade"),
    ).with_columns(
        build_institution_guarantor_rw_expr(
            "issuer_cqs", is_basel_3_1, scra_grade_col="_tpd_scra_grade"
        ).alias("_tpd_item_rw"),
    )
    val = pl.col("market_value").fill_null(0.0)
    inst_val = val.filter(pl.col("_tpd_is_inst"))
    agg = tpd.group_by("beneficiary_reference").agg(
        inst_val.sum().alias("_tpd_inst_value"),
        (inst_val * pl.col("_tpd_item_rw").filter(pl.col("_tpd_is_inst")))
        .sum()
        .alias("_tpd_weighted_rw"),
        (~pl.col("_tpd_is_inst")).any().alias("_tpd_has_non_inst"),
    )

    # ``present`` is the CRM processor's column set for the Art. 200(1) block,
    # resolved before the block ran — collect_schema() is O(plan NODES) and this
    # sits deep in the CRM chain. It is measurably STALE here (short by the 2
    # ``life_ins_*`` columns the previous sub-step wrote) and sound only because
    # neither is among the four names tested below: safe by ASSERTION, see
    # ``data.column_spec.ensure_columns``. Omitted, the schema is resolved as before.
    exp_names = list(present) if present is not None else exposures.collect_schema().names()
    exp_ref = "exposure_reference" if "exposure_reference" in exp_names else "loan_reference"
    ead_col = "ead_gross" if "ead_gross" in exp_names else "ead"

    ead = pl.col(ead_col).fill_null(0.0)
    inst_value = pl.col("_tpd_inst_value").fill_null(0.0)
    wrw = pl.col("_tpd_weighted_rw").fill_null(0.0)
    has_non_inst = pl.col("_tpd_has_non_inst").fill_null(value=False)
    avg_rw = pl.when(inst_value > 0).then(wrw / inst_value).otherwise(pl.lit(0.0))

    is_firb = pl.col("approach").is_in([ApproachType.FIRB.value, ApproachType.AIRB.value])
    if errors is not None:
        _record_third_party_deposit_warnings(
            exposures if gate_frame is None else gate_frame,
            agg,
            inst_value,
            has_non_inst,
            is_firb,
            exp_ref,
            errors,
            ambiguous,
        )

    exposures = (
        ensure_columns(
            exposures, {"risk_type": ColumnSpec(pl.String, required=False)}, present=exp_names
        )
        .join(agg, left_on=exp_ref, right_on="beneficiary_reference", how="left")
        .with_columns(
            pl.when(is_firb | ccr_engine_row_expr())
            .then(pl.lit(0.0))
            .otherwise(pl.min_horizontal(inst_value, ead))
            .alias("third_party_deposit_value"),
            avg_rw.alias("third_party_deposit_secured_rw"),
        )
        .drop(["_tpd_inst_value", "_tpd_weighted_rw", "_tpd_has_non_inst"])
    )

    return exposures


def _add_default_columns(exposures: pl.LazyFrame) -> pl.LazyFrame:
    """Zero-valued third-party-deposit columns when no such deposit exists."""
    return exposures.with_columns(
        pl.lit(0.0).alias("third_party_deposit_value"),
        pl.lit(0.0).alias("third_party_deposit_secured_rw"),
    )


def _record_third_party_deposit_warnings(
    basis: pl.LazyFrame,
    agg: pl.LazyFrame,
    inst_value: pl.Expr,
    has_non_inst: pl.Expr,
    is_firb: pl.Expr,
    exp_ref: str,
    errors: list[CalculationError],
    ambiguous: pl.LazyFrame | None,
) -> None:
    """Append CRM034 for ambiguous deposits and CRM017 for other unsupported deposits.

    ``basis`` carries the exposure reference and ``approach`` — the processor's
    materialised ``crm_post_ead`` frame, or ``exposures`` itself for a direct
    caller; the per-beneficiary deposit aggregate ``agg`` is joined onto a
    projection of it, so the whole plan is one small join over in-memory data.
    Two distinct reasons (one collect over the gated rows, P1.264 idiom):
    - F-IRB exposure with an institution-held deposit: substitution deferred.
    - a NON-institution holder: out of Art. 232(1) scope (institution only).
    """
    firb_flag = (is_firb & (inst_value > 0)).alias("_firb")
    warnings = (
        basis.select(exp_ref, "approach")
        .join(agg, left_on=exp_ref, right_on="beneficiary_reference", how="left")
        .filter((is_firb & (inst_value > 0)) | has_non_inst)
        .select(pl.col(exp_ref).alias("_ref"), firb_flag, has_non_inst.alias("_non_inst"))
    )
    # Batch the two gates at the same eager boundary. Only findings are read;
    # the lazy exposure calculation also excludes the disputed references.
    gated, *duplicate_results = pl.collect_all(
        [warnings, ambiguous] if ambiguous is not None else [warnings]
    )
    if duplicate_results:
        errors.extend(
            duplicate_third_party_deposit_error(collateral_reference=ref)
            for ref in duplicate_results[0]["collateral_reference"]
        )
    for row in gated.iter_rows(named=True):
        ref = row.get("_ref")
        if row.get("_non_inst"):
            errors.append(
                crm_warning(
                    ERROR_THIRD_PARTY_DEPOSIT_FIRB_DEFERRED,
                    f"Exposure '{ref}' carries a third-party deposit whose holder is "
                    f"not an institution; Art. 232(1) other-funded-protection treatment "
                    f"applies only to deposits held by an institution, so the deposit "
                    f"receives no CRM benefit (it is not own-bank cash either).",
                    exposure_reference=ref,
                    regulatory_reference="CRR Art. 200(a)/232(1)",
                )
            )
        if row.get("_firb"):
            errors.append(
                crm_warning(
                    ERROR_THIRD_PARTY_DEPOSIT_FIRB_DEFERRED,
                    f"Exposure '{ref}' is secured by a third-party deposit (Art. 232(1) "
                    f"other funded protection). The F-IRB holder-RW substitution is a "
                    f"deferred follow-up, so the deposit is conservatively given no CRM "
                    f"benefit under F-IRB (excluded from LGD*) pending that treatment.",
                    exposure_reference=ref,
                    regulatory_reference="CRR Art. 200(a)/232(1)",
                )
            )
