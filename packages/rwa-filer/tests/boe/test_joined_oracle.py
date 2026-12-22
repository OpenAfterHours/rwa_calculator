"""
The engine against Arelle where a cell a rule reads is not reported.

Two readings the engine once took wrongly, both invisible on a return that
reports every cell a rule names: a join read as the same from either side, and
a default compared with a value of another type read as "not equal". What each
is, and the returns that show it, are in ``joined_returns.py``.

These tests hold the engine to Arelle's counts, rule by rule. They run in CI:
the counts were measured once with Arelle and are kept in
``tests/releases/4.1.1/oracles/joined_oracle.json``, and the returns are ours,
so nothing here needs Arelle or the Bank's files.

References:
- XBRL Match Filters 1.0; XBRL Variables 1.0; XPath 2.0 (``err:XPTY0004``)
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import pytest

from joined_returns import MODULE, PACK, RULES, build_returns, oracle_path
from rwa_filer.boe.engine import evaluate_rules
from rwa_filer.taxonomy.pack import load_packaged
from rwa_filer.validate.structure import check_structure
from rwa_filer.xbrl.reader import read_instance
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from rwa_filer.model import CanonicalReturn

RETURNS = build_returns()
#: ``boe_b0919_3`` starts from the daily figures and ``_9`` from the desk's line.
FROM_DAILY, FROM_LINE = "boe_b0919_3", "boe_b0919_9"


@pytest.fixture(scope="module")
def oracle() -> dict[str, Any]:
    return json.loads(oracle_path().read_text(encoding="utf-8"))["returns"]


def counts(ret: CanonicalReturn) -> dict[str, list[int]]:
    """The engine's counts on a return as filed: written, and read back."""
    pack = load_packaged(PACK)
    assert check_structure(ret, pack) == []
    read = read_instance(write_instance(ret, pack).content, pack=pack)
    assert read.release.rulebook is not None
    rules = [r for r in read.release.rulebook.enforced(MODULE) if re.search(RULES, r.rule_id)]
    return {
        result.rule_id: [result.satisfied, result.unsatisfied]
        for result in evaluate_rules(read.ret, read.pack, rules)
    }


@pytest.mark.parametrize("name", sorted(RETURNS))
def test_every_rule_is_counted_as_arelle_counted_it(name: str, oracle: dict[str, Any]) -> None:
    # Act
    native = counts(RETURNS[name])

    # Assert — Arelle is not asked about a rule none of whose tables is filed.
    arelle = {rule: [0, 0] for rule in native} | oracle[name]["rules"]
    assert native == arelle


def test_the_returns_can_tell_the_two_readings_apart(oracle: dict[str, Any]) -> None:
    """What Arelle was measured to do, so that a re-measured file cannot lose it unseen."""
    # Assert — a desk in one table alone fails from that table's side only: the
    # desk in both is the one that holds, from each.
    assert oracle["desks"]["rules"][FROM_DAILY] == [1, 1]
    assert oracle["desks"]["rules"][FROM_LINE] == [1, 1]
    # ... no first date: nothing to start from on one side, a failure on the other.
    assert oracle["no_first_date"]["rules"][FROM_DAILY] == [0, 1]
    assert oracle["no_first_date"]["rules"][FROM_LINE] == [0, 0]
    # ... and a default of the wrong type is an error, and no verdict.
    assert oracle["desks"]["rules"]["boe_b0917"] == [1, 1]
    assert oracle["no_first_date"]["rules"]["boe_b0917"] == [0, 0]
    assert oracle["cva_box"]["rules"]["boe_b0198"] == [1, 1]
    assert oracle["no_cva_box"]["rules"]["boe_b0198"] == [0, 0]
    assert {name for name, found in oracle.items() if found["errors"]} == {
        "no_first_date",
        "no_cva_box",
    }
