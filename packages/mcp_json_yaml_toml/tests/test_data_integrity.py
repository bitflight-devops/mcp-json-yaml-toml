"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import json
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
    "key_path", [".a | .b", ".n[]", "a.b, n", "*", "n[0", "a..b", "a."]
)
def test_data_when_path_is_not_a_key_path_then_error_names_data_query(
    tmp_path: Path, suffix: str, key_path: str
) -> None:
    """The error tells an agent which tool takes an expression."""
    source = write_document(tmp_path, suffix, {"a": {"b": 1}, "n": [1, 2]})

    with pytest.raises(ToolError, match="data_query"):
        data(str(source), key_path)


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
    """A key path is literal, and a missing key is not an error."""
    source = write_document(tmp_path, suffix, {"a": {"b*": 2, "b": 1}, "n": [3, 4]})

    response = data(str(source), key_path=key_path, output_format="json")

    assert response["result"] == expected


@pytest.mark.integration
def test_data_get_keys_when_path_is_a_yq_expression_then_fails(tmp_path: Path) -> None:
    """The outline takes the same key paths as other reads."""
    source = write_document(tmp_path, "json", {"a": {"b": 1}})

    response = data(str(source), key_path="a", return_type="keys")

    assert response["result"].startswith(".a  object, 1x")
    with pytest.raises(ToolError, match="data_query"):
        data(str(source), key_path="a | keys", return_type="keys")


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
def test_data_when_key_has_special_characters_then_reads_exactly_that_key(
    tmp_path: Path, suffix: str, name: str
) -> None:
    """A quoted key is never unescaped twice, and never evaluated."""
    source = write_document(tmp_path, suffix, {"a": 1, name: {"x": 9}})
    key_path = json.dumps(name)

    response = data(str(source), key_path=f"{key_path}.x", output_format="json")

    assert response["result"] == 9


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
def test_validate_and_select_document_when_yaml_has_custom_tags_then_reads_the_file(
    tagged_yaml: Path, tmp_path: Path
) -> None:
    """Tagged files can be read by document index, and checked except for tagged values."""
    schema = tmp_path / "rules.json"
    schema.write_text(
        '{"properties": {"when": {"properties": {"n": {"type": "integer"}}}}}',
        encoding="utf-8",
    )

    validation = data_schema("validate", str(tagged_yaml), schema_path=str(schema))
    selected = data_query(
        str(tagged_yaml), ".args[1]", output_format=FormatType.JSON, document_index=0
    )

    assert validation["parses"] is True
    assert validation["schema_check"] == "not checked"
    assert "1 value with a tag was not checked" in validation["schema_message"]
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


COMMENTED_JSON = """{
  // Servers
  "servers": [1, 2, 3], // Three
  "url": "http://a", /* a
  block */
}
"""


@pytest.mark.integration
def test_query_when_json_has_comments_then_answers(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text(COMMENTED_JSON, "utf-8")

    assert data_query(str(path), ".servers | length").result == 3
    assert data(str(path), "servers[2]")["result"] == 3
    assert data(str(path), "url")["result"] == "http://a"


@pytest.mark.integration
def test_query_when_json_is_broken_then_says_so(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text('{"a": // why\n}', "utf-8")

    with pytest.raises(ToolError, match="Query failed"):
        data_query(str(path), ".a")
