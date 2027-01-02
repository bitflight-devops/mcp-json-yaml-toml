from __future__ import annotations

import contextlib
import errno
import hashlib
import multiprocessing
import os
import platform
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import httpx
import portalocker
import pytest

from mcp_json_yaml_toml.backends import binary_manager, shared_download
from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.backends.binary_manager import (
    DEFAULT_YQ_VERSION,
    get_yq_binary_path,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

RELEASES = "https://github.com/mikefarah/yq/releases/download/"
FILE_HOST = "release-assets.githubusercontent.com"

VERSION = "v4.52.2"
LINUX_ASSET = "yq_linux_amd64"
RELEASED_YQ = bytes(range(256))


class FakeGitHub:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.failures: dict[str, int | httpx.RequestError] = {}
        self.requested: list[str] = []
        self.bytes_until_connection_drops: int | None = None
        self.can_resume = True
        self.binary_bytes_sent = 0

    def publish(self, version: str, asset: str) -> None:
        """As upstream, the checksums file has one hash per algorithm on each line,
        and SHA-256 is the 18th.
        """
        sha256 = hashlib.sha256(RELEASED_YQ).hexdigest()
        hashes = ["0" * 64] * 17 + [sha256, "f" * 64]
        self.files[f"{version}/{asset}"] = RELEASED_YQ
        lines = [
            ["yq_first_asset", *["1" * 64] * 19],
            [asset, *hashes],
            ["yq_last_asset", *["2" * 64] * 19],
        ]
        self.files[f"{version}/checksums"] = "\n".join(map(" ".join, lines)).encode()

    def send_file(self, request: httpx.Request) -> httpx.Response:
        content = self.files[request.url.path[1:]]
        start = 0
        if self.can_resume and "Range" in request.headers:
            start = int(request.headers["Range"].removeprefix("bytes=").rstrip("-"))
            if start >= len(content):
                return httpx.Response(416)

        def body() -> Generator[bytes]:
            is_binary = not request.url.path.endswith("/checksums")
            end = self.bytes_until_connection_drops if is_binary else None
            sent = content[start:end]
            if is_binary:
                self.binary_bytes_sent += len(sent)
            yield sent
            if end is not None:
                raise httpx.ReadError("connection reset")

        return httpx.Response(206 if start else 200, content=body())

    def respond(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == FILE_HOST:
            return self.send_file(request)

        file = str(request.url).removeprefix(RELEASES)
        self.requested.append(file)
        failure = self.failures.get(file)
        if isinstance(failure, httpx.RequestError):
            raise failure
        if failure or file not in self.files:
            return httpx.Response(failure or 404)
        return httpx.Response(302, headers={"Location": f"https://{FILE_HOST}/{file}"})


@pytest.fixture(autouse=True)
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        lambda transport, request: fake.respond(request),
    )
    return fake


@pytest.fixture
def path_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "path"
    directory.mkdir()
    monkeypatch.setenv("PATH", str(directory))
    return directory


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "home"
    monkeypatch.setenv("HOME", str(directory))
    monkeypatch.setenv("USERPROFILE", str(directory))
    return directory


@pytest.fixture
def downloads(home: Path) -> Path:
    return home / ".local" / "bin"


@pytest.fixture(autouse=True)
def linux_without_yq(
    home: Path, path_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("YQ_VERSION", VERSION)
    monkeypatch.delenv("YQ_BINARY_PATH", raising=False)
    simulate_machine(monkeypatch, "Linux", "x86_64")


@pytest.fixture(autouse=True)
def package_downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "package" / "binaries"
    monkeypatch.setattr(binary_manager, "PACKAGE_BINARIES", directory)
    return directory


@contextlib.contextmanager
def disk_with_room_for(size: int) -> Generator[None]:
    resource = pytest.importorskip("resource")
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, limits[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)


def files_in(directory: Path) -> list[Path]:
    """An empty lock file stays after a failure, because another server may wait on it."""
    return [file for file in directory.iterdir() if file.suffix != ".lock"]


def simulate_machine(
    monkeypatch: pytest.MonkeyPatch, system: str, processor: str
) -> None:
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: processor)


class TestDownload:
    @pytest.mark.parametrize(
        ("system", "processor", "asset", "file_name"),
        [
            ("Linux", "x86_64", "yq_linux_amd64", "yq-linux-amd64-v4.52.2"),
            ("Linux", "aarch64", "yq_linux_arm64", "yq-linux-arm64-v4.52.2"),
            ("Darwin", "x86_64", "yq_darwin_amd64", "yq-darwin-amd64-v4.52.2"),
            ("Darwin", "arm64", "yq_darwin_arm64", "yq-darwin-arm64-v4.52.2"),
            (
                "Windows",
                "AMD64",
                "yq_windows_amd64.exe",
                "yq-windows-amd64-v4.52.2.exe",
            ),
            (
                "Windows",
                "ARM64",
                "yq_windows_arm64.exe",
                "yq-windows-arm64-v4.52.2.exe",
            ),
        ],
    )
    def test_download_when_platform_supported_then_installs_its_asset(
        self,
        system: str,
        processor: str,
        asset: str,
        file_name: str,
        github: FakeGitHub,
        downloads: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        simulate_machine(monkeypatch, system, processor)
        github.publish(VERSION, asset)

        binary = get_yq_binary_path()

        assert binary == downloads / file_name
        assert binary.read_bytes() == RELEASED_YQ
        assert os.access(binary, os.X_OK)
        assert list(downloads.iterdir()) == [binary]

    @pytest.mark.parametrize(
        ("system", "processor", "message"),
        [
            ("FreeBSD", "amd64", "Unsupported operating system: freebsd"),
            ("Linux", "riscv64", "Unsupported architecture: riscv64"),
        ],
        ids=["system", "processor"],
    )
    def test_download_when_platform_unsupported_then_names_it(
        self, system: str, processor: str, message: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        simulate_machine(monkeypatch, system, processor)

        with pytest.raises(YQBinaryNotFoundError, match=message):
            get_yq_binary_path()

    def test_download_when_already_downloaded_then_makes_no_request(
        self, github: FakeGitHub
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        binary = get_yq_binary_path()
        assert github.requested
        github.requested.clear()

        assert get_yq_binary_path() == binary
        assert not github.requested

    def test_download_when_already_downloaded_then_writes_nothing(
        self, downloads: Path
    ) -> None:
        downloads.mkdir(parents=True)
        binary = downloads / f"yq-linux-amd64-{VERSION}"
        binary.touch()
        os.utime(downloads, (0, 0))

        assert get_yq_binary_path() == binary
        assert downloads.stat().st_mtime == 0

    def test_download_when_called_in_parallel_then_downloads_once(
        self, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        everyone_ready = threading.Barrier(4)

        def respond_slowly(request: httpx.Request) -> httpx.Response:
            time.sleep(0.1)
            return FakeGitHub.respond(github, request)

        def call_when_everyone_ready(_: int) -> Path:
            everyone_ready.wait()
            return get_yq_binary_path()

        monkeypatch.setattr(github, "respond", respond_slowly)

        with ThreadPoolExecutor() as pool:
            binaries = set(pool.map(call_when_everyone_ready, range(4)))

        assert len(binaries) == 1
        assert github.requested.count(f"{VERSION}/{LINUX_ASSET}") == 1

    @pytest.mark.skipif(
        "fork" not in multiprocessing.get_all_start_methods(),
        reason="The fake GitHub reaches another process only through fork",
    )
    def test_download_when_servers_start_together_then_only_one_downloads(
        self, github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        request_log = tmp_path / "requests"
        context = multiprocessing.get_context("fork")
        everyone_ready = context.Barrier(4)

        def respond_slowly(request: httpx.Request) -> httpx.Response:
            with request_log.open("a", encoding="utf-8") as log:
                log.write(f"{request.url}\n")
            time.sleep(0.2)
            return FakeGitHub.respond(github, request)

        def start_server() -> None:
            everyone_ready.wait()
            get_yq_binary_path()

        monkeypatch.setattr(github, "respond", respond_slowly)
        servers = [context.Process(target=start_server) for _ in range(4)]
        for server in servers:
            server.start()
        for server in servers:
            server.join(timeout=30)

        assert [server.exitcode for server in servers] == [0] * 4
        requests = request_log.read_text(encoding="utf-8").split()
        assert requests.count(f"{RELEASES}{VERSION}/{LINUX_ASSET}") == 1

    def test_download_when_another_server_never_finishes_then_downloads_itself(
        self, github: FakeGitHub, downloads: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        downloads.mkdir(parents=True)
        binary = downloads / f"yq-linux-amd64-{VERSION}"
        monkeypatch.setattr(shared_download, "STALLED_AFTER_SECONDS", 0.1)

        with portalocker.Lock(downloads / f"{binary.name}.lock"):
            assert get_yq_binary_path() == binary

    def test_download_when_another_server_stalls_then_leaves_its_part_alone(
        self, github: FakeGitHub, downloads: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        downloads.mkdir(parents=True)
        binary = downloads / f"yq-linux-amd64-{VERSION}"
        part = downloads / f"{binary.name}.part"
        part.write_bytes(RELEASED_YQ[:1])
        monkeypatch.setattr(shared_download, "STALLED_AFTER_SECONDS", 0.1)

        with portalocker.Lock(downloads / f"{binary.name}.lock"):
            get_yq_binary_path()

        assert binary.read_bytes() == RELEASED_YQ
        assert part.read_bytes() == RELEASED_YQ[:1]

    def test_download_when_it_fails_then_keeps_the_lock_that_others_wait_on(
        self, github: FakeGitHub, downloads: Path
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        github.failures[f"{VERSION}/{LINUX_ASSET}"] = 500

        with pytest.raises(YQBinaryNotFoundError):
            get_yq_binary_path()

        assert (downloads / f"yq-linux-amd64-{VERSION}.lock").exists()

    def test_download_when_another_server_makes_progress_then_waits_for_it(
        self, github: FakeGitHub, downloads: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        downloads.mkdir(parents=True)
        binary = downloads / f"yq-linux-amd64-{VERSION}"
        part = downloads / f"{binary.name}.part"
        monkeypatch.setattr(shared_download, "STALLED_AFTER_SECONDS", 1)

        with (
            portalocker.Lock(downloads / f"{binary.name}.lock"),
            ThreadPoolExecutor() as pool,
        ):
            waiting = pool.submit(get_yq_binary_path)
            for size in range(1, 9):
                part.write_bytes(RELEASED_YQ[:size])
                time.sleep(0.25)
            part.write_bytes(RELEASED_YQ)
            part.replace(binary)

            assert waiting.result(timeout=10) == binary

        assert f"{VERSION}/{LINUX_ASSET}" not in github.requested

    def test_download_when_connection_drops_then_next_server_continues_it(
        self, github: FakeGitHub
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        github.bytes_until_connection_drops = 100
        with pytest.raises(YQBinaryNotFoundError, match="connection reset"):
            get_yq_binary_path()
        github.bytes_until_connection_drops = None

        assert get_yq_binary_path().read_bytes() == RELEASED_YQ
        assert github.binary_bytes_sent == len(RELEASED_YQ)

    @pytest.mark.parametrize("can_resume", [True, False])
    @pytest.mark.parametrize(
        "left_behind",
        [b"other content", RELEASED_YQ, RELEASED_YQ * 2],
        ids=["wrong", "complete", "too-long"],
    )
    def test_download_when_another_server_was_killed_then_installs_correct_yq(
        self, github: FakeGitHub, downloads: Path, left_behind: bytes, can_resume: bool
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        github.can_resume = can_resume
        downloads.mkdir(parents=True)
        (downloads / f"yq-linux-amd64-{VERSION}.part").write_bytes(left_behind)

        binary = get_yq_binary_path()

        assert binary.read_bytes() == RELEASED_YQ
        assert list(downloads.iterdir()) == [binary]

    def test_download_when_it_cannot_be_saved_then_gives_the_same_reason_each_time(
        self, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse_to_lock(*_: object) -> bool:
            return False

        def refuse_to_write(_url: str, part: Path, *_: object) -> None:
            raise PermissionError(errno.EACCES, "Permission denied", str(part))

        github.publish(VERSION, LINUX_ASSET)
        monkeypatch.setattr(shared_download, "wait_for_turn", refuse_to_lock)
        monkeypatch.setattr(shared_download, "complete", refuse_to_write)

        with pytest.raises(YQBinaryNotFoundError, match="Permission denied") as first:
            get_yq_binary_path()
        with pytest.raises(YQBinaryNotFoundError) as second:
            get_yq_binary_path()

        assert str(first.value) == str(second.value)

    def test_download_when_file_system_has_no_locks_then_downloads_at_once(
        self, github: FakeGitHub, downloads: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(*_: object) -> None:
            raise OSError(errno.ENOLCK, "No locks available")

        pytest.importorskip("fcntl")
        # portalocker keeps its own reference to the function in fcntl
        monkeypatch.setattr(portalocker.portalocker, "LOCKER", refuse)
        github.publish(VERSION, LINUX_ASSET)
        started = time.monotonic()

        assert get_yq_binary_path() == downloads / f"yq-linux-amd64-{VERSION}"
        assert time.monotonic() - started < 5

    @pytest.mark.parametrize(
        "home_name",
        [
            "file",
            # Fails every access, also for root, as a home that the user cannot read
            pytest.param("x" * 300, id="inaccessible"),
        ],
    )
    def test_download_when_home_unusable_then_keeps_it_in_the_package(
        self,
        home_name: str,
        github: FakeGitHub,
        package_downloads: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (tmp_path / "file").touch()
        monkeypatch.setenv("HOME", str(tmp_path / home_name))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / home_name))
        github.publish(VERSION, LINUX_ASSET)

        binary = get_yq_binary_path()

        assert binary == package_downloads / f"yq-linux-amd64-{VERSION}"
        github.requested.clear()
        assert get_yq_binary_path() == binary
        assert not github.requested

    def test_download_when_no_folder_is_usable_then_says_what_to_set(
        self, github: FakeGitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "file").touch()
        monkeypatch.setenv("HOME", str(tmp_path / "file"))
        monkeypatch.setattr(
            binary_manager, "PACKAGE_BINARIES", tmp_path / "file" / "binaries"
        )
        github.publish(VERSION, LINUX_ASSET)

        with pytest.raises(YQBinaryNotFoundError) as error:
            get_yq_binary_path()

        assert "HOME set to a folder" in str(error.value)
        assert f"yq {VERSION}" in str(error.value)
        assert "YQ_BINARY_PATH set to" in str(error.value)

    def test_download_when_checksum_differs_then_leaves_no_binary_behind(
        self, github: FakeGitHub, downloads: Path
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        github.files[f"{VERSION}/{LINUX_ASSET}"] = b"tampered"

        with pytest.raises(
            YQBinaryNotFoundError,
            match="Checksum verification failed for yq_linux_amd64",
        ):
            get_yq_binary_path()

        assert not files_in(downloads)

    def test_download_when_disk_full_then_says_so_and_leaves_nothing_behind(
        self, github: FakeGitHub, downloads: Path, package_downloads: Path
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)

        with (
            disk_with_room_for(len(RELEASED_YQ) // 2),
            pytest.raises(YQBinaryNotFoundError, match="File too large") as error,
        ):
            get_yq_binary_path()

        assert str(downloads) in str(error.value)
        assert str(package_downloads) in str(error.value)
        assert not files_in(downloads)
        assert not files_in(package_downloads)

    def test_download_when_another_server_runs_its_new_copy_then_uses_that(
        self, github: FakeGitHub, downloads: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Windows refuses to replace a program while it runs."""
        github.publish(VERSION, LINUX_ASSET)
        other_copy = downloads / f"yq-linux-amd64-{VERSION}"

        def respond_after_other_server(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith(LINUX_ASSET):
                other_copy.write_bytes(RELEASED_YQ)
            return FakeGitHub.respond(github, request)

        def refuse(source: Path, target: Path) -> None:
            raise PermissionError(errno.EACCES, "Access is denied", str(target))

        monkeypatch.setattr(github, "respond", respond_after_other_server)
        monkeypatch.setattr(os, "replace", refuse)

        assert get_yq_binary_path() == other_copy
        assert list(downloads.iterdir()) == [other_copy]

    @pytest.mark.parametrize(
        ("system", "processor", "asset"),
        [
            ("Linux", "x86_64", "yq_linux_amd64"),
            ("Linux", "aarch64", "yq_linux_arm64"),
            ("Darwin", "x86_64", "yq_darwin_amd64"),
            ("Darwin", "arm64", "yq_darwin_arm64"),
            ("Windows", "AMD64", "yq_windows_amd64.exe"),
            ("Windows", "ARM64", "yq_windows_arm64.exe"),
        ],
    )
    def test_download_when_pinned_version_then_trusts_only_bundled_checksum(
        self,
        system: str,
        processor: str,
        asset: str,
        github: FakeGitHub,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        simulate_machine(monkeypatch, system, processor)
        monkeypatch.delenv("YQ_VERSION")
        github.publish(DEFAULT_YQ_VERSION, asset)

        with pytest.raises(YQBinaryNotFoundError, match="Checksum verification failed"):
            get_yq_binary_path()

        assert github.requested == [f"{DEFAULT_YQ_VERSION}/{asset}"]

    def test_download_when_release_lacks_asset_then_names_it(
        self, github: FakeGitHub
    ) -> None:
        github.publish(VERSION, "yq_linux_386")

        with pytest.raises(
            YQBinaryNotFoundError, match="No checksum found for yq_linux_amd64"
        ):
            get_yq_binary_path()

    @pytest.mark.parametrize(
        ("file", "description"),
        [
            ("checksums", f"checksums for {VERSION}"),
            (LINUX_ASSET, f"{RELEASES}{VERSION}/{LINUX_ASSET}"),
        ],
        ids=["checksums", "binary"],
    )
    @pytest.mark.parametrize(
        ("failure", "message"),
        [
            (404, "Failed to download {}: HTTP 404"),
            (503, "Failed to download {}: HTTP 503"),
            (
                httpx.ConnectError("connection refused"),
                "Network error downloading {}: connection refused",
            ),
        ],
        ids=["missing", "unavailable", "unreachable"],
    )
    def test_download_when_github_fails_then_reports_file_and_cause(
        self,
        file: str,
        description: str,
        failure: int | httpx.RequestError,
        message: str,
        github: FakeGitHub,
    ) -> None:
        github.publish(VERSION, LINUX_ASSET)
        github.failures[f"{VERSION}/{file}"] = failure

        with pytest.raises(YQBinaryNotFoundError) as error:
            get_yq_binary_path()

        assert message.format(description) in str(error.value)

    def test_download_when_servers_need_different_versions_then_keeps_each(
        self, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        versions = ["v4.52.2", "v4.50.0", "v4.53.0"]
        for version in versions:
            github.publish(version, LINUX_ASSET)

        def binary_of_server_with(version: str) -> Path:
            monkeypatch.setenv("YQ_VERSION", version)
            return get_yq_binary_path()

        downloaded = [binary_of_server_with(version) for version in versions]
        github.requested.clear()

        assert [binary_of_server_with(version) for version in versions] == downloaded
        assert not github.requested


def version_script(version: str) -> str:
    return (
        f"#!/bin/sh\necho 'yq (https://github.com/mikefarah/yq/) version {version}'\n"
    )


def install_yq(directory: Path, script: str) -> Path:
    yq = directory / "yq"
    yq.write_text(script)
    yq.chmod(0o755)
    return yq


@pytest.mark.skipif(os.name == "nt", reason="the yq on PATH is a shell script")
class TestSystemYq:
    PINNED_MAJOR, PINNED_MINOR, *_ = DEFAULT_YQ_VERSION.removeprefix("v").split(".")

    @pytest.mark.parametrize(
        "version",
        [
            DEFAULT_YQ_VERSION,
            pytest.param(
                f"v{PINNED_MAJOR}.1{PINNED_MINOR}.0", id="newer-but-sorts-first"
            ),
            pytest.param(f"v{int(PINNED_MAJOR) + 1}.0.0", id="newer-major"),
        ],
    )
    def test_system_yq_when_recent_enough_then_used(
        self,
        version: str,
        path_directory: Path,
        github: FakeGitHub,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("YQ_VERSION")
        system_yq = install_yq(path_directory, version_script(version))

        assert get_yq_binary_path() == system_yq
        assert not github.requested

    @pytest.mark.parametrize(
        "installed", ["v4.51.0", pytest.param("v4.9.9", id="older-but-sorts-last")]
    )
    def test_system_yq_when_too_old_then_downloads_default_version(
        self,
        installed: str,
        path_directory: Path,
        github: FakeGitHub,
        downloads: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.delenv("YQ_VERSION")
        monkeypatch.setitem(
            binary_manager.DEFAULT_YQ_CHECKSUMS,
            LINUX_ASSET,
            hashlib.sha256(RELEASED_YQ).hexdigest(),
        )
        install_yq(path_directory, version_script(installed))
        github.publish(DEFAULT_YQ_VERSION, LINUX_ASSET)

        assert (
            get_yq_binary_path() == downloads / f"yq-linux-amd64-{DEFAULT_YQ_VERSION}"
        )
        assert installed in caplog.text
        assert f"need >= {DEFAULT_YQ_VERSION}" in caplog.text

    @pytest.mark.parametrize(
        ("pinned", "installed"),
        [
            pytest.param("v4.52.2", "v4.60.0", id="newer"),
            pytest.param("v4.52.2", "v4.51.0", id="older"),
            pytest.param("v4.52.2", "v4.52.2-rc1", id="its-prerelease"),
            pytest.param("v4.53.1-rc1", "v4.53.1", id="its-final-release"),
        ],
    )
    def test_system_yq_when_not_the_pinned_version_then_downloads_that(
        self,
        pinned: str,
        installed: str,
        path_directory: Path,
        github: FakeGitHub,
        downloads: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setenv("YQ_VERSION", pinned)
        install_yq(path_directory, version_script(installed))
        github.publish(pinned, LINUX_ASSET)

        assert get_yq_binary_path() == downloads / f"yq-linux-amd64-{pinned}"
        assert f"Found yq {installed} " in caplog.text
        assert f"need {pinned}" in caplog.text

    def test_system_yq_when_it_is_the_pinned_version_then_used(
        self, path_directory: Path, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("YQ_VERSION", VERSION.removeprefix("v"))
        system_yq = install_yq(path_directory, version_script(VERSION))

        assert get_yq_binary_path() == system_yq
        assert not github.requested

    @pytest.mark.parametrize(
        "script",
        [
            pytest.param("#!/bin/sh\necho 'yq 3.4.3'\n", id="python-yq"),
            pytest.param(
                "#!/bin/sh\necho 'yq version v9.0.0'\n", id="another-program-named-yq"
            ),
            pytest.param(f"{version_script('v9.0.0')}exit 1\n", id="fails"),
            pytest.param("#!/missing/interpreter\n", id="cannot-start"),
            pytest.param(
                f"#!/bin/sh\n/bin/sleep 20\n{version_script('v9.0.0')}", id="hangs"
            ),
        ],
    )
    def test_system_yq_when_not_mikefarah_yq_then_downloads_instead(
        self,
        script: str,
        path_directory: Path,
        github: FakeGitHub,
        downloads: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        install_yq(path_directory, script)
        github.publish(VERSION, LINUX_ASSET)

        assert get_yq_binary_path() == downloads / f"yq-linux-amd64-{VERSION}"
        assert "not mikefarah/yq" in caplog.text
