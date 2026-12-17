"""
The filing page — whether a completed run can be filed as an XBRL return.

Pipeline position:
    api.rest.filing_status (verdict payload) -> ui.views.filing -> filing.html

Key responsibilities:
- Turn the REST verdict into what the page shows: one headline, what stands in
  the way and how much of it, and which downloads may be offered.
- Decide the downloads in ONE place. A file is offered as the return only when
  nothing stands in the way; a file with figures left out or rules broken is
  offered only under a label that says so; a structure finding offers nothing,
  because no valid file can be written from it.
- Carry the consolidation basis a CRR run is checked on into every link: it
  chooses the module (COREP_OF_IND or COREP_OF_CON), so a download must be the
  return the verdict was for. The identifier scheme is carried the same way:
  an FRN checked under the FCA register must be filed under it.
- Offer the identifier schemes the Bank of England accepts (its XBRL Filing
  Manual, rule 2.8), and refuse any other before a verdict is asked for.

This module holds no filing logic: every number comes from the payload, which
``rwa_calc.reporting.filing`` and ``rwa-filer`` produce.

References:
- src/rwa_calc/api/rest.py — ``filing_status`` / ``filing_package``
- Bank of England Banking Taxonomy v4.1.1 (PRA001); BoE XBRL Filing Manual
  v1.0.1, rule 2.8 (the entity identifier and its scheme)
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlencode

from rwa_filer.model import ENTITY_SCHEMES

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Findings listed on the page. The JSON verdict carries them all.
FINDINGS_SHOWN: Final = 25

BLOCKED_BY_UNPLACED: Final = "unplaced_figures"
BLOCKED_BY_STRUCTURE: Final = "structure"
BLOCKED_BY_RULES: Final = "rules"
BLOCKED_BY_MISSING_INPUTS: Final = "missing_reporting_inputs"
BLOCKED_BY_MISSING_SOURCES: Final = "missing_sources"
BLOCKED_BY_PERIMETER: Final = "perimeter"

_HEADLINES: Final[Mapping[str | None, tuple[str, str]]] = {
    None: (
        "info",
        "Nothing stands in the way: the return validates and can be written for submission.",
    ),
    BLOCKED_BY_UNPLACED: (
        "warn",
        "Not written: this run reports figures the taxonomy has no cell for. A file "
        "without them would be an incomplete return.",
    ),
    BLOCKED_BY_MISSING_INPUTS: (
        "warn",
        "Not written: reporting inputs this return is built from are missing, so some of "
        "its figures have no source. A file without them would be an incomplete return.",
    ),
    BLOCKED_BY_MISSING_SOURCES: (
        "warn",
        "Not written: a mandatory source is missing — an opening balance or period ledger a "
        "movement template reports from. A file without it would be an incomplete return.",
    ),
    BLOCKED_BY_PERIMETER: (
        "warn",
        "Not written: the firm's reporting perimeter and signed filing decisions are not "
        "available, so which templates the return must hold cannot be settled.",
    ),
    BLOCKED_BY_STRUCTURE: (
        "error",
        "Not written: the file cannot be laid out as the taxonomy requires — the reporting "
        "entity's identifier, or some of the placed figures, cannot be expressed in it. No "
        "valid file can be produced until the findings below are resolved.",
    ),
    BLOCKED_BY_RULES: (
        "error",
        "Not written: the return breaks published validation rules the gateway would "
        "reject it for.",
    ),
}


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class Download:
    """One download link, and what the file it gives is."""

    label: str
    url: str
    caution: str = ""


@dataclass(frozen=True)
class FilingPage:
    """Everything ``filing.html`` renders.

    Attributes:
        run_id / framework: The run the page is about.
        entity_identifier: The identifier the verdict was asked for; empty
            before the form is submitted.
        entity_scheme: The scheme it was asked under; empty for the default,
            the LEI scheme.
        schemes: The schemes the form offers, as (scheme, short name) pairs,
            the LEI scheme first.
        consolidation_basis: The basis a CRR verdict was asked on, where the
            run has none of its own; empty otherwise.
        bases: The bases the form offers — set only for a CRR run with no
            basis of its own, where the basis chooses the module.
        problem: Why there is no verdict (a CRR run with no basis, no taxonomy
            for the estate); empty otherwise.
        status: The REST verdict payload, or ``None`` before the form is
            submitted or where there is a ``problem``.
        review: The verdict with every override applied — what would still
            stand in the way of a file for review. It carries the validation
            findings even where unplaced figures block ``status``.
        tone / headline: The callout's style and its one sentence.
        downloads: The files that may be offered, most trustworthy first.
        findings: The first ``FINDINGS_SHOWN`` findings.
        findings_hidden: How many more the verdict holds.
    """

    run_id: str
    framework: str
    entity_identifier: str = ""
    entity_scheme: str = ""
    schemes: tuple[tuple[str, str], ...] = ENTITY_SCHEMES
    consolidation_basis: str = ""
    bases: tuple[str, ...] = ()
    problem: str = ""
    status: Mapping[str, Any] | None = None
    review: Mapping[str, Any] | None = None
    tone: str = "info"
    headline: str = ""
    downloads: tuple[Download, ...] = ()
    findings: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    findings_hidden: int = 0


def filing_page(
    run_id: str,
    framework: str,
    *,
    entity_identifier: str = "",
    entity_scheme: str = "",
    consolidation_basis: str = "",
    bases: tuple[str, ...] = (),
    status: Mapping[str, Any] | None = None,
    review: Mapping[str, Any] | None = None,
    problem: str = "",
) -> FilingPage:
    """Build the page model.

    Args:
        run_id: The run.
        framework: Its framework label, for the heading.
        entity_identifier: The reporting entity's identifier, as entered.
        entity_scheme: The scheme chosen for it; empty for the LEI scheme.
            Carried into every download link.
        consolidation_basis: The basis chosen for a CRR run with none of its
            own; carried into every download link.
        bases: The bases to offer on the form.
        status: ``api.rest.filing_status``'s payload for that identifier.
        review: The same with ``allow_incomplete`` and ``allow_rule_breaks``;
            omitted, no file for review is offered.
        problem: Why no verdict could be reached, in place of ``status``.
    """
    if status is None:
        return FilingPage(
            run_id,
            framework,
            entity_identifier=entity_identifier,
            entity_scheme=entity_scheme,
            consolidation_basis=consolidation_basis,
            bases=bases,
            problem=problem,
        )
    blocked_by = status["blocked_by"]
    tone, headline = _HEADLINES.get(blocked_by, _HEADLINES[BLOCKED_BY_STRUCTURE])
    validated = status if status.get("validation") else (review or status)
    findings = tuple((validated.get("validation") or {}).get("findings", ()))
    reviewable = review is not None and bool(review["written"])
    return FilingPage(
        run_id=run_id,
        framework=framework,
        entity_identifier=entity_identifier,
        entity_scheme=entity_scheme,
        consolidation_basis=consolidation_basis,
        bases=bases,
        status=status,
        review=review,
        tone=tone,
        headline=headline,
        downloads=_downloads(
            run_id,
            {
                "entity_identifier": entity_identifier,
                "entity_scheme": entity_scheme,
                "consolidation_basis": consolidation_basis,
            },
            blocked_by,
            reviewable=reviewable,
        ),
        findings=findings[:FINDINGS_SHOWN],
        findings_hidden=max(0, len(findings) - FINDINGS_SHOWN),
    )


def scheme_problem(entity_scheme: str) -> str:
    """Why a verdict cannot be asked under ``entity_scheme``; empty if it can.

    Only the schemes the form offers are accepted. Any other — the register
    with ``https``, a trailing slash — is a scheme the Bank of England rejects
    the file for (BoE XBRL Filing Manual v1.0.1, rule 2.8), so the page says
    so before a return is generated for it.
    """
    if not entity_scheme or entity_scheme in dict(ENTITY_SCHEMES):
        return ""
    offered = " or ".join(f"{name} ({scheme})" for scheme, name in ENTITY_SCHEMES)
    return (
        f"{entity_scheme!r} is not an identifier scheme a return can be filed under: "
        f"choose {offered}."
    )


# =============================================================================
# Private helpers
# =============================================================================


def _downloads(
    run_id: str, asked: Mapping[str, str], blocked_by: str | None, *, reviewable: bool
) -> tuple[Download, ...]:
    """The downloads the verdict allows.

    Nothing in the way: the return. Otherwise, where a file can still be
    written with the overrides (``reviewable``): that file, labelled for what
    it is. A structure finding leaves nothing to offer — no valid file exists.
    ``asked`` is what the verdict was asked for (the identifier, and its
    scheme and the basis where one was chosen); every link asks for the same.
    """

    def url(**allow: bool) -> str:
        query = {"run_id": run_id, **{name: value for name, value in asked.items() if value}}
        query.update({name: "true" for name, wanted in allow.items() if wanted})
        return f"/api/filing/package?{urlencode(query)}"

    offered: list[Download] = []
    if blocked_by is None:
        offered.append(Download("Download the filing package", url()))
    elif reviewable:
        offered.append(
            Download(
                "Download for review (not a submittable return)",
                url(allow_incomplete=True, allow_rule_breaks=True),
                caution=(
                    "Written with whatever stands in the way overridden. The package's manifest "
                    "records that it is not submittable, and where figures were left out the "
                    "package lists each one."
                ),
            )
        )
    return tuple(offered)
