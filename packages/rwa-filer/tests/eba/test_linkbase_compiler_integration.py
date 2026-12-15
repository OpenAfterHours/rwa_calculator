"""
The linkbase compiler against the EBA's real 3.0.1 publication — opt-in, never in CI.

Pipeline position:
    EBA framework + dictionary packages (+ the 2.10 full taxonomy for reused
    tables) and the EBA's validation-rule workbook
        -> eba.release_build.build_eba_release -> the packs, rule books and deny list
        -> every fact of the EBA's own sample for each module is a data point

The EBA's packages are not redistributed, so this test is SKIPPED unless
``RWA_FILER_EBA_DIR`` names a download folder laid out as
``scripts/build_filer_eba_release.py`` reads it (``framework/``,
``dictionary/``, ``earlier/``, ``layout/``, ``samples/``, ``rules/``). Run it
with:

    RWA_FILER_EBA_DIR=.taxonomy/eba-3.0.1 \\
        uv run pytest packages/rwa-filer/tests/eba/test_linkbase_compiler_integration.py -q

The folder must hold ``rules/`` here. The script falls back to the workbook the
repository keeps when ``rules/`` is left out; this test reads the folder alone,
as the package would outside the repository, and fails with a message that says
so when the workbook is missing.

What it holds: the packaged 3.0.1 release (packs, rule books and deny list) is
exactly what the publication yields, byte for byte, and each module's sample
reads back with no fact that is not a data point. The headline counts are the
release's measurements (``tests/releases/3.0.1/measurements.json``).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import rwa_filer
from rwa_filer.eba.release_build import check_eba_release, find_eba_files
from rwa_filer.release_build import PACKS_SUBDIR, sample_problem
from rwa_filer.taxonomy.pack import load_packaged

VERSION = "3.0.1"
PACKAGE_ROOT = Path(rwa_filer.__file__).parent
DOWNLOADS = os.environ.get("RWA_FILER_EBA_DIR")

pytestmark = pytest.mark.skipif(
    not DOWNLOADS, reason="set RWA_FILER_EBA_DIR to the EBA's 3.0.1 downloads to run"
)


def test_the_packaged_release_is_what_the_publication_compiles_to() -> None:
    # Arrange
    files = find_eba_files(Path(DOWNLOADS or ""))

    # Act
    differences = check_eba_release(VERSION, files, PACKAGE_ROOT)

    # Assert
    assert (PACKAGE_ROOT / PACKS_SUBDIR / f"corep_of_ind-{VERSION}").is_dir()
    assert differences == []


@pytest.mark.parametrize("module", ["COREP_OF_IND", "COREP_OF_CON"])
def test_every_fact_of_the_ebas_sample_is_a_data_point(module: str) -> None:
    # Arrange
    files = find_eba_files(Path(DOWNLOADS or ""))
    pack = load_packaged(f"{module.lower()}-{VERSION}")

    # Act
    problem = sample_problem(pack, files.sample_for(module))

    # Assert
    assert problem is None
