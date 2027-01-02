"""The one way in which the server opens a download."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import httpx

from mcp_json_yaml_toml.certificates import (
    RefusedError,
    UntrustedError,
    find_refusal,
    open_with_trust,
    proxies_with_tls,
    trusting_context,
)

if TYPE_CHECKING:
    import ssl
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
                mounts={
                    addresses: httpx.HTTPTransport(
                        verify=context, proxy=httpx.Proxy(proxy, ssl_context=context)
                    )
                    for addresses, proxy in proxies_with_tls().items()
                },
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
            answer = open_with_trust(open_with, trusting_context)
        except UntrustedError as error:
            raise UntrustedCertificateError(str(error)) from error
        yield answer
