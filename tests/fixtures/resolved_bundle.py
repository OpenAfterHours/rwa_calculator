"""
Contract-derived ResolvedHierarchyBundle builder (migration Phase 3).

The sanctioned way tests construct hierarchy-stage outputs: the unified
exposures frame is sealed against the ``hierarchy_exit`` edge contract
(leniently — tests under-specify columns exactly like sparse production
inputs, and the seal injects the rest as typed nulls), so test bundles are
shape-identical to the frame the classifier receives from the pipeline.

``exposure_class`` is the one required column the stage-output seals do NOT
null-complete (P5.69). It is required and injected on classifier_exit,
crm_exit, aggregator_exit and the classed summary edges, and production writes
it on every row and never null (the classifier writes a lowercase
``ExposureClass`` value; the one known exception to the lowercase — the CRR
PD/LGD equity path, which leaves ``"CORPORATE"`` at the aggregator exit — is a
separate production defect, declared in ``KNOWN_PRODUCTION_CLASS_DEFECTS`` of
``tests/contracts/test_harness_exposure_class_domain.py``, and is still not
null) — so a lenient
seal turning an unsupplied class into a typed null would hand the next stage a
state the pipeline never produces. ``seal_classifier_exit``, ``seal_crm_exit``,
``seal_aggregator_exit`` and the summary-frame seal therefore refuse a
non-empty frame with no class or a null on any row
(``contract_columns.require_class_on_every_row``); a zero-row frame seals as
before. A new helper here that lenient-seals a classed edge must run the same
guard first — ``tests/contracts/test_harness_exposure_class_domain.py`` reads
every function in this module and fails one that does not.

Usage:
    from tests.fixtures.resolved_bundle import make_resolved_bundle

    bundle = make_resolved_bundle(
        exposures=pl.LazyFrame({...}),
        counterparty_lookup=...,   # defaults to the empty lookup
    )

References:
- docs/plans/target-architecture-migration.md (Phase 3)
- contracts/edges.py (HIERARCHY_EXIT_EDGE)
"""

from __future__ import annotations

from typing import Any

import polars as pl

from rwa_calc.contracts.bundles import (
    AggregatedResultBundle,
    ClassifiedExposuresBundle,
    CounterpartyLookup,
    CRMAdjustedBundle,
    ResolvedHierarchyBundle,
    create_empty_counterparty_lookup,
)
from rwa_calc.contracts.edges import (
    AGGREGATOR_EXIT_EDGE,
    AGGREGATOR_SUMMARY_EDGES,
    CLASSIFIER_EXIT_EDGE,
    CP_LOOKUP_EDGES,
    CRM_EXIT_EDGE,
    HIERARCHY_EXIT_EDGE,
    EdgeContract,
    seal_lenient,
)
from tests.fixtures.contract_columns import require_class_on_every_row
from tests.fixtures.raw_bundle import seal_raw_table


def seal_hierarchy_exit(frame: pl.LazyFrame | pl.DataFrame) -> pl.LazyFrame:
    """Seal a hand-rolled exposures frame against the hierarchy_exit edge.

    Lenient by design: missing declared columns become typed nulls (the
    classifier's input is always the full 80-column contract shape).
    """
    lf = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    sealed, _missing, _lossy = seal_lenient(lf, HIERARCHY_EXIT_EDGE)
    return sealed


def make_resolved_bundle(
    exposures: pl.LazyFrame | pl.DataFrame,
    **kwargs: Any,
) -> ResolvedHierarchyBundle:
    """Drop-in replacement for direct ``ResolvedHierarchyBundle(...)``.

    Same keyword surface; ``exposures`` is sealed against hierarchy_exit,
    ``counterparty_lookup`` defaults to the empty lookup, every other
    field passes through untouched.
    """
    kwargs.setdefault("counterparty_lookup", create_empty_counterparty_lookup())
    # Registered pass-through fields must carry their loader-edge brands.
    for raw_field in (
        "collateral_links",
        "ciu_holdings",
        "specialised_lending",
        "model_permissions",
    ):
        frame = kwargs.get(raw_field)
        if frame is not None:
            kwargs[raw_field] = seal_raw_table(frame, raw_field)
    return ResolvedHierarchyBundle(exposures=seal_hierarchy_exit(exposures), **kwargs)


def make_counterparty_lookup(
    counterparties: pl.LazyFrame | pl.DataFrame | None = None,
    parent_mappings: pl.LazyFrame | pl.DataFrame | None = None,
    ultimate_parent_mappings: pl.LazyFrame | pl.DataFrame | None = None,
    rating_inheritance: pl.LazyFrame | pl.DataFrame | None = None,
) -> CounterpartyLookup:
    """Drop-in replacement for direct ``CounterpartyLookup(...)``.

    Each frame is sealed (leniently) against its cp_lookup_* edge contract;
    unspecified frames default to sealed empties.
    """
    frames: dict[str, pl.LazyFrame] = {}
    supplied = {
        "counterparties": counterparties,
        "parent_mappings": parent_mappings,
        "ultimate_parent_mappings": ultimate_parent_mappings,
        "rating_inheritance": rating_inheritance,
    }
    for field_name, frame in supplied.items():
        edge = CP_LOOKUP_EDGES[field_name]
        if frame is None:
            frames[field_name] = edge.empty_frame()
        else:
            lf = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
            sealed, _missing, _lossy = seal_lenient(lf, edge)
            frames[field_name] = sealed
    return CounterpartyLookup(**frames)


def seal_classifier_exit(frame: pl.LazyFrame | pl.DataFrame) -> pl.LazyFrame:
    """Seal a hand-rolled classified frame against the classifier_exit edge.

    Lenient by design: missing declared columns become typed nulls (the
    CRM stage's input is always the full contract shape) — except
    ``exposure_class``, which the classifier writes on every row.

    Raises:
        ValueError: a non-empty frame has no ``exposure_class`` or a null one.
    """
    lf = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    require_class_on_every_row(lf, CLASSIFIER_EXIT_EDGE.name)
    sealed, _missing, _lossy = seal_lenient(lf, CLASSIFIER_EXIT_EDGE)
    return sealed


def make_classified_bundle(
    all_exposures: pl.LazyFrame | pl.DataFrame,
    **kwargs: Any,
) -> ClassifiedExposuresBundle:
    """Drop-in replacement for direct ``ClassifiedExposuresBundle(...)``.

    Same keyword surface; ``all_exposures`` is sealed against
    classifier_exit, registered pass-through fields are sealed against
    their loader edges, everything else passes through untouched.
    """
    from tests.fixtures.raw_bundle import seal_raw_table

    for raw_field in ("collateral_links", "ciu_holdings", "model_permissions"):
        frame = kwargs.get(raw_field)
        if frame is not None:
            kwargs[raw_field] = seal_raw_table(frame, raw_field)
    return ClassifiedExposuresBundle(all_exposures=seal_classifier_exit(all_exposures), **kwargs)


def seal_crm_exit(frame: pl.LazyFrame | pl.DataFrame) -> pl.LazyFrame:
    """Seal a hand-rolled CRM-adjusted frame against the crm_exit edge.

    Lenient by design: missing declared columns become typed nulls (the
    calculators' branch split input is always the full contract shape) —
    except ``exposure_class``, which every classified row carries.

    Raises:
        ValueError: a non-empty frame has no ``exposure_class`` or a null one.
    """
    lf = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    require_class_on_every_row(lf, CRM_EXIT_EDGE.name)
    sealed, _missing, _lossy = seal_lenient(lf, CRM_EXIT_EDGE)
    return sealed


def make_crm_bundle(
    exposures: pl.LazyFrame | pl.DataFrame,
    **kwargs: Any,
) -> CRMAdjustedBundle:
    """Drop-in replacement for direct ``CRMAdjustedBundle(...)``.

    Same keyword surface; ``exposures`` is sealed against crm_exit,
    registered pass-through fields sealed against their loader edges,
    everything else passes through untouched.
    """
    from tests.fixtures.raw_bundle import seal_raw_table

    frame = kwargs.get("ciu_holdings")
    if frame is not None:
        kwargs["ciu_holdings"] = seal_raw_table(frame, "ciu_holdings")
    return CRMAdjustedBundle(exposures=seal_crm_exit(exposures), **kwargs)


def seal_aggregator_exit(frame: pl.LazyFrame | pl.DataFrame) -> pl.LazyFrame:
    """Seal a hand-rolled combined results frame against the aggregator_exit edge.

    Lenient by design: missing declared columns become typed nulls and
    CONDITIONAL (inject=False) columns are preserved only when supplied —
    test bundles are shape-identical to the frame the reporting layer
    receives from ``OutputAggregator.aggregate``. ``exposure_class`` is not
    null-completed: the aggregator exit carries it on every row.

    Raises:
        ValueError: a non-empty frame has no ``exposure_class`` or a null one.
    """
    lf = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    require_class_on_every_row(lf, AGGREGATOR_EXIT_EDGE.name)
    sealed, _missing, _lossy = seal_lenient(lf, AGGREGATOR_EXIT_EDGE)
    return sealed


def make_aggregated_bundle(
    results: pl.LazyFrame | pl.DataFrame,
    **kwargs: Any,
) -> AggregatedResultBundle:
    """Drop-in replacement for direct ``AggregatedResultBundle(...)``.

    Same keyword surface; ``results`` is sealed against aggregator_exit and the
    five consumer-read summary / floor / supporting-factor frames
    (``AGGREGATOR_SUMMARY_EDGES``) are lenient-sealed against their own edges
    when supplied — matching the producer seals now registered in
    ``SEALED_FRAME_FIELDS`` so a hand-rolled summary frame is shape-identical to
    the one the aggregator emits. Every other field passes through untouched.
    """
    for field, edge in AGGREGATOR_SUMMARY_EDGES.items():
        if kwargs.get(field) is not None:
            kwargs[field] = _seal_summary_frame(kwargs[field], edge)
    return AggregatedResultBundle(results=seal_aggregator_exit(results), **kwargs)


def _seal_summary_frame(frame: pl.LazyFrame | pl.DataFrame, edge: EdgeContract) -> pl.LazyFrame:
    """Seal one aggregator summary / floor frame against ``edge``.

    Uses the lenient seal but asserts NOTHING was null-completed OR silently
    nulled: an under-populated hand-rolled test frame (missing a required
    column) and one supplied in a dtype the cast can destroy (a String amount)
    must both fail loudly here rather than be silently filled with / reduced to
    typed nulls — the repo's known masking trap. Populate the real producer
    columns, with the producer's dtypes, instead of weakening these asserts.
    On a classed edge a supplied NULL ``exposure_class`` is refused too: the
    aggregator's summaries take their class from non-null carriers.

    Raises:
        ValueError: a classed edge's non-empty frame has a null ``exposure_class``.
    """
    lf = frame.lazy() if isinstance(frame, pl.DataFrame) else frame
    if "exposure_class" in edge.columns:
        require_class_on_every_row(lf, edge.name)
    sealed, missing, lossy = seal_lenient(lf, edge)
    assert not missing, (
        f"{edge.name}: hand-rolled summary frame is missing required column(s) "
        f"{missing} — populate them (the aggregator producer always emits them); "
        "do not rely on the lenient seal null-completing them"
    )
    assert not lossy, (
        f"{edge.name}: hand-rolled summary frame supplies "
        f"{[(f.column, str(f.supplied), str(f.declared)) for f in lossy]} — the "
        "lenient seal casts non-strictly, so any value it cannot convert becomes "
        "null and the assertion downstream reads a null it did not intend"
    )
    return sealed
