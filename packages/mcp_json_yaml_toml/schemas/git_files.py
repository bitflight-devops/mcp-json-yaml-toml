"""Files in other Git repositories that schemas come from, kept on this machine.

Git fetches a commit without the contents of its files, and then the files that are
asked for. Nothing is checked out, so no link, filter, or hook of a repository runs.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import mmap
import os
import posixpath
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, TypeVar
from urllib.parse import quote, unquote, urlsplit

import portalocker

from mcp_json_yaml_toml.programs import REPOSITORY_VARIABLES, find_program
from mcp_json_yaml_toml.schemas.config_file import (
    add_file,
    file_exists,
    replace_file,
    retry_while_in_use,
    write_to_disk,
)
from mcp_json_yaml_toml.schemas.loading import NAMES_A_PART, local_path
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

    from mcp_json_yaml_toml.schemas.models import SchemaInfo, SearchNotes

S = TypeVar("S")
T = TypeVar("T")

PREFIX = "git+"

SCHEMES = ("https", "ssh")

# What a part of an address can hold without an escape
PLAIN_MARKS = "/@+,="

NOT_AN_ADDRESS = (
    "it is not an address in the form git+https://host/team/repository.git#version:path "
    "or git+ssh://git@host/team/repository.git#version:path"
)
HOLDS_A_LOGIN = (
    "the address holds a login. Leave it out: Git uses the one that this computer has "
    "for the host"
)
OTHER_SCHEME = (
    "only https:// and ssh:// addresses can be used after git+. An address such as "
    "git@host:team/repository.git is written as ssh://git@host/team/repository.git"
)
HOLDS_A_QUERY = (
    "the address has a part that starts with a question mark, which Git cannot use. A "
    "login belongs in the settings of Git"
)
NOT_IN_COMMIT = "the commit has no such file"
OUTSIDE = "its path does not lead to a file inside the repository"
ON_THIS_COMPUTER = (
    "a catalog in another repository names a file on this computer. In its place, it can "
    "name a file of its own repository, with a path"
)
COULD_NOT_KEEP = "this computer could not fetch or keep it"
TOOK_TOO_LONG = (
    "the Git server took too long. For a first copy, validate and the command check wait "
    "30 seconds, and a check after an edit 8. For a minute, or until it gets a data_schema "
    'call with action="refresh", a running server tries again only for a check that waits '
    "longer"
)

# A release arrives within this time. A refresh takes about a second
MAX_AGE_SECONDS = 60 * 60

# The time for all Git servers on the way to a schema. Without a first copy, a file cannot
# be checked at all, so a check that somebody asked for waits longer. A client can wait 60
# seconds for it
FETCH_SECONDS = 30.0

# The same for a check after an edit, and for a new commit where another is saved. A
# download can follow, and the hook of Pi and OMP waits 25 seconds for its check
QUICK_FETCH_SECONDS = 8.0

# A server that does not answer costs seconds, so each lookup must not try again
RETRY_SECONDS = 60
ASKS_AGAIN = (
    "(a running server tries again a minute after a failure, or after it gets a "
    'data_schema call with action="refresh")'
)

# A question about what is on this computer can follow a request that took all of the time
LOCAL_SECONDS = 1.0

# Each fetch mostly waits for its server, and a product can have 20 repositories
MAX_FETCHES = 32

# If the time ends during a fetch, the files of the fetches before it are kept
FILES_TOGETHER = 50

COMMIT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")

LINK = "120000"
IS_A_LINK = "it is a symbolic link, and links are not followed"

# What a commit has at a path instead of a file, by the mode that Git gives it
NO_FILES = {"040000": "it is a folder", LINK: IS_A_LINK, "160000": "it is a submodule"}

# The endings of what the cache keeps about a commit beside the copies of its files
ABSENT = ".absent"
LIST = ".list"

# A path can start with a mark that means something to Git. Its cleanup deletes what no
# branch leads to, and the commits here have no branch. Before version 2.29, Git knows
# only the first of the two settings for that. On Windows, Git refuses a path of more than
# 260 characters unless a setting allows it
GIT_ARGS = (
    "--literal-pathspecs",
    *("-c", "gc.auto=0"),
    *("-c", "maintenance.auto=false"),
    *("-c", "http.lowSpeedLimit=1"),
    *("-c", "core.longPaths=true"),
)

# What Git says if a server has another form of ids, by the version of their protocol
OTHER_IDS = ("mismatched algorithms", "not support this repository's object format")

# curl says how long it tried. Without that, a second try gives the same message, and the
# check after an edit does not repeat it
TRIED_FOR = re.compile(r" after \d+ (?:ms|milliseconds)")

# These place Git in another repository. It sets some of them for its hooks, and a hook
# can start this check
PLACE_VARIABLES = frozenset({
    *REPOSITORY_VARIABLES,
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
})

# Git would open a window of the program in SSH_ASKPASS or core.askPass. A user who sets
# this variable can have a program that knows the answer
NO_WINDOW = {"GIT_ASKPASS": ""}

# Nobody is there to answer a question. Git's messages are read in English. The user can
# have another form of ids for new repositories than the servers
QUIET = {
    "GCM_INTERACTIVE": "never",
    "GIT_DEFAULT_HASH": "sha1",
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
    "SSH_ASKPASS_REQUIRE": "never",
}


class OutOfTimeError(UnusableSchemaError):
    """The time ended before a repository was read."""

    def __init__(self, problem: str, seconds: float) -> None:
        """Keep how many seconds the Git command had."""
        super().__init__(problem)
        self.seconds = seconds


class MissingCommitError(UnusableSchemaError):
    """The cache does not have a commit, or not all of it."""


@dataclass(frozen=True)
class Failure:
    """A fetch that failed.

    Attributes:
        at: When it was tried, by ``time.monotonic``.
        problem: Why it failed.
        needs: The seconds that another try needs to be worth it.
    """

    at: float
    problem: str
    needs: float


@dataclass(frozen=True)
class GitAddress:
    """A file in a Git repository: ``git+<clone address>#<ref>:<path>``.

    Attributes:
        repository: What ``git clone`` takes.
        ref: A tag, a branch, or a full commit id.
        path: Path of the file from the top of the repository.
    """

    repository: str
    ref: str
    path: str

    @property
    def source(self) -> str:
        """The address without the path."""
        return f"{PREFIX}{self.repository}#{quote(self.ref, PLAIN_MARKS)}"

    def __str__(self) -> str:
        """Write the address as a catalog names it."""
        return f"{self.source}:{quote(self.path, PLAIN_MARKS)}"

    def beside(self, reference: str) -> str:
        """Get the URL that this file means by a reference, which can be relative.

        A relative one starts in the folder of this file, in the same commit.
        """
        # In a URL, a colon in the first part ends a scheme
        if ":" in reference.partition("/")[0]:
            return reference
        name, mark, part = reference.partition("#")
        path = posixpath.join(posixpath.dirname(self.path), unquote(name))
        return f"{replace(self, path=path)}{mark}{part}"


def split_address(url: str, default_path: str) -> GitAddress:
    """Split the text of an address, whether or not it can be used."""
    repository, _, place = url.removeprefix(PREFIX).partition("#")
    # An empty part at the end means the whole file
    ref, _, path = place.removesuffix("#").partition(":")
    path = posixpath.normpath(unquote(path) or default_path)
    return GitAddress(repository, unquote(ref) or "HEAD", path)


def parse_git_address(url: str, default_path: str = "") -> GitAddress | None:
    """Read the address of a file in a Git repository. None if it has another form.

    Args:
        url: The address.
        default_path: The file that an address without a path means. Without this one,
            the address must name its file.

    Raises:
        UnusableSchemaError: If the address must not be used. Show it only through
            ``without_login`` then.
    """
    if not url.startswith(PREFIX):
        return None
    if "#" in url.partition("#")[2].removesuffix("#"):
        raise UnusableSchemaError(NAMES_A_PART)
    address = split_address(url, default_path)
    # A line break in an address could change what Git asks its login helpers
    problem = refusal(address) if unquote(url).isprintable() else NOT_AN_ADDRESS
    if problem:
        raise UnusableSchemaError(problem)
    return address


def refusal(address: GitAddress) -> str:
    """Say why an address must not be used, or return empty text."""
    try:
        parts = urlsplit(address.repository)
        # The port is a part of the password if a mark in the password ends the host
        has_host = bool(parts.hostname) and parts.port != 0
    except ValueError:
        # Not the reason, because it can quote a part of a password
        return NOT_AN_ADDRESS
    # A token can be the name of the user. For SSH, the name is no secret
    if parts.password is not None or (parts.scheme != "ssh" and parts.username):
        return HOLDS_A_LOGIN
    if parts.scheme not in SCHEMES:
        return OTHER_SCHEME
    if not has_host or address.path == ".":
        return NOT_AN_ADDRESS
    if "?" in address.repository:
        return HOLDS_A_QUERY
    return OUTSIDE if address.path.split("/")[0] in {"", ".."} else ""


def checked_address(schema: SchemaInfo) -> SchemaInfo:
    """Give the address of a schema in a Git repository its one spelling.

    Returns:
        The same with the problem and without a login if the address must not be used.
    """
    if schema.problem:
        return schema
    try:
        address = parse_git_address(schema.url)
    except UnusableSchemaError as e:
        return replace(schema, url=without_login(schema.url), problem=str(e))
    return replace(schema, url=str(address)) if address else schema


def followed_url(schema: SchemaInfo) -> str:
    """Get the address of a schema with the tag or branch that led to its commit."""
    if schema.problem or not schema.follows:
        return schema.url
    address = parse_git_address(schema.url)
    return str(replace(address, ref=unquote(schema.follows))) if address else schema.url


def without_login(url: str) -> str:
    """Hide what can be a login in an address that must not be used, also a query."""
    before, _, place = url.rpartition("@")
    scheme, mark, login = before.partition("://")
    if not mark:
        scheme, login = "", before
    host = url.partition("://")[2].partition("/")[0]
    has_name = "@" in host and not scheme.endswith("ssh")
    if "?" in before:
        # The last "@" can be in a query, and then what follows it is a part of it too
        place = "..."
    # A password can hold the marks that end a host, so all before the last "@" goes
    shown = f"{scheme}{mark}...@{place}" if ":" in login or has_name else url
    start, question_mark, _ = shown.partition("?")
    return f"{start}?..." if question_mark else shown


@dataclass(frozen=True)
class GitCopy:
    """The copy of a file from a Git repository.

    Attributes:
        file: The copy. None if the commit has nothing at the path.
        address: Where it comes from, with the full commit id as its ref.
        refresh_problem: Why a refresh failed, so that the saved commit counts.
    """

    file: Path | None
    address: GitAddress
    refresh_problem: str = ""


class GitFiles:
    """Reads files in Git repositories, and keeps what it fetched.

    A folder for each repository holds a Git folder for each commit, the files that were
    read from it, which files a folder of it has and which file is absent, the contents by
    the id that Git gives them, and a file for each tag or branch with its address and the
    commit that it led to. Each of them appears in one step, with its content on the disk,
    so processes that share the cache need a lock only to replace a Git folder that lost a
    part.
    """

    def __init__(self, cache: Path) -> None:
        """Use a folder as the cache. Nothing is written before the first read."""
        self.cache = cache
        self.folder: Path | None = None
        self.folder_lock = threading.Lock()
        self.session_cache: tempfile.TemporaryDirectory[str] | None = None
        self.failures: dict[str, Failure] = {}

    def read(
        self, address: GitAddress, deadline: float, refresh_deadline: float = math.inf
    ) -> GitCopy:
        """Get a file, from the cache if it is there and not too old.

        Args:
            address: The file.
            deadline: When ``time.monotonic`` reaches this, Git is stopped.
            refresh_deadline: An earlier one for the search for a new commit, if one is
                saved.

        Raises:
            UnusableSchemaError: If its repository cannot be read, and no commit of it is
                saved.
        """
        try:
            base = self.folder_for(address.repository)
            return self.copy_in(
                base, address, deadline, min(deadline, refresh_deadline)
            )
        except OSError as e:
            raise UnusableSchemaError(f"{COULD_NOT_KEEP}: {e}") from e

    def copy_in(
        self, base: Path, address: GitAddress, deadline: float, refresh_deadline: float
    ) -> GitCopy:
        """Get a file from the folder of its repository, and fetch what is missing."""
        commit, refresh_problem = self.find_commit(
            base, address, deadline, refresh_deadline
        )
        found = replace(address, ref=commit)
        try:
            return GitCopy(
                self.read_file(base, found, deadline), found, refresh_problem
            )
        except MissingCommitError:
            commit = self.refresh(base, address, commit, deadline)
        found = replace(address, ref=commit)
        return GitCopy(self.read_file(base, found, deadline), found)

    def folder_for(self, repository: str) -> Path:
        """Get the folder for what comes from a repository.

        If the cache cannot be written, it is one for this session, which starts with the
        copies that the cache has.
        """
        name = digest(repository)
        with self.folder_lock:
            if self.folder is None:
                try:
                    self.cache.mkdir(parents=True, exist_ok=True)
                    tempfile.TemporaryDirectory(dir=self.cache).cleanup()
                    self.folder = self.cache
                except OSError:
                    self.session_cache = tempfile.TemporaryDirectory(prefix="mcp-git-")
                    self.folder = Path(self.session_cache.name)
            folder = self.folder / name
            if not folder.exists() and (self.cache / name).is_dir():
                unfinished = shutil.ignore_patterns("new-*", "*.part")
                # What can be copied is there after an error too
                with contextlib.suppress(OSError):
                    shutil.copytree(self.cache / name, folder, ignore=unfinished)
            return folder

    def holds(self, address: GitAddress, deadline: float) -> bool:
        """Tell whether a commit has a file, without a fetch of its content.

        Args:
            address: The file, with a commit id as its ref.
            deadline: When ``time.monotonic`` reaches this, Git is stopped.

        Raises:
            UnusableSchemaError: If the commit cannot be read.
        """
        try:
            base = self.folder_for(address.repository)
            is_kept = file_exists(base / address.ref / copy_name(address.path))
            return is_kept or bool(self.look(find_blob, base, address, deadline))
        except OSError as e:
            raise UnusableSchemaError(f"{COULD_NOT_KEEP}: {e}") from e

    def read_folder(
        self, folder: GitAddress, ending: re.Pattern[str], deadline: float
    ) -> dict[str, Path | None]:
        """Get the files right in a folder of a commit, and fetch those that are missing.

        Args:
            folder: The folder, with a commit id as its ref. Without a path, the top one.
            ending: The files whose names fit it count.
            deadline: When ``time.monotonic`` reaches this, Git is stopped.

        Returns:
            The copy for the path of each file. None for a symbolic link.

        Raises:
            UnusableSchemaError: If the commit or a file cannot be read.
        """
        try:
            base = self.folder_for(folder.repository)
            return self.keep_folder(base, folder, ending, deadline)
        except OSError as e:
            raise UnusableSchemaError(f"{COULD_NOT_KEEP}: {e}") from e

    def keep_folder(
        self, base: Path, folder: GitAddress, ending: re.Pattern[str], deadline: float
    ) -> dict[str, Path | None]:
        """Do what ``read_folder`` does, and keep the list for the next process."""
        copies = base / folder.ref
        asked = FolderList(folder.path, ending.pattern, ending.flags)
        # A commit never changes, and on Windows each start of a program takes long
        listed = read_list(copies / asked.file_name)
        files = listed.places(copies) if listed else {}
        if not listed or not all(map(file_exists, filter(None, files.values()))):
            there = self.look(list_folder, base, folder, deadline)
            listed = asked.for_commit(there)
            files = listed.places(copies)
            if missing := missing_copies(copies, there, set(listed.files.values())):
                self.unless_failed(
                    str(folder),
                    lambda: keep_files(base, folder.ref, missing, deadline),
                    deadline,
                )
            listed.keep_in(copies)
        return files

    def look(
        self,
        into: Callable[[Path, GitAddress, float], T],
        base: Path,
        address: GitAddress,
        deadline: float,
    ) -> T:
        """Look into a commit, and fetch it again if it is damaged."""
        repository = git_folder(base, address.ref)
        try:
            return into(repository, address, deadline)
        except MissingCommitError:
            self.refresh(base, address, address.ref, deadline)
            return into(repository, address, deadline)

    def find_commit(
        self, base: Path, address: GitAddress, deadline: float, refresh_deadline: float
    ) -> tuple[str, str]:
        """Find the commit that a ref leads to, and refresh it if it is not recent.

        Returns:
            The commit, and why a refresh failed or empty text.
        """
        pointer = read_pointer(base / digest(address.ref))
        known = pointer.commit
        if COMMIT_ID.fullmatch(address.ref):
            # The id can be the one of a tag, which leads to a commit with another id
            return known or address.ref, ""
        if not known:
            return self.refresh(base, address, known, deadline), ""
        if pointer.is_newer_than(an_hour_ago()):
            return known, ""
        try:
            return self.refresh(base, address, known, refresh_deadline), ""
        except UnusableSchemaError as e:
            return known, str(e)

    def refresh(
        self, base: Path, address: GitAddress, known: str, deadline: float
    ) -> str:
        """Do what ``fetch_newest`` does for a check, unless that failed just now.

        What the server was asked within the last hour counts.
        """
        return self.unless_failed(
            address.source,
            lambda: fetch_newest(base, address, known, an_hour_ago(), deadline),
            deadline,
        )

    def saved(self) -> Iterator[tuple[Path, Pointer]]:
        """Find the tags and branches whose commits are saved.

        Yields:
            The file for each one, and what it says. Not for the ID of a commit, which
            never leads to another one.
        """
        for file in self.cache.glob("*/*"):
            if file.suffix or not file.is_file():
                continue
            pointer = read_pointer(file)
            ref = split_address(pointer.source, "").ref
            if pointer.commit and not COMMIT_ID.fullmatch(ref):
                yield file, pointer

    def ask_again(self, pointer: Pointer, since: float, deadline: float) -> str:
        """Fetch the commit that a tag or branch leads to now, because somebody asked.

        Args:
            pointer: What ``saved`` found.
            since: An answer counts only if the server was asked after this ``time.time``.
            deadline: When ``time.monotonic`` reaches this, Git is stopped, and nothing
                is saved any more.

        Returns:
            The commit that is saved now.

        Raises:
            OSError: If this computer cannot save it.
            UnusableSchemaError: If the repository cannot be read.
        """
        # Checked again, because the file can be damaged. A source names no path
        address = parse_git_address(pointer.source, default_path="any")
        if address is None:
            raise UnusableSchemaError(NOT_AN_ADDRESS)
        # Not folder_for, because what is only there for this session is not saved
        base = self.cache / digest(address.repository)
        commit = fetch_newest(
            base, address, pointer.commit, since, deadline, save_until=deadline
        )
        with self.folder_lock:
            # A session that could not write the cache before has older copies of its own
            self.folder = self.cache
        return commit

    def read_file(
        self, base: Path, address: GitAddress, deadline: float
    ) -> Path | None:
        """Get the copy of a file from a commit that is in the cache."""
        file = base / address.ref / copy_name(address.path)
        if not file_exists(file):
            # As in keep_folder, Git is not asked again
            absent = file.with_name(f"{file.name}{ABSENT}")
            if file_exists(absent):
                return None
            blob = find_blob(git_folder(base, address.ref), address, deadline)
            if not blob:
                remember(absent, b"")
                return None
            self.unless_failed(
                str(address),
                lambda: keep_files(base, address.ref, {file: blob}, deadline),
                deadline,
            )
        # Another process can be moving it into place, and its readers would not wait
        retry_while_in_use(lambda: file.open("rb").close())
        return file

    def unless_failed(self, name: str, get: Callable[[], T], deadline: float) -> T:
        """Fetch something, or raise the same problem again if that failed just now."""
        now = time.monotonic()
        failures = self.failures
        failure = failures.get(name)
        if (
            failure
            and now - failure.at < RETRY_SECONDS
            and deadline - now < failure.needs
        ):
            raise UnusableSchemaError(failure.problem)
        try:
            return get()
        except OutOfTimeError as e:
            failures[name] = Failure(time.monotonic(), str(e), 2 * e.seconds)
            raise
        except (OSError, UnusableSchemaError) as e:
            why = f"{COULD_NOT_KEEP}: {e}" if isinstance(e, OSError) else e
            problem = f"{why} {ASKS_AGAIN}"
            failures[name] = Failure(time.monotonic(), problem, math.inf)
            raise UnusableSchemaError(problem) from e


class GitLookup:
    """Reads what the search for the schema of one file needs from Git repositories.

    Attributes:
        deadline: When ``time.monotonic`` reaches this, no repository is asked any more.
        refresh_seconds: How long the repositories with a saved commit can still take.
            Only one that could not be refreshed uses up some of it.
        told: What the search came across, for ``notes``.
    """

    def __init__(self, files: GitFiles, deadline: float) -> None:
        """Start a search."""
        self.files = files
        self.deadline = deadline
        self.refresh_seconds = QUICK_FETCH_SECONDS
        self.told: SearchNotes = {
            "unknown_keys": {},
            "catalogs_not_trusted": {},
            "catalogs_not_read": {},
            "left_out": {},
            "outside_the_project": {},
            "copies_only_on_this_computer": {},
            "copies_from_cache_dirs": {},
        }

    @property
    def notes(self) -> SearchNotes:
        """What a reader has to know about the search, without what never came up."""
        # Repositories that were asked together answer in any order
        return {
            about: dict(sorted(places.items()))
            for about, places in self.told.items()
            if places
        }

    def holds(self, url: str) -> bool:
        """Tell whether there is a file at a URL, without a fetch of its content.

        Args:
            url: Of a file on this computer, or in a Git repository with a commit id.

        Raises:
            UnusableSchemaError: If its repository cannot be read.
        """
        if address := parse_git_address(url):
            return self.files.holds(address, self.deadline)
        return file_exists(local_path(url))

    def at_commits(self, schemas: list[SchemaInfo]) -> list[SchemaInfo]:
        """Do what ``at_commit`` does for several schemas at the same time."""
        return together(self.at_commit, schemas)

    def find(
        self, place: SchemaInfo, address: GitAddress
    ) -> tuple[SchemaInfo, Path | None]:
        """Find the file of a schema or catalog, and fetch it if needed.

        Returns:
            The place with the full commit in its URL, and the copy of the file. No copy
            if the commit has no such file.

        Raises:
            UnusableSchemaError: If its repository cannot be read.
        """
        refresh_deadline = time.monotonic() + self.refresh_seconds
        copy = self.files.read(address, self.deadline, refresh_deadline)
        if copy.refresh_problem:
            left = refresh_deadline - time.monotonic()
            self.refresh_seconds = min(self.refresh_seconds, left)
        # The ID of a commit follows nothing, but the catalog can have followed a name
        is_id = COMMIT_ID.fullmatch(address.ref)
        follows = place.follows if is_id else quote(address.ref, PLAIN_MARKS)
        return replace(place, url=str(copy.address), follows=follows), copy.file

    def at_commit(self, schema: SchemaInfo) -> SchemaInfo:
        """Fetch a schema, if it is in a Git repository.

        Returns:
            The same with the full commit in its URL. If it cannot be read, the same with
            the problem.
        """
        schema = checked_address(schema)
        if schema.problem:
            return schema
        try:
            if address := parse_git_address(schema.file):
                self.files.read(address, self.deadline)
            address = parse_git_address(schema.url)
            if address is None:
                return schema
            found, file = self.find(schema, address)
        except UnusableSchemaError as e:
            return replace(schema, problem=str(e))
        return found if file else replace(found, problem=NOT_IN_COMMIT)


def together(read: Callable[[S], T], places: list[S]) -> list[T]:
    """Read several places at the same time, because each can wait for its server."""
    # Most searches read one, and it is seldom in a repository
    if len(places) <= 1:
        return [read(place) for place in places]
    with ThreadPoolExecutor(max_workers=MAX_FETCHES) as executor:
        return list(executor.map(read, places))


@dataclass(frozen=True)
class FolderList:
    """Which files a folder of a commit has, as the cache keeps it.

    Attributes:
        folder: Its path, or empty text for the top one.
        ending: The pattern that the path of a file has to fit.
        flags: Those of the pattern.
        files: The name of the copy of each file by its path, or empty text for a link.
    """

    folder: str
    ending: str
    flags: int
    files: dict[str, str] = field(default_factory=dict)

    @property
    def file_name(self) -> str:
        """The name of the file for the list. Commits have the same one for a folder."""
        return f"{digest(f'{self.folder}/{self.ending}')}{LIST}"

    def places(self, copies: Path) -> dict[str, Path | None]:
        """Get the copy of each file, or None for a link."""
        return {path: copies / n if n else None for path, n in self.files.items()}

    def for_commit(self, there: dict[str, tuple[str, str]]) -> FolderList:
        """Make the list of the same folder for what ``list_tree`` found in a commit."""
        files = {
            path: "" if mode == LINK else copy_name(path)
            for path, (mode, _) in there.items()
            if (mode == LINK or mode not in NO_FILES)
            and posixpath.dirname(path) == self.folder
            and re.search(self.ending, path, self.flags)
        }
        return replace(self, files=files)

    def keep_in(self, copies: Path) -> None:
        """Keep the list with the copies of a commit."""
        remember(copies / self.file_name, json.dumps(asdict(self)).encode())


def read_list(kept: Path) -> FolderList | None:
    """Read the list of a folder, if the cache has it and can read it."""
    try:
        return FolderList(**json.loads(retry_while_in_use(kept.read_bytes)))
    except (OSError, ValueError, TypeError):
        return None


def remember(file: Path, answer: bytes) -> None:
    """Keep what Git answered about a commit. This only saves time, so it can fail."""
    with contextlib.suppress(OSError):
        replace_file(file, answer)


def copy_name(path: str) -> str:
    """Get the name for the copy of a file.

    It keeps the ending, which says in which format a schema is written.
    """
    ending = PurePosixPath(path).suffix
    return digest(path) + (ending if ending[1:].isalnum() else "")


def keep_files(
    base: Path, commit: str, blobs: dict[Path, str], deadline: float
) -> None:
    """Write the contents of files in a commit to their copies, and fetch what is missing.

    Args:
        base: Folder of the repository.
        commit: One that is in the cache.
        blobs: The id of the content for each copy.
        deadline: When ``time.monotonic`` reaches this, Git is stopped.
    """
    # Another commit can have the same content
    contents = base / "contents"
    missing = sorted({b for b in blobs.values() if not file_exists(contents / b)})
    if missing:
        fetch_contents(git_folder(base, commit), missing, contents, deadline)
    for copy, blob in blobs.items():
        add_file(copy, retry_while_in_use((contents / blob).read_bytes))


def fetch_contents(
    repository: Path, blobs: list[str], contents: Path, deadline: float
) -> None:
    """Fetch contents by their ids, and write each to the file with its id as its name."""
    options = ("--quiet", "--no-tags", "--filter=blob:none")
    with new_objects(repository) as objects:
        run = functools.partial(git_output, repository, objects=objects)
        for start in range(0, len(blobs), FILES_TOGETHER):
            together = blobs[start : start + FILES_TOGETHER]
            if len(together) == 1:
                # Git fetches the content here, without another program for that
                args = ("cat-file", "blob", *together)
                add_file(contents / together[0], run(*args, deadline=deadline))
                continue
            run("fetch", *options, "origin", *together, deadline=deadline)
            # One program for all, because on Windows each start takes long
            printed = run(
                "cat-file",
                "--batch",
                deadline=local_deadline(deadline),
                asks="\n".join(together).encode(),
            )
            for blob, content in split_contents(printed):
                add_file(contents / blob, content)


def split_contents(printed: bytes) -> Iterator[tuple[str, bytes]]:
    """Split what ``git cat-file --batch`` prints for files that the repository has.

    Yields:
        The id of each content, and the content.
    """
    start = 0
    while start < len(printed):
        end_of_line = printed.index(b"\n", start)
        blob, _, size = printed[start:end_of_line].decode().split()
        end = end_of_line + 1 + int(size)
        yield blob, printed[end_of_line + 1 : end]
        start = end + 1  # A line break follows


@contextlib.contextmanager
def new_objects(repository: Path) -> Generator[Path]:
    """Make a folder for what Git fetches, so that it only reads the one of a repository.

    Several programs can fetch the same content at the same time. On Windows, Git fails
    if it has to write a file that another Git is reading.

    Yields:
        The folder. Git also finds there what the repository has.
    """
    with tempfile.TemporaryDirectory(
        prefix="new-", dir=repository.parent, ignore_cleanup_errors=True
    ) as folder:
        objects = Path(folder)
        (objects / "info").mkdir()
        shared = os.fsencode(f"{(repository / 'objects').as_posix()}\n")
        (objects / "info/alternates").write_bytes(shared)
        yield objects


def keep_files_of(base: Path, old: str, new: str, deadline: float) -> None:
    """Fetch the files that were read from an old commit as they are in a new one.

    Also those that the old one did not have: a file that a check looked for, and one in
    a folder that it read.
    """
    if not old or old == new or not (base / old).is_dir():
        return
    copies = base / new
    there = list_tree(git_folder(base, new), "-r", new, deadline=deadline)
    kept = list((base / old).iterdir())
    lists = [
        listed.for_commit(there)
        for file in kept
        if file.suffix == LIST and (listed := read_list(file))
    ]
    wanted = {file.name.removesuffix(ABSENT) for file in kept}
    wanted.update(*(listed.files.values() for listed in lists))
    keep_files(base, new, missing_copies(copies, there, wanted), deadline)
    for listed in lists:
        listed.keep_in(copies)


def missing_copies(
    copies: Path, there: dict[str, tuple[str, str]], wanted: set[str]
) -> dict[Path, str]:
    """Find which files of a commit have no copy yet.

    Args:
        copies: The folder for the copies of the commit.
        there: What ``list_tree`` found in it.
        wanted: The names of the copies that count.

    Returns:
        The id of the content for each copy.
    """
    missing = {}
    for path, (mode, blob) in there.items():
        name = copy_name(path)
        if name in wanted and mode not in NO_FILES and not file_exists(copies / name):
            missing[copies / name] = blob
    return missing


def digest(text: str) -> str:
    """Get a name for a file or folder that any text can have."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def git_folder(base: Path, commit: str) -> Path:
    """Get the Git folder that holds a commit."""
    return base / f"{commit}.git"


def is_whole(base: Path, commit: str, deadline: float) -> bool:
    """Tell whether Git can read the names of all files in a commit of the cache."""
    args = ("ls-tree", "-r", "--name-only", commit)
    done = run_git(git_folder(base, commit), *args, deadline=deadline)
    return done.returncode == 0


def an_hour_ago() -> float:
    """Get the time since which an answer counts for a check."""
    return time.time() - MAX_AGE_SECONDS


@dataclass(frozen=True)
class Pointer:
    """What the cache has for a ref. It is empty if the ref was never fetched.

    Attributes:
        commit: The commit that the ref led to.
        asked: When the server was asked for it, by ``time.time``.
        source: The address of the repository and the ref, as ``GitAddress.source``.
    """

    commit: str = ""
    asked: float = 0.0
    source: str = ""

    def is_newer_than(self, since: float) -> bool:
        """Tell whether the server was asked after a time. The clock can have been ahead."""
        return since < self.asked <= time.time()

    def keep_in(self, file: Path, deadline: float = math.inf) -> bool:
        """Write it in one step, unless ``time.monotonic`` has reached a deadline.

        Returns:
            Whether it was written.
        """
        return replace_file(
            file,
            f"{self.commit} {self.asked} {self.source}".encode(),
            only_if=lambda: time.monotonic() <= deadline,
        )


def read_pointer(file: Path) -> Pointer:
    """Read what the cache has for a ref."""
    try:
        text = retry_while_in_use(file.read_bytes).decode()
        commit, asked, source = text.split(maxsplit=2)
        return Pointer(commit, float(asked), source)
    except (OSError, ValueError):
        return Pointer()


def fetch_newest(
    base: Path,
    address: GitAddress,
    known: str,
    since: float,
    deadline: float,
    save_until: float = math.inf,
) -> str:
    """Fetch the commit that a ref leads to now, and save that it does.

    Args:
        base: Folder of the repository.
        address: Its ref is the one to ask for.
        known: The commit that the ref led to before, or empty text. The files that were
            read from it are fetched too.
        since: The server is not asked if it was asked after this ``time.time``.
        deadline: When ``time.monotonic`` reaches this, Git is stopped.
        save_until: When it reaches this, the known commit stays.

    Returns:
        The commit that counts now. Another process can have asked later than this one.

    Raises:
        OutOfTimeError: If the time ended.
    """
    file = base / digest(address.ref)
    # A slow server can need several searches until the files are there too
    unfinished = file.with_suffix(".next")
    found = read_pointer(unfinished)
    if not found.is_newer_than(since) or not is_whole(base, found.commit, deadline):
        asked = time.time()
        found = Pointer(fetch(base, address, deadline), asked, address.source)
        found.keep_in(unfinished)
    keep_files_of(base, known, found.commit, deadline)
    # Last, so that the known commit counts until then. Another process can have asked
    # later and finished earlier
    saved = read_pointer(file)
    if saved.is_newer_than(found.asked) and is_whole(base, saved.commit, deadline):
        return saved.commit
    if not found.keep_in(file, save_until):
        raise OutOfTimeError(TOOK_TOO_LONG, 0)
    return found.commit


def fetch(base: Path, address: GitAddress, deadline: float) -> str:
    """Fetch a commit with the names of its files, but without their contents.

    A server that does not allow filters sends the contents too.

    Returns:
        The full commit id.
    """
    try:
        return fetch_into_new(base, address, deadline)
    except UnusableSchemaError as e:
        if not any(words in str(e) for words in OTHER_IDS):
            raise
        # Older versions of Git do not know this option, so it is only the second try
        return fetch_into_new(base, address, deadline, "--object-format=sha256")


def fetch_into_new(base: Path, address: GitAddress, deadline: float, *form: str) -> str:
    """Do what ``fetch`` does, with ids in this form, or SHA-1 without one."""
    base.mkdir(parents=True, exist_ok=True)
    # On Windows, a program that Git left behind can still use the folder
    with tempfile.TemporaryDirectory(
        prefix="new-", dir=base, ignore_cleanup_errors=True
    ) as folder:
        new = Path(folder) / "new.git"
        run = functools.partial(git_output, new, deadline=deadline)
        run("init", "--quiet", "--bare", "--template=", *form)
        run("remote", "add", "--", "origin", address.repository)
        options = ("--quiet", "--no-tags", "--no-recurse-submodules")
        smallest = ("--depth", "1", "--filter=blob:none")
        run("fetch", *options, *smallest, "--", "origin", address.ref)
        commit = run("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip()
        for file in new.rglob("*"):
            # Git does it for its pack files, and makes them read-only
            if file.is_file() and file.parent.name != "pack":
                write_to_disk(file)
        try:
            retry_while_in_use(lambda: new.rename(git_folder(base, commit)))
        except OSError:
            # It is there if another process was faster, or if nothing changed
            if not is_whole(base, commit, deadline):
                replace_damaged(base, commit, new, deadline)
    return commit


def replace_damaged(base: Path, commit: str, new: Path, deadline: float) -> None:
    """Replace a Git folder that lost a part, unless another process has done it.

    Raises:
        OSError: If it cannot be replaced.
    """
    place = git_folder(base, commit)
    lock = portalocker.Lock(
        place.with_suffix(".lock"), timeout=deadline - time.monotonic()
    )
    # Some network drives have no locks. Two processes that do this at once are rare
    with contextlib.suppress(OSError, portalocker.LockException):
        lock.acquire()
    try:
        if is_whole(base, commit, deadline):
            return
        if place.exists():
            retry_while_in_use(lambda: place.rename(new.with_name("old.git")))
        retry_while_in_use(lambda: new.rename(place))
    except OSError:
        # One that has just fetched the commit does not see that it was there
        if not is_whole(base, commit, deadline):
            raise
    finally:
        lock.release()


def local_deadline(deadline: float) -> float:
    """Get a deadline for a question about what is on this computer."""
    return max(deadline, time.monotonic() + LOCAL_SECONDS)


def find_blob(repository: Path, address: GitAddress, deadline: float) -> str:
    """Get the id of the content that a file has in a commit, or empty text without one.

    Raises:
        UnusableSchemaError: If something else than a file is at the path.
    """
    args = (address.ref, "--", address.path)
    listed = list_tree(repository, *args, deadline=deadline)
    mode, blob = next(iter(listed.values()), ("", ""))
    if mode in NO_FILES:
        raise UnusableSchemaError(f"in commit {address.ref}, {NO_FILES[mode]}")
    return blob


def list_folder(
    repository: Path, folder: GitAddress, deadline: float
) -> dict[str, tuple[str, str]]:
    """List what is right in a folder of a commit, as ``list_tree`` does."""
    place = ("--", f"{folder.path}/") if folder.path else ()
    return list_tree(repository, folder.ref, *place, deadline=deadline)


def list_tree(
    repository: Path, *args: str, deadline: float
) -> dict[str, tuple[str, str]]:
    """List what a commit in the cache has.

    Args:
        repository: The Git folder of the commit.
        args: What ``git ls-tree`` takes, such as the commit.
        deadline: As for ``find_blob``. There is always some time, because no server is
            asked.

    Returns:
        The mode that Git gives to each path, and the id of the content.

    Raises:
        MissingCommitError: If Git cannot read the commit.
    """
    if not repository.is_dir():
        raise MissingCommitError(f"commit {repository.stem} is not on this computer")
    command = ("ls-tree", "-z", "--full-tree", *args)
    done = run_git(repository, *command, deadline=local_deadline(deadline))
    if done.returncode:
        raise MissingCommitError(git_error(done.stderr))
    listed = {}
    for line in done.stdout.split(b"\0")[:-1]:
        place, _, path = line.partition(b"\t")
        mode, _, blob = place.decode().split()
        # Names that are no UTF-8 stay different from each other
        listed[path.decode(errors="backslashreplace")] = mode, blob
    return listed


def git_output(
    repository: Path,
    *args: str,
    deadline: float,
    objects: Path | None = None,
    asks: bytes = b"",
) -> bytes:
    """Run a Git command in a repository of the cache, and return what it prints.

    Args:
        repository: The Git folder.
        args: The command.
        deadline: When ``time.monotonic`` reaches this, Git is stopped.
        objects: The folder for what Git fetches, if it is not the one of the repository.
        asks: What the command reads from its input.

    Raises:
        OutOfTimeError: If it takes longer than until the deadline.
        UnusableSchemaError: If Git is missing or fails.
    """
    done = run_git(repository, *args, deadline=deadline, objects=objects, asks=asks)
    if done.returncode:
        # The settings can replace an address by one with a login
        named = ("remote", "get-url", "origin")
        used = run_git(repository, *named, deadline=time.monotonic() + LOCAL_SECONDS)
        login = used.stdout.decode(errors="replace").partition("://")[2]
        login = login.partition("/")[0].rpartition("@")[0]
        reason = git_error(done.stderr) or f"Git ended with code {done.returncode}"
        raise UnusableSchemaError(reason.replace(f"{login}@", "") if login else reason)
    return done.stdout


def git_error(printed: bytes) -> str:
    """Get the reason from what a Git command that failed printed.

    It is the first line that starts with "fatal:". The line before it can say what
    went wrong in another program, such as SSH.
    """
    lines = [line.strip() for line in printed.decode(errors="replace").splitlines()]
    lines = [line for line in lines if line]
    fatal = [n for n, line in enumerate(lines) if line.startswith("fatal:")]
    last = fatal[0] if fatal else len(lines) - 1
    return TRIED_FOR.sub("", "; ".join(lines[max(0, last - 1) : last + 1]))


def run_git(
    repository: Path,
    *args: str,
    deadline: float,
    objects: Path | None = None,
    asks: bytes = b"",
) -> subprocess.CompletedProcess[bytes]:
    """Run a Git command until a deadline, without a way to ask anybody anything."""
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise OutOfTimeError(
            "there was no time left to ask for it, because others took too long", 0
        )
    git = find_program("git")
    if git is None:
        raise UnusableSchemaError("it takes Git to read it, and there is no Git here")
    if git.lower().endswith((".bat", ".cmd")):
        raise UnusableSchemaError(
            f"Git is a batch file here ({git}), which could run a part of the address "
            "as a command. Put a folder with git.exe before it in PATH"
        )
    # This ends a request without an answer if this process is killed, and so cannot stop
    # its Git. It does not count while a connection starts
    slow = ("-c", f"http.lowSpeedTime={int(seconds) + 1}")
    command = [git, *GIT_ARGS, *slow, f"--git-dir={repository}", *args]
    # Not pipes, because on Windows Python waits for each program that holds one
    with (
        tempfile.TemporaryFile() as output,
        tempfile.TemporaryFile() as errors,
        tempfile.TemporaryFile() as questions,
    ):
        questions.write(asks)
        questions.seek(0)
        process = subprocess.Popen(
            command,
            cwd=repository.parent,
            env=git_environment(objects),
            stdin=questions,
            stdout=output,
            stderr=errors,
            # SSH asks its questions on the terminal of its session
            start_new_session=True,
        )
        try:
            code = process.wait(seconds)
        except subprocess.TimeoutExpired:
            raise OutOfTimeError(TOOK_TOO_LONG, seconds) from None
        finally:
            stop(process)
        return subprocess.CompletedProcess(args, code, content(output), content(errors))


def content(file: IO[bytes]) -> bytes:
    """Get what a file holds without a move of its position.

    A program that Git left behind shares the position, and would write over the start.
    """
    size = os.fstat(file.fileno()).st_size
    if not size:
        return b""
    with mmap.mmap(file.fileno(), size, access=mmap.ACCESS_READ) as view:
        return view[:]


def git_environment(objects: Path | None) -> dict[str, str]:
    """Get the environment for Git: the user's, without another repository in it."""
    kept = {
        name: value for name, value in os.environ.items() if name not in PLACE_VARIABLES
    }
    place = {"GIT_OBJECT_DIRECTORY": str(objects)} if objects else {}
    return NO_WINDOW | {"GIT_ALLOW_PROTOCOL": ":".join(SCHEMES)} | kept | QUIET | place


def stop(process: subprocess.Popen[bytes]) -> None:
    """End Git with the programs that it started, unless it has ended by itself."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        # First the whole tree, because kill() ends only Git, and SSH can wait forever
        if taskkill := find_program("taskkill"):
            subprocess.run(
                [taskkill, "/T", "/F", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        process.kill()
    else:
        # The group can have ended in this moment
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    process.wait()


__all__ = [
    "ASKS_AGAIN",
    "FETCH_SECONDS",
    "IS_A_LINK",
    "NOT_IN_COMMIT",
    "ON_THIS_COMPUTER",
    "PREFIX",
    "QUICK_FETCH_SECONDS",
    "RETRY_SECONDS",
    "GitFiles",
    "GitLookup",
    "checked_address",
    "digest",
    "followed_url",
    "parse_git_address",
    "together",
    "without_login",
]
