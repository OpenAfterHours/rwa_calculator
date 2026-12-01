"""Isolating mutation: the scoped-run threshold carrier is keyed on the row's representative group.

On a solo / sub-consolidated run ``attach_out_of_scope_threshold`` adds each of a
counterparty's groups' whole-group increments BEFORE taking the largest group,
because the group that is largest on the run's own books need not be the
largest owed to the whole banking group. This plugin runs the original function
with ``memberships=None``, so each row is keyed on its ``lending_group_reference``
(the own-books largest group) and takes that one group's increment - the shape
the carrier had before P1.465. The increments themselves, E* and the
hierarchy's own-books figures are untouched.

Its red is ``test_solo_run_takes_the_shared_members_largest_group_after_adding_the_increments``
(both regimes, both row orders).

Run with::

    PYTHONPATH=<this dir> uv run pytest tests/integration/test_scope_group_obligor_aggregates.py \
      -p mutate_scoped_increment_keyed_on_representative
"""

from __future__ import annotations

import pytest

#: Scoped-run carrier builds the mutation changed.
_CALLS = [0]


@pytest.fixture(scope="session", autouse=True)
def _carrier_keyed_on_the_representative_group():
    import rwa_calc.engine.hierarchy.group_obligor as module
    import rwa_calc.engine.stages.hierarchy as stage

    original = module.attach_out_of_scope_threshold

    def _representative(exposures, increments, *, memberships):  # noqa: ANN001, ANN202, ARG001
        _CALLS[0] += 1
        return original(exposures, increments, memberships=None)

    stage.attach_out_of_scope_threshold = _representative
    assert stage.attach_out_of_scope_threshold is not original
    try:
        yield
    finally:
        stage.attach_out_of_scope_threshold = original


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ANN001, ARG001
    """Fail the session if no scoped run built the carrier."""
    if not _CALLS[0]:
        session.exitstatus = 1
        print(  # noqa: T201 - the plugin's own verdict, read off the summary
            "\nmutate_scoped_increment_keyed_on_representative: NOT APPLIED - no scoped "
            "run built the threshold carrier, so its colour means nothing."
        )
        return
    print(  # noqa: T201
        f"\nmutate_scoped_increment_keyed_on_representative: applied on {_CALLS[0]} call(s)."
    )
