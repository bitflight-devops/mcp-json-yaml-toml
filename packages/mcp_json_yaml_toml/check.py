"""The command ``mcp-json-yaml-toml check``."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.config import DEFAULT_FORMATS, is_format_enabled
from mcp_json_yaml_toml.formats.base import detect_file_format, resolve_file_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.manager import name_problems
from mcp_json_yaml_toml.services.file_versions import way_to_ignore
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute
from mcp_json_yaml_toml.services.schema_validation import place_of
from mcp_json_yaml_toml.tools.schema import handle_schema_validate

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ["check_files"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """What the check of one file found."""

    counted_as: str
    problems: tuple[str, ...] = ()
    fails: bool = False
    old_copies: dict[str, str] = field(default_factory=dict)
    unknown_keys: dict[str, str] = field(default_factory=dict)


def check_files(names: Sequence[str]) -> int:
    """Print what is wrong with files as they are on the disk, and count the results.

    Returns:
        The exit code: 1 if something is certainly wrong with one of the files.
    """
    # Not a check of the class, because colorama wraps the output on Windows
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        # A name or a value can have characters that the output cannot show
        reconfigure(errors="backslashreplace")
    if not names:
        print("No files to check.")
        return 0
    outcomes = []
    old_copies: dict[str, str] = {}
    unknown_keys: dict[str, str] = {}
    told: dict[str, str] = {}
    for name in names:
        try:
            outcome = check_file(name, told)
        except YQBinaryNotFoundError as e:
            # Each more file could wait a minute for the same download
            print(f"{name}: {e}")
            rest = len(names) - len(outcomes)
            outcomes += [Outcome("not checked without yq", fails=True)] * rest
            break
        for problem in outcome.problems:
            print(f"{name}: {problem}")
        outcomes.append(outcome)
        old_copies |= outcome.old_copies
        unknown_keys |= outcome.unknown_keys
    for problem in name_problems(schema_manager.catalog_problems):
        print(
            f"A list of schemas could not be loaded, so some can be missing: {problem}"
        )
    for uri, why in old_copies.items():
        print(
            f"Shared schemas could not be refreshed, so an old copy was used: {uri}: {why}"
        )
    for place, keys in unknown_keys.items():
        print(f"Keys that this server does not know have no effect: {place}: {keys}")
    counts = Counter(outcome.counted_as for outcome in outcomes)
    listed = ", ".join(f"{count} {words}" for words, count in counts.items())
    print(f"{len(names)} {'file' if len(names) == 1 else 'files'}: {listed}.")
    return int(any(outcome.fails for outcome in outcomes))


def check_file(name: str, told: dict[str, str]) -> Outcome:
    """Check one file, unless a setting turns the check off for it.

    Args:
        name: The file.
        told: The first file for each schema or catalog that could not be read. Many
            files can need the same one, and only the first says why it was not checked.
    """
    try:
        # In full, because "~" at the start would stand for a home folder
        path = resolve_file_path(str(Path(name).absolute()))
        if read_attribute(path, EDIT_CHECK_ATTRIBUTE) == "unset":
            return Outcome("turned off in .gitattributes")
        file_format = detect_file_format(path)
        if is_turned_off(file_format):
            return Outcome("turned off by MCP_CONFIG_FORMATS")
        result = handle_schema_validate(
            str(path), None, None, None, None, schema_manager
        )
    except (ToolError, OSError) as e:
        return Outcome("could not be read", (str(e),), fails=True)
    schema = result.get("schema_info", {})
    if "problem" in schema:
        first = told.setdefault(f"{schema['url']}: {schema['problem']}", name)
        if first != name:
            result["schema_message"] = f"not checked, for the same reason as {first}"
    return replace(
        judge(path, result),
        old_copies=result.get("old_copies_used", {}),
        unknown_keys=result.get("unknown_keys", {}),
    )


def is_turned_off(file_format: FormatType) -> bool:
    """Tell whether a format is off that would be on without the setting."""
    default = file_format in {*DEFAULT_FORMATS, FormatType.JSONL}
    return default and not is_format_enabled(file_format)


def judge(path: Path, result: dict[str, Any]) -> Outcome:
    """Judge the reply of ``validate``."""
    judged = judge_schema(result)
    problems = judged.problems
    if "note" in result:
        problems += (result["note"],)
    if result["parses"]:
        return Outcome(judged.counted_as, problems, judged.fails)
    why = result["parse_error"].rstrip(".")
    broken = f"cannot be parsed: {why}.{way_to_ignore(path)}"
    return Outcome("cannot be parsed", (broken, *problems), fails=True)


def judge_schema(result: dict[str, Any]) -> Outcome:
    """Judge only the check against a schema, not whether the file can be parsed."""
    schema: dict[str, Any] | None = result.get("schema_info")
    if not schema and not result.get("schemas_found"):
        return Outcome("without a schema")
    check: str = result["schema_check"]
    if not schema or check == "not checked":
        return Outcome(check, (result["schema_message"],))
    if check == "valid":
        return Outcome("valid for an implied schema" if schema["implied"] else check)
    place = place_of(schema["url"], schema.get("file", ""))
    why = f"({place}): {result['schema_message']}"
    if schema["implied"]:
        return Outcome(
            "invalid for an implied schema", (f"breaks its implied schema {why}",)
        )
    return Outcome(check, (f"breaks its schema {why}",), fails=True)
