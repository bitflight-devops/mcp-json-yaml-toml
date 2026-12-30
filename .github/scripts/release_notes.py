#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Add the "## Why" section of each pull request to the generated release notes.

The release job writes the list that `mathieudutour/github-tag-action` generates to a
file, then runs this script to put the reasons under it. A pull request whose body has
no "## Why" section keeps only its line in the list.

Usage:
    uv run --script .github/scripts/release_notes.py \
        --notes release-notes.md --base v1.2.3 --head v1.2.4
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

WHY_HEADING = re.compile(r"^ {0,3}##[ \t]+Why[ \t]*#*[ \t]*$")
SECTION_END = re.compile(r"^ {0,3}#{1,2}([ \t]|$)")
HEADING = re.compile(r"^( {0,3})(#{1,6})([ \t]+.*)?$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
CODE_SPAN = re.compile(r"(`+[^`]*`+)")
MENTION = re.compile(r"(?<![\w/@-])@([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)")
SQUASHED_PULL_REQUEST = re.compile(r"\(#(\d+)\)[ \t]*$")

# Reasons sit under this heading, so a heading inside one starts a level deeper.
REASON_LEVEL = 4

# GitHub documents no length limit for a release body. Reports of its API refusing one
# put the limit near 125,000 characters, so stay below that and drop whole reasons
# rather than half of one.
BODY_LIMIT = 120_000


@dataclass(frozen=True)
class Reason:
    """Why one pull request was made, as the release notes show it."""

    number: int
    title: str
    url: str
    why: str


def fenced(lines: Sequence[str]) -> list[bool]:
    """Mark each line that a fenced code block holds, its fences included.

    A fence closes only on the same character, so a `~~~` line inside a ``` block
    stays content.
    """
    inside: list[bool] = []
    fence = ""
    for line in lines:
        match = FENCE.match(line)
        if fence:
            inside.append(True)
            if (
                match
                and match.group(1)[0] == fence[0]
                and len(match.group(1)) >= len(fence)
            ):
                fence = ""
        else:
            inside.append(match is not None)
            if match:
                fence = match.group(1)
    return inside


def why_section(body: str) -> str:
    """Return the text under a pull request body's "## Why" heading.

    Args:
        body: The pull request body, as GitHub stores it.

    Returns:
        The section without its heading, or "" when the body has no such section.
        The section ends at the next heading of the same level or higher that no
        code block holds, so its lists, links and code blocks come back whole.
    """
    lines = body.replace("\r\n", "\n").split("\n")
    inside = fenced(lines)
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if not inside[i] and WHY_HEADING.match(line)
        ),
        None,
    )
    if start is None:
        return ""
    end = next(
        (
            j
            for j in range(start + 1, len(lines))
            if not inside[j] and SECTION_END.match(lines[j])
        ),
        len(lines),
    )
    return "\n".join(lines[start + 1 : end]).strip("\n")


def demote_headings(markdown: str, floor: int) -> str:
    """Push every heading down to `floor` at the shallowest, keeping code blocks as they are.

    A heading a pull request author wrote would otherwise close the section it sits in
    and leave the rest of the notes under it.
    """
    lines = markdown.split("\n")
    inside = fenced(lines)
    kept: list[str] = []
    for line, in_code in zip(lines, inside, strict=True):
        match = None if in_code else HEADING.match(line)
        if match and len(match.group(2)) < floor:
            kept.append(f"{match.group(1)}{'#' * floor}{match.group(3) or ''}")
        else:
            kept.append(line)
    return "\n".join(kept)


def hide_mentions(markdown: str) -> str:
    """Break every @mention outside code, so a release notifies nobody a second time.

    The HTML comment keeps the name readable and stops GitHub from linking it. This is
    what release-drafter's `change-body-escapes` does to a pull request body it quotes
    (https://github.com/release-drafter/release-drafter#change-authors-and-escaping).
    Text inside code spans and fenced code blocks stays byte for byte, because a comment
    there would show as itself.
    """
    lines = markdown.split("\n")
    inside = fenced(lines)
    kept: list[str] = []
    for line, in_code in zip(lines, inside, strict=True):
        if in_code:
            kept.append(line)
            continue
        kept.append(
            "".join(
                part if part.startswith("`") else MENTION.sub(r"@<!---->\1", part)
                for part in CODE_SPAN.split(line)
            )
        )
    return "\n".join(kept)


def pull_request_numbers(subjects: Iterable[str]) -> list[int]:
    """Return the pull request number of each squash commit subject, in order, once each."""
    numbers: list[int] = []
    for subject in subjects:
        found = SQUASHED_PULL_REQUEST.search(subject)
        if found:
            number = int(found.group(1))
            if number not in numbers:
                numbers.append(number)
    return numbers


def render(reason: Reason) -> str:
    """Write one reason as release notes show it, under a heading that names its pull request."""
    heading = f"{'#' * (REASON_LEVEL - 1)} {hide_mentions(reason.title)} ([#{reason.number}]({reason.url}))"
    return f"{heading}\n\n{demote_headings(hide_mentions(reason.why), REASON_LEVEL)}"


def notes_with_reasons(
    notes: str, reasons: Sequence[Reason], limit: int = BODY_LIMIT
) -> str:
    """Return the generated list with a "## Why" section holding every reason that fits.

    Args:
        notes: The generated list of changes.
        reasons: The reason for each pull request of the release, in the order to show.
        limit: Longest release body to produce, in characters.

    Returns:
        The notes unchanged when no reason fits, and otherwise the notes, a "## Why"
        heading, and the reasons that fit. A reason that does not fit is left out whole
        and named on standard error.
    """
    body = notes.rstrip("\n")
    opening = "\n\n## Why\n\n"
    room = limit - len(body) - len(opening)
    entries: list[str] = []
    for reason in reasons:
        entry = render(reason)
        cost = len(entry) + (2 if entries else 0)
        if cost > room:
            print(
                f"::warning::Left the reason for #{reason.number} out of the release notes, "
                f"which would pass {limit} characters",
                file=sys.stderr,
            )
            continue
        entries.append(entry)
        room -= cost
    if not entries:
        return notes
    return f"{body}{opening}" + "\n\n".join(entries) + "\n"


def run(command: Sequence[str]) -> subprocess.CompletedProcess[str] | None:
    """Run a command, and return None when it is not installed."""
    try:
        return subprocess.run(
            list(command), capture_output=True, text=True, check=False
        )
    except OSError as error:
        print(f"::warning::Could not run {command[0]}: {error}", file=sys.stderr)
        return None


def commit_subjects(base: str, head: str) -> list[str]:
    """Read the subject of each commit a release adds, oldest first.

    Falls back to the whole history of `head` when `base` names no commit, which is
    what the tag action reports for a first release.
    """
    for span in [f"{base}..{head}", head] if base else [head]:
        done = run(["git", "log", "--reverse", "--format=%s", span])
        if done is None:
            return []
        if done.returncode == 0:
            return done.stdout.splitlines()
        print(
            f"::warning::git log {span} failed: {done.stderr.strip()}", file=sys.stderr
        )
    return []


def fetch_reason(repo: str, number: int) -> Reason | None:
    """Ask GitHub for one pull request and keep what the notes need from it.

    Returns None when the request fails or the body has no "## Why" section, so that
    one unreadable pull request costs only its own reason.
    """
    done = run(["gh", "api", f"repos/{repo}/pulls/{number}"])
    if done is None:
        return None
    if done.returncode != 0:
        print(
            f"::warning::Could not read #{number}: {done.stderr.strip()}",
            file=sys.stderr,
        )
        return None
    try:
        pull = json.loads(done.stdout)
    except json.JSONDecodeError as error:
        print(f"::warning::Could not read #{number}: {error}", file=sys.stderr)
        return None
    why = why_section(pull.get("body") or "")
    if not why:
        return None
    return Reason(
        number=number,
        title=(pull.get("title") or "").strip(),
        url=pull.get("html_url") or f"https://github.com/{repo}/pull/{number}",
        why=why,
    )


def main() -> int:
    """Put the reason for each pull request of a release under its generated list."""
    parser = argparse.ArgumentParser(
        description="Add pull request reasons to release notes."
    )
    parser.add_argument(
        "--notes", required=True, type=Path, help="File holding the generated list."
    )
    parser.add_argument("--base", default="", help="Tag the release follows.")
    parser.add_argument(
        "--head", required=True, help="Commit or tag the release points at."
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", ""),
        help="Repository to read pull requests from, as owner/name.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=BODY_LIMIT,
        help="Longest body to write, in characters.",
    )
    arguments = parser.parse_args()

    notes = arguments.notes.read_text(encoding="utf-8")
    numbers = pull_request_numbers(commit_subjects(arguments.base, arguments.head))
    reasons = [
        reason
        for reason in (fetch_reason(arguments.repo, number) for number in numbers)
        if reason is not None
    ]
    arguments.notes.write_text(
        notes_with_reasons(notes, reasons, arguments.limit), encoding="utf-8"
    )
    print(
        f"Added {len(reasons)} of {len(numbers)} pull request reasons to {arguments.notes}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
