"""Downloads behind a proxy that signs every connection with a CA of its own."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from typing import TYPE_CHECKING

import certifi
import httpx
import pytest
import trustme
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, load_pem_private_key

from mcp_json_yaml_toml import downloads
from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.backends.binary_manager import download_release
from mcp_json_yaml_toml.schemas.manager import download_json

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    CertificateOf = Callable[[str], trustme.LeafCert]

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


both_downloads = pytest.mark.parametrize("download", [download_schema, download_yq])


def make_company_ca() -> trustme.CA:
    return trustme.CA(organization_name="company", organization_unit_name="proxy")


@pytest.fixture
def company(tmp_path: Path) -> trustme.CA:
    """Make the CA of a company, and save it where both variables can name it."""
    ca = make_company_ca()
    ca.cert_pem.write_to_path(tmp_path / CA_FILE)
    return ca


@pytest.fixture
def start_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[[CertificateOf], None]]:
    """Send every download through a proxy that answers in place of each host."""
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)

    def start(certificate_of: CertificateOf) -> None:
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
                body = FILES[self.path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        # Not an HTTPServer, which asks for the name of 127.0.0.1. On macOS in GitHub
        # Actions the answer takes 35 seconds
        server = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Connection))
        threading.Thread(target=server.serve_forever, args=[0.01]).start()
        stack.callback(server.shutdown)
        monkeypatch.setenv(
            "https_proxy", f"http://127.0.0.1:{server.server_address[1]}"
        )
        monkeypatch.setenv("no_proxy", "")

    with contextlib.ExitStack() as stack:
        yield start


@both_downloads
@pytest.mark.parametrize(
    ("variable", "name"), [("SSL_CERT_FILE", CA_FILE), ("SSL_CERT_DIR", "")]
)
def test_download_when_a_variable_names_the_ca_of_the_proxy_then_works(
    company: trustme.CA,
    start_proxy: Callable[[CertificateOf], None],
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
    start_proxy: Callable[[CertificateOf], None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """OpenSSL looks into a folder only for a name that it does not know yet."""
    older = make_company_ca()
    older.cert_pem.write_to_path(tmp_path / "system.pem")
    monkeypatch.setattr(downloads, "SYSTEM_FILES", [str(tmp_path / "system.pem")])
    folder = tmp_path / "folder"
    folder.mkdir()
    company.cert_pem.write_to_path(folder / CA_FILE)
    monkeypatch.setenv("SSL_CERT_DIR", str(folder))
    signers = {"older.example": older, "newer.example": company}
    start_proxy(lambda host: signers[host].issue_cert(host))

    for host in signers:
        assert download_json(f"https://{host}/app.json") == SCHEMA


@both_downloads
def test_download_when_ssl_cert_file_names_a_missing_file_then_uses_the_rest(
    company: trustme.CA,
    start_proxy: Callable[[CertificateOf], None],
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
    start_proxy: Callable[[CertificateOf], None],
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
    start_proxy: Callable[[CertificateOf], None],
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
    start_proxy: Callable[[CertificateOf], None],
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
    start_proxy: Callable[[CertificateOf], None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(downloads, "SYSTEM_FILES", [str(tmp_path / CA_FILE)])
    monkeypatch.setenv("SSL_CERT_FILE", certifi.where())
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "empty"))
    start_proxy(company.issue_cert)

    download_schema(tmp_path)


def test_schema_when_the_certificate_names_no_keys_then_works(
    company: trustme.CA,
    start_proxy: Callable[[CertificateOf], None],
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


@both_downloads
@pytest.mark.parametrize("fault", ["signed by a stranger", "for another host"])
def test_download_when_a_certificate_is_not_right_then_refuses_it_and_names_the_options(
    company: trustme.CA,
    start_proxy: Callable[[CertificateOf], None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fault: str,
    download: Callable[[Path], None],
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / CA_FILE))
    if fault == "for another host":
        start_proxy(lambda _: company.issue_cert("other.example"))
    else:
        start_proxy(trustme.CA().issue_cert)

    with pytest.raises((httpx.ConnectError, YQError)) as refused:
        download(tmp_path)

    message = str(refused.value)
    assert "a certificate on the way to " in message
    assert "to the certificates of the operating system" in message
    assert "SSL_CERT_FILE set to a PEM file" in message


@pytest.mark.parametrize("content", [None, b"not in the PEM format"])
def test_schema_when_ssl_cert_file_cannot_be_used_and_no_other_ca_fits_then_says_so(
    start_proxy: Callable[[CertificateOf], None],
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
    start_proxy: Callable[[CertificateOf], None],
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
        connected.wait()
        download_schema(tmp_path)
        assert not silent.done()
        end.set()


@pytest.fixture
def stores_of_windows(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[bytes]]:
    """Replace what Windows says is in its stores, each a list of certificates."""
    if sys.platform != "win32":
        pytest.skip("only Windows has these stores")
    stores: dict[str, list[bytes]] = {"ROOT": [], "CA": []}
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
    start_proxy: Callable[[CertificateOf], None],
    tmp_path: Path,
) -> None:
    stores_of_windows["ROOT"] += [b"not a certificate", to_der(company)]
    start_proxy(company.issue_cert)

    download_schema(tmp_path)


def test_schema_when_windows_keeps_an_intermediate_ca_without_its_root_then_refuses_it(
    company: trustme.CA,
    stores_of_windows: dict[str, list[bytes]],
    start_proxy: Callable[[CertificateOf], None],
    tmp_path: Path,
) -> None:
    intermediate = company.create_child_ca()
    stores_of_windows["ROOT"].append(to_der(trustme.CA()))
    stores_of_windows["CA"].append(to_der(intermediate))
    start_proxy(intermediate.issue_cert)

    with pytest.raises(httpx.ConnectError, match="is not trusted"):
        download_schema(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="elsewhere, /etc is protected")
def test_schema_when_a_user_of_windows_creates_a_folder_named_etc_then_ignores_it(
    company: trustme.CA, start_proxy: Callable[[CertificateOf], None], tmp_path: Path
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


def test_schema_when_the_system_trusts_the_ca_and_the_variables_do_not_then_works(
    ca_of_the_system: trustme.CA,
    start_proxy: Callable[[CertificateOf], None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("SSL_CERT_FILE", certifi.where())
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "empty"))
    start_proxy(ca_of_the_system.issue_cert)

    download_schema(tmp_path)
