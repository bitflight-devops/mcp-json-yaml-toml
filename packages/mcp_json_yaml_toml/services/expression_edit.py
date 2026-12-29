"""Edits that a yq expression describes, for the ``data`` tool."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import toml_as_yaml
from mcp_json_yaml_toml.backends.yq_process import decode_json_values, run_yq
from mcp_json_yaml_toml.data_edits import (
    Edits,
    apply_edits,
    find_edits,
    is_same,
    is_same_kind,
)
from mcp_json_yaml_toml.json_text import (
    Document,
    edit_document,
    read_documents,
    replace_document,
)
from mcp_json_yaml_toml.key_paths import delete_expression, is_wildcard, yq_path
from mcp_json_yaml_toml.toml_utils import edit_toml
from mcp_json_yaml_toml.yaml_utils import load_yaml_documents, write_flow

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["Edited", "edit_text"]

MISSING = object()

TEXT = r"\"(?:\\.|[^\"\\])*\""
# Comparisons and comments write no empty value. A "#" in a text or a key is no comment
COMPARED = re.compile(
    rf"[=!]=\s*(?:{TEXT}|null\b|\[\s*\])|(?P<text>{TEXT})|(?<![^\s()\[\]{{}},;|\"])#.*"
)

# Where the rest can write one. "a[]" only looks
EMPTY_LIST = re.compile(r"(?<![\w.?\"\])}])\[\s*\]")
NULL = re.compile(r"(?<![\w.])null\b")

KINDS: dict[type, str] = {dict: "map", list: "seq"}
KIND_NAMES = {"map": "mapping", "seq": "list", "scalar": "single value"}

# yq reads JSON numbers as 64-bit floats
MAX_JSON_INTEGER = 2**53

NO_DATA = "The file has no data. Use operation='set'"

HELP = (
    "It must return the whole document with the changes, such as '.a.b = 1', "
    "'del(.a)' or '(.list[] | select(.old) | .size) |= . + 1'"
)


@dataclass(frozen=True)
class Edited:
    """The content of a file after an edit.

    Attributes:
        content: The new text.
        old: The documents before the edit, or None if nobody needed them yet.
        new: The documents after it.
        notes: What the caller of the tool must know about the edit.
    """

    content: str
    old: list[Any] | None = None
    new: list[Any] | None = None
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Source:
    """What yq reads, and the expression that changes it.

    Attributes:
        text: The text, which has at least one document.
        format: Its format for yq.
        expression: The expression from the caller.
        document_index: The YAML document to change, or None for all.
    """

    text: str
    format: FormatType
    expression: str
    document_index: int | None = None

    @property
    def target(self) -> str:
        """The yq expression for the documents to change."""
        if self.document_index is None:
            return "."
        return f"select(documentIndex == {self.document_index})"

    @property
    def wrapped(self) -> str:
        """The expression in brackets. It can end with a comment."""
        return f"({self.expression}\n)"

    def run(self, expression: str, output_format: FormatType) -> str:
        """Run a yq expression on the text.

        Raises:
            YQExecutionError: If it fails.
        """
        return run_yq(
            expression,
            input_data=self.text,
            input_file=None,
            input_format=self.format,
            output_format=output_format,
            options=("-I0",) if output_format == FormatType.JSON else (),
            has_file_content=True,
        ).stdout

    def results(self, value: str) -> list[list[tuple[Any, Any]]]:
        """Get the path and a value of each result, for each document.

        Args:
            value: yq expression for the value.

        Raises:
            YQExecutionError: If the expression of the caller fails.
        """
        # A yq mapping would lose keys here: "*" in the data replaces its neighbors
        results = f"[{self.wrapped} | (path, {value})]"
        try:
            if self.format == FormatType.JSON:
                found = decode_json_values(self.run(f". |= {results}", self.format))
            else:
                found = load_yaml_documents(
                    self.text, f"{self.target} | (. |= {results})"
                )
        except YQExecutionError:
            # Alone, it gives an error that says nothing about the text around it
            self.run(self.expression, self.format)
            raise
        return [list(zip(each[::2], each[1::2], strict=True)) for each in found]


def check_results(found: list[tuple[Any, Any]], old: Any, new_kind: str) -> None:
    """Check that an expression returned one whole document.

    Args:
        found: Its results, each with a path.
        old: The document before.
        new_kind: yq's name for the kind of the first result.

    Raises:
        ValueError: If it did not.
    """
    if len(found) != 1:
        count = f"{len(found)} results" if found else "no result"
        raise ValueError(f"The expression has {count}. {HELP}")
    if path := found[0][0]:
        raise ValueError(
            f"The expression returns only the value of {yq_path(tuple(path))}. {HELP}"
        )
    if new_kind == "scalar" or new_kind != KINDS.get(type(old), new_kind):
        raise ValueError(
            f"The expression turns the document into a {KIND_NAMES[new_kind]}. {HELP}"
        )


def kind_of(value: Any) -> str:
    """Get yq's name for the kind of a value."""
    return KINDS.get(type(value), "scalar")


def new_empties(
    old: Any, new: Any, path: tuple[str | int, ...] = ()
) -> Iterator[tuple[str | int, ...]]:
    """Find the nulls and empty lists that are new, also in new containers.

    yq adds them where an expression only looks, such as at the ``env`` that some items
    lack in ``(.items[] | .env | select(.A) | .B) = 1``. It adds no empty mapping.

    Yields:
        The path of each one.
    """
    if new is None or new == []:
        if old is MISSING or (old is None and new is not None):
            yield path
        return
    if not isinstance(new, dict | list) or is_same(old, new):
        return
    if is_same_kind(old, new):
        before = dict(old.items() if isinstance(old, dict) else enumerate(old))
    elif old is MISSING or old is None:
        before = {}
    else:
        return
    for key, value in new.items() if isinstance(new, dict) else enumerate(new):
        yield from new_empties(before.get(key, MISSING), value, (*path, key))


def value_at(data: Any, path: tuple[str | int, ...]) -> Any:
    """Get the value that a path leads to, or ``MISSING``."""
    for part in path:
        if not isinstance(data, dict | list):
            return MISSING
        try:
            data = data[part]
        except (KeyError, IndexError):
            return MISSING
    return data


def find_side_effects(
    source: Source, empties: dict[tuple[str | int, ...], Any]
) -> set[tuple[str | int, ...]]:
    """Find the new empty values that the expression did not write itself.

    A second run starts with a marked empty value in each of these places: ``~``, which
    yq reads as null, or a tagged value in place of a list. An expression that writes
    there replaces the mark, and one that only looks leaves it.

    Args:
        source: The text and the expression.
        empties: The new empty values by their path, which starts with the index of the
            document.

    Raises:
        YQExecutionError: If the expression cannot run with the marks.
    """
    marks = [
        f"with(select(documentIndex == {index}); {yq_path(tuple(path))}"
        f' |= ("{"~" if value is None else "!looked ~"}" | from_yaml))'
        for (index, *path), value in empties.items()
    ]
    left = (
        '[.. | select(tag == "!!null" or tag == "!looked") | select(to_string == "~")'
        " | path]"
    )
    found = decode_json_values(
        source.run(
            f"{' | '.join(marks)} | {source.target} |= {source.wrapped}"
            f" | . |= [{left}]",
            FormatType.JSON,
        )
    )
    # yq gives a YAML key such as 1 as a number
    left_marks = {
        (index, *map(str, path))
        for index, [paths] in enumerate(found)
        for path in paths
    }
    return {path for path in empties if (path[0], *map(str, path[1:])) in left_marks}


def without_side_effects(
    old: Any, new: Any, path: tuple[str | int, ...], places: set[tuple[str | int, ...]]
) -> Any:
    """Get the new data without some empty values, and without what only holds them.

    An empty list item stays if there is another item after it.
    """
    if path in places:
        return old
    if not isinstance(new, dict | list) or not new or is_same(old, new):
        return new
    is_new = not is_same_kind(old, new)
    if isinstance(new, dict):
        kept: Any = {}
        for key, value in new.items():
            before = MISSING if is_new else old.get(key, MISSING)
            item = without_side_effects(before, value, (*path, key), places)
            if item is not MISSING:
                kept[key] = item
    else:
        kept = [
            without_side_effects(
                old[index] if not is_new and index < len(old) else MISSING,
                value,
                (*path, index),
                places,
            )
            for index, value in enumerate(new)
        ]
        while kept and kept[-1] is MISSING:
            kept.pop()
        kept = [None if item is MISSING else item for item in kept]
    return old if is_new and not kept else kept


def clean(
    source: Source, documents: dict[int, tuple[Any, Any]]
) -> tuple[dict[int, Any], list[str]]:
    """Take the side effects of yq out of the new data.

    Args:
        source: The text and the expression.
        documents: The data of each changed document before and after, by its index.

    Returns:
        The new data of each document, and what to tell the caller about it.
    """
    cleaned = {index: new for index, (_, new) in documents.items()}
    empties: dict[tuple[str | int, ...], Any] = {
        (index, *path): value_at(new, path)
        for index, (old, new) in documents.items()
        for path in new_empties(old, new)
        if path
    }
    if not empties:
        return cleaned, []
    # yq has no plain path for a new key with a wildcard in it
    marked = {k: v for k, v in empties.items() if not any(map(is_wildcard, k))}
    try:
        places = find_side_effects(source, marked) if marked else set()
    except YQExecutionError:
        marked, places = {}, set()
    # The mark also stays if the expression writes only where a value is missing
    writes = COMPARED.sub(lambda found: found["text"] or '""', source.expression)
    unclear = {
        path
        for path in places
        if (NULL if empties[path] is None else EMPTY_LIST).search(writes)
    }
    places -= unclear
    notes = []
    if unclear or len(marked) < len(empties):
        notes.append(
            "yq adds empty values where an expression only looks. Check those in the "
            "changes, because they could be such side effects"
        )
    for index, (old, new) in documents.items():
        cleaned[index] = without_side_effects(old, new, (index,), places)
    left_out = [
        path
        for path in places
        if value_at(cleaned[int(path[0])], path[1:]) != empties[path]
    ]
    if left_out:
        notes.append(
            f"Left out {len(left_out)} empty values that yq adds where an expression "
            "only looks, assigns a missing value, or writes only where a value is "
            "missing, such as at "
            f"{yq_path(min(left_out, key=str)[1:])}. If one belongs there, add it with "
            "operation='set'"
        )
    return cleaned, notes


def scalars(value: Any) -> Iterator[Any]:
    """Get all values in data that are not containers.

    Yields:
        Each value.
    """
    if isinstance(value, dict | list):
        for item in value.values() if isinstance(value, dict) else value:
            yield from scalars(item)
    else:
        yield value


def new_values(edits: Edits) -> Iterator[Any]:
    """Get all values that edits write.

    Yields:
        Each value.
    """
    yield from edits.replaced.values()
    yield from (value for _, value in edits.added)
    for inside in edits.inside.values():
        yield from new_values(inside)


def check_exact(original: Any, read_by_yq: Any, edits: Edits) -> None:
    """Check that no new value has a number or text that yq cannot read exactly.

    Raises:
        ValueError: If one has, because the file would get the wrong value.
    """
    inexact = {
        json.dumps(read): exact
        for exact, read in zip(scalars(original), scalars(read_by_yq), strict=False)
        if exact != read
    }
    if not inexact:
        return
    for value in scalars(list(new_values(edits))):
        if (text := json.dumps(value)) in inexact:
            raise ValueError(
                f"yq reads {json.dumps(inexact[text])} as {text}, so the expression "
                "would write the wrong value. Copy it with operation='set'"
            )


def json_source(documents: list[Document], expression: str) -> tuple[Source, list[Any]]:
    """Get what yq reads for JSON documents, and the data that it finds there."""
    exact = [document.value for document in documents]
    if any(isinstance(n, int) and abs(n) > MAX_JSON_INTEGER for n in scalars(exact)):
        # Two such numbers can be the same for yq in JSON, but not in YAML
        text = "".join(
            f"---\n{write_flow(value, tag_times=False)}\n" for value in exact
        )
        return Source(text, FormatType.YAML, expression), load_yaml_documents(text)
    # Without comments, which yq cannot read in JSON
    text = "".join(document.plain for document in documents)
    source = Source(text, FormatType.JSON, expression)
    return source, decode_json_values(source.run(".", FormatType.JSON))


def edit_json(text: str, expression: str) -> Edited:
    """Change JSON text, and leave the rest of it as it is."""
    documents = read_documents(text)
    if not documents:
        raise ValueError(NO_DATA)
    source, before = json_source(documents, expression)
    results = source.results(".")
    changed = {}
    for index, (old, found) in enumerate(zip(before, results, strict=True)):
        new_kind = kind_of(found[0][1]) if found else ""
        check_results(found, old, new_kind)
        changed[index] = (old, found[0][1])
    cleaned, notes = clean(source, changed)

    texts = []
    values = []
    for index, document in enumerate(documents):
        old, new = before[index], cleaned[index]
        if not is_same_kind(old, new):
            edited, value = replace_document(document, new)
        else:
            edits = find_edits(old, new)
            check_exact(document.value, old, edits)
            edited, value = edit_document(document, edits)
        texts.append(edited)
        values.append(value)
    return Edited(
        "".join(texts), [document.value for document in documents], values, notes
    )


def edit_toml_text(text: str, expression: str) -> Edited:
    """Change TOML text, and keep its comments and layout.

    Raises:
        ValueError: If the text would not hold the new data.
    """
    # yq cannot read local dates and times in TOML
    source = Source(toml_as_yaml(text, tag_times=True), FormatType.YAML, expression)
    [old] = load_yaml_documents(source.text)
    [found] = source.results(".")
    check_results(found, old, kind_of(found[0][1]) if found else "")
    cleaned, notes = clean(source, {0: (old, found[0][1])})
    edits = find_edits(old, cleaned[0])
    if not edits:
        return Edited(text, [old], [old], notes)
    content = edit_toml(text, edits)
    new = tomllib.loads(content)
    if find_edits(apply_edits(old, edits), new):
        raise ValueError("The file has a layout that this edit cannot keep")
    return Edited(content, [old], [new], notes)


def edit_yaml(text: str, expression: str, document_index: int | None) -> Edited:
    """Change YAML text with yq, which keeps comments and anchors."""
    source = Source(text, FormatType.YAML, expression, document_index)
    old = load_yaml_documents(text)
    if not old:
        raise ValueError(NO_DATA)
    indexes = range(len(old)) if document_index is None else [document_index]
    results = source.results("kind")
    for index, found in zip(indexes, results, strict=True):
        check_results(found, old[index], found[0][1] if found else "")
    content = source.run(f"{source.target} |= {source.wrapped}", FormatType.YAML)
    new = load_edited(content)

    cleaned, notes = clean(source, {i: (old[i], new[i]) for i in indexes})
    steps = [
        f"with(select(documentIndex == {index}); {step})"
        for index, data in cleaned.items()
        if is_same_kind(new[index], data)
        for step in clean_steps(find_edits(new[index], data))
    ]
    if steps:
        content = Source(content, FormatType.YAML, "").run(
            " | ".join(steps), FormatType.YAML
        )
        new = load_edited(content)
    unchanged = all(map(is_same, old, new)) if steps else False
    if unchanged or content == source.run(".", FormatType.YAML):
        return Edited(text, old, old, notes)
    return Edited(content, old, new, notes)


def load_edited(content: str) -> list[Any]:
    """Load YAML that yq wrote.

    Raises:
        ValueError: If it cannot be read again.
    """
    try:
        return load_yaml_documents(content)
    except YQExecutionError as e:
        raise ValueError(
            f"The result is not valid YAML ({e}). If the expression removes a value that "
            "other places in the file use through a YAML alias, change those first"
        ) from e


def clean_steps(edits: Edits, parents: tuple[str | int, ...] = ()) -> list[str]:
    """Write the yq expressions that take side effects out of YAML, the last first."""
    steps = [
        step
        for key, inside in edits.inside.items()
        for step in clean_steps(inside, (*parents, key))
    ]
    steps += [f"{yq_path((*parents, key))} = null" for key in edits.replaced]
    steps += [
        delete_expression((*parents, key))
        for key in sorted(edits.removed, reverse=True)
    ]
    return steps


def edit_text(
    text: str, expression: str, input_format: FormatType, document_index: int | None
) -> Edited:
    """Change the content of a file with a yq expression.

    Each document is changed on its own. The content is the same text if the data stays
    the same.

    Args:
        text: The content, with one kind of line break.
        expression: yq expression that returns the changed document.
        input_format: Format of the content.
        document_index: YAML document to change. All are changed without it.

    Raises:
        TypeError: If the result has a value that the format cannot store.
        ValueError: If the file has no data, if the expression does not return one whole
            document, or if the edit cannot keep the rest of the file.
        YQExecutionError: If yq cannot read the file or run the expression.
    """
    if input_format == FormatType.TOML:
        return edit_toml_text(text, expression)
    if input_format == FormatType.JSON:
        return edit_json(text, expression)
    return edit_yaml(text, expression, document_index)
