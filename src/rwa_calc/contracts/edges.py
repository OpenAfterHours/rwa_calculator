"""
Producer-sealed stage-edge contracts.

Pipeline position:
    Shared contracts-layer primitive — each pipeline stage seals its output
    frame against its edge contract at stage exit (via
    ``engine.materialise.materialise_sealed_edge``), and the frozen bundles
    validate the resulting brand in ``__post_init__``.

Key responsibilities:
- ``EdgeColumn`` / ``EdgeContract``: per-edge column declarations with
  null-semantics annotations and regulatory citations
- ``EdgeContract.conform``: assert required columns + dtypes (violations
  RAISE — a producer breaking its own output contract is a programming
  error, not a data-quality error), inject producer-owned defaults for
  absent optional columns, fill present-but-null Booleans (and only
  Booleans), strip undeclared scratch columns, emit canonical column order
- ``seal`` / ``sealed_edge_of``: brand a conformed frame with its edge name;
  the brand is an instance attribute and deliberately does NOT survive any
  frame transformation — a transformed frame is no longer the sealed frame

Conservatism gate:
    ``fill_null_default`` is legal on Boolean columns only, enforced when
    the contract is DECLARED. Float/String nulls are never filled — a silent
    ``0.0`` EAD/provision understates RWA (anti-conservative). Broadening
    this requires Risk sign-off; see ``data/column_spec.py`` and
    ``tests/contracts/test_boolean_defaults_only.py``.

References:
- docs/plans/target-architecture-migration.md (Phase 3)
- docs/plans/engine-defensiveness-boundary-hardening.md (root cause: no
  producer-enforced inter-stage column contract)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.data.column_spec import cast_to_declared
from rwa_calc.domain.branch_reasons import BRANCH_REASON_VOCABULARIES, reason_dtype
from rwa_calc.domain.table_keys import SA_RW_TABLE_KEY, table_key_dtype

if TYPE_CHECKING:
    from collections.abc import Mapping

    from polars._typing import PolarsDataType

    from rwa_calc.data.column_spec import ColumnSpec

_BRAND_ATTR = "_rwa_sealed_edge"

# Regulatory citation strings reused across several edge-column declarations.
# Extracted to module constants so each provenance literal is written once; the
# values stay byte-identical to the inline strings they replace.
_CITE_CRR_143 = "CRR Art. 143"
_CITE_CRR_159 = "CRR Art. 159"
_CITE_CRR_501 = "CRR Art. 501"
_CITE_PS126_92 = "PS1/26 Art. 92"

# The Basel 3.1 loan-split carriers, named once for all three of their sites: the
# SA dispatcher writes them (``engine/sa/b31_risk_weight_tables.py::
# with_b31_loan_split_parts``), the calculation edges below declare them, and OF
# 07.00 reads them (``reporting/kernel/rw_parts.py``). The secured share, the Art.
# 124F(1)(a) / 124H(1)(a) secured weight, and the Art. 124L residual weight.
LOAN_SPLIT_SECURED_SHARE_COL: str = "sa_loan_split_secured_share"
LOAN_SPLIT_SECURED_RW_COL: str = "sa_loan_split_secured_rw"
LOAN_SPLIT_RESIDUAL_RW_COL: str = "sa_loan_split_residual_rw"
LOAN_SPLIT_CARRIERS: tuple[str, str, str] = (
    LOAN_SPLIT_SECURED_SHARE_COL,
    LOAN_SPLIT_SECURED_RW_COL,
    LOAN_SPLIT_RESIDUAL_RW_COL,
)

# The firm's Basel 3.1 investment-grade assessment of an unrated non-SME corporate,
# where it sets the row's exposure-class weight (P1.475), named once for its three
# sites: the SA dispatcher writes it (``engine/sa/investment_grade.py``), the
# calculation edges below declare it, and OF 08.01 row 0200 reads it
# (``reporting/corep/c08.py``). Art. 122(6) on SA-branch rows, Art. 122(8)(b) on
# IRB-approach rows.
INVESTMENT_GRADE_ASSESSED_COL: str = "sa_investment_grade_assessed"

# The applied exposure class an exposure would have had were it not in default,
# named once for its two sites: the aggregator writes it beside the applied class
# (``engine/aggregator/aggregator.py::_add_exposure_class_applied``) and OF 07.00
# reads it to put memorandum rows 0300 / 0320 on the sheet of that class
# (``reporting/corep/c07_sheet_scope.py``; PS1/26 Annex II ¶54).
REPORTING_CLASS_PRE_DEFAULT_COL: str = "reporting_class_pre_default"

# The covered leg's OWN IRB exposure value before the cross-approach CCF swap,
# named once for its two sites: the CRM stage writes it where it re-values the
# covered part of an IRB leg at the SA conversion factor (``engine/crm/
# guarantees.py::_apply_cross_approach_ccf``), and the IRB stage settles the leg
# back on it wherever the guarantee is NOT finally SA risk-weight substituted —
# declined, or double default (``engine/irb/guarantee.py``; P1.398). Null where
# no swap.
CROSS_APPROACH_CCF_OWN_EAD_COL: str = "ead_pre_cross_approach_ccf"

# A guarantor leg's covered amount if every guarantee covered after the exposure's
# funded protection, as a share of the covered amount the CRM split gave it
# (P1.493), named once for its two sites: the CRM stage writes it on every guarantor
# leg (``engine/crm/guarantees.py``), below 1.0 only on an SA exposure whose
# Simple-Method / Art. 232 funded protection and guarantees together exceed it; the
# SA stage reads it when it places each guarantee before or after the funded
# protection and re-sizes the legs (``engine/crm/funded_first.py``,
# ``engine/sa/rw_adjustments.py::apply_protection_order``), then sets it to 1.0 on
# every leg it decided. Null on every row that is not a guarantor leg.
FUNDED_FIRST_COVER_SCALE_COL: str = "guarantee_funded_first_scale"

# The PS1/26 Art. 154(4A)(b) property-location carrier (P1.337), named once for its
# two sites: the hierarchy stage writes it from the collateral rows'
# ``property_country_code`` (``engine/hierarchy/property_location.py``) and the IRB
# post-model adjustments read it to keep the 10% mortgage RWEA floor off an exposure
# that is not "secured by UK residential immovable property"
# (``engine/irb/adjustments.py``). True only on POSITIVE evidence: a possibly-
# residential (any ``property_type`` but commercial, null included) ``real_estate``
# row located by an officially assigned non-GB ISO code (not a placeholder such as
# "ZZ") is pledged to the exposure, its immediate parent facility or its
# counterparty, AND no possibly-residential property that is in the UK or unlocated
# reaches the exposure by ANY route the CRM attaches real estate by
# (``collateral_links``, any ancestor facility, any real-estate alias, or property
# data — ``property_type`` / ``ltv`` — on the loan row itself). Anything else reads
# False — and the floor applies.
NON_UK_RESIDENTIAL_SECURITY_COL: str = "re_collateral_residential_non_uk_only"


class EdgeContractViolation(Exception):
    """A frame failed its edge contract, or a bundle field lacks its brand.

    This is the programming-error channel: a producing stage emitting a
    frame that violates its own declared output contract is a code defect,
    never a data-quality condition — so it raises instead of accumulating
    a ``CalculationError``.
    """


@dataclass(frozen=True, slots=True)
class LossyCast:
    """A declared column supplied in a dtype whose cast can destroy values.

    The reporting channel's counterpart to ``EdgeContractViolation``: at the
    INPUT boundary a dtype mismatch is a data-quality finding, not a
    programming error, so ``conform_lenient`` returns these instead of
    raising. The loader maps each one to a ``CalculationError`` (DQ014).

    Carries the two dtypes rather than just the column name because the
    remedy is dtype-specific — the feed must re-send ``column`` typed as
    ``declared`` — and because the pair is the whole evidence: no value was
    inspected (see ``EdgeContract.conform_lenient``).

    Attributes:
        column: The declared column as named on the edge.
        supplied: The dtype the external data actually arrived in.
        declared: The dtype this edge declares, which the seal casts to.
    """

    column: str
    supplied: PolarsDataType
    declared: PolarsDataType


@dataclass(frozen=True, slots=True)
class EdgeColumn:
    """Declarative contract for one column at a stage edge.

    Attributes:
        dtype: Exact Polars dtype the producer emits. A mismatch is a
            contract violation — ``conform`` never re-casts.
        required: When True the producer must emit the column; ``conform``
            raises if it is absent. When False an absent column is injected
            as ``default`` cast to ``dtype``.
        default: Producer-owned value injected when an optional column is
            absent. ``None`` injects a typed null column. Must be ``None``
            for required columns (the producer emits them; a default would
            be dead config).
        fill_null_default: Fill present-but-null values with ``default``.
            Boolean columns only — enforced at contract declaration
            (conservatism gate; Float/String nulls are never filled).
        null_meaning: Documented semantics of a null value (e.g. tri-state
            flags where null means "unknown", which must not collapse to a
            filled value).
        citation: Regulatory citation for derived columns (e.g.
            ``effectively_secured`` ← CRR Art. 230).
        inject: Only meaningful with ``required=False``. When False the
            column is CONDITIONAL — declared (validated, never stripped)
            when the producing sub-step ran, but NOT injected when absent.
            Preserves presence semantics for downstream consumers whose
            branches are still presence-gated; flip to inject=True
            consumer-group by consumer-group as those guards are deleted
            (verified null-path-equivalent). Lesson recorded 2026-06-12:
            blanket-injecting guarantee columns made the SA/IRB
            substitution machinery execute on null data and moved IRB risk
            weights — caught by the parity gate.
    """

    dtype: PolarsDataType
    required: bool = True
    default: object = None
    fill_null_default: bool = False
    null_meaning: str | None = None
    citation: str | None = None
    inject: bool = True


@dataclass(frozen=True)
class EdgeContract:
    """The full column contract for one stage edge.

    ``columns`` insertion order is the edge's canonical column order —
    ``conform`` re-orders its output to match.
    """

    name: str
    columns: dict[str, EdgeColumn] = field(default_factory=dict)

    def __post_init__(self) -> None:
        problems: list[str] = []
        for col_name, col in self.columns.items():
            if col.fill_null_default and col.dtype != pl.Boolean:
                problems.append(
                    f"{col_name}: fill_null_default is legal on Boolean columns only "
                    f"(got {col.dtype}); Float/String null fills are anti-conservative "
                    "and require Risk sign-off"
                )
            if col.fill_null_default and col.default is None:
                problems.append(f"{col_name}: fill_null_default=True requires a non-None default")
            if col.required and col.default is not None:
                problems.append(
                    f"{col_name}: a default on a required column is dead config — "
                    "drop the default or mark the column optional"
                )
            if col.required and not col.inject:
                problems.append(
                    f"{col_name}: inject=False is meaningless on a required column — "
                    "required asserts presence; mark the column optional"
                )
        if problems:
            raise ValueError(f"invalid edge contract '{self.name}':\n  " + "\n  ".join(problems))

    def conform(self, lf: pl.LazyFrame) -> pl.LazyFrame:
        """Validate ``lf`` against this contract and normalise its shape.

        Raises ``EdgeContractViolation`` (listing every problem at once)
        when a required column is missing or a declared column's dtype
        does not match. Otherwise: injects absent optional columns with
        their producer-owned defaults, fills present-but-null Boolean
        columns declared ``fill_null_default``, strips undeclared scratch
        columns, and emits columns in contract order.
        """
        schema = lf.collect_schema()
        present = dict(schema)

        violations: list[str] = []
        for col_name, col in self.columns.items():
            actual = present.get(col_name)
            if actual is None:
                if col.required:
                    violations.append(f"missing required column '{col_name}'")
                continue
            if actual != col.dtype:
                violations.append(
                    f"column '{col_name}' has dtype {actual}, contract requires {col.dtype}"
                )
        if violations:
            raise EdgeContractViolation(
                f"edge '{self.name}' contract violated:\n  " + "\n  ".join(violations)
            )

        additions = [
            pl.lit(col.default).cast(col.dtype).alias(col_name)
            for col_name, col in self.columns.items()
            if col_name not in present and col.inject
        ]
        if additions:
            lf = lf.with_columns(additions)

        fills = [
            pl.col(col_name).fill_null(pl.lit(col.default).cast(pl.Boolean))
            for col_name, col in self.columns.items()
            if col.fill_null_default and col_name in present
        ]
        if fills:
            lf = lf.with_columns(fills)

        emitted = [
            col_name for col_name, col in self.columns.items() if col.inject or col_name in present
        ]
        return lf.select(emitted)

    def conform_lenient(self, lf: pl.LazyFrame) -> tuple[pl.LazyFrame, list[str], list[LossyCast]]:
        """Input-boundary variant of ``conform`` — external data never raises.

        The loader boundary accumulates data-quality errors instead of
        raising (input validation is non-blocking), so this variant:
        injects missing REQUIRED columns as typed nulls and returns their
        names (the caller maps them to ``CalculationError``s), casts
        mismatched dtypes with ``strict=False`` (invalid values become
        null — never an exception), then applies the same default
        injection, Boolean-only null fill, scratch strip, and canonical
        order as ``conform``.

        Returns ``(frame, missing_required, lossy)``. The two reported
        lists are DIFFERENT findings with different remedies and must not
        be conflated: a missing column has to be ADDED to the feed, an
        unreadable one has to be RE-TYPED and re-sent.

        Why the lossy cast is reported at all
        -------------------------------------
        ``strict=False`` turns a value it cannot convert into null, and
        the input-domain gate's rule is — correctly — that null is never a
        domain violation. So without this signal a value that could not be
        READ is indistinguishable from one that was never SUPPLIED, and
        both are indistinguishable from a legitimate zero. Measured: a GBP
        1,000,000 exposure whose ``drawn_amount`` arrives as the string
        ``"1,000,000.00"`` (an ordinary CSV export with a thousands
        separator) publishes ``ead_final = rwa_final = 0.00`` against a
        correct GBP 200,000, with an empty error list — a 100% capital
        understatement on a populated-looking row
        (``tests/robustness/test_cast_failures.py``).

        Note the irony, because someone will otherwise re-derive the
        deletion argument and remove this: declared-vs-actual dtype drift
        is exactly what ``validate_schema_to_errors`` checked before Phase
        0 deleted it as "structurally incapable of firing" (``git show
        6216ba41``, DQ003 kept reserved). That deletion was CORRECT — it
        ran DOWNSTREAM of this cast, where the mismatch had already been
        normalised away. The same check UPSTREAM of the cast fires on real
        customer data, which is why the code is DQ014 and not DQ003.

        What counts as lossy, and why not everything
        --------------------------------------------
        Only a mismatch whose cast can CHANGE a value is reported
        (``_is_value_preserving``): a String into a declared numeric /
        temporal / Boolean, a float into a declared integer or String,
        anything into a nested dtype. A writer's own type choice — any
        integer into any integer or float, an all-``Null`` column into
        anything, Float32 -> Float64, Date -> Datetime — is normal on
        clean feeds and is NOT reported, because a signal that fires on
        every run is not a signal. Measured over the full suite before
        this change: 80 distinct (edge, column, supplied, declared)
        mismatches occur, 79 of them of exactly those benign shapes, and
        the single reported one is the String -> Float64 that
        ``tests/contracts/test_edge_contracts.py`` injects deliberately.

        This is a SCHEMA-only test: ``present[col] != col.dtype`` is known
        from ``collect_schema()``, which ``conform`` already calls. No
        materialisation, no row scan, no ``collect()`` — this runs on every
        table of every run, so it must stay free. The consequence is that
        the finding is the DTYPE DRIFT, not a count of destroyed values:
        counting ``value.is_not_null() & cast.is_null()`` would need every
        input table materialised at the loader boundary. A String amount
        column is a feed defect whether or not today's rows happen to
        parse, and it carries the same remedy either way.
        """
        schema = lf.collect_schema()
        present = dict(schema)

        missing_required = [
            col_name
            for col_name, col in self.columns.items()
            if col.required and col_name not in present
        ]

        additions = [
            pl.lit(None if col.required else col.default).cast(col.dtype).alias(col_name)
            for col_name, col in self.columns.items()
            if col_name not in present and (col.required or col.inject)
        ]
        if additions:
            lf = lf.with_columns(additions)

        mismatched = [
            (col_name, present[col_name], col.dtype)
            for col_name, col in self.columns.items()
            if col_name in present and present[col_name] != col.dtype
        ]
        if mismatched:
            lf = lf.with_columns(
                [
                    cast_to_declared(col_name, supplied, declared, strict=False)
                    for col_name, supplied, declared in mismatched
                ]
            )
        lossy = [
            LossyCast(column=col_name, supplied=supplied, declared=declared)
            for col_name, supplied, declared in mismatched
            if not _is_value_preserving(supplied, declared)
        ]

        # Boolean fills strictly AFTER the cast pass — an inferred pl.Null
        # column must be Boolean before fill_null can coerce its literal
        # (ordering is load-bearing; mirrors loader.enforce_schema).
        fills = [
            pl.col(col_name).fill_null(pl.lit(col.default).cast(pl.Boolean))
            for col_name, col in self.columns.items()
            if col.fill_null_default and col_name in present
        ]
        if fills:
            lf = lf.with_columns(fills)

        emitted = [
            col_name
            for col_name, col in self.columns.items()
            if col.required or col.inject or col_name in present
        ]
        return lf.select(emitted), missing_required, lossy

    def empty_frame(self) -> pl.LazyFrame:
        """A zero-row, schema-complete, sealed frame for this edge."""
        empty = pl.LazyFrame(schema={col_name: col.dtype for col_name, col in self.columns.items()})
        return brand(empty, self.name)


def seal(lf: pl.LazyFrame, edge: EdgeContract) -> pl.LazyFrame:
    """Conform ``lf`` to ``edge`` and brand the result.

    The contracts-level primitive: pipeline stages go through
    ``engine.materialise.materialise_sealed_edge`` (which also materialises
    the plan); tests and fixture builders call ``seal`` directly.
    """
    return brand(edge.conform(lf), edge.name)


def reseal_with(
    frame: pl.LazyFrame,
    columns: Mapping[str, pl.Expr],
    edge: EdgeContract,
) -> pl.LazyFrame:
    """Add/overwrite ``columns`` on an already-sealed frame and re-seal it.

    THE sanctioned way to mutate-and-rebrand a frame that has already passed a
    producer seal. Sealing a frame twice is otherwise a smell — the brand is
    meant to prove the frame is exactly what the producing stage emitted — so
    this helper makes the ONE legitimate post-seal mutation explicit and
    greppable, rather than letting bare ``seal(frame.with_columns(...))`` calls
    proliferate and blur where re-branding happens.

    Every added/overwritten column MUST already be declared on ``edge`` (as a
    required or optional column). This is enforced up front: an undeclared
    column raises ``EdgeContractViolation`` rather than being silently stripped
    by ``conform`` (which would drop the mutation without a trace), so the
    re-brand stays faithful to the producer-seal contract.

    Args:
        frame: An already-sealed frame. The incoming brand is not checked —
            the caller owns provenance and ``conform`` re-validates the full
            shape regardless.
        columns: Column-name -> expression to add or overwrite before re-seal.
        edge: The edge to conform-and-brand against — normally the SAME edge
            the frame was originally sealed for.

    Raises:
        EdgeContractViolation: if any name in ``columns`` is not declared on
            ``edge`` (the mutation would otherwise vanish at conform time).
    """
    undeclared = [name for name in columns if name not in edge.columns]
    if undeclared:
        raise EdgeContractViolation(
            f"reseal_with: columns {sorted(undeclared)} are not declared on edge "
            f"'{edge.name}' — conform would strip them, silently dropping the "
            "mutation; declare them on the edge first"
        )
    mutated = frame.with_columns([expr.alias(name) for name, expr in columns.items()])
    return seal(mutated, edge)


def seal_lenient(
    lf: pl.LazyFrame, edge: EdgeContract
) -> tuple[pl.LazyFrame, list[str], list[LossyCast]]:
    """Leniently conform ``lf`` to ``edge``, brand it, report both findings.

    The loader-boundary seal: missing required columns are injected as
    typed nulls and returned by name, and columns supplied in a dtype the
    cast can destroy are returned as :class:`LossyCast`, so the caller can
    accumulate data-quality errors instead of raising (DQ001 / DQ014 —
    ``engine/loader.py::_seal_table``).
    """
    conformed, missing, lossy = edge.conform_lenient(lf)
    return brand(conformed, edge.name), missing, lossy


def brand[FrameT: (pl.LazyFrame, pl.DataFrame)](lf: FrameT, edge_name: str) -> FrameT:
    """Mark ``lf`` as sealed for ``edge_name``.

    Branch exits brand collected DataFrames; everything else brands
    LazyFrames — ``setattr`` works identically on both, and the type
    parameter keeps the identity typing.

    The brand is a plain instance attribute: any transformation returns a
    NEW LazyFrame without it, so only the exact object that went through
    the seal carries the brand. That is load-bearing — a derived frame has
    not been validated and must not claim to be sealed.
    """
    setattr(lf, _BRAND_ATTR, edge_name)
    return lf


def sealed_edge_of(lf: pl.LazyFrame) -> str | None:
    """The edge name ``lf`` was sealed for, or None if unsealed."""
    return getattr(lf, _BRAND_ATTR, None)


def require_brand(
    lf: pl.LazyFrame,
    edge_name: str | tuple[str, ...],
    *,
    owner: str,
    field_name: str,
) -> None:
    """Raise unless ``lf`` carries one of the accepted edge brands.

    Called from bundle ``__post_init__`` for fields registered in
    ``contracts.bundles.SEALED_FRAME_FIELDS``. A tuple means the field
    legitimately carries more than one producer's seal (e.g. a frame that
    is replaced by a later optional stage sealing the same shape).
    """
    accepted = (edge_name,) if isinstance(edge_name, str) else edge_name
    found = sealed_edge_of(lf)
    if found in accepted:
        return
    wanted = " or ".join(f"'{name}'" for name in accepted)
    if found is None:
        raise EdgeContractViolation(
            f"{owner}.{field_name} requires a frame sealed for edge {wanted}, "
            "got an unsealed frame — construct it via the stage producer or a "
            "contract-derived test builder (transforming a sealed frame removes "
            "its brand)"
        )
    raise EdgeContractViolation(
        f"{owner}.{field_name} requires a frame sealed for edge {wanted}, "
        f"got a frame sealed for '{found}'"
    )


def edge_columns_from_specs(
    schema: Mapping[str, ColumnSpec],
    *,
    boolean_fill: bool = True,
) -> dict[str, EdgeColumn]:
    """Seed edge columns from an existing ``ColumnSpec`` schema.

    Maps ``ColumnSpec(dtype, default, required)`` onto ``EdgeColumn``; with
    ``boolean_fill`` (the default), Boolean columns that carry a non-None
    default also fill present-but-null values — preserving the loader's
    ``enforce_schema`` semantics when an input-table schema becomes an edge
    contract.
    """
    return {
        col_name: EdgeColumn(
            dtype=spec.dtype,
            required=spec.required,
            default=None if spec.required else spec.default,
            fill_null_default=(
                boolean_fill
                and not spec.required
                and spec.dtype == pl.Boolean
                and spec.default is not None
            ),
        )
        for col_name, spec in schema.items()
    }


def _is_value_preserving(supplied: PolarsDataType, declared: PolarsDataType) -> bool:
    """Is a ``supplied`` -> ``declared`` cast one a clean feed legitimately needs?

    The rule behind the lossy-cast finding
    (:meth:`EdgeContract.conform_lenient`). True means the mismatch is a
    writer's type choice rather than a corrupted column, so it is NOT
    reported:

    - an all-``Null`` column (an unpopulated optional input, or a Polars
      literal null) — there are no values to lose;
    - an integer into any integer or float. A whole-pound amount written
      as Int64 into a declared Float64, a CQS written as Int64 into a
      declared Int8: measured across this estate's suite, integer -> integer
      mismatches occur on 150+ seals and every one is benign, because the
      declared width IS the column's regulatory domain (CQS is Int8
      because CQS is 1-6);
    - Float32 -> Float64, and Date -> Datetime.

    Everything else is reported: a String into a declared numeric /
    temporal / Boolean (the cast NULLS every value it cannot parse — the
    defect this exists for), a float into a declared integer (the
    fractional part is discarded), a numeric into a declared String (a
    Float64 key renders as ``"123.0"`` and silently joins to nothing), and
    anything into a nested List/Struct. Unrecognised combinations fall
    through to False — an unknown mismatch is reported rather than waved
    through, because under-reporting is the failure mode being fixed.

    The residual hole, stated rather than hidden: an integer that does not
    FIT its declared width (an Int64 12345 into an Int8 ``cqs``) is nulled
    by this cast and passes unreported. That is a value-level fact and no
    schema-only check can see it; the input-domain gate that owns value
    domains cannot see it either, because it reads the frame AFTER this
    cast, where the offending value is already null. Closing it needs a
    row-level probe at the seal, which is not free and is not this
    function's job.
    """
    if supplied == pl.Null:
        return True
    if supplied.is_integer() and (declared.is_integer() or declared.is_float()):
        return True
    if supplied == pl.Float32 and declared == pl.Float64:
        return True
    return supplied == pl.Date and declared == pl.Datetime


# ---------------------------------------------------------------------------
# Edge definitions — loader (raw input tables)
# ---------------------------------------------------------------------------


def _raw_table_edges() -> dict[str, EdgeContract]:
    """Per-table loader edge contracts, seeded from the input schemas.

    Keys are ``RawDataBundle`` frame field names; edge names carry the
    ``raw_`` prefix. The loader seals every table it loads against these
    (leniently — missing required columns become data-quality errors), and
    the contract-derived test builders construct frames through the same
    seal so test bundles are shape-identical to production-loaded ones.
    """
    from rwa_calc.data import schemas

    table_schemas = {
        "facilities": schemas.FACILITY_SCHEMA,
        "loans": schemas.LOAN_SCHEMA,
        "counterparties": schemas.COUNTERPARTY_SCHEMA,
        "facility_mappings": schemas.FACILITY_MAPPING_SCHEMA,
        "org_mappings": schemas.ORG_MAPPING_SCHEMA,
        "lending_mappings": schemas.LENDING_MAPPING_SCHEMA,
        "contingents": schemas.CONTINGENTS_SCHEMA,
        "collateral": schemas.COLLATERAL_SCHEMA,
        "collateral_links": schemas.COLLATERAL_LINK_SCHEMA,
        "guarantees": schemas.GUARANTEE_SCHEMA,
        "provisions": schemas.PROVISION_SCHEMA,
        "ratings": schemas.RATINGS_SCHEMA,
        "equity_exposures": schemas.EQUITY_EXPOSURE_SCHEMA,
        "ciu_holdings": schemas.CIU_HOLDINGS_SCHEMA,
        "specialised_lending": schemas.SPECIALISED_LENDING_SCHEMA,
        "fx_rates": schemas.FX_RATES_SCHEMA,
        "model_permissions": schemas.MODEL_PERMISSIONS_SCHEMA,
        "securitisation_allocations": schemas.SECURITISATION_ALLOCATION_SCHEMA,
        "securitisation_positions": schemas.SECURITISATION_POSITION_SCHEMA,
        # Multi-entity reporting registries (CRR Art. 6 / 11-18). Loader edges so
        # the per-table coverage contract (one edge per RawDataBundle LazyFrame
        # field, test_edge_contracts.py) holds and the contract-derived test
        # builders default them to None when absent. Loaded via the standard
        # optional-table seal path, but intentionally NOT in SEALED_FRAME_FIELDS
        # (mirrors cva_*) — consumed by the scope resolver before any sealed
        # downstream edge.
        "reporting_entities": schemas.REPORTING_ENTITY_SCHEMA,
        "book_entity_mappings": schemas.BOOK_ENTITY_MAPPING_SCHEMA,
        # P8.60 — BA-CVA counterparty inputs. A loader edge so the per-table
        # coverage contract (one edge per RawDataBundle frame field) holds and
        # the contract-derived test builders default it to None when absent.
        # The field is intentionally NOT in SEALED_FRAME_FIELDS — callers that
        # supply the CVA book directly attach an unbranded frame.
        "cva_counterparties": schemas.CVA_COUNTERPARTY_SCHEMA,
        # P8.62 — full BA-CVA hedge inputs. Same per-table coverage contract as
        # cva_counterparties; not in SEALED_FRAME_FIELDS (callers attach an
        # unbranded frame alongside the CVA book).
        "cva_hedges": schemas.CVA_HEDGE_SCHEMA,
    }
    return {
        field_name: EdgeContract(name=f"raw_{field_name}", columns=edge_columns_from_specs(schema))
        for field_name, schema in table_schemas.items()
    }


RAW_TABLE_EDGES: dict[str, EdgeContract] = _raw_table_edges()


def _sft_table_edges() -> dict[str, EdgeContract]:
    """Per-table loader edge contracts for the SFT (FCCM) raw input frames.

    SFT/FCCM separation Phase 4: the SFT trade / collateral frames load
    through the SAME standard seal path (``seal_lenient`` + edge contract)
    as the 18 traditional tables — ending CCR's status as the lone
    seal-bypassing input family. They live in a dedicated registry rather
    than ``RAW_TABLE_EDGES`` because the latter is contract-pinned to the
    ``RawDataBundle`` LazyFrame fields (``test_edge_contracts.py::
    test_covers_every_raw_data_bundle_frame_field``); the SFT frames hang
    off the composite ``RawSFTBundle`` leaf bundles, not off
    ``RawDataBundle`` directly. Keys are the leaf-bundle frame field names;
    edge names carry the ``raw_`` prefix to match the brands registered in
    ``contracts.bundles.SEALED_FRAME_FIELDS``.
    """
    from rwa_calc.data import schemas

    table_schemas = {
        "sft_trades": schemas.SFT_TRADE_SCHEMA,
        "sft_collateral": schemas.SFT_COLLATERAL_SCHEMA,
    }
    return {
        field_name: EdgeContract(name=f"raw_{field_name}", columns=edge_columns_from_specs(schema))
        for field_name, schema in table_schemas.items()
    }


SFT_TABLE_EDGES: dict[str, EdgeContract] = _sft_table_edges()


# ---------------------------------------------------------------------------
# Edge definitions — hierarchy exit
# ---------------------------------------------------------------------------


def _hierarchy_resolved_columns() -> dict[str, EdgeColumn]:
    """The columns HierarchyResolver always emits on the unified frame.

    Seeded from the observed schema (scripts/dump_hierarchy_exit_schema.py,
    2026-06-12): shape-stable across minimal/rich inputs and CRR/B31 after
    the loader-edge guard deletion — every column is required because the
    producer emits all of them unconditionally (absent inputs surface as
    typed nulls / neutral values, never as absent columns).
    """
    return {
        "exposure_reference": EdgeColumn(dtype=pl.String),
        "exposure_type": EdgeColumn(dtype=pl.String),
        "product_type": EdgeColumn(dtype=pl.String),
        "book_code": EdgeColumn(dtype=pl.String),
        # CRR Art. 113(6) core-UK-group 0% RW carrier. Additive scope column
        # threaded from the lending schemas (facility / loan / contingent) — and
        # projected onto the SA-CCR / SFT synthetic rows from their netting sets /
        # trades — so the SA final-RW override can read the row's own eligibility
        # after CRM; stripped at the branch-exit edge (never reaches the
        # aggregator). Optional with a False default + Boolean null-fill so an
        # untagged synthetic row and any diagonal-concat gap resolve to "not
        # eligible".
        "intragroup_zero_rw_eligible": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="CRR Art. 113(6)",
            null_meaning="False = not a core-UK-group intragroup exposure; the scope "
            "resolver sets True only on eligible individual-basis rows",
        ),
        # CRR Art. 148/150 IRB roll-out-plan flag — a firm-owned INPUT threaded
        # from the lending schemas (loan / facility / contingent) purely so it
        # survives to the aggregator exit for COREP C 08.07 / OF 08.07 col 0040
        # ("% subject to a roll-out plan"). Optional with a False default +
        # Boolean null-fill so CCR/SFT synthetic rows and any diagonal-concat gap
        # resolve to "not under a roll-out plan". Unlike intragroup_zero_rw_eligible
        # this is a pure pass-through: no stage sets it and it changes no RWA/EAD.
        "is_under_irb_rollout": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="CRR Art. 148",
            null_meaning="False = permanent partial use (not scheduled to move to IRB); "
            "the firm sets True on an SA exposure covered by an approved Art. 148 "
            "sequential-implementation (roll-out) plan",
        ),
        # PS1/26 Art. 110A due-diligence inputs, threaded from LOAN_SCHEMA and
        # CONTINGENTS_SCHEMA (the loader defaults the attestation to False there) to
        # the SA calculator: the SA004 census reads the attestation, and
        # ``apply_due_diligence_override`` reads the override weight. Undeclared, this
        # seal stripped both and the override was dead (P1.368). Optional with NO
        # default and NO null fill, deliberately unlike is_under_irb_rollout:
        # facility-undrawn, SA-CCR and SFT rows have no attestation field and must
        # stay null — filled to False they would make SA004 fire on every facility or
        # derivatives book, whatever the firm attested. Stripped at the branch exit.
        "due_diligence_performed": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            citation="PS1/26 Art. 110A",
            null_meaning="null = this row type has no attestation field (facility-undrawn, "
            "SA-CCR and SFT rows); the SA004 census does not count it. Loan and contingent "
            "rows are never null: the loader defaults an unreported attestation to False",
        ),
        "due_diligence_override_rw": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="PS1/26 Art. 122(4)",
            null_meaning="null = no due-diligence override; the SA risk weight stands",
        ),
        "counterparty_reference": EdgeColumn(dtype=pl.String),
        "value_date": EdgeColumn(dtype=pl.Date),
        "maturity_date": EdgeColumn(dtype=pl.Date),
        "lease_remaining_term_years": EdgeColumn(dtype=pl.Float64, required=False),
        "lease_residual_basis_ratio": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 134(7) / PS1/26 Art. 134(7)",
            null_meaning="null = no complete lease residual valuation pair",
        ),
        "lease_residual_inputs_invalid": EdgeColumn(dtype=pl.Boolean, required=False),
        "currency": EdgeColumn(dtype=pl.String),
        "funding_currency": EdgeColumn(
            dtype=pl.String,
            citation="CRR Art. 114(4)/(7) via Art. 235(3)",
            null_meaning=(
                "null = funding currency not separately reported; the Art. 235(3) "
                "domestic-CGCB funding limb falls back to the denomination currency"
            ),
        ),
        "drawn_amount": EdgeColumn(dtype=pl.Float64),
        "interest": EdgeColumn(dtype=pl.Float64),
        "undrawn_amount": EdgeColumn(dtype=pl.Float64),
        "nominal_amount": EdgeColumn(dtype=pl.Float64),
        "lgd": EdgeColumn(
            dtype=pl.Float64,
            null_meaning="null = no modelled LGD supplied (FIRB/SA rows)",
        ),
        "lgd_unsecured": EdgeColumn(dtype=pl.Float64),
        "has_sufficient_collateral_data": EdgeColumn(
            dtype=pl.Boolean,
            citation="CRR Art. 169A/169B",
            null_meaning="loader fills null->False; False = Foundation fallback",
        ),
        "beel": EdgeColumn(
            dtype=pl.Float64,
            citation="PS1/26 Art. 181(1)(h)(ii)",
        ),
        "seniority": EdgeColumn(dtype=pl.String),
        "risk_type": EdgeColumn(dtype=pl.String),
        "underlying_risk_type": EdgeColumn(dtype=pl.String),
        # CRR Annex I paras 1-4 / Art. 111(1): the concrete OBS product key
        # (ACCEPTANCE / DOCUMENTARY_CREDIT / PERFORMANCE_BOND / ...), declared on
        # FACILITY_SCHEMA and CONTINGENTS_SCHEMA. Threaded to the CCF stage,
        # which resolves the abstract Annex I risk_type bucket from it when (and
        # only when) no explicit risk_type was supplied. Without this pass-through
        # the unify select dropped it and that fill was unreachable end-to-end,
        # so a documentary credit booked on obs_product alone silently took the
        # conservative 50% MR default instead of its 20% MLR rate.
        # required=False: a loan leg has no OBS product, and the CCR / SFT
        # synthetic legs never carry one — conform injects a typed null, which
        # the fill reads as "no product supplied" and leaves risk_type untouched.
        "obs_product": EdgeColumn(
            dtype=pl.String,
            required=False,
            citation="CRR Art. 111",
            null_meaning=(
                "no concrete Annex I off-balance-sheet product reported for this "
                "row (an on-balance-sheet loan leg, a CCR/SFT synthetic leg, or a "
                "book that reports risk_type directly); the CCF stage's "
                "product -> risk_type fill is a no-op and any explicit risk_type "
                "stands. Must NOT be defaulted to a product."
            ),
        ),
        "ccf_modelled": EdgeColumn(dtype=pl.Float64),
        "ead_modelled": EdgeColumn(dtype=pl.Float64),
        "is_short_term_trade_lc": EdgeColumn(dtype=pl.Boolean),
        "is_obs_commitment": EdgeColumn(dtype=pl.Boolean),
        "is_uk_residential_mortgage_commitment": EdgeColumn(dtype=pl.Boolean),
        "is_purchased_receivable_commitment": EdgeColumn(dtype=pl.Boolean),
        "is_payroll_loan": EdgeColumn(dtype=pl.Boolean),
        "is_buy_to_let": EdgeColumn(dtype=pl.Boolean),
        "is_under_construction": EdgeColumn(dtype=pl.Boolean),
        "slotting_stronger_treatment": EdgeColumn(dtype=pl.Boolean, required=False),
        "has_one_day_maturity_floor": EdgeColumn(dtype=pl.Boolean),
        "is_sft": EdgeColumn(dtype=pl.Boolean),
        "effective_maturity": EdgeColumn(dtype=pl.Float64),
        "netting_agreement_reference": EdgeColumn(dtype=pl.String),
        "facility_termination_date": EdgeColumn(dtype=pl.Date),
        "ltv": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 124-126 / PS1/26 Art. 124C-124K",
            null_meaning="null = no loan-level LTV; never fabricated",
        ),
        "property_type": EdgeColumn(dtype=pl.String),
        "has_income_cover": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 126(2)"),
        "is_defaulted": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 178"),
        "purchased_receivables_subtype": EdgeColumn(dtype=pl.String),
        "el_estimate": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 160(2) / PS1/26 Art. 160(2)",
            null_meaning="null = no EL estimate supplied; never fabricated (the "
            "Art. 160(2) top-down PD is not derived and the row keeps its own PD)",
        ),
        "el_dilution_estimate": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 160(6) / PS1/26 Art. 160(6)",
            null_meaning="null = no dilution-risk EL estimate supplied; never "
            "fabricated and never substituted by el_estimate",
        ),
        "exposure_collateral_type": EdgeColumn(dtype=pl.String),
        "exposure_security_cqs": EdgeColumn(dtype=pl.Int8),
        "exposure_security_residual_maturity_years": EdgeColumn(dtype=pl.Float64),
        "ava_amount": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_159),
        "other_own_funds_reductions": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_159),
        # Inputs read by the CCF stage and the SA calculator. Undeclared, this seal
        # stripped them and the reader's ``in cols`` guard answered "not supplied" for
        # every firm. Optional, because CCR / SFT synthetic rows carry none of them.
        "original_maturity_years": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 111(1), Annex I items 2(b) and 3(b)",
            null_meaning="null = no original maturity stated; readers fall back to "
            "maturity_date - value_date",
        ),
        "is_hedged": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            citation="PS1/26 Art. 123B(2)",
            null_meaning="null = a row whose input table has no hedge field; read as unhedged",
        ),
        "hedge_coverage_ratio": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="PS1/26 Art. 123B(2)(a)(ii)",
            null_meaning="null = no coverage stated; read as none, never as hedged",
        ),
        "original_counterparty_reference": EdgeColumn(dtype=pl.String),
        "mof_risk_type_source": EdgeColumn(dtype=pl.String),
        # Facility-share candidate fan-out (firm policy, not regulation — see
        # docs/plans/facility-share-riskiest-member.md). A shared facility emits
        # one synthetic undrawn CANDIDATE per member counterparty, each carrying
        # the full headroom and keyed ``<facility>_UNDRAWN@<member>``; the
        # aggregator resolves the group to one winner before the output floor.
        # Both columns must survive every edge from the hierarchy exit to the
        # aggregator: ``conform`` drops an undeclared column silently, which
        # would turn the fan-out into a green no-op from that stage onward
        # (pinned by tests/contracts/test_facility_share_contracts.py).
        # Optional so a directly-built or synthetic CCR/SFT frame that never ran
        # the facility-undrawn producer is injected with a typed null / False
        # rather than failing the seal.
        "facility_share_group": EdgeColumn(
            dtype=pl.String,
            required=False,
            null_meaning="null = ordinary row, never allocated by the facility-share "
            "fan-out; non-null = the root facility whose headroom this candidate "
            "carries in full",
        ),
        "is_facility_share_candidate": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            null_meaning="False = ordinary row; True = one of several priced "
            "candidates for one shared facility's undrawn commitment",
        ),
        "is_revolving": EdgeColumn(dtype=pl.Boolean),
        "is_qrre_transactor": EdgeColumn(dtype=pl.Boolean),
        "is_secured": EdgeColumn(
            dtype=pl.Boolean,
            citation="PS1/26 Art. 147(5A)(b) / CRR Art. 154(4)(b)",
            null_meaning="null = collateral status not attested; treated as unsecured (QRRE-eligible)",
        ),
        "facility_limit": EdgeColumn(dtype=pl.Float64),
        "source_facility_reference": EdgeColumn(dtype=pl.String),
        "source_exposure_reference": EdgeColumn(
            dtype=pl.String,
            null_meaning="pre-concatenation base reference (loan / contingent / facility "
            "ref) for reconciliation linking; strips guarantee (__G_/__REM), RE-split and "
            "facility-undrawn (_UNDRAWN) suffixes; namespaced synthetic CCR/SFT rows keep "
            "their prefix; never fabricated",
        ),
        "mapped_parent_facility": EdgeColumn(dtype=pl.String),
        "parent_facility_reference": EdgeColumn(dtype=pl.String),
        "exposure_has_parent": EdgeColumn(dtype=pl.Boolean),
        "ancestor_facilities": EdgeColumn(dtype=pl.List(pl.String)),
        "root_facility_reference": EdgeColumn(dtype=pl.String),
        # The umbrella cap on the QRRE per-individual aggregate (P1.355): the
        # ``limit`` of the leg's ROOT facility, joined on
        # ``root_facility_reference`` for every leg (a drawn leg's own
        # ``facility_limit`` is its immediate sub-facility's). Optional so a
        # directly-built or synthetic CCR/SFT frame is injected with a typed
        # null, which applies no cap — today's result, the conservative side.
        "root_facility_limit": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 154(4)(c) / PS1/26 Art. 147(5A)(c)",
            null_meaning="null = no root facility, or the root carries no limit; "
            "no umbrella cap is applied to the QRRE aggregate (never fabricated)",
        ),
        # What the leg draws against that root limit, in the ROOT facility's
        # currency (P1.355): a loan's drawn balance or a contingent's amount,
        # floored at 0; 0 on a headroom row. The classifier caps an individual
        # at the umbrella only where these sum to no more than the root limit.
        "root_facility_utilisation": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 154(4)(c) / PS1/26 Art. 147(5A)(c)",
            null_meaning="null = the run holds no FX rate to put the drawing in the "
            "root facility's currency, or the frame never ran the hierarchy "
            "producer; the drawing is unmeasurable and no umbrella cap is applied "
            "to that individual's aggregate under the root (never zero-filled)",
        ),
        "facility_hierarchy_depth": EdgeColumn(dtype=pl.Int8),
        "cqs": EdgeColumn(
            dtype=pl.Int8,
            null_meaning="external-rating concept only; null = unrated (never inferred)",
        ),
        "pd": EdgeColumn(dtype=pl.Float64),
        "internal_pd": EdgeColumn(
            dtype=pl.Float64,
            null_meaning="null = no internal rating; gates ALL IRB branches",
        ),
        "external_cqs": EdgeColumn(dtype=pl.Int8),
        "external_rating_is_issue_specific": EdgeColumn(
            dtype=pl.Boolean, citation="PS1/26 Art. 139(2B)"
        ),
        "model_id": EdgeColumn(dtype=pl.String),
        "has_short_term_ecai": EdgeColumn(dtype=pl.Boolean),
        # Art. 140(2) obligor-level short-term contamination flags (P1.225):
        # broadcast per-counterparty by the hierarchy stage, read by the SA
        # risk-weight override. required=False — a frame that skips the ST-rating
        # path (direct-call / no ratings) carries a typed null, which the SA
        # override reads as "no contamination".
        "obligor_st_150_contamination": EdgeColumn(
            dtype=pl.Boolean, required=False, citation="CRR Art. 140"
        ),
        "obligor_st_50_floor": EdgeColumn(
            dtype=pl.Boolean, required=False, citation="CRR Art. 140"
        ),
        # Per-exposure (NOT broadcast): True only on the leg carrying its OWN
        # issue-specific short-term ECAI assessment (Art. 120(2B) / 122(3)). Lets
        # the SA Art. 140(2) override tell a directly-rated contamination SOURCE
        # from a leg handed a short-term cqs by the Art. 120(3)(c) obligor
        # spillover — the spillover overwrites has_short_term_ecai / cqs, so
        # without this flag a spilled leg would evade the 140(2)(b) floor
        # (P1.225 co-fire defect). default False + fill_null_default: a frame
        # skipping the ST-rating path has no directly-rated leg.
        "has_own_short_term_ecai": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="CRR Art. 140",
        ),
        "original_currency": EdgeColumn(dtype=pl.String),
        "original_amount": EdgeColumn(dtype=pl.Float64),
        "fx_rate_applied": EdgeColumn(dtype=pl.Float64),
        "is_qualifying_re": EdgeColumn(
            dtype=pl.Boolean,
            null_meaning="hierarchy fills null->True (unreported RE qualifies unless flagged)",
        ),
        "prior_charge_ltv": EdgeColumn(dtype=pl.Float64),
        "external_prior_charge_ltv": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 Art. 124F"
        ),
        "own_prior_charge_ltv": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 Art. 124F"
        ),
        "external_pari_passu_ltv": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 Art. 124F"
        ),
        "total_exposure_amount": EdgeColumn(dtype=pl.Float64),
        "residential_collateral_value": EdgeColumn(dtype=pl.Float64),
        "property_collateral_value": EdgeColumn(dtype=pl.Float64),
        "residential_collateral_value_uncapped": EdgeColumn(dtype=pl.Float64),
        "commercial_collateral_value_uncapped": EdgeColumn(dtype=pl.Float64),
        "has_facility_property_collateral": EdgeColumn(dtype=pl.Boolean),
        "re_collateral_non_qualifying": EdgeColumn(dtype=pl.Boolean),
        # Real estate that is, or may be, residential reaches the exposure
        # (P1.324; ``enrich.enrich_with_residential_security``). Presence, never
        # weighted, independent of row order, read on the routes the CRM
        # allocates collateral on: direct, the parent or ANY ancestor facility,
        # the obligor, and each ``collateral_links`` beneficiary. Unlike
        # ``residential_collateral_value`` (drawn-basis, 0 on an undrawn row) and
        # ``property_type`` (keep-first), it sees the house behind an undrawn row,
        # a mixed security, a link, a root-facility pledge and a residential
        # ``collateral_type`` synonym. The Basel 3.1 IRB floors read it to keep a
        # residential-secured retail row on the Art. 154(4A)(b) / 163(1)(b) /
        # 164(4)(a) limbs. Required: the hierarchy always emits it (False with no
        # usable collateral table).
        "re_collateral_may_be_residential": EdgeColumn(
            dtype=pl.Boolean,
            citation="PS1/26 Art. 147(5B)",
            null_meaning="unknown (e.g. a synthetic CCR row): read as possibly residential, "
            "so a commercial-typed row stays on the residential limbs",
        ),
        # Collateral-level ADC flags, any-True per beneficiary and OR-ed across
        # the direct / facility / counterparty levels (review RE-01 / RE-02).
        # The classifier ORs ``re_collateral_is_adc`` into ``is_adc`` and carries
        # ``re_collateral_is_presold`` as ``is_presold``. Optional with a False
        # default so synthetic CCR rows (concatenated after the hierarchy) read
        # "no ADC collateral".
        "re_collateral_is_adc": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="PS1/26 Art. 124(3) / 124K(1)",
        ),
        "re_collateral_is_presold": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="PS1/26 Art. 124K(2)",
        ),
        # True where the exposure's real-estate security is exactly one linked
        # residential property and its collateral ``is_primary_residence`` is True — the
        # security half of the PS1/26 Art. 124E(1)(a) limb (P1.473). The Basel 3.1
        # classifier exempts a natural person's exposure carrying it from the
        # Art. 124E(2) three-property re-route. Optional with a False default (no
        # attestation) so synthetic CCR rows read "not a primary residence".
        "re_collateral_is_primary_residence": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="PS1/26 Art. 124E(1)(a)",
        ),
        # PS1/26 Art. 154(4A)(b) property location (P1.337; semantics at the
        # constant). Optional with a False default for the same reason as the ADC
        # flags above: synthetic CCR rows are concatenated after the hierarchy and
        # carry no property. False — and a null filled to False — keeps the 10%
        # mortgage RWEA floor ON, the conservative side of an unknown location.
        NON_UK_RESIDENTIAL_SECURITY_COL: EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="PS1/26 Art. 154(4A)(b)",
        ),
        # True where ``ltv`` was derived from the linked property value because
        # no LTV was supplied (review RE-10; ``engine/hierarchy/re_ltv.py``).
        "ltv_derived": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="PS1/26 Art. 124C",
        ),
        "exposure_for_retail_threshold": EdgeColumn(dtype=pl.Float64),
        "lending_group_reference": EdgeColumn(
            dtype=pl.String,
            citation="CRR Art. 4(1)(39)",
            null_meaning="null = group-of-one (no lending-group mapping)",
        ),
        "lending_group_total_exposure": EdgeColumn(dtype=pl.Float64),
        "lending_group_adjusted_exposure": EdgeColumn(dtype=pl.Float64),
        # Solo / sub-consolidated runs only (engine/hierarchy/group_obligor.py):
        # the retail-threshold amount, net of residential cover, the obligor or
        # its lending group owes to the reporting group's OTHER entities. The
        # classifier adds it to lending_group_adjusted_exposure for the
        # threshold test (CRR Art. 123(c); PS1/26 Art. 123A(1)(b)(ii)).
        "out_of_scope_group_adjusted_exposure": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 123(c)",
            null_meaning=(
                "null = unscoped / whole-group run, or no debt owed to other group "
                "entities — the run's own aggregate is the whole amount owed"
            ),
        ),
    }


HIERARCHY_RESOLVED_EDGE: EdgeContract = EdgeContract(
    name="hierarchy_resolved",
    columns=_hierarchy_resolved_columns(),
)


HIERARCHY_EXIT_EDGE: EdgeContract = EdgeContract(
    name="hierarchy_exit",
    columns={
        **_hierarchy_resolved_columns(),
        # attach_securitisation_lookup runs unconditionally with canonical
        # defaults (1.0 / empty list) when no allocations are supplied, so
        # both columns are REQUIRED at this edge (CRR Art. 244-246).
        "securitisation_residual_pct": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 244"),
        "securitisation_pool_allocations": EdgeColumn(
            dtype=pl.List(pl.Struct({"pool_reference": pl.String, "allocation_pct": pl.Float64})),
            citation="CRR Art. 244",
        ),
    },
)


# SA-CCR and FCCM regulatory return inputs at netting-set grain.
def _ccr_report_columns() -> dict[str, EdgeColumn]:
    return {
        "ccr_trade_count": EdgeColumn(dtype=pl.Int64, required=False, inject=False),
        "ccr_gross_notional": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "ccr_cmv": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "ccr_margined": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "ccr_df_exposure": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "ccr_trade_detail": EdgeColumn(
            dtype=pl.List(
                pl.Struct(
                    {
                        "trade_id": pl.String,
                        "asset_class": pl.String,
                        "notional": pl.Float64,
                        "mtm_value": pl.Float64,
                        "currency": pl.String,
                        "hedging_set": pl.String,
                    }
                )
            ),
            required=False,
            inject=False,
        ),
    }


CCR_EXIT_EDGE: EdgeContract = EdgeContract(
    name="ccr_exit",
    columns={
        **HIERARCHY_EXIT_EDGE.columns,
        # CCR synthetic-row provenance (CRR Art. 274-280 SA-CCR): present on
        # the post-concat frame for every run with a derivatives book —
        # diagonal_relaxed fills them as nulls on traditional lending rows.
        **_ccr_report_columns(),
        "source_netting_set_id": EdgeColumn(dtype=pl.String),
        "ccr_method": EdgeColumn(dtype=pl.String),
        "cp_is_ccp_client_cleared": EdgeColumn(dtype=pl.Boolean),
        "wwr_lgd_override": EdgeColumn(dtype=pl.Float64),
        # FCCM SFT contractual start, only where the full set has one live period.
        # Synthetic value_date retains its reporting-date semantics.
        "ccr_contractual_start_date": EdgeColumn(
            dtype=pl.Date,
            required=False,
            citation="PS1/26 Art. 120(2), Art. 121(3)",
            null_meaning="null = no common live SFT period established",
        ),
        # IRB effective-maturity carrier for CCR/SFT synthetic rows (Art. 162).
        # Producer-computed M (years) for the FCCM-SFT / SA-CCR-derivative rows
        # that route to FIRB/AIRB; null on lending rows and off-carve-out CCR
        # rows (conform injects a typed null). Read by the IRB maturity chain
        # (engine/irb/transforms.py) — never overloads is_sft / effective_maturity.
        # required=False with NO default (a default on a required column, or on
        # a True default for an optional Float carrier, is rejected /
        # anti-conservative). Optional so date-derived M survives off-carve-out.
        # Declared HERE on CCR_EXIT_EDGE ONLY (NOT on HIERARCHY_EXIT_EDGE) so it
        # survives the CCR-only spread comprehension into CLASSIFIER_EXIT_CCR /
        # CRM_EXIT_CCR / RE_SPLIT_EXIT_CCR rather than being filtered out by the
        # ``c not in HIERARCHY_EXIT_EDGE.columns`` guard.
        "ccr_effective_maturity": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 162",
            null_meaning="null = lending row / off-carve-out CCR row — date-derived M applies",
        ),
        # Own-estimate LGD carrier for A-IRB routing of the synthetic CCR/SFT row
        # (P1.215). Producer-emitted modelled LGD for the FCCM-SFT / SA-CCR rows
        # that route to A-IRB; null on lending rows and off-carve-out CCR rows
        # (conform injects a typed null). Feeds the classifier ``has_modelled_lgd``
        # AIRB gate and the IRB LGD selection (engine/irb/transforms.py) — never
        # overloads the lending ``lgd`` column. required=False with NO default
        # (a default on an optional Float carrier is anti-conservative). Declared
        # HERE on CCR_EXIT_EDGE ONLY (NOT HIERARCHY_EXIT_EDGE) so it survives the
        # CCR-only spread into CLASSIFIER_EXIT_CCR / CRM_EXIT_CCR / RE_SPLIT_EXIT_CCR
        # rather than being filtered by the ``c not in HIERARCHY_EXIT_EDGE.columns``
        # guard.
        "ccr_modelled_lgd": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation=_CITE_CRR_143,
            null_meaning="null = lending row / off-carve-out CCR row — no modelled LGD",
        ),
        "cva_effective_maturity_years": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 CVA Risk Part 4.3"
        ),
        "cva_sft_covered": EdgeColumn(
            dtype=pl.Boolean, required=False, citation="PS1/26 CVA Risk Part 4.3"
        ),
        "cva_covered_ead": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 CVA Risk Part 4.3"
        ),
        "addon_aggregate": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 278"),
        "addon_by_asset_class": EdgeColumn(
            dtype=pl.Struct(
                {
                    "interest_rate": pl.Float64,
                    "fx": pl.Float64,
                    "credit": pl.Float64,
                    "equity": pl.Float64,
                    "commodity": pl.Float64,
                    "other": pl.Float64,
                }
            ),
            citation="CRR Art. 277",
        ),
        "pfe_multiplier": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 278"),
        "pfe_addon": EdgeColumn(dtype=pl.Float64),
        "rc_unmargined": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 275"),
        "rc_margined": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 275"),
        "rc": EdgeColumn(dtype=pl.Float64),
        "alpha_applied": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 274(2)"),
        "transitional_add_on": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 274(2A)"),
        "ead_ccr": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 274(3)"),
        # Settlement-risk / default-fund audit band — present only when the
        # firm reports failed trades (Art. 378/379) or CCP default-fund
        # contributions (Art. 308/309); absent on SA-CCR-only runs.
        "regulatory_band": EdgeColumn(
            dtype=pl.String, required=False, inject=False, citation="CRR Art. 308/309/378/379"
        ),
    },
)
"""The CCR stage exit: the hierarchy_exit shape plus the SA-CCR synthetic-row
provenance columns. Only produced when the run has a derivatives book."""


# ---------------------------------------------------------------------------
# Edge definitions — counterparty lookup (hierarchy side-products)
# ---------------------------------------------------------------------------
# The four CounterpartyLookup frames are hierarchy-internal products consumed
# by the classifier (cp_* enrichment join) and CRM (guarantor resolution).
# Seeded from the observed schemas (2026-06-12), verified shape-stable with
# and without optional input tables (org_mappings / ratings sealed at the
# loader edge guarantee fixed shapes).

CP_LOOKUP_COUNTERPARTIES_EDGE: EdgeContract = EdgeContract(
    name="cp_lookup_counterparties",
    columns={
        "counterparty_reference": EdgeColumn(dtype=pl.String),
        "counterparty_name": EdgeColumn(dtype=pl.String),
        "entity_type": EdgeColumn(dtype=pl.String),
        "country_code": EdgeColumn(dtype=pl.String),
        "annual_revenue": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 501(2)(b)",
            null_meaning="null = turnover unknown (assets fallback / no SME factor) — never 0.0",
        ),
        "total_assets": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 153(4)"),
        "default_status": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 178"),
        "sector_code": EdgeColumn(dtype=pl.String),
        "apply_fi_scalar": EdgeColumn(dtype=pl.Boolean),
        "is_managed_as_retail": EdgeColumn(dtype=pl.Boolean, citation="PS1/26 Art. 123A"),
        "is_natural_person": EdgeColumn(dtype=pl.Boolean),
        "qualifying_property_count": EdgeColumn(dtype=pl.Int32),
        "is_social_housing": EdgeColumn(dtype=pl.Boolean),
        "is_financial_sector_entity": EdgeColumn(dtype=pl.Boolean),
        "scra_grade": EdgeColumn(dtype=pl.String, citation="PS1/26 Art. 121"),
        "is_investment_grade": EdgeColumn(dtype=pl.Boolean),
        "is_ccp_client_cleared": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 305-306"),
        "borrower_income_currency": EdgeColumn(dtype=pl.String),
        "sovereign_cqs": EdgeColumn(dtype=pl.Int32),
        "is_equivalent_jurisdiction": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 116(5)"),
        "local_currency": EdgeColumn(dtype=pl.String),
        "institution_cqs": EdgeColumn(dtype=pl.Int8),
        "eca_score": EdgeColumn(dtype=pl.Int8, citation="CRR Art. 137"),
        "is_core_market_participant": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 227(3)"),
        "is_qccp": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 107"),
        "counterparty_type": EdgeColumn(dtype=pl.String),
        "parent_counterparty_reference": EdgeColumn(dtype=pl.String),
        "ultimate_parent_reference": EdgeColumn(dtype=pl.String),
        # Consolidated group size figures (hierarchy/graph.py
        # ::with_group_size_figures): the max over the entity and every org
        # ancestor (PS1/26 glossary SME (1) "highest consolidated accounts of
        # the group"; Art. 147(4C)(b)(ii); Art. 153(4)). Optional so a
        # hand-built lookup without them classifies on its own figures.
        "group_annual_revenue": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="PS1/26 Art. 147(4C)",
            null_meaning="null = no revenue anywhere in the group (or a hand-built "
            "lookup): the classifier falls back to the entity's own annual_revenue",
        ),
        "group_total_assets": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="PS1/26 Art. 153(4)",
            null_meaning="null = no total assets anywhere in the group (or a hand-built "
            "lookup): the classifier falls back to the entity's own total_assets",
        ),
        "counterparty_hierarchy_depth": EdgeColumn(dtype=pl.Int32),
        "cqs": EdgeColumn(dtype=pl.Int8),
        "pd": EdgeColumn(dtype=pl.Float64),
        "internal_pd": EdgeColumn(dtype=pl.Float64),
        "external_cqs": EdgeColumn(dtype=pl.Int8),
        "external_rating_is_issue_specific": EdgeColumn(dtype=pl.Boolean),
        "internal_model_id": EdgeColumn(dtype=pl.String),
        "internal_grade": EdgeColumn(dtype=pl.String, required=False),
        "grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "internal_rating_inherited_from": EdgeColumn(
            dtype=pl.String,
            required=False,
            null_meaning="null = the internal rating, if any, is the entity's own",
        ),
        "counterparty_has_parent": EdgeColumn(dtype=pl.Boolean),
    },
)

CP_LOOKUP_PARENTS_EDGE: EdgeContract = EdgeContract(
    name="cp_lookup_parents",
    columns={
        "child_counterparty_reference": EdgeColumn(dtype=pl.String),
        "parent_counterparty_reference": EdgeColumn(dtype=pl.String),
    },
)

CP_LOOKUP_ULTIMATE_PARENTS_EDGE: EdgeContract = EdgeContract(
    name="cp_lookup_ultimate_parents",
    columns={
        "counterparty_reference": EdgeColumn(dtype=pl.String),
        "ultimate_parent_reference": EdgeColumn(dtype=pl.String),
        "hierarchy_depth": EdgeColumn(dtype=pl.Int32),
    },
)

CP_LOOKUP_RATING_INHERITANCE_EDGE: EdgeContract = EdgeContract(
    name="cp_lookup_rating_inheritance",
    columns={
        "counterparty_reference": EdgeColumn(dtype=pl.String),
        # Per-type inheritance: own internal -> parent internal, own
        # external -> parent external, resolved independently. CQS is an
        # external-only concept; internal ratings carry PD.
        "internal_pd": EdgeColumn(dtype=pl.Float64),
        "internal_model_id": EdgeColumn(dtype=pl.String),
        "internal_grade": EdgeColumn(dtype=pl.String, required=False),
        "grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "external_cqs": EdgeColumn(dtype=pl.Int8),
        "external_rating_is_issue_specific": EdgeColumn(
            dtype=pl.Boolean, citation="PS1/26 Art. 139(2B)"
        ),
        "cqs": EdgeColumn(dtype=pl.Int8),
        "pd": EdgeColumn(dtype=pl.Float64),
        "internal_rating_inherited_from": EdgeColumn(dtype=pl.String, required=False),
    },
)

CP_LOOKUP_EDGES: dict[str, EdgeContract] = {
    "counterparties": CP_LOOKUP_COUNTERPARTIES_EDGE,
    "parent_mappings": CP_LOOKUP_PARENTS_EDGE,
    "ultimate_parent_mappings": CP_LOOKUP_ULTIMATE_PARENTS_EDGE,
    "rating_inheritance": CP_LOOKUP_RATING_INHERITANCE_EDGE,
}
"""CounterpartyLookup field name -> edge contract."""


# ---------------------------------------------------------------------------
# Edge definitions — classifier exit
# ---------------------------------------------------------------------------


def _classifier_added_columns() -> dict[str, EdgeColumn]:
    """The columns the classifier adds to the hierarchy frame.

    Seeded from the observed schema (2026-06-12), regime-stable across
    CRR/B31. The model-permission audit columns are OPTIONAL: they exist
    only when a model_permissions table was supplied — declared with null
    defaults so the downstream shape is uniform either way.
    """
    return {
        # cp_* enrichment join from the sealed counterparty lookup
        "cp_entity_type": EdgeColumn(dtype=pl.String),
        "cp_country_code": EdgeColumn(dtype=pl.String),
        "cp_annual_revenue": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 501(2)(b)",
            null_meaning="null = turnover unknown (assets fallback) — never 0.0",
        ),
        "cp_total_assets": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 153(4)"),
        "cp_default_status": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 178"),
        "cp_apply_fi_scalar": EdgeColumn(dtype=pl.Boolean),
        "cp_is_managed_as_retail": EdgeColumn(dtype=pl.Boolean, citation="PS1/26 Art. 123A"),
        "cp_is_natural_person": EdgeColumn(dtype=pl.Boolean),
        "cp_qualifying_property_count": EdgeColumn(dtype=pl.Int32),
        "cp_is_social_housing": EdgeColumn(dtype=pl.Boolean),
        "cp_is_financial_sector_entity": EdgeColumn(dtype=pl.Boolean, citation="PS1/26 Art. 147A"),
        "cp_scra_grade": EdgeColumn(dtype=pl.String, citation="PS1/26 Art. 121"),
        "cp_is_investment_grade": EdgeColumn(dtype=pl.Boolean),
        "cp_is_ccp_client_cleared": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 305-306"),
        "cp_is_qccp": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 107"),
        "cp_borrower_income_currency": EdgeColumn(dtype=pl.String),
        "cp_sovereign_cqs": EdgeColumn(dtype=pl.Int32),
        "cp_is_equivalent_jurisdiction": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 116(5)"),
        "cp_local_currency": EdgeColumn(dtype=pl.String),
        "cp_eca_score": EdgeColumn(dtype=pl.Int8, citation="CRR Art. 137"),
        "cp_institution_cqs": EdgeColumn(dtype=pl.Int8),
        "cp_internal_model_id": EdgeColumn(dtype=pl.String),
        "cp_internal_rating_grade": EdgeColumn(dtype=pl.String, required=False),
        "cp_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        # SME determination (CRR Art. 501 / PS1/26 Art. 153(4))
        "sme_size_metric_gbp": EdgeColumn(dtype=pl.Float64),
        "sme_size_source": EdgeColumn(dtype=pl.String),
        "is_sme": EdgeColumn(dtype=pl.Boolean, citation=_CITE_CRR_501),
        # Specialised lending join (null when no SL table)
        "sl_type": EdgeColumn(dtype=pl.String),
        "slotting_category": EdgeColumn(dtype=pl.String, citation="CRR Art. 153(5)"),
        "is_hvcre": EdgeColumn(dtype=pl.Boolean),
        "sl_project_phase": EdgeColumn(
            dtype=pl.String,
            citation="PS1/26 Art. 122B(2)(c)",
            null_meaning=(
                "null = not project finance, or (CRR) no phase supplied; under Basel 3.1 "
                "an unsupplied project-finance phase resolves to pre_operational"
            ),
        ),
        # Exposure classification (CRR Art. 112/147; PS1/26 Art. 112/147)
        "exposure_class_sa": EdgeColumn(dtype=pl.String),
        "exposure_class_irb": EdgeColumn(dtype=pl.String),
        "exposure_class": EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        "exposure_subclass": EdgeColumn(dtype=pl.String),
        "is_mortgage": EdgeColumn(dtype=pl.Boolean),
        "is_infrastructure": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 501a"),
        "is_adc": EdgeColumn(dtype=pl.Boolean, citation="PS1/26 Art. 124K"),
        "is_presold": EdgeColumn(dtype=pl.Boolean, citation="PS1/26 Art. 124K(2)"),
        "qualifies_as_retail": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 123"),
        "retail_threshold_exclusion_applied": EdgeColumn(dtype=pl.Boolean),
        "requires_fi_scalar": EdgeColumn(dtype=pl.Boolean),
        "reclassified_to_retail": EdgeColumn(dtype=pl.Boolean),
        "has_property_collateral": EdgeColumn(dtype=pl.Boolean),
        # RE-split precursors consumed by the RealEstateSplitter
        "re_split_target_class": EdgeColumn(dtype=pl.String),
        "re_split_mode": EdgeColumn(dtype=pl.String),
        "re_split_property_type": EdgeColumn(dtype=pl.String),
        "re_split_property_value": EdgeColumn(dtype=pl.Float64),
        "re_split_residential_value": EdgeColumn(dtype=pl.Float64),
        "re_split_commercial_value": EdgeColumn(dtype=pl.Float64),
        "re_split_residential_eligible": EdgeColumn(dtype=pl.Boolean),
        "re_split_commercial_eligible": EdgeColumn(dtype=pl.Boolean),
        "re_split_cre_rental_coverage_met": EdgeColumn(
            dtype=pl.Boolean, citation="CRR Art. 126(2)(d)"
        ),
        "re_split_force_other_re": EdgeColumn(dtype=pl.Boolean),
        # Approach routing
        "approach": EdgeColumn(dtype=pl.String, citation=_CITE_CRR_143),
        # Model-permission audit columns — present only when a
        # model_permissions table was supplied; injected as typed nulls
        # otherwise so the downstream shape is uniform.
        "model_airb_permitted": EdgeColumn(dtype=pl.Boolean, required=False),
        "model_firb_permitted": EdgeColumn(dtype=pl.Boolean, required=False),
        "model_slotting_permitted": EdgeColumn(dtype=pl.Boolean, required=False),
        "ppu_reason": EdgeColumn(dtype=pl.String, required=False),
    }


def _classifier_exit_columns() -> dict[str, EdgeColumn]:
    columns = dict(_hierarchy_resolved_columns())
    # Securitisation lookup columns: required in the orchestrated pipeline
    # (the attach is unconditional) but OPTIONAL here so resolver-direct
    # classifier invocation in tests stays constructible — injected as
    # typed nulls in that case.
    columns["securitisation_residual_pct"] = EdgeColumn(
        dtype=pl.Float64, required=False, citation="CRR Art. 244"
    )
    columns["securitisation_pool_allocations"] = EdgeColumn(
        dtype=pl.List(pl.Struct({"pool_reference": pl.String, "allocation_pct": pl.Float64})),
        required=False,
        citation="CRR Art. 244",
    )
    columns.update(_classifier_added_columns())
    return columns


CLASSIFIER_EXIT_EDGE: EdgeContract = EdgeContract(
    name="classifier_exit",
    columns=_classifier_exit_columns(),
)


CLASSIFIER_EXIT_CCR_EDGE: EdgeContract = EdgeContract(
    name="classifier_exit_ccr",
    columns={
        **_classifier_exit_columns(),
        # SA-CCR provenance pass-through — the classifier selects this
        # contract when its input carries the ccr_exit brand.
        **{
            col_name: col
            for col_name, col in CCR_EXIT_EDGE.columns.items()
            if col_name not in HIERARCHY_EXIT_EDGE.columns
        },
    },
)


# ---------------------------------------------------------------------------
# Edge definitions — CRM exit and RE-split exit
# ---------------------------------------------------------------------------


def _crm_added_columns() -> dict[str, EdgeColumn]:
    """The 58 columns the CRM stage adds to the classified frame.

    Seeded from the observed schema (2026-06-12), regime-stable across
    CRR/B31. All required — the CRM chain (provisions -> CCF -> EAD ->
    collateral -> guarantees -> finalise) emits every column
    unconditionally; absent optional input tables surface as neutral
    values / nulls, never as absent columns.
    """
    return {
        # Provision resolution (CRR Art. 111(1)) and CCF (Art. 111 / 166)
        "nominal_after_provision": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111(1)"),
        "ccf": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111(1)"),
        "ccf_calculation": EdgeColumn(dtype=pl.String),
        "ccf_original": EdgeColumn(dtype=pl.Float64),
        "ccf_guaranteed": EdgeColumn(dtype=pl.Float64),
        "ccf_unguaranteed": EdgeColumn(dtype=pl.Float64),
        "effective_ccf": EdgeColumn(dtype=pl.Float64),
        "on_bs_for_ead": EdgeColumn(dtype=pl.Float64),
        "on_bs_netting_amount": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 219"),
        # The ADJUSTED value of the netted deposit: the allocation above after
        # the Art. 224 currency-mismatch haircut and the Art. 237-239 maturity
        # scaling — the amount Art. 219 actually takes off the exposure value,
        # and the netting part of ``collateral_adjusted_value`` below.
        "on_bs_netting_adjusted_value": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 219"),
        "ead_from_ccf": EdgeColumn(dtype=pl.Float64),
        "ead_gross": EdgeColumn(dtype=pl.Float64),
        "ead_pre_crm": EdgeColumn(dtype=pl.Float64),
        "ead_for_crm": EdgeColumn(dtype=pl.Float64),
        "ead_after_collateral": EdgeColumn(dtype=pl.Float64),
        "ead_after_guarantee": EdgeColumn(dtype=pl.Float64),
        "ead_final": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 111",
            null_meaning="never null on the pipeline path — finalised post-CRM EAD",
        ),
        "exposure_volatility_haircut": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 223(5)"),
        "pre_crm_counterparty_reference": EdgeColumn(dtype=pl.String),
        "pre_crm_exposure_class": EdgeColumn(dtype=pl.String),
        # Collateral allocation (CRR Art. 193-230)
        "collateral_allocated": EdgeColumn(dtype=pl.Float64),
        "collateral_adjusted_value": EdgeColumn(dtype=pl.Float64),
        "slotting_fccm_exposure_increase": EdgeColumn(
            dtype=pl.Float64, citation="PS1/26 Art. 166C(2)"
        ),
        "slotting_fccm_cvam": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 166C(2)"),
        "slotting_fccm_haircuts": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 166C(2)"),
        "collateral_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_financial_value": EdgeColumn(dtype=pl.Float64),
        "collateral_cash_value": EdgeColumn(dtype=pl.Float64),
        "collateral_re_value": EdgeColumn(dtype=pl.Float64),
        "collateral_receivables_value": EdgeColumn(dtype=pl.Float64),
        "collateral_other_physical_value": EdgeColumn(dtype=pl.Float64),
        # Per-category MARKET value (pre-haircut) — the AIRB reporting limb of
        # PS1/26 + CRR Annex II cols 0180/0190/0200/0210, whose Foundation limb
        # is served by the ``_value`` twins above. Reporting-only carriers.
        "collateral_financial_market_value": EdgeColumn(
            dtype=pl.Float64, citation="PS1/26 Art. 169A"
        ),
        "collateral_cash_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_re_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_receivables_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_other_physical_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_life_insurance_market_value": EdgeColumn(
            dtype=pl.Float64, citation="CRR Art. 212"
        ),
        "collateral_coverage_pct": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_financial": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 230"),
        "crm_alloc_covered_bond": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_receivables": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_real_estate": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_other_physical": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_life_insurance": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 212"),
        "total_collateral_for_lgd": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 230"),
        "lgd_pre_crm": EdgeColumn(dtype=pl.Float64),
        "lgd_post_crm": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 161/230"),
        "lgd_secured": EdgeColumn(dtype=pl.Float64),
        "life_ins_collateral_value": EdgeColumn(dtype=pl.Float64),
        "life_ins_secured_rw": EdgeColumn(dtype=pl.Float64),
        "third_party_deposit_value": EdgeColumn(dtype=pl.Float64),
        "third_party_deposit_secured_rw": EdgeColumn(dtype=pl.Float64),
        # Art. 200(1) other-funded-protection ROUTING (RD-8). Mutually exclusive
        # per leg: an amount reports EITHER through the Art. 232 substitution
        # block (COREP C 08.01/02 col 0060) or through the AIRB LGD Modelling
        # Collateral Method block (cols 0171-0173), never both. The engine picks
        # once, here, because the run-level AIRBCollateralMethod election never
        # reaches the COREP generator.
        "ofcp_lgd_cash_deposit": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 200(1)"),
        "ofcp_lgd_life_insurance": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 200(1)"),
        "ofcp_substitution_amount": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 232"),
        "crm_calculation": EdgeColumn(dtype=pl.String),
        # Guarantees / substitution (CRR Art. 233-236)
        "is_guaranteed": EdgeColumn(dtype=pl.Boolean),
        "guarantee_amount": EdgeColumn(dtype=pl.Float64),
        "guaranteed_portion": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 235"),
        "unguaranteed_portion": EdgeColumn(dtype=pl.Float64),
        "guarantee_ratio": EdgeColumn(dtype=pl.Float64),
        "guarantee_fx_haircut": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 233(3)"),
        "guarantee_restructuring_haircut": EdgeColumn(dtype=pl.Float64),
        "guarantor_reference": EdgeColumn(dtype=pl.String),
        "guarantor_exposure_class": EdgeColumn(dtype=pl.String),
        "guarantor_approach": EdgeColumn(dtype=pl.String),
        "guarantor_rating_type": EdgeColumn(dtype=pl.String),
        "post_crm_counterparty_guaranteed": EdgeColumn(dtype=pl.String),
        "post_crm_exposure_class_guaranteed": EdgeColumn(dtype=pl.String),
        "protection_type": EdgeColumn(dtype=pl.String),
        # Provisions. ``provision_allocated`` is every provision row (the IRB
        # EL comparison needs general CRA, Art. 159(1) 'B'(i));
        # ``provision_specific_allocated`` is specific CRA only — what the SA
        # deduction nets (Art. 111(1)) and the Art. 127(1) default test reads,
        # and on a defaulted IRB / slotting row the Art. 159(1) 'D' amount.
        "provision_allocated": EdgeColumn(dtype=pl.Float64),
        "provision_specific_allocated": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111(1)"),
        "provision_deducted": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111(1)"),
        # Path-dependent OPTIONAL columns: real values only when the
        # producing sub-step ran (guarantee / provision / FCSM); injected as
        # typed nulls otherwise so the downstream shape is uniform. The
        # Wave-2 guarantor rework verified the consumers null-path-equivalent
        # (an all-null column yields the same values as the historical absent
        # column). ONE sentinel stays conditional: guarantor_entity_type
        # below.
        "provision_on_drawn": EdgeColumn(dtype=pl.Float64, required=False),
        "provision_on_nominal": EdgeColumn(dtype=pl.Float64, required=False),
        "parent_exposure_reference": EdgeColumn(dtype=pl.String, required=False),
        "guarantee_count": EdgeColumn(dtype=pl.UInt32, required=False),
        "original_guarantee_amount": EdgeColumn(dtype=pl.Float64, required=False),
        "guarantee_currency": EdgeColumn(
            dtype=pl.String, required=False, citation="CRR Art. 233(3)"
        ),
        "includes_restructuring": EdgeColumn(
            dtype=pl.Boolean, required=False, citation="CRR Art. 233(2)"
        ),
        "guarantee_reference": EdgeColumn(dtype=pl.String, required=False),
        "guarantor": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_seniority": EdgeColumn(dtype=pl.String, required=False),
        # P1.398: the covered leg's own IRB exposure value before the cross-approach
        # CCF swap. Injected as a typed null when the guarantee sub-step did not run,
        # which is also its meaning on every row the swap did not touch.
        CROSS_APPROACH_CCF_OWN_EAD_COL: EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 166",
            null_meaning="null = no cross-approach CCF substitution on this row",
        ),
        # P1.493: a guarantor leg's funded-protection-first cover, as a share of
        # the cover the split gave it. Injected as a typed null when the guarantee
        # sub-step did not run, which is also its meaning off a guarantor leg.
        FUNDED_FIRST_COVER_SCALE_COL: EdgeColumn(
            dtype=pl.Float64,
            required=False,
            citation="CRR Art. 193",
            null_meaning="null = not a guarantor leg",
        ),
        # guarantor_entity_type stays CONDITIONAL (inject=False): it is the
        # run-level presence SENTINEL for the SA/IRB guarantee-substitution
        # machinery (engine/sa/namespace.py, engine/irb/guarantee.py), which
        # both gate on exactly this column. Lazy column addition is
        # row-independent, so once that machinery executes it emits its
        # derived audit columns (guarantor_rw, guarantee_status,
        # pre_crm_risk_weight, ...) regardless of values — an injected
        # all-null sentinel would put those columns (and pre_crm_summary's
        # total_rwa_pre_crm aggregate) on every unguaranteed run: the exact
        # shape divergence the 2026-06-12 decision-log lesson recorded.
        # Presence here means "the CRM guarantee sub-step ran".
        "guarantor_entity_type": EdgeColumn(
            dtype=pl.String, required=False, inject=False, citation="CRR Art. 235"
        ),
        "guarantor_country_code": EdgeColumn(dtype=pl.String, required=False),
        # The guarantor's OWN is_equivalent_jurisdiction (joined from its
        # counterparty row), read by the Art. 116(5) gate in the guarantor PSE
        # branch. Never filled: null means NOT equivalent.
        "guarantor_is_equivalent_jurisdiction": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            null_meaning="not equivalent (no Treasury determination asserted)",
            citation="CRR Art. 116(5)",
        ),
        "guarantor_scra_grade": EdgeColumn(dtype=pl.String, required=False),
        # What a direct exposure to the guarantor would take (P1.503): the
        # Art. 161(1)(a) FSE senior LGD and the Art. 153(2) large-FSE multiplier.
        "guarantor_is_financial_sector_entity": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            null_meaning="not a financial sector entity (no guarantor, or none matched)",
            citation="PS1/26, paragraph 161",
        ),
        "guarantor_requires_fi_scalar": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            null_meaning="no multiplier (no guarantor, or none matched)",
            citation="PS1/26, paragraph 236",
        ),
        # The guarantor's OWN sovereign_cqs / local_currency (joined off its
        # counterparty row, P1.335): the home-sovereign CQS an unrated institution,
        # non-named MDB, PSE or RGLA guarantor is weighted off, and the currency the
        # PS1/26 Art. 121(6) floor tests the cover against. Never derived from the
        # country; Int32 like cp_sovereign_cqs (LESSONS D3).
        "guarantor_sovereign_cqs": EdgeColumn(
            dtype=pl.Int32,
            required=False,
            citation="CRR Art. 121(1)",
            null_meaning="the guarantor's central government is unrated (Art. 121(2))",
        ),
        "guarantor_local_currency": EdgeColumn(
            dtype=pl.String,
            required=False,
            citation="PS1/26 Art. 121(6)",
            null_meaning="not supplied: the UK / EU domestic currency of the guarantor's "
            "country stands in",
        ),
        "guarantor_cqs": EdgeColumn(dtype=pl.Int8, required=False, citation="CRR Art. 235"),
        "guarantor_internal_grade": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_pd": EdgeColumn(dtype=pl.Float64, required=False, citation="CRR Art. 161/236"),
        "guarantor_internal_pd": EdgeColumn(dtype=pl.Float64, required=False),
        # Financial Collateral Simple Method (CRR Art. 222): real values only
        # under the SIMPLE election; typed nulls otherwise. The SA consumer
        # fill_null(0.0)s both and is config-gated, so injected nulls on
        # Comprehensive runs are a no-op.
        "fcsm_collateral_value": EdgeColumn(
            dtype=pl.Float64, required=False, citation="CRR Art. 222"
        ),
        "fcsm_collateral_rw": EdgeColumn(dtype=pl.Float64, required=False, citation="CRR Art. 222"),
        # The Basel 3.1 S-TREA leg's SA exposure value (PS1/26 Art. 92(3A)(b)(ii) /
        # Art. 111) of an IRB / slotting row, after the SA funded CRM the firm
        # elects to recognise there (``engine/crm/sa_equivalent.py``). CONDITIONAL
        # (inject=False): minted only under the ``output_floor`` pack Feature, so a
        # CRR frame never carries it, exactly like ``sa_rwa``.
        "ead_sa_equivalent": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            inject=False,
            citation="PS1/26 Art. 92(3A)",
            null_meaning="null = an SA-branch row, whose SA exposure value is ead_final",
        ),
        "specific_provision_before_guarantee": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 127(1)"
        ),
        # The PS1/26 Art. 127(1) "outstanding amount of the item or facility" of an
        # IRB / slotting loan-book row on that same S-TREA basis (its pre-CRM Art.
        # 111 value plus the SA split of its specific credit risk adjustments),
        # read by the defaulted weight of its S-TREA leg
        # (``engine/sa/defaulted_rw.py``). Conditional like ``ead_sa_equivalent``.
        "sa_equivalent_outstanding": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            inject=False,
            citation="PS1/26 Art. 127(1)",
            null_meaning="null = an unsplit SA-branch or CCR row: its Art. 127(1) denominator is "
            "its own ead_gross + provision_deducted",
        ),
    }


CRM_EXIT_EDGE: EdgeContract = EdgeContract(
    name="crm_exit",
    columns={**_classifier_exit_columns(), **_crm_added_columns()},
)


CRM_EXIT_CCR_EDGE: EdgeContract = EdgeContract(
    name="crm_exit_ccr",
    columns={
        **_classifier_exit_columns(),
        **{
            col_name: col
            for col_name, col in CCR_EXIT_EDGE.columns.items()
            if col_name not in HIERARCHY_EXIT_EDGE.columns
        },
        **_crm_added_columns(),
    },
)


def _re_split_added_columns() -> dict[str, EdgeColumn]:
    """Columns the RealEstateSplitter adds (PS1/26 Art. 124C-124K split)."""
    return {
        "split_parent_id": EdgeColumn(
            dtype=pl.String,
            citation="PS1/26 Art. 124C",
            null_meaning="null = row was not produced by an RE split",
        ),
        "re_split_role": EdgeColumn(dtype=pl.String),
    }


RE_SPLIT_EXIT_EDGE: EdgeContract = EdgeContract(
    name="re_split_exit",
    columns={**CRM_EXIT_EDGE.columns, **_re_split_added_columns()},
)


RE_SPLIT_EXIT_CCR_EDGE: EdgeContract = EdgeContract(
    name="re_split_exit_ccr",
    columns={**CRM_EXIT_CCR_EDGE.columns, **_re_split_added_columns()},
)


# ---------------------------------------------------------------------------
# Edge definitions — calculator branch exits and aggregator exit
# ---------------------------------------------------------------------------
# Generated from observed schemas: the four-config parity snapshot
# (required = present in every config) plus guarantee / FCSM / provision /
# CCR-bearing harvests. Regime/config-gated columns are CONDITIONAL
# (inject=False) — validated when present, never injected. Composed from
# one shared column inventory plus per-contract extras (the four frames
# share the bulk of their shape).


def _branch_reason_columns() -> dict[str, EdgeColumn]:
    """The Phase 3 ``*_branch_reason`` columns, typed from their vocabularies.

    Built from ``BRANCH_REASON_VOCABULARIES`` rather than written out, so the
    declared category list has exactly one home: adding a vocabulary member
    changes the dtype here and in the producer at once, and the two cannot
    disagree.

    Every one is CONDITIONAL on its producer having run — an SA row carries no
    IRB LGD reason and vice versa — so all are optional and injected as typed
    nulls at edges the producing stage did not reach. A null therefore means
    "this decision was not taken for this row", which is distinct from
    ``UNKNOWN_FALLBACK`` ("it was taken and the answer is not known") and from
    a named limb. The census relies on that three-way distinction.
    """
    return {
        column: EdgeColumn(
            dtype=reason_dtype(vocabulary),
            required=False,
            null_meaning=(
                f"the decision {column} describes was not taken for this row "
                "(the producing branch did not run) — NOT the same as "
                "UNKNOWN_FALLBACK, which means it was taken and the deciding "
                "predicate could not be evaluated"
            ),
        )
        for column, vocabulary in BRANCH_REASON_VOCABULARIES.items()
    }


def _calc_output_common_columns() -> dict[str, EdgeColumn]:
    """Columns shared by all three branch exits AND the aggregator exit."""
    return {
        **_branch_reason_columns(),
        # P5.42: which (site, key) of a keyed SA table priced the row — read by
        # scripts/check_table_key_census.py. Optional: a null means the SA ladder
        # did not run for the row (a CRR IRB row is never SA-weighted).
        SA_RW_TABLE_KEY: EdgeColumn(
            dtype=table_key_dtype(),
            required=False,
            null_meaning="the SA risk-weight ladder did not run for this row",
        ),
        "ancestor_facilities": EdgeColumn(dtype=pl.List(pl.String)),
        "approach": EdgeColumn(dtype=pl.String),
        "approach_applied": EdgeColumn(dtype=pl.String),
        "ava_amount": EdgeColumn(dtype=pl.Float64),
        "beel": EdgeColumn(dtype=pl.Float64),
        "book_code": EdgeColumn(dtype=pl.String),
        "ccf": EdgeColumn(dtype=pl.Float64),
        "ccf_calculation": EdgeColumn(dtype=pl.String),
        "ccf_guaranteed": EdgeColumn(dtype=pl.Float64),
        "ccf_modelled": EdgeColumn(dtype=pl.Float64),
        "ccf_original": EdgeColumn(dtype=pl.Float64),
        "ccf_unguaranteed": EdgeColumn(dtype=pl.Float64),
        "collateral_adjusted_value": EdgeColumn(dtype=pl.Float64),
        "slotting_fccm_exposure_increase": EdgeColumn(
            dtype=pl.Float64, citation="PS1/26 Art. 166C(2)"
        ),
        "slotting_fccm_cvam": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 166C(2)"),
        "slotting_fccm_haircuts": EdgeColumn(dtype=pl.Float64, citation="PS1/26 Art. 166C(2)"),
        "collateral_allocated": EdgeColumn(dtype=pl.Float64),
        "collateral_cash_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_cash_value": EdgeColumn(dtype=pl.Float64),
        "collateral_coverage_pct": EdgeColumn(dtype=pl.Float64),
        "collateral_financial_market_value": EdgeColumn(
            dtype=pl.Float64, citation="PS1/26 Art. 169A"
        ),
        "collateral_financial_value": EdgeColumn(dtype=pl.Float64),
        "collateral_life_insurance_market_value": EdgeColumn(
            dtype=pl.Float64, citation="CRR Art. 212"
        ),
        "collateral_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_other_physical_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_other_physical_value": EdgeColumn(dtype=pl.Float64),
        "collateral_re_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_re_value": EdgeColumn(dtype=pl.Float64),
        "collateral_receivables_market_value": EdgeColumn(dtype=pl.Float64),
        "collateral_receivables_value": EdgeColumn(dtype=pl.Float64),
        "commercial_collateral_value_uncapped": EdgeColumn(dtype=pl.Float64),
        "counterparty_reference": EdgeColumn(dtype=pl.String),
        "cp_annual_revenue": EdgeColumn(dtype=pl.Float64),
        "cp_apply_fi_scalar": EdgeColumn(dtype=pl.Boolean),
        "cp_borrower_income_currency": EdgeColumn(dtype=pl.String),
        "cp_country_code": EdgeColumn(dtype=pl.String),
        "cp_default_status": EdgeColumn(dtype=pl.Boolean),
        "cp_eca_score": EdgeColumn(dtype=pl.Int8),
        "cp_entity_type": EdgeColumn(dtype=pl.String),
        "cp_institution_cqs": EdgeColumn(dtype=pl.Int8),
        "cp_internal_model_id": EdgeColumn(dtype=pl.String),
        "cp_internal_rating_grade": EdgeColumn(dtype=pl.String, required=False),
        "cp_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "cp_is_ccp_client_cleared": EdgeColumn(dtype=pl.Boolean),
        "cp_is_financial_sector_entity": EdgeColumn(dtype=pl.Boolean),
        "cp_is_investment_grade": EdgeColumn(dtype=pl.Boolean),
        "cp_is_managed_as_retail": EdgeColumn(dtype=pl.Boolean),
        "cp_is_natural_person": EdgeColumn(dtype=pl.Boolean),
        "cp_is_qccp": EdgeColumn(dtype=pl.Boolean),
        "cp_is_social_housing": EdgeColumn(dtype=pl.Boolean),
        "cp_is_equivalent_jurisdiction": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 116(5)"),
        "cp_local_currency": EdgeColumn(dtype=pl.String),
        "cp_qualifying_property_count": EdgeColumn(dtype=pl.Int32),
        "cp_scra_grade": EdgeColumn(dtype=pl.String),
        "cp_sovereign_cqs": EdgeColumn(dtype=pl.Int32),
        "cp_total_assets": EdgeColumn(dtype=pl.Float64),
        "cqs": EdgeColumn(dtype=pl.Int8),
        "crm_alloc_covered_bond": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_financial": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_life_insurance": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_other_physical": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_real_estate": EdgeColumn(dtype=pl.Float64),
        "crm_alloc_receivables": EdgeColumn(dtype=pl.Float64),
        "crm_calculation": EdgeColumn(dtype=pl.String),
        "currency": EdgeColumn(dtype=pl.String),
        "drawn_amount": EdgeColumn(dtype=pl.Float64),
        "e_star_group_drawn": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "ead_after_collateral": EdgeColumn(dtype=pl.Float64),
        "ead_after_guarantee": EdgeColumn(dtype=pl.Float64),
        "ead_final": EdgeColumn(dtype=pl.Float64),
        "ead_for_crm": EdgeColumn(dtype=pl.Float64),
        "ead_from_ccf": EdgeColumn(dtype=pl.Float64),
        "ead_gross": EdgeColumn(dtype=pl.Float64),
        "ead_modelled": EdgeColumn(dtype=pl.Float64),
        "ead_pre_crm": EdgeColumn(dtype=pl.Float64),
        "effective_ccf": EdgeColumn(dtype=pl.Float64),
        "effective_maturity": EdgeColumn(dtype=pl.Float64),
        "exposure_class": EdgeColumn(dtype=pl.String),
        "exposure_class_irb": EdgeColumn(dtype=pl.String),
        "exposure_class_sa": EdgeColumn(dtype=pl.String),
        "exposure_collateral_type": EdgeColumn(dtype=pl.String),
        "exposure_for_retail_threshold": EdgeColumn(dtype=pl.Float64),
        "exposure_has_parent": EdgeColumn(dtype=pl.Boolean),
        "exposure_reference": EdgeColumn(dtype=pl.String),
        "exposure_security_cqs": EdgeColumn(dtype=pl.Int8),
        "exposure_security_residual_maturity_years": EdgeColumn(dtype=pl.Float64),
        "exposure_subclass": EdgeColumn(dtype=pl.String),
        "exposure_type": EdgeColumn(dtype=pl.String),
        "exposure_volatility_haircut": EdgeColumn(dtype=pl.Float64),
        "external_cqs": EdgeColumn(dtype=pl.Int8),
        "external_rating_is_issue_specific": EdgeColumn(dtype=pl.Boolean),
        "facility_hierarchy_depth": EdgeColumn(dtype=pl.Int8),
        "facility_limit": EdgeColumn(dtype=pl.Float64),
        "facility_termination_date": EdgeColumn(dtype=pl.Date),
        "fx_rate_applied": EdgeColumn(dtype=pl.Float64),
        "guarantee_amount": EdgeColumn(dtype=pl.Float64),
        "guarantee_fx_haircut": EdgeColumn(dtype=pl.Float64),
        "guarantee_ratio": EdgeColumn(dtype=pl.Float64),
        "guarantee_restructuring_haircut": EdgeColumn(dtype=pl.Float64),
        "guaranteed_portion": EdgeColumn(dtype=pl.Float64),
        "guarantor_approach": EdgeColumn(dtype=pl.String),
        "guarantor_exposure_class": EdgeColumn(dtype=pl.String),
        "guarantor_rating_type": EdgeColumn(dtype=pl.String),
        "guarantor_reference": EdgeColumn(dtype=pl.String),
        "has_facility_property_collateral": EdgeColumn(dtype=pl.Boolean),
        "has_income_cover": EdgeColumn(dtype=pl.Boolean),
        "slotting_stronger_treatment": EdgeColumn(dtype=pl.Boolean, required=False),
        "has_one_day_maturity_floor": EdgeColumn(dtype=pl.Boolean),
        "has_property_collateral": EdgeColumn(dtype=pl.Boolean),
        "has_short_term_ecai": EdgeColumn(dtype=pl.Boolean),
        "has_sufficient_collateral_data": EdgeColumn(dtype=pl.Boolean),
        "interest": EdgeColumn(dtype=pl.Float64),
        "internal_pd": EdgeColumn(dtype=pl.Float64),
        "is_adc": EdgeColumn(dtype=pl.Boolean),
        "is_buy_to_let": EdgeColumn(dtype=pl.Boolean),
        "is_defaulted": EdgeColumn(dtype=pl.Boolean),
        "is_guaranteed": EdgeColumn(dtype=pl.Boolean),
        "is_hvcre": EdgeColumn(dtype=pl.Boolean),
        "is_infrastructure": EdgeColumn(dtype=pl.Boolean),
        "is_mortgage": EdgeColumn(dtype=pl.Boolean),
        "is_obs_commitment": EdgeColumn(dtype=pl.Boolean),
        "is_payroll_loan": EdgeColumn(dtype=pl.Boolean),
        "is_purchased_receivable_commitment": EdgeColumn(dtype=pl.Boolean),
        "is_qrre_transactor": EdgeColumn(dtype=pl.Boolean),
        "is_qualifying_re": EdgeColumn(dtype=pl.Boolean),
        "is_revolving": EdgeColumn(dtype=pl.Boolean),
        "is_sft": EdgeColumn(dtype=pl.Boolean),
        "is_short_term_trade_lc": EdgeColumn(dtype=pl.Boolean),
        "is_sme": EdgeColumn(dtype=pl.Boolean),
        "is_uk_residential_mortgage_commitment": EdgeColumn(dtype=pl.Boolean),
        "is_under_construction": EdgeColumn(dtype=pl.Boolean),
        # CRR Art. 148/150 IRB roll-out-plan flag (COREP C 08.07 / OF 08.07 col
        # 0040). CONDITIONAL (inject=False): the lending schemas declare it, so the
        # loader injects it and it rides the hierarchy -> classifier -> CRM ->
        # branch chain to the aggregator on every run carrying lending rows; a
        # hand-built branch/aggregator test frame that omits it is simply absent
        # (the C 08.07 reader treats an absent column as "no roll-out", col 0040 =
        # 0.0). Never injected here, so it forces no shape change on frames that
        # never carried it.
        "is_under_irb_rollout": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False, citation="CRR Art. 148"
        ),
        "lending_group_adjusted_exposure": EdgeColumn(dtype=pl.Float64),
        "lending_group_reference": EdgeColumn(dtype=pl.String),
        "lending_group_total_exposure": EdgeColumn(dtype=pl.Float64),
        "lgd": EdgeColumn(dtype=pl.Float64),
        "lgd_post_crm": EdgeColumn(dtype=pl.Float64),
        "lgd_pre_crm": EdgeColumn(dtype=pl.Float64),
        "lgd_secured": EdgeColumn(dtype=pl.Float64),
        "lgd_unsecured": EdgeColumn(dtype=pl.Float64),
        "life_ins_collateral_value": EdgeColumn(dtype=pl.Float64),
        "life_ins_secured_rw": EdgeColumn(dtype=pl.Float64),
        "third_party_deposit_value": EdgeColumn(dtype=pl.Float64),
        "third_party_deposit_secured_rw": EdgeColumn(dtype=pl.Float64),
        "ltv": EdgeColumn(dtype=pl.Float64),
        "mapped_parent_facility": EdgeColumn(dtype=pl.String),
        "maturity_date": EdgeColumn(dtype=pl.Date),
        "model_airb_permitted": EdgeColumn(dtype=pl.Boolean),
        "model_firb_permitted": EdgeColumn(dtype=pl.Boolean),
        "model_id": EdgeColumn(dtype=pl.String),
        "model_slotting_permitted": EdgeColumn(dtype=pl.Boolean),
        "mof_risk_type_source": EdgeColumn(dtype=pl.String),
        "netting_agreement_reference": EdgeColumn(dtype=pl.String),
        "nominal_after_provision": EdgeColumn(dtype=pl.Float64),
        "nominal_amount": EdgeColumn(dtype=pl.Float64),
        # Art. 200(1) "other funded credit protection" routing amounts (RD-8).
        # The Art. 232-guarantee route (col 0060) and the AIRB LGD-Modelling
        # route (cols 0171/0172) are MUTUALLY EXCLUSIVE per leg, and which one
        # applies depends on the run-level AIRBCollateralMethod election, which
        # never reaches a template. So engine/crm/ — which holds the config and
        # the pack — decides once and emits the three amounts already routed;
        # the aggregator only aliases them onto the sealed ledger. OPTIONAL
        # (inject=True) while the producing CRM sub-step is still being built:
        # an absent carrier injects a typed null and the sealed twin reads
        # null, never 0.0.
        "ofcp_lgd_cash_deposit": EdgeColumn(
            dtype=pl.Float64, required=False, citation="CRR Art. 200"
        ),
        "ofcp_lgd_life_insurance": EdgeColumn(
            dtype=pl.Float64, required=False, citation="CRR Art. 200"
        ),
        "ofcp_substitution_amount": EdgeColumn(
            dtype=pl.Float64, required=False, citation="CRR Art. 232"
        ),
        "on_bs_for_ead": EdgeColumn(dtype=pl.Float64),
        "on_bs_netting_adjusted_value": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 219"),
        "on_bs_netting_amount": EdgeColumn(dtype=pl.Float64),
        "original_amount": EdgeColumn(dtype=pl.Float64),
        "original_counterparty_reference": EdgeColumn(dtype=pl.String),
        "original_currency": EdgeColumn(dtype=pl.String),
        "other_own_funds_reductions": EdgeColumn(dtype=pl.Float64),
        "parent_facility_reference": EdgeColumn(dtype=pl.String),
        "pd": EdgeColumn(dtype=pl.Float64),
        "post_crm_counterparty_guaranteed": EdgeColumn(dtype=pl.String),
        "post_crm_exposure_class_guaranteed": EdgeColumn(dtype=pl.String),
        "ppu_reason": EdgeColumn(dtype=pl.String),
        "pre_crm_counterparty_reference": EdgeColumn(dtype=pl.String),
        "pre_crm_exposure_class": EdgeColumn(dtype=pl.String),
        "prior_charge_ltv": EdgeColumn(dtype=pl.Float64),
        "external_prior_charge_ltv": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 Art. 124F"
        ),
        "own_prior_charge_ltv": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 Art. 124F"
        ),
        "external_pari_passu_ltv": EdgeColumn(
            dtype=pl.Float64, required=False, citation="PS1/26 Art. 124F"
        ),
        "product_type": EdgeColumn(dtype=pl.String),
        "property_collateral_value": EdgeColumn(dtype=pl.Float64),
        "property_type": EdgeColumn(dtype=pl.String),
        "protection_type": EdgeColumn(dtype=pl.String),
        "provision_allocated": EdgeColumn(dtype=pl.Float64),
        "provision_deducted": EdgeColumn(dtype=pl.Float64),
        "purchased_receivables_subtype": EdgeColumn(dtype=pl.String),
        "qualifies_as_retail": EdgeColumn(dtype=pl.Boolean),
        "re_collateral_non_qualifying": EdgeColumn(dtype=pl.Boolean),
        "re_split_commercial_eligible": EdgeColumn(dtype=pl.Boolean),
        "re_split_commercial_value": EdgeColumn(dtype=pl.Float64),
        "re_split_cre_rental_coverage_met": EdgeColumn(dtype=pl.Boolean),
        "re_split_force_other_re": EdgeColumn(dtype=pl.Boolean),
        "re_split_mode": EdgeColumn(dtype=pl.String),
        "re_split_property_type": EdgeColumn(dtype=pl.String),
        "re_split_property_value": EdgeColumn(dtype=pl.Float64),
        "re_split_residential_eligible": EdgeColumn(dtype=pl.Boolean),
        "re_split_residential_value": EdgeColumn(dtype=pl.Float64),
        "re_split_role": EdgeColumn(dtype=pl.String),
        "re_split_target_class": EdgeColumn(dtype=pl.String),
        "reclassified_to_retail": EdgeColumn(dtype=pl.Boolean),
        "requires_fi_scalar": EdgeColumn(dtype=pl.Boolean),
        "residential_collateral_value": EdgeColumn(dtype=pl.Float64),
        "residential_collateral_value_uncapped": EdgeColumn(dtype=pl.Float64),
        "retail_threshold_exclusion_applied": EdgeColumn(dtype=pl.Boolean),
        "risk_type": EdgeColumn(dtype=pl.String),
        "risk_weight": EdgeColumn(dtype=pl.Float64),
        "root_facility_reference": EdgeColumn(dtype=pl.String),
        "rwa_final": EdgeColumn(dtype=pl.Float64),
        "rwa_post_factor": EdgeColumn(dtype=pl.Float64),
        "rwa_pre_factor": EdgeColumn(dtype=pl.Float64),
        "securitisation_pool_allocations": EdgeColumn(
            dtype=pl.List(pl.Struct({"pool_reference": pl.String, "allocation_pct": pl.Float64}))
        ),
        "securitisation_residual_pct": EdgeColumn(dtype=pl.Float64),
        "seniority": EdgeColumn(dtype=pl.String),
        "sl_type": EdgeColumn(dtype=pl.String),
        "slotting_category": EdgeColumn(dtype=pl.String),
        "sme_size_metric_gbp": EdgeColumn(dtype=pl.Float64),
        "sme_size_source": EdgeColumn(dtype=pl.String),
        "source_facility_reference": EdgeColumn(dtype=pl.String),
        "source_exposure_reference": EdgeColumn(
            dtype=pl.String,
            null_meaning="pre-concatenation base reference (loan / contingent / facility "
            "ref) for reconciliation linking; strips guarantee (__G_/__REM), RE-split and "
            "facility-undrawn (_UNDRAWN) suffixes; namespaced synthetic CCR/SFT rows keep "
            "their prefix; never fabricated",
        ),
        "split_parent_id": EdgeColumn(dtype=pl.String),
        "supporting_factor": EdgeColumn(dtype=pl.Float64),
        "supporting_factor_applied": EdgeColumn(dtype=pl.Boolean),
        "total_collateral_for_lgd": EdgeColumn(dtype=pl.Float64),
        "total_cp_drawn": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "total_exposure_amount": EdgeColumn(dtype=pl.Float64),
        "underlying_risk_type": EdgeColumn(dtype=pl.String),
        "undrawn_amount": EdgeColumn(dtype=pl.Float64),
        "unguaranteed_portion": EdgeColumn(dtype=pl.Float64),
        "value_date": EdgeColumn(dtype=pl.Date),
        "currency_mismatch_multiplier_applied": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False
        ),
        "risk_weight_pre_currency_mismatch": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False
        ),
        # OF 08.01 row 0200 reads this so the row holds the legs whose output-floor
        # weight is the Art. 122(6)(a) 65% under the Art. 122(8)(b) election, not
        # every leg with a raw ``cp_is_investment_grade``, as PS1/26 Annex II
        # requires ("consistent with approach used for the purpose of calculating
        # the output floor"). True = 65%, False = 135%, both set by paragraph 6.
        # CONDITIONAL like the loan-split carriers below: the Basel 3.1 SA
        # risk-weight step writes it on every row its unified pass weights (IRB
        # rows carry the Art. 122(8) outcome), never under CRR; undeclared, the
        # seal strips it.
        INVESTMENT_GRADE_ASSESSED_COL: EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            inject=False,
            citation="PS1/26 Art. 122(6), 122(8)(b)",
            null_meaning="the paragraph 6 weight is not the row's exposure-class weight: "
            "governing election not held, rated, not a corporate, or another rule sets "
            "the weight (Art. 122(11) SME, Art. 133 subordinated, Art. 127 defaulted, "
            "Art. 140(2), CCR trade / default-fund weights); absent = CRR run",
        ),
        # The Basel 3.1 loan-split carriers (``engine/sa/b31_risk_weight_tables.py::
        # with_b31_loan_split_parts``): the secured share and the two part weights of
        # an Art. 124F(1) / 124H(1) weight, which OF 07.00 reports "in two parts"
        # (PS1/26 Annex II p.94). CONDITIONAL: the SA risk-weight step writes them on
        # every Basel 3.1 run, IRB rows included (their SA-equivalent weight), and
        # never under CRR. Undeclared, the seal strips them with no error. They
        # record the DISPATCHER's weight: a later step (Art. 127, CRM substitution,
        # Art. 123B) can re-weight a row that carries them, so a reader checks the
        # row's weight still equals the blend (``reporting/kernel/rw_parts.py``).
        **{
            column: EdgeColumn(
                dtype=pl.Float64,
                required=False,
                inject=False,
                citation="PS1/26 Art. 124F(1), 124H(1), 124L",
                null_meaning="the SA dispatcher did not price the row at an Art. 124F(1) / "
                "124H(1) two-part weight; absent = CRR run",
            )
            for column in LOAN_SPLIT_CARRIERS
        },
        "sa_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        # The exposure value ``sa_rwa`` is priced on (P1.474): ``ead_final`` on a
        # standardised row, the CRM stage's Art. 111 value on an IRB / slotting
        # row, and NULL on an equity row — equity never passes the SA calculator,
        # and its ``sa_rwa`` is its own pre-floor RWA (``aggregator/_equity_prep``),
        # priced on no value in this column. Basel 3.1 only, like ``sa_rwa``.
        "ead_sa_equivalent": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="PS1/26 Art. 92(3A)"
        ),
        "fcsm_collateral_rw": EdgeColumn(dtype=pl.Float64, required=False),
        "fcsm_collateral_value": EdgeColumn(dtype=pl.Float64, required=False),
        "guarantee_benefit_rw": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "guarantee_count": EdgeColumn(dtype=pl.UInt32, required=False),
        "guarantee_currency": EdgeColumn(dtype=pl.String, required=False),
        "guarantee_reference": EdgeColumn(dtype=pl.String, required=False),
        "guarantee_status": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "guarantor": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_country_code": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_cqs": EdgeColumn(dtype=pl.Int8, required=False),
        "guarantor_entity_type": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "guarantor_internal_pd": EdgeColumn(dtype=pl.Float64, required=False),
        "guarantor_is_equivalent_jurisdiction": EdgeColumn(
            dtype=pl.Boolean, required=False, citation="CRR Art. 116(5)"
        ),
        "guarantor_internal_grade": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_pd": EdgeColumn(dtype=pl.Float64, required=False),
        "guarantor_rw": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "guarantor_scra_grade": EdgeColumn(dtype=pl.String, required=False),
        # The home-sovereign carriers that priced an unrated guarantor (P1.335),
        # declared so the calculator seal keeps them on the output as the audit
        # trail of guarantor_rw (an undeclared column is stripped by conform).
        "guarantor_sovereign_cqs": EdgeColumn(
            dtype=pl.Int32,
            required=False,
            citation="CRR Art. 121(1)",
            null_meaning="the guarantor's central government is unrated (Art. 121(2))",
        ),
        "guarantor_local_currency": EdgeColumn(
            dtype=pl.String,
            required=False,
            citation="PS1/26 Art. 121(6)",
            null_meaning="not supplied: the UK / EU domestic currency of the guarantor's "
            "country stands in",
        ),
        "guarantor_seniority": EdgeColumn(dtype=pl.String, required=False),
        "includes_restructuring": EdgeColumn(dtype=pl.Boolean, required=False),
        "is_guarantee_beneficial": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "original_guarantee_amount": EdgeColumn(dtype=pl.Float64, required=False),
        "parent_exposure_reference": EdgeColumn(dtype=pl.String, required=False),
        "pre_crm_risk_weight": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "provision_on_drawn": EdgeColumn(dtype=pl.Float64, required=False),
        "provision_on_nominal": EdgeColumn(dtype=pl.Float64, required=False),
        **_ccr_report_columns(),
        "source_netting_set_id": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "ccr_method": EdgeColumn(dtype=pl.String, required=False, inject=False),
        # Settlement-risk / default-fund audit band (Art. 308/309/378/379) —
        # conditional pass-through on the synthetic CCR rows.
        "regulatory_band": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "wwr_lgd_override": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "addon_aggregate": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "addon_by_asset_class": EdgeColumn(
            dtype=pl.Struct(
                {
                    "interest_rate": pl.Float64,
                    "fx": pl.Float64,
                    "credit": pl.Float64,
                    "equity": pl.Float64,
                    "commodity": pl.Float64,
                    "other": pl.Float64,
                }
            ),
            required=False,
            inject=False,
        ),
        "cva_effective_maturity_years": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_sft_covered": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "cva_covered_ead": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "pfe_multiplier": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "pfe_addon": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rc_unmargined": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rc_margined": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rc": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "alpha_applied": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "transitional_add_on": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "ead_ccr": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
    }


SA_BRANCH_EDGE: EdgeContract = EdgeContract(
    name="sa_branch",
    columns={
        **_calc_output_common_columns(),
        # Facility-share fan-out carriers, named on this literal dict in their
        # own right rather than inherited: the aggregator's resolver reads them
        # off ALL THREE branch frames (a candidate can be standardised, IRB or
        # slotting), and a carrier dropped at one branch edge would leave that
        # branch's losing candidates inside S-TREA and the expected-loss summary.
        # Semantics documented once at _hierarchy_resolved_columns.
        "facility_share_group": EdgeColumn(dtype=pl.String, required=False),
        "is_facility_share_candidate": EdgeColumn(
            dtype=pl.Boolean, required=False, default=False, fill_null_default=True
        ),
        "cp_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_internal_grade": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "cp_internal_rating_grade": EdgeColumn(dtype=pl.String),
        "cp_is_core_market_participant": EdgeColumn(dtype=pl.Boolean),
        "is_presold": EdgeColumn(dtype=pl.Boolean),
        "original_maturity_years": EdgeColumn(dtype=pl.Float64),
        "residual_maturity_years": EdgeColumn(dtype=pl.Float64),
        "sl_project_phase": EdgeColumn(dtype=pl.String),
        # The specific part of ``provision_allocated``, which C 09.01 reports apart from
        # the general part (cols 0055 / 0050).
        "provision_specific_allocated": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 110"),
        "ead_calculation_method": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "pre_fcsm_risk_weight": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        # PS1/26 Art. 110A / 122(4) audit flag: True where the due-diligence override
        # raised the SA risk weight. CONDITIONAL — written on every Basel 3.1 run and
        # never under CRR. SA branch only: on an IRB row the override raises just the
        # output-floor SA-equivalent, never the reported weight, so the flag is not
        # carried there.
        "due_diligence_override_applied": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False, citation="PS1/26 Art. 122(4)"
        ),
        # The Simple-Method decline (P1.346): True where the Art. 222(3) blend was
        # applied, False where the exposure's collateral outweighed it and the leg
        # was declined (CRR Art. 193(1); PS1/26 Art. 193(2A) election). CONDITIONAL:
        # written on every row of a Simple-Method run, never otherwise. C 07.00 /
        # OF 07.00 col 0070 gates on it, so it must survive to the aggregator exit.
        "fcsm_substitution_applied": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            inject=False,
            citation="CRR Art. 193(1); PS1/26 Art. 193(2A)",
            null_meaning="the Simple Method was not elected; absent = Comprehensive run",
        ),
    },
)


IRB_BRANCH_EDGE: EdgeContract = EdgeContract(
    name="irb_branch",
    columns={
        **_calc_output_common_columns(),
        # Facility-share fan-out carriers — see SA_BRANCH_EDGE.
        "facility_share_group": EdgeColumn(dtype=pl.String, required=False),
        "is_facility_share_candidate": EdgeColumn(
            dtype=pl.Boolean, required=False, default=False, fill_null_default=True
        ),
        "correlation": EdgeColumn(dtype=pl.Float64),
        "el_after_adjustment": EdgeColumn(dtype=pl.Float64),
        "el_excess": EdgeColumn(dtype=pl.Float64),
        "el_pre_adjustment": EdgeColumn(dtype=pl.Float64),
        "el_shortfall": EdgeColumn(dtype=pl.Float64),
        "expected_loss": EdgeColumn(dtype=pl.Float64),
        "irb_maturity_m": EdgeColumn(dtype=pl.Float64),
        "is_airb": EdgeColumn(dtype=pl.Boolean),
        "k": EdgeColumn(dtype=pl.Float64),
        "lgd_floored": EdgeColumn(dtype=pl.Float64),
        "lgd_input": EdgeColumn(dtype=pl.Float64),
        "maturity": EdgeColumn(dtype=pl.Float64),
        "maturity_adjustment": EdgeColumn(dtype=pl.Float64),
        "mortgage_rw_floor_adjustment": EdgeColumn(dtype=pl.Float64),
        # The Art. 154(4A)(b) scope term the floor above was gated on (P1.337),
        # kept on the branch exit so a leg's missing add-on is explainable from
        # the leg itself. Same False default as at the hierarchy edge.
        NON_UK_RESIDENTIAL_SECURITY_COL: EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            default=False,
            fill_null_default=True,
            citation="PS1/26 Art. 154(4A)(b)",
        ),
        "pd_floored": EdgeColumn(dtype=pl.Float64),
        "post_model_adjustment_el": EdgeColumn(dtype=pl.Float64),
        "post_model_adjustment_rwa": EdgeColumn(dtype=pl.Float64),
        # The specific-CRA part of ``provision_allocated``: the expected-loss
        # summary reads the branch frame to put defaulted SPECIFIC CRA in 'D'
        # and the defaulted GENERAL CRA in 'B' (PS1/26 Art. 159(1)).
        "provision_specific_allocated": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_159),
        "rwa": EdgeColumn(dtype=pl.Float64),
        "rwa_pre_adjustments": EdgeColumn(dtype=pl.Float64),
        "scaling_factor": EdgeColumn(dtype=pl.Float64),
        "turnover_m": EdgeColumn(dtype=pl.Float64),
        "unrecognised_exposure_adjustment": EdgeColumn(dtype=pl.Float64),
        "cp_internal_rating_grade": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "cp_is_core_market_participant": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "is_presold": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "original_maturity_years": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "residual_maturity_years": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "sl_project_phase": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "double_default_unfunded_protection": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False
        ),
        "expected_loss_irb_original": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "guarantee_method_used": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "reporting_pd_post_crm": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 161/236"
        ),
        "reporting_pd_post_crm_pre_floor": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 161/236"
        ),
        "reporting_lgd_post_crm": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 161/236"
        ),
        "guarantor_is_financial_sector_entity": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False
        ),
        "guarantor_requires_fi_scalar": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "guarantor_rw_irb": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "guarantor_rw_post_nbd": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "irb_lgd_double_default": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "is_double_default_eligible": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "pre_crm_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "risk_weight_irb_original": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rw_direct": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rwa_irb_original": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
    },
)


SLOTTING_BRANCH_EDGE: EdgeContract = EdgeContract(
    name="slotting_branch",
    columns={
        **_calc_output_common_columns(),
        "slotting_rwa_pma_scope": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "slotting_el_pma_scope": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "el_pre_adjustment": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "el_after_adjustment": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "post_model_adjustment_el": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rwa_pre_adjustments": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "post_model_adjustment_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        # Facility-share fan-out carriers — see SA_BRANCH_EDGE. A specialised-
        # lending facility's undrawn candidate takes the slotting branch, so the
        # resolver's floored-branch predicate must be able to see it here too.
        "facility_share_group": EdgeColumn(dtype=pl.String, required=False),
        "is_facility_share_candidate": EdgeColumn(
            dtype=pl.Boolean, required=False, default=False, fill_null_default=True
        ),
        "el_excess": EdgeColumn(dtype=pl.Float64),
        "el_shortfall": EdgeColumn(dtype=pl.Float64),
        "expected_loss": EdgeColumn(dtype=pl.Float64),
        "is_pre_operational": EdgeColumn(dtype=pl.Boolean),
        "is_short_maturity": EdgeColumn(dtype=pl.Boolean),
        # The short-maturity BAND decision, distinct from the maturity fact
        # above on one population only: CRR Table 1's < 2.5y row (mandatory,
        # every grade) and the PS1/26 'Satisfactory'/'Weak'/'Default' single
        # columns follow the fact; a PS1/26 'Strong'/'Good' leg is short only on
        # column A/C, the firm's Art. 153(5)(d) election. The Art. 158(6) EL rate
        # and the C 08.06 / CR10 maturity rows follow it.
        "slotting_stronger_treatment": EdgeColumn(dtype=pl.Boolean, required=False),
        "slotting_short_maturity_rw_applied": EdgeColumn(
            dtype=pl.Boolean, citation="PS1/26 Art. 153(5)(c)-(d)"
        ),
        # See IRB_BRANCH_EDGE: the Art. 159(1) 'B' / 'D' split of provisions.
        "provision_specific_allocated": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_159),
        "remaining_maturity_years": EdgeColumn(dtype=pl.Float64),
        "rwa": EdgeColumn(dtype=pl.Float64),
        "slotting_el_rate": EdgeColumn(dtype=pl.Float64),
        "cp_internal_rating_grade": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "cp_is_core_market_participant": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "is_presold": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "original_maturity_years": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "residual_maturity_years": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "sl_project_phase": EdgeColumn(dtype=pl.String, required=False, inject=False),
    },
)


AGGREGATOR_EXIT_EDGE: EdgeContract = EdgeContract(
    name="aggregator_exit",
    columns={
        **_calc_output_common_columns(),
        # The winning facility-share candidate keeps its group to reporting, so
        # a reader of the sealed ledger can tell an allocated undrawn commitment
        # from an ordinary one. The candidate flag rides along as the resolver's
        # own observable: by this edge every loser has been dropped, so a True
        # value on the sealed exit is a resolver defect and asserting on it is
        # how that defect becomes visible rather than silent.
        "facility_share_group": EdgeColumn(dtype=pl.String, required=False),
        # No ``fill_null_default`` here, unlike the three branch edges: this edge
        # is sealed on an ALREADY-MATERIALISED frame, and a fill adds a
        # ``with_columns`` node on top of the eager backing that
        # tests/unit/test_aggregator_eager_views.py counts.
        #
        # That omission is only safe because EVERY producer resolves the flag
        # itself, and there are two of them, not one. The SA / IRB / slotting
        # branch seals fill it on every row that passes through one; equity rows
        # pass through NONE of them — ``prepare_equity_results`` is concatenated
        # straight onto the combined frame — so
        # ``engine/aggregator/_equity_prep.py`` emits the literal False (and a
        # typed null group) itself. Add a producer that bypasses the branch seals
        # and it must do the same, or this column becomes three-state on the
        # sealed exit with nothing here to catch it.
        "is_facility_share_candidate": EdgeColumn(dtype=pl.Boolean, required=False, default=False),
        # Post-guarantee twin of approach_applied: the guaranteed slice of an
        # SA-guaranteed exposure is reported under the guarantor's standardised
        # approach (Art. 235 risk-weight substitution), while an IRB-guaranteed
        # slice keeps the obligor's IRB approach (Art. 161 parameter substitution).
        # Pairs with exposure_class_post_crm so class and approach partition the
        # same post-guarantee money. Computed by the aggregator
        # (_add_post_crm_reporting_approach).
        "approach_post_crm": EdgeColumn(dtype=pl.String, citation="CRR Art. 235"),
        # --- Canonical reporting projection (Phase 7 S2) ------------------
        # The per-leg substitution ledger, named once at the producer
        # (_add_reporting_projection). reporting_class/_origin and the
        # approach twins are aliases of the sealed columns above, save one
        # relabel: on an F-IRB / A-IRB twin of a CRR non-named MDB the class
        # twin reads the Art. 147(4)(c) institutions class, not the Art. 112
        # label ``mdb`` the IRB templates have no sheet or row for (P1.366);
        # reporting_leg_role names the physical __G_/__REM guarantee split
        # (the __REM leg is `retained`);
        # reporting_method materialises the STD/FIRB/AIRB/SLOTTING/EQUITY
        # label of the post-substitution approach; reporting_ead/_rw alias
        # ead_final/risk_weight AFTER the residual multiplier and floor.
        "reporting_approach": EdgeColumn(dtype=pl.String, citation="CRR Art. 235"),
        "reporting_approach_origin": EdgeColumn(dtype=pl.String),
        "reporting_class": EdgeColumn(dtype=pl.String, citation="CRR Art. 235"),
        "reporting_class_origin": EdgeColumn(
            dtype=pl.String, citation="CRR Art. 112 / Art. 147(4)(c)"
        ),
        # The applied class with the Art. 112(1)(j) default limb left out: what an
        # exposure in default "would otherwise have been assigned to" (PS1/26 Annex
        # II rows 0300 / 0320). Equal to reporting_class_origin on every row not in
        # default, except a CRR IRB non-named MDB, which keeps ``mdb`` here (only
        # the SA template C 07.00 reads this column). Computed by the aggregator
        # (_add_exposure_class_applied).
        REPORTING_CLASS_PRE_DEFAULT_COL: EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        # The geographical mirror of the class pair (PS1/26 Annex II §3.4
        # ¶86/¶87): the origin twin is the obligor's own cp_country_code, the
        # post twin the guarantor's country on a BENEFICIALLY guaranteed leg.
        # C 09.01 / C 09.02 report the pre-conversion original exposure at the
        # immediate obligor's country and the exposure value / RWEA at the
        # ultimate obligor's, so the geographical sheet axis needs both.
        "reporting_country": EdgeColumn(
            dtype=pl.String,
            citation="CRR Art. 235",
            null_meaning=(
                "neither the guarantor's nor the obligor's country of "
                "incorporation is known for this leg (cp_country_code is itself "
                "null) — the leg reports on no country sheet; must NOT be filled"
            ),
        ),
        "reporting_country_origin": EdgeColumn(
            dtype=pl.String,
            null_meaning=(
                "the obligor's country of incorporation is unknown "
                "(cp_country_code is null) — the leg reports on no country "
                "sheet; must NOT be filled"
            ),
        ),
        "reporting_ead": EdgeColumn(dtype=pl.Float64),
        "reporting_leg_role": EdgeColumn(dtype=pl.String, citation="CRR Art. 235"),
        "reporting_method": EdgeColumn(dtype=pl.String),
        "reporting_on_balance_sheet": EdgeColumn(
            dtype=pl.Boolean,
            null_meaning=(
                "exposure_type outside the loan/equity/facility/contingent "
                "vocabulary — the row belongs to neither the on- nor the "
                "off-balance-sheet template cells (matches the reporting kernel's "
                "exposure_type rule; must NOT be filled to a side)"
            ),
        ),
        "reporting_rw": EdgeColumn(dtype=pl.Float64),
        "reporting_subclass": EdgeColumn(dtype=pl.String),
        # Effective IRB risk parameters after beneficial parameter
        # substitution. C 08.03's post-CRM block reads them for BOTH its values
        # (cols 0050/0070, weighted by post-CRM EAD) and the PD-range ROW that
        # block reports in - ``_pre_floor`` is the same PD before the
        # Art. 160(1)/163(1) input floor, the basis OF 08.03's row axis is
        # stated on. Conditional because a run with no guarantee sub-step never
        # creates the candidates; reporting consumers fall back to pd_floored /
        # pd / lgd_floored on that shape, which is what makes the post-CRM
        # banding degrade to the obligor banding.
        "reporting_pd_post_crm": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 161/236"
        ),
        "reporting_pd_post_crm_pre_floor": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 161/236"
        ),
        "reporting_lgd_post_crm": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation="CRR Art. 161/236"
        ),
        # Floored gross-exposure carriers: the raw drawn/interest/nominal/
        # undrawn amounts clipped at 0 (CRR Art. 111 SA / Art. 166 IRB), so a
        # negative on-balance netting deposit never makes a gross-exposure
        # template cell (COREP C 07/C 08, Pillar 3 CR4/5/6/10) report a
        # negative figure. Nulls stay null. Produced by the aggregator's
        # _add_reporting_projection alongside the other reporting_* aliases.
        "reporting_gross_drawn": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111"),
        "reporting_gross_interest": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111"),
        "reporting_gross_nominal": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111"),
        "reporting_gross_undrawn": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 111"),
        # Per-side floored gross carriers: the on/off-balance-sheet gross a
        # template cell sums DIRECTLY, independent of reporting_on_balance_sheet
        # (which stays a strict loan/facility/contingent ladder — the pipeline
        # emits facility_undrawn, a value that ladder nulls, so its headroom was
        # silently dropped from both gross sides while its EAD stayed in the
        # EAD/RWEA cells). on-side = floored drawn + interest for the on-balance
        # credit types; off-side = a contingent's nominal, a facility_undrawn's
        # undrawn (once), a loan's true 0.0. Produced by the aggregator's
        # _add_reporting_projection alongside the other reporting_* aliases.
        "reporting_gross_on_bs": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 111",
            null_meaning=(
                "row is outside the on/off-balance-sheet credit-risk gross scope "
                "(a CCR / settlement leg — its EAD/RWEA still report), or an "
                "on-balance credit type whose drawn AND interest are both unknown; "
                "must NOT be filled to 0.0"
            ),
        ),
        "reporting_gross_off_bs": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 111",
            null_meaning=(
                "row is outside the on/off-balance-sheet credit-risk gross scope "
                "(a CCR / settlement leg — its EAD/RWEA still report); must NOT be "
                "filled to 0.0"
            ),
        ),
        # CRM techniques taken into account in LGD estimates (COREP C 08.01/02
        # cols 0180/0190/0200/0210), with the METHOD-DEPENDENT basis resolved
        # once by the aggregator's _add_reporting_projection: an AIRB leg
        # carries the ESTIMATED MARKET VALUE, every other leg the ADJUSTED
        # value C_i (PS1/26 Annex II p.108; CRR Annex II p.101 keys the same
        # split on "where own estimates of LGD are (not) used"). Templates read
        # these instead of picking among the raw collateral_*_value /
        # collateral_*_market_value twins — the basis is a regulatory decision,
        # not a presentation one. The financial carrier folds cash on deposit
        # in: the CRM stage categorises cash ahead of financial, but
        # Art. 197(1)(a) makes it eligible financial collateral and col 0180 is
        # its home (the Art. 231 waterfall already groups the two).
        "reporting_crm_lgd_financial": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 197",
            null_meaning=(
                "neither financial nor cash collateral was computed for this leg "
                "on the basis its approach selects (both carriers null) — NOT an "
                "absence of collateral; must NOT be filled to 0.0"
            ),
        ),
        "reporting_crm_lgd_real_estate": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 181",
            null_meaning=(
                "immovable-property collateral was never computed for this leg on "
                "the basis its approach selects — NOT an absence of collateral; "
                "must NOT be filled to 0.0"
            ),
        ),
        "reporting_crm_lgd_other_physical": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 181",
            null_meaning=(
                "other physical collateral was never computed for this leg on the "
                "basis its approach selects — NOT an absence of collateral; must "
                "NOT be filled to 0.0"
            ),
        ),
        "reporting_crm_lgd_receivables": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 181",
            null_meaning=(
                "receivables collateral was never computed for this leg on the "
                "basis its approach selects — NOT an absence of collateral; must "
                "NOT be filled to 0.0"
            ),
        ),
        # RD-8: the sealed twins of the three Art. 200(1) routing amounts.
        # engine/crm/ resolves the Art. 232-guarantee vs AIRB-LGD-Modelling
        # route ONCE per leg (the run-level AIRBCollateralMethod election never
        # reaches a template), so these are plain aliases — the aggregator adds
        # no logic. Mutually exclusive by construction, which is what makes
        # {c0170} = {c0171}+{c0172}+{c0173} and the 0060/0171-0172 exclusivity
        # structural rather than a reporting-layer convention.
        "reporting_ofcp_lgd_cash_deposit": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 200",
            null_meaning=(
                "the CRM stage's Art. 200(1) routing did not run for this leg "
                "(the carrier is absent upstream) — NOT a zero amount; must NOT "
                "be filled to 0.0"
            ),
        ),
        "reporting_ofcp_lgd_life_insurance": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 200",
            null_meaning=(
                "the CRM stage's Art. 200(1) routing did not run for this leg "
                "(the carrier is absent upstream) — NOT a zero amount; must NOT "
                "be filled to 0.0"
            ),
        ),
        "reporting_ofcp_substitution": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 232",
            null_meaning=(
                "the CRM stage's Art. 200(1) routing did not run for this leg "
                "(the carrier is absent upstream) — NOT a zero amount; must NOT "
                "be filled to 0.0"
            ),
        ),
        # The parts of the Art. 159 comparison amount, by type: C 09.01/02 cols
        # 0055/0050/0061, and the whole of it in C 08 and Pillar 3 CR6.
        "reporting_specific_provision": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 110",
            null_meaning="no provision was resolved for this leg (a counterparty credit risk row)",
        ),
        "reporting_general_provision": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 110",
            null_meaning="no provision was resolved for this leg (a counterparty credit risk row)",
        ),
        "reporting_own_funds_reductions": EdgeColumn(
            dtype=pl.Float64,
            citation=_CITE_CRR_159,
            null_meaning="the input states no additional value adjustment or other reduction",
        ),
        # Phase 7 decision F8 (recorded): the additive per-leg substitution
        # relief, ead_final x guarantee_benefit_rw (borrower-basis RW minus
        # substituted RW, snapshotted at the branch BEFORE supporting
        # factors and the portfolio floor). 0.0 on retained/whole/
        # non-beneficial legs.
        "guarantee_rwa_benefit": EdgeColumn(
            dtype=pl.Float64,
            citation="CRR Art. 235",
            null_meaning=(
                "the substitution machinery never ran for this run (no CRM "
                "guarantee sub-step, so the branch delta column is absent). "
                "NOT zero relief; must not be filled to 0.0. Slotting legs "
                "substitute via RWSM (Art. 235(1), the 2026-07-12 fix) and "
                "carry real benefits like SA/IRB legs"
            ),
        ),
        # ------------------------------------------------------------------
        "correlation": EdgeColumn(dtype=pl.Float64),
        "cp_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_internal_grade": EdgeColumn(dtype=pl.String, required=False),
        "guarantor_grade_model_id": EdgeColumn(dtype=pl.String, required=False),
        "cp_internal_rating_grade": EdgeColumn(dtype=pl.String),
        "cp_is_core_market_participant": EdgeColumn(dtype=pl.Boolean),
        "el_after_adjustment": EdgeColumn(dtype=pl.Float64),
        "el_excess": EdgeColumn(dtype=pl.Float64),
        "slotting_rwa_pma_scope": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "slotting_el_pma_scope": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "el_pre_adjustment": EdgeColumn(dtype=pl.Float64),
        "el_shortfall": EdgeColumn(dtype=pl.Float64),
        "equity_type": EdgeColumn(dtype=pl.String, required=False),
        # The CRR equity method actually applied by the equity calculator
        # (``sa`` = Art. 133, ``irb_simple`` = Art. 155(2), ``pd_lgd`` =
        # Art. 155(3), ``irb_fixed_rw`` = an IRB firm's Art. 48(4) 250% leg
        # outside Art. 155, C 10.01 row 0110). CONDITIONAL (inject=False): the
        # equity path emits it, so it is present on any run carrying an equity
        # book (null on non-equity
        # legs via the diagonal concat) and simply absent from an equity-free
        # run — never injected, so the eager-backed seal stays a shallow
        # DataFrame.lazy() wrap (mirrors the other equity-run-only columns).
        # Pillar 3 CR10.5 partitions the Art. 155(2) simple-RW disclosure on this
        # (``reporting_approach_origin == "equity"`` AND ``equity_method ==
        # "irb_simple"``), since the sealed ``reporting_method`` collapses every
        # equity leg to ``EQUITY``.
        "equity_method": EdgeColumn(
            dtype=pl.String,
            required=False,
            inject=False,
            citation="CRR Art. 155(2)",
            null_meaning="null = non-equity leg; absent = equity-free run; never a method",
        ),
        # The Art. 132/132A approach the equity calculator applied to a CIU
        # wrapper (``look_through`` = Art. 132(3), ``mandate_based`` =
        # Art. 132A(2), ``fallback`` = Art. 132(2) 1,250%). An INPUT column
        # (``data/schemas.py`` EQUITY_EXPOSURE_SCHEMA, validated against
        # VALID_CIU_APPROACHES) that the equity path carries through, so it is
        # CONDITIONAL (inject=False) on exactly the ``equity_method`` terms: null
        # on non-CIU legs via the diagonal concat, absent on an equity-free run,
        # never injected — the eager-backed seal stays a shallow
        # DataFrame.lazy() wrap. Without this declaration the seal's
        # ``lf.select(emitted)`` strips it, and the rows it is the ONLY carrier
        # for render permanently null with no error: C 07.00 / OF 07.00 rows
        # 0281-0283 (``corep/c07.py::_CIU_ROW_APPROACH``) and Pillar 3 OV1 rows
        # 12-14 (``pillar3/ov1.py::_EQUITY_SUBAPPROACH_REFS``).
        "ciu_approach": EdgeColumn(
            dtype=pl.String,
            required=False,
            inject=False,
            citation="PS1/26 Art. 132",
            null_meaning="null = non-CIU leg; absent = equity-free run; never an approach",
        ),
        # The PS1/26 Credit Risk: General Provisions rules 4.2 / 4.3 carriers the
        # equity calculator writes (``_apply_standardised_equity_transitional``):
        # non-null ONLY on a leg whose weight those rules set; typed nulls on every
        # other equity-table leg under Basel 3.1; not produced under CRR. Same
        # CONDITIONAL terms as ``equity_method`` (absent on an equity-free or CRR
        # run, never injected). OF 07.00 reads all three: the risk-weight row is
        # the Article 133 weight the rules replaced (Annex II p.95, "reported
        # against the risk weights set out in Article 133 [...] disregarding the
        # transitional provisions"; ``corep/c07_rw_bands.py::rw_band_expr``) and
        # memorandum rows 0371-0374 key the label and the higher-risk flag.
        # Undeclared, the seal stripped them and those rows published null.
        "equity_transitional_approach": EdgeColumn(
            dtype=pl.String,
            required=False,
            inject=False,
            citation="PS1/26 Credit Risk: General Provisions rules 4.1-4.3",
            null_meaning=(
                "null = leg not weighted under rules 4.2/4.3; absent = equity-free or CRR run"
            ),
        ),
        "equity_higher_risk": EdgeColumn(
            dtype=pl.Boolean,
            required=False,
            inject=False,
            citation="PS1/26 Art. 133(4)",
            null_meaning="null = leg not under the transitional rules; never 'not higher risk'",
        ),
        "risk_weight_pre_equity_transitional": EdgeColumn(
            dtype=pl.Float64,
            required=False,
            inject=False,
            citation="PS1/26 Art. 133(3)-(4)",
            null_meaning="null = the applied risk_weight is already the Article 133 weight",
        ),
        "expected_loss": EdgeColumn(dtype=pl.Float64),
        # Applied reporting class: SA rows carry the SME-managed-as-retail /
        # defaulted applied-treatment class; every other approach keeps
        # exposure_class. Computed by the aggregator (_add_exposure_class_applied).
        "exposure_class_applied": EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        # Post-guarantee twin of exposure_class_applied: the guaranteed slice is
        # reported under the guarantor's class (Art. 235 substitution). Consumed by
        # the reconciliation's post-guarantee by-class allocation.
        "exposure_class_post_crm": EdgeColumn(dtype=pl.String, citation="CRR Art. 235"),
        "irb_maturity_m": EdgeColumn(dtype=pl.Float64),
        "is_airb": EdgeColumn(dtype=pl.Boolean),
        "is_pre_operational": EdgeColumn(dtype=pl.Boolean),
        "is_presold": EdgeColumn(dtype=pl.Boolean),
        "is_short_maturity": EdgeColumn(dtype=pl.Boolean),
        # Slotting legs only (null elsewhere): the short-maturity band — see
        # SLOTTING_BRANCH_EDGE. C 08.06 / CR10 key their maturity rows on it, so
        # a column-B 'Strong' leg never sits on the 50% row, and a short-dated
        # 'Satisfactory'/'Weak'/'Default' leg sits on its < 2.5-year row.
        "slotting_stronger_treatment": EdgeColumn(dtype=pl.Boolean, required=False),
        "slotting_short_maturity_rw_applied": EdgeColumn(
            dtype=pl.Boolean,
            citation="PS1/26 Art. 153(5)(c)-(d)",
            null_meaning="null = not a slotting leg",
        ),
        "k": EdgeColumn(dtype=pl.Float64),
        "lgd_floored": EdgeColumn(dtype=pl.Float64),
        "lgd_input": EdgeColumn(dtype=pl.Float64),
        "maturity": EdgeColumn(dtype=pl.Float64),
        "maturity_adjustment": EdgeColumn(dtype=pl.Float64),
        "mortgage_rw_floor_adjustment": EdgeColumn(dtype=pl.Float64),
        "original_maturity_years": EdgeColumn(dtype=pl.Float64),
        "pd_floored": EdgeColumn(dtype=pl.Float64),
        "post_model_adjustment_el": EdgeColumn(dtype=pl.Float64),
        "post_model_adjustment_rwa": EdgeColumn(dtype=pl.Float64),
        "remaining_maturity_years": EdgeColumn(dtype=pl.Float64),
        "residual_maturity_years": EdgeColumn(dtype=pl.Float64),
        "rwa": EdgeColumn(dtype=pl.Float64),
        "rwa_pre_adjustments": EdgeColumn(dtype=pl.Float64),
        "scaling_factor": EdgeColumn(dtype=pl.Float64),
        "sl_project_phase": EdgeColumn(dtype=pl.String),
        "slotting_el_rate": EdgeColumn(dtype=pl.Float64),
        "turnover_m": EdgeColumn(dtype=pl.Float64),
        "unrecognised_exposure_adjustment": EdgeColumn(dtype=pl.Float64),
        "floor_impact_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "floor_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "is_floor_binding": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "output_floor_pct": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rwa_pre_floor": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "double_default_unfunded_protection": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False
        ),
        "ead_calculation_method": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "expected_loss_irb_original": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "guarantee_method_used": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "guarantor_is_financial_sector_entity": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False
        ),
        "guarantor_requires_fi_scalar": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "guarantor_rw_irb": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "guarantor_rw_post_nbd": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "irb_lgd_double_default": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "is_double_default_eligible": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "pre_crm_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "pre_fcsm_risk_weight": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        # SA-branch audit flag (see SA_BRANCH_EDGE): null on IRB and slotting rows and
        # on equity-calculator rows (the equity_exposures table), which never carry it.
        # Equity-class rows from the loan / contingent tables are SA-branch rows and do.
        "due_diligence_override_applied": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False, citation="PS1/26 Art. 122(4)"
        ),
        # C 07.00 col 0070's gate — see SA_BRANCH_EDGE (P1.346).
        "fcsm_substitution_applied": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "risk_weight_irb_original": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rw_direct": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "rwa_irb_original": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        # Portfolio BA-CVA RWEA, broadcast as a constant column by the
        # aggregation stage's CVA roll-up so the COREP C 34.04 (P8.50) and
        # Pillar III CCR2 (P8.51) consumers can read the scalar from the results
        # LazyFrame (PRA PS1/26 Own Funds Part 4(b); CVA Part 4.2-4.4).
        "retained_position_pool": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "retained_position_treatment": EdgeColumn(dtype=pl.String, required=False, inject=False),
        "retained_position_cet1_deduction": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False
        ),
        "reporting_cva_coverage_complete": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False
        ),
        "reporting_credit_model_permission": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False
        ),
        "reporting_any_model_permission": EdgeColumn(
            dtype=pl.Boolean, required=False, inject=False
        ),
        "reporting_floor_applicable": EdgeColumn(dtype=pl.Boolean, required=False, inject=False),
        "cva_capital": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_k_reduced": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_systematic": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_idiosyncratic": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_k_hedged": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_hedged_systematic": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_hedged_idiosyncratic": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_misalignment": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_k_full": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
        "cva_rwa": EdgeColumn(dtype=pl.Float64, required=False, inject=False),
    },
)
"""The reporting input contract — the aggregator's combined per-leg results frame.

``OutputAggregator.aggregate`` broadcasts any portfolio permissions and BA-CVA
scalars onto the combined results immediately before its producer seal.

Of the ~300 declared columns, only a small ``REPORTING_SURFACE`` group is the
actual reporting contract new template authors should read — see that frozenset.
"""


# The reporting surface: the columns a COREP / Pillar 3 template author actually
# consumes off the aggregator exit. Everything else on AGGREGATOR_EXIT_EDGE is
# calculation provenance / audit that rides along for reconciliation and debug.
# New template modules read THESE names (never the raw exposure_class / approach
# twins the per-leg reporting ledger already resolves). Annotation only — this
# does NOT prune, reorder, or reclassify any edge column.
REPORTING_SURFACE: frozenset[str] = frozenset(
    {
        # Canonical per-leg substitution ledger (Phase 7 S2): post-substitution
        # class/approach/method + their origination twins, leg role, on/off-BS
        # flag, and the EAD/RW/subclass aliases of the sealed final values.
        "reporting_approach",
        "reporting_approach_origin",
        "reporting_class",
        "reporting_class_origin",
        REPORTING_CLASS_PRE_DEFAULT_COL,
        "reporting_country",
        "reporting_country_origin",
        "reporting_ead",
        "reporting_leg_role",
        "reporting_method",
        "reporting_on_balance_sheet",
        "reporting_rw",
        "reporting_subclass",
        "reporting_pd_post_crm",
        "reporting_pd_post_crm_pre_floor",
        "reporting_lgd_post_crm",
        # The additive per-leg Art. 235/236 substitution relief (Phase 7 F8).
        "guarantee_rwa_benefit",
        # Headline measures every template rolls up (post-floor final RWA, EAD,
        # and the pre-floor RWA snapshot for the floor-impact view).
        "rwa_final",
        "ead_final",
        "rwa_pre_floor",
    }
)
"""The ~14-column reporting contract inside ``AGGREGATOR_EXIT_EDGE`` — what new
COREP / Pillar 3 template authors read. Pinned as a subset of the edge columns by
``tests/contracts/test_edge_contracts.py``."""


# ---------------------------------------------------------------------------
# Edge definitions — aggregator consumer-read summary / floor / factor frames
# ---------------------------------------------------------------------------
# Beyond ``results``, the aggregator emits five consumer-read frames — three
# summaries, the per-exposure floor-impact view, and the supporting-factor
# impact view — each a pure group-by / projection of the sealed per-leg
# reporting ledger. They feed the UI cards, the API results cache (parquet
# sink) and the transition / comparison analyses, so they get producer seals
# and SEALED_FRAME_FIELDS registration exactly like ``results``. Each contract
# declares precisely what the producer emits (verified against the aggregator
# summary functions) — conditional columns (present only when the output floor
# ran) are ``required=False, inject=False`` so a CRR / floor-exempt run's
# narrower frame conforms without a shape change.


SUMMARY_BY_CLASS_EDGE: EdgeContract = EdgeContract(
    name="summary_by_class",
    columns={
        "exposure_class": EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        "total_ead": EdgeColumn(dtype=pl.Float64),
        "exposure_count": EdgeColumn(dtype=pl.UInt32),
        "total_rwa": EdgeColumn(dtype=pl.Float64),
        # Emitted only when the output floor ran (is_floor_binding present on
        # the ledger); absent on CRR / floor-exempt runs.
        "floor_binding_count": EdgeColumn(
            dtype=pl.UInt32, required=False, inject=False, citation=_CITE_PS126_92
        ),
        "avg_risk_weight": EdgeColumn(dtype=pl.Float64),
    },
)
"""Per-exposure-class RWA summary — grouped on the sealed ``reporting_class``."""


SUMMARY_BY_APPROACH_EDGE: EdgeContract = EdgeContract(
    name="summary_by_approach",
    columns={
        "approach_applied": EdgeColumn(dtype=pl.String, citation=_CITE_CRR_143),
        "total_ead": EdgeColumn(dtype=pl.Float64),
        "exposure_count": EdgeColumn(dtype=pl.UInt32),
        "total_rwa": EdgeColumn(dtype=pl.Float64),
        # Emitted only when the output floor ran (floor_impact_rwa present).
        "total_floor_impact": EdgeColumn(
            dtype=pl.Float64, required=False, inject=False, citation=_CITE_PS126_92
        ),
        "total_expected_loss": EdgeColumn(dtype=pl.Float64, citation="CRR Art. 158"),
        "total_el_shortfall": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_159),
        "total_el_excess": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_159),
    },
)
"""Per-approach RWA summary — grouped on the sealed ``reporting_approach``."""


SUMMARY_BY_CLASS_METHOD_EDGE: EdgeContract = EdgeContract(
    name="summary_by_class_method",
    columns={
        "exposure_class": EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        "method": EdgeColumn(dtype=pl.String),
        "total_ead": EdgeColumn(dtype=pl.Float64),
        "exposure_count": EdgeColumn(dtype=pl.UInt32),
        "total_rwa": EdgeColumn(dtype=pl.Float64),
        "floor_binding_count": EdgeColumn(
            dtype=pl.UInt32, required=False, inject=False, citation=_CITE_PS126_92
        ),
        "avg_risk_weight": EdgeColumn(dtype=pl.Float64),
    },
)
"""Per-(class, methodology) RWA summary — grouped on the sealed
``reporting_class`` x ``reporting_method``; ties cell-for-cell to
``summary_by_class`` when summed over methods within a class."""


FLOOR_IMPACT_EDGE: EdgeContract = EdgeContract(
    name="floor_impact",
    columns={
        "exposure_reference": EdgeColumn(dtype=pl.String),
        "approach_applied": EdgeColumn(dtype=pl.String, citation=_CITE_CRR_143),
        "exposure_class": EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        "rwa_pre_floor": EdgeColumn(dtype=pl.Float64),
        "floor_rwa": EdgeColumn(dtype=pl.Float64, citation=_CITE_PS126_92),
        "is_floor_binding": EdgeColumn(dtype=pl.Boolean, citation=_CITE_PS126_92),
        "floor_impact_rwa": EdgeColumn(dtype=pl.Float64, citation=_CITE_PS126_92),
        "rwa_post_floor": EdgeColumn(dtype=pl.Float64),
        "output_floor_pct": EdgeColumn(dtype=pl.Float64, citation=_CITE_PS126_92),
    },
)
"""Per-exposure output-floor impact (floor-eligible rows). Built only when the
output floor ran, so ``AggregatedResultBundle.floor_impact`` is None otherwise;
mirrors ``engine/aggregator/_schemas.py::FLOOR_IMPACT_SCHEMA``."""


SUPPORTING_FACTOR_IMPACT_EDGE: EdgeContract = EdgeContract(
    name="supporting_factor_impact",
    columns={
        "exposure_reference": EdgeColumn(dtype=pl.String),
        "exposure_class": EdgeColumn(dtype=pl.String, citation="CRR Art. 112"),
        "is_sme": EdgeColumn(dtype=pl.Boolean, citation=_CITE_CRR_501),
        "is_infrastructure": EdgeColumn(dtype=pl.Boolean, citation="CRR Art. 501a"),
        "ead_final": EdgeColumn(dtype=pl.Float64),
        "supporting_factor": EdgeColumn(dtype=pl.Float64, citation=_CITE_CRR_501),
        "rwa_pre_factor": EdgeColumn(dtype=pl.Float64),
        "rwa_post_factor": EdgeColumn(dtype=pl.Float64),
        "supporting_factor_impact": EdgeColumn(dtype=pl.Float64),
        "supporting_factor_applied": EdgeColumn(dtype=pl.Boolean, citation=_CITE_CRR_501),
    },
)
"""Per-exposure SME / infrastructure supporting-factor relief (CRR only). Built
only when the ``supporting_factors`` Feature is on, so
``AggregatedResultBundle.supporting_factor_impact`` is None under Basel 3.1."""


AGGREGATOR_SUMMARY_EDGES: dict[str, EdgeContract] = {
    "summary_by_class": SUMMARY_BY_CLASS_EDGE,
    "summary_by_approach": SUMMARY_BY_APPROACH_EDGE,
    "summary_by_class_method": SUMMARY_BY_CLASS_METHOD_EDGE,
    "floor_impact": FLOOR_IMPACT_EDGE,
    "supporting_factor_impact": SUPPORTING_FACTOR_IMPACT_EDGE,
}
"""AggregatedResultBundle field name -> edge for the consumer-read summary /
floor / supporting-factor frames (all registered in
``contracts.bundles.SEALED_FRAME_FIELDS``)."""


CALC_BRANCH_EDGES: dict[str, EdgeContract] = {
    "sa_branch": SA_BRANCH_EDGE,
    "irb_branch": IRB_BRANCH_EDGE,
    "slotting_branch": SLOTTING_BRANCH_EDGE,
}
"""Branch label -> contract, consumed by the orchestrator's branch collect."""
