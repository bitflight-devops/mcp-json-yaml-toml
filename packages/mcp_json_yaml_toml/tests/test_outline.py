"""Tests of how Python hands a file to ``jyt-core`` and passes on its outline.

What an outline says is tested in ``blood/``. ``scripts/build_core.sh`` builds the program.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import tracemalloc
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends import core
from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.models.responses import DataResponse
from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.server import data, data_schema

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

LOG = "".join(
    json.dumps(
        {"type": "user", "lang": "en", "text": f"t{n}"}
        if n % 3
        else {"type": "tool", "lang": "en", "ms": n}
    )
    + "\n"
    for n in range(60)
)


def outline(path: Path, content: Any, **options: Any) -> DataResponse:
    text = content if isinstance(content, str) else json.dumps(content)
    path.write_text(text, encoding="utf-8")
    response = data(str(path), **options)
    assert isinstance(response, DataResponse)
    return response


def test_outline_when_a_log_has_kinds_then_describes_each(tmp_path: Path) -> None:
    text = outline(tmp_path / "a.jsonl", LOG).result

    assert text.startswith(
        "60 records, one on each line and all different, of 2 kinds by .type"
    )
    blocks = [block.splitlines() for block in text.split("\n\n")]
    assert [
        'select(.type == "tool")  20x',
        '  20x in lines 1 to 58: {"type":"tool","lang":"en","ms":0}',
    ] in blocks
    assert [
        'select(.type == "user")  40x',
        '  40x in lines 2 to 60: {"type":"user","lang":"en","text":"t1"}',
    ] in blocks


def test_outline_when_the_caller_names_a_field_then_it_tells_the_kinds_apart(
    tmp_path: Path,
) -> None:
    response = outline(tmp_path / "a.jsonl", LOG, kinds_by=".lang")

    assert "of 1 kinds by .lang." in response.result


def test_outline_when_it_is_long_then_each_page_has_the_rest(tmp_path: Path) -> None:
    content = {
        f"part{i}": {f"p{i}k{j}": j % 2 or "x" * j for j in range(40)}
        for i in range(12)
    }
    path = tmp_path / "a.json"

    first = outline(path, content)
    texts = [outline(path, content, page=n + 1).result for n in range(first.pages)]

    assert first.pages > 1
    assert texts[0] == first.result
    assert all(len(text) < 10_000 for text in texts)
    found = {line.split("  ")[0] for text in texts for line in text.splitlines()}
    assert found >= {f".part{i}.p{i}k{j}" for i in range(12) for j in range(40)}
    with pytest.raises(ToolError, match=f"The last one is {first.pages}"):
        outline(path, content, page=first.pages + 1)


def test_outline_when_the_file_has_faults_then_the_advisory_names_them(
    tmp_path: Path,
) -> None:
    response = outline(tmp_path / "a.yaml", "a: 1\nb: [1,\n2\n]\na: 2\n")

    assert ".a is there twice in one object: see line 5." in str(response.advisory)
    assert "Not indented enough for YAML 1.2" in str(response.advisory)


def test_outline_when_the_file_is_sound_then_there_is_no_advisory(
    tmp_path: Path, empty_schema_store: None
) -> None:
    assert outline(tmp_path / "a.json", [1]).advisory is None


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("a.json", '{"a": 1, "$schema": "./own.json"}'),
        ("a.jsonc", '// one\n{"$schema": "./own.json", "a": 1,}'),
        ("a.yaml", "# yaml-language-server: $schema=./own.json\na: 1\n"),
        ("a.toml", "#:schema ./own.json\na = 1\n"),
    ],
)
@pytest.mark.parametrize("options", [{}, {"key_path": "a"}])
def test_outline_when_the_file_names_its_schema_then_schema_info_has_it(
    tmp_path: Path, name: str, content: str, options: dict[str, Any]
) -> None:
    info = outline(tmp_path / name, content, **options).schema_info

    assert info is not None
    assert info.source == "content"
    assert info.url == "./own.json"


def test_outline_when_a_log_takes_long_then_the_schema_search_does_not_wait_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    searched = threading.Event()
    find_schemas, run_core = SchemaManager.find_schemas, core.run_core

    def search(*args: Any, **options: Any) -> Any:
        found = find_schemas(*args, **options)
        searched.set()
        return found

    def outline_after_the_search(arguments: list[str]) -> bytes:
        assert searched.wait(timeout=5)
        return run_core(arguments)

    monkeypatch.setattr(SchemaManager, "find_schemas", search)
    monkeypatch.setattr(core, "run_core", outline_after_the_search)

    assert "60" in outline(tmp_path / "a.jsonl", LOG).result


@pytest.mark.parametrize("name", ["a.json", "a.toml"])
def test_outline_when_the_file_is_large_then_this_process_does_not_hold_it(
    tmp_path: Path, empty_schema_store: None, name: str
) -> None:
    text = "x" * 4_000_000
    content = f'"$schema" = "./own.json"\na = "{text}"\n'
    if name == "a.json":
        content = f'{{"$schema": "./own.json", "a": "{text}"}}'
    path = tmp_path / name
    path.write_text(content, "utf-8")
    del content

    tracemalloc.start()
    data(str(path))
    _, most = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert most < len(text) / 2


@pytest.mark.parametrize(
    ("name", "content", "options", "message"),
    [
        ("a.json", "{", {}, "Line 1 cannot be read"),
        ("a.json", '{"a": 1}', {"key_path": "b"}, "The file has nothing at b"),
        (
            "a.json",
            '{"a": 1}',
            {"key_path": "a | keys"},
            "The key path a | keys cannot",
        ),
        ("a.json", '{"a": 1}', {"document_index": 0}, "Only a YAML file has documents"),
        ("a.yaml", "a: 1\n", {"document_index": 1}, "it has 1 documents"),
    ],
)
def test_outline_when_there_is_none_then_the_error_is_that_of_the_program(
    tmp_path: Path, name: str, content: str, options: dict[str, Any], message: str
) -> None:
    with pytest.raises(ToolError, match=message.replace("|", r"\|")):
        outline(tmp_path / name, content, **options)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "key_path"),
    [
        ([{"n": 1}, {"n": 2}], None),
        ({f"s {i}": {"n": i} for i in range(25)}, None),
        ({"a": {"b c": [{"n": 1}, {"n": 2}]}}, "a"),
        ({"items": [{"a": 1}, "s", 3], "x": [[[1]], [[{"a": 2}]]]}, None),
        ({"a": [{"id": 1, "b": [1]}, {"id": 2, "b": [2, 3]}]}, "a[-1]"),
        ([json.loads(line) for line in LOG.splitlines()], None),
        (
            {
                "a.b": {"with space": [1, 2], "1": "x", "it's": False, 'q"': 1},
                "jobs": {"x/y": {"on": 1}, "z": {"on": 2, "off": [{"q": 1}, {"q": 2}]}},
            },
            None,
        ),
    ],
)
def test_outline_paths_when_yq_follows_them_then_it_finds_as_many_values(
    tmp_path: Path, content: Any, key_path: str | None
) -> None:
    path = tmp_path / "a.json"

    for line in outline(path, content, key_path=key_path).result.splitlines():
        yq_path, described = line.split("  ", 1)
        count = re.search(r"(?:^|, )(\d+)x", described)
        assert count, line
        # yq gives null where an object has not the field
        query = f"[{yq_path} | select(. != null)] | length"
        found = execute_yq(query, input_file=path, input_format=FormatType.JSON)
        assert found.data == int(count[1]), line


@pytest.mark.parametrize(
    ("program", "message"),
    [
        pytest.param(
            "no program", "has no program that reads files for", id="there is none"
        ),
        pytest.param(__file__, "could not be run", id="it cannot run"),
    ],
)
def test_outline_when_the_program_is_missing_then_says_what_can_be_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str, message: str
) -> None:
    monkeypatch.setattr(core, "CORE_PATH", Path(program))

    with pytest.raises(ToolError, match=message):
        outline(tmp_path / "a.json", {"a": 1})
    assert data_schema("validate", str(tmp_path / "a.json"))["parses"] is True


@pytest.mark.parametrize(
    ("end", "code"),
    [
        pytest.param("os._exit(134)", 134, id="with a code of its own"),
        pytest.param(
            "os.abort()",
            -6,
            id="by a signal",
            marks=[
                pytest.mark.e2e,
                pytest.mark.skipif(
                    sys.platform == "win32", reason="Windows has no signals"
                ),
            ],
        ),
    ],
)
def test_outline_when_the_program_breaks_down_then_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, end: str, code: int
) -> None:
    """Python is the program here. It runs the file with the name of the first argument."""
    (tmp_path / "outline").write_text(
        f"import os, sys\nprint('blood trap: x', file=sys.stderr, flush=True)\n{end}\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "CORE_PATH", Path(sys.executable))

    with pytest.raises(ToolError, match=f"exit code {code}: blood trap: x"):
        outline(tmp_path / "a.json", {"a": 1})


def test_outline_when_the_program_takes_too_long_then_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Python is the program here, because on Windows an outline can be done in time."""
    (tmp_path / "outline").write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "CORE_PATH", Path(sys.executable))
    monkeypatch.setattr(core, "CORE_SECONDS", 0)

    with pytest.raises(ToolError, match="took longer than 0 seconds"):
        outline(tmp_path / "a.json", {"a": 1})


ODD_KEY = 'Zürich ✓ "a\\b\\" %PATH% $HOME \' ^&|<>'


@pytest.mark.e2e
@pytest.mark.parametrize("suffix", ["json", "yaml"])
def test_outline_when_names_are_hard_to_pass_to_a_program_then_finds_them(
    home: Path, start_server: Callable[..., MCPClient], suffix: str
) -> None:
    path = home / f"Ordner ü ✓ 'x' %TEMP% ^&.{suffix}"
    path.write_text(json.dumps({ODD_KEY: {"port": 80}}), encoding="utf-8")
    key_path = f"[{json.dumps(ODD_KEY, ensure_ascii=False)}].port"

    found = start_server().call_tool(
        "data", {"file_path": str(path), "key_path": key_path}
    )

    assert found["result"] == f".{key_path}  number, 1x: 80\n"


@pytest.mark.e2e
@pytest.mark.parametrize("levels", [245, 300])
def test_outline_when_aliases_add_many_levels_then_the_stack_is_large_enough(
    tmp_path: Path, levels: int
) -> None:
    """The stack is smallest on Windows. Each level here is a mapping that merges another one."""
    lines = ["l0: &l0 {end: 1}"]
    for i in range(1, levels):
        lines += [f"m{i}: &m{i} {{c: *l{i - 1}}}", f"l{i}: &l{i} {{<<: *m{i}}}"]
    path = tmp_path / "chained.yaml"
    path.write_text("\n".join(lines), encoding="utf-8")
    command = [str(core.CORE_PATH), "outline", str(path), "--key"]

    done = subprocess.run(
        [*command, ".c".join([f"l{levels - 1}"] + [""] * (levels - 1)) + ".end"],
        capture_output=True,
        text=True,
        check=False,
    )

    if levels < 250:
        assert "  number, 1x: 1" in done.stdout
    else:
        assert "make more than 500 levels" in done.stderr


@pytest.mark.e2e
def test_outline_when_the_file_has_windows_line_ends_then_lines_are_right(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    log = home / "app.jsonl"
    log.write_bytes(b'\xef\xbb\xbf{"a": 1}\r\n\r\n{"a": 2}\r\n{"a"')
    toml = home / "app.toml"
    toml.write_bytes(b"[a]\r\nb = 1\r\n")
    server = start_server()

    of_log = server.call_tool("data", {"file_path": str(log)})
    of_toml = server.call_tool("data", {"file_path": str(toml)})

    assert "  .a: 1 1x in line 1, 2 1x in line 3" in of_log["result"].split("\n")
    assert "Line 4 is left out" in of_log["advisory"]
    assert ".a.b  number, 1x: 1" in of_toml["result"].split("\n")


# The system counts the memory of a program that starts another one as the other's. So a small one starts it
WITH_PEAK = """
import resource, subprocess, sys
subprocess.run(sys.argv[1:], check=True)
print(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss, file=sys.stderr)
"""


def outline_in_little_memory(log: Path, *, most_mb: int) -> str:
    """The memory in use is compared only on Linux."""
    command = [str(core.CORE_PATH), "outline", str(log)]
    if sys.platform == "linux":
        command = [sys.executable, "-c", WITH_PEAK, *command]

    done = subprocess.run(command, capture_output=True, check=True, text=True)
    if sys.platform == "linux":
        assert int(done.stderr) < most_mb * 1024
    text: str = json.loads(done.stdout)["text"]
    return text


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("before", "times", "records"),
    [
        pytest.param("", 20_000, 1_200_000, id="sound"),
        pytest.param("x\n" * 5_000_000, 1, 60, id="mostly-broken-lines"),
    ],
)
def test_outline_when_the_file_is_large_then_memory_stays_small(
    tmp_path: Path, before: str, times: int, records: int
) -> None:
    """The sound file is larger than the limit."""
    log = tmp_path / "large.jsonl"
    log.write_text(before + LOG * times, encoding="utf-8")
    text = outline_in_little_memory(log, most_mb=50)

    assert re.match(rf"{records} records, .* of 2 kinds by \.type", text)


def test_outline_when_much_space_stands_before_a_value_then_it_is_read(
    tmp_path: Path,
) -> None:
    """The space is longer than the longest value."""
    found = outline(tmp_path / "a.json", f"[1,{' ' * 70_000_000}\n2]")

    assert found.result == ".  list, 1x\n.[]  number, 2x: 1 1x, 2 1x\n"


def test_outline_when_a_value_is_too_long_then_names_its_line(tmp_path: Path) -> None:
    with pytest.raises(ToolError, match=r"Line 5 cannot be read: a value is longer"):
        outline(tmp_path / "a.json", f'[\n1,\n\n\n"{"x" * 70_000_000}"\n]')


@pytest.mark.e2e
def test_outline_when_many_fields_have_one_long_text_then_memory_stays_small(
    tmp_path: Path,
) -> None:
    log = tmp_path / "long.jsonl"
    log.write_text(
        "".join(f'{{"text{i}": "{"x" * 5_000_000}"}}\n' for i in range(19)),
        encoding="utf-8",
    )

    text = outline_in_little_memory(log, most_mb=80)

    assert '  1x in line 19: {"text18":"xxx' in text


@pytest.mark.e2e
@pytest.mark.parametrize("pairs", [64, 125])
def test_outline_when_many_fields_have_many_values_then_counts_are_near_in_little_memory(
    tmp_path: Path, pairs: int
) -> None:
    """64 pairs take all the room for values. 125 pairs would take 250 MB, if each was kept."""

    def records(fields: str, values: int, times: int) -> str:
        """Each value is there so many times, in no order."""
        return "".join(
            f"{{{fields}}},\n".replace("#", str(i * 7919 % values))
            for i in range(values * times)
        )

    # If all had one type, their names would be data, and one line would describe them
    many = ", ".join(f'"number{i}": #, "text{i}": "#"' for i in range(pairs))
    few = ", ".join(f'"few{i}": #, "small{i}": "#"' for i in range(50))
    log = tmp_path / "different.json"
    # The first record puts the fields with few values on the first page
    log.write_text(
        "["
        + records(few, 1, 1)
        + records(many, 41_000, 1)
        # A count is never more than the records, so half of the values come again
        + records(many, 20_500, 1)
        + records(few, 1_000, 2)
        + "{}]",
        encoding="utf-8",
    )

    text = outline_in_little_memory(log, most_mb=200)

    def counts(names: str) -> list[int]:
        """One for each line of these fields: 0 if it names none."""
        lines = re.findall(rf"^\.\[\]\.(?:{names})\d+  .*", text, re.MULTILINE)
        found = [re.search(r", (?:about )?(\d+) different", line) for line in lines]
        return [int(number[1]) if number else 0 for number in found]

    assert counts("few|small") == [pytest.approx(1_000, rel=0.06)] * 100
    large = counts("number|text")
    assert large
    assert large == [pytest.approx(41_000, rel=0.06)] * len(large)


RECORD = (
    r'{"é\"": 1.50e3, "t": "x\n\"y\u00e9", "l": [true, null, [-0]], "o": {"k": {}}}'
)


@pytest.mark.parametrize(
    ("suffix", "start", "entry", "end", "described"),
    [
        pytest.param(
            "json",
            '", "r": [',
            f"{RECORD}, // why\n",
            "]}",
            [
                ".r  list, 1x",
                '.r[]  object, <n>x; holds: .["é\\""] .t .l .o',
                '.r[]["é\\""]  number, <n>x: 1.50e3',
                '.r[].t  string, <n>x: "x\\n\\"yé"',
                ".r[].l  list, <n>x",
                ".r[].l[]  list <n>x or boolean <n>x or null <n>x, <3n>x: true <n>x, null <n>x",
                ".r[].l[][]  number, <n>x: -0",
                ".r[].o  object, <n>x; holds: .k",
                ".r[].o.k  object, <n>x",
            ],
            id="records",
        ),
        pytest.param(
            "jsonl",
            '"}\n',
            f"{RECORD}\n",
            "",
            [
                ".  <n+1>x",
                '  <n>x in lines 2 to <n+1>: {"é\\"":1.50e3,"t":"x\\n\\"yé","l":[true,null,"… 1 more"],"o":{"k":{}}}',
                (
                    "  values: .l[] a list <n>x in lines 2 to <n+1>, a boolean <n>x in lines 2 to <n+1>, "
                    "true:<n> null:<n>"
                ),
            ],
            id="lines",
        ),
        pytest.param(
            "json",
            '", "r": [',
            r'-1.50e3, "x\n\"y\u00e9", false, ',
            "]}",
            [
                ".r  list, 1x",
                (
                    ".r[]  string <n>x or number <n>x or boolean <n>x, <3n>x: "
                    '-1.50e3 <n>x, "x\\n\\"yé" <n>x, false <n>x'
                ),
            ],
            id="values",
        ),
    ],
)
def test_outline_when_an_entry_stands_anywhere_in_a_file_then_it_is_read_right(
    tmp_path: Path, suffix: str, start: str, entry: str, end: str, described: list[str]
) -> None:
    """The program reads a file in pieces. Every third byte of an entry is once the last of one."""
    size = len(entry.encode())
    n = 1_200_000 // size
    file = tmp_path / f"a.{suffix}"
    numbers = {"<n>": n, "<3n>": 3 * n, "<n+1>": n + 1}
    for name, number in numbers.items():
        described = [line.replace(name, str(number)) for line in described]

    for before in range(0, size, 3):
        text = f'{{"p": "{"x" * before}{start}{entry * n}{end}'
        file.write_text(text, encoding="utf-8")

        lines = core.outline(file).text.splitlines()

        entries = [
            line for line in lines[2:] if not line.startswith("  1x in line 1: ")
        ]
        assert sorted(entries) == sorted(described), before


@pytest.mark.parametrize("first", ["{x: 1}", "{}"])
def test_outline_when_a_few_merge_keys_ask_for_endless_work_then_refuses(
    tmp_path: Path, first: str
) -> None:
    path = tmp_path / "doubled.yaml"
    path.write_text(
        f"a0: &a0 {first}\n"
        + "".join(
            f"a{i}: &a{i} {{<<: [*a{i - 1}, *a{i - 1}]}}\n" for i in range(1, 41)
        ),
        encoding="utf-8",
    )

    with pytest.raises(ToolError, match="merge keys bring in more than 50000000"):
        outline(path, path.read_text(encoding="utf-8"))
