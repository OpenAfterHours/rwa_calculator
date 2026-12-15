"""
Scope — a comparison limited to the templates a person names.

Pipeline position:
    template names ("OF 07.00")  ->  resolve_templates / resolve_across
                                 ->  filing-indicator codes
    two returns + their releases ->  comparison_scope   ->  ComparisonScope
        ->  restrict_return (each return's cells and declarations)
        ->  rules_within    (each rule book's rules)
        ->  compare.compare_returns(templates=[...])

A firm moving to a new system rarely proves the whole return at once: it runs
the two in parallel on one or two templates, and widens from there. A whole
comparison of such a pair is no use to it — every template the two do not both
produce yet is a difference — so a comparison can be limited to the templates
named.

Key responsibilities:
- Read a template the way a person writes it. The unit is the taxonomy's
  FILING INDICATOR (``OF07.00.01``): what a return declares it reports, and
  what the publisher's rules are gated on. ``OF 07.00``, the indicator itself
  and any one of its tables (``OF07.00.01.02``) all name it; a name several
  templates begin with (``OF 16.00``, filed under four indicators) names them
  all. A name the module does not have is refused, never compared as nothing.
- Cut each return down to those templates: their cells, and what it declares
  about them. A figure two templates show is ONE fact of the file — the SA
  total is a row of OF 02.00 and the total of OF 07.00 — so it is kept at its
  cell in a template compared whichever template's cell the source wrote it
  in, exactly as the rule engine reads it. A cut by table code alone would
  drop it from a fact table that names only the other cell.
- Keep the rules that read those templates and nothing else. A rule that also
  reads a template outside the scope is NOT run on the cut-down returns: its
  other template would read as unreported there, and a rule the publisher
  gates on one template alone would then break in both returns although it
  holds in both as filed. Those rules are named, so the scope never narrows
  what was checked without saying so.
- Say what was left out: every other template either return reports.
- Refuse a template neither return reports. Two empty templates have nothing
  to differ in, and "equivalent" would be true of nothing.

What a scope does not do: it does not hide a fact the reader could not place.
Such a fact has no cell in the module, so it belongs to no template, and it
stands in the way of "equivalent" whatever is compared.

References:
- rwa_filer.workflow.compare — the comparison a scope limits
- rwa_filer.validate.structure.filing_indicators — what a return reports
- rwa_filer.boe.catalogue.Rule — ``tables`` (what a rule reads) and ``gate``
"""

from __future__ import annotations

import difflib
import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

import polars as pl

# The engine's own reading of a figure two tables show; private there, and the
# cut has to agree with it cell for cell.
from rwa_filer.boe.engine import _shown_in_every_reported_table
from rwa_filer.validate.structure import IS_KEY, filing_indicators, resolve_datapoints

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    from rwa_filer.boe.catalogue import Rule
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.release import Release
    from rwa_filer.taxonomy.pack import TaxonomyPack

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: How many templates an unknown name is answered with.
_SUGGESTIONS: Final = 4
#: How alike a template's code must be to the name written to be suggested.
_ALIKE: Final = 0.6


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class ComparisonScope:
    """Which templates a comparison covered, and what that left out.

    Attributes:
        templates: The filing indicators compared, sorted.
        left_out: Every other template either return reports (and any table
            with facts that the module does not have): not compared.
        rules_not_run: Enforced rules that read a compared template AND one
            outside the scope, sorted. Neither return is judged by them here.
    """

    templates: tuple[str, ...]
    left_out: tuple[str, ...]
    rules_not_run: tuple[str, ...]

    def as_record(self) -> dict[str, list[str]]:
        """A JSON-ready record of the scope."""
        return {
            "templates": list(self.templates),
            "left_out": list(self.left_out),
            "rules_not_run": list(self.rules_not_run),
        }


def comparison_scope(
    sides: Sequence[tuple[CanonicalReturn, Release]], names: Iterable[str]
) -> ComparisonScope:
    """The scope ``names`` describe for the returns being compared.

    Args:
        sides: Each return with the release it is read against.
        names: The templates to compare, as a person writes them (see
            ``resolve_templates``). A name need only be a template of one
            side's module: two releases of a module need not have the same.

    Raises:
        ValueError: a name is no template of either side's module, or a
            template named is reported by neither return.
    """
    templates = resolve_across([release.pack for _, release in sides], names)
    reported: set[str] = set()
    for ret, release in sides:
        reported |= _reported(ret, release.pack)
    absent = [code for code in templates if code not in reported]
    if absent:
        raise ValueError(
            f"neither return reports {', '.join(absent)}: there is nothing to compare there"
        )
    not_run: set[str] = set()
    for _, release in sides:
        if release.rulebook is None:
            continue
        enforced = release.rulebook.enforced(release.pack.info.module)
        not_run.update(rules_within(enforced, template_tables(release.pack, templates))[1])
    scope = ComparisonScope(
        templates=templates,
        left_out=tuple(sorted(reported - set(templates))),
        rules_not_run=tuple(sorted(not_run)),
    )
    logger.debug(
        "comparison limited to %s: %d template(s) left out, %d rule(s) not run",
        ", ".join(scope.templates),
        len(scope.left_out),
        len(scope.rules_not_run),
    )
    return scope


# =============================================================================
# Supporting public functions
# =============================================================================


def resolve_templates(pack: TaxonomyPack, names: Iterable[str]) -> tuple[str, ...]:
    """The filing indicators ``names`` mean in ``pack``'s module, sorted and distinct.

    Spaces, underscores and letter case are ignored, and several names may be
    given in one string, separated by commas. Each name is, in this order:

    1. a filing indicator written in full — that template alone, even where
       another template's code begins with it;
    2. the beginning of one or more filing indicators, up to a dot — all of
       them (``OF 07.00`` is ``OF07.00.01``; ``OF 16.00`` is four templates);
    3. one table's code — the template the table is filed under.

    Raises:
        ValueError: a name is none of those, naming the templates most like it.
    """
    return resolve_across([pack], names)


def resolve_across(packs: Sequence[TaxonomyPack], names: Iterable[str]) -> tuple[str, ...]:
    """The filing indicators ``names`` mean across the packs of the returns compared.

    As ``resolve_templates``, with each name read against every pack: a name
    need only be a template of one of them, since two releases of a module
    need not have the same templates. The result does not depend on how a name
    was written, so it identifies the scope (the dashboard keeps one
    comparison per pair and scope under it).

    Raises:
        ValueError: a name is a template of none of ``packs``.
    """
    packs = _distinct(packs)
    found: set[str] = set()
    for name in _split(names):
        matches = {code for pack in packs for code in _matches(pack, name)}
        if not matches:
            raise ValueError(_unknown(packs[-1], name))
        found |= matches
    return tuple(sorted(found))


def template_title(pack: TaxonomyPack, template: str) -> str:
    """The publisher's title of ``template``: its first table's; empty where it has none."""
    tables = sorted(template_tables(pack, (template,)))
    return pack.tables[tables[0]].title if tables else ""


def template_tables(pack: TaxonomyPack, templates: Collection[str]) -> frozenset[str]:
    """Every table of ``pack`` filed under one of ``templates``."""
    return frozenset(
        code for code, table in pack.tables.items() if table.filing_indicator in templates
    )


def restrict_return(
    ret: CanonicalReturn, pack: TaxonomyPack, templates: Collection[str]
) -> CanonicalReturn:
    """``ret`` with only ``templates``: their cells, and what it declares about them.

    A figure another template also shows is kept at its cell in a template
    kept, where the return reports that template (``_with_shared_figures``).
    A return that declares no filing indicators still declares none: what it
    reports is then read from its cells, as it was before.
    """
    tables = sorted(template_tables(pack, templates))
    declared = ret.indicators
    return replace(
        ret,
        facts=_with_shared_figures(ret, pack).filter(pl.col("table").is_in(tables)),
        indicators=None
        if declared is None
        else {code: filed for code, filed in declared.items() if code in templates},
    )


def rules_within(
    rules: Iterable[Rule], tables: Collection[str]
) -> tuple[tuple[Rule, ...], tuple[str, ...]]:
    """The rules that read ``tables`` and nothing else, and the ones cut by the boundary.

    Returns:
        ``(kept, not_run)``: the rules every one of whose tables is in
        ``tables``, in the order given; and, sorted, the codes of the rules that
        read one of ``tables`` and also a table outside them. A rule that reads
        no table of ``tables`` is in neither — it is not about them. Nor is a
        rule that names no table at all: nothing says it is about them.
    """
    inside = set(tables)
    kept: list[Rule] = []
    not_run: list[str] = []
    for rule in rules:
        read = set(rule.tables)
        if not read & inside:
            continue
        if read <= inside:
            kept.append(rule)
        else:
            not_run.append(rule.rule_id)
    return tuple(kept), tuple(sorted(not_run))


# =============================================================================
# Private helpers
# =============================================================================


def _split(names: Iterable[str]) -> list[str]:
    """Each name given, with a comma-separated string taken apart."""
    return [part.strip() for name in names for part in name.split(",") if part.strip()]


def _key(code: str) -> str:
    """A code as it is compared: no spaces or underscores, in capitals."""
    return "".join(code.split()).replace("_", "").upper()


def _matches(pack: TaxonomyPack, name: str) -> tuple[str, ...]:
    """The filing indicators of ``pack`` that ``name`` means; none where it means nothing."""
    key = _key(name)
    indicators = {_key(code): code for code in pack.filing_indicators}
    if key in indicators:
        return (indicators[key],)
    family = tuple(code for own, code in indicators.items() if own.startswith(f"{key}."))
    if family:
        return family
    return tuple(
        sorted({table.filing_indicator for code, table in pack.tables.items() if _key(code) == key})
    )


def _unknown(pack: TaxonomyPack, name: str) -> str:
    """Why ``name`` is refused, and the templates of the module most like it."""
    info = pack.info
    message = f"{info.module} {info.version} has no template {name!r}"
    alike = _alike(pack, name)
    if not alike:
        return f"{message}; a template is named by its code, such as {pack.filing_indicators[0]}"
    return f"{message}; did you mean {', '.join(alike)}?"


def _alike(pack: TaxonomyPack, name: str) -> list[str]:
    """Templates with the same number under another prefix, else the closest codes.

    The CRR's ``C 07.00`` is Basel 3.1's ``OF 07.00``: someone who names one
    against a return of the other means the template with that number.
    """
    indicators = {_key(code): code for code in pack.filing_indicators}
    number = _key(name).lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    same_number = [
        code
        for own, code in indicators.items()
        if number and f"{own.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}.".startswith(f"{number}.")
    ]
    if same_number:
        return same_number[:_SUGGESTIONS]
    close = difflib.get_close_matches(_key(name), list(indicators), n=_SUGGESTIONS, cutoff=_ALIKE)
    return [indicators[own] for own in close]


def _with_shared_figures(ret: CanonicalReturn, pack: TaxonomyPack) -> pl.DataFrame:
    """The return's facts, each also at every other reported cell that shows its data point.

    The rule engine reads a return this way (``boe.engine``): the gateway's
    formulas bind to the fact, not to a cell. A file read back from XBRL names
    every such cell already and gains nothing here; a fact table may name only
    the cell its source filled. A template the return does not report gains
    nothing: showing a data point does not file a template.
    """
    reported = {code for code, filed in filing_indicators(ret, pack).items() if filed}
    resolved = resolve_datapoints(ret, pack)
    figures = resolved.filter(~pl.col(IS_KEY) & pl.col("datapoint").is_not_null())
    shown = _shown_in_every_reported_table(figures, pack, reported)
    if shown.height == figures.height:
        return ret.facts
    # The cells added come after the facts given, in the order the engine adds them.
    added = shown.slice(figures.height).select(ret.facts.columns)
    return pl.concat([ret.facts, added], how="vertical")


def _reported(ret: CanonicalReturn, pack: TaxonomyPack) -> set[str]:
    """What ``ret`` reports: its templates, and any table of its facts the module lacks."""
    templates = {code for code, filed in filing_indicators(ret, pack).items() if filed}
    return templates | {table for table in ret.tables if table not in pack.tables}


def _distinct(packs: Sequence[TaxonomyPack]) -> list[TaxonomyPack]:
    """``packs`` without a pack given twice — both returns usually share one."""
    kept: list[TaxonomyPack] = []
    for pack in packs:
        if not any(pack is other for other in kept):
            kept.append(pack)
    return kept
