"""The sample return: it opens as it comes, and shows what a return with two mistakes shows."""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl
import pytest

from rwa_filer.dash.forms import SAMPLE_AS_IT_COMES, SAMPLE_WITH_THE_FORM
from rwa_filer.sample import SAMPLE_FIELDS, SAMPLE_PATH
from rwa_filer.workflow.triage import KIND_CORRECT

if TYPE_CHECKING:
    from starlette.testclient import TestClient

    from rwa_filer.dash import Workspace

UNIT, GROUP = SAMPLE_FIELDS["breakdown"], SAMPLE_FIELDS["group_code"]
#: The two mistakes: what was typed, and what the rules say it should have been.
TYPED_WRONG = {
    ("OF07.00.01.01", "0008", "0010", "0220"): (6_670_000.0, 6_760_000.0),
    ("OF07.00.01.01", "0007", "0010", "0010"): (1_050_000.0, 1_500_000.0),
}


@pytest.fixture(scope="module")
def rows() -> pl.DataFrame:
    return pl.read_csv(SAMPLE_PATH, infer_schema=False).with_columns(
        pl.col("value").cast(pl.Float64)
    )


def test_the_sample_opens_with_no_script_and_nothing_typed(
    client: TestClient, workspace: Workspace
) -> None:
    # Act — the button on its own, with the form's fields as they stand: empty.
    response = client.post(
        "/open", data={"sample": SAMPLE_AS_IT_COMES, "entity": ""}, follow_redirects=False
    )

    # Assert
    assert response.status_code == 303
    (opened,) = workspace.returns()
    assert opened.name == SAMPLE_PATH.name
    assert opened.ret.header.module == SAMPLE_FIELDS["module"]
    assert opened.detail is not None


def test_the_form_is_filled_in_for_the_sample_and_can_be_changed(
    client: TestClient, workspace: Workspace
) -> None:
    # Arrange
    told = client.post("/open/details", data={"sample": SAMPLE_WITH_THE_FORM}).json()
    assert told["fill"] == SAMPLE_FIELDS

    # Act
    form = {"sample": SAMPLE_WITH_THE_FORM, **told["fill"], "reference_date": "2027-06-30"}
    client.post("/open", data=form)

    # Assert
    (opened,) = workspace.returns()
    assert opened.ret.header.reference_date.isoformat() == "2027-06-30"


def test_the_two_figures_typed_wrong_are_the_two_to_correct(
    client: TestClient, workspace: Workspace
) -> None:
    # Arrange
    client.post("/open", data={"sample": SAMPLE_AS_IT_COMES})
    (opened,) = workspace.returns()

    # Act
    figures = [group.figure for group in workspace.triage(opened).of_kind(KIND_CORRECT)]

    # Assert
    assert {
        (figure.cell[0], figure.cell[1], figure.cell[3], figure.cell[4]): (
            figure.value,
            figure.expected,
        )
        for figure in figures
        if figure is not None
    } == TYPED_WRONG


def test_the_units_add_up_to_the_group_in_every_cell(rows: pl.DataFrame) -> None:
    # Arrange
    cell = ["table", "sheet", "open_key", "row", "column"]
    figures = rows.filter(pl.col("value").is_not_null())
    group = figures.filter(pl.col(UNIT) == GROUP).select(*cell, group="value")
    units = figures.filter(pl.col(UNIT) != GROUP).group_by(cell).agg(units=pl.col("value").sum())

    # Act
    both = units.join(group, on=cell, how="left", nulls_equal=True)

    # Assert
    assert rows[UNIT].n_unique() == 4
    assert both["group"].null_count() == 0
    assert both.filter((pl.col("units") - pl.col("group")).abs() > 0.005).is_empty()
