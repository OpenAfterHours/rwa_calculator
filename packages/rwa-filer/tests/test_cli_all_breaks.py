"""The CLI can show every rule break without changing the validation or filing."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from detail_builders import HEADER_ARGS, HEADER_FIELDS, group_files
from many_breaks_returns import PLACES, RULE, UNADJUSTED_CSV
from rwa_filer.cli import EXIT_FAILED, main
from rwa_filer.readers import open_source
from rwa_filer.validate.report import render_text
from rwa_filer.validate.returns import validate_return

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def broken_csv(tmp_path: Path) -> Path:
    path = tmp_path / "multiple-breaks.csv"
    path.write_text(UNADJUSTED_CSV, encoding="utf-8")
    return path


def _places(text: str, rule: str) -> set[str]:
    rule_heading = next(line for line in text.splitlines() if line.startswith(f"  {rule} ("))
    lines = text.split(rule_heading + "\n", 1)[1].splitlines()
    result = set()
    for line in lines:
        if not line.startswith("    at "):
            break
        place, cells = line.removeprefix("    at ").split(": ", 1)
        assert cells
        result.add(place)
    return result


@pytest.mark.parametrize("command", ["validate", "build"])
@pytest.mark.parametrize("with_evidence", [False, True])
def test_text_lists_all_twelve_breaks_and_verdict_is_unchanged(
    broken_csv: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    with_evidence: bool,
) -> None:
    args = [command, str(broken_csv), *HEADER_ARGS]
    if command == "build":
        args += ["--out", str(tmp_path / "filing")]
    if with_evidence:
        args += ["--evidence", str(tmp_path / "trace.jsonl"), "--no-timestamp"]

    assert main(args) == EXIT_FAILED
    default = capsys.readouterr().out
    assert "Rule break details:" not in default

    assert main([*args, "--all-breaks"]) == EXIT_FAILED
    output = capsys.readouterr().out
    assert f"  {RULE} (ERROR) breaks in 12 of 12 evaluation(s):" in output
    assert _places(output, RULE) == set(PLACES)
    assert not (tmp_path / "filing").exists()


def test_json_already_includes_all_twelve_with_or_without_flag(
    broken_csv: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["validate", str(broken_csv), *HEADER_ARGS, "--format", "json"]
    assert main(args) == EXIT_FAILED
    original = json.loads(capsys.readouterr().out)
    assert main([*args, "--all-breaks"]) == EXIT_FAILED
    assert json.loads(capsys.readouterr().out) == original
    result = next(item for item in original["rules"] if item["rule_id"] == RULE)
    assert {failure["place"] for failure in result["failures"]} == set(PLACES)


@pytest.mark.parametrize(
    ("opts", "visible"),
    [
        (["--hide-zero-null-errors"], {"column of v0 0010, row of v0 0170, sheet of v0 0003"}),
        (["--errors-only"], set()),
    ],
)
def test_text_detail_respects_review_filters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], opts: list[str], visible: set[str]
) -> None:
    source = tmp_path / "empty-cells.csv"
    source.write_text(
        "table,sheet,row,column,value\n"
        "OF07.00.01.01,0002,0170,0010,0\n"
        "OF07.00.01.01,0003,0170,0010,0.01\n"
        "OF08.01.01.01,0006,0010,0101,0\n",
        encoding="utf-8",
    )
    args = ["validate", str(source), *HEADER_ARGS, "--all-breaks", *opts]
    assert main(args) == EXIT_FAILED
    text = capsys.readouterr().out
    if visible:
        assert _places(text, "boe_b0430") == visible
        assert "; 1 hidden by filters:" in text
    else:
        assert "boe_b0430" not in text
        assert _places(text, "boe_b1039")


def test_build_keeps_group_selection_and_filing_bytes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, combined = group_files(tmp_path)
    args = [
        "build",
        str(combined),
        *HEADER_ARGS,
        "--breakdown",
        "reporting_unit",
        "--group-code",
        "Group",
        "--name",
        "return",
        "--force",
        "--no-timestamp",
    ]
    assert main([*args, "--out", str(tmp_path / "default")]) == EXIT_FAILED
    capsys.readouterr()
    assert main([*args, "--out", str(tmp_path / "detailed"), "--all-breaks"]) == EXIT_FAILED
    assert _places(capsys.readouterr().out, "boe_b0708")
    for filename in ("return.xbrl", "return.manifest.json"):
        assert (tmp_path / "default" / filename).read_bytes() == (
            tmp_path / "detailed" / filename
        ).read_bytes()


def test_validate_keeps_the_group_breakdown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, combined = group_files(tmp_path)
    args = [
        "validate",
        str(combined),
        *HEADER_ARGS,
        "--breakdown",
        "reporting_unit",
        "--group-code",
        "Group",
    ]
    status = main(args)
    original = capsys.readouterr().out
    assert main([*args, "--all-breaks"]) == status
    detailed = capsys.readouterr().out
    marker = "Validated group 'Group'"
    assert (
        original.partition(marker)[2]
        and detailed.partition(marker)[2] == original.partition(marker)[2]
    )
    assert _places(detailed, "boe_b0708")


def test_capped_validation_does_not_claim_to_list_every_break(broken_csv: Path) -> None:
    source = open_source(broken_csv, HEADER_FIELDS)
    validation = validate_return(source.ret, release=source.release, max_failures=2)
    text = render_text(source.ret, validation, all_breaks=True)
    assert f"  {RULE} (ERROR) breaks in 12 of 12 evaluation(s); 10 not recorded:" in text
    assert len(_places(text, RULE)) == 2


def test_all_breaks_does_not_reintroduce_low_materiality_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "warning.csv"
    source.write_text(
        "table,sheet,row,column,value\nOF08.03.01.01,0012,0070,0010,-5\n",
        encoding="utf-8",
    )
    args = ["validate", str(source), *HEADER_ARGS, "--warning-materiality", "5.01"]
    status = main(args)
    capsys.readouterr()
    assert main([*args, "--all-breaks"]) == status
    assert "boe_b0317" not in capsys.readouterr().out
