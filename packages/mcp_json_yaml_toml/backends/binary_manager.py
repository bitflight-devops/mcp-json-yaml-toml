"""Binary lifecycle management for yq.

Handles platform-specific binary discovery, downloading, verification,
version management, and caching. Decoupled from query execution (ARCH-03).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import platform
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import portalocker

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError, YQError

if TYPE_CHECKING:
    from collections.abc import Generator

GITHUB_REPO = "mikefarah/yq"

CHECKSUM_MIN_FIELDS = 19
CHECKSUM_SHA256_INDEX = 18

# Pinned to a tested release for reproducibility. YQ_VERSION overrides it.
DEFAULT_YQ_VERSION = "v4.55.1"

DEFAULT_YQ_CHECKSUMS: dict[str, str] = {
    "yq_darwin_amd64": "112156510d0b78a31ed1a6dc7277bf6c7e7b8914a5792e6df3864614e2947a4d",
    "yq_darwin_arm64": "62907c8dd0e5b1679716271c7f9b1e21f09678f0a2d3b02cbad27d86b3189c13",
    "yq_linux_amd64": "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9",
    "yq_linux_arm64": "69d0349df0e6b6bcedc7261d4672c09169505fbbbce277e4a20dcec8ee7580e9",
    "yq_windows_amd64.exe": "a9d709afb70d6ac5dc1a4e710560158c856b62041ca2759aa7fdb2b1f8929878",
    "yq_windows_arm64.exe": "61df85a6fb61fbd44fd3f73032463ebbdbe9ba630e46ab46bd0820b82ef6d1a7",
}

logger = logging.getLogger(__name__)

PACKAGE_BINARIES = Path(__file__).parent.parent / "binaries"

download_lock = threading.Lock()

# Enough for 15 MB at 500 kbit/s
DOWNLOAD_WAIT_SECONDS = 300


def requested_version() -> str | None:
    """Return the release tag that YQ_VERSION names, or None if it is not set."""
    version = os.environ.get("YQ_VERSION", "").strip()
    return f"v{version.removeprefix('v')}" if version else None


def get_yq_version() -> str:
    """Get the yq version to download.

    Defaults to a tested version rather than the latest, for reproducibility.

    Returns:
        Version string (e.g., "v4.52.2")
    """
    return requested_version() or DEFAULT_YQ_VERSION


def find_downloaded(locations: list[Path]) -> Path | None:
    """Return the first location that holds a file.

    Path.exists raises PermissionError in a home that the user cannot read, on
    Python versions before 3.14. os.access returns False.
    """
    return next((path for path in locations if os.access(path, os.F_OK)), None)


def _get_download_headers() -> dict[str, str]:
    """Get HTTP headers for GitHub release downloads.

    Returns minimal headers needed for downloading release assets from GitHub CDN.
    Note: Since we download from the releases CDN (not the API), authentication
    is generally not required. However, we include the token if available for:
    - GitHub Enterprise environments that require auth
    - Private repository forks
    - Corporate proxy/firewall environments
    """
    headers = {"User-Agent": "mcp-json-yaml-toml/1.0"}

    github_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    return headers


def _download_file(url: str) -> bytes:
    headers = _get_download_headers()

    try:
        with httpx.Client(timeout=60.0) as client:
            response = client.get(url, headers=headers, follow_redirects=True)
            response.raise_for_status()
            return response.content
    except httpx.HTTPStatusError as e:
        raise YQError(f"Failed to download {url}: HTTP {e.response.status_code}") from e
    except httpx.RequestError as e:
        raise YQError(f"Network error downloading {url}: {e}") from e


def _get_checksums(version: str) -> dict[str, str]:
    """Get SHA256 checksums for yq binaries.

    For the default pinned version, returns bundled checksums (no network request).
    For custom versions (via YQ_VERSION env var), downloads checksums from GitHub.

    Args:
        version: The release version tag (e.g., "v4.52.2")

    Returns:
        Dictionary mapping binary names to their SHA256 checksums

    Raises:
        YQError: If checksums cannot be obtained (network error for custom versions)
    """
    if version == DEFAULT_YQ_VERSION:
        return DEFAULT_YQ_CHECKSUMS

    return fetch_checksums_from_github(version)


def fetch_checksums_from_github(version: str) -> dict[str, str]:
    """Download and parse checksums file from GitHub releases.

    Used for custom versions (YQ_VERSION env var) and by the weekly pin update.
    The default pinned version uses bundled checksums instead.

    Args:
        version: The release version tag (e.g., "v4.50.1")

    Returns:
        Dictionary mapping binary names to their SHA256 checksums

    Raises:
        YQError: If checksums file cannot be downloaded or parsed
    """
    url = f"https://github.com/{GITHUB_REPO}/releases/download/{version}/checksums"
    headers = _get_download_headers()

    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.get(url, headers=headers, follow_redirects=True)
            response.raise_for_status()
            content = response.text
    except httpx.HTTPStatusError as e:
        raise YQError(
            f"Failed to download checksums for {version}: HTTP {e.response.status_code}"
        ) from e
    except httpx.RequestError as e:
        raise YQError(f"Network error downloading checksums for {version}: {e}") from e

    checksums: dict[str, str] = {}
    for line in content.strip().split("\n"):
        parts = line.split()
        if len(parts) >= CHECKSUM_MIN_FIELDS:
            binary_name = parts[0]
            sha256_hash = parts[CHECKSUM_SHA256_INDEX]
            checksums[binary_name] = sha256_hash

    return checksums


def download_release(asset: str, version: str) -> bytes:
    """Download a yq release asset and verify its checksum.

    Args:
        asset: GitHub release asset name (e.g., "yq_linux_amd64")
        version: Release version tag (e.g., "v4.48.2")

    Raises:
        YQError: If download or verification fails
    """
    logger.info("Downloading yq %s for your platform...", version)
    checksums = _get_checksums(version)
    if asset not in checksums:
        raise YQError(f"No checksum found for {asset}")

    content = _download_file(
        f"https://github.com/{GITHUB_REPO}/releases/download/{version}/{asset}"
    )
    if hashlib.sha256(content).hexdigest() != checksums[asset]:
        raise YQError(f"Checksum verification failed for {asset}")
    return content


@contextlib.contextmanager
def only_downloader(locations: list[Path]) -> Generator[None]:
    """Wait until no other server downloads yq, and make others wait meanwhile.

    The wait only saves downloads. If a file system has no locks, or a download takes
    too long, this server goes on without one, because save_binary is safe anyway.
    """
    for path in locations:
        lock_file = path.with_name(f"{path.name}.lock")
        lock = portalocker.Lock(lock_file, timeout=DOWNLOAD_WAIT_SECONDS)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            lock.acquire()
        except (OSError, portalocker.exceptions.BaseLockException) as e:
            logger.debug("Could not lock %s: %s", lock_file, e)
            continue
        try:
            yield
        finally:
            lock.release()
            # Windows keeps the file while another server waits, and that one deletes it
            with contextlib.suppress(OSError):
                lock_file.unlink()
        return
    yield


def save_binary(content: bytes, locations: list[Path]) -> Path:
    """Save yq to the first location that can be written.

    Each server writes a file of its own, so if two download at the same time, the
    last one to finish replaces the other's identical copy.

    Raises:
        YQError: If no location can be written
    """
    errors = []
    for path in locations:
        temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(content)
            temporary.chmod(0o755)
            temporary.replace(path)
        except OSError as e:
            errors.append(f"Could not save yq to {path}: {e}")
            with contextlib.suppress(OSError):
                temporary.unlink()
        # Windows refuses to replace the copy that another server runs, so use that one
        if find_downloaded([path]):
            return path
    raise YQError("\n".join(errors))


def _get_yq_version_string(yq_path: Path) -> str | None:
    """Get the version string from a yq binary.

    Returns:
        Version string (e.g., "v4.52.2") if mikefarah/yq, None otherwise
    """
    try:
        result = subprocess.run(
            [str(yq_path), "--version"], capture_output=True, check=False, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired, subprocess.SubprocessError):
        return None
    else:
        if result.returncode != 0:
            return None
        version_output = result.stdout.decode("utf-8", errors="replace")
        # mikefarah/yq outputs: "yq (https://github.com/mikefarah/yq/) version v4.x.x"
        if "mikefarah/yq" not in version_output:
            return None
        match = re.search(r"version\s+(v\S+)", version_output)
        if match:
            return match.group(1)
        return None


def _parse_version(version_str: str) -> tuple[int, ...]:
    """Parse a version string like 'v4.52.2' into comparable tuple.

    Args:
        version_str: Version string (with or without 'v' prefix)

    Returns:
        Tuple of integers for comparison (e.g., (4, 52, 2))
    """
    version = version_str.lstrip("v")
    parts = []
    for part in version.split("."):
        # Handle pre-release suffixes like "4.52.2-rc1"
        num_part = part.split("-")[0]
        if num_part.isdigit():
            parts.append(int(num_part))
    return tuple(parts)


def _version_meets_minimum(system_version: str, minimum_version: str) -> bool:
    """Check if system version meets the minimum required version.

    Args:
        system_version: Version string of system yq (e.g., "v4.53.0")
        minimum_version: Minimum required version (e.g., "v4.52.2")
    """
    try:
        system_parts = _parse_version(system_version)
        minimum_parts = _parse_version(minimum_version)
    except (ValueError, IndexError):
        return False
    else:
        return system_parts >= minimum_parts


def _find_system_yq() -> Path | None:
    """Find yq binary installed via system package manager with compatible version.

    Checks if yq is available in the system PATH (e.g., installed via
    homebrew, apt, chocolatey, or go install). Only returns the path if:
    1. It's the mikefarah/yq (Go-based) version, not the Python yq wrapper
    2. It is the version that YQ_VERSION names or, if that is not set, at least
       DEFAULT_YQ_VERSION, because older ones lack features that the server needs

    Returns:
        Path to system yq binary if found with compatible version, None otherwise
    """
    yq_path = shutil.which("yq")
    if yq_path:
        path = Path(yq_path)
        system_version = _get_yq_version_string(path)
        if system_version is None:
            logger.warning(
                "Found yq at %s but it's not mikefarah/yq (Go version). "
                "Install the correct yq: brew install yq | choco install yq | snap install yq",
                yq_path,
            )
            return None

        requested = requested_version()
        if requested:
            usable = system_version == requested
            needed = requested
        else:
            usable = _version_meets_minimum(system_version, DEFAULT_YQ_VERSION)
            needed = f">= {DEFAULT_YQ_VERSION}"
        if usable:
            return path

        logger.warning(
            "Found yq %s at %s but need %s. Will download yq %s instead.",
            system_version,
            yq_path,
            needed,
            get_yq_version(),
        )
    return None


def _get_platform_binary_info(system: str, arch: str, version: str) -> tuple[str, str]:
    """Get platform-specific binary naming information.

    Args:
        system: Operating system (linux, darwin, windows)
        arch: Architecture (amd64, arm64)
        version: yq version string (e.g., v4.52.2)

    Returns:
        Tuple of (binary_name, github_name)

    Raises:
        YQBinaryNotFoundError: If the platform is not supported
    """
    if system not in {"linux", "darwin", "windows"}:
        raise YQBinaryNotFoundError(
            f"Unsupported operating system: {system}. "
            f"Supported systems: Linux, Darwin (macOS), Windows"
        )
    extension = ".exe" if system == "windows" else ""
    return (
        f"yq-{system}-{arch}-{version}{extension}",
        f"yq_{system}_{arch}{extension}",
    )


def get_yq_binary_path() -> Path:
    """Get the path to the yq binary.

    Resolution order:
    1. YQ_BINARY_PATH env var (explicit user override)
    2. Cached versioned binary (~/.local/bin/yq-{platform}-{arch}-{version})
    3. System PATH lookup (yq from homebrew/apt/chocolatey)
    4. Auto-download from GitHub releases CDN

    Returns:
        Path to the yq binary executable

    Raises:
        YQBinaryNotFoundError: If the binary cannot be found or downloaded
    """
    custom_path = os.environ.get("YQ_BINARY_PATH", "").strip()
    if custom_path:
        custom_binary = Path(custom_path).expanduser()
        if custom_binary.exists() and custom_binary.is_file():
            return custom_binary
        raise YQBinaryNotFoundError(
            f"YQ_BINARY_PATH set to '{custom_path}' but file does not exist"
        )

    system = platform.system().lower()
    machine = platform.machine().lower()

    if machine in {"x86_64", "amd64"}:
        arch = "amd64"
    elif machine in {"arm64", "aarch64"}:
        arch = "arm64"
    else:
        raise YQBinaryNotFoundError(
            f"Unsupported architecture: {machine}. Supported architectures: x86_64/amd64, arm64/aarch64"
        )

    version = get_yq_version()

    binary_name, github_name = _get_platform_binary_info(system, arch, version)

    locations = [
        Path.home() / ".local" / "bin" / binary_name,
        PACKAGE_BINARIES / binary_name,
    ]
    if downloaded := find_downloaded(locations):
        return downloaded

    system_yq = _find_system_yq()
    if system_yq:
        logger.info("Using system-installed yq at: %s", system_yq)
        return system_yq

    logger.info("yq binary not found for %s/%s", system, arch)
    logger.info("Attempting to auto-download from GitHub releases...")
    logger.info("Tip: Install yq via package manager to avoid downloads:")
    logger.info(
        "  macOS: brew install yq | Windows: choco install yq | Linux: snap install yq"
    )

    with download_lock, only_downloader(locations):
        if downloaded := find_downloaded(locations):
            return downloaded
        try:
            binary = save_binary(download_release(github_name, version), locations)
        except YQError as e:
            raise YQBinaryNotFoundError(
                f"yq binary not found for {system}/{arch} and auto-download failed: {e}"
            ) from e
    logger.info("Auto-download successful. Binary stored at: %s", binary)
    return binary


def validate_yq_binary() -> tuple[bool, str]:
    """Validate that the yq binary exists and is executable.

    Returns:
        Tuple of (is_valid, message) where message describes the result
    """
    try:
        binary_path = get_yq_binary_path()

        if not binary_path.exists():
            return False, f"Binary not found at {binary_path}"

        if os.name != "nt" and not os.access(binary_path, os.X_OK):
            return False, f"Binary at {binary_path} is not executable"

        result = subprocess.run(
            [str(binary_path), "--version"], capture_output=True, check=False, timeout=5
        )

        if result.returncode != 0:
            return False, f"Binary failed to execute: {result.stderr.decode('utf-8')}"
    except YQBinaryNotFoundError as e:
        return False, str(e)
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as e:
        return False, f"Error validating yq binary: {e}"
    else:
        version = result.stdout.decode("utf-8").strip()
        return True, f"yq binary found and working: {version}"


__all__ = [
    "CHECKSUM_MIN_FIELDS",
    "CHECKSUM_SHA256_INDEX",
    "DEFAULT_YQ_CHECKSUMS",
    "DEFAULT_YQ_VERSION",
    "GITHUB_REPO",
    "PACKAGE_BINARIES",
    "_download_file",
    "_find_system_yq",
    "_get_checksums",
    "_get_download_headers",
    "_get_platform_binary_info",
    "_get_yq_version_string",
    "_parse_version",
    "_version_meets_minimum",
    "download_release",
    "fetch_checksums_from_github",
    "find_downloaded",
    "get_yq_binary_path",
    "get_yq_version",
    "requested_version",
    "save_binary",
    "validate_yq_binary",
]
