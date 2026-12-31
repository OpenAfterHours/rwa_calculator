"""
Opening a return from a form — the one way every page that takes a file reads it.

Pipeline position:
    a file chosen  ->  read_source  ->  readers.heading  ->  what the form shows of it
    the form sent  ->  read_source, then open_request  ->  OpenRequest
        ->  (in a dashboard task)  OpenRequest.open  ->  Workspace.open  ->  OpenedReturn

Key responsibilities:
- Take a file the browser uploaded, one it uploaded a moment ago to have it
  read, the path of one on this machine, or the packaged sample; and the header
  a fact table needs; and make it ready to open in the workspace.
- Refuse, in words a person can act on, a fact table without its header, a
  reference date that is not a date, or an identifier scheme the Filing Manual
  does not allow — at once, before any reading is
  attempted, so a refusal the form can make is never kept waiting behind the
  long work of reading and validating.
- Keep Home and the Compare page reading a file the same way.
- Take, optionally, the columns to break a fact table down by and the column
  that holds each line's reference (``readers.detail``), and refuse at once an
  answer to a repeat that is not one of the choices.

References:
- rwa_filer.readers.open_source — what opening a file means
- BoE XBRL Filing Manual v1.0.1 rule 2.8 — the identifier schemes a bank may use
- dash.tasks — where the opening itself runs
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Final

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from rwa_filer.model import ENTITY_SCHEMES
from rwa_filer.readers import DetailSpec, HeaderFields, carries_header
from rwa_filer.sample import SAMPLE_FIELDS, SAMPLE_PATH

if TYPE_CHECKING:
    from starlette.datastructures import FormData

    from rwa_filer.dash.workspace import OpenedReturn, Workspace
    from rwa_filer.progress import ProgressCallback

#: The text fields of an open form, echoed back when a return cannot be opened.
FORM_FIELDS: Final = (
    "path",
    "kept",
    "sample",
    "entity",
    "entity_scheme",
    "reference_date",
    "module",
    "currency",
    "taxonomy",
    "breakdown",
    "group_code",
    "line_ref",
    "on_repeat",
)
#: The values of the ``sample`` field: open the sample as it comes, whatever else
#: the form says; or open it with what the form says, which was filled in from it.
SAMPLE_AS_IT_COMES: Final = "as-it-comes"
SAMPLE_WITH_THE_FORM: Final = "with-the-form"


@dataclass(frozen=True)
class OpenRequest:
    """A return an open form names: checked, on this machine, ready to be opened.

    Attributes:
        path: Where the file is — the upload as saved in the workspace, or the
            path the person typed.
        name: The name the person knows the file by.
        fields: The header the person typed in.
        taxonomy: The release asked for, by version, or ``None`` for the default.
        detail: The columns to break the file down by, and its line reference;
            ``None`` to read it as a return, one row per cell.
    """

    path: Path
    name: str
    fields: HeaderFields
    taxonomy: str | None
    detail: DetailSpec | None = None

    def open(self, workspace: Workspace, progress: ProgressCallback | None = None) -> OpenedReturn:
        """Read and validate the file in ``workspace`` — the long part, told to ``progress``.

        Raises:
            ValueError: the file cannot be read.
            ReleaseNotFoundError: the taxonomy release could not be resolved.
        """
        return workspace.open(
            self.path,
            self.fields,
            name=self.name,
            taxonomy=self.taxonomy,
            progress=progress,
            detail=self.detail,
        )


@dataclass(frozen=True)
class Source:
    """The file a form names: where it is, and its name.

    ``kept`` is the key a later form names it by, if it was uploaded: a browser
    cannot fill a file field in again, so the form would ask for the file twice.
    """

    path: Path
    name: str
    kept: str = ""

    @property
    def held(self) -> dict[str, str]:
        """The form's own fields, as they should be when it is shown again with this file."""
        return {"kept": self.kept, "path": ""} if self.kept else {}


async def read_source(workspace: Workspace, form: FormData) -> Source:
    """The file a form names, saved into the workspace if it was uploaded.

    Raises:
        ValueError: it names none, or one uploaded to a dashboard that has since stopped.
    """
    upload = form.get("file")
    if isinstance(upload, UploadFile) and upload.filename:
        content = await upload.read()
        saved = await run_in_threadpool(workspace.save_upload, upload.filename, content)
        return Source(saved, upload.filename, workspace.keep_upload(saved, upload.filename))
    values = form_values(form)
    if values["sample"]:
        return Source(SAMPLE_PATH, SAMPLE_PATH.name)
    if values["path"]:
        path = Path(values["path"]).expanduser()
        return Source(path, path.name)
    if values["kept"]:
        kept = workspace.kept_upload(values["kept"])
        if kept is None:
            raise ValueError("That file is no longer held here. Choose it again.")
        return Source(*kept, values["kept"])
    raise ValueError("Choose a file to open, or give the path of one on this machine.")


def open_request(source: Source, values: dict[str, str]) -> OpenRequest:
    """The return an open form names: the file ``read_source`` found, and what was typed.

    Raises:
        ValueError: the header is incomplete for a fact table, the date is not
            a date, the identifier scheme is not one a return can be filed
            under, or the breakdown asked for is not one that can be read.
    """
    if values["sample"] == SAMPLE_AS_IT_COMES:
        values = values | SAMPLE_FIELDS
    fields = header_fields(values)
    detail = detail_spec(values)
    path, name = source.path, source.name
    if not carries_header(path) and not (fields.entity and fields.reference_date and fields.module):
        raise ValueError(
            f"{name} is a fact table, which carries no header: give the entity, the "
            "reference date and the module."
        )
    return OpenRequest(
        path=path, name=name, fields=fields, taxonomy=values["taxonomy"] or None, detail=detail
    )


def form_values(form: FormData) -> dict[str, str]:
    """The open form's text fields, trimmed."""
    return {name: str(form.get(name) or "").strip() for name in FORM_FIELDS}


def header_fields(values: dict[str, str]) -> HeaderFields:
    """The header the person typed in.

    An empty identifier scheme keeps the file's own, or the LEI scheme for a
    fact table, which states none.

    Raises:
        ValueError: the reference date is not a date, or the identifier scheme
            is not one of ``ENTITY_SCHEMES``.
    """
    text = values.get("reference_date", "")
    try:
        reference_date = date.fromisoformat(text) if text else None
    except ValueError:
        raise ValueError(f"{text!r} is not a date: write it as YYYY-MM-DD.") from None
    scheme = values.get("entity_scheme") or None
    if scheme is not None and scheme not in dict(ENTITY_SCHEMES):
        allowed = " or ".join(f"{name} ({uri})" for uri, name in ENTITY_SCHEMES)
        raise ValueError(
            f"{scheme!r} is not an identifier scheme a return can be filed under: choose {allowed}."
        )
    return HeaderFields(
        entity=values.get("entity") or None,
        reference_date=reference_date,
        module=values.get("module") or None,
        currency=values.get("currency") or None,
        entity_scheme=scheme,
    )


def detail_spec(values: dict[str, str]) -> DetailSpec | None:
    """The breakdown the person asked for, or ``None`` for none.

    Raises:
        ValueError: the answer to a repeated line reference is not a choice, or
            a column is named twice.
    """
    spec = DetailSpec.from_text(
        values.get("breakdown"),
        values.get("line_ref"),
        values.get("on_repeat"),
        values.get("group_code") or None,
    )
    return spec if spec.active else None


def page_number(text: str | None) -> int:
    """A page number from an address, 1 for anything that is not one."""
    try:
        return int(text) if text else 1
    except ValueError:
        return 1
