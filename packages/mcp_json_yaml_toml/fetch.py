"""Downloads for ``Web.Helper`` in ``blood/web_helper.blood``, started with ``python -I -m``.

It gets an address on each line, and answers in any order with a line
``LENGTH STATUS ADDRESS`` and that many bytes. With a status from 200 to 299 they are the
file. With any other they say in words why there is none, and the status is 0 if no server
gave one. The program ends when its input does.

To import httpx takes longer than httpx2, and a caller waits for that.
"""

from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
from http.cookiejar import CookieJar
from typing import TYPE_CHECKING, NamedTuple

import httpx2

from mcp_json_yaml_toml.certificates import (
    RefusedError,
    Trust,
    UntrustedError,
    find_refusal,
    proxies_with_tls,
)

if TYPE_CHECKING:
    import ssl
    from collections.abc import Callable

SECONDS = 10.0
# In use at once. As many can wait for another file
MOST_CONNECTIONS = 64
TOO_LONG = f"no whole answer came within {SECONDS:.0f} seconds"
# What httpx2 says of a broken answer without quoting it
QUOTES_NOTHING = ("peer closed connection", "Server disconnected")


class ProxySettingsError(Exception):
    """Raised when this computer names a proxy that httpx2 cannot use."""


class CookiesOfThread(threading.local, CookieJar):
    """The cookies of the download that a thread makes, which no other download sends."""


class Downloads:
    """All downloads, and the clients that they share."""

    def __init__(self) -> None:
        """Start without a client."""
        self.trust = Trust()
        self.lock = threading.Lock()
        self.clients: dict[ssl.SSLContext, httpx2.Client] = {}

    def fetch(self, address: str, end: float) -> tuple[int, bytes]:
        """Download a file until its time is up, or say why there is none.

        The reason never quotes the address, which can hold a login.
        """

        def fetch_with(context: ssl.SSLContext) -> tuple[int, bytes]:
            client = self.client(context)
            try:
                return fetch_once(client, address, end)
            except (httpx2.ReadError, httpx2.RemoteProtocolError):
                # A host can close a connection that waits, just when it is used again
                return fetch_once(client, address, end)

        try:
            return self.trust.open(fetch_with)
        except (httpx2.InvalidURL, httpx2.UnsupportedProtocol, UnicodeError):
            problem = "the web address, or one that it redirects to, is not valid"
        except ProxySettingsError:
            problem = "a proxy in the settings of this computer has no valid http or https address"
        except httpx2.TimeoutException:
            problem = TOO_LONG
        except httpx2.ProxyError as error:
            problem = f"the proxy answered HTTP {str(error)[:3]}"
        except httpx2.DecodingError:
            problem = "the server sent a compressed file that cannot be read"
        except httpx2.ProtocolError as error:
            problem = reason_without_quotes(error)
        except (httpx2.NetworkError, httpx2.TooManyRedirects, UntrustedError) as error:
            # Words of the system or of certificates.py, which name no more than a host
            problem = str(error)
        except Exception:
            logging.getLogger(__name__).exception("A fault in fetch.py")
            problem = "the download failed for a reason that is not known"
        return 0, problem.encode()

    def client(self, context: ssl.SSLContext) -> httpx2.Client:
        """Give the client that checks certificates with this context."""
        with self.lock:
            if context not in self.clients:
                self.clients[context] = make_client(context)
            return self.clients[context]


def reason_without_quotes(error: httpx2.ProtocolError) -> str:
    """Say what was wrong with a request or an answer, without a part of either."""
    if isinstance(error, httpx2.LocalProtocolError):
        return "the program that downloads made a request that cannot be sent"
    reason = str(error)
    if reason.startswith(QUOTES_NOTHING):
        return reason
    return "the server sent an answer that cannot be used"


def make_client(context: ssl.SSLContext) -> httpx2.Client:
    """Make a client that connects to hosts and proxies with this context.

    Raises:
        ProxySettingsError: If this computer names a proxy that httpx2 cannot use.
    """
    # Only the workers limit what is in use, because a download can outlast its worker
    limits = httpx2.Limits(
        max_connections=None, max_keepalive_connections=MOST_CONNECTIONS
    )
    try:
        return httpx2.Client(
            verify=context,
            timeout=SECONDS,
            limits=limits,
            cookies=CookiesOfThread(),
            follow_redirects=True,
            mounts={
                addresses: httpx2.HTTPTransport(
                    verify=context,
                    limits=limits,
                    proxy=httpx2.Proxy(proxy, ssl_context=context),
                )
                for addresses, proxy in proxies_with_tls().items()
            },
        )
    except (ImportError, ValueError, httpx2.InvalidURL) as error:
        raise ProxySettingsError from error


def fetch_once(client: httpx2.Client, address: str, end: float) -> tuple[int, bytes]:
    """Ask for an address, and for those that the servers redirect to.

    Raises:
        RefusedError: If a certificate on the way is refused.
        httpx2.RequestError: If there is no whole answer for another reason.
    """
    client.cookies.clear()
    try:
        with client.stream("GET", address) as answer:
            status = answer.status_code
            if answer.is_success:
                return status, read(answer, end)
            return status, b"the server answered HTTP %d" % status
    except httpx2.ConnectError as error:
        if refusal := find_refusal(error):
            raise RefusedError(error.request.url.host, refusal) from error
        raise


def read(answer: httpx2.Response, end: float) -> bytes:
    """Read a file until its time is up.

    Raises:
        httpx2.ReadTimeout: If that is before the end of the file.
    """
    pieces = []
    for piece in answer.iter_bytes():
        # The limit of httpx2 starts again with each piece
        if time.monotonic() > end:
            raise httpx2.ReadTimeout(TOO_LONG)
        pieces.append(piece)
    return b"".join(pieces)


class Job(NamedTuple):
    """An address that a worker took on, and that gets one answer."""

    address: str
    end: float
    # Whoever gets it gives the answer
    right_to_answer: threading.Lock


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
            address = waiting.get()
            job = Job(address, time.monotonic() + SECONDS, threading.Lock())
            running.put(job)
            in_time = answer(job, *downloads.fetch(job.address, job.end))

    def watch() -> None:
        # A download can miss its end while it looks up the name of a host, tries each of its
        # many addresses, waits for the next of its hosts, puts TLS over the TLS of a proxy,
        # or gets headers a byte at a time. Nothing ends its thread then, so another one goes on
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
