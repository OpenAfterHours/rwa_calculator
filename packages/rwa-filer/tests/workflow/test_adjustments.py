"""Cell adjustments: applied whole or not at all, with the before and after kept."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from pack_builders import build_return
from rwa_filer.model import DECIMALS_EXACT, CanonicalReturn
from rwa_filer.workflow.adjustments import (
    ACTION_CHANGE,
    ACTION_NONE,
    ACTION_REMOVE,
    ACTION_SET,
    Adjustment,
    AdjustmentError,
    apply_adjustments,
    read_adjustments,
)

T01 = "T01.00.01.01"
T02 = "T02.00.01.01"


def base() -> CanonicalReturn:
    return build_return(
        pl.DataFrame(
            {
                "table": [T01, T01, T02],
                "sheet": [None, None, "0001"],
                "row": ["0010", "0020", "0010"],
                "column": ["0010", "0010", "0010"],
                "value": [100.0, 60.0, 5.0],
                "decimals": [2, None, None],
            }
        )
    )


def cells(ret: CanonicalReturn) -> dict[tuple[str, str | None, str], float | None]:
    return {
        (table, sheet, row): value
        for table, sheet, row, value in ret.facts.select("table", "sheet", "row", "value").rows()
    }


def test_a_cell_the_return_reports_twice_is_still_reported_twice() -> None:
    """Adjusting one cell does not decide which copy of another is the return's."""
    # Arrange
    ret = base()
    copy = ret.facts.filter(pl.col("table") == T02).head(1)
    twice = CanonicalReturn.from_frame(
        ret.header, pl.concat([ret.facts, copy.with_columns(pl.lit(7.0).alias("value"))])
    )

    # Act
    adjusted, _applied = apply_adjustments(
        twice, [Adjustment(T01, "0010", "0010", "Restated", value=110.0)]
    )

    # Assert
    assert adjusted.facts.height == twice.facts.height
    assert 7.0 in adjusted.facts["value"].to_list()


def test_adjusting_a_cell_reported_twice_settles_it_and_says_what_it_held() -> None:
    # Arrange
    ret = base()
    copy = ret.facts.filter((pl.col("table") == T01) & (pl.col("row") == "0010")).head(1)
    held = copy["value"].item()
    twice = CanonicalReturn.from_frame(
        ret.header, pl.concat([ret.facts, copy.with_columns(pl.lit(7.0).alias("value"))])
    )

    # Act
    adjusted, (applied,) = apply_adjustments(
        twice, [Adjustment(T01, "0010", "0010", "The second copy was wrong", value=held)]
    )

    # Assert
    assert adjusted.facts.height == ret.facts.height
    assert applied.before == f"{held:.15g} and 7"
    assert applied.action == ACTION_CHANGE


def test_a_cell_is_changed_set_or_removed_and_the_rest_is_untouched() -> None:
    # Arrange
    batch = [
        Adjustment(T01, "0010", "0010", "Restated after the ledger close", value=110.0),
        Adjustment(T01, "0030", "0010", "Part two was omitted by the feed", value=50.0),
        Adjustment(T02, "0010", "0010", "Not our exposure", sheet="0001", remove=True),
    ]

    # Act
    adjusted, applied = apply_adjustments(base(), batch)

    # Assert
    assert cells(adjusted) == {
        (T01, None, "0010"): 110.0,
        (T01, None, "0020"): 60.0,
        (T01, None, "0030"): 50.0,
    }
    assert [(item.action, item.before, item.after) for item in applied] == [
        (ACTION_CHANGE, 100.0, 110.0),
        (ACTION_SET, None, 50.0),
        (ACTION_REMOVE, 5.0, None),
    ]


def test_the_original_return_is_not_modified() -> None:
    # Arrange
    original = base()

    # Act
    apply_adjustments(original, [Adjustment(T01, "0010", "0010", "why", value=1.0)])

    # Assert
    assert cells(original)[(T01, None, "0010")] == 100.0


def test_a_changed_cell_keeps_its_stated_accuracy_unless_restated() -> None:
    # Act
    kept, _ = apply_adjustments(base(), [Adjustment(T01, "0010", "0010", "why", value=1.0)])
    restated, _ = apply_adjustments(
        base(), [Adjustment(T01, "0010", "0010", "why", value=1.0, decimals=-3)]
    )

    # Assert
    def accuracy(ret: CanonicalReturn) -> int | None:
        return ret.facts.filter(pl.col("row") == "0010", pl.col("table") == T01)["decimals"][0]

    assert (accuracy(kept), accuracy(restated)) == (2, -3)


def test_setting_a_cell_to_what_it_already_holds_is_recorded_as_no_change() -> None:
    _, applied = apply_adjustments(base(), [Adjustment(T01, "0010", "0010", "why", value=100.0)])

    assert applied[0].action == ACTION_NONE


def test_the_record_of_an_adjustment_carries_the_cell_the_figures_and_the_reason() -> None:
    _, applied = apply_adjustments(
        base(), [Adjustment(T02, "0010", "0010", "Wrong class", sheet="0001", value=7.0)]
    )

    assert applied[0].as_record() == {
        "cell": f"{T02}[z0001][r0010][c0010]",
        "table": T02,
        "sheet": "0001",
        "open_key": None,
        "row": "0010",
        "column": "0010",
        "action": ACTION_CHANGE,
        "before": 5.0,
        "after": 7.0,
        "reason": "Wrong class",
    }


@pytest.mark.parametrize(
    ("adjustment", "problem"),
    [
        (Adjustment(T01, "0010", "0010", " ", value=1.0), "gives no reason"),
        (Adjustment(T01, "0010", "0010", "why"), "exactly one of a value and a text value"),
        (
            Adjustment(T01, "0010", "0010", "why", value=1.0, text_value="x"),
            "exactly one of a value and a text value",
        ),
        (Adjustment(T01, "0099", "0010", "why", remove=True), "does not report"),
        (Adjustment(T01, "0010", "0010", "why", value=1.0, remove=True), "both removes"),
        (Adjustment("", "0010", "0010", "why", value=1.0), "does not name a table"),
    ],
    ids=["no-reason", "no-value", "two-values", "remove-absent", "remove-and-set", "no-cell"],
)
def test_an_adjustment_that_cannot_be_applied_stops_the_whole_batch(
    adjustment: Adjustment, problem: str
) -> None:
    # Arrange — a good adjustment first: it must not be applied either.
    good = Adjustment(T01, "0020", "0010", "why", value=61.0)

    # Act / Assert
    with pytest.raises(AdjustmentError, match=problem) as raised:
        apply_adjustments(base(), [good, adjustment])
    assert len(raised.value.problems) == 1


def test_two_adjustments_to_one_cell_are_refused() -> None:
    batch = [
        Adjustment(T01, "0010", "0010", "first", value=1.0),
        Adjustment(T01, "0010", "0010", "second", value=2.0),
    ]

    with pytest.raises(AdjustmentError, match="repeats a cell"):
        apply_adjustments(base(), batch)


def test_adjustments_are_read_from_csv(tmp_path: Path) -> None:
    # Arrange — codes as a spreadsheet leaves them; a blank value with remove.
    path = tmp_path / "adjustments.csv"
    path.write_text(
        "Table,Sheet,Row,Column,Value,Text_Value,Reason,Remove\n"
        f"{T01},,0010,0010,110.5,,Restated,\n"
        f"{T02},0001,0010,0010,,,Not ours,yes\n"
        f"{T01},,0010,0030,,a note,Comment added,\n"
    )

    # Act
    batch = read_adjustments(path)

    # Assert
    assert batch == [
        Adjustment(T01, "0010", "0010", "Restated", value=110.5),
        Adjustment(T02, "0010", "0010", "Not ours", sheet="0001", remove=True),
        Adjustment(T01, "0010", "0030", "Comment added", text_value="a note"),
    ]


def test_an_adjustments_figures_are_read_as_a_returns_are(tmp_path: Path) -> None:
    """The same text means the same number in both files, and what is no number stays text."""
    # Arrange
    path = tmp_path / "adjustments.csv"
    written = ["1,234.5", "1234,56", "1_000", "nan", "inf", " 7 "]
    path.write_text(
        "table,row,column,value,reason,decimals\n"
        + "".join(f'{T01},00{n}0,0010,"{text}",Why,INF\n' for n, text in enumerate(written, 1))
    )

    # Act
    batch = read_adjustments(path)

    # Assert
    assert [(item.value, item.text_value) for item in batch] == [
        (1234.5, None),
        (None, "1234,56"),
        (None, "1_000"),
        (None, "nan"),
        (None, "inf"),
        (7.0, None),
    ]
    assert {item.decimals for item in batch} == {DECIMALS_EXACT}


def test_an_adjustments_unreadable_decimals_are_refused_and_not_ignored(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "adjustments.csv"
    path.write_text(f"table,row,column,value,reason,decimals\n{T01},0010,0010,5,Why,two\n")

    # Act / Assert
    with pytest.raises(ValueError, match="'two' at T01"):
        read_adjustments(path)


def test_an_adjustments_codes_stored_as_numbers_get_their_leading_zeros_back(
    tmp_path: Path,
) -> None:
    """Without them the adjustment would add row ``10`` and leave row ``0010`` as it was."""
    # Arrange
    path = tmp_path / "adjustments.parquet"
    pl.DataFrame(
        {"table": [T02], "sheet": [1], "row": [10], "column": [10], "value": [6.0], "Reason": ["r"]}
    ).write_parquet(path)

    # Act
    (item,) = read_adjustments(path)

    # Assert
    assert item == Adjustment(T02, "0010", "0010", "r", sheet="0001", value=6.0)


def test_an_adjustments_file_with_a_column_twice_is_refused(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "adjustments.csv"
    path.write_text(f"table,row,column,value,Value,reason\n{T01},0010,0010,5,6,Why\n")

    # Act / Assert
    with pytest.raises(ValueError, match="2 columns named 'value'"):
        read_adjustments(path)


def test_an_adjustments_file_needs_a_reason_column(tmp_path: Path) -> None:
    path = tmp_path / "adjustments.csv"
    path.write_text("table,row,column,value\nT,1,1,1\n")

    with pytest.raises(ValueError, match="missing column.*reason"):
        read_adjustments(path)
    with pytest.raises(ValueError, match="Unsupported adjustments file type"):
        read_adjustments(tmp_path / "adjustments.json")
