"""Tests for the release notes script in .github/scripts."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / ".github/scripts/release_notes.py"


def load_release_notes():
    """Import the workflow script, which sits outside any package."""
    spec = importlib.util.spec_from_file_location("release_notes", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release_notes = load_release_notes()


def reason(
    number: int = 1, title: str = "fix(data): keep anchors", why: str = "Because."
) -> object:
    """Build one reason the way fetch_reason would."""
    return release_notes.Reason(
        number=number,
        title=title,
        url=f"https://github.com/owner/repo/pull/{number}",
        why=why,
    )


class TestWhySection:
    """What the script takes out of a pull request body."""

    def test_stops_at_the_next_section(self):
        body = (
            "## Why\n\nThe matcher crossed folders.\n\n"
            "- `*` took nested files\n- `!(config)` never matched\n\n"
            "## What changed\n\nThe matcher is gone.\n"
        )
        assert release_notes.why_section(body) == (
            "The matcher crossed folders.\n\n- `*` took nested files\n- `!(config)` never matched"
        )

    def test_no_section_means_no_text(self):
        body = "## What the benchmarks measure\n\nThey measure the tools.\n"
        assert release_notes.why_section(body) == ""

    def test_a_heading_in_a_code_block_does_not_end_the_section(self):
        body = (
            "## Why\n\nThe setup prompt said:\n\n"
            "```markdown\n## What changed\nnothing\n```\n\n"
            "So agents skipped data files.\n\n## Scope\n\nOne file.\n"
        )
        assert release_notes.why_section(body) == (
            "The setup prompt said:\n\n"
            "```markdown\n## What changed\nnothing\n```\n\n"
            "So agents skipped data files."
        )

    def test_a_deeper_heading_stays_in_the_section(self):
        body = "## Why\n\nFirst.\n\n### Detail\n\nSecond.\n\n## Scope\n\nOut.\n"
        assert release_notes.why_section(body) == "First.\n\n### Detail\n\nSecond."

    def test_a_windows_body_reads_the_same(self):
        body = (
            "## Why\r\n\r\nThe server refused the file.\r\n\r\n## Scope\r\n\r\nOne.\r\n"
        )
        assert release_notes.why_section(body) == "The server refused the file."


class TestHeadings:
    """How a pull request's own headings fit under the notes."""

    def test_headings_move_below_the_reason(self):
        markdown = "# Top\n\ntext\n\n### Third\n"
        assert (
            release_notes.demote_headings(markdown, 4)
            == "#### Top\n\ntext\n\n#### Third\n"
        )

    def test_a_heading_in_a_code_block_is_left_alone(self):
        markdown = "```\n# Top\n```\n\n## Real\n"
        assert (
            release_notes.demote_headings(markdown, 4)
            == "```\n# Top\n```\n\n#### Real\n"
        )

    def test_a_hash_that_is_not_a_heading_is_left_alone(self):
        assert (
            release_notes.demote_headings("#hashtag and #182\n", 4)
            == "#hashtag and #182\n"
        )


class TestMentions:
    """What happens to an @mention a pull request body carries."""

    def test_a_mention_is_broken(self):
        assert (
            release_notes.hide_mentions("Asked by @octocat.")
            == "Asked by @<!---->octocat."
        )

    def test_a_mention_in_a_code_span_is_left_alone(self):
        assert (
            release_notes.hide_mentions("Set `@owner` in the map.")
            == "Set `@owner` in the map."
        )

    def test_a_mention_in_a_code_block_is_left_alone(self):
        markdown = "```yaml\nauthors: @octocat\n```"
        assert release_notes.hide_mentions(markdown) == markdown

    def test_an_email_address_is_left_alone(self):
        assert (
            release_notes.hide_mentions("Write to a@example.com.")
            == "Write to a@example.com."
        )

    def test_breaking_a_mention_twice_changes_nothing(self):
        once = release_notes.hide_mentions("Thanks @octocat")
        assert release_notes.hide_mentions(once) == once


class TestPullRequestNumbers:
    """Which pull requests a release holds."""

    def test_squash_subjects_give_their_numbers_in_order(self):
        subjects = [
            "feat(formats): outline JSON Lines files (#165)",
            "fix(schemas): read the YAML comment (#164)",
        ]
        assert release_notes.pull_request_numbers(subjects) == [165, 164]

    def test_a_subject_without_a_number_is_skipped(self):
        assert release_notes.pull_request_numbers(["chore: tidy up"]) == []

    def test_a_number_inside_a_subject_is_not_a_pull_request(self):
        assert release_notes.pull_request_numbers([
            "fix(yq): handle (#12) in text (#13)"
        ]) == [13]

    def test_each_number_comes_once(self):
        assert release_notes.pull_request_numbers(["a (#7)", "b (#7)"]) == [7]


class TestNotesWithReasons:
    """What the release body ends up holding."""

    def test_the_list_stays_above_the_reasons(self):
        notes = "### Bug Fixes\n\n* **schemas:** read the comment ([#164](url))\n"
        body = release_notes.notes_with_reasons(
            notes, [reason(number=164, why="The file was refused.")]
        )
        assert body.startswith(notes.rstrip("\n"))
        assert "\n\n## Why\n\n" in body
        assert body.endswith("The file was refused.\n")

    def test_a_reason_names_its_pull_request(self):
        body = release_notes.notes_with_reasons(
            "list", [reason(number=164, title="fix: read it")]
        )
        assert (
            "### fix: read it ([#164](https://github.com/owner/repo/pull/164))" in body
        )

    def test_no_reasons_leave_the_notes_as_they_are(self):
        notes = "### Bug Fixes\n\n* **schemas:** read the comment ([#164](url))\n"
        assert release_notes.notes_with_reasons(notes, []) == notes

    def test_a_reason_too_long_for_the_limit_is_left_out(self):
        reasons = [reason(number=1, why="a" * 500), reason(number=2, why="short")]
        body = release_notes.notes_with_reasons("list", reasons, limit=300)
        assert "a" * 500 not in body
        assert "short" in body

    def test_the_body_stays_within_the_limit(self):
        reasons = [reason(number=n, why="word " * 50) for n in range(1, 20)]
        body = release_notes.notes_with_reasons("list", reasons, limit=1000)
        assert len(body) <= 1000

    def test_a_heading_a_pull_request_wrote_does_not_close_the_why_section(self):
        body = release_notes.notes_with_reasons(
            "list", [reason(why="## Background\n\ntext")]
        )
        assert "#### Background" in body


class TestMissingTools:
    """What a release gets when git or gh is not installed."""

    def test_no_git_means_no_pull_requests(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise OSError(2, "No such file or directory", "git")

        monkeypatch.setattr(release_notes.subprocess, "run", refuse)
        assert release_notes.commit_subjects("v1.0.0", "v1.0.1") == []

    def test_no_gh_means_no_reason(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise OSError(2, "No such file or directory", "gh")

        monkeypatch.setattr(release_notes.subprocess, "run", refuse)
        assert release_notes.fetch_reason("owner/repo", 1) is None


class TestFences:
    """Which lines count as code."""

    @pytest.mark.parametrize(
        ("lines", "expected"),
        [
            (["text", "```", "code", "```", "text"], [False, True, True, True, False]),
            (["~~~", "```", "~~~", "x"], [True, True, True, False]),
            (["```py", "code"], [True, True]),
        ],
    )
    def test_fenced_marks_code_lines(self, lines, expected):
        assert release_notes.fenced(lines) == expected
