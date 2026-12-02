"""
Reporting-scope membership: the entities and booking books a submission covers.

Pipeline position:
    Shared by the scope stage (``engine/scope/resolver.py::resolve_scope``),
    which filters the bundle to the membership, and the input gate
    (``contracts/validation.py``), which nets a facility's headroom over the
    drawings that filter keeps. It lives here, below both, because ``contracts/``
    may not import ``engine/`` (``arch_check`` check 12) and the two must agree
    on the membership exactly.

Key responsibilities:
- Resolve the reporting-entity registry into its entity set and children map,
  or name the first fault that stops it being a single-rooted tree
  (:func:`analyse_registry`).
- The membership set of a submission: the requested entity's subtree for a
  consolidated / sub-consolidated basis, the entity alone for an individual one
  (:func:`membership`).
- The ``book_code`` -> entity map, with the books and entities it cannot use
  (:func:`analyse_mapping`).

Pure Python over the two tiny registry frames (one row per legal entity / per
booking book): no exposure frame is read here.

References:
- CRR Part One Title II (Art. 6, 11-18): individual / sub-consolidated /
  consolidated levels of application.
- docs/plans/multi-entity-reporting.md: scope resolver specification.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rwa_calc.domain.enums import ReportingBasis

if TYPE_CHECKING:
    import polars as pl


def analyse_registry(
    registry_df: pl.DataFrame,
) -> tuple[frozenset[str], dict[str, list[str]], str | None]:
    """Resolve the registry into (entity set, children map, invalid reason).

    The reason is None for a valid single-rooted tree, else a short human string
    naming the first structural fault (duplicate key, unknown parent, multiple
    roots, or a cycle / disconnected node).

    Args:
        registry_df: The registry, with ``entity_reference`` and
            ``parent_entity_reference``.

    Returns:
        The registered entities, each entity's children, and the fault (or None).
    """
    refs = registry_df["entity_reference"].to_list()
    entity_set = frozenset(refs)
    if len(refs) != len(entity_set):
        return entity_set, {}, "duplicate entity_reference"

    parents = dict(zip(refs, registry_df["parent_entity_reference"].to_list(), strict=True))
    children: dict[str, list[str]] = {}
    roots: list[str] = []
    for entity, parent in parents.items():
        if parent is None:
            roots.append(entity)
            continue
        if parent not in entity_set:
            return entity_set, {}, f"parent '{parent}' of '{entity}' is not a registered entity"
        children.setdefault(parent, []).append(entity)

    if not entity_set:
        return entity_set, children, None  # empty registry — handled as SCP006 upstream
    if len(roots) != 1:
        return entity_set, children, f"expected exactly one root, found {len(roots)}"

    reachable = descendants(roots[0], children)
    if reachable != entity_set:
        return entity_set, children, "registry contains a cycle or a disconnected entity"
    return entity_set, children, None


def membership(
    requested: str, basis: ReportingBasis | None, children: dict[str, list[str]]
) -> frozenset[str]:
    """Resolve the membership set for a submission.

    Consolidated and sub-consolidated both take the requested entity's subtree
    (inclusive) — the two differ only in the filing label, not the population.
    Individual takes the entity alone.

    Args:
        requested: The reporting entity.
        basis: Its consolidation basis.
        children: The registry's children map (:func:`analyse_registry`).

    Returns:
        The entities the submission covers.
    """
    if basis is ReportingBasis.INDIVIDUAL:
        return frozenset({requested})
    return descendants(requested, children)


def descendants(root: str, children: dict[str, list[str]]) -> frozenset[str]:
    """The inclusive subtree rooted at ``root`` (BFS over the children map)."""
    seen: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(children.get(node, []))
    return frozenset(seen)


def analyse_mapping(
    mapping_df: pl.DataFrame, entity_set: frozenset[str]
) -> tuple[dict[str, str], frozenset[str], frozenset[str]]:
    """Resolve the book->entity map into (valid map, all books, unknown entities).

    ``valid map`` covers only mapping rows whose entity is registered; rows to an
    unregistered entity are ignored (their entity is returned separately so the
    caller can raise SCP002). ``all books`` covers every book_code that appears
    in the mapping (valid or not) so a book with only an invalid mapping is not
    also mis-reported as unmapped (SCP001).

    Args:
        mapping_df: The mapping, with ``book_code`` and
            ``reporting_entity_reference``.
        entity_set: The registered entities (:func:`analyse_registry`).

    Returns:
        The usable book -> entity map, every mapped book, and the unregistered
        entities the mapping names.
    """
    valid_map: dict[str, str] = {}
    all_books: set[str] = set()
    unknown_entities: set[str] = set()
    books = mapping_df["book_code"].to_list()
    entities = mapping_df["reporting_entity_reference"].to_list()
    for book, entity in zip(books, entities, strict=True):
        if book is not None:
            all_books.add(book)
        if entity in entity_set:
            if book is not None:
                valid_map[book] = entity
        elif entity is not None:
            unknown_entities.add(entity)
    return valid_map, frozenset(all_books), frozenset(unknown_entities)
