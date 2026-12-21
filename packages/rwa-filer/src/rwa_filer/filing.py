"""
The filing package — one return, validated, as the files a firm submits and keeps.

Pipeline position:
    CanonicalReturn -> validate_return -> the XBRL writer (``xbrl.writer``)
        -> <name>.xbrl (+ <name>.zip) + <name>.manifest.json
    (with ``evidence=``)  ->  evidence.collect_evidence -> evidence.write_evidence
        -> the evidence file, its checksum recorded in the manifest

Key responsibilities:
- Validate with the accuracy the file will state. The rules' comparisons allow
  for rounding according to each fact's ``decimals``, so the validation that
  decides whether the file is written uses the ``decimals`` it will be written
  with.
- Decide whether a return may be written. A structure finding stops it by
  default: such a return cannot be expressed in the taxonomy as it stands. So
  does a broken published rule, because the regulator would reject the file.
  Each can be overridden, separately, because a preparer sometimes needs the
  file to investigate — and neither override changes the verdict.
- Say what a file written despite a structure finding leaves out. Every fact
  the taxonomy can express is written; a fact it cannot — the cell a finding
  names, or one the writer cannot write for want of it — is left out, and the
  package and the manifest list each one. So is a fact of an XBRL source that
  the reader could place in no cell: it never became part of the return, and
  the file is short of the source by it. Such a file is never the whole
  return, and nothing is written at all where no fact can be.
- Check the structure once. The validation checks it; the writer is then handed
  the return already checked (``xbrl.writer._write_checked``), or the findings
  that check made (``xbrl.writer._write_expressible``), which is sound only
  because the return and the pack written are the ones just validated.
- Write the instance, and a zip beside it when the Filing Manual requires one
  (over 10 MB) or the caller asks for one.
- Write a manifest: what was filed, against which taxonomy, with which checksum
  and under which validation result — which cells a preparer overrode, with
  what each held before, and which cells the file leaves out. It is the
  evidence that the file a firm uploaded is
  the file that was checked. Its validation result is the report's record, so
  it carries the labels of known issues with the published rules (each
  finding's ``publisher_issues`` and the summary's) — beside the verdict,
  never in place of it.
- Be reproducible. Nothing in the three files depends on when or where they
  were built unless the caller passes a creation time.
- Where asked, write the evidence behind the verdict (``rwa_filer.evidence``)
  from the same evaluation pass — whether or not the return is written, since
  a blocked return is when it is most needed — and record its checksum in the
  manifest, so a sign-off of the manifest covers the evidence too.

References:
- BoE XBRL Filing Manual v1.0.1: "Submission of an XBRL file" (files over
  10 MB are zipped), rule 1.1 (the ``.xbrl`` extension, inside a zip too)
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from rwa_filer import __version__
from rwa_filer.boe.engine import MAX_FAILURES, Accuracy
from rwa_filer.evidence import collect_evidence, write_evidence
from rwa_filer.progress import PHASE_WRITING, Progress, notify
from rwa_filer.release import choose_release
from rwa_filer.validate.report import to_record
from rwa_filer.validate.returns import validate_return
from rwa_filer.xbrl.reader import FINDING_FACT_NOT_INDICATED, FINDING_UNKNOWN_DATAPOINT
from rwa_filer.xbrl.writer import (
    GENERATOR_ID,
    InstanceOptions,
    LeftOut,
    _held,
    _write_checked,
    _write_expressible,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date
    from pathlib import Path

    from rwa_filer.boe.catalogue import RuleBook
    from rwa_filer.evidence import EvidenceFile
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.progress import ProgressCallback
    from rwa_filer.readers.detail import ReturnDetail
    from rwa_filer.release import Release
    from rwa_filer.taxonomy.pack import TaxonomyPack
    from rwa_filer.validate.checker import Finding
    from rwa_filer.validate.identity import SourceIdentity
    from rwa_filer.validate.returns import ReturnValidation
    from rwa_filer.workflow.adjustments import AppliedAdjustment
    from rwa_filer.xbrl.writer import Instance

logger = logging.getLogger(__name__)

# =============================================================================
# Constants
# =============================================================================

#: An instance larger than this MUST be zipped before upload (Filing Manual,
#: "greater than 10Mb"). Read as the smaller of the two megabytes: a file zipped
#: that need not be is accepted, and one not zipped that must be is not.
ZIP_THRESHOLD_BYTES: Final = 10_000_000

INSTANCE_SUFFIX: Final = ".xbrl"
ZIP_SUFFIX: Final = ".zip"
MANIFEST_SUFFIX: Final = ".manifest.json"
MANIFEST_FORMAT: Final = 1

#: Why a return was not written.
BLOCKED_BY_STRUCTURE: Final = "structure"
BLOCKED_BY_RULES: Final = "rules"

#: How many of the cells a file leaves out the manifest lists one by one. Its
#: counts cover them all; the validation's findings name the rest.
LEFT_OUT_LISTED: Final = 500

#: What the manifest counts a left-out cell under when no finding names it.
LEFT_OUT_BY_NO_FINDING: Final = "other"

#: The findings of reading an XBRL source about a fact the reader could place
#: in no cell (``xbrl.reader``), each with why no file written from the return
#: holds it: such a fact never became part of the return.
_NOT_IN_THE_RETURN: Final[Mapping[str, str]] = {
    FINDING_UNKNOWN_DATAPOINT: "the source file holds it, and the module has no cell for it",
    FINDING_FACT_NOT_INDICATED: (
        "the source file holds it only for templates it does not declare as reported"
    ),
}

#: The timestamp of the instance inside a zip. Fixed, so a zip of the same
#: instance is the same zip; it is the earliest date the format can hold.
_ZIP_DATE: Final = (1980, 1, 1, 0, 0, 0)


# =============================================================================
# Public entry point
# =============================================================================


@dataclass(frozen=True)
class FilingPackage:
    """What building a filing produced.

    Attributes:
        validation: The validation the decision rests on. Always present.
        blocked_by: ``None`` when the instance was written; otherwise
            ``"structure"`` or ``"rules"`` — what stopped it.
        instance: The written instance's counts, or ``None``.
        left_out: What the written instance does not hold
            (``xbrl.writer.LeftOut``): facts of an XBRL source the reader could
            place in no cell first, then the cells of the return the writer
            left out. Empty unless it was written despite a structure finding.
        instance_path: The ``.xbrl`` file, or ``None``.
        zip_path: The ``.zip`` holding it, where one was written.
        manifest_path: The manifest. Written whenever the instance is.
        evidence: The evidence file, where one was asked for. Written whether
            or not the instance is.
    """

    validation: ReturnValidation
    blocked_by: str | None = None
    instance: Instance | None = None
    instance_path: Path | None = None
    zip_path: Path | None = None
    manifest_path: Path | None = None
    evidence: EvidenceFile | None = None
    left_out: tuple[LeftOut, ...] = ()

    @property
    def written(self) -> bool:
        """Whether an instance was written."""
        return self.instance_path is not None

    @property
    def upload_path(self) -> Path | None:
        """The file to upload: the zip where there is one, else the instance."""
        return self.zip_path or self.instance_path


def build_filing(
    ret: CanonicalReturn,
    directory: Path,
    *,
    pack: TaxonomyPack | None = None,
    rulebook: RuleBook | None = None,
    release: Release | None = None,
    taxonomy: str | None = None,
    today: date | None = None,
    options: InstanceOptions | None = None,
    name: str | None = None,
    allow_rule_breaks: bool = False,
    allow_structure_findings: bool = False,
    always_zip: bool = False,
    source_findings: Sequence[Finding] = (),
    adjustments: Sequence[AppliedAdjustment] = (),
    evidence: Path | None = None,
    source: SourceIdentity | None = None,
    submission_date: date | None = None,
    progress: ProgressCallback | None = None,
    detail: ReturnDetail | None = None,
    max_failures: int | None = MAX_FAILURES,
) -> FilingPackage:
    """Validate ``ret`` and, if it may be filed, write its filing package.

    Args:
        ret: The return.
        directory: Where the files go. Created if absent.
        pack: The taxonomy pack; its rules come from the same release.
        rulebook: The rules to run, in place of the release's own.
        release: A release already resolved (``rwa_filer.release``).
        taxonomy: The release to file against, by version. With none of
            ``pack``, ``release`` and ``taxonomy``, the default release for the
            module (see ``validate_return``).
        today: The run date the default release is worked out for.
        options: How numbers are stated in the instance.
        name: The files' base name. Defaults to
            ``<entity>_<module>_<reference date>``.
        allow_rule_breaks: Write the instance even though a published rule is
            broken or rule coverage is insufficient. The result still says so.
        allow_structure_findings: Write the instance even though a structure
            finding stands. The file holds every fact the taxonomy can express
            and leaves out the rest, which ``FilingPackage.left_out`` and the
            manifest list; the result still says it is not submittable. It is
            a file to look at, not one to file. It does not override a broken
            rule, and ``allow_rule_breaks`` does not override a structure
            finding: a caller that means both passes both.
        always_zip: Write a zip whatever the instance's size. Without it one is
            written where the instance is too large to upload as it is, and
            where an earlier build left one of the same name.
        source_findings: Findings from reading the return's source, e.g. an
            XBRL instance. They count as structure findings.
        adjustments: The overrides already applied to ``ret``
            (``workflow.adjustments.apply_adjustments``). They are recorded in
            the manifest, with what each cell held before; they are not
            applied again here.
        evidence: Where to write the evidence behind the verdict
            (``rwa_filer.evidence``; ``.gz`` to compress). Its creation time is
            ``options.created_at``.
        source: The file the return was read from, for the identity block.
        submission_date: The day the package will be submitted: the Bank's
            validations deny list in force that day applies (see
            ``validate_return``). Defaults to the run date.
        progress: Told which step the build is on: the validation's steps
            (``validate_return``), then writing the package when it is written.
        detail: The rows ``ret`` was summed from, when it was read as a
            detail (``readers.detail``). The manifest records which file, which
            columns and how many rows; it has no ``detail`` entry otherwise.
        max_failures: Maximum recorded failure details per rule; ``None`` records all.
            This does not change validation or filing decisions.

    Returns:
        A ``FilingPackage``. Nothing is written when ``blocked_by`` is set —
        which, for ``"structure"``, it is with ``allow_structure_findings``
        too where the return holds no fact the taxonomy can express.

    Raises:
        ReleaseNotFoundError: the release could not be resolved.
        UnwritableReturnError: the validation found nothing to stop the return
            and the writer still cannot write a fact of it. The message names
            the cell.
    """
    options = options or InstanceOptions()
    accuracy = Accuracy(options.monetary_decimals, options.percentage_decimals)
    chosen = choose_release(
        ret.header.module,
        release=release,
        pack=pack,
        rulebook=rulebook,
        taxonomy=taxonomy,
        today=today,
    )
    evidence_file = None
    identity = None
    if evidence is not None:
        collected = collect_evidence(
            ret,
            release=chosen,
            accuracy=accuracy,
            source_findings=source_findings,
            source=source,
            submission_date=submission_date,
            progress=progress,
            max_failures=max_failures,
        )
        validation = collected.validation
        # The block the evidence header carries is the manifest's too: handed
        # along, so one build fingerprints its facts once.
        identity = collected.identity
        evidence_file = write_evidence(collected, evidence, generated_at=options.created_at)
    else:
        validation = validate_return(
            ret,
            release=chosen,
            accuracy=accuracy,
            source_findings=source_findings,
            source=source,
            submission_date=submission_date,
            progress=progress,
            max_failures=max_failures,
        )
    by_structure = FilingPackage(
        validation=validation, blocked_by=BLOCKED_BY_STRUCTURE, evidence=evidence_file
    )
    if validation.structure and not allow_structure_findings:
        return by_structure
    # Each override answers for its own kind of finding, so the rules are asked
    # about on their own: a structure finding is not a rule break to allow.
    if any(finding.is_blocking for finding in validation.rules) and not allow_rule_breaks:
        return FilingPackage(
            validation=validation, blocked_by=BLOCKED_BY_RULES, evidence=evidence_file
        )

    notify(progress, Progress(PHASE_WRITING))
    # The writer's own structure check is skipped, not its job: the validation
    # above ran that check on this return against this pack.
    if allow_structure_findings and not validation.is_submittable:
        # Written despite what was found: whatever cannot be a fact is left out
        # and listed. Only a return already called not submittable is written
        # this way, so a file that leaves something out never sits beside a
        # verdict that says it may be filed.
        instance = _write_expressible(ret, validation.pack, options, validation.structure)
        if not instance.facts:
            return by_structure
        left_out = (*_unplaced(source_findings), *instance.left_out)
    else:
        instance = _write_checked(ret, validation.pack, options)
        left_out = instance.left_out
    base = name or default_name(ret)
    directory.mkdir(parents=True, exist_ok=True)
    instance_path = directory / f"{base}{INSTANCE_SUFFIX}"
    instance_path.write_bytes(instance.content)

    zip_path = None
    zipped = directory / f"{base}{ZIP_SUFFIX}"
    # One an earlier build left is written again: it would hold that build's
    # figures under this return's name, beside a file with the right ones.
    if always_zip or len(instance.content) > ZIP_THRESHOLD_BYTES or zipped.exists():
        zip_path = zipped
        _write_zip(zip_path, instance_path.name, instance.content)

    manifest_path = directory / f"{base}{MANIFEST_SUFFIX}"
    manifest = _manifest(ret, validation, instance, options, instance_path, zip_path, identity)
    manifest["adjustments"] = [applied.as_record() for applied in adjustments]
    manifest["evidence"] = None if evidence_file is None else _evidence_record(evidence_file)
    if detail is not None:
        manifest["detail"] = detail.as_record()
    if left_out:
        manifest["left_out"] = _left_out_record(left_out)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    logger.info(
        "filing package written: %s (%d bytes, %d fact(s), %d cell(s) left out); submittable=%s",
        instance_path.name,
        len(instance.content),
        instance.facts,
        len(left_out),
        validation.is_submittable,
    )
    return FilingPackage(
        validation=validation,
        instance=instance,
        instance_path=instance_path,
        zip_path=zip_path,
        manifest_path=manifest_path,
        evidence=evidence_file,
        left_out=left_out,
    )


def default_name(ret: CanonicalReturn) -> str:
    """``<entity>_<module>_<reference date>``, safe as a file name on any system."""
    header = ret.header
    entity = re.sub(r"[^A-Za-z0-9]+", "", header.entity_identifier) or "entity"
    module = re.sub(r"[^A-Za-z0-9]+", "", header.module) or "module"
    return f"{entity}_{module}_{header.reference_date.isoformat()}"


# =============================================================================
# Private helpers
# =============================================================================


def _write_zip(path: Path, member: str, content: bytes) -> None:
    """A zip holding the instance and nothing else, byte-identical for identical input."""
    info = zipfile.ZipInfo(member, date_time=_ZIP_DATE)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(info, content, compresslevel=9)


def _manifest(
    ret: CanonicalReturn,
    validation: ReturnValidation,
    instance: Instance,
    options: InstanceOptions,
    instance_path: Path,
    zip_path: Path | None,
    identity: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """What was written, against what, with which checksum, under which verdict.

    ``identity`` is the run's identity block where evidence was collected, so it
    is not computed a second time; ``None`` has the record compute it.
    """
    record = to_record(ret, validation, identity=identity)
    return {
        "format": MANIFEST_FORMAT,
        "generator": {"id": GENERATOR_ID, "version": __version__},
        "created_at": options.created_at.isoformat(timespec="seconds")
        if options.created_at
        else None,
        "identity": record["identity"],
        "header": record["header"],
        "taxonomy": record["taxonomy"],
        "instance": {
            "file": instance_path.name,
            "bytes": len(instance.content),
            "sha256": hashlib.sha256(instance.content).hexdigest(),
            "facts": instance.facts,
            "cells": instance.cells,
            "contexts": instance.contexts,
            "filing_indicators": list(instance.filing_indicators),
            "monetary_decimals": options.monetary_decimals,
            "percentage_decimals": options.percentage_decimals,
        },
        "zip": None
        if zip_path is None
        else {
            "file": zip_path.name,
            "bytes": zip_path.stat().st_size,
            "sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
        },
        "upload": (zip_path or instance_path).name,
        "validation": {
            "status": record["status"],
            "submittable": record["submittable"],
            "completeness": record["completeness"],
            "summary": record["summary"],
            "findings": record["findings"],
        },
    }


def _unplaced(source_findings: Sequence[Finding]) -> tuple[LeftOut, ...]:
    """The facts of an XBRL source that are not in the return, so not in its file.

    Such a fact has no cell to be addressed by, so it is named as the reader
    names it: by what it reports, its metric and dimension members.
    """
    return tuple(
        LeftOut(
            cell=position.source_ref or "a fact of the source file",
            code=finding.code,
            holds=_held(position.value, position.text_value),
            reason=_NOT_IN_THE_RETURN[finding.code],
        )
        for finding in source_findings
        if finding.code in _NOT_IN_THE_RETURN
        for position in finding.positions
    )


def _left_out_record(left_out: Sequence[LeftOut]) -> dict[str, Any]:
    """The cells the instance does not hold, as the manifest records them.

    Counted in full, by the finding that names each; listed one by one up to
    ``LEFT_OUT_LISTED``, in the order the package gives them.
    """
    by_finding: dict[str, int] = {}
    for item in left_out:
        code = item.code or LEFT_OUT_BY_NO_FINDING
        by_finding[code] = by_finding.get(code, 0) + 1
    return {
        "cells": len(left_out),
        "by_finding": dict(sorted(by_finding.items())),
        "listed": [
            {"cell": item.cell, "finding": item.code, "holds": item.holds, "reason": item.reason}
            for item in left_out[:LEFT_OUT_LISTED]
        ],
    }


def _evidence_record(evidence: EvidenceFile) -> dict[str, Any]:
    """The evidence file as the manifest records it: by name, checksum and identity."""
    return {
        "file": evidence.path.name,
        "sha256": evidence.sha256,
        "content_sha256": evidence.content_sha256,
        "evidence_id": evidence.evidence_id,
        "records": dict(evidence.records),
    }
