"""Which certificates a download trusts, and what to say of one that it refuses.

How they are checked on each operating system is in ``systems``.
"""

from __future__ import annotations

import os
import ssl
import threading
from typing import TYPE_CHECKING, TypeVar
from urllib.request import getproxies

from mcp_json_yaml_toml.systems.current import system

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_json_yaml_toml.openssl import Way

Opened = TypeVar("Opened")


class RefusedError(Exception):
    """Raised by a try whose context refuses a certificate."""

    def __init__(self, host: str, refusal: ssl.SSLCertVerificationError) -> None:
        """Keep the host that the download wants, and what was refused on the way to it."""
        super().__init__(host, refusal)
        self.host = host
        self.refusal = refusal


class UntrustedError(Exception):
    """Raised when a certificate is not trusted. Its text says what the user can do."""


class Trust:
    """What this computer trusts: its system, SSL_CERT_FILE, SSL_CERT_DIR, and certifi.

    It is read when the first connection needs it, and then kept. Threads can share it.
    """

    def __init__(self) -> None:
        """Read nothing yet."""
        self.lock = threading.Lock()
        self.ways = system.certificate_ways()
        self.contexts: dict[Way, ssl.SSLContext] = {}

    def open(self, connect: Callable[[ssl.SSLContext], Opened]) -> Opened:
        """Open a connection that trusts what this computer trusts.

        Args:
            connect: Connects with a context, or raises RefusedError. It can be called
                again with another context. Each call of open gives the same contexts.

        Raises:
            UntrustedError: If no context accepts the certificate.
        """
        outside_its_dates = False
        for way in self.ways:
            try:
                return connect(self.context(way))
            except RefusedError as refused:
                refusal = refused.refusal
                problem = (
                    f"a certificate on the way to {refused.host} is not trusted "
                    f"({refusal.verify_message})"
                )
                if refusal.verify_code in way.for_another_host:
                    # No other way, and no further CA, changes that
                    raise UntrustedError(problem) from refusal
                if refusal.verify_code in way.outside_its_dates:
                    outside_its_dates = True
                    options = (
                        "If that is not the certificate of the host but a CA that this "
                        "computer trusts, replace it in the file that SSL_CERT_FILE "
                        "names, or in the certificates of the operating system"
                    )
                elif outside_its_dates:
                    # Another way can name another fault of the same certificate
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

    def context(self, way: Way) -> ssl.SSLContext:
        """Give the context of a way, which is read only once."""
        with self.lock:
            if way not in self.contexts:
                self.contexts[way] = way.read()
            return self.contexts[way]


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
