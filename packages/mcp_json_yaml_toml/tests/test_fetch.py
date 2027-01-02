from __future__ import annotations

import base64
import contextlib
import gzip
import os
import select
import socket
import ssl
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler
from socketserver import BaseRequestHandler, ThreadingTCPServer
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlsplit

import pytest
import trustme

from mcp_json_yaml_toml.fetch import DOWNLOADS_AT_ONCE, SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from email.message import Message
    from pathlib import Path

    Act = Callable[["Visit"], None]

PROGRAM = [sys.executable, "-I", "-m", "mcp_json_yaml_toml.fetch"]
PROGRAM_WITH_ONE_SECOND = [
    *PROGRAM[:2],
    "-c",
    "from mcp_json_yaml_toml import fetch; fetch.SECONDS = 1; fetch.main()",
]
PROGRAM_WITHOUT_MORE_THREADS = [
    *PROGRAM[:2],
    "-c",
    """
import threading
from mcp_json_yaml_toml import fetch
start = threading.Thread.start
def start_from_the_main_thread(thread):
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("can't start new thread")
    start(thread)
threading.Thread.start = start_from_the_main_thread
fetch.SECONDS = 1
fetch.main()
""",
]
# Each of these bytes means something to a system that reads or writes text
FILE = b'{"a": "\xc3\xa9"}\r\n\n\x1a\x00\xff'
SECONDS_FOR_A_TEST = 30


class Answer(NamedTuple):
    address: str
    status: int
    body: bytes


class Helper:
    def __init__(self, program: list[str] = PROGRAM, errors: int | None = None) -> None:
        self.program = subprocess.Popen(
            program, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors
        )
        assert self.program.stdin
        assert self.program.stdout
        self.input = self.program.stdin
        self.output = self.program.stdout
        self.limit = threading.Timer(SECONDS_FOR_A_TEST, self.program.kill)
        self.limit.start()

    def ask(self, *addresses: str) -> None:
        self.input.write("".join(f"{address}\n" for address in addresses).encode())
        self.input.flush()

    def next(self) -> Answer:
        length, status, address = self.output.readline().decode()[:-1].split(" ", 2)
        return Answer(address, int(status), self.output.read(int(length)))

    def get(self, *addresses: str) -> dict[str, Answer]:
        self.ask(*addresses)
        answers = [self.next() for _ in addresses]
        assert sorted(answer.address for answer in answers) == sorted(addresses)
        return {answer.address: answer for answer in answers}

    def end(self) -> None:
        self.limit.cancel()
        self.program.kill()
        self.input.close()
        self.output.close()
        self.program.wait()


@pytest.fixture
def no_proxies_or_certificates(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [*os.environ]:
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    # Without any, macOS and Windows would say which proxy they have
    monkeypatch.setenv("no_proxy", "nothing.example")
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def start_helper(no_proxies_or_certificates: None) -> Iterator[Callable[..., Helper]]:
    helpers: list[Helper] = []

    def start(program: list[str] = PROGRAM, errors: int | None = None) -> Helper:
        helpers.append(Helper(program, errors))
        return helpers[-1]

    yield start
    for helper in helpers:
        helper.end()


class Visit(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def site(self) -> Server:
        assert isinstance(self.server, Server)
        return self.server

    def handle(self) -> None:
        with self.site.changed:
            self.site.opened += 1
        with contextlib.suppress(OSError):
            super().handle()
        with self.site.changed:
            self.site.closed += 1
            self.site.changed.notify_all()

    def do_GET(self) -> None:
        self.site.requests.append((self.path, self.headers))
        self.site.acts.get(urlsplit(self.path).path, give())(self)

    def do_CONNECT(self) -> None:
        self.site.requests.append((self.path, self.headers))
        if self.site.behind is None:
            self.send_error(407)
            return
        self.send_response(200)
        self.end_headers()
        self.close_connection = True
        with socket.create_connection(("127.0.0.1", self.site.behind.port)) as host:
            other = {self.connection: host, host: self.connection}
            while True:
                near = self.connection
                has_more = isinstance(near, ssl.SSLSocket) and near.pending()
                for side in [near] if has_more else select.select([*other], [], [])[0]:
                    if not (data := side.recv(65536)):
                        return
                    other[side].sendall(data)


class Server(ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 2 * DOWNLOADS_AT_ONCE

    def __init__(
        self, certificate: trustme.LeafCert | None, handler: type[BaseRequestHandler]
    ) -> None:
        self.acts: dict[str, Act] = {}
        self.requests: list[tuple[str, Message]] = []
        self.behind: Server | None = None
        self.changed = threading.Condition()
        self.opened = self.closed = 0
        super().__init__(("127.0.0.1", 0), handler)
        self.scheme = "https" if certificate else "http"
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            certificate.configure_cert(context)
            self.socket = context.wrap_socket(self.socket, server_side=True)

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def place(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def url(self) -> str:
        return f"{self.scheme}://{self.place}"

    def paths(self) -> list[str]:
        return [path for path, _ in self.requests]


@pytest.fixture
def start_server() -> Iterator[Callable[..., Server]]:
    with contextlib.ExitStack() as stack:

        def start(
            certificate: trustme.LeafCert | None = None,
            handler: type[BaseRequestHandler] = Visit,
        ) -> Server:
            server = stack.enter_context(Server(certificate, handler))
            threading.Thread(target=server.serve_forever, args=[0.01]).start()
            stack.callback(server.shutdown)
            return server

        yield start


@pytest.fixture
def server(start_server: Callable[..., Server]) -> Server:
    return start_server()


@pytest.fixture
def company(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_proxies_or_certificates: None
) -> trustme.CA:
    ca = trustme.CA()
    ca.cert_pem.write_to_path(tmp_path / "ca.pem")
    # OpenSSL itself does not find a file with this name there
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    return ca


def give(body: bytes = FILE, status: int = 200, **headers: str) -> Act:
    def act(visit: Visit) -> None:
        visit.send_response(status)
        for name, value in {"Content_Length": str(len(body)), **headers}.items():
            visit.send_header(name.replace("_", "-"), value)
        visit.end_headers()
        visit.wfile.write(body)

    return act


def write_and_hang_up(data: bytes) -> Act:
    def act(visit: Visit) -> None:
        visit.close_connection = True
        visit.wfile.write(data)

    return act


def write_and_stay(data: bytes) -> Act:
    def act(visit: Visit) -> None:
        visit.wfile.write(data)
        visit.rfile.read(1)

    return act


def write_on(start: bytes, piece: bytes, pause: float) -> Act:
    def act(visit: Visit) -> None:
        visit.wfile.write(start)
        while True:
            time.sleep(pause)
            visit.wfile.write(piece)

    return act


def basic(login: str) -> str:
    return f"Basic {base64.b64encode(login.encode()).decode()}"


def test_start_then_imports_nothing_that_is_slow_to_import() -> None:
    timed = subprocess.run(
        [*PROGRAM[:1], "-X", "importtime", *PROGRAM[1:]],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    modules = {line.rpartition("|")[2].strip() for line in timed.stderr.splitlines()}

    assert "mcp_json_yaml_toml" in modules
    assert not modules & {
        "asyncio",
        "fastmcp",
        "httpx",
        "jsonschema",
        "loguru",
        "pydantic",
    }


@pytest.mark.e2e
def test_answer_then_has_each_byte_of_the_file(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    large = bytes(range(256)) * 10_000
    server.acts["/large"] = give(large)
    server.acts["/packed"] = give(gzip.compress(large), Content_Encoding="gzip")
    chunks = b"Transfer-Encoding: chunked\r\n\r\n4\r\n{\r\n}\r\n0\r\n\r\n"
    server.acts["/chunks"] = write_and_hang_up(b"HTTP/1.1 200 OK\r\n" + chunks)
    files = {"/small": FILE, "/large": large, "/packed": large, "/chunks": b"{\r\n}"}

    answers = start_helper().get(*[server.url + path for path in files])

    for path, body in files.items():
        assert answers[server.url + path] == (server.url + path, 200, body)


def test_answer_when_the_server_names_an_encoding_then_is_the_file(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    """Some servers name one that is no compression, or send deflate without its frame."""
    bare = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    bodies = [
        ("GZIP", gzip.compress(FILE)),
        ("deflate", zlib.compress(FILE)),
        ("deflate", bare.compress(FILE) + bare.flush()),
        ("deflate, aws-chunked, gzip", gzip.compress(zlib.compress(FILE))),
        ("identity", FILE),
        ("utf-8", FILE),
        ("none", FILE),
        ("", FILE),
    ]
    server.acts = {
        f"/{number}": give(body, Content_Encoding=encoding)
        for number, (encoding, body) in enumerate(bodies)
    }

    answers = start_helper().get(*[server.url + path for path in server.acts])

    for path in server.acts:
        assert answers[server.url + path] == (server.url + path, 200, FILE)


def test_answer_when_a_server_hangs_up_without_the_end_of_tls_then_is_the_file(
    company: trustme.CA,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
) -> None:
    """Many servers do so, and a file without a length ends only then."""
    server = start_server(company.issue_cert("127.0.0.1"))
    server.acts["/app.json"] = write_and_hang_up(b"HTTP/1.1 200 OK\r\n\r\n{}")
    address = f"{server.url}/app.json"

    assert start_helper().get(address)[address] == (address, 200, b"{}")


@pytest.mark.e2e
def test_answer_when_another_server_is_silent_then_does_not_wait_for_it(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    go_on = threading.Event()

    def wait(visit: Visit) -> None:
        go_on.wait(SECONDS_FOR_A_TEST)
        give()(visit)

    server.acts["/slow"] = wait
    helper = start_helper()

    helper.ask(f"{server.url}/slow", f"{server.url}/fast")

    assert helper.next().address == f"{server.url}/fast"
    go_on.set()
    assert helper.next().address == f"{server.url}/slow"


@pytest.mark.e2e
def test_end_of_input_when_a_download_is_open_then_ends(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    asked, go_on = threading.Event(), threading.Event()

    def wait(_: Visit) -> None:
        asked.set()
        go_on.wait(SECONDS_FOR_A_TEST)

    server.acts["/slow"] = wait
    helper = start_helper()
    helper.ask(f"{server.url}/slow")
    assert asked.wait(SECONDS_FOR_A_TEST)

    helper.input.close()

    try:
        assert helper.program.wait(SECONDS / 2) == 0
    finally:
        go_on.set()


def echo(visit: Visit) -> None:
    write_and_hang_up(f"{visit.requestline}\r\n{visit.headers}".encode())(visit)


NOT_WHOLE = b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{}"
NOT_FOUND = b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\n\r\n{}"
CHUNKED = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"


@pytest.mark.parametrize(
    ("act", "status", "reason"),
    [
        (give(status=404), 404, "the server answered HTTP 404"),
        (give(status=520), 520, "the server answered HTTP 520"),
        (write_and_stay(NOT_FOUND), 404, "the server answered HTTP 404"),
        (
            write_and_hang_up(NOT_WHOLE),
            0,
            (
                "peer closed connection without sending complete message body "
                "(received 2 bytes, expected 9)"
            ),
        ),
        (
            write_and_hang_up(CHUNKED + b"9\r\n{}"),
            0,
            (
                "peer closed connection without sending complete message body "
                "(incomplete chunked read)"
            ),
        ),
        (
            write_and_stay(CHUNKED + b"no number\r\n"),
            0,
            "the server sent an answer that cannot be used",
        ),
        (write_and_hang_up(b""), 0, "Server disconnected without sending a response."),
        (echo, 0, "the server sent an answer that cannot be used"),
        (
            give(Content_Encoding="gzip"),
            0,
            "the server sent a compressed file that cannot be read",
        ),
        (
            give(gzip.compress(FILE)[:-9], Content_Encoding="gzip"),
            0,
            "the server sent a compressed file that cannot be read",
        ),
        (
            lambda visit: give(status=302, Location=visit.path)(visit),
            0,
            "Exceeded maximum allowed redirects.",
        ),
        (
            give(status=302, Location="file:///etc/passwd"),
            0,
            "the web address, or one that it redirects to, is not valid",
        ),
        (
            give(status=302, Location="http://host.example:port/"),
            0,
            "the server sent an answer that cannot be used",
        ),
        (
            give(status=302, Location="mailto:somebody"),
            0,
            "the server sent an answer that cannot be used",
        ),
    ],
)
def test_answer_when_there_is_no_file_then_says_why_without_the_address(
    server: Server,
    start_helper: Callable[[], Helper],
    act: Act,
    status: int,
    reason: str,
) -> None:
    server.acts["/part/app.json"] = act
    address = f"http://user:secret@{server.place}/part/app.json?token=hidden"

    answer = start_helper().get(address)[address]

    assert answer == (address, status, reason.encode())


@pytest.mark.parametrize(
    "address",
    [
        "app.json",
        "ftp://user:secret@host.example/app.json",
        "http://user:secret@host.example:port/app.json",
        "http://user:secret@/app.json",
        "http://user:secret@host..example/app.json",
        "http://user:secret@host.example/a\tb.json",
        "http://user:secret@[host.example]/app.json",
    ],
)
def test_answer_when_the_address_is_not_valid_then_says_so(
    start_helper: Callable[[], Helper], address: str
) -> None:
    answer = start_helper().get(address)[address]

    assert answer == (
        address,
        0,
        b"the web address, or one that it redirects to, is not valid",
    )


def test_answer_when_the_request_cannot_be_sent_then_does_not_blame_the_server(
    server: Server, start_helper: Callable[[], Helper], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A proxy gets the whole address, and httpx2 leaves the space in this one."""
    monkeypatch.setenv("http_proxy", server.url)
    address = "http://user:secret@[::1% ]/app.json"

    answer = start_helper().get(address)[address]

    assert answer == (
        address,
        0,
        b"the program that downloads made a request that cannot be sent",
    )
    assert not server.requests


@pytest.mark.e2e
def test_answer_when_nothing_listens_then_gives_the_words_of_the_system(
    start_helper: Callable[[], Helper],
) -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        place = f"127.0.0.1:{unused.getsockname()[1]}"
    # Only now, because macOS does not answer for a port that is bound and does not listen
    address = f"http://user:secret@{place}/app.json"

    _, status, reason = start_helper().get(address)[address]

    assert status == 0
    assert "refused" in reason.decode()
    assert "secret" not in reason.decode()


def test_answer_when_a_certificate_is_not_trusted_then_names_the_host(
    start_server: Callable[..., Server], start_helper: Callable[[], Helper]
) -> None:
    address = f"{start_server(trustme.CA().issue_cert('127.0.0.1')).url}/app.json"

    _, status, reason = start_helper().get(address)[address]

    assert status == 0
    assert reason.startswith(b"a certificate on the way to 127.0.0.1 is not trusted")


def test_connection_when_the_limit_has_passed_then_closes(
    server: Server, start_helper: Callable[..., Helper]
) -> None:
    server.acts = {
        "/silent": write_and_stay(b""),
        "/slow-head": write_on(b"HTTP/1.1 200 OK\r\nX-Long: ", b"a", 0.2),
        "/slow-body": write_on(b"HTTP/1.1 200 OK\r\n\r\n", b"a", 0.2),
        "/fast-body": write_on(b"HTTP/1.1 200 OK\r\n\r\n", bytes(1000), 0.001),
    }
    addresses = [server.url + path for path in server.acts]
    helper = start_helper(PROGRAM_WITH_ONE_SECOND)

    answers = helper.get(*addresses)

    for address in addresses:
        assert answers[address] == (
            address,
            0,
            b"no whole answer came within 10 seconds",
        )
    with server.changed:
        # Not the fourth, because httpx2 has no limit for the whole time of the headers
        assert server.changed.wait_for(
            lambda: server.closed == 3, SECONDS_FOR_A_TEST / 5
        )


def test_answer_when_its_time_ends_later_then_does_not_come_again(
    server: Server, start_helper: Callable[..., Helper]
) -> None:
    server.acts["/silent"] = write_and_stay(b"")
    helper = start_helper(PROGRAM_WITH_ONE_SECOND)
    helper.get(f"{server.url}/first")

    # Its time ends after that of the first
    helper.get(f"{server.url}/silent")


def test_program_when_it_gets_no_thread_for_the_next_download_then_ends(
    server: Server, start_helper: Callable[..., Helper]
) -> None:
    server.acts["/slow-head"] = write_on(b"HTTP/1.1 200 OK\r\nX-Long: ", b"a", 0.2)
    helper = start_helper(PROGRAM_WITHOUT_MORE_THREADS)
    helper.get(f"{server.url}/slow-head")

    assert helper.program.wait(SECONDS / 2) != 0


def test_program_when_it_cannot_say_why_it_ends_then_ends(
    server: Server, start_helper: Callable[..., Helper]
) -> None:
    server.acts["/slow-head"] = write_on(b"HTTP/1.1 200 OK\r\nX-Long: ", b"a", 0.2)
    nobody_reads, errors = os.pipe()
    os.close(nobody_reads)
    helper = start_helper(PROGRAM_WITHOUT_MORE_THREADS, errors)
    os.close(errors)
    helper.get(f"{server.url}/slow-head")

    assert helper.program.wait(SECONDS / 2) != 0


class SlowTLS(BaseRequestHandler):
    """Announces 16 KB of TLS, and sends a byte of it now and then."""

    def handle(self) -> None:
        with contextlib.suppress(OSError):
            self.request.sendall(b"\x16\x03\x03\x40\x00")
            while True:
                time.sleep(0.2)
                self.request.sendall(b"\x02")


def test_answer_when_no_download_can_end_then_comes_in_time_and_others_go_on(
    company: trustme.CA,
    start_server: Callable[..., Server],
    start_helper: Callable[..., Helper],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """httpx2 has no limit for the whole time of TLS inside of the TLS of a proxy."""
    proxy = start_server(company.issue_cert("127.0.0.1"))
    proxy.behind = start_server(handler=SlowTLS)
    monkeypatch.setenv("https_proxy", proxy.url)
    addresses = [
        f"https://host.example/{number}" for number in range(DOWNLOADS_AT_ONCE)
    ]
    helper = start_helper(PROGRAM_WITH_ONE_SECOND)
    start = time.monotonic()

    answers = helper.get(*addresses)

    assert 1 <= time.monotonic() - start < SECONDS / 2
    for address in addresses:
        assert answers[address] == (
            address,
            0,
            b"no whole answer came within 10 seconds",
        )
    proxy.behind = start_server(company.issue_cert("host.example"))
    address = "https://host.example/next"
    assert helper.get(address)[address].body == FILE


def test_address_when_it_has_other_letters_then_asks_with_escapes(
    server: Server, start_helper: Callable[[], Helper], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("http_proxy", server.url)
    address = "http://M\u00fcller.example/gr\u00f6\u00dfe a%20b.json?q=\u00e4#part"

    start_helper().get(address)

    [(path, headers)] = server.requests
    host = "xn--mller-kva.example"
    assert path == f"http://{host}/gr%C3%B6%C3%9Fe%20a%20b.json?q=%C3%A4"
    assert headers["Host"] == host


def test_login_when_the_address_has_one_then_only_its_host_gets_it(
    server: Server,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
) -> None:
    other = start_server()
    server.acts["/start"] = give(status=302, Location="next/step?a=1")
    server.acts["/next/step"] = give(status=308, Location=f"{server.url}/last")
    server.acts["/last"] = give(status=307, Location=f"{other.url}/end")

    address = f"http://user:a%40b@{server.place}/start"
    answer = start_helper().get(address)[address]

    assert answer == (address, 200, FILE)
    assert server.paths() == ["/start", "/next/step?a=1", "/last"]
    assert [headers["Authorization"] for _, headers in server.requests] == [
        basic("user:a@b")
    ] * 3
    assert other.paths() == ["/end"]
    assert other.requests[0][1]["Authorization"] is None


def test_login_when_the_host_redirects_to_its_address_with_tls_then_still_gets_it(
    company: trustme.CA,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # httpx2 keeps a login only on the way from port 80 to 443, which a proxy can answer for
    proxy = start_server()
    host = proxy.behind = start_server(company.issue_cert("host.example"))
    proxy.acts["/app.json"] = give(status=301, Location="https://host.example/app.json")
    monkeypatch.setenv("all_proxy", proxy.url)

    address = "http://user:secret@host.example/app.json"
    answer = start_helper().get(address)[address]

    assert answer == (address, 200, FILE)
    assert host.requests[0][1]["Authorization"] == basic("user:secret")


def test_cookie_when_a_redirect_sets_it_then_no_other_download_sends_it(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    others_are_done = threading.Event()

    def wait(visit: Visit) -> None:
        others_are_done.wait(SECONDS_FOR_A_TEST)
        give(status=302, Location="/last")(visit)

    server.acts["/first"] = give(status=302, Location="/wait", Set_Cookie="a=b")
    server.acts["/wait"] = wait
    others = [f"/{number}" for number in range(DOWNLOADS_AT_ONCE)]
    for path in others:
        server.acts[path] = give(status=302, Location="/file", Set_Cookie="a=c")
    helper = start_helper()
    helper.ask(f"{server.url}/first")

    helper.get(*[f"{server.url}{path}" for path in others])
    others_are_done.set()
    helper.next()

    assert {path: headers["Cookie"] for path, headers in server.requests} == {
        "/first": None,
        "/wait": "a=b",
        "/last": "a=b",
        **dict.fromkeys(others),
        "/file": "a=c",
    }


def test_connection_when_the_host_keeps_it_then_serves_the_next_address(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    helper = start_helper()

    for number in range(5):
        helper.get(f"{server.url}/{number}")

    assert server.opened == 1


def test_connection_when_the_host_has_closed_it_then_asks_on_a_new_one(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    def give_and_close(visit: Visit) -> None:
        give()(visit)
        visit.close_connection = True

    server.acts["/first"] = give_and_close
    helper = start_helper()
    helper.get(f"{server.url}/first")
    with server.changed:
        assert server.changed.wait_for(lambda: server.closed, SECONDS_FOR_A_TEST)

    answers = helper.get(f"{server.url}/second")

    assert answers[f"{server.url}/second"].body == FILE


def test_connection_when_the_host_closes_it_at_the_next_address_then_asks_again(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    def close_then_give(visit: Visit) -> None:
        act = give() if server.opened > 1 else write_and_hang_up(b"")
        act(visit)

    server.acts["/second"] = close_then_give
    helper = start_helper()
    helper.get(f"{server.url}/first")

    answers = helper.get(f"{server.url}/second")

    assert answers[f"{server.url}/second"].body == FILE


def test_connections_when_all_are_open_then_one_closes_for_another_host(
    server: Server,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
) -> None:
    all_here = threading.Barrier(DOWNLOADS_AT_ONCE, timeout=SECONDS_FOR_A_TEST)

    def wait_for_all(visit: Visit) -> None:
        all_here.wait()
        give()(visit)

    addresses = [f"{server.url}/{number}" for number in range(DOWNLOADS_AT_ONCE)]
    server.acts = {urlsplit(address).path: wait_for_all for address in addresses}
    helper = start_helper()
    helper.get(*addresses)
    assert (server.opened, server.closed) == (DOWNLOADS_AT_ONCE, 0)

    helper.get(f"{start_server().url}/app.json")

    with server.changed:
        assert server.changed.wait_for(lambda: server.closed == 1, SECONDS_FOR_A_TEST)


@pytest.mark.parametrize("variable", ["http_proxy", "HTTP_PROXY", "all_proxy"])
def test_proxy_when_the_address_has_no_tls_then_gets_the_whole_address(
    server: Server,
    start_helper: Callable[[], Helper],
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    monkeypatch.setenv(variable, f"http://us%20er:secret@{server.place}")
    address = "http://login:own@host.example:81/app.json"

    assert start_helper().get(address)[address].body == FILE

    [(path, headers)] = server.requests
    assert path == "http://host.example:81/app.json"
    assert headers["Host"] == "host.example:81"
    assert headers["Proxy-Authorization"] == basic("us er:secret")
    assert headers["Authorization"] == basic("login:own")


@pytest.mark.e2e
@pytest.mark.parametrize("proxy_has_tls", [False, True])
def test_proxy_when_the_address_has_tls_then_sees_only_the_host(
    company: trustme.CA,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
    monkeypatch: pytest.MonkeyPatch,
    proxy_has_tls: bool,
) -> None:
    proxy = start_server(company.issue_cert("127.0.0.1") if proxy_has_tls else None)
    host = proxy.behind = start_server(company.issue_cert("host.example"))
    large = bytes(range(256)) * 10_000
    host.acts["/large"] = give(large)
    monkeypatch.setenv("https_proxy", proxy.url.replace("://", "://user:secret@"))
    helper = start_helper()

    for path, body in {"/app.json": FILE, "/large": large}.items():
        address = f"https://login:own@host.example{path}"
        assert helper.get(address)[address] == (address, 200, body)

    [(place, headers)] = proxy.requests
    assert place == "host.example:443"
    assert headers["Proxy-Authorization"] == basic("user:secret")
    assert headers["Authorization"] is None
    assert host.paths() == ["/app.json", "/large"]
    for _, headers in host.requests:
        assert headers["Host"] == "host.example"
        assert headers["Authorization"] == basic("login:own")
        assert headers["Proxy-Authorization"] is None


def test_proxy_when_it_refuses_then_says_so(
    company: trustme.CA,
    server: Server,
    start_helper: Callable[[], Helper],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", server.url)
    address = "https://host.example/app.json"

    answer = start_helper().get(address)[address]

    assert answer == (address, 0, b"the proxy answered HTTP 407")


@pytest.mark.e2e
def test_proxy_when_no_variable_names_one_then_asks_the_system(
    server: Server, start_helper: Callable[[], Helper], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On macOS and Windows, the settings of the system count only then."""
    monkeypatch.delenv("no_proxy")
    address = f"{server.url}/app.json"

    assert start_helper().get(address)[address] == (address, 200, FILE)


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("no_proxy", "asks_proxy"),
    [
        ("localhost", True),
        ("host.example", True),
        ("127.0.0.1", False),
        ("host.example, 127.0.0.1", False),
        ("127.0.0.1:{port}", False),
        ("127.0.0.1:1", True),
        ("http://127.0.0.1", False),
        ("*", False),
        ("host.example, *", False),
    ],
)
def test_proxy_when_no_proxy_names_the_host_then_is_not_asked(
    server: Server,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
    monkeypatch: pytest.MonkeyPatch,
    no_proxy: str,
    asks_proxy: bool,
) -> None:
    proxy = start_server()
    monkeypatch.setenv("http_proxy", proxy.url)
    monkeypatch.setenv("no_proxy", no_proxy.replace("{port}", str(server.port)))

    start_helper().get(f"{server.url}/app.json")

    assert (len(proxy.requests), len(server.requests)) == (
        (1, 0) if asks_proxy else (0, 1)
    )


def test_proxy_when_its_address_cannot_be_used_then_says_so_without_it(
    start_helper: Callable[[], Helper], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("all_proxy", "socks5://user:secret@127.0.0.1:1080")
    address = "http://host.example/app.json"

    _, status, reason = start_helper().get(address)[address]

    assert status == 0
    assert reason.startswith(b"a proxy in the settings of this computer has no valid")
    assert b"secret" not in reason
