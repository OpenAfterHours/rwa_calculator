"""
What Home shows: the things a person can start, the returns it can check, and the open form.

Pipeline position:
    release packs and rule books  ->  returns_it_checks  ->  home.html
    the same, and a form refused  ->  open_form  ->  _open_form.html (Home, Compare)

Key responsibilities:
- List the tasks Home offers, each with an address of its own.
- Name the returns this version can check, from what it packages: never a list
  kept by hand, which would go on naming a module no longer shipped.
- Fill the form that opens a return: what it lists, and what was typed in it
  before it was refused.

References:
- dash.reference_pages — the same modules, every one, with their rules
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Final

from rwa_filer.dash.reference_pages import module_entries
from rwa_filer.release import (
    default_release_version,
    long_date,
    release_publisher,
    shipped_releases,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.dash.workspace import Workspace
    from rwa_filer.taxonomy.pack import PackInfo


@dataclass(frozen=True)
class HomeTask:
    """One thing to start from Home: its key in the address, its icon, and what it says."""

    key: str
    icon: str
    title: str
    says: str


CHECK: Final = "check"
BLANK: Final = "blank"
COMPARE: Final = "compare"
RULE: Final = "rule"
AGENT: Final = "agent"
TASKS: Final = (
    HomeTask(CHECK, "check", "Check a return", "See what to fix before you file"),
    HomeTask(BLANK, "templates", "Start from a blank workbook", "The templates, ready to fill in"),
    HomeTask(COMPARE, "compare", "Compare two versions", "What moved, and what it did"),
    HomeTask(RULE, "reference", "Look up a rule", "No return needed"),
    HomeTask(AGENT, "agent", "Connect an agent", "Ask questions about a return"),
)

#: How many returns Home lists; the rest are a link away.
RETURNS_LISTED: Final = 6


@dataclass(frozen=True)
class CheckedReturn:
    """A return this version checks: its module, its name, when it applies, and its rules.

    ``publisher`` and ``release`` are of the taxonomy it is checked against by default.
    """

    module: str
    publisher: str
    release: str
    name: str
    dates: str
    rules: int


@dataclass(frozen=True)
class OpenForm:
    """The form that opens a return, on whichever page has it.

    ``values`` is what it held when it was refused, by field, or nothing.
    ``held`` is the name of the file it holds already, uploaded then: ``""`` for none.
    """

    returns: tuple[CheckedReturn, ...]
    releases: tuple[str, ...]
    values: Mapping[str, str]
    held: str = ""


def task_named(key: str) -> str:
    """The task with this key in the address, or checking a return for any other."""
    return key if key in {task.key for task in TASKS} else CHECK


def open_form(workspace: Workspace, values: Mapping[str, str] | None = None) -> OpenForm:
    """The form that opens a return, empty or with what it held when it was refused."""
    asked = values or {}
    held = workspace.kept_upload(asked.get("kept", ""))
    return OpenForm(
        returns=returns_it_checks(),
        releases=shipped_releases(),
        values=asked,
        held=held[1] if held else "",
    )


def returns_it_checks() -> tuple[CheckedReturn, ...]:
    """Every module with both a taxonomy and rules here, the one with most rules first.

    A module shipped in several releases is listed once, as the release a run
    uses for it by default has it.
    """
    today = date.today()
    listed = [
        CheckedReturn(
            module=entry.module,
            publisher=release_publisher(entry.release),
            release=entry.release,
            name=_name(entry.pack, entry.release),
            dates=_dates(entry.pack, today),
            rules=entry.enforced,
        )
        for entry in module_entries()
        if entry.pack is not None
        and entry.enforced
        and entry.release == default_release_version(entry.module)
    ]
    return tuple(sorted(listed, key=lambda item: (-item.rules, item.module)))


# =============================================================================
# Private helpers
# =============================================================================


def _name(info: PackInfo, release: str) -> str:
    """The publisher's title without the module's code before it; who publishes it, if untitled."""
    title = info.title.removeprefix(info.module).strip()
    return title or f"{release_publisher(release)} return"


def _dates(info: PackInfo, today: date) -> str:
    """The reference dates the module takes, as far as they are worth saying today."""
    if info.valid_from > today:
        return f"from {long_date(info.valid_from)}"
    return f"to {long_date(info.valid_to)}" if info.valid_to else "in force now"
