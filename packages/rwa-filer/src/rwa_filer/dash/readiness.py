"""
How ready a return is to file — the top of the File page, before the build itself.

Pipeline position:
    ReturnValidation + its breaks in groups  ->  readiness  ->  filing.html

Key responsibilities:
- Say in one line whether the return can be filed, and in the next what stands
  in the way: figures to correct first, else the checks and rules behind it.
- Give the three steps that come before a build (check, correct, explain) with
  what is left of each, so the page reads as one list from opening to upload.

Whether the return can be filed is the validation's own verdict, repeated and
never worked out here: a break whose rule looks wrong still blocks it.

References:
- rwa_filer.validate.returns — ``ReturnValidation.is_submittable``
- rwa_filer.workflow.triage — the kinds of break
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rwa_filer.dash.findings import counted
from rwa_filer.dash.fix import number_word
from rwa_filer.validate.returns import VERDICT_INCOMPLETE
from rwa_filer.workflow.triage import (
    KIND_CHECK,
    KIND_CORRECT,
    KIND_EXPLAIN,
    KIND_RECHECK,
    KIND_RULE,
    KIND_STRUCTURE,
)

if TYPE_CHECKING:
    from rwa_filer.validate.returns import ReturnValidation
    from rwa_filer.workflow.triage import Triage

#: The kinds of break that block the return until something in it changes.
_TO_CHANGE: Final = (KIND_CORRECT, KIND_STRUCTURE, KIND_CHECK)
#: The kinds that leave the figures alone, and need a word to the regulator.
_TO_EXPLAIN: Final = (KIND_EXPLAIN, KIND_RULE)


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class ReadyStep:
    """One step before the build: what is left of it, and the breaks it is about."""

    title: str
    text: str
    done: bool
    kind: str = ""


@dataclass(frozen=True)
class Readiness:
    """Whether a return can be filed, in words, and the steps before its build."""

    headline: str
    lead: str
    steps: tuple[ReadyStep, ...]


def readiness(validation: ReturnValidation, found: Triage) -> Readiness:
    """How ready the return is, from its verdict and its breaks by what to do about each."""
    ready = validation.is_submittable
    return Readiness(
        headline="Ready to file" if ready else "Not ready to file yet",
        lead=_when_ready(validation, found) if ready else _when_blocked(validation, found),
        steps=(_check_step(validation), _correct_step(found), _explain_step(found)),
    )


# =============================================================================
# Private helpers
# =============================================================================


def _when_blocked(validation: ReturnValidation, found: Triage) -> str:
    blocking = counted(len(validation.blocking), "finding")
    verb = "blocks" if len(validation.blocking) == 1 else "block"
    figures = len(found.of_kind(KIND_CORRECT))
    if figures:
        left = "is one figure" if figures == 1 else f"are {number_word(figures).lower()} figures"
        return f"There {left} to correct first. {blocking} {verb} this return."
    if any(found.count(kind) for kind in _TO_CHANGE):
        return f"{blocking} {verb} this return. Look into the checks that fail first."
    return (
        f"{blocking} {verb} this return, from published rules that look wrong. The gateway "
        "still runs them, so read what to do about each one before you submit."
    )


def _when_ready(validation: ReturnValidation, found: Triage) -> str:
    said = "Nothing found blocks submission."
    if validation.status == VERDICT_INCOMPLETE:
        said += " Some rules did not run, so check what was left out before you rely on it."
    figures = len(found.of_kind(KIND_CORRECT))
    if figures:
        looks = "looks" if figures == 1 else "look"
        return f"{said} {number_word(figures)} {_figures(figures)} still {looks} wrong."
    doubts = found.count(KIND_RECHECK)
    if doubts:
        said += (
            " One thing looks wrong, so check it first."
            if doubts == 1
            else f" {number_word(doubts)} things look wrong, so check them first."
        )
    left = sum(found.count(kind) for kind in _TO_EXPLAIN)
    if left:
        said += f" {counted(left, 'break')} {'needs' if left == 1 else 'need'} a reason."
    return said


def _check_step(validation: ReturnValidation) -> ReadyStep:
    report = validation.report
    ran = f"{report.rules_executed:,} rules ran" if report else "structure only"
    return ReadyStep("Check", ran, done=True)


def _correct_step(found: Triage) -> ReadyStep:
    figures = len(found.of_kind(KIND_CORRECT))
    if figures:
        text = f"{figures:,} {_figures(figures)} left"
        return ReadyStep("Correct", text, done=False, kind=KIND_CORRECT)
    kind = next((kind for kind in _TO_CHANGE if found.count(kind)), "")
    if kind:
        left = counted(sum(found.count(each) for each in _TO_CHANGE), "break")
        return ReadyStep("Correct", f"{left} to look into", done=False, kind=kind)
    doubts = found.count(KIND_RECHECK)
    if doubts:
        return ReadyStep("Correct", f"{doubts:,} to double-check", done=False, kind=KIND_RECHECK)
    return ReadyStep("Correct", "nothing to correct", done=True)


def _explain_step(found: Triage) -> ReadyStep:
    left = sum(found.count(kind) for kind in _TO_EXPLAIN)
    if not left:
        return ReadyStep("Explain", "nothing to explain", done=True)
    kind = next(kind for kind in _TO_EXPLAIN if found.count(kind))
    return ReadyStep("Explain", f"{counted(left, 'break')} to explain", done=False, kind=kind)


def _figures(number: int) -> str:
    return "figure" if number == 1 else "figures"
