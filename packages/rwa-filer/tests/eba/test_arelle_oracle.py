"""
The engine against Arelle, rule by rule, on the EBA's 3.0.1 validation rules.

Why this is the test that matters. The EBA rule books are not the EBA's text:
``rwa_filer.eba`` translates each rule from its XBRL formula and its workbook
row. Every other test pins a translation this project chose; this one pins what
it did not choose. Each committed oracle is what Arelle — an independent XBRL
processor executing the EBA's own formula linkbases — counted for every rule of
a module, as satisfied and unsatisfied evaluations on one instance. The engine
runs the packaged rule book on the same instance and must count the same.

Two kinds of instance:

- A small return this project wrote (``row_condition_return_oracle.json``),
  committed with the oracle, so the comparison runs everywhere. It exists for
  the rules that sum the obligor-grade rows whose PD is below, or equal to, 1 —
  which the EBA's sample never exercises, because no row of it has such a PD.
- The EBA's own sample instances, which are not redistributed. Those cases are
  SKIPPED unless ``RWA_FILER_EBA_DIR`` names the download folder (its
  ``samples/`` holds them):

      RWA_FILER_EBA_DIR=.taxonomy/eba-3.0.1 \\
          uv run pytest packages/rwa-filer/tests/eba/test_arelle_oracle.py -q

The oracles were measured with ``rwa_filer.referee.worker`` (the one worker the
Bank of England referee uses) and are regenerated with it, never typed.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from release_measurements import oracle_path
from rwa_filer.boe.engine import REASON_UNSUPPORTED, RuleResult, evaluate_rules
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.release import resolve_release
from rwa_filer.validate.structure import check_structure
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import write_instance

VERSION = "3.0.1"
DOWNLOADS = os.environ.get("RWA_FILER_EBA_DIR")
LEI = "5493001KJTIIGC8Y1R12"
_SCHEMA = {
    "table": pl.String,
    "sheet": pl.String,
    "open_key": pl.String,
    "row": pl.String,
    "column": pl.String,
    "value": pl.Float64,
    "text_value": pl.String,
    "decimals": pl.Int32,
}


def oracle(name: str) -> dict[str, Any]:
    return json.loads(oracle_path(VERSION, name).read_text(encoding="utf-8"))


def counted(results: dict[str, RuleResult], rule_id: str) -> list[int]:
    return [results[rule_id].satisfied, results[rule_id].unsatisfied]


# ---------------------------------------------------------------------------
# The small return — runs everywhere
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def small() -> dict[str, Any]:
    return oracle("row_condition_return_oracle.json")


@pytest.fixture(scope="module")
def small_results(small: dict[str, Any]) -> dict[str, RuleResult]:
    release = resolve_release(small["module"], VERSION)
    header = ReturnHeader(
        entity_identifier=LEI,
        reference_date=date.fromisoformat(small["reference_date"]),
        module=small["module"],
    )
    cells = pl.DataFrame(small["cells"], schema=_SCHEMA, orient="row")
    ret = CanonicalReturn.from_frame(header, cells)
    assert check_structure(ret, release.pack) == []
    # Written and read back, so the engine sees what a filed instance gives it.
    instance = write_instance(ret, release.pack)
    assert instance.facts == small["instance_facts"], "the return is not the one Arelle saw"
    filed = read_instance(instance.content, pack=release.pack)
    assert release.rulebook is not None
    return {
        result.rule_id: result
        for result in evaluate_rules(filed.ret, release.pack, release.rulebook.rules)
    }


def test_every_rule_is_counted_as_arelle_counts_it_on_the_small_return(
    small: dict[str, Any], small_results: dict[str, RuleResult]
) -> None:
    """All 1,316 rules of the module: 106 evaluated, the rest not run by either."""
    # Act
    differences = {
        rule_id: (small["rules"].get(rule_id, [0, 0]), counted(small_results, rule_id))
        for rule_id in small_results
        if counted(small_results, rule_id) != small["rules"].get(rule_id, [0, 0])
    }

    # Assert
    assert len(small_results) == 1316
    assert len(small["rules"]) == 106
    assert differences == {}, f"{len(differences)} rule(s) are counted differently from Arelle"


def test_the_row_conditioned_sums_take_the_rows_arelle_takes(
    small: dict[str, Any], small_results: dict[str, RuleResult]
) -> None:
    """The 40 "sum where PD < 1 / = 1" rules: each ran once; only the broken ones fail.

    Each rule's right-hand side was set so that it holds only for the rows its
    formula chooses, and the conditioned and the unconditioned sums differ by
    far more than any rounding allowance — so a sum over the wrong rows fails.
    Two rules share a broken cell with a rule broken on purpose.
    """
    # Act
    verdicts = {rule_id: counted(small_results, rule_id) for rule_id in small["conditioned"]}
    failing = sorted(rule_id for rule_id, counts in verdicts.items() if counts == [0, 1])

    # Assert
    assert len(verdicts) == 40
    assert verdicts == {rule_id: small["rules"][rule_id] for rule_id in small["conditioned"]}
    assert set(small["broken"]) < set(failing)
    assert failing == ["v7524_m", "v7540_m", "v7541_m", "v8700_m", "v8704_m", "v8706_m"]
    assert all(counts == [1, 0] for rule_id, counts in verdicts.items() if rule_id not in failing)


# ---------------------------------------------------------------------------
# The EBA's own samples — opt-in
# ---------------------------------------------------------------------------

needs_samples = pytest.mark.skipif(
    not DOWNLOADS, reason="set RWA_FILER_EBA_DIR to the EBA's 3.0.1 downloads to run"
)


def sample_results(expected: dict[str, Any]) -> dict[str, RuleResult]:
    found = sorted((Path(DOWNLOADS or "") / "samples").glob(expected["sample"]))
    if not found:
        pytest.skip(f"no {expected['sample']} under RWA_FILER_EBA_DIR/samples")
    release = resolve_release(expected["module"], VERSION)
    reading = read_instance(found[0], pack=release.pack)
    assert reading.ret.facts.height == expected["cells_read"], "not the sample Arelle saw"
    assert release.rulebook is not None
    return {
        result.rule_id: result
        for result in evaluate_rules(reading.ret, release.pack, release.rulebook.rules)
    }


@needs_samples
@pytest.mark.parametrize(
    ("name", "rules", "not_translated", "per_row_pair"),
    [
        ("corep_of_ind_sample_oracle.json", 1316, 2, 0),
        ("corep_of_con_sample_oracle.json", 1343, 3, 6),
    ],
)
def test_every_rule_is_counted_as_arelle_counts_it_on_the_ebas_sample(
    name: str, rules: int, not_translated: int, per_row_pair: int
) -> None:
    """Every rule of the module, on every template of the EBA's sample.

    Two families are recorded with the oracle rather than compared with the
    raw run, each for a reason the fixture states: the rules the rule book
    leaves unevaluated, and six existence rules on C 06.02 that Arelle counts
    once per pair of rows sharing an entity code (same verdict, twice the
    evaluations).
    """
    # Arrange
    expected = oracle(name)
    untranslated = expected["not_translated"]["rules"]
    recounted = expected.get("counted_per_row_pair", {}).get("rules", {})

    # Act
    results = sample_results(expected)
    unsupported = {
        rule_id: result.detail
        for rule_id, result in results.items()
        if result.reason == REASON_UNSUPPORTED
    }
    differences = {
        rule_id: (expected["rules"].get(rule_id, [0, 0]), counted(results, rule_id))
        for rule_id in results
        if rule_id not in unsupported
        and rule_id not in recounted
        and counted(results, rule_id) != expected["rules"].get(rule_id, [0, 0])
    }

    # Assert
    assert (len(results), len(untranslated), len(recounted)) == (
        rules,
        not_translated,
        per_row_pair,
    )
    assert unsupported == untranslated
    assert differences == {}, f"{len(differences)} rule(s) are counted differently from Arelle"
    for rule_id, counts in recounted.items():
        assert counted(results, rule_id) == counts["engine"]
        assert (counts["engine"][1] > 0) == (counts["arelle"][1] > 0), "the verdict differs"
