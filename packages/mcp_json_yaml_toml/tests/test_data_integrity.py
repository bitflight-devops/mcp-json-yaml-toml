"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import itertools
import json
import re
import subprocess
import sys
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.server import data, data_schema

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path

LONGER_THAN_ONE_ARGUMENT = "v" * 200_000
TOO_DEEP = 1_000_000


@pytest.mark.integration
def test_data_when_path_is_a_folder_then_fails(tmp_path: Path) -> None:
    """An outline of a folder fails."""
    folder = tmp_path / "folder.yaml"
    folder.mkdir()

    with pytest.raises(ToolError, match=r"folder\.yaml"):
        data(str(folder))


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


@pytest.mark.parametrize("key_path", ["a | keys", "a.b, n", "*", "n[0", "a..b", "a."])
def test_data_when_path_is_not_a_key_path_then_says_so(
    tmp_path: Path, key_path: str
) -> None:
    """A key path never runs as an expression."""
    source = write_document(tmp_path, "json", {"a": {"b": 1}, "n": [1, 2]})

    with pytest.raises(ToolError, match=f"The key path {re.escape(key_path)} cannot"):
        data(str(source), key_path)


@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("a.b", ".a.b  number, 1x: 1\n"),
        ('a["b*"]', '.a["b*"]  number, 1x: 2\n'),
        ("a['b*']", '.a["b*"]  number, 1x: 2\n'),
        ("n[1]", ".n[1]  number, 1x: 4\n"),
    ],
)
def test_data_when_path_is_valid_then_every_format_has_the_same_outline(
    tmp_path: Path, suffix: str, key_path: str, expected: str
) -> None:
    """A key path is literal, so the star is no wildcard."""
    source = write_document(tmp_path, suffix, {"a": {"b*": 2, "b": 1}, "n": [3, 4]})

    assert data(str(source), key_path=key_path)["result"] == expected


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
def test_data_when_key_has_special_characters_then_outlines_exactly_that_key(
    tmp_path: Path, suffix: str, name: str
) -> None:
    """A quoted key is never unescaped twice, and never evaluated. So the path reaches it."""
    source = write_document(tmp_path, suffix, {"a": 1, name: {"x": 9}})
    key_path = json.dumps(name)

    response = data(str(source), key_path=f"{key_path}.x")

    assert response["result"].endswith(".x  number, 1x: 9\n")


TAGGED_YAML = (
    "base: &base {x: 1, y: 2, z: 3}\n"
    "copy: *base\n"
    "id: !Ref Name\n"
    "args: !Join [a, !Sub part]\n"
    "when: !If {n: !Num 5}\n"
)


@pytest.fixture
def tagged_yaml(tmp_path: Path) -> Path:
    """Create a YAML file with application tags, as CloudFormation uses."""
    source = tmp_path / "tagged-values.yaml"
    source.write_text(TAGGED_YAML, encoding="utf-8")
    return source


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
    selected = data(str(tagged_yaml), "args[1]", document_index=0)

    assert validation["parses"] is True
    assert validation["schema_check"] == "not checked"
    assert "has the tag !If" in validation["schema_message"]
    assert selected["result"] == '.args[1]  string, 1x: "part"\n'


ALIAS_BOMB_NAMES = "abcdefghijkl"
MEMORY_LIMIT = 1 << 30


def alias_bomb() -> str:
    """Write a few hundred bytes of YAML whose aliases stand for 9 ** 12 values."""
    first = ALIAS_BOMB_NAMES[0]
    lines: list[str] = [f"{first}: &{first} [" + ",".join(['"x"'] * 9) + "]"]
    lines += [
        f"{name}: &{name} [" + ",".join([f"*{earlier}"] * 9) + "]"
        for earlier, name in itertools.pairwise(ALIAS_BOMB_NAMES)
    ]
    return "\n".join(lines) + "\n"


@pytest.mark.e2e
def test_validate_when_aliases_multiply_then_refuses_before_they_fill_the_memory(
    tmp_path: Path,
) -> None:
    """The limit is set only on Linux. Elsewhere, the answer alone shows the refusal."""
    source = tmp_path / "bomb.yaml"
    source.write_text(alias_bomb(), encoding="utf-8")
    limit = (
        "import resource\n"
        f"resource.setrlimit(resource.RLIMIT_AS, ({MEMORY_LIMIT}, {MEMORY_LIMIT}))\n"
    )
    script = (
        f"{limit if sys.platform == 'linux' else ''}"
        "from mcp_json_yaml_toml.server import data_schema\n"
        f"print(data_schema('validate', {str(source)!r}))\n"
    )

    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )

    assert "its aliases stand for more than" in done.stdout, done.stderr


ID = 1100000000000000001
OTHER_ID = 1100000000000000003
ABOVE_64_BIT = 123456789012345678901234567890


@pytest.mark.parametrize(
    ("rule", "right", "wrong"),
    [
        ({"enum": [ID, OTHER_ID]}, ID, ID + 1),
        ({"const": ID}, ID, ID - 1),
        ({"minimum": ID}, ID, ID - 1),
        ({"const": ABOVE_64_BIT}, ABOVE_64_BIT, ABOVE_64_BIT + 1),
    ],
)
def test_validate_when_schema_names_a_long_id_then_only_that_id_is_valid(
    tmp_path: Path, rule: dict[str, Any], right: int, wrong: int
) -> None:
    """Integers above 2^53 in a file and in its schema stay exact."""
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps({"properties": {"id": rule}}), encoding="utf-8")

    def check(value: int) -> Any:
        path = tmp_path / "a.json"
        path.write_text(f'{{"id": {value}}}', encoding="utf-8")
        return data_schema("validate", str(path), schema_path=str(schema))

    assert check(right)["schema_check"] == "valid"
    response = check(wrong)
    assert response["schema_check"] == "invalid"
    assert str(right) in response["schema_message"]


def test_dump_json_when_data_is_too_deep_then_raises_value_error() -> None:
    deep: list[object] = []
    for _ in range(TOO_DEEP):
        deep = [deep]

    with pytest.raises(ValueError, match="too deep"):
        dump_json(deep)
