"""
Build, check or re-measure one rwa-filer taxonomy release published by the EBA.

The owner's command for packaging an EBA reporting-framework release into
``packages/rwa-filer`` — the COREP own-funds modules UK CRR firms file before
the Bank's own taxonomy replaces them. It runs ``rwa_filer.eba.release_build``
against this checkout's package source; nothing here is shipped.

Usage:
    # Package an EBA release listed in releases.json
    uv run python scripts/build_filer_eba_release.py 3.0.1

    # Rebuild in a scratch folder and fail on any file that differs
    uv run python scripts/build_filer_eba_release.py 3.0.1 --check

    # Re-measure a packaged release without the EBA's files (keeps the sample counts)
    uv run python scripts/build_filer_eba_release.py 3.0.1 --measure-only

The downloads for a release are read from ``.taxonomy/eba-<version>/`` at the
repository root (git-ignored), one folder per part of the publication:

    framework/    the framework taxonomy package (a zip, or extracted)
    dictionary/   the dictionary taxonomy package (a zip, or extracted)
    earlier/      the full taxonomy of each earlier release whose tables this
                  one reuses (for 3.0: the 2.10 full taxonomy, extracted)
    layout/       the annotated table layout workbook (.xlsx)
    samples/      the sample instances (.xbrl), one per module
    rules/        the validation-rule workbook (.xlsx); left out, the copy the
                  repository keeps (``docs/assets/eba-validation-rules.xlsx``)
                  is read

The location is fixed on purpose — a path built from the command line is a
``pythonsecurity:S8707`` sink (``arch_check`` check 19). Each build and each
check writes the release's measurement file,
``packages/rwa-filer/tests/releases/<version>/measurements.json``.

Exit codes:
    0  built, checked identical, or measured
    1  the check found a difference, a module was refused, or the folder is
       not a complete publication
    2  usage error

References:
- rwa_filer.eba.release_build — what each step does
- docs/plans/taxonomy-release-selection.md — §7 (making a release quick)
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
import time
from pathlib import Path

from rwa_filer.eba.release_build import (
    EbaFilesError,
    build_eba_release,
    check_eba_release,
    find_eba_files,
)
from rwa_filer.release import DEFAULT_PUBLISHER
from rwa_filer.release_build import (
    dump_measurements,
    listed_entry,
    listed_releases,
    measure_release,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_ROOT = _REPO_ROOT / "packages" / "rwa-filer" / "src" / "rwa_filer"
MEASUREMENTS_ROOT = _REPO_ROOT / "packages" / "rwa-filer" / "tests" / "releases"

#: The releases releases.json lists with a publisher other than the Bank. The
#: command line picks one BY NAME; every path below is a constant of the release
#: it names, not built from argv.
RELEASES: dict[str, str] = {
    version: version
    for version in listed_releases(PACKAGE_ROOT)
    if (listed_entry(PACKAGE_ROOT, version).get("publisher") or DEFAULT_PUBLISHER)
    != DEFAULT_PUBLISHER
}
DOWNLOADS: dict[str, Path] = {
    version: _REPO_ROOT / ".taxonomy" / f"eba-{version}" for version in RELEASES
}
MEASUREMENTS: dict[str, Path] = {
    version: MEASUREMENTS_ROOT / version / "measurements.json" for version in RELEASES
}

#: The EBA's validation-rule workbook as the repository keeps it: what a build
#: reads when the download folder has no ``rules/`` of its own.
RULE_WORKBOOK = _REPO_ROOT / "docs" / "assets" / "eba-validation-rules.xlsx"

#: The name of the handler ``main`` gives rwa-filer's logger, so a second run replaces it.
_HANDLER_NAME = "build_filer_eba_release"


def main(argv: list[str] | None = None) -> int:
    """Build, check or measure the EBA release named on the command line."""
    parser = argparse_parser()
    args = parser.parse_args(argv)
    _log_to_stdout()
    version = RELEASES[args.version]
    source = DOWNLOADS[version]
    started = time.perf_counter()
    if args.measure_only:
        _write_measurements(version, None)
        print(f"\nMeasured taxonomy {version} in {time.perf_counter() - started:.0f}s.")
        return 0
    try:
        files = find_eba_files(source)
    except EbaFilesError as error:
        print(f"error: {error} (see this script's docstring for the layout)", file=sys.stderr)
        return 1
    if files.workbook is None and RULE_WORKBOOK.is_file():
        files = dataclasses.replace(files, workbook=RULE_WORKBOOK)
    if args.check:
        differences = check_eba_release(version, files, PACKAGE_ROOT)
        _write_measurements(version, dict(files.samples))
        print(f"\nChecked taxonomy {version} in {time.perf_counter() - started:.0f}s")
        for difference in differences:
            print(f"  [DIFF] {difference}")
        if differences:
            return 1
        print("  [OK] the packaged release is exactly what the EBA's files yield")
        return 0
    build = build_eba_release(version, files, PACKAGE_ROOT)
    print(f"\nTaxonomy {build.version}")
    for item in build.modules:
        if item.packaged:
            print(f"  packaged  {item.module:<14} {item.tables:>4} tables  {item.cells:>7} cells")
    for item in build.refused:
        print(f"  REFUSED   {item.module:<14} {item.reason}")
    for book in build.rules:
        print(
            f"  rules     {book.module:<14} {book.rules:>4} rules  "
            f"{len(book.unsupported):>3} not evaluated  ({book.file})"
        )
    if build.rules:
        print(f"  switched off by the EBA: {build.switched_off} (rule, module) entries")
    _write_measurements(version, dict(files.samples))
    print(f"\nDone in {time.perf_counter() - started:.0f}s. Review the diff before committing.")
    return 1 if build.refused else 0


def argparse_parser() -> argparse.ArgumentParser:
    """The command line: a release by name, and at most one of ``--check`` / ``--measure-only``."""
    parser = argparse.ArgumentParser(
        description="Build, check or re-measure one rwa-filer taxonomy release published by the EBA."
    )
    parser.add_argument(
        "version", choices=sorted(RELEASES), help="the release, as releases.json lists it"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="rebuild in a scratch folder and compare"
    )
    mode.add_argument(
        "--measure-only", action="store_true", help="re-measure the packaged release only"
    )
    return parser


def _write_measurements(version: str, samples: dict[str, Path] | None) -> None:
    """Measure the packaged release and write its measurement file.

    Without the samples, the sample counts measured before are kept. The
    samples are keyed as ``measure_release`` reads them: by module code without
    underscores, as ``find_eba_files`` finds them.
    """
    path = MEASUREMENTS[version]
    measured = measure_release(version, PACKAGE_ROOT, samples=samples)
    if not measured["samples"] and path.is_file():
        measured["samples"] = json.loads(path.read_text(encoding="utf-8")).get("samples", {})
    path.parent.mkdir(parents=True, exist_ok=True)
    # Through the handle: ``measured`` can carry counts read back from this file,
    # and read-back content must not reach a path-taking call (S2083).
    with path.open("w", encoding="utf-8") as handle:
        handle.write(dump_measurements(measured))
    print(f"Wrote {path.relative_to(_REPO_ROOT).as_posix()}")


def _log_to_stdout() -> None:
    """Print rwa-filer's progress lines on stdout, once however often ``main`` runs."""
    package_logger = logging.getLogger("rwa_filer")
    for handler in [item for item in package_logger.handlers if item.name == _HANDLER_NAME]:
        package_logger.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(logging.Formatter("  %(message)s"))
    package_logger.addHandler(handler)
    package_logger.setLevel(logging.INFO)


if __name__ == "__main__":
    sys.exit(main())
