"""
Synthetic facility-undrawn exposure rows for the hierarchy stage.

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier
    Sub-module of the hierarchy stage package; consumed by ``unify`` when
    building the unified exposures frame.

Key responsibilities:
- Calculate undrawn headroom per root/standalone facility (limit minus
  aggregated descendant loan drawn + contingent nominal), every amount first
  put in the facility's own currency (``facility_fx``; CM-02 / SF-01).
- Emit the undrawn row of an uncommitted (``committed=False``) facility too,
  priced in the UCC bucket ``LR`` (CM-01).
- Expand Multiple Option Facility (MOF) parents into per-sub CCF-descending
  waterfall rows plus an optional residual row, each sub-line governed by its
  OWN ``committed`` flag (SF-02) and priced as its OWN item: its row carries the
  sub's ``underlying_risk_type``, Row 4(b) / Art. 166A(5) / trade-LC flags and
  ``obs_product`` (a sub described only by its product gets a row), and the
  waterfall ranks each sub on the SA CCF that row is priced at (P1.452).
- Emit a headroom, MOF slice or residual row only when the amount exceeds the
  rounding residue of the sums it is a difference of, so the row set does not
  depend on summation order (``_exceeds_headroom_dust``; escape log 2026-11-24).
- Facility Share candidate fan-out: emit one undrawn CANDIDATE row per member
  counterparty, each carrying the FULL headroom, so every member is priced by
  the real downstream pipeline and the aggregator can pick the riskiest.
- Project the canonical facility_undrawn exposure schema, emitting the
  ``original_counterparty_reference`` / ``mof_risk_type_source`` audit
  columns (Site A of the ``_FACILITY_QRRE_COUPLED_COLUMNS`` coupling) and the
  ``facility_share_group`` / ``is_facility_share_candidate`` carriers.

The allocation of a shared facility's undrawn commitment to one member is
**firm policy grounded in conservatism, not regulation** — neither CRR nor
PS1/26 defines a facility share or prescribes how to attribute a commitment
several obligors may draw. The allocation therefore carries no ``@cites`` of
its own; the EAD it produces cites the CCF articles below. See
``docs/plans/facility-share-riskiest-member.md``.

References:
- CRR Art. 4(1)(56) / PRA PS1/26 Glossary "conversion factor": the undrawn
  amount of a commitment, "the extent of the commitment being determined by the
  advised limit"
- PRA PS1/26 Glossary "commitment" / Art. 111 Table A1 row (7) and CRR Annex I
  4(a): an unconditionally cancellable commitment is a commitment (10% / 0%)
- CRR Art. 166(8)(d) / Art. 166(10): commitment vs issued-item CCF buckets
- CRR Art. 166(8)(b): short-term trade letters of credit (a sub-limit's own flag)
- PRA PS1/26 Art. 111(1)(b)/(c): each item at its own Table A1 row; the
  commitment-to-issue lower-of (a sub-limit's own ``underlying_risk_type``)
- CRR Art. 195 / 219: on-balance-sheet netting of drawn balances
- CRR Art. 147(5) / CRE30.55: QRRE classification fields
- PRA PS1/26 Art. 111(1) Table A1 Row 4(b): residential mortgage commitments
- PRA PS1/26 Art. 166A(5): revolving purchased-receivables commitments
- PRA PS1/26 Art. 124(3) / Art. 124K: under-construction (ADC) flag
- PRA PS1/26 Art. 162(2A)(k): revolving M via facility termination date
- CRR Art. 160(2)/(6), 161(1)(e)-(g), 178: facts stated on the facility itself
"""

from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
from watchfire import cites

from rwa_calc.data.schemas import FACTS_OF_ANY_EXPOSURE
from rwa_calc.engine.ccf import (
    build_product_to_risk_type_expr,
    commitment_to_issue_ccf_expression,
    oc_original_maturity_ccf_expression,
    original_maturity_days_expression,
    sa_ccf_expression,
    uk_residential_mortgage_ccf_expression,
)
from rwa_calc.engine.hierarchy.facility_fx import (
    build_facility_fx,
    facility_currency_lookup,
    with_facility_currency_factor,
)
from rwa_calc.engine.hierarchy.graph import (
    filter_mappings_by_child_type,
    resolve_to_root_facility,
)
from rwa_calc.engine.utils import has_required_columns
from rwa_calc.rulebook import RulepackV0
from rwa_calc.rulebook.resolve import resolve

if TYPE_CHECKING:
    from rwa_calc.contracts.bundles import CounterpartyLookup
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.engine.hierarchy.facility_fx import FacilityFx
    from rwa_calc.rulebook.resolve import ResolvedRulepack

logger = logging.getLogger(__name__)

#: The canonical Annex I / Table A1 bucket of an undrawn commitment the
#: institution may cancel unconditionally at any time (CRR Annex I 4(a) 0%;
#: PS1/26 Table A1 row (7) 10%) - what every ``committed=False`` row is priced as.
UCC_RISK_TYPE = "LR"

#: A headroom no larger than ``max(_HEADROOM_DUST_ABSOLUTE, _HEADROOM_DUST_RELATIVE
#: x magnitude)`` - magnitude being the largest amount the difference was taken
#: between - is the rounding residue of a difference of sums, not money. A
#: headroom that is exactly zero in the inputs comes out one ulp either side of
#: zero in binary (9.3e-10 at GBP 7.8m), and WHICH side depends on the order the
#: grouped sums met their rows in; a bare ``> 0`` gate made that sign an exposure
#: row, so the row set varied with summation order (escape log 2026-11-24). Not a
#: regulatory value: the same pair, for the same reason, as
#: ``reporting/filing/canonical.py``'s ``_SAME_FIGURE_*`` - summation-order
#: rounding is of the order of 1e-13 of a total, a penny on GBP 50m is 2e-10.
#: Duplicated rather than imported because check 12 bars ``engine/`` from
#: importing ``reporting/``. On a GBP 1bn line the threshold is one penny.
_HEADROOM_DUST_RELATIVE = 1e-11
_HEADROOM_DUST_ABSOLUTE = 1e-6


def calculate_facility_undrawn(
    facilities: pl.LazyFrame | None,
    loans: pl.LazyFrame,
    contingents: pl.LazyFrame | None,
    facility_mappings: pl.LazyFrame,
    facility_root_lookup: pl.LazyFrame | None = None,
    counterparty_lookup: CounterpartyLookup | None = None,
    config: CalculationConfig | None = None,
    fx_rates: pl.LazyFrame | None = None,
    *,
    pack: ResolvedRulepack | None = None,
) -> pl.LazyFrame:
    """
    Calculate undrawn amounts for facilities.

    For each root/standalone facility:
        undrawn = facility.limit - sum(descendant loans' drawn_amount)
                                 - sum(descendant contingents' nominal_amount)

    For multi-level hierarchies, amounts from loans and contingents under
    sub-facilities are aggregated up to the root facility. Sub-facilities
    do not produce their own undrawn exposure records.

    Two facility-product expansions are applied to the resulting undrawn rows:

    - **Multiple Option Facility (MOF)**: any facility with at least one
      ``child_type='facility'`` mapping has its headroom allocated to its
      sub-limits in descending order of the SA CCF each sub-limit's row is
      priced at, one row per sub-limit carrying that sub-limit's OWN item
      nature (P1.452), plus a residual row at the umbrella's own terms -
      the worst-case off-balance commitment among its components.
    - **Facility Share**: when the facility's own owner plus the counterparties
      on its descendant loans / contingents / sub-facilities form more than one
      distinct member, the single undrawn row is FANNED OUT into one candidate
      row per member, each carrying the full headroom. The choice of member is
      made downstream, at the head of the aggregator, on the candidates' real
      priced RWA; nothing here ranks them.

    Both preserve the original facility values in audit columns
    (``original_counterparty_reference``, ``mof_risk_type_source``).

    **Uncommitted facilities (CM-01).** ``committed=False`` is an accepted
    commitment the institution may cancel unconditionally at any time — PS1/26
    Glossary "commitment" includes "any such arrangement that may be: (1)
    unconditionally cancelled by the institution at any time without prior notice
    to the obligor". Its undrawn row IS emitted, in the UCC bucket ``LR``
    (PS1/26 Table A1 row (7) 10%; CRR Annex I 4(a) 0%) whatever ``risk_type`` it
    declared (HIE004 names a contradictory one). A limit never offered to and
    accepted by the obligor is not a commitment at all and must not be supplied
    as headroom: its ``limit`` should be the accepted amount, or 0.

    **Currency (CM-02 / SF-01).** Each drawing is put in its facility's currency
    at the run's FX rates before it is netted (:mod:`facility_fx`); one the run
    cannot convert is not netted (HIE005). ``fx_rates`` is the raw rate table —
    this runs before ``engine/fx`` rebases the unified frame.

    Args:
        facilities: Facilities with limit, risk_type, and other CCF fields
        loans: Loans with drawn_amount
        contingents: Contingents with nominal_amount (optional)
        facility_mappings: Mappings between facilities and children
        facility_root_lookup: Root lookup from graph.build_facility_root_lookup
        counterparty_lookup: Unused by the fan-out — membership is structural
            (the facility's owner plus its descendants' counterparties), so no
            counterparty attribute is read here any more. Retained on the
            signature because it is part of the hierarchy stage's calling
            contract and the SA-preview it once fed may not silently come back.
        config: Calculation configuration (reporting currency and the FX on/off
            switch; the source of the rulepack when ``pack`` is None)
        fx_rates: The run's FX rates (``currency_from`` / ``currency_to`` /
            ``rate``), or None when none were supplied
        pack: The run's resolved rulepack (so an injected overlay is honoured).
            The MOF waterfall reads the regime's ``obs_product_to_risk_type`` map
            and the ``firb_uses_sa_ccf`` Feature from it. Falls back to
            ``RulepackV0.from_config(config).pack``, and with no config either to
            the CRR pack (the historical no-config default).

    Returns:
        LazyFrame with facility_undrawn exposure records
    """
    # Validate facilities have required columns; bail out with empty frame if not.
    if not has_required_columns(facilities, {"facility_reference", "limit"}):
        return _empty_facility_undrawn_frame()

    # Defensive empty mapping frame so downstream joins are well-typed even
    # when the caller passes a malformed facility_mappings.
    if not has_required_columns(
        facility_mappings, {"parent_facility_reference", "child_reference"}
    ):
        facility_mappings = pl.LazyFrame(
            schema={
                "parent_facility_reference": pl.String,
                "child_reference": pl.String,
                "child_type": pl.String,
            }
        )

    # Root lookup for multi-level hierarchies (used by both loan and contingent
    # aggregations). Left join with empty lookup naturally produces nulls; coalesce
    # falls back to the directly-mapped parent.
    root_lookup = (
        facility_root_lookup
        if facility_root_lookup is not None
        else pl.LazyFrame(
            schema={
                "child_facility_reference": pl.String,
                "root_facility_reference": pl.String,
            }
        )
    )

    fx = build_facility_fx(fx_rates, config)
    facility_currency = facility_currency_lookup(
        facilities, key="_netting_facility", currency="_netting_currency"
    )

    loan_drawn_totals = _aggregate_loan_drawn_per_facility(
        loans, facility_mappings, root_lookup, facility_currency, fx
    )
    contingent_totals = _aggregate_contingent_per_facility(
        contingents, facility_mappings, root_lookup, facility_currency, fx
    )

    facility_with_drawn = _compute_facility_undrawn_per_root(
        facilities, loan_drawn_totals, contingent_totals, root_lookup
    )

    facility_with_drawn = _apply_mof_parent_marker(facility_with_drawn, root_lookup)

    # ``share_counterparty_reference`` is the single carrier both expansions
    # write into: the MOF waterfall puts each sub's own counterparty there, and
    # the Facility Share fan-out puts the candidate's member there. Seeded null
    # so the select's coalesce falls back to the facility's own owner.
    facility_with_drawn = facility_with_drawn.with_columns(
        pl.lit(None).cast(pl.String).alias("share_counterparty_reference")
    )

    # The run's rulepack, read only by the MOF waterfall: the regime's
    # obs_product -> risk_type map, and the ``firb_uses_sa_ccf`` Feature that
    # selects Table A1 / Annex I for the SA CCF each sub-limit is RANKED on - the
    # same Feature ``engine/ccf.py`` prices the emitted row with (P1.452).
    resolved_pack = _resolve_waterfall_pack(pack, config)

    # Expand MOF parents into per-sub waterfall rows + optional residual.
    # Non-MOF parents pass through unchanged. After this step
    # facility_with_drawn contains:
    #   - 1 row per non-MOF parent (existing behaviour)
    #   - N waterfall rows + optional 1 residual row per MOF parent
    # Each row carries the right risk_type / counterparty / undrawn_amount
    # for its emit slot, plus an exposure_suffix for a unique exposure_reference.
    facility_with_drawn = _expand_mof_facility_undrawn(
        facility_with_drawn,
        facilities,
        root_lookup,
        loans,
        contingents,
        facility_mappings,
        resolved_pack,
        facility_currency,
        fx,
    )

    # Fan out Facility Shares into one candidate row per member. Runs AFTER the
    # MOF expansion so the two suffix grammars compose on one column: a MOF
    # parent is excluded from the member lookup entirely, which is what keeps
    # ``@<member>`` from ever meeting ``_<sub>`` / ``_RESIDUAL``.
    facility_with_drawn = _apply_facility_share_fanout(
        facility_with_drawn,
        _derive_facility_share_members(
            facilities,
            facility_mappings,
            loans,
            contingents,
            root_lookup,
        ),
    )

    select_exprs = _undrawn_select_expressions()

    # Create exposure records for every facility with undrawn > 0, committed or
    # not. An uncommitted facility is an accepted UCC commitment (PS1/26 Table A1
    # row (7) 10%; CRR Annex I 4(a) 0%), so its row is kept and priced as LR by
    # ``_undrawn_select_expressions`` — it used to be filtered out here, which
    # deleted the Basel 3.1 10% commitment outright (review finding CM-01).
    # "> 0" is read past float dust: a line drawn to exactly its limit nets to
    # one ulp either side of zero, and must emit no row in either case.
    return facility_with_drawn.filter(
        _exceeds_headroom_dust(pl.col("undrawn_amount"), pl.col("limit"))
    ).select(select_exprs)


def facility_utilisation_rows(
    frame: pl.LazyFrame,
    child_type: str,
    facility_mappings: pl.LazyFrame,
    root_lookup: pl.LazyFrame,
    facility_currency: pl.LazyFrame,
    fx: FacilityFx,
    *,
    to_root: bool,
) -> pl.LazyFrame:
    """One row per (loan or contingent, facility whose headroom it consumes).

    The amount is the one headroom netting reads: a loan's ``drawn_amount``,
    where a negative balance counts only under a ``netting_agreement_reference``
    (CRR Art. 195 / 219, PS1/26 Art. 195 / 219 — an unreferenced negative is a
    data-quality case clamped to 0); a contingent's ``nominal_amount`` floored at
    0. ``_fx_factor`` puts that amount in the facility's currency
    (:func:`facility_fx.with_facility_currency_factor`) and is null where the run
    holds no rate for it, so a sum of ``_amount * _fx_factor`` skips the amount:
    the headroom is never reduced by an amount the run cannot measure.

    Args:
        frame: The loans or contingents frame.
        child_type: ``"loan"`` or ``"contingent"`` — the mapping child type.
        facility_mappings: Mappings between facilities and children.
        root_lookup: Output of :func:`graph.build_facility_root_lookup`.
        facility_currency: :func:`facility_fx.facility_currency_lookup` keyed
            ``_netting_facility`` -> ``_netting_currency``.
        fx: The run's resolved rates.
        to_root: Net against the ROOT facility (the headroom of a root or
            standalone facility) or against the DIRECTLY mapped facility (an MOF
            sub-facility's own headroom).

    Returns:
        LazyFrame with ``_netting_facility``, ``_amount``, ``_amount_currency``
        and ``_fx_factor`` (plus ``_netting_currency`` when FX conversion is on).
    """
    if child_type == "loan":
        reference = pl.col("loan_reference")
        drawn = pl.col("drawn_amount")
        amount = (
            pl.when((drawn < 0) & pl.col("netting_agreement_reference").is_null())
            .then(pl.lit(0.0))
            .otherwise(drawn)
        )
    else:
        reference = pl.col("contingent_reference")
        amount = pl.col("nominal_amount").clip(lower_bound=0.0)

    mappings = filter_mappings_by_child_type(facility_mappings, child_type).select(
        pl.col("child_reference"), pl.col("parent_facility_reference")
    )
    if to_root:
        # SF-03: a child mapped under two sub-limits of one root reaches that root
        # twice; it is one drawing against one advised limit (CRR Art. 4(1)(56)),
        # so it reduces the root's headroom once. The MAPPING pairs are made unique
        # per (child, root) before the join, so two input rows that share a
        # reference (DQ004) still each count. Each sub-limit's own headroom
        # (``to_root=False``) is still reduced by the drawing - an overlapping
        # sub-limit genuinely constrains it.
        targets = (
            resolve_to_root_facility(mappings, root_lookup)
            .select(
                pl.col("child_reference"),
                pl.col("aggregation_facility").alias("_netting_facility"),
            )
            .unique(maintain_order=True)
        )
    else:
        targets = mappings.rename({"parent_facility_reference": "_netting_facility"})

    mapped = frame.select(
        reference.alias("_child_reference"),
        amount.alias("_amount"),
        pl.col("currency").alias("_amount_currency"),
    ).join(targets, left_on="_child_reference", right_on="child_reference", how="inner")

    if fx.enabled:
        # ``maintain_order="left"`` keeps the rows in the order the netting sums
        # read them before this join existed, so a same-currency facility's
        # totals are summed over the same sequence of values.
        mapped = mapped.join(
            facility_currency, on="_netting_facility", how="left", maintain_order="left"
        )
    return with_facility_currency_factor(
        mapped,
        fx,
        amount_currency="_amount_currency",
        facility_currency="_netting_currency",
        factor="_fx_factor",
    )


def _empty_facility_undrawn_frame() -> pl.LazyFrame:
    """Empty LazyFrame matching the canonical facility-undrawn output schema.

    Returned by ``calculate_facility_undrawn`` when the input ``facilities``
    frame lacks the required columns to compute undrawn amounts.
    """
    return pl.LazyFrame(
        schema={
            "exposure_reference": pl.String,
            "exposure_type": pl.String,
            "product_type": pl.String,
            "book_code": pl.String,
            "intragroup_zero_rw_eligible": pl.Boolean,
            "is_under_irb_rollout": pl.Boolean,
            "counterparty_reference": pl.String,
            "original_counterparty_reference": pl.String,
            "facility_share_group": pl.String,
            "is_facility_share_candidate": pl.Boolean,
            "value_date": pl.Date,
            "maturity_date": pl.Date,
            "currency": pl.String,
            "funding_currency": pl.String,
            "drawn_amount": pl.Float64,
            "interest": pl.Float64,
            "undrawn_amount": pl.Float64,
            "nominal_amount": pl.Float64,
            "lgd": pl.Float64,
            "beel": pl.Float64,
            "seniority": pl.String,
            "risk_type": pl.String,
            "mof_risk_type_source": pl.String,
            "underlying_risk_type": pl.String,
            "obs_product": pl.String,
            "ccf_modelled": pl.Float64,
            "ead_modelled": pl.Float64,
            "is_short_term_trade_lc": pl.Boolean,
            "is_obs_commitment": pl.Boolean,
            "is_uk_residential_mortgage_commitment": pl.Boolean,
            "is_purchased_receivable_commitment": pl.Boolean,
            "is_payroll_loan": pl.Boolean,
            "is_buy_to_let": pl.Boolean,
            "is_under_construction": pl.Boolean,
            "slotting_stronger_treatment": pl.Boolean,
            "has_one_day_maturity_floor": pl.Boolean,
            "is_sft": pl.Boolean,
            "netting_agreement_reference": pl.String,
            "is_revolving": pl.Boolean,
            "is_qrre_transactor": pl.Boolean,
            "is_secured": pl.Boolean,
            "facility_limit": pl.Float64,
            "source_facility_reference": pl.String,
            "source_exposure_reference": pl.String,
            "facility_termination_date": pl.Date,
            "effective_maturity": pl.Float64,
            "is_defaulted": pl.Boolean,
            "purchased_receivables_subtype": pl.String,
            "el_estimate": pl.Float64,
            "el_dilution_estimate": pl.Float64,
            "original_maturity_years": pl.Float64,
        }
    )


def _aggregate_loan_drawn_per_facility(
    loans: pl.LazyFrame,
    facility_mappings: pl.LazyFrame,
    root_lookup: pl.LazyFrame,
    facility_currency: pl.LazyFrame,
    fx: FacilityFx,
) -> pl.LazyFrame:
    """Sum drawn amounts per (root or standalone) facility, netting-aware.

    Positive drawn balances always sum normally. Negative drawn balances
    only contribute when the loan carries a ``netting_agreement_reference``
    (CRR Art. 195 / 219, PS1/26 Art. 195 / 219) — these represent deposits
    booked under an on-balance-sheet netting agreement and reduce facility
    utilisation. Negative drawn amounts without a netting agreement
    reference are clamped to 0 (data-quality guard), preserving the
    historical behaviour. Every amount is summed in the root facility's
    currency; one the run cannot convert is left out (HIE005).
    """
    rows = facility_utilisation_rows(
        loans, "loan", facility_mappings, root_lookup, facility_currency, fx, to_root=True
    )
    return (
        rows.group_by("_netting_facility")
        .agg((pl.col("_amount") * pl.col("_fx_factor")).sum().alias("total_drawn"))
        .rename({"_netting_facility": "aggregation_facility"})
    )


def _aggregate_contingent_per_facility(
    contingents: pl.LazyFrame | None,
    facility_mappings: pl.LazyFrame,
    root_lookup: pl.LazyFrame,
    facility_currency: pl.LazyFrame,
    fx: FacilityFx,
) -> pl.LazyFrame:
    """Sum positive contingent nominal amounts per (root or standalone) facility.

    Parallel to ``_aggregate_loan_drawn_per_facility``. Negative balances are
    clamped to 0. Returns an empty 2-col frame if no contingents are provided.
    """
    if contingents is None:
        return pl.LazyFrame(
            schema={
                "aggregation_facility": pl.String,
                "total_contingent": pl.Float64,
            }
        )
    rows = facility_utilisation_rows(
        contingents,
        "contingent",
        facility_mappings,
        root_lookup,
        facility_currency,
        fx,
        to_root=True,
    )
    return (
        rows.group_by("_netting_facility")
        .agg((pl.col("_amount") * pl.col("_fx_factor")).sum().alias("total_contingent"))
        .rename({"_netting_facility": "aggregation_facility"})
    )


def _compute_facility_undrawn_per_root(
    facilities: pl.LazyFrame,
    loan_drawn_totals: pl.LazyFrame,
    contingent_totals: pl.LazyFrame,
    root_lookup: pl.LazyFrame,
) -> pl.LazyFrame:
    """Join drawn/contingent totals onto facilities and compute undrawn headroom.

    Sub-facilities (those that appear as a child in ``root_lookup``) are
    anti-joined out — only root or standalone facilities emit an undrawn
    exposure row.
    """
    sub_facility_refs = root_lookup.select(
        pl.col("child_facility_reference").alias("_sub_ref"),
    )

    facility_with_drawn = (
        facilities.join(
            loan_drawn_totals,
            left_on="facility_reference",
            right_on="aggregation_facility",
            how="left",
        )
        .join(
            contingent_totals,
            left_on="facility_reference",
            right_on="aggregation_facility",
            how="left",
        )
        .with_columns(
            [
                pl.col("total_drawn").fill_null(0.0),
                pl.col("total_contingent").fill_null(0.0),
            ]
        )
        .with_columns(
            [
                (pl.col("total_drawn") + pl.col("total_contingent")).alias("total_utilised"),
                (pl.col("limit") - (pl.col("total_drawn") + pl.col("total_contingent")))
                .clip(lower_bound=0.0)
                .alias("undrawn_amount"),
            ]
        )
    )

    return facility_with_drawn.join(
        sub_facility_refs,
        left_on="facility_reference",
        right_on="_sub_ref",
        how="anti",
    )


def _apply_mof_parent_marker(
    facility_with_drawn: pl.LazyFrame,
    root_lookup: pl.LazyFrame,
) -> pl.LazyFrame:
    """Tag each row with ``_is_mof_parent`` (True for facilities that have
    at least one facility-typed descendant).

    MOF parents are expanded into per-sub waterfall rows by
    ``_expand_mof_facility_undrawn``; non-MOF parents flow through the
    single-row path and are the only rows the Facility Share fan-out can
    replicate.

    Scratch: ``_is_mof_parent`` is added here and read by
    ``_expand_mof_facility_undrawn`` (route into waterfall vs. pass-through);
    kept on the frame through to the final select where it is dropped
    implicitly by not appearing in ``_undrawn_select_expressions``. The
    fan-out enforces the same MOF exclusion on the lookup SIDE rather than
    reading this flag, because a MOF parent left in the member lookup would
    replicate every one of its waterfall rows.
    """
    mof_parent_marker = (
        root_lookup.select(pl.col("root_facility_reference").alias("facility_reference"))
        .unique()
        .with_columns(pl.lit(True).alias("_is_mof_parent"))
    )

    return facility_with_drawn.join(
        mof_parent_marker,
        on="facility_reference",
        how="left",
    ).with_columns(pl.col("_is_mof_parent").fill_null(False))


def _apply_facility_share_fanout(
    facility_with_drawn: pl.LazyFrame,
    share_members: pl.LazyFrame,
) -> pl.LazyFrame:
    """Replicate each Facility Share's undrawn row into one row per member.

    A left join against a lookup holding one row per (share facility, member)
    does the whole job: a facility absent from the lookup keeps its single row
    with a null member, and a share with N members becomes N rows that are
    identical apart from the four columns written below. Every candidate keeps
    the facility's full ``undrawn_amount`` / ``nominal_amount`` — each is "as if
    this member drew the whole line", so nothing is pro-rated and nothing is
    drawn-weighted.

    Which member ends up owning the commitment is NOT decided here. Every
    candidate flows through the classifier, CRM and the calculators as an
    ordinary row of its own member — its own exposure class, model permission,
    PD/LGD and CRM — and the aggregator drops all but one before the output
    floor. That is the whole point of the fan-out: the ranking sees real priced
    RWA instead of a preview that knows only entity type and CQS.

    ``_exposure_suffix`` is OVERWRITTEN, not appended, and that is safe because
    ``share_members`` excludes MOF parents: a candidate row is therefore always
    a pass-through row whose suffix is "".

    Args:
        facility_with_drawn: Post-MOF-expansion rows, carrying
            ``_exposure_suffix`` and ``share_counterparty_reference``.
        share_members: One row per (facility_reference, member) for facilities
            with more than one member; MOF parents excluded.

    Returns:
        The same frame with ``facility_share_group`` /
        ``is_facility_share_candidate`` populated and share rows replicated.
    """
    member = pl.col("_share_member_reference")
    is_candidate = member.is_not_null()

    return (
        facility_with_drawn.join(share_members, on="facility_reference", how="left")
        .with_columns(
            [
                pl.when(is_candidate)
                .then(pl.lit("@") + member)
                .otherwise(pl.col("_exposure_suffix"))
                .alias("_exposure_suffix"),
                pl.when(is_candidate)
                .then(member)
                .otherwise(pl.col("share_counterparty_reference"))
                .alias("share_counterparty_reference"),
                pl.when(is_candidate)
                .then(pl.col("facility_reference"))
                .otherwise(pl.lit(None).cast(pl.String))
                .alias("facility_share_group"),
                is_candidate.alias("is_facility_share_candidate"),
            ]
        )
        .drop("_share_member_reference")
    )


@cites("CRR Art. 111")
@cites("PS1/26, paragraph 111")
def _undrawn_select_expressions() -> list[pl.Expr]:
    """List of select expressions that shape ``facility_with_drawn`` into the
    canonical facility_undrawn exposure schema.

    The facilities frame is sealed at the loader edge (schema-complete per
    ``FACILITY_SCHEMA``; Boolean columns with a schema default are non-null),
    so every column can be read directly.

    Note: ``parent_facility_reference`` is set to the source facility to
    enable facility-level collateral allocation to undrawn amounts.

    ``_exposure_suffix`` grammar — one column, four forms:

    - ``""`` — the ordinary single undrawn row (the default).
    - ``"_<sub>"`` — a MOF per-sub waterfall row.
    - ``"_RESIDUAL"`` — the MOF parent's own residual row.
    - ``"@<member>"`` — a Facility Share candidate row.

    The ``@`` form and the two ``_`` forms are mutually exclusive by
    construction rather than by convention: ``_derive_facility_share_members``
    excludes MOF parents outright, so no row is ever offered both.

    Site A of the two-site QRRE coupling pinned by
    ``_FACILITY_QRRE_COUPLED_COLUMNS`` (engine/hierarchy/__init__.py): the
    QRRE-relevant facility columns are projected directly from the facility
    frame here; Site B (``enrich.propagate_facility_qrre_columns``)
    join+coalesces the same column set onto loan / contingent rows.
    """
    return [
        (pl.col("facility_reference") + pl.lit("_UNDRAWN") + pl.col("_exposure_suffix")).alias(
            "exposure_reference"
        ),
        # Pre-concatenation base reference for reconciliation linking: the
        # facility the undrawn headroom belongs to (strips the
        # _UNDRAWN[_<sub>|_RESIDUAL] suffix). Legacy parallel-run extracts key
        # undrawn commitments on the facility reference, so every MOF waterfall
        # and residual sub-row collapses to a single facility base line.
        pl.col("facility_reference").alias("source_exposure_reference"),
        pl.lit("facility_undrawn").alias("exposure_type"),
        pl.col("product_type"),
        pl.col("book_code").cast(pl.String, strict=False),
        # CRR Art. 113(6) core-UK-group 0% RW carrier — the facility's own
        # eligibility (FACILITY_SCHEMA) flows onto its undrawn commitment row so a
        # solo intragroup facility's headroom is weighted at 0% alongside its drawn
        # legs. MOF waterfall / residual sub-rows inherit the parent facility's value.
        pl.col("intragroup_zero_rw_eligible"),
        # CRR Art. 148/150 IRB roll-out-plan flag — the facility's own flag
        # (FACILITY_SCHEMA) flows onto its undrawn commitment row so its headroom
        # counts alongside the drawn legs in COREP C 08.07 col 0040.
        pl.col("is_under_irb_rollout"),
        pl.coalesce(
            pl.col("share_counterparty_reference"),
            pl.col("counterparty_reference"),
        ).alias("counterparty_reference"),
        pl.col("counterparty_reference").alias("original_counterparty_reference"),
        # Facility Share carriers. The group is the root facility whose whole
        # headroom this candidate carries, and is null on every ordinary row;
        # the flag is False rather than null on the rows THIS function emits, so
        # the aggregator's resolver reads a two-state column here. Rows from
        # other producers are their own producers' business — loan and contingent
        # legs pick the flag up from the diagonal concat in ``unify`` and have it
        # filled to False at the classifier / CRM / branch seals, and equity legs
        # (which bypass every branch seal) get it from
        # ``engine/aggregator/_equity_prep.py``. Set by
        # ``_apply_facility_share_fanout``.
        pl.col("facility_share_group"),
        pl.col("is_facility_share_candidate"),
        pl.col("value_date"),
        pl.col("maturity_date"),
        pl.col("currency"),
        # CRR Art. 114(4)/(7) via Art. 235(3): funding-currency pass-through for
        # undrawn facility exposures (see unify._coerce_loans_to_unified).
        pl.col("funding_currency"),
        pl.lit(0.0).alias("drawn_amount"),
        pl.lit(0.0).alias("interest"),
        pl.col("undrawn_amount"),
        pl.col("undrawn_amount").alias("nominal_amount"),
        pl.col("lgd").cast(pl.Float64, strict=False),
        pl.col("lgd_unsecured").cast(pl.Float64, strict=False),
        pl.col("has_sufficient_collateral_data").cast(pl.Boolean, strict=False),
        pl.col("beel").cast(pl.Float64, strict=False).fill_null(0.0),
        pl.col("seniority"),
        # CM-01: an uncommitted row (a facility, an MOF residual, or a sub-line -
        # whose ``mof_risk_type`` is already LR) is an accepted UCC commitment:
        # PS1/26 Table A1 row (7) 10%, CRR Annex I 4(a) 0%. A declared non-LR
        # risk_type on it is overridden (HIE004 names it).
        pl.coalesce(
            pl.col("mof_risk_type"),
            pl.when(pl.col("committed").eq_missing(False))
            .then(pl.lit(UCC_RISK_TYPE))
            .otherwise(pl.col("risk_type")),
        ).alias("risk_type"),
        pl.col("mof_risk_type_source"),
        pl.col("underlying_risk_type"),
        # CRR Annex I / Art. 111(1): the facility's concrete OBS product, carried
        # to the CCF stage so the product -> risk_type fill can run on undrawn
        # commitment rows. A MOF waterfall row carries its SUB-LIMIT's product
        # (and its underlying_risk_type, Row 4(b), Art. 166A(5) and trade-LC
        # flags), written over the umbrella's by ``_expand_mof_facility_undrawn``
        # (P1.452); the residual row keeps the umbrella's. An explicit risk_type
        # always beats the fill.
        pl.col("obs_product"),
        pl.col("ccf_modelled").cast(pl.Float64, strict=False),
        pl.col("ead_modelled").cast(pl.Float64, strict=False),
        pl.col("is_short_term_trade_lc"),
        # CRR Art. 166(8)(d): facility undrawn is a credit line by construction,
        # so default True. An explicit False override flips the row to the
        # Art. 166(10) issued-item bucket (50% MR / 20% MLR). The column is
        # loader-defaulted (schema default True), so we can read it directly.
        pl.col("is_obs_commitment"),
        # PRA PS1/26 Art. 111(1) Table A1 Row 4(b): residential-property
        # commitment flag carried through to the CCF stage so the 50%
        # override fires under Basel 3.1.
        pl.col("is_uk_residential_mortgage_commitment"),
        # PRA PS1/26 Art. 166A(5): revolving purchased-receivables undrawn
        # purchase commitment flag carried through to the CCF stage so the
        # OC (40%) / LR (10%) routing fires under Basel 3.1.
        pl.col("is_purchased_receivable_commitment"),
        pl.col("is_payroll_loan"),
        pl.col("is_buy_to_let"),
        # PRA PS1/26 Art. 124(3) / Art. 124K: under-construction flag drives
        # ADC classification derivation in the classifier. Facility-level
        # value flows through to facility_undrawn rows so commitments to
        # development-finance facilities also surface the flag.
        pl.col("is_under_construction"),
        pl.col("has_one_day_maturity_floor"),
        pl.col("slotting_stronger_treatment"),
        pl.col("is_sft"),
        pl.col("effective_maturity"),
        pl.lit(None).cast(pl.String).alias("netting_agreement_reference"),
        # QRRE classification fields (CRR Art. 147(5), CRE30.55).
        # Both columns are loader-defaulted (schema default False), so we
        # can read them directly.
        pl.col("is_revolving"),
        pl.col("is_qrre_transactor"),
        # PRA PS1/26 Art. 147(5A)(b): carry the facility "secured" attestation onto
        # the undrawn commitment row so a secured revolving retail facility's
        # undrawn portion is demoted from QRRE alongside its drawn exposures.
        # Loader-defaulted (schema default False), so we can read it directly.
        pl.col("is_secured"),
        pl.col("limit").alias("facility_limit"),
        # Art. 162(2A)(k): max contractual termination date for revolving M under B31
        pl.col("facility_termination_date"),
        # Propagate facility reference for collateral allocation
        # This allows facility-level collateral to be linked to undrawn exposures
        pl.col("facility_reference").alias("source_facility_reference"),
        *(pl.col(column) for column in FACTS_OF_ANY_EXPOSURE),
        # CRR Annex I items 2(b)/3(b): the stated original maturity, which the CCF
        # stage prefers to the dates.
        pl.col("original_maturity_years"),
    ]


def _expand_mof_facility_undrawn(
    facility_with_drawn: pl.LazyFrame,
    facilities: pl.LazyFrame,
    root_lookup: pl.LazyFrame,
    loans: pl.LazyFrame,
    contingents: pl.LazyFrame | None,
    facility_mappings: pl.LazyFrame,
    pack: ResolvedRulepack,
    facility_currency: pl.LazyFrame,
    fx: FacilityFx,
) -> pl.LazyFrame:
    """Expand Multiple Option Facility (MOF) parent rows into per-sub waterfall rows.

    For non-MOF parents (no ``child_type='facility'`` descendants), the input
    row passes through unchanged with empty ``_exposure_suffix`` and null
    ``mof_risk_type`` — downstream :func:`select_exprs` therefore uses the
    parent's own ``risk_type`` and ``counterparty_reference``.

    For MOF parents, the parent row is replaced by:
        - One waterfall row per eligible descendant sub-facility with
          positive headroom, sorted by descending SA CCF - the one the row
          will be priced at (:func:`_sub_ranking_sa_ccf`; tie-break:
          alphabetical risk_type, then descendant reference).
        - At most one residual row when ``parent_headroom`` exceeds the
          sum of sub allocations — emitted at the parent's own ``risk_type``
          and ``counterparty_reference``.

    **Each sub row is priced as the sub-limit's OWN item (P1.452).** PS1/26 Art.
    111(1)(b) prices an off-balance-sheet item at "the percentage specified in
    the corresponding row of Column B" of Table A1, and CRR Art. 111(1) / Art.
    166(8) / (10) assign each item to its own Annex I / Art. 166 category. So a
    sub row takes, from the SUB, outright - never coalesced to the umbrella,
    because a null there carries meaning:

    - its ``risk_type`` (resolved from its own ``obs_product`` through the
      regime's ``obs_product_to_risk_type`` map when it states none, so a sub
      described only by its product gets a row rather than falling into the
      residual), its counterparty, limit, currency and ``committed`` flag;
    - ``underlying_risk_type`` - null means "not a commitment to issue", so no
      Art. 111(1)(c) cap: a cash sub under an umbrella tagged as an LC
      commitment is not capped at 20%;
    - ``is_uk_residential_mortgage_commitment`` - tri-state, null means "derive
      Row 4(b) on the row's own evidence", so an umbrella's explicit False does
      not suppress it. The one fall-back: a sub that states nothing takes an
      umbrella's True (:func:`_sub_residential_flag`), so a silent sub-line of a
      flagged mortgage umbrella is not moved off Row 4(b)'s 50%;
    - ``is_purchased_receivable_commitment`` (PS1/26 Art. 166A(5)),
      ``is_short_term_trade_lc`` (CRR Art. 166(8)(b)) and ``obs_product``;
    - ``FACTS_OF_ANY_EXPOSURE``: its default flag (an umbrella's is already on it,
      ``facility_default``) and its purchased-receivables pool inputs.

    The trade-LC flag reaches every consumer of it, read against the row's
    (umbrella's) dates: the Art. 162(3) one-day M floor on RESIDUAL maturity -
    so in the final year of any umbrella - and the SA six-month trade windows /
    Art. 121(6)(b) exemption on ORIGINAL maturity.

    **Held on the umbrella pending the owner's decision:** ``value_date`` /
    ``maturity_date`` / ``original_maturity_years`` (the CRR Annex I 2(b)/3(b) original-maturity split, and
    IRB M), ``is_obs_commitment`` and ``ccf_modelled``. Under a committed,
    limited umbrella the headroom a sub takes is still the umbrella's commitment
    (the SF-02 rule below), so a shorter-dated or issued-item sub-line must not
    lower the CCF on its own terms until that is decided. ``ead_modelled`` also
    stays the umbrella's, so it is copied onto every sub and residual row - a
    separate open defect (it multiplies the single facility exposure value of
    PS1/26 Art. 166D(3)), not settled here. ``is_revolving`` and the other
    ``_FACILITY_QRRE_COUPLED_COLUMNS`` stay the root's (P1.355).

    Allocation rule per parent (every amount in the PARENT's currency):
        sub_headroom_i = max(0, sub_limit_i - sub_drawn_i)         # per-sub netting,
                         x fx(sub currency -> parent currency)      # in the sub's currency
        cum_i          = sum(sub_headroom_j for j <= i)
        allocation_i   = min(sub_headroom_i,
                             max(0, parent_headroom - cum_{i-1}))

    A sub-facility's OWN ``committed`` flag governs its row (review finding
    SF-02 — sub rows carry the parent's columns, so the final ``committed``
    filter that CM-01 removed used to drop every committed sub-line under an
    uncommitted umbrella; the sub's flag now acts only through its
    ``mof_risk_type`` and its eligibility below). An uncommitted sub-line is a UCC
    commitment (CM-01): it is weighted and emitted in the ``LR`` bucket, and it
    takes a slice of the umbrella's headroom only where the umbrella has not
    already committed that headroom — an uncommitted umbrella (whose residual is
    UCC as well) or one with no limit. Under a committed umbrella with a limit
    the whole headroom is the umbrella's commitment, so the cancellable sub-line
    takes nothing and the residual keeps the umbrella's risk type, as before.

    A sub-facility whose limit cannot be expressed in the parent's currency (no
    FX rate, HIE005) has a null headroom and takes no slice; the residual
    carries it.

    **Float dust.** "Positive" headroom, slice and residual all mean "above the
    rounding residue of the sums they are differences of"
    (:func:`_exceeds_headroom_dust`). Where sub-lines exactly cover the
    umbrella's headroom, ``parent_headroom - sum(allocation)`` is one ulp either
    side of zero in binary, its sign set by summation order; a bare ``> 0`` gate
    emitted a ``_RESIDUAL`` row for the positive ulp, so the row set varied
    between in-memory and spill-edge runs (escape log 2026-11-24).

    Args:
        facility_with_drawn: One row per parent with ``_is_mof_parent`` flag,
            aggregate ``undrawn_amount`` (= parent_headroom), parent fields,
            and ``share_counterparty_reference`` (suppressed for MOF parents).
        facilities: Facilities frame; supplies each sub-facility's own
            risk_type / obs_product, counterparty_reference, limit, currency,
            committed flag and item-nature columns.
        root_lookup: Output of :func:`graph.build_facility_root_lookup`.
        loans: Loans frame; per-sub drawn aggregates net each sub's headroom.
        contingents: Contingents frame (optional); same role as loans.
        facility_mappings: Mappings between facilities and children.
        pack: The run's resolved rulepack - the ``obs_product_to_risk_type``
            map and the ``firb_uses_sa_ccf`` Feature (:func:`_sub_ranking_sa_ccf`).
        facility_currency: Facility -> currency lookup for per-sub netting.
        fx: The run's resolved rates (:func:`facility_fx.build_facility_fx`).

    Returns:
        LazyFrame with the same column shape as the input, plus three
        expansion columns (``_exposure_suffix``, ``mof_risk_type``,
        ``mof_risk_type_source``) populated per emitted row.
    """
    # Add expansion columns with defaults — non-MOF rows keep these defaults.
    expanded = facility_with_drawn.with_columns(
        [
            pl.lit("").alias("_exposure_suffix"),
            pl.lit(None).cast(pl.String).alias("mof_risk_type"),
            pl.lit(None).cast(pl.String).alias("mof_risk_type_source"),
        ]
    )

    non_mof_rows = expanded.filter(~pl.col("_is_mof_parent"))
    mof_parents = expanded.filter(pl.col("_is_mof_parent"))

    # Per-sub netting: aggregate loans/contingents at the directly-mapped
    # facility level (NOT rolled up to root), in that facility's currency. This
    # is what lets the waterfall reflect actual sub-level utilisation rather
    # than parent-level totals.
    def _per_sub_drawn(frame: pl.LazyFrame | None, child_type: str, out_col: str) -> pl.LazyFrame:
        if frame is None:
            return pl.LazyFrame(schema={"_sub_ref": pl.String, out_col: pl.Float64})
        rows = facility_utilisation_rows(
            frame,
            child_type,
            facility_mappings,
            root_lookup,
            facility_currency,
            fx,
            to_root=False,
        )
        return (
            rows.group_by("_netting_facility")
            .agg((pl.col("_amount") * pl.col("_fx_factor")).sum().alias(out_col))
            .rename({"_netting_facility": "_sub_ref"})
        )

    loan_per_sub = _per_sub_drawn(loans, "loan", "sub_drawn_loans")
    cont_per_sub = _per_sub_drawn(contingents, "contingent", "sub_drawn_contingents")

    # Pull sub-facility attributes from the facilities frame — risk_type,
    # counterparty, limit, currency and the committed flag (defaulting to True).
    # Scratch: `_sub_*` columns drive the per-sub waterfall — `_sub_risk_type`
    # / `_sub_counterparty` are written into the sub-row's `mof_risk_type` /
    # `share_counterparty_reference`; `_sub_limit` feeds `sub_headroom`;
    # `_sub_committed` gates which umbrellas an uncommitted sub-line may take
    # headroom from (its UCC pricing is already in `_sub_risk_type`);
    # `_sub_currency` converts the sub's headroom into the parent's currency;
    # `_sub_ref` is the join key and is also baked into `_exposure_suffix`
    # so each waterfall row gets a unique `<facility>_UNDRAWN_<sub>` reference.
    # The `_sub_<column>` copies of `sub_item_columns` are the sub-limit's OWN
    # item nature, written over the umbrella's on its row (P1.452).
    # All scratch columns are dropped via `helper_cols` before concat.
    # `committed` is loader-defaulted (schema default True), so we can
    # read it directly here.
    sub_item_columns = (
        "underlying_risk_type",
        "is_uk_residential_mortgage_commitment",
        "is_purchased_receivable_commitment",
        "is_short_term_trade_lc",
        "obs_product",
        *FACTS_OF_ANY_EXPOSURE,
    )
    # CRR Annex I / PS1/26 Table A1: a sub stating no risk_type is bucketed by
    # its own obs_product on the regime's map, exactly as the CCF stage fills a
    # blank risk_type - so it gets its own row instead of being dropped by the
    # null filter below. An explicit risk_type always wins.
    declared_risk_type = pl.col("risk_type")
    product_risk_type = build_product_to_risk_type_expr(
        pack.category_map("obs_product_to_risk_type").entries
    )
    own_risk_type = (
        pl.when(
            (declared_risk_type.is_null() | (declared_risk_type == ""))
            & product_risk_type.is_not_null()
        )
        .then(product_risk_type)
        .otherwise(declared_risk_type)
    )
    sub_facilities = facilities.select(
        [
            pl.col("facility_reference").alias("_sub_ref"),
            # CM-01: an uncommitted sub-line is a UCC commitment, weighted and
            # emitted in the LR bucket whatever risk_type it declared.
            pl.when(pl.col("committed").eq_missing(False))
            .then(pl.lit(UCC_RISK_TYPE))
            .otherwise(own_risk_type)
            .alias("_sub_risk_type"),
            pl.col("counterparty_reference").alias("_sub_counterparty"),
            pl.col("limit").alias("_sub_limit"),
            pl.col("committed").alias("_sub_committed"),
            pl.col("currency").alias("_sub_currency"),
            *(pl.col(column).alias(f"_sub_{column}") for column in sub_item_columns),
        ]
    )

    # Build (parent, sub) frame — only descendants that exist as actual
    # facilities with a risk type participate in the waterfall.
    descendants = (
        root_lookup.select(
            [
                pl.col("root_facility_reference").alias("facility_reference"),
                pl.col("child_facility_reference").alias("_sub_ref"),
            ]
        )
        .join(sub_facilities, on="_sub_ref", how="inner")
        .filter(pl.col("_sub_risk_type").is_not_null())
        .join(loan_per_sub, on="_sub_ref", how="left")
        .join(cont_per_sub, on="_sub_ref", how="left")
        .with_columns(
            sub_drawn=(
                pl.col("sub_drawn_loans").fill_null(0.0)
                + pl.col("sub_drawn_contingents").fill_null(0.0)
            ),
        )
        .with_columns(
            # In the SUB's currency; converted to the parent's below.
            _sub_own_headroom=(pl.col("_sub_limit") - pl.col("sub_drawn")).clip(lower_bound=0.0)
        )
    )

    # Join parent_headroom (= parent's undrawn_amount), sort by descending
    # SA CCF then risk_type then sub reference, and apply the waterfall. The
    # umbrella's commitment flag and dates are the ones the emitted sub row
    # carries, so the ranking CCF reads them (:func:`_sub_ranking_sa_ccf`).
    parent_headroom = mof_parents.select(
        [
            pl.col("facility_reference"),
            pl.col("undrawn_amount").alias("_parent_headroom"),
            pl.col("limit").alias("_parent_limit"),
            pl.col("committed").alias("_parent_committed"),
            pl.col("currency").alias("_parent_currency"),
            pl.col("is_obs_commitment").alias("_parent_is_obs_commitment"),
            pl.col("value_date").alias("_parent_value_date"),
            pl.col("maturity_date").alias("_parent_maturity_date"),
            pl.col("original_maturity_years").alias("_parent_original_maturity_years"),
            pl.col("is_uk_residential_mortgage_commitment").alias("_parent_resi_commitment"),
        ]
    )

    waterfall = (
        descendants.join(parent_headroom, on="facility_reference", how="inner")
        # An uncommitted sub-line takes a slice only of headroom the umbrella has
        # not already committed: an uncommitted umbrella, or one with no limit.
        # Under a committed, limited umbrella the headroom stays with the
        # umbrella's own risk type (the residual) - so CRR RWA, where LR is 0%,
        # cannot fall by moving it into the sub-line's UCC bucket.
        .filter(
            pl.col("_sub_committed").ne_missing(False)
            | pl.col("_parent_committed").eq_missing(False)
            | pl.col("_parent_headroom").is_null()
        )
        .pipe(
            with_facility_currency_factor,
            fx,
            amount_currency="_sub_currency",
            facility_currency="_parent_currency",
            factor="_sub_fx_factor",
        )
        # The Row 4(b) flag the sub row carries: the sub's own, an umbrella's
        # True filling a sub that states nothing (:func:`_sub_residential_flag`).
        # Composed before the ranking so both read the same flag.
        .with_columns(
            _sub_is_uk_residential_mortgage_commitment=_sub_residential_flag(
                "_sub_is_uk_residential_mortgage_commitment", "_parent_resi_commitment"
            )
        )
        # The sub's headroom in the PARENT's currency, which the waterfall caps
        # and emits in. Null where no rate exists (HIE005): no slice is taken.
        # The ranking CCF is the SA CCF the sub's row will be priced at - a
        # headroom WEIGHTING basis (worst case first), not a capital number.
        .with_columns(
            sub_headroom=pl.col("_sub_own_headroom") * pl.col("_sub_fx_factor"),
            sub_sa_ccf=_sub_ranking_sa_ccf(pack.feature("firb_uses_sa_ccf")),
        )
        .sort(
            ["facility_reference", "sub_sa_ccf", "_sub_risk_type", "_sub_ref"],
            descending=[False, True, False, False],
        )
        .with_columns(
            cum_sub_headroom=pl.col("sub_headroom").cum_sum().over("facility_reference"),
        )
        .with_columns(
            allocation=pl.min_horizontal(
                pl.col("sub_headroom"),
                (
                    pl.col("_parent_headroom")
                    - (pl.col("cum_sub_headroom") - pl.col("sub_headroom"))
                ).clip(lower_bound=0.0),
            ).clip(lower_bound=0.0)
        )
        # A sub-line sorted after the headroom is exhausted is left
        # ``H - (cum - h)``: exactly 0, or one ulp of the running sum in binary.
        .filter(
            _exceeds_headroom_dust(
                pl.col("allocation"), pl.col("_parent_limit"), pl.col("cum_sub_headroom")
            )
        )
    )

    # Build sub waterfall rows: replicate parent's row per sub, then override
    # the per-row attributes (allocation, risk_type, counterparty, suffix, and
    # the sub's own item-nature columns - outright, P1.452).
    # The helper columns are dropped at the end so the schema matches non-MOF.
    helper_cols = [
        "_sub_ref",
        "_sub_risk_type",
        "_sub_counterparty",
        "_sub_limit",
        "_sub_committed",
        "_sub_currency",
        *(f"_sub_{column}" for column in sub_item_columns),
        "sub_drawn_loans",
        "sub_drawn_contingents",
        "sub_drawn",
        "sub_sa_ccf",
        "_sub_own_headroom",
        "_sub_fx_factor",
        "sub_headroom",
        "cum_sub_headroom",
        "allocation",
        "_parent_headroom",
        "_parent_limit",
        "_parent_committed",
        "_parent_currency",
        "_parent_is_obs_commitment",
        "_parent_value_date",
        "_parent_maturity_date",
        "_parent_original_maturity_years",
        "_parent_resi_commitment",
    ]
    sub_rows = (
        mof_parents.join(waterfall, on="facility_reference", how="inner")
        .with_columns(
            [
                pl.col("allocation").alias("undrawn_amount"),
                pl.col("_sub_risk_type").alias("mof_risk_type"),
                pl.col("_sub_ref").alias("mof_risk_type_source"),
                pl.col("_sub_counterparty").alias("share_counterparty_reference"),
                (pl.lit("_") + pl.col("_sub_ref")).alias("_exposure_suffix"),
                *(pl.col(f"_sub_{column}").alias(column) for column in sub_item_columns),
            ]
        )
        .drop(helper_cols)
    )

    # Residual: parent_headroom - sum(allocation). Emitted only when positive,
    # at parent's own risk_type / counterparty (mof_risk_type stays null so
    # select_exprs falls back through pl.coalesce to the parent's risk_type -
    # the UCC bucket when the parent itself is uncommitted). "Positive" is read
    # past float dust: sub-lines that exactly cover the headroom leave one ulp
    # either side of zero, signed by summation order, which a bare "> 0" made a
    # row in some runs and not others. ``_alloc_magnitude`` - the largest running
    # sum a slice was cut from - is the scale that residue is a fraction of.
    parent_alloc_total = waterfall.group_by("facility_reference").agg(
        pl.col("allocation").sum().alias("_total_alloc"),
        pl.col("cum_sub_headroom").max().alias("_alloc_magnitude"),
    )
    residual_rows = (
        mof_parents.join(parent_alloc_total, on="facility_reference", how="left")
        .with_columns(
            _residual=(pl.col("undrawn_amount") - pl.col("_total_alloc").fill_null(0.0)).clip(
                lower_bound=0.0
            )
        )
        .filter(
            _exceeds_headroom_dust(pl.col("_residual"), pl.col("limit"), pl.col("_alloc_magnitude"))
        )
        .with_columns(
            undrawn_amount=pl.col("_residual"),
            _exposure_suffix=pl.lit("_RESIDUAL"),
        )
        .drop(["_total_alloc", "_alloc_magnitude", "_residual"])
    )

    return pl.concat([non_mof_rows, sub_rows, residual_rows], how="diagonal_relaxed")


def _derive_facility_share_members(
    facilities: pl.LazyFrame,
    facility_mappings: pl.LazyFrame,
    loans: pl.LazyFrame,
    contingents: pl.LazyFrame | None,
    root_lookup: pl.LazyFrame,
) -> pl.LazyFrame:
    """Derive the member set of every Facility Share, one row per member.

    A Facility Share is a single facility any of several counterparties may
    draw against. The member set is the union of

    - the facility's **own** ``counterparty_reference`` (Decision D3 — the
      owner is the legal borrower and can draw the whole line), and
    - the distinct ``counterparty_reference`` values on its descendant loans
      and contingents, each resolved to its root facility.

    A facility whose union has more than one member is a share. Including the
    owner changes DETECTION as well as allocation: a facility owned by A whose
    only mapped loan belongs to B has member set ``{A, B}`` and is a share,
    where the descendants-only rule saw one member and left the undrawn with A
    untouched.

    **Sub-facility owners are deliberately NOT a third limb.** A sub-facility's
    owner could only ever be a member of the root it hangs off, and a root with
    a sub-facility is by definition a MOF parent — the two sets are the same
    ``root_facility_reference`` column of ``root_lookup``. MOF parents are
    removed by the anti-join below, because their waterfall rows already carry
    each sub's own counterparty, so the allocation question does not arise and
    replicating them would multiply the waterfall. A sub-facility limb would
    therefore contribute only rows the anti-join deletes.

    Nothing is ranked here and nothing is drawn-weighted. A member with a GBP 1
    loan and a member with a GBP 10m loan are equal members, because either may
    draw the whole headroom; the choice is made on real priced RWA at the head
    of the aggregator.

    Args:
        facilities: Facilities frame; supplies the owner limb.
        facility_mappings: Mappings between facilities and children.
        loans: Loans frame; descendant counterparties come from here.
        contingents: Contingents frame (optional); descendants also come from here.
        root_lookup: Output of :func:`graph.build_facility_root_lookup`; used to
            roll descendants up to their root and to identify MOF parents.

    Returns:
        LazyFrame with columns:
            - facility_reference: a root/standalone facility that is a share.
            - _share_member_reference: one member of that share.
    """
    empty = pl.LazyFrame(
        schema={
            "facility_reference": pl.String,
            "_share_member_reference": pl.String,
        }
    )

    if not has_required_columns(
        facility_mappings, {"parent_facility_reference", "child_reference"}
    ):
        return empty

    # Gather (facility_reference, counterparty_reference) member pairs from the
    # facility's own owner and from its descendant loans and contingents. No
    # sub-facility limb — see the docstring: it could only ever key on a MOF
    # root, which the anti-join below removes.
    candidate_frames: list[pl.LazyFrame] = [
        # D3 — the facility's own owner is always a member.
        facilities.select([pl.col("facility_reference"), pl.col("counterparty_reference")]),
    ]

    loan_mappings = filter_mappings_by_child_type(facility_mappings, "loan")

    loan_with_parent = loans.select(
        [pl.col("loan_reference"), pl.col("counterparty_reference")]
    ).join(
        loan_mappings.select([pl.col("child_reference"), pl.col("parent_facility_reference")]),
        left_on="loan_reference",
        right_on="child_reference",
        how="inner",
    )
    loan_with_parent = resolve_to_root_facility(loan_with_parent, root_lookup)
    candidate_frames.append(
        loan_with_parent.select(
            [
                pl.col("aggregation_facility").alias("facility_reference"),
                pl.col("counterparty_reference"),
            ]
        )
    )

    if contingents is not None:
        cont_mappings = filter_mappings_by_child_type(facility_mappings, "contingent")

        cont_with_parent = contingents.select(
            [pl.col("contingent_reference"), pl.col("counterparty_reference")]
        ).join(
            cont_mappings.select([pl.col("child_reference"), pl.col("parent_facility_reference")]),
            left_on="contingent_reference",
            right_on="child_reference",
            how="inner",
        )
        cont_with_parent = resolve_to_root_facility(cont_with_parent, root_lookup)
        candidate_frames.append(
            cont_with_parent.select(
                [
                    pl.col("aggregation_facility").alias("facility_reference"),
                    pl.col("counterparty_reference"),
                ]
            )
        )

    members = (
        pl.concat(candidate_frames, how="diagonal_relaxed")
        .filter(pl.col("counterparty_reference").is_not_null())
        .unique(subset=["facility_reference", "counterparty_reference"])
    )

    # Only facilities with > 1 distinct member are Facility Shares.
    member_counts = members.group_by("facility_reference").agg(pl.len().alias("_member_count"))

    # MOF parents are excluded on the LOOKUP side rather than at the join, so a
    # MOF parent can never be offered a member and its waterfall / residual rows
    # can never be replicated.
    mof_parents = root_lookup.select(
        pl.col("root_facility_reference").alias("facility_reference")
    ).unique()

    return (
        members.join(member_counts, on="facility_reference", how="inner")
        .filter(pl.col("_member_count") > 1)
        .join(mof_parents, on="facility_reference", how="anti")
        .select(
            [
                pl.col("facility_reference"),
                pl.col("counterparty_reference").alias("_share_member_reference"),
            ]
        )
    )


def _resolve_waterfall_pack(
    pack: ResolvedRulepack | None, config: CalculationConfig | None
) -> ResolvedRulepack:
    """The rulepack the MOF waterfall reads: the run's, else the config's, else CRR.

    The CRR fallback is the no-config bootstrap path (unit tests calling the
    hierarchy helpers directly), matching the historical default of ranking the
    waterfall on CRR Annex I when no configuration was supplied.
    """
    if pack is not None:
        return pack
    if config is not None:
        return RulepackV0.from_config(config).pack
    return resolve("crr", date(2026, 1, 1))


@cites("PS1/26, paragraph 111")
def _sub_residential_flag(sub_col: str, umbrella_col: str) -> pl.Expr:
    """The Table A1 Row 4(b) flag a MOF sub row carries: the sub's own, else the umbrella's True.

    ``is_uk_residential_mortgage_commitment`` is tri-state, and a null means
    "derive Row 4(b) on the row's own evidence" (the CCF stage reads the exposure
    class, the obligor's country and the currency). So:

    - a sub that STATES the flag keeps it - True or False - because the row is
      priced as the sub-limit's own item (PS1/26 Art. 111(1)(b));
    - a sub that states nothing takes the umbrella's True: an affirmative
      statement about the whole commitment covers a sub-line that says nothing
      of itself, so a silent sub of a flagged mortgage umbrella is not moved
      from Row 4(b)'s 50% down to its own bucket;
    - an umbrella's False (or null) is NOT copied, so it cannot suppress the
      derivation on a sub that states nothing.

    Basel-3.1-only in effect: the CCF stage gates Row 4(b) on the
    ``firb_uses_sa_ccf`` Feature, so the flag is inert under CRR.

    Args:
        sub_col: The sub-limit's own flag.
        umbrella_col: The umbrella (root) facility's flag.
    """
    umbrella_true = pl.when(pl.col(umbrella_col).eq_missing(True)).then(pl.lit(True))
    return pl.coalesce(pl.col(sub_col), umbrella_true)


@cites("CRR Art. 111(1)")
@cites("PS1/26, paragraph 111")
def _sub_ranking_sa_ccf(table_a1_applies: bool) -> pl.Expr:
    """The SA conversion factor a MOF sub row will be priced at - what the waterfall ranks on.

    Composed from the same ``engine/ccf.py`` expressions, in the same order, as
    the SA carrier of ``CCFCalculator._compute_ccf``, on the columns the emitted
    sub row carries: the sub's own ``risk_type`` bucket with the UMBRELLA's
    ``is_obs_commitment`` (Table A1 row 5 vs row 3 residual), then

    - CRR (``table_a1_applies`` False): the Annex I 2(b)/3(b) original-maturity
      split of an ``OC`` bucket, on the umbrella's stated tenor or its dates;
    - Basel 3.1: Table A1 Row 4(b) where the row's flag is True (the sub's own,
      or the umbrella's True filling a silent sub - :func:`_sub_residential_flag`),
      then the PS1/26 Art. 111(1)(c) lower-of against the sub's
      ``underlying_risk_type``.

    Row 4(b) is ranked only on a stated flag: the CCF stage also derives it
    from the exposure class and the obligor's country, neither of which exists
    before classification. The ranking is a worst-case-first policy for
    allocating the umbrella's headroom, not regulation (neither regime mentions
    multiple-option facilities); its only regulatory content is that each slice
    is ranked on the factor it is priced at.

    Args:
        table_a1_applies: The ``firb_uses_sa_ccf`` Feature - PS1/26 Table A1
            (True) or CRR Annex I (False), as the CCF stage reads it.
    """
    ccf = sa_ccf_expression(
        "_sub_risk_type",
        is_basel_3_1=table_a1_applies,
        commitment_col="_parent_is_obs_commitment",
    )
    if not table_a1_applies:
        return oc_original_maturity_ccf_expression(
            ccf,
            original_maturity_days_expression(
                "_parent_value_date",
                "_parent_maturity_date",
                stated_years_col="_parent_original_maturity_years",
            ),
            risk_type_col="_sub_risk_type",
        )
    ccf = uk_residential_mortgage_ccf_expression(
        ccf, pl.col("_sub_is_uk_residential_mortgage_commitment").eq_missing(True)
    )
    return commitment_to_issue_ccf_expression(ccf, "_sub_underlying_risk_type")


def _exceeds_headroom_dust(amount: pl.Expr, *magnitudes: pl.Expr) -> pl.Expr:
    """True where ``amount`` is real positive headroom, not the residue of a difference of sums.

    Every headroom this module emits is a difference of sums - ``limit -
    sum(drawn)``, an MOF slice ``H - (cum - h)``, the residual ``H -
    sum(allocation)`` - so where the inputs make it exactly zero the binary result
    is one ulp of the amounts involved, positive or negative by summation order.
    The threshold is ``max(_HEADROOM_DUST_ABSOLUTE, _HEADROOM_DUST_RELATIVE x
    max(|magnitudes|))``; a null magnitude is ignored, and with none known the
    absolute floor applies alone. A null ``amount`` stays null, so a filter on it
    still drops the row, as the bare ``> 0`` did.

    Args:
        amount: The headroom, slice or residual being gated.
        magnitudes: The amounts the difference was taken between, or a bound on
            them (the facility's limit; the waterfall's running sum).

    Returns:
        Boolean expression: ``amount`` exceeds the summation-residue threshold.
    """
    magnitude = pl.max_horizontal(*(m.abs() for m in magnitudes))
    threshold = pl.max_horizontal(
        pl.lit(_HEADROOM_DUST_ABSOLUTE), magnitude * _HEADROOM_DUST_RELATIVE
    )
    return amount > threshold
