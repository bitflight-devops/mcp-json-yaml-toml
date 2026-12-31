"""Tests that tools never lose, corrupt, or silently ignore data."""

from __future__ import annotations

import itertools
import json
import subprocess
import sys
import tomllib
from contextlib import nullcontext
from typing import TYPE_CHECKING

import pytest
import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import MAX_ALIAS_CHECK_BYTES
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.server import data, data_diff, data_query, data_schema
from mcp_json_yaml_toml.services.query_operations import MAX_KEY_CHECK_BYTES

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
@pytest.mark.parametrize(("content", "problem"), BAD_KEYS.values(), ids=BAD_KEYS)
def test_query_when_yq_cannot_keep_the_keys_then_the_advisory_says_so(
    tmp_path: Path, content: str, problem: str
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    whole = data_query(str(source), ".", output_format=FormatType.JSON)
    one_value = data_query(str(source), ".ok", output_format=FormatType.JSON)

    assert problem in str(whole.advisory)
    assert problem in str(one_value.advisory)
    assert one_value.result == 9


@pytest.mark.integration
def test_query_when_an_alias_to_text_is_a_key_then_the_advisory_is_quiet(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("base: &b name\nmap:\n  *b : 1\n", encoding="utf-8")

    result = data_query(str(source), ".", output_format=FormatType.JSON)

    assert result.result == {"base": "name", "map": {"name": 1}}
    assert result.advisory is None


@pytest.mark.integration
def test_query_when_the_result_is_yaml_then_the_keys_are_not_checked(
    tmp_path: Path,
) -> None:
    """A YAML result holds both of a repeated key, and only JSON has to drop one."""
    source = tmp_path / "source.yaml"
    source.write_text("a: 1\na: 2\n", encoding="utf-8")

    as_yaml = data_query(str(source), ".", output_format=FormatType.YAML)
    as_json = data_query(str(source), ".", output_format=FormatType.JSON)

    assert as_yaml.result == "a: 1\na: 2\n"
    assert as_yaml.advisory is None
    assert "The key 'a' is twice" in str(as_json.advisory)


@pytest.mark.integration
def test_query_when_another_document_has_the_repeated_key_then_the_advisory_is_quiet(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("ok: 9\n---\ndup: 1\ndup: 2\n", encoding="utf-8")

    sound = data_query(
        str(source), ".", output_format=FormatType.JSON, document_index=0
    )
    faulty = data_query(
        str(source), ".", output_format=FormatType.JSON, document_index=1
    )

    assert sound.advisory is None
    assert "The key 'dup' is twice" in str(faulty.advisory)


@pytest.mark.integration
def test_query_when_the_keys_fail_in_two_ways_then_the_advisory_describes_one(
    tmp_path: Path,
) -> None:
    """A list key and two repeated keys are three faults, and no two are alike."""
    source = tmp_path / "source.yaml"
    source.write_text(
        "? [a, b]\n: v\nfirst:\n  k: 1\n  k: 2\nsecond:\n  j: 1\n  j: 2\n",
        encoding="utf-8",
    )

    result = data_query(str(source), ".", output_format=FormatType.JSON)

    assert result.advisory == (
        'A list or mapping is a key in the top level, and JSON has "" for it.'
    )


@pytest.mark.integration
def test_query_when_a_key_holds_a_tab_then_the_advisory_names_the_key(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text('outer:\n  "a\\tb":\n    k: 1\n    k: 2\n', encoding="utf-8")

    result = data_query(str(source), ".", output_format=FormatType.JSON)

    assert result.advisory == (
        "The key 'k' is twice in '.outer[\"a\\tb\"]'. "
        "JSON and a path to the key give the last one."
    )


@pytest.mark.integration
def test_query_when_the_file_is_over_the_limit_then_the_keys_are_not_checked(
    tmp_path: Path,
) -> None:
    """The check is a second pass over the whole file, so a large file is skipped."""
    repeated = "dup: 1\ndup: 2\n"
    small = tmp_path / "small.yaml"
    small.write_text(repeated, encoding="utf-8")
    large = tmp_path / "large.yaml"
    filler = "".join(f"key_{n}: value {n}\n" for n in range(MAX_KEY_CHECK_BYTES // 10))
    large.write_text(repeated + filler, encoding="utf-8")

    assert large.stat().st_size > MAX_KEY_CHECK_BYTES
    assert "The key 'dup' is twice" in str(
        data_query(str(small), ".dup", output_format=FormatType.JSON).advisory
    )
    assert (
        data_query(str(large), ".dup", output_format=FormatType.JSON).advisory is None
    )


@pytest.mark.integration
def test_query_when_the_file_is_over_the_limit_then_the_aliases_are_not_checked(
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
        data_query(str(small), ".ok", output_format=FormatType.JSON)
    assert data_query(str(large), ".ok", output_format=FormatType.JSON).result == 9


@pytest.mark.integration
def test_query_when_broken_yaml_has_an_ampersand_then_the_error_names_the_file(
    tmp_path: Path,
) -> None:
    """The check for aliases runs yq too, and it must read the file, not stdin."""
    source = tmp_path / "source.yaml"
    source.write_text("name: AT&T\nbad: [\n", encoding="utf-8")

    with pytest.raises(ToolError, match=r"Query failed.*source\.yaml"):
        data_query(str(source), ".name", output_format=FormatType.JSON)


@pytest.mark.integration
@pytest.mark.parametrize("anchors", [b"", b"base: &b 1\n"], ids=["plain", "anchors"])
def test_query_when_yaml_is_not_utf8_then_the_error_names_the_file(
    tmp_path: Path, anchors: bytes
) -> None:
    """A check before yq reads the same bytes, and only yq's error helps here."""
    source = tmp_path / "source.yaml"
    source.write_bytes(anchors + b"name: caf\xe9\nok: 9\n")

    with pytest.raises(ToolError, match=r"Query failed.*source\.yaml"):
        data_query(str(source), ".ok", output_format=FormatType.JSON)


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
def test_query_when_aliases_multiply_then_refuses_before_yq_fills_the_memory(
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
        "from mcp_json_yaml_toml.server import data_query\n"
        "try:\n"
        f"    print(data_query({str(source)!r}, '.', output_format='json').result)\n"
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
def test_query_when_an_alias_cannot_be_resolved_then_refuses(
    tmp_path: Path, content: str, problem: str
) -> None:
    """No part of the result can be trusted, because yq invents the missing value."""
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    with pytest.raises(ToolError, match=problem):
        data_query(str(source), ".", output_format=FormatType.JSON)


TAGGED_BASE = "policy: !Policy\n  retain: true\nname: !Ref my-bucket\n"
TAGGED_OVERLAY = "policy:\n  retain: false\nname: other-bucket\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("operator", "expected"),
    [
        ("*c", "policy: !!map\n  retain: false\nname: !!str other-bucket\n"),
        ("*", "policy: !Policy\n  retain: false\nname: !Ref other-bucket\n"),
    ],
)
def test_merge_when_both_files_have_tags_then_one_file_wins_everywhere(
    tmp_path: Path, operator: str, expected: str
) -> None:
    """Neither operator is right for both shapes, so docs/convert-and-merge.md says what each does.

    ``*c`` takes the tags of the second file, and drops ``!Policy`` from a mapping
    that the second file only adds a key to. ``*`` keeps the tags of the first file,
    and leaves ``!Ref`` on a value that the second file replaces.
    """
    base = tmp_path / "base.yaml"
    base.write_text(TAGGED_BASE, encoding="utf-8")
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text(TAGGED_OVERLAY, encoding="utf-8")

    expression = MERGE.format(overlay.as_posix()).replace("*c", operator)

    result = data_query(str(base), expression).result

    assert result == expected


@pytest.mark.integration
def test_merge_when_the_file_has_several_documents_then_each_one_is_merged(
    tmp_path: Path,
) -> None:
    """The expression runs on every document, and document_index picks one."""
    base = tmp_path / "base.yaml"
    base.write_text("name: first\nkeep: 1\n---\nname: second\nkeep: 2\n", "utf-8")
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text("name: patched\n", encoding="utf-8")
    expression = MERGE.format(overlay.as_posix())

    every = data_query(str(base), expression).result
    second = data_query(str(base), expression, document_index=1).result

    assert every == "name: patched\nkeep: 1\n---\nname: patched\nkeep: 2\n"
    assert second == "name: patched\nkeep: 2\n"


@pytest.mark.integration
def test_merge_when_the_file_is_json_lines_then_every_line_is_merged(
    tmp_path: Path,
) -> None:
    """A JSON Lines file has no document_index, so the merge reaches every line."""
    base = tmp_path / "base.jsonl"
    base.write_text('{"name":"a","k":1}\n{"name":"b","k":2}\n', encoding="utf-8")
    overlay = tmp_path / "overlay.json"
    overlay.write_text('{"name":"patched"}', encoding="utf-8")

    result = data_query(str(base), MERGE.format(overlay.as_posix())).result

    assert result == '{"name":"patched","k":1}\n{"name":"patched","k":2}\n'


@pytest.mark.integration
def test_merge_when_both_files_are_json_then_whole_numbers_lose_the_decimal(
    tmp_path: Path,
) -> None:
    """JSON output writes 1.0 as 1, in values that the second file never touches."""
    base = tmp_path / "base.json"
    base.write_text('{"ratio": 1.0, "nested": {"kept": 2.50}}', encoding="utf-8")
    overlay = tmp_path / "overlay.json"
    overlay.write_text('{"nested": {"added": 3.0}}', encoding="utf-8")

    result = data_query(str(base), MERGE.format(overlay.as_posix())).result

    assert json.dumps(result) == '{"ratio": 1, "nested": {"kept": 2.5, "added": 3.0}}'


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
