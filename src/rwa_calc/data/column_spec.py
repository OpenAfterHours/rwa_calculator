"""
Column specification for schema-driven DataFrame defaults.

Pipeline position:
    Shared data-layer primitive — used by data/schemas.py declarations and
    by engine stages (loader, calculators) that need to ensure columns exist
    before calculation.

Key responsibilities:
- Declare per-column metadata (dtype, default, required, input DOMAIN) in one place
- Fill missing optional columns on a LazyFrame with declared defaults
- Project a ColumnSpec schema down to a plain dtype dict for
  Polars constructors that require {name: dtype}
- Cast a supplied column to its declared dtype (``cast_to_declared``),
  including the text -> Date conversion Polars 2.0 took out of ``cast``
- Express a column's admissible input domain — a numeric interval or an
  enumerated string set — as data a generic validator can read

References:
- CLAUDE.md — data/engine separation; data/schemas is the only module
  permitted to declare input-domain / pipeline-default values.
- docs/plans/test-space-correctness-proposal.md (Phase 1)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from polars._typing import PolarsDataType


@dataclass(frozen=True, slots=True, kw_only=True)
class UnstatedInput:
    """An empty value the run replaces with a reading of its own (``DQ027``).

    A null is never a domain violation, and most nulls mean "does not apply". This
    declares the ones that do not: the column holds a fact the row must have, and
    the run goes on without it.

    Attributes:
        column: The column left empty.
        treatment: What the run does instead, as the clause that ends "the value is
            not stated, so ...".
        understates: True where the reading can drop an exposure or a charge from
            the result altogether, which is reported as an ERROR; a WARNING otherwise.
        unless: Columns that state the same fact another way. A row that fills any
            of them is not reported.
        only_where: ``(column, values)`` restricting the rows the fact applies to.
        only_with_table: An input table without which the fact is never read.
        unless_exposures_state: Columns of the lending tables that state the fact for
            the exposure itself. A counterparty whose every lending row fills one of
            them is not reported.
        unless_in_table: An input table of counterparties the fact is never read for.
    """

    column: str
    treatment: str
    understates: bool = False
    unless: tuple[str, ...] = ()
    only_where: tuple[str, frozenset[str]] | None = None
    only_with_table: str | None = None
    unless_exposures_state: tuple[str, ...] = ()
    unless_in_table: str | None = None


# =============================================================================
# INPUT DOMAINS
# =============================================================================
#
# Why the domain is declared here rather than checked in a validator
# ------------------------------------------------------------------
# Before Phase 1 the input domain of every numeric column lived in people's
# heads, and the four range validators in ``contracts/validation.py`` encoded
# four of them by hand. A column got validation by someone remembering to add
# a branch. These two types move the domain onto the column declaration, so a
# new column gets validation by being DECLARED — one generic validator reads
# every declaration (``contracts/validation.py::_validate_declared_domains``),
# and ``scripts/check_input_domains.py`` ratchets the declared population so a
# domain cannot quietly go away.
#
# ``reason`` is mandatory on both, and it is not decoration. A bound with no
# stated basis is how a WRONG bound survives review — and a wrong bound is
# worse than no bound, because it emits false errors on valid customer data
# and teaches people to ignore the error channel.


@dataclass(frozen=True, slots=True, kw_only=True)
class NumericDomain:
    """The interval a numeric column's non-null values must lie in.

    Bounds are independently open or closed because the distinction is
    load-bearing, not cosmetic: ``pd`` must be CLOSED at zero (CRR Art. 160(1)
    has no central-government limb, so the CRR rulepack carries a sovereign PD
    floor of 0 and a half-open ``(0, 1]`` would reject every sovereign IRB
    exposure priced at zero), while ``effective_maturity`` must be OPEN at zero
    (a zero-year maturity is not a maturity) and ``rate`` must be open at zero
    (a zero FX rate silently zeroes every converted amount).

    Either bound may be ``None``, meaning unbounded on that side. That is the
    honest declaration for LTV — CRR Art. 125/126 and PS1/26 Art. 124C band it
    upward without capping it, and negative equity puts real exposures above
    100% — so only the lower bound is stated.

    Nulls are NEVER a domain violation. A missing PD is a different finding
    (and a different error code) from an out-of-range one, and conflating them
    would make the error channel useless for both.

    Attributes:
        reason: Regulatory citation or stated reason for these bounds.
            Mandatory — see the module note above.
        lower: Inclusive/exclusive lower bound, or None for unbounded below.
        upper: Inclusive/exclusive upper bound, or None for unbounded above.
        lower_closed: True when ``lower`` itself is admissible.
        upper_closed: True when ``upper`` itself is admissible.
    """

    reason: str
    lower: float | None = None
    upper: float | None = None
    lower_closed: bool = True
    upper_closed: bool = True

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("NumericDomain.reason is mandatory — state the citation or the basis")
        if self.lower is None and self.upper is None:
            raise ValueError("NumericDomain must bound at least one side")
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise ValueError(f"NumericDomain lower {self.lower} exceeds upper {self.upper}")

    def describe(self) -> str:
        """Interval notation for the error message, e.g. ``(0, 5.0]`` or ``>= 0``."""
        if self.lower is None:
            return f"<= {_trim(self.upper)}" if self.upper_closed else f"< {_trim(self.upper)}"
        if self.upper is None:
            return f">= {_trim(self.lower)}" if self.lower_closed else f"> {_trim(self.lower)}"
        open_bracket = "[" if self.lower_closed else "("
        close_bracket = "]" if self.upper_closed else ")"
        return f"{open_bracket}{_trim(self.lower)}, {_trim(self.upper)}{close_bracket}"

    def violation_expr(self, column: str) -> pl.Expr:
        """Boolean expression: True exactly where ``column`` is non-null and out of domain."""
        col = pl.col(column)
        out_of_domain = pl.lit(value=False)
        if self.lower is not None:
            out_of_domain = out_of_domain | (
                col < self.lower if self.lower_closed else col <= self.lower
            )
        if self.upper is not None:
            out_of_domain = out_of_domain | (
                col > self.upper if self.upper_closed else col >= self.upper
            )
        return col.is_not_null() & out_of_domain


@dataclass(frozen=True, slots=True, kw_only=True)
class EnumDomain:
    """The set of strings a categorical column's non-null values must come from.

    Subsumes the old free-standing ``COLUMN_VALUE_CONSTRAINTS`` registry, which
    is now DERIVED from these declarations (``data/schemas.py``) rather than
    maintained beside them. A registry that sits next to the schema it
    describes is a registry that drifts from it.

    Comparison is case-insensitive by default, matching the behaviour
    ``validate_column_values`` has always had.

    Attributes:
        reason: Regulatory citation or stated reason. Mandatory.
        values: The admissible strings.
        case_insensitive: When True (the default), values are compared
            lower-cased on both sides.
    """

    reason: str
    values: frozenset[str]
    case_insensitive: bool = True

    def __init__(
        self,
        *,
        reason: str,
        values: Collection[str],
        case_insensitive: bool = True,
    ) -> None:
        if not reason.strip():
            raise ValueError("EnumDomain.reason is mandatory — state the citation or the basis")
        if not values:
            raise ValueError("EnumDomain.values must not be empty")
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "values", frozenset(values))
        object.__setattr__(self, "case_insensitive", case_insensitive)

    def describe(self) -> str:
        """Comma-joined sorted value list for the error message."""
        return ", ".join(sorted(self.values))

    def violation_expr(self, column: str) -> pl.Expr:
        """Boolean expression: True exactly where ``column`` is non-null and not permitted."""
        col = pl.col(column)
        if self.case_insensitive:
            return col.is_not_null() & ~col.str.to_lowercase().is_in(
                {v.lower() for v in self.values}
            )
        return col.is_not_null() & ~col.is_in(self.values)


#: A column's declared input domain. Deliberately a closed union rather than a
#: protocol: a third shape (a regex, a cross-column predicate) should be a
#: reviewed addition here, not something a caller can invent in passing.
type ColumnDomain = NumericDomain | EnumDomain


@dataclass(frozen=True, slots=True, kw_only=True)
class ForeignKey:
    """A referential link from one input column to another table's natural key.

    The cross-table sibling of :class:`NumericDomain` / :class:`EnumDomain`.
    Those two bound the values a column may hold on its own; this one states
    that a value must RESOLVE — that the row it names exists. Read generically
    by ``contracts/validation.py::validate_referential_integrity``, which emits
    ``DQ005`` for a reference that resolves to nothing and ``DQ001`` for one
    that was never supplied.

    ``reason`` is mandatory for the same reason it is mandatory on the two
    domain types, and it carries a specific burden here: it must say what the
    engine SUBSTITUTES when the link breaks. Every counterparty-attribute join
    in the hierarchy stage is ``how="left"`` and correctly so — dropping the
    exposure would lose its capital outright — so a broken link does not
    degrade to null-and-obvious, it degrades to a fallback classification that
    produces a plausible number. A declaration that does not say which number
    cannot be reviewed.

    Attributes:
        column: The referencing column on the declaring table.
        parent_table: ``TABLE_SCHEMAS`` key of the referenced table.
        parent_column: The referenced column — the parent's natural key.
        reason: Citation plus the substituted treatment. Mandatory.
    """

    column: str
    parent_table: str
    parent_column: str
    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError(
                "ForeignKey.reason is mandatory — state the citation and what the "
                "engine substitutes when the link breaks"
            )


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceTarget:
    """One parent column a polymorphic reference can resolve against.

    Attributes:
        table: ``TABLE_SCHEMAS`` key of the parent table.
        column: The parent's natural key.
        exposure_type: The type the hierarchy stage re-keys a COLLIDING row of
            this table to (``engine/hierarchy/namespace.py``: ``X1`` ->
            ``X1#loan``), or None for a table it never re-keys. Off a collision
            the target answers every type of its level. At a reference two
            exposure namespaces share (DQ019) the stage re-keys this table's row
            and every pointer whose declared type, stripped and lower-cased, is
            ``loan`` or ``contingent`` (to ``<reference>#<that type>``), so the
            row answers only a pointer re-keyed by ``exposure_type``. None is
            NOT a wildcard there: such a target's rows (a facility's undrawn
            row, a netting set) keep the bare reference, which a re-keyed
            pointer never reaches — only one the re-key leaves alone (an
            ``exposure``-typed, untyped or otherwise-typed pointer) does.
        prefix: Prepended to each parent key — the namespace an engine-minted
            exposure row is keyed in (``ccr__<netting_set_id>``).
        suffix: Appended to each parent key (``<facility_reference>_UNDRAWN``).
        requires_headroom: True for a facility's undrawn rows, which the
            hierarchy stage mints only for some facilities and only while there
            is headroom for them
            (``engine/hierarchy/facility_undrawn.py::calculate_facility_undrawn``):
            ``<facility>_UNDRAWN`` for a root or standalone facility whose limit
            exceeds what its loans and contingents use; instead, one
            ``<facility>_UNDRAWN@<member>`` per member of a Facility Share (more
            than one counterparty draws on it); and ``<root>_UNDRAWN_<sub>`` /
            ``<root>_UNDRAWN_RESIDUAL`` for a Multiple Option Facility, by the
            waterfall that spreads its headroom over its sub-lines. A
            sub-facility mints none. Such a target holds only the rows the input
            shows will be minted (``contracts/validation.py::_facility_undrawn_rows``),
            and holds as UNCONFIRMED the ones it cannot settle: a drawing in
            another currency, netted at the run's FX rates; a drawing also
            mapped under another root, or on a mapping pair that carries more
            than one ``child_type`` among the rows the hierarchy stage keeps
            after its forest repair; a waterfall whose outcome turns on the
            sub-lines' conversion-factor order. A pointer at an unconfirmed row
            is a warning, not an orphan.
    """

    table: str
    column: str
    exposure_type: str | None = None
    prefix: str = ""
    suffix: str = ""
    requires_headroom: bool = False

    @property
    def minted(self) -> bool:
        """True when the target names rows the engine mints, not input rows."""
        return bool(self.prefix or self.suffix)

    @property
    def pattern(self) -> str:
        """How the target's references read in an error: ``'ccr__<netting_set_id>'``."""
        if self.requires_headroom:
            return f"'<{self.column}>{self.suffix}[_<sub>|_RESIDUAL|@<member>]'"
        if self.minted:
            return f"'{self.prefix}<{self.column}>{self.suffix}'"
        return f"'{self.table}.{self.column}'"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReferenceLevel:
    """The discriminator values that resolve against the same parent columns.

    Attributes:
        values: Lower-cased discriminator values naming this level.
        targets: The parent columns whose union is the level's valid universe —
            more than one where the engine's join is blind to which table the
            reference came from (a direct pointer joins the unified
            ``exposure_reference``, loan or contingent alike).
    """

    values: frozenset[str]
    targets: tuple[ReferenceTarget, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RowTest:
    """One column test on a child row: populated, or holding one of ``values``.

    Attributes:
        column: The child column tested. A table that does not carry it fails
            the test — the engine step it guards skips such a table too.
        values: Lower-cased values the column must hold (compared lower-cased,
            as the engine compares them), or None for "is not null".
    """

    column: str
    values: frozenset[str] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class OwnPairReader:
    """An engine step that reads a superseded row's own pair, not the side table.

    The side table supersedes the row's pointer only for the step that expands
    it. A step that runs before the expansion, or takes the row out of the frame
    the expansion sees, still reads the row's own pair — so for the rows it
    reads, the pair is checked and the finding names the step.

    Attributes:
        when: Tests that must ALL hold for the step to read the row.
        reason: Which step reads the pair and what the engine substitutes when
            the pair names nothing — the reason a finding on such a row carries.
    """

    when: tuple[RowTest, ...]
    reason: str

    def __post_init__(self) -> None:
        if not self.when or not self.reason.strip():
            raise ValueError("OwnPairReader needs at least one RowTest and a reason")


@dataclass(frozen=True, slots=True, kw_only=True)
class SupersedingTable:
    """A side table that, when the engine uses it, resolves some child rows in their place.

    ``collateral_links`` is the one there is: an item listed there is expanded
    onto the beneficiaries its link rows name, and the CRM ALLOCATION does not
    read the item's own ``beneficiary_type`` / ``beneficiary_reference``
    (``engine/crm/link_allocation.py::allocate_links`` drops it from the
    pass-through). The side table's links are checked by its own gate (CRM010),
    so for such a row the child's pointer is not checked — reporting it would
    say the item gives no relief when its links give it.

    That holds for the allocation only. Steps that run before the links are
    expanded, or take the row out of the frame they are expanded on, read the
    own pair regardless (``still_read_by``); a row any of them reads stays
    checked, with that step's reason.

    Attributes:
        table: ``TABLE_SCHEMAS`` key of the side table.
        key: The column the side table and the child share — the child's
            natural key, which the side table's rows name.
        required: Columns the side table must carry for the engine to use it.
        switch: The boolean ``CalculationConfig`` field that turns the side
            table on, or None when it is always on. Whether a row the side
            table names is checked, and with which reason, then turns on the
            configuration, so the configless loader call checks no such row
            and leaves it to the configured pipeline call
            (``contracts/validation.py::_CONFIG_BOUND``).
        still_read_by: The engine steps that read a listed row's own pair
            anyway; empty when the expansion is the pair's only reader.
    """

    table: str
    key: str
    required: frozenset[str]
    switch: str | None = None
    still_read_by: tuple[OwnPairReader, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class PolymorphicForeignKey:
    """A referential link whose parent table is chosen by a second column.

    The ``beneficiary_type`` / ``beneficiary_reference`` sibling of
    :class:`ForeignKey`: ``discriminator`` says which level ``column`` names,
    and each :class:`ReferenceLevel` says which parent columns that level
    resolves against. Read generically by
    ``contracts/validation.py::validate_referential_integrity``. One
    declaration per TABLE, not one per vocabulary, because the tables that
    share a vocabulary do not share a resolution — the engine consumer of each
    decides what a null or unrecognised type means, and the declaration states
    what that consumer does, not what the vocabulary allows.

    Findings, row-named under the ``sample_cap`` contract. Each is an ERROR
    except where noted:

    - ``DQ005`` on ``column`` — the reference names no row of its level.
    - ``DQ005`` on ``column``, WARNING — the reference names a facility's undrawn
      row whose existence the input cannot settle
      (``ReferenceTarget.requires_headroom``).
    - ``DQ005`` on ``discriminator`` — the type names no level THIS table
      resolves and ``fallback`` is None, so the engine drops the row.
    - ``DQ001`` on ``column`` — no reference was supplied.
    - ``DQ001`` on ``discriminator`` — no type was supplied and ``fallback`` is
      None, so the row names no level at all.

    A row a side table supersedes is reported only because a step reads its
    own pair anyway. Its finding is a WARNING when every such step is
    non-decisive (``OwnPairReader.decisive``).

    Attributes:
        column: The referencing column (``beneficiary_reference``).
        discriminator: The column naming the level (``beneficiary_type``),
            read lower-cased exactly as the engine reads it.
        levels: Every level this table's engine consumer resolves.
        fallback: The discriminator value a null or unrecognised type is read
            as, or None where the engine drops such a row.
        reason: What the engine substitutes when the link breaks. Mandatory.
        superseded_by: A side table that resolves the rows it names in place
            of their own pointer, which are then not checked unless a step in
            its ``still_read_by`` reads them; None when every row's own pointer
            is what the engine reads.
    """

    column: str
    discriminator: str
    levels: tuple[ReferenceLevel, ...]
    fallback: str | None
    reason: str
    superseded_by: SupersedingTable | None = None

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError(
                "PolymorphicForeignKey.reason is mandatory — state what the engine "
                "substitutes when the link breaks"
            )
        if self.fallback is not None and self.level_of(self.fallback) is None:
            raise ValueError(
                f"PolymorphicForeignKey.fallback {self.fallback!r} names no declared level"
            )

    @property
    def values(self) -> frozenset[str]:
        """Every discriminator value this table resolves."""
        return frozenset().union(*(level.values for level in self.levels))

    def level_of(self, value: str) -> ReferenceLevel | None:
        """The level ``value`` (lower-cased) names, or None."""
        return next((level for level in self.levels if value in level.values), None)

    def describe_targets(self, value: str) -> str:
        """Every reference pattern ``value`` resolves against, for an error message.

        Input columns read ``'loans.loan_reference'``; engine-minted ones read
        as their shape, ``'ccr__<netting_set_id>'``. Listing the minted shapes
        is what tells an operator that a pointer at one the level does NOT hold
        (a settlement-risk ``ft__`` row, say) is not merely mistyped.
        """
        level = self.level_of(value)
        if level is None:
            return "no table"
        return ", ".join(dict.fromkeys(target.pattern for target in level.targets))

    @property
    def input_tables(self) -> tuple[str, ...]:
        """Every input table a level resolves against, minted namespaces excluded."""
        return tuple(
            dict.fromkeys(
                target.table
                for level in self.levels
                for target in level.targets
                if not target.minted
            )
        )


#: A declared referential link: single-parent or discriminated.
type Reference = ForeignKey | PolymorphicForeignKey


def _trim(value: float | None) -> str:
    """Render a bound without a trailing ``.0`` on whole numbers."""
    if value is None:  # pragma: no cover — callers guard on None first
        return "None"
    return str(int(value)) if float(value).is_integer() else str(value)


@dataclass(frozen=True, slots=True)
class ColumnSpec:
    """Declarative metadata for a single DataFrame column.

    Attributes:
        dtype: Polars dtype the column is cast to on load.
        default: Fill value applied by ``ensure_columns`` when the column is
            absent. Ignored when ``required`` is True.
        required: When True, a missing column is a data-quality error; the
            loader must fail (or emit a CalculationError). When False, a
            missing column is filled via ``ensure_columns`` using ``default``.
        domain: Optional admissible input domain — a ``NumericDomain``
            interval or an ``EnumDomain`` value set. Read by
            ``contracts/validation.py`` to emit a row-named
            ``CalculationError`` per offending value, and ratcheted by
            ``scripts/check_input_domains.py``. ``None`` means the column's
            domain is genuinely unbounded (or not yet established) — which is
            a reviewable statement, because the ratchet counts it.
    """

    dtype: PolarsDataType
    default: object = None
    required: bool = True
    domain: ColumnDomain | None = None


def ensure_columns(
    lf: pl.LazyFrame,
    schema: Mapping[str, ColumnSpec],
    *,
    present: Collection[str] | None = None,
) -> pl.LazyFrame:
    """Add optional columns from ``schema`` that are missing on ``lf``.

    Required columns are never added — the loader is responsible for raising
    a data-quality error when a required input column is missing. Columns
    already present on ``lf`` are left untouched (including their existing
    dtype — this function does not re-cast).

    ``present`` lets a caller that ALREADY knows ``lf``'s column names supply
    them instead of forcing another plan walk. ``LazyFrame.collect_schema()``
    is O(plan NODES), not O(rows), so on a deep mid-stage plan it is a fixed
    per-run tax that a big book never outgrows. Threading it through the CRM
    and IRB sites took one 10k-scale pipeline run from 206 to 193 resolutions
    under Basel 3.1, and 207 to 195 under CRR (regime changes the count; the
    permission mode does not, and neither does row count). Omitting ``present``
    keeps the original behaviour exactly.

    The two ways a caller can get ``present`` wrong
    ----------------------------------------------
    They are NOT symmetric, and only one of them is silent:

    - **Omitting a ``schema`` name the frame really has — SILENT and
      destructive.** ``with_columns`` on an alias that already exists REPLACES
      that column rather than duplicating it or raising, so the omission
      overwrites a live column with the typed default: a typed NULL wherever
      ``default`` is unset. Measured downstream effect of one such omission at
      the ``ofcp_routing`` call site — the nulled
      ``has_sufficient_collateral_data`` meets ``airb_lgd_preserved_expr``'s
      ``.fill_null(True)`` and flips EVERY A-IRB leg onto the LGD-Modelling
      route (``b31 rich`` 15/15 legs, ``b31 irb-classes`` 22/22, against a
      clean all-False).
    - **Naming a column the frame lacks — LOUD.** The injection is skipped and
      the absent column surfaces later as ``ColumnNotFound``.

    Because only the omission direction is silent, the moment there is anything
    to INJECT the frame is asked for its real names and ``missing`` is
    recomputed. Under-specification is detectable only by comparing against the
    frame, so no cheaper complete guard exists; the fast path — a supplied set
    that leaves nothing to inject, which is the whole point of passing one —
    stays walk-free. Measured cost of the guard across the whole pipeline: ONE
    extra resolution per run, on the shallowest of the threaded frames.

    Safe by construction vs safe by assertion
    -----------------------------------------
    This repo already had a "pass the resolved names" idiom —
    ``_apply_qrre_defaults(exposures, qrre_schema)``,
    ``airb_lgd_preserved_expr(config, schema_names)``,
    ``explode_facility_membership(exposures, exp_schema.names())``. Every one of
    those passes a set resolved AT THE POINT it is consumed, so it is safe by
    CONSTRUCTION. The ``present`` callers added for the schema-resolution work
    are different: they pass a set resolved EARLIER IN THE CHAIN, and are safe
    only because no site tests a name written in between. Measured on a 10k run,
    every one of those threaded sets except ``life_insurance`` (the first
    consumer in its block) and the IRB ``prepare_columns`` union IS stale — just
    never on a tested name. Adding a test for a further name at such a site
    means resolving the schema again there, not widening the threaded set.
    """
    existing = set(lf.collect_schema().names()) if present is None else set(present)
    missing = _missing_optional(schema, existing)
    if missing and present is not None:
        missing = _missing_optional(schema, set(lf.collect_schema().names()))
    if not missing:
        return lf
    return lf.with_columns(
        [pl.lit(schema[name].default).cast(schema[name].dtype).alias(name) for name in missing]
    )


def dtypes_of(schema: Mapping[str, ColumnSpec]) -> dict[str, PolarsDataType]:
    """Project a ColumnSpec schema down to ``{column_name: dtype}``.

    Polars constructors (``pl.DataFrame(..., schema=...)``, ``pl.LazyFrame``)
    accept a plain dtype dict; this helper is the bridge for those call sites.
    """
    return {name: spec.dtype for name, spec in schema.items()}


#: The date text :func:`cast_to_declared` reads, as a ``chrono`` format.
#:
#: This is what ``pl.col(c).cast(pl.Date)`` accepted from a String column until
#: Polars 2.0 removed that cast: an ISO ``YYYY-MM-DD`` date, with unpadded
#: fields (``2026-1-5``) and with whitespace tolerated at either end and before
#: each separator. A space in a ``chrono`` format matches any run of whitespace,
#: including none — which is why the format carries spaces the canonical text
#: does not. Measured against Polars 1.42.1's cast on the 64 well- and
#: ill-formed strings of ``tests/unit/test_cast_to_declared.py``: identical on
#: every one, where the tidier ``"%Y-%m-%d"`` rejects the trailing-whitespace
#: forms the old cast took (a date read out of a fixed-width or
#: newline-terminated field).
DATE_TEXT_FORMAT = "%Y -%m -%d "


def cast_to_declared(
    column: str,
    supplied: PolarsDataType,
    declared: PolarsDataType,
    *,
    strict: bool = False,
) -> pl.Expr:
    """Cast one supplied column to its declared dtype.

    The single place a feed's own dtype is converted to the declared one — the
    loader seal, the standalone-table loader and the reporting control readers
    all come through here, so they agree on what a readable value is.

    Everything except date text is a plain ``cast``. Polars 2.0 removed the
    String -> Date / Datetime / Time casts in favour of the ``str.to_*``
    parsers, and a date column that arrives as text is not a corner case: it
    is every CSV whose dates the reader did not infer (an all-empty column is
    read as String), and every parquet written by a tool that stores dates as
    strings. Left as a ``cast``, such a column no longer degrades to nulls — it
    fails the whole load. ``DATE_TEXT_FORMAT`` reproduces the removed cast.

    ``strict=False`` (the loader's lenient boundary) nulls a value that cannot
    be converted; ``strict=True`` raises ``pl.exceptions.InvalidOperationError``,
    as the cast did.

    ``Date`` is the only temporal dtype an input contract declares. A String
    column into a declared Datetime or Time falls through to ``cast`` and
    Polars refuses it by name — add the parser here before declaring one.
    """
    if supplied == pl.String and declared == pl.Date:
        return pl.col(column).str.to_date(DATE_TEXT_FORMAT, strict=strict)
    return pl.col(column).cast(declared, strict=strict)


def apply_boolean_column_defaults(
    lf: pl.LazyFrame, schema: Mapping[str, ColumnSpec]
) -> pl.LazyFrame:
    """Fill nulls in present Boolean columns with their schema defaults.

    Pipeline position:
        Called by ``loader.enforce_schema`` strictly *after* the cast pass:
        ``ensure_columns -> cast -> apply_boolean_column_defaults``. The
        order matters — running before cast against an inferred ``pl.Null``
        column would fail to type-coerce the literal cleanly.

    Why Boolean-only:
        A naive helper that filled nulls on every ``ColumnSpec(default=...)``
        column would also fill ``Float64`` defaults of ``0.0`` (e.g.
        ``LOAN_SCHEMA.drawn_amount``, ``PROVISION_SCHEMA.amount``). That is
        anti-conservative for EAD and provisions: a null in a parquet today
        propagates and surfaces in arithmetic as a null-bearing EAD (caught
        by validation); a silent ``0.0`` does not. Float and String defaults
        are intentionally **not** filled by this helper — broadening it
        requires Risk sign-off.

        The Boolean-only boundary is enforced by
        ``tests/contracts/test_boolean_defaults_only.py`` which asserts that
        non-Boolean defaults are NOT filled by this helper. Any future
        contributor who needs to broaden it must update both this helper
        and the contract test, surfacing the change for explicit review.

    Args:
        lf: LazyFrame to fill nulls on.
        schema: ColumnSpec schema. Only Boolean columns with a non-None
            default are filled; non-Boolean entries are silently skipped
            (the contract test pins this behaviour). Columns absent from
            ``lf`` are not added (use ``ensure_columns`` for that).

    Returns:
        LazyFrame with nulls filled in present Boolean columns.
    """
    existing = set(lf.collect_schema().names())

    fill_exprs = [
        pl.col(name).fill_null(pl.lit(spec.default).cast(pl.Boolean)).alias(name)
        for name, spec in schema.items()
        if spec.default is not None and spec.dtype == pl.Boolean and name in existing
    ]

    if not fill_exprs:
        return lf
    return lf.with_columns(fill_exprs)


def _missing_optional(schema: Mapping[str, ColumnSpec], existing: Collection[str]) -> list[str]:
    """Optional columns of ``schema`` absent from ``existing``, in declaration order.

    Order is load-bearing: it becomes the injection order and hence the frame's
    trailing column order, so this must stay a list built from ``schema`` (never
    a set difference, whose iteration order varies with the process hash seed).
    """
    return [name for name, spec in schema.items() if not spec.required and name not in existing]
