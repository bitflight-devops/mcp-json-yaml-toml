"""What is known about a data file: whether it can be read, and whether it fits its schema.

``jyt-core`` reads the file and judges it. It never downloads, so the search for the
schema is here, and so is getting the schemas that it links to.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Literal, TypeVar

from mcp_json_yaml_toml.backends.core import FileReport, TooSlowError, check
from mcp_json_yaml_toml.schemas.catalog_files import SIDE_FILE_SCHEMA, parse_side_file
from mcp_json_yaml_toml.schemas.git_files import without_login
from mcp_json_yaml_toml.schemas.manager import is_web_address
from mcp_json_yaml_toml.schemas.messages import (
    SEARCH_NOTES,
    address_of,
    cut_middle,
    implied_note,
    list_places,
    no_schema_message,
    place_of,
    several_schemas_message,
    unchecked_schema_message,
    unread_state,
    way_to_choose,
)
from mcp_json_yaml_toml.schemas.models import FoundSchemas, UnusableSchemaError
from mcp_json_yaml_toml.services.json_note import json_note

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from concurrent.futures import Future
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.models import SchemaInfo

__all__ = ["CALL_SECONDS", "FileCheck", "ask", "check_data_file"]

T = TypeVar("T")

# For all that a call waits for. A client that waits 60 seconds gets an error, and learns
# nothing
CALL_SECONDS = 50

# What the program has for its last answer when the time to fetch linked schemas ends
ANSWER_SECONDS = 10

# Each download mostly waits for its server
MAX_DOWNLOADS = 16

# Linked schemas of one check. The schema for templates of Azure leads to about 2,800. In
# one that leads to ever more, this ends the requests
MAX_LINKED = 5000

# A side file can have a mistake in every entry
MAX_FAULTS = 10
MAX_FAULT_CHARS = 300


@dataclass
class FileCheck:
    """What is known about a file.

    Attributes:
        path: The file.
        report: What the program says about it, as far as the check came. None if the
            time ended before its first answer.
        found: What the search for its schema found. Nothing if the call named a schema
            file, or if the file has no value to check.
        schema_file: The schema that the file was checked with.
        address: The web address of that schema, which its links start from.
        linked: The schemas that it links to, by address: each file, or the reason why
            there is none.
        document: The only document of a YAML file that was checked, from 0.
        problem: Why the only schema that was found could not be used.
        seconds: How long the check could take.
        timed_out: Whether the time ended before the last answer.
    """

    path: Path
    report: FileReport | None = None
    found: FoundSchemas = field(default_factory=lambda: FoundSchemas([]))
    schema_file: Path | None = None
    address: str = ""
    linked: dict[str, Path | str] = field(default_factory=dict)
    document: int | None = None
    problem: str = ""
    seconds: float = 0
    timed_out: bool = False

    @property
    def schema(self) -> SchemaInfo | None:
        """The schema that the search found, if it is only one."""
        return self.found.schemas[0] if len(self.found.schemas) == 1 else None

    @property
    def result(self) -> Literal["valid", "invalid", "not checked"]:
        """Whether the file fits its schema."""
        if self.timed_out or not self.report or not self.report.verdict:
            return "not checked"
        # A side file can have the right form and name what nobody can use
        if self.report.verdict == "valid" and self.found.unread:
            return "not checked"
        return self.report.verdict

    @property
    def message(self) -> str:
        """What there is to say about the schema, and about the check with it."""
        if self.timed_out:
            return (
                f"The file was not checked, because that takes more than {self.seconds:.0f} "
                "seconds. What was downloaded until then is kept for the next check."
            )
        if self.report and not self.report.verdict:
            return "" if self.report.broken else "There is no value to check."
        note = implied_note(self.path, self.found, names_unavailable=False)
        if self.schema and self.problem:
            return unchecked_schema_message(self.path, self.schema, self.problem, note)
        if not self.schema_file:
            schemas = self.found.schemas
            return (
                several_schemas_message(self.path, schemas)
                if schemas
                else no_schema_message(
                    self.path,
                    self.found,
                    is_unread=bool(self.report and self.report.unread),
                )
            )
        if self.schema and not note and self.result == "not checked":
            note = (
                f"The schema is {self.schema.name} ({address_of(self.schema)}).\n"
                f"{way_to_choose(self.path)}"
            )
        return "\n".join(filter(None, (*self.findings(), note)))

    @property
    def breach(self) -> str:
        """That the file breaks its schema, as words that follow its name."""
        if not self.schema or self.schema.implied:
            return "breaks its implied schema"
        place = place_of(self.schema.url, self.schema.file)
        return f"breaks its schema ({place})"

    def findings(self) -> Iterable[str]:
        """Say what the check with the schema found.

        Yields:
            Sentences, each for a line of its own.
        """
        if not self.report:
            return
        if self.report.summary:
            yield self.report.summary
        yield from self.report.faults
        yield from self.report.undecided
        is_valid = self.report.verdict == "valid"
        if self.found.unread:
            start = "The file has the right form, but it" if is_valid else "It"
            yield f"{start} {unread_state(self.found.unread)}."
        elif is_valid and self.schema and self.schema.implied:
            yield "The content fits its implied schema."

    def notes(self) -> list[str]:
        """Say what is odd about the file, although it can be read."""
        if not self.report:
            return []
        note = json_note(self.path, self.report.comment, self.report.comma)
        return [*([f"`{self.path}` {note}"] if note else []), *self.report.notes]


def check_data_file(
    path: Path,
    schema_manager: SchemaManager,
    *,
    schema_url: str | None = None,
    schema_file: Path | None = None,
    document: int | None = None,
    for_everyone: bool = False,
    deadline: float | None = None,
    git_deadline: float | None = None,
) -> FileCheck:
    """Find out whether a file can be read, and whether it fits its schema.

    Args:
        path: The file.
        schema_manager: Finds the schema, and gets what has to be downloaded.
        schema_url: The schema that the call chose.
        schema_file: The schema, if the call named its file. Then nobody looks for one.
        document: The only document of a YAML file to check, from 0.
        for_everyone: Whether what is outside the project is left out, and each copy of a
            schema that only this computer has.
        deadline: When ``time.monotonic`` reaches this, the check ends. Without it, the
            check has CALL_SECONDS.
        git_deadline: The same for the search in Git repositories, as in ``find_schemas``.

    Raises:
        RefusedError: If the file cannot be opened, is of no known format, or does not
            have the document.
        CoreError: If the program gives no answer.
    """
    now = time.monotonic()
    if deadline is None:
        deadline = now + CALL_SECONDS
    known = FileCheck(
        path, schema_file=schema_file, document=document, seconds=deadline - now
    )
    search = partial(
        schema_manager.find_schemas,
        schema_url=schema_url,
        git_deadline=git_deadline,
        looks_for_catalogs=True,
        for_everyone=for_everyone,
    )
    try:
        learn(known, schema_manager, search, deadline)
    # What was known before an error still counts
    except UnusableSchemaError as e:
        known.problem = str(e)
    except TooSlowError:
        known.timed_out = True
    return known


def learn(
    known: FileCheck,
    schema_manager: SchemaManager,
    search: Callable[[Path, str | None], FoundSchemas],
    deadline: float,
) -> None:
    """Fill in what is known about a file, as ``check_data_file`` does, step by step.

    Args:
        known: Gets what each step finds.
        schema_manager: Gets what has to be downloaded.
        search: Finds the schema from the path and from what the file names itself.
        deadline: When the check ends.

    Raises:
        UnusableSchemaError: If the only schema cannot be used.
        TooSlowError: If a step does not end in time.
        CoreError: If the program gives no answer.
    """
    if not known.schema_file:
        known.report = ask(known, deadline)
        if not known.report.verdict:
            return
        known.found = in_time(
            partial(search, known.path, known.report.schema_named), deadline
        )
        if not known.schema:
            return
        fetch = partial(schema_manager.get_schema_path, known.schema)
        known.schema_file = in_time(fetch, deadline)
        if is_web_address(known.schema.url):
            known.address = known.schema.url
    # The links of a schema only show when it is there, so this asks until the program
    # needs no more. One that cannot be fetched, or not in time, leaves open what it says
    while True:
        report = ask(known, deadline)
        if not report.needs:
            known.report = report
            return
        left = max(0, MAX_LINKED - len(known.linked))
        known.linked |= fetch_links(
            report.needs[:left], schema_manager, deadline - ANSWER_SECONDS
        )
        known.linked |= dict.fromkeys(
            report.needs[left:], f"a check uses at most {MAX_LINKED:,} linked schemas"
        )


def ask(known: FileCheck, deadline: float, older: Path | None = None) -> FileReport:
    """Ask the program about a file, with what is known about its schema.

    Args:
        known: What is known about the file.
        deadline: When the check ends.
        older: An older version of the file, in a file with the same name. What it has
            too is not in the answer.

    Raises:
        TooSlowError: If the time ends before the answer.
        CoreError: If the program gives no other answer.
    """
    is_side_file = known.schema_file == SIDE_FILE_SCHEMA
    report = check(
        known.path,
        seconds=deadline - time.monotonic(),
        schema=None if is_side_file else known.schema_file,
        address=known.address,
        linked=known.linked,
        document=known.document,
        before=older,
    )
    return judge_side_file(known.path, report) if is_side_file else report


def judge_side_file(path: Path, report: FileReport) -> FileReport:
    """Put into the report on a side file what its reader says about it.

    The reader decides whether the file counts, and has a rule of its own. The program
    would repeat a login that somebody wrote into an address.
    """
    broken = report.broken
    faults: list[str] = []
    try:
        side = parse_side_file(path.read_bytes())
    except UnusableSchemaError as e:
        # The program reads more than this reader can use, such as the number 1e400
        broken = broken or [f"The server cannot use this file, because {e}."]
        verdict = None
    else:
        faults += [
            cut_middle(text, MAX_FAULT_CHARS) for text in side.faults[:MAX_FAULTS]
        ]
        if len(side.faults) > MAX_FAULTS:
            faults.append(f"and {len(side.faults) - MAX_FAULTS:,} more")
        if side.unknown_keys:
            keys = list_places(side.unknown_keys)
            faults.append(f"{SEARCH_NOTES['unknown_keys']}: {keys}")
        verdict = "invalid" if faults else "valid"
    return replace(
        report,
        broken=broken,
        verdict=verdict,
        faults=faults,
        notes=list(map(without_login, report.notes)),
        fingerprint=f"{report.fingerprint} {broken} {faults}",
    )


def fetch_links(
    urls: list[str], schema_manager: SchemaManager, deadline: float
) -> dict[str, Path | str]:
    """Get the file of each linked schema, or the reason why there is none."""
    web = [url for url in urls if is_web_address(url)]
    fetches = [partial(schema_manager.fetch_schema_to_cache, url) for url in web]
    places: dict[str, Path | str] = dict.fromkeys(
        urls, "only a link that starts with http:// or https:// is followed"
    )
    for url, future in zip(web, start(fetches, deadline), strict=True):
        try:
            places[url] = result_of(future)
        except UnusableSchemaError as e:
            places[url] = str(e)
        except TooSlowError:
            places[url] = (
                "the time for a check was over before it was there. The next check goes "
                "on from here"
            )
    return places


def in_time(call: Callable[[], T], deadline: float) -> T:
    """Make a call that can wait for a server.

    Raises:
        TooSlowError: If it does not end in time.
    """
    [future] = start([call], deadline)
    return result_of(future)


def result_of(future: Future[T]) -> T:
    """Get what a call gave.

    Raises:
        TooSlowError: If it has not ended, or never began.
    """
    if future.cancelled() or not future.done():
        raise TooSlowError
    return future.result()


def start(calls: Sequence[Callable[[], T]], deadline: float) -> list[Future[T]]:
    """Make calls that wait for servers, some at a time, until all end or the time does.

    What still runs then goes on without anybody who waits for it, so that the cache gets
    what it downloads.
    """
    pool = ThreadPoolExecutor(MAX_DOWNLOADS)
    futures = [pool.submit(call) for call in calls]
    wait(futures, timeout=max(0, deadline - time.monotonic()))
    pool.shutdown(wait=False, cancel_futures=True)
    return futures
