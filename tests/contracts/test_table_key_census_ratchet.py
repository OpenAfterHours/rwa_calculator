"""
Table-key census gates (P5.42): a fast integrity test, a realisation test, a slow ratchet.

Mirrors ``tests/contracts/test_branch_census_ratchet.py`` deliberately — a census
banked into a baseline nobody re-measures is prose with extra steps.

- The INTEGRITY tests run in the dev loop with no pipeline run: the baseline
  partitions the declared ids exactly, and every unrealised id carries a reason
  and an ``OWNER:`` naming an OPEN plan bullet (`.claude/LESSONS.md` B7).
- The REALISATION tests run the P1.316 fixture, and the census matrix's own
  ``default-populations`` runs, through ``PipelineOrchestrator`` and apply the
  census's counting rule to the frame the ENGINE produced — never a hand-built
  frame, on which the reason would be typed in and could not fail.
- The RATCHET test re-runs the whole census matrix and is marked ``slow``, so it
  runs in its own CI job (``table-key-census``), whose wiring is asserted here.

References:
- scripts/check_table_key_census.py — the census and its two ratchets
- scripts/table_key_census_baseline.json — the banked population
- IMPLEMENTATION_PLAN.md P5.42 (the gate), P5.22 (Table 5 in RUNS), P1.316
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from scripts.check_parked_registers import read_open_bullets
from scripts.check_table_key_census import declared_ids, reached_counts
from scripts.check_template_cell_coverage import run_specs
from scripts.tolerated_findings import (
    STALE_OWNER_GUIDANCE,
    closed_owners,
    owner_of,
    stale_owners,
)
from tests.contracts._ci_workflow import gate_wiring_problems
from tests.fixtures.p1_316.p1_316 import (
    REPORTING_DATE_GUIDANCE,
    create_p1316_counterparties,
    create_p1316_facilities,
    create_p1316_facility_mappings,
    create_p1316_loans,
    create_p1316_ratings,
)
from tests.fixtures.raw_bundle import make_raw_bundle

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.table_keys import (
    B31_ART_115_1A_RGLA_UNRATED,
    B31_ART_116_1_PSE_UNRATED,
    CRR_ART_115_1A_RGLA_UNRATED,
    CRR_ART_116_1_PSE_UNRATED,
    CRR_ART_120_1_INSTITUTION,
    CRR_ART_121_1_INSTITUTION_UNRATED,
    NOT_TABLE_KEYED,
    SA_RW_TABLE_KEY,
    TableKeySite,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_table_key_census.py"
BASELINE_PATH = REPO_ROOT / "scripts" / "table_key_census_baseline.json"

REGENERATE = "  uv run python scripts/check_table_key_census.py --update-baseline"

#: The defaulted, unsecured, unrated PSE and RGLA rows of ``default-populations``.
_ART_127_DISCARDED_ROWS = ["DFP-LN-PSE-DEF", "DFP-LN-RGLA-DEF"]


def _baseline() -> dict[str, Any]:
    assert BASELINE_PATH.exists(), f"No table-key census baseline at {BASELINE_PATH}.\n{REGENERATE}"
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


class TestBaselineIntegrity:
    """Cheap checks that need no pipeline run — these belong in the dev loop."""

    def test_baseline_partitions_the_declared_ids_exactly(self) -> None:
        """Every declared id is banked exactly once, as reached or as unrealised.

        Arrange: the baseline and the registry. Act: partition the banked ids.
        Assert: reached and unrealised are disjoint and jointly exhaust declared.
        """
        # Arrange
        payload = _baseline()
        reached = set(payload["reached"])
        unrealised = {entry["id"] for entry in payload["unrealised"]}

        # Act
        overlap = sorted(reached & unrealised)
        unbanked = sorted(declared_ids() - (reached | unrealised))
        orphaned = sorted((reached | unrealised) - declared_ids())

        # Assert
        assert not overlap, f"id(s) banked as both reached and unrealised: {overlap}"
        assert not unbanked, f"{len(unbanked)} declared id(s) are under no ratchet: {unbanked}"
        assert not orphaned, f"{len(orphaned)} banked id(s) no site declares: {orphaned}"

    def test_counts_foot_to_the_lists(self) -> None:
        """A count that disagrees with its list means a bad hand edit."""
        payload = _baseline()
        reached: list[str] = payload["reached"]
        unrealised = [entry["id"] for entry in payload["unrealised"]]

        assert len(set(reached)) == len(reached), "duplicate id in reached"
        assert len(set(unrealised)) == len(unrealised), "duplicate id in unrealised"
        assert payload["reached_count"] == len(reached), f"reached_count is stale\n{REGENERATE}"
        assert payload["unrealised_count"] == len(unrealised), "unrealised_count is stale"

    def test_every_unrealised_key_carries_a_reason_and_an_owner(self) -> None:
        """An unrealised key with no reason or owner has only aged (B7)."""
        # Arrange
        unrealised: list[dict[str, str]] = _baseline()["unrealised"]

        # Act
        unreasoned = [e["id"] for e in unrealised if not str(e.get("reason", "")).strip()]
        unowned = [e["id"] for e in unrealised if owner_of(str(e.get("reason", ""))) is None]

        # Assert
        assert not unreasoned, f"unrealised id(s) with no reason: {unreasoned}"
        assert not unowned, f"unrealised id(s) naming no `OWNER: P<n>.<n>`: {unowned}"

    def test_every_owner_is_an_open_plan_bullet(self) -> None:
        """An owner the plan has closed or pruned owns nothing (P5.83)."""
        # Arrange
        reasons = {e["id"]: str(e.get("reason", "")) for e in _baseline()["unrealised"]}

        # Act
        open_ids = read_open_bullets()
        stale = stale_owners(reasons, open_ids)

        # Assert
        assert not stale, (
            f"{len(stale)} unrealised id(s) are owned by a closed plan bullet:\n  "
            + "\n  ".join(
                f"{key} ({', '.join(closed_owners(reasons[key], open_ids))})" for key in stale
            )
            + f"\n{STALE_OWNER_GUIDANCE}"
        )

    def test_every_table_5_key_is_under_the_ratchet(self) -> None:
        """The P1.316 escape's own table: each of its ids is banked one way or the other.

        Not "is unrealised" — that would redden on the fix (P5.22). The measured
        state at landing is in the baseline: every Table 5 CQS unrealised, only the
        Art. 121(2) residual reached.
        """
        payload = _baseline()
        banked = set(payload["reached"]) | {entry["id"] for entry in payload["unrealised"]}

        assert set(CRR_ART_121_1_INSTITUTION_UNRATED.ids) <= banked


class TestRealisation:
    """The census's counting rule, over a frame the engine produced."""

    @pytest.fixture(scope="class")
    def p1316_frame(self) -> pl.DataFrame:
        bundle = make_raw_bundle(
            counterparties=create_p1316_counterparties(),
            facilities=create_p1316_facilities(),
            loans=create_p1316_loans(),
            facility_mappings=create_p1316_facility_mappings(),
            ratings=create_p1316_ratings(),
            fx_rates=None,
        )
        config = CalculationConfig.crr(reporting_date=REPORTING_DATE_GUIDANCE)
        return PipelineOrchestrator().run_with_data(bundle, config).results.collect()

    def test_the_census_counts_table_5_where_the_ladder_read_it_and_nowhere_else(
        self, p1316_frame: pl.DataFrame
    ) -> None:
        """Arrange: the ten P1.316 legs. Act: the census's rule. Assert: the exact tally.

        SOV1 + TRADE5Y reach CQS 1, SOV4 CQS 4, SOV6 + TRADE5Y6 CQS 6, SOVNULL the
        Art. 121(2) residual; RATED is Table 3 CQS 2. SHORT and the two Art. 121(4)
        legs read no table, and ``not_table_keyed`` is never counted as a key.
        CQS 2 appears nowhere at the Table 5 site — the P1.316 shape exactly.
        """
        # Act
        counts = reached_counts(p1316_frame)

        # Assert
        table_5 = CRR_ART_121_1_INSTITUTION_UNRATED
        assert counts == {
            table_5.key_id(1): 2,
            table_5.key_id(4): 1,
            table_5.key_id(6): 2,
            table_5.default_id: 1,
            CRR_ART_120_1_INSTITUTION.key_id(2): 1,
        }
        assert NOT_TABLE_KEYED in p1316_frame[SA_RW_TABLE_KEY].cast(pl.String).to_list()

    @pytest.mark.parametrize(
        ("regime", "residual_sites"),
        [
            ("crr", (CRR_ART_115_1A_RGLA_UNRATED, CRR_ART_116_1_PSE_UNRATED)),
            ("b31", (B31_ART_115_1A_RGLA_UNRATED, B31_ART_116_1_PSE_UNRATED)),
        ],
    )
    def test_the_census_credits_no_residual_that_art_127_discarded(
        self, regime: str, residual_sites: tuple[TableKeySite, ...]
    ) -> None:
        """The two registered rows that once banked both residuals as reached.

        ``DFP-LN-PSE-DEF`` and ``DFP-LN-RGLA-DEF`` (``default-populations``) are
        defaulted, unsecured, unrated, with no sovereign CQS: the ladder prices
        them on the Art. 116(1) / Art. 115(1)(a) residual and Art. 127 then
        replaces that weight without reading it. A wrong value at either residual
        moved nothing in any census run, so the census must not count them.

        Arrange: the census matrix's own run of the portfolio. Act: the census's
        rule. Assert: both rows are still in the run and still defaulted (else
        this passes vacuously, LESSONS C11) and neither residual is credited.
        """
        # Arrange
        spec = next(
            s for s in run_specs() if s.portfolio == "default-populations" and s.regime == regime
        )
        frame = (
            PipelineOrchestrator()
            .run_with_data(spec.build_bundle(), spec.build_config())
            .results.collect()
        )
        discarded = frame.filter(pl.col("exposure_reference").is_in(_ART_127_DISCARDED_ROWS))

        # Act
        counts = reached_counts(frame)

        # Assert
        assert sorted(discarded["exposure_reference"].to_list()) == sorted(_ART_127_DISCARDED_ROWS)
        assert discarded["is_defaulted"].to_list() == [True, True]
        assert {site.default_id for site in residual_sites}.isdisjoint(counts)

    def test_a_frame_without_the_column_reaches_nothing(self) -> None:
        """An absent column is not a finding — the run reached no SA ladder."""
        assert reached_counts(pl.DataFrame({"exposure_reference": ["X"]})) == {}


def test_ci_runs_the_slow_ratchet_and_can_fail_on_it() -> None:
    """The ratchet below is ``slow``: if the CI job stops invoking it, nothing does."""
    invocation = re.compile(r"scripts/check_table_key_census\.py[^\n]*?--check")

    assert gate_wiring_problems("table-key-census", invocation) == []


@pytest.mark.slow
def test_table_key_census_matches_the_committed_baseline() -> None:
    """Re-measure the estate and fail either way (its own CI job runs it).

    Arrange: the census script and its baseline. Act: ``--check``.
    Assert: exit 0, with the script's own diagnosis on failure.
    """
    completed = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT_PATH), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )

    assert completed.returncode == 0, (
        f"Table-key census disagrees with the committed baseline.\n\n{completed.stderr}"
    )
