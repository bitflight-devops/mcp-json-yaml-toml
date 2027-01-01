"""Running ``jyt-core``, the program in Blood that comes with the package."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "CORE_PATH",
    "CORE_SECONDS",
    "CoreError",
    "FileOutline",
    "Outline",
    "RefusedError",
    "Schema",
    "UnusableFileError",
    "outline",
    "show_schema",
]

CORE_NAME = "jyt-core.exe" if os.name == "nt" else "jyt-core"

CORE_PATH = Path(__file__).parent.parent / "binaries" / CORE_NAME

# Measured: 6 s for a log of 1 GB
CORE_SECONDS = 290


class CoreError(Exception):
    """Why the program gave no answer, as a text for the caller of a tool."""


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
class Schema:
    """A schema, or a part of one: as it is if it is short, or else its outline."""

    value: Any = None
    title: str = ""
    description: str = ""
    outline: Outline | None = None


def no_program() -> str:
    """Say what the caller can do on a system that the program was not built for."""
    return (
        f"This package has no program that reads files for {platform.system()} on "
        f"{platform.machine()}: {CORE_PATH} does not exist. The packages for Linux, "
        "Windows, and macOS 15 or newer have it. In a checkout of the repository, "
        "scripts/build_core.sh builds it. The tool data_schema works without it."
    )


def run_core(arguments: list[str]) -> bytes:
    """Run the program.

    Returns:
        What it writes

    Raises:
        CoreError: If it does not exist, or refuses, or fails.
    """
    if not CORE_PATH.is_file():
        raise CoreError(no_program())
    try:
        result = subprocess.run(
            [CORE_PATH, *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=CORE_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        raise CoreError(f"jyt-core took longer than {CORE_SECONDS} seconds.") from e
    except (OSError, ValueError) as e:
        raise CoreError(f"jyt-core could not be run: {e}") from e
    said = result.stderr.decode(errors="replace").strip()
    if said and (refusal := REFUSALS.get(result.returncode)):
        raise refusal(said)
    if result.returncode:
        raise CoreError(f"jyt-core failed with exit code {result.returncode}: {said}")
    return result.stdout


def outline(
    path: Path,
    *,
    key_path: str | None = None,
    page: int = 1,
    document_index: int | None = None,
    kinds_by: str | None = None,
) -> FileOutline:
    """Outline a file, or the part of it at a key path.

    Raises:
        CoreError: If there is no outline
    """
    arguments = ["outline", str(path), "--page", str(page)]
    if key_path:
        arguments += ["--key", key_path]
    if document_index is not None:
        arguments += ["--document", str(document_index)]
    if kinds_by:
        arguments += ["--by", kinds_by]
    return FileOutline(**json.loads(run_core(arguments)))


def show_schema(path: Path, *, key_path: str | None = None, page: int = 1) -> Schema:
    """Show a schema, or the part of it at a key path.

    Raises:
        UnusableFileError: If the file holds no schema
        CoreError: If the program gives no other answer
    """
    arguments = ["schema", str(path), "--page", str(page)]
    if key_path:
        arguments += ["--key", key_path]
    shown = json.loads(run_core(arguments))
    if "value" in shown:
        return Schema(value=shown["value"])
    texts = {name: shown.pop(name) for name in ("title", "description")}
    return Schema(**texts, outline=Outline(**shown))
