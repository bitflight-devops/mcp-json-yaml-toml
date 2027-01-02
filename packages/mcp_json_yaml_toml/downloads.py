"""The one way in which the server opens a download."""

from __future__ import annotations

import contextlib
import ssl
from typing import TYPE_CHECKING
from urllib.request import getproxies

import httpx

from mcp_json_yaml_toml.certificates import (
    RefusedError,
    UntrustedError,
    open_with_trust,
    trusting_contexts,
)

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
    with contextlib.ExitStack() as stack:

        def open_with(context: ssl.SSLContext) -> httpx.Response:
            client = httpx.Client(
                timeout=timeout,
                follow_redirects=True,
                verify=context,
                mounts=proxies_with_tls(context),
            )
            request = stack.enter_context(client).stream("GET", url, headers=headers)
            try:
                return stack.enter_context(request)
            except httpx.ConnectError as error:
                refusal = find_refusal(error)
                if refusal is None:
                    raise
                raise RefusedError(error.request.url.host, refusal) from error

        try:
            answer = open_with_trust(open_with, trusting_contexts())
        except UntrustedError as error:
            raise UntrustedCertificateError(str(error)) from error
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


def find_refusal(error: httpx.ConnectError) -> ssl.SSLCertVerificationError | None:
    """Find out whether a connection failed because of a certificate."""
    cause: BaseException | None = error
    # Not __cause__, which httpcore clears with "from None"
    while cause is not None and not isinstance(cause, ssl.SSLCertVerificationError):
        cause = cause.__context__
    return cause
