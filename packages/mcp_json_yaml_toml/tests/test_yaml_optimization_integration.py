"""Integration tests for YAML anchor optimization."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mcp_json_yaml_toml import server

if TYPE_CHECKING:
    from pathlib import Path

data_fn = server.data


class TestYAMLOptimizationIntegration:
    """Test YAML optimization in the data tool."""

    @pytest.mark.integration
    def test_set_operation_optimizes_yaml(self, tmp_path: Path) -> None:
        """Test that SET operation automatically optimizes YAML files that already use anchors."""
        test_file = tmp_path / "config.yml"
        test_file.write_text("""default: &default_service
  image: nginx
  ports:
    - "80:80"
  restart: always

services:
  web: *default_service
  api: *default_service
""")

        result = data_fn(
            file_path=str(test_file),
            operation="set",
            key_path="services.cache",
            value='{"image": "nginx", "ports": ["80:80"], "restart": "always"}',
        )

        assert result["success"] is True
        assert result["result"] == "File modified successfully"

        assert result.get("optimized") is True

        modified_content = test_file.read_text()
        assert "&" in modified_content
        assert "*" in modified_content

    @pytest.mark.integration
    def test_set_operation_preserves_existing_anchors(self, tmp_path: Path) -> None:
        """Test that existing anchors are preserved."""
        test_file = tmp_path / ".gitlab-ci.yml"
        test_file.write_text("""default: &default
  image: node:22
  cache:
    paths:
      - node_modules/
  timeout: 30m

job1:
  <<: *default
  script:
    - npm test
""")

        result = data_fn(
            file_path=str(test_file),
            operation="set",
            key_path="job2",
            value='{"image": "node:22", "cache": {"paths": ["node_modules/"]}, "timeout": "30m", "script": ["npm build"]}',
        )

        assert result["success"] is True

        modified_content = test_file.read_text()

        assert "&" in modified_content
        assert "*" in modified_content
