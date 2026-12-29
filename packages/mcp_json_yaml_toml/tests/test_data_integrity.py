"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import json
import re
import tomllib
from contextlib import nullcontext
from typing import TYPE_CHECKING, Literal

import pytest
import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import load_documents
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.server import (
    data,
    data_convert,
    data_diff,
    data_merge,
    data_query,
    data_schema,
)

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path

LONGER_THAN_ONE_ARGUMENT = "v" * 200_000
TOO_DEEP = 1_000_000


@pytest.mark.integration
def test_data_query_when_json_expression_has_many_objects_then_returns_all(
    tmp_path: Path,
) -> None:
    """yq prints several results over many lines, and each must be returned."""
    source = tmp_path / "source.json"
    source.write_text('{"items": [{"a": 1}, {"b": {"c": 2}}]}', encoding="utf-8")

    assert data_query(str(source), ".items[]").result == [{"a": 1}, {"b": {"c": 2}}]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content", "expression", "unrelated"),
    [
        ("source.json", '{"env": "ok"}', ".env", '{"token": "unrelated"}'),
        ("source.yaml", "env: ok\n", ".env", "token: unrelated\n"),
        ("source.yaml", "env: ok\n", "[.env] | .[0]", "token: unrelated\n"),
        ("source.toml", 'env = "ok"\n', ".env", 'token = "unrelated"\n'),
        # yq cannot read a TOML date, so the server passes this file through stdin
        ("source.toml", 'env = "ok"\nd = 2020-01-02\n', ".env", "token: unrelated\n"),
    ],
)
def test_data_query_when_a_file_has_the_name_of_the_expression_then_ignores_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    content: str,
    expression: str,
    unrelated: str,
) -> None:
    """A query reads only the file that the caller names."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    working_directory = tmp_path / "working"
    working_directory.mkdir()
    (working_directory / expression).write_text(unrelated, encoding="utf-8")
    monkeypatch.chdir(working_directory)

    result = data_query(str(source), expression, output_format=FormatType.JSON).result

    assert result == "ok"


@pytest.mark.integration
def test_data_query_when_path_is_a_folder_then_fails(tmp_path: Path) -> None:
    """A query on a folder fails, even if the query is empty."""
    folder = tmp_path / "folder.yaml"
    folder.mkdir()

    with pytest.raises(ToolError, match=r"folder\.yaml"):
        data_query(str(folder), "")


@pytest.mark.integration
def test_data_query_when_expression_is_a_yq_option_then_leaves_file_unchanged(
    tmp_path: Path,
) -> None:
    """A query never writes, even if its expression is an option of yq."""
    source = tmp_path / "source.yaml"
    source.write_text("a:   1\n", encoding="utf-8")

    with pytest.raises(ToolError):
        data_query(str(source), "-i")

    assert source.read_text(encoding="utf-8") == "a:   1\n"


@pytest.mark.integration
def test_data_diff_when_later_yaml_document_differs_then_reports_change(
    tmp_path: Path,
) -> None:
    """Every document of a multi-document file is compared."""
    first = tmp_path / "first.yaml"
    first.write_text("a: 1\n---\nb: {c: 2}\n", encoding="utf-8")
    second = tmp_path / "second.yaml"
    second.write_text("a: 1\n---\nb: {c: 3}\n", encoding="utf-8")

    result = data_diff(str(first), str(second))

    assert result.has_differences is True
    assert result.statistics == {"values_changed": 1}


@pytest.mark.integration
def test_data_convert_when_many_yaml_documents_to_json_then_raises(
    tmp_path: Path,
) -> None:
    """Several documents do not make a valid JSON file."""
    source = tmp_path / "source.yaml"
    source.write_text("a: 1\n---\nb: 2\n", encoding="utf-8")

    with pytest.raises(ToolError, match="2 YAML documents"):
        data_convert(str(source), "json")


@pytest.mark.integration
def test_data_set_when_yaml_has_comments_then_keeps_them(tmp_path: Path) -> None:
    """Duplicate structures are not worth losing the comments of a file."""
    source = tmp_path / "source.yaml"
    source.write_text(
        "# Nightly jobs\n"
        "defaults: &defaults {cpu: 1, memory: 2, disk: 3}\n"
        "build: *defaults\n"
        "test: {cpu: 1, memory: 2, disk: 3} # keep in sync\n",
        encoding="utf-8",
    )

    data(str(source), "set", key_path="extra", value="1")

    content = source.read_text(encoding="utf-8")
    assert "# Nightly jobs" in content
    assert "# keep in sync" in content


@pytest.mark.integration
@pytest.mark.parametrize(
    "content",
    [
        'schedule: "*/5 * * * *"\na: {x: 1, y: 2, z: 3}\nb: {x: 1, y: 2, z: 3}\n',
        "base: &base {x: 1, y: 2, z: 3}\nweb:\n  <<: *base\napi:\n  <<: *base\n",
    ],
    ids=["asterisk-in-string", "merge-keys"],
)
def test_data_set_when_yaml_rewrite_would_change_style_then_leaves_rest_alone(
    tmp_path: Path, content: str
) -> None:
    """Only the edited key changes in files that anchors cannot improve safely."""
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    data(str(source), "set", key_path="extra", value="1")

    assert source.read_text(encoding="utf-8") == f"{content}extra: 1\n"


KEY_PATH_FORMATS = ["json", "yaml", "toml"]
WRITERS = {"json": json.dumps, "yaml": json.dumps, "toml": tomlkit.dumps}


def write_document(folder: Path, suffix: str, document: dict[str, object]) -> Path:
    """Create a file with the same data in any format."""
    source = folder / f"source.{suffix}"
    source.write_text(WRITERS[suffix](document), encoding="utf-8")
    return source


def fails_if(is_error: bool) -> AbstractContextManager[object]:
    """Expect a tool error, or none."""
    return pytest.raises(ToolError) if is_error else nullcontext()


def read_document(source: Path) -> object:
    """Read the only document of a file."""
    (document,) = load_documents(source, FormatType(source.suffix.removeprefix(".")))
    return document


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("port", {"port": 9, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        (".port", {"port": 9, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        ("'port'", {"port": 9, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        ("n[1]", {"port": 1, "n": [1, 9], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        ("n[-1]", {"port": 1, "n": [1, 9], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        ("n[2]", {"port": 1, "n": [1, 2, 9], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        ("n.2", {"port": 1, "n": [1, 2, 9], "a.b": {"0": 1}, "s": [{"x": 1}]}),
        ("s[0].x", {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 9}]}),
        ("s.0.x", {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 9}]}),
        (".s.[0].x", {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 9}]}),
        ("s[-1].x", {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 9}]}),
        ("s.00.x", {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 9}]}),
        ('"a.b".0', {"port": 1, "n": [1, 2], "a.b": {"0": 9}, "s": [{"x": 1}]}),
        ('["a.b"].0', {"port": 1, "n": [1, 2], "a.b": {"0": 9}, "s": [{"x": 1}]}),
        ("['a.b']['0']", {"port": 1, "n": [1, 2], "a.b": {"0": 9}, "s": [{"x": 1}]}),
        (
            "new.x.y",
            {
                "port": 1,
                "n": [1, 2],
                "a.b": {"0": 1},
                "s": [{"x": 1}],
                "new": {"x": {"y": 9}},
            },
        ),
        (
            "new.0[0].x",
            {
                "port": 1,
                "n": [1, 2],
                "a.b": {"0": 1},
                "s": [{"x": 1}],
                "new": {"0": [{"x": 9}]},
            },
        ),
        (
            "s[1].x",
            {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 1}, {"x": 9}]},
        ),
    ],
)
def test_data_set_when_path_is_valid_then_every_format_edits_the_same_value(
    tmp_path: Path, suffix: str, key_path: str, expected: dict[str, object]
) -> None:
    """One key path means the same in JSON, YAML, and TOML."""
    source = write_document(
        tmp_path, suffix, {"port": 1, "n": [1, 2], "a.b": {"0": 1}, "s": [{"x": 1}]}
    )

    data(str(source), "set", key_path=key_path, value="9")

    assert read_document(source) == expected


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("port", {"n": [1, 2, 3], "a.b": {"0": 1, "x": 1}}),
        ("n[1]", {"port": 1, "n": [1, 3], "a.b": {"0": 1, "x": 1}}),
        ("n.1", {"port": 1, "n": [1, 3], "a.b": {"0": 1, "x": 1}}),
        ("n[-1]", {"port": 1, "n": [1, 2], "a.b": {"0": 1, "x": 1}}),
        ("'a.b'.0", {"port": 1, "n": [1, 2, 3], "a.b": {"x": 1}}),
        ('["a.b"]', {"port": 1, "n": [1, 2, 3]}),
    ],
)
def test_data_delete_when_path_exists_then_every_format_deletes_the_same_value(
    tmp_path: Path, suffix: str, key_path: str, expected: dict[str, object]
) -> None:
    """A delete removes one key or one list item, and nothing else."""
    source = write_document(
        tmp_path, suffix, {"port": 1, "n": [1, 2, 3], "a.b": {"0": 1, "x": 1}}
    )

    data(str(source), "delete", key_path=key_path)

    assert read_document(source) == expected


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("operations", "key_path"),
    [
        pytest.param(["set", "delete"], "", id="empty"),
        pytest.param(["set", "delete"], ".", id="whole-file"),
        pytest.param(["set", "delete"], ".a | .b", id="pipe"),
        pytest.param(["set", "delete"], ".n[]", id="every-item"),
        pytest.param(["set", "delete"], "a.b, n", id="two-paths"),
        pytest.param(["set", "delete"], "*", id="bare-wildcard"),
        pytest.param(["set", "delete"], "n[0", id="open-bracket"),
        pytest.param(["set", "delete"], "a..b", id="two-dots"),
        pytest.param(["set", "delete"], "a.", id="dot-at-the-end"),
        pytest.param(["set", "delete"], "n.x", id="key-on-a-list"),
        pytest.param(["set", "delete"], "n.-1", id="signed-key-on-a-list"),
        pytest.param(["set", "delete"], "a[0]", id="index-on-a-mapping"),
        pytest.param(["set", "delete"], "a.b.c", id="key-on-a-value"),
        pytest.param(["set", "delete"], "a.b.c.d", id="path-through-a-value"),
        pytest.param(["set", "delete"], "n[0][0]", id="index-on-a-value"),
        pytest.param(["set", "delete"], "n[7]", id="past-the-end"),
        pytest.param(["set", "delete"], "n[3]", id="one-item-gap"),
        pytest.param(["set", "delete"], "n.3", id="one-item-gap-as-key"),
        pytest.param(["set", "delete"], "n[-3]", id="before-the-start"),
        pytest.param(["set", "delete"], "new[1]", id="gap-in-a-new-list"),
        pytest.param(["set", "delete"], "new.x[-1]", id="end-of-a-new-list"),
        pytest.param(["delete"], "n[2]", id="delete-next-item"),
        pytest.param(["delete"], "missing", id="delete-missing"),
        pytest.param(["delete"], "missing.key", id="delete-in-missing"),
        pytest.param(["delete"], "a.missing", id="delete-missing-in-mapping"),
    ],
)
def test_data_edit_when_path_leads_nowhere_then_fails_and_keeps_the_file(
    tmp_path: Path,
    suffix: str,
    operations: list[Literal["set", "delete"]],
    key_path: str,
) -> None:
    """No edit reports success unless it changed the value at the path."""
    source = write_document(tmp_path, suffix, {"a": {"b": 1}, "n": [1, 2]})
    content = source.read_bytes()

    for operation in operations:
        with pytest.raises(ToolError):
            data(str(source), operation, key_path=key_path, value="9")

    assert source.read_bytes() == content


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize("operation", ["get", "set", "delete"])
def test_data_when_path_is_a_yq_expression_then_error_names_data_query(
    tmp_path: Path, suffix: str, operation: Literal["get", "set", "delete"]
) -> None:
    """The error tells an agent which tool takes the expression."""
    source = write_document(tmp_path, suffix, {"a": {"b": 1}})

    with pytest.raises(ToolError, match="data_query"):
        data(str(source), operation, key_path=".a | .b", value="9")


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("", {"a": {"b*": 2, "b": 1}, "n": [3, 4]}),
        (".", {"a": {"b*": 2, "b": 1}, "n": [3, 4]}),
        ("a.b", 1),
        ('.a["b"]', 1),
        ('a["b*"]', 2),
        ("n[1]", 4),
        ("n.0", 3),
        ("missing", None),
        ("missing.key", None),
        ("n[7]", None),
        ('a["c*"]', None),
    ],
)
def test_data_get_when_path_is_valid_then_every_format_returns_the_same_value(
    tmp_path: Path, suffix: str, key_path: str, expected: object
) -> None:
    """Reads follow the rules of edits, but a missing key is not an error."""
    # In TOML, yq would store the value of "b*" in "b" if "b" came first
    source = write_document(tmp_path, suffix, {"a": {"b*": 2, "b": 1}, "n": [3, 4]})

    response = data(str(source), "get", key_path=key_path, output_format="json")

    assert response["result"] == expected


@pytest.mark.integration
def test_data_get_keys_when_path_is_a_yq_expression_then_fails(tmp_path: Path) -> None:
    """The outline takes the same key paths as other reads."""
    source = write_document(tmp_path, "json", {"a": {"b": 1}})

    response = data(str(source), "get", key_path="a", return_type="keys")

    assert response["result"].startswith(".a  object, 1x")
    with pytest.raises(ToolError, match="data_query"):
        data(str(source), "get", key_path="a | keys", return_type="keys")


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("operation", "key_path", "expected"),
    [
        ("set", 'x["a*"].q', {"x": {"a1": 1, "a*": {"q": 9}, "a?": 3}, "y": {"b1": 4}}),
        ("set", 'x["a?"]', {"x": {"a1": 1, "a*": {"q": 2}, "a?": 9}, "y": {"b1": 4}}),
        ("set", "x['a*']", {"x": {"a1": 1, "a*": 9, "a?": 3}, "y": {"b1": 4}}),
        (
            "set",
            'y["b*"]',
            {"x": {"a1": 1, "a*": {"q": 2}, "a?": 3}, "y": {"b1": 4, "b*": 9}},
        ),
        (
            "set",
            'y["b?"]["*"][0]',
            {"x": {"a1": 1, "a*": {"q": 2}, "a?": 3}, "y": {"b1": 4, "b?": {"*": [9]}}},
        ),
        ("delete", 'x["a*"]', {"x": {"a1": 1, "a?": 3}, "y": {"b1": 4}}),
        ("delete", 'x["a*"].q', {"x": {"a1": 1, "a*": {}, "a?": 3}, "y": {"b1": 4}}),
    ],
)
def test_data_edit_when_key_has_a_wildcard_then_other_keys_stay(
    tmp_path: Path,
    suffix: str,
    operation: Literal["set", "delete"],
    key_path: str,
    expected: dict[str, object],
) -> None:
    """yq reads "*" and "?" in a key as wildcards, but a key path is literal."""
    source = write_document(
        tmp_path, suffix, {"x": {"a1": 1, "a*": {"q": 2}, "a?": 3}, "y": {"b1": 4}}
    )

    data(str(source), operation, key_path=key_path, value="9")

    assert read_document(source) == expected


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
def test_data_delete_when_only_a_wildcard_matches_then_fails(
    tmp_path: Path, suffix: str
) -> None:
    """A missing key is missing, even if yq finds others in its place."""
    source = write_document(tmp_path, suffix, {"a1": 1})

    with pytest.raises(ToolError):
        data(str(source), "delete", key_path='"a*"')

    assert read_document(source) == {"a1": 1}


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    "name",
    [
        "",
        "a b.c",
        'say "hi"',
        "it's",
        "a\\b",
        "a\\\\b",
        "a\\n",
        "a\\(1 + 1)",
        "a\\\\(1 + 1)",
        "a\\\\\\(1 + 1)*",
        "tab\t line\n return\r",
        "\x00\x01\x0b\x1f\x7f",
        "é*",
        "${HOME}",
        "[0]",
        "a | b",
    ],
)
def test_data_edit_when_key_has_special_characters_then_uses_exactly_that_key(
    tmp_path: Path, suffix: str, name: str
) -> None:
    """A quoted key is never unescaped twice, and never evaluated."""
    source = write_document(tmp_path, suffix, {"a": 1})
    key_path = json.dumps(name)

    data(str(source), "set", key_path=f"[{key_path}].x", value="9")
    created = read_document(source)
    response = data(str(source), "get", key_path=f"{key_path}.x", output_format="json")
    data(str(source), "delete", key_path=key_path)

    assert created == {"a": 1, name: {"x": 9}}
    assert response["result"] == 9
    assert read_document(source) == {"a": 1}


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    "text",
    [
        r"\\server\share",
        r"^\\d+$",
        r"\(1 + 1)",
        r"\\(1 + 1)",
        r"\\(strenv(PATH))",
        "\x00\x1b[0m\x7f",
        'tab\t "line"\n return\r end\\',
        "5e-05",
    ],
)
def test_data_set_when_text_has_special_characters_then_stores_exactly_that_text(
    tmp_path: Path, suffix: str, text: str
) -> None:
    """Text in a value or in its keys is never unescaped twice, and never evaluated."""
    source = write_document(tmp_path, suffix, {"a": 1})

    data(str(source), "set", key_path="a", value=text, value_type="string")
    data(str(source), "set", key_path="b", value=json.dumps({text: [text, 1.5]}))

    assert read_document(source) == {"a": text, "b": {text: [text, 1.5]}}


@pytest.mark.integration
@pytest.mark.parametrize("suffix", ["json", "yaml"])
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("a.b", {"a": {"b": 9}}),
        ("a.0", {"a": {"0": 9}}),
        ("a[0].b", {"a": [{"b": 9}]}),
        ("a[1]", None),
    ],
)
def test_data_set_when_path_goes_through_null_then_creates_a_container(
    tmp_path: Path, suffix: str, key_path: str, expected: dict[str, object] | None
) -> None:
    """Null becomes the mapping or the list that the next part needs."""
    source = write_document(tmp_path, suffix, {"a": None})

    with fails_if(expected is None):
        data(str(source), "set", key_path=key_path, value="9")

    assert read_document(source) == (expected or {"a": None})


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("a.json", "", '{\n  "a": {\n    "b": 9\n  }\n}\n'),
        ("a.yaml", "", "a:\n  b: 9\n"),
        ("a.yaml", "# only a comment\n", "# only a comment\na:\n  b: 9\n"),
        ("a.toml", "", "[a]\nb = 9\n"),
    ],
)
def test_data_set_when_file_is_empty_then_creates_the_path(
    tmp_path: Path, name: str, content: str, expected: str
) -> None:
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")

    data(str(source), "set", key_path="a.b", value="9")

    assert source.read_text(encoding="utf-8") == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("operation", "content", "key_path", "expected"),
    [
        pytest.param(
            "set",
            "k: &k {a1: 1} # c\nx: *k\n",
            'x["a*"]',
            "k: &k {a1: 1, a*: 9} # c\nx: *k\n",
            id="new-wildcard-key-through-an-alias",
        ),
        pytest.param(
            "set",
            "k: &k {a: 1} # c\nx: *k\n",
            "x.a",
            "k: &k {a: 9} # c\nx: *k\n",
            id="value-through-an-alias",
        ),
        pytest.param(
            "set", "k: &k 1\nx: *k\n", "x.a", None, id="value-in-an-alias-to-a-value"
        ),
        pytest.param(
            "delete", "k: &k {a: 1}\nx: *k\n", "k", None, id="anchor-that-is-in-use"
        ),
        pytest.param(
            "delete", "- &k {a: 1}\n- *k\n", "[0]", None, id="item-that-is-in-use"
        ),
        pytest.param(
            "set",
            "o: {k: &k {a: 1}}\nx: *k\n",
            "o",
            None,
            id="mapping-with-an-anchor-that-is-in-use",
        ),
        pytest.param(
            "delete", "k: &k {a: 1}\nx: *k\n", "x", "k: &k {a: 1}\n", id="alias"
        ),
        pytest.param(
            "set",
            "k: &k {a: 1}\nx:\n  <<: *k\n  b: 2 # c\n",
            'x["*"]',
            "k: &k {a: 1}\nx:\n  <<: *k\n  b: 2 # c\n  '*': 9\n",
            id="new-key-beside-a-merge-key",
        ),
        pytest.param(
            "set",
            "k: &k {a: 1}\nx:\n  <<: *k\n  a: 2\n",
            "x.a",
            "k: &k {a: 1}\nx:\n  <<: *k\n  a: 9\n",
            id="key-that-replaces-a-merged-one",
        ),
        pytest.param(
            "set", "k: &k {a: 1}\nx:\n  <<: *k\n", 'x["<<"]', None, id="set-merge-key"
        ),
        pytest.param(
            "set", "k: &k {a: 1}\nx:\n  <<: *k\n", "x.<<.a", None, id="in-merge-key"
        ),
        pytest.param(
            "delete",
            "k: &k {a: 1}\nx:\n  <<: *k\n",
            'x["<<"]',
            None,
            id="delete-merge-key",
        ),
        pytest.param("set", '"<<": {a: 1}\n', '"<<".a', None, id="quoted-merge-key"),
        pytest.param(
            "set",
            "# top\na: # why\n  b: .inf # x\n1: {c: .nan}\n",
            "a.c",
            "# top\na: # why\n  b: .inf # x\n  c: 9\n1: {c: .nan}\n",
            id="values-that-json-cannot-hold",
        ),
        pytest.param(
            "set", "1: {c: 1}\n", "1.c", "1: {c: 9}\n", id="key-that-is-a-number"
        ),
        pytest.param(
            "set",
            "? [x]\n: 2\n",
            '""',
            '? [x]\n: 2\n"": 9\n',
            id="empty-key-beside-a-list-as-key",
        ),
        pytest.param(
            "delete", "? [x]\n: 2\n", '""', None, id="no-empty-key-but-a-list-as-key"
        ),
        pytest.param(
            "set",
            "- {a: .inf}\n- {a: 1}\n",
            "[-1].a",
            "- {a: .inf}\n- {a: 9}\n",
            id="last-item-after-one-that-json-cannot-hold",
        ),
        pytest.param("set", "5\n", "a", None, id="file-is-one-value"),
        pytest.param("set", "- 1\n", "[1]", "- 1\n- 9\n", id="file-is-a-list"),
    ],
)
def test_data_edit_when_yaml_has_its_own_features_then_changes_only_the_path(
    tmp_path: Path,
    operation: Literal["set", "delete"],
    content: str,
    key_path: str,
    expected: str | None,
) -> None:
    """Aliases, merge keys, comments, and unusual keys follow the same rules."""
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    with fails_if(expected is None):
        data(str(source), operation, key_path=key_path, value="9")

    assert source.read_text(encoding="utf-8") == (expected or content)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("operation", "key_path", "document_index", "expected"),
    [
        ("set", "c", None, "a: 1\nc: 9\n---\na: {b: 2}\nc: 9\n---\nn: [3]\nc: 9\n"),
        ("set", "c", 2, "a: 1\n---\na: {b: 2}\n---\nn: [3]\nc: 9\n"),
        ("set", '"a*"', 0, "a: 1\na*: 9\n---\na: {b: 2}\n---\nn: [3]\n"),
        ("set", "a.b", 1, "a: 1\n---\na: {b: 9}\n---\nn: [3]\n"),
        ("set", "a.b", None, None),
        ("set", "a.b", 0, None),
        ("set", "n[1]", None, None),
        ("delete", "a", None, "{}\n---\n{}\n---\nn: [3]\n"),
        ("delete", "a.b", None, "a: 1\n---\na: {}\n---\nn: [3]\n"),
        ("delete", "n[-1]", 2, "a: 1\n---\na: {b: 2}\n---\nn: []\n"),
        ("delete", "a.b", 0, None),
        ("delete", "n", 1, None),
        ("delete", "missing", None, None),
    ],
)
def test_data_edit_when_yaml_has_many_documents_then_follows_each_document(
    tmp_path: Path,
    operation: Literal["set", "delete"],
    key_path: str,
    document_index: int | None,
    expected: str | None,
) -> None:
    """A set must work in every document, and a delete in one of them at least."""
    content = "a: 1\n---\na: {b: 2}\n---\nn: [3]\n"
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    with fails_if(expected is None):
        data(
            str(source),
            operation,
            key_path=key_path,
            value="9",
            document_index=document_index,
        )

    assert source.read_text(encoding="utf-8") == (expected or content)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("suffix", "expected"),
    [
        ("json", f'{{"a": 1, "big": "{LONGER_THAN_ONE_ARGUMENT}"}}'),
        ("yaml", f'{{"a": 1, big: {LONGER_THAN_ONE_ARGUMENT}}}\n'),
    ],
    ids=["json", "yaml"],
)
def test_data_set_when_value_exceeds_argument_limit_then_writes_it(
    tmp_path: Path, suffix: str, expected: str
) -> None:
    """Values larger than the operating system's argument limit are written."""
    source = tmp_path / f"source.{suffix}"
    source.write_text('{"a": 1}', encoding="utf-8")

    data(
        str(source),
        "set",
        key_path="big",
        value=LONGER_THAN_ONE_ARGUMENT,
        value_type="string",
    )

    assert source.read_text(encoding="utf-8") == expected


@pytest.mark.integration
def test_data_merge_when_overlay_exceeds_argument_limit_then_merges(
    tmp_path: Path,
) -> None:
    """Large files can be merged."""
    base = tmp_path / "base.json"
    base.write_text('{"a": {"x": 1, "y": [1, 2]}}', encoding="utf-8")
    overlay = tmp_path / "overlay.json"
    overlay.write_text(
        json.dumps({"a": {"y": [3]}, "big": LONGER_THAN_ONE_ARGUMENT}), encoding="utf-8"
    )

    result = data_merge(str(base), str(overlay)).result

    assert json.loads(str(result)) == {
        "a": {"x": 1, "y": [3]},
        "big": LONGER_THAN_ONE_ARGUMENT,
    }


@pytest.mark.integration
def test_data_merge_when_toml_then_keeps_value_types(tmp_path: Path) -> None:
    """Dates and floats of both files keep their types."""
    base = tmp_path / "base.toml"
    base.write_text("released = 2024-01-01\n[a]\nratio = 1.0\n", encoding="utf-8")
    overlay = tmp_path / "overlay.toml"
    overlay.write_text("[a]\nstarted = 07:32:00\nn = 2\n", encoding="utf-8")

    result = data_merge(str(base), str(overlay)).result

    assert tomllib.loads(str(result)) == tomllib.loads(
        "released = 2024-01-01\n[a]\nratio = 1.0\nstarted = 07:32:00\nn = 2\n"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("list.json", "[]", "mapping at the top level"),
        ("documents.yaml", "a: 1\n---\nb: 2\n", "2 documents"),
    ],
)
def test_data_merge_when_file_is_not_one_mapping_then_raises(
    tmp_path: Path, name: str, content: str, message: str
) -> None:
    """Content that cannot be merged is an error instead of being dropped."""
    base = tmp_path / name
    base.write_text(content, encoding="utf-8")
    overlay = tmp_path / "overlay.json"
    overlay.write_text('{"q": 1}', encoding="utf-8")

    with pytest.raises(ToolError, match=message):
        data_merge(str(base), str(overlay))


TAGGED_YAML = (
    "base: &base {x: 1, y: 2, z: 3}\n"
    "copy: *base\n"
    "id: !Ref Name\n"
    "args: !Join [a, !Sub part]\n"
    "when: !If {n: !Num 5}\n"
)
UNTAGGED = {
    "base": {"x": 1, "y": 2, "z": 3},
    "copy": {"x": 1, "y": 2, "z": 3},
    "id": "Name",
    "args": ["a", "part"],
    "when": {"n": 5},
}


@pytest.fixture
def tagged_yaml(tmp_path: Path) -> Path:
    """Create a YAML file with application tags, as CloudFormation uses."""
    source = tmp_path / "tagged-values.yaml"
    source.write_text(TAGGED_YAML, encoding="utf-8")
    return source


@pytest.mark.integration
def test_convert_when_yaml_has_custom_tags_then_keeps_values(tagged_yaml: Path) -> None:
    """JSON and TOML have no tags, so only the values carry over."""
    as_json = data_convert(str(tagged_yaml), "json").result
    as_toml = data_convert(str(tagged_yaml), "toml").result

    assert json.loads(str(as_json)) == UNTAGGED
    assert tomllib.loads(str(as_toml)) == UNTAGGED


@pytest.mark.integration
def test_data_merge_when_yaml_has_custom_tags_then_merges_values(
    tagged_yaml: Path, tmp_path: Path
) -> None:
    """Custom tags do not stop a merge."""
    overlay = tmp_path / "overlay.json"
    overlay.write_text('{"id": "Other"}', encoding="utf-8")

    result = data_merge(str(tagged_yaml), str(overlay), output_format="json").result

    assert json.loads(str(result)) == {**UNTAGGED, "id": "Other"}


@pytest.mark.integration
def test_data_set_when_yaml_has_custom_tags_then_changes_only_that_key(
    tagged_yaml: Path,
) -> None:
    """Tags carry meaning, so an edit must leave them in place."""
    data(str(tagged_yaml), "set", key_path="extra", value="1")

    assert tagged_yaml.read_text(encoding="utf-8") == f"{TAGGED_YAML}extra: 1\n"


@pytest.mark.integration
def test_validate_and_select_document_when_yaml_has_custom_tags_then_succeed(
    tagged_yaml: Path, tmp_path: Path
) -> None:
    """Tagged files can be validated and read by document index."""
    schema = tmp_path / "rules.json"
    schema.write_text(
        '{"properties": {"when": {"properties": {"n": {"type": "integer"}}}}}',
        encoding="utf-8",
    )

    validation = data_schema("validate", str(tagged_yaml), schema_path=str(schema))
    selected = data_query(
        str(tagged_yaml), ".args[1]", output_format=FormatType.JSON, document_index=0
    )

    assert validation["overall_valid"] is True
    assert selected.result == "part"


@pytest.mark.integration
@pytest.mark.parametrize("output_format", ["json", "toml"])
@pytest.mark.parametrize("yaml_first", [True, False])
@pytest.mark.parametrize("key", ["1", "true", "null", "2024-01-01T10:00:00Z"])
def test_data_merge_when_yaml_key_is_not_a_string_then_matches_json_key(
    tmp_path: Path, key: str, yaml_first: bool, output_format: Literal["json", "toml"]
) -> None:
    """The same key in YAML and JSON is merged, whatever its YAML type."""
    yaml_file = tmp_path / "a.yaml"
    yaml_file.write_text(f"{key}: {{a: 1}}\n", encoding="utf-8")
    json_file = tmp_path / "b.json"
    json_file.write_text(json.dumps({key: {"b": 2}}), encoding="utf-8")
    files = [str(yaml_file), str(json_file)]

    result = data_merge(
        *(files if yaml_first else reversed(files)), output_format=output_format
    ).result

    parse = json.loads if output_format == "json" else tomllib.loads
    assert parse(str(result)) == {key: {"a": 1, "b": 2}}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "output_format", "expected"),
    [
        ("t: 2024-01-01T10:00:00Z\n", "json", '{\n  "t": "2024-01-01T10:00:00Z"\n}\n'),
        ("t: 2024-01-01T10:00:00Z\n", "yaml", "t: 2024-01-01T10:00:00Z\n"),
        ("t: |\n  if x:\n    y\n", "yaml", "t: |\n  if x:\n    y\n"),
        ("a: &x [1]\nb: *x\n", "yaml", "a:\n  - 1\nb:\n  - 1\n"),
        ("t: !!binary aGk=\n", "json", '{\n  "t": "aGk="\n}\n'),
        ("t: !!binary 1234\n", "json", '{\n  "t": "1234"\n}\n'),
    ],
    ids=[
        "utc-json",
        "utc-yaml",
        "block-text",
        "repeated-value",
        "binary",
        "binary-digits",
    ],
)
def test_data_merge_when_writing_values_then_uses_standard_form(
    tmp_path: Path, content: str, output_format: Literal["json", "yaml"], expected: str
) -> None:
    """Merging does not change how a value is written."""
    base = tmp_path / "base.json"
    base.write_text("{}", encoding="utf-8")
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text(content, encoding="utf-8")

    result = data_merge(str(base), str(overlay), output_format=output_format).result

    assert result == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    "text", ["a\r\nb", "a\n\x01", " a\nb", "a \nb", "\n\na", "a\n\n", "\ufeffa\nb"]
)
def test_data_merge_when_text_does_not_fit_a_block_then_keeps_it_exact(
    tmp_path: Path, text: str
) -> None:
    """YAML blocks cannot hold every character, so other quoting is used."""
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"t": text}), encoding="utf-8")
    overlay = tmp_path / "overlay.json"
    overlay.write_text("{}", encoding="utf-8")
    merged = tmp_path / "merged.yaml"

    data_merge(str(base), str(overlay), output_format="yaml", output_file=str(merged))

    assert json.loads(str(data_convert(str(merged), "json").result)) == {"t": text}


@pytest.mark.integration
@pytest.mark.parametrize(
    "content",
    [
        "1: &shared {a: 1, b: 2, c: 3}\n2: *shared\n",
        'x: &x {a: 2024-01-01, b: 2, c: 3}\ny: *x\nz: {a: "2024-01-01", b: 2, c: 3}\n',
        "x: &x {a: .nan, b: 2, c: 3}\ny: *x\nz: {a: null, b: 2, c: 3}\n",
        "x: &x {a: 1}\ny: *x\nx: 2\n",
        "a: &a [1, *a]\n",
    ],
    ids=["integer-keys", "date-and-text", "nan-and-null", "duplicate-key", "recursive"],
)
def test_data_set_when_anchors_need_no_change_then_leaves_them(
    tmp_path: Path, content: str
) -> None:
    """Only equal values are shared, and anchors already in use keep their names."""
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    data(str(source), "set", key_path="new", value="1", value_type="number")

    assert source.read_text(encoding="utf-8") == f"{content}new: 1\n"


@pytest.mark.integration
def test_data_merge_when_keys_are_equal_only_in_python_then_keeps_both(
    tmp_path: Path,
) -> None:
    """Python treats 1 and True as one key, but YAML does not."""
    base = tmp_path / "base.yaml"
    base.write_text("true: base\n", encoding="utf-8")
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text("1: overlay\n", encoding="utf-8")

    result = data_merge(str(base), str(overlay), output_format="json").result

    assert json.loads(str(result)) == {"true": "base", "1": "overlay"}


@pytest.mark.integration
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("operation", ["set", "delete"])
@pytest.mark.parametrize(
    ("name", "content", "after_delete"),
    [
        ("a.yaml", "# top\n# more\nport: 1 # x\nhost: a\n", "# top\n# more\nhost: a\n"),
        (
            "a.toml",
            "# top\n# more\nport = 1 # x\nhost = 1\n",
            "# top\n# more\nhost = 1\n",
        ),
        (
            "nested.yaml",
            "port: 1\n# database\ndb:\n  # primary\n  host: a\n",
            "# database\ndb:\n  # primary\n  host: a\n",
        ),
        ("a.json", '{\n  "port": 1,\n  "host": 1\n}\n', '{\n  "host": 1\n}\n'),
    ],
)
def test_edit_when_file_has_line_endings_then_keeps_them(
    tmp_path: Path,
    name: str,
    content: str,
    after_delete: str,
    operation: Literal["set", "delete"],
    newline: str,
) -> None:
    """An edit gives the same bytes on every system, without extra lines."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8", newline=newline)
    value = "2" if operation == "set" else None
    expected = content.replace("1", "2", 1) if operation == "set" else after_delete

    data(str(source), operation, key_path="port", value=value)

    assert source.read_bytes() == expected.replace("\n", newline).encode()


@pytest.mark.integration
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_edit_when_second_document_starts_with_comment_then_comment_stays(
    tmp_path: Path, newline: str
) -> None:
    """A comment does not move to the document before it."""
    source = tmp_path / "a.yaml"
    source.write_text(
        "a: 1\n---\n# second\nport: 1\n", encoding="utf-8", newline=newline
    )

    data(str(source), "set", key_path="port", value="2", document_index=1)

    expected = "a: 1\n---\n# second\nport: 2\n"
    assert source.read_bytes() == expected.replace("\n", newline).encode()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"# top\r\na: 1\nb: 2\n", b"# top\na: 9\nb: 2\n"),
        (b"# top\na: 1\r\nb: 2\r\n", b"# top\r\na: 9\r\nb: 2\r\n"),
    ],
    ids=["mostly-lf", "mostly-crlf"],
)
def test_edit_when_line_endings_are_mixed_then_uses_the_most_common(
    tmp_path: Path, content: bytes, expected: bytes
) -> None:
    """One odd line does not change the ending of every other line."""
    source = tmp_path / "a.yaml"
    source.write_bytes(content)

    data(str(source), "set", key_path="a", value="9")

    assert source.read_bytes() == expected


@pytest.mark.integration
def test_set_when_comment_has_a_lone_carriage_return_then_keeps_it(
    tmp_path: Path,
) -> None:
    """The rest of the comment does not become a key."""
    source = tmp_path / "a.yaml"
    source.write_bytes(b"# old\rdebug: true\nport: 1\n")

    data(str(source), "set", key_path="port", value="2")

    assert source.read_bytes() == b"# old\rdebug: true\nport: 2\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content"), [("source.yaml", "keep: 1\n"), ("source.toml", "keep = 1\n")]
)
def test_data_set_when_integer_is_over_64_bits_then_keeps_the_file(
    tmp_path: Path, name: str, content: str
) -> None:
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")

    with pytest.raises(ToolError):
        data(str(source), "set", key_path="v", value=str(2**64))

    assert source.read_text(encoding="utf-8") == content


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content"),
    [("source.json", '{"keep": 1}\n'), ("source.toml", "keep = 1\n")],
)
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("[NaN]", id="nan"),
        pytest.param("[-Infinity]", id="infinity"),
        pytest.param("1e400", id="float-overflow"),
        pytest.param("1" * 5000, id="integer-over-python-limit"),
        pytest.param(r'{"\udc80": 1}', id="unpaired-surrogate"),
        pytest.param("[" * 301 + "]" * 301, id="too-deep-list"),
        pytest.param('{"a":' * 301 + "1" + "}" * 301, id="too-deep-mapping"),
        pytest.param("[[]," * 301 + "1" + "]" * 301, id="too-deep-after-a-sibling"),
        pytest.param("[" * TOO_DEEP + "]" * TOO_DEEP, id="too-deep-to-parse"),
    ],
)
def test_data_set_when_value_cannot_be_stored_exactly_then_keeps_the_file(
    tmp_path: Path, name: str, content: str, value: str
) -> None:
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")

    with pytest.raises(ToolError):
        data(str(source), "set", key_path="v", value=value)

    assert source.read_text(encoding="utf-8") == content


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("source.json", '{"v": 1}\n'),
        ("source.yaml", "v: 1\n"),
        ("source.toml", "v = 1\n"),
    ],
)
def test_data_set_when_value_is_as_deep_as_allowed_then_stores_it(
    tmp_path: Path, name: str, content: str
) -> None:
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")

    data(str(source), "set", key_path="v", value="[" * 300 + "]" * 300)

    stored = source.read_text(encoding="utf-8")
    assert stored.count("[") + stored.count("- ") == 300


@pytest.mark.integration
def test_data_set_when_typed_number_is_too_large_then_keeps_the_file(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.json"
    source.write_text('{"v": 1}\n', encoding="utf-8")

    with pytest.raises(ToolError, match="Invalid number value"):
        data(str(source), "set", key_path="v", value="1e400", value_type="number")

    assert source.read_text(encoding="utf-8") == '{"v": 1}\n'


@pytest.mark.integration
def test_data_set_when_yaml_number_is_small_then_writes_a_decimal_point(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("rate: 1\n", encoding="utf-8")

    data(
        str(source),
        "set",
        key_path="rate",
        value=r'[0.00005, -1.5e-5, "5e-05", "\" 5e-05"]',
    )

    assert source.read_text(encoding="utf-8") == (
        'rate:\n  - 0.00005\n  - -0.000015\n  - "5e-05"\n  - \'" 5e-05\'\n'
    )


@pytest.mark.integration
def test_data_query_when_json_is_paged_then_text_is_indented_and_unescaped(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"city": "Zürich", "pad": "x" * 20_000}), "utf-8")

    page = data_query(str(source), ".").result

    assert page.startswith('{\n  "city": "Zürich",\n  "pad": "xxx')


def test_dump_json_when_data_is_too_deep_then_raises_value_error() -> None:
    deep: list[object] = []
    for _ in range(TOO_DEEP):
        deep = [deep]

    with pytest.raises(ValueError, match="too deep"):
        dump_json(deep)


@pytest.mark.parametrize(
    ("before", "key_path", "after"),
    [
        pytest.param(
            "codes:\n  404: a # x\n  # note\n  500: b\n",
            "codes.404",
            "codes:\n  # note\n  500: b\n",
            id="number",
        ),
        pytest.param("0x10: a\nb: 1\n", "0x10", "b: 1\n", id="hexadecimal"),
        pytest.param("404: {500: a, b: 1}\n", "404.500", "404: {b: 1}\n", id="nested"),
    ],
)
def test_data_delete_when_yaml_key_is_a_number_then_deletes_it(
    tmp_path: Path, before: str, key_path: str, after: str
) -> None:
    """A YAML key that is a number without quotes can be deleted."""
    file = tmp_path / "config.yaml"
    file.write_text(before, encoding="utf-8")

    data(str(file), "delete", key_path=key_path)

    assert file.read_text(encoding="utf-8") == after


@pytest.mark.parametrize("operation", ["set", "delete"])
@pytest.mark.parametrize(
    ("before", "key_path", "named_key"),
    [
        pytest.param(
            "x: &k foo\nm:\n  *k :\n    bar: 1\n    z: 2\n",
            "m.foo.bar",
            "foo",
            id="child-of-alias-key",
        ),
        pytest.param(
            "x: &k foo\nm:\n  *k : a\n", "m.foo", "foo", id="alias-key-itself"
        ),
        pytest.param(
            "x: &k foo\n*k :\n  bar: 1\n", "foo.bar", "foo", id="root-alias-key"
        ),
        pytest.param(
            "- &k foo\n- *k :\n    bar: 1\n",
            "[1].foo.bar",
            "foo",
            id="alias-key-in-list",
        ),
        pytest.param(
            "x: &k foo\nm: {*k: {bar: 1}}\n",
            "m.foo.bar",
            "foo",
            id="flow-mapping-alias-key",
        ),
        pytest.param(
            "n: &n foo\nbase: &base\n  *n :\n    bar: 1\nm: *base\n",
            "m.foo.bar",
            "foo",
            id="alias-key-through-alias-value",
        ),
        pytest.param(
            "n: &n foo\nbase: &base\n  *n :\n    bar: 1\nm:\n  <<: *base\n",
            "m.foo.bar",
            "foo",
            id="alias-key-through-merge-key",
        ),
        pytest.param(
            "x: &foo foo\nm:\n  *foo :\n    bar: 1\n",
            "m.foo.bar",
            "foo",
            id="anchor-name-matches-value",
        ),
        pytest.param(
            "x: &k 404\nm:\n  *k :\n    bar: 1\n",
            "m.404.bar",
            "404",
            id="numeric-alias-key",
        ),
        pytest.param(
            'x: &k "a*"\nm:\n  *k :\n    bar: 1\n',
            'm["a*"].bar',
            "a*",
            id="wildcard-alias-key",
        ),
        pytest.param(
            'x: &k ""\nm:\n  *k :\n    bar: 1\n', 'm[""].bar', "", id="empty-alias-key"
        ),
        pytest.param(
            "x: &k foo\nm:\n  k: 2\n  *k : 1\n",
            "m.k",
            "k",
            id="sibling-named-like-anchor",
        ),
    ],
)
def test_data_edit_when_path_hits_yaml_alias_key_then_refuses_and_keeps_file(
    tmp_path: Path,
    operation: Literal["set", "delete"],
    before: str,
    key_path: str,
    named_key: str,
) -> None:
    """Edits through or on a YAML alias key fail naming the key instead of corrupting the file."""
    file = tmp_path / "config.yaml"
    file.write_text(before, encoding="utf-8")

    with pytest.raises(ToolError, match=f"'{re.escape(named_key)}'.*alias"):
        data(str(file), operation, key_path=key_path, value="5")

    assert file.read_text(encoding="utf-8") == before


def test_data_set_when_new_key_matches_alias_anchor_name_then_refuses(
    tmp_path: Path,
) -> None:
    """Setting a key named after an alias key's anchor would overwrite that alias in yq."""
    file = tmp_path / "config.yaml"
    before = "x: &k foo\na: &a [1, 2]\nm:\n  *k :\n    bar: 1\n  *a : 2\n"
    file.write_text(before, encoding="utf-8")

    for key_path, anchor in [("m.k", "k"), ("m.a", "a")]:
        with pytest.raises(ToolError, match=f"'{anchor}'.*alias"):
            data(str(file), "set", key_path=key_path, value="9")

    assert file.read_text(encoding="utf-8") == before


def test_data_edit_when_collection_alias_key_is_sibling_then_empty_key_is_unaffected(
    tmp_path: Path,
) -> None:
    """A list alias key is not mistaken for an empty string key."""
    file = tmp_path / "config.yaml"
    before = "a: &a [1, 2]\nm:\n  *a : 1\n"
    file.write_text(before, encoding="utf-8")

    with pytest.raises(ToolError, match="not found"):
        data(str(file), "delete", key_path='m[""]')

    data(str(file), "set", key_path='m[""]', value="9")

    assert file.read_text(encoding="utf-8") == 'a: &a [1, 2]\nm:\n  *a : 1\n  "": 9\n'


@pytest.mark.parametrize("operation", ["set", "delete"])
def test_data_dry_run_when_path_hits_yaml_alias_key_then_refuses(
    tmp_path: Path, operation: Literal["set", "delete"]
) -> None:
    """Dry runs refuse alias-key edits just like real edits."""
    file = tmp_path / "config.yaml"
    before = "x: &k foo\nm:\n  *k :\n    bar: 1\n"
    file.write_text(before, encoding="utf-8")

    with pytest.raises(ToolError, match=r"'foo'.*alias"):
        data(str(file), operation, key_path="m.foo.bar", value="5", dry_run=True)

    assert file.read_text(encoding="utf-8") == before


def test_data_delete_when_key_only_matches_alias_anchor_name_then_reports_not_found(
    tmp_path: Path,
) -> None:
    """Deleting an anchor's name fails as missing when the mapping has no such key."""
    file = tmp_path / "config.yaml"
    before = "x: &k foo\nm:\n  *k :\n    bar: 1\n"
    file.write_text(before, encoding="utf-8")

    with pytest.raises(ToolError, match="not found"):
        data(str(file), "delete", key_path="m.k")

    assert file.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    ("operation", "before", "key_path", "after"),
    [
        pytest.param(
            "set",
            "x: &k foo\nm:\n  *k : 1\n  other: 2\n",
            "m.other",
            "x: &k foo\nm:\n  *k : 1\n  other: 9\n",
            id="set-sibling-of-alias-key",
        ),
        pytest.param(
            "delete",
            "x: &k foo\nm:\n  *k : 1\n  other: 2\n",
            "m.other",
            "x: &k foo\nm:\n  *k : 1\n",
            id="delete-sibling-of-alias-key",
        ),
        pytest.param(
            "set",
            "m:\n  &k foo:\n    bar: 1\nother: *k\n",
            "m.foo.bar",
            "m:\n  &k foo:\n    bar: 9\nother: *k\n",
            id="anchored-key-not-alias",
        ),
        pytest.param(
            "set",
            "x: &k foo\nm:\n  *k : &sub\n    bar: 1\nother: *sub\n",
            "other.bar",
            "x: &k foo\nm:\n  *k : &sub\n    bar: 9\nother: *sub\n",
            id="anchored-value-under-alias-key-via-other-path",
        ),
        pytest.param(
            "set",
            "n: &n foo\nbase: &base\n  *n :\n    bar: 1\nm:\n  <<: *base\n  foo:\n    bar: 2\n",
            "m.foo.bar",
            "n: &n foo\nbase: &base\n  *n :\n    bar: 1\nm:\n  <<: *base\n  foo:\n    bar: 9\n",
            id="literal-key-overriding-merged-alias-key",
        ),
    ],
)
def test_data_edit_when_yaml_has_alias_key_off_path_then_edits_target(
    tmp_path: Path,
    operation: Literal["set", "delete"],
    before: str,
    key_path: str,
    after: str,
) -> None:
    """An alias key elsewhere in the file does not block edits to normal keys."""
    file = tmp_path / "config.yaml"
    file.write_text(before, encoding="utf-8")

    data(str(file), operation, key_path=key_path, value="9")

    assert file.read_text(encoding="utf-8") == after


@pytest.mark.parametrize("operation", ["set", "delete"])
@pytest.mark.parametrize(
    ("document_index", "expected"),
    [
        pytest.param(
            0,
            {
                "set": "m:\n  foo:\n    bar: 9\n---\nx: &k foo\nm:\n  *k :\n    bar: 1\n",
                "delete": "m:\n  foo: {}\n---\nx: &k foo\nm:\n  *k :\n    bar: 1\n",
            },
            id="doc-without-alias-key",
        ),
        pytest.param(1, None, id="doc-with-alias-key"),
        pytest.param(None, None, id="all-docs"),
    ],
)
def test_data_edit_when_later_yaml_document_has_alias_key_then_respects_document_index(
    tmp_path: Path,
    operation: Literal["set", "delete"],
    document_index: int | None,
    expected: dict[str, str] | None,
) -> None:
    """Multi-document edits fail if any selected document goes through an alias key."""
    file = tmp_path / "config.yaml"
    before = "m:\n  foo:\n    bar: 1\n---\nx: &k foo\nm:\n  *k :\n    bar: 1\n"
    file.write_text(before, encoding="utf-8")

    with fails_if(expected is None):
        data(
            str(file),
            operation,
            key_path="m.foo.bar",
            value="9",
            document_index=document_index,
        )

    assert file.read_text(encoding="utf-8") == (
        before if expected is None else expected[operation]
    )
