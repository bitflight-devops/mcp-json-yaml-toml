"""Tests for the note about comments and trailing commas in a ``.json`` file."""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("empty_schema_store")

COMMENTS = '{\n  "url": "https://a//b",\n  // why\n  "mode": "fast"\n}\n'
COMMAS = '{\n  "mode": "fast",\n  "ports": [1, 2,]\n}\n'
REPEATED_KEY = ".mode is there twice in one object: see line 2."
BOTH = '{\n  "mode": "fast",\n  // why\n  "ports": [1, 2,],\n}\n'
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"mode": {"enum": ["fast", "slow"]}},
}


@pytest.fixture(autouse=True)
def empty_schema_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def link_to(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("This account cannot create links")


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def validate(path: Path, schema: Any = None) -> dict[str, Any]:
    schema_path = None
    if schema is not None:
        schema_file = write(path.parent, "rules.json", json.dumps(schema))
        schema_path = str(schema_file)
    result: dict[str, Any] = data_schema("validate", str(path), schema_path=schema_path)
    return result


def report(result: str) -> str:
    return json.loads(result)["hookSpecificOutput"]["additionalContext"]


def edit(path: Path, text: str) -> str:
    """Write a file and get what the check after that edit says, or nothing."""
    path.write_text(text, encoding="utf-8")
    result = check_changed_files(str(path.parent), file_path=str(path))
    return "" if result == "{}" else report(result)


@pytest.fixture
def committed(tmp_path: Path) -> Callable[[str], Path]:
    """Start a repository with one file in it."""

    def make(text: str) -> Path:
        git(tmp_path, "init", "-q", ".")
        path = write(tmp_path, "app.json", text)
        commit(tmp_path)
        return path

    return make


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
    ("value", "result"),
    [("1100000000000000001", "valid"), ("1100000000000000002", "invalid")],
)
def test_validate_when_a_long_id_stands_by_a_comment_then_it_is_exact(
    tmp_path: Path, value: str, result: str
) -> None:
    path = write(tmp_path, "app.json", f'{{\n  // why\n  "id": {value}\n}}\n')

    checked = validate(path, {"properties": {"id": {"const": 1100000000000000001}}})

    assert checked["schema_check"] == result
    assert "has comments (first on line 2)." in checked["note"]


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


@pytest.mark.parametrize("options", [True, 5])
def test_schema_when_all_of_is_not_a_list_then_says_that_the_schema_is_invalid(
    tmp_path: Path, options: Any
) -> None:
    schema = write(tmp_path, "rules.json", json.dumps({"allOf": options}))
    text = f'{{\n  // why\n  "$schema": "{schema.as_uri()}"\n}}\n'
    path = write(tmp_path, "app.json", text)

    result = validate(path)

    assert result["schema_check"] == "not checked"
    assert ".allOf is" in result["schema_message"]
    assert ".allOf is" in edit(path, text)


def test_validate_when_the_file_is_in_a_repository_then_names_the_line_to_add(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q", ".")
    path = write(tmp_path, "web/app.json", COMMENTS)

    note = validate(path)["note"]

    assert (
        "to record that the comments are intended, add "
        "`web/app.json linguist-language=JSON-with-Comments` to "
        f"`{tmp_path / '.gitattributes'}`, which turns this note off; or rename the file to `.jsonc`; "
        "or take the comments out." in note
    )


@pytest.mark.parametrize(
    "name",
    [
        "app.json",
        "my web/app.json",
        "[id]/app.json",
        "a [1]/é #1.json",
        "#d/app.json",
        "!d/app.json",
        "!my web/app.json",
        pytest.param(
            '"q"/app.json',
            marks=pytest.mark.skipif(os.name == "nt", reason="not a name on Windows"),
        ),
    ],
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

    assert (
        "change the `linguist-language` that `.gitattributes` gives the file to "
        "`JSON-with-Comments`, which turns this note off" in validate(path)["note"]
    )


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


@pytest.mark.parametrize(
    "second",
    [
        COMMENTS.replace("{", '{\n  "z": 0,', 1),
        COMMENTS.replace("{", "{ // first", 1),
        COMMENTS.replace("}", "  // last\n}"),
    ],
    ids=["moved", "added before it", "added after it"],
)
def test_check_when_the_note_was_sent_then_more_edits_do_not_send_it_again(
    committed: Callable[[str], Path], second: str
) -> None:
    path = committed('{"mode": "fast"}\n')

    assert "has comments" in edit(path, COMMENTS)
    assert not edit(path, second)


def test_check_when_another_fault_comes_and_goes_then_the_note_is_not_sent_again(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    schema = write(tmp_path, "rules.json", json.dumps(SCHEMA)).as_uri()
    text = f'{{\n  "$schema": "{schema}",\n  // why\n  "mode": "fast"\n}}\n'
    path = committed('{"mode": "fast"}\n')

    assert "has comments" in edit(path, text)
    for changed in ('"turbo"', "", '"slow"'):
        assert "has comments" not in edit(path, text.replace('"fast"', changed))


def test_check_when_the_faults_fill_the_report_then_the_note_is_still_whole(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    names = {f"{'long' * 100}{number}": {"type": "string"} for number in range(20)}
    schema = write(tmp_path, "rules.json", json.dumps({"properties": names})).as_uri()
    values = json.dumps({"$schema": schema} | dict.fromkeys(names, 1))
    path = committed('{"mode": "fast"}\n')

    found = edit(path, f"// why\n{values}\n")

    assert "more faults are not listed.\n" in found
    assert found.endswith("or take the comments out.")


def test_check_when_a_later_edit_brings_commas_then_names_only_those(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"mode": "fast"}\n')
    edit(path, COMMENTS)

    found = edit(path, BOTH)

    assert "has trailing commas (first on line 4)." in found
    assert "comments (first" not in found


def test_check_when_the_comments_went_and_came_back_then_says_so_again(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"mode": "fast"}\n')
    edit(path, COMMENTS)

    assert not edit(path, '{"mode": "slow"}\n')
    assert "has comments" in edit(path, COMMENTS)


def test_check_when_the_edit_with_the_comment_broke_the_file_then_the_repair_names_it(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"mode": "fast"}\n')

    assert "cannot be read" in edit(path, COMMENTS.replace('"fast"', ""))
    assert "has comments" in edit(path, COMMENTS)


def test_check_when_an_edit_repeats_a_key_then_says_so_once(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"mode": "fast"}\n')
    twice = '{"mode": "fast",\n"mode": "slow"}\n'

    assert edit(path, twice) == f"{path}: {REPEATED_KEY}"
    assert not edit(path, twice.replace("fast", "slow"))
    assert not edit(path, '{"mode": "fast"}\n')
    assert edit(path, twice) == f"{path}: {REPEATED_KEY}"


N_TWICE = '{"n": 1, "n": 2}'
TWICE = "is there twice in one object: see line"
NO_SECONDS = "TOML 1.1 allows a time without seconds, and TOML 1.0 does not: line"
NOT_INDENTED = (
    "Not indented enough for YAML 1.2, so some programs refuse the file: line"
)


@pytest.mark.parametrize(
    ("name", "first", "then", "told"),
    [
        pytest.param(
            "a.json",
            '{"n": 1, "n": 2, "m": 1}',
            '{"n": 1, "m": 1,\n"m": 2}',
            [f".m {TWICE} 2."],
            id="another-key",
        ),
        pytest.param(
            "a.json",
            '{"n": 1, "n": 2, "m": 1}',
            '{"n": 1, "n": 2, "m": 1,\n"m": 2}',
            [f".m {TWICE} 2."],
            id="one-more-key",
        ),
        pytest.param(
            "a.json",
            '{"n": 1, "n": 2, "m": 1, "m": 2}',
            '{"n": 1, "m": 1, "m": 2}',
            [],
            id="one-key-less",
        ),
        pytest.param("a.json", N_TWICE, f"\n\n{N_TWICE}", [], id="key-moved"),
        pytest.param(
            "a.json",
            f"[{N_TWICE}]",
            f"[{N_TWICE},\n{N_TWICE}]",
            [f".[0].n {TWICE} 1.", f".[1].n {TWICE} 2."],
            id="the-key-in-one-more-item",
        ),
        pytest.param(
            "a.toml", "a = [07:32]\n", "a = [1, 08:45]\n", [], id="another-time-there"
        ),
        pytest.param(
            "a.toml",
            'a = "\\e[0m"\n',
            'a = "\\e[1m, \\e[0m"\n',
            [],
            id="another-text-there",
        ),
        pytest.param(
            "a.yaml", "a: [1,\n2]\n", "a: [1,\n3]\n", [], id="another-value-there"
        ),
        pytest.param(
            "a.yaml",
            "a: [1,\n2]\n",
            "a: [1,\n2]\nb: [1,\n2]\n",
            [f"{NOT_INDENTED} 2, 4."],
            id="under-another-key",
        ),
        pytest.param(
            "a.toml",
            "a = {b = 07:32, c = 1}\n",
            "a = {b = 07:32, c = 07:45}\n",
            [f"{NO_SECONDS} 1."],
            id="one-more-in-the-line",
        ),
        pytest.param(
            "a.toml",
            "a = 07:32\n",
            "a = 1\nb = 07:45\n",
            [f"{NO_SECONDS} 2."],
            id="another-line",
        ),
        pytest.param(
            "a.toml",
            "a = 07:32\n",
            "a = 07:32\nb = 07:45\n",
            [f"{NO_SECONDS} 1, 2."],
            id="one-more-line",
        ),
        pytest.param(
            "a.toml",
            "a = 07:32\nb = 07:45\n",
            "\n\nb = 07:45\n",
            [],
            id="one-line-less",
        ),
        pytest.param(
            "a.yaml",
            "{{ a }}: 1\n",
            "{{ b }}: 1\n{{ c }}: 1\n",
            [],
            id="sentence-without-a-line",
        ),
    ],
)
def test_check_when_a_note_is_about_something_else_then_only_that_one_is_told(
    tmp_path: Path, name: str, first: str, then: str, told: list[str]
) -> None:
    path = tmp_path / name

    assert edit(path, first)
    assert edit(path, then).splitlines() == [f"{path}: {text}" for text in told]


def test_check_when_the_last_commit_had_a_key_twice_then_says_nothing(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"mode": "fast", "mode": "slow"}\n')

    assert not edit(path, '{"mode": "fast",\n"mode": "slow", "a": 1}\n')


def test_check_when_the_last_commit_had_a_value_on_each_line_then_says_so_once(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"a": 1}\n{"a": 2}\n')

    told = edit(path, '{"a": 1}\n{"a": 2}\n{"a": 3}\n')

    assert told.startswith(f"{path}: Line 2 has another JSON value after the first")
    assert not edit(path, '{"a": 1}\n{"a": 4}\n')


def test_check_when_an_edit_brings_a_comma_and_a_wrong_value_then_names_both(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    schema = write(tmp_path, "rules.json", json.dumps(SCHEMA)).as_uri()
    path = committed('{"mode": "fast"}\n')

    found = edit(path, f'{{\n  "$schema": "{schema}",\n  "mode": "turbo",\n}}\n')

    assert '.mode is "turbo", and the schema takes "fast" or "slow".' in found
    assert "has trailing commas (first on line 3)." in found


def test_check_when_the_last_commit_did_not_parse_then_new_ones_are_named(
    committed: Callable[[str], Path],
) -> None:
    path = committed('{"url": "https://a//b", "mode": }\n')

    assert "has comments (first on line 3)." in edit(path, COMMENTS)


@pytest.mark.e2e
def test_check_when_the_file_is_a_link_then_the_suggested_line_turns_the_note_off(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    path = committed('{"mode": "fast"}\n')
    link = tmp_path / "link.json"
    link_to(link, path)
    line = re.findall(r"add `(.+?)` to", edit(link, COMMENTS))[0]
    edit(link, '{"mode": "fast"}\n')

    write(tmp_path, ".gitattributes", f"{line}\n")

    assert not edit(link, COMMENTS)


@pytest.mark.e2e
def test_check_when_an_edit_uses_another_name_for_the_file_then_says_nothing(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    path = committed('{"mode": "fast"}\n')
    link = tmp_path / "link.json"
    link_to(link, path)

    assert "has comments" in edit(link, COMMENTS)
    assert not edit(path, COMMENTS)


@pytest.mark.parametrize("name", ["big.yaml", "big.toml"])
def test_file_when_it_is_too_large_to_read_then_nobody_says_that_it_parses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    path = write(tmp_path, name, "a: [")
    with path.open("r+b") as file:
        file.truncate(2**28 + 1)
    note = "The file was not read: it has more than 268435456 bytes."

    validated = validate(path)
    with_schema = validate(path, SCHEMA)
    status = check_files([str(path)])

    for reply in (validated, with_schema):
        assert "parses" not in reply
        assert (reply["schema_check"], reply["note"]) == ("not checked", note)
    assert validated["schema_message"].startswith(
        "The file was not read, so it is not known whether it names a schema. "
        "No other schema was found.\n"
    )
    assert status == 0
    assert capsys.readouterr().out == f"{path}: {note}\n1 file: 1 not checked.\n"


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("name", "text"), [("app.jsonc", COMMENTS), ("app.jsonl", '{"a": 1}\n{"a": 2}\n')]
)
def test_file_when_a_link_has_another_ending_then_each_check_goes_by_the_real_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str, text: str
) -> None:
    link = tmp_path / "link.json"
    link_to(link, write(tmp_path, name, "{}"))

    told = edit(link, text)
    validated = validate(link)
    check_files([str(link)])

    assert not told
    assert validated["parses"]
    assert "note" not in validated
    assert capsys.readouterr().out == "1 file: 1 without a schema.\n"


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("name", "target"),
    [
        ("settings.json", "settings.json.local"),
        ("notes.txt", "app.json"),
        ("app.JSON", "App.Json"),
    ],
)
@pytest.mark.parametrize(
    "named", [("file_path", "{}"), ("command", "@@:open {}\n")], ids=["edit", "patch"]
)
def test_file_when_one_ending_of_a_link_is_known_then_each_check_goes_by_that_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    target: str,
    named: tuple[str, str],
) -> None:
    link = tmp_path / name
    link_to(link, write(tmp_path / "real", target, '{"mode": }'))
    fault = "Line 1 cannot be read: expected a value, at column 10."
    argument, form = named

    told = report(check_changed_files(str(tmp_path), **{argument: form.format(name)}))
    validated = validate(link)
    status = check_files([str(link)])

    assert told.startswith(f"{link}: {fault}")
    assert validated["parse_error"] == fault
    assert status == 1
    assert fault in capsys.readouterr().out


@pytest.mark.e2e
def test_check_when_a_patch_names_a_file_and_a_link_to_it_then_reports_once(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    path = committed('{"mode": "fast"}\n')
    link = tmp_path / "link.json"
    link_to(link, path)
    path.write_text('{"mode": ', encoding="utf-8")
    patch = f"*** Update File: {path.name}\n*** Update File: {link.name}"

    first = report(check_changed_files(str(tmp_path), command=patch))

    assert path.name in first
    assert link.name in first
    assert check_changed_files(str(tmp_path), command=patch) == "{}"


@pytest.mark.e2e
def test_check_when_a_link_replaced_the_file_then_old_errors_are_not_blamed(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    rules = write(tmp_path, "rules.json", json.dumps(SCHEMA))
    text = json.dumps({"$schema": rules.as_uri(), "mode": "turbo"})
    path = committed(text)
    moved = tmp_path / "shared.json"
    path.rename(moved)
    link_to(path, moved)

    assert not edit(path, text.replace("}", ', "port": 1}'))


@pytest.mark.e2e
def test_check_when_the_file_behind_a_link_had_comments_then_says_nothing(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    path = committed(COMMENTS)
    link = tmp_path / "link.json"
    link_to(link, path)
    commit(tmp_path)

    assert not edit(link, COMMENTS.replace("fast", "slow"))


@pytest.mark.skipif(os.name == "nt", reason="the program is a shell script")
def test_note_when_a_repository_names_a_program_to_watch_files_then_does_not_run_it(
    committed: Callable[[str], Path], tmp_path: Path
) -> None:
    """Git runs the fsmonitor setting when it reads its index."""
    path = committed('{"mode": "fast"}\n')
    ran = tmp_path / "ran"
    program = write(tmp_path, "watch", f"#!/bin/sh\necho > '{ran}'\n")
    program.chmod(0o755)
    git(tmp_path, "config", "core.fsmonitor", str(program))

    assert "has comments" in edit(path, COMMENTS)
    assert ".gitattributes" in validate(path)["note"]
    assert not ran.exists()


def test_validate_when_the_server_inherits_another_repository_then_ignores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        git(tmp_path / name, "init", "-q")
    write(tmp_path, "a/.gitattributes", "* linguist-language=jsonc\n")
    path = write(tmp_path, "b/app.json", COMMENTS)

    monkeypatch.setenv("GIT_DIR", str(tmp_path / "a/.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "a"))

    assert "has comments" in validate(path)["note"]


def test_check_when_the_server_inherits_the_repository_of_the_file_then_uses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Some keep their home folder in a repository that only these variables name."""
    home = tmp_path / "home"
    path = write(home, "app.json", COMMENTS)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "dotfiles"))
    monkeypatch.setenv("GIT_WORK_TREE", str(home))
    git(home, "init", "-q")
    commit(home)

    assert not edit(path, COMMENTS.replace("fast", "slow"))


def test_check_when_a_hook_names_the_repository_then_compares_the_right_file(
    committed: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = committed(COMMENTS)
    new = write(tmp_path, f"sub/{path.name}", "{}")

    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))

    assert "has comments" in edit(new, COMMENTS)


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
