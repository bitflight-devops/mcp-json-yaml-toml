"""Print the notes of the release that gets the tag in the first argument.

A squash commit can lack the description of its pull request, although the repository is set
to copy it. Then the description comes from GitHub, so that the notes still say why.
"""

from __future__ import annotations

import json
import sys

from release_note import CONFIG, run


def read_description(sha: str) -> str:
    """Return the description of the pull request that became this commit, or nothing."""
    pulls = json.loads(
        run("gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/pulls")
    )
    merged = (pull["body"] for pull in pulls if pull["merge_commit_sha"] == sha)
    return (next(merged, None) or "").replace("\r\n", "\n")


def write_notes(tag: str) -> str:
    """Return the notes that git-cliff writes for all commits since the last tag."""
    cliff = ("git-cliff", f"--config={CONFIG}")
    releases = json.loads(run(*cliff, "--unreleased", f"--tag={tag}", "--context"))
    for release in releases:
        for commit in release["commits"]:
            title, _, text = commit["raw_message"].partition("\n")
            if not text.strip():
                commit["raw_message"] = f"{title}\n\n{read_description(commit['id'])}"
    return run(*cliff, "--from-context=-", stdin=json.dumps(releases))


if __name__ == "__main__":
    print(write_notes(sys.argv[1]), end="")
