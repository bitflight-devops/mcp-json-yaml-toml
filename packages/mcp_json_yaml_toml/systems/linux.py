"""Linux."""

from __future__ import annotations

from functools import partial

from mcp_json_yaml_toml.openssl import Way, read_trust

# Where distributions keep the certificates that they trust. A Python that was built for
# another one does not look there
CERTIFICATE_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu
    "/etc/pki/tls/cert.pem",  # RHEL up to 9
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Newer RHEL, Fedora
    "/etc/ssl/ca-bundle.pem",  # SUSE
    "/etc/ssl/cert.pem",  # Alpine, Arch
)


def certificate_ways() -> tuple[Way, ...]:
    """Give one, because OpenSSL can read all that Linux trusts."""
    return (Way(partial(read_trust, CERTIFICATE_FILES)),)
