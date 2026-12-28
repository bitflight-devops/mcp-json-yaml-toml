"""Tests for SET operation type preservation across JSON, YAML, and TOML files.

This module verifies that the `data` tool's SET operation correctly preserves
value types when writing to files. By default the tool parses `value` as JSON, so
`3.11` is written as a number. `"3.11"` with inner quotes, or `3.11` with
`value_type="string"`, is written as a string.

Tests: Type preservation in SET operations via actual MCP JSON-RPC protocol
How: Create fixtures with known types, call MCP tools via subprocess, verify types
Why: Direct function calls bypass the protocol layer that clients use
"""

from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import execute_yq

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

pytestmark = pytest.mark.e2e


@pytest.fixture
def json_config_with_types(tmp_path: Path) -> Path:
    """Create JSON config file with various value types for testing.

    Returns:
        Path to created JSON config file with all testable types
    """
    config_data = {
        "string_value": "hello",
        "string_numeric": "3.11",
        "string_integer": "42",
        "string_bool": "true",
        "integer_value": 42,
        "float_value": math.pi,
        "float_whole": 3.0,
        "bool_true": True,
        "bool_false": False,
        "null_value": None,
        "array_strings": ["a", "b", "c"],
        "array_integers": [1, 2, 3],
        "object_value": {"nested": "value", "count": 10},
    }

    file_path = tmp_path / "config.json"
    file_path.write_text(json.dumps(config_data, indent=2), encoding="utf-8")
    return file_path


@pytest.fixture
def yaml_config_with_types(tmp_path: Path) -> Path:
    """Create YAML config file with various value types for testing.

    Returns:
        Path to created YAML config file with all testable types
    """
    yaml_content = """string_value: "hello"
string_numeric: "3.11"
string_integer: "42"
string_bool: "true"
integer_value: 42
float_value: 3.14
float_whole: 3.0
bool_true: true
bool_false: false
null_value: null
array_strings:
  - "a"
  - "b"
  - "c"
array_integers:
  - 1
  - 2
  - 3
object_value:
  nested: "value"
  count: 10
"""

    file_path = tmp_path / "config.yaml"
    file_path.write_text(yaml_content, encoding="utf-8")
    return file_path


@pytest.fixture
def toml_config_with_types(tmp_path: Path) -> Path:
    """Create TOML config file with various value types for testing.

    Returns:
        Path to created TOML config file with all testable types
    """
    toml_content = """string_value = "hello"
string_numeric = "3.11"
string_integer = "42"
string_bool = "true"
integer_value = 42
float_value = 3.14
float_whole = 3.0
bool_true = true
bool_false = false
array_strings = ["a", "b", "c"]
array_integers = [1, 2, 3]

[object_value]
nested = "value"
count = 10
"""

    file_path = tmp_path / "config.toml"
    file_path.write_text(toml_content, encoding="utf-8")
    return file_path


def get_value_via_protocol(
    mcp_client: MCPClient, file_path: Path, key_path: str
) -> Any:
    """Get a value from config file using the MCP protocol.

    Always requests JSON output format to get properly parsed Python types.

    Args:
        mcp_client: MCP client connected via JSON-RPC protocol
        file_path: Path to file
        key_path: Dot-separated key path

    Returns:
        The value at the specified key path as a Python object
    """
    result = mcp_client.call_tool(
        "data",
        {
            "file_path": str(file_path),
            "operation": "get",
            "key_path": key_path,
            "output_format": "json",
        },
    )
    return result["result"]


def set_value_via_protocol(
    mcp_client: MCPClient, file_path: Path, key_path: str, json_value: str
) -> dict[str, Any]:
    """Set a value in config file using the MCP protocol.

    Args:
        mcp_client: MCP client connected via JSON-RPC protocol
        file_path: Path to file
        key_path: Dot-separated key path
        json_value: Value as JSON string

    Returns:
        Result dictionary from data tool
    """
    return mcp_client.call_tool(
        "data",
        {
            "file_path": str(file_path),
            "operation": "set",
            "key_path": key_path,
            "value": json_value,
        },
    )


def read_file_and_parse_value(file_path: Path, key_path: str) -> Any:
    """Read file directly and extract value to verify actual file content.

    This bypasses the MCP server completely to verify what was actually
    written to the file.

    Args:
        file_path: Path to file
        key_path: Dot-separated key path (supports simple single-level keys)

    Returns:
        The value from the file
    """
    suffix = file_path.suffix.lower()
    content = file_path.read_text(encoding="utf-8")

    if suffix == ".json":
        data = json.loads(content)
        return data[key_path]
    if suffix in (".yaml", ".yml"):
        data = execute_yq(".", input_data=content, input_format=FormatType.YAML).data
        return data[key_path]
    if suffix == ".toml":
        import tomlkit

        data = tomlkit.parse(content)
        return data[key_path]
    error_msg = f"Unsupported file format: {suffix}"
    raise ValueError(error_msg)


class TestStringTypePreservation:
    """Test that string values remain strings after SET operations via MCP protocol."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_plain_string(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves plain string type via MCP protocol.

        Tests: Plain string type preservation through MCP JSON-RPC protocol
        How: Set a new string value via protocol, verify it remains a string
        Why: Basic string handling must work correctly through the full protocol stack
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "string_value", '"world"')

        actual_value = read_file_and_parse_value(file_path, "string_value")
        assert isinstance(actual_value, str), (
            f"Expected str, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == "world"

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_numeric_looking_string(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves string that looks like a float via MCP protocol.

        Tests: Numeric-looking string type preservation through MCP protocol
        How: Set string "3.12" via protocol, verify it does NOT become float 3.12
        Why: Version strings like "3.11" must remain strings through the protocol

        Note: The value has inner quotes, so it is parsed as a JSON string.
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "string_numeric", '"3.12"')

        actual_value = read_file_and_parse_value(file_path, "string_numeric")
        assert isinstance(actual_value, str), (
            f"Type coercion bug in {file_format} via MCP protocol: "
            f"Expected str, got {type(actual_value).__name__}: {actual_value!r}. "
            f"String '3.12' was incorrectly converted to {type(actual_value).__name__} "
            f"when passing through MCP JSON-RPC protocol."
        )
        assert actual_value == "3.12"

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_integer_looking_string(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves string that looks like an integer via MCP protocol.

        Tests: Integer-looking string type preservation through MCP protocol
        How: Set string "99" via protocol, verify it does NOT become integer 99
        Why: Strings like "42" or port numbers as strings must remain strings
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "string_integer", '"99"')

        actual_value = read_file_and_parse_value(file_path, "string_integer")
        assert isinstance(actual_value, str), (
            f"Type coercion bug in {file_format} via MCP protocol: "
            f"Expected str, got {type(actual_value).__name__}: {actual_value!r}. "
            f"String '99' was incorrectly converted to {type(actual_value).__name__}."
        )
        assert actual_value == "99"

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_bool_looking_string(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves string that looks like a boolean via MCP protocol.

        Tests: Boolean-looking string type preservation through MCP protocol
        How: Set string "false" via protocol, verify it does NOT become boolean false
        Why: String values that match boolean keywords must remain strings
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "string_bool", '"false"')

        actual_value = read_file_and_parse_value(file_path, "string_bool")
        assert isinstance(actual_value, str), (
            f"Type coercion bug in {file_format} via MCP protocol: "
            f"Expected str, got {type(actual_value).__name__}: {actual_value!r}. "
            f"String 'false' was incorrectly converted to {type(actual_value).__name__}."
        )
        assert actual_value == "false"


class TestNumericTypePreservation:
    """Test that numeric values maintain their types after SET operations via MCP protocol."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_integer_value(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves integer type via MCP protocol.

        Tests: Integer type preservation through MCP JSON-RPC protocol
        How: Set a new integer value via protocol, verify it remains an integer
        Why: Integer values must not become strings or floats through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "integer_value", "100")

        actual_value = read_file_and_parse_value(file_path, "integer_value")
        assert isinstance(actual_value, int), (
            f"Expected int, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == 100

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_float_value(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves float type via MCP protocol.

        Tests: Float type preservation through MCP JSON-RPC protocol
        How: Set a new float value via protocol, verify it remains a float
        Why: Float values must maintain precision through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "float_value", str(math.e))

        actual_value = read_file_and_parse_value(file_path, "float_value")
        assert isinstance(actual_value, float), (
            f"Expected float, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert abs(actual_value - math.e) < 0.0001

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_whole_number_float(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves whole number as float via MCP protocol.

        Tests: Whole number float type preservation through MCP protocol
        How: Set float 5.0 via protocol, verify it remains float (not integer 5)
        Why: Explicit floats like 3.0 should remain floats through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "float_whole", "5.0")

        actual_value = read_file_and_parse_value(file_path, "float_whole")
        assert isinstance(actual_value, float), (
            f"Expected float, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == pytest.approx(5.0)


class TestBooleanTypePreservation:
    """Test that boolean values maintain their types after SET operations via MCP protocol."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_true_value(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves boolean true via MCP protocol.

        Tests: Boolean true type preservation through MCP protocol
        How: Set true value via protocol, verify it is boolean True, not string "true"
        Why: Boolean values must remain booleans through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "bool_false", "true")

        actual_value = read_file_and_parse_value(file_path, "bool_false")
        assert isinstance(actual_value, bool), (
            f"Expected bool, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value is True

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_false_value(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves boolean false via MCP protocol.

        Tests: Boolean false type preservation through MCP protocol
        How: Set false value via protocol, verify it is boolean False, not string "false"
        Why: Boolean values must remain booleans through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "bool_true", "false")

        actual_value = read_file_and_parse_value(file_path, "bool_true")
        assert isinstance(actual_value, bool), (
            f"Expected bool, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value is False


class TestNullTypePreservation:
    """Test that null values maintain their types after SET operations via MCP protocol."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml"])
    def test_set_null_value(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves null type via MCP protocol.

        Tests: Null type preservation through MCP protocol
        How: Set null value via protocol, verify it is None, not string "null"
        Why: Null values must remain null through the protocol

        Note: TOML does not have a native null type, so excluded from this test.
        """
        config_map = {"json": json_config_with_types, "yaml": yaml_config_with_types}
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "string_value", "null")

        actual_value = read_file_and_parse_value(file_path, "string_value")
        assert actual_value is None, (
            f"Expected None, got {type(actual_value).__name__}: {actual_value!r}"
        )


class TestComplexTypePreservation:
    """Test that arrays and objects maintain their types after SET operations via MCP protocol."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_array_of_strings(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves array of strings via MCP protocol.

        Tests: Array type preservation through MCP protocol
        How: Set a new array via protocol, verify elements remain strings
        Why: Array contents must maintain their types through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(
            mcp_client, file_path, "array_strings", '["x", "y", "z"]'
        )

        actual_value = read_file_and_parse_value(file_path, "array_strings")
        assert isinstance(actual_value, list), (
            f"Expected list, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert list(actual_value) == ["x", "y", "z"]
        for item in actual_value:
            assert isinstance(item, str), (
                f"Array item should be str, got {type(item).__name__}"
            )

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_set_array_of_integers(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves array of integers via MCP protocol.

        Tests: Array with integers type preservation through MCP protocol
        How: Set a new array via protocol, verify elements remain integers
        Why: Numeric arrays must maintain element types through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        set_value_via_protocol(mcp_client, file_path, "array_integers", "[10, 20, 30]")

        actual_value = read_file_and_parse_value(file_path, "array_integers")
        assert isinstance(actual_value, list), (
            f"Expected list, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert list(actual_value) == [10, 20, 30]
        for item in actual_value:
            assert isinstance(item, int), (
                f"Array item should be int, got {type(item).__name__}"
            )

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml"])
    def test_set_object_value(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test SET preserves object/dict value via MCP protocol.

        Tests: Object type preservation through MCP protocol
        How: Set a new object via protocol, verify it remains a dict with correct types
        Why: Nested objects must maintain their structure and value types through the protocol

        Note: TOML is not covered here. test_toml_write.py sets a TOML table.
        """
        config_map = {"json": json_config_with_types, "yaml": yaml_config_with_types}
        file_path = config_map[file_format]

        set_value_via_protocol(
            mcp_client, file_path, "object_value", '{"key": "val", "num": 42}'
        )

        actual_value = read_file_and_parse_value(file_path, "object_value")
        assert isinstance(actual_value, dict), (
            f"Expected dict, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value["key"] == "val"
        assert isinstance(actual_value["key"], str)
        assert actual_value["num"] == 42
        assert isinstance(actual_value["num"], int)


class TestNumericLookingStringEdgeCases:
    """Additional edge case tests for strings that could be misinterpreted as numbers via MCP protocol."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize(
        "string_value",
        [
            "3.11",  # Python version
            "1.0.0",  # Semantic version
            "192.168.1.1",  # IP address
            "+42",  # Signed integer
            "-3.14",  # Negative float
            "1e10",  # Scientific notation
            "0x1A",  # Hex notation
            "007",  # Leading zeros
            "3.",  # Trailing decimal
            ".5",  # Leading decimal
        ],
    )
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_numeric_looking_strings_preserved(
        self,
        string_value: str,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test that various numeric-looking strings remain strings via MCP protocol.

        Tests: Edge case string type preservation through MCP protocol
        How: Set strings that look like numbers via protocol, verify they remain strings
        Why: Version strings, IPs, and other numeric-looking data must stay strings
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        json_encoded_value = json.dumps(string_value)
        set_value_via_protocol(
            mcp_client, file_path, "string_value", json_encoded_value
        )

        actual_value = read_file_and_parse_value(file_path, "string_value")
        assert isinstance(actual_value, str), (
            f"Type coercion bug for '{string_value}' in {file_format} via MCP protocol: "
            f"Expected str, got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == string_value


class TestRoundTripTypePreservation:
    """Test that types survive a full round-trip (set via protocol -> read file)."""

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_roundtrip_preserves_all_types(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test that all value types survive a set-via-protocol -> read-file cycle.

        Tests: Full round-trip type preservation through MCP protocol
        How: Set values via protocol, read file directly to verify types preserved
        Why: Configuration management requires type fidelity through the protocol
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        test_cases: list[tuple[str, str, type, Any]] = [
            ("string_value", '"updated"', str, "updated"),
            ("string_numeric", '"4.0"', str, "4.0"),
            ("integer_value", "999", int, 999),
            ("float_value", "1.5", float, 1.5),
            ("bool_true", "false", bool, False),
            ("array_strings", '["p", "q"]', list, ["p", "q"]),
        ]

        for key, json_value, expected_type, expected_value in test_cases:
            set_value_via_protocol(mcp_client, file_path, key, json_value)
            actual_value = read_file_and_parse_value(file_path, key)

            # TOML may return special list type
            if expected_type is list:
                assert isinstance(actual_value, (list, tuple)), (
                    f"Round-trip type mismatch for '{key}' in {file_format}: "
                    f"Expected list-like, got {type(actual_value).__name__}: {actual_value!r}"
                )
                assert list(actual_value) == expected_value, (
                    f"Value mismatch for '{key}': expected {expected_value!r}, got {list(actual_value)!r}"
                )
            else:
                assert isinstance(actual_value, expected_type), (
                    f"Round-trip type mismatch for '{key}' in {file_format}: "
                    f"Expected {expected_type.__name__}, got {type(actual_value).__name__}: {actual_value!r}"
                )
                assert actual_value == expected_value, (
                    f"Value mismatch for '{key}': expected {expected_value!r}, got {actual_value!r}"
                )


class TestAIAgentUsagePatterns:
    """Tests for setting strings the way AI agents naturally send them.

    AI agents naturally send values like `value="3.12"` when they want to set
    a string value. By default the server parses `value` as JSON, so this sets
    the number 3.12. With `value_type="string"` the server takes `value`
    literally, so agents do not have to JSON-encode it as `value='"3.12"'`.
    """

    @pytest.mark.protocol
    @pytest.mark.integration
    def test_ai_agent_sets_python_version_string_toml(
        self, toml_config_with_types: Path, mcp_client: MCPClient
    ) -> None:
        """Test AI agent setting Python version string in TOML using value_type parameter.

        Tests: AI agent usage pattern for setting version strings with value_type
        How: Send value="3.12" with value_type="string", verify file content
        Why: Demonstrates that value_type parameter solves the type coercion bug

        Scenario:
        AI agent wants to set `pythonVersion = "3.12"` in pyproject.toml.
        Agent sends: {"value": "3.12", "value_type": "string"}
        Result: File contains `pythonVersion = "3.12"` (a string as intended).
        """
        # TOML is where the bug was originally observed
        file_path = toml_config_with_types

        mcp_client.call_tool(
            "data",
            {
                "file_path": str(file_path),
                "operation": "set",
                "key_path": "string_numeric",
                "value": "3.12",
                "value_type": "string",
            },
        )

        actual_value = read_file_and_parse_value(file_path, "string_numeric")

        assert isinstance(actual_value, str), (
            f"Expected str with value_type='string', got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == "3.12"

    @pytest.mark.protocol
    @pytest.mark.integration
    def test_ai_agent_sets_port_as_string_yaml(
        self, yaml_config_with_types: Path, mcp_client: MCPClient
    ) -> None:
        """Test AI agent setting port number as string in YAML using value_type parameter.

        Tests: AI agent usage pattern for setting port strings with value_type
        How: Send value="8080" with value_type="string", verify file content
        Why: Demonstrates that value_type parameter solves the type coercion bug

        Scenario:
        AI agent wants to set `port: "8080"` (string) in a config.
        Agent sends: {"value": "8080", "value_type": "string"}
        Result: File contains `port: "8080"` (a string as intended).
        """
        file_path = yaml_config_with_types

        mcp_client.call_tool(
            "data",
            {
                "file_path": str(file_path),
                "operation": "set",
                "key_path": "string_integer",
                "value": "8080",
                "value_type": "string",
            },
        )

        actual_value = read_file_and_parse_value(file_path, "string_integer")

        assert isinstance(actual_value, str), (
            f"Expected str with value_type='string', got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == "8080"

    @pytest.mark.protocol
    @pytest.mark.integration
    def test_ai_agent_sets_enabled_as_literal_string_json(
        self, json_config_with_types: Path, mcp_client: MCPClient
    ) -> None:
        """Test AI agent setting 'true' as literal string in JSON using value_type parameter.

        Tests: AI agent usage pattern for setting boolean-looking strings with value_type
        How: Send value="true" with value_type="string", verify file content
        Why: Demonstrates that value_type parameter solves the type coercion bug

        Scenario:
        AI agent wants to set `enabled: "true"` (the string literal, not boolean).
        Agent sends: {"value": "true", "value_type": "string"}
        Result: File contains `enabled: "true"` (string as intended).
        """
        file_path = json_config_with_types

        mcp_client.call_tool(
            "data",
            {
                "file_path": str(file_path),
                "operation": "set",
                "key_path": "string_bool",
                "value": "true",
                "value_type": "string",
            },
        )

        actual_value = read_file_and_parse_value(file_path, "string_bool")

        assert isinstance(actual_value, str), (
            f"Expected str with value_type='string', got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == "true"

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("file_format", ["json", "yaml"])
    def test_ai_agent_sets_null_as_literal_string(
        self,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test AI agent setting 'null' as literal string using value_type parameter.

        Tests: AI agent usage pattern for setting null-looking strings with value_type
        How: Send value="null" with value_type="string", verify file content
        Why: Demonstrates that value_type parameter solves the type coercion bug

        Scenario:
        AI agent wants to set a field to the literal string "null" (e.g., for display).
        Agent sends: {"value": "null", "value_type": "string"}
        Result: File contains the string "null" (not None/null).
        """
        config_map = {"json": json_config_with_types, "yaml": yaml_config_with_types}
        file_path = config_map[file_format]

        mcp_client.call_tool(
            "data",
            {
                "file_path": str(file_path),
                "operation": "set",
                "key_path": "string_value",
                "value": "null",
                "value_type": "string",
            },
        )

        actual_value = read_file_and_parse_value(file_path, "string_value")

        assert actual_value is not None, "Expected str 'null', got None"
        assert isinstance(actual_value, str), (
            f"Expected str with value_type='string', got {type(actual_value).__name__}: {actual_value!r}"
        )
        assert actual_value == "null"


class TestAIAgentVersionStrings:
    """Tests specifically for version string handling - a common AI agent use case.

    Version strings like "3.11", "1.0.0", "2.7" are extremely common in configuration
    files (pyproject.toml, package.json equivalents, CI configs). AI agents frequently
    need to modify these values.

    These tests verify that `value_type="string"` keeps version strings as they
    are, and that without it a version that is not valid JSON is an error.
    """

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("version_string", ["3.11", "3.0", "2", "10"])
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_ai_agent_simple_version_strings(
        self,
        version_string: str,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test AI agent setting simple version strings using value_type parameter.

        Tests: AI agent usage pattern for simple version strings with value_type
        How: Send version strings with value_type="string", verify file content
        Why: Demonstrates that value_type parameter solves the type coercion bug

        These version strings look like valid numbers to JSON parsing, but with
        value_type="string" they are preserved as strings.
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        mcp_client.call_tool(
            "data",
            {
                "file_path": str(file_path),
                "operation": "set",
                "key_path": "string_numeric",
                "value": version_string,
                "value_type": "string",
            },
        )

        actual_value = read_file_and_parse_value(file_path, "string_numeric")

        assert isinstance(actual_value, str), (
            f"Expected str with value_type='string', got {type(actual_value).__name__} ({actual_value!r}) in {file_format}"
        )
        assert actual_value == version_string

    @pytest.mark.protocol
    @pytest.mark.integration
    @pytest.mark.parametrize("version_string", ["1.0.0", "v1.2.3", "2024.01.15"])
    @pytest.mark.parametrize("file_format", ["json", "yaml", "toml"])
    def test_ai_agent_complex_version_strings_fail_with_parse_error(
        self,
        version_string: str,
        file_format: str,
        json_config_with_types: Path,
        yaml_config_with_types: Path,
        toml_config_with_types: Path,
        mcp_client: MCPClient,
    ) -> None:
        """Test AI agent setting complex version strings fails with JSON parse error.

        Tests: AI agent usage pattern for semver and complex version strings
        How: Send version strings that are not valid JSON, expect MCP error response
        Why: Demonstrates that AI agents get an error for some strings but not others

        These version strings are NOT valid JSON numbers, so orjson.loads()
        fails with a parse error. This is a DIFFERENT failure mode than
        the type coercion bug - these at least fail loudly.

        Note: MCP returns errors with isError=true in the result, not as protocol
        errors. The error message is returned as text content, not JSON.
        """
        config_map = {
            "json": json_config_with_types,
            "yaml": yaml_config_with_types,
            "toml": toml_config_with_types,
        }
        file_path = config_map[file_format]

        response = mcp_client._send_request(
            "tools/call",
            {
                "name": "data",
                "arguments": {
                    "file_path": str(file_path),
                    "operation": "set",
                    "key_path": "string_value",
                    "value": version_string,
                },
            },
        )

        result = response.get("result", {})
        is_error = result.get("isError", False)
        content = result.get("content", [])
        error_text = content[0].get("text", "") if content else ""

        assert is_error is True, (
            f"Expected MCP to return isError=true for invalid JSON value '{version_string}', "
            f"but got isError={is_error}. Response: {response}"
        )
        assert "Invalid JSON value" in error_text, (
            f"Expected error message to contain 'Invalid JSON value' for '{version_string}', but got: {error_text}"
        )
