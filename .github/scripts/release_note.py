"""Take the release note of a change from the body of its pull request.

Usage:
    release_note.py check <commits>
        Compare the blocks of the pull request in $GITHUB_EVENT_PATH with its title and commits.
    release_note.py notes < context.json > context-with-notes.json
        Add the blocks of each pull request to the context that git-cliff prints.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from markdown_it import MarkdownIt

if TYPE_CHECKING:
    from markdown_it.token import Token

CONFIG = Path(__file__).parents[2] / "cliff.toml"
NOTE = "release-note"
STEPS = "upgrade-steps"
PURPOSE = {
    NOTE: "It tells people who use the server who meets the problem, what they see, and what happens now.",
    STEPS: "It tells people what stops working, for whom, and the exact setting, call, or command to use instead.",
}


def is_closed(fence: Token) -> bool:
    """Tell whether a fence has a closing line, and not just the end of the text."""
    first, end = fence.map or (0, 0)
    return end - first == fence.content.count("\n") + 2


def read_blocks(body: str | None) -> dict[str, str]:
    """Return the text of each block that is not empty, by the name of the block.

    Raises:
        ValueError: If it is not certain which text the author put in a block.
    """
    blocks: dict[str, str] = {}
    for token in MarkdownIt().parse(f"{body or ''}\n"):
        if token.type != "fence" or token.level:
            continue
        name = token.info.strip()
        four_backticks = token.markup.startswith("````")
        if name not in PURPOSE:
            if four_backticks:
                raise ValueError(
                    "A code block other than `release-note` and `upgrade-steps` starts with four backticks,"
                    " so it is not certain where those two end. Use three backticks for it."
                )
            continue
        if not four_backticks:
            raise ValueError(
                f"Start and end the `{name}` block with four backticks, so that a code block inside it does not end it."
            )
        if name in blocks:
            raise ValueError(f"There are two `{name}` blocks. Keep one.")
        inside = MarkdownIt().parse(token.content)
        if not all(is_closed(t) for t in (token, *inside) if t.type == "fence"):
            raise ValueError(
                f"The `{name}` block, or a code block inside it, has no closing line."
                " End each one with as many backticks as it starts with."
            )
        if any(t.type == "html_block" for t in inside):
            raise ValueError(
                f"The `{name}` block has HTML in it, which can hide the rest of the release. Write it in Markdown."
            )
        blocks[name] = token.content.lstrip("\n").rstrip()
    return {name: text for name, text in blocks.items() if text}


def run(program: str, *args: str) -> str:
    """Return what a program prints. Stop if the program fails."""
    result = subprocess.run(
        [program, *args], check=False, stdout=subprocess.PIPE, encoding="utf-8"
    )
    if result.returncode:
        sys.exit(f"::error::{program} failed with exit code {result.returncode}.")
    return result.stdout


def classify(*messages: str) -> list[dict[str, Any]]:
    """Return what git-cliff knows about the commit messages that cliff.toml keeps."""
    releases = json.loads(
        run(
            "git-cliff",
            f"--config={CONFIG}",
            "--offline",
            "--context",
            *(f"--with-commit={message}" for message in messages),
            "HEAD..HEAD",
        )
    )
    return [commit for release in releases for commit in release["commits"]]


def find_problems(title: str, body: str | None, commits: str) -> list[str]:
    """Compare the blocks with what the release does with a commit of this title.

    A breaking change in the range `commits` starts a major release too, whether its
    message lands by itself or in the squash commit.
    """
    try:
        blocks = read_blocks(body)
    except ValueError as error:
        return [str(error)]
    problems = []
    kept = classify(title)
    if not kept and (kept := classify(title.lower())):
        problems.append(
            "The type in the title has a capital letter, so git-cliff would leave this change out of the release. Write the type in lower case."
        )
    commit = next(iter(kept), None)
    # git-cliff keeps every type with `!`, so it leaves this out only when it finds no type
    if commit is None and not classify(title.replace(":", "!:", 1)):
        return [
            "The title does not start with a type, so git-cliff would leave this change out of the release. Start with the type, such as `fix(yaml): `."
        ]
    messages = run("git", "log", "-z", "--format=%B", commits).split("\0")
    landed = [*messages, *(f"{title}\n\n* {message}" for message in messages)]
    if not (commit and commit["breaking"]) and any(
        change["breaking"] for change in classify(*landed)
    ):
        return [
            *problems,
            (
                "A commit of this pull request has a breaking change, and the title has no `!`."
                " Write `!` before the colon in the title and fill in the `upgrade-steps` block, or correct the commit."
            ),
        ]
    if commit is None:
        return [
            f"The `{name}` block has text, but a change with this title is not in the release, so nobody would read it."
            " If people who use the server notice the change, use `feat`, `fix`, `perf`, `revert`, or `!` in the title. If not, empty the block."
            for name in blocks
        ]
    needed = [NOTE, STEPS] if commit["breaking"] else [NOTE]
    problems += [
        f"The release prints the `{name}` block of a change with this title, and the block is missing or empty."
        f" {PURPOSE[name]} .github/pull_request_template.md has the empty block."
        for name in needed
        if name not in blocks
    ]
    if STEPS in blocks and not commit["breaking"]:
        problems.append(
            f"The `{STEPS}` block has text, but the title has no `!`, so the release would not count as a breaking change."
            " If something stops working, write `!` before the colon in the title. If not, empty the block."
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
    """Give the blocks of each pull request to the first of its commits that the release prints."""
    bodies: dict[int, str | None] = {}
    commits: dict[int, list[dict[str, Any]]] = {}
    for commit in (commit for release in releases for commit in release["commits"]):
        if pull := pull_of(commit["id"]):
            bodies[pull["number"]] = pull["body"]
            commits.setdefault(pull["number"], []).append(commit)
    for number, body in bodies.items():
        first = min(commits[number], key=section_order)
        try:
            first["extra"] = read_blocks(body)
        except ValueError as error:
            sys.exit(f"::error::Pull request #{number}: {error}")


def main() -> int:
    """Return 1 if the check finds a problem, and 0 otherwise."""
    if sys.argv[1] == "notes":
        releases = json.load(sys.stdin.buffer)
        add_notes(releases)
        json.dump(releases, sys.stdout)
        return 0
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
    pull = event["pull_request"]
    problems = find_problems(pull["title"], pull["body"], sys.argv[2])
    for problem in problems:
        print(f"::error::{problem}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
