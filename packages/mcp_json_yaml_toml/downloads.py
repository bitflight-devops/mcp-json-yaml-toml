"""The one way in which the server opens a download."""

from __future__ import annotations

import contextlib
import os
import re
import ssl
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.request import getproxies

import certifi
import httpx

if sys.platform == "darwin":
    import truststore

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator, Mapping

# Where OpenSSL looks if no variable names another folder
SYSTEM_FOLDER = ssl.get_default_verify_paths().openssl_capath
# How a certificate is named that it uses there. Any other file can be turned off
NAME_OF_ACTIVE = re.compile(r"[0-9a-f]{8}\.[0-9]+")
# Where Linux systems keep the certificates that they trust. A Python that was built for
# another system does not look there
SYSTEM_FILES = (
    ssl.get_default_verify_paths().openssl_cafile,
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu
    "/etc/pki/tls/cert.pem",  # RHEL up to 9
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Newer RHEL, Fedora
    "/etc/ssl/ca-bundle.pem",  # SUSE
    "/etc/ssl/cert.pem",  # Alpine, Arch
)
if sys.platform == "win32":
    # There, /etc is a folder that every user of the computer can create
    SYSTEM_FILES = ()

# How long the certificates count that were read last. Reading them takes a tenth of a
# second, and a schema can link to hundreds of others
KEEP_SECONDS = 60
# Downloads start side by side, and one of them reads the certificates for all
certificates_lock = threading.Lock()

# First in the numbers of OpenSSL, then in those of macOS. No other way to check the
# certificate, and no further CA, changes that it is for another host
FOR_ANOTHER_HOST = {62, 64, -67602}
# Not valid yet, or expired. That can also be a CA that this computer trusts
OUTSIDE_ITS_DATES = {9, 10, -67819, -67818}


class UntrustedCertificateError(httpx.ConnectError):
    """Raised when a certificate is not trusted. Its text says what the user can do."""


@contextlib.contextmanager
def open_download(
    url: str, *, timeout: float, headers: Mapping[str, str] | None = None
) -> Generator[httpx.Response]:
    """Request a URL and follow its redirects.

    Yields:
        The answer, before its body arrives.

    Raises:
        UntrustedCertificateError: If the certificate of a host on the way is not trusted.
        httpx.RequestError: If there is no answer for another reason.
    """
    outside_its_dates = False
    with contextlib.ExitStack() as stack:
        for context in trusting_contexts():
            client = httpx.Client(
                timeout=timeout,
                follow_redirects=True,
                verify=context,
                mounts=proxies_with_tls(context),
            )
            request = stack.enter_context(client).stream("GET", url, headers=headers)
            try:
                answer = stack.enter_context(request)
                break
            except httpx.ConnectError as error:
                refusal = find_refusal(error)
                if refusal is None:
                    raise
                problem = (
                    f"a certificate on the way to {error.request.url.host} is not "
                    f"trusted ({refusal.verify_message})"
                )
                if refusal.verify_code in FOR_ANOTHER_HOST:
                    raise UntrustedCertificateError(
                        problem, request=error.request
                    ) from error
                if refusal.verify_code in OUTSIDE_ITS_DATES:
                    outside_its_dates = True
                    options = (
                        "If that is not the certificate of the host but a CA that this "
                        "computer trusts, replace it in the file that SSL_CERT_FILE "
                        "names, or in the certificates of the operating system"
                    )
                elif outside_its_dates:
                    # macOS can name another fault of the same certificate
                    continue
                else:
                    options = (
                        "If a proxy signs the connections of this computer, add its CA "
                        "certificate to the certificates of the operating system, or "
                        "start the server with SSL_CERT_FILE set to a PEM file that "
                        "holds it"
                    )
                refused = UntrustedCertificateError(
                    f"{problem}. {problem_of_file()}{options}", request=error.request
                )
                refused.__cause__ = error
        else:
            raise refused
        yield answer


def proxies_with_tls(context: ssl.SSLContext) -> dict[str, httpx.HTTPTransport]:
    """Connect to each proxy with an https address in the way that hosts are checked.

    HTTPX checks the certificate of such a proxy with a context of its own.
    """
    proxies = getproxies()
    # HTTPX then asks no proxy at all, but it does ask those that are given here
    if "*" in [host.strip() for host in proxies.get("no", "").split(",")]:
        return {}
    return {
        f"{scheme}://": httpx.HTTPTransport(
            verify=context, proxy=httpx.Proxy(url, ssl_context=context)
        )
        for scheme, url in proxies.items()
        if scheme in {"http", "https", "all"} and url.lower().startswith("https://")
    }


def trusting_contexts() -> Iterator[ssl.SSLContext]:
    """Trust the operating system, SSL_CERT_FILE, SSL_CERT_DIR, and certifi together.

    Yields:
        Each way to check a certificate. One is enough, if it accepts every host of the
        download.
    """
    with certificates_lock:
        context = shared_context(int(time.monotonic() // KEEP_SECONDS))
    yield context
    if sys.platform == "darwin":
        # Only macOS can tell what its keychains trust. It is asked last, because it
        # refuses certificates that Python accepts, such as one for five years
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        add_certificates(context)
        yield context


@lru_cache(maxsize=1)
def shared_context(period: int) -> ssl.SSLContext:
    """Trust what this computer trusts in a period of time."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    add_certificates(context)
    return context


def add_certificates(context: ssl.SSLContext) -> None:
    """Add every certificate that can be read, whichever source it is in."""
    # A file can hold only the CA that signs, and not the root above it
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.set_default_verify_paths()
    if sys.platform == "win32":
        # Not load_default_certs, which also trusts every intermediate CA that Windows
        # keeps, and on Python 3.11 stops at a certificate that it cannot read
        stored: list[tuple[bytes, str, set[str] | bool]] = []
        blocked: set[bytes] = set()
        with contextlib.suppress(PermissionError):
            blocked = {entry[0] for entry in ssl.enum_certificates("Disallowed")}
            stored = ssl.enum_certificates("ROOT")
        for certificate, encoding, uses in stored:
            if (
                encoding == "x509_asn"
                and certificate not in blocked
                and (uses is True or (uses and ssl.Purpose.SERVER_AUTH.oid in uses))
            ):
                with contextlib.suppress(ssl.SSLError):
                    context.load_verify_locations(cadata=certificate)
    # One by one, because OpenSSL itself looks into a folder only for a name that no
    # other certificate has. A company can renew its CA under the same name
    for file in [*map(Path, SYSTEM_FILES), *files_of_folders()]:
        with contextlib.suppress(OSError):
            # A pipe would wait for somebody to write to it
            if file.is_file():
                context.load_verify_locations(file)
    context.load_verify_locations(certifi.where())


def files_of_folders() -> list[Path]:
    """List what the system uses in its folder, and all files that SSL_CERT_DIR names."""
    files: list[Path] = []
    named = os.environ.get("SSL_CERT_DIR", "").split(os.pathsep)
    for folder in filter(None, (SYSTEM_FOLDER, *named)):
        with contextlib.suppress(OSError):
            files += [
                file
                for file in Path(folder).iterdir()
                if folder in named or NAME_OF_ACTIVE.fullmatch(file.name)
            ]
    return files


def find_refusal(error: httpx.ConnectError) -> ssl.SSLCertVerificationError | None:
    """Find out whether a connection failed because of a certificate."""
    cause: BaseException | None = error
    # Not __cause__, which httpcore clears with "from None"
    while cause is not None and not isinstance(cause, ssl.SSLCertVerificationError):
        cause = cause.__context__
    return cause


def problem_of_file() -> str:
    """Say why SSL_CERT_FILE adds no certificate, because OpenSSL passes over it."""
    file = os.environ.get("SSL_CERT_FILE")
    if not file:
        return ""
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(file)
    except OSError as error:
        return f"SSL_CERT_FILE names {file}, which cannot be used ({error.strerror}). "
    return ""
