"""Tests for yq wrapper module.

Tests binary detection, subprocess execution, error handling, and output parsing.
Includes both unit tests with mocked subprocess and integration tests with real yq.
"""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    YQBinaryNotFoundError,
    YQError,
    YQExecutionError,
    YQResult,
)
from mcp_json_yaml_toml.backends.binary_manager import (
    DEFAULT_YQ_CHECKSUMS,
    DEFAULT_YQ_VERSION,
    get_yq_binary_path,
    get_yq_version,
    validate_yq_binary,
)
from mcp_json_yaml_toml.backends.yq import execute_yq, parse_yq_error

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


class TestYQResult:
    """Test YQResult model."""

    def test_yqresult_when_minimal_fields_then_defaults_set(self) -> None:
        """Test YQResult has correct default values.

        Tests: Model defaults
        How: Create YQResult with minimal fields
        Why: Verify Pydantic defaults are correct
        """
        result = YQResult(stdout="test output")

        assert result.stdout == "test output"
        assert result.stderr == ""
        assert result.returncode == 0
        assert result.data is None

    def test_yqresult_when_all_fields_then_accepts(self) -> None:
        """Test YQResult accepts all fields.

        Tests: Complete model construction
        How: Create YQResult with all fields
        Why: Verify all fields can be set
        """
        result = YQResult(
            stdout="output", stderr="error", returncode=1, data={"key": "value"}
        )

        assert result.stdout == "output"
        assert result.stderr == "error"
        assert result.returncode == 1
        assert result.data == {"key": "value"}


class TestExecuteYQ:
    """Test execute_yq function."""

    @pytest.mark.unit
    def test_execute_yq_when_input_data_then_passes_to_subprocess(
        self, mocker: MockerFixture
    ) -> None:
        """Test execute_yq with input_data parameter.

        Tests: Input data processing
        How: Mock subprocess and call execute_yq with input_data
        Why: Verify input data is passed correctly to subprocess
        """
        mock_result = Mock()
        mock_result.returncode = 0
        mock_result.stdout = b'{"name":"test"}'
        mock_result.stderr = b""
        mock_run = mocker.patch("subprocess.run", return_value=mock_result)

        result = execute_yq(
            ".",
            input_data='{"name":"test"}',
            input_format=FormatType.JSON,
            output_format=FormatType.JSON,
        )

        assert mock_run.call_args.kwargs["input"] == b'{"name":"test"}'
        assert result.stdout == '{"name":"test"}'
        assert result.data == {"name": "test"}

    @pytest.mark.unit
    def test_execute_yq_when_both_inputs_then_raises_valueerror(self) -> None:
        """Test execute_yq rejects both input_data and input_file.

        Tests: Argument validation
        How: Call execute_yq with both input parameters
        Why: Ensure mutually exclusive parameters are enforced
        """
        with pytest.raises(
            ValueError, match="Cannot specify both input_data and input_file"
        ):
            execute_yq(".", input_data="test", input_file=Path("test.json"))

    @pytest.mark.unit
    def test_execute_yq_when_in_place_without_file_then_raises_valueerror(self) -> None:
        """Test execute_yq rejects in_place without input_file.

        Tests: In-place edit validation
        How: Call execute_yq with in_place=True but no input_file
        Why: Ensure in-place requires file parameter
        """
        with pytest.raises(ValueError, match="in_place requires input_file"):
            execute_yq(".", input_data="test", in_place=True)

    @pytest.mark.unit
    def test_execute_yq_when_null_input_with_data_then_raises_valueerror(self) -> None:
        """Test execute_yq rejects null_input with input data.

        Tests: Null input validation
        How: Call execute_yq with null_input and input_data
        Why: Ensure null_input is mutually exclusive with inputs
        """
        with pytest.raises(
            ValueError, match="null_input cannot be used with input_data"
        ):
            execute_yq(".", input_data="test", null_input=True)

    @pytest.mark.unit
    def test_execute_yq_when_execution_fails_then_raises_execution_error(
        self, mocker: MockerFixture
    ) -> None:
        """Test execute_yq raises YQExecutionError on failure.

        Tests: Error handling for failed execution
        How: Mock subprocess to return error
        Why: Verify errors are properly caught and wrapped
        """
        mock_result = Mock()
        mock_result.returncode = 1
        mock_result.stdout = b""
        mock_result.stderr = b"Error: invalid expression"
        mocker.patch("subprocess.run", return_value=mock_result)

        with pytest.raises(YQExecutionError, match="yq command failed"):
            execute_yq(".", input_data='{"test": "data"}')

    @pytest.mark.unit
    def test_execute_yq_when_timeout_then_raises_execution_error(
        self, mocker: MockerFixture
    ) -> None:
        """Test execute_yq handles subprocess timeout.

        Tests: Timeout error handling
        How: Mock subprocess to raise TimeoutExpired
        Why: Ensure timeout is properly handled
        """
        mocker.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("yq", 30))

        with pytest.raises(YQExecutionError, match="timed out"):
            execute_yq(".", input_data='{"test": "data"}')

    @pytest.mark.unit
    def test_execute_yq_when_oserror_then_raises_execution_error(
        self, mocker: MockerFixture
    ) -> None:
        """Test execute_yq handles OSError.

        Tests: OS-level error handling
        How: Mock subprocess to raise OSError
        Why: Verify OS errors are properly caught
        """
        mocker.patch("subprocess.run", side_effect=OSError("Binary not found"))

        with pytest.raises(YQExecutionError, match="Failed to execute yq binary"):
            execute_yq(".", input_data='{"test": "data"}')

    @pytest.mark.unit
    def test_execute_yq_when_invalid_json_output_then_raises(
        self, mocker: MockerFixture
    ) -> None:
        """Unparseable output is an error, never an empty result."""
        mock_result = Mock(returncode=0, stdout=b"invalid json {", stderr=b"")
        mocker.patch("subprocess.run", return_value=mock_result)

        with pytest.raises(YQExecutionError, match="not valid JSON"):
            execute_yq(
                ".", input_data='{"test": "data"}', output_format=FormatType.JSON
            )

    @pytest.mark.integration
    def test_execute_yq_when_real_binary_then_queries_successfully(
        self, sample_json_config: Path
    ) -> None:
        """Test execute_yq with real yq binary.

        Tests: Integration with real yq
        How: Execute actual yq command against sample config
        Why: Verify end-to-end execution works
        """
        result = execute_yq(
            ".name",
            input_file=sample_json_config,
            input_format=FormatType.JSON,
            output_format=FormatType.JSON,
        )

        assert result.returncode == 0
        assert result.data == "test-app"

    @pytest.mark.integration
    def test_execute_yq_when_yaml_to_json_then_converts(
        self, sample_yaml_config: Path
    ) -> None:
        """Test execute_yq converts YAML to JSON.

        Tests: Format conversion
        How: Read YAML file and output as JSON
        Why: Verify format conversion capability
        """
        result = execute_yq(
            ".",
            input_file=sample_yaml_config,
            input_format=FormatType.YAML,
            output_format=FormatType.JSON,
        )

        assert result.returncode == 0
        assert isinstance(result.data, dict)
        assert result.data["name"] == "test-app"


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

    def test_bundled_checksums_when_checked_then_exist_for_all_platforms(self) -> None:
        """Test that bundled checksums include all supported platforms.

        Tests: Completeness of bundled checksums
        How: Verify all platform binaries have checksums
        Why: Ensure no platform is missing checksums
        """
        required_binaries = [
            "yq_linux_amd64",
            "yq_linux_arm64",
            "yq_darwin_amd64",
            "yq_darwin_arm64",
            "yq_windows_amd64.exe",
        ]

        for binary in required_binaries:
            assert binary in DEFAULT_YQ_CHECKSUMS, f"Missing checksum for {binary}"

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


def _is_versioned_binary(binary_path: Path, version: str) -> bool:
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

        if not _is_versioned_binary(binary_path, version):
            pytest.skip(
                f"Using system yq at {binary_path} (test requires versioned cached binary)"
            )

        assert binary_path.name.startswith("yq-linux-")
        assert version in binary_path.name
        # Should be: yq-linux-amd64-v4.52.2 or yq-linux-arm64-v4.52.2
        assert binary_path.name.count("-") >= 3

    def test_binary_path_when_macos_then_correct_format(self) -> None:
        """Test binary naming format for macOS platform.

        Tests: macOS binary naming convention
        How: Check naming on Darwin
        Why: Ensure correct format: yq-darwin-{arch}-{version}
        """
        if platform.system().lower() != "darwin":
            pytest.skip("Test only runs on macOS")

        binary_path = get_yq_binary_path()
        version = get_yq_version()

        if not _is_versioned_binary(binary_path, version):
            pytest.skip(
                f"Using system yq at {binary_path} (test requires versioned cached binary)"
            )

        assert binary_path.name.startswith("yq-darwin-")
        assert version in binary_path.name

    def test_binary_path_when_windows_then_correct_format(self) -> None:
        """Test binary naming format for Windows platform.

        Tests: Windows binary naming convention
        How: Check naming on Windows
        Why: Ensure correct format: yq-windows-{arch}-{version}.exe
        """
        if platform.system().lower() != "windows":
            pytest.skip("Test only runs on Windows")

        binary_path = get_yq_binary_path()
        version = get_yq_version()

        if not _is_versioned_binary(binary_path, version):
            pytest.skip(
                f"Using system yq at {binary_path} (test requires versioned cached binary)"
            )

        assert binary_path.name.startswith("yq-windows-")
        assert version in binary_path.name
        assert binary_path.name.endswith(".exe")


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

    @pytest.mark.integration
    def test_execute_yq_when_invalid_expression_then_raises_execution_error(
        self, sample_json_config: Path
    ) -> None:
        """The real yq rejects an invalid expression."""
        with pytest.raises(YQExecutionError):
            execute_yq(
                "invalid[[[",
                input_file=sample_json_config,
                input_format=FormatType.JSON,
                output_format=FormatType.JSON,
            )

    @pytest.mark.unit
    def test_execute_yq_when_input_data_provided_then_no_temp_files_remain(
        self, mocker: MockerFixture
    ) -> None:
        """Test no temporary files remain after execution with input_data.

        Tests: Temp file cleanup
        How: Execute with input_data, check temp directory after
        Why: Verify execution does not leave files behind
        """
        import tempfile

        mock_result = Mock()
        mock_result.returncode = 0
        mock_result.stdout = b'{"key": "value"}'
        mock_result.stderr = b""
        mocker.patch("subprocess.run", return_value=mock_result)

        temp_dir = Path(tempfile.gettempdir())
        before = {f.name for f in temp_dir.iterdir() if "yq" in f.name.lower()}

        execute_yq(
            ".",
            input_data='{"key": "value"}',
            input_format=FormatType.JSON,
            output_format=FormatType.JSON,
        )

        after = {f.name for f in temp_dir.iterdir() if "yq" in f.name.lower()}
        new_files = after - before
        assert len(new_files) == 0, f"Temp files remain after execution: {new_files}"
