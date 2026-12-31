"""Home: what it offers, what it says of a chosen file, and the files it hands over."""

from __future__ import annotations

import re
from html import unescape
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from dash_builders import HEADER_FORM, REFERENCE_DATE, make_fileable
from detail_builders import write_detail
from pack_builders import VALID_LEI
from rwa_filer.dash.home import CHECK, TASKS, returns_it_checks
from rwa_filer.extras import MissingExtraError
from rwa_filer.release import release_packs, shipped_releases

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn, Workspace


def _text(page: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", page)))


def _held(page: str) -> dict[str, str]:
    """The text fields of the open form on ``page``, by name."""
    fields = re.findall(r'<input type="(?:text|hidden|date)" name="(\w+)" value="([^"]*)"', page)
    return {name: unescape(value) for name, value in fields if value}


# ---------------------------------------------------------------------------
# What Home offers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.key)
def test_each_task_has_an_address_of_its_own_that_home_links_to(
    client: TestClient, task: object
) -> None:
    # Arrange
    address = "/" if task.key == CHECK else f"/?task={task.key}"

    # Act
    page = client.get(address)

    # Assert
    assert page.status_code == 200
    assert f'<a href="{address}" aria-current="page">' in page.text
    assert page.text.count('aria-current="page">') == 2, "the task, and the Home tab"


def test_an_address_that_names_no_task_checks_a_return(client: TestClient) -> None:
    assert '<a href="/" aria-current="page">' in client.get("/?task=nonsense").text


def test_home_welcomes_with_the_returns_it_checks_until_one_is_open(
    client: TestClient, workspace: Workspace, broken_csv: Path
) -> None:
    # Act
    before = _text(client.get("/").text)
    client.post("/open", data={"path": str(broken_csv), **HEADER_FORM})
    after = _text(client.get("/").text)

    # Assert
    assert "Welcome to rwa-filer" in before
    assert "Returns it can check" in before
    assert "Use the sample return" in before
    assert "Open now" not in before
    assert "What do you want to do?" in after
    assert "Open now" in after
    assert "broken.csv" in after
    assert "Returns it can check" not in after


def test_a_blocked_return_is_listed_with_its_findings_and_a_fixed_one_without(
    client: TestClient, broken: OpenedReturn
) -> None:
    # Act
    blocked = _text(client.get("/").text)
    make_fileable(client, broken)
    fixed = _text(client.get("/").text)

    # Assert
    count = len(broken.validation.blocking)
    assert f"Blocked {count} finding" in blocked
    assert "Submittable" in fixed
    assert "with 2 overrides" in fixed


def test_the_returns_it_checks_are_the_modules_that_are_packaged() -> None:
    # Act
    listed = returns_it_checks()

    # Assert
    packaged = {info.module for version in shipped_releases() for info in release_packs(version)}
    assert {item.module for item in listed} <= packaged
    assert len({item.module for item in listed}) == len(listed)
    assert [item.rules for item in listed] == sorted((item.rules for item in listed), reverse=True)
    assert all(item.name and item.dates and item.rules for item in listed)


# ---------------------------------------------------------------------------
# What a chosen file says of itself
# ---------------------------------------------------------------------------


def test_the_details_of_a_file_on_this_machine_are_read_without_opening_it(
    client: TestClient, workspace: Workspace, tmp_path: Path
) -> None:
    # Arrange
    path = write_detail(tmp_path / "detail.csv")

    # Act
    told = client.post("/open/details", data={"path": str(path)}).json()

    # Assert
    assert told["name"] == "detail.csv"
    assert told["kind"] == "CSV fact table"
    assert told["table"] is True
    assert told["figures"] == 208
    assert told["states"] == {}
    assert told["kept"] == ""
    assert told["columns"] == ["business_unit", "source", "line_id"]
    assert workspace.returns() == []


def test_an_uploaded_file_is_kept_so_validating_it_does_not_send_it_again(
    client: TestClient, workspace: Workspace, broken_csv: Path
) -> None:
    # Arrange
    upload = {"file": ("mine.csv", broken_csv.read_bytes())}
    kept = client.post("/open/details", files=upload).json()["kept"]

    # Act — the form names the file by its key, and carries no file.
    response = client.post("/open", data={"kept": kept, **HEADER_FORM}, follow_redirects=False)

    # Assert
    assert response.status_code == 303
    assert response.headers["location"].startswith("/returns/")
    (opened,) = workspace.returns()
    assert opened.name == "mine.csv"
    assert opened.path.is_relative_to(workspace.directory)


def test_a_refused_upload_is_still_held_with_what_was_typed(
    client: TestClient, workspace: Workspace, broken_csv: Path
) -> None:
    """A browser cannot fill a file field in again: without this the file is asked for twice."""
    # Act — refused twice over: a fact table without its module, then a release without it.
    refused = client.post(
        "/open",
        files={"file": ("mine.csv", broken_csv.read_bytes())},
        data={"entity": VALID_LEI, "reference_date": REFERENCE_DATE},
    )
    held = _held(refused.text)
    again = client.post("/open", data={**held, "module": "PRA001", "taxonomy": "9.9.9"})
    opened = client.post("/open", data={**_held(again.text), "module": "PRA001"})

    # Assert
    assert refused.status_code == again.status_code == 400
    assert "Using mine.csv , which is already here" in _text(refused.text)
    assert held["entity"] == VALID_LEI
    assert held["reference_date"] == REFERENCE_DATE
    assert "path" not in held
    assert held["kept"] == _held(again.text)["kept"]
    assert opened.status_code == 200
    assert [item.name for item in workspace.returns()] == ["mine.csv"]


def test_a_file_no_longer_held_is_asked_for_again(client: TestClient) -> None:
    # Act
    asked = client.post("/open/details", data={"kept": "0123456789abcdef"})
    sent = client.post("/open", data={"kept": "0123456789abcdef", **HEADER_FORM})

    # Assert
    assert asked.status_code == sent.status_code == 400
    assert "no longer held here" in asked.json()["error"]
    assert "no longer held here" in sent.text


def test_a_file_that_cannot_be_read_is_answered_with_the_reason(
    client: TestClient, tmp_path: Path
) -> None:
    # Act
    absent = client.post("/open/details", data={"path": str(tmp_path / "absent.xbrl")})
    wrong = client.post("/open/details", files={"file": ("notes.docx", b"PK")})
    nothing = client.post("/open/details", data={})

    # Assert
    assert {absent.status_code, wrong.status_code, nothing.status_code} == {400}
    assert "file not found" in absent.json()["error"]
    assert "unsupported file type '.docx'" in wrong.json()["error"]
    assert "Choose a file to open" in nothing.json()["error"]


# ---------------------------------------------------------------------------
# The other tasks
# ---------------------------------------------------------------------------


def test_comparing_from_home_opens_the_later_version_then_asks_for_the_earlier(
    client: TestClient, workspace: Workspace, broken_csv: Path
) -> None:
    # Arrange
    page = client.get("/?task=compare").text
    assert '<input type="hidden" name="then" value="compare">' in page

    # Act
    response = client.post(
        "/open",
        data={"path": str(broken_csv), **HEADER_FORM, "then": "compare"},
        follow_redirects=False,
    )

    # Assert
    (opened,) = workspace.returns()
    assert response.headers["location"] == f"/returns/{opened.return_id}/compare"
    assert f'href="/returns/{opened.return_id}/compare"' in client.get("/?task=compare").text


def test_a_comparison_refused_on_home_is_shown_again_as_a_comparison(client: TestClient) -> None:
    # Act
    page = client.post("/open", data={"path": "/absent.xbrl", "then": "compare"})

    # Assert
    assert page.status_code == 400
    assert "file not found" in page.text
    assert '<a href="/?task=compare" aria-current="page">' in page.text
    assert '<input type="hidden" name="then" value="compare">' in page.text


def test_a_blank_workbook_is_the_one_the_command_line_writes(client: TestClient) -> None:
    # Arrange
    openpyxl = pytest.importorskip("openpyxl")

    # Act
    response = client.get("/blank-workbook?module=LVR001")

    # Assert
    assert response.status_code == 200
    assert re.search(r'filename="LVR001-[\d.]+\.xlsx"', response.headers["content-disposition"])
    sheets = openpyxl.load_workbook(BytesIO(response.content), read_only=True).sheetnames
    assert sheets[0] == "Return"
    assert len(sheets) > 1


def test_a_workbook_for_a_module_that_is_not_packaged_is_refused(client: TestClient) -> None:
    # Act
    response = client.get("/blank-workbook?module=XYZ999")

    # Assert
    assert response.status_code == 400
    assert "The workbook could not be written" in response.text
    assert "XYZ999" in response.text


def test_a_workbook_without_the_excel_extra_is_refused_with_the_remedy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    def missing_extra(*_args: object, **_kwargs: object) -> None:
        raise MissingExtraError("Install the rwa-filer[excel] extra.", name="openpyxl")

    monkeypatch.setattr("rwa_filer.readers.excel.write_workbook", missing_extra)

    # Act
    response = client.get("/blank-workbook?module=LVR001")

    # Assert
    assert response.status_code == 400
    assert "rwa-filer[excel]" in response.text


def test_looking_up_a_rule_goes_to_its_module_with_the_search_made(client: TestClient) -> None:
    # Act
    response = client.get("/reference?module=PRA001&q=boe_b0736", follow_redirects=False)
    page = client.get(response.headers["location"]).text

    # Assert
    assert response.status_code == 303
    assert response.headers["location"] == "/reference/PRA001?q=boe_b0736"
    assert "boe_b0736" in page
    assert "1 rule" in _text(page)


def test_looking_up_a_rule_never_leaves_the_reference_pages(client: TestClient) -> None:
    # Act
    response = client.get("/reference?module=//elsewhere.example/", follow_redirects=False)

    # Assert
    assert response.headers["location"] == "/reference/%2F%2Felsewhere.example%2F"
