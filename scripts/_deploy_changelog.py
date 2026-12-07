"""
Changelog promotion helper for scripts/deploy.py.

Engineers append bullets under `## [Unreleased]` as work lands. When deploy.py
runs, this module:

1. Extracts those bullets,
2. Drops placeholder lines ("(Next release changes will go here)"),
3. Writes the real bullets under a new `## [version] - YYYY-MM-DD` section,
   after any lead paragraphs written above the first `###` subsection,
4. Resets `[Unreleased]` to the canonical empty placeholder.

It also reads the promoted section back (`extract_version_section`) so the
GitHub Release can carry the same notes, and cuts those notes to fit a release
body when they are longer than GitHub accepts (`fit_release_notes`). The public
entry points are pure string transforms so they can be unit-tested without
touching the filesystem.
"""

from __future__ import annotations

import re
from datetime import date

PLACEHOLDER_BULLET = "- (Next release changes will go here)"

EMPTY_UNRELEASED_BLOCK = (
    "## [Unreleased]\n"
    "\n"
    "### Added\n"
    f"{PLACEHOLDER_BULLET}\n"
    "\n"
    "### Changed\n"
    f"{PLACEHOLDER_BULLET}\n"
    "\n"
    "---\n"
)

FALLBACK_SUBSECTIONS = "### Changed\n- Version bump for PyPI release\n\n"

#: GitHub refuses to create a release whose body is longer than this many characters.
GITHUB_RELEASE_BODY_LIMIT = 125_000

#: The part of that limit the changelog section may use. `gh release create
#: --generate-notes` appends GitHub's own notes (the merged-PR list and the compare
#: link) below the section, and the release fails if the two together run over.
RELEASE_NOTES_BUDGET = 90_000


def promote_unreleased(content: str, new_version: str, *, today: str | None = None) -> str:
    """
    Promote the `[Unreleased]` block into a new `## [version] - today` section.

    Returns the rewritten content. If `new_version` already has a section in the
    file, content is returned unchanged.
    """
    today = today or date.today().strftime("%Y-%m-%d")

    if f"## [{new_version}]" in content:
        return content

    header = "## [Unreleased]"
    terminator = "\n---\n"
    start = content.find(header)
    body_start = content.find("\n", start) if start != -1 else -1
    term_idx = content.find(terminator, body_start) if body_start != -1 else -1

    if start == -1 or term_idx == -1:
        return _insert_fallback_version(content, new_version, today)

    body = content[body_start + 1 : term_idx]
    end = term_idx + len(terminator)

    lead = _lead_paragraphs(body)
    real_sections = _drop_placeholders(_parse_subsections(body))
    new_version_body = (f"{lead}\n\n" if lead else "") + _format_subsections(real_sections)
    if not new_version_body:
        new_version_body = FALLBACK_SUBSECTIONS

    new_block = f"## [{new_version}] - {today}\n\n{new_version_body}---\n"
    replacement = f"{EMPTY_UNRELEASED_BLOCK}\n{new_block}"

    return content[:start] + replacement + content[end:]


def update_version_table(
    content: str,
    new_version: str,
    old_version: str,
    today: str,
) -> str:
    """Update the optional version table near the bottom of the changelog."""
    table_pattern = rf"\| {re.escape(old_version)} \| [\d-]+ \| Current \|"
    if not re.search(table_pattern, content):
        return content

    content = re.sub(r"\| Previous \|$", "| - |", content, flags=re.MULTILINE)
    table_replacement = (
        f"| {new_version} | {today} | Current |\n| {old_version} | {today} | Previous |"
    )
    return re.sub(table_pattern, table_replacement, content)


def extract_version_section(content: str, version: str) -> str | None:
    """
    Return the body of `## [version] - date`, without its header or closing rule.

    This is the block `promote_unreleased` just wrote, read back so the GitHub
    Release can carry the same notes. Returns None if the version has no section.
    """
    header = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n", content, re.MULTILINE)
    if header is None:
        return None
    rest = content[header.end() :]
    end = re.search(r"^(?:---|## \[)", rest, re.MULTILINE)
    body = rest if end is None else rest[: end.start()]
    return body.strip() or None


def fit_release_notes(
    section: str, full_notes_url: str, *, budget: int = RELEASE_NOTES_BUDGET
) -> str:
    """
    Fit a promoted changelog section into the body of a GitHub Release.

    A section within `budget` characters is returned unchanged. A longer one is cut
    after the last whole entry (lead paragraph, bullet or subsection) that fits,
    and ends with a link to the full notes. GitHub refuses an over-long body, and
    deploy.py creates the release only after the tag is pushed, so notes that do
    not fit would leave a pushed tag with nothing published.
    """
    if len(section) <= budget:
        return section
    note = (
        "**These notes are cut short to fit a GitHub Release.** "
        f"The full notes for this version are in the [changelog]({full_notes_url})."
    )
    room = max(budget - len(note) - 2, 0)
    kept = section[: _whole_entries_end(section, room)].rstrip()
    return f"{kept}\n\n{note}" if kept else note


def _lead_paragraphs(body: str) -> str:
    """The text above the first `###` subsection: a release summary, when one was written."""
    lead: list[str] = []
    for line in body.split("\n"):
        if _is_subsection_header(line):
            break
        lead.append(line)
    return "\n".join(lead).strip()


def _whole_entries_end(text: str, limit: int) -> int:
    """
    The length of the longest prefix of `text`, at most `limit`, that ends between entries.

    An entry is a top-level bullet with its continuation lines, or a paragraph that
    starts after a blank line. A subsection header is kept only with an entry under it.
    """
    end = 0
    offset = 0
    after_header = False
    previous_blank = False
    for line in text.split("\n"):
        if offset - 1 > limit:
            break
        if _is_subsection_header(line):
            if offset > 0:
                end = offset - 1
            after_header = True
        elif line.startswith("- ") or (previous_blank and line[:1] not in ("", " ", "\t")):
            if offset > 0 and not after_header:
                end = offset - 1
            after_header = False
        previous_blank = not line.strip()
        offset += len(line) + 1
    return end


def _is_subsection_header(line: str) -> bool:
    return line.startswith("###") and line[3:4].isspace()


def _parse_subsections(body: str) -> dict[str, list[str]]:
    """
    Split an [Unreleased] body into `{section_name: [bullet_block, ...]}`.

    A bullet block is a top-level `- ` line plus every indented continuation or
    nested line that follows it, joined with newlines. Bullets in this changelog
    routinely run to dozens of wrapped lines with nested sub-bullets, so a parser
    that kept only the first line of each would silently truncate the release
    notes down to a sentence fragment.
    """
    sections: dict[str, list[str]] = {}
    current: str | None = None
    block: list[str] = []

    def flush() -> None:
        nonlocal block
        if current is not None and block:
            while block and not block[-1].strip():
                block.pop()
            sections[current].append("\n".join(block))
        block = []

    for line in body.split("\n"):
        if _is_subsection_header(line):
            flush()
            current = line[3:].strip()
            sections.setdefault(current, [])
            continue
        if current is None:
            continue
        if line.startswith("- "):
            flush()
            block = [line]
            continue
        # Continuation of the open bullet: wrapped text, a nested sub-bullet, or a
        # blank line between them. Anything else ends the block.
        if block and (not line.strip() or line.startswith((" ", "\t"))):
            block.append(line)

    flush()
    return sections


def _drop_placeholders(sections: dict[str, list[str]]) -> dict[str, list[str]]:
    """Drop placeholder bullets and any sections that become empty."""
    cleaned: dict[str, list[str]] = {}
    for name, bullets in sections.items():
        real = [b for b in bullets if b.strip() != PLACEHOLDER_BULLET]
        if real:
            cleaned[name] = real
    return cleaned


def _format_subsections(sections: dict[str, list[str]]) -> str:
    if not sections:
        return ""
    parts = [f"### {name}\n" + "\n".join(bullets) for name, bullets in sections.items()]
    return "\n\n".join(parts) + "\n\n"


def _insert_fallback_version(content: str, new_version: str, today: str) -> str:
    """Insert a stub version section when [Unreleased] is missing."""
    new_section = f"## [{new_version}] - {today}\n\n{FALLBACK_SUBSECTIONS}---\n\n"
    match = re.search(r"^## \[\d", content, re.MULTILINE)
    if match is None:
        return content.rstrip() + f"\n\n{new_section}"
    return content[: match.start()] + new_section + content[match.start() :]
