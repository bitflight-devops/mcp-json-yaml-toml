"""Tests for edits with a yq expression, and for dry runs."""

from __future__ import annotations

import json
import random
import stat
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq_process import decode_json_values, run_yq
from mcp_json_yaml_toml.json_text import set_json_value
from mcp_json_yaml_toml.key_paths import locate_existing, parse_key_path
from mcp_json_yaml_toml.models.responses import MutationResponse
from mcp_json_yaml_toml.services import mutation_operations
from mcp_json_yaml_toml.tests.test_json_layout import (
    random_data,
    random_text,
    read_without_module,
)
from mcp_json_yaml_toml.toml_utils import dump_toml
from mcp_json_yaml_toml.tools.data import data
from mcp_json_yaml_toml.yaml_utils import dump_yaml

pytestmark = pytest.mark.integration

SETTINGS = """{
  // Servers
  "servers": {
    "a": {"type": "stdio"}, // a
    "b": {
      "type": "http" // b
    },
    "c": {"type": "stdio", "opts": {"level": "info"}},
  },
  "ratio": 1.0, "big": 12345678901234567890123,
  "list": [1, 2, 3],
  "none": null
}
"""


@pytest.fixture
def temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a folder of this test the system's folder for temporary files."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def edit(path: Path, expression: str, **options: Any) -> MutationResponse:
    response = data(str(path), "edit", expression=expression, **options)
    assert isinstance(response, MutationResponse)
    return response


@pytest.mark.parametrize(
    ("expression", "replacements", "changes"),
    [
        (
            '(.servers[] | select(.type == "stdio") | .opts.level) = "warn"',
            [
                ('"stdio"}, // a', '"stdio", "opts": {"level": "warn"}}, // a'),
                ('"info"', '"warn"'),
            ],
            [
                '.servers.a.opts: added {"level":"warn"}',
                '.servers.c.opts.level: "info" -> "warn"',
            ],
        ),
        (
            'del(.servers[] | select(.type == "http"))',
            [('    "b": {\n      "type": "http" // b\n    },\n', "")],
            ['.servers.b: removed {"type":"http"}'],
        ),
        (
            ".list = [0] + .list | del(.list[] | select(. == 2)) | .list += 4",
            [("[1, 2, 3]", "[0, 1, 3, 4]")],
            [".list[0]: added 0", ".list[1]: removed 2", ".list[3]: added 4"],
        ),
        (
            ".list[0] = true | .list[1] = 9 | .ratio = 2 | .servers.b.n = [null]",
            [
                ("[1, 2, 3]", "[true, 9, 3]"),
                ("1.0", "2"),
                (
                    '"http" // b\n',
                    '"http", // b\n      "n": [\n        null\n      ]\n',
                ),
            ],
            [
                ".servers.b.n: added [null]",
                ".ratio: 1.0 -> 2",
                ".list[0]: 1 -> true",
                ".list[1]: 2 -> 9",
            ],
        ),
    ],
)
def test_edit_when_json_has_comments_then_changes_only_the_selected_values(
    tmp_path: Path,
    expression: str,
    replacements: list[tuple[str, str]],
    changes: list[str],
) -> None:
    path = write(tmp_path, "a.jsonc", SETTINGS)

    response = edit(path, expression)

    expected = SETTINGS
    for old, new in replacements:
        assert old in expected
        expected = expected.replace(old, new)
    assert path.read_text("utf-8") == expected
    assert response.changes == changes
    assert response.changed == len(changes)


@pytest.mark.parametrize(
    ("name", "text", "expression", "expected"),
    [
        (
            "a.yaml",
            "# Top\na: &x {k: 1} # a\nb: *x\nd: 2024-01-02\n",
            ".a.k = 5 | .e = .d",
            "# Top\na: &x {k: 5} # a\nb: *x\nd: 2024-01-02\ne: 2024-01-02\n",
        ),
        (
            "a.toml",
            "# Top\nat = 07:32:00 # when\nf = 1.0\nl = [1, 2, 3]\n[[s]] # s\nn = 1\n",
            '.l += 4 | del(.l[1]) | .s[0].at = .at | .s += {"n": 2}',
            (
                "# Top\nat = 07:32:00 # when\nf = 1.0\nl = [1, 3, 4]\n[[s]] # s\nn = 1\n"
                "at = 07:32:00\n[[s]]\nn = 2\n"
            ),
        ),
    ],
)
def test_edit_when_file_is_yaml_or_toml_then_keeps_comments_and_types(
    tmp_path: Path, name: str, text: str, expression: str, expected: str
) -> None:
    path = write(tmp_path, name, text)

    edit(path, expression)

    assert path.read_text("utf-8") == expected


ONLY_LOOKS = [
    '(.servers[] | .env | select(.A == "1") | .B) = 2',
    '(.servers[].env.A | select(. == "1")) = 2',
    "(.new[] | select(. == 1)) = 2",
    "(.new[0].x | select(. == 1)) = 2",
    "(.list[5] | select(. == 1)) = 2",
    "(.none.x.y | select(. == 1)) = 2",
    "(.none.x.y | select(. != null)) = 2",
    "(.new[].x | select(. == 1)) = 2",
    "(.new.x | select(.  !=  null)) = 2",
    '(.new.x | select(tag != "!!null")) = 2',
    "(.new.x | select(. == 1)) = 2 # not null",
    "(.new[].x | select(. != [])) = 2",
    ".new = .missing",
]


@pytest.mark.parametrize("name", ["a.jsonc", "a.yaml"])
@pytest.mark.parametrize("expression", ONLY_LOOKS)
def test_edit_when_expression_only_looks_then_adds_nothing(
    tmp_path: Path, name: str, expression: str
) -> None:
    text = SETTINGS
    if name == "a.yaml":
        text = "servers:\n  a: {t: 1}\n  b:\n    t: 2 # b\nlist: [1, 2, 3]\nnone: # n\n"
    path = write(tmp_path, name, text)

    response = edit(path, expression)

    assert path.read_text("utf-8") == text
    assert response.changed == 0
    assert "Nothing changes" in response.result
    assert "empty values that yq adds" in (response.message or "")


@pytest.mark.parametrize("name", ["a.json", "a.yaml", "a.toml"])
def test_edit_when_expression_looks_and_writes_then_keeps_only_what_it_writes(
    tmp_path: Path, name: str
) -> None:
    chosen: dict[str, Any] = {"A": "1"}
    before = {"s": [{"n": 1}, {"n": 2, "o": chosen}, {"n": 3}]}
    dump = {"a.json": json.dumps, "a.yaml": dump_yaml, "a.toml": dump_toml}[name]
    path = write(tmp_path, name, dump(before))

    edit(path, '(.s[] | .o | select(.A == "1") | .B) = 2')

    chosen["B"] = 2
    assert path.read_text("utf-8") == dump(before)


@pytest.mark.parametrize(
    ("expression", "added"),
    [
        (".new = null", None),
        (".new = []", []),
        (".new = {}", {}),
        (".new.x = null", {"x": None}),
        (".new = .none", None),
        ('.new = {"x": [null]}', {"x": [None]}),
        ("(.new | select(. == null)) = null", None),
        (".new[2] = 1", [None, None, 1]),
    ],
)
def test_edit_when_expression_writes_an_empty_value_then_keeps_it(
    tmp_path: Path, expression: str, added: Any
) -> None:
    path = write(tmp_path, "a.json", '{"none": null}')

    edit(path, expression)

    assert json.loads(path.read_text("utf-8")) == {"none": None, "new": added}


@pytest.mark.parametrize("name", ["a.json", "a.yaml", "a.toml"])
@pytest.mark.parametrize(
    "expression",
    [
        "(.s[] | select(.l == null) | .l) = []",
        ".s[].l |= (. // [])",
        '(.s[] | select(has("l") | not)) |= . + {"l": []}',
        '.s |= map({"l": []} * .)',
        '.s[] |= eval(".l |= (. // [])")',
    ],
)
def test_edit_when_expression_adds_only_missing_empty_lists_then_keeps_them(
    tmp_path: Path, name: str, expression: str
) -> None:
    before = {"s": [{"n": 1}, {"n": 2, "l": [3]}]}
    dump = {"a.json": json.dumps, "a.yaml": dump_yaml, "a.toml": dump_toml}[name]
    path = write(tmp_path, name, dump(before))

    response = edit(path, expression)

    assert response.changes == [".s[0].l: added []"]
    assert "could be such side effects" in (response.message or "")


@pytest.mark.parametrize(
    "expression",
    [
        ".new += []",
        '(.["a*"].b | select(. == 1)) = 2',
        ".c# |= (. // []) # not null",
        '.new tag = "!!null"',
        '.["#"] |= (. // [])',
    ],
)
def test_edit_when_the_cause_of_an_empty_value_is_unclear_then_lists_it(
    tmp_path: Path, expression: str
) -> None:
    path = write(tmp_path, "a.json", '{"none": null}')

    response = edit(path, expression)

    assert response.changed == 1
    assert "could be such side effects" in (response.message or "")


@pytest.mark.parametrize(
    ("expression", "reason"),
    [
        (".servers[]", "has 3 results"),
        ("select(.missing)", "has no result"),
        (".servers", "returns only the value of"),
        (".ratio", "returns only the value of"),
        ("length", "into a single value"),
        ("keys", "into a list"),
        (".a = ", "expects 2 args"),
        (".a = ]", "bad expression"),
        ("", "expression is required"),
    ],
)
def test_edit_when_result_is_not_the_document_then_is_refused(
    tmp_path: Path, expression: str, reason: str
) -> None:
    path = write(tmp_path, "a.jsonc", SETTINGS)

    with pytest.raises(ToolError, match=reason):
        edit(path, expression)

    assert path.read_text("utf-8") == SETTINGS


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("del(.ids[0])", {"ids": [2**53], "last": 2**53}),
        (".ids |= reverse", {"ids": [2**53, 2**53 + 1], "last": 2**53}),
        (".last = .ids[0]", {"ids": [2**53 + 1, 2**53], "last": 2**53 + 1}),
        (".ids[] += 1", {"ids": [2**53 + 2, 2**53 + 1], "last": 2**53}),
        (
            ".last = (.ids[0] | tostring)",
            {"ids": [2**53 + 1, 2**53], "last": "9007199254740993"},
        ),
        (
            "del(.ids[] | select(. == 9007199254740993))",
            {"ids": [2**53], "last": 2**53},
        ),
    ],
)
def test_edit_when_json_integers_are_equal_as_floats_then_keeps_them_apart(
    tmp_path: Path, expression: str, expected: Any
) -> None:
    text = json.dumps({"ids": [2**53 + 1, 2**53], "last": 2**53})
    path = write(tmp_path, "a.json", text)

    response = edit(path, expression)

    assert json.loads(path.read_text("utf-8")) == expected
    assert response.changed


@pytest.mark.parametrize("name", ["a.json", "a.yaml"])
def test_edit_when_file_is_empty_then_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(ToolError, match="has no data"):
        edit(write(tmp_path, name, ""), ".a = 1")


def test_edit_when_json_has_documents_then_changes_each_on_its_own(
    tmp_path: Path,
) -> None:
    path = write(tmp_path, "a.json", '{"a": 1, "b": 5}\n{"a": 2, "b": 6}\nnull\n')

    response = edit(path, ".a = .b")

    assert path.read_text("utf-8") == '{"a": 5, "b": 5}\n{"a": 6, "b": 6}\nnull\n'
    assert response.changes == ["document 0: .a: 1 -> 5", "document 1: .a: 2 -> 6"]
    assert edit(path, ".c = 1").changes == [
        "document 0: .c: added 1",
        "document 1: .c: added 1",
        'document 2: .: null -> {"c":1}',
    ]


@pytest.mark.parametrize(
    ("index", "expected"),
    [(None, "a: 2 # one\n---\na: 3 # two\n"), (1, "a: 1 # one\n---\na: 3 # two\n")],
)
def test_edit_when_yaml_has_documents_then_changes_all_or_the_chosen_one(
    tmp_path: Path, index: int | None, expected: str
) -> None:
    path = write(tmp_path, "a.yaml", "a: 1 # one\n---\na: 2 # two\n")

    response = edit(
        path, "(.q | select(.z == 1) | .y) = 1 | .a |= . + 1", document_index=index
    )

    assert path.read_text("utf-8") == expected
    assert "document 1: .a: 2 -> 3" in (response.changes or [])
    with pytest.raises(ToolError, match="returns only the value"):
        edit(path, ".a", document_index=index)


def test_edit_when_yaml_loses_an_anchor_that_is_used_then_is_refused(
    tmp_path: Path,
) -> None:
    text = "a: &x {k: 1}\nb: *x\n"
    path = write(tmp_path, "a.yaml", text)

    with pytest.raises(ToolError, match="YAML alias"):
        edit(path, "del(.a)")

    assert path.read_text("utf-8") == text


def test_changes_when_keys_name_credentials_then_hide_the_values(
    tmp_path: Path,
) -> None:
    before: Any = {"s": [{"token": "hunter1"}], "url": "http://a", "x": {}}
    path = write(tmp_path, "a.json", json.dumps(before))

    response = edit(
        path,
        '.s[].token = "hunter2" | .x.sub = {"env": {"A": "hunter3"}, "n": 1}'
        ' | .url = "http://b"',
    )

    assert "hunter" not in response.model_dump_json()
    assert response.changes == [
        ".s[0].token: (hidden) -> (hidden)",
        '.url: "http://a" -> "http://b"',
        '.x.sub: added {"env":"(hidden)","n":1}',
    ]


def test_changes_when_a_value_that_would_be_hidden_is_empty_then_shows_it(
    tmp_path: Path,
) -> None:
    before = {"s": [{"n": 1}, {"env": {"A": "hunter1"}}]}
    path = write(tmp_path, "a.json", json.dumps(before))

    response = edit(path, '(.s[].env | select(.A == "hunter1") | .B) = null')

    assert response.changes == [".s[0].env: added null", ".s[1].env.B: added null"]
    assert "could be such side effects" in (response.message or "")


def test_changes_when_there_are_many_then_counts_the_rest(tmp_path: Path) -> None:
    path = write(tmp_path, "a.json", json.dumps({"l": [{"t": "x" * 900}] * 80}))

    response = edit(path, '.l[].t |= . + "!"')

    assert response.changed == 80
    assert response.changes is not None
    assert response.changes[-1] == "... and 30 more"
    assert len("".join(response.changes)) < 10_000


@pytest.mark.parametrize("name", ["a.jsonc", "a.yaml", "a.toml"])
@pytest.mark.parametrize(
    ("options", "change"),
    [
        ({"operation": "edit", "expression": ".a = 2"}, ".a: 1 -> 2"),
        ({"operation": "set", "key_path": "a", "value": "2"}, ".a: 1 -> 2"),
        ({"operation": "delete", "key_path": "a"}, ".a: removed 1"),
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_dry_run_when_edit_is_fine_then_writes_the_result_to_a_private_file(
    tmp_path: Path,
    temp_folder: Path,
    name: str,
    options: Any,
    change: str,
    newline: str,
) -> None:
    text = '{\n  "a": 1,\n  "b": 3\n}\n' if name == "a.jsonc" else "a = 1\nb = 3\n"
    if name == "a.yaml":
        text = "a: 1\nb: 3\n"
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline=newline)
    before = path.read_bytes()

    response = data(str(path), dry_run=True, **options)

    assert isinstance(response, MutationResponse)
    assert path.read_bytes() == before
    assert response.changes == [change]
    result_file = Path(response.result_file or "")
    assert result_file.parent == temp_folder
    assert result_file.suffix == path.suffix
    if sys.platform != "win32":
        assert stat.S_IMODE(result_file.stat().st_mode) == 0o600
    data(str(path), **options)
    assert path.read_bytes() == result_file.read_bytes() != before


def test_dry_run_when_yaml_repeats_a_key_then_says_why_no_changes_are_listed(
    tmp_path: Path, temp_folder: Path
) -> None:
    path = write(tmp_path, "a.yaml", "a: 1\na: 2\nb: 3\n")

    response = data(str(path), "set", key_path="b", value="4", dry_run=True)

    assert isinstance(response, MutationResponse)
    assert "Cannot list the changes" in (response.message or "")
    [result_file] = temp_folder.iterdir()
    assert result_file.read_text("utf-8") == "a: 1\na: 2\nb: 4\n"


@pytest.mark.parametrize("dry_run", [True, False])
def test_edit_when_result_breaks_the_schema_then_leaves_no_file(
    tmp_path: Path, temp_folder: Path, dry_run: bool
) -> None:
    schema = write(tmp_path, "s.json", '{"properties": {"a": {"type": "integer"}}}')
    path = write(tmp_path, "a.json", '{"a": 1}')
    chosen = {"schema_url": schema.as_uri(), "dry_run": dry_run}

    with pytest.raises(ToolError, match="is not of type 'integer'"):
        edit(path, '.a = "x"', **chosen)

    assert path.read_text("utf-8") == '{"a": 1}'
    assert not list(temp_folder.iterdir())
    assert "Not validated" not in (edit(path, ".a = 2", **chosen).message or "")
    assert "no schema was found" in (edit(path, ".a = 3").message or "")


def test_edit_when_another_program_changes_the_file_then_does_not_overwrite_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write(tmp_path, "a.json", '{"a": 1}')

    def set_slowly(*args: Any) -> str:
        path.write_text('{"a": 7}', encoding="utf-8")
        return set_json_value(*args)

    monkeypatch.setattr(mutation_operations, "set_json_value", set_slowly)

    with pytest.raises(ToolError, match="Another program changed the file"):
        data(str(path), "set", key_path="b", value="2")

    assert path.read_text("utf-8") == '{"a": 7}'


def test_edit_when_file_is_large_then_makes_many_changes_in_one_pass(
    tmp_path: Path,
) -> None:
    projects = {
        f"/code/p{i}": [{"display": "word " * 100, "n": n} for n in range(100)]
        for i in range(100)
    }
    path = write(tmp_path, "a.json", json.dumps(projects, indent=2))
    assert path.stat().st_size > 5_000_000

    start = time.perf_counter()
    response = edit(path, '(.[][] | select(.n > 49) | .level) = "warn"')
    seconds = time.perf_counter() - start

    for entries in projects.values():
        for entry in entries[50:]:
            entry["level"] = "warn"
    assert path.read_text("utf-8") == json.dumps(projects, indent=2)
    assert response.changed == 5000
    # One pass takes two seconds, and a pass for each change would take minutes
    assert seconds < 20


EXPRESSIONS = [
    '.["a"] = {"n": [1, {"k": "v"}]}',
    'del(.. | select(. == "é"))',
    '(.. | select(kind == "seq")) |= reverse',
    '(.. | select(kind == "seq")) |= [0] + . + ["new"]',
    '(.. | select(kind == "seq" and length > 1)) |= [.[0], "mid"] + .[2:]',
    '(.. | select(tag == "!!str")) |= . + "!"',
    '(.. | select(kind == "map")) |= . + {"new": [1]}',
    '(.. | select(kind == "map" and has("b")) | .b) = {"x": {}}',
    'del(.. | select(tag == "!!bool")) | del(.. | select(kind == "seq" and length == 0))',
]


def yq_data(expression: str, text: str, input_format: FormatType) -> list[Any]:
    """Get what yq itself returns."""
    result = run_yq(
        expression,
        input_data=text,
        input_file=None,
        input_format=input_format,
        output_format=FormatType.JSON,
    )
    return decode_json_values(result.stdout)


def write_random(rng: random.Random, name: str, value: Any) -> str:
    if name == "a.jsonc":
        return random_text(rng, value)
    return dump_yaml(value) if name == "a.yaml" else dump_toml(value)


def read_independently(name: str, content: str) -> Any:
    """Read a file without the code that edits it."""
    if name == "a.jsonc":
        return read_without_module(content)
    if name == "a.toml":
        return tomllib.loads(content)
    [value] = yq_data(".", content, FormatType.YAML)
    return value


@pytest.mark.parametrize(
    ("name", "seeds"), [("a.jsonc", 240), ("a.yaml", 60), ("a.toml", 120)]
)
def test_edit_when_data_and_expression_are_random_then_holds_what_yq_returns(
    tmp_path: Path, name: str, seeds: int
) -> None:
    path = tmp_path / name
    edited = 0
    for seed in range(seeds):
        rng = random.Random(seed)
        # yq cannot copy such a large integer, and TOML has no null
        source = json.dumps({"r": random_data(rng, 4)}).replace(str(2**70), "77")
        if name == "a.toml":
            source = source.replace("null", "7")
        before = json.loads(source)
        # The editor reads JSON in another way if it has such an integer
        large = {"large": 2**70} if name == "a.jsonc" and seed % 2 else {}
        before |= large
        text = write_random(rng, name, before)
        path.write_text(text, encoding="utf-8")
        expression = rng.choice(EXPRESSIONS)
        try:
            [expected] = yq_data(expression, source, FormatType.JSON)
        except YQExecutionError:
            continue

        response = edit(path, expression)

        after = read_independently(name, path.read_text("utf-8"))
        assert after == expected | large, (seed, expression, text)
        for change in response.changes or []:
            key_path, _, what = change.partition(": ")
            if key_path != change:
                holder = before if what.startswith("removed") else after
                locate_existing(holder, parse_key_path(key_path))
        edited += response.changed != 0
    assert edited > seeds / 3
