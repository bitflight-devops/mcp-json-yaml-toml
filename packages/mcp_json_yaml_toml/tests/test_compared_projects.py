from __future__ import annotations

import json
import os
import string
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).parents[3]
SCRIPT = ROOT / ".github/scripts/compared_projects.py"
TEMPLATE = (ROOT / ".github/pull_request_template.md").read_text(encoding="utf-8")
SHA = "0123456789abcdef" * 2 + string.octdigits
NAMES_NONE = "names none"
NO_PAGE = "does not exist"


class GitHub(BaseHTTPRequestHandler):
    """Answers for a file in the folder that the path names after the commit."""

    def do_HEAD(self) -> None:
        folder = self.path.split("/")[-2]
        elsewhere = {
            "private": "/users/sign_in",
            "hidden": "/login/page",
            "moved": f"/they/theirs/blob/{'f' * 40}/src/a.rs",
        }.get(folder)
        status = {"gone": 404, "broken": 500, "users": 403}.get(folder, 200)
        self.send_response(302 if elsewhere else status)
        if elsewhere:
            self.send_header("Location", elsewhere)
        self.end_headers()

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Keep the output of the tests free of requests."""


@pytest.fixture(scope="module")
def github() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), GitHub)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def check(tmp_path: Path, github: str, title: str, body: str | None) -> str:
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps({
            "pull_request": {"title": title, "body": body},
            "repository": {"full_name": "we/ours"},
        }),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, SCRIPT],
        env={**os.environ, "GITHUB_EVENT_PATH": str(event), "no_proxy": "127.0.0.1"},
        check=False,
        capture_output=True,
        encoding="utf-8",
    )
    assert result.returncode == bool(result.stdout), result.stderr
    return result.stdout


def compared(text: str) -> str:
    return f"## Why\n\nA reason.\n\n## Compared with\n\n{text}\n\n## Scope\n\nAll."


FEATURES = pytest.mark.parametrize(
    "title", ["feat(a): b", "feat(a)!: b", "feat: b", "feat!: b"]
)


@FEATURES
@pytest.mark.parametrize(
    "link",
    [
        f"[a](HOST/they/theirs/blob/{SHA}/src/a.rs#L1-L9)",
        f"[a](HOST/they/theirs/blob/{SHA}{'f' * 24}/src/a.rs)",
        f"- <HOST/they/theirs/-/blob/{SHA}/a.go>",
        f"[a](HOST/they/theirs/tree/{SHA}#readme)",
        f"[a](HOST/they/theirs/blob/{SHA}/we/ours/a.rs)",
        f"[a][1]\n\n## Scope\n\nAll.\n\n[1]: HOST/they/theirs/blob/{SHA}/src/a.rs",
        f"[a](HOST/they/theirs/blob/{SHA}/broken/a.go)",
        f"[a](http://127.0.0.1:1/they/theirs/blob/{SHA}/src/a.go)",
        f"[a](HOST/they/theirs/blob/main/gone/a.go) and [b](HOST/b/b/blob/{SHA}/src/b.go)",
    ],
    ids=[
        "github",
        "sha256",
        "gitlab",
        "folder",
        "our-name-in-theirs",
        "address-below",
        "server-fault",
        "no-server",
        "branch-and-commit",
    ],
)
def test_check_when_a_feature_names_a_project_then_it_passes(
    tmp_path: Path, github: str, title: str, link: str
) -> None:
    body = compared(f"We took this. {link}").replace("HOST", github)

    assert not check(tmp_path, github, title, body)


@FEATURES
@pytest.mark.parametrize(
    "body",
    [
        None,
        TEMPLATE,
        compared("None found."),
        compared("[a](HOST/they/theirs/blob/main/src/a.rs)"),
        compared(f"[a](HOST/they/theirs/blob/main/src/a.rs?at=/{SHA})"),
        compared(f"[a](blob/{SHA}/src/a.rs)"),
        compared(f"[a](HOST/We/ours/blob/{SHA}/src/a.py)"),
        compared(f"<!-- [a](HOST/they/theirs/blob/{SHA}/src/a.rs) -->"),
        compared("None.") + f"\n\n[a](HOST/they/theirs/blob/{SHA}/src/a.rs)",
    ],
    ids=[
        "none",
        "template",
        "text",
        "branch",
        "commit-in-query",
        "no-host",
        "ours",
        "hint",
        "other-section",
    ],
)
def test_check_when_a_feature_names_no_project_then_it_fails(
    tmp_path: Path, github: str, title: str, body: str | None
) -> None:
    errors = check(tmp_path, github, title, body and body.replace("HOST", github))

    assert errors.startswith("::error::")
    assert NAMES_NONE in errors


@pytest.mark.parametrize(
    "gone",
    [
        f"HOST/they/theirs/blob/{SHA}/gone/a.rs",
        f"HOST/they/theirs/blob/{SHA}/private/a.rs",
        f"HOST/they/theirs/blob/{SHA}/hidden/a.rs",
        f"HOST/they/theirs/blob/{SHA}/moved/a.rs",
        f"https://a..com/they/theirs/blob/{SHA}/a.rs",
        f"https://a.com:b/they/theirs/blob/{SHA}/a.rs",
    ],
    ids=[
        "not-found",
        "refused-sign-in",
        "sign-in",
        "other-commit",
        "broken-host",
        "broken-port",
    ],
)
def test_check_when_a_link_leads_nowhere_then_it_names_that_link(
    tmp_path: Path, github: str, gone: str
) -> None:
    gone = gone.replace("HOST", github)
    there = f"{github}/they/theirs/blob/{SHA}/src/a.rs"

    errors = check(
        tmp_path, github, "feat(a): b", compared(f"[a](<{gone}>) [b]({there})")
    )

    assert NO_PAGE in errors
    assert gone in errors
    assert there not in errors


@pytest.mark.parametrize("title", ["fix(a): b", "refactor(a)!: remove b", "docs(a): b"])
def test_check_when_the_change_is_no_feature_then_it_asks_for_nothing(
    tmp_path: Path, github: str, title: str
) -> None:
    assert not check(tmp_path, github, title, None)
