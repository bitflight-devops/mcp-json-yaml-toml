"""The command ``mcp-json-yaml-toml check``."""

from __future__ import annotations

import io
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.config import DEFAULT_FORMATS, is_format_enabled
from mcp_json_yaml_toml.formats.base import detect_file_format, resolve_file_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.manager import local_path, names_part
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.file_versions import way_to_ignore
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute
from mcp_json_yaml_toml.services.schema_validation import read_validator
from mcp_json_yaml_toml.tools.schema import handle_schema_validate

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_json_yaml_toml.schemas.models import SchemaInfo

__all__ = ["check_files"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """What the check of one file found."""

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
        try:
            outcome = check_file(name)
        except YQBinaryNotFoundError as e:
            # Each more file could wait a minute for the same download
            print(f"{name}: {e}")
            rest = len(names) - len(outcomes)
            outcomes += [Outcome("not checked without yq", fails=True)] * rest
            break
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
        if is_turned_off(file_format):
            return Outcome("turned off by MCP_CONFIG_FORMATS")
        result = handle_schema_validate(
            str(path), None, None, None, None, schema_manager
        )
    except (ToolError, OSError) as e:
        return Outcome("could not be read", (str(e),), fails=True)
    return judge(path, result)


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
    """Tell whether a chosen schema is a file on this machine that is not a schema.

    A missing file is not certainly an error. The schema can be in node_modules, which is
    empty until somebody installs the packages.
    """
    is_file = schema.url.startswith("file://") and not names_part(schema.url)
    if schema.guessed or not is_file or not file_exists(local_path(schema.url)):
        return False
    try:
        read_validator(schema_manager.get_schema_path(schema))
    except UnusableSchemaError:
        return True
    return False
