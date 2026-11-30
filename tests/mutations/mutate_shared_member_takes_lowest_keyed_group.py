"""Isolating mutation: a shared member's threshold figure is its LOWEST-KEYED group (P1.465).

``enrich_with_lending_group`` reports, per counterparty, the group of connected
clients with the largest retail-threshold amount among those containing it. This
plugin flips that one choice: the original ``enrich_with_lending_group`` runs
unchanged, and only its call to ``attach_group_figures`` is given a ranking
measure that is equal on every group, so the tie-break (the lowest group
reference) decides. Every group's total, E*, the scoped-run increments and the
bundle totals are untouched (they call their own bindings of
``attach_group_figures``).

Its red is ``test_shared_member_is_tested_against_its_largest_group_not_its_lowest_keyed``
(both regimes, both row orders); its green on every equal-amount shared-member
test is why that test exists.

Run with::

    PYTHONPATH=<this dir> uv run pytest tests/unit/engine/test_lending_group_closure.py \
      -p mutate_shared_member_takes_lowest_keyed_group
"""

from __future__ import annotations

import polars as pl
import pytest

#: Calls of the threshold ranking the mutation changed.
_CALLS = [0]
_RANKED = "lending_group_adjusted_exposure"


@pytest.fixture(scope="session", autouse=True)
def _threshold_takes_the_lowest_keyed_group():
    import rwa_calc.engine.hierarchy.lending_groups as module

    original = module.attach_group_figures

    def _lowest_key(frame, measures, memberships, **kwargs):  # noqa: ANN001, ANN003, ANN202
        if kwargs.get("rank_by") != _RANKED:
            return original(frame, measures, memberships, **kwargs)
        _CALLS[0] += 1
        ranked = {**measures, "_all_equal": pl.lit(0.0)}
        out = original(frame, ranked, memberships, **{**kwargs, "rank_by": "_all_equal"})
        return out.drop("_all_equal")

    module.attach_group_figures = _lowest_key
    assert module.attach_group_figures is not original
    try:
        yield
    finally:
        module.attach_group_figures = original


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ANN001, ARG001
    """Fail the session if the threshold ranking was never built."""
    if not _CALLS[0]:
        session.exitstatus = 1
        print(  # noqa: T201 - the plugin's own verdict, read off the summary
            "\nmutate_shared_member_takes_lowest_keyed_group: NOT APPLIED - no lending-group "
            "threshold was ranked in this run, so its colour means nothing."
        )
        return
    print(f"\nmutate_shared_member_takes_lowest_keyed_group: applied on {_CALLS[0]} call(s).")  # noqa: T201
