"""Tests for the note about comments and trailing commas in a ``.json`` file."""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from pathlib import Path

COMMENTS = '{\n  "url": "https://a//b",\n  // why\n  "mode": "fast"\n}\n'
COMMAS = '{\n  "mode": "fast",\n  "ports": [1, 2,]\n}\n'
BOTH = '{\n  "mode": "fast",\n  // why\n  "ports": [1, 2,],\n}\n'
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"mode": {"enum": ["fast", "slow"]}},
}


@pytest.fixture(autouse=True)
def empty_schema_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the schemas that one test downloads away from the next test."""
    monkeypatch.setattr(schema_manager, "cache_dir", tmp_path / "schema-cache")


def git(folder: Path, *args: str) -> None:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run(
        ["git", *settings, *args],
        cwd=folder,
        env={**os.environ, "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"},
        check=True,
        capture_output=True,
    )


def commit(folder: Path) -> None:
    git(folder, "add", "-A", "-f")
    git(folder, "commit", "-qm", "x", "--no-gpg-sign")


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def validate(path: Path, schema: Any = None) -> dict[str, Any]:
    """Check a file, against a schema file if one is given, and return the response."""
    schema_path = None
    if schema is not None:
        schema_file = write(path.parent, "rules.json", json.dumps(schema))
        schema_path = str(schema_file)
    result: dict[str, Any] = data_schema("validate", str(path), schema_path=schema_path)
    return result


def report(result: str) -> str:
    return json.loads(result)["hookSpecificOutput"]["additionalContext"]


def test_validate_when_the_file_has_comments_then_names_the_line_and_the_choices(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", COMMENTS)

    note = validate(path)["note"]

    assert note == (
        f"`{path}` has comments (first on line 3). The JSON standard has none, so "
        "whether this file can be read depends on the program. Make the choice "
        "explicit: rename the file to `.jsonc`; or take the comments out."
    )


def test_validate_when_the_file_has_trailing_commas_then_says_so(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", COMMAS)

    note = validate(path)["note"]

    assert "has trailing commas (first on line 3)." in note
    assert "take the trailing commas out." in note
    assert "comments" not in note.replace("trailing commas", "")


def test_validate_when_the_file_has_both_then_sends_one_note(tmp_path: Path) -> None:
    path = write(tmp_path, "app.json", BOTH)

    note = validate(path)["note"]

    assert (
        "has comments (first on line 3) and trailing commas (first on line 4)." in note
    )
    assert "take the comments and trailing commas out." in note


def test_validate_when_the_file_fits_its_schema_then_it_stays_valid(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", COMMENTS)

    result = validate(path, SCHEMA)

    assert result["schema_check"] == "valid"
    assert "has comments" in result["note"]


@pytest.mark.parametrize(
    "text",
    [
        '{"url": "https://a//b", "note": "a,}"}',
        '{"both": "/* no */", "list": [1, 2]}',
        '{"a": 1}\n',
    ],
)
def test_validate_when_json_holds_none_of_them_then_says_nothing(
    tmp_path: Path, text: str
) -> None:
    path = write(tmp_path, "app.json", text)

    assert "note" not in validate(path)


def test_validate_when_the_name_ends_in_jsonc_then_says_nothing(tmp_path: Path) -> None:
    path = write(tmp_path, "app.jsonc", BOTH)

    assert "note" not in validate(path)


def test_validate_when_the_file_does_not_parse_then_sends_no_note(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", '{\n  // why\n  "mode": \n}\n')

    result = validate(path)

    assert result["parses"] is False
    assert "note" not in result


@pytest.mark.parametrize(
    ("allows", "text"),
    [
        ({"allowComments": True}, COMMENTS),
        ({"allowTrailingCommas": True}, COMMAS),
        ({"allowsTrailingCommas": True}, COMMAS),
        ({"allOf": [{"allowComments": True}]}, COMMENTS),
        ({"allOf": [{"allOf": [{"allowTrailingCommas": True}]}]}, COMMAS),
    ],
)
def test_validate_when_the_schema_allows_them_then_says_nothing(
    tmp_path: Path, allows: dict[str, Any], text: str
) -> None:
    path = write(tmp_path, "app.json", text)

    assert "note" not in validate(path, SCHEMA | allows)


def test_validate_when_the_schema_allows_one_of_them_then_names_the_other(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", BOTH)

    note = validate(path, SCHEMA | {"allowComments": True})["note"]

    assert "has trailing commas (first on line 4)." in note


def test_validate_when_the_schema_turns_them_off_again_then_says_so(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", COMMENTS)
    allows = {"allOf": [{"allowComments": False}, {"allowComments": True}]}

    assert "has comments" in validate(path, SCHEMA | allows)["note"]


def test_validate_when_the_file_is_in_a_repository_then_names_the_line_to_add(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q", ".")
    path = write(tmp_path, "web/app.json", COMMENTS)

    note = validate(path)["note"]

    assert (
        "to record that the comments are intended, add "
        "`web/app.json linguist-language=JSON-with-Comments` to `.gitattributes`, "
        "which turns this note off; or rename the file to `.jsonc`; "
        "or take the comments out." in note
    )


@pytest.mark.parametrize(
    "name", ["app.json", "my web/app.json", "[id]/app.json", "a [1]/é #1.json"]
)
def test_validate_when_the_suggested_line_is_added_then_only_that_file_is_quiet(
    tmp_path: Path, name: str
) -> None:
    git(tmp_path, "init", "-q")
    path = write(tmp_path, name, COMMENTS)
    other = write(tmp_path, f"i/{path.name}", COMMENTS)
    line = re.findall(r"add `(.+?)` to", validate(path)["note"])[0]

    write(tmp_path, ".gitattributes", f"{line}\n")

    assert "note" not in validate(path)
    assert "note" in validate(other)


@pytest.mark.parametrize(
    "language", ["JSON-with-Comments", "json-with-comments", "jsonc", "JSONC"]
)
def test_validate_when_gitattributes_gives_it_that_language_then_says_nothing(
    tmp_path: Path, language: str
) -> None:
    git(tmp_path, "init", "-q", ".")
    write(tmp_path, ".gitattributes", f"web/app.json linguist-language={language}\n")
    path = write(tmp_path, "web/app.json", BOTH)

    assert "note" not in validate(path)


@pytest.mark.parametrize("language", ["JavaScript", "set"])
def test_validate_when_gitattributes_gives_it_another_language_then_says_so(
    tmp_path: Path, language: str
) -> None:
    git(tmp_path, "init", "-q", ".")
    line = "web/app.json linguist-language"
    text = f"{line}\n" if language == "set" else f"{line}={language}\n"
    write(tmp_path, ".gitattributes", text)
    path = write(tmp_path, "web/app.json", COMMENTS)

    assert "has comments" in validate(path)["note"]


def test_check_when_an_edit_brought_the_first_comment_then_reports_it(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q", ".")
    path = write(tmp_path, "app.json", '{"mode": "fast"}\n')
    commit(tmp_path)
    path.write_text(COMMENTS, encoding="utf-8")

    found = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert f"{path} has comments (first on line 3)." in found


def test_check_when_the_last_commit_had_comments_too_then_says_nothing(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q", ".")
    path = write(tmp_path, "app.json", COMMENTS)
    commit(tmp_path)
    path.write_text(COMMENTS.replace("fast", "slow"), encoding="utf-8")

    assert check_changed_files(str(tmp_path), file_path=str(path)) == "{}"


def test_check_when_the_commit_had_only_comments_then_names_the_new_comma(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q", ".")
    path = write(tmp_path, "app.json", COMMENTS)
    commit(tmp_path)
    path.write_text(BOTH, encoding="utf-8")

    found = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert "has trailing commas (first on line 4)." in found
    assert "comments (first" not in found


def test_check_when_an_edit_leaves_the_comment_then_does_not_remind_of_it(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q", ".")
    path = write(tmp_path, "app.json", '{"mode": "fast"}\n')
    commit(tmp_path)
    path.write_text(COMMENTS, encoding="utf-8")
    check_changed_files(str(tmp_path), file_path=str(path))
    path.write_text(COMMENTS.replace("fast", "slow"), encoding="utf-8")

    assert check_changed_files(str(tmp_path), file_path=str(path)) == "{}"


def test_check_when_the_file_is_outside_a_repository_then_leaves_out_that_choice(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", COMMENTS)

    found = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert ".gitattributes" not in found
    assert "Make the choice explicit: rename the file to `.jsonc`;" in found


def test_validate_when_the_file_has_carriage_returns_then_counts_its_lines(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "app.json", COMMENTS.replace("\n", "\r\n"))

    assert "has comments (first on line 3)." in validate(path)["note"]
