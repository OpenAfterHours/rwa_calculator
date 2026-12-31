"""Dropping a file on the box that chooses a return, on each page that has one.

The drop itself is the browser's work. What is held here is what the page gives it:
the script and the box it acts on, and an ordinary file field that chooses, sends
and names a file with no script at all.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn

SCRIPT = "/static/file-drop.js"


@pytest.fixture(params=["open", "compare"])
def page(request: pytest.FixtureRequest, client: TestClient, broken: OpenedReturn) -> str:
    """Each page with a box to choose a return in."""
    addresses = {"open": "/", "compare": f"/returns/{broken.return_id}/compare"}
    return client.get(addresses[request.param]).text


def _box(page: str) -> str:
    (box,) = re.findall(r'<label class="dropzone".*?</label>', page, flags=re.DOTALL)
    return box


def test_the_page_carries_the_script_that_takes_a_dropped_file(
    page: str, client: TestClient
) -> None:
    # Act
    script = client.get(SCRIPT)

    # Assert
    assert page.count(f'<script src="{SCRIPT}" defer></script>') == 1
    assert script.status_code == 200


def test_the_box_has_every_part_the_script_looks_for(page: str, client: TestClient) -> None:
    # Arrange
    looked_for = set(re.findall(r'zone\.querySelector\("\[?([\w-]+)', client.get(SCRIPT).text))

    # Act
    box = _box(page)

    # Assert
    assert looked_for == {"input", "data-drop-hint", "data-drop-refused"}
    assert all(part in box for part in looked_for)


def test_the_box_offers_dropping_only_once_the_script_runs(page: str) -> None:
    """With scripts off, a file dropped on the box is not taken, so nothing says it is."""
    # Act
    box = _box(page)

    # Assert
    assert re.search(r"<span data-drop-hint hidden>[^<]*drop[^<]*</span>", box)
    assert re.search(r"<span [^>]*data-drop-refused hidden></span>", box)
    assert "drop" not in re.sub(r"<[^>]*>", "", re.sub(r"<span[^>]* hidden>.*?</span>", "", box))


def test_the_file_is_still_chosen_with_an_ordinary_file_field(page: str) -> None:
    # Assert
    assert '<input type="file" name="file" accept=".parquet,.csv,.xlsx,.xbrl,.zip">' in _box(page)
