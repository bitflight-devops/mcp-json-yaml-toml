"""The command ``mcp-json-yaml-toml check``."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.core import (
    CoreError,
    MissingProgramError,
    RefusedError,
)
from mcp_json_yaml_toml.config import DEFAULT_FORMATS, is_format_enabled
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import detect_file_format, resolve_file_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.messages import SEARCH_NOTES, place_of
from mcp_json_yaml_toml.schemas.scanning import SCHEMA_STORE_CATALOG_URL
from mcp_json_yaml_toml.services.file_check import check_data_file
from mcp_json_yaml_toml.services.file_versions import way_to_ignore
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp_json_yaml_toml.services.file_check import FileCheck

__all__ = ["check_files"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """What the check of one file found."""

    counted_as: str
    problems: tuple[str, ...] = ()
    fails: bool = False
    notes: dict[str, str] = field(default_factory=dict)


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
    notes: dict[str, str] = {}
    told: dict[str, str] = {}
    for name in names:
        try:
            outcome = check_file(name, told)
        except MissingProgramError as e:
            # The same for every file
            print(e)
            rest = len(names) - len(outcomes)
            outcomes += [Outcome("not checked without jyt-core", fails=True)] * rest
            break
        for problem in outcome.problems:
            below = problem.replace("\n", "\n  ")
            print(f"{name}: {below}")
        outcomes.append(outcome)
        notes |= outcome.notes
    # Of the lists, only the public one counts for everyone
    if why := schema_manager.catalog_problems.get(SCHEMA_STORE_CATALOG_URL):
        print(
            "A list of schemas could not be loaded, so some can be missing: "
            f"{SCHEMA_STORE_CATALOG_URL}: {why}"
        )
    for about, text in notes.items():
        print(f"{about}: {text}")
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
        checked = check_data_file(path, schema_manager, for_everyone=True)
    except (InputError, OSError, RefusedError) as e:
        return Outcome("could not be read", (str(e),), fails=True)
    except MissingProgramError:
        raise
    except CoreError as e:
        return Outcome("could not be checked", (str(e),), fails=True)
    return judge(checked, name, told)


def is_turned_off(file_format: FormatType) -> bool:
    """Tell whether a format is off that would be on without the setting."""
    default = file_format in {*DEFAULT_FORMATS, FormatType.JSONL}
    return default and not is_format_enabled(file_format)


def judge(checked: FileCheck, name: str, told: dict[str, str]) -> Outcome:
    """Judge what is known about a file. The other arguments are as in ``check_file``."""
    about_schema = judge_schema(checked, name, told)
    problems = (*about_schema.problems, *checked.notes())
    counted_as, fails = about_schema.counted_as, about_schema.fails
    if checked.report and checked.report.broken:
        why = "\n".join(checked.report.broken)
        problems = (f"{why}{way_to_ignore(checked.path)}", *problems)
        counted_as, fails = "cannot be parsed", True
    notes = {
        f"{words}: {place}": text
        for about, words in SEARCH_NOTES.items()
        for place, text in checked.found.notes.get(about, {}).items()
    }
    return Outcome(counted_as, problems, fails, notes)


def judge_schema(checked: FileCheck, name: str, told: dict[str, str]) -> Outcome:
    """Judge only the check against a schema, not whether the file can be parsed."""
    if checked.report and not checked.report.verdict:
        return Outcome("without a value")
    if not checked.found.schemas and not checked.timed_out:
        return Outcome("without a schema")
    schema, result, message = checked.schema, checked.result, checked.message
    if schema and schema.problem:
        first = told.setdefault(f"{schema.url}: {schema.problem}", name)
        if first != name:
            message = f"not checked, for the same reason as {first}"
    if not schema or result == "not checked":
        return Outcome(result, (message,))
    counted_as = f"{result} for an implied schema" if schema.implied else result
    if result == "valid":
        return Outcome(counted_as)
    place = f"schema ({place_of(schema.url, schema.file)})"
    breaks = f"breaks its {'implied schema' if schema.implied else place}: {message}"
    return Outcome(counted_as, (breaks,), fails=not schema.implied)
