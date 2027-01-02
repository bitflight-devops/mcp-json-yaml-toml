"""What OpenSSL trusts on every system: its own folders, two variables, and certifi."""

from __future__ import annotations

import contextlib
import os
import re
import ssl
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import certifi

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

# How a certificate is named that OpenSSL uses in the folder of the system. Any other file
# there can be turned off
NAME_OF_ACTIVE = re.compile(r"[0-9a-f]{8}\.[0-9]+")

# The numbers of OpenSSL for these faults
FOR_ANOTHER_HOST = frozenset({62, 64})
# Not valid yet, or expired. That can also be a CA that this computer trusts
OUTSIDE_ITS_DATES = frozenset({9, 10})


class Way(NamedTuple):
    """One way to check certificates, which can refuse what the next one accepts."""

    read: Callable[[], ssl.SSLContext]
    """Reads what the computer trusts, which takes time."""
    for_another_host: frozenset[int] = FOR_ANOTHER_HOST
    """The numbers of its refusals that mean another host."""
    outside_its_dates: frozenset[int] = OUTSIDE_ITS_DATES
    """The numbers of its refusals that mean not valid yet, or expired."""


def read_trust(
    files: Iterable[str] = (),
    *,
    stored: Iterable[bytes] = (),
    kind: type[ssl.SSLContext] = ssl.SSLContext,
) -> ssl.SSLContext:
    """Trust what OpenSSL, SSL_CERT_FILE, SSL_CERT_DIR, and certifi name, and more.

    Args:
        files: More files, which need not exist.
        stored: More certificates, in DER. One that cannot be read is left out.
        kind: The class that checks certificates.
    """
    context = kind(ssl.PROTOCOL_TLS_CLIENT)
    # A file can hold only the CA that signs, and not the root above it
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.set_default_verify_paths()
    # Before the files. Of two CAs with one name, OpenSSL takes the first for a
    # certificate that does not say which key signed it
    for certificate in stored:
        with contextlib.suppress(ssl.SSLError):
            context.load_verify_locations(cadata=certificate)
    places = ssl.get_default_verify_paths()
    # One by one, because OpenSSL itself looks into a folder only for a name that no
    # other certificate has. A company can renew its CA under the same name
    for file in [
        *map(Path, (places.openssl_cafile, *files)),
        *files_of_folders(places.openssl_capath),
    ]:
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


def files_of_folders(system_folder: str) -> list[Path]:
    """List what the system uses in its folder, and all files that SSL_CERT_DIR names."""
    files: list[Path] = []
    named = os.environ.get("SSL_CERT_DIR", "").split(os.pathsep)
    for folder in filter(None, (system_folder, *named)):
        with contextlib.suppress(OSError):
            files += [
                file
                for file in Path(folder).iterdir()
                if folder in named or NAME_OF_ACTIVE.fullmatch(file.name)
            ]
    return files
