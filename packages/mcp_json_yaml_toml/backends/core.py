"""Running ``jyt-core``, the program in Blood that comes with the package."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import detect_file_format, file_to_read
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "CORE_PATH",
    "CoreError",
    "FileOutline",
    "FileReport",
    "MissingProgramError",
    "Outline",
    "RefusedError",
    "Schema",
    "TooSlowError",
    "UnusableFileError",
    "check",
    "outline",
    "schema_named_in",
    "show_schema",
]

CORE_NAME = "jyt-core.exe" if os.name == "nt" else "jyt-core"

CORE_PATH = Path(__file__).parent.parent / "binaries" / CORE_NAME


class CoreError(Exception):
    """Why the program gave no answer, as a text for the caller of a tool."""


class MissingProgramError(CoreError):
    """The program does not run on this computer, whatever file it is for."""


class TooSlowError(CoreError):
    """The program did not answer in time, and was stopped."""


class RefusedError(CoreError):
    """The caller asked for something that is not there, or the data file is broken."""


class UnusableFileError(CoreError):
    """The file holds no schema."""


REFUSALS = {1: RefusedError, 3: UnusableFileError}


@dataclass(frozen=True)
class Outline:
    """One page of an outline."""

    text: str
    page: int
    pages: int
    notes: list[str]


@dataclass(frozen=True)
class FileOutline(Outline):
    """One page of the outline of a file.

    Attributes:
        schema_named: The schema that the whole file names itself, as it stands there.
    """

    schema_named: str | None


@dataclass(frozen=True)
class FileReport:
    """What is known about a file. ``jyt.verdict.Answer`` says what each field means."""

    schema_named: str | None
    empty: bool
    broken: list[str]
    verdict: Literal["valid", "invalid", "not checked"] | None
    summary: str
    faults: list[str]
    undecided: list[str]
    needs: list[str]
    unread: bool
    gap: bool
    comment: int | None
    comma: int | None
    notes: list[str]
    note_ids: list[list[str]]
    odd: dict[str, int]
    fingerprint: str


@dataclass(frozen=True)
class Schema:
    """A schema, or a part of one: as it is if it is short, or else its outline."""

    value: Any = None
    title: str = ""
    description: str = ""
    outline: Outline | None = None


def no_program() -> str:
    """Say what the caller can do with a package that the program is not in."""
    return (
        f"This package has no program that reads files for {platform.system()} on "
        f"{platform.machine()}: {CORE_PATH} does not exist. Its version is "
        f"{__version__}. The releases on PyPI have the program for Linux, Windows, and "
        "macOS 15 or newer. A commit hook of prek or pre-commit has it too if its `rev` "
        "is the tag of a release. In a checkout of the repository, "
        "scripts/build_core.sh builds it."
    )


def run_core(
    arguments: list[str], seconds: float, given: bytes = b""
) -> dict[str, Any]:
    """Run the program.

    Args:
        arguments: What it is asked for.
        seconds: How long it may take.
        given: What it can read on standard input.

    Returns:
        Its answer.

    Raises:
        MissingProgramError: If it does not exist, or the system cannot run it.
        TooSlowError: If it takes longer.
        CoreError: If it refuses, fails, or gives no answer.
    """
    if not CORE_PATH.is_file():
        raise MissingProgramError(no_program())
    seconds = max(seconds, 0)
    try:
        result = subprocess.run(
            [CORE_PATH, *arguments],
            input=given,
            capture_output=True,
            check=False,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired as e:
        raise TooSlowError(f"jyt-core took longer than {seconds:.0f} seconds.") from e
    except OSError as e:
        raise MissingProgramError(f"jyt-core could not be run: {e}") from e
    except ValueError as e:  # An argument with a NUL character
        raise CoreError(f"jyt-core could not be run: {e}") from e
    said = result.stderr.decode(errors="replace").strip()
    if said and (refusal := REFUSALS.get(result.returncode)):
        raise refusal(said)
    if result.returncode:
        raise CoreError(f"jyt-core failed with exit code {result.returncode}: {said}")
    try:
        answer: dict[str, Any] = json.loads(result.stdout)
    except ValueError as e:
        raise CoreError("jyt-core ended without an error and gave no answer.") from e
    return answer


def check(
    path: Path,
    *,
    seconds: float,
    schema: Path | None = None,
    address: str = "",
    linked: Mapping[str, Path | str] | None = None,
    document: int | None = None,
    before: Path | None = None,
) -> FileReport:
    """Ask what is known about a file, and whether it fits a schema.

    Args:
        path: The file.
        seconds: How long the program may take.
        schema: The file with the schema.
        address: The web address of the schema, which its links start from.
        linked: The schemas that it links to, by address: each file, or the reason why
            there is none.
        document: The only document of a YAML file to check, from 0.
        before: An older version of the file, in a file with the same name. What it has
            too is not in the report.

    Raises:
        RefusedError: If the file cannot be opened, is of no known format, or does not
            have the document.
        CoreError: If the program gives no answer.
    """
    arguments = ["check", str(file_to_read(path))]
    if document is not None:
        arguments += ["--document", str(document)]
    if before:
        arguments += ["--before", str(before)]
    if schema:
        arguments += ["--schema", str(schema), "--address", address]
    given = b""
    if linked:
        arguments.append("--links")
        links = {
            url: {"missing": place} if isinstance(place, str) else {"file": str(place)}
            for url, place in linked.items()
        }
        given = json.dumps(links).encode()
    return FileReport(**run_core(arguments, seconds, given))


def schema_named_in(path: Path, seconds: float) -> str | None:
    """Get the schema that a file names itself. One that cannot be read names none.

    JSON Lines has no place for a schema, so a log is not read, however large it is.

    Raises:
        CoreError: If the program gives no answer.
    """
    try:
        if detect_file_format(path) is FormatType.JSONL:
            return None
        return check(path, seconds=seconds).schema_named
    except (InputError, RefusedError):
        return None


def outline(
    path: Path,
    *,
    seconds: float,
    key_path: str | None = None,
    page: int = 1,
    document_index: int | None = None,
    kinds_by: str | None = None,
) -> FileOutline:
    """Outline a file, or the part of it at a key path.

    Raises:
        CoreError: If there is no outline
    """
    arguments = ["outline", str(file_to_read(path)), "--page", str(page)]
    if key_path:
        arguments += ["--key", key_path]
    if document_index is not None:
        arguments += ["--document", str(document_index)]
    if kinds_by:
        arguments += ["--by", kinds_by]
    return FileOutline(**run_core(arguments, seconds))


def show_schema(
    path: Path, *, seconds: float, key_path: str | None = None, page: int = 1
) -> Schema:
    """Show a schema, or the part of it at a key path.

    Raises:
        UnusableFileError: If the file holds no schema
        CoreError: If the program gives no other answer
    """
    arguments = ["schema", str(path), "--page", str(page)]
    if key_path:
        arguments += ["--key", key_path]
    shown = run_core(arguments, seconds)
    if "value" in shown:
        return Schema(value=shown["value"])
    texts = {name: shown.pop(name) for name in ("title", "description")}
    return Schema(**texts, outline=Outline(**shown))
