"""New versions of everything that is saved on this computer, because somebody asked."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Literal, NoReturn

from mcp_json_yaml_toml.json_utils import dump_json, load_json
from mcp_json_yaml_toml.schemas.config_file import retry_while_in_use
from mcp_json_yaml_toml.schemas.git_files import (
    COULD_NOT_KEEP,
    FETCH_SECONDS,
    MAX_FETCHES,
    OutOfTimeError,
)
from mcp_json_yaml_toml.schemas.loading import parse_catalog
from mcp_json_yaml_toml.schemas.manager import (
    ADDRESS,
    DOWNLOAD_ERRORS,
    download_json,
    download_problem,
    save_download,
    shown_address,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.git_files import GitFiles, Pointer
    from mcp_json_yaml_toml.schemas.manager import SchemaManager

__all__ = ["Answer", "refresh_saved"]


@dataclass(frozen=True)
class Answer:
    """What came of the question for a new version of one saved address.

    Attributes:
        address: Without what can be a secret, so that two can look the same.
        result: Whether the server has something else than what was saved.
        about: For a new version, where it is. Without an answer, the reason, and what
            stays. Otherwise empty.
    """

    address: str
    result: Literal["new", "unchanged", "not fetched"]
    about: str = ""


@dataclass(frozen=True)
class Saved:
    """One address of which this computer has a copy.

    Attributes:
        address: As an answer shows it.
        copy: What stays if nothing can be fetched.
        fetch: Saves what the server has now, and says where a new version is, or returns
            empty text if nothing changed. It raises UnusableSchemaError with the reason
            if it saved nothing.
    """

    address: str
    copy: str
    fetch: Callable[[], str]


def refresh_saved(manager: SchemaManager) -> list[Answer]:
    """Ask for a new version of each saved address, and save those that there are.

    A failure of a moment ago does not count here, and a check hears of none of these.

    Returns:
        An answer for each address, sorted by it.
    """
    started = time.time()
    saved = [
        *saved_downloads(manager.cache_dir),
        *saved_commits(manager.git_files, started),
    ]
    with ThreadPoolExecutor(max_workers=MAX_FETCHES) as executor:
        answers = executor.map(ask_again, saved)
        return sorted(answers, key=lambda answer: answer.address)


def ask_again(saved: Saved) -> Answer:
    """Ask for a new version of one address. Without one, its copy stays."""
    try:
        new = saved.fetch()
    except UnusableSchemaError as e:
        reason = str(e).rstrip(".")
        about = f"{reason}. This one stays: {saved.copy}"
        return Answer(saved.address, "not fetched", about)
    return Answer(saved.address, "new" if new else "unchanged", new)


def saved_downloads(cache_dir: Path) -> Iterator[Saved]:
    """Find the schemas and lists that were downloaded.

    Yields:
        Each one, also if its copy cannot be read, so that an answer names it.
    """
    for holder in cache_dir.glob(f"*{ADDRESS}"):
        file = holder.with_suffix(".json")
        try:
            before = retry_while_in_use(file.read_bytes)
            url = retry_while_in_use(holder.read_bytes).decode()
        except FileNotFoundError:
            continue  # Somebody deleted the copy to end the requests for it
        except OSError as e:
            problem = f"this computer cannot read what it saved: {e}"
            yield Saved(str(holder), str(file), partial(refuse, problem))
        else:
            fetch = partial(fetch_download, file, url, before)
            yield Saved(shown_address(url), str(file), fetch)


def refuse(problem: str) -> NoReturn:
    """Ask no server.

    Raises:
        UnusableSchemaError: Always, with the problem.
    """
    raise UnusableSchemaError(problem)


def fetch_download(file: Path, url: str, before: bytes) -> str:
    """Download a schema or a list again, as ``Saved.fetch``.

    Raises:
        UnusableSchemaError: If it cannot be downloaded or saved, or if something else
            than a list is where one was.
    """
    try:
        content = dump_json(download_json(url)).encode()
    except DOWNLOAD_ERRORS as e:
        raise UnusableSchemaError(download_problem(e)) from e
    if is_list(before) and not is_list(content):
        raise UnusableSchemaError("the server did not send a list of schemas")
    try:
        save_download(file, url, content)
    except OSError as e:
        raise UnusableSchemaError(f"this computer could not save it: {e}") from e
    return "" if content == before else str(file)


def is_list(content: bytes) -> bool:
    """Tell a list of schemas from a schema and from a file that lost a part."""
    try:
        data = load_json(content)
    except ValueError:
        return False
    # Without the key, parse_catalog takes an empty object for a list
    return parse_catalog(data) is not None and "schemas" in data


def saved_commits(files: GitFiles, since: float) -> Iterator[Saved]:
    """Find the commits of tags and branches in other repositories.

    Yields:
        Each tag or branch. Its repository is asked, unless it was asked after ``since``.
    """
    for file, pointer in files.saved():
        copy = f"commit {pointer.commit} in {file}"
        yield Saved(pointer.source, copy, partial(fetch_commit, files, pointer, since))


def fetch_commit(files: GitFiles, pointer: Pointer, since: float) -> str:
    """Fetch the commit that a tag or branch leads to now, as ``Saved.fetch``.

    Raises:
        UnusableSchemaError: If it cannot be fetched or saved.
    """
    try:
        commit = files.ask_again(pointer, since, time.monotonic() + FETCH_SECONDS)
    except OutOfTimeError as e:
        # Its text is about the time that a check has
        raise UnusableSchemaError("the server took too long") from e
    except OSError as e:
        raise UnusableSchemaError(f"{COULD_NOT_KEEP}: {e}") from e
    if commit == pointer.commit:
        return ""
    return f"commit {commit}, before commit {pointer.commit}"
