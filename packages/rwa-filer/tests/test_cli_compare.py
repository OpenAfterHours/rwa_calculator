"""
``rwa-filer compare`` — a return beside a baseline, from the command line.

The returns are the comparison tests' corporates returns written as CSV fact
tables, the form a person most often has from another system. ``--templates``
is tried on the two-template return: OF 07.00 and OF 02.00 in one file, so a
comparison can be limited to either.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from compare_builders import (
    SHARED_IN_OWN_FUNDS,
    corporate_csv,
    two_template_csv,
    two_template_return,
)
from dash_builders import HEADER_ARGS_CLI
from rwa_filer.cli import EXIT_FAILED, EXIT_OK, main
from rwa_filer.xbrl.writer import write_instance


@pytest.fixture
def files(tmp_path: Path) -> dict[str, str]:
    written = {
        "baseline": corporate_csv(risk_weight_row="0200", ecai_columns=True),
        "same": corporate_csv(risk_weight_row="0200", ecai_columns=True),
        "candidate": corporate_csv(risk_weight_row="0220"),
    }
    for name, text in written.items():
        (tmp_path / f"{name}.csv").write_text(text)
    return {name: str(tmp_path / f"{name}.csv") for name in written}


def test_two_equivalent_returns_exit_zero(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", files["baseline"], files["same"], *HEADER_ARGS_CLI])

    assert code == EXIT_OK
    assert capsys.readouterr().out.startswith("EQUIVALENT")


def test_differing_returns_list_their_findings_and_what_each_points_at(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", files["baseline"], files["candidate"], *HEADER_ARGS_CLI])

    text = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert text.startswith("DIFFERENT: 2 findings to explain (1 at candidate.csv, 1 at the inputs)")
    assert (
        "[points at the inputs] 1,000,000 is reported in OF07.00.01.01 Corporates row 0220" in text
    )
    assert "[points at candidate.csv] Only baseline.csv reports OF07.00.01.01 column 0230" in text
    assert "boe_b0703     baseline.csv: holds   candidate.csv: breaks" in text


def test_the_json_record_carries_the_verdict_and_every_finding(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(["compare", files["baseline"], files["candidate"], *HEADER_ARGS_CLI, "--format", "json"])

    record = json.loads(capsys.readouterr().out)
    assert record["equivalent"] is False
    assert [item["points_at"] for item in record["findings"]] == ["inputs", "candidate"]
    assert record["names"] == {"baseline": "baseline.csv", "candidate": "candidate.csv"}


def test_a_tolerance_absorbs_differences_a_source_rounded_away(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fact table states no accuracy; --tolerance says how close counts as the same."""
    (tmp_path / "a.csv").write_text(corporate_csv())
    (tmp_path / "b.csv").write_text(corporate_csv(nudge=400.0))
    paths = [str(tmp_path / "a.csv"), str(tmp_path / "b.csv")]

    exact = main(["compare", *paths, *HEADER_ARGS_CLI])
    tolerant = main(["compare", *paths, *HEADER_ARGS_CLI, "--tolerance", "500"])

    capsys.readouterr()
    assert (exact, tolerant) == (EXIT_FAILED, EXIT_OK)


def test_a_missing_file_is_refused_in_one_line(
    files: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", str(tmp_path / "absent.csv"), files["same"], *HEADER_ARGS_CLI])

    captured = capsys.readouterr()
    assert code == EXIT_FAILED
    assert "absent.csv" in captured.err
    assert captured.out == ""


def test_each_side_says_which_release_it_was_read_against_after_the_verdict(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(["compare", files["baseline"], files["same"], *HEADER_ARGS_CLI])

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("EQUIVALENT")
    assert lines[1].startswith("Baseline: Taxonomy 4.1.1 (default) — PRA001 ")
    assert lines[2].startswith("Candidate: Taxonomy 4.1.1 (default) — PRA001 ")


def test_the_json_record_carries_each_sides_release(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(
        [
            "compare",
            files["baseline"],
            files["same"],
            *HEADER_ARGS_CLI,
            "--taxonomy",
            "4.1.1",
            "--format",
            "json",
        ]
    )

    record = json.loads(capsys.readouterr().out)
    assert {side: item["chosen_by"] for side, item in record["taxonomy"].items()} == {
        "baseline": "version",
        "candidate": "version",
    }


def test_rules_are_judged_as_the_gateway_runs_them_on_the_submission_date(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The 4.1.1 deny list switches boe_b0710 off from 19 October 2026, as validate does."""
    before = [files["baseline"], files["same"], *HEADER_ARGS_CLI, "--format", "json"]

    main(["compare", *before, "--submission-date", "2026-10-18"])
    still_run = json.loads(capsys.readouterr().out)
    main(["compare", *before, "--submission-date", "2026-10-19"])
    switched_off = json.loads(capsys.readouterr().out)

    assert "boe_b0710" in still_run["shared_breaks"]
    assert "boe_b0710" not in switched_off["shared_breaks"]
    assert "boe_b0710" in switched_off["switched_off"]
    assert switched_off["submission_date"] == "2026-10-19"


def test_the_text_names_a_rule_the_gateway_switched_off(
    files: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(
        [
            "compare",
            files["baseline"],
            files["same"],
            *HEADER_ARGS_CLI,
            "--submission-date",
            "2026-10-19",
        ]
    )

    text = capsys.readouterr().out
    assert (
        "boe_b0710 is switched off at the Bank's gateway on 2026-10-19 (validations deny list)"
        in text
    )


# ---------------------------------------------------------------------------
# --templates: a comparison limited to the templates named
# ---------------------------------------------------------------------------


@pytest.fixture
def parallel_run(tmp_path: Path) -> list[str]:
    """Two systems that agree on OF 07.00; rwa-filer's total risk exposure is 250,000 higher."""
    (tmp_path / "old-system.csv").write_text(two_template_csv())
    (tmp_path / "rwa-filer.csv").write_text(two_template_csv(other_risk=250_000.0))
    return [str(tmp_path / "old-system.csv"), str(tmp_path / "rwa-filer.csv"), *HEADER_ARGS_CLI]


def test_templates_limits_the_verdict_to_the_templates_named(
    parallel_run: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    whole = main(["compare", *parallel_run])
    whole_text = capsys.readouterr().out
    scoped = main(["compare", *parallel_run, "--templates", "OF 07.00"])
    scoped_text = capsys.readouterr().out

    assert whole == EXIT_FAILED, "the pair must differ as a whole, or the scope proves nothing"
    assert whole_text.startswith("DIFFERENT: ")
    assert scoped == EXIT_OK
    assert scoped_text.startswith("EQUIVALENT in OF07.00.01: ")
    assert "  compared   OF07.00.01 only" in scoped_text.splitlines()
    assert (
        "  left out   1 other template either return reports: OF02.00.01"
        in scoped_text.splitlines()
    )


def test_a_difference_in_a_template_named_still_exits_non_zero(
    parallel_run: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", *parallel_run, "--templates", "OF 02.00"])

    text = capsys.readouterr().out
    assert code == EXIT_FAILED
    assert text.startswith("DIFFERENT in OF02.00.01: 1 finding to explain")


@pytest.mark.parametrize("named", [["OF 07.00", "OF 02.00"], ["OF 07.00,OF 02.00"]])
def test_several_templates_are_named_one_after_another_or_with_commas(
    parallel_run: list[str], named: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", *parallel_run, "--templates", *named, "--format", "json"])

    record = json.loads(capsys.readouterr().out)
    assert code == EXIT_FAILED
    assert record["scope"]["templates"] == ["OF02.00.01", "OF07.00.01"]
    assert record["scope"]["left_out"] == []


def test_the_json_record_says_what_a_scope_left_out(
    parallel_run: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(["compare", *parallel_run, "--templates", "OF 07.00", "--format", "json"])
    scoped = json.loads(capsys.readouterr().out)
    main(["compare", *parallel_run, "--format", "json"])
    whole = json.loads(capsys.readouterr().out)

    assert scoped["equivalent"] is True
    assert scoped["scope"]["templates"] == ["OF07.00.01"]
    assert scoped["scope"]["left_out"] == ["OF02.00.01"]
    assert "boe_b0222" in scoped["scope"]["rules_not_run"]
    assert {cell["table"] for cell in scoped["cells"]} <= {"OF07.00.01.01"}
    assert whole["scope"] is None


def test_a_template_the_module_does_not_have_is_refused_in_one_line(
    parallel_run: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", *parallel_run, "--templates", "C 07.00"])

    captured = capsys.readouterr()
    assert code == EXIT_FAILED
    assert captured.out == ""
    assert "has no template 'C 07.00'; did you mean OF07.00.01?" in captured.err
    assert len(captured.err.strip().splitlines()) == 1


def test_a_template_neither_file_reports_is_refused_not_called_equivalent(
    parallel_run: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["compare", *parallel_run, "--templates", "OF 09.01"])

    captured = capsys.readouterr()
    assert code == EXIT_FAILED
    assert captured.out == ""
    assert "neither return reports OF09.01.01" in captured.err


# ---------------------------------------------------------------------------
# --templates on XBRL instances: the files a parallel run has from each system
# ---------------------------------------------------------------------------


def _instance(path: Path, **differences: object) -> str:
    """The two-template return written as an XBRL instance, as a system files it."""
    path.write_bytes(write_instance(two_template_return(**differences)).content)
    return str(path)


def test_two_systems_instances_are_compared_on_the_template_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each file names its own entity, date and module: no header options are needed."""
    # Arrange — the instances agree on OF 07.00; rwa-filer's total risk exposure is higher.
    old = _instance(tmp_path / "old-system.xbrl")
    new = _instance(tmp_path / "rwa-filer.xbrl", other_risk=250_000.0)

    # Act
    whole = main(["compare", old, new])
    capsys.readouterr()
    scoped = main(["compare", old, new, "--templates", "OF 07.00"])
    text = capsys.readouterr().out

    # Assert
    assert (whole, scoped) == (EXIT_FAILED, EXIT_OK)
    assert text.startswith("EQUIVALENT in OF07.00.01: ")
    assert "  left out   1 other template either return reports: OF02.00.01" in text.splitlines()


def test_an_instance_and_a_fact_table_agree_on_a_figure_two_templates_share(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An instance holds the SA total once, and reading it shows it in OF 02.00 and
    in OF 07.00. The fact table writes it in OF 02.00 only. In OF 07.00 they agree."""
    # Arrange
    old = _instance(tmp_path / "old-system.xbrl")
    (tmp_path / "rwa-filer.csv").write_text(two_template_csv(shared_figure=SHARED_IN_OWN_FUNDS))
    new = str(tmp_path / "rwa-filer.csv")

    # Act — the instance states thousands; the table states no accuracy.
    code = main(["compare", old, new, *HEADER_ARGS_CLI, "--templates", "OF 07.00"])

    # Assert
    text = capsys.readouterr().out
    assert code == EXIT_OK, text
    assert text.startswith("EQUIVALENT in OF07.00.01: ")
