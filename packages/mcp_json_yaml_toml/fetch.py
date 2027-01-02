"""Downloads for the program in Blood, which starts this with ``python -I -m``.

It gets an address on each line, and answers in any order with a line
``LENGTH STATUS ADDRESS`` and that many bytes. With a status from 200 to 299 they are the
file. With any other they say in words why there is none, and the status is 0 if no server
gave one. The program ends when its input does.

To import httpx takes longer than most downloads, so this uses http.client.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import http.client
import io
import itertools
import os
import queue
import socket
import ssl
import sys
import threading
import time
import zlib
from http import HTTPStatus
from typing import TYPE_CHECKING, NamedTuple, Protocol, cast
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass

from mcp_json_yaml_toml.certificates import (
    RefusedError,
    UntrustedError,
    open_with_trust,
    trusting_contexts,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from _typeshed import WriteableBuffer

SECONDS = 10.0
MOST_CONNECTIONS = 64
MOST_REDIRECTS = 20
PIECE = 65_536

PORTS = {"http": 80, "https": 443}
REDIRECTS = {
    HTTPStatus.MOVED_PERMANENTLY,
    HTTPStatus.FOUND,
    HTTPStatus.SEE_OTHER,
    HTTPStatus.TEMPORARY_REDIRECT,
    HTTPStatus.PERMANENT_REDIRECT,
}
# What can stand in a path or a query as it is, with the sign that starts an escape
AS_IT_IS = "!#$%&'()*+,/:;=?@[]~"


class NoFileError(Exception):
    """Raised when an address gives no file. Its text never quotes the address."""


class Origin(NamedTuple):
    """What two addresses need to have in common to share a connection and a login."""

    scheme: str
    host: str
    port: int

    @property
    def place(self) -> str:
        """The host and the port, as a request names them."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def authority(self) -> str:
        """The same, without a port that the scheme implies."""
        return self.place.removesuffix(f":{PORTS[self.scheme]}")


class Address(NamedTuple):
    """An http or https address, in the parts that a request needs."""

    origin: Origin
    path: str
    login: str

    @property
    def url(self) -> str:
        """The address without its login."""
        return f"{self.origin.scheme}://{self.origin.authority}{self.path}"


class Way(NamedTuple):
    """What a connection goes through, and to whom."""

    proxy: Address | None
    end: Origin | None  # None if the proxy itself asks the host


class Reply(NamedTuple):
    """What a server answered."""

    status: int
    moved_to: str | None
    body: bytes


def read_address(text: str) -> Address:
    """Take an address apart.

    Raises:
        ValueError: If it is not a valid http or https address.
    """
    if any(character.isascii() and not character.isprintable() for character in text):
        raise ValueError
    parts = urlsplit(text)
    if parts.scheme not in PORTS or not parts.hostname:
        raise ValueError
    host = parts.hostname.encode("idna").decode()
    if " " in host:
        raise ValueError
    path = quote(parts.path or "/", safe=AS_IT_IS)
    if parts.query:
        path += f"?{quote(parts.query, safe=AS_IT_IS)}"
    login = ""
    if parts.username or parts.password:
        pair = f"{unquote(parts.username or '')}:{unquote(parts.password or '')}"
        login = base64.b64encode(pair.encode()).decode()
    port = parts.port or PORTS[parts.scheme]
    return Address(Origin(parts.scheme, host, port), path, login)


def redirected(address: Address, moved_to: str) -> Address:
    """Find out where an answer redirects to."""
    # http.client reads the bytes of a header as Latin-1
    with contextlib.suppress(UnicodeDecodeError):
        moved_to = moved_to.encode("iso-8859-1").decode()
    try:
        target = read_address(urljoin(address.url, moved_to))
    except ValueError:
        raise NoFileError(
            "the server redirects to an address that is not valid"
        ) from None
    _, host, _ = address.origin
    with_tls = Origin("https", host, PORTS["https"])
    is_upgrade = address.origin == Origin("http", host, PORTS["http"])
    if target.origin == address.origin or (is_upgrade and target.origin == with_tls):
        return target._replace(login=target.login or address.login)
    return target


def time_left(deadline: float) -> float:
    """Return the seconds until a download has to end.

    Raises:
        TimeoutError: If there are none.
    """
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


class Stream(Protocol):
    """A connection, whatever it goes through."""

    def receive(self) -> bytes:
        """Wait for bytes. None mean that the other side has hung up."""

    def sendall(self, data: bytes) -> None:
        """Send all bytes."""


class Line:
    """A connection to a host. No wait on it goes beyond the end of the download."""

    def __init__(self, host: str, port: int, deadline: float) -> None:
        """Connect to the first number of the host that answers."""
        self.deadline = deadline
        problem: OSError = TimeoutError()
        for family, kind, protocol, _, number in numbers_of(host, port, deadline):
            self.socket = socket.socket(family, kind, protocol)
            try:
                self.socket.settimeout(time_left(deadline))
                self.socket.connect(number)
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as error:
                self.socket.close()
                problem = error
            else:
                return
        raise problem

    def receive(self) -> bytes:
        """Wait for bytes. None mean that the other side has hung up."""
        self.socket.settimeout(time_left(self.deadline))
        return self.socket.recv(PIECE)

    def sendall(self, data: bytes) -> None:
        """Send all bytes."""
        self.socket.settimeout(time_left(self.deadline))
        self.socket.sendall(data)


def numbers_of(host: str, port: int, deadline: float) -> list[tuple]:
    """Ask the system for the numbers of a host."""
    answer: queue.SimpleQueue[list[tuple] | OSError] = queue.SimpleQueue()

    def ask() -> None:
        try:
            answer.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError as error:
            answer.put(error)

    # The system can take longer than the download has, and nothing can interrupt it
    threading.Thread(target=ask, daemon=True).start()
    try:
        numbers = answer.get(timeout=time_left(deadline))
    except queue.Empty:
        raise TimeoutError from None
    if isinstance(numbers, OSError):
        raise numbers
    return numbers


class Tls:
    """TLS through any stream. wrap_socket cannot go through the TLS of a proxy."""

    def __init__(self, context: ssl.SSLContext, below: Stream, host: str) -> None:
        """Greet the host, and check its certificate."""
        self.below = below
        self.arrived = ssl.MemoryBIO()
        self.leaving = ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.arrived, self.leaving, server_hostname=host)
        self.run(self.tls.do_handshake)

    def run(self, step: Callable[[], object]) -> None:
        """Repeat a step until it needs no more bytes from the other side."""
        waits = True
        while waits:
            try:
                step()
                waits = False
            except ssl.SSLWantReadError:
                pass
            if leaving := self.leaving.read():
                self.below.sendall(leaving)
            if waits:
                if arrived := self.below.receive():
                    self.arrived.write(arrived)
                else:
                    self.arrived.write_eof()

    def receive(self) -> bytes:
        """Wait for bytes. None mean that the other side has hung up."""
        received: list[bytes] = []
        # Many servers hang up without the farewell of TLS
        with contextlib.suppress(ssl.SSLEOFError, ssl.SSLZeroReturnError):
            self.run(lambda: received.append(self.tls.read(PIECE)))
        return b"".join(received)

    def sendall(self, data: bytes) -> None:
        """Send all bytes."""
        self.run(lambda: self.tls.write(data))


class Reader(io.RawIOBase):
    """Lets http.client read a stream as a file, which it closes after each answer."""

    def __init__(self, stream: Stream) -> None:
        """Read from a stream."""
        self.stream = stream
        self.rest = memoryview(b"")

    def readable(self) -> bool:
        """Tell io that it can read."""
        return True

    def readinto(self, into: WriteableBuffer, /) -> int:
        """Fill a buffer as far as the next bytes go."""
        self.rest = self.rest or memoryview(self.stream.receive())
        room = memoryview(into)
        count = min(len(room), len(self.rest))
        room[:count] = self.rest[:count]
        self.rest = self.rest[count:]
        return count


class Connection:
    """A connection that can ask for one address after another."""

    def __init__(self, first: Origin, deadline: float) -> None:
        """Connect to a host, or to a proxy."""
        self.line = Line(first.host, first.port, deadline)
        self.stream: Stream = self.line

    def secure(self, context: ssl.SSLContext, host: str) -> None:
        """Go on with TLS."""
        self.stream = Tls(context, self.stream, host)

    def pass_proxy(self, proxy: Address, end: Origin) -> None:
        """Let the proxy connect to a host."""
        lines = [f"CONNECT {end.place} HTTP/1.1", f"Host: {end.place}"]
        if proxy.login:
            lines.append(f"Proxy-Authorization: Basic {proxy.login}")
        status = self.ask("CONNECT", lines).status
        if status != HTTPStatus.OK:
            raise NoFileError(f"the proxy answered HTTP {status}")

    def ask(self, method: str, lines: list[str]) -> http.client.HTTPResponse:
        """Send the head of a request, and wait for that of the answer."""
        self.stream.sendall("\r\n".join([*lines, "", ""]).encode())
        # It wants a socket, and only calls its makefile
        answer = http.client.HTTPResponse(cast("socket.socket", self), method=method)
        answer.begin()
        return answer

    def makefile(self, _: str) -> io.BufferedReader:
        """Give http.client a file to read."""
        return io.BufferedReader(Reader(self.stream), PIECE)

    def close(self) -> None:
        """Hang up."""
        self.line.socket.close()


class Contexts:
    """The ways to check a certificate, each made once, when the first download needs it."""

    def __init__(self) -> None:
        """Make none yet."""
        self.lock = threading.Lock()
        self.rest = trusting_contexts()
        self.made: list[ssl.SSLContext] = []

    def __iter__(self) -> Iterator[ssl.SSLContext]:
        """Go through the ways in the order of trusting_contexts.

        Yields:
            Each way to check a certificate.
        """
        for number in itertools.count():
            with self.lock:
                if number == len(self.made):
                    self.made += itertools.islice(self.rest, 1)
            if number == len(self.made):
                return
            yield self.made[number]


class Downloads:
    """All downloads, and the connections that they share."""

    def __init__(self) -> None:
        """Read the proxies of the environment, or else of the operating system."""
        self.proxies = getproxies()
        self.ways: dict[Origin, Way] = {}
        self.contexts = Contexts()
        self.lock = threading.Lock()
        self.running = 0
        self.idle: list[tuple[Way, Connection]] = []

    def fetch(self, address: str) -> tuple[int, bytes]:
        """Download a file, or say why there is none."""
        with self.lock:
            self.running += 1
        try:
            return self.follow(address, time.monotonic() + SECONDS)
        except (NoFileError, UntrustedError) as error:
            problem = str(error)
        except TimeoutError:
            problem = "the server took too long"
        except http.client.IncompleteRead:
            problem = "the connection ended before the whole file had arrived"
        except OSError as error:
            problem = str(error)
        except http.client.HTTPException:
            # Its text can quote the server, and the server can quote the address
            problem = "the server sent an answer that is not valid HTTP"
        finally:
            with self.lock:
                self.running -= 1
        return 0, problem.encode()

    def follow(self, text: str, deadline: float) -> tuple[int, bytes]:
        """Ask for an address, and for those that the servers redirect to."""
        try:
            address = read_address(text)
        except ValueError:
            raise NoFileError("the web address is not valid") from None
        for _ in range(MOST_REDIRECTS + 1):
            status, moved_to, body = self.get(address, deadline)
            if HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES:
                return status, body
            if status not in REDIRECTS or not moved_to:
                return status, f"the server answered HTTP {status}".encode()
            address = redirected(address, moved_to)
        raise NoFileError(f"the servers redirect more than {MOST_REDIRECTS} times")

    def get(self, address: Address, deadline: float) -> Reply:
        """Ask for one address, on a connection that waits for it if there is one."""
        way = self.way_to(address.origin)
        lines = head_of_request(address, way)
        while connection := self.take_idle(way):
            # The host can have closed it in the meantime
            with contextlib.suppress(OSError):
                return self.ask(way, connection, lines, deadline)
            time_left(deadline)
        connection = self.connect(way, address.origin.host, deadline)
        return self.ask(way, connection, lines, deadline)

    def ask(
        self, way: Way, connection: Connection, lines: list[str], deadline: float
    ) -> Reply:
        """Send a request, read the whole answer, and keep the connection if possible."""
        connection.line.deadline = deadline
        try:
            answer = connection.ask("GET", lines)
            body = answer.read()
        except BaseException:
            connection.close()
            raise
        if answer.will_close:
            connection.close()
        else:
            with self.lock:
                self.idle.append((way, connection))
        packed = answer.getheader("Content-Encoding", "identity").lower()
        if packed != "identity":
            body = unpack(body, packed)
        return Reply(answer.status, answer.getheader("Location"), body)

    def take_idle(self, way: Way) -> Connection | None:
        """Take a connection that can be used at once. Without one, make room for it."""
        with self.lock:
            for number, (its_way, connection) in enumerate(self.idle):
                if its_way == way:
                    del self.idle[number]
                    return connection
            while self.idle and self.running + len(self.idle) > MOST_CONNECTIONS:
                self.idle.pop(0)[1].close()
        return None

    def way_to(self, origin: Origin) -> Way:
        """Find out which proxy to ask, if any."""
        if origin not in self.ways:
            self.ways[origin] = self.find_way(origin)
        return self.ways[origin]

    def find_way(self, origin: Origin) -> Way:
        """Read what the settings say about a host."""
        proxy = self.proxies.get(origin.scheme) or self.proxies.get("all")
        without = [host.strip() for host in self.proxies.get("no", "").split(",")]
        if (
            not proxy
            or "*" in without
            # Linux has exceptions for a port, and macOS compares `*.local` with the whole text
            or proxy_bypass(f"{origin.host}:{origin.port}")
            or proxy_bypass(origin.host)
        ):
            return Way(None, origin)
        try:
            address = read_address(proxy if "://" in proxy else f"http://{proxy}")
        except ValueError:
            raise NoFileError(
                "the proxy settings of this computer name no valid http or https address"
            ) from None
        return Way(address, origin if origin.scheme == "https" else None)

    def connect(self, way: Way, host: str, deadline: float) -> Connection:
        """Connect to a host, through its proxy if it has one."""

        def open_with(context: ssl.SSLContext) -> Connection:
            connection = Connection(first, deadline)
            try:
                if first.scheme == "https":
                    connection.secure(context, first.host)
                if way.proxy and way.end:
                    connection.pass_proxy(way.proxy, way.end)
                    connection.secure(context, way.end.host)
            except ssl.SSLCertVerificationError as refusal:
                connection.close()
                raise RefusedError(host, refusal) from refusal
            except BaseException:
                connection.close()
                raise
            return connection

        first = way.proxy.origin if way.proxy else cast("Origin", way.end)
        if first.scheme == "http" and not (way.proxy and way.end):
            return Connection(first, deadline)
        return open_with_trust(open_with, self.contexts)


def head_of_request(address: Address, way: Way) -> list[str]:
    """Write the request for an address."""
    target = address.path if way.end else address.url
    lines = [
        f"GET {target} HTTP/1.1",
        f"Host: {address.origin.authority}",
        "User-Agent: mcp-json-yaml-toml",
        "Accept: */*",
        "Accept-Encoding: gzip",
    ]
    if address.login:
        lines.append(f"Authorization: Basic {address.login}")
    if way.proxy and way.proxy.login and not way.end:
        lines.append(f"Proxy-Authorization: Basic {way.proxy.login}")
    return lines


def unpack(body: bytes, packed: str) -> bytes:
    """Undo the compression that the request allows."""
    if packed == "gzip":
        with contextlib.suppress(OSError, EOFError, zlib.error):
            return gzip.decompress(body)
    raise NoFileError("the server sent a compressed file that cannot be read")


def main() -> None:
    """Answer until the input ends."""
    downloads = Downloads()
    waiting: queue.SimpleQueue[str] = queue.SimpleQueue()
    output = sys.stdout.buffer
    lock = threading.Lock()

    def answer(address: str) -> None:
        # What it says if a fault in this program ends the thread
        status, body = 0, b"the download failed for a reason that is not known"
        try:
            status, body = downloads.fetch(address)
        finally:
            with lock:
                output.write(f"{len(body)} {status} {address}\n".encode() + body)
                output.flush()

    def work() -> None:
        try:
            while True:
                answer(waiting.get())
        finally:
            # A fault ended it. Another one goes on, so that each address still gets an answer
            start()

    def start() -> None:
        threading.Thread(target=work, daemon=True).start()

    for number, line in enumerate(sys.stdin.buffer):
        if number < MOST_CONNECTIONS:
            start()
        waiting.put(line.removesuffix(b"\n").decode())
    # Nobody waits for the answers that are still open
    os._exit(0)


if __name__ == "__main__":
    main()
