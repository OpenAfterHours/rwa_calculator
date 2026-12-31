"""Dropping a file on a page that opens a return, and having it read there, on each such page.

The drop itself, and what is then shown, is the browser's work. What is held here
is what the page gives it: the scripts, every part of the page they look for, and
a form that chooses, sends and names a file with no script at all.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from starlette.testclient import TestClient

    from rwa_filer.dash import OpenedReturn

SCRIPTS = ("/static/file-drop.js", "/static/open-form.js")


@pytest.fixture(params=["home", "home-compare", "compare"])
def page(request: pytest.FixtureRequest, client: TestClient, broken: OpenedReturn) -> str:
    """Each page with a form to open a return."""
    addresses = {
        "home": "/",
        "home-compare": "/?task=compare",
        "compare": f"/returns/{broken.return_id}/compare",
    }
    return client.get(addresses[request.param]).text


def _form(page: str) -> str:
    (form,) = re.findall(r'<form class="open-form".*?</form>', page, flags=re.DOTALL)
    return form


def _shown_without_scripts(form: str) -> str:
    """The text of ``form`` a person reads with scripts off."""
    without = re.sub(r"<(\w+)[^>]*\bwith-js\b.*?</\1>", "", form, flags=re.DOTALL)
    return re.sub(r"<[^>]*>", "", without)


@pytest.mark.parametrize("script", SCRIPTS)
def test_the_page_carries_each_script_once(page: str, client: TestClient, script: str) -> None:
    # Act
    served = client.get(script)

    # Assert
    assert page.count(f'<script src="{script}" defer></script>') == 1
    assert served.status_code == 200


def test_the_form_has_every_part_the_scripts_look_for(page: str, client: TestClient) -> None:
    # Arrange
    code = "".join(client.get(script).text for script in SCRIPTS)
    parts = {f"data-{name}" for name in re.findall(r'\bpart\("([\w-]+)"\)', code)}
    parts |= set(re.findall(r'form\.querySelector\("\[([\w-]+)\]"\)', code))
    groups = {f'data-group="{name}"' for name in re.findall(r'\bgroup\("(\w+)"\)', code)}
    listed = re.search(r"const FIELDS = \[(.*?)\]", code, flags=re.DOTALL)
    assert listed is not None
    fields = {f'name="{name}"' for name in re.findall(r'"(\w+)"', listed.group(1))}
    fields |= {'name="kept"', 'name="path"', 'type="file"'}

    # Act
    form = _form(page)

    # Assert
    assert len(parts) > 10
    assert len(groups) == 3
    assert len(fields) > 10
    assert [part for part in parts | groups | fields if part not in form] == []


def test_the_form_offers_dropping_only_once_the_scripts_run(page: str) -> None:
    """With scripts off, a file dropped on the page is not taken, so nothing says it is."""
    # Act
    form = _form(page)

    # Assert
    assert re.search(r'<span class="with-js" data-drop-title>Drop [^<]*here</span>', form)
    assert "drop" not in _shown_without_scripts(form).lower()


def test_the_file_is_still_chosen_with_an_ordinary_file_field(page: str) -> None:
    # Assert
    assert '<input type="file" name="file" accept=".parquet,.csv,.xlsx,.xbrl,.zip">' in _form(page)
