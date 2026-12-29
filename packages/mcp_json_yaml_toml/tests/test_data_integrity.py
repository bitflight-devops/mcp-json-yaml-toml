"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import json
import tomllib
from typing import TYPE_CHECKING, Literal

import pytest
import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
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
    """The structure summary takes the same key paths as other reads."""
    source = write_document(tmp_path, "json", {"a": {"b": 1}})

    response = data(str(source), "get", key_path="a", return_type="keys")

    assert response["result"] == {"b": "int"}
    with pytest.raises(ToolError, match="data_query"):
        data(str(source), "get", key_path="a | keys", return_type="keys")


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
def test_data_get_when_path_is_a_yq_expression_then_error_names_data_query(
    tmp_path: Path, suffix: str
) -> None:
    """The error tells an agent which tool takes the expression."""
    source = write_document(tmp_path, suffix, {"a": {"b": 1}})

    with pytest.raises(ToolError, match="data_query"):
        data(str(source), "get", key_path=".a | .b")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("servers[0].port", {"servers": [{"port": 9}], "a.b": {"c": 1}, "n": [1, 2]}),
        ('"a.b".c', {"servers": [{"port": 1}], "a.b": {"c": 9}, "n": [1, 2]}),
        ('["a.b"].c', {"servers": [{"port": 1}], "a.b": {"c": 9}, "n": [1, 2]}),
        (".n[-1]", {"servers": [{"port": 1}], "a.b": {"c": 1}, "n": [1, 9]}),
        ("n[2]", {"servers": [{"port": 1}], "a.b": {"c": 1}, "n": [1, 2, 9]}),
    ],
)
def test_data_set_when_toml_path_uses_yq_syntax_then_edits_that_value(
    tmp_path: Path, key_path: str, expected: dict[str, object]
) -> None:
    """TOML accepts the key paths that JSON and YAML do."""
    source = tmp_path / "source.toml"
    source.write_text(
        'n = [1, 2]\n[[servers]]\nport = 1\n["a.b"]\nc = 1\n', encoding="utf-8"
    )

    data(str(source), "set", key_path=key_path, value="9")

    assert tomllib.loads(source.read_text(encoding="utf-8")) == expected


@pytest.mark.integration
@pytest.mark.parametrize("operation", ["set", "delete"])
@pytest.mark.parametrize("key_path", ["n[7]", "n[0", "n..x", "", "n.x"])
def test_data_edit_when_toml_path_is_invalid_then_file_is_unchanged(
    tmp_path: Path, operation: Literal["set", "delete"], key_path: str
) -> None:
    """A path that does not resolve is an error, not a new key."""
    content = "n = [1, 2]\n"
    source = tmp_path / "source.toml"
    source.write_text(content, encoding="utf-8")

    with pytest.raises(ToolError):
        data(str(source), operation, key_path=key_path, value="9")

    assert source.read_text(encoding="utf-8") == content


@pytest.mark.integration
def test_data_delete_when_toml_array_index_then_removes_element(tmp_path: Path) -> None:
    """Array elements can be deleted by index."""
    source = tmp_path / "source.toml"
    source.write_text("n = [1, 2, 3]\n", encoding="utf-8")

    data(str(source), "delete", key_path="n[1]")

    assert tomllib.loads(source.read_text(encoding="utf-8")) == {"n": [1, 3]}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("suffix", "expected"),
    [
        ("json", f'{{\n  "a": 1,\n  "big": "{LONGER_THAN_ONE_ARGUMENT}"\n}}\n'),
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
    ("name", "content"),
    [("source.json", '{"keep": 1}\n'), ("source.toml", "keep = 1\n")],
)
@pytest.mark.parametrize(
    "value",
    [
        pytest.param("[NaN]", id="nan"),
        pytest.param("[-Infinity]", id="infinity"),
        pytest.param("1e400", id="float-overflow"),
        pytest.param(str(2**64), id="integer-over-64-bits"),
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
