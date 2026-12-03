"""Protect the coverage denominator and the reference scanner's scope."""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf
from scripts.pra001_citation_inventory import _direct_refs

from rwa_filer.release import resolve_release

INVENTORY = (
    Path(__file__).resolve().parents[2] / "docs/development/pra001-annex-citation-inventory.md"
)


def test_appendix_inventory_covers_each_published_pra001_table_once() -> None:
    """Unimplemented or unreviewed templates must not disappear from the denominator."""
    pack = resolve_release("PRA001", "4.1.1").pack
    inventory = INVENTORY.read_text(encoding="utf-8")
    codes = re.findall(r"`((?:C|OF)\d{2,3}\.\d{2}\.\d{2}\.\d{2})`", inventory)
    assert sorted(codes) == sorted(pack.tables)
    of07 = next(line for line in inventory.splitlines() if line.startswith("| OF07.00 |"))
    references = of07.split("|")[4].strip().split(", ")
    assert {"111", "111(1)(a)", "218-239"} <= set(references)


def test_scanner_keeps_sibling_sections_separate() -> None:
    """A heading switch ends the previous scope even when both share one page."""
    with pymupdf.open() as document:
        for _ in range(8):
            document.new_page()
        page = document.new_page()
        for index, line in enumerate(
            (
                "3.2. OF 07.00 - Standardised credit risk",
                "3.2.5. Instructions",
                "Article 111(1)(a) and Articles",
                "218-239 apply.",
                "3.3. IRB introduction",
                "Article 147 is shared guidance.",
                "3.3.6. OF 08.04 - Flow statements",
                "Article 438(h) applies.",
            ),
            1,
        ):
            page.insert_text((60, 22 * index), line)
        source = document.tobytes()

    assert _direct_refs(source) == (
        {"OF07.00": {"111(1)(a)", "218-239"}, "C08.04": {"438(h)"}},
        {"OF07.00": {9}, "C08.04": {9}},
    )


def test_review_perimeter_covers_every_of07_of08_of09_variant() -> None:
    """A variant cannot disappear merely because it lacks an implemented feed."""
    pack = resolve_release("PRA001", "4.1.1").pack
    scope = INVENTORY.with_name("pra001-of07-of08-of09-evidence.md").read_text(encoding="utf-8")
    documented = re.findall(r"^\| `(\w+\.\d{2}\.\d{2}\.\d{2})` \|", scope, re.M)
    expected = [
        code for code in pack.tables if code.startswith(("OF07.", "OF08.", "OF09.", "C08.", "C09."))
    ]
    assert sorted(documented) == sorted(expected)
