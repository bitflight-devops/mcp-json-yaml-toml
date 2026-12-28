"""One download of a file, shared by every process that needs it."""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx
import portalocker

from mcp_json_yaml_toml.backends.base import YQError

if TYPE_CHECKING:
    from pathlib import Path

REQUEST_TIMEOUT_SECONDS = 60
# Longer than the request timeout, so that a download that gets no data ends first
STALLED_AFTER_SECONDS = 90
LOG_EVERY_SECONDS = 10

logger = logging.getLogger(__name__)


def download(url: str, path: Path, sha256: str, headers: dict[str, str]) -> None:
    """Make sure that a path holds the verified file, sharing work with other processes.

    One process downloads to ``<name>.part``. The others wait as long as that file
    grows. If the download ends early, the next process continues it. A process
    downloads a copy of its own if the file system has no locks or the download stalls.

    Raises:
        YQError: If the download fails or its checksum differs.
        OSError: If the file cannot be saved.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.part")
    lock_file = path.with_name(f"{path.name}.lock")
    lock = portalocker.Lock(lock_file, timeout=0.2, check_interval=0.1)

    if not wait_for_turn(lock, path, part):
        if not path.exists():
            own_part = path.with_name(f"{path.name}.{uuid.uuid4().hex}.part")
            try:
                fetch_and_install(url, own_part, path, sha256, headers)
            finally:
                own_part.unlink(missing_ok=True)
        return

    try:
        if not path.exists():
            fetch_and_install(url, part, path, sha256, headers)
    finally:
        lock.release()
    # Only once the file exists: a process that waits on a deleted lock would not
    # exclude one that creates a new lock, and both would write the same part
    try:
        lock_file.unlink(missing_ok=True)
    except OSError as e:
        logger.debug("Another process still uses %s: %s", lock_file, e)


def wait_for_turn(lock: portalocker.Lock, path: Path, part: Path) -> bool:
    """Wait until this process holds the lock, and return whether it does.

    It does not if the file arrived, the download stalled, or locks do not work here.
    """
    size = size_of(part)
    last_growth = last_log = time.monotonic()
    while not path.exists():
        try:
            lock.acquire()
        except portalocker.AlreadyLocked:
            now = time.monotonic()
            if size_of(part) != size:
                size = size_of(part)
                last_growth = now
            elif now - last_growth > STALLED_AFTER_SECONDS:
                logger.warning("The download of %s by another process stalled", path)
                return False
            if now - last_log > LOG_EVERY_SECONDS:
                last_log = now
                logger.info("Another process downloads %s: %d bytes", path, size)
        except (OSError, portalocker.LockException) as e:
            logger.debug("Could not lock %s: %s", path, e)
            return False
        else:
            return True
    return False


def fetch_and_install(
    url: str, part: Path, path: Path, sha256: str, headers: dict[str, str]
) -> None:
    """Complete the part, verify it, and move it to its final path."""
    try:
        complete(url, part, sha256, headers)
        part.chmod(0o755)
        part.replace(path)
    except OSError:
        part.unlink(missing_ok=True)
        # Windows refuses to replace a program while another process runs it
        if not path.exists():
            raise


def complete(url: str, part: Path, sha256: str, headers: dict[str, str]) -> None:
    """Download what the part lacks, or all of it if the rest does not fit."""
    if matches(part, sha256):
        return
    continued = part.exists()
    fetch(url, part, headers)
    if continued and not matches(part, sha256):
        part.unlink()
        fetch(url, part, headers)
    if not matches(part, sha256):
        part.unlink()
        name = url.rpartition("/")[2]
        raise YQError(f"Checksum verification failed for {name}")


def fetch(url: str, part: Path, headers: dict[str, str]) -> None:
    """Append what the part lacks, or start over if the server cannot continue."""
    start = size_of(part)
    # Compressed content would make the size of the part a wrong offset
    headers = {**headers, "Accept-Encoding": "identity"}
    if start:
        headers["Range"] = f"bytes={start}-"
    try:
        with (
            httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client,
            client.stream("GET", url, headers=headers, follow_redirects=True) as answer,
        ):
            nothing_left = (
                answer.status_code == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
            )
            if not (start and nothing_left):
                write_answer(answer, part)
    except httpx.HTTPStatusError as e:
        raise YQError(f"Failed to download {url}: HTTP {e.response.status_code}") from e
    except httpx.RequestError as e:
        raise YQError(f"Network error downloading {url}: {e}") from e


def write_answer(answer: httpx.Response, part: Path) -> None:
    """Write a response as it arrives, after the part's content if it continues it."""
    answer.raise_for_status()
    continues = answer.status_code == HTTPStatus.PARTIAL_CONTENT
    with part.open("ab" if continues else "wb") as file:
        for chunk in answer.iter_bytes():
            file.write(chunk)


def size_of(path: Path) -> int:
    """Return the size of a file, or 0 if there is none."""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def matches(path: Path, sha256: str) -> bool:
    """Return whether a file exists and has the checksum."""
    if not path.exists():
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == sha256
