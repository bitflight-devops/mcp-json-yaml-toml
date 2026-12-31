"""Take the reason for a change from the "## Why" section of its pull request.

Usage:
    release_note.py check
        Check that the pull request in $GITHUB_EVENT_PATH has the reason if the release prints it.
    release_note.py notes < context.json > context-with-reasons.json
        Add the reason of each pull request to the context that git-cliff prints.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from itertools import zip_longest
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

CONFIG = Path(__file__).parents[2] / "cliff.toml"


def read_why(body: str) -> str:
    """Return the text of the "## Why" section without its hints, or nothing."""
    lines = body.split("\n")
    tokens = MarkdownIt().parse(body)
    start, end = None, len(lines)
    for token, following in zip_longest(tokens, tokens[1:]):
        first, after = token.map or (0, 0)
        if (
            token.type == "heading_open"
            and not token.level
            and token.tag in {"h1", "h2"}
        ):
            if start is not None:
                end = first
                break
            if following and following.content == "Why":
                start = after
        elif token.type == "html_block" and token.content.startswith("<!--"):
            rest = token.content.partition("-->")[2]
            lines[first:after] = [rest.strip(), *[""] * (after - first - 1)]
    return "" if start is None else "\n".join(lines[start:end]).strip()


def run(program: str, *args: str) -> str:
    """Return what a program prints. Stop if the program fails."""
    result = subprocess.run(
        [program, *args], check=False, stdout=subprocess.PIPE, encoding="utf-8"
    )
    if result.returncode:
        sys.exit(f"::error::{program} failed with exit code {result.returncode}.")
    return result.stdout


def classify(title: str) -> dict[str, Any] | None:
    """Return the commit that git-cliff makes of a title, or None if cliff.toml leaves it out."""
    releases = json.loads(
        run(
            "git-cliff",
            f"--config={CONFIG}",
            "--offline",
            "--context",
            f"--with-commit={title}",
            "HEAD..HEAD",
        )
    )
    return next((commit for release in releases for commit in release["commits"]), None)


def find_problems(title: str, body: str) -> list[str]:
    """Return what the release would miss if a commit of this title landed."""
    problems = []
    commit = classify(title)
    if commit is None and (commit := classify(title.lower())):
        problems.append(
            "The type in the title has a capital letter, so git-cliff would leave this change out of the release. Write the type in lower case."
        )
    # git-cliff keeps every type with `!`, so it leaves this out only when it finds no type
    if commit is None and not classify(title.replace(": ", "!: ", 1)):
        problems.append(
            "The title does not start with a type, so git-cliff would leave this change out of the release. Start with the type, such as `fix(yaml): `."
        )
    if commit and not read_why(body):
        problems.append(
            "The release prints the `## Why` section of a change with this title, and the section is missing or empty."
            " It tells people who have not seen the code who meets the problem, what happens to them, and what the change does about it."
        )
    return problems


def pull_of(commit: str) -> dict[str, Any] | None:
    """Return the pull request that brought a commit to main."""
    repository = os.environ["GITHUB_REPOSITORY"]
    main_branch = f"{repository.partition('/')[0]}:main"
    pulls = json.loads(run("gh", "api", f"repos/{repository}/commits/{commit}/pulls"))
    return next(
        (
            pull
            for pull in pulls
            if pull["merged_at"] and pull["base"]["label"] == main_branch
        ),
        None,
    )


def section_order(commit: dict[str, Any]) -> str:
    """Return the group of a commit, which starts with the number of its section."""
    return commit["group"]


def add_notes(releases: list[dict[str, Any]]) -> None:
    """Give the reason of each pull request to the first of its commits that the release prints."""
    reasons: dict[int, str] = {}
    commits: dict[int, list[dict[str, Any]]] = {}
    for commit in (commit for release in releases for commit in release["commits"]):
        if pull := pull_of(commit["id"]):
            reasons[pull["number"]] = read_why(pull["body"] or "")
            commits.setdefault(pull["number"], []).append(commit)
    for number, why in reasons.items():
        if why:
            min(commits[number], key=section_order)["extra"] = {"why": why}


def main() -> int:
    """Return 1 if the check finds a problem, and 0 otherwise."""
    if sys.argv[1] == "notes":
        releases = json.load(sys.stdin.buffer)
        add_notes(releases)
        json.dump(releases, sys.stdout)
        return 0
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
    pull = event["pull_request"]
    problems = find_problems(pull["title"], pull["body"] or "")
    for problem in problems:
        print(f"::error::{problem}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
