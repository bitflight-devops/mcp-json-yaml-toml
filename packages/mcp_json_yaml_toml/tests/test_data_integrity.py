"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import itertools
import json
import subprocess
import sys
from contextlib import nullcontext
from typing import TYPE_CHECKING

import pytest
import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import MAX_ALIAS_CHECK_BYTES, execute_yq
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.server import data, data_diff, data_schema

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path

LONGER_THAN_ONE_ARGUMENT = "v" * 200_000
TOO_DEEP = 1_000_000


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
def test_execute_yq_when_a_file_has_the_name_of_the_expression_then_ignores_it(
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

    result = execute_yq(
        expression,
        input_file=source,
        input_format=FormatType(source.suffix.removeprefix(".")),
    )

    assert result.data == "ok"


@pytest.mark.integration
def test_data_when_path_is_a_folder_then_fails(tmp_path: Path) -> None:
    """An outline of a folder fails."""
    folder = tmp_path / "folder.yaml"
    folder.mkdir()

    with pytest.raises(ToolError, match=r"folder\.yaml"):
        data(str(folder))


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
def test_data_when_path_is_not_a_key_path_then_says_so(
    tmp_path: Path, suffix: str, key_path: str
) -> None:
    """A key path never runs as an expression."""
    source = write_document(tmp_path, suffix, {"a": {"b": 1}, "n": [1, 2]})

    with pytest.raises(ToolError, match="is not a key path"):
        data(str(source), key_path)


@pytest.mark.integration
@pytest.mark.parametrize("suffix", KEY_PATH_FORMATS)
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("a.b", ".a.b  number, 1x, 1 chars, values: 1"),
        ('.a["b"]', ".a.b  number, 1x, 1 chars, values: 1"),
        ('a["b*"]', '.a["b*"]  number, 1x, 1 chars, values: 2'),
        ("a['b*']", '.a["b*"]  number, 1x, 1 chars, values: 2'),
        ("n[1]", ".n[1]  number, 1x, 1 chars, values: 4"),
        ("n.0", '.n["0"]  number, 1x, 1 chars, values: 3'),
        ("missing", None),
        ("missing.key", None),
        ("n[7]", None),
        ('a["c*"]', None),
    ],
)
def test_data_when_path_is_valid_then_every_format_has_the_same_outline(
    tmp_path: Path, suffix: str, key_path: str, expected: str | None
) -> None:
    """A key path is literal, and a missing key is not an error."""
    source = write_document(tmp_path, suffix, {"a": {"b*": 2, "b": 1}, "n": [3, 4]})

    response = data(str(source), key_path=key_path)

    assert response["result"] == expected


@pytest.mark.integration
def test_data_when_path_goes_on_as_an_expression_then_fails(tmp_path: Path) -> None:
    """A key path at the start does not make the rest one."""
    source = write_document(tmp_path, "json", {"a": {"b": 1}})

    response = data(str(source), key_path="a")

    assert response["result"].startswith(".a  object, 1x")
    with pytest.raises(ToolError, match="is not a key path"):
        data(str(source), key_path="a | keys")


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
    """A quoted key is never unescaped twice, and never evaluated."""
    source = write_document(tmp_path, suffix, {"a": 1, name: {"x": 9}})
    key_path = json.dumps(name)

    response = data(str(source), key_path=f"{key_path}.x")

    assert response["result"].endswith(".x  number, 1x, 1 chars, values: 9")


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
    assert "1 value with a tag was not checked" in validation["schema_message"]
    assert selected["result"].endswith('values: "part"')


BAD_KEYS = {
    "repeated": ("a: 1\na: 2\nok: 9\n", "The key 'a' is twice in the top level"),
    "repeated-in-a-merged-mapping": (
        "base: &b\n  x: 1\n  x: 2\nm:\n  <<: *b\nok: 9\n",
        "The key 'x' is twice in '.base'",
    ),
    "two-merge-keys": (
        "one: &a\n  x: 1\ntwo: &b\n  y: 2\nm:\n  <<: *a\n  <<: *b\nok: 9\n",
        "There are two merge keys in '.m'",
    ),
    "a-repeated-key-that-looks-like-a-merge-key": (
        'a:\n  "<<": 1\n  "<<": 2\nok: 9\n',
        "The key '<<' is twice in '.a'",
    ),
    "a-list-as-a-key": ("? [1, 2]\n: value\nok: 9\n", "A list or mapping is a key"),
    "a-list-with-infinity-as-a-key": (
        "? [1, .inf]\n: value\nok: 9\n",
        "A list or mapping is a key",
    ),
    "an-alias-to-a-list-as-a-key": (
        "base: &b [1]\nm:\n  *b : 1\nok: 9\n",
        "A list or mapping is a key in '.m'",
    ),
}


@pytest.mark.integration
def test_data_when_the_file_is_over_the_limit_then_the_aliases_are_not_checked(
    tmp_path: Path,
) -> None:
    """The check can take 15 times as long as the query, so a large file is skipped."""
    broken = "a: &x\n  self: *x\nok: 9\n"
    small = tmp_path / "small.yaml"
    small.write_text(broken, encoding="utf-8")
    large = tmp_path / "large.yaml"
    filler = "".join(f"key_{n}: value\n" for n in range(MAX_ALIAS_CHECK_BYTES // 10))
    large.write_text(broken + filler, encoding="utf-8")

    assert large.stat().st_size > MAX_ALIAS_CHECK_BYTES
    with pytest.raises(ToolError, match="refers to a value that contains it"):
        data(str(small), "ok")
    assert data(str(large), "ok")["result"].endswith("values: 9")


@pytest.mark.integration
def test_data_when_broken_yaml_has_an_ampersand_then_the_error_names_the_file(
    tmp_path: Path,
) -> None:
    """The check for aliases runs yq too, and it must read the file, not stdin."""
    source = tmp_path / "source.yaml"
    source.write_text("name: AT&T\nbad: [\n", encoding="utf-8")

    with pytest.raises(ToolError, match=r"Cannot outline the file.*source\.yaml"):
        data(str(source), "name")


@pytest.mark.integration
@pytest.mark.parametrize("anchors", [b"", b"base: &b 1\n"], ids=["plain", "anchors"])
def test_data_when_yaml_is_not_utf8_then_the_error_names_the_file(
    tmp_path: Path, anchors: bytes
) -> None:
    """A check before yq reads the same bytes, and only yq's error helps here."""
    source = tmp_path / "source.yaml"
    source.write_bytes(anchors + b"name: caf\xe9\nok: 9\n")

    with pytest.raises(ToolError, match=r"Cannot outline the file.*source\.yaml"):
        data(str(source), "ok")


ALIAS_BOMB_NAMES = "abcdefg"
MEMORY_LIMIT = 1 << 30


def alias_bomb() -> str:
    """Write YAML of 254 bytes whose aliases stand for 9 ** 7 values."""
    first = ALIAS_BOMB_NAMES[0]
    lines: list[str] = [f"{first}: &{first} [" + ",".join(['"x"'] * 9) + "]"]
    lines += [
        f"{name}: &{name} [" + ",".join([f"*{earlier}"] * 9) + "]"
        for earlier, name in itertools.pairwise(ALIAS_BOMB_NAMES)
    ]
    return "\n".join(lines) + "\n"


@pytest.mark.e2e
def test_data_when_aliases_multiply_then_refuses_before_yq_fills_the_memory(
    tmp_path: Path,
) -> None:
    """yq needs gigabytes for such a file, and dies under a limit of one gigabyte.

    The limit is set only on Linux. Elsewhere, the answer alone shows the refusal.
    """
    source = tmp_path / "bomb.yaml"
    source.write_text(alias_bomb(), encoding="utf-8")
    limit = (
        "import resource\n"
        f"resource.setrlimit(resource.RLIMIT_AS, ({MEMORY_LIMIT}, {MEMORY_LIMIT}))\n"
    )
    script = (
        f"{limit if sys.platform == 'linux' else ''}"
        "from fastmcp.exceptions import ToolError\n"
        "from mcp_json_yaml_toml.server import data\n"
        "try:\n"
        f"    print(data({str(source)!r}).result)\n"
        "except ToolError as error:\n"
        "    print(error)\n"
    )

    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )

    assert "The aliases expand to too many values" in done.stdout, done.stderr


BROKEN_ALIASES = {
    "an-alias-that-contains-itself": (
        "a: &x\n  self: *x\n",
        "refers to a value that contains it",
    ),
    "a-name-with-a-colon": (
        "a: &:x\n  self: *:x\n",
        "refers to a value that contains it",
    ),
    "an-anchor-of-an-earlier-document": (
        "one: &anc\n  k: v\n---\ntwo: *anc\n",
        "unknown anchor 'anc' referenced",
    ),
}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "problem"), BROKEN_ALIASES.values(), ids=BROKEN_ALIASES
)
def test_data_when_an_alias_cannot_be_resolved_then_refuses(
    tmp_path: Path, content: str, problem: str
) -> None:
    """No part of the result can be trusted, because yq invents the missing value."""
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    with pytest.raises(ToolError, match=problem):
        data(str(source))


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
def test_data_when_json_has_comments_then_answers(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text(COMMENTED_JSON, "utf-8")

    result = data(str(path))["result"]

    assert ".servers[]  number, 3x" in result
    assert '.url  string, 1x, 10 chars, values: "http://a"' in result


@pytest.mark.integration
def test_data_when_json_is_broken_then_says_so(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text('{"a": // why\n}', "utf-8")

    with pytest.raises(ToolError, match="Cannot outline the file"):
        data(str(path), "a")
