"""Tests for TOML write operations."""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml import server

if TYPE_CHECKING:
    from pathlib import Path

data_fn = server.data


class TestTOMLWriteOperations:
    """Test TOML SET and DELETE operations using tomli/tomli_w."""

    @pytest.mark.integration
    def test_toml_set_operation(self, tmp_path: Path) -> None:
        """Test that SET operation works for TOML files."""
        # Create a TOML file
        test_file = tmp_path / "config.toml"
        test_file.write_text("""[database]
host = "localhost"
port = 5432
""")

        # Add a new key
        result = data_fn(
            file_path=str(test_file),
            operation="set",
            key_path="database.username",
            value='"admin"',
        )

        # Should succeed
        assert result["success"] is True
        assert result["result"] == "File modified successfully"

        # Read the file and verify
        modified_content = test_file.read_text()
        assert "username" in modified_content
        assert "admin" in modified_content

    @pytest.mark.integration
    def test_toml_set_nested_table(self, tmp_path: Path) -> None:
        """Test setting a nested table in TOML."""
        test_file = tmp_path / "config.toml"
        test_file.write_text("""[app]
name = "myapp"
""")

        # Add nested config
        result = data_fn(
            file_path=str(test_file),
            operation="set",
            key_path="app.database",
            value='{"host": "localhost", "port": 5432}',
        )

        assert result["success"] is True

        # Verify
        modified_content = test_file.read_text()
        assert "[app.database]" in modified_content
        assert "localhost" in modified_content

    @pytest.mark.integration
    def test_toml_delete_operation(self, tmp_path: Path) -> None:
        """Test that DELETE operation works for TOML files."""
        test_file = tmp_path / "config.toml"
        test_file.write_text("""[database]
host = "localhost"
port = 5432
username = "admin"
""")

        # Delete a key
        result = data_fn(
            file_path=str(test_file), operation="delete", key_path="database.username"
        )

        # Should succeed
        assert result["success"] is True
        assert result["result"] == "File modified successfully"

        # Read the file and verify
        modified_content = test_file.read_text()
        assert "username" not in modified_content
        assert "host" in modified_content  # Other keys should remain


@pytest.mark.integration
@pytest.mark.parametrize(
    ("key_path", "expected"),
    [
        ("n[0]", [9, {"a": 2}]),
        ("n[1]", [{"a": 1}, 9]),
        ("n[2]", [{"a": 1}, {"a": 2}, 9]),
    ],
)
def test_toml_set_when_array_of_tables_becomes_mixed_then_writes_inline_array(
    tmp_path: Path, key_path: str, expected: list[Any]
) -> None:
    """The [[name]] syntax cannot hold a number, but an inline array can."""
    source = tmp_path / "source.toml"
    source.write_text(
        "[t]\nx = 1\n\n[[n]]\na = 1\n\n[[n]]\na = 2\n\n[u]\ny = 2\n", encoding="utf-8"
    )

    data_fn(str(source), "set", key_path=key_path, value="9", value_type="number")

    assert tomllib.loads(source.read_text(encoding="utf-8")) == {
        "t": {"x": 1},
        "n": expected,
        "u": {"y": 2},
    }


@pytest.mark.integration
def test_toml_set_when_text_is_not_valid_unicode_then_keeps_the_file(
    tmp_path: Path,
) -> None:
    """A value that cannot be written leaves the file as it was."""
    source = tmp_path / "source.toml"
    source.write_text("keep = 1\n", encoding="utf-8")

    with pytest.raises(ToolError):
        data_fn(str(source), "set", key_path="s", value=r'"\ud800"', value_type="json")

    assert source.read_text(encoding="utf-8") == "keep = 1\n"
