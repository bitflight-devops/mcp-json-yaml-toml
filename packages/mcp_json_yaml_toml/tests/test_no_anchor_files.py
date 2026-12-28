"""Test that files without anchors are NOT optimized."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mcp_json_yaml_toml import server

if TYPE_CHECKING:
    from pathlib import Path

data_fn = server.data


@pytest.mark.integration
def test_no_optimization_for_files_without_anchors(tmp_path: Path) -> None:
    """Test that YAML files without existing anchors are NOT optimized."""
    test_file = tmp_path / "config.yml"
    test_file.write_text("""services:
  web:
    image: nginx
    ports:
      - "80:80"
    restart: always
  api:
    image: nginx
    ports:
      - "80:80"
    restart: always
""")

    result = data_fn(
        file_path=str(test_file),
        operation="set",
        key_path="services.cache",
        value='{"image": "nginx", "ports": ["80:80"], "restart": "always"}',
    )

    assert result["success"] is True
    assert result["result"] == "File modified successfully"

    assert result.get("optimized") is not True

    modified_content = test_file.read_text()
    assert "&" not in modified_content
    assert "*" not in modified_content

    assert "cache:" in modified_content
