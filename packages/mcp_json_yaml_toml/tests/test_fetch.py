"""The program that downloads for jyt-core, with its real input and output."""

from __future__ import annotations

import base64
import contextlib
import gzip
import select
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlsplit

import pytest
import trustme

from mcp_json_yaml_toml.fetch import MOST_CONNECTIONS, SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from email.message import Message
    from pathlib import Path

    Act = Callable[["Visit"], None]

PROGRAM = [sys.executable, "-I", "-m", "mcp_json_yaml_toml.fetch"]
# Each of these bytes means something to a system that reads or writes text
FILE = b'{"a": "\xc3\xa9"}\r\n\n\x1a\x00\xff'
# A test that waits longer than this fails
PATIENCE = 30


class Answer(NamedTuple):
    address: str
    status: int
    body: bytes


class Helper:
    """The program, as jyt-core runs it."""

    def __init__(self) -> None:
        self.program = subprocess.Popen(
            PROGRAM, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        assert self.program.stdin
        assert self.program.stdout
        self.input = self.program.stdin
        self.output = self.program.stdout
        self.limit = threading.Timer(PATIENCE, self.program.kill)
        self.limit.start()

    def ask(self, *addresses: str) -> None:
        self.input.write("".join(f"{address}\n" for address in addresses).encode())
        self.input.flush()

    def next(self) -> Answer:
        length, status, address = self.output.readline().decode()[:-1].split(" ", 2)
        return Answer(address, int(status), self.output.read(int(length)))

    def get(self, *addresses: str) -> dict[str, Answer]:
        """Ask for different addresses, and wait for the answers to all of them."""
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
def no_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forget the proxies and certificates of this computer."""
    for scheme in ("http", "https", "all", "no"):
        monkeypatch.delenv(f"{scheme}_proxy", raising=False)
        monkeypatch.delenv(f"{scheme}_proxy".upper(), raising=False)
    # Without any, macOS and Windows would say which proxy they have
    monkeypatch.setenv("no_proxy", "nothing.example")
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def start_helper(no_settings: None) -> Iterator[Callable[[], Helper]]:
    helpers: list[Helper] = []

    def start() -> Helper:
        helpers.append(Helper())
        return helpers[-1]

    yield start
    for helper in helpers:
        helper.end()


class Visit(BaseHTTPRequestHandler):
    """A connection to a server, which stays open for more requests."""

    protocol_version = "HTTP/1.1"

    @property
    def site(self) -> Server:
        assert isinstance(self.server, Server)
        return self.server

    def handle(self) -> None:
        with self.site.changed:
            self.site.opened += 1
        # The helper can hang up at any time
        with contextlib.suppress(OSError):
            super().handle()
        with self.site.changed:
            self.site.closed += 1
            self.site.changed.notify_all()

    def do_GET(self) -> None:
        self.site.requests.append((self.path, self.headers))
        self.site.acts.get(urlsplit(self.path).path, give())(self)

    def do_CONNECT(self) -> None:
        """Pass bytes on to the host behind this proxy."""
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
    """A server that does for each path what the test says, or else gives FILE."""

    daemon_threads = True
    request_queue_size = 2 * MOST_CONNECTIONS

    def __init__(self, certificate: trustme.LeafCert | None) -> None:
        self.acts: dict[str, Act] = {}
        self.requests: list[tuple[str, Message]] = []
        self.behind: Server | None = None
        self.changed = threading.Condition()
        self.opened = self.closed = 0
        super().__init__(("127.0.0.1", 0), Visit)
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

        def start(certificate: trustme.LeafCert | None = None) -> Server:
            server = stack.enter_context(Server(certificate))
            threading.Thread(target=server.serve_forever, args=[0.01]).start()
            stack.callback(server.shutdown)
            return server

        yield start


@pytest.fixture
def server(start_server: Callable[..., Server]) -> Server:
    return start_server()


@pytest.fixture
def company(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_settings: None
) -> trustme.CA:
    """Make a CA that each program trusts that starts after this."""
    ca = trustme.CA()
    ca.cert_pem.write_to_path(tmp_path / "ca.pem")
    # OpenSSL itself does not find a file with this name there
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    return ca


def give(body: bytes = FILE, status: int = 200, **headers: str) -> Act:
    """Answer with a file."""

    def act(visit: Visit) -> None:
        visit.send_response(status)
        for name, value in {"Content_Length": str(len(body)), **headers}.items():
            visit.send_header(name.replace("_", "-"), value)
        visit.end_headers()
        visit.wfile.write(body)

    return act


def write(data: bytes) -> Act:
    """Answer with these bytes, and hang up."""

    def act(visit: Visit) -> None:
        visit.close_connection = True
        visit.wfile.write(data)

    return act


def basic(login: str) -> str:
    return f"Basic {base64.b64encode(login.encode()).decode()}"


def test_start_then_imports_neither_httpx_nor_the_rest_of_the_package() -> None:
    """Each check that has to download something waits for these imports."""
    timed = subprocess.run(
        [*PROGRAM[:1], "-X", "importtime", *PROGRAM[1:]],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    modules = {line.rpartition("|")[2].strip() for line in timed.stderr.splitlines()}

    assert {name for name in modules if name.startswith("mcp_json_yaml_toml")} == {
        "mcp_json_yaml_toml",
        "mcp_json_yaml_toml.certificates",
    }
    assert not modules & {"httpx", "fastmcp", "asyncio"}


@pytest.mark.e2e
def test_answer_then_has_each_byte_of_the_file(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    large = bytes(range(256)) * 10_000
    server.acts["/large"] = give(large)
    server.acts["/packed"] = give(gzip.compress(large), Content_Encoding="gzip")
    chunks = b"Transfer-Encoding: chunked\r\n\r\n4\r\n{\r\n}\r\n0\r\n\r\n"
    server.acts["/chunks"] = write(b"HTTP/1.1 200 OK\r\n" + chunks)
    files = {"/small": FILE, "/large": large, "/packed": large, "/chunks": b"{\r\n}"}

    answers = start_helper().get(*[server.url + path for path in files])

    for path, body in files.items():
        assert answers[server.url + path] == (server.url + path, 200, body)


def test_answer_when_a_server_hangs_up_without_the_end_of_tls_then_is_the_file(
    company: trustme.CA,
    start_server: Callable[..., Server],
    start_helper: Callable[[], Helper],
) -> None:
    """Many servers do so, and a file without a length ends only then."""
    server = start_server(company.issue_cert("127.0.0.1"))
    server.acts["/app.json"] = write(b"HTTP/1.1 200 OK\r\n\r\n{}")
    address = f"{server.url}/app.json"

    assert start_helper().get(address)[address] == (address, 200, b"{}")


@pytest.mark.e2e
def test_answer_when_another_server_is_silent_then_does_not_wait_for_it(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    go_on = threading.Event()

    def wait(visit: Visit) -> None:
        go_on.wait(PATIENCE)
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
    """Nothing else ends the program if jyt-core is killed."""
    asked, go_on = threading.Event(), threading.Event()

    def wait(_: Visit) -> None:
        asked.set()
        go_on.wait(PATIENCE)

    server.acts["/slow"] = wait
    helper = start_helper()
    helper.ask(f"{server.url}/slow")
    assert asked.wait(PATIENCE)

    helper.input.close()

    try:
        assert helper.program.wait(SECONDS / 2) == 0
    finally:
        go_on.set()


def echo(visit: Visit) -> None:
    """Send the request back, which is no answer in HTTP."""
    write(f"{visit.requestline}\r\n{visit.headers}".encode())(visit)


NOT_WHOLE = b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{}"
NOT_WHOLE_CHUNK = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n9\r\n{}"


@pytest.mark.parametrize(
    ("act", "status", "reason"),
    [
        (give(status=404), 404, "the server answered HTTP 404"),
        (give(status=520), 520, "the server answered HTTP 520"),
        (write(NOT_WHOLE), 0, "the connection ended before the whole file had arrived"),
        (
            write(NOT_WHOLE_CHUNK),
            0,
            "the connection ended before the whole file had arrived",
        ),
        (write(b""), 0, "Remote end closed connection without response"),
        (echo, 0, "the server sent an answer that is not valid HTTP"),
        (
            give(Content_Encoding="gzip"),
            0,
            "the server sent a compressed file that cannot be read",
        ),
        (
            give(Content_Encoding="br"),
            0,
            "the server sent a compressed file that cannot be read",
        ),
        (
            lambda visit: give(status=302, Location=visit.path)(visit),
            0,
            "the servers redirect more than 20 times",
        ),
        (
            give(status=302, Location="file:///etc/passwd"),
            0,
            "the server redirects to an address that is not valid",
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
    """The address can hold a login."""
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
        "http://user:secret@ho st.example/app.json",
        "http://user:secret@/app.json",
        "http://user:secret@host..example/app.json",
        "http://user:secret@host.example/a\tb.json",
        "http://[user:secret@host.example/app.json",
    ],
)
def test_answer_when_the_address_is_not_valid_then_says_so(
    start_helper: Callable[[], Helper], address: str
) -> None:
    answer = start_helper().get(address)[address]

    assert answer == (address, 0, b"the web address is not valid")


@pytest.mark.e2e
def test_answer_when_nothing_listens_then_gives_the_words_of_the_system(
    start_helper: Callable[[], Helper],
) -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        place = f"127.0.0.1:{unused.getsockname()[1]}"
        address = f"http://user:secret@{place}/app.json"

        _, status, reason = start_helper().get(address)[address]

    assert status == 0
    assert "refused" in reason.decode()
    assert "secret" not in reason.decode()


@pytest.mark.slow
def test_answer_when_a_server_keeps_sending_a_little_then_ends_after_the_limit(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    """A limit for each wait alone never ends such a download."""

    def drip(start: bytes, piece: bytes) -> Act:
        def act(visit: Visit) -> None:
            visit.wfile.write(start)
            while True:
                time.sleep(0.2)
                visit.wfile.write(piece)

        return act

    server.acts["/head"] = drip(b"HTTP/1.1 200 OK\r\nX-Long: ", b"a")
    server.acts["/body"] = drip(b"HTTP/1.1 200 OK\r\nContent-Length: 999\r\n\r\n", b"a")
    server.acts["/silent"] = drip(b"", b"")
    addresses = [
        f"{server.url}/{['head', 'body', 'silent'][number % 3]}?{number}"
        for number in range(MOST_CONNECTIONS)
    ]
    helper = start_helper()
    start = time.monotonic()

    answers = helper.get(*addresses)

    assert SECONDS <= time.monotonic() - start < SECONDS + 5
    for address in addresses:
        assert answers[address] == (address, 0, b"the server took too long")
    assert helper.get(f"{server.url}/next")[f"{server.url}/next"].body == FILE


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
    """The proxy answers for the host without TLS, because that is on port 80."""
    proxy = start_server()
    host = proxy.behind = start_server(company.issue_cert("host.example"))
    proxy.acts["/app.json"] = give(status=301, Location="https://host.example/app.json")
    monkeypatch.setenv("all_proxy", proxy.url)

    address = "http://user:secret@host.example/app.json"
    answer = start_helper().get(address)[address]

    assert answer == (address, 200, FILE)
    assert host.requests[0][1]["Authorization"] == basic("user:secret")


def test_connection_when_the_host_keeps_it_then_serves_the_next_address(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    helper = start_helper()

    for number in range(5):
        # Nothing of an answer without a file may be left for the next one
        server.acts[f"/{number}"] = give(status=404 if number % 2 else 200)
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
        assert server.changed.wait_for(lambda: server.closed, PATIENCE)

    answers = helper.get(f"{server.url}/second")

    assert answers[f"{server.url}/second"].body == FILE


def test_connection_when_the_host_closes_it_at_the_next_address_then_asks_again(
    server: Server, start_helper: Callable[[], Helper]
) -> None:
    """A host can close a connection while the next request is on its way."""

    def close_then_give(visit: Visit) -> None:
        act = give() if server.opened > 1 else write(b"")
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
    all_here = threading.Barrier(MOST_CONNECTIONS, timeout=PATIENCE)

    def wait_for_all(visit: Visit) -> None:
        all_here.wait()
        give()(visit)

    addresses = [f"{server.url}/{number}" for number in range(MOST_CONNECTIONS)]
    server.acts = {urlsplit(address).path: wait_for_all for address in addresses}
    helper = start_helper()
    helper.get(*addresses)
    assert (server.opened, server.closed) == (MOST_CONNECTIONS, 0)

    helper.get(f"{start_server().url}/app.json")

    with server.changed:
        assert server.changed.wait_for(lambda: server.closed == 1, PATIENCE)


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

    # The connection through the proxy serves both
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


@pytest.mark.parametrize(
    ("no_proxy", "asks_proxy"),
    [
        ("localhost", True),
        ("host.example", True),
        ("127.0.0.1", False),
        ("host.example, 127.0.0.1", False),
        ("127.0.0.1:{port}", False),
        ("127.0.0.1:1", True),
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
    assert reason.startswith(b"the proxy settings of this computer name no valid")
    assert b"secret" not in reason
