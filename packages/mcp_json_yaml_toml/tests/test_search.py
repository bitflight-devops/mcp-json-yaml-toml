"""The search for schemas, as the program runs it with its helper for downloads."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest

from mcp_json_yaml_toml.backends.core import CORE_PATH
from mcp_json_yaml_toml.tests.test_fetch import PROGRAM, Server, give


def search(*paths: Path) -> list[Any]:
    """Run the program, and return the answer for each file, or why it cannot be read."""
    command = [str(CORE_PATH), "search", *map(str, paths), "--", *PROGRAM]
    done = subprocess.run(command, capture_output=True, check=True, timeout=60)
    found = json.loads(done.stdout)
    assert [each["path"] for each in found] == [str(path) for path in paths]
    return [each["unread"] or each["answer"]["outcome"] for each in found]


@pytest.mark.e2e
def test_search_then_downloads_what_the_files_need_and_saves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    named, commented, gone, broken = (
        tmp_path / name for name in ("a.json", "a.yaml", "gone.json", "broken.json")
    )
    with Server(None) as server:
        named.write_text(json.dumps({"$schema": f"{server.url}/a.json"}))
        commented.write_text(f"# yaml-language-server: $schema={server.url}/a.json\n")
        gone.write_text(json.dumps({"$schema": f"{server.url}/gone.json"}))
        broken.write_text(f'{{"$schema": "{server.url}/broken.json", "a": }}')
        server.acts = {
            "/a.json": give(b'{"title": "A"}'),
            "/gone.json": give(status=404),
        }
        threading.Thread(target=server.serve_forever, args=[0.01]).start()
        try:
            first = search(broken, named, commented, gone)
            again = search(named, commented)
        finally:
            server.shutdown()

        assert first[0].startswith("Line 1 cannot be read")
        schemas = [answer["One"]["schema"] for answer in first[1:3]]
        assert [schema["address"] for schema in schemas] == [f"{server.url}/a.json"] * 2
        assert json.loads(Path(schemas[0]["file"]).read_bytes()) == {"title": "A"}
        assert first[3]["Unusable"]["why"] == "the server answered HTTP 404"
        assert again == first[1:3]
        assert sorted(server.paths()) == ["/a.json", "/gone.json"]
