#!/usr/bin/env python3
"""Pin a new yq version and its checksums in binary_manager.py.

Usage:
    uv run .github/scripts/update_yq_pin.py v4.55.1
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from mcp_json_yaml_toml.backends import binary_manager


def pin(source: str, version: str, checksums: dict[str, str]) -> str:
    """Replace the pinned version and each bundled checksum.

    Args:
        source: Source code of binary_manager.py.
        version: Release tag to pin.
        checksums: SHA-256 checksums by release asset name.

    Returns:
        The updated source code.

    Raises:
        ValueError: If the version or a checksum is malformed.
    """
    if not re.fullmatch(r"v\d+\.\d+\.\d+", version):
        raise ValueError(f"Not a yq release tag: {version!r}")
    source = source.replace(
        f'DEFAULT_YQ_VERSION = "{binary_manager.DEFAULT_YQ_VERSION}"',
        f'DEFAULT_YQ_VERSION = "{version}"',
    )
    for asset, old_checksum in binary_manager.DEFAULT_YQ_CHECKSUMS.items():
        checksum = checksums[asset]
        if not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError(f"Invalid SHA-256 for {asset}: {checksum!r}")
        source = source.replace(old_checksum, checksum)
    return source


def main() -> None:
    """Update binary_manager.py to the version given on the command line."""
    version = sys.argv[1]
    checksums = binary_manager.fetch_checksums_from_github(version)
    path = Path(binary_manager.__file__)
    path.write_text(
        pin(path.read_text(encoding="utf-8"), version, checksums), encoding="utf-8"
    )
    print(f"Pinned yq {version} in {path}")


if __name__ == "__main__":
    main()
