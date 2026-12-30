#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Add the "## Why" section of each pull request to the generated release notes.

Usage: uv run --script .github/scripts/release_notes.py release-notes.md

The file holds the generated list of changes, which links each pull request. One without
a "## Why" section keeps only its line there.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

LINKED = re.compile(r"\(\[#(\d+)\]\(")
WHY = re.compile(r"^## Why[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
# GitHub refuses a release text of about 125,000 characters, and then there is no release
MAX_CHARS = 100_000


def with_reasons(notes: str, pulls: list[dict[str, str | None]]) -> str:
    """Add the reasons under the list, or return the list if there are none."""
    reasons = []
    for pull in pulls:
        why = WHY.search((pull["body"] or "").replace("\r\n", "\n"))
        if why and why[1].strip():
            title = f"### {pull['title']} ([#{pull['number']}]({pull['html_url']}))"
            reasons.append(f"{title}\n\n{why[1].strip()}")
    if not reasons:
        return notes
    text = "\n\n".join([notes.rstrip(), "## Why", *reasons]) + "\n"
    return text if len(text) <= MAX_CHARS else notes


def read_pull(number: str) -> dict[str, str | None]:
    """Read a pull request from GitHub."""
    path = f"repos/{os.environ['GITHUB_REPOSITORY']}/pulls/{number}"
    gh = shutil.which("gh") or sys.exit("gh is not installed")
    done = subprocess.run([gh, "api", path], capture_output=True, check=True)
    return json.loads(done.stdout)


if __name__ == "__main__":
    file = Path(sys.argv[1])
    changes = file.read_text("utf-8")
    numbers = dict.fromkeys(LINKED.findall(changes))
    file.write_text(with_reasons(changes, [read_pull(n) for n in numbers]), "utf-8")
