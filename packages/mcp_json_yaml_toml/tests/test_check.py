"""Tests for the command that checks files before a commit."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends import core
from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas import SCHEMA_STORE_CATALOG_URL, SchemaManager
from mcp_json_yaml_toml.tools.hook import check_changed_files
from mcp_json_yaml_toml.tools.schema import data_schema
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

PORT = json.dumps({"properties": {"port": {"type": "string"}}})
CATALOG = {
    "chosen": (["chosen/*"], "port.json"),
    "one": (["several/*"], "port.json"),
    "two": (["several/*"], "other.json"),
    "gone": (["gone/*"], "gone.json"),
    "empty": (["empty/*"], "empty.json"),
    "far": (["far/*"], "https://127.0.0.1:9/far.json"),
}
FILES = {
    ".gitattributes": "off.json -check-data\n",
    ".schemas/port.json": PORT,
    ".schemas/empty.json": "",
    ".schemas/whole.json": '{"$defs": {"port": {"type": "object"}}}',
    "nested/.schemas/catalog.json": "{",
    "nested/a.json": "{}",
    "broken.yaml": "a: [1\n",
    "~broken.json": "{",
    "lines.jsonl": '{"port": "1"}\n{\n',
    "off.json": "{",
    "notes.txt": "",
    "feed.xml": "<a/>",
    "table.csv": "a,b\n",
    "nx.json": '{"$schema": "./node_modules/nx/schemas/nx-schema.json"}',
    "url.json": '{"$schema": "file:///no/schema.json"}',
    "named.json": '{"$schema": "urn:acme:config"}',
    ".schemas/dead_link.json": '{"$ref": "#/$defs/x", "$defs": {"port": {}}}',
    "dead_link.json": '{"$schema": "./.schemas/dead_link.json"}',
    "part.json": '{"$schema": "./.schemas/whole.json#/$defs/port"}',
    "plain.toml": "port = 1\n",
    "comment.json": "{ // why\n}\n",
    "nothing.jsonl": "\n",
    "implied.json": '{"port": 1}',
    "implied.yaml": 'port: "1"\n',
    "chosen/right.json": '{"port": "1"}',
    "chosen/wrong.json": '{"port": 1}',
    "chosen/broken_and_wrong.jsonl": '{"port": 1}\n{\n',
    "chosen/part.toml": "port = 2024-01-02\n",
    "chosen/gaps.yaml": 'port: "1"\n---\n---\nport: "2"\n',
    "several/a.json": "{}",
    "gone/a.json": "{}",
    "empty/a.json": "{}",
    "far/a.json": "{}",
}


def catalog(schemas: dict[str, tuple[list[str], str]]) -> str:
    return json.dumps({
        "schemas": [
            {"name": name, "fileMatch": patterns, "url": url}
            for name, (patterns, url) in schemas.items()
        ]
    })


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SchemaManager:
    project = tmp_path / "project"
    for name, content in FILES.items():
        file = project / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, "utf-8")
    port = project / ".schemas/port.json"
    (project / ".schemas/catalog.json").write_text(catalog(CATALOG), "utf-8")
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", *args], cwd=project, check=True)
    monkeypatch.chdir(project)

    cache = tmp_path / "cache"
    cache.mkdir()
    implied = {"implied": (["implied.*"], port.as_uri())}
    (cache / "catalog.json").write_text(catalog(implied), "utf-8")
    manager = SchemaManager(cache_dir=cache)
    monkeypatch.setattr("mcp_json_yaml_toml.check.schema_manager", manager)
    return manager


@pytest.mark.parametrize(
    ("name", "exit_code", "shown", "counted_as"),
    [
        ("broken.yaml", 1, "/broken.yaml -check-data` to", "cannot be parsed"),
        ("~broken.json", 1, "Line 1 cannot be read: ", "cannot be parsed"),
        ("lines.jsonl", 1, "Line 2", "cannot be parsed"),
        ("chosen/wrong.json", 1, "breaks its schema (", "invalid"),
        ("chosen/broken_and_wrong.jsonl", 1, "breaks its schema", "cannot be parsed"),
        ("gone/a.json", 0, "there is no such file", "not checked"),
        ("empty/a.json", 0, "The schema is empty", "not checked"),
        ("nested/.schemas/catalog.json", 1, "cannot be read", "cannot be parsed"),
        ("nested/a.json", 0, "could not be used", "not checked"),
        ("deleted.json", 1, "File not found", "could not be read"),
        ("chosen", 1, "Not a file but a folder", "could not be read"),
        ("notes.txt", 1, "Cannot detect format", "could not be read"),
        ("feed.xml", 1, "Cannot detect format", "could not be read"),
        (
            "table.csv",
            1,
            "Cannot detect format from extension '.csv'",
            "could not be read",
        ),
        (
            "implied.json",
            0,
            "breaks its implied schema: ",
            "invalid for an implied schema",
        ),
        ("several/a.json", 0, "2 schemas fit this file", "not checked"),
        ("comment.json", 0, "has comments", "without a schema"),
        ("far/a.json", 0, "could not be used", "not checked"),
        ("nx.json", 0, "there is no such file", "not checked"),
        ("url.json", 0, "file:///no/schema.json", "not checked"),
        ("named.json", 0, "there is no such file", "not checked"),
        ("dead_link.json", 0, "links to #/$defs/x", "not checked"),
        ("part.json", 0, "names a part of a schema", "not checked"),
        ("chosen/part.toml", 0, "was not fully checked", "not checked"),
        ("plain.toml", 0, "", "without a schema"),
        ("nothing.jsonl", 0, "", "without a value"),
        ("off.json", 0, "", "turned off in .gitattributes"),
        ("chosen/right.json", 0, "", "valid"),
        ("chosen/gaps.yaml", 0, "Of 3 documents, 1 is empty", "valid"),
        ("implied.yaml", 0, "", "valid for an implied schema"),
    ],
)
def test_check_when_a_file_has_a_result_then_only_a_certain_error_fails(
    name: str,
    exit_code: int,
    shown: str,
    counted_as: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert check_files([name]) == exit_code

    *problems, count = capsys.readouterr().out.splitlines()
    assert count == f"1 file: 1 {counted_as}."
    assert bool(problems) == bool(shown)
    assert all(line.startswith((f"{name}: ", "  ")) for line in problems)
    assert shown in "\n".join(problems)


def test_check_when_a_format_is_turned_off_then_passes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MCP_CONFIG_FORMATS", "json,toml")

    assert check_files(["broken.yaml"]) == 0
    assert capsys.readouterr().out == "1 file: 1 turned off by MCP_CONFIG_FORMATS.\n"


def test_check_when_the_program_is_missing_then_says_so_once_and_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(core, "CORE_PATH", Path("no program"))

    assert check_files(["off.json", "chosen/right.json", "plain.toml"]) == 1
    problem, count = capsys.readouterr().out.splitlines()
    assert problem.startswith("This package has no program that reads files for")
    assert "for a 64-bit Python" in problem
    assert "only at the commit of a release" in problem
    # A hook has another version than its release, so the person would change a right `rev`
    assert __version__ not in problem
    assert count == (
        "3 files: 1 turned off in .gitattributes, 2 not checked without jyt-core."
    )


def test_check_when_the_program_gives_no_answer_then_each_check_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Python is the program here. It runs the file with the name of the first argument."""
    Path("check").touch()
    monkeypatch.setattr(core, "CORE_PATH", Path(sys.executable))
    why = "jyt-core ended without an error and gave no answer."
    path = Path("plain.toml").absolute()

    assert check_files(["plain.toml", "nofile.json"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"plain.toml: {why}",
        f"nofile.json: File not found: {path.with_name('nofile.json')}",
        "2 files: 1 could not be checked, 1 could not be read.",
    ]
    told = check_changed_files(str(path.parent), file_path=str(path))
    assert f"{path}: could not be checked: {why}" in told
    with pytest.raises(ToolError, match=why):
        data_schema("validate", file_path=str(path))


def test_check_when_one_of_several_files_is_wrong_then_fails_and_counts_all(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert check_files(["chosen/wrong.json", "chosen/right.json", "off.json"]) == 1
    assert capsys.readouterr().out.endswith(
        "3 files: 1 invalid, 1 valid, 1 turned off in .gitattributes.\n"
    )


def test_check_when_a_list_of_schemas_is_gone_then_says_that_schemas_can_be_missing(
    manager: SchemaManager, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    manager.catalog_path.unlink()
    mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ConnectError("offline")
    )

    assert check_files(["plain.toml", "implied.yaml"]) == 0
    missing = f"so some can be missing: {SCHEMA_STORE_CATALOG_URL}: offline\n"
    assert capsys.readouterr().out.count(missing) == 1


@pytest.mark.skipif(sys.platform != "linux", reason="other systems refuse the name")
def test_check_when_a_name_is_not_utf8_then_the_next_file_is_still_checked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = os.fsdecode(b"\xff.json")
    Path(name).write_text("{", "utf-8")

    assert check_files([name, "broken.yaml"]) == 1
    assert "2 files: 2 cannot be parsed." in capsys.readouterr().out
