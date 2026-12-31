"""The one way in which the server opens a download."""

from __future__ import annotations

import contextlib
import os
import ssl
from pathlib import Path
from typing import TYPE_CHECKING

import certifi
import httpx
import truststore

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping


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
    try:
        with httpx.stream(
            "GET",
            url,
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
            verify=trusted_certificates(),
        ) as answer:
            yield answer
    except httpx.ConnectError as error:
        cause: BaseException | None = error
        # Not __cause__, which httpcore clears with "from None"
        while cause is not None and not isinstance(cause, ssl.SSLCertVerificationError):
            cause = cause.__context__
        if cause is None:
            raise
        file = os.environ.get("SSL_CERT_FILE")
        missing = ""
        if file and not Path(file).exists():
            missing = f"SSL_CERT_FILE names {file}, which does not exist. "
        raise UntrustedCertificateError(
            f"the certificate of {error.request.url.host} is not trusted "
            f"({cause.verify_message}). {missing}If a proxy signs the connections of "
            "this computer, add its CA certificate to the certificates of the operating "
            "system, or start the server with SSL_CERT_FILE set to a PEM file that "
            "holds it",
            request=error.request,
        ) from error


def trusted_certificates() -> ssl.SSLContext:
    """Trust the operating system, SSL_CERT_FILE, SSL_CERT_DIR, and certifi together.

    Each download needs a context of its own. With a shared one, truststore lets a
    download start only after the handshake of the one before it.
    """
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # A file can hold only the CA that signs, and not the root above it
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    # The two variables, which truststore reads only on Linux
    context.set_default_verify_paths()
    # Where a Linux system keeps its own, which a variable makes OpenSSL leave out
    system = ssl.get_default_verify_paths()
    context.load_verify_locations(capath=system.openssl_capath)
    with contextlib.suppress(OSError):  # Some systems have only the folder
        context.load_verify_locations(system.openssl_cafile)
    # A small container has no certificates
    context.load_verify_locations(certifi.where())
    return context
