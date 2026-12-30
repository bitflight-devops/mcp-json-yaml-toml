"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import json
import tomllib
from contextlib import nullcontext
from typing import TYPE_CHECKING

import pytest
import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.server import data, data_diff, data_query, data_schema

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
        ("a['b*']", 2),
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
    as_json = data_query(str(tagged_yaml), ".", output_format=FormatType.JSON).result
    as_toml = data_query(str(tagged_yaml), ".", output_format=FormatType.TOML).result

    assert as_json == UNTAGGED
    assert tomllib.loads(str(as_toml)) == UNTAGGED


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

    assert validation["schema_check"] == "valid"
    assert selected.result == "part"


@pytest.mark.integration
@pytest.mark.parametrize(
    "text", ["a\r\nb", "a\n\x01", " a\nb", "a \nb", "\n\na", "a\n\n", "\ufeffa\nb"]
)
def test_convert_when_text_does_not_fit_a_block_then_keeps_it_exact(
    tmp_path: Path, text: str
) -> None:
    """YAML blocks cannot hold every character, so other quoting is used."""
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"t": text}), encoding="utf-8")
    converted = tmp_path / "converted.yaml"

    as_yaml = data_query(str(source), ".", output_format=FormatType.YAML).result
    converted.write_text(as_yaml, encoding="utf-8", newline="")

    result = data_query(str(converted), ".", output_format=FormatType.JSON).result
    assert result == {"t": text}


MERGE = """explode(.) *c (
  load("{}") | explode(.) | (.. | select(kind != "scalar")) style=""
)"""


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "overlay", "changes"),
    [
        ("overlay.yaml", "db:\n  port: 2\n", {"port: 1": "port: 2"}),
        (
            "overlay.json",
            '{"db": {"port": 2}}',
            {"db:": '"db":', "port: 1": '"port": 2'},
        ),
        ("overlay.yaml", "defaults:\n  cpu: 2\n", {"cpu: 1": "cpu: 2"}),
        ("overlay.yaml", "id: !Sub app\n", {"!Ref Name": "!Sub app"}),
        ("overlay.yaml", "id: app\n", {"!Ref Name": "!!str app"}),
        (
            "overlay.yaml",
            "x: &x\n  a: 1\ny: *x\n",
            {"web:\n  cpu: 5\n": "web:\n  cpu: 5\nx:\n  a: 1\ny:\n  a: 1\n"},
        ),
    ],
)
def test_merge_when_query_loads_the_overlay_then_the_rest_stays(
    tmp_path: Path, name: str, overlay: str, changes: dict[str, str]
) -> None:
    text = """# app
id: !Ref Name # keep
country: "NO"
on:
  push:
db: # main
  host: a
  port: 1
defaults:
  cpu: 1 # low
web:
  cpu: 5
"""
    base = tmp_path / "base.yaml"
    anchored = text.replace("defaults:", "defaults: &d") + "  <<: *d\n"
    base.write_text(anchored, encoding="utf-8")
    overlay_file = tmp_path / name
    overlay_file.write_text(overlay, encoding="utf-8")

    result = data_query(str(base), MERGE.format(overlay_file.as_posix())).result

    for old, new in changes.items():
        text = text.replace(old, new)
    assert result == text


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
