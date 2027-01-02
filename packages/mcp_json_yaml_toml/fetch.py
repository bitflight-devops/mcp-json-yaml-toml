"""Downloads for the program in Blood, which starts this with ``python -I -m``.

It gets an address on each line, and answers in any order with a line
``LENGTH STATUS ADDRESS`` and that many bytes. With a status from 200 to 299 they are the
file. With any other they say in words why there is none, and the status is 0 if no server
gave one. The program ends when its input does.

To import httpx takes longer than most downloads, so this uses httpcore2, on which httpx2 is
built.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import logging
import os
import queue
import ssl
import sys
import threading
import time
import zlib
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass

import httpcore2

from mcp_json_yaml_toml.certificates import (
    RefusedError,
    UntrustedError,
    open_with_trust,
    trusting_context,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

SECONDS = 10.0
# In use at once. As many can wait for another file
MOST_CONNECTIONS = 64
MOST_REDIRECTS = 20
REDIRECTS = {301, 302, 303, 307, 308}
# What can stand in a path or a query as it is, with the sign that starts an escape
AS_IT_IS = "!#$%&'()*+,/:;=?@[]~"
TOO_LONG = "the server took too long"
NOT_HTTP = "the server sent an answer that is not valid HTTP"
# The compressions that downloads.py undoes too. The second way allows bytes after the end of gzip,
# and deflate without its frame
UNPACK: dict[bytes, tuple[Callable[[bytes], bytes], ...]] = {
    b"gzip": (gzip.decompress, partial(zlib.decompress, wbits=zlib.MAX_WBITS | 16)),
    b"deflate": (zlib.decompress, partial(zlib.decompress, wbits=-zlib.MAX_WBITS)),
}


class NoFileError(Exception):
    """Raised when an address gives no file. Its text never quotes the address."""


def read_address(text: str) -> tuple[httpcore2.URL, str]:
    """Take an address apart, into its place and the header for its login.

    Raises:
        ValueError: If it is not a valid http or https address.
    """
    if any(character.isascii() and not character.isprintable() for character in text):
        raise ValueError
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError
    host = parts.hostname.encode("idna")
    if b" " in host:
        raise ValueError
    target = quote(parts.path or "/", AS_IT_IS, errors="surrogateescape")
    if parts.query:
        target += f"?{quote(parts.query, AS_IT_IS, errors='surrogateescape')}"
    login = ""
    if parts.username or parts.password:
        pair = f"{unquote(parts.username or '')}:{unquote(parts.password or '')}"
        login = f"Basic {base64.b64encode(pair.encode()).decode()}"
    url = httpcore2.URL(scheme=parts.scheme, host=host, port=parts.port, target=target)
    return url, login


def keeps_login(start: httpcore2.URL, end: httpcore2.URL) -> bool:
    """Tell whether a redirect stays on a host, or only adds TLS to it."""
    return end.origin == start.origin or (
        start.origin == httpcore2.Origin(b"http", end.host, 80)
        and end.origin == httpcore2.Origin(b"https", start.host, 443)
    )


def proxy_for(url: httpcore2.URL, context: ssl.SSLContext) -> httpcore2.Proxy | None:
    """Read which proxy the environment has for a host, or else the operating system."""
    host = url.host.decode()
    proxies = getproxies()
    proxy = proxies.get(url.scheme.decode()) or proxies.get("all")
    if (
        not proxy
        or "*" in [name.strip() for name in proxies.get("no", "").split(",")]
        # Linux has exceptions for a port, and macOS compares `*.local` with the whole text
        or proxy_bypass(f"{host}:{url.origin.port}")
        or proxy_bypass(host)
    ):
        return None
    try:
        place, login = read_address(proxy if "://" in proxy else f"http://{proxy}")
    except ValueError:
        raise NoFileError(
            "the proxy settings of this computer name no valid http or https address"
        ) from None
    headers = [("Proxy-Authorization", login)] if login else []
    return httpcore2.Proxy(place, headers=headers, ssl_context=context)


def unpack(body: bytes, encodings: bytes) -> bytes:
    """Undo each compression, the last one first. Any other encoding changes nothing."""
    for encoding in reversed(encodings.lower().split(b",")):
        for way in UNPACK.get(encoding.strip(), [bytes]):
            with contextlib.suppress(OSError, EOFError, zlib.error):
                body = way(body)
                break
        else:
            raise NoFileError("the server sent a compressed file that cannot be read")
    return body


def seconds_until(end: float | None) -> float:
    """Tell how long a wait can take.

    Raises:
        httpcore2.TimeoutException: If the time is up.
    """
    seconds = (end or 0.0) - time.monotonic()
    if seconds <= 0:
        raise httpcore2.TimeoutException
    return seconds


class Connection(httpcore2.NetworkStream):
    """A connection that takes each limit as the moment when the download has to end.

    httpcore2 passes on the limit of a request as it is, for each wait anew. A host that
    sends a little at a time would never reach one in seconds.
    """

    def __init__(self, stream: httpcore2.NetworkStream) -> None:
        """Take over an open connection."""
        self.stream = stream
        self.has_ended = False

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        """Wait for bytes. None are the end of the connection."""
        data = self.stream.read(max_bytes, seconds_until(timeout))
        self.has_ended = not data
        return data

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        """Send bytes."""
        self.stream.write(buffer, seconds_until(timeout))

    def close(self) -> None:
        """Hang up."""
        self.stream.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> Connection:
        """Put TLS over this connection."""
        seconds = seconds_until(timeout)
        return Connection(self.stream.start_tls(ssl_context, server_hostname, seconds))

    def get_extra_info(self, info: str) -> Any:
        """Tell httpcore2 about the connection below."""
        return self.stream.get_extra_info(info)


class Network(httpcore2.SyncBackend):
    """Opens each connection that httpcore2 asks for."""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> Connection:
        """Connect to a host or a proxy."""
        seconds = seconds_until(timeout)
        return Connection(
            super().connect_tcp(host, port, seconds, local_address, socket_options)
        )


class Downloads:
    """All downloads, and what they share."""

    def __init__(self) -> None:
        """Start without a connection."""
        self.lock = threading.Lock()
        self.contexts: dict[type[ssl.SSLContext], ssl.SSLContext] = {}
        # Each pool has one connection, because threads that share a pool are slow
        self.idle: list[tuple[httpcore2.Origin, httpcore2.ConnectionPool]] = []

    def fetch(self, address: str, end: float) -> tuple[int, bytes]:
        """Download a file until its time is up, or say why there is none."""
        try:
            return self.follow(address, end)
        except (NoFileError, UntrustedError, httpcore2.NetworkError) as error:
            problem = str(error)
        except httpcore2.TimeoutException:
            problem = TOO_LONG
        except httpcore2.ProxyError as error:
            problem = f"the proxy answered HTTP {str(error)[:3]}"
        except httpcore2.RemoteProtocolError as error:
            # An error of h11 can quote the server, and the server can quote the address
            problem = (
                "Remote end closed connection without response"
                if isinstance(error.args[0], str)
                else NOT_HTTP
            )
        except Exception:
            logging.getLogger(__name__).exception("A fault in fetch.py")
            problem = "the download failed for a reason that is not known"
        return 0, problem.encode()

    def follow(self, text: str, end: float) -> tuple[int, bytes]:
        """Ask for an address, and for those that the servers redirect to."""
        try:
            url, login = read_address(text)
        except ValueError:
            raise NoFileError("the web address is not valid") from None
        for _ in range(MOST_REDIRECTS + 1):
            answer = self.get(url, login, end)
            fields = {name.lower(): value for name, value in answer.headers}
            if HTTPStatus.OK <= answer.status < HTTPStatus.MULTIPLE_CHOICES:
                encodings = b",".join(
                    value
                    for name, value in answer.headers
                    if name.lower() == b"content-encoding"
                )
                return answer.status, unpack(answer.content, encodings)
            moved_to = fields.get(b"location")
            if answer.status not in REDIRECTS or not moved_to:
                return answer.status, b"the server answered HTTP %d" % answer.status
            try:
                text = urljoin(text, moved_to.decode(errors="surrogateescape"))
                target, own_login = read_address(text)
            except ValueError:
                raise NoFileError(
                    "the server redirects to an address that is not valid"
                ) from None
            login = own_login or (login if keeps_login(url, target) else "")
            url = target
        raise NoFileError(f"the servers redirect more than {MOST_REDIRECTS} times")

    def get(self, url: httpcore2.URL, login: str, end: float) -> httpcore2.Response:
        """Ask for one address, on a connection that waits for it if there is one."""
        with self.lock:
            fitting = [pair for pair in self.idle if pair[0] == url.origin]
            if fitting:
                self.idle.remove(fitting[-1])
            elif len(self.idle) >= MOST_CONNECTIONS:
                self.idle.pop(0)[1].close()
        if fitting:
            # The host can have closed it in the meantime
            with contextlib.suppress(
                httpcore2.NetworkError, httpcore2.RemoteProtocolError
            ):
                return self.ask(fitting[-1][1], url, login, end)

        def open_with(context: ssl.SSLContext) -> httpcore2.Response:
            pool = httpcore2.ConnectionPool(
                context, proxy_for(url, context), network_backend=Network()
            )
            try:
                return self.ask(pool, url, login, end)
            except httpcore2.ConnectError as error:
                if isinstance(error.args[0], ssl.SSLCertVerificationError):
                    raise RefusedError(url.host.decode(), error.args[0]) from error
                raise

        return open_with_trust(open_with, self.context)

    def ask(
        self, pool: httpcore2.ConnectionPool, url: httpcore2.URL, login: str, end: float
    ) -> httpcore2.Response:
        """Send a request, read the whole answer, and keep the connection."""
        headers = [
            ("User-Agent", "mcp-json-yaml-toml"),
            ("Accept", "*/*"),
            ("Accept-Encoding", "gzip"),
        ]
        if login:
            headers.append(("Authorization", login))
        limits = dict.fromkeys(("connect", "read", "write"), end)
        with pool.stream(
            "GET", url, headers=headers, extensions={"timeout": limits}
        ) as answer:
            try:
                answer.read()
            except httpcore2.RemoteProtocolError:
                raise NoFileError(
                    "the connection ended before the whole file had arrived"
                    if answer.extensions["network_stream"].has_ended
                    else NOT_HTTP
                ) from None
        with self.lock:
            self.idle.append((url.origin, pool))
        return answer

    def context(self, way: type[ssl.SSLContext]) -> ssl.SSLContext:
        """Give a way to check certificates, which is made once, when a download needs it."""
        with self.lock:
            if way not in self.contexts:
                self.contexts[way] = trusting_context(way)
            return self.contexts[way]


class Job:
    """An address that a worker took on, and that gets one answer."""

    def __init__(self, address: str) -> None:
        """Start its time."""
        self.address = address
        self.end = time.monotonic() + SECONDS
        # Whoever gets it gives the answer
        self.right_to_answer = threading.Lock()


def main() -> None:
    """Answer until the input ends."""
    downloads = Downloads()
    waiting: queue.SimpleQueue[str] = queue.SimpleQueue()
    running: queue.SimpleQueue[Job] = queue.SimpleQueue()
    lock = threading.Lock()
    output = sys.stdout.buffer

    def start(target: Callable[[], None]) -> None:
        threading.Thread(target=target, daemon=True).start()

    def answer(job: Job, status: int, body: bytes) -> bool:
        is_first = job.right_to_answer.acquire(blocking=False)
        if is_first:
            with lock:
                output.write(f"{len(body)} {status} {job.address}\n".encode() + body)
                output.flush()
        return is_first

    def work() -> None:
        in_time = True
        while in_time:
            job = Job(waiting.get())
            running.put(job)
            in_time = answer(job, *downloads.fetch(job.address, job.end))

    def watch() -> None:
        # A download can miss its end while it looks up the name of a host, tries each of its
        # many addresses, or puts TLS over the TLS of a proxy. Nothing can end its thread
        # then, so another one goes on
        while True:
            job = running.get()
            time.sleep(max(0.0, job.end - time.monotonic()))
            if answer(job, 0, TOO_LONG.encode()):
                start(work)

    start(watch)
    for number, line in enumerate(sys.stdin.buffer):
        if number < MOST_CONNECTIONS:
            start(work)
        waiting.put(line.removesuffix(b"\n").decode())
    # Nobody waits for the answers that are still open
    os._exit(0)


if __name__ == "__main__":
    main()
