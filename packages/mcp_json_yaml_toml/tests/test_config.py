"""Tests for configuration management module.

Tests configuration format validation, environment variable parsing,
and default configuration handling.
"""

from __future__ import annotations

import pytest

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.config import (
    DEFAULT_FORMATS,
    get_enabled_formats_str,
    is_format_enabled,
    parse_enabled_formats,
)


class TestParseEnabledFormats:
    """Test parse_enabled_formats function."""

    def test_parse_enabled_formats_when_env_not_set_then_returns_defaults(
        self, clean_environment: None
    ) -> None:
        """Test parse_enabled_formats returns defaults when env var not set.

        Tests: Default format configuration
        How: Call parse_enabled_formats with no MCP_CONFIG_FORMATS env var
        Why: Verify default behavior when environment is not configured
        """
        result = parse_enabled_formats()

        assert result == DEFAULT_FORMATS
        assert len(result) == 3
        assert FormatType.JSON in result
        assert FormatType.YAML in result
        assert FormatType.TOML in result

    def test_parse_enabled_formats_when_env_set_then_returns_configured_formats(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats reads from environment variable.

        Tests: Environment variable parsing
        How: Set MCP_CONFIG_FORMATS and call parse_enabled_formats
        Why: Verify formats can be configured via environment
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "json,toml")

        result = parse_enabled_formats()

        assert len(result) == 2
        assert FormatType.JSON in result
        assert FormatType.TOML in result
        assert FormatType.YAML not in result

    def test_parse_enabled_formats_when_single_format_set_then_returns_only_that_format(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats with single format.

        Tests: Single format configuration
        How: Set MCP_CONFIG_FORMATS to single value
        Why: Verify single format can be enabled
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "yaml")

        result = parse_enabled_formats()

        assert len(result) == 1
        assert result[0] == FormatType.YAML

    def test_parse_enabled_formats_when_mixed_case_then_returns_normalized_formats(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats is case-insensitive.

        Tests: Case-insensitive parsing
        How: Set MCP_CONFIG_FORMATS with mixed case
        Why: Ensure user-friendly configuration parsing
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "JSON,Toml")

        result = parse_enabled_formats()

        assert result == (FormatType.JSON, FormatType.TOML)

    def test_parse_enabled_formats_when_whitespace_around_values_then_returns_trimmed_formats(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats handles whitespace.

        Tests: Whitespace trimming
        How: Set MCP_CONFIG_FORMATS with extra spaces
        Why: Ensure robust parsing of user input
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", " json , toml ")

        result = parse_enabled_formats()

        assert result == (FormatType.JSON, FormatType.TOML)

    def test_parse_enabled_formats_when_invalid_values_then_returns_defaults(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats falls back to defaults on invalid input.

        Tests: Invalid input handling
        How: Set MCP_CONFIG_FORMATS to invalid values
        Why: Ensure graceful degradation with bad configuration
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "invalid,badformat")

        result = parse_enabled_formats()

        assert result == DEFAULT_FORMATS

    def test_parse_enabled_formats_when_empty_string_then_returns_defaults(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats returns defaults for empty string.

        Tests: Empty string handling
        How: Set MCP_CONFIG_FORMATS to empty string
        Why: Verify empty configuration falls back to defaults
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "")

        result = parse_enabled_formats()

        assert result == DEFAULT_FORMATS

    def test_parse_enabled_formats_when_mix_valid_invalid_then_returns_only_valid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test parse_enabled_formats with mix of valid and invalid formats.

        Tests: Partial validation
        How: Set MCP_CONFIG_FORMATS with some valid and some invalid
        Why: Verify valid formats are parsed, invalid ones ignored
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "json,invalid,yaml,badformat")

        result = parse_enabled_formats()

        assert len(result) == 2
        assert FormatType.JSON in result
        assert FormatType.YAML in result


class TestIsFormatEnabled:
    """Test is_format_enabled function."""

    def test_is_format_enabled_when_yaml_then_returns_true(
        self, clean_environment: None
    ) -> None:
        """Test YAML is enabled by default.

        Tests: Default YAML support
        How: Check is_format_enabled for yaml
        Why: Verify YAML in default formats
        """
        result = is_format_enabled("yaml")

        assert result is True

    def test_is_format_enabled_when_toml_then_returns_true(
        self, clean_environment: None
    ) -> None:
        """Test TOML is enabled by default.

        Tests: Default TOML support
        How: Check is_format_enabled for toml
        Why: Verify TOML in default formats
        """
        result = is_format_enabled("toml")

        assert result is True

    def test_is_format_enabled_when_nobody_reads_the_format_then_returns_false(
        self, clean_environment: None
    ) -> None:
        """Test that an unknown format is not enabled.

        Tests: Unknown format exclusion
        How: Check is_format_enabled for xml
        Why: The program reads no XML
        """
        result = is_format_enabled("xml")

        assert result is False

    def test_is_format_enabled_when_mixed_case_then_returns_true(
        self, clean_environment: None
    ) -> None:
        """Test is_format_enabled is case-insensitive.

        Tests: Case-insensitive format checking
        How: Check various case variations
        Why: Ensure user-friendly API
        """
        assert is_format_enabled("JSON") is True
        assert is_format_enabled("Json") is True
        assert is_format_enabled("json") is True
        assert is_format_enabled("YAML") is True

    def test_is_format_enabled_when_env_restricts_formats_then_respects_config(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test is_format_enabled respects environment configuration.

        Tests: Environment-based filtering
        How: Set MCP_CONFIG_FORMATS and check format
        Why: Verify environment controls format availability
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "json")

        json_enabled = is_format_enabled("json")
        yaml_enabled = is_format_enabled("yaml")

        assert json_enabled is True
        assert yaml_enabled is False


class TestGetEnabledFormatsStr:
    """Test get_enabled_formats_str function."""

    def test_get_enabled_formats_str_when_default_then_returns_all_formats(
        self, clean_environment: None
    ) -> None:
        """Test get_enabled_formats_str returns default formats as string.

        Tests: Default formats string representation
        How: Call get_enabled_formats_str with default config
        Why: Verify string representation of defaults
        """
        result = get_enabled_formats_str()

        assert result == "json,yaml,toml"

    def test_get_enabled_formats_str_when_custom_config_then_returns_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_enabled_formats_str with custom configuration.

        Tests: Custom format string representation
        How: Set MCP_CONFIG_FORMATS and get string
        Why: Verify string representation matches config
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "yaml,xml,json")

        result = get_enabled_formats_str()

        assert result == "yaml,json"

    def test_get_enabled_formats_str_when_single_format_then_returns_single(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test get_enabled_formats_str with single format.

        Tests: Single format string representation
        How: Set single format and get string
        Why: Verify single format string handling
        """
        monkeypatch.setenv("MCP_CONFIG_FORMATS", "json")

        result = get_enabled_formats_str()

        assert result == "json"
