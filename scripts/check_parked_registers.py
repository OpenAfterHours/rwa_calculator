"""
Ratchet the DECLARED registers of parked findings — the five the test trees hold.

Pipeline position:
    (not a pipeline stage) — a gate. Run by
    ``tests/contracts/test_parked_register_ratchet.py`` on every dev-loop pytest
    run, and available standalone:

        uv run python scripts/check_parked_registers.py            # census
        uv run python scripts/check_parked_registers.py --check    # the gate
        uv run python scripts/check_parked_registers.py --update-baseline

Key responsibilities:
- Read the five registers whose membership is DECLARED rather than measured:
  ``KNOWN_DISAGREEMENTS`` (``tests/oracle/test_oracle.py``),
  ``[[known_disagreement]]`` (``tests/conformance/classification_table.toml``),
  the ``known_difference`` cells of ``tests/conformance/cell_rederivation.toml``,
  ``KNOWN_DISAGREEMENTS`` of the rwa-filer member's Arelle publisher-issue oracle
  (read by static parse — never imported), and the MARKER CENSUS: every
  ``pytest.mark.xfail(strict=True)`` and unconditional ``pytest.mark.skip`` with
  a literal reason in ``tests/`` and ``packages/*/tests/``.
- Fail CLOSED on any marker the census cannot count (a non-strict or
  ``run=False`` xfail, a computed reason outside a declared register site, a bare
  marker, an unguarded ``pytest.skip()``, an imperative ``pytest.xfail()``, a
  ``skipif`` with no condition or one written as a fixed literal), so rewriting a
  parked finding into one of THOSE shapes is not a way round the ratchet. What
  it reads syntactically it can be fooled on: any ``if`` guards a
  ``pytest.skip()`` (``if True:`` included, and a feature-absence skip under an
  ``if`` reads as an environment skip), a ``skipif`` condition that is an
  expression (``1 == 1``) is taken as real, and ``raise pytest.skip.Exception``
  is not read at all. Names are resolved through the module's
  own pytest bindings, not matched as text: ``import pytest as X``, ``from pytest
  import mark | skip | xfail | param [as Y]`` (or ``*``) and a plain re-binding
  ``Y = pytest.mark``. A ``getattr`` or ``importlib`` load of pytest is not.
- Admit a literal reason only where ONE marker site parks ONE test, so the id
  set cannot stand still while the parked population grows: a mark on a class,
  at module level, bound to a name (``pytestmark`` included), on a parametrized
  test or one in a parametrized or in-module-inherited class, on a test defined
  inside a function, built inside a function body or in a loop or comprehension
  is refused.
- Ratchet them against ``scripts/parked_registers_baseline.json`` through the
  shared mechanism in ``scripts/tolerated_findings.py``:
  (a) no register entry outside the committed baseline — additions are
      shrink-only, and this script will not bank one;
  (c) every entry names an owning plan bullet via an ``OWNER: P<n>.<n>`` token;
  (d) every bullet an entry names with the token — the owning first one and any
      other — is still open in ``IMPLEMENTATION_PLAN.md``: an owner the plan has
      closed or pruned owns nothing (P5.83).
  Requirement (b) — no baseline entry that no longer disagrees — is already
  discharged by ``xfail(strict=True)`` on every xfail register and is
  deliberately not re-implemented here; see "Why (b) is absent" below.

Why the marker census exists (P5.56)
------------------------------------
The 2026-08-09 escape that produced this ratchet (P5.41) named the parked
registers "plus strict xfails and plan bullets", and the graduation gated the
two registers only. A strict xfail written straight onto a test is the same
decision — ship a number we have evidence is wrong — and nothing constrained how
many accumulated or whether any had an owner: seven had none when P5.56 counted.
The census reads them from source, so a new one is an addition like any other.
Its id is ``<relpath>::<qualname>`` (plus ``[<param>]`` for a mark on one
``pytest.param``), so RENAMING a parked test reads as one removal plus one
addition — move the id in the baseline by hand in the same change.

The census counts marker call SITES, and an id is worth banking only if it is
one parked test. The shapes in which one site visibly marks many — a class, a
module, a shared name, a parametrized test, a generated param — are refused
from the source. Anything else that multiplies a test (a parametrized fixture
it requests, a ``pytest_generate_tests`` hook, parametrization a class inherits
from its base) the census does not try to read; the contract test asks pytest's
own collection how many tests each entry parks and requires exactly one.

Why a script here, and pytest-native there
------------------------------------------
The registers split cleanly on ONE property: **what it costs to compute the
current membership.**

- ``known_broken_rules`` / ``known_uncovered_templates`` / ``known_vacuous_rules``
  are **measured**. Membership is a union over sixteen pipeline runs, and only
  pytest owns the session fixtures that produce them. A script would have to
  rebuild the whole reporting estate to ask the question, so that ratchet stays
  where the data already is —
  ``tests/acceptance/reporting/test_supervisory_validations.py``.
- ``KNOWN_DISAGREEMENTS``, ``[[known_disagreement]]``, ``known_difference`` and
  the strict-xfail markers are **declared**. Their membership is a dict literal,
  a TOML array and the test sources themselves; reading it is a file parse — a
  couple of CPU-seconds for the marker census over every test module, the rest
  far less. Nothing about them needs a pipeline.

So the two halves cannot share a runner. What they share is the mechanism — the
set arithmetic, the owner grammar and the wording — and that is factored into
``scripts/tolerated_findings.py``, which both import. One mechanism, two runners,
for a stated reason rather than by accident.

The script form buys one thing the pytest form cannot: an explicit
``--update-baseline`` verb, so *banking* is a separate act from *checking* and
shows up in review as its own command in a commit message. That verb is
deliberately crippled — it prunes and refreshes, and REFUSES to add — which is
what makes additions shrink-only.

Why (b) is absent
-----------------
Every xfail register attaches its entries as ``pytest.mark.xfail(strict=True)``,
and the census refuses any xfail mark that is not strict or that says ``run=``
anything but ``True`` (a ``run=False`` xfail never runs, so it could never
XPASS), so an entry whose defect gets fixed becomes an XPASS and fails the suite
hard until it is removed. That
is requirement (b), already enforced, at the only place that can enforce it —
the place that actually runs the comparison. Re-asserting it from a static
parse is impossible (this script never runs the engine) and
duplicating it in the supervisory register's style would be a second, weaker
copy. What this script adds is the direction ``strict=True`` is blind to:
GROWTH. (An unconditional skip has neither direction — it never runs, so it can
never XPASS. The census counts it with the xfails for exactly that reason: it is
the weaker form, and an ungated one would be the way round the gate.)

References:
- ``IMPLEMENTATION_PLAN.md`` P5.41 (a)(b)(c), P5.83 (d), P5.56 (the marker census)
- ``docs/development/escape-log.md`` — 2026-08-09 entry 4, ``caught-and-parked``
- `.claude/LESSONS.md` B7, B8
- ``scripts/check_doc_links.py`` — the ``--check`` / ``--update-baseline`` shape
- ``scripts/check_template_cell_coverage.py`` — the set-diff baseline shape
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, TypeIs

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.tolerated_findings import (  # noqa: E402  (needs REPO_ROOT on sys.path)
    STALE_OWNER_GUIDANCE,
    UNOWNED_GUIDANCE,
    closed_owners,
    diff,
    open_bullets,
    owner_of,
    stale_owners,
    unowned,
)

BASELINE_PATH = REPO_ROOT / "scripts" / "parked_registers_baseline.json"
PLAN_PATH = REPO_ROOT / "IMPLEMENTATION_PLAN.md"
CLASSIFICATION_TABLE_PATH = REPO_ROOT / "tests" / "conformance" / "classification_table.toml"
CELL_REDERIVATION_PATH = REPO_ROOT / "tests" / "conformance" / "cell_rederivation.toml"
RWA_FILER_ORACLE_RELPATH = "packages/rwa-filer/tests/boe/test_publisher_issues_oracle.py"

#: Every tree holding pytest tests — the root suite and each workspace member's
#: own (which the root ``testpaths`` never collects, so nothing else reads it).
TEST_TREE_GLOBS = ("tests", "packages/*/tests")

#: The sites whose xfail reason is COMPUTED, because a declared register drives
#: the mark: ``"<relpath>::<qualname>"`` -> the register (by ``Register.name``)
#: that holds and ratchets the entries. A computed reason anywhere else is
#: refused — the census cannot read it, so it could not count it. A declared
#: site that stops building a computed-reason marker is refused too: the
#: exemption would otherwise outlive its register as slack.
DYNAMIC_MARKER_SITES: dict[str, str] = {
    "tests/oracle/test_oracle.py::_params": "oracle_known_disagreements",
    "tests/oracle/test_oracle_pipeline.py::_numbers_params": "oracle_known_disagreements",
    "tests/conformance/test_classification_conformance.py::test_known_disagreement": (
        "classification_known_disagreements"
    ),
    "tests/conformance/test_cell_rederivation.py::_cell_params": (
        "cell_rederivation_known_differences"
    ),
    f"{RWA_FILER_ORACLE_RELPATH}::test_a_known_disagreement_with_arelle_is_still_one": (
        "rwa_filer_arelle_known_disagreements"
    ),
}

#: What to print when the census refuses a marker. One sentence per way out.
CENSUS_GUIDANCE = (
    "A parked finding is counted only in a form this census can read: "
    "`pytest.mark.xfail(strict=True, reason=<string literal>)`, or "
    "`pytest.mark.skip(reason=<string literal>)` where the test cannot run at all, "
    "the reason carrying `OWNER: P<tier>.<n>`, written as a plain decorator of the ONE "
    "unparametrized test it parks, or in the `marks=` of one `pytest.param` written "
    "straight into that test's only `parametrize` decorator - so one census id is one "
    "parked test. No baseline edit admits a refused marker: the remedy is in the test "
    "source (for a parametrized test, one literal-reason mark per failing case's "
    "`pytest.param`, stacked parametrize decorators flattened into one). "
    "A reason computed from a register is admitted only at a site named in "
    "DYNAMIC_MARKER_SITES, whose register is ratcheted in its own right. An environment "
    "skip belongs under an `if` (or after an `if` that returns or raises) or in a "
    "`skipif` on a real condition."
)

#: The census's own register name — the key of its block in the baseline file.
MARKER_REGISTER_NAME = "test_tree_parked_markers"

#: What each pytest callable is to the census, by its resolved dotted path.
_MARKER_KINDS = {
    "pytest.mark.xfail": "xfail",
    "pytest.mark.skip": "skip",
    "pytest.mark.skipif": "skipif",
    "pytest.xfail": "pytest.xfail",
    "pytest.skip": "pytest.skip",
}
#: The callables that park a finding; named without a call, any of them is refused.
_PARKING_PATHS = frozenset({"pytest.mark.xfail", "pytest.mark.skip", "pytest.xfail", "pytest.skip"})
#: A member of a parking mark (``.with_args`` and the like) is a mark made indirectly.
_MARK_MEMBERS = ("pytest.mark.xfail.", "pytest.mark.skip.")
#: What ``from pytest import *`` binds that the census reads.
_STAR_EXPORTS = ("mark", "param", "skip", "xfail")
#: Why a literal-reason mark at a given position would park MORE THAN ONE test.
#: The census counts marker call SITES, so a literal reason is admitted only
#: where one site is one test: a plain decorator of one unparametrized test
#: function at module or class level, or the ``marks=`` of one ``pytest.param``
#: written straight into that test's only ``parametrize`` decorator, outside any
#: loop or comprehension. Each phrase completes "...and <phrase>".
_OUTSIDE_ANY_TEST = "this one sits outside any one test"
_BOUND_TO_A_NAME = (
    "this one is bound to a name (`pytestmark` included), so every test that uses the "
    "name shares it"
)
_ON_A_CLASS = "this one marks a class, so it parks every test the class holds"
_IN_A_BODY = (
    "this one is built inside a function body, so it reaches every test that uses what "
    "the function returns"
)
_OFF_ITS_PARAM = "this one is in a parametrize decorator but not on one pytest.param"
_OFF_ITS_TESTS_PARAMETRIZE = (
    "this pytest.param is not written in its test's own parametrize decorator, so any "
    "test can share it"
)
_NOT_A_PLAIN_DECORATOR = "this one is not a plain decorator of its test"
_PARAMETRIZED_TEST = "the test it decorates is parametrized, so it parks every case"
_STACKED_PARAMETRIZE = (
    "the test is parametrized more than once, so one pytest.param is several cases"
)
_NESTED_TEST = "the test is defined inside a function, which can build it any number of times"
_PARAMETRIZED_CLASS = "the test's class is parametrized, so it parks every case"
_INHERITED_CLASS = (
    "the test's class is inherited by another in the module, so each subclass runs it again"
)
_PARAMETRIZED_MODULE = "the module's pytestmark parametrizes every test in it"

#: Constructs under which an imperative ``pytest.skip()`` runs only sometimes.
_GUARDS = (
    ast.If,
    ast.IfExp,
    ast.BoolOp,
    ast.ExceptHandler,
    ast.match_case,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.Lambda,
)

BASELINE_COMMENT = (
    "Parked-findings ratchet (scripts/check_parked_registers.py --check). Each "
    "entry is a finding a gate MADE and the estate agreed to tolerate, so the id "
    "set may only SHRINK: --update-baseline prunes and refreshes owners but "
    "refuses to add, and banking a new parked finding means hand-editing this "
    "file so the decision appears in review. See IMPLEMENTATION_PLAN.md P5.41 "
    "and docs/development/escape-log.md 2026-08-09 entry 4."
)


# ---------------------------------------------------------------------------
# The registers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Register:
    """One declared register of parked findings."""

    name: str
    """Key in the baseline file."""

    source: str
    """Where a reader edits the register itself."""

    entries: dict[str, str]
    """``{finding id: the reason text a reader sees on the failure}``."""

    refused: tuple[str, ...] = ()
    """What the register's reader found and could NOT admit as an entry — each a
    parked finding (or a stale exemption) that cannot be counted or owned. Any
    refusal fails the gate: the reader fails closed rather than skipping it."""


def load_registers() -> tuple[Register, ...]:
    """Every declared register, read from its own home.

    Each is read the way its tests read it, not re-parsed into a private shape:
    the oracle register is IMPORTED (so the f-string reasons are the exact
    strings pytest puts on the xfail marks — an AST parse would have to re-fold
    ``_ART_197_FCSM_ELIGIBILITY`` and could drift), and the two TOML registers are
    parsed with ``tomllib``, which is what ``tests/conformance/table.py`` and
    ``rederive.py`` do. The two exceptions are deliberate: the rwa-filer
    register lives in a member suite that must never be imported from here, so
    it is read by static parse; and the marker census reads the test sources,
    because the sources ARE that register.
    """
    return (
        _oracle_register(),
        _classification_register(),
        _cell_rederivation_register(),
        _rwa_filer_register(),
        census_markers(_test_tree_sources(), dynamic_sites=DYNAMIC_MARKER_SITES),
    )


def _oracle_register() -> Register:
    from tests.oracle.test_oracle import KNOWN_DISAGREEMENTS

    return Register(
        name="oracle_known_disagreements",
        source="tests/oracle/test_oracle.py::KNOWN_DISAGREEMENTS",
        entries=dict(KNOWN_DISAGREEMENTS),
    )


def _classification_register() -> Register:
    raw = tomllib.loads(CLASSIFICATION_TABLE_PATH.read_text(encoding="utf-8"))
    return Register(
        name="classification_known_disagreements",
        source="tests/conformance/classification_table.toml [[known_disagreement]]",
        entries={str(entry["id"]): str(entry["detail"]) for entry in raw["known_disagreement"]},
    )


def _cell_rederivation_register() -> Register:
    """The cells ``test_cell_rederivation.py`` strict-xfails from their ``known_difference``.

    The mark is built with an f-string from the data file, so the file is the
    register; the truthiness test is ``_cell_params``' own.
    """
    raw = tomllib.loads(CELL_REDERIVATION_PATH.read_text(encoding="utf-8"))
    return Register(
        name="cell_rederivation_known_differences",
        source="tests/conformance/cell_rederivation.toml [[cell]] known_difference",
        entries={
            str(cell["id"]): str(cell["known_difference"])
            for cell in raw["cell"]
            if cell.get("known_difference")
        },
    )


def _rwa_filer_register() -> Register:
    """The rwa-filer member's Arelle publisher-issue disagreements, read statically.

    Never imported: ``rwa_calc`` scripts must not import a member's test modules,
    and the member suite runs in its own environment.
    """
    entries, refused = read_literal_mapping(
        (REPO_ROOT / RWA_FILER_ORACLE_RELPATH).read_text(encoding="utf-8"), "KNOWN_DISAGREEMENTS"
    )
    return Register(
        name="rwa_filer_arelle_known_disagreements",
        source=f"{RWA_FILER_ORACLE_RELPATH}::KNOWN_DISAGREEMENTS",
        entries=entries,
        refused=refused,
    )


# ---------------------------------------------------------------------------
# The marker census
# ---------------------------------------------------------------------------


def census_markers(sources: Mapping[str, str], *, dynamic_sites: Mapping[str, str]) -> Register:
    """Count the parked-finding markers in ``sources`` (``{relpath: text}``) it can read.

    An ENTRY is a ``pytest.mark.xfail(strict=True)`` or a ``pytest.mark.skip``
    with a string-literal reason, written where it parks exactly one test — a
    plain decorator of one unparametrized test function at module or class
    level, or the ``marks=`` of one ``pytest.param`` written straight into that
    test's only ``parametrize`` decorator — keyed ``<relpath>::<qualname>``, plus
    ``[<label>]`` for the param (its ``id=``, else its first literal value). A
    computed reason at a ``dynamic_sites`` site is left to the register that
    drives it. Everything else that could park a finding is REFUSED, never
    skipped; see ``CENSUS_GUIDANCE``.
    """
    entries: dict[str, str] = {}
    refused: list[str] = []
    seen_sites: set[str] = set()
    for relpath, text in sorted(sources.items()):
        for marker in _markers(relpath, text):
            problem = _admit(marker, entries, dynamic_sites, seen_sites)
            if problem:
                refused.append(f"{relpath}:{marker.line} ({marker.site}): {problem}")
    refused.extend(
        f"{site}: declared in DYNAMIC_MARKER_SITES but builds no computed-reason marker any "
        "more. Delete the declaration, or a later computed reason there passes unread."
        for site in sorted(set(dynamic_sites) - seen_sites)
    )
    return Register(
        name=MARKER_REGISTER_NAME,
        source="tests/ + packages/*/tests/ - literal-reason strict xfail / unconditional skip",
        entries=entries,
        refused=tuple(refused),
    )


def read_literal_mapping(source: str, name: str) -> tuple[dict[str, str], tuple[str, ...]]:
    """``(entries, refused)`` for the module-level dict literal ``name`` in ``source``.

    A tuple key is joined with ``/``. Anything that is not a literal dict is
    refused — a static read cannot count what it cannot evaluate.
    """
    for node in ast.parse(source).body:
        if _assigned_name(node) != name:
            continue
        value = node.value if isinstance(node, ast.Assign | ast.AnnAssign) else None
        try:
            raw = ast.literal_eval(value) if value is not None else None
        except (ValueError, TypeError, SyntaxError):
            raw = None
        if not isinstance(raw, dict):
            return {}, (
                f"`{name}` is not a dict literal, so a static read cannot count it. "
                "Write the register as a literal.",
            )
        return {_literal_key(key): str(reason) for key, reason in raw.items()}, ()
    return {}, (f"`{name}` is no longer assigned at module level. Repoint the reader.",)


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


def check(
    registers: tuple[Register, ...],
    baseline: dict[str, dict[str, str]],
    open_owners: Collection[str],
) -> tuple[int, str]:
    """Ratchet every register against the baseline. Returns ``(exit code, report)``.

    ``open_owners`` is the set of plan bullets still open — :func:`read_open_bullets`
    for the real gate.

    Failing conditions, and nothing else:
      * an entry the baseline does not admit to (an ADDITION — shrink-only);
      * an entry naming no owning plan bullet (requirement (c));
      * an entry naming, with any token, a bullet the plan does not hold open
        (requirement (d));
      * anything a register's reader REFUSED — a marker the census cannot count or
        a register a static read cannot evaluate (the readers fail closed);
      * a baseline register key with no register behind it (structural drift —
        a register renamed or deleted without its baseline, which would silently
        stop gating).

    A removal is reported and passes. See ``tolerated_findings`` for why the two
    directions are not symmetric.
    """
    lines: list[str] = []
    failed = False

    known = {register.name for register in registers}
    orphans = sorted(set(baseline) - known)
    if orphans:
        failed = True
        lines.append(
            f"STRUCTURE: {len(orphans)} baseline register(s) have no register behind them: "
            f"{', '.join(orphans)}\n"
            "  A register that was renamed or deleted takes its ratchet with it. Repoint "
            "load_registers() or delete the baseline block deliberately."
        )

    for register in registers:
        banked = baseline.get(register.name, {})
        movement = diff(register.entries, banked)
        missing = unowned(register.entries)
        stale = stale_owners(register.entries, open_owners)

        if register.refused:
            failed = True
            lines.append(
                f"CANNOT CENSUS ({register.source}): {len(register.refused)} item(s) the "
                "reader cannot admit as a counted, owned entry:\n"
                + "\n".join(f"    {item}" for item in register.refused)
                + f"\n  {CENSUS_GUIDANCE}"
            )

        if register.name not in baseline:
            failed = True
            lines.append(
                f"STRUCTURE: `{register.name}` has no block in {BASELINE_PATH.name}, so all "
                f"{len(register.entries)} of its entries read as new. Add the block by hand."
            )
        elif movement.added:
            failed = True
            lines.append(
                f"NEW PARKED FINDING ({register.source}): {len(movement.added)} entry/entries "
                f"outside the committed baseline:\n"
                + "\n".join(
                    f"    {key}  (owner: {owner_of(register.entries[key]) or 'NONE'})"
                    for key in movement.added
                )
                + "\n  This register may only SHRINK. Every entry is a number we have "
                "independent evidence is WRONG and are shipping anyway, so growing the "
                "population is a decision, not a side effect.\n"
                "  FIX THE DEFECT. If the finding is genuinely accepted, hand-edit "
                f"{BASELINE_PATH.name} to add the id with its owning bullet — --update-baseline "
                "will not do it for you. If the id only MOVED (a renamed test, a re-keyed "
                "cell), its old id is listed under IMPROVED: move it in the baseline by hand."
            )

        if missing:
            failed = True
            lines.append(
                f"NO OWNING BULLET ({register.source}): {len(missing)} entry/entries name no "
                f"plan bullet:\n"
                + "\n".join(f"    {key}" for key in missing)
                + f"\n  {UNOWNED_GUIDANCE}"
            )

        if stale:
            failed = True
            lines.append(
                f"OWNER NOT OPEN ({register.source}): {len(stale)} entry/entries name a plan "
                f"bullet {PLAN_PATH.name} does not hold open:\n"
                + "\n".join(
                    f"    {key}  (not open: "
                    f"{', '.join(closed_owners(register.entries[key], open_owners))})"
                    for key in stale
                )
                + f"\n  {STALE_OWNER_GUIDANCE}"
            )

        if movement.removed:
            lines.append(
                f"IMPROVED ({register.source}): {len(movement.removed)} baseline entry/entries "
                f"have left the register: {', '.join(movement.removed)}\n"
                "  Not a failure — this is the outcome the register exists to provoke. Prune "
                "the baseline in the same change:\n"
                "    uv run python scripts/check_parked_registers.py --update-baseline"
            )

    if not failed:
        total = sum(len(register.entries) for register in registers)
        lines.append(
            f"[OK] {total} parked finding(s) across {len(registers)} register(s), "
            "every one baselined and owned by an open plan bullet"
        )
    return (1 if failed else 0, "\n".join(lines) + "\n")


def update_baseline(registers: tuple[Register, ...], baseline: dict[str, dict[str, str]]) -> int:
    """Prune departed ids and refresh owners. REFUSES to add — additions are the gate.

    This is the crippled half of the usual ``--update-baseline`` verb, and the
    crippling is the feature. Every other ratchet in this repo can be satisfied
    by re-banking a worse number; this one cannot, because the thing it counts is
    findings we have agreed to ship wrong.
    """
    payload: dict[str, dict[str, str]] = {}
    blocked: list[str] = []
    for register in registers:
        banked = baseline.get(register.name, {})
        movement = diff(register.entries, banked)
        blocked.extend(f"{register.name}: {key}" for key in movement.added)
        payload[register.name] = {
            key: owner_of(register.entries[key]) or "UNOWNED" for key in movement.held
        }
        if movement.removed:
            sys.stderr.write(
                f"pruned {len(movement.removed)} entry/entries from {register.name}: "
                f"{', '.join(movement.removed)}\n"
            )

    _write_baseline(registers, payload)
    sys.stderr.write(
        f"baseline banked at {sum(len(block) for block in payload.values())} parked finding(s)\n"
    )
    if blocked:
        sys.stderr.write(
            f"\nREFUSED to bank {len(blocked)} NEW entry/entries:\n  "
            + "\n  ".join(blocked)
            + f"\nAdditions are shrink-only. Fix the defect, or hand-edit {BASELINE_PATH.name} "
            "so the decision to ship a known-wrong number appears in the diff.\n"
        )
        return 1
    return 0


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def read_open_bullets() -> frozenset[str]:
    """The plan bullets ``IMPLEMENTATION_PLAN.md`` holds open — what an owner must name."""
    return open_bullets(PLAN_PATH.read_text(encoding="utf-8"))


def read_baseline() -> dict[str, dict[str, str]]:
    """``{register name: {finding id: owning bullet}}`` from the committed file."""
    if not BASELINE_PATH.exists():
        return {}
    raw = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    return {
        str(name): {str(key): str(owner) for key, owner in block.items()}
        for name, block in raw.get("registers", {}).items()
    }


def _write_baseline(registers: tuple[Register, ...], payload: dict[str, dict[str, str]]) -> None:
    sources = {register.name: register.source for register in registers}
    document = {
        "_comment": BASELINE_COMMENT,
        "registers": dict(sorted(payload.items())),
        "sources": dict(sorted(sources.items())),
    }
    BASELINE_PATH.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _census(registers: tuple[Register, ...], open_owners: Collection[str]) -> Iterator[str]:
    for register in registers:
        yield f"{register.name}  ({register.source})"
        for key, reason in sorted(register.entries.items()):
            closed = closed_owners(reason, open_owners)
            flag = f"  (NOT OPEN: {', '.join(closed)})" if closed else ""
            yield f"  {key:<48} {owner_of(reason) or 'NO OWNER'}{flag}"
        for item in register.refused:
            yield f"  REFUSED  {item}"
        yield f"  -- {len(register.entries)} entry/entries"


@dataclass(frozen=True)
class _Marker:
    """One marker call (or bare marker) found in a test source."""

    kind: str
    """``xfail`` / ``skip`` / ``skipif`` (marks), ``pytest.xfail`` / ``pytest.skip``
    (imperative calls) or ``bare`` (a mark or skip/xfail named but not called)."""

    site: str
    """``<relpath>::<qualname>`` of the enclosing test, class or helper."""

    line: int
    call: ast.Call | None
    param: str | None
    """The ``pytest.param`` label when the mark rides in its ``marks=``."""

    guarded: bool
    """Inside a branch, loop, handler or comprehension of its own scope, or after
    an ``if`` in the same block that returns or raises."""

    multiplies: str | None
    """Why a literal mark HERE would park more than one test; ``None`` where it
    attaches to exactly one (see ``_Context``)."""

    fixed: str | None = None
    """For a ``skipif``: why its condition is written as a fixed literal (or has
    none), else ``None`` — an expression condition is taken as real."""

    @property
    def key(self) -> str:
        """The census id: the site, plus ``[<label>]`` for a per-param mark."""
        return self.site if self.param is None else f"{self.site}[{self.param}]"


class _Context(NamedTuple):
    """What a node inherits from where it sits, for the marker walk.

    ``holder`` and ``param_holder`` say why a literal mark found here — directly,
    or in the ``marks=`` of a ``pytest.param`` here — would park MORE THAN ONE
    test, or ``None`` where it parks exactly one. ``multiplier`` says why a test
    function defined here runs more than once.
    """

    scope: tuple[str, ...]
    param: str | None
    guarded: bool
    holder: str | None
    param_holder: str | None
    multiplier: str | None


@dataclass(frozen=True)
class _Module:
    """What the walk needs to know about a whole module before it starts."""

    bindings: Mapping[str, str]
    """``{local name: the pytest object it is bound to}`` — see ``_pytest_bindings``."""

    inherited: frozenset[str]
    """Classes another class in the module inherits from."""

    constants: Mapping[str, bool]
    """Module-level names bound exactly once, to a constant, with its truth."""


def _admit(
    marker: _Marker,
    entries: dict[str, str],
    dynamic_sites: Mapping[str, str],
    seen_sites: set[str],
) -> str | None:
    """Enter one marker into ``entries``, or return why it cannot be counted."""
    call = marker.call
    if marker.kind == "bare" or call is None:
        return (
            "a bare marker (or a skip / xfail named without being called) has no reason and "
            "no strict=True, and bound to a name it parks tests the census cannot see; call "
            "it with both where it is used"
        )
    if marker.kind == "pytest.xfail":
        return "imperative pytest.xfail() can never XPASS; use a strict xfail mark"
    if marker.kind == "pytest.skip":
        return None if marker.guarded else "an unguarded pytest.skip() parks the whole test"
    if marker.kind == "skipif":
        return marker.fixed
    if marker.kind == "xfail" and not _is_true(_keyword(call, "strict")):
        return "an xfail mark must say strict=True, or a fixed defect XPASSes silently"
    run = _keyword(call, "run")
    if marker.kind == "xfail" and run is not None and not _is_true(run):
        return (
            "an xfail mark with run= other than True never runs, so it can never XPASS; "
            "use a skip mark if the test cannot run"
        )
    reason = _keyword(call, "reason")
    if reason is None and marker.kind == "skip" and call.args:
        reason = call.args[0]
    if isinstance(reason, ast.Constant) and isinstance(reason.value, str):
        if marker.multiplies:
            return f"a literal-reason mark must park exactly one test, and {marker.multiplies}"
        if marker.guarded:
            return (
                "a literal-reason mark must park exactly one test, and this one is built "
                "in a branch, loop or comprehension"
            )
        if marker.key in entries:
            return f"two markers share the id {marker.key}; give the pytest.param an id="
        entries[marker.key] = reason.value
        return None
    if marker.site in dynamic_sites:
        seen_sites.add(marker.site)
        return None
    return "the reason is not a string literal, so its OWNER cannot be read"


def _markers(relpath: str, text: str) -> list[_Marker]:
    """Every marker in one module, in line order, with its context.

    An explicit-stack walk that PRUNES any node whose line span holds none of
    the needles — ``xfail``, ``skip`` and every local name bound to a marker
    callable (``sk = pytest.mark.skipif``): a marker reached through a binding
    the census resolves is always written with one of them inside its own span,
    so the pruning cannot lose one, and it skips the ~99% of each module that is
    not near a marker.
    """
    tree = ast.parse(text)
    module = _Module(
        bindings=_pytest_bindings(tree),
        inherited=_inherited_classes(tree),
        constants=_module_constants(tree, text),
    )
    needles = (
        "xfail",
        "skip",
        *sorted(name for name, path in module.bindings.items() if path in _MARKER_KINDS),
    )
    seen = [0]
    for line in text.splitlines():
        seen.append(seen[-1] + any(needle in line for needle in needles))

    found: list[_Marker] = []
    root = _Context(
        scope=(),
        param=None,
        guarded=False,
        holder=_OUTSIDE_ANY_TEST,
        param_holder=_OFF_ITS_TESTS_PARAMETRIZE,
        multiplier=_PARAMETRIZED_MODULE if _parametrizes_by_pytestmark(tree.body) else None,
    )
    stack: list[tuple[ast.AST, _Context]] = [(tree, root)]
    while stack:
        node, context = stack.pop()
        first, last = _span(node)
        if first is not None and last is not None and seen[last] == seen[first - 1]:
            continue
        kind = _marker_kind(node, module.bindings)
        if kind is not None:
            site = f"{relpath}::{'::'.join(context.scope) or '<module>'}"
            call = node if isinstance(node, ast.Call) else None
            fixed = _fixed_skipif(call, module.constants) if kind == "skipif" and call else None
            found.append(
                _Marker(
                    kind,
                    site,
                    first or 0,
                    call,
                    context.param,
                    context.guarded,
                    context.holder,
                    fixed,
                )
            )
            continue
        stack.extend(_children(node, context, module))
    return sorted(found, key=lambda marker: marker.line)


def _children(node: ast.AST, context: _Context, module: _Module) -> list[tuple[ast.AST, _Context]]:
    """``node``'s children with the context each inherits.

    A def or class opens a scope and resets the guard (its decorators and body
    run unconditionally relative to it) and decides, for each decorator, how
    many tests a mark there reaches; an assignment binds whatever it holds to a
    name; the ``marks=`` of a ``pytest.param`` carries that param's label; a
    branch, loop, handler or comprehension guards everything under it; and an
    ``if`` one of whose branches ends in ``return`` or ``raise`` guards every
    statement after it in the same block (``_after_an_early_exit``).
    """
    after_exit = _after_an_early_exit(node)
    children = _own_children(node, context, module)
    if not after_exit:
        return children
    return [
        (child, inner._replace(guarded=True) if id(child) in after_exit else inner)
        for child, inner in children
    ]


def _own_children(
    node: ast.AST, context: _Context, module: _Module
) -> list[tuple[ast.AST, _Context]]:
    """``node``'s children with what ``node`` itself passes down (see ``_children``)."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return _function_children(node, context, module.bindings)
    if isinstance(node, ast.ClassDef):
        return _class_children(node, context, module)
    if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
        bound = context._replace(holder=_BOUND_TO_A_NAME, param_holder=_BOUND_TO_A_NAME)
        return [(child, bound) for child in ast.iter_child_nodes(node)]
    if isinstance(node, ast.Attribute) and _resolve(node, module.bindings) is not None:
        return []  # a dotted pytest name: its children are only its own prefix
    if _is_param_call(node, module.bindings):
        label = _param_label(node)
        marks = context._replace(param=label, holder=context.param_holder)
        return [(arg, context._replace(param=None)) for arg in node.args] + [
            (keyword.value, marks if keyword.arg == "marks" else context._replace(param=None))
            for keyword in node.keywords
        ]
    inner = context._replace(guarded=context.guarded or isinstance(node, _GUARDS))
    return [(child, inner) for child in ast.iter_child_nodes(node)]


def _function_children(
    node: ast.FunctionDef | ast.AsyncFunctionDef, context: _Context, bindings: Mapping[str, str]
) -> list[tuple[ast.AST, _Context]]:
    """A def: a plain mark decorator parks this one test, unless the test runs many times."""
    parametrizes = sum(_is_parametrize(decorator, bindings) for decorator in node.decorator_list)
    runs_many = context.multiplier or (_PARAMETRIZED_TEST if parametrizes else None)
    per_param = context.multiplier or (_STACKED_PARAMETRIZE if parametrizes > 1 else None)
    plain = _Context(
        scope=(*context.scope, node.name),
        param=None,
        guarded=False,
        holder=runs_many,
        param_holder=_OFF_ITS_TESTS_PARAMETRIZE,
        multiplier=None,
    )
    children: list[tuple[ast.AST, _Context]] = []
    for decorator in node.decorator_list:
        if _is_parametrize(decorator, bindings):
            children.append(
                (decorator, plain._replace(holder=_OFF_ITS_PARAM, param_holder=per_param))
            )
        elif _marker_kind(decorator, bindings) is not None:
            children.append((decorator, plain))
        else:
            children.append((decorator, plain._replace(holder=_NOT_A_PLAIN_DECORATOR)))
    body = plain._replace(holder=_IN_A_BODY, param_holder=_IN_A_BODY, multiplier=_NESTED_TEST)
    decorators = {id(decorator) for decorator in node.decorator_list}
    children.extend(
        (child, body) for child in ast.iter_child_nodes(node) if id(child) not in decorators
    )
    return children


def _class_children(
    node: ast.ClassDef, context: _Context, module: _Module
) -> list[tuple[ast.AST, _Context]]:
    """A class: a mark on it parks every test it holds; its tests may run many times."""
    multiplier = context.multiplier
    if multiplier is None and (
        any(_is_parametrize(decorator, module.bindings) for decorator in node.decorator_list)
        or _parametrizes_by_pytestmark(node.body)
    ):
        multiplier = _PARAMETRIZED_CLASS
    if multiplier is None and node.name in module.inherited:
        multiplier = _INHERITED_CLASS
    body = _Context(
        scope=(*context.scope, node.name),
        param=None,
        guarded=False,
        holder=_OUTSIDE_ANY_TEST,
        param_holder=_OFF_ITS_TESTS_PARAMETRIZE,
        multiplier=multiplier,
    )
    on_class = body._replace(holder=_ON_A_CLASS, param_holder=_ON_A_CLASS)
    decorators = {id(decorator) for decorator in node.decorator_list}
    return [
        (child, on_class if id(child) in decorators else body)
        for child in ast.iter_child_nodes(node)
    ]


def _after_an_early_exit(node: ast.AST) -> frozenset[int]:
    """The ids of the statements in ``node``'s own blocks that follow an early exit.

    An early exit is an ``if`` one of whose branches ends in ``return`` or
    ``raise``: what follows it in the SAME block runs only when that branch is
    not taken, so it is as conditional as the ``if``'s own body —
    ``if path is not None: return path`` then ``pytest.skip(...)`` is the same
    guard as ``if path is None: pytest.skip(...)``. Read syntactically, like the
    other guards: an exit nested deeper, or in an enclosing block, is not seen.
    """
    guarded: set[int] = set()
    for field in ("body", "orelse", "finalbody"):
        block = getattr(node, field, None)
        if not isinstance(block, list):
            continue
        exited = False
        for statement in block:
            if exited:
                guarded.add(id(statement))
            elif isinstance(statement, ast.If) and any(
                branch and isinstance(branch[-1], ast.Return | ast.Raise)
                for branch in (statement.body, statement.orelse)
            ):
                exited = True
    return frozenset(guarded)


def _span(node: ast.AST) -> tuple[int | None, int | None]:
    """The 1-based line span of ``node`` — from its first DECORATOR, which a def's
    own ``lineno`` (the ``def`` line) does not include."""
    first = getattr(node, "lineno", None)
    decorators = getattr(node, "decorator_list", None)
    if first is not None and decorators:
        first = min(first, *(decorator.lineno for decorator in decorators))
    return first, getattr(node, "end_lineno", None)


def _marker_kind(node: ast.AST, bindings: Mapping[str, str]) -> str | None:
    """What parking marker ``node`` is, resolved through the module's pytest bindings."""
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name | ast.Attribute):
            return None
        return _MARKER_KINDS.get(_resolve(node.func, bindings) or "")
    if isinstance(node, ast.Name | ast.Attribute):
        path = _resolve(node, bindings)
        if path is not None and (path in _PARKING_PATHS or path.startswith(_MARK_MEMBERS)):
            return "bare"
    return None


def _resolve(node: ast.expr, bindings: Mapping[str, str]) -> str | None:
    """``"pytest.mark.xfail"`` for any spelling of it the module's bindings allow."""
    if isinstance(node, ast.Name):
        return bindings.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _resolve(node.value, bindings)
        return None if base is None else f"{base}.{node.attr}"
    return None


def _pytest_bindings(tree: ast.Module) -> dict[str, str]:
    """``{local name: dotted pytest path}`` for every name the module binds to pytest.

    ``import pytest [as X]``, ``from pytest import mark | skip | xfail | param
    [as Y]`` (or ``*``) anywhere in the module, then a plain re-binding
    ``Y = <a name already bound>[.attr...]`` anywhere, in walk order. Scope-blind
    on purpose: a binding inside one function is applied module-wide, which can
    only make the census read more markers, never fewer.
    """
    bindings = {"pytest": "pytest"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bindings.update(
                {
                    alias.asname or "pytest": "pytest"
                    for alias in node.names
                    if alias.name == "pytest"
                }
            )
        elif isinstance(node, ast.ImportFrom) and node.module == "pytest" and not node.level:
            for alias in node.names:
                if alias.name == "*":
                    bindings.update({name: f"pytest.{name}" for name in _STAR_EXPORTS})
                else:
                    bindings[alias.asname or alias.name] = f"pytest.{alias.name}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, path = node.targets[0], _resolve(node.value, bindings)
            if isinstance(target, ast.Name) and path is not None:
                bindings[target.id] = path
    return bindings


def _inherited_classes(tree: ast.Module) -> frozenset[str]:
    """The module's classes that another class in it names as a base."""
    classes: list[ast.ClassDef] = []
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        statement = pending.pop()
        if isinstance(statement, ast.ClassDef):
            classes.append(statement)
            pending.extend(statement.body)
    bases = {base.id for cls in classes for base in cls.bases if isinstance(base, ast.Name)}
    return frozenset(cls.name for cls in classes if cls.name in bases)


def _module_constants(tree: ast.Module, text: str) -> dict[str, bool]:
    """Module-level names assigned a constant once, and nowhere else in the text."""
    constants: dict[str, bool] = {}
    for statement in tree.body:
        name = _assigned_name(statement)
        value = getattr(statement, "value", None)
        if name is None or not isinstance(value, ast.Constant):
            continue
        writes = re.findall(rf"\b{re.escape(name)}\s*(?::[^=\n]*)?[-+*/%|&^@]?=(?!=)", text)
        if len(writes) == 1:
            constants[name] = bool(value.value)
    return constants


def _fixed_skipif(call: ast.Call, constants: Mapping[str, bool]) -> str | None:
    """Why a ``skipif`` always skips — no condition, or one fixed true — else ``None``."""
    conditions = list(call.args) or [
        keyword.value for keyword in call.keywords if keyword.arg == "condition"
    ]
    if not conditions:
        return "a skipif with no condition skips unconditionally; use a skip mark"
    if any(_fixed_truth(condition, constants) for condition in conditions):
        return "a skipif whose condition is fixed true skips unconditionally; use a skip mark"
    return None


def _fixed_truth(node: ast.expr, constants: Mapping[str, bool]) -> bool | None:
    """The truth of a condition that cannot change at run time, else ``None``.

    A string condition is EVALUATED by pytest, so it is fixed only when it is
    itself a literal (``"True"``); an expression string is a real condition.
    """
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, str):
            return bool(node.value)
        try:
            return bool(ast.literal_eval(node.value.strip()))
        except (ValueError, TypeError, SyntaxError):
            return None
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        inner = _fixed_truth(node.operand, constants)
        return None if inner is None else not inner
    return None


def _parametrizes_by_pytestmark(body: list[ast.stmt]) -> bool:
    """Whether a module or class body sets a ``pytestmark`` that parametrizes."""
    return any(
        _assigned_name(statement) == "pytestmark"
        and any(
            isinstance(node, ast.Attribute) and node.attr == "parametrize"
            for node in ast.walk(statement)
        )
        for statement in body
    )


def _is_parametrize(node: ast.expr, bindings: Mapping[str, str]) -> bool:
    """``@pytest.mark.parametrize(...)`` however spelled (an unresolved ``x.parametrize``
    counts too: counting one parametrize too many only refuses more)."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name | ast.Attribute):
        return False
    path = _resolve(node.func, bindings)
    if path is not None:
        return path == "pytest.mark.parametrize"
    return isinstance(node.func, ast.Attribute) and node.func.attr == "parametrize"


def _is_param_call(node: ast.AST, bindings: Mapping[str, str]) -> TypeIs[ast.Call]:
    """``pytest.param(...)`` however the module spells it."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name | ast.Attribute)
        and _resolve(node.func, bindings) == "pytest.param"
    )


def _param_label(call: ast.Call) -> str | None:
    label = _keyword(call, "id")
    if label is None and call.args:
        label = call.args[0]
    if isinstance(label, ast.Constant) and label.value is not None:
        return str(label.value)
    return None


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _assigned_name(node: ast.stmt) -> str | None:
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        return target.id if isinstance(target, ast.Name) else None
    return None


def _literal_key(key: object) -> str:
    return "/".join(str(part) for part in key) if isinstance(key, tuple) else str(key)


def _test_tree_sources() -> dict[str, str]:
    """``{relpath: text}`` for every test-tree module that could hold a marker."""
    sources: dict[str, str] = {}
    for pattern in TEST_TREE_GLOBS:
        for tree in sorted(REPO_ROOT.glob(pattern)):
            for path in sorted(tree.rglob("*.py")):
                text = path.read_text(encoding="utf-8")
                if "xfail" in text or "skip" in text:
                    sources[path.relative_to(REPO_ROOT).as_posix()] = text
    return sources


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Shrink-only ratchet over the declared registers of parked findings."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="run the gate (exit 1 on a failure)")
    mode.add_argument(
        "--update-baseline",
        action="store_true",
        help="prune departed ids and refresh owners; refuses to add new ids",
    )
    args = parser.parse_args()

    registers = load_registers()
    if args.update_baseline:
        return update_baseline(registers, read_baseline())
    if args.check:
        code, report = check(registers, read_baseline(), read_open_bullets())
        sys.stderr.write(report)
        return code
    sys.stderr.write("\n".join(_census(registers, read_open_bullets())) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
