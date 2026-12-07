"""Unit tests for the changelog promotion helper used by scripts/deploy.py."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _deploy_changelog import (  # noqa: E402  # ty: ignore[unresolved-import]
    EMPTY_UNRELEASED_BLOCK,
    GITHUB_RELEASE_BODY_LIMIT,
    RELEASE_NOTES_BUDGET,
    extract_version_section,
    fit_release_notes,
    promote_unreleased,
    update_version_table,
)

TODAY = "2026-05-26"
FULL_NOTES_URL = "https://example.test/blob/v0.2.15/docs/appendix/changelog.md"


def _wrap(unreleased_body: str) -> str:
    """Build a minimal changelog containing the given [Unreleased] body + one prior version."""
    return (
        "# Changelog\n"
        "\n"
        "## [Unreleased]\n"
        f"{unreleased_body}"
        "---\n"
        "\n"
        "## [0.2.14] - 2026-05-25\n"
        "\n"
        "### Added\n"
        "- Prior release bullet.\n"
        "\n"
        "---\n"
    )


class TestPromoteUnreleased:
    def test_placeholder_only_falls_back_to_version_bump_bullet(self):
        body = (
            "\n"
            "### Added\n"
            "- (Next release changes will go here)\n"
            "\n"
            "### Changed\n"
            "- (Next release changes will go here)\n"
            "\n"
        )
        content = _wrap(body)

        result = promote_unreleased(content, "0.2.15", today=TODAY)

        assert "## [0.2.15] - 2026-05-26" in result
        assert "Version bump for PyPI release" in result
        # [Unreleased] is reset to placeholder.
        assert EMPTY_UNRELEASED_BLOCK in result
        # Placeholder bullets do not survive into the new version section.
        new_section = result.split("## [0.2.15]")[1].split("## [0.2.14]")[0]
        assert "(Next release changes will go here)" not in new_section
        # Prior version is intact.
        assert "- Prior release bullet." in result

    def test_real_bullets_are_promoted_into_new_version(self):
        body = (
            "\n"
            "### Changed\n"
            "- Real change one.\n"
            "- Real change two.\n"
            "\n"
            "### Added\n"
            "- Real addition.\n"
            "\n"
        )
        content = _wrap(body)

        result = promote_unreleased(content, "0.2.15", today=TODAY)

        new_section = result.split("## [0.2.15]")[1].split("## [0.2.14]")[0]
        assert "- Real change one." in new_section
        assert "- Real change two." in new_section
        assert "- Real addition." in new_section
        assert "Version bump for PyPI release" not in new_section

        # [Unreleased] is reset cleanly.
        unreleased_section = result.split("## [Unreleased]")[1].split("## [0.2.15]")[0]
        assert "- Real change one." not in unreleased_section
        assert "(Next release changes will go here)" in unreleased_section

    def test_mixed_placeholder_and_real_keeps_only_real(self):
        body = (
            "\n"
            "### Added\n"
            "- (Next release changes will go here)\n"
            "- Real addition survives.\n"
            "\n"
            "### Changed\n"
            "- (Next release changes will go here)\n"
            "\n"
        )
        content = _wrap(body)

        result = promote_unreleased(content, "0.2.15", today=TODAY)

        new_section = result.split("## [0.2.15]")[1].split("## [0.2.14]")[0]
        assert "- Real addition survives." in new_section
        assert "(Next release changes will go here)" not in new_section
        # Changed had only a placeholder; the empty section is dropped from the new block.
        assert "### Changed" not in new_section

    def test_rerun_with_existing_version_returns_content_unchanged(self):
        content = _wrap("\n### Added\n- Some real bullet.\n\n")
        # Pretend the version is already there.
        content_with_version = (
            content + "\n## [0.2.15] - 2026-05-26\n\n### Changed\n- whatever\n\n---\n"
        )

        result = promote_unreleased(content_with_version, "0.2.15", today=TODAY)

        assert result == content_with_version

    def test_multiline_bullet_survives_promotion_intact(self):
        """A wrapped bullet with nested sub-bullets promotes whole, not just its first line."""
        body = (
            "\n"
            "### Fixed\n"
            "- **A defect whose description wraps across several lines** and keeps\n"
            "  going onto a continuation line that carries the closing detail.\n"
            "  - A nested sub-bullet with its own wrapped\n"
            "    continuation line.\n"
            "  - A second nested sub-bullet.\n"
            "- A second top-level bullet.\n"
            "\n"
        )
        content = _wrap(body)

        result = promote_unreleased(content, "0.2.15", today=TODAY)

        new_section = result.split("## [0.2.15]")[1].split("## [0.2.14]")[0]
        assert "  going onto a continuation line that carries the closing detail." in new_section
        assert "  - A nested sub-bullet with its own wrapped" in new_section
        assert "    continuation line." in new_section
        assert "  - A second nested sub-bullet." in new_section
        assert "- A second top-level bullet." in new_section
        # The wrapped body must not leak back into the reset [Unreleased] block.
        unreleased_section = result.split("## [Unreleased]")[1].split("## [0.2.15]")[0]
        assert "nested sub-bullet" not in unreleased_section

    def test_blank_line_inside_a_bullet_is_kept(self):
        body = (
            "\n"
            "### Fixed\n"
            "- Opening line of the bullet.\n"
            "\n"
            "  A second paragraph belonging to the same bullet.\n"
            "\n"
        )
        content = _wrap(body)

        result = promote_unreleased(content, "0.2.15", today=TODAY)

        new_section = result.split("## [0.2.15]")[1].split("## [0.2.14]")[0]
        assert "  A second paragraph belonging to the same bullet." in new_section

    def test_subsection_order_is_preserved(self):
        body = (
            "\n"
            "### Fixed\n"
            "- Fix bullet.\n"
            "\n"
            "### Added\n"
            "- Add bullet.\n"
            "\n"
            "### Changed\n"
            "- Change bullet.\n"
            "\n"
        )
        content = _wrap(body)

        result = promote_unreleased(content, "0.2.15", today=TODAY)
        new_section = result.split("## [0.2.15]")[1].split("## [0.2.14]")[0]

        fixed_pos = new_section.index("### Fixed")
        added_pos = new_section.index("### Added")
        changed_pos = new_section.index("### Changed")
        assert fixed_pos < added_pos < changed_pos

    def test_lead_paragraphs_above_the_first_subsection_are_promoted_first(self):
        # Arrange — a release summary written above `### Added`, as the 0.4.0
        # changelog has; the parser used to skip everything before the first `###`.
        body = (
            "\n"
            "The calculator now runs on Polars 2, and\n"
            "is faster on it.\n"
            "\n"
            "- A headline bullet above the subsections.\n"
            "\n"
            "### Added\n"
            "- New thing.\n"
            "\n"
        )

        # Act
        result = promote_unreleased(_wrap(body), "0.2.15", today=TODAY)

        # Assert
        section = extract_version_section(result, "0.2.15")
        assert section == (
            "The calculator now runs on Polars 2, and\n"
            "is faster on it.\n"
            "\n"
            "- A headline bullet above the subsections.\n"
            "\n"
            "### Added\n"
            "- New thing."
        )
        assert result.count("The calculator now runs on Polars 2") == 1, "left in [Unreleased]"

    def test_lead_paragraphs_alone_need_no_stub_bullet(self):
        # Arrange
        body = "\nA release that is only a summary.\n\n"

        # Act
        result = promote_unreleased(_wrap(body), "0.2.15", today=TODAY)

        # Assert
        assert extract_version_section(result, "0.2.15") == "A release that is only a summary."


class TestUpdateVersionTable:
    def test_no_table_returns_content_unchanged(self):
        content = "no table here\n"
        assert update_version_table(content, "0.2.15", "0.2.14", TODAY) == content

    def test_table_row_is_updated(self):
        content = (
            "| Version | Date       | Status   |\n"
            "|---------|------------|----------|\n"
            "| 0.2.14 | 2026-05-25 | Current |\n"
            "| 0.2.13 | 2026-05-23 | Previous |\n"
        )

        result = update_version_table(content, "0.2.15", "0.2.14", TODAY)

        assert "| 0.2.15 | 2026-05-26 | Current |" in result
        assert "| 0.2.14 | 2026-05-26 | Previous |" in result


class TestExtractVersionSection:
    """The promoted section is reused verbatim as the GitHub Release notes."""

    def test_returns_the_section_body_without_header_or_rule(self):
        # Arrange
        content = _wrap("\n### Added\n- Unreleased thing.\n\n")

        # Act
        section = extract_version_section(content, "0.2.14")

        # Assert
        assert section == "### Added\n- Prior release bullet."

    def test_missing_version_is_none(self):
        # Arrange
        content = _wrap("\n")

        # Act / Assert
        assert extract_version_section(content, "9.9.9") is None

    def test_freshly_promoted_section_round_trips_with_multiline_bullets(self):
        # Arrange
        body = (
            "\n"
            "### Fixed\n"
            "- **A wrapped bullet** that runs on\n"
            "  to a second line.\n"
            "  - with a nested sub-bullet\n"
            "\n"
            "### Added\n"
            "- Second bullet.\n"
            "\n"
        )
        promoted = promote_unreleased(_wrap(body), "0.2.15", today=TODAY)

        # Act
        section = extract_version_section(promoted, "0.2.15")

        # Assert
        assert section is not None
        assert section.startswith("### Fixed")
        assert "  - with a nested sub-bullet" in section
        assert "- Second bullet." in section
        assert "## [" not in section, "the header of the NEXT section leaked in"
        assert "---" not in section
        assert "Unreleased" not in section
        assert "Prior release bullet" not in section, "read past the section into 0.2.14"


def _long_section(bullets: int) -> str:
    """A promoted section of wrapped bullets, the shape that outgrows a GitHub Release."""
    entries = "\n".join(
        f"- Bullet {i:04d} says what changed.\n  A wrapped continuation line."
        for i in range(bullets)
    )
    return f"A lead paragraph.\n\n### Fixed\n{entries}"


class TestFitReleaseNotes:
    """GitHub refuses a release body over its limit, which would strand a pushed tag."""

    def test_notes_within_the_budget_are_unchanged(self):
        # Arrange
        section = _long_section(3)

        # Act / Assert
        assert fit_release_notes(section, FULL_NOTES_URL, budget=len(section)) == section

    def test_long_notes_are_cut_to_the_budget_after_a_whole_bullet(self):
        # Arrange
        section = _long_section(500)
        budget = len(section) // 2

        # Act
        notes = fit_release_notes(section, FULL_NOTES_URL, budget=budget)

        # Assert
        assert len(notes) <= budget
        kept = notes[: notes.rindex("\n\n")]
        assert section.startswith(kept)
        assert kept.endswith("  A wrapped continuation line."), "cut inside a bullet"
        assert section[len(kept) :].lstrip("\n").startswith("- Bullet ")

    def test_cut_notes_link_to_the_full_changelog(self):
        # Arrange
        section = _long_section(500)

        # Act
        notes = fit_release_notes(section, FULL_NOTES_URL, budget=len(section) // 2)

        # Assert
        assert FULL_NOTES_URL in notes

    def test_a_single_entry_longer_than_the_budget_is_still_cut(self):
        # Arrange
        section = "### Fixed\n- " + "word " * 5000

        # Act
        notes = fit_release_notes(section, FULL_NOTES_URL, budget=2000)

        # Assert
        assert len(notes) <= 2000
        assert FULL_NOTES_URL in notes

    def test_budget_leaves_githubs_generated_notes_room_under_the_limit(self):
        # `--generate-notes` appends the merged-PR list below these notes; ~70 PRs
        # took about 15,000 characters in the 0.4.0 cycle.
        assert GITHUB_RELEASE_BODY_LIMIT - RELEASE_NOTES_BUDGET >= 30_000


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
