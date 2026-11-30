"""
Table-key census — which regulatory table keys does the fixture estate actually reach?

Pipeline position:
    (not a pipeline stage) — a gate. Run by
    ``tests/contracts/test_table_key_census_ratchet.py`` against the committed
    baseline, and available standalone:

        uv run python scripts/check_table_key_census.py            # the census
        uv run python scripts/check_table_key_census.py --check    # the gate
        uv run python scripts/check_table_key_census.py --update-baseline

Key responsibilities:
- Run the census matrix (``check_template_cell_coverage.run_specs``: ``RUNS``
  plus the property corpus under both regimes) and count, per
  ``(site, key)`` id of ``rwa_calc.domain.table_keys``, how many rows the SA
  risk-weight ladder priced on that key at that site (``sa_rw_table_key``).
- Ratchet the REACHED id set so coverage cannot fall.
- Ratchet the UNREALISED set — ids no row of any run reaches — so a new one
  cannot appear unnoticed, and every banked one names its owner.

The gap this closes (IMPLEMENTATION_PLAN.md P5.42)
--------------------------------------------------
A regulatory table can carry a key whose activating INPUT VALUE no registered
portfolio holds. The cells are populated, the rules pass, every branch-census
limb is reached — and a wrong value at that key ships. CRR Art. 121(1) Table 5
did exactly that: every registered unrated institution had a null
``cp_sovereign_cqs``, so three wrong weights went out through a ~9,600-test
estate that could not see them (P1.316). ``scripts/check_branch_census.py``
counts which LIMB a row takes; this counts which KEY of which TABLE the limb
read — the input-domain level beneath it.

What "reached" means, and why the engine says it
------------------------------------------------
An id is reached when a row of a census run carries it — the engine wrote it,
at the ladder limb that priced the row, after precedence, on an exact key match
on the column that limb reads (``engine/sa/table_key_provenance.py``), and no
later step replaced the row's whole weight without reading it. A defaulted row
(Art. 127), an Art. 140(2)(a) 150% target and an Art. 113(6) intragroup 0% row
read ``not_table_keyed``: a wrong cell under them cannot move their output, so
they must not bank a key as covered. The census never re-derives reachability
from inputs: a test-side predicate registry would restate the ladder's
precedence and drift with it (`.claude/LESSONS.md` B3). Each site's ``DEFAULT``
id is its residual, counted apart from its keys, so a null sovereign CQS never
reads as Table 5 CQS 3.

The two registers, and why they ratchet in opposite directions
--------------------------------------------------------------
Exactly as ``scripts/check_branch_census.py``, through the same shared set-diff
(``scripts/tolerated_findings.py``):

- **reached** is a COVERAGE population: a REMOVAL is a hard failure and
  ``--update-baseline`` refuses to make one. Additions must be banked.
- **unrealised** is a TOLERATED-FINDINGS population: an ADDITION is a hard
  failure and banking one is a hand edit carrying a reason and an
  ``OWNER: P<n>.<n>`` naming an open plan bullet. A removal (a key that became
  reached) is the outcome the register exists to provoke; it still fails until
  banked, so the next loss is visible.

Neither is a count (`.claude/LESSONS.md` B8): "150 keys reached" is satisfiable
by gaining an easy key while losing Table 5 CQS 2.

Failing loudly is load-bearing
------------------------------
A run that raises, or a short matrix, records every key its portfolios feed as
unrealised — so both are hard exits, never skips (the branch census's argument).

Exit codes:
    0 = census printed, or --check passed
    1 = --check found a regression, an unbanked change, or a failed run

References:
- IMPLEMENTATION_PLAN.md P5.42 — the input-domain census; P1.316 — the escape
- rwa_calc.domain.table_keys — the sites and ids being counted
- scripts/check_branch_census.py — the limb-level census this sits beneath
- scripts/tolerated_findings.py — the shared set-diff
- .claude/LESSONS.md B3, B5, B7, B8
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import polars as pl  # noqa: E402
from check_template_cell_coverage import EXPECTED_RUNS, run_specs  # noqa: E402
from tolerated_findings import diff  # noqa: E402

from rwa_calc.domain.table_keys import SA_RW_TABLE_KEY, TABLE_KEY_SITES  # noqa: E402
from rwa_calc.engine.pipeline import PipelineOrchestrator  # noqa: E402

if TYPE_CHECKING:
    from check_template_cell_coverage import RunSpec

BASELINE_PATH = REPO_ROOT / "scripts" / "table_key_census_baseline.json"

_BASELINE_COMMENT = (
    "Table-key census ratchet (scripts/check_table_key_census.py --check). Ids "
    "are <site>::<key> from rwa_calc.domain.table_keys: the SA site that priced "
    "a row and the exact table key it read there (DEFAULT = the site's residual). "
    "`reached` is a COVERAGE population: REMOVALS ARE A HARD FAILURE and "
    "--update-baseline refuses to make one. `unrealised` is a TOLERATED-FINDINGS "
    "population: ADDITIONS ARE A HARD FAILURE and must be hand-edited into this "
    "file with a reason and an OWNER, because a table key no registered "
    "portfolio reaches can carry a wrong value with every cell and rule green "
    "(IMPLEMENTATION_PLAN.md P5.42; the P1.316 escape)."
)


class Census(NamedTuple):
    """What the whole matrix reached, and what it never did."""

    #: Every ``<site>::<key>`` id a site declares, residuals included.
    declared: frozenset[str]
    #: Ids at least one row of at least one run carries. The accumulator.
    reached: frozenset[str]
    #: Row counts per id, summed across runs — reported, never gated.
    counts: dict[str, int]
    runs: int

    @property
    def unrealised(self) -> frozenset[str]:
        """Declared ids no row reached — the finding."""
        return self.declared - self.reached


def declared_ids() -> frozenset[str]:
    """Every id the sites declare — the census population, off the registry."""
    return frozenset(table_id for site in TABLE_KEY_SITES for table_id in site.ids)


def reached_counts(frame: pl.DataFrame) -> dict[str, int]:
    """Row counts per declared id in one results frame; absent column -> nothing.

    The census's whole realisation rule, factored out so it is testable on a
    frame the engine produced. Only declared ids count: ``not_table_keyed`` and
    a null (the ladder did not run for the row) are not table keys.
    """
    if SA_RW_TABLE_KEY not in frame.columns:
        return {}
    declared = declared_ids()
    tally = frame[SA_RW_TABLE_KEY].cast(pl.String).drop_nulls().value_counts()
    return {
        str(row[SA_RW_TABLE_KEY]): int(row["count"])
        for row in tally.iter_rows(named=True)
        if row[SA_RW_TABLE_KEY] in declared and row["count"]
    }


def census(limit: int | None = None) -> Census:
    """Run the matrix and accumulate which table keys the estate reaches.

    Raises:
        SystemExit: a run raised, or the matrix was short. Either makes keys
            look unrealised that are not, so neither may be absorbed.
    """
    specs = run_specs()[:limit] if limit else run_specs()
    counts: dict[str, int] = dict.fromkeys(declared_ids(), 0)

    for index, spec in enumerate(specs, start=1):
        sys.stderr.write(f"  [{index}/{len(specs)}] {spec.describe()} ...\n")
        frame = _results_or_exit(spec)
        for table_id, rows in reached_counts(frame).items():
            counts[table_id] += rows
        del frame
        gc.collect()

    _require_full_matrix(specs, limit)
    reached = frozenset(table_id for table_id, rows in counts.items() if rows)
    return Census(declared_ids(), reached, counts, len(specs))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run-level SA table-key census over the portfolio estate, two-way ratchet."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="ratchet against the baseline")
    mode.add_argument("--update-baseline", action="store_true", help="bank the current census")
    parser.add_argument("--limit", type=int, default=None, help="run only the first N runs")
    args = parser.parse_args(argv)

    result = census(limit=args.limit)

    if args.update_baseline:
        return _update_baseline(result)
    if args.check:
        return _check(result)

    _report(result)
    return 0


def load_baseline() -> tuple[list[str], dict[str, str]]:
    """The banked reached ids, and the banked unrealised ids mapped to their reasons."""
    if not BASELINE_PATH.exists():
        return [], {}
    payload = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    unrealised = {entry["id"]: entry["reason"] for entry in payload["unrealised"]}
    return list(payload["reached"]), unrealised


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _results_or_exit(spec: RunSpec) -> pl.DataFrame:
    """One run's provenance column, or a hard exit — a broken run is never a skip."""
    try:
        config = spec.build_config()
        outcome = PipelineOrchestrator().run_with_data(spec.build_bundle(), config)
        if SA_RW_TABLE_KEY not in outcome.results.collect_schema().names():
            return pl.DataFrame()
        return outcome.results.select(SA_RW_TABLE_KEY).collect()
    except Exception as exc:  # noqa: BLE001 — a broken run must not be absorbed
        sys.stderr.write(
            f"\nFAILED: {spec.describe()} raised {type(exc).__name__}: {exc}\n"
            "A run that produces no rows makes every key it feeds look unrealised, "
            "so this is a hard error rather than a skip.\n"
        )
        raise SystemExit(1) from exc


def _require_full_matrix(specs: list[RunSpec] | tuple[RunSpec, ...], limit: int | None) -> None:
    """Refuse a census over a short matrix; ``--limit`` is the explicit opt-out."""
    if limit is None and len(specs) != EXPECTED_RUNS:
        sys.stderr.write(
            f"\nFAILED: matrix ran {len(specs)} of {EXPECTED_RUNS} expected runs.\n"
            "A short matrix records every key its missing portfolios feed as unrealised.\n"
        )
        raise SystemExit(1)


def _report(result: Census) -> None:
    for site in TABLE_KEY_SITES:
        sys.stdout.write(
            f"\n{site.site}  ({site.pack}:{site.entry} on {site.column}; {site.citation})\n"
        )
        for table_id in site.ids:
            count = result.counts.get(table_id, 0)
            flag = "" if count else "   <-- UNREALISED: no row in the estate reaches this key"
            sys.stdout.write(f"  {table_id.split('::')[1]:<12} {count:>10,}{flag}\n")
    sys.stderr.write(
        f"\n{result.runs} runs | {len(result.reached)} of {len(result.declared)} "
        f"declared table keys reached | {len(result.unrealised)} unrealised\n"
    )


def _write_baseline(result: Census, reasons: dict[str, str]) -> None:
    """Bank the census, carrying every unrealised entry's written reason forward."""
    BASELINE_PATH.write_text(
        json.dumps(
            {
                "_comment": _BASELINE_COMMENT,
                "runs": result.runs,
                "reached_count": len(result.reached),
                "reached": sorted(result.reached),
                "unrealised_count": len(result.unrealised),
                "unrealised": [
                    {"id": table_id, "reason": reasons[table_id]}
                    for table_id in sorted(result.unrealised)
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _update_baseline(result: Census) -> int:
    banked_reached, banked_unrealised = load_baseline()
    lost = diff(result.reached, banked_reached).removed
    if lost:
        sys.stderr.write(
            "REFUSED: --update-baseline will not drop a reached table key.\n"
            + "".join(f"  gone: {i}\n" for i in lost)
            + "A key the estate stops reaching is coverage going backwards. Restore "
            "the coverage, or hand-edit the baseline so the loss is its own diff.\n"
        )
        return 1
    new = diff(result.unrealised, banked_unrealised).added
    if new:
        sys.stderr.write(
            "REFUSED: --update-baseline will not bank a NEW unrealised table key.\n"
            + "".join(f"  unrealised: {i}\n" for i in new)
            + "Register a portfolio that reaches it, or hand-edit the baseline with "
            "the reason it is tolerated and an OWNER: P<n>.<n>.\n"
        )
        return 1
    _write_baseline(result, banked_unrealised)
    sys.stderr.write(
        f"baseline banked: {len(result.reached)} reached, {len(result.unrealised)} unrealised\n"
    )
    return 0


def _check(result: Census) -> int:
    banked_reached, banked_unrealised = load_baseline()
    failed = False

    moved = diff(result.reached, banked_reached)
    if moved.removed:
        sys.stderr.write(
            f"REGRESSION: {len(moved.removed)} table key(s) the estate no longer reaches.\n"
            + "".join(f"  gone: {i}\n" for i in moved.removed)
            + "A portfolio stopped carrying the input value, or a ladder limb "
            "stopped firing. Both are findings — do not clear this by re-banking.\n\n"
        )
        failed = True
    if moved.added:
        sys.stderr.write(
            f"UNBANKED: {len(moved.added)} newly reached table key(s). Bank them:\n"
            + "".join(f"  new: {i}\n" for i in moved.added)
            + "  uv run python scripts/check_table_key_census.py --update-baseline\n\n"
        )
        failed = True

    unrealised_moved = diff(result.unrealised, banked_unrealised)
    if unrealised_moved.added:
        sys.stderr.write(
            f"UNREALISED: {len(unrealised_moved.added)} declared table key(s) no row "
            "reaches.\n"
            + "".join(f"  unrealised: {i}\n" for i in unrealised_moved.added)
            + "A wrong value at such a key ships with every cell and rule green. "
            "Register a portfolio that reaches it; banking is a hand edit with an OWNER.\n\n"
        )
        failed = True
    if unrealised_moved.removed:
        sys.stderr.write(
            f"IMPROVED: {len(unrealised_moved.removed)} table key(s) are now reached. "
            "Bank them:\n"
            + "".join(f"  reached: {i}\n" for i in unrealised_moved.removed)
            + "  uv run python scripts/check_table_key_census.py --update-baseline\n\n"
        )
        failed = True

    if failed:
        return 1
    sys.stderr.write(
        f"[OK] {len(result.reached)} reached / {len(result.unrealised)} unrealised == "
        f"baseline over {result.runs} runs\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
