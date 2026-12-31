"""
Shared data for the dashboard tests: two small returns and the header they need.

The returns are the ones the CLI tests use, in real PRA001 cells, so every page
is drawn from the packaged taxonomy and rule book rather than a synthetic one:

- BROKEN: OF 07.00 corporates, original exposure and value adjustments. With
  nothing else reported, the net exposure (column 0040) is zero to the
  regulator, and 995,000 is not zero — boe_b0708 and others break.
- CLEAN: one reported zero. Every rule that reads it runs, and holds.

MISTYPED (``mistyped_csv``) is a return of two templates that breaks no rule until
figures are typed wrong in it: the corporates' RWEA, unless a test says which.

DOUBTFUL breaks no rule and nothing blocks it, and one percentage in it looks
multiplied by 100: derivatives as a share of total assets, given as 45 (4,500%).

And the two overrides that make BROKEN fileable, drafted through the template
grid's cell panel as a person drafts them: zero the exposure, take the
adjustment out.

The template grid as the page builds it (``grid_of``), for the tests of its model.

And two helpers for the tests of what happens when two requests meet
(``parked_inside`` and ``wait_until``): they line threads up at a known point by
looking at where each thread is, so no such test sleeps and hopes.
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import date
from typing import TYPE_CHECKING

from compare_builders import CORPORATES, TABLE, two_template_csv
from pack_builders import VALID_LEI
from rwa_filer.dash.grid import template_grid
from rwa_filer.readers import HeaderFields

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace
    from rwa_filer.dash.grid import TemplateGrid

BROKEN_CSV = (
    "table,sheet,row,column,value\n"
    "OF07.00.01.01,0008,0010,0010,1000000\n"
    "OF07.00.01.01,0008,0010,0030,-5000\n"
)
CLEAN_CSV = "table,sheet,row,column,value\nOF07.00.01.01,0008,0010,0010,0\n"
#: The cell of DOUBTFUL that looks wrong, and the return itself.
DOUBTED_CELL = ("C34.01.01.01", None, None, "0050", "0030")
DOUBTFUL_CSV = f"{CLEAN_CSV}C34.01.01.01,,0050,0030,45\n"
#: The Standardised Approach total, two pence apart in the two templates that show it.
ROUNDED_CSV = (
    "table,sheet,row,column,value\n"
    "OF02.00.01.01,,0050,0010,400000.00\n"
    "OF07.00.01.01,0001,0010,0220,400000.02\n"
)
REFERENCE_DATE = "2027-03-31"
#: The form fields a fact table needs.
HEADER_FORM = {"entity": VALID_LEI, "reference_date": REFERENCE_DATE, "module": "PRA001"}
HEADER = HeaderFields(entity=VALID_LEI, reference_date=date(2027, 3, 31), module="PRA001")
#: The two schemes a bank may identify itself by, as the BoE XBRL Filing Manual
#: v1.0.1 rule 2.8(a) spells them — typed out here, not imported, so a typo in
#: the package's own constants is caught rather than shared.
LEI_SCHEME_TEXT = "http://standards.iso.org/iso/17442"
FRN_SCHEME_TEXT = "http://www.fca.org.uk/register"
#: The form fields of a firm with no LEI, identified by its FCA Firm Reference Number.
FRN_HEADER_FORM = {**HEADER_FORM, "entity": "123456", "entity_scheme": FRN_SCHEME_TEXT}
#: A loopback address: the app answers loopback host names only.
BASE_URL = "http://127.0.0.1:8765"
#: The same header as command-line options.
HEADER_ARGS_CLI = [
    "--entity",
    VALID_LEI,
    "--reference-date",
    REFERENCE_DATE,
    "--module",
    "PRA001",
]

#: Seconds a test waits for threads to reach a point before it is a failure, not a hang.
PATIENCE = 60.0

#: The row of BROKEN the override tests draft against: OF 07.00, sheet 0008, row 0010.
CELL = {"table": "OF07.00.01.01", "sheet": "0008", "key": "", "row": "0010"}
#: The figure ``mistyped_csv`` gets wrong: the corporates' risk-weighted exposure amount.
MISTYPED_CELL = (TABLE, CORPORATES, "0010", "0220")
#: The grid page that row is drawn on, as the cell panel's form returns to it.
GRID = "/templates?table=OF07.00.01.01&sheet=0008&row=0010&col=0010"


def grid_of(workspace: Workspace, opened: OpenedReturn, **asked: str | bool) -> TemplateGrid:
    """The grid of ``opened`` as it stands, with every break marked."""
    working = workspace.working(opened)
    grid = template_grid(working, workspace.triage(working.current), **asked)
    assert grid is not None
    return grid


def mistyped_csv(figures: Mapping[tuple[str, str, str, str], float] | None = None) -> str:
    """The consistent return with ``figures`` typed in place of its own.

    ``{(table, sheet, row, column): value}``, with no sheet as ``""``. By default the
    corporates' RWEA total is 410,000 where every rule that reads it says 500,000.
    """
    lines = dict(line.rsplit(",", 1) for line in two_template_csv(ecai_columns=True).splitlines())
    for place, value in (figures or {MISTYPED_CELL: 410_000}).items():
        assert ",".join(place) in lines, f"the return does not report {place}"
        lines[",".join(place)] = str(value)
    return "\n".join(",".join(item) for item in lines.items()) + "\n"


def draft(client: TestClient, opened: OpenedReturn, column: str, **fields: str) -> str:
    """Post the cell panel's override form for one column of ``CELL``; the page it lands on."""
    base = f"/returns/{opened.return_id}"
    data = {**CELL, "col": column, "data_type": "monetary", "next": base + GRID, **fields}
    return client.post(f"{base}/adjustments", data=data).text


def make_fileable(client: TestClient, opened: OpenedReturn) -> None:
    """Draft the two overrides that leave BROKEN with nothing blocking it."""
    draft(client, opened, "0010", value="0", reason="Booked to the wrong class")
    draft(client, opened, "0030", remove="yes", reason="Follows the exposure")


def parked_inside(function: Callable[..., object]) -> int:
    """How many threads are inside a call of ``function`` and blocked in a ``threading`` wait.

    A thread waiting on an ``Event`` or a ``Condition`` has ``Condition.wait``
    as its innermost Python frame; the frames below it say whose call it is
    waiting in. That tells a test a request has got as far as it can — held on a
    gate the test set, or waiting for another request's work — without the test
    having to know which of the two, and without a sleep.
    """
    code = function.__code__
    parked = 0
    for innermost in sys._current_frames().values():
        waiting = (
            innermost.f_code.co_filename == threading.__file__
            and innermost.f_code.co_name == "wait"
        )
        frame = innermost.f_back if waiting else None
        while frame is not None and frame.f_code is not code:
            frame = frame.f_back
        parked += frame is not None
    return parked


def wait_until(condition: Callable[[], bool], *, patience: float = PATIENCE) -> None:
    """Return once ``condition`` holds; fail the test if it has not within ``patience`` seconds."""
    deadline = time.monotonic() + patience
    while not condition():
        assert time.monotonic() < deadline, "the threads never reached the point the test set up"
        time.sleep(0.001)
