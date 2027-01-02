"""Downloads behind a proxy that signs every connection with a CA of its own."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import certifi
import httpx
import pytest
import trustme
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, load_pem_private_key

from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.backends.binary_manager import download_release
from mcp_json_yaml_toml.certificates import RefusedError, Trust, UntrustedError
from mcp_json_yaml_toml.schemas.manager import download_json
from mcp_json_yaml_toml.tests.test_fetch import Helper

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    CertificateOf = Callable[[str], trustme.LeafCert]
    StartProxy = Callable[..., None]

pytestmark = pytest.mark.e2e

CA_FILE = "company.pem"

SCHEMA = {"type": "object"}
YQ = b"a release of yq"
RELEASE = "/mikefarah/yq/releases/download/v0.0.1"
FILES = {
    "/app.json": json.dumps(SCHEMA).encode(),
    f"{RELEASE}/yq_linux_amd64": YQ,
    f"{RELEASE}/checksums": " ".join([
        "yq_linux_amd64",
        *["-"] * 17,
        hashlib.sha256(YQ).hexdigest(),
    ]).encode(),
}


def download_schema(_: Path) -> None:
    assert download_json("https://schemas.example/app.json") == SCHEMA


def download_yq(folder: Path) -> None:
    path = download_release("yq_linux_amd64", "v0.0.1", [folder / "yq"])
    assert path.read_bytes() == YQ


def download_for_jyt_core(_: Path) -> None:
    address = "https://schemas.example/app.json"
    helper = Helper()
    try:
        answer = helper.get(address)[address]
    finally:
        helper.end()
    if not answer.status:
        raise httpx.ConnectError(answer.body.decode())
    assert answer.body == FILES["/app.json"]


each_download = pytest.mark.parametrize(
    "download", [download_schema, download_yq, download_for_jyt_core]
)


def make_company_ca() -> trustme.CA:
    return trustme.CA(organization_name="company", organization_unit_name="proxy")


@pytest.fixture
def company(tmp_path: Path) -> trustme.CA:
    """Make the CA of a company, and save it where both variables can name it."""
    ca = make_company_ca()
    ca.cert_pem.write_to_path(tmp_path / CA_FILE)
    return ca


def name_places_of_the_system(
    monkeypatch: pytest.MonkeyPatch,
    *,
    file: Path | None = None,
    folder: Path | None = None,
) -> None:
    """Replace where OpenSSL says that the system keeps its certificates."""
    places = ssl.get_default_verify_paths()._replace(
        openssl_cafile=str(file or ""), openssl_capath=str(folder or "")
    )
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: places)


@pytest.fixture
def start_proxy(monkeypatch: pytest.MonkeyPatch) -> Iterator[StartProxy]:
    """Send every download through a proxy that answers in place of each host."""
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)

    def start(
        certificate_of: CertificateOf, *, own: trustme.LeafCert | None = None
    ) -> None:
        """Start the proxy. One with a certificate of its own is asked through TLS."""

        class Connection(BaseHTTPRequestHandler):
            def do_CONNECT(self) -> None:
                self.send_response(200)
                self.end_headers()
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                certificate_of(self.path.partition(":")[0]).configure_cert(context)
                # A client that refuses the certificate hangs up
                with (
                    contextlib.suppress(OSError),
                    context.wrap_socket(self.connection, server_side=True) as inside,
                ):
                    self.rfile = inside.makefile("rb")
                    self.wfile = inside.makefile("wb")
                    self.handle_one_request()

            def do_GET(self) -> None:
                body = FILES[urlsplit(self.path).path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        # Not an HTTPServer, which asks for the name of 127.0.0.1. On macOS in GitHub
        # Actions the answer takes 35 seconds
        server = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Connection))
        if own:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            own.configure_cert(context)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, args=[0.01]).start()
        stack.callback(server.shutdown)
        proxy = f"{'https' if own else 'http'}://127.0.0.1:{server.server_address[1]}"
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("https_proxy", proxy)
        monkeypatch.setenv("no_proxy", "")

    with contextlib.ExitStack() as stack:
        yield start


@each_download
@pytest.mark.parametrize(
    ("variable", "name"), [("SSL_CERT_FILE", CA_FILE), ("SSL_CERT_DIR", "")]
)
def test_download_when_a_variable_names_the_ca_of_the_proxy_then_works(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    variable: str,
    name: str,
    download: Callable[[Path], None],
) -> None:
    monkeypatch.setenv(variable, str(tmp_path / name))
    start_proxy(company.issue_cert)

    download(tmp_path)


def test_schema_when_the_system_has_an_older_ca_of_the_same_name_then_uses_both(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """OpenSSL looks into a folder only for a name that it does not know yet."""
    older = make_company_ca()
    older.cert_pem.write_to_path(tmp_path / "system.pem")
    name_places_of_the_system(monkeypatch, file=tmp_path / "system.pem")
    folder = tmp_path / "folder"
    folder.mkdir()
    company.cert_pem.write_to_path(folder / CA_FILE)
    monkeypatch.setenv("SSL_CERT_DIR", str(folder))
    signers = {"older.example": older, "newer.example": company}
    start_proxy(lambda host: signers[host].issue_cert(host))

    for host in signers:
        assert download_json(f"https://{host}/app.json") == SCHEMA


def test_schema_when_the_folder_of_the_system_has_a_newer_ca_then_uses_it_too(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    make_company_ca().cert_pem.write_to_path(tmp_path / "older.pem")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "older.pem"))
    folder = tmp_path / "folder"
    folder.mkdir()
    company.cert_pem.write_to_path(folder / "0a1b2c3d.0")
    name_places_of_the_system(monkeypatch, folder=folder)
    start_proxy(company.issue_cert)

    download_schema(tmp_path)


def test_schema_when_the_system_does_not_use_a_ca_in_its_folder_then_refuses_it(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    name_places_of_the_system(monkeypatch, folder=tmp_path)
    start_proxy(company.issue_cert)

    with pytest.raises(httpx.ConnectError, match="is not trusted"):
        download_json("https://schemas.example/app.json")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no pipes in folders")
def test_schema_when_a_folder_with_certificates_has_a_pipe_then_does_not_wait_for_it(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    start_proxy(company.issue_cert)

    with ThreadPoolExecutor() as pool:
        download = pool.submit(download_schema, tmp_path)
        try:
            download.result(timeout=20)
        finally:
            # Frees a reader that waits
            with contextlib.suppress(OSError):
                os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))


def test_schema_when_only_the_system_trusts_the_proxy_itself_then_works(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    name_places_of_the_system(monkeypatch, file=tmp_path / CA_FILE)
    start_proxy(company.issue_cert, own=company.issue_cert("127.0.0.1"))

    assert download_json("http://schemas.example/app.json") == SCHEMA


@pytest.mark.parametrize("no_proxy", ["*", "other.example, *", "schemas.example"])
def test_schema_when_a_host_needs_no_proxy_then_a_proxy_with_tls_is_not_asked(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    no_proxy: str,
) -> None:
    name_places_of_the_system(monkeypatch, file=tmp_path / CA_FILE)
    start_proxy(company.issue_cert, own=company.issue_cert("127.0.0.1"))
    monkeypatch.setenv("no_proxy", no_proxy)

    # Nothing but the proxy knows this host
    with pytest.raises(httpx.ConnectError):
        download_json("http://schemas.example/app.json")


@each_download
def test_download_when_ssl_cert_file_names_a_missing_file_then_uses_the_rest(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    download: Callable[[Path], None],
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing.pem"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    start_proxy(company.issue_cert)

    download(tmp_path)


def test_schema_when_ssl_cert_file_names_the_company_ca_then_public_hosts_still_work(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    public = trustme.CA()
    roots = tmp_path / "public.pem"
    public.cert_pem.write_to_path(roots)
    monkeypatch.setattr(certifi, "where", lambda: str(roots))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    signers = {"public.example": public, "company.example": company}
    start_proxy(lambda host: signers[host].issue_cert(host))

    for host in signers:
        assert download_json(f"https://{host}/app.json") == SCHEMA


def test_schema_when_ssl_cert_file_holds_only_an_intermediate_ca_then_works(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    intermediate = company.create_child_ca()
    intermediate.cert_pem.write_to_path(tmp_path / "intermediate.pem")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "intermediate.pem"))
    start_proxy(intermediate.issue_cert)

    download_schema(tmp_path)


def test_schema_when_a_private_certificate_is_valid_for_five_years_then_works(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """macOS itself refuses it."""
    start = datetime.now(UTC) - timedelta(days=30)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    start_proxy(
        lambda host: company.issue_cert(
            host, not_before=start, not_after=start + timedelta(days=5 * 365)
        )
    )

    download_schema(tmp_path)


def test_schema_when_the_ca_is_in_a_file_of_the_system_then_variables_do_not_hide_it(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "empty").mkdir()
    name_places_of_the_system(monkeypatch, file=tmp_path / CA_FILE)
    monkeypatch.setenv("SSL_CERT_FILE", certifi.where())
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "empty"))
    start_proxy(company.issue_cert)

    download_schema(tmp_path)


def test_schema_when_the_certificate_names_no_keys_then_works(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Python 3.13 and newer refuse such a certificate by default."""

    key = load_pem_private_key(company.private_key_pem.bytes(), None)
    assert isinstance(key, EllipticCurvePrivateKey)

    def without_key_identifiers(host: str) -> trustme.LeafCert:
        leaf = company.issue_cert(host)
        full = x509.load_pem_x509_certificate(leaf.cert_chain_pems[0].bytes())
        identifiers = (x509.AuthorityKeyIdentifier, x509.SubjectKeyIdentifier)
        reduced = x509.CertificateBuilder(
            full.issuer,
            full.subject,
            full.public_key(),
            full.serial_number,
            full.not_valid_before_utc,
            full.not_valid_after_utc,
            [e for e in full.extensions if not isinstance(e.value, identifiers)],
        ).sign(key, SHA256())
        return trustme.LeafCert(
            leaf.private_key_pem.bytes(), reduced.public_bytes(Encoding.PEM), []
        )

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    start_proxy(without_key_identifiers)

    download_schema(tmp_path)


@each_download
def test_download_when_a_stranger_signed_then_refuses_it_and_names_the_options(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    download: Callable[[Path], None],
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    start_proxy(trustme.CA().issue_cert)

    with pytest.raises((httpx.ConnectError, YQError)) as refused:
        download(tmp_path)

    message = str(refused.value)
    assert "a certificate on the way to " in message
    assert "to the certificates of the operating system" in message
    assert "SSL_CERT_FILE set to a PEM file" in message


@pytest.mark.parametrize(
    "certificate_of",
    [
        lambda ca, _: ca.issue_cert("other.example"),
        lambda ca, host: ca.issue_cert(
            host, not_after=datetime(2020, 1, 1, tzinfo=UTC)
        ),
        lambda ca, host: ca.issue_cert(
            host, not_before=datetime.now(UTC) + timedelta(days=9)
        ),
    ],
    ids=["for another host", "expired", "not valid yet"],
)
def test_schema_when_a_trusted_ca_signed_something_wrong_then_does_not_ask_for_a_ca(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    certificate_of: Callable[[trustme.CA, str], trustme.LeafCert],
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    start_proxy(lambda host: certificate_of(company, host))

    with pytest.raises(httpx.ConnectError, match="is not trusted") as refused:
        download_schema(tmp_path)

    assert "add its CA" not in str(refused.value)


def save_expired_copy(ca: trustme.CA, path: Path) -> None:
    """Save what a CA was before its company renewed it with the same key."""
    key = load_pem_private_key(ca.private_key_pem.bytes(), None)
    assert isinstance(key, EllipticCurvePrivateKey)
    now = x509.load_pem_x509_certificate(ca.cert_pem.bytes())
    builder = x509.CertificateBuilder(now.issuer, now.subject, now.public_key())
    for extension in now.extensions:
        builder = builder.add_extension(extension.value, extension.critical)
    expired = (
        builder
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime(2019, 1, 1, tzinfo=UTC))
        .not_valid_after(datetime(2020, 1, 1, tzinfo=UTC))
        .sign(key, SHA256())
    )
    path.write_bytes(expired.public_bytes(Encoding.PEM))


def test_schema_when_the_ca_on_this_computer_has_expired_then_says_to_replace_it(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    save_expired_copy(company, tmp_path / CA_FILE)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    start_proxy(company.issue_cert)

    with pytest.raises(httpx.ConnectError, match="expired") as refused:
        download_schema(tmp_path)

    assert "replace it in the file that SSL_CERT_FILE names" in str(refused.value)


@pytest.mark.parametrize("content", [None, b"not in the PEM format"])
def test_schema_when_ssl_cert_file_cannot_be_used_and_no_other_ca_fits_then_says_so(
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    content: bytes | None,
) -> None:
    file = tmp_path / "ca.cer"
    if content:
        file.write_bytes(content)
    monkeypatch.setenv("SSL_CERT_FILE", str(file))
    start_proxy(trustme.CA().issue_cert)

    with pytest.raises(httpx.ConnectError) as refused:
        download_schema(tmp_path)

    assert f"SSL_CERT_FILE names {file}, which cannot be used" in str(refused.value)


def test_schema_when_another_host_is_silent_then_does_not_wait_for_it(
    company: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    connected, end = threading.Event(), threading.Event()

    def certificate_of(host: str) -> trustme.LeafCert:
        if host == "silent.example":
            connected.set()
            end.wait()
        return company.issue_cert(host)

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    start_proxy(certificate_of)

    with ThreadPoolExecutor() as pool:
        silent = pool.submit(download_json, "https://silent.example/app.json")
        try:
            assert connected.wait(20)
            download_schema(tmp_path)
            assert not silent.done()
        finally:
            end.set()


def test_trust_when_threads_need_it_at_once_then_all_get_the_same_context() -> None:
    trust = Trust()

    with ThreadPoolExecutor(8) as pool:
        contexts = pool.map(lambda _: trust.open(lambda context: context), range(8))

    assert len(set(contexts)) == 1


def contexts_of_this_system() -> list[ssl.SSLContext]:
    """Refuse each context, so that the next one is tried."""
    contexts: list[ssl.SSLContext] = []

    def refuse(context: ssl.SSLContext) -> None:
        contexts.append(context)
        refusal = ssl.SSLCertVerificationError("refused")
        refusal.verify_code, refusal.verify_message = 20, "no CA fits"
        raise RefusedError("127.0.0.1", refusal)

    with pytest.raises(UntrustedError):
        Trust().open(refuse)
    return contexts


def test_context_when_threads_share_it_then_each_connection_works(
    company: trustme.CA, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    of_server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    of_server.set_alpn_protocols(["http/1.1"])
    # macOS refuses a certificate that is valid for years
    soon = datetime.now(UTC) + timedelta(days=30)
    company.issue_cert("127.0.0.1", not_after=soon).configure_cert(of_server)

    class Connection(BaseRequestHandler):
        def handle(self) -> None:
            with contextlib.suppress(OSError):
                of_server.wrap_socket(self.request, server_side=True).close()

    class Server(ThreadingTCPServer):
        # Each thread that connects can wait here. Python 3.11 keeps 5, and not 8
        request_queue_size = 8

    def connect(shared: ssl.SSLContext) -> None:
        while time.monotonic() < end:
            with (
                socket.create_connection(("127.0.0.1", port)) as line,
                shared.wrap_socket(line, server_hostname="127.0.0.1") as inside,
            ):
                assert inside.selected_alpn_protocol() == "http/1.1"

    def set_protocols(shared: ssl.SSLContext) -> None:
        while time.monotonic() < end:
            shared.set_alpn_protocols(["http/1.1"])

    with contextlib.ExitStack() as stack:
        server = stack.enter_context(Server(("127.0.0.1", 0), Connection))
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, args=[0.01]).start()
        stack.callback(server.shutdown)
        # A change does harm only at the wrong moment of a connection. Threads that
        # change the context all the time, and take turns often, meet that moment
        stack.callback(sys.setswitchinterval, sys.getswitchinterval())
        sys.setswitchinterval(1e-5)
        pool = stack.enter_context(ThreadPoolExecutor(9))
        for context in contexts_of_this_system():
            end = time.monotonic() + 1.3
            calls = [
                pool.submit(call, context) for call in [set_protocols, *[connect] * 8]
            ]
            for call in calls:
                call.result()


@pytest.fixture
def stores_of_windows(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[bytes]]:
    """Replace what Windows says is in its stores, each a list of certificates."""
    if sys.platform != "win32":
        pytest.skip("only Windows has these stores")
    stores: dict[str, list[bytes]] = {"ROOT": [], "CA": [], "Disallowed": []}
    monkeypatch.setattr(
        ssl,
        "enum_certificates",
        lambda store: [(der, "x509_asn", True) for der in stores[store]],
    )
    return stores


def to_der(ca: trustme.CA) -> bytes:
    return ssl.PEM_cert_to_DER_cert(ca.cert_pem.bytes().decode())


def test_schema_when_windows_keeps_a_bad_certificate_then_uses_the_others(
    company: trustme.CA,
    stores_of_windows: dict[str, list[bytes]],
    start_proxy: StartProxy,
    tmp_path: Path,
) -> None:
    stores_of_windows["ROOT"] += [b"not a certificate", to_der(company)]
    start_proxy(company.issue_cert)

    download_schema(tmp_path)


def test_schema_when_windows_keeps_an_intermediate_ca_without_its_root_then_refuses_it(
    company: trustme.CA,
    stores_of_windows: dict[str, list[bytes]],
    start_proxy: StartProxy,
    tmp_path: Path,
) -> None:
    intermediate = company.create_child_ca()
    stores_of_windows["ROOT"].append(to_der(trustme.CA()))
    stores_of_windows["CA"].append(to_der(intermediate))
    start_proxy(intermediate.issue_cert)

    with pytest.raises(httpx.ConnectError, match="is not trusted"):
        download_schema(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has this store")
def test_schema_when_windows_blocks_a_ca_that_it_also_trusts_then_refuses_it(
    ca_of_the_system: trustme.CA, start_proxy: StartProxy, tmp_path: Path
) -> None:
    file = str(tmp_path / "blocked.crt")
    ca_of_the_system.cert_pem.write_to_path(file)
    sha1 = hashlib.sha1(to_der(ca_of_the_system)).hexdigest()
    with contextlib.ExitStack() as stack:
        subprocess.run(["certutil", "-addstore", "-f", "Disallowed", file], check=True)
        remove = ["certutil", "-delstore", "Disallowed", sha1]
        stack.callback(subprocess.run, remove, check=True)
        start_proxy(ca_of_the_system.issue_cert)

        with pytest.raises(httpx.ConnectError, match="is not trusted"):
            download_schema(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="elsewhere, /etc is protected")
def test_schema_when_a_user_of_windows_creates_a_folder_named_etc_then_ignores_it(
    company: trustme.CA, start_proxy: StartProxy, tmp_path: Path
) -> None:
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        pytest.skip("it writes outside of the folder for tests")
    with contextlib.ExitStack() as stack:
        folder = Path("/etc/ssl")
        folder.mkdir(parents=True)
        stack.callback(shutil.rmtree, folder)
        company.cert_pem.write_to_path(folder / "cert.pem")
        start_proxy(company.issue_cert)

        with pytest.raises(httpx.ConnectError, match="is not trusted"):
            download_schema(tmp_path)


@pytest.fixture
def ca_of_the_system(tmp_path: Path) -> Iterator[trustme.CA]:
    """Add a CA to the certificates of the operating system, and take it away again."""
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        pytest.skip("it changes what the computer trusts")
    ca = trustme.CA(organization_name="of the system")
    file = str(tmp_path / "system.crt")
    ca.cert_pem.write_to_path(file)
    sha1 = hashlib.sha1(to_der(ca)).hexdigest()
    if sys.platform == "win32":
        add = [["certutil", "-addstore", "-f", "Root", file]]
        remove = [["certutil", "-delstore", "Root", sha1]]
    elif sys.platform == "darwin":
        keychain = "/Library/Keychains/System.keychain"
        add = [["sudo", "security", "add-trusted-cert", "-d", "-k", keychain, file]]
        # Not remove-trusted-cert, which waits for somebody to enter a password
        remove = [["sudo", "security", "delete-certificate", "-Z", sha1, keychain]]
    else:
        copy = "/usr/local/share/ca-certificates/test-company.crt"
        add = [["sudo", "cp", file, copy], ["sudo", "update-ca-certificates"]]
        remove = [["sudo", "rm", copy], ["sudo", "update-ca-certificates"]]
    try:
        for command in add:
            subprocess.run(command, check=True)
        yield ca
    finally:
        for command in remove:
            subprocess.run(command, check=True)


def test_schema_when_only_the_system_trusts_the_ca_then_works(
    ca_of_the_system: trustme.CA,
    start_proxy: StartProxy,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """One test for both files, because macOS loses a CA if two are added at once."""
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "empty"))
    # As if this Python was built for another system. The one that the helper runs is not changed
    name_places_of_the_system(monkeypatch)
    # What the CA was before its company renewed it
    save_expired_copy(ca_of_the_system, tmp_path / "expired.pem")
    start_proxy(ca_of_the_system.issue_cert)

    for file in (certifi.where(), tmp_path / "expired.pem"):
        monkeypatch.setenv("SSL_CERT_FILE", str(file))
        download_schema(tmp_path)
        download_for_jyt_core(tmp_path)
