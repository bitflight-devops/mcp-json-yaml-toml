"""The file with the saved schema settings, which all running servers share."""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import shutil
import time
import uuid
from typing import TYPE_CHECKING, TypeVar

import portalocker
from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object, object_to_json

from mcp_json_yaml_toml.config import WRITABLE_HOME
from mcp_json_yaml_toml.json_utils import dump_json, load_json
from mcp_json_yaml_toml.schemas.models import SchemaConfig, UnusableSchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

# A server holds the lock for a few milliseconds, so one that takes longer hangs
LOCK_SECONDS = 10.0
IN_USE_SECONDS = 5.0

T = TypeVar("T")

# What ``identity`` tells a file by
FileIdentity = tuple[int, int, int]

logger = logging.getLogger(__name__)


def file_exists(path: Path) -> bool:
    """Check whether a path leads to a file. One that cannot be checked does not."""
    try:
        return path.is_file()
    except OSError:  # Such as a name that is too long
        return False


def folder_exists(path: Path) -> bool:
    """Check whether a path leads to a folder. One that cannot be checked does not."""
    try:
        return path.is_dir()
    except OSError:  # Python 3.13 raises it if a folder above refuses access
        return False


def identity(path: Path) -> FileIdentity | None:
    """Get what tells a file from each one that replaces it. None if there is no file."""
    try:
        found = path.stat()
    except (OSError, ValueError):  # ValueError for a NUL character in the name
        return None
    # The number alone is not enough, because a new file can get the one of a deleted file
    return found.st_ino, found.st_mtime_ns, found.st_size


def load_config(path: Path) -> SchemaConfig:
    """Read the settings as they are now. Another server can change them at any time.

    Raises:
        UnusableSchemaError: If the file is there but does not hold them.
    """
    try:
        content = retry_while_in_use(path.read_bytes)
        return json_to_object(SchemaConfig, load_json(content))
    except (FileNotFoundError, NotADirectoryError):
        return SchemaConfig()
    except (OSError, ValueError, JsonKeyError, JsonTypeError, JsonValueError) as e:
        raise UnusableSchemaError(
            f"the saved schema settings in {path} cannot be read ({e}). "
            "Correct that file, or delete it to start without them"
        ) from e


@contextlib.contextmanager
def change_config(path: Path) -> Generator[SchemaConfig]:
    """Change the settings in a block. No other server can save until it ends.

    Yields:
        The settings as they are now. The end of the block saves them.

    Raises:
        UnusableSchemaError: If the file does not hold the settings. It is left alone.
        TimeoutError: If another server keeps the file locked.
        OSError: If the file cannot be saved.
    """
    # A link to a shared file stays, and all who share that file use one lock
    path = path.resolve()
    with explain_failed_save(path):
        path.parent.mkdir(parents=True, exist_ok=True)
    # The lock file stays. A server that waits on a deleted one would not exclude
    # another that makes a new one.
    lock = portalocker.Lock(
        path.with_name(f"{path.name}.lock"), timeout=LOCK_SECONDS, check_interval=0.02
    )
    try:
        lock.acquire()
    except portalocker.AlreadyLocked as e:
        raise TimeoutError(
            f"Nothing was saved: another server keeps {path} locked"
        ) from e
    except (OSError, portalocker.LockException) as e:
        # Some network drives have no locks. Two saves at once are rare.
        logger.warning("Saving %s without a lock: %s", path, e)
    try:
        config = load_config(path)
        yield config
        content = dump_json(object_to_json(config), indent=2).encode()
        with explain_failed_save(path):
            replace_file(path, content)
    finally:
        lock.release()


@contextlib.contextmanager
def explain_failed_save(path: Path) -> Generator[None]:
    """Name the file and the setting that moves it, if the system refuses to save it.

    Raises:
        OSError: If the block raises one.
    """
    try:
        yield
    except OSError as e:
        raise OSError(
            f"The setting was not saved, because {path} cannot be written ({e}). "
            f"Start the server with {WRITABLE_HOME}"
        ) from e


def replace_file(
    path: Path,
    content: bytes,
    *,
    holds_secret: bool = False,
    only_if: Callable[[], bool] | None = None,
) -> bool:
    """Write a file in one step, so that a reader finds the old content or the new.

    A file that the system refuses to replace, because it is a mount of its own, is
    written in place instead. A reader can then find a part of the content, and a
    crash in that moment leaves a part of it in the file.

    Args:
        path: The file. If it is there, its permissions stay.
        content: What to write.
        holds_secret: Whether only the owner can read the file if it is a new one.
        only_if: Tells whether to replace the file. It is called directly before that,
            because it can take long until the content is on the disk.

    Returns:
        Whether the file has the content now.

    Raises:
        OSError: If the file cannot be written.
    """
    with written_beside(path, content, 0o600 if holds_secret else 0o666) as part:
        if path.exists():
            shutil.copymode(path, part)

        def replace_if_allowed() -> bool:
            if only_if and not only_if():
                return False
            part.replace(path)
            return True

        try:
            return retry_while_in_use(replace_if_allowed)
        except OSError as e:
            if e.errno != errno.EBUSY:
                raise
            # A file that is a mount by itself, as in a container, cannot be replaced
            path.write_bytes(content)
            return True


def add_file(path: Path, content: bytes) -> None:
    """Write a file whose content never changes, unless another process was faster."""
    path.parent.mkdir(exist_ok=True)
    # Windows refuses to replace a file, which a reader can have open
    with written_beside(path, content) as part, contextlib.suppress(FileExistsError):
        retry_while_in_use(lambda: part.rename(path))


@contextlib.contextmanager
def written_beside(
    path: Path, content: bytes, permissions: int = 0o666
) -> Generator[Path]:
    """Write content to a file next to a path, so that it can move there in one step.

    Args:
        path: Where the file will go.
        content: What to write.
        permissions: Those of the file, without what the umask takes away.

    Yields:
        The file. Its content is on the disk, because the path could otherwise lead to an
        empty file after a power cut.
    """
    part = path.with_name(f"{path.name}.{uuid.uuid4().hex}.part")
    try:
        part.touch(permissions)
        part.write_bytes(content)
        write_to_disk(part)
        yield part
    finally:
        with contextlib.suppress(OSError):
            part.unlink()


def write_to_disk(path: Path) -> None:
    """Wait until the content of a file is on the disk, and not only in memory."""
    with path.open("r+b") as file:
        os.fsync(file)


def retry_while_in_use(action: Callable[[], T]) -> T:
    """Do something with a file, again if Windows refuses because a program uses it.

    There, a file that is open cannot be replaced, nor opened while it is replaced.
    """
    deadline = time.monotonic() + IN_USE_SECONDS
    while True:
        try:
            return action()
        except PermissionError:
            if os.name != "nt" or time.monotonic() > deadline:
                raise
            time.sleep(0.01)
