"""List broken relative Markdown links and anchors in docs/. Use --check to fail on any.

The source scan approximates heading IDs and skips fenced code. Pair it with a
strict Zensical build to check the rendered headings and included snippets.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_ROOT = REPO_ROOT / "docs"

#: Directories under docs/ that are not site pages.
EXCLUDED_DIRS = {"assets", "overrides"}

_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*([^)\s]+?)(?:\s+\"[^\"]*\")?\s*\)")
# The heading text is captured to end-of-line and right-stripped by the caller.
# Trimming it with a trailing ``\s*$`` instead would make the gap between the
# lazy ``(.*?)`` and that ``\s*`` ambiguous, and the engine would try every split
# of it — quadratic in the length of a heading it fails to match.
_HEADING_RE = re.compile(r"^(#{1,6})\s++(.*)$")
_ATTR_ID_RE = re.compile(r"\{[:#][^}]*\}\s*$")
_ATTR_ID_CAPTURE_RE = re.compile(r"#([\w-]+)")
_HTML_ID_RE = re.compile(r"<a\s+(?:id|name)=[\"']([^\"']+)[\"']")
_INLINE_ANCHOR_RE = re.compile(r"\[\]\(\)\{\s*#([\w-]+)")
_CODE_SPAN_RE = re.compile(r"`[^`]*`")
_EXTERNAL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


class BrokenLink(NamedTuple):
    """One dead reference: the page, its line, the target, and why it is dead."""

    page: str
    line: int
    target: str
    reason: str


def census() -> list[BrokenLink]:
    """Every broken relative link/anchor across the docs tree, sorted."""
    pages = sorted(
        page
        for page in DOCS_ROOT.rglob("*.md")
        if not (set(page.relative_to(DOCS_ROOT).parts[:-1]) & EXCLUDED_DIRS)
    )
    anchors = {page: _page_anchors(page) for page in pages}
    broken: list[BrokenLink] = []
    for page in pages:
        broken.extend(_check_page(page, anchors))
    return broken


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if any link is broken")
    args = parser.parse_args()
    broken = census()
    _report(broken)
    sys.stderr.write(f"{len(broken)} broken links\n")
    return int(args.check and bool(broken))


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _report(broken: list[BrokenLink]) -> None:
    for item in broken:
        sys.stdout.write(f"{item.page}:{item.line}: {item.target} ({item.reason})\n")


def _check_page(page: Path, anchors: dict[Path, set[str]]) -> list[BrokenLink]:
    broken: list[BrokenLink] = []
    rel = str(page.relative_to(REPO_ROOT)).replace("\\", "/")
    for line_no, line in enumerate(_content_lines(page), start=1):
        for match in _LINK_RE.finditer(_CODE_SPAN_RE.sub("", line)):
            target = match.group(1)
            problem = _check_target(page, target, anchors)
            if problem is not None:
                broken.append(BrokenLink(rel, line_no, target, problem))
    return broken


def _check_target(page: Path, target: str, anchors: dict[Path, set[str]]) -> str | None:
    if _EXTERNAL_RE.match(target) or target.startswith("//"):
        return None
    path_part, _, anchor = target.partition("#")

    if not path_part:
        dest = page
    else:
        base = DOCS_ROOT if path_part.startswith("/") else page.parent
        dest = (base / path_part.lstrip("/")).resolve()
        if not dest.exists():
            return "missing file"
        if dest.is_dir():
            dest = dest / "index.md"
            if not dest.exists():
                return "directory without index.md"

    if not anchor or dest.suffix != ".md":
        return None
    dest_anchors = anchors.get(dest)
    if dest_anchors is None:
        dest_anchors = _page_anchors(dest) if dest.exists() else set()
        anchors[dest] = dest_anchors
    if anchor not in dest_anchors:
        return "missing anchor"
    return None


def _content_lines(page: Path) -> list[str]:
    """The page's lines with fenced code blocks blanked out."""
    lines: list[str] = []
    in_fence = False
    for line in page.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            lines.append("")
            continue
        lines.append("" if in_fence else line)
    return lines


def _page_anchors(page: Path) -> set[str]:
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    for line in _content_lines(page):
        heading = _HEADING_RE.match(line)
        if heading:
            text = heading.group(2).rstrip()
            attr = _ATTR_ID_RE.search(text)
            if attr:
                explicit = _ATTR_ID_CAPTURE_RE.search(attr.group(0))
                text = text[: attr.start()].rstrip()
                if explicit:
                    anchors.add(explicit.group(1))
                    continue
            slug = _slugify(_strip_markup(text))
            if slug in seen:
                seen[slug] += 1
                slug = f"{slug}_{seen[slug]}"
            else:
                seen[slug] = 0
            anchors.add(slug)
        for html_id in _HTML_ID_RE.finditer(line):
            anchors.add(html_id.group(1))
        for inline in _INLINE_ANCHOR_RE.finditer(line):
            anchors.add(inline.group(1))
    return anchors


def _strip_markup(text: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.replace("**", "").replace("*", "").replace("__", "")


def _slugify(text: str) -> str:
    """python-markdown ``toc`` default slug: strip punctuation, hyphenate runs."""
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[-\s]+", "-", text)


if __name__ == "__main__":
    raise SystemExit(main())
