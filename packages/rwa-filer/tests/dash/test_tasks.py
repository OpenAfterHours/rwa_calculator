"""
Long work in the dashboard: opening, re-validating, comparing and building show their progress.

A full PRA001 return takes tens of seconds to validate. Before, the form that
asked for it simply did not answer until it was done, and the page looked
frozen. Now the work runs as a task: a form waits a moment for it, and work
still going after that moment sends the person to a progress page that says
which step is under way and how many rules are evaluated. A pair's first
comparison, which traces every rule on both returns, is answered the same way.

How the tests catch the work mid-run without racing it: the REAL validation
runs, and the progress callback it is handed pauses on a gate partway through
the rules (``_Pause``). The page is read while the work is held there, so what
it shows is the engine's own count, not one invented for the test. Every client
here waits zero seconds, so the progress page is always what a form answers
with while the work is held.

The progress page asks again by itself, and the server holds that request until
the work ends or a second has passed, so the page moves on the moment the work
is done rather than at the next whole second. The tests of that never read a
clock: the interval is set far beyond the test's patience where only the work
ending may answer, and a request that is being held is found by where its
thread is (``parked_inside``).
"""

from __future__ import annotations

import re
import threading
import time
from html import unescape
from typing import TYPE_CHECKING, Any

import pytest
from starlette.testclient import TestClient

from dash_builders import BASE_URL, CELL, GRID, HEADER, HEADER_FORM, parked_inside, wait_until
from rwa_filer.dash import create_app, filing_pages, task_pages
from rwa_filer.dash import workspace as workspace_module
from rwa_filer.dash.tasks import Task
from rwa_filer.progress import PHASE_READING, PHASE_RULES, PHASE_STRUCTURE, PHASE_WRITING

if TYPE_CHECKING:
    from pathlib import Path

    import httpx

    from rwa_filer.dash import OpenedReturn, Workspace
    from rwa_filer.progress import Progress, ProgressCallback

#: The rule the work is held after: far enough in that the count has moved.
HELD_AT = 5
#: Seconds any wait in these tests may last before it is a failure, not a hang.
PATIENCE = 60.0
#: A refresh interval no test outlasts: a held request answered under it was
#: answered because the work ended, not because the interval ran out.
NEVER = 10 * PATIENCE


class _Pause:
    """A progress callback that holds the work after ``HELD_AT`` rules, until released."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.released = threading.Event()
        self.heard: list[Progress] = []

    def watching(self, progress: ProgressCallback | None) -> ProgressCallback:
        """``progress``, held partway through the rules."""

        def watched(event: Progress) -> None:
            self.heard.append(event)
            if progress is not None:
                progress(event)
            if event.phase == PHASE_RULES and event.done == HELD_AT:
                self.reached.set()
                self.released.wait(PATIENCE)

        return watched

    @property
    def total(self) -> int:
        """How many rules the engine said it would evaluate."""
        return next(event.total for event in self.heard if event.phase == PHASE_RULES)


@pytest.fixture
def eager(workspace: Workspace) -> TestClient:
    """A client whose forms never wait for their work."""
    return TestClient(create_app(workspace, progress_after=0.0), base_url=BASE_URL)


@pytest.fixture
def pause(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> _Pause:
    """Opening a return in ``workspace`` holds partway through its rules."""
    held, real_open = _Pause(), workspace.open

    def open_held(path: Path, fields: Any = None, **options: Any) -> OpenedReturn:
        options["progress"] = held.watching(options.get("progress"))
        return real_open(path, fields, **options)

    monkeypatch.setattr(workspace, "open", open_held)
    return held


def _settle(client: TestClient, response: httpx.Response) -> httpx.Response:
    """Follow a form's answer to where its work ends, reloading the progress page until it moves on."""
    deadline = time.monotonic() + PATIENCE
    while response.status_code == 303 and response.headers["location"].startswith("/tasks/"):
        location = response.headers["location"]
        response = client.get(location, follow_redirects=False)
        while response.status_code == 200:  # still the progress page
            assert time.monotonic() < deadline, "the work never ended"
            time.sleep(0.02)
            response = client.get(location, follow_redirects=False)
    return response


def _held_page(client: TestClient, response: httpx.Response, pause: _Pause) -> str:
    """The progress page a form was sent to, read while its work is held."""
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith("/tasks/"), location
    assert pause.reached.wait(PATIENCE), "the work never reached the rules"
    page = client.get(location)
    assert page.status_code == 200
    return unescape(page.text)


def _text(page: str) -> str:
    """What a person reads on ``page``: its tags dropped, its spaces collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


def _state(page: str, phase: str) -> str:
    """The state the progress page gives ``phase``'s step."""
    marker = f'data-phase="{phase}" data-state="'
    start = page.index(marker) + len(marker)
    return page[start : page.index('"', start)]


# ---------------------------------------------------------------------------
# Opening a return
# ---------------------------------------------------------------------------


def test_a_return_still_validating_shows_which_step_is_under_way(
    eager: TestClient, pause: _Pause, broken_csv: Path
) -> None:
    # Act
    response = eager.post(
        "/open", data={"path": str(broken_csv), **HEADER_FORM}, follow_redirects=False
    )
    page = _held_page(eager, response, pause)
    pause.released.set()

    # Assert
    assert "Validating broken.csv" in page
    assert _state(page, PHASE_READING) == "done"
    assert _state(page, PHASE_STRUCTURE) == "done"
    assert _state(page, PHASE_RULES) == "current"
    assert f"{HELD_AT} of {pause.total:,} rules evaluated" in _text(page)
    assert f'<progress id="task-progress" max="{pause.total}" value="{HELD_AT}">' in page
    task_address = response.headers["location"]
    assert f'<meta http-equiv="refresh" content="0; url={task_address}?wait=1">' in page


def test_the_pages_script_is_told_the_same_progress_and_what_to_draw(
    eager: TestClient, pause: _Pause, broken_csv: Path
) -> None:
    # Arrange
    address = _held_task(eager, pause, broken_csv)

    # Act
    response = eager.get(f"{address}/progress")
    told = response.json()
    pause.released.set()

    # Assert
    states = {step["phase"]: step["state"] for step in told["steps"]}
    assert states == {PHASE_READING: "done", PHASE_STRUCTURE: "done", PHASE_RULES: "current"}
    assert (told["ended"], told["done"], told["total"]) == (False, HELD_AT, pause.total)
    assert told["figures"] == [["OF 07.00", 2]], "one square for each figure of the file"
    assert response.headers["cache-control"] == "no-store"


def test_the_pages_script_is_told_when_there_is_a_page_to_go_to(
    eager: TestClient, pause: _Pause, broken_csv: Path
) -> None:
    # Arrange
    address = _held_task(eager, pause, broken_csv)
    pause.released.set()

    # Act
    wait_until(lambda: eager.get(f"{address}/progress").json()["ended"])
    ended = eager.get(address, follow_redirects=False)

    # Assert
    assert ended.status_code == 303
    assert ended.headers["location"].startswith("/returns/")


def test_the_progress_page_has_every_part_its_script_looks_for(
    eager: TestClient, pause: _Pause, broken_csv: Path
) -> None:
    # Arrange
    address = _held_task(eager, pause, broken_csv)
    script = eager.get("/static/checking.js").text
    wanted = set(re.findall(r'(?:byId|getElementById)\("([\w-]+)"\)', script))

    # Act
    page = eager.get(address).text
    pause.released.set()

    # Assert
    assert len(wanted) > 5
    assert [name for name in sorted(wanted) if f'id="{name}"' not in page] == []
    assert '<script src="/static/checking.js" defer></script>' in page
    assert re.search(r"<noscript><meta http-equiv=.refresh.[^>]*></noscript>", page)


def test_the_progress_page_moves_on_to_the_overview_when_the_work_is_done(
    eager: TestClient, pause: _Pause, broken_csv: Path
) -> None:
    # Arrange
    response = eager.post(
        "/open", data={"path": str(broken_csv), **HEADER_FORM}, follow_redirects=False
    )
    _held_page(eager, response, pause)

    # Act
    pause.released.set()
    ended = _settle(eager, response)

    # Assert
    assert ended.status_code == 303
    assert ended.headers["location"].startswith("/returns/")
    overview = eager.get(ended.headers["location"]).text
    assert 'data-verdict="blocked"' in overview


def test_work_under_way_is_listed_on_every_page_until_it_ends(
    eager: TestClient, pause: _Pause, broken_csv: Path
) -> None:
    # Arrange
    response = eager.post(
        "/open", data={"path": str(broken_csv), **HEADER_FORM}, follow_redirects=False
    )
    _held_page(eager, response, pause)
    task_id = response.headers["location"].rsplit("/", 1)[1]

    # Act
    while_held = eager.get("/").text
    pause.released.set()
    _settle(eager, response)
    afterwards = eager.get("/").text

    # Assert
    assert f'id="task-link-{task_id}"' in while_held
    assert "Validating broken.csv" in while_held
    assert f'id="task-link-{task_id}"' not in afterwards


def test_a_file_that_cannot_be_read_is_refused_on_the_open_page_with_the_form_kept(
    eager: TestClient, tmp_path: Path
) -> None:
    # Arrange
    absent = tmp_path / "absent.xbrl"

    # Act
    response = eager.post(
        "/open", data={"path": str(absent), "entity": "X1"}, follow_redirects=False
    )
    ended = _settle(eager, response)

    # Assert
    assert ended.status_code == 400
    assert "file not found" in ended.text
    assert f'value="{absent}"' in ended.text, "the path typed is offered again"


def test_a_form_the_dashboard_can_refuse_itself_is_refused_without_starting_work(
    eager: TestClient, broken_csv: Path
) -> None:
    # Act — a fact table with no header: nothing needs reading to refuse it.
    response = eager.post("/open", data={"path": str(broken_csv)}, follow_redirects=False)

    # Assert
    assert response.status_code == 400
    assert "carries no header" in response.text
    assert "Under way" not in response.text


def test_an_unexpected_failure_is_reported_not_lost(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, broken_csv: Path
) -> None:
    # Arrange
    def broken_open(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("the disk caught fire")

    monkeypatch.setattr(workspace, "open", broken_open)
    client = TestClient(create_app(workspace, progress_after=PATIENCE), base_url=BASE_URL)

    # Act
    response = client.post("/open", data={"path": str(broken_csv), **HEADER_FORM})

    # Assert — what kind of failure, its own words, and where the rest is.
    page = unescape(response.text)
    assert response.status_code == 500
    assert "stopped unexpectedly (RuntimeError: the disk caught fire)" in page
    assert "terminal" in page


@pytest.mark.parametrize(
    ("failure", "status", "named"),
    [
        (KeyError("eba_met:mi53"), 500, "KeyError: 'eba_met:mi53'"),
        (MemoryError(), 500, "MemoryError"),
        (ValueError(), 400, "ValueError"),
    ],
    ids=["a-bare-key", "no-words-unexpected", "no-words-refusal"],
)
def test_a_failure_with_nothing_to_say_still_says_what_it_was(
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    broken_csv: Path,
    failure: Exception,
    status: int,
    named: str,
) -> None:
    """An exception's own text can be empty, or one bare word: the page still names it."""

    # Arrange
    def broken_open(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(workspace, "open", broken_open)
    client = TestClient(create_app(workspace, progress_after=PATIENCE), base_url=BASE_URL)

    # Act
    response = client.post("/open", data={"path": str(broken_csv), **HEADER_FORM})

    # Assert
    assert response.status_code == status
    assert named in unescape(response.text)


def test_an_address_no_work_has_is_not_found(eager: TestClient) -> None:
    # Act
    response = eager.get("/tasks/00000000")

    # Assert
    assert response.status_code == 404
    assert "No work is under way at that address" in response.text


def test_opening_another_version_to_compare_shows_its_progress_too(
    eager: TestClient, broken: OpenedReturn, pause: _Pause, clean_csv: Path
) -> None:
    # Act
    response = eager.post(
        f"/returns/{broken.return_id}/compare",
        data={"path": str(clean_csv), **HEADER_FORM},
        follow_redirects=False,
    )
    page = _held_page(eager, response, pause)
    pause.released.set()
    ended = _settle(eager, response)

    # Assert
    assert "Validating clean.csv to compare" in page
    assert ended.headers["location"].startswith(f"/returns/{broken.return_id}/compare?against=")


# ---------------------------------------------------------------------------
# The progress page moves on the moment the work ends
# ---------------------------------------------------------------------------


class _Asked:
    """One request made from a thread of its own, and its answer once it has one."""

    def __init__(self, client: TestClient, address: str) -> None:
        self.response: httpx.Response | None = None
        self.answered = threading.Event()
        self._thread = threading.Thread(target=self._ask, args=(client, address), daemon=True)
        self._thread.start()

    def _ask(self, client: TestClient, address: str) -> None:
        try:
            self.response = client.get(address, follow_redirects=False)
        finally:
            self.answered.set()

    def answer(self) -> httpx.Response:
        """The answer, waited for."""
        assert self.answered.wait(PATIENCE), "the request was never answered"
        assert self.response is not None, "the request failed"
        return self.response


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float | None]:
    """Each wait the progress page makes for a task's work, by how long it allowed."""
    made: list[float | None] = []
    real_wait = Task.wait

    def recorded(task: Task, timeout: float | None) -> bool:
        made.append(timeout)
        return real_wait(task, timeout)

    monkeypatch.setattr(Task, "wait", recorded)
    return made


def _held_task(client: TestClient, pause: _Pause, path: Path) -> str:
    """Start opening ``path`` and hold it partway through its rules; the task's address."""
    response = client.post("/open", data={"path": str(path), **HEADER_FORM}, follow_redirects=False)
    assert response.status_code == 303, response.text
    assert pause.reached.wait(PATIENCE), "the work never reached the rules"
    return response.headers["location"]


def test_a_progress_page_waited_on_answers_when_the_work_ends_and_not_before(
    eager: TestClient, pause: _Pause, broken_csv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange — only the work ending can answer: the interval outlasts the test.
    monkeypatch.setattr(task_pages, "REFRESH_SECONDS", NEVER)
    address = _held_task(eager, pause, broken_csv)

    # Act
    asked = _Asked(eager, f"{address}?wait=1")
    wait_until(lambda: parked_inside(task_pages.TaskPages.task) == 1 or asked.answered.is_set())
    answered_while_held = asked.answered.is_set()
    pause.released.set()
    ended = asked.answer()

    # Assert
    assert not answered_while_held, "the page answered while the work was still going"
    assert ended.status_code == 303
    assert ended.headers["location"].startswith("/returns/")


def test_a_progress_page_waited_on_is_drawn_again_while_the_work_goes_on(
    eager: TestClient,
    pause: _Pause,
    broken_csv: Path,
    monkeypatch: pytest.MonkeyPatch,
    waits: list[float | None],
) -> None:
    # Arrange — an interval short enough to sit out.
    monkeypatch.setattr(task_pages, "REFRESH_SECONDS", 0.01)
    address = _held_task(eager, pause, broken_csv)
    waits.clear()

    # Act
    page = eager.get(f"{address}?wait=1", follow_redirects=False)
    pause.released.set()

    # Assert — it waited the interval, no longer, then drew the page and asked again.
    assert waits == [0.01]
    assert page.status_code == 200
    assert f'content="0; url={address}?wait=1"' in page.text
    assert f"{HELD_AT} of {pause.total:,} rules evaluated" in _text(unescape(page.text))


def test_the_first_progress_page_is_drawn_without_waiting(
    eager: TestClient,
    pause: _Pause,
    broken_csv: Path,
    monkeypatch: pytest.MonkeyPatch,
    waits: list[float | None],
) -> None:
    """The page a form sends the person to shows where the work stands at once."""
    # Arrange — short, so a page that waited anyway would still be drawn, and counted.
    monkeypatch.setattr(task_pages, "REFRESH_SECONDS", 0.01)
    address = _held_task(eager, pause, broken_csv)
    waits.clear()

    # Act
    page = eager.get(address, follow_redirects=False)
    pause.released.set()

    # Assert
    assert page.status_code == 200
    assert waits == []


def test_finished_work_answers_at_once_however_it_is_asked_for(
    eager: TestClient, pause: _Pause, broken_csv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange — the work has ended; an answer that sat out the interval would outlast the test.
    monkeypatch.setattr(task_pages, "REFRESH_SECONDS", NEVER)
    address = _held_task(eager, pause, broken_csv)
    pause.released.set()
    wait_until(lambda: eager.get(address, follow_redirects=False).status_code == 303)

    # Act
    plain = eager.get(address, follow_redirects=False)
    waited_on = _Asked(eager, f"{address}?wait=1").answer()

    # Assert
    assert plain.status_code == waited_on.status_code == 303
    assert waited_on.headers["location"] == plain.headers["location"]


def test_another_page_is_answered_while_a_progress_page_is_waited_on(
    workspace: Workspace, pause: _Pause, broken_csv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait is held in a worker thread: held on the server's one loop, it would freeze every page."""
    # Arrange — one loop for every request, as the real server has.
    monkeypatch.setattr(task_pages, "REFRESH_SECONDS", NEVER)
    with TestClient(create_app(workspace, progress_after=0.0), base_url=BASE_URL) as shared:
        address = _held_task(shared, pause, broken_csv)
        held = _Asked(shared, f"{address}?wait=1")
        wait_until(lambda: parked_inside(task_pages.TaskPages.task) == 1)

        # Act
        other = _Asked(shared, "/")
        answered = other.answered.wait(PATIENCE)
        pause.released.set()
        held.answer()

    # Assert
    assert answered, "a page asked for while another request waited was not answered"
    assert other.answer().status_code == 200


# ---------------------------------------------------------------------------
# A first comparison
# ---------------------------------------------------------------------------


@pytest.fixture
def comparing(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Every comparison of two returns, held until the event is set."""
    released, real_compare = threading.Event(), workspace_module.compare_returns

    def compare_held(*args: Any, **kwargs: Any) -> Any:
        assert released.wait(PATIENCE), "the test never let the comparison go on"
        return real_compare(*args, **kwargs)

    monkeypatch.setattr(workspace_module, "compare_returns", compare_held)
    return released


def test_a_first_comparison_shows_its_progress_then_the_comparison(
    eager: TestClient,
    workspace: Workspace,
    broken: OpenedReturn,
    clean_csv: Path,
    comparing: threading.Event,
) -> None:
    # Arrange
    clean = workspace.open(clean_csv, HEADER)
    address = f"/returns/{broken.return_id}/compare?against={clean.return_id}"

    # Act
    response = eager.get(address, follow_redirects=False)
    page = unescape(eager.get(response.headers["location"]).text)
    comparing.set()
    ended = _settle(eager, response)

    # Assert — the progress page, then the page that was asked for.
    assert response.status_code == 303
    assert response.headers["location"].startswith("/tasks/")
    assert "Comparing broken.csv with clean.csv" in page
    assert _state(page, PHASE_RULES) == "current"
    assert ended.headers["location"] == address
    assert 'id="counts"' in eager.get(address).text


def test_a_comparison_done_within_a_moment_is_drawn_at_once(
    client: TestClient, workspace: Workspace, broken: OpenedReturn, clean_csv: Path
) -> None:
    """As before the comparison ran as a task: no progress page, no redirect."""
    # Arrange
    clean = workspace.open(clean_csv, HEADER)

    # Act
    response = client.get(
        f"/returns/{broken.return_id}/compare?against={clean.return_id}", follow_redirects=False
    )

    # Assert
    assert response.status_code == 200
    assert 'id="counts"' in response.text


# ---------------------------------------------------------------------------
# Re-validating with an override, and building
# ---------------------------------------------------------------------------


def test_drafting_an_override_shows_the_revalidation_then_returns_to_the_grid(
    eager: TestClient, workspace: Workspace, broken: OpenedReturn, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange — hold the re-validation the draft calls for; a page drawn meanwhile is not held.
    held, real_working = _Pause(), workspace.working

    def working_held(opened: OpenedReturn, *, progress: ProgressCallback | None = None) -> Any:
        return real_working(opened, progress=held.watching(progress) if progress else None)

    monkeypatch.setattr(workspace, "working", working_held)
    base = f"/returns/{broken.return_id}"
    back = base + GRID

    # Act
    response = eager.post(
        f"{base}/adjustments",
        data={
            **CELL,
            "col": "0010",
            "data_type": "monetary",
            "value": "0",
            "reason": "R",
            "next": back,
        },
        follow_redirects=False,
    )
    page = _held_page(eager, response, held)
    held.released.set()
    ended = _settle(eager, response)

    # Assert
    assert "with its drafted overrides" in page
    assert 'data-phase="reading"' not in page, "an opened return is not read again"
    assert _state(page, PHASE_RULES) == "current"
    assert ended.headers["location"] == back
    assert "1 drafted override applied" in eager.get(back).text


def test_a_build_shows_writing_as_its_last_step(
    eager: TestClient,
    broken: OpenedReturn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange — hold the build's own validation partway through its rules.
    held, real_build = _Pause(), filing_pages.build_package

    def build_held(*args: Any, progress: ProgressCallback | None = None, **kwargs: Any) -> int:
        return real_build(*args, progress=held.watching(progress), **kwargs)

    monkeypatch.setattr(filing_pages, "build_package", build_held)
    base = f"/returns/{broken.return_id}"

    # Act
    response = eager.post(
        f"{base}/build",
        data={"directory": str(tmp_path / "out"), "force": "yes"},
        follow_redirects=False,
    )
    page = _held_page(eager, response, held)
    held.released.set()
    ended = _settle(eager, response)

    # Assert
    assert f"Building the filing package for {broken.name}" in page
    assert _state(page, PHASE_WRITING) == "pending"
    assert ended.headers["location"] == f"{base}/filing#package"
    assert [event.phase for event in held.heard][-1] == PHASE_WRITING


# ---------------------------------------------------------------------------
# The workspace reports what the pages show
# ---------------------------------------------------------------------------


def test_opening_in_the_workspace_reports_reading_then_validating(
    workspace: Workspace, broken_csv: Path
) -> None:
    # Arrange
    heard: list[Progress] = []

    # Act
    opened = workspace.open(broken_csv, HEADER, progress=heard.append)

    # Assert
    phases = [event.phase for event in heard]
    assert phases[:2] == [PHASE_READING, PHASE_STRUCTURE]
    assert set(phases[2:]) == {PHASE_RULES}
    assert opened.validation.report is not None
    assert heard[-1].done == heard[-1].total == opened.validation.report.rules_enforced
