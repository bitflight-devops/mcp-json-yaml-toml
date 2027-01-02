"""The search for schemas, as the program runs it with its helper for downloads."""

from __future__ import annotations

import json
import os
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from mcp_json_yaml_toml.backends.core import CORE_PATH
from mcp_json_yaml_toml.tests.test_fetch import PROGRAM, Server, give


def ask(*paths: Path, options: tuple[str, ...] = ()) -> list[Any]:
    """Run the program, and return what it says about each file."""
    command = [str(CORE_PATH), "search", *map(str, paths), *options, "--", *PROGRAM]
    done = subprocess.run(command, capture_output=True, check=True, timeout=60)
    found = json.loads(done.stdout)
    assert [each["path"] for each in found] == [str(path) for path in paths]
    return found


def search(*paths: Path) -> list[Any]:
    """Return the answer for each file, or why it cannot be read."""
    return [each["unread"] or each["answer"]["outcome"] for each in ask(*paths)]


def assign(folder: Path, url: str) -> None:
    """Give the files named x.json in a folder a schema."""
    (folder / ".schemas").mkdir(parents=True)
    entry = {"name": "S", "description": "", "url": url, "fileMatch": ["**/x.json"]}
    (folder / ".schemas" / "catalog.json").write_text(json.dumps({"schemas": [entry]}))


def share(folder: Path) -> Path:
    """Let all users add files to a folder with a catalog, and return a data file in it."""
    assign(folder, "s.json")
    (folder / ".schemas" / "s.json").write_text("{}")
    (folder / "x.json").write_text("{}")
    folder.chmod(0o1777)
    return folder / "x.json"


@pytest.mark.e2e
def test_search_when_all_users_share_a_folder_then_own_schemas_count(
    tmp_path: Path,
) -> None:
    data = share(tmp_path / "shared")

    assert search(data)[0]["One"]["schema"]["name"] == "S"


@pytest.mark.e2e
@pytest.mark.skipif(
    getattr(os, "geteuid", lambda: 1)() != 0,
    reason="only an administrator can give a folder to another user",
)
def test_search_when_another_user_added_the_schemas_then_they_do_not_count(
    tmp_path: Path,
) -> None:
    data = share(tmp_path / "shared")
    os.chown(tmp_path / "shared" / ".schemas", 7, -1)

    answer = ask(data)[0]["answer"]

    assert "Nothing" in answer["outcome"]
    assert [note["text"] for note in answer["notes"]] == [
        f"it belongs to user 7, and everyone can add files to {tmp_path / 'shared'}"
    ]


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


@pytest.mark.e2e
def test_search_when_side_files_lead_to_schemas_then_they_are_found_on_each_system(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    project, shared = tmp_path / "work" / "project", tmp_path / "work" / "project" / "b"
    assign(tmp_path / "work", "https://schemas.test/work.json")
    (tmp_path / "work" / "work.json").write_text("{}")
    side = {"sources": {"https://schemas.test/": "../"}}
    (tmp_path / "work" / ".schemas" / "config.json").write_text(json.dumps(side))
    (project / ".git").mkdir(parents=True)
    (project / "x.json").write_text("{}")
    assign(shared, "https://schemas.test/shared.json")
    schema = {"$id": "https://schemas.test/shared.json"}
    (shared / ".schemas" / "s.json").write_text(json.dumps(schema))
    (project / "a" / ".schemas").mkdir(parents=True)
    side = {"extends": ["../../b"]}
    (project / "a" / ".schemas" / "config.json").write_text(json.dumps(side))
    (project / "a" / "x.json").write_text("{}")

    found = search(project / "a" / "x.json", project / "x.json")
    [left_out] = ask(project / "x.json", options=("--everyone",))

    files = [Path(answer["One"]["schema"]["file"]) for answer in found]
    assert files == [shared / ".schemas" / "s.json", tmp_path / "work" / "work.json"]
    assert "Nothing" in left_out["answer"]["outcome"]
    assert [note["topic"] for note in left_out["answer"]["notes"]] == ["LeftOut"]


def start_hanging(
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    *others: Path,
    before: tuple[str, ...] = (),
) -> tuple[subprocess.Popen[bytes], int]:
    """Start a search whose SSH waits a minute for a file with the name "go", and fails.

    Returns:
        The program, and a pipe that stays open for as long as something of SSH runs
    """
    for name in ("home", "temp"):
        (folder / name).mkdir()
    ssh, pipe = folder / "ssh", folder / "pipe"
    os.mkfifo(pipe)
    ssh.write_text(
        f"#!/bin/sh\necho >> {folder / 'starts'}\n[ -p {pipe} ] && exec 3>{pipe} && rm {pipe}\n"
        f"for i in `seq 600`; do [ -e {folder / 'go'} ] && break; sleep 0.1; done\n"
        "echo no route >&2; false\n"
    )
    ssh.chmod(0o755)
    for name, value in {"HOME": "home", "TMPDIR": "temp", "GIT_SSH": "ssh"}.items():
        monkeypatch.setenv(name, str(folder / value))
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ssh")
    data = folder / "x.json"
    data.write_text('{"$schema": "git+ssh://git@example.com/r.git#v1:a.json"}')
    opened = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
    files = [str(path) for path in (data, *others)]
    command = [*before, str(CORE_PATH), "search", *files, "--", *PROGRAM]
    program = subprocess.Popen(command, stdout=subprocess.PIPE)
    for _ in range(100):
        if not pipe.exists():
            return program, opened
        time.sleep(0.1)
    raise AssertionError("SSH did not start")


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="Windows has no such terminal")
def test_search_when_it_has_a_terminal_then_ssh_finds_none_to_ask_for_a_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ssh = tmp_path / "ssh"
    ssh.write_text(
        "#!/bin/sh\nif (exec < /dev/tty) 2> /dev/null; then echo it can ask >&2\n"
        "else echo no terminal >&2; fi; false\n"
    )
    ssh.chmod(0o755)
    for name, value in {"HOME": tmp_path, "GIT_SSH": ssh}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ssh")
    data = tmp_path / "x.json"
    data.write_text('{"$schema": "git+ssh://git@example.com/r.git#v1:a.json"}')
    gives_terminal = "import pty, sys; pty.spawn(sys.argv[1:])"
    command = [str(CORE_PATH), "search", str(data), "--", *PROGRAM]

    done = subprocess.run(
        [sys.executable, "-c", gives_terminal, *command],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=60,
    )

    assert b'"no terminal; fatal: ' in done.stdout


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="Windows has no signals")
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_search_when_a_signal_ends_it_then_nothing_of_git_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    program, ssh = start_hanging(tmp_path, monkeypatch)

    program.send_signal(signal.Signals[name])

    assert program.wait(10) == -signal.Signals[name]
    assert select.select([ssh], [], [], 5)[0]
    assert os.read(ssh, 1) == b""
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="Windows has no signals")
def test_search_when_it_ignores_a_signal_then_it_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ignores = ("sh", "-c", 'trap "" HUP; exec "$@"', "sh")
    program, _ = start_hanging(tmp_path, monkeypatch, before=ignores)
    # Nobody asks again for what took longer than two seconds to fail
    time.sleep(2.1)

    program.send_signal(signal.SIGHUP)
    time.sleep(0.5)
    (tmp_path / "go").touch()

    [found] = json.loads(program.communicate(timeout=10)[0])
    assert "no route" in found["answer"]["outcome"]["Unusable"]["why"]
    assert (tmp_path / "starts").read_text() == "\n"


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="Windows has no signals")
def test_search_when_a_signal_comes_after_git_then_it_ends_without_the_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    other = tmp_path / "other.json"
    with socket.create_server(("127.0.0.1", 0)) as never_answers:
        port = never_answers.getsockname()[1]
        other.write_text(json.dumps({"$schema": f"http://127.0.0.1:{port}/a.json"}))
        program, ssh = start_hanging(tmp_path, monkeypatch, other)
        (tmp_path / "go").touch()
        assert select.select([ssh], [], [], 5)[0]
        time.sleep(0.5)

        program.send_signal(signal.SIGINT)

        assert program.wait(5) == -signal.SIGINT


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="the system has no such files")
def test_search_when_a_pipe_is_beside_the_catalog_then_nothing_waits_for_it(
    tmp_path: Path,
) -> None:
    assign(tmp_path, "urn:acme:pipe")
    (tmp_path / "x.json").write_text("{}")
    os.mkfifo(tmp_path / ".schemas" / "pipe.json")

    [found] = search(tmp_path / "x.json")

    assert found["Unusable"]["why"].endswith("could be this schema: it is no file")
