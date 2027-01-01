"""Check that the release can say why the pull request in $GITHUB_EVENT_PATH changes something."""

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


def read_section(body: str, name: str) -> str:
    """Return the text of the section with this name without its hints, or nothing."""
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
            if following and following.content == name:
                start = after
        elif token.type == "html_block" and token.content.lstrip().startswith("<!--"):
            rest = token.content.lstrip()
            while rest.startswith("<!--"):
                rest = rest.partition("-->")[2].strip()
            lines[first:after] = [rest, *[""] * (after - first - 1)]
    return "" if start is None else "\n".join(lines[start:end]).strip()


def run(program: str, *args: str, stdin: str | None = None) -> str:
    """Return what a program prints. Stop if the program fails."""
    result = subprocess.run(
        [program, *args],
        check=False,
        input=stdin,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    if result.returncode:
        sys.exit(f"::error::{program} failed with exit code {result.returncode}.")
    return result.stdout


def cliff(message: str, *args: str) -> str:
    """Return what git-cliff prints for a release with only this commit message."""
    return run(
        "git-cliff",
        f"--config={CONFIG}",
        "--offline",
        f"--with-commit={message}",
        *args,
        "HEAD..HEAD",
    )


def classify(message: str) -> dict[str, Any] | None:
    """Return the commit that git-cliff makes of a message, or None if cliff.toml leaves it out."""
    releases = json.loads(cliff(message, "--context"))
    return next((commit for release in releases for commit in release["commits"]), None)


def find_problems(title: str, body: str) -> list[str]:
    """Return what the release would get wrong if a squash commit of this title and body landed."""
    problems = []
    commit = kept = classify(title)
    if commit is None and (commit := classify(title.lower())):
        problems.append(
            "The type in the title has a capital letter, so git-cliff would leave this change out of the release. Write the type in lower case."
        )
    # cliff.toml keeps every type with `!`, so it leaves this out only when it finds no type
    if commit is None and not classify(title.replace(": ", "!: ", 1)):
        problems.append(
            "The title does not start with a type, so git-cliff would leave this change out of the release. Start with the type, such as `fix(yaml): `."
        )
    why = read_section(body, "Why")
    if commit and not why:
        problems.append(
            "The release prints the `## Why` section of a change with this title, and the section is missing or empty."
            " It tells people who have not seen the code who meets the problem, what happens to them, and what the change does about it."
        )
    # GitHub makes the body of the pull request the body of the squash commit
    message = f"{title}\n\n{body}".replace("\r\n", "\n")
    landed = classify(message)
    if landed and any(footer["breaking"] for footer in landed["footers"]):
        problems.append(
            "A line in the description starts with `BREAKING CHANGE:`. The description becomes the commit message, so that line would mark the change as breaking, and the release would print everything after it."
            " If this change breaks something, put `!` before the colon of the title, and say in `## Why` what stops working. In both cases, reword the line."
        )
    # The hints leave different blank lines behind in the two texts
    elif (
        landed and why and cliff(message).split() != cliff(f"{title}\n\n{why}").split()
    ):
        problems.append(
            "The release would not print the whole `## Why` section. git-cliff ends it at the first line that starts with `## `, also in a code block, and leaves out each hidden comment that starts a line. Reword that line, or indent it."
        )
    if kept and landed is None:
        problems.append(
            "git-cliff cannot read this description as a commit message, so it would leave this change out of the release. A last line that is a label without a value, such as `Closes:`, does this. Complete that line or remove it."
        )
    return problems


def main() -> int:
    """Print each problem as an error of the workflow, and return 1 if there is one."""
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
    pull = event["pull_request"]
    problems = find_problems(pull["title"], pull["body"] or "")
    for problem in problems:
        print(f"::error::{problem}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
