"""The logins that this computer keeps for hosts, in the file that Git and curl read."""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

# With the last one, servers such as GitHub hide that a private file exists
REFUSALS = frozenset({401, 403, 404})

COMMENT = re.compile(r"^[ \t]*#.*\n?", re.MULTILINE)

# A macro up to its empty line, a value in quotes, or a word
PART = re.compile(
    r'macdef\s.*?(?:\n\n|\Z)|"(?P<quoted>(?:\\.|[^"\\\n])*)"|\S+',
    re.DOTALL | re.IGNORECASE | re.ASCII,
)


class RefusedError(httpx.HTTPStatusError):
    """Raised when a host refuses a request. Its text says what became of a login."""


class UnreadableLoginsError(Exception):
    """Raised when the file with the logins cannot be read. Its text quotes none of it."""


class LoginIfRefused(httpx.Auth):
    """Asks without a login, and again with the one of this computer if a host refuses.

    Not at once, because a host can refuse a login that has expired even for a file that
    everybody can read.
    """

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response, None]:
        """Send a request, and then to each host on the way the login that it wants.

        Yields:
            Each request.

        Raises:
            RefusedError: If a host refuses, and more than its status can be told.
        """
        name, password = request.url.username, request.url.password
        if name or password:
            request = add_login(request, name, password)
        answer = yield request
        told = " to the login in the address"
        # A redirect to another host leaves the login of the first one behind
        while answer.status_code in REFUSALS and not has_login(answer.request):
            url, file = answer.request.url, login_file()
            host = url.raw_host.decode()
            try:
                login = find_login(file, url)
            except UnreadableLoginsError as e:
                told = f", and {file}, which can have a login for {host}, {e}"
                break
            if login:
                answer = yield add_login(answer.request, *login)
                told = f" to a request with the login for {host} from {file}"
            elif answer.status_code == httpx.codes.NOT_FOUND:
                return  # Mostly, there is no such file
            elif url.scheme == "https":
                told = f", and there is no login for {host} in {file}"
                break
            else:
                told = f", and a login from {file} is sent only to https addresses"
                break
        if answer.status_code in REFUSALS:
            raise RefusedError(
                f"the server answered HTTP {answer.status_code}{told}",
                request=answer.request,
                response=answer,
            )


def has_login(request: httpx.Request) -> bool:
    """Tell whether a request was sent with a login."""
    return "Authorization" in request.headers


def add_login(request: httpx.Request, name: str, password: str) -> httpx.Request:
    """Put a login into a request."""
    return next(httpx.BasicAuth(name, password).auth_flow(request))


def login_file() -> Path:
    """Get the file with the logins: the one that NETRC names, or the one at home."""
    if named := os.environ.get("NETRC"):
        with contextlib.suppress(RuntimeError):  # For ~name, if there is no such user
            return Path(named).expanduser()
        return Path(named)
    file, other = Path.home() / ".netrc", Path.home() / "_netrc"
    # Path.exists can raise an error, and then no message would name the file
    use_other = os.access(other, os.F_OK) and not os.access(file, os.F_OK)
    return other if use_other else file


def find_login(file: Path, url: httpx.URL) -> tuple[str, str] | None:
    """Get the name and the password that may be sent to an address.

    The entry "default" does not count: a file of a project can name any host, and that
    host would get the login.

    Raises:
        UnreadableLoginsError: If the file is there and cannot be read.
    """
    if url.scheme != "https":
        return None
    try:
        # An editor on Windows can put a mark of the encoding at the start
        text = file.read_text("utf-8-sig")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise UnreadableLoginsError("is not in UTF-8") from None
    except OSError as e:
        raise UnreadableLoginsError(f"cannot be read ({e.strerror})") from e
    host = url.raw_host.decode()
    for name, entry in read_entries(text):
        login = entry.get("login", ""), entry.get("password", "")
        if name.lower() == host and any(login):
            return login
    return None


def read_entries(text: str) -> Iterator[tuple[str, dict[str, str]]]:
    """Read the file as curl does, and with it Git.

    The module ``netrc`` of Python refuses files that these take, such as one with a
    comment after an empty line, and its error quotes a part of a password.

    Yields:
        The name of each host and what its entry says. What belongs to no host, such as
        the entry "default", has an empty name.
    """
    name = ""
    entry: dict[str, str] = {}
    parts = PART.finditer(COMMENT.sub("", text))
    for part in parts:
        key = part[0].lower()
        if key in {"login", "password", "account"}:
            entry[key] = value_of(next(parts, None))
        elif key in {"machine", "default"} or key.startswith("macdef"):
            yield name, entry
            name = value_of(next(parts, None)) if key == "machine" else ""
            entry = {}
    yield name, entry


def value_of(part: re.Match[str] | None) -> str:
    """Get what a part of the file stands for. At the end of the file, that is nothing."""
    if part is None:
        return ""
    if part["quoted"] is None:
        return part[0]
    return re.sub(r"\\(.)", r"\1", part["quoted"], flags=re.DOTALL)
