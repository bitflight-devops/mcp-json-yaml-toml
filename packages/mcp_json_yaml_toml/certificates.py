"""Which certificates a download trusts, and what to say of one that it refuses."""

from __future__ import annotations

import contextlib
import os
import re
import ssl
import sys
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar
from urllib.request import getproxies

import certifi

if TYPE_CHECKING:
    from collections.abc import Callable

Opened = TypeVar("Opened")
# What checks certificates: a context, or a client that has one
Checking = TypeVar("Checking")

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

# The ways to check a certificate, in the order to try them. One is enough
WAYS = [ssl.SSLContext]
if sys.platform == "darwin":
    import truststore

    # Only macOS can tell what its keychains trust. It is asked last, because it
    # refuses certificates that Python accepts, such as one for five years
    WAYS.append(truststore.SSLContext)

# First in the numbers of OpenSSL, then in those of macOS. No other way to check the
# certificate, and no further CA, changes that it is for another host
FOR_ANOTHER_HOST = {62, 64, -67602}
# Not valid yet, or expired. That can also be a CA that this computer trusts
OUTSIDE_ITS_DATES = {9, 10, -67819, -67818}


class RefusedError(Exception):
    """Raised by a try that one way to check certificates refuses."""

    def __init__(self, host: str, refusal: ssl.SSLCertVerificationError) -> None:
        """Keep the host that the download wants, and what was refused on the way to it."""
        super().__init__(host, refusal)
        self.host = host
        self.refusal = refusal


class UntrustedError(Exception):
    """Raised when a certificate is not trusted. Its text says what the user can do."""


def open_with_trust(
    open_with: Callable[[Checking], Opened],
    checking: Callable[[type[ssl.SSLContext]], Checking],
) -> Opened:
    """Open a connection with the first way to check certificates that refuses none.

    Args:
        open_with: Opens the connection, or raises RefusedError.
        checking: Gives what checks certificates in one of WAYS, with its trusting_context.

    Raises:
        UntrustedError: If every way refuses a certificate.
    """
    outside_its_dates = False
    for way in WAYS:
        try:
            return open_with(checking(way))
        except RefusedError as refused:
            refusal = refused.refusal
            problem = (
                f"a certificate on the way to {refused.host} is not trusted "
                f"({refusal.verify_message})"
            )
            if refusal.verify_code in FOR_ANOTHER_HOST:
                raise UntrustedError(problem) from refusal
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
            untrusted = UntrustedError(f"{problem}. {problem_of_file()}{options}")
            untrusted.__cause__ = refusal
    raise untrusted


def find_refusal(error: BaseException) -> ssl.SSLCertVerificationError | None:
    """Find out whether a connection failed because of a certificate."""
    cause: BaseException | None = error
    # Not __cause__, which httpcore clears with "from None"
    while cause is not None and not isinstance(cause, ssl.SSLCertVerificationError):
        cause = cause.__context__
    return cause


def proxies_with_tls() -> dict[str, str]:
    """List the proxies with an https address, by the addresses that they are for.

    HTTPX and HTTPX2 check the certificate of such a proxy with a context of their own,
    unless they get a transport for it.
    """
    proxies = getproxies()
    # HTTPX then asks no proxy at all, but it does ask those that are given to it
    if "*" in [host.strip() for host in proxies.get("no", "").split(",")]:
        return {}
    return {
        f"{scheme}://": url
        for scheme, url in proxies.items()
        if scheme in {"http", "https", "all"} and url.lower().startswith("https://")
    }


def trusting_context(way: type[ssl.SSLContext]) -> ssl.SSLContext:
    """Trust the operating system, SSL_CERT_FILE, SSL_CERT_DIR, and certifi together."""
    context = way(ssl.PROTOCOL_TLS_CLIENT)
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
    context.set_alpn_protocols(["http/1.1"])
    # httpcore2, and httpcore below httpx, set it again for each connection. That frees the
    # old list, which another thread can still be reading to connect (python/cpython#141012)
    context.set_alpn_protocols = lambda alpn_protocols: None
    return context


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
