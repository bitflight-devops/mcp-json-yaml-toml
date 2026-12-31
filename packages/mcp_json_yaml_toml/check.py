"""The command that checks data files, for a commit hook, a pipeline, or a person."""

from __future__ import annotations

import io
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.config import is_format_enabled
from mcp_json_yaml_toml.formats.base import detect_file_format, resolve_file_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.change_check import open_schema
from mcp_json_yaml_toml.services.file_versions import way_to_ignore
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute
from mcp_json_yaml_toml.tools.schema import handle_schema_validate

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_json_yaml_toml.schemas.models import SchemaInfo

__all__ = ["check_files"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """What the check of one file found.

    Attributes:
        counted_as: The words for the file in the line that counts all files.
        problems: What to print about the file.
        fails: Whether something is certainly wrong, and not only by a guess.
    """

    counted_as: str
    problems: tuple[str, ...] = ()
    fails: bool = False


def check_files(names: Sequence[str]) -> int:
    """Print what is wrong with files as they are on the disk, and count the results.

    Returns:
        The exit code: 1 if something is certainly wrong with one of the files.
    """
    if isinstance(sys.stdout, io.TextIOWrapper):
        # A name or a value can have characters that the output cannot show
        sys.stdout.reconfigure(errors="backslashreplace")
    if not names:
        print("No files to check.")
        return 0
    outcomes = []
    for name in names:
        outcome = check_file(name)
        for problem in outcome.problems:
            print(f"{name}: {problem}")
        outcomes.append(outcome)
    for uri, why in schema_manager.catalog_problems.items():
        print(
            f"A list of schemas could not be loaded, so some can be missing: {uri}: {why}"
        )
    counts = Counter(outcome.counted_as for outcome in outcomes)
    listed = ", ".join(f"{count} {words}" for words, count in counts.items())
    print(f"{len(names)} {'file' if len(names) == 1 else 'files'}: {listed}.")
    return int(any(outcome.fails for outcome in outcomes))


def check_file(name: str) -> Outcome:
    """Check one file, unless a setting turns the check off for it."""
    try:
        # In full, because "~" at the start would stand for a home folder
        path = resolve_file_path(str(Path(name).absolute()))
        if read_attribute(path, EDIT_CHECK_ATTRIBUTE) == "unset":
            return Outcome("turned off in .gitattributes")
        file_format = detect_file_format(path)
        # XML is off without the setting too
        if file_format != FormatType.XML and not is_format_enabled(file_format):
            return Outcome("turned off by MCP_CONFIG_FORMATS")
        result = handle_schema_validate(
            str(path), None, None, None, None, schema_manager
        )
    except (ToolError, YQBinaryNotFoundError, OSError) as e:
        return Outcome("could not be read", (str(e),), fails=True)
    return judge(path, result)


def judge(path: Path, result: dict[str, Any]) -> Outcome:
    """Turn the reply of ``validate`` into what a commit has to know."""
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
    """Judge only the check against a schema. It does not say if the file was broken."""
    schema: SchemaInfo | None = result.get("schema_info")
    if not schema and not result.get("schemas_found"):
        return Outcome("without a schema")
    check: str = result["schema_check"]
    if not schema or check == "not checked":
        fails = schema is not None and is_broken_here(schema)
        return Outcome(check, (result["schema_message"],), fails)
    if check == "valid":
        return Outcome("valid for a guessed schema" if schema.guessed else check)
    why = f"({schema.url}): {result['schema_message']}"
    if schema.guessed:
        return Outcome(
            "invalid for a guessed schema", (f"breaks its guessed schema {why}",)
        )
    return Outcome(check, (f"breaks its schema {why}",), fails=True)


def is_broken_here(schema: SchemaInfo) -> bool:
    """Tell whether a chosen schema is a file on this machine that is missing or broken."""
    try:
        open_schema(schema, schema_manager)
    except UnusableSchemaError:
        return True
    return False
