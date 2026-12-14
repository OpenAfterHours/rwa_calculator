"""
Building an EBA taxonomy release from its publication — ``rwa_filer.eba.release_build``.

Run on the miniature EBA publication ``eba_taxonomy_builders`` lays out (module
``DEMO_OF``): a framework and a dictionary package, an earlier release's
package holding the table the framework reuses, the layout workbook, a sample
instance written from the compiled pack, and two validation rules stated twice
as the EBA states them — a formula file each in the framework
(``eba_rule_builders``) and a row each of the rule workbook — in the folders a
download directory holds them in.

Key responsibilities pinned here:
- The parts are found in the download directory's fixed folders.
- Each module ``releases.json`` dates is compiled, dated as it says, and
  packaged only when every fact of the publisher's sample is a data point.
- A packaged module's rules are written as a rule book the rule engine runs,
  the workbook's deactivations as the release's deny list, and the release
  starts with an empty issue register under its publisher's name.
- The build is the EBA's only: a Bank release, or a publication with no rule
  workbook, is refused before anything is written.
- A packaged release rebuilt from its files is byte-identical.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

import polars as pl
import pytest

import eba_rule_builders as rules
import eba_taxonomy_builders as eba
from pack_builders import VALID_LEI
from rwa_filer import release_build
from rwa_filer.boe.catalogue import rulebook_from
from rwa_filer.boe.deny import deny_list_file, deny_list_from
from rwa_filer.boe.engine import STATUS_FAIL, STATUS_PASS, evaluate_rules
from rwa_filer.boe.issues import issue_register_file
from rwa_filer.eba.linkbase_compiler import compile_pack_from_taxonomy, read_key_codes
from rwa_filer.eba.release_build import (
    EbaFilesError,
    RulesBuild,
    build_eba_release,
    check_eba_release,
    find_eba_files,
)
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.release_build import build_release
from rwa_filer.taxonomy.pack import PACK_FILE, load_pack, write_pack
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from pathlib import Path

pytest.importorskip("openpyxl", reason="the layout workbook needs rwa-filer[excel]")

VERSION = "9.9.9"
KEY = f"{eba.MODULE.lower()}-{VERSION}"
RULEBOOK = f"{eba.MODULE.lower()}-{VERSION}.json"
SAMPLE_NAME = f"{VALID_LEI}_GB_DEMO030000_DEMOOF_2024-12-31_20250101000000000.xbrl"
PUBLISHER = "European Banking Authority"
EBA_ENTRY = {
    "version": VERSION,
    "publisher": PUBLISHER,
    "applies_from": {eba.MODULE: "2022-01-01"},
    "applies_to": {eba.MODULE: "2026-12-31"},
}
#: "First >= Second" on the amount column: the rule the gateway runs.
LIVE_RULE = "v0001_m"
#: The same rule the other way round, which the workbook says was switched off.
SWITCHED_OFF_RULE = "v0002_m"
SWITCHED_OFF_ON = date(2020, 2, 4)


@dataclass(frozen=True)
class Publication:
    """The miniature publication's download folder, and the package root it is built into."""

    source: Path
    root: Path


@pytest.fixture
def publication(tmp_path: Path) -> Publication:
    source = tmp_path / "eba-9.9.9"
    framework = eba.build_framework(source / "framework" / "demo-framework")
    dictionary = eba.build_dictionary(source / "dictionary" / "demo-dictionary")
    (source / "earlier").mkdir()
    earlier = eba.build_earlier_release(source / "earlier" / "demo-2019.zip")
    (source / "layout").mkdir()
    layout = eba.build_layout_workbook(source / "layout" / "Annotated Table Layout Demo.xlsx")
    (source / "samples").mkdir()
    _sample(framework, dictionary, earlier, layout, source / "samples" / SAMPLE_NAME, tmp_path)
    _rules(framework, source / "rules" / "eba-validation-rules.xlsx")

    root = tmp_path / "rwa_filer"
    (root / release_build.PACKS_SUBDIR).mkdir(parents=True)
    _write_releases(root, EBA_ENTRY)
    return Publication(source=source, root=root)


# ---------------------------------------------------------------------------
# Finding the files
# ---------------------------------------------------------------------------


def test_the_publications_parts_are_found_in_their_folders(publication: Publication) -> None:
    # Act
    files = find_eba_files(publication.source)

    # Assert
    assert (files.framework.name, files.dictionary.name) == ("demo-framework", "demo-dictionary")
    assert [path.name for path in files.earlier] == ["demo-2019.zip"]
    assert files.layout is not None and files.layout.suffix == ".xlsx"
    assert files.sample_for(eba.MODULE) == publication.source / "samples" / SAMPLE_NAME
    assert files.workbook == publication.source / "rules" / "eba-validation-rules.xlsx"


def test_a_folder_with_two_framework_packages_is_not_a_publication(
    publication: Publication,
) -> None:
    # Arrange
    (publication.source / "framework" / "another.zip").write_bytes(b"")

    # Act / Assert
    with pytest.raises(EbaFilesError, match="exactly one taxonomy package"):
        find_eba_files(publication.source)


def test_a_folder_without_a_dictionary_is_not_a_publication(publication: Publication) -> None:
    # Arrange
    for path in sorted((publication.source / "dictionary").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()

    # Act / Assert
    with pytest.raises(EbaFilesError, match="dictionary"):
        find_eba_files(publication.source)


# ---------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------


def test_a_module_is_packaged_with_the_dates_releases_json_gives(publication: Publication) -> None:
    # Act
    build = build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    assert [(item.module, item.packaged) for item in build.modules] == [(eba.MODULE, True)]
    info = load_pack(publication.root / release_build.PACKS_SUBDIR / KEY).info
    assert (info.valid_from, info.valid_to) == (date(2022, 1, 1), date(2026, 12, 31))


def test_the_reused_table_is_packaged_from_the_earlier_release(publication: Publication) -> None:
    # Act
    build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    pack = load_pack(publication.root / release_build.PACKS_SUBDIR / KEY)
    assert eba.REUSED_TABLE in pack.tables


def test_a_module_with_no_sample_to_check_it_against_is_not_packaged(
    publication: Publication,
) -> None:
    # Arrange
    (publication.source / "samples" / SAMPLE_NAME).unlink()

    # Act
    build = build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    (refused,) = build.refused
    assert refused.reason == "no sample instance to check it against"
    assert not (publication.root / release_build.PACKS_SUBDIR / KEY).exists()


def test_a_module_whose_sample_has_facts_the_pack_lacks_is_not_packaged(
    publication: Publication,
) -> None:
    # Arrange — the sample's metric renamed to one the module does not have.
    sample = publication.source / "samples" / SAMPLE_NAME
    text = sample.read_text(encoding="utf-8")
    sample.write_text(text.replace("eba_met:mi1", "eba_met:zz999"), encoding="utf-8")

    # Act
    build = build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    (refused,) = build.refused
    assert refused.reason is not None and "no data point of the compiled pack" in refused.reason


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


def test_a_packaged_modules_rules_are_written_as_a_rule_book_the_engine_runs(
    publication: Publication,
) -> None:
    # Act
    build = build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert — what the build says it wrote, and the verdicts of what it wrote:
    # First well below Second (far outside any rounding allowance) breaks the
    # live rule and meets its mirror.
    assert build.rules == (RulesBuild(eba.MODULE, RULEBOOK, rules=2, unsupported={}),)
    book = rulebook_from(
        json.loads((publication.root / release_build.RULEBOOKS_SUBDIR / RULEBOOK).read_text())
    )
    pack = load_pack(publication.root / release_build.PACKS_SUBDIR / KEY)
    results = evaluate_rules(
        _return(first=1_000_000.0, second=2_500_000.0), pack, book.enforced(eba.MODULE)
    )
    assert {result.rule_id: result.status for result in results} == {
        LIVE_RULE: STATUS_FAIL,
        SWITCHED_OFF_RULE: STATUS_PASS,
    }


def test_the_workbooks_deactivations_are_the_releases_deny_list(publication: Publication) -> None:
    # Act
    build = build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    written = publication.root / release_build.DENY_SUBDIR / deny_list_file(VERSION)
    deny_list = deny_list_from(json.loads(written.read_text()))
    assert build.switched_off == 1
    assert [
        (entry.module, entry.rule_id, entry.date_applied, entry.is_deactivation)
        for entry in deny_list.entries
    ] == [(eba.MODULE, SWITCHED_OFF_RULE, SWITCHED_OFF_ON, True)]


def test_the_release_starts_with_an_empty_issue_register_under_its_publisher(
    publication: Publication,
) -> None:
    # Act
    build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    register = json.loads(
        (publication.root / release_build.ISSUES_SUBDIR / issue_register_file(VERSION)).read_text()
    )
    assert (register["release"], register["publisher"], register["issues"]) == (
        VERSION,
        PUBLISHER,
        [],
    )


def test_an_issue_register_that_exists_is_left_as_it_is(publication: Publication) -> None:
    """The register is curated by hand: a rebuild never overwrites it."""
    # Arrange
    register = publication.root / release_build.ISSUES_SUBDIR / issue_register_file(VERSION)
    register.parent.mkdir(parents=True)
    register.write_text("curated by hand")

    # Act
    build_eba_release(VERSION, find_eba_files(publication.source), publication.root)

    # Assert
    assert register.read_text() == "curated by hand"


def test_a_publication_with_no_rule_workbook_is_refused(publication: Publication) -> None:
    # Arrange
    (publication.source / "rules" / "eba-validation-rules.xlsx").unlink()

    # Act / Assert
    with pytest.raises(ValueError, match="validation-rule workbook"):
        build_eba_release(VERSION, find_eba_files(publication.source), publication.root)
    assert list((publication.root / release_build.PACKS_SUBDIR).iterdir()) == []


@pytest.mark.parametrize(
    ("entry", "refusal"),
    [
        pytest.param({"version": VERSION}, "Bank of England release", id="a-bank-release"),
        pytest.param(
            {key: value for key, value in EBA_ENTRY.items() if key != "applies_from"},
            "applies_from",
            id="one-that-dates-no-module",
        ),
    ],
)
def test_the_eba_build_refuses(publication: Publication, entry: dict, refusal: str) -> None:
    # Arrange
    _write_releases(publication.root, entry)

    # Act / Assert
    with pytest.raises(ValueError, match=refusal):
        build_eba_release(VERSION, find_eba_files(publication.source), publication.root)
    assert list((publication.root / release_build.PACKS_SUBDIR).iterdir()) == []


def test_the_banks_build_refuses_a_release_another_publisher_publishes(
    publication: Publication,
) -> None:
    # Act / Assert — before it reads a single file of the (EBA) publication
    with pytest.raises(ValueError, match="European Banking Authority, not the Bank"):
        build_release(
            VERSION, release_build.BankFiles(*(publication.source,) * 2, (), ()), publication.root
        )


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------


def test_a_packaged_release_rebuilt_from_its_files_is_identical(publication: Publication) -> None:
    # Arrange
    files = find_eba_files(publication.source)
    build_eba_release(VERSION, files, publication.root)

    # Act
    differences = check_eba_release(VERSION, files, publication.root)

    # Assert
    assert differences == []


def test_a_packaged_file_that_differs_from_what_the_files_yield_is_reported(
    publication: Publication,
) -> None:
    # Arrange
    files = find_eba_files(publication.source)
    build_eba_release(VERSION, files, publication.root)
    pack_file = publication.root / release_build.PACKS_SUBDIR / KEY / PACK_FILE
    pack_file.write_text(pack_file.read_text(encoding="utf-8") + " ", encoding="utf-8")

    # Act
    differences = check_eba_release(VERSION, files, publication.root)

    # Assert
    assert differences == [f"differs: {release_build.PACKS_SUBDIR.as_posix()}/{KEY}/{PACK_FILE}"]


def test_a_packaged_rule_book_that_differs_from_what_the_files_yield_is_reported(
    publication: Publication,
) -> None:
    # Arrange
    files = find_eba_files(publication.source)
    build_eba_release(VERSION, files, publication.root)
    rule_book = publication.root / release_build.RULEBOOKS_SUBDIR / RULEBOOK
    rule_book.write_text(rule_book.read_text(encoding="utf-8") + " ", encoding="utf-8")

    # Act
    differences = check_eba_release(VERSION, files, publication.root)

    # Assert
    assert differences == [f"differs: {release_build.RULEBOOKS_SUBDIR.as_posix()}/{RULEBOOK}"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sample(  # noqa: PLR0913 - the publication's parts, each needed
    framework: Path, dictionary: Path, earlier: Path, layout: Path, path: Path, scratch: Path
) -> None:
    """A one-fact instance written from the compiled pack, as the publisher's sample would be."""
    compiled = compile_pack_from_taxonomy(
        framework,
        dictionary,
        module=eba.MODULE,
        version=VERSION,
        taxonomy="eba-crr",
        key_codes=read_key_codes(layout),
        earlier_packages=[earlier],
    )
    write_pack(compiled, scratch / "sample-pack", valid_from=date(2022, 1, 1))
    pack = load_pack(scratch / "sample-pack")
    facts = pl.DataFrame(
        [
            {
                "table": eba.CLOSED_TABLE,
                "sheet": "0002",
                "row": "0010",
                "column": "0010",
                "value": 1.0,
            }
        ]
    )
    header = ReturnHeader(VALID_LEI, date(2024, 12, 31), eba.MODULE)
    path.write_bytes(write_instance(CanonicalReturn.from_frame(header, facts), pack).content)


def _rules(framework: Path, workbook: Path) -> None:
    """The publication's two rules: a formula file each, and a workbook row each."""

    def amount(name: str, member: str) -> str:
        return rules.variable(
            name, rules.concept("eba_met:mi1"), rules.explicit("eba_dim:BAS", f"eba_BA:{member}")
        )

    module = eba.MODULE.lower()
    table = eba.CLOSED_TABLE.replace(" ", "_")
    eba.add_validation_files(
        framework,
        {
            f"val/{module}-val.xsd": rules.validation_schema(LIVE_RULE, SWITCHED_OFF_RULE),
            f"val/vr-{LIVE_RULE}.xml": rules.assertion(
                LIVE_RULE,
                "iaf:numeric-greater-equal-than($a, $b)",
                amount("a", "x1"),
                amount("b", "x2"),
            ),
            f"val/vr-{SWITCHED_OFF_RULE}.xml": rules.assertion(
                SWITCHED_OFF_RULE,
                "iaf:numeric-less-equal-than($a, $b)",
                amount("a", "x1"),
                amount("b", "x2"),
            ),
            f"val/{module}-find-prec.xml": rules.preconditions(
                dict.fromkeys((LIVE_RULE, SWITCHED_OFF_RULE), f"$find:t{table}")
            ),
            f"set/{module}-val-severity.xml": rules.severities(
                dict.fromkeys((LIVE_RULE, SWITCHED_OFF_RULE), "error")
            ),
        },
    )
    rules.write_rule_workbook(
        workbook,
        [
            rules.workbook_row(
                LIVE_RULE, "{r0010} >= {r0020}", tables=(eba.CLOSED_TABLE,), columns="(0010)"
            ),
            rules.workbook_row(
                SWITCHED_OFF_RULE,
                "{r0010} <= {r0020}",
                tables=(eba.CLOSED_TABLE,),
                columns="(0010)",
                deactivated=datetime(SWITCHED_OFF_ON.year, SWITCHED_OFF_ON.month, 4),
            ),
        ],
    )


def _return(*, first: float, second: float) -> CanonicalReturn:
    """The two amounts both rules read, on the euro sheet of the closed table."""
    facts = pl.DataFrame(
        [
            {
                "table": eba.CLOSED_TABLE,
                "sheet": "0002",
                "row": row,
                "column": "0010",
                "value": value,
            }
            for row, value in (("0010", first), ("0020", second))
        ]
    )
    return CanonicalReturn.from_frame(
        ReturnHeader(VALID_LEI, date(2024, 12, 31), eba.MODULE), facts
    )


def _write_releases(root: Path, entry: dict) -> None:
    payload = {"format": 1, "releases": [entry]}
    (root / "releases.json").write_text(json.dumps(payload))
