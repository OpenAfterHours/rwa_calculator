"""
C 02.00 rows 0290 (F-IRB part) and 0330 are reached by a REGISTERED run — through
the pipeline.

Pipeline position:
    RUNS entry ``crr/c02-irb-rows`` -> PipelineOrchestrator -> COREPGenerator
        -> C 02.00 -> filing.evaluate_all (EBA ``v0210_m`` / ``v0211_m``)

Why this exists (LESSONS B5, "registered portfolio, dead cell"). Measured over
every CRR run of ``RUNS`` before ``c02-irb-rows`` was registered:

- row 0290 "1.1.2.1.04 Corporates - Specialised Lending" had no F-IRB part.
  F-IRB specialised-lending RWEA was 0.00 on every run, because no CRR run's
  specialised lending routed F-IRB: it was on slotting (which ``approach.py``
  takes before F-IRB for a slotting-permissioned obligor), on A-IRB where the
  obligor carries a PD and own LGD (``irb-specialised-lending``), or on SA
  (``rw-ladder``). So the published footing rule over
  it (``v0210_m``: r0250 = r0260 + ... + r0300) never footed an F-IRB SL figure,
  and the catalogue mutant ``generic-firb-corporate-stranded`` moved nothing in
  the matrix. No other registered run reaches this part of the row.
- row 0330 "1.1.2.2.02 Institutions" (A-IRB) was live on ONE run, ``irb-mdb``
  (1,394,813.62), from an Art. 147(4)(c) MDB that the reporting projection
  relabels from ``mdb`` into the institutions class. So ``v0211_m`` (r0310 =
  r0320 + ... + r0410) and the phantom-key mutant ``known-c02-phantom-class-key``
  already reached the row there, but only through that relabel. No run held an
  A-IRB leg whose own exposure class is ``institution``. This portfolio adds
  that second, independent witness.

A unit test pins both rows on a hand-built ledger
(``tests/unit/reporting/corep/test_c02_00_published_rows.py``). What it cannot
check is the classifier -> ledger -> row key path on real pipeline output.

The tests run the portfolio AS REGISTERED — the bundle and config are read off
its ``RUNS`` entry, not rebuilt here — so they also fail if the registration is
dropped or re-pointed at a config that silences the legs (B5's third form).

The assertions are ordered so a failure is diagnosable:

1. **Registration.** Exactly one ``RUNS`` entry builds this portfolio, under
   CRR only, with a prior frame like the other IRB runs.
2. **Adequacy (LESSONS C11).** Each leg resolves to the approach and class it is
   there for, with a positive RWEA. Without this the row assertions below could
   pass on a portfolio that had quietly stopped producing the legs.
3. **The rows.** r0330 equals the A-IRB institution leg's RWEA; r0290 equals the
   F-IRB specialised-lending leg's plus the slotting leg's (CRR puts slotting in
   r0290). Anchored on the legs of the sealed results, not on ``c02.py``.
4. **The published rules reach a verdict.** ``v0210_m`` and ``v0211_m`` PASS on
   this run with at least one evaluated coordinate — each goes FAIL under its
   catalogue mutant.

CRR only. PS1/26 Art. 147A(1)(b)(ii) sends institutions to F-IRB, so OF 02.00 has
no A-IRB institutions row, and both mutants sit on the CRR-only branch of
``c02.py::_irb_class_amounts``.

References:
- CRR Annex II, C 02.00 rows 0250-0410 ("See CR IRB template")
- EBA v3.0 ``v0210_m`` / ``v0211_m`` (ERROR)
- CRR Art. 151(9) (own LGD estimates for institutions), Art. 153(5) (slotting)
- tests/fixtures/reporting_c02_irb_rows_portfolio.py
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING

import polars as pl
import pytest
from tests.acceptance.reporting.test_supervisory_validations import RUNS
from tests.fixtures.reporting_c02_irb_rows_portfolio import (
    C02_IRB_ROWS_EXPECTED_LEG,
    LN_AIRB_INST,
    LN_FIRB_SL,
    LN_SLOT_SL,
    build_reporting_c02_irb_rows_bundle,
)

from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator
from rwa_calc.reporting.filing.checks import evaluate_all
from rwa_filer.validate.evaluate import STATUS_PASS

if TYPE_CHECKING:
    from tests.acceptance.reporting.test_supervisory_validations import GateInput

    from rwa_filer.validate.checker import ValidationReport

PORTFOLIO = "c02-irb-rows"

#: The C 02.00 RWEA column (CRR has one column).
_RWEA = "0010"

_REL = 1e-9


def _registered_runs() -> list[GateInput]:
    """Every ``RUNS`` entry that builds this portfolio."""
    return [
        run
        for run in RUNS
        if getattr(run.build_bundle, "func", run.build_bundle)
        is build_reporting_c02_irb_rows_bundle
    ]


@cache
def _run() -> tuple[pl.DataFrame, pl.DataFrame, ValidationReport]:
    """The registered CRR run: sealed results, C 02.00, and the rule report.

    Current period only. C 02.00 and the two footing rules over it read no prior
    frame, so the prior run the register makes (for C 08.04) would buy nothing
    here but a second pipeline run.
    """
    registered = _registered_runs()
    assert len(registered) == 1, (
        f"expected exactly one RUNS entry building {PORTFOLIO!r}, found {len(registered)}: "
        "without it no registered run reaches the F-IRB part of C 02.00 r0290, and r0330 "
        "only through irb-mdb's MDB relabel"
    )
    (run,) = registered
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    corep = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework=run.framework,
        output_floor_summary=result.output_floor_summary,
    )
    assert corep.c_02_00 is not None, "C 02.00 was not emitted"
    report = evaluate_all(corep, None, run.framework)
    return result.results.collect(), corep.c_02_00, report


def _cell(c02: pl.DataFrame, row_ref: str) -> float:
    matched = c02.filter(pl.col("row_ref") == row_ref)
    assert matched.height == 1, f"expected exactly one C 02.00 row {row_ref}, got {matched.height}"
    value = matched[_RWEA][0]
    assert value is not None, f"C 02.00 r{row_ref} c{_RWEA} is NULL"
    return float(value)


def _leg_rwea(results: pl.DataFrame, reference: str) -> float:
    """One leg's ``rwa_final``. Under CRR no output floor runs, so this IS the
    own-approach RWEA that C 02.00 column 0010 sums."""
    matched = results.filter(pl.col("exposure_reference") == reference)
    assert matched.height == 1, f"expected one sealed leg {reference}, got {matched.height}"
    return float(matched["rwa_final"][0])


# =============================================================================
# 1. Registration
# =============================================================================


def test_the_portfolio_is_registered_under_crr_only_with_a_prior_frame() -> None:
    """LESSONS B5: the portfolio is inside the gated population, under the regime
    whose rows it exists for, with the IRB permission and prior frame the other
    IRB runs take (without a prior frame C 08.04's flow rules go NOT_EVALUATED)."""
    # Arrange + Act
    registered = _registered_runs()

    # Assert
    assert [(run.regime, run.framework, run.portfolio) for run in registered] == [
        ("crr", "CRR", PORTFOLIO)
    ]
    (run,) = registered
    assert run.build_prior_config is not None, "registered without a prior frame"
    assert run.build_config().permission_mode == PermissionMode.IRB
    assert run.build_prior_config().permission_mode == PermissionMode.IRB
    assert run.build_prior_config().reporting_date < run.build_config().reporting_date


# =============================================================================
# 2. Adequacy — the legs exist
# =============================================================================


@pytest.mark.parametrize("reference", sorted(C02_IRB_ROWS_EXPECTED_LEG))
def test_each_leg_reaches_the_approach_and_class_it_exists_for(reference: str) -> None:
    """LESSONS C11: a leg that stops resolving where it should leaves its C 02.00
    row dead again, and the row assertions below would then prove nothing."""
    # Arrange
    results, _c02, _report = _run()
    leg = results.filter(pl.col("exposure_reference") == reference)

    # Act
    resolved = (leg["approach_applied"][0], leg["exposure_class"][0])

    # Assert
    assert leg.height == 1, f"{reference}: expected one sealed leg, got {leg.height}"
    assert resolved == C02_IRB_ROWS_EXPECTED_LEG[reference]
    assert leg["rwa_final"][0] > 0.0, f"{reference}: a zero-RWEA leg cannot light a row"


# =============================================================================
# 3. The two rows
# =============================================================================


def test_row_0330_carries_the_a_irb_institution_rwea() -> None:
    """CRR Annex II C 02.00 r0330 "1.1.2.2.02 Institutions", under r0310 (own
    estimates of LGD and/or CF): the A-IRB institution leg, and nothing else."""
    # Arrange
    results, c02, _report = _run()
    expected = _leg_rwea(results, LN_AIRB_INST)

    # Act
    row_0330 = _cell(c02, "0330")

    # Assert
    assert expected > 0.0
    assert row_0330 == pytest.approx(expected, rel=_REL)


def test_row_0290_carries_the_f_irb_and_the_slotting_specialised_lending() -> None:
    """CRR Annex II C 02.00 r0290 "1.1.2.1.04 Corporates - Specialised Lending",
    under r0250 (neither own LGD nor own CF): the F-IRB leg PLUS the slotting leg,
    because CRR slotting is specialised lending without own estimates. Two
    non-zero parts, so stranding either moves the row to a different non-zero
    figure rather than to 0.0 (LESSONS B5's two-leg pattern)."""
    # Arrange
    results, c02, _report = _run()
    firb_part = _leg_rwea(results, LN_FIRB_SL)
    slotting_part = _leg_rwea(results, LN_SLOT_SL)

    # Act
    row_0290 = _cell(c02, "0290")

    # Assert
    assert firb_part > 0.0
    assert slotting_part > 0.0
    assert row_0290 == pytest.approx(firb_part + slotting_part, rel=_REL)


# =============================================================================
# 4. The published footing rules reach a verdict on these rows
# =============================================================================


@pytest.mark.parametrize("rule_id", ["v0210_m", "v0211_m"])
def test_the_published_footing_rule_passes_on_a_live_row(rule_id: str) -> None:
    """``v0210_m`` (r0250 = r0260 + ... + r0300) and ``v0211_m`` (r0310 = r0320 +
    ... + r0410) are live ERROR rules. On this run each is evaluated with the row
    under test non-zero, so a row builder that drops a leg breaks it."""
    # Arrange
    _results, _c02, report = _run()

    # Act
    (outcome,) = [o for o in report.outcomes if o.rule_id == rule_id]

    # Assert
    assert (outcome.status, outcome.failed) == (STATUS_PASS, 0), outcome.coordinates
    assert outcome.passed >= 1, f"{rule_id} reached no non-vacuous coordinate"
