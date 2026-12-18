"""
The EBA 3.0 release can be taken out by a list — and this file holds the list complete.

Pipeline position:
    every text file under src/, packages/, tests/, scripts/, docs/, .github/
    and the root instruction files
        ->  does it name the EBA release, its modules or its code?
        ->  then it is on the removal list below: deleted outright (``DELETE``),
            or kept with a stated change (``EDIT``)

Why this exists. Filing a CRR return on the EBA's reporting framework 3.0
(``rwa-filer`` release 3.0.1, modules COREP_OF_IND / COREP_OF_CON) is temporary:
PRA001 replaces it for reference dates from 1 January 2027, so the last return
it files is the one dated 31 December 2026. Everything that exists only for it
was therefore built to be removed, and "easy to remove" is only true while the
list of what to remove is complete. A list in a document goes stale the first
time someone adds a file; this one cannot, because the scan below fails on any
file that names the release and is not on it — and on any entry that no longer
names it.

What counts as naming the release (``MARKER``): its module codes, the
``rwa_filer.eba`` subpackage, the calculator's ``crr_eba`` module, the test
builders and the build script that exist only for it, the release number
itself, and the framework's name as prose gives it ("EBA 3.0", "reporting
framework 3.0"). The word "EBA" alone does not: the Bank's own taxonomy is built on the EBA's
dictionary, and the older template-level engine (``rwa_filer.rules``) runs an
EBA extract on the CRR templates for as long as the calculator computes CRR at
all. Its citations read ``3.0(3.0.1)`` — the DPM version, not the release —
and are deliberately not matched.

What is not scanned: the two changelogs, ``docs/plans/`` and the escape log.
They are history; removal does not rewrite them.

The procedure — what to do with the list, the goldens to re-bank and the order
to release in — is ``docs/development/removing-the-eba-release.md``.

References:
- docs/development/removing-the-eba-release.md — the checklist
- packages/rwa-filer/src/rwa_filer/eba/__init__.py — the subpackage's own note
- src/rwa_calc/reporting/filing/crr_eba.py — the calculator's side
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT: Final = Path(__file__).resolve().parents[2]

#: Where a file that names the release could be.
SCANNED: Final = (
    "src",
    "packages",
    "tests",
    "scripts",
    "docs",
    ".github",
    ".agents",
    "CLAUDE.md",
    "AGENTS.md",
    "README.md",
    "pyproject.toml",
    "zensical.toml",
)
#: History: what was done and when. Removal does not rewrite it.
HISTORY: Final = (
    "docs/appendix/changelog.md",
    "docs/development/escape-log.md",
    "docs/plans/",
    "packages/rwa-filer/CHANGELOG.md",
)
_SKIPPED_FOLDERS: Final = frozenset({"__pycache__", ".venv", "node_modules", ".pytest_cache"})
_BINARY: Final = frozenset(
    {".arrow", ".gz", ".ico", ".jpg", ".parquet", ".pdf", ".png", ".pyc", ".woff2", ".xlsx", ".zip"}
)
#: A file larger than this is matched by its path alone (the packaged packs are
#: tens of megabytes, and each is named for its release).
_CONTENT_LIMIT: Final = 3_000_000

MARKER: Final = re.compile(
    r"COREP_OF_|corep_of_|COREPOF(?:IND|CON)"
    r"|rwa_filer[./]eba\b|from rwa_filer import eba\b"
    r"|crr_eba|eba_rule_builders|eba_taxonomy_builders|build_filer_eba_release"
    # The framework by name, as prose refers to it.
    r"|EBA(?:'s)? 3\.0\b(?!\()|framework 3\.0\b|EBA [Tt]axonomy 3\.0\b"
    # The release number — but not the DPM version the older engine cites,
    # written ``3.0(3.0.1)``, nor a longer version it is part of.
    r"|(?<!3\.0\()(?<![\d.])3\.0\.1(?!\d)"
)

#: Deleted outright. A folder ends with ``/`` and goes with everything in it.
DELETE: Final = (
    # rwa-filer: the code that reads the EBA's publication, and what it built
    "packages/rwa-filer/src/rwa_filer/eba/",
    "packages/rwa-filer/src/rwa_filer/boe/data/corep_of_con-3.0.1.json",
    "packages/rwa-filer/src/rwa_filer/boe/data/corep_of_ind-3.0.1.json",
    "packages/rwa-filer/src/rwa_filer/boe/data/deny/3.0.1.json",
    "packages/rwa-filer/src/rwa_filer/boe/data/issues/3.0.1.json",
    "packages/rwa-filer/src/rwa_filer/taxonomy/data/corep_of_con-3.0.1/",
    "packages/rwa-filer/src/rwa_filer/taxonomy/data/corep_of_ind-3.0.1/",
    # rwa-filer: its tests, its test builders, its measurements and Arelle oracles
    "packages/rwa-filer/tests/eba/",
    "packages/rwa-filer/tests/eba_rule_builders.py",
    "packages/rwa-filer/tests/eba_taxonomy_builders.py",
    "packages/rwa-filer/tests/releases/3.0.1/",
    "scripts/build_filer_eba_release.py",
    # rwa-calc: where a CRR estate is filed, and the tests of filing it
    "src/rwa_calc/reporting/filing/crr_eba.py",
    "tests/acceptance/reporting/test_crr_eba_filing.py",
    "tests/expected_outputs/reporting/crr_eba_rule_breaks.json",
    "tests/unit/reporting/filing/test_canonical_crr.py",
    "tests/unit/reporting/filing/test_package_crr.py",
    # the checklist and this test, last
    "docs/development/removing-the-eba-release.md",
    "tests/contracts/test_eba_release_removal.py",
)

#: Kept, with this change.
EDIT: Final = {
    # --- rwa-filer ---------------------------------------------------------
    "packages/rwa-filer/src/rwa_filer/releases.json": "Remove the 3.0.1 entry.",
    "packages/rwa-filer/src/rwa_filer/taxonomy/pack.py": (
        "Delete SOURCE_RENDERING and its part of the comment: no remaining compiler writes it."
    ),
    "packages/rwa-filer/tests/boe/data/test_grammar_parse_golden.json": (
        "Re-bank: uv run python packages/rwa-filer/tests/boe/test_grammar_golden.py. Only the "
        "two rule books' entries and the generated corpus may move."
    ),
    "packages/rwa-filer/tests/boe/data/test_rule_fingerprints_golden.json": (
        "Re-bank: uv run python packages/rwa-filer/tests/boe/test_rule_fingerprint.py. Only the "
        "two rule books' entries may go."
    ),
    # --- rwa-calc: code ----------------------------------------------------
    "src/rwa_calc/reporting/filing/canonical.py": (
        "Remove the import of crr_eba and its three uses: the CRR branch of filing_target (a "
        "CRR estate then has no return, and filing_target raises ValueError for it as for any "
        "framework it does not file), the CRR branch of _target_of, and axis_members (pass no "
        "members). Reword the docstrings."
    ),
    "src/rwa_calc/reporting/filing/__init__.py": "Remove crr_eba from the module map.",
    "src/rwa_calc/reporting/filing/package.py": (
        "Docstrings: the estate is filed as PRA001 only; drop the CRR paragraph."
    ),
    "src/rwa_calc/api/export.py": (
        "export_filing_package: drop the CRR paragraph of the docstring. The "
        "consolidation_basis argument then chooses nothing; remove it, here and in api/rest.py, "
        "if no other return needs it."
    ),
    "src/rwa_calc/ui/app/main.py": (
        "The filing page offers a consolidation basis for a CRR run only: remove the offer."
    ),
    "src/rwa_calc/ui/app/templates/filing.html": "Remove the consolidation-basis form.",
    "src/rwa_calc/ui/app/templates/results.html": (
        "The filing paragraph: the run is written as PRA001, for Basel 3.1 runs only."
    ),
    "src/rwa_calc/api/rest.py": (
        "/filing/status and /filing/package: drop the CRR sentences of the docstrings, and "
        "the consolidation_basis parameter with export_filing_package's."
    ),
    "src/rwa_calc/ui/views/filing.py": (
        "Remove the consolidation basis from the page model and its docstring."
    ),
    # --- rwa-calc: comments that cite the packaged release ------------------
    "src/rwa_calc/reporting/corep/c08_sheets.py": (
        "The note that the EBA taxonomy 'is now packaged': say it was, until this removal."
    ),
    "src/rwa_calc/reporting/corep/irb_sheets.py": (
        "Cites the EBA taxonomy for the C 08.01 axis: still true, no longer packaged here."
    ),
    "src/rwa_calc/reporting/filing/bindings.py": (
        "Cites the packaged release for C 08.06 having no column 0070, and a test that is "
        "deleted: cite the EBA's taxonomy itself."
    ),
    "src/rwa_calc/reporting/filing/sheet_maps.py": (
        "Cites the EBA taxonomy for the C 08.01 sheet labels: still true, leave or reword."
    ),
    "scripts/filing_mapping_report.py": (
        "filed_runs' docstring: a CRR run is filed nowhere again."
    ),
    # --- rwa-calc: tests ---------------------------------------------------
    "tests/unit/api/test_export_filing_package.py": (
        "Remove the CRR cases; keep one that a CRR run has no return to file."
    ),
    "tests/unit/ui/test_views_filing.py": "Remove the consolidation-basis cases.",
    "tests/integration/test_ui_app.py": "Remove the consolidation-basis case.",
    # --- documentation -----------------------------------------------------
    "docs/features/corep-reporting.md": "Remove the section on filing a CRR return.",
    "docs/development/scripts.md": "Remove build_filer_eba_release.py's entry.",
    "docs/development/workspace.md": "Remove the paragraph on the EBA release.",
    "docs/specifications/interfaces.md": "The filing endpoints file PRA001 only.",
    "docs/development/module-dependencies.md": (
        "Generated: uv run python scripts/generate_dependency_graph.py."
    ),
    "docs/rwa-filer/reference.md": (
        "Remove the section on CRR returns before 2027, its row under What it does today and "
        "its mention under Taxonomy releases."
    ),
    "CLAUDE.md": "Remove the bullet on the EBA release from the Workspace section.",
    "AGENTS.md": "Generated: uv run python scripts/sync_agent_instructions.py.",
}


def test_every_file_that_names_the_eba_release_is_on_the_removal_list() -> None:
    """The boundary: nothing outside the list knows the release exists."""
    # Act
    strays = sorted(path for path in _naming_the_release() if not _listed(path))

    # Assert
    assert not strays, (
        "These files name the EBA 3.0 release (its modules, rwa_filer.eba, crr_eba or the "
        "release number) and are not on the removal list. Keep what is specific to the release "
        "inside rwa_filer/eba and rwa_calc/reporting/filing/crr_eba.py; where a file outside "
        "them must name it, add it to DELETE or EDIT in this test with what removal does to "
        "it:\n  " + "\n  ".join(strays)
    )


def test_the_removal_list_names_nothing_that_is_gone() -> None:
    """Two-way: an entry that no longer exists, or no longer names the release, is stale."""
    # Act
    naming = set(_naming_the_release())
    missing = sorted(path for path in (*DELETE, *EDIT) if not (ROOT / path).exists())
    silent = sorted(path for path in EDIT if path not in naming and path not in missing)
    empty = sorted(
        path
        for path in DELETE
        if path not in missing and not any(_under(found, path) for found in naming)
    )

    # Assert
    assert not missing, f"on the removal list and not in the repository: {missing}"
    assert not silent, f"on the EDIT list and no longer names the release: {silent}"
    assert not empty, f"on the DELETE list and nothing in it names the release: {empty}"


def test_no_file_is_both_deleted_and_edited() -> None:
    # Act
    both = sorted(path for path in EDIT if any(_under(path, entry) for entry in DELETE))

    # Assert
    assert not both


def test_the_marker_tells_the_release_from_the_dpm_version_the_older_engine_cites() -> None:
    """The scan would be vacuous if it matched nothing, and noise if it matched everything."""
    # Act / Assert
    for named in (
        "COREP_OF_IND",
        "corep_of_con-3.0.1.json",
        "from rwa_filer.eba.rulebook import build_rulebook",
        "packages/rwa-filer/src/rwa_filer/eba/xpath.py",
        'CRR_FILING_TAXONOMY: Final = "3.0.1"',
        "(``rwa-filer`` release 3.0.1)",
        "the EBA 3.0 own-funds return for CRR",
        "the EBA's reporting framework 3.0",
    ):
        assert MARKER.search(named), named
    for other in (
        "EBA DPM 3.0(3.0.1) validation rules",
        'EBA_SHEET = "v3.0(3.0.1)"',
        "polars 13.0.1",
        "version 3.0.10",
        "the EBA's dictionary",
    ):
        assert not MARKER.search(other), other


# =============================================================================
# Private helpers
# =============================================================================


def _naming_the_release() -> Iterator[str]:
    """Every scanned file whose path or text matches ``MARKER``, repository-relative."""
    for entry in SCANNED:
        for path in _files(ROOT / entry):
            relative = path.relative_to(ROOT).as_posix()
            if any(_under(relative, old) for old in HISTORY):
                continue
            if MARKER.search(relative) or _text_names_it(path):
                yield relative


def _files(path: Path) -> Iterator[Path]:
    if path.is_file():
        yield path
        return
    if not path.is_dir():
        return
    for child in sorted(path.iterdir()):
        if child.name not in _SKIPPED_FOLDERS:
            yield from _files(child)


def _text_names_it(path: Path) -> bool:
    if path.suffix in _BINARY or path.stat().st_size > _CONTENT_LIMIT:
        return False
    try:
        return MARKER.search(path.read_text(encoding="utf-8")) is not None
    except UnicodeDecodeError:
        return False


def _listed(path: str) -> bool:
    return path in EDIT or any(_under(path, entry) for entry in DELETE)


def _under(path: str, entry: str) -> bool:
    """Whether ``path`` is ``entry``, or inside it where ``entry`` is a folder."""
    return path.startswith(entry) if entry.endswith("/") else path == entry
