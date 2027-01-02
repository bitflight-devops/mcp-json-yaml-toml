"""Tests for the check that the Claude Code hook runs after each edit."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

from mcp_json_yaml_toml import runtime
from mcp_json_yaml_toml.backends.core import CORE_PATH, check
from mcp_json_yaml_toml.schemas.models import SchemaInfo
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient, server_command
from mcp_json_yaml_toml.tools.hook import check_changed_files

pytestmark = pytest.mark.usefixtures("empty_schema_store")

PLUGIN = Path(__file__).parents[3] / "plugins/json-yaml-toml"
SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"enum": ["fast", "slow"]},
        "ports": {"items": {"type": "integer"}},
        "target": {"anyOf": [{"required": ["host"]}, {"required": ["path"]}]},
    },
}


@pytest.fixture
def schema_url(tmp_path: Path) -> str:
    schema = tmp_path / "app.schema.json"
    schema.write_text(json.dumps(SCHEMA), "utf-8")
    return schema.as_uri()


@pytest.fixture
def config(tmp_path: Path, schema_url: str) -> Path:
    config = tmp_path / "app.json"
    save(config, schema_url, mode="turbo")
    return config


def save(path: Path, schema_url: str, **values: Any) -> None:
    path.write_text(json.dumps({"$schema": schema_url, **values}), encoding="utf-8")


def write_project_catalog(folder: Path, schema_url: str) -> None:
    entry = {"name": "app", "url": schema_url, "fileMatch": ["app.json"]}
    (folder / ".schemas").mkdir()
    (folder / ".schemas" / "catalog.json").write_text(
        json.dumps({"schemas": [entry]}), "utf-8"
    )


def date(seconds_ago: int = 0) -> str:
    return f"@{int(time.time()) - seconds_ago} +0000"


def git(folder: Path, *args: str, date: str = "2026-01-01T00:00:00Z") -> str:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    return subprocess.run(
        ["git", *settings, *args],
        cwd=folder,
        env={**os.environ, "GIT_COMMITTER_DATE": date},
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def commit(folder: Path) -> None:
    git(folder, "init", "-q")
    git(folder, "add", "-A", "-f")
    git(folder, "commit", "-qm", "x", "--no-gpg-sign")


def patch(*names: str) -> str:
    return "\n".join(f"*** Update File: {name}\n-a\n+b" for name in names)


def report(result: str) -> str:
    return json.loads(result)["hookSpecificOutput"]["additionalContext"]


def test_check_when_an_edit_tool_broke_the_schema_then_reports_the_allowed_values(
    config: Path, schema_url: str
) -> None:
    result = report(check_changed_files(str(config.parent), file_path=str(config)))

    assert result == (
        f"{config}: breaks its schema ({schema_url}): "
        'Line 1: .mode is "turbo", and the schema takes "fast" or "slow".'
    )


@pytest.mark.parametrize(
    "name", ["my app.json", "app.jsonc", "app.yaml", "app.yml", "app.toml"]
)
def test_check_when_the_file_has_another_name_or_format_then_reports_it(
    tmp_path: Path, schema_url: str, name: str
) -> None:
    separator = " = " if name.endswith("toml") else ": "
    lines = [f'"$schema"{separator}"{schema_url}"', f'"mode"{separator}"turbo"']
    text = "\n".join(lines)
    if ".json" in name:
        text = "{" + ",".join(lines) + "}" + " // why" * name.endswith("jsonc")
    (tmp_path / name).write_text(text, "utf-8")

    result = check_changed_files(str(tmp_path), file_path=name)

    assert "turbo" in report(result)


def test_check_when_the_file_is_fine_then_says_nothing(
    config: Path, schema_url: str
) -> None:
    save(config, schema_url, mode="fast")

    assert check_changed_files(str(config.parent), file_path=str(config)) == "{}"


def test_check_when_a_valid_file_has_an_empty_document_then_says_nothing(
    tmp_path: Path, schema_url: str
) -> None:
    file = tmp_path / "app.yaml"
    file.write_text(f'"$schema": "{schema_url}"\nmode: fast\n---\n', "utf-8")

    assert check_changed_files(str(tmp_path), file_path=str(file)) == "{}"


NEW = None
FINE = "a:\n  b: 1\n"
BROKEN = 'a:\n  b: "1\n'
REPEATED = "a: 1\na: 2\n"
REPEATED_KEY = ".a is there twice in one object: see line 2."
EMPTIED = "The file is empty, and the last commit had content."
# The last table is the one that the first line already filled
TABLE_TWICE = "tool.black = 1\n[tool.ruff]\nline-length = 88\n[tool]\nmypy = 2\n"


@pytest.mark.parametrize(
    ("name", "before", "after", "expected"),
    [
        pytest.param("a.json", '{"a": 1}', '{"a": 1 "b"}', "Line 1", id="json"),
        pytest.param("a.yaml", FINE, BROKEN, "Line 2", id="yaml"),
        pytest.param("a.toml", "a = 1\n", "a = 1\nb = \n", "Line 2", id="toml"),
        pytest.param("a.toml", "a = 1\n", TABLE_TWICE, "Line 4", id="toml-table-twice"),
        pytest.param("a.toml", "a = 1\n", "a = 1\x0c\n", "Line 1", id="toml-form-feed"),
        pytest.param("a.toml", "a = 1\n", "a = 1\rb = 2\n", "Line 1", id="toml-return"),
        pytest.param("a.yaml", NEW, BROKEN, "Line 2", id="new"),
        pytest.param("a.yaml", NEW, REPEATED, REPEATED_KEY, id="new-repeated"),
        pytest.param("a.yaml", NEW, "a: {{ x }}/b\n", "Line 1", id="new-with-braces"),
        pytest.param("a.yaml", BROKEN, f"{BROKEN}c: 1\n", "Line 2", id="still-broken"),
        pytest.param("a.yaml", REPEATED, f"{REPEATED}b: 1\n", "", id="still-repeated"),
        pytest.param("a.toml", "a=1\na=2", "a=1\na=3", "Line 2", id="repeated-toml"),
        pytest.param("a.json", '{"a": 1}', "", EMPTIED, id="json-emptied"),
        pytest.param("a.yaml", FINE, "\n", EMPTIED, id="yaml-emptied"),
        pytest.param("a.toml", "a = 1\n", "", EMPTIED, id="toml-emptied"),
        pytest.param("a.jsonl", "1\n", "", EMPTIED, id="jsonl-emptied"),
        pytest.param("a.yaml", BROKEN, "", EMPTIED, id="broken-emptied"),
        pytest.param("a.yaml", NEW, "", "", id="new-empty-yaml"),
        pytest.param("a.yaml", "\n", "# x\n", "", id="still-empty-yaml"),
        pytest.param("a.json", NEW, "", "The file is empty.", id="new-empty-json"),
        pytest.param("a.json", '{"a": 1}', '{"a": "\xe9"}', "UTF-8", id="latin-1"),
        pytest.param("a.json", NEW, '{"a": "\xe9"}', "UTF-8", id="new-latin-1"),
        pytest.param("a.json", '"\xe9"', '"\xe8"', "UTF-8", id="still-latin-1"),
    ],
)
def test_check_when_a_file_cannot_be_parsed_then_reports_what_the_change_broke(
    tmp_path: Path, name: str, before: str | None, after: str, expected: str
) -> None:
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True, parents=True)
    (tmp_path / "other.txt").touch()
    if before is not None:
        path.write_bytes(before.encode("latin-1"))
    commit(tmp_path)
    path.write_bytes(after.encode("latin-1"))

    result = check_changed_files(str(tmp_path), file_path=str(path))

    if not expected:
        assert result == "{}"
        return
    assert report(result).startswith(f"{path}: ")
    assert expected in report(result)


def test_check_when_the_path_is_no_file_then_says_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "parts.json"
    folder.mkdir()

    for path in (folder, tmp_path / "gone.json"):
        assert check_changed_files(str(tmp_path), file_path=str(path)) == "{}"


def test_check_when_there_is_no_repository_then_a_broken_file_counts_as_new(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.yaml").write_text(BROKEN, "utf-8")

    result = check_changed_files(str(tmp_path), file_path="a.yaml")

    assert "cannot be read" in result
    assert ".gitattributes" not in result


def test_check_when_a_renamed_file_changes_then_judges_it_as_a_new_one(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.yaml").write_text(REPEATED, "utf-8")
    commit(tmp_path)
    git(tmp_path, "mv", "a.yaml", "b.yaml")
    (tmp_path / "b.yaml").write_text(f"{REPEATED}b: 1\n", "utf-8")

    result = check_changed_files(str(tmp_path), file_path="b.yaml")

    assert REPEATED_KEY in report(result)


def test_check_when_another_branch_is_checked_out_then_compares_with_its_version(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.yaml"
    path.write_text(FINE, "utf-8")
    commit(tmp_path)
    git(tmp_path, "branch", "plain")
    path.write_text(REPEATED, "utf-8")
    commit(tmp_path)

    def check(line: str) -> str:
        path.write_text(f"{REPEATED}{line}\n", "utf-8")
        return check_changed_files(str(tmp_path), file_path=str(path))

    assert check("c: 1") == "{}"
    git(tmp_path, "checkout", "-qf", "plain")
    result = report(check("c: 2"))
    assert result.startswith(f"{path}: {REPEATED_KEY}")


def test_check_when_a_broken_file_was_committed_then_still_reports_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.toml"
    path.write_text("a = 1\n", "utf-8")
    commit(tmp_path)

    def check(content: str) -> str:
        path.write_text(content, "utf-8")
        return report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert "Line 1 cannot be read" in check('a = "1\n')
    commit(tmp_path)
    assert "Line 3 cannot be read" in check('b = 2\n\na = "1\n')


def test_check_when_a_log_gets_a_bad_line_then_reports_only_that_one(
    tmp_path: Path,
) -> None:
    log = tmp_path / "log.jsonl"
    log.write_text('{"a": 1}\n{"a": \n', "utf-8")
    commit(tmp_path)

    def check(line: str) -> str:
        with log.open("a", encoding="utf-8") as file:
            file.write(f"{line}\n")
        return check_changed_files(str(tmp_path), file_path=str(log))

    assert check('{"a": 2}') == "{}"
    result = report(check('{"b": '))
    assert result.startswith(f"{log}: Line 4 cannot be read: ")
    assert "Line 2" not in result
    # The same text as the bad line in the commit
    assert "Line 5 cannot be read: " in report(check('{"a": '))


def test_check_when_a_log_line_is_not_utf_8_then_names_that_line(
    tmp_path: Path,
) -> None:
    log = tmp_path / "log.jsonl"
    log.write_bytes(b'{"a": 1}\n\xff\n')

    result = report(check_changed_files(str(tmp_path), file_path=str(log)))

    assert result.startswith(f"{log}: Line 2 cannot be read: ")


def test_check_when_a_log_already_had_a_line_that_is_not_utf_8_then_reports_a_new_one(
    tmp_path: Path,
) -> None:
    """One byte that is not UTF-8 must not hide what the next edit breaks."""
    log = tmp_path / "log.jsonl"
    log.write_bytes(b'{"a": 1}\n\xff\n')
    commit(tmp_path)
    with log.open("ab") as file:
        file.write(b'{"b": \n')

    result = report(check_changed_files(str(tmp_path), file_path=str(log)))

    assert result.startswith(f"{log}: Line 3 cannot be read: ")
    assert "Line 2" not in result


@pytest.mark.parametrize("there_is_a_file", [True, False])
def test_check_when_the_program_does_not_run_then_says_once_why_nothing_was_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, there_is_a_file: bool
) -> None:
    not_a_program = tmp_path / "jyt-core"
    if there_is_a_file:
        not_a_program.touch(mode=0o644)
    monkeypatch.setattr("mcp_json_yaml_toml.backends.core.CORE_PATH", not_a_program)
    path = tmp_path / "a.yaml"
    path.write_text(BROKEN, "utf-8")

    first = report(check_changed_files(str(tmp_path), file_path="a.yaml"))
    path.touch()
    second = check_changed_files(str(tmp_path), file_path="a.yaml")

    assert first.startswith(f"{path}: could not be checked: ")
    assert str(not_a_program) in first
    assert second == "{}"


def test_check_when_it_takes_too_long_then_says_once_that_the_file_was_not_checked(
    config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.CHECK_SECONDS", 0)

    first = report(check_changed_files(str(config.parent), file_path=str(config)))
    config.touch()
    second = check_changed_files(str(config.parent), file_path=str(config))

    assert first.startswith(
        f"{config}: The file was not checked, because that takes more than "
    )
    assert second == "{}"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.jsonl", '{"a": "%s"}\n{'),
        ("a.toml", 'a = "%s"\nb ='),
        ("a.yaml", 'a: "%s"\nb: "'),
        ("a.json", '{"a": "%s",\n'),
    ],
)
def test_check_when_a_file_has_megabytes_then_still_finds_the_fault(
    tmp_path: Path, name: str, text: str
) -> None:
    path = tmp_path / name
    path.write_text(text % ("x" * 11_000_000), "utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert result.startswith(f"{path}: Line 2 cannot be read: ")


# Stands in for the program, and notes what it is given as the older version
WATCHES = """#!{python}
import json, os, sys
from pathlib import Path
if "--before" in sys.argv:
    older = Path(sys.argv[sys.argv.index("--before") + 1])
    modes = [place.stat().st_mode & 0o077 for place in (older, older.parent)]
    Path("{seen}").write_text(json.dumps([str(older), older.read_text(), modes]))
    if {fails}:
        sys.stderr.write("no answer")
        sys.exit(9)
os.execv("{core}", sys.argv)
"""


@pytest.mark.skipif(os.name == "nt", reason="Windows runs no script as a program")
@pytest.mark.parametrize("fails", [False, True])
def test_check_when_it_reads_the_last_commit_then_nobody_else_can_and_it_is_gone(
    tmp_path: Path,
    config: Path,
    schema_url: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fails: bool,
) -> None:
    """The last commit can hold a secret that the file has no more."""
    commit(config.parent)
    save(config, schema_url, mode="hyper")
    seen, program = tmp_path / "seen", tmp_path / "jyt-core"
    program.write_text(
        WATCHES.format(python=sys.executable, seen=seen, fails=fails, core=CORE_PATH)
    )
    program.chmod(0o755)
    monkeypatch.setattr("mcp_json_yaml_toml.backends.core.CORE_PATH", program)

    result = report(check_changed_files(str(config.parent), file_path=str(config)))

    older, content, modes_for_others = json.loads(seen.read_text("utf-8"))
    assert "turbo" in content
    assert modes_for_others == [0, 0]
    assert not Path(older).parent.exists()
    assert ("no answer" if fails else "hyper") in result


def test_check_when_it_fails_once_then_does_not_repeat_a_note_from_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "app.json"

    def edit() -> str:
        path.write_text('{"mode": "fast"} // why', "utf-8")
        return check_changed_files(str(tmp_path), file_path=str(path))

    assert "has comments" in edit()
    with monkeypatch.context() as patched:
        no_program = tmp_path / "jyt-core"
        patched.setattr("mcp_json_yaml_toml.backends.core.CORE_PATH", no_program)
        assert "could not be checked" in edit()

    assert edit() == "{}"


# Stands in for the program, and takes long to compare with an older version
SLOW_TO_COMPARE = """#!{python}
import os, sys, time
if "--before" in sys.argv:
    time.sleep(60)
os.execv("{core}", sys.argv)
"""


@pytest.mark.skipif(os.name == "nt", reason="Windows runs no script as a program")
@pytest.mark.parametrize(
    ("edited", "seen"),
    [
        ("mode: turbo\nports: [http]\n", ['mode is "turbo"', 'ports[0] is "http"']),
        ("mode: [\n", ["cannot be read"]),
        ("", ["The file is empty."]),
    ],
    ids=["against-its-schema", "broken", "emptied"],
)
def test_check_when_the_comparison_takes_too_long_then_still_tells_the_faults(
    tmp_path: Path,
    schema_url: str,
    monkeypatch: pytest.MonkeyPatch,
    edited: str,
    seen: list[str],
) -> None:
    path = tmp_path / "app.yaml"
    named = f"# yaml-language-server: $schema={schema_url}\n"
    path.write_text(f"{named}mode: turbo\n", "utf-8")
    commit(tmp_path)
    path.write_text(edited and named + edited, "utf-8")
    program = tmp_path / "jyt-core"
    program.write_text(SLOW_TO_COMPARE.format(python=sys.executable, core=CORE_PATH))
    program.chmod(0o755)
    monkeypatch.setattr("mcp_json_yaml_toml.backends.core.CORE_PATH", program)
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.CHECK_SECONDS", 3)

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    *faults, why = result.splitlines()
    assert all(fault in "".join(faults) for fault in seen), result
    assert why.startswith(
        "  It is not known what of this is new, because the file could not be compared "
        "with the last commit: jyt-core took longer than "
    )


def test_check_when_many_lines_are_broken_then_names_five_and_counts_the_rest(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.jsonl"
    path.write_text("{\n" * 1_012, "utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert "Line 5 cannot be read" in result
    assert "1007 more lines cannot be read." in result


def test_check_when_there_is_no_time_left_then_names_the_files_that_it_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text(BROKEN, "utf-8")

    def check() -> str:
        return report(
            check_changed_files(str(tmp_path), command=patch("a.yaml", "b.yaml"))
        )

    with monkeypatch.context() as patched:
        patched.setattr("mcp_json_yaml_toml.tools.hook.START_SECONDS", -1)
        assert check() == "2 files need a look: a.yaml, b.yaml"
    assert check().count("cannot be read") == 2


def test_check_when_one_file_is_left_out_then_asks_for_a_look_at_that_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.yaml").write_text(BROKEN, "utf-8")
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.START_SECONDS", -1)

    result = check_changed_files(str(tmp_path), file_path="a.yaml")

    assert report(result) == "1 file needs a look: a.yaml"


def test_check_when_a_patch_names_more_than_it_changed_then_checks_each_file_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A moved file is gone from its old name."""
    (tmp_path / "a.yaml").write_text(BROKEN, "utf-8")
    (tmp_path / "folder.json").mkdir()
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.START_SECONDS", -1)
    names = ("moved.yaml", "folder.json", "a.yaml", "./a.yaml")

    result = check_changed_files(str(tmp_path), command=patch(*names))

    assert report(result) == "1 file needs a look: a.yaml"


@pytest.mark.parametrize(
    ("seconds_ago", "duration", "reported"),
    [(5, "10000", True), (60, "10000", False), (60, "", True), (600, "", False)],
)
def test_check_when_a_patch_ends_then_checks_what_changed_since_it_began(
    config: Path, seconds_ago: int, duration: str, reported: bool
) -> None:
    changed = config.stat().st_mtime - seconds_ago
    os.utime(config, (changed, changed))

    result = check_changed_files(
        str(config.parent), command=patch(config.name), duration_ms=duration
    )

    assert ("turbo" in result) is reported


def test_check_when_an_edit_broke_the_project_catalog_then_reports_it(
    tmp_path: Path,
) -> None:
    project_catalog = tmp_path / ".schemas" / "catalog.json"
    project_catalog.parent.mkdir()
    project_catalog.write_text('{"schemas": [', "utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(project_catalog)))

    assert result.startswith(f"{project_catalog}: Line 1 cannot be read: ")


@pytest.mark.parametrize("chosen_in", ["file", "user", "project"])
@pytest.mark.parametrize(
    ("schema", "problem"),
    [
        (None, "no such file"),
        ("{", "Line 1 cannot be read"),
        ("[]", "is not a schema"),
        ('{"mode": "fast"}', "It has no rule that a file could break"),
        ('{"type": "txt"}', '.type is "txt"'),
    ],
)
def test_check_when_the_chosen_schema_is_missing_or_broken_then_reports_it(
    tmp_path: Path, chosen_in: str, schema: str | None, problem: str
) -> None:
    config = tmp_path / "app.json"
    config.write_text('{"mode": "turbo"}', "utf-8")
    schema_file = tmp_path / "rules" / "app.schema.json"
    schema_file.parent.mkdir()
    if schema is not None:
        schema_file.write_text(schema, "utf-8")
    if chosen_in == "file":
        save(config, "./rules/app.schema.json", mode="turbo")
    elif chosen_in == "user":
        runtime.schema_manager.add_file_association(config, "rules/app.schema.json")
    else:
        write_project_catalog(tmp_path, "../rules/app.schema.json")

    result = report(check_changed_files(str(tmp_path), file_path=str(config)))

    start = "The schema cannot" if schema else "A schema for this file could not"
    assert result.startswith(f"{config}: {start} be used")
    assert "rules/app.schema.json" in result
    assert problem in result


def test_check_when_a_moved_schema_is_back_then_checks_the_file_again(
    config: Path, schema_url: str
) -> None:
    schema = config.with_name("app.schema.json")
    moved = schema.rename(config.with_name("moved.json"))

    def check() -> str:
        return check_changed_files(str(config.parent), file_path=str(config))

    assert "The schema cannot be used" in report(check())
    assert check() == "{}"
    moved.rename(schema)
    assert "turbo" in report(check())


def test_check_when_an_editor_brings_a_broken_schema_then_says_so(
    tmp_path: Path, edit: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = tmp_path / "s.json"
    schema.write_text("[]", "utf-8")
    implied = SchemaInfo("widget", schema.as_uri(), "schemastore", implied=True)
    monkeypatch.setattr(
        runtime.schema_manager.ide_provider,
        "schemas",
        lambda: [(implied, ["app.json"])],
    )

    found = edit("app.json", '{"mode": 1}')
    assert "app.json: The schema cannot be used" in found
    assert "associated schema widget is implied by the pattern app.json" in found


def test_check_when_the_last_commit_had_errors_then_reports_only_new_ones(
    config: Path, schema_url: str
) -> None:
    old = {"mode": "turbo", "ports": [1, "a"], "target": {"x": 1}}
    save(config, schema_url, **old)
    commit(config.parent)

    save(config, schema_url, **{**old, "ports": [0, 1, "a"], "target": {"x": 2}})
    assert check_changed_files(str(config.parent), file_path=str(config)) == "{}"

    save(config, schema_url, **{**old, "ports": [1, "a", "b"]})
    result = report(check_changed_files(str(config.parent), file_path=str(config)))
    assert '.ports[2] is "b", and the schema takes a whole number.' in result
    assert '"a"' not in result
    assert "turbo" not in result


@pytest.mark.parametrize(
    ("committed_ago", "duration", "reported"),
    [(0, "50", True), (60, "50", False), (60, "90000", True), (60, "", True)],
)
def test_check_when_another_hook_commits_the_edit_first_then_reports_it(
    tmp_path: Path, schema_url: str, committed_ago: int, duration: str, reported: bool
) -> None:
    config = tmp_path / "sub" / "app.json"
    config.parent.mkdir()
    save(config, schema_url, mode="fast", ports=["a"])
    commit(tmp_path)
    save(config, schema_url, mode="turbo", ports=["a"])
    git(tmp_path, "commit", "-qam", "y", "--no-gpg-sign", date=date(committed_ago))

    result = check_changed_files(
        str(tmp_path), file_path=str(config), duration_ms=duration
    )

    assert ("turbo" in result) is reported
    assert ".ports" not in result


@pytest.mark.parametrize("old_schema", [None, "https://a.example/old.json"])
def test_check_when_the_file_names_another_schema_then_reports_all_errors(
    config: Path, schema_url: str, old_schema: str | None
) -> None:
    old = {"mode": "turbo"} | ({"$schema": old_schema} if old_schema else {})
    config.write_text(json.dumps(old), "utf-8")
    commit(config.parent)
    save(config, schema_url, mode="turbo")

    result = check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in report(result)


def test_check_when_the_first_commit_holds_the_edit_then_reports_it(
    config: Path,
) -> None:
    commit(config.parent)
    git(
        config.parent,
        "commit",
        "-q",
        "--amend",
        "-m",
        "y",
        "--no-gpg-sign",
        date=date(),
    )

    result = check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in report(result)


def test_check_when_the_file_stops_naming_its_schema_then_reports_all_errors(
    config: Path, schema_url: str
) -> None:
    commit(config.parent)
    config.write_text(json.dumps({"mode": "turbo"}), "utf-8")
    runtime.schema_manager.add_file_association(config, schema_url)

    result = check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in report(result)


def test_check_when_a_price_is_written_then_reports_only_a_part_of_a_cent(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    schema.write_text('{"additionalProperties": {"multipleOf": 0.01}}', "utf-8")
    path = tmp_path / "prices.yaml"
    head = f"# yaml-language-server: $schema={schema.as_uri()}\n"
    path.write_text(f"{head}book: 19.99\npen: 19.995\n", "utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert "Line 3: .pen is 19.995, and the schema takes a multiple of 0.01." in result
    assert ".book" not in result


def test_check_when_toml_has_infinity_then_it_is_no_multiple_and_nan_is_left_open(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    schema.write_text('{"additionalProperties": {"multipleOf": 0.1}}', "utf-8")
    path = tmp_path / "prices.toml"
    head = f"#:schema {schema.as_uri()}\n"
    path.write_text(f"{head}a = 1_000.10\nb = inf\nc = -inf\nd = nan\n", "utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert [line.strip() for line in result.splitlines()[1:]] == [
        "Line 4: .c is -inf, and the schema takes a multiple of 0.1.",
        (
            "Line 5: .d was not fully checked: nan is a number that cannot be compared "
            "exactly here."
        ),
    ]
    assert result.splitlines()[0].endswith(
        "Line 3: .b is inf, and the schema takes a multiple of 0.1."
    )


@pytest.mark.parametrize(
    ("name", "start", "value", "wrong"),
    [
        ("a.toml", '"$schema" = "URL"', "day = 2024-01-02", "count = 'x'"),
        ("a.yaml", "$schema: URL", "day: !Ref a", "count: x"),
    ],
)
def test_check_when_json_has_no_type_for_a_value_then_only_a_fault_is_news(
    tmp_path: Path,
    edit: Callable[..., str],
    name: str,
    start: str,
    value: str,
    wrong: str,
) -> None:
    rules = {"day": {"type": "string"}, "count": {"type": "integer"}}
    schema = tmp_path / "rules.json"
    schema.write_text(json.dumps({"properties": rules}), "utf-8")
    text = f"{start.replace('URL', schema.as_uri())}\n{value}\n"

    assert not edit(name, text)
    assert 'Line 3: .count is "x", and the schema takes a whole number.' in edit(
        name, f"{text}{wrong}\n"
    )


def test_check_when_an_error_is_replaced_or_repeated_then_reports_it(
    config: Path, schema_url: str
) -> None:
    save(config, schema_url, mode="turbo", ports=["a"])
    commit(config.parent)
    save(config, schema_url, mode="hyper", ports=["a", "a"])

    result = report(check_changed_files(str(config.parent), file_path=str(config)))

    assert '"hyper"' in result
    assert result.count('is "a", and the schema takes a whole number') == 1


def test_check_when_reports_are_too_long_then_names_the_rest_and_reports_them_later(
    tmp_path: Path, schema_url: str
) -> None:
    paths = [tmp_path / f"{number}.json" for number in range(40)]
    for path in paths:
        save(path, schema_url, mode="x" * 5000)

    result = report(
        check_changed_files(str(tmp_path), command=patch(*(p.name for p in paths)))
    )

    assert len(result) < 10_000
    assert "more files need a look:" in result
    assert "1.json: breaks its schema" in result
    assert "39.json" in result.splitlines()[-1]
    later = check_changed_files(str(tmp_path), file_path=str(paths[-1]))
    assert "39.json: breaks its schema" in report(later)


def test_check_when_one_file_has_many_errors_then_its_report_counts_the_rest(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    names = [letter * 300 for letter in "abcdefghijklmnopqrst"]
    integers = {name: {"type": "integer"} for name in names}
    schema.write_text(json.dumps({"properties": integers}), "utf-8")
    path = tmp_path / "app.json"
    save(path, schema.as_uri(), **dict.fromkeys(names, "x"))

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    *faults, last = result.splitlines()
    assert all(fault.endswith("the schema takes a whole number.") for fault in faults)
    assert last == f"  {20 - len(faults)} more faults are not listed."
    assert len(result) < 3000 + len(f"{path}{schema}") + 200


@pytest.mark.parametrize(
    ("rule", "end"),
    [
        ({"enum": ["NAME", "NAME2"]}, " more faults are not listed."),
        ({"pattern": r"NAME\Z"}, 'action="find", file_path="PATH"'),
    ],
)
def test_check_when_the_program_says_much_about_a_file_then_cuts_none_of_it(
    tmp_path: Path, edit: Callable[..., str], rule: dict[str, Any], end: str
) -> None:
    names = [letter * 70 for letter in "abcdefghijklmnopqrst"]
    rules = {name: json.loads(json.dumps(rule).replace("NAME", name)) for name in names}
    schema = tmp_path / f"{'s' * 100}.json"
    schema.write_text(json.dumps({"properties": rules}), "utf-8")
    path = tmp_path / "a.yaml"
    head = f"# yaml-language-server: $schema={schema.as_uri()}\n"

    result = edit("a.yaml", head + "".join(f"{name}: {'x' * 70}\n" for name in names))

    said = check(path, seconds=30, schema=schema)
    assert "\n  ".join([*said.faults, *said.undecided]) in result
    assert result.endswith(end.replace("PATH", str(path)))
    # Behind so many characters, a message of the server itself is cut
    assert len(result) > 3000


def test_check_when_one_document_cannot_be_checked_then_reports_the_others(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    missing = (tmp_path / "missing.json").as_uri()
    schema.write_text(
        json.dumps({"properties": {"n": {"type": "integer"}, "x": {"$ref": missing}}}),
        "utf-8",
    )
    path = tmp_path / "a.yaml"
    head = f"# yaml-language-server: $schema={schema.as_uri()}\n"
    path.write_text(f"{head}x: 1\n---\nn: a\n", "utf-8")

    result = check_changed_files(str(tmp_path), file_path=str(path))

    assert '.n is "a", and the schema takes a whole number.' in report(result)
    assert ".x was not fully checked: the schema links to " in report(result)


def test_check_when_one_yaml_document_is_wrong_then_names_it_and_the_value(
    tmp_path: Path, schema_url: str
) -> None:
    path = tmp_path / "app.yaml"
    head = f"# yaml-language-server: $schema={schema_url}\n"
    path.write_text(f"{head}mode: fast\n---\nmode: turbo\n---\n", encoding="utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert 'Document 1, line 4: .mode is "turbo"' in result
    assert "Document 2" not in result


def test_check_when_nothing_changed_since_the_report_then_does_not_repeat_it(
    config: Path, schema_url: str
) -> None:
    def check() -> str:
        return check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in check()
    assert check() == "{}"
    save(config, schema_url, mode="fast")
    assert check() == "{}"
    save(config, schema_url, mode="turbo")
    assert "turbo" in check()


@pytest.fixture
def edit(tmp_path: Path) -> Callable[..., str]:
    """Write a file and get what the check then tells the agent, or empty text."""

    def write(name: str, text: str) -> str:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
        result = check_changed_files(str(tmp_path), file_path=str(path))
        return "" if result == "{}" else report(result)

    return write


def test_check_when_a_fix_leaves_an_error_then_reminds_of_it_until_it_is_gone(
    tmp_path: Path, schema_url: str, edit: Callable[..., str]
) -> None:
    head = f"# yaml-language-server: $schema={schema_url}\nmode: turbo\n"
    path = tmp_path / "app.yaml"
    left = (
        f"{path}: still breaks its schema. The first fault: Line 3: .mode is "
        '"turbo", and the schema takes "fast" or "slow".'
    )

    first = edit("app.yaml", f"{head}ports: [a, b]\n")
    assert first.startswith(f"{path}: breaks its schema ({schema_url}): ")
    assert first.count(" and the schema takes ") == 3

    # The line of each fault is another one now
    modes = head.replace("mode:", "modes: fast\nmode:") + "ports: [a, b]\n"
    assert edit("app.yaml", modes) == left
    assert edit("app.yaml", modes.replace("modes", "Mode")) == left
    changed = edit("app.yaml", f"{head}ports: [1, b]\n")
    assert changed.startswith(f"{path}: breaks its schema ({schema_url}): ")
    assert not edit("app.yaml", "mode: fast\n")


@pytest.mark.parametrize(
    ("name", "texts", "left"),
    [
        (
            "a.toml",
            ["a = 1\nb = \n", "a = 2\nb = \n"],
            "a.toml: still broken. The first fault: Line 2 ",
        ),
        ("a.json", ["", " "], "a.json: still broken. The first fault: The file is"),
        (
            "a.jsonl",
            ["{\n[\n1\n", "{\n[\n2\n"],
            "a.jsonl: still broken. The first fault: Line 1 ",
        ),
    ],
)
def test_check_when_a_fix_leaves_a_file_broken_then_reminds_of_it(
    tmp_path: Path, edit: Callable[..., str], name: str, texts: list[str], left: str
) -> None:
    (tmp_path / name).write_text("" if name.endswith("jsonl") else "a: 1\n", "utf-8")
    if name.endswith("toml"):
        (tmp_path / name).write_text("a = 1\n", "utf-8")
    commit(tmp_path)

    first, second = [edit(name, text) for text in texts]

    assert " still " not in first
    assert left in second


def test_check_when_edits_alternate_between_two_files_then_reminds_of_each(
    schema_url: str, edit: Callable[..., str]
) -> None:
    head = f"# yaml-language-server: $schema={schema_url}\nmode: turbo\n"

    for name in ("a.yaml", "b.yaml"):
        assert "breaks its schema" in edit(name, head)
    for name in ("a.yaml", "b.yaml"):
        assert f"{name}: still breaks its schema" in edit(name, f"{head}x: 1\n")


def test_check_when_an_error_that_is_not_shown_changes_then_it_is_no_reminder(
    schema_url: str, edit: Callable[..., str]
) -> None:
    head = f"# yaml-language-server: $schema={schema_url}\nports: [{'a, ' * 20}"

    first = edit("app.yaml", f"{head}b]\n")
    changed = edit("app.yaml", f"{head}c]\n")

    assert "18 more faults of the same kinds are not listed." in first
    assert '"b"' not in first
    assert changed == first


def test_check_when_a_log_has_two_kinds_of_errors_then_one_reminder_is_for_both(
    tmp_path: Path, schema_url: str, edit: Callable[..., str]
) -> None:
    write_project_catalog(tmp_path, schema_url)
    project_catalog = tmp_path / ".schemas" / "catalog.json"
    project_catalog.write_text(
        project_catalog.read_text("utf-8").replace("p.json", "p.jsonl")
    )
    log = '{"mode": \n{"mode": "turbo"}\n{"mode": "hyper"}\n'

    first = edit("app.jsonl", log)
    again = edit("app.jsonl", f'{log}{{"mode": "fast"}}\n')

    assert "Line 1 cannot be read: " in first
    assert 'Line 2: .mode is "turbo"' in first
    assert len(again.splitlines()) == 1
    assert again.startswith(f"{tmp_path / 'app.jsonl'}: still broken")


def test_check_when_the_first_fault_is_long_then_the_reminder_has_all_of_its_sentence(
    tmp_path: Path, edit: Callable[..., str]
) -> None:
    schema = tmp_path / "s.json"
    names = [f"the name of region number {number}" for number in range(20)]
    schema.write_text(json.dumps({"additionalProperties": {"enum": names}}), "utf-8")
    path = tmp_path / "app.yaml"
    head = f"# yaml-language-server: $schema={schema.as_uri()}\n"
    text = f"{head}region: {'x' * 5000}\n"

    first = edit("app.yaml", text)
    again = edit("app.yaml", f"{text}other: {names[0]}\n")

    fault = first.removeprefix(f"{path}: breaks its schema ({schema.as_uri()}): ")
    assert fault.startswith("Line 2: .region is ")
    assert again == f"{path}: still breaks its schema. The first fault: {fault}"


@pytest.mark.parametrize(
    ("name", "text", "twice"),
    [
        (
            "a.yaml",
            "# $schema: URL\nports: [a,\n  1]\n",
            "# $schema: URL\nports: [a,\n  a]\n",
        ),
        ("a.jsonl", "1\n{\n", "1\n{\n{\n"),
        ("a.yaml", "- a: 1\n  a: 2\n- a: 1\n", "- a: 1\n  a: 2\n- a: 1\n  a: 3\n"),
        ("a.json", '[\n{"a": 1, "a": 2}]', '[\n{"a": 1, "a": 2},\n{"a": 1, "a": 2}]'),
    ],
    ids=["schema", "json-lines", "yaml-key", "json-key"],
)
def test_check_when_a_committed_fault_comes_a_second_time_then_tells_only_that_one(
    tmp_path: Path,
    schema_url: str,
    edit: Callable[..., str],
    name: str,
    text: str,
    twice: str,
) -> None:
    first = edit(name, text.replace("URL", schema_url))
    commit(tmp_path)
    second = edit(name, twice.replace("URL", schema_url))

    assert "ine 2" in first
    assert f"ine {len(twice.splitlines())}" in second
    assert "ine 2" not in second
    assert " still " not in second


def test_check_when_a_fault_moves_to_another_item_then_the_reminder_names_that_one(
    tmp_path: Path, schema_url: str, edit: Callable[..., str]
) -> None:
    text = f"# yaml-language-server: $schema={schema_url}\nports: [a, 1]\n"

    assert ".ports[0] is" in edit("app.yaml", text)
    assert edit("app.yaml", text.replace("a, 1", "1, a")) == (
        f"{tmp_path / 'app.yaml'}: still breaks its schema. The first fault: Line 2: "
        '.ports[1] is "a", and the schema takes a whole number.'
    )


def test_check_when_the_schema_is_implied_then_reports_an_error_only_once(
    tmp_path: Path,
    schema_url: str,
    edit: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    implied = SchemaInfo("widget", schema_url, "schemastore", implied=True)
    monkeypatch.setattr(
        runtime.schema_manager.ide_provider,
        "schemas",
        lambda: [(implied, ["app.json"])],
    )

    assert ".ports[0] is" in edit("app.json", '{"ports": ["a", 1]}')
    assert not edit("app.json", '{"ports": [1, "a"]}')
    commit(tmp_path)
    assert ".ports[0] is" in edit("app.json", '{"ports": ["a", "a"]}')
    assert "breaks its implied schema" in edit("app.json", '{"mode": "turbo"}')
    assert not edit("app.json", '{"mode": "turbo", "a": 1}')
    assert '"hyper"' in edit("app.json", '{"mode": "hyper"}')
    edit("app.json", '{"a": 1,\n"mode": "hyper"')
    assert "still broken" in edit("app.json", '{"a": 2,\n"mode": "hyper"')


def test_check_when_a_file_still_cannot_be_checked_then_does_not_remind_of_it(
    edit: Callable[..., str],
) -> None:
    text = "#:schema missing.json\na = 1\n"

    assert "The file is not checked until" in edit("a.toml", text)
    assert not edit("a.toml", f"{text}b = 1\n")


@pytest.mark.parametrize(
    ("name", "text"),
    [
        pytest.param("a.yaml", BROKEN, id="syntax"),
        pytest.param(
            "a.json", '{"$schema": "app.schema.json", "mode": "turbo"}', id="schema"
        ),
        pytest.param("a.json", '{"a": 1} // why', id="comments"),
        pytest.param("a.toml", "#:schema missing.json\na = 1\n", id="not-checked"),
    ],
)
@pytest.mark.usefixtures("schema_url")
def test_check_when_gitattributes_turns_it_off_then_is_silent_until_the_line_is_gone(
    tmp_path: Path, edit: Callable[..., str], name: str, text: str
) -> None:
    git(tmp_path, "init", "-q")
    attributes = tmp_path / ".gitattributes"
    attributes.write_text(f"{name} -check-data\n", "utf-8")

    assert not edit(name, text)
    attributes.unlink()
    assert name in edit(name, text)


def test_check_when_it_is_off_then_does_not_wait_for_the_schema(
    tmp_path: Path, edit: Callable[..., str]
) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitattributes").write_text("a.json -check-data\n", "utf-8")

    with socket.create_server(("127.0.0.1", 0)) as slow:
        url = f"http://127.0.0.1:{slow.getsockname()[1]}/a.schema.json"
        assert not edit("a.json", json.dumps({"$schema": url}))
        slow.setblocking(False)
        with pytest.raises(BlockingIOError):
            slow.accept()


@pytest.mark.parametrize("value", ["check-data", "check-data=no"])
def test_check_when_it_is_off_for_a_folder_then_a_later_line_takes_a_file_back_in(
    tmp_path: Path, edit: Callable[..., str], value: str
) -> None:
    git(tmp_path, "init", "-q")
    attributes = tmp_path / ".gitattributes"
    folder = "chart/templates/** -check-data\n"
    attributes.write_text(folder, "utf-8")

    assert not edit("chart/templates/web.yaml", BROKEN)
    assert not edit("chart/templates/sub/keep.yaml", BROKEN)
    assert "cannot be read" in edit("chart/values.yaml", BROKEN)

    attributes.write_text(f"{folder}chart/templates/sub/keep.yaml {value}\n", "utf-8")
    found = edit("chart/templates/sub/keep.yaml", BROKEN)
    assert "cannot be read" in found
    assert ".gitattributes" not in found


@pytest.mark.parametrize(
    "name", ["meta.yaml", "recipe/meta.yaml", "my recipes/[a] meta.yaml"]
)
def test_check_when_the_line_in_the_report_is_added_then_only_that_file_is_ignored(
    tmp_path: Path, edit: Callable[..., str], name: str
) -> None:
    git(tmp_path, "init", "-q")
    [(line, attributes)] = re.findall(
        r" Adding `(.+)` to `(.+)` turns this check off for the file\.$",
        edit(name, BROKEN),
    )

    Path(attributes).write_text(f"{line}\n", "utf-8")

    assert not edit(name, REPEATED)
    assert "cannot be read" in edit(f"other/{Path(name).name}", BROKEN)


@pytest.mark.parametrize("name", ["a.yaml", "a.json"])
def test_check_when_gitattributes_has_no_last_line_break_then_says_to_start_with_one(
    tmp_path: Path, edit: Callable[..., str], name: str
) -> None:
    git(tmp_path, "init", "-q")
    attributes = tmp_path / ".gitattributes"
    text = BROKEN if name == "a.yaml" else '{"a": 1} // why'
    hint = f"`{attributes}` (start with a line break, because that file does not"

    attributes.write_text("* text=auto", "utf-8")
    assert hint in edit(name, text)
    attributes.write_text("* text=auto\n", "utf-8")
    assert hint not in edit(f"other/{name}", text)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes")
@pytest.mark.e2e
def test_check_when_gitattributes_leads_to_a_pipe_then_does_not_wait_for_it(
    tmp_path: Path, edit: Callable[..., str]
) -> None:
    git(tmp_path, "init", "-q")
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    (tmp_path / ".gitattributes").symlink_to(pipe)
    # An open writer that sends nothing: a reader waits until it closes
    writer = os.open(pipe, os.O_RDWR)
    closer = threading.Timer(20, os.close, [writer])
    closer.start()

    assert "cannot be read" in edit("a.yaml", BROKEN)
    assert closer.is_alive()
    closer.cancel()
    os.close(writer)


@pytest.mark.parametrize(
    "before",
    [
        pytest.param(NEW, id="new"),
        pytest.param(BROKEN, id="broken-before"),
        pytest.param(FINE, id="parsed-before"),
    ],
)
def test_check_when_a_file_is_broken_then_only_the_first_report_names_the_line(
    tmp_path: Path, edit: Callable[..., str], before: str | None
) -> None:
    (tmp_path / "other.txt").touch()
    if before is not None:
        (tmp_path / "a.yaml").write_text(before, "utf-8")
    commit(tmp_path)

    first = edit("a.yaml", f"{BROKEN}c: 1\n")
    again = edit("a.yaml", f"{BROKEN}c: 2\n")

    assert "`/a.yaml -check-data`" in first
    assert "still broken" in again
    assert ".gitattributes" not in again


def test_check_when_a_helm_template_was_broken_before_then_names_the_line_for_it(
    tmp_path: Path, edit: Callable[..., str]
) -> None:
    template = tmp_path / "chart" / "templates" / "web.yaml"
    template.parent.mkdir(parents=True)
    text = "web:\n{{ if .Values.x }}\n  port: 80\n{{ end }}\n"
    template.write_text(text, "utf-8")
    commit(tmp_path)

    found = edit("chart/templates/web.yaml", f"{text}db: 1\n")

    assert found.startswith(f"{template}: Line 2 cannot be read: ")
    assert "`chart/templates/web.yaml -check-data`" in found


def test_validate_when_the_check_after_edits_is_off_then_still_checks_the_file(
    tmp_path: Path, config: Path, edit: Callable[..., str]
) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitattributes").write_text("* -check-data\n", "utf-8")

    assert not edit(config.name, config.read_text("utf-8"))
    assert data_schema("validate", str(config))["schema_check"] == "invalid"


def test_check_when_a_repository_hides_another_with_a_program_then_does_not_run_it(
    tmp_path: Path, schema_url: str
) -> None:
    """Git runs the uploadpack setting to fetch a missing object."""
    source, hostile, ran = tmp_path / "source", tmp_path / "hostile", tmp_path / "ran"
    app = hostile / "app"
    for folder in (source, app):
        folder.mkdir(parents=True)
        save(folder / "app.json", schema_url, mode="turbo")
    commit(source)
    tree = git(source, "rev-parse", "HEAD^{tree}")
    for name in ("objects", "refs"):
        shutil.copytree(source / ".git" / name, app / name)
    shutil.copy(source / ".git" / "HEAD", app)
    (app / "objects" / tree[:2] / tree[2:]).unlink()
    (app / "config").write_text(
        "[core]\nrepositoryformatversion = 1\nbare = false\nworktree = .\n"
        '[extensions]\npartialClone = o\n[remote "o"]\nurl = .\npromisor = true\n'
        f'uploadpack = "echo > {ran.as_posix()}; git-upload-pack"\n',
        encoding="utf-8",
    )

    result = check_changed_files(str(app), file_path=str(app / "app.json"))

    assert "turbo" in result
    assert not ran.exists()


@pytest.mark.parametrize(
    "line",
    [
        "*** Add File: my app.json",
        "*** Update File: my app.json\r",
        " \t*** Update File: my app.json",
        "*** Move to: my app.json",
        "@@:open my app.json",
        '@@:open "my app.json"',
    ],
)
def test_check_when_a_patch_names_the_file_then_reports_it(
    tmp_path: Path, schema_url: str, line: str
) -> None:
    save(tmp_path / "my app.json", schema_url, mode="turbo")

    result = check_changed_files(str(tmp_path), command=f"start\n{line}\n-a\n+b")

    assert "turbo" in report(result)


def test_check_when_a_patched_name_looks_like_a_home_folder_then_checks_the_others(
    config: Path,
) -> None:
    result = check_changed_files(
        str(config.parent), command=patch("~old.json", config.name)
    )

    assert "turbo" in report(result)


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("agent", "hooks", "server_prefix"),
    [("claude", "hooks.json", "plugin:json-yaml-toml:"), ("codex", "codex.json", "")],
)
def test_hook_when_called_as_the_plugin_sets_it_up_then_reports_the_file(
    config: Path, agent: str, hooks: str, server_prefix: str
) -> None:
    settings = json.loads((PLUGIN / "hooks" / hooks).read_text("utf-8"))
    ((event, (hook,)),) = settings["hooks"].items()
    call = hook["hooks"][0]
    manifest = json.loads((PLUGIN / f".{agent}-plugin/plugin.json").read_text("utf-8"))
    ((server, start),) = manifest["mcpServers"].items()
    values = {
        "${cwd}": str(config.parent),
        "${tool_input.file_path}": str(config),
        "${tool_input.command}": f"*** Update File: {config.name}",
        "${duration_ms}": "50",
    }

    client = MCPClient(args=start["args"][1:])
    client.start()
    try:
        answer = client.call_tool(
            call["tool"], {key: values[value] for key, value in call["input"].items()}
        )
    finally:
        client.stop()

    assert call["server"] == server_prefix + server
    output = answer["hookSpecificOutput"]
    assert output["hookEventName"] == event
    assert "turbo" in output["additionalContext"]


@pytest.mark.e2e
def test_hook_when_an_older_plugin_calls_it_then_checks_edits_and_no_shell_command(
    config: Path,
) -> None:
    """The plugin on a computer can be older than the server that it starts."""
    client = MCPClient(args=["--hook"])
    client.start()

    def check(event: str, file_path: str = "", command: str = "") -> dict[str, Any]:
        arguments = {
            "cwd": str(config.parent),
            "file_path": file_path,
            "command": command,
            "duration_ms": "50",
            "event": event,
        }
        return client.call_tool("check_changed_files", arguments)

    command = "sed -i s/fast/turbo/ app.json"
    try:
        assert check("PostToolUse", command=command) == {}
        assert check("PostToolUseFailure", command=command) == {}
        assert check("PostToolUse", file_path=str(config))["hookSpecificOutput"]
    finally:
        client.stop()


RUN_EXTENSION = """
import { execSync } from "node:child_process";
import { pathToFileURL } from "node:url";
const { file, cwd, sessions, waitMs, cancelMs, calls } = JSON.parse(process.argv[2]);
let waits = 0;
let limitMs = waitMs;
const timeout = AbortSignal.timeout;
AbortSignal.timeout = (ms) => { waits += 1; return timeout.call(AbortSignal, limitMs ?? ms); };
const agents = [];
for (let i = 0; i < sessions; i++) {
  const handlers = {};
  (await import(`${pathToFileURL(file)}?${i}`)).default({
    on: (name, run) => (handlers[name] = run),
  });
  await handlers.session_start();
  agents.push(handlers);
}
const texts = [];
async function play(handlers, { toolName, input, run }) {
  const event = { toolCallId: "1", toolName, input, content: [{ text: "old" }] };
  handlers.tool_call(event);
  if (run) execSync(run, { cwd });
  await new Promise((go) => setTimeout(go, 100));
  const signal = cancelMs && timeout.call(AbortSignal, cancelMs);
  const result = await handlers.tool_result(event, { cwd, signal });
  return (result?.content ?? []).map((part) => part.text).join(" ");
}
for (const [i, call] of calls.entries()) {
  const handlers = agents[i % sessions];
  if (call.endFirst) await agents.shift().session_shutdown();
  limitMs = call.waitMs ?? waitMs;
  const end = Date.now() + 40_000;
  let text = await play(handlers, call);
  while (call.untilReport && !text && Date.now() < end) text = await play(handlers, call);
  texts.push(text);
}
for (const handlers of agents) await handlers.session_shutdown();
console.log(JSON.stringify({ texts, waits }));
"""
WORKS = "works"


@pytest.fixture
def run_extension(config: Path, tmp_path: Path) -> Callable[..., dict[str, Any]]:
    """Play tool calls to the file that Pi and OMP load, with a stand-in for uvx."""
    root = PLUGIN.parents[1]
    package = json.loads((root / "package.json").read_text("utf-8"))
    script = tmp_path / "run.mjs"
    script.write_text(RUN_EXTENSION, "utf-8")
    programs = tmp_path / "bin"
    programs.mkdir()

    def run(
        uvx: str | None,
        *calls: dict[str, Any],
        sessions: int = 1,
        first_on_path: str = "",
        **options: Any,
    ) -> dict[str, Any]:
        if uvx:
            server = " ".join(shlex.quote(part) for part in server_command())
            text = uvx.replace(WORKS, f'shift; echo $$ >> pids; exec {server} "$@"')
            (programs / "uvx").write_text(f"#!/bin/sh\n{text}\n", "utf-8")
            (programs / "uvx").chmod(0o755)
        options |= {
            "file": str(root / package["pi"]["extensions"][0]),
            "cwd": str(config.parent),
            "sessions": sessions,
            "calls": calls,
        }
        done = subprocess.run(
            [str(shutil.which("node")), str(script), json.dumps(options)],
            cwd=config.parent,
            env={**os.environ, "PATH": f"{first_on_path}:{programs}:/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return json.loads(done.stdout)

    return run


def shell(command: str) -> dict[str, Any]:
    return {"toolName": "bash", "input": {"command": command}, "run": command}


def write(name: str) -> dict[str, Any]:
    return {"toolName": "write", "input": {"path": name}, "run": f"touch {name}"}


needs_node = pytest.mark.skipif(
    os.name == "nt" or shutil.which("node") is None, reason="needs node and a shell"
)


@needs_node
@pytest.mark.e2e
def test_extension_when_a_data_file_is_changed_then_adds_the_report(
    config: Path, schema_url: str, run_extension: Callable[..., dict[str, Any]]
) -> None:
    for name in ("b", "c", "d", "e", "f", "unchanged"):
        save(config.with_name(f"{name}.json"), schema_url, mode="turbo")
    os.utime(config.with_name("unchanged.json"), (0, 0))

    played = run_extension(
        WORKS,
        shell("touch app.json"),
        write("app.json"),
        write("b.json"),
        {
            "toolName": "edit",
            "input": {"input": "*** Update File: c.json"},
            "run": "touch c.json",
        },
        {
            "toolName": "edit",
            "input": {"input": "# d.json\n# e.json", "paths": ["d.json", "e.json"]},
            "run": "touch d.json e.json",
        },
        # OMP before 19.9.1 takes the tables of a TOML file for names of files
        {
            "toolName": "edit",
            "input": {"input": "@@:open f.json\n[a]\n[b]", "paths": ["a", "b"]},
            "run": "touch f.json",
        },
        {"toolName": "edit", "input": {"path": "unchanged.json"}},
        shell("kill $(cat pids)"),
        # The server is started again, and has forgotten its reports
        write("app.json"),
        write("app.json") | {"run": "echo '{' > app.json"},
        waitMs=30_000,
    )

    *checked, broken = played["texts"]
    assert "app.json: Line 2 cannot be read" in broken
    reported = [re.findall(r"(\w+)\.json: breaks its schema", text) for text in checked]
    assert reported == [[], ["app"], ["b"], ["c"], ["d", "e"], ["f"], [], [], ["app"]]
    assert all(text.startswith("old ") for text in checked if text)


@needs_node
@pytest.mark.e2e
def test_extension_when_there_are_subagents_then_they_use_one_server(
    config: Path, run_extension: Callable[..., dict[str, Any]]
) -> None:
    played = run_extension(
        WORKS,
        shell("echo hi"),
        write("app.json") | {"endFirst": True},
        sessions=2,
        waitMs=30_000,
    )

    assert "turbo" in played["texts"][1]
    assert len(config.with_name("pids").read_text("utf-8").split()) == 1
    # For the start and for the check. The first call is no edit
    assert played["waits"] == 2


@needs_node
@pytest.mark.e2e
def test_extension_when_another_uvx_is_first_on_path_then_starts_the_one_that_works(
    tmp_path: Path,
    config: Path,
    schema_url: str,
    run_extension: Callable[..., dict[str, Any]],
) -> None:
    save(config, schema_url, mode="turbo")
    (config.parent / "uvx").write_text("#!/bin/sh\ntouch ran\n", "utf-8")
    (config.parent / "uvx").chmod(0o755)
    (tmp_path / "text" / "uvx").parent.mkdir()
    (tmp_path / "text" / "uvx").write_text("not a program", "utf-8")
    (tmp_path / "folder" / "uvx").mkdir(parents=True)

    first = f".:{tmp_path}/text:{tmp_path}/folder"
    played = run_extension(
        WORKS, write(config.name), first_on_path=first, waitMs=30_000
    )

    assert '.mode is "turbo"' in played["texts"][0]
    assert not (config.parent / "ran").exists()


@needs_node
@pytest.mark.e2e
@pytest.mark.parametrize("uvx", [None, "echo text; exit 3", "exec sleep 50"])
def test_extension_when_the_server_does_not_start_then_waits_at_most_once(
    uvx: str | None, run_extension: Callable[..., dict[str, Any]]
) -> None:
    calls = [shell("echo hi"), write("app.json"), write("app.json")]

    played = run_extension(uvx, *calls, waitMs=500)

    assert played["texts"] == ["", "", ""]
    assert played["waits"] <= 1


@needs_node
@pytest.mark.e2e
def test_extension_when_the_user_cancels_then_stops_waiting(
    run_extension: Callable[..., dict[str, Any]],
) -> None:
    started = time.monotonic()

    run_extension("exec sleep 50", write("app.json"), cancelMs=200)

    assert time.monotonic() - started < 15


# Answers that it is ready, but not the check
HANGS = """echo $$ >> pids; read line
echo '{"jsonrpc": "2.0", "id": 1, "result": {}}'
"""


@needs_node
@pytest.mark.e2e
@pytest.mark.parametrize(
    ("then", "options", "starts", "told"),
    [
        ("exec sleep 50", {"waitMs": 1000}, 1, True),
        ("exec sleep 50", {"cancelMs": 1000}, 2, False),
        ("read line; read line", {}, 2, False),
    ],
    ids=["too-late", "cancelled", "server-ends"],
)
def test_extension_when_a_check_gets_no_answer_then_goes_on(
    config: Path,
    run_extension: Callable[..., dict[str, Any]],
    then: str,
    options: dict[str, Any],
    starts: int,
    told: bool,
) -> None:
    """Only a server that is too slow is not started again, and the agent is told."""
    calls = [write("app.json"), write("app.json")]
    started = time.monotonic()

    played = run_extension(HANGS + then, *calls, **options)

    assert ("is off until" in played["texts"][0]) == told
    assert played["texts"][1] == ""
    assert time.monotonic() - started < 10
    pids = config.with_name("pids").read_text("utf-8").split()
    assert len(pids) == starts
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)


@needs_node
@pytest.mark.e2e
def test_extension_when_the_server_starts_late_then_uses_it_from_then_on(
    run_extension: Callable[..., dict[str, Any]],
) -> None:
    too_early = write("app.json") | {"waitMs": 500}
    later = write("app.json") | {"untilReport": True}

    played = run_extension(
        f"sleep 3; {WORKS}",
        too_early,
        later,
        shell("kill $(cat pids)"),
        too_early,
        later,
        waitMs=30_000,
    )

    assert ["turbo" in text for text in played["texts"]] == [
        False,
        True,
        False,
        False,
        True,
    ]


def test_check_when_a_log_had_wrong_lines_then_reports_only_the_new_one(
    tmp_path: Path, schema_url: str
) -> None:
    folder = tmp_path / ".schemas"
    folder.mkdir()
    entry = {"name": "Log", "url": schema_url, "fileMatch": ["log.jsonl"]}
    (folder / "catalog.json").write_text(json.dumps({"schemas": [entry]}), "utf-8")
    log = tmp_path / "log.jsonl"
    log.write_text('{"mode": "turbo"}\n', "utf-8")
    commit(tmp_path)
    log.write_text('{"mode": "fast"}\n{"mode": "turbo"}\n{"mode": "warp"}\n', "utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(log)))

    assert 'Line 3: .mode is "warp"' in result
    assert "turbo" not in result
