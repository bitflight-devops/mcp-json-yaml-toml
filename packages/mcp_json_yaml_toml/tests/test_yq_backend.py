"""Tests for yq wrapper module.

Tests binary detection, subprocess execution, error handling, and output parsing.
Includes both unit tests with mocked subprocess and integration tests with real yq.
"""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest

from mcp_json_yaml_toml.backends.base import (
    YQBinaryNotFoundError,
    YQError,
    YQExecutionError,
)
from mcp_json_yaml_toml.backends.binary_manager import (
    DEFAULT_YQ_CHECKSUMS,
    DEFAULT_YQ_VERSION,
    get_yq_binary_path,
    get_yq_version,
    validate_yq_binary,
)
from mcp_json_yaml_toml.backends.yq_process import parse_yq_error, run_yq

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


class TestGetYQBinaryPath:
    """Test get_yq_binary_path function."""

    def test_get_yq_binary_path_when_called_then_executable_exists(self) -> None:
        """Test get_yq_binary_path returns existing executable.

        Tests: Executable existence verification
        How: Get binary path and verify file exists
        Why: Ensure returned path points to real file
        """
        binary_path = get_yq_binary_path()

        assert binary_path.exists()
        assert binary_path.is_file()

    @pytest.mark.integration
    def test_get_yq_binary_path_when_called_then_is_executable(self) -> None:
        """Test binary at returned path is executable.

        Tests: Binary execution permission
        How: Get binary path and check if executable
        Why: Verify binary has proper permissions
        """
        binary_path = get_yq_binary_path()

        import os

        if os.name != "nt":
            assert os.access(binary_path, os.X_OK)


class TestParseYQError:
    """Test parse_yq_error function."""

    def test_parse_yq_error_when_empty_string_then_returns_default(self) -> None:
        """Test parse_yq_error handles empty stderr.

        Tests: Empty error message handling
        How: Call parse_yq_error with empty string
        Why: Ensure graceful handling of missing error info
        """
        stderr = ""

        result = parse_yq_error(stderr)

        assert result == "Unknown error (no stderr output)"

    def test_parse_yq_error_when_error_prefix_then_strips(self) -> None:
        """Test parse_yq_error removes 'Error: ' prefix.

        Tests: Error message cleaning
        How: Parse stderr with 'Error: ' prefix
        Why: Provide clean, readable error messages
        """
        stderr = "Error: invalid expression '.bad['"

        result = parse_yq_error(stderr)

        assert result == "invalid expression '.bad['"
        assert not result.startswith("Error: ")

    def test_parse_yq_error_when_single_line_then_returns_cleaned(self) -> None:
        """Test parse_yq_error with single line error.

        Tests: Single line error parsing
        How: Parse stderr with one line
        Why: Verify basic error parsing works
        """
        stderr = "invalid syntax"

        result = parse_yq_error(stderr)

        assert result == "invalid syntax"

    def test_parse_yq_error_when_multiline_then_includes_context(self) -> None:
        """Test parse_yq_error includes context from additional lines.

        Tests: Multiline error context
        How: Parse stderr with multiple lines
        Why: Provide helpful context for debugging
        """
        stderr = "Error: bad expression\nContext: line 1\nDetails: syntax error"

        result = parse_yq_error(stderr)

        assert "bad expression" in result
        assert "Context: line 1" in result

    def test_parse_yq_error_when_whitespace_only_then_returns_default(self) -> None:
        """Test parse_yq_error handles whitespace-only input.

        Tests: Whitespace handling
        How: Parse stderr with only whitespace
        Why: Ensure robust error parsing
        """
        stderr = "   \n\n\t  "

        result = parse_yq_error(stderr)

        assert result == "Unknown error (empty stderr)"


class TestRunYQ:
    """Test run_yq function."""

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("result", "message"),
        [
            (
                {"return_value": Mock(returncode=1, stdout=b"", stderr=b"Error: bad")},
                "yq command failed: bad",
            ),
            ({"side_effect": subprocess.TimeoutExpired("yq", 30)}, "timed out"),
            ({"side_effect": OSError("not found")}, "Failed to execute yq binary"),
        ],
        ids=["fails", "timeout", "cannot-start"],
    )
    def test_run_yq_when_yq_does_not_finish_then_raises_execution_error(
        self, mocker: MockerFixture, result: dict[str, Any], message: str
    ) -> None:
        mocker.patch("subprocess.run", **result)

        with pytest.raises(YQExecutionError, match=message):
            run_yq(".", "test: data")

    @pytest.mark.integration
    def test_run_yq_when_a_file_has_the_name_of_the_expression_then_ignores_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ".env").write_text("token: unrelated\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        assert run_yq(".env", "env: ok\n") == '"ok"\n'

    @pytest.mark.integration
    def test_run_yq_when_the_expression_is_invalid_then_raises_execution_error(
        self,
    ) -> None:
        with pytest.raises(YQExecutionError):
            run_yq("invalid[[[", "a: 1")


class TestValidateYQBinary:
    """Test validate_yq_binary function."""

    def test_validate_yq_binary_when_valid_then_succeeds(self) -> None:
        """Test validate_yq_binary succeeds with valid binary.

        Tests: Binary validation success case
        How: Call validate_yq_binary with existing binary
        Why: Verify validation works for valid setup
        """
        is_valid, message = validate_yq_binary()

        assert is_valid is True
        assert "yq binary found and working" in message
        assert "yq" in message.lower()

    def test_validate_yq_binary_when_valid_then_includes_version(self) -> None:
        """Test validate_yq_binary includes version in success message.

        Tests: Version information in validation
        How: Validate binary and check message content
        Why: Ensure version info is provided for debugging
        """
        is_valid, message = validate_yq_binary()

        assert is_valid is True
        assert get_yq_version() in message


class TestYQError:
    """Test YQError exception classes."""

    def test_yqerror_when_created_then_is_base_exception(self) -> None:
        """Test YQError is base exception class.

        Tests: Exception hierarchy
        How: Create YQError and check type
        Why: Verify exception inheritance
        """
        error = YQError("test error")

        assert isinstance(error, Exception)
        assert str(error) == "test error"

    def test_yqbinarynotfounderror_when_created_then_inherits_yqerror(self) -> None:
        """Test YQBinaryNotFoundError inherits from YQError.

        Tests: Binary error inheritance
        How: Create YQBinaryNotFoundError
        Why: Verify exception hierarchy
        """
        error = YQBinaryNotFoundError("binary not found")

        assert isinstance(error, YQError)
        assert isinstance(error, Exception)

    def test_yqexecutionerror_when_created_then_stores_details(self) -> None:
        """Test YQExecutionError stores stderr and returncode.

        Tests: Execution error details
        How: Create YQExecutionError with details
        Why: Verify error details are accessible
        """
        error = YQExecutionError("test error", stderr="error output", returncode=1)

        assert error.stderr == "error output"
        assert error.returncode == 1
        assert str(error) == "test error"


class TestYQBinaryPathOverride:
    """Tests for YQ_BINARY_PATH environment variable override."""

    def test_yq_binary_path_when_env_set_then_overrides(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that YQ_BINARY_PATH env var overrides default resolution.

        Tests: Custom binary path override
        How: Create a fake binary and set YQ_BINARY_PATH to it
        Why: Allow users to specify custom yq installations
        """
        fake_binary = tmp_path / "my-custom-yq"
        fake_binary.write_text("fake binary")
        monkeypatch.setenv("YQ_BINARY_PATH", str(fake_binary))

        result = get_yq_binary_path()

        assert result == fake_binary

    def test_yq_binary_path_when_nonexistent_then_raises_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that nonexistent YQ_BINARY_PATH raises clear error.

        Tests: Error handling for invalid custom path
        How: Set YQ_BINARY_PATH to nonexistent file
        Why: Provide clear error when user misconfigures path
        """
        nonexistent = tmp_path / "does-not-exist"
        monkeypatch.setenv("YQ_BINARY_PATH", str(nonexistent))

        with pytest.raises(YQBinaryNotFoundError, match="does not exist"):
            get_yq_binary_path()

    def test_yq_binary_path_when_tilde_path_then_expands(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """YQ_BINARY_PATH can start with ~."""
        fake_path = tmp_path / "yq-test"
        fake_path.write_text("fake")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("YQ_BINARY_PATH", "~/yq-test")

        assert get_yq_binary_path() == fake_path


class TestBundledChecksums:
    """Tests for bundled checksum functionality."""

    def test_bundled_checksums_when_checked_then_are_valid_sha256(self) -> None:
        """Test that bundled checksums are valid SHA256 format.

        Tests: Checksum format validation
        How: Verify each checksum is 64 hex characters
        Why: Ensure checksums are valid SHA256 hashes
        """
        for binary, checksum in DEFAULT_YQ_CHECKSUMS.items():
            assert len(checksum) == 64, f"Checksum for {binary} is not 64 characters"
            assert all(c in "0123456789abcdef" for c in checksum), (
                f"Checksum for {binary} contains invalid hex characters"
            )


class TestGetYQVersion:
    """Tests for get_yq_version function and version pinning."""

    def test_get_yq_version_when_no_env_then_returns_default(self) -> None:
        """Test get_yq_version returns DEFAULT_YQ_VERSION when env var not set.

        Tests: Default version behavior
        How: Ensure YQ_VERSION is not set, call get_yq_version
        Why: Verify pinned version is used by default
        """
        original = os.environ.pop("YQ_VERSION", None)
        try:
            result = get_yq_version()

            assert result == DEFAULT_YQ_VERSION
            assert result.startswith("v")
        finally:
            if original is not None:
                os.environ["YQ_VERSION"] = original

    def test_get_yq_version_when_env_set_then_respects(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_yq_version uses YQ_VERSION env var when set.

        Tests: Environment variable override
        How: Set YQ_VERSION env var, call get_yq_version
        Why: Users should be able to override the pinned version
        """
        monkeypatch.setenv("YQ_VERSION", "v4.50.0")

        result = get_yq_version()

        assert result == "v4.50.0"

    def test_get_yq_version_when_no_v_prefix_then_adds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_yq_version adds 'v' prefix if missing.

        Tests: Version format normalization
        How: Set YQ_VERSION without 'v' prefix
        Why: Ensure consistent version format for GitHub URLs
        """
        monkeypatch.setenv("YQ_VERSION", "4.50.0")

        result = get_yq_version()

        assert result == "v4.50.0"
        assert result.startswith("v")

    def test_get_yq_version_when_whitespace_then_strips(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_yq_version strips whitespace from env var.

        Tests: Input sanitization
        How: Set YQ_VERSION with whitespace
        Why: Prevent issues from accidental whitespace in config
        """
        monkeypatch.setenv("YQ_VERSION", "  v4.50.0  ")

        result = get_yq_version()

        assert result == "v4.50.0"

    def test_get_yq_version_when_empty_env_then_uses_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_yq_version uses default when env var is empty string.

        Tests: Empty env var handling
        How: Set YQ_VERSION to empty string
        Why: Ensure graceful fallback to default
        """
        monkeypatch.setenv("YQ_VERSION", "")

        result = get_yq_version()

        assert result == DEFAULT_YQ_VERSION


def is_versioned_binary(binary_path: Path, version: str) -> bool:
    """Check if binary path is a versioned cached binary (not system yq).

    Args:
        binary_path: Path to the yq binary
        version: Expected version string (e.g., "v4.52.2")

    Returns:
        True if this is a versioned cached binary, False if system yq
    """
    # System yq typically has name like "yq" without version suffix
    # Versioned cached binary has name like "yq-linux-amd64-v4.52.2"
    return version in binary_path.name


class TestVersionedBinaryNaming:
    """Tests for versioned binary naming conventions."""

    def test_binary_path_when_linux_then_correct_format(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test binary naming format for Linux platform.

        Tests: Linux binary naming convention
        How: Check naming on Linux
        Why: Ensure correct format: yq-linux-{arch}-{version}
        """
        if platform.system().lower() != "linux":
            pytest.skip("Test only runs on Linux")

        binary_path = get_yq_binary_path()
        version = get_yq_version()

        if not is_versioned_binary(binary_path, version):
            pytest.skip(
                f"Using system yq at {binary_path} (test requires versioned cached binary)"
            )

        assert binary_path.name.startswith("yq-linux-")
        assert version in binary_path.name
        # Should be: yq-linux-amd64-v4.52.2 or yq-linux-arm64-v4.52.2
        assert binary_path.name.count("-") >= 3


class TestEdgeCases:
    """Edge case tests for yq wrapper error handling and resource cleanup."""

    def test_get_yq_binary_path_when_path_contains_spaces_then_still_works(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_yq_binary_path handles paths with spaces.

        Tests: Path with spaces handling
        How: Create directory with spaces, place fake binary there
        Why: Verify paths with spaces don't break binary resolution
        """
        spaced_dir = tmp_path / "path with spaces"
        spaced_dir.mkdir()
        fake_binary = spaced_dir / "yq-test"
        fake_binary.write_text("fake binary")
        monkeypatch.setenv("YQ_BINARY_PATH", str(fake_binary))

        result = get_yq_binary_path()

        assert result == fake_binary
        assert result.exists()
        assert " " in str(result)
