"""
The filing package for a generated COREP estate — PRA001 (Basel 3.1) or EBA 3.0 (CRR).

Pipeline position:
    COREPTemplateBundle -> canonical.build_canonical_return
        -> rwa_filer.filing.build_filing -> <name>.xbrl (+ .zip) + manifest

Key responsibilities:
- Carry the generated estate through to the file a firm uploads: re-address it
  to the taxonomy, validate it, and have ``rwa-filer`` write the instance.
- Refuse, by default, to write a return that is missing figures. A figure this
  calculator computes and the taxonomy has no cell for cannot be filed; writing
  the rest would produce a file that validates and is quietly incomplete. The
  caller may ask for it anyway, and is told exactly what was left out.

What is decided here and what is not: whether the estate is COMPLETE in the
taxonomy's terms is a fact about this calculator's output, so it is decided
here. Whether the placed figures may be filed — structure, then the published
rules — is ``rwa-filer``'s decision, and is taken as given.

A CRR estate is filed on the EBA's reporting framework 3.0 own-funds module
(COREP_OF_IND / COREP_OF_CON, taxonomy 3.0.1), and ``rwa-filer`` runs the EBA's
published validation rules on it as it runs the Bank's on PRA001. This
calculator's CRR estate is the credit-risk part of that return: it has no
C 00.01 (the nature of the report), which the EBA requires of every return, so
a CRR return built from it alone always breaks those two rules and is written
only when the caller accepts that (``allow_rule_breaks``).

References:
- Bank of England Banking Taxonomy v4.1.1 (PRA001); BoE XBRL Filing Manual
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON)
- docs/development/workspace.md — the filing-mapping ratchet lists what has no place
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from rwa_calc.reporting.filing.canonical import build_canonical_return
from rwa_filer.filing import build_filing

if TYPE_CHECKING:
    from pathlib import Path

    import polars as pl

    from rwa_calc.reporting.corep.generator import COREPTemplateBundle
    from rwa_calc.reporting.filing.canonical import CanonicalMapping
    from rwa_filer.filing import FilingPackage
    from rwa_filer.model import ReturnHeader
    from rwa_filer.taxonomy.pack import TaxonomyPack
    from rwa_filer.xbrl.writer import InstanceOptions

logger = logging.getLogger(__name__)

#: Why nothing was written: non-zero figures have no cell in the taxonomy.
BLOCKED_BY_UNPLACED: Final = "unplaced_figures"


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class FilingOutcome:
    """What building the filing package for one estate produced.

    Attributes:
        mapping: The estate re-addressed to the taxonomy, with the cells that
            have no place there.
        package: ``rwa-filer``'s result — the validation, and the files where
            they were written. ``None`` when the estate was not complete and
            the build stopped before validation.
    """

    mapping: CanonicalMapping
    package: FilingPackage | None
    missing_reporting_inputs: tuple[str, ...] = ()

    @property
    def written(self) -> bool:
        """Whether an instance was written."""
        return self.package is not None and self.package.written

    @property
    def blocked_by(self) -> str | None:
        """Why nothing was written: ``"unplaced_figures"``, ``"missing_sources"``, ``"structure"`` or ``"rules"``."""
        if self.package is None:
            if self.missing_reporting_inputs:
                return "missing_reporting_inputs"
            if self.unplaced_figures.height:
                return BLOCKED_BY_UNPLACED
            if self.mapping.missing_sources.height:
                return "missing_sources"
            return "perimeter" if self.mapping.perimeter_findings else BLOCKED_BY_UNPLACED
        return self.package.blocked_by

    @property
    def unplaced_figures(self) -> pl.DataFrame:
        """The non-zero figures the written instance does not carry."""
        return self.mapping.unplaced_figures

    @property
    def is_complete(self) -> bool:
        """Whether every mandatory source is present and every non-zero figure has a taxonomy cell."""
        return (
            self.unplaced_figures.is_empty()
            and self.mapping.missing_sources.is_empty()
            and not self.missing_reporting_inputs
        )

    @property
    def is_submittable(self) -> bool:
        """Complete, written, and nothing found blocks submission."""
        return (
            self.is_complete
            and not self.mapping.perimeter_findings
            and self.package is not None
            and self.package.written
            and self.package.validation.is_submittable
        )


def build_filing_package(
    corep: COREPTemplateBundle,
    header: ReturnHeader,
    directory: Path,
    *,
    pack: TaxonomyPack | None = None,
    options: InstanceOptions | None = None,
    name: str | None = None,
    allow_incomplete: bool = False,
    allow_rule_breaks: bool = False,
    allow_structure_findings: bool = False,
    always_zip: bool = False,
) -> FilingOutcome:
    """Write the filing package for a generated COREP bundle.

    Args:
        corep: The generated COREP bundle, Basel 3.1 or CRR.
        header: Who is reporting, for which date. Its module must be one the
            bundle's framework is filed under (``canonical.filing_target``):
            ``PRA001`` for Basel 3.1, ``COREP_OF_IND`` or ``COREP_OF_CON`` for CRR.
        directory: Where the files go.
        pack: The taxonomy. Defaults to the module's pack in the release the
            estate is laid out for, whatever the reference date.
        options: How numbers are stated in the instance.
        name: The files' base name.
        allow_incomplete: Write the instance even though non-zero figures have
            no place in the taxonomy. They are left out of the file and listed
            on the outcome.
        allow_rule_breaks: Write the instance even though a published rule is
            broken or rule coverage is insufficient. A CRR return built from
            this estate alone needs it: see the module docstring.
        allow_structure_findings: Write the instance even though the return
            has structure findings — a header the Bank rejects, say, as a
            synthetic return written under a reserved test scheme has. What the
            findings leave with nothing to be written as is left out and listed
            on the package (``rwa_filer.filing.build_filing``). Such a file is
            never submittable.
        always_zip: Write a zip whatever the instance's size.

    Returns:
        A ``FilingOutcome``. Nothing is written while ``blocked_by`` is set.

    Raises:
        ValueError: ``header.module`` is not a module the bundle's framework is
            filed under.
        ReleaseNotFoundError: no ``pack`` was given and rwa-filer does not
            ship the release the estate is laid out for.
    """
    mapping = build_canonical_return(corep, header, pack=pack)
    missing = mapping.unplaced_figures.height
    if corep.missing_reporting_inputs:
        logger.warning(
            "Filing lacks source controls: %s", "; ".join(corep.missing_reporting_inputs)
        )
        if not allow_incomplete:
            return FilingOutcome(
                mapping=mapping,
                package=None,
                missing_reporting_inputs=tuple(corep.missing_reporting_inputs),
            )
    if mapping.perimeter_findings and not allow_incomplete:
        logger.warning("Filing perimeter incomplete: %s", "; ".join(mapping.perimeter_findings))
        return FilingOutcome(mapping=mapping, package=None)
    sources = mapping.missing_sources.height
    if (missing or sources) and not allow_incomplete:
        logger.warning(
            "filing package not written: %d unplaced figure(s), %d missing source(s)",
            missing,
            sources,
        )
        return FilingOutcome(mapping=mapping, package=None)

    package = build_filing(
        mapping.canonical,
        directory,
        pack=pack,
        # Filed on the release the figures were placed in, never one the date
        # would choose: our layout follows one release at a time.
        taxonomy=None if pack is not None else mapping.taxonomy,
        options=options,
        name=name,
        allow_rule_breaks=allow_rule_breaks,
        allow_structure_findings=allow_structure_findings,
        always_zip=always_zip,
    )
    if package.written and (missing or sources):
        logger.warning(
            "incomplete filing package written: %d unplaced figure(s), %d missing source(s)",
            missing,
            sources,
        )
    return FilingOutcome(
        mapping=mapping,
        package=package,
        missing_reporting_inputs=tuple(corep.missing_reporting_inputs),
    )
