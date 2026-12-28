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

import httpx

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError, YQError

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
}

logger = logging.getLogger(__name__)

# Parallel first calls share one download
download_lock = threading.Lock()


def get_yq_version() -> str:
    """Get the yq version to use for downloads.

    Reads the YQ_VERSION environment variable if set, otherwise returns
    the pinned DEFAULT_YQ_VERSION. This ensures reproducible builds by
    defaulting to a tested version rather than always fetching "latest".

    Returns:
        Version string (e.g., "v4.52.2")
    """
    version = os.environ.get("YQ_VERSION", "").strip()
    if version:
        if not version.startswith("v"):
            version = f"v{version}"
        return version
    return DEFAULT_YQ_VERSION


def _get_storage_location() -> Path:
    """Get the storage location for downloaded yq binaries with fallback.

    Priority:
    1. ~/.local/bin/ (if writable) - standard user binary location
    2. Package directory binaries/ (fallback if ~/.local/bin/ not accessible)

    Returns:
        Path to storage directory (created if it doesn't exist and writable)
    """
    local_bin = Path.home() / ".local" / "bin"
    try:
        local_bin.mkdir(parents=True, exist_ok=True)
        test_file = local_bin / ".write_test"
        test_file.touch()
        test_file.unlink()
    except (OSError, PermissionError):
        pass
    else:
        return local_bin

    pkg_binaries = Path(__file__).parent.parent / "binaries"
    pkg_binaries.mkdir(parents=True, exist_ok=True)
    return pkg_binaries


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
    """Download a file.

    Raises:
        YQError: If download fails
    """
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
        version: The release version tag (e.g., "v4.50.0")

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


def _cleanup_old_versions(
    storage_dir: Path, platform_prefix: str, current_binary: str
) -> None:
    """Clean up old version binaries after a successful download.

    Removes old versioned binaries for the same platform to prevent disk space
    accumulation. For example, when downloading yq-linux-amd64-v4.53.0, this
    will remove yq-linux-amd64-v4.52.2 if it exists.

    Args:
        storage_dir: Directory containing yq binaries
        platform_prefix: Platform/arch prefix (e.g., "yq-linux-amd64")
        current_binary: Current binary filename to keep (e.g., "yq-linux-amd64-v4.53.0")
    """
    for old_binary in storage_dir.glob(f"{platform_prefix}-v*"):
        if old_binary.name != current_binary:
            try:
                old_binary.unlink()
                logger.info("Cleaned up old version: %s", old_binary.name)
            except OSError as e:
                logger.warning(
                    "Note: Could not remove old binary %s: %s", old_binary.name, e
                )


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


def save_binary(content: bytes, path: Path) -> None:
    """Save yq so that other servers see either no file or the whole file.

    Servers that download at the same time write separate files, and the last
    one to finish replaces the others' identical copy.

    Raises:
        YQError: If the file cannot be written
    """
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_bytes(content)
        temporary.chmod(0o755)
        temporary.replace(path)
    except OSError as e:
        with contextlib.suppress(OSError):
            temporary.unlink()
        # Windows refuses to replace yq while another server runs it
        if not path.exists():
            raise YQError(f"Could not save yq to {path}: {e}") from e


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
        match = re.search(r"version\s+(v[\d.]+)", version_output)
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
    2. Its version is >= our pinned DEFAULT_YQ_VERSION (minimum required version)

    This ensures the system yq has all required features (like nested TOML output
    support added in v4.52.2) while allowing newer compatible versions.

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

        pinned_version = get_yq_version()
        if _version_meets_minimum(system_version, pinned_version):
            return path

        logger.warning(
            "Found yq %s at %s but need >= %s. Will download minimum required version.",
            system_version,
            yq_path,
            pinned_version,
        )
    return None


def _get_platform_binary_info(
    system: str, arch: str, version: str
) -> tuple[str, str, str]:
    """Get platform-specific binary naming information.

    Args:
        system: Operating system (linux, darwin, windows)
        arch: Architecture (amd64, arm64)
        version: yq version string (e.g., v4.52.2)

    Returns:
        Tuple of (platform_prefix, binary_name, github_name)

    Raises:
        YQBinaryNotFoundError: If the platform is not supported
    """
    if system == "linux":
        platform_prefix = f"yq-linux-{arch}"
        binary_name = f"{platform_prefix}-{version}"
        github_name = f"yq_linux_{arch}"
    elif system == "darwin":
        platform_prefix = f"yq-darwin-{arch}"
        binary_name = f"{platform_prefix}-{version}"
        github_name = f"yq_darwin_{arch}"
    elif system == "windows":
        platform_prefix = f"yq-windows-{arch}"
        binary_name = f"{platform_prefix}-{version}.exe"
        github_name = f"yq_windows_{arch}.exe"
    else:
        raise YQBinaryNotFoundError(
            f"Unsupported operating system: {system}. "
            f"Supported systems: Linux, Darwin (macOS), Windows"
        )
    return platform_prefix, binary_name, github_name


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

    platform_prefix, binary_name, github_name = _get_platform_binary_info(
        system, arch, version
    )

    storage_dir = _get_storage_location()
    storage_binary = storage_dir / binary_name

    if storage_binary.exists():
        return storage_binary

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

    with download_lock:
        if storage_binary.exists():
            return storage_binary
        try:
            save_binary(download_release(github_name, version), storage_binary)
        except YQError as e:
            raise YQBinaryNotFoundError(
                f"yq binary not found for {system}/{arch} and auto-download failed: {e}\n"
                f"Attempted storage location: {storage_binary}\n"
                f"Please ensure you have write permissions to ~/.local/bin/ or the package directory"
            ) from e
    _cleanup_old_versions(storage_dir, platform_prefix, binary_name)
    logger.info("Auto-download successful. Binary stored at: %s", storage_binary)
    return storage_binary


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
    "_cleanup_old_versions",
    "_download_file",
    "_find_system_yq",
    "_get_checksums",
    "_get_download_headers",
    "_get_platform_binary_info",
    "_get_storage_location",
    "_get_yq_version_string",
    "_parse_version",
    "_version_meets_minimum",
    "download_release",
    "fetch_checksums_from_github",
    "get_yq_binary_path",
    "get_yq_version",
    "save_binary",
    "validate_yq_binary",
]
