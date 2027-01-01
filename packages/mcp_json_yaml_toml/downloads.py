"""The one way in which the server opens a download."""

from __future__ import annotations

import contextlib
import os
import ssl
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import certifi
import httpx

if sys.platform == "darwin":
    import truststore

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator, Mapping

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
    with contextlib.ExitStack() as stack:
        for context in trusting_contexts():
            request = httpx.stream(
                "GET",
                url,
                headers=headers,
                timeout=timeout,
                follow_redirects=True,
                verify=context,
            )
            try:
                answer = stack.enter_context(request)
                break
            except httpx.ConnectError as error:
                refusal = find_refusal(error)
                if refusal is None:
                    raise
                refused = UntrustedCertificateError(
                    f"a certificate on the way to {error.request.url.host} is not "
                    f"trusted ({refusal.verify_message}). {problem_of_file()}If a proxy "
                    "signs the connections of this computer, add its CA certificate to "
                    "the certificates of the operating system, or start the server with "
                    "SSL_CERT_FILE set to a PEM file that holds it",
                    request=error.request,
                )
                refused.__cause__ = error
        else:
            raise refused
        yield answer


def trusting_contexts() -> Iterator[ssl.SSLContext]:
    """Trust the operating system, SSL_CERT_FILE, SSL_CERT_DIR, and certifi together.

    Yields:
        Each way to check a certificate. One that accepts it is enough.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    add_certificates(context)
    yield context
    if sys.platform == "darwin":
        # Only macOS can tell what its keychains trust. It is asked last, because it
        # refuses certificates that Python accepts, such as one for five years
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        add_certificates(context)
        yield context


def add_certificates(context: ssl.SSLContext) -> None:
    """Add every certificate that can be read, whichever source it is in."""
    # A file can hold only the CA that signs, and not the root above it
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.set_default_verify_paths()
    if sys.platform == "win32":
        # Not load_default_certs, which also trusts every intermediate CA that Windows
        # keeps, and on Python 3.11 stops at a certificate that it cannot read
        stored: list[tuple[bytes, str, set[str] | bool]] = []
        with contextlib.suppress(PermissionError):
            stored = ssl.enum_certificates("ROOT")
        for certificate, encoding, uses in stored:
            if encoding == "x509_asn" and (
                uses is True or (uses and ssl.Purpose.SERVER_AUTH.oid in uses)
            ):
                with contextlib.suppress(ssl.SSLError):
                    context.load_verify_locations(cadata=certificate)
    # Where OpenSSL looks if no variable names another folder
    folder = ssl.get_default_verify_paths().openssl_capath
    context.load_verify_locations(capath=folder)
    # One by one, because OpenSSL itself looks into a folder only for a name that no
    # other certificate has. A company can renew its CA under the same name
    for file in [*SYSTEM_FILES, *files_of_folders()]:
        with contextlib.suppress(OSError):
            context.load_verify_locations(file)
    context.load_verify_locations(certifi.where())


def files_of_folders() -> list[Path]:
    """List the files in the folders that SSL_CERT_DIR names."""
    files: list[Path] = []
    for folder in os.environ.get("SSL_CERT_DIR", "").split(os.pathsep):
        if folder:
            with contextlib.suppress(OSError):
                files.extend(Path(folder).iterdir())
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
