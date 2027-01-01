"""Print the tag of the next release, or the newest tag when no commit calls for a release.

A breaking change starts a minor release, because the maintainer wants no major release for
now. git-cliff has no setting for that once the version is 1.0.0 or later.
"""

from __future__ import annotations

from release_note import CONFIG, run


def bump(*kind: str) -> str:
    """Return the tag that git-cliff gives the next release, of a certain kind if one is named."""
    return run("git-cliff", f"--config={CONFIG}", *kind, "--bumped-version").strip()


def next_version() -> str:
    """Return the tag that the commits call for, with the next minor version for a major one."""
    tag, minor = bump(), bump("--bump=minor")
    return tag if tag.split(".")[0] == minor.split(".")[0] else minor


if __name__ == "__main__":
    print(next_version())
