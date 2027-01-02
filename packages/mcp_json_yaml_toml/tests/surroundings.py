"""What a test puts around the program: a web, and a computer on which nothing is yet.

Both reach the program through its environment alone, so they also work for one that runs
as a process of its own.
"""

from __future__ import annotations

import contextlib
import socket
import ssl
import threading
from base64 import b64decode
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from typing import TYPE_CHECKING

import pytest
import trustme

from mcp_json_yaml_toml import runtime
from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.server import data_schema

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

# A catalog of SchemaStore.org, which the program reads for files that nothing else names
PUBLIC_LIST = "https://www.schemastore.org/api/json/catalog.json"


@dataclass(frozen=True)
class Refusal:
    """An answer without a schema.

    Attributes:
        status: The number that HTTP has for the reason.
        to: Where a redirect leads.
    """

    status: int
    to: str = ""


@dataclass
class Web:
    """What each address of the web answers.

    Attributes:
        texts: The answer of each address. Any other answers 404, and the public list is
            empty if it is not here.
        first: What happens before an address answers, such as a wait. It does not change
            the answer that is under way.
        is_down: Whether every connection ends without an answer.
        asked: Each address that was asked for, in this order, without the public list
            that no test gave.
    """

    texts: dict[str, str | bytes | Refusal] = field(default_factory=dict)
    first: dict[str, Callable[[], object]] = field(default_factory=dict)
    is_down: bool = False
    asked: list[str] = field(default_factory=list)

    def answer(self, address: str) -> str | bytes | Refusal | None:
        """Answer as the host of an address. None ends the connection."""
        if address == PUBLIC_LIST and address not in self.texts:
            return None if self.is_down else '{"schemas": []}'
        self.asked.append(address)
        if self.is_down:
            return None
        text = self.texts.get(address, Refusal(404))
        self.first.get(address, lambda: None)()
        return text

    def saved_copy(self, address: str) -> Path:
        """Find out where the program saved an address, from what it says without a web.

        Args:
            address: As a reply shows it, without what can be a secret.
        """
        asked, self.asked = self.asked, []
        was_down, self.is_down = self.is_down, True
        try:
            stays: str = data_schema("refresh")["not_fetched"][address]
        finally:
            self.asked, self.is_down = asked, was_down
        return Path(stays.rpartition("This one stays: ")[2])


class WebServer(ThreadingTCPServer):
    """A proxy that answers in place of every host, with certificates of its own CA.

    Not an HTTPServer, which asks for the name of 127.0.0.1. On macOS in GitHub Actions the
    answer takes 35 seconds.
    """

    daemon_threads = True
    block_on_close = False  # A test can let an address answer never
    request_queue_size = 128

    def __init__(self, ca_file: Path) -> None:
        super().__init__(("127.0.0.1", 0), Connection)
        self.ca = trustme.CA()
        self.ca_file = ca_file
        self.ca.cert_pem.write_to_path(ca_file)
        self.contexts: dict[str, ssl.SSLContext] = {}
        self.lock = threading.Lock()
        self.web = Web()
        self.address = f"http://127.0.0.1:{self.server_address[1]}"

    def context_for(self, host: str) -> ssl.SSLContext:
        """Make the certificate of a host once."""
        with self.lock:
            if host not in self.contexts:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                self.ca.issue_cert(host).configure_cert(context)
                self.contexts[host] = context
            return self.contexts[host]


class Connection(BaseHTTPRequestHandler):
    """One connection to the proxy."""

    host = ""

    def do_CONNECT(self) -> None:
        """Be the host that the client wants to reach through TLS."""
        assert isinstance(self.server, WebServer)
        host, _, port = self.path.rpartition(":")
        self.host = f"https://{host}{'' if port == '443' else f':{port}'}"
        self.send_response(200)
        self.end_headers()
        context = self.server.context_for(host.strip("[]"))
        # A client that refuses the certificate, or that waited long enough, hangs up
        with (
            contextlib.suppress(OSError),
            context.wrap_socket(self.connection, server_side=True) as inside,
        ):
            self.rfile = inside.makefile("rb")
            self.wfile = inside.makefile("wb")
            self.handle_one_request()

    def do_GET(self) -> None:
        """Send what the test has for the address."""
        assert isinstance(self.server, WebServer)
        address = f"{self.host}{self.path}"
        _, _, login = self.headers.get("Authorization", "").partition(" ")
        if login:
            host = f"://{b64decode(login).decode()}@"
            address = address.replace("://", host, 1)
        answer = self.server.web.answer(address)
        if answer is None:
            return
        body = b""
        if isinstance(answer, Refusal):
            self.send_response(answer.status)
            if answer.to:
                self.send_header("Location", answer.to)
        else:
            self.send_response(200)
            body = answer if isinstance(answer, bytes) else answer.encode()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with contextlib.suppress(OSError):
            self.wfile.write(body)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Leave the output of the test alone."""


@contextlib.contextmanager
def serve_web(folder: Path) -> Generator[WebServer]:
    """Run the proxy, and save the certificate of its CA in a folder."""
    with WebServer(folder / "ca.pem") as server:
        threading.Thread(target=server.serve_forever, args=[0.01], daemon=True).start()
        try:
            yield server
        finally:
            server.shutdown()


def send_to(address: str, patch: pytest.MonkeyPatch) -> None:
    """Let the program look for the whole web at the address of a proxy."""
    for scheme in ("http", "https"):
        patch.setenv(f"{scheme}_proxy", address)
        patch.setenv(f"{scheme}_proxy".upper(), address)


@contextlib.contextmanager
def no_web() -> Generator[None]:
    """Let every connection to the web be refused, because nothing listens there."""
    with socket.socket() as taken, pytest.MonkeyPatch.context() as patch:
        # It never listens, and no other program can get its port
        taken.bind(("127.0.0.1", 0))
        send_to(f"http://127.0.0.1:{taken.getsockname()[1]}", patch)
        yield


def cache() -> Path:
    """Get the folder with everything that the program saves on this computer."""
    return Path.home() / ".cache/mcp-json-yaml-toml/schemas"


def start_again() -> None:
    """Forget what the program keeps in memory, as the end of its process does."""
    vars(runtime.schema_manager).update(vars(SchemaManager()))
