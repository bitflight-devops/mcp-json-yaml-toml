"""Windows."""

from __future__ import annotations

import contextlib
import ssl
import sys

from mcp_json_yaml_toml.openssl import Way, read_trust

# Type checkers know enum_certificates only on Windows, and skip the rest elsewhere
if sys.platform != "win32":
    raise ImportError("only for Windows")


def stored_roots() -> list[bytes]:
    """List the roots for servers, without those that Windows blocks."""
    # Not load_default_certs, which also trusts every intermediate CA that Windows keeps,
    # and on Python 3.11 stops at a certificate that it cannot read
    stored: list[tuple[bytes, str, set[str] | bool]] = []
    blocked: set[bytes] = set()
    with contextlib.suppress(PermissionError):
        blocked = {entry[0] for entry in ssl.enum_certificates("Disallowed")}
        stored = ssl.enum_certificates("ROOT")
    return [
        certificate
        for certificate, encoding, uses in stored
        if encoding == "x509_asn"
        and certificate not in blocked
        and (uses is True or (uses and ssl.Purpose.SERVER_AUTH.oid in uses))
    ]


def certificate_ways() -> tuple[Way, ...]:
    """Give one that trusts what Windows keeps in its stores."""
    # No file in /etc, because every user of the computer can create that folder
    return (Way(lambda: read_trust(stored=stored_roots())),)
