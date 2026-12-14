"""
Building an EBA taxonomy release from its publication — ``rwa_filer.release_build_eba``.

Run on the miniature EBA publication ``eba_taxonomy_builders`` lays out (module
``DEMO_OF``): a framework and a dictionary package, an earlier release's
package holding the table the framework reuses, the layout workbook, and a
sample instance written from the compiled pack — in the folders a download
directory holds them in.

Key responsibilities pinned here:
- The parts are found in the download directory's fixed folders.
- Each module ``releases.json`` dates is compiled, dated as it says, and
  packaged only when every fact of the publisher's sample is a data point.
- The build is the EBA's only: a Bank release, or one that does not declare
  it ships no rules, is refused before anything is written.
- A packaged release rebuilt from its files is byte-identical.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
import pytest

import eba_taxonomy_builders as eba
from pack_builders import VALID_LEI
from rwa_filer import release_build
from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.release_build import build_release
from rwa_filer.release_build_eba import (
    EbaFilesError,
    build_eba_release,
    check_eba_release,
    find_eba_files,
)
from rwa_filer.taxonomy.linkbase_compiler import compile_pack_from_taxonomy, read_key_codes
from rwa_filer.taxonomy.pack import PACK_FILE, load_pack, write_pack
from rwa_filer.xbrl.writer import write_instance

if TYPE_CHECKING:
    from pathlib import Path

pytest.importorskip("openpyxl", reason="the layout workbook needs rwa-filer[excel]")

VERSION = "9.9.9"
KEY = f"{eba.MODULE.lower()}-{VERSION}"
SAMPLE_NAME = f"{VALID_LEI}_GB_DEMO030000_DEMOOF_2024-12-31_20250101000000000.xbrl"
EBA_ENTRY = {
    "version": VERSION,
    "publisher": "European Banking Authority",
    "applies_from": {eba.MODULE: "2022-01-01"},
    "applies_to": {eba.MODULE: "2026-12-31"},
    "without_rules": "The miniature publication's rules are not read by the rule engine.",
}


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


@pytest.mark.parametrize(
    ("entry", "refusal"),
    [
        pytest.param({"version": VERSION}, "Bank of England release", id="a-bank-release"),
        pytest.param(
            {key: value for key, value in EBA_ENTRY.items() if key != "without_rules"},
            "without_rules",
            id="one-that-declares-rules",
        ),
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
    assert differences == [f"differs: {KEY}/{PACK_FILE}"]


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


def _write_releases(root: Path, entry: dict) -> None:
    payload = {"format": 1, "releases": [entry]}
    (root / "releases.json").write_text(json.dumps(payload))
