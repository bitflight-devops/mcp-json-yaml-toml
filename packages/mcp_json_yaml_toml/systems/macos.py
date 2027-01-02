"""macOS."""

from __future__ import annotations

from functools import partial

import truststore

from mcp_json_yaml_toml.openssl import Way, read_trust

# All of them, because nix-darwin keeps its certificates where Debian does
from mcp_json_yaml_toml.systems.linux import CERTIFICATE_FILES


def certificate_ways() -> tuple[Way, ...]:
    """Give OpenSSL, and then macOS itself."""
    return (
        Way(partial(read_trust, CERTIFICATE_FILES)),
        # Only macOS can tell what its keychains trust. Last, because it refuses
        # certificates that OpenSSL accepts, such as one for five years. The numbers are
        # errSecHostNameMismatch, errSecCertificateNotValidYet, and errSecCertificateExpired
        Way(
            partial(read_trust, CERTIFICATE_FILES, kind=truststore.SSLContext),
            for_another_host=frozenset({-67602}),
            outside_its_dates=frozenset({-67819, -67818}),
        ),
    )
