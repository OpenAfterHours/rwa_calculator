"""
Building an EBA taxonomy release — the EBA's XBRL publication, compiled to package data.

Pipeline position:
    the EBA's downloads for one reporting-framework release (its framework and
    dictionary taxonomy packages, the annotated table layout, sample
    instances, and the taxonomy of the earlier release whose tables it reuses)
        ->  find_eba_files  ->  build_eba_release  (offline, on an owner's machine)
        ->  taxonomy/data/<module>-<version>/
        ->  release_build.measure_release  ->  the numbers the release's tests hold it to
    ``scripts/build_filer_eba_release.py`` is the command; this module is what it runs.

Key responsibilities:
- Find the publication's parts in the fixed folders of one download directory
  (``framework/``, ``dictionary/``, ``earlier/``, ``layout/``, ``samples/``),
  each a taxonomy package as a zip or an extracted tree.
- Compile every module ``releases.json`` gives the release (the modules of its
  ``applies_from``) from the taxonomy alone (``taxonomy.linkbase_compiler``),
  dated as ``releases.json`` dates it: the EBA's entry points carry the date
  the EBA published them, not the date a UK return first files against them.
- Hold each to the publisher's sample for it (``release_build.sample_problem``):
  a module is packaged only when every fact of its sample is a data point.
- Package nothing else. An EBA release declares that it ships no rules
  (``release.release_without_rules``): no rule book, deny list or issue
  register is built, and the Bank's releases' data — its packs, its
  template-level extract, its retired list — is left as it is.

Why a second build: the EBA publishes no workbook ``compiler.compile_pack``
reads, and none of the rest of the Bank's publication (validation workbooks,
deny list, known-issues log) has an EBA counterpart this package reads.

References:
- docs/plans/taxonomy-release-selection.md — §7.3 (the build), §7.4 (measurements)
- EBA Reporting Framework 3.0 — framework and dictionary taxonomy packages,
  annotated table layouts, sample instances
  (https://www.eba.europa.eu/risk-and-data-analysis/reporting-frameworks)
"""

from __future__ import annotations

import filecmp
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Final

from rwa_filer.release import DEFAULT_PUBLISHER, RELEASES_FILE
from rwa_filer.release_build import (
    PACKS_SUBDIR,
    ModuleBuild,
    listed_entry,
    sample_problem,
)
from rwa_filer.taxonomy.linkbase_compiler import compile_pack_from_taxonomy, read_key_codes
from rwa_filer.taxonomy.pack import PACK_FILE, load_pack, write_pack

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: The folders of a download directory, one per part of the publication.
FRAMEWORK_DIR: Final = "framework"
DICTIONARY_DIR: Final = "dictionary"
EARLIER_DIR: Final = "earlier"
LAYOUT_DIR: Final = "layout"
SAMPLES_DIR: Final = "samples"

#: The taxonomy family the EBA's packs name.
EBA_TAXONOMY: Final = "eba-crr"

#: ``<LEI>_GB_<FRAMEWORK>_<MODULE>_<date>_<timestamp>.xbrl`` — the module without
#: its underscores (``COREPOFIND`` for ``COREP_OF_IND``).
_SAMPLE: Final = re.compile(r"_([A-Za-z0-9]+)_\d{4}-\d{2}-\d{2}_\d+\.xbrl$")
#: A taxonomy package declares itself in this member.
_PACKAGE_MANIFEST: Final = "META-INF/taxonomyPackage.xml"


class EbaFilesError(ValueError):
    """The folder does not hold one complete EBA publication."""


# =============================================================================
# Records
# =============================================================================


@dataclass(frozen=True)
class EbaFiles:
    """One EBA release's publication, as found on disk.

    Attributes:
        framework: The framework taxonomy package (entry points and tables).
        dictionary: The dictionary taxonomy package.
        earlier: Packages of earlier releases whose tables this one reuses,
            newest first.
        layout: The annotated table layout workbook, for open-row key codes.
        samples: Sample instance per module, keyed by the module code without
            underscores, upper case (``COREPOFIND``).
    """

    framework: Path
    dictionary: Path
    earlier: tuple[Path, ...] = ()
    layout: Path | None = None
    samples: Mapping[str, Path] = field(default_factory=dict)

    def sample_for(self, module: str) -> Path | None:
        """The sample instance for ``module``, or ``None``."""
        return self.samples.get(module.replace("_", "").upper())


@dataclass(frozen=True)
class EbaReleaseBuild:
    """What building an EBA release did, for the summary and the review.

    Attributes:
        version: The release.
        modules: One entry per module ``releases.json`` gives the release.
    """

    version: str
    modules: tuple[ModuleBuild, ...]

    @property
    def refused(self) -> tuple[ModuleBuild, ...]:
        """The modules not packaged, with their reasons."""
        return tuple(item for item in self.modules if not item.packaged)


# =============================================================================
# Public entry point
# =============================================================================


def build_eba_release(version: str, files: EbaFiles, root: Path) -> EbaReleaseBuild:
    """Build EBA release ``version`` from its publication into the package at ``root``.

    Args:
        version: The release, e.g. ``"3.0.1"``. ``root``'s ``releases.json``
            must list it with a ``publisher`` other than the Bank, a
            ``without_rules`` reason, and an ``applies_from`` date per module.
        files: The publication (``find_eba_files``).
        root: The package source folder (``.../src/rwa_filer``).

    Raises:
        ValueError: ``version`` is not listed, is the Bank's, declares rules,
            or dates no module.
    """
    entry = listed_entry(root, version)
    if (entry.get("publisher") or DEFAULT_PUBLISHER) == DEFAULT_PUBLISHER:
        raise ValueError(f"{version} is a Bank of England release: build it with release_build")
    if not entry.get("without_rules"):
        raise ValueError(f"{version} does not declare without_rules: the EBA build ships no rules")
    applies_from = _dates(entry, "applies_from")
    if not applies_from:
        raise ValueError(f"{version} dates no module: give each one an applies_from date")
    applies_to = _dates(entry, "applies_to")
    packs_root = root / PACKS_SUBDIR
    _remove_packs(version, packs_root)
    modules = tuple(
        _build_module(
            version,
            module,
            files,
            packs_root,
            (applies_from[module], applies_to.get(module)),
            str(entry["publisher"]),
        )
        for module in sorted(applies_from)
    )
    logger.info(
        "built taxonomy %s: %d module(s) packaged, %d refused",
        version,
        sum(item.packaged for item in modules),
        sum(not item.packaged for item in modules),
    )
    return EbaReleaseBuild(version=version, modules=modules)


# =============================================================================
# Supporting public functions
# =============================================================================


def check_eba_release(version: str, files: EbaFiles, root: Path) -> list[str]:
    """Every difference between EBA release ``version``'s packs as packaged and as rebuilt.

    The release is rebuilt in a scratch copy of ``root``; the packaged data is
    not touched. An empty list means the packaged packs are exactly what the
    publication gives — the compiler is byte-reproducible.
    """
    packs_root = root / PACKS_SUBDIR
    with tempfile.TemporaryDirectory(prefix="rwa-filer-check-") as scratch:
        copy = Path(scratch) / "rwa_filer"
        (copy / PACKS_SUBDIR).mkdir(parents=True)
        shutil.copy(root / RELEASES_FILE, copy / RELEASES_FILE)
        build_eba_release(version, files, copy)
        rebuilt = copy / PACKS_SUBDIR
        pattern = f"*-{version}/*"
        ours = {path.relative_to(packs_root): path for path in packs_root.glob(pattern)}
        theirs = {path.relative_to(rebuilt): path for path in rebuilt.glob(pattern)}
        found = [f"only packaged: {name.as_posix()}" for name in sorted(set(ours) - set(theirs))]
        found += [f"only rebuilt: {name.as_posix()}" for name in sorted(set(theirs) - set(ours))]
        found += [
            f"differs: {name.as_posix()}"
            for name in sorted(set(ours) & set(theirs))
            if not filecmp.cmp(ours[name], theirs[name], shallow=False)
        ]
        return found


def find_eba_files(directory: Path) -> EbaFiles:
    """The publication's parts in ``directory``'s fixed folders.

    ``framework/`` and ``dictionary/`` each hold one taxonomy package — a zip,
    or the extracted folder that holds ``META-INF/taxonomyPackage.xml``;
    ``earlier/`` holds any number of packages or extracted trees of
    earlier releases (newest first by name, descending); ``layout/`` at most
    one ``.xlsx``; ``samples/`` the ``.xbrl`` sample instances.

    Raises:
        EbaFilesError: ``directory`` is not a folder, or ``framework/`` or
            ``dictionary/`` does not hold exactly one package.
    """
    if not directory.is_dir():
        raise EbaFilesError(f"not a folder: {directory}")
    layouts = sorted((directory / LAYOUT_DIR).glob("*.xlsx"))
    if len(layouts) > 1:
        raise EbaFilesError(f"{directory / LAYOUT_DIR} must hold at most one layout workbook")
    samples: dict[str, Path] = {}
    for path in sorted((directory / SAMPLES_DIR).glob("*.xbrl")):
        match = _SAMPLE.search(path.name)
        if match is not None:
            samples.setdefault(match.group(1).upper(), path)
    earlier = directory / EARLIER_DIR
    return EbaFiles(
        framework=_one_package(directory / FRAMEWORK_DIR),
        dictionary=_one_package(directory / DICTIONARY_DIR),
        earlier=(
            tuple(
                sorted((p for p in earlier.iterdir() if not p.name.startswith(".")), reverse=True)
            )
            if earlier.is_dir()
            else ()
        ),
        layout=layouts[0] if layouts else None,
        samples=samples,
    )


# =============================================================================
# Private helpers
# =============================================================================


def _build_module(  # noqa: PLR0913 - one module's inputs, each needed
    version: str,
    module: str,
    files: EbaFiles,
    packs_root: Path,
    dates: tuple[date, date | None],
    publisher: str,
) -> ModuleBuild:
    """One module: compiled, held to the publisher's sample, then written or refused."""
    try:
        compiled = compile_pack_from_taxonomy(
            files.framework,
            files.dictionary,
            module=module,
            version=version,
            taxonomy=EBA_TAXONOMY,
            key_codes=read_key_codes(files.layout) if files.layout is not None else None,
            sources={
                "publisher": publisher,
                **({"layout_workbook": files.layout.name} if files.layout is not None else {}),
            },
            earlier_packages=files.earlier,
        )
    except ValueError as error:
        return ModuleBuild(module, None, packaged=False, reason=f"does not compile: {error}")
    tables = len(compiled["tables"])
    cells = sum(len(table["cells"]) for table in compiled["tables"].values())
    with tempfile.TemporaryDirectory(prefix="rwa-filer-pack-") as scratch:
        written = write_pack(
            compiled, Path(scratch) / "pack", valid_from=dates[0], valid_to=dates[1]
        )
        reason = sample_problem(load_pack(Path(scratch) / "pack"), files.sample_for(module))
        if reason is None:
            shutil.copytree(Path(scratch) / "pack", packs_root / written.key)
    packaged = reason is None
    logger.info("%s %s: %s", module, version, "packaged" if packaged else f"refused — {reason}")
    return ModuleBuild(
        module,
        written.key if packaged else None,
        packaged=packaged,
        reason=reason,
        tables=tables,
        cells=cells,
    )


def _dates(entry: Mapping[str, object], key: str) -> dict[str, date]:
    """Module -> date, from one of a release entry's per-module date maps."""
    found = entry.get(key) or {}
    if not isinstance(found, dict):
        raise ValueError(f"{key} must map each module to a date")
    return {str(module).upper(): date.fromisoformat(str(day)) for module, day in found.items()}


def _remove_packs(version: str, packs_root: Path) -> None:
    """Delete release ``version``'s packs, so a rebuild leaves none behind."""
    for pack_dir in packs_root.glob(f"*-{version}"):
        if (pack_dir / PACK_FILE).is_file() and load_pack(pack_dir).info.version == version:
            shutil.rmtree(pack_dir)


def _one_package(folder: Path) -> Path:
    """The one taxonomy package in ``folder``: a zip in it, or a folder holding the manifest.

    The folder itself counts when it holds ``META-INF/taxonomyPackage.xml``,
    and so does each folder directly inside it that does.
    """
    if not folder.is_dir():
        raise EbaFilesError(f"missing folder: {folder}")
    found = [folder] if (folder / _PACKAGE_MANIFEST).is_file() else []
    found += [
        child
        for child in sorted(folder.iterdir())
        if child.suffix.lower() == ".zip" or (child / _PACKAGE_MANIFEST).is_file()
    ]
    if len(found) != 1:
        listed = ", ".join(path.name for path in found) or "none"
        raise EbaFilesError(f"{folder} must hold exactly one taxonomy package; found {listed}")
    return found[0]
