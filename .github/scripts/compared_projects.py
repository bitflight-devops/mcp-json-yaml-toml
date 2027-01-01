"""Check that a feature in $GITHUB_EVENT_PATH names the projects it was compared with."""

from __future__ import annotations

import json
import os
import re
import sys
from http.client import HTTPException, InvalidURL
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from markdown_it import MarkdownIt
from release_note import read_section

# A link to a page with a full commit ID in its path, so that it still leads to the same text later
LINK = re.compile(r"https?://[^?#]+/([0-9a-f]{40}|[0-9a-f]{64})(?=[/?#]|$)")
HOW = "docs/agents/compare-projects.md says how to find such projects."


def read_links(body: str) -> list[str]:
    """Return the address of each Markdown link in the section "## Compared with"."""
    # A link such as [a][1] has its address in another part of the description
    addresses: dict[str, Any] = {}
    MarkdownIt().parse(body, addresses)
    return [
        str(token.attrs["href"])
        for block in MarkdownIt().parse(read_section(body, "Compared with"), addresses)
        for token in block.children or ()
        if token.type == "link_open"
    ]


def is_missing(link: str, commit: str) -> bool:
    """Say whether the address is broken, or its server has no such page. Any other fault proves nothing."""
    try:
        # LINK lets only http and https through, which is what the rule asks for
        with urlopen(Request(link, method="HEAD"), timeout=20) as answer:  # ruff: ignore[suspicious-url-open-usage]
            # GitLab sends a reader to its sign-in page instead of saying that there is no such project
            return commit not in answer.url
    except HTTPError as e:
        return e.code in {404, 410} or commit not in e.url
    except (InvalidURL, ValueError):
        return True
    except (HTTPException, OSError):
        return False


def find_problems(title: str, body: str, repository: str) -> list[str]:
    """Return what is wrong with the projects that the description names."""
    if not title.startswith(("feat(", "feat!", "feat:")):
        return []
    ours = re.compile(f"https?://[^/]+/{re.escape(repository)}/", re.IGNORECASE)
    links = [
        (link, found[1])
        for link in read_links(body)
        if (found := LINK.match(link)) and not ours.match(link)
    ]
    if not links:
        return [
            (
                "A feature names the projects it was compared with, and this description names none."
                " Add a section `## Compared with`. For each project, give a Markdown link to the file that solves the hard part, at a full commit ID, and say what the project does there and what you took or rejected."
                f" {HOW} If the change adds nothing, such as a removal, use another type in the title, such as `refactor(server)!: `."
            )
        ]
    return [
        f"`## Compared with` links to a page that does not exist: {link} {HOW}"
        for link, commit in links
        if is_missing(link, commit)
    ]


def main() -> int:
    """Print each problem as an error of the workflow, and return 1 if there is one."""
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
    pull = event["pull_request"]
    problems = find_problems(
        pull["title"], pull["body"] or "", event["repository"]["full_name"]
    )
    for problem in problems:
        print(f"::error::{problem}")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main())
