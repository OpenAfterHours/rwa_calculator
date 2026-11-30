"""
Contract: the registers of parked findings may only shrink, and every entry is owned.

Pipeline position:
    (not a pipeline stage) — a gate over ``tests/`` itself.

Key responsibilities:
- Run ``scripts/check_parked_registers.py --check`` for real, on every dev-loop
  pytest run, so the ratchet cannot rot unwired.
- Re-read the test trees with a separately written scan and require every
  parked marker found there — a strict xfail or an unconditional skip with a
  literal reason, and every ``cell_rederivation.toml`` ``known_difference`` — to
  sit in some ratcheted register (P5.56: the P5.41 graduation gated two declared
  registers and left the strict xfails outside them free to accumulate).
- Ask pytest's own collection how many tests each census entry parks, and
  require exactly one: the census counts marker SITES, and a site that marks
  many tests would let the population grow under one banked id.
- Drive the shared mechanism in ``scripts/tolerated_findings.py`` and the marker
  census through synthetic register/baseline pairs and synthetic test sources,
  so BOTH directions of the ratchet, the owner grammar, the open-owner rule and
  every way the census fails closed are demonstrable in milliseconds rather than
  argued from code.

Why the wiring test is in-suite rather than a CI job:
    ``docs/development/escape-log.md`` 2026-08-09 entry 1 is the whole argument.
    A ratchet wired only into ``.github/workflows/ci.yml`` was defeated six ways
    while its invocation guard stayed green (``run:`` commented out, ``if:
    false``, ``continue-on-error: true``, the step deleted with the command left
    in a comment, the workflow's ``on:`` triggers removed, and the guard asserting
    that CI *invokes* the script rather than that the script *works*). The census
    here costs a couple of CPU-seconds — a dict literal, two TOML parses and an
    AST parse of the ~240 test modules that mention a marker (measured
    2026-11-24: 1.7 s CPU for the census, 1.5 s for the second scan) — and the
    one collection check a few seconds more; none is a pipeline run, so they
    belong where nobody has to remember them.

References:
- ``IMPLEMENTATION_PLAN.md`` P5.41, P5.83 (an owner must be an open bullet), P5.56
  (the marker census)
- `.claude/LESSONS.md` B3 (an independent source of truth), B7 (an xfail needs an
  owner), B8 (ratchet the accumulator)
- ``docs/development/escape-log.md`` — 2026-08-09 entry 4, ``caught-and-parked``
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import textwrap
import tomllib
from collections import Counter
from pathlib import Path

import pytest
import scripts.check_parked_registers as parked
from scripts.check_parked_registers import (
    Register,
    check,
    load_registers,
    read_baseline,
    read_open_bullets,
)
from scripts.tolerated_findings import closed_owners, diff, owner_of, stale_owners, unowned

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Every tree holding pytest tests: the root suite and each workspace member's own.
TEST_TREES = (
    REPO_ROOT / "tests",
    *sorted(path for path in REPO_ROOT.glob("packages/*/tests") if path.is_dir()),
)


# ---------------------------------------------------------------------------
# The gate itself, against the real registers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def registers() -> tuple[Register, ...]:
    """The real registers, read once: the census parses ~200 test modules."""
    return load_registers()


def test_the_parked_registers_hold_no_entry_outside_the_baseline(
    registers: tuple[Register, ...],
) -> None:
    """Requirement (a) — a new parked finding must be a deliberate, banked act.

    Arrange: every register ``load_registers`` returns and the committed baseline.
    Act:     run the real gate.
    Assert:  it passes.
    """
    # Arrange / Act
    code, report = check(registers, read_baseline(), read_open_bullets())

    # Assert
    assert code == 0, f"\n{report}"


def test_every_parked_finding_names_an_owning_plan_bullet(registers: tuple[Register, ...]) -> None:
    """Requirement (c) — an entry naming no bullet is the review finding.

    Stated separately from the gate above so the failure says which of the two
    conditions broke without anyone reading the report text.

    Arrange: every register ``load_registers`` returns.
    Act:     find entries whose reason names no ``OWNER: P<n>.<n>`` token.
    Assert:  there are none.
    """
    # Arrange / Act
    orphaned = {
        register.source: unowned(register.entries)
        for register in registers
        if unowned(register.entries)
    }

    # Assert
    assert not orphaned, "parked findings with no owning plan bullet:\n" + "\n".join(
        f"  {source}: {', '.join(keys)}" for source, keys in orphaned.items()
    )


def test_every_parked_finding_is_owned_by_an_open_plan_bullet(
    registers: tuple[Register, ...],
) -> None:
    """Requirement (d) — an owner the plan has closed or pruned owns nothing.

    Stated separately for the same reason as (c): the failure names the condition.

    Arrange: every register ``load_registers`` returns and the plan's open bullets.
    Act:     find entries naming, with any token, a bullet that is not open.
    Assert:  there are none.
    """
    # Arrange
    open_ids = read_open_bullets()

    # Act
    stale = {
        register.source: [
            f"{key} ({', '.join(closed_owners(register.entries[key], open_ids))})"
            for key in stale_owners(register.entries, open_ids)
        ]
        for register in registers
    }

    # Assert
    assert not any(stale.values()), "parked findings owned by a closed bullet:\n" + "\n".join(
        f"  {source}: {', '.join(keys)}" for source, keys in stale.items() if keys
    )


def test_the_ratchet_runs_as_a_script() -> None:
    """The CLI is the reviewable form of this gate — it must actually run.

    A gate that only works when imported in-process is a gate whose
    ``--update-baseline`` verb nobody can trust, and that verb is what makes an
    addition deliberate.

    Arrange: the repo root.
    Act:     shell out to ``--check``.
    Assert:  exit 0.
    """
    # Arrange / Act
    result = subprocess.run(  # noqa: S603
        [sys.executable, "scripts/check_parked_registers.py", "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    # Assert
    assert result.returncode == 0, f"\n{result.stdout}{result.stderr}"


def test_every_literal_parked_marker_in_the_test_trees_sits_in_a_ratcheted_register(
    registers: tuple[Register, ...],
) -> None:
    """A strict xfail or an unconditional skip is a parked finding — it must be counted.

    P5.56: the P5.41 graduation ratcheted two declared registers and left every
    other strict xfail free to accumulate, unowned. This re-reads the test trees
    with a SEPARATELY WRITTEN scan (``_marker_reasons``: a flat ``ast.walk`` with
    its own pytest-alias resolution and none of the census's scope, guard or
    param logic), so a marker the census's walk mis-reads or fails to visit
    shows up here as a reason no register carries (`.claude/LESSONS.md` B3).

    What this scan can NOT see, by construction: how many tests one marker
    parks. It matches by reason TEXT, so a mark on a class reads as one reason
    whatever the class holds. Multiplicity is checked against pytest's own
    collection by ``test_every_censused_marker_parks_exactly_one_collected_test``.

    Arrange: every xfail / skip mark, and every imperative ``pytest.xfail``, with a
             literal reason, across the root suite and each member's suite.
    Act:     drop those whose reason text some loaded register carries.
    Assert:  none is left.
    """
    # Arrange
    registered = {reason for register in registers for reason in register.entries.values()}
    found = _literal_marker_reasons()
    assert found, "the scan found no literal-reason marker at all - the scan is broken"

    # Act
    stray = {
        site: " ".join(reason.split())[:90]
        for site, reason in found.items()
        if reason not in registered
    }

    # Assert
    assert not stray, f"{len(stray)} parked marker(s) sit in no ratcheted register:\n" + "\n".join(
        f"  {site}: {reason}" for site, reason in sorted(stray.items())
    )


def test_every_censused_marker_parks_exactly_one_collected_test(
    registers: tuple[Register, ...], tmp_path: Path
) -> None:
    """One census id is one parked TEST — asked of pytest's collection, not of the source.

    The census counts marker call sites. Where one site marks many tests — a
    class, a module, a shared name, a parametrized test — one banked id would
    stand for all of them, and adding a test under it would grow the parked
    population with the id set unchanged. The census refuses those shapes from
    the source; this asks pytest itself, so it also catches what the census does
    not try to read (a parametrized fixture the test requests, a
    ``pytest_generate_tests`` hook, parametrization a class inherits from its
    base) and a census entry that collects to no test at all.

    Arrange: the census's entries and the test files that hold them.
    Act:     collect those files (no addopts, so no marker deselection) and count
             the collected tests carrying each literal xfail / skip reason.
    Assert:  every reason parks exactly as many tests as census ids carry it.
    """
    # Arrange
    census = next(register for register in registers if register.name == "test_tree_parked_markers")
    expected = Counter(census.entries.values())
    assert expected, "the census holds no entry - there is nothing to count"

    # Act
    collected: Counter[str] = Counter()
    for project, files in _files_by_project(census.entries).items():
        collected.update(_collected_parked_reasons(project, files, tmp_path))

    # Assert
    wrong = {
        " ".join(reason.split())[:90]: (collected[reason], ids)
        for reason, ids in expected.items()
        if collected[reason] != ids
    }
    assert not wrong, "census entries parking other than one collected test each:\n" + "\n".join(
        f"  {reason}: {tests} collected test(s) for {ids} census id(s)"
        for reason, (tests, ids) in sorted(wrong.items())
    )


def test_every_registered_cell_rederivation_difference_sits_in_a_ratcheted_register(
    registers: tuple[Register, ...],
) -> None:
    """A ``known_difference`` strict-xfails its cell — the same parked finding, in TOML.

    ``test_cell_rederivation.py`` builds the mark from the data file with an
    f-string, so no source scan can read its reason; the file itself is the
    register and is read here directly.

    Arrange: the cell ids carrying a non-blank ``known_difference``.
    Act:     drop those some loaded register holds.
    Assert:  none is left.
    """
    # Arrange
    raw = tomllib.loads(
        (REPO_ROOT / "tests" / "conformance" / "cell_rederivation.toml").read_text(encoding="utf-8")
    )
    parked_cells = {str(cell["id"]) for cell in raw["cell"] if cell.get("known_difference")}
    assert parked_cells, "no known_difference found - the read is broken, not the register"

    # Act
    stray = parked_cells - {key for register in registers for key in register.entries}

    # Assert
    assert not stray, f"cell_rederivation known_difference outside every register: {sorted(stray)}"


def test_the_marker_census_refuses_nothing_in_the_real_test_trees(
    registers: tuple[Register, ...],
) -> None:
    """Every xfail and unconditional skip in the trees is in a form the census can count.

    A non-strict xfail, a computed reason outside a declared register site, a
    bare ``@pytest.mark.xfail`` or an unguarded ``pytest.skip()`` cannot be
    counted or owned, so the census fails closed on it rather than skipping it.

    Arrange: the registers ``load_registers`` returns.
    Act:     collect what each one's reader refused to admit.
    Assert:  nothing.
    """
    # Arrange / Act
    refused = {register.source: register.refused for register in registers if register.refused}

    # Assert
    assert not refused, "markers the census cannot admit:\n" + "\n".join(
        f"  {source}:\n    " + "\n    ".join(items) for source, items in refused.items()
    )


def test_every_declared_marker_site_names_a_register_that_is_loaded(
    registers: tuple[Register, ...],
) -> None:
    """A computed-reason xfail is exempt only because a register drives it.

    Arrange: the declared dynamic sites and the loaded register names.
    Act:     find sites whose register is not loaded.
    Assert:  none — otherwise the exemption points at nothing.
    """
    # Arrange
    loaded = {register.name for register in registers}

    # Act
    dangling = {
        site: name for site, name in parked.DYNAMIC_MARKER_SITES.items() if name not in loaded
    }

    # Assert
    assert parked.DYNAMIC_MARKER_SITES, "no declared sites - the oracle register alone needs one"
    assert not dangling, f"declared marker sites naming no loaded register: {dangling}"


# ---------------------------------------------------------------------------
# The mechanism, driven synthetically — the gate watched failing
# ---------------------------------------------------------------------------


def _register(entries: dict[str, str]) -> tuple[Register, ...]:
    return (Register(name="synthetic", source="synthetic register", entries=entries),)


_OWNED = "OWNER: P9.99. a synthetic parked finding"
#: The plan bullets the synthetic legs treat as open.
_OPEN = frozenset({"P9.99"})


def test_an_entry_outside_the_baseline_fails_the_gate() -> None:
    """A ninth disagreement, with a perfectly good reason and owner, still fails.

    This is the whole point of P5.41: the register grew 4 -> 11 in one batch and
    every entry was well written. Quality of the reason is not the constraint —
    membership is.

    Arrange: a register holding one more entry than the baseline admits.
    Act:     run the gate.
    Assert:  it fails, and says the entry is new.
    """
    # Arrange
    registers = _register({"ORC-001": _OWNED, "ORC-999": _OWNED})
    baseline = {"synthetic": {"ORC-001": "P9.99"}}

    # Act
    code, report = check(registers, baseline, _OPEN)

    # Assert
    assert code == 1
    assert "NEW PARKED FINDING" in report
    assert "ORC-999" in report
    assert "ORC-001" not in report.split("NEW PARKED FINDING")[1]


def test_an_entry_naming_no_plan_bullet_fails_the_gate() -> None:
    """Requirement (c), watched failing — remove the owner and the gate fires.

    Arrange: a baselined entry whose reason names no bullet.
    Act:     run the gate.
    Assert:  it fails on ownership, not on membership.
    """
    # Arrange
    registers = _register({"ORC-001": "a reason with no owning bullet at all"})
    baseline = {"synthetic": {"ORC-001": "P9.99"}}

    # Act
    code, report = check(registers, baseline, _OPEN)

    # Assert
    assert code == 1
    assert "NO OWNING BULLET" in report
    assert "NEW PARKED FINDING" not in report


def test_an_entry_owned_by_a_closed_bullet_fails_the_gate() -> None:
    """Requirement (d), watched failing — an owner the plan no longer holds open.

    The shape is a real one: until 9c5fd0a6 (2026-11-24) pruned them,
    ``scripts/parked_registers_baseline.json`` mapped seven oracle ids, ORC-257
    among them, to P1.330 — a bullet that had closed and been pruned from the
    plan. Had any of those entries stayed in the register, its token would still
    have parsed, and only this condition says it owns nothing.

    Arrange: a baselined entry owned by P1.330, with only P9.99 open.
    Act:     run the gate.
    Assert:  it fails on the closed owner, naming the entry and the bullet, and
             on nothing else.
    """
    # Arrange
    registers = _register({"ORC-257": "OWNER: P1.330. a finding whose bullet closed"})
    baseline = {"synthetic": {"ORC-257": "P1.330"}}

    # Act
    code, report = check(registers, baseline, _OPEN)

    # Assert
    assert code == 1
    assert "OWNER NOT OPEN" in report
    assert "ORC-257" in report and "P1.330" in report
    assert "NO OWNING BULLET" not in report and "NEW PARKED FINDING" not in report


def test_a_closed_bullet_named_after_an_open_owner_fails_the_gate() -> None:
    """Requirement (d) reads every ``OWNER:`` token, not only the owning first one.

    The first token is the entry's owner — it is what the baseline banks — but a
    second token naming a closed bullet still reads as an owner to anyone who
    greps for one. A closed bullet cited as history is written as prose.

    Arrange: a baselined entry owned by open P9.99 that also carries a token for
             P1.330, which closed and was pruned.
    Act:     run the gate.
    Assert:  it fails on the closed token, naming P1.330, and on nothing else.
    """
    # Arrange
    registers = _register({"ORC-257": "OWNER: P9.99. a finding; was OWNER: P1.330"})
    baseline = {"synthetic": {"ORC-257": "P9.99"}}

    # Act
    code, report = check(registers, baseline, _OPEN)

    # Assert
    assert code == 1, report
    assert "OWNER NOT OPEN" in report and "P1.330" in report
    assert "NO OWNING BULLET" not in report and "NEW PARKED FINDING" not in report


def test_the_open_owner_condition_does_not_fire_on_an_open_bullet() -> None:
    """The mirror of (d): the same entry passes once its bullet is open.

    Arrange: the entry above, with P1.330 open.
    Act:     run the gate.
    Assert:  it passes.
    """
    # Arrange
    registers = _register({"ORC-257": "OWNER: P1.330. a finding whose bullet is open"})
    baseline = {"synthetic": {"ORC-257": "P1.330"}}

    # Act
    code, report = check(registers, baseline, frozenset({"P1.330"}))

    # Assert
    assert code == 0, report


def test_a_removed_entry_passes_the_gate_and_asks_to_be_pruned() -> None:
    """Removals are FREE — fixing the defect is the outcome, not a regression.

    Arrange: a baseline holding an entry the register has dropped.
    Act:     run the gate.
    Assert:  it passes, and points at ``--update-baseline``.
    """
    # Arrange
    registers = _register({"ORC-001": _OWNED})
    baseline = {"synthetic": {"ORC-001": "P9.99", "ORC-002": "P9.99"}}

    # Act
    code, report = check(registers, baseline, _OPEN)

    # Assert
    assert code == 0, report
    assert "IMPROVED" in report
    assert "ORC-002" in report


def test_a_register_that_lost_its_baseline_block_fails_the_gate() -> None:
    """Deleting the ratchet's own data is not a way to pass it.

    The failure mode this closes is the one ``.claude/LESSONS.md`` B8 records in
    a different shape: a gate satisfiable by removing the thing it measures.

    Arrange: a baseline with no block for the register.
    Act:     run the gate.
    Assert:  it fails structurally.
    """
    # Arrange / Act
    code, report = check(_register({"ORC-001": _OWNED}), {}, _OPEN)

    # Assert
    assert code == 1
    assert "STRUCTURE" in report


def test_a_baseline_block_with_no_register_behind_it_fails_the_gate() -> None:
    """The mirror: renaming a register away silently takes its ratchet with it.

    Arrange: a baseline naming a register ``load_registers`` no longer returns.
    Act:     run the gate.
    Assert:  it fails structurally and names the orphan.
    """
    # Arrange
    baseline = {"synthetic": {"ORC-001": "P9.99"}, "deleted_register": {"X-1": "P9.99"}}

    # Act
    code, report = check(_register({"ORC-001": _OWNED}), baseline, _OPEN)

    # Assert
    assert code == 1
    assert "deleted_register" in report


# ---------------------------------------------------------------------------
# The marker census, driven synthetically — every way it fails closed
# ---------------------------------------------------------------------------


def _census(source: str, *, path: str = "tests/test_x.py", sites=None) -> Register:
    return parked.census_markers(
        {path: textwrap.dedent(source)},
        dynamic_sites={} if sites is None else sites,
    )


def test_a_literal_strict_xfail_is_censused_under_its_test_qualname() -> None:
    """The census id is ``<relpath>::<qualname>`` and the entry carries the reason.

    Arrange: a strict xfail with a literal reason on a method of a test class.
    Act:     census the source.
    Assert:  one entry, under the method's qualname, holding the reason verbatim.
    """
    # Arrange
    source = """
        import pytest

        class TestGap:
            @pytest.mark.xfail(strict=True, reason="OWNER: P9.99. a parked gap")
            def test_it(self):
                pass
    """

    # Act
    register = _census(source)

    # Assert
    assert register.entries == {"tests/test_x.py::TestGap::test_it": "OWNER: P9.99. a parked gap"}
    assert register.refused == ()


def test_an_unconditional_skip_is_not_a_way_around_the_census() -> None:
    """A skip never runs, so it is weaker than a strict xfail and counted the same way.

    Measured shape: ``tests/unit/test_hierarchy.py`` parks a truth-table row as
    ``pytest.param(..., marks=pytest.mark.skip(reason=...))``. Were only xfails
    counted, rewriting any parked finding into that shape would pass every gate.

    Arrange: a skip decorator and a skip mark on one ``pytest.param``.
    Act:     census the source.
    Assert:  both are entries — the param one keyed by its first literal value.
    """
    # Arrange
    source = """
        import pytest

        @pytest.mark.skip(reason="OWNER: P9.99. blocked")
        def test_whole():
            pass

        @pytest.mark.parametrize("case", [
            pytest.param("7_row", marks=pytest.mark.skip(reason="OWNER: P9.98. undecided")),
            "8_row",
        ])
        def test_table(case):
            pass
    """

    # Act
    register = _census(source)

    # Assert
    assert register.entries == {
        "tests/test_x.py::test_whole": "OWNER: P9.99. blocked",
        "tests/test_x.py::test_table[7_row]": "OWNER: P9.98. undecided",
    }


@pytest.mark.parametrize(
    ("source", "complaint"),
    [
        pytest.param(
            """
            @pytest.mark.xfail(reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "strict=True",
            id="xfail-with-no-strict",
        ),
        pytest.param(
            """
            @pytest.mark.xfail(strict=False, reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "strict=True",
            id="xfail-strict-false",
        ),
        pytest.param(
            """
            WHY = "OWNER: P9.99. x"
            @pytest.mark.xfail(strict=True, reason=f"{WHY}")
            def test_a(): pass
            """,
            "literal",
            id="computed-reason-outside-a-declared-site",
        ),
        pytest.param(
            """
            @pytest.mark.xfail
            def test_a(): pass
            """,
            "bare",
            id="bare-xfail-marker",
        ),
        pytest.param(
            """
            @pytest.mark.skip
            def test_a(): pass
            """,
            "bare",
            id="bare-skip-marker",
        ),
        pytest.param(
            """
            def test_a():
                pytest.skip("OWNER: P9.99. x")
            """,
            "unguarded",
            id="unguarded-imperative-skip",
        ),
        pytest.param(
            """
            def test_a(x):
                if x:
                    y = 1
                pytest.skip("OWNER: P9.99. x")
            """,
            "unguarded",
            id="skip-after-an-if-that-does-not-exit",
        ),
        pytest.param(
            """
            def test_a(x):
                pytest.skip("OWNER: P9.99. x")
                if x:
                    return
            """,
            "unguarded",
            id="skip-before-the-early-exit",
        ),
        pytest.param(
            """
            @pytest.mark.xfail(strict=True, run=False, reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "never runs",
            id="strict-xfail-that-never-runs",
        ),
        pytest.param(
            """
            def test_a():
                if True:
                    pytest.xfail("OWNER: P9.99. x")
            """,
            "pytest.xfail",
            id="imperative-xfail",
        ),
        pytest.param(
            """
            @pytest.mark.skipif(True, reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "skipif",
            id="skipif-on-a-constant",
        ),
        pytest.param(
            """
            @pytest.mark.parametrize("c", [
                pytest.param(1, 2, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. a")),
                pytest.param(1, 3, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. b")),
            ])
            def test_a(c): pass
            """,
            "share the id",
            id="two-markers-one-id",
        ),
        # -- one literal mark, many parked tests: the id would stand for all of them --
        pytest.param(
            """
            @pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")
            class TestA:
                def test_a(self): pass
                def test_b(self): pass
            """,
            "marks a class",
            id="class-decorator-mark",
        ),
        pytest.param(
            """
            pytestmark = pytest.mark.skip(reason="OWNER: P9.99. x")
            def test_a(): pass
            def test_b(): pass
            """,
            "bound to a name",
            id="module-pytestmark",
        ),
        pytest.param(
            """
            parked = pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")
            @parked
            def test_a(): pass
            @parked
            def test_b(): pass
            """,
            "bound to a name",
            id="mark-bound-to-a-name-and-reused",
        ),
        pytest.param(
            """
            @pytest.mark.parametrize("c", [
                pytest.param(i, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x"))
                for i in range(3)
            ])
            def test_a(c): pass
            """,
            "loop or comprehension",
            id="literal-mark-built-in-a-comprehension",
        ),
        pytest.param(
            """
            @pytest.mark.parametrize("c", [1, 2])
            @pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")
            def test_a(c): pass
            """,
            "is parametrized",
            id="mark-on-a-parametrized-test",
        ),
        pytest.param(
            """
            CASES = [
                pytest.param(1, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")),
            ]
            @pytest.mark.parametrize("c", CASES)
            def test_a(c): pass
            @pytest.mark.parametrize("c", CASES)
            def test_b(c): pass
            """,
            "bound to a name",
            id="param-in-a-shared-list",
        ),
        pytest.param(
            """
            def _cases():
                return [
                    pytest.param(1, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")),
                ]
            @pytest.mark.parametrize("c", _cases())
            def test_a(c): pass
            """,
            "function body",
            id="param-built-in-a-helper",
        ),
        pytest.param(
            """
            def _make():
                @pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")
                def test(): pass
                return test
            test_a = _make()
            test_b = _make()
            """,
            "inside a function",
            id="test-built-by-a-factory",
        ),
        pytest.param(
            """
            @pytest.mark.parametrize("regime", ["crr", "b31"])
            @pytest.mark.parametrize("c", [
                pytest.param(1, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")),
            ])
            def test_a(regime, c): pass
            """,
            "more than once",
            id="param-mark-under-stacked-parametrize",
        ),
        pytest.param(
            """
            @pytest.mark.parametrize("regime", ["crr", "b31"])
            class TestA:
                @pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")
                def test_a(self, regime): pass
            """,
            "class is parametrized",
            id="mark-in-a-parametrized-class",
        ),
        pytest.param(
            """
            class TestBase:
                @pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x")
                def test_a(self): pass
            class TestCrr(TestBase): pass
            """,
            "inherited",
            id="mark-in-an-inherited-class",
        ),
        pytest.param(
            """
            @pytest.mark.parametrize(
                "c",
                [pytest.param(1, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x"))],
            )
            class TestA:
                def test_a(self, c): pass
                def test_b(self, c): pass
            """,
            "marks a class",
            id="param-mark-in-a-class-parametrize",
        ),
        # -- an aliased pytest import: the census resolves the binding, never the spelling --
        pytest.param(
            """
            import pytest as _pytest
            def test_a():
                _pytest.xfail("no owner, never XPASSes")
            """,
            "pytest.xfail",
            id="aliased-imperative-xfail",
        ),
        pytest.param(
            """
            from pytest import skip
            def test_a():
                skip("OWNER: P9.99. x")
            """,
            "unguarded",
            id="from-imported-unguarded-skip",
        ),
        pytest.param(
            """
            from pytest import xfail as park
            def test_a():
                park("OWNER: P9.99. x")
            """,
            "pytest.xfail",
            id="renamed-imperative-xfail",
        ),
        pytest.param(
            """
            from pytest import mark as m
            @m.xfail(reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "strict=True",
            id="from-imported-mark-alias",
        ),
        pytest.param(
            """
            mark = pytest.mark
            @mark.xfail(reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "strict=True",
            id="mark-namespace-re-bound-to-a-name",
        ),
        pytest.param(
            """
            from pytest import param as case
            @pytest.mark.parametrize("c", [
                case(i, marks=pytest.mark.xfail(strict=True, reason="OWNER: P9.99. x"))
                for i in range(2)
            ])
            def test_a(c): pass
            """,
            "loop or comprehension",
            id="from-imported-param-in-a-comprehension",
        ),
        # -- a skipif whose condition is a fixed literal is an unconditional skip --
        pytest.param(
            """
            @pytest.mark.skipif(reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "no condition",
            id="skipif-with-no-condition",
        ),
        pytest.param(
            """
            @pytest.mark.skipif("True", reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "fixed true",
            id="skipif-on-a-constant-string",
        ),
        pytest.param(
            """
            PARKED = True
            @pytest.mark.skipif(PARKED, reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "fixed true",
            id="skipif-on-a-module-constant",
        ),
        pytest.param(
            """
            sk = pytest.mark.skipif
            @sk(True, reason="OWNER: P9.99. x")
            def test_a(): pass
            """,
            "fixed true",
            id="skipif-re-bound-to-a-name",
        ),
    ],
)
def test_a_marker_the_census_cannot_count_fails_closed(source: str, complaint: str) -> None:
    """Every shape that would let a parked finding escape the count is REFUSED, not skipped.

    Three families. A marker the census cannot read (no strict, a computed
    reason, a bare or imperative form). A literal mark that would park MORE THAN
    ONE test under one id — the census counts call sites, so a mark on a class,
    a module, a shared name, a parametrized test or a generated param would let
    the parked population grow while the banked id set stood still. And a pytest
    import under another name, which must resolve to the same refusal as the
    plain spelling.

    Arrange: one source holding one unadmittable marker.
    Act:     census it, then run the gate over the result.
    Assert:  the census refuses it with a reason naming the shape, and the gate fails.
    """
    # Arrange / Act
    register = _census("import pytest\n" + textwrap.dedent(source))
    code, report = check(
        (register,), {register.name: dict.fromkeys(register.entries, "P9.99")}, _OPEN
    )

    # Assert
    assert len(register.refused) == 1, register.refused
    assert complaint in register.refused[0]
    assert code == 1
    assert "CANNOT CENSUS" in report


def test_a_guarded_skip_and_a_conditional_skipif_are_not_parked_findings() -> None:
    """Environment skips are not findings — only an UNCONDITIONAL skip parks one.

    Arrange: an imperative skip under an ``if`` and a ``skipif`` on a real condition.
    Act:     census the source.
    Assert:  no entry and no refusal.
    """
    # Arrange
    source = """
        import sys
        import pytest

        try:
            import xlsxwriter  # noqa: F401
            HAVE_XLSX = True
        except ImportError:
            HAVE_XLSX = False

        @pytest.mark.skipif(sys.platform == "win32", reason="posix only")
        def test_a(tmp_path):
            if not tmp_path.exists():
                pytest.skip("needs a scratch directory")

        @pytest.mark.skipif("sys.platform == 'win32'", reason="pytest evaluates the string")
        def test_b():
            with pytest.raises(pytest.skip.Exception):
                raise pytest.skip.Exception("an exception class, not a skip")

        @pytest.mark.skipif(not HAVE_XLSX, reason="needs xlsxwriter")
        def test_c():
            pass
    """

    # Act
    register = _census(source)

    # Assert
    assert register.entries == {}
    assert register.refused == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            def newest(pattern):
                path = find(pattern)
                if path is None:
                    pytest.skip("no file matches")
                return path
            """,
            id="skip-nested-under-the-if",
        ),
        pytest.param(
            """
            def newest(pattern):
                path = find(pattern)
                if path is not None:
                    return path
                message = f"no {pattern}"
                if os.environ.get("REQUIRED"):
                    pytest.fail(message)
                pytest.skip(message)
            """,
            id="skip-after-an-early-return",
        ),
        pytest.param(
            """
            def newest(pattern):
                path = find(pattern)
                if path is None:
                    pass
                else:
                    raise LookupError(path)
                pytest.skip("no file matches")
            """,
            id="skip-after-an-else-that-raises",
        ),
    ],
)
def test_a_skip_after_an_early_exit_is_guarded_like_one_under_the_if(source: str) -> None:
    """``if c: return`` then ``pytest.skip()`` IS ``if not c: pytest.skip()``.

    Measured shape: ``tests/contracts/_bank_files.py::newest_bank_file`` skips when
    the Bank's file is absent, written as an early return then a skip. The census
    read only enclosing ``if``/loop nodes as guards, so it refused that spelling
    while admitting the nested one it is equivalent to.

    Arrange: the same environment skip in three spellings — nested under the
             ``if``, after an ``if`` that returns, after an ``else`` that raises.
    Act:     census each.
    Assert:  every spelling is admitted as an environment skip: no entry, no refusal.
    """
    # Arrange / Act
    register = _census("import os\nimport pytest\n" + textwrap.dedent(source))

    # Assert
    assert register.entries == {}
    assert register.refused == ()


def test_an_aliased_pytest_import_is_censused_under_the_same_rules() -> None:
    """``import pytest as X`` and ``from pytest import mark, param`` are resolved, not missed.

    Measured precedent: ``tests/acceptance/crr/test_p2_17_crr_payroll_loan_35pct_rw.py``
    imports ``pytest as _pytest`` (for ``approx``). A census matching the spelling
    ``pytest.mark`` would read a mark written through that name as no mark at all.

    Arrange: a strict xfail through ``from pytest import mark``, and a skip on one
             ``pytest.param`` written through ``_pytest`` and ``param as case``.
    Act:     census the source.
    Assert:  both are entries under the usual ids, and nothing is refused.
    """
    # Arrange
    source = """
        import pytest as _pytest
        from pytest import mark, param as case

        @mark.xfail(strict=True, reason="OWNER: P9.99. aliased mark")
        def test_a():
            pass

        @_pytest.mark.parametrize("c", [
            case("one", marks=_pytest.mark.skip(reason="OWNER: P9.98. aliased skip")),
            "two",
        ])
        def test_b(c):
            assert c == _pytest.approx(c)
    """

    # Act
    register = _census(source)

    # Assert
    assert register.entries == {
        "tests/test_x.py::test_a": "OWNER: P9.99. aliased mark",
        "tests/test_x.py::test_b[one]": "OWNER: P9.98. aliased skip",
    }
    assert register.refused == ()


def test_the_independent_scan_resolves_an_aliased_pytest_import() -> None:
    """The second scan must not share the census's old blind spot on aliases.

    Arrange: a literal skip written through ``from pytest import mark as m`` and an
             imperative ``xfail`` written through ``import pytest as _pytest``.
    Act:     run the contract's own scan over the source.
    Assert:  it reads both reasons.
    """
    # Arrange
    source = textwrap.dedent(
        """
        import pytest as _pytest
        from pytest import mark as m

        @m.skip(reason="OWNER: P9.99. aliased")
        def test_a():
            _pytest.xfail("imperative, never XPASSes")
        """
    )

    # Act
    reasons = sorted(_marker_reasons(source).values())

    # Assert
    assert reasons == ["OWNER: P9.99. aliased", "imperative, never XPASSes"]


def test_a_computed_reason_at_a_declared_register_site_is_left_to_that_register() -> None:
    """The oracle and conformance registers build their marks; the register is the record.

    Arrange: an f-string xfail inside a helper declared as a register site.
    Act:     census the source.
    Assert:  neither an entry (its register holds it) nor a refusal.
    """
    # Arrange
    source = """
        import pytest

        def _params(register):
            return [
                pytest.param(k, marks=pytest.mark.xfail(strict=True, reason=f"{v}"))
                for k, v in register.items()
            ]
    """

    # Act
    register = _census(source, sites={"tests/test_x.py::_params": "synthetic"})

    # Assert
    assert register.entries == {}
    assert register.refused == ()


def test_a_declared_register_site_that_no_longer_marks_anything_fails_closed() -> None:
    """A stale exemption is slack: a later computed reason there would pass unread.

    Arrange: a declared site whose helper no longer builds any xfail.
    Act:     census the source.
    Assert:  the census refuses the stale declaration.
    """
    # Arrange
    source = """
        def _params(register):
            return list(register)
    """

    # Act
    register = _census(source, sites={"tests/test_x.py::_params": "synthetic"})

    # Assert
    assert len(register.refused) == 1
    assert "tests/test_x.py::_params" in register.refused[0]


def test_a_register_that_is_not_a_literal_fails_closed() -> None:
    """A register read by static parse must BE a literal, or the read cannot count it.

    Arrange: a module whose register is built by a comprehension.
    Act:     read it statically.
    Assert:  no entries, and a refusal naming the register.
    """
    # Arrange
    source = "KNOWN: dict[str, str] = {k: 'why' for k in ('a', 'b')}\n"

    # Act
    entries, refused = parked.read_literal_mapping(source, "KNOWN")

    # Assert
    assert entries == {}
    assert len(refused) == 1
    assert "KNOWN" in refused[0]


def test_a_literal_register_keyed_on_tuples_reads_under_slash_joined_ids() -> None:
    """The rwa-filer register keys on ``(version, issue, rule)``; the id joins them."""
    # Arrange
    source = "KNOWN = {('v4.1.1', 'PI-01', 'boe_b1'): 'OWNER: P9.99. a'}\n"

    # Act
    entries, refused = parked.read_literal_mapping(source, "KNOWN")

    # Assert
    assert entries == {"v4.1.1/PI-01/boe_b1": "OWNER: P9.99. a"}
    assert refused == ()


# ---------------------------------------------------------------------------
# The owner grammar
# ---------------------------------------------------------------------------


def test_a_historical_bullet_reference_is_not_an_owner() -> None:
    """The grammar is a token, not a bare P-code anywhere in the prose.

    Measured on the real register: ``_ART_154_4A_B_SCOPE`` in
    ``tests/oracle/test_oracle.py`` says "Since P1.319, engine/irb/adjustments.py
    gates on the first two and not the third" — a reference to the bullet that
    NARROWED the gate, not an owner for what is left. A bare-regex gate would
    have passed the one entry whose ownership was hardest to establish.

    Arrange: two reasons, one citing a bullet historically and one owning it.
    Act:     parse each.
    Assert:  only the token counts.
    """
    # Arrange / Act / Assert
    assert owner_of("Since P1.319, the gate was narrowed to two limbs.") is None
    assert owner_of("OWNER: P1.337. Since P1.319, the gate was narrowed.") == "P1.337"


def test_the_first_owner_token_wins() -> None:
    """A second token does not dilute who is responsible; (d) still holds it open."""
    assert owner_of("OWNER: P1.330. Related to OWNER: P1.337 and P1.303.") == "P1.330"


# ---------------------------------------------------------------------------
# The set arithmetic
# ---------------------------------------------------------------------------


def test_the_diff_reports_both_directions_and_takes_no_view() -> None:
    """``diff`` is direction-neutral; the CALLER decides which way is a failure.

    Keeping the asymmetry in one place — the caller — is why one mechanism can
    serve a shrink-only register and the supervisory register's two-way one.
    """
    movement = diff(["a", "b", "c"], ["b", "c", "d"])

    assert movement.added == ("a",)
    assert movement.removed == ("d",)
    assert movement.held == ("b", "c")
    assert movement.moved is True


def test_a_register_that_grew_by_one_and_shrank_by_one_has_moved() -> None:
    """The accumulator is the id SET, never a count (`.claude/LESSONS.md` B8).

    A count-based ratchet reads this as flat and banks a fresh capital
    understatement in exchange for a fix somewhere else.
    """
    movement = diff(["a", "x"], ["a", "b"])

    assert movement.added == ("x",)
    assert movement.removed == ("b",)


def test_the_diff_is_generic_over_the_id_type() -> None:
    """The supervisory register keys on a NamedTuple, the declared ones on str.

    85 rule ids appear under both regimes there, so its key must carry the
    regime. The mechanism must not assume a string, or it can only serve half
    the registers it was extracted to serve.
    """
    movement = diff([("b31", "r1"), ("crr", "r1")], [("crr", "r1")])

    assert movement.added == (("b31", "r1"),)
    assert movement.removed == ()


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


#: The pytest callables whose literal reason parks a finding, and whether the
#: reason may be passed positionally (an xfail MARK's first positional is its
#: condition, not its reason).
_PARKING_CALLS = {"pytest.mark.xfail": False, "pytest.mark.skip": True, "pytest.xfail": True}

#: Run in a fresh interpreter: collect the files named on the command line with
#: the ini ``addopts`` cleared (no xdist, no ``-m`` deselection) and write every
#: ``(test node id, literal xfail/skip reason)`` the collected tests carry —
#: from the test, its class, its module and its param alike.
_COLLECT_PARKED_REASONS = """
import json
import sys

import pytest


class _ParkedReasons:
    def __init__(self):
        self.found = set()

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, items):
        for item in items:
            for mark in item.iter_markers():
                if mark.name not in ("xfail", "skip"):
                    continue
                reason = mark.kwargs.get("reason")
                if reason is None and mark.name == "skip" and mark.args:
                    reason = mark.args[0]
                if isinstance(reason, str):
                    self.found.add((item.nodeid, reason))


plugin = _ParkedReasons()
code = pytest.main(
    ["-o", "addopts=", "--collect-only", "-q", "-p", "no:cacheprovider", *sys.argv[2:]],
    plugins=[plugin],
)
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(sorted(plugin.found), handle)
sys.exit(int(code))
"""


def _literal_marker_reasons() -> dict[str, str]:
    """``{"<relpath>:<line>": reason}`` for every literal-reason parking call.

    Deliberately NOT the script's census: a flat ``ast.walk`` with its own alias
    resolution and no scope, guard or param handling, so a marker form the
    census's walk mis-reads still turns up here (`.claude/LESSONS.md` B3).
    """
    found: dict[str, str] = {}
    for tree in TEST_TREES:
        for path in sorted(tree.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "xfail" not in text and "skip" not in text:
                continue
            relpath = path.relative_to(REPO_ROOT).as_posix()
            found.update(
                {f"{relpath}:{line}": reason for line, reason in _marker_reasons(text).items()}
            )
    return found


def _marker_reasons(text: str) -> dict[int, str]:
    """``{line: reason}`` for every literal-reason xfail / skip mark or ``pytest.xfail()``."""
    module = ast.parse(text)
    names = _pytest_names(module)
    found: dict[int, str] = {}
    for node in ast.walk(module):
        if not isinstance(node, ast.Call):
            continue
        callee = _dotted(node.func, names)
        if callee not in _PARKING_CALLS:
            continue
        reason = next((kw.value for kw in node.keywords if kw.arg == "reason"), None)
        if reason is None and _PARKING_CALLS[callee] and node.args:
            reason = node.args[0]
        if isinstance(reason, ast.Constant) and isinstance(reason.value, str):
            found[node.lineno] = reason.value
    return found


def _pytest_names(module: ast.Module) -> dict[str, str]:
    """``{local name: what it is in pytest}`` — imports and plain re-bindings, anywhere."""
    names = {"pytest": "pytest"}
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            names.update({a.asname or a.name: "pytest" for a in node.names if a.name == "pytest"})
        elif isinstance(node, ast.ImportFrom) and node.module == "pytest" and not node.level:
            names.update({a.asname or a.name: f"pytest.{a.name}" for a in node.names})
    for node in ast.walk(module):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], _dotted(node.value, names)
            if isinstance(target, ast.Name) and value is not None:
                names[target.id] = value
    return names


def _dotted(node: ast.expr, names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value, names)
        return None if base is None else f"{base}.{node.attr}"
    return None


def _files_by_project(entries: dict[str, str]) -> dict[Path, list[str]]:
    """The files holding census ids, grouped by the project whose pytest config collects them."""
    grouped: dict[Path, set[str]] = {}
    for key in entries:
        relpath = key.split("::", 1)[0]
        if relpath.startswith("packages/"):
            member, _, inside = relpath.removeprefix("packages/").partition("/")
            grouped.setdefault(REPO_ROOT / "packages" / member, set()).add(inside)
        else:
            grouped.setdefault(REPO_ROOT, set()).add(relpath)
    return {project: sorted(files) for project, files in grouped.items()}


def _collected_parked_reasons(project: Path, files: list[str], tmp_path: Path) -> list[str]:
    """One literal xfail / skip reason per collected test carrying it, from a real collection."""
    out = tmp_path / f"{project.name}-parked.json"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _COLLECT_PARKED_REASONS, str(out), *files],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"collection failed:\n{result.stdout[-4000:]}{result.stderr}"
    return [reason for _node_id, reason in json.loads(out.read_text(encoding="utf-8"))]
