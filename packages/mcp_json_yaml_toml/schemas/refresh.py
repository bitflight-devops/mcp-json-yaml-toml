"""New versions of everything that is saved on this computer, because somebody asked."""

from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Literal, NoReturn

from mcp_json_yaml_toml.json_utils import dump_json, load_json
from mcp_json_yaml_toml.schemas.config_file import identity, retry_while_in_use
from mcp_json_yaml_toml.schemas.git_files import (
    COULD_NOT_KEEP,
    FETCH_SECONDS,
    MAX_FETCHES,
    OutOfTimeError,
)
from mcp_json_yaml_toml.schemas.manager import (
    ADDRESS,
    DOWNLOAD_ERRORS,
    download_json,
    download_problem,
    is_catalog,
    save_download,
    shown_address,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.git_files import GitFiles, Pointer
    from mcp_json_yaml_toml.schemas.manager import SchemaManager

__all__ = ["WAY_OUT", "Answer", "refresh_saved"]

TOO_SLOW = "the server took too long"
NOT_ASKED = "the time for this call ended before the server was asked"

# For a reply that names an address that could not be fetched
WAY_OUT = (
    "To end the requests for an address until a check needs it again, delete the file that "
    "stays, and the .url file beside it if there is one. Files that need it can then "
    "stay unchecked until it can be fetched."
)

# A refresh replaces no file in the last part of its time. Its reply could otherwise call an
# address not fetched, and the new version would take its place a moment later. On a busy
# computer, with 32 saves at once, that step took up to 0.1 seconds
SAVE_SECONDS = 0.5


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
        last_fetched: When the copy was fetched, by ``time.time``. A failure since then
            does not make it later.
        fetch: Saves what the server has now, until ``time.monotonic`` reaches a deadline.
            It says where a new version is, or returns empty text if nothing changed. It
            raises UnusableSchemaError with the reason if it saved nothing.
    """

    address: str
    copy: str
    last_fetched: float
    fetch: Callable[[float], str]

    def ask(self, deadline: float) -> Answer:
        """Ask for a new version. Without one, the copy stays."""
        now = time.monotonic()
        if now > deadline:
            return self.not_fetched(NOT_ASKED)
        try:
            new = self.fetch(min(deadline, now + FETCH_SECONDS))
        except UnusableSchemaError as e:
            return self.not_fetched(str(e))
        return Answer(self.address, "new" if new else "unchanged", new)

    def not_fetched(self, reason: str) -> Answer:
        """Say why there is no answer of the server, and what stays."""
        about = f"{reason.rstrip('.')}. This one stays: {self.copy}"
        return Answer(self.address, "not fetched", about)


def refresh_saved(manager: SchemaManager, seconds: float = math.inf) -> list[Answer]:
    """Ask for a new version of each saved address, and save those that there are.

    An earlier failure counts neither here nor in the next check, and no check hears of one
    that happens here.

    Args:
        manager: Its cache has what is saved.
        seconds: After this time, there is an answer for each address, whether or not its
            server was asked. Without it, each address has the time that it has in a check.

    Returns:
        An answer for each address, sorted by it.
    """
    started, end = time.time(), time.monotonic() + seconds
    saved = [
        *saved_downloads(manager.cache_dir),
        *saved_commits(manager.git_files, started),
    ]
    # The oldest copies first. One that could not be fetched stays as old as it is, so the
    # next refresh starts with it again
    saved.sort(key=lambda one: one.last_fetched)
    executor = ThreadPoolExecutor(max_workers=MAX_FETCHES)
    try:
        asked = [(one, executor.submit(one.ask, end - SAVE_SECONDS)) for one in saved]
        left = None if end == math.inf else end - time.monotonic()
        wait([future for _, future in asked], left)
    finally:
        # Nothing can stop a download, so the reply does not wait for its end
        executor.shutdown(wait=False, cancel_futures=True)
    answers = []
    for one, future in asked:
        if future.cancelled():
            answers.append(one.not_fetched(NOT_ASKED))
        elif future.done():
            answers.append(future.result())
        else:
            answers.append(one.not_fetched(TOO_SLOW))
    # Last, because a check that asked before a release can hear of its failure while this runs
    manager.failed_catalog_requests.clear()
    manager.failed_downloads.clear()
    manager.git_files.failures.clear()
    return sorted(answers, key=lambda answer: answer.address)


def saved_downloads(cache_dir: Path) -> Iterator[Saved]:
    """Find the schemas and schema catalogs that were downloaded.

    Yields:
        Each one, also if its copy cannot be read, so that an answer names it.
    """
    for holder in cache_dir.glob(f"*{ADDRESS}"):
        file = holder.with_suffix(".json")
        try:
            before = retry_while_in_use(file.read_bytes)
            last_fetched = file.stat().st_mtime
            url = retry_while_in_use(holder.read_bytes).decode()
        except FileNotFoundError:
            continue  # Somebody deleted the copy to end the requests for it
        except (OSError, ValueError) as e:
            problem = f"this computer cannot read what it saved: {e}"
            yield Saved(str(holder), str(file), 0, partial(refuse, problem))
        else:
            fetch = partial(fetch_download, file, url, before)
            yield Saved(shown_address(url), str(file), last_fetched, fetch)


def refuse(problem: str, _: float) -> NoReturn:
    """Ask no server.

    Raises:
        UnusableSchemaError: Always, with the problem.
    """
    raise UnusableSchemaError(problem)


def fetch_download(file: Path, url: str, before: bytes, deadline: float) -> str:
    """Download a schema or a schema catalog again, as ``Saved.fetch``.

    Raises:
        UnusableSchemaError: If it cannot be downloaded or saved, or if something else
            than a schema catalog is where one was.
    """
    while True:
        there = identity(file)
        try:
            data = download_json(url)
        except DOWNLOAD_ERRORS as e:
            raise UnusableSchemaError(download_problem(e)) from e
        if holds_catalog(before) and not is_catalog(data):
            raise UnusableSchemaError("the server did not send a schema catalog")
        content = dump_json(data).encode()
        try:
            is_saved = save_download(file, url, content, there, deadline)
        except OSError as e:
            raise UnusableSchemaError(f"this computer could not save it: {e}") from e
        if is_saved:
            return "" if content == before else str(file)
        if time.monotonic() > deadline:
            raise UnusableSchemaError(TOO_SLOW)
        # Another process saved something else meanwhile. Only the server can tell which
        # of the two answers is the newer one


def holds_catalog(copy: bytes) -> bool:
    """Tell a saved schema catalog from a schema and from a file that lost a part."""
    try:
        return is_catalog(load_json(copy))
    except ValueError:
        return False


def saved_commits(files: GitFiles, since: float) -> Iterator[Saved]:
    """Find the commits of tags and branches in other repositories.

    Yields:
        Each tag or branch. Its repository is asked, unless it was asked after ``since``.
    """
    for file, pointer in files.saved():
        copy = f"commit {pointer.commit} in {file}"
        fetch = partial(fetch_commit, files, pointer, since)
        yield Saved(pointer.source, copy, pointer.asked, fetch)


def fetch_commit(
    files: GitFiles, pointer: Pointer, since: float, deadline: float
) -> str:
    """Fetch the commit that a tag or branch leads to now, as ``Saved.fetch``.

    Raises:
        UnusableSchemaError: If it cannot be fetched or saved.
    """
    try:
        commit = files.ask_again(pointer, since, deadline)
    except OutOfTimeError as e:
        # Its text is about the time that a check has
        raise UnusableSchemaError(TOO_SLOW) from e
    except OSError as e:
        raise UnusableSchemaError(f"{COULD_NOT_KEEP}: {e}") from e
    if commit == pointer.commit:
        return ""
    return f"commit {commit}, before commit {pointer.commit}"
