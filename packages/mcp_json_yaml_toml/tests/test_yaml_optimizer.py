"""Tests for YAML optimizer module."""

from __future__ import annotations

import re

from mcp_json_yaml_toml.yaml_optimizer import find_duplicates, optimize_yaml
from mcp_json_yaml_toml.yaml_utils import load_yaml_documents


class TestFindDuplicates:
    """Test duplicate structure detection."""

    def test_find_duplicates_when_simple_dict_then_detects(self) -> None:
        """Test finding duplicate dict structures."""
        data = {
            "job1": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "timeout": "30m",
            },
            "job2": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "timeout": "30m",
            },
            "job3": {"image": "python:3.11"},
        }

        duplicates = find_duplicates(data)

        assert len(duplicates) == 1

        duplicate_group = next(iter(duplicates.values()))
        assert len(duplicate_group) == 2

        paths = {path for path, _ in duplicate_group}
        assert paths == {"job1", "job2"}

    def test_find_duplicates_when_nested_then_detects(self) -> None:
        """Test finding nested duplicate structures."""
        data = {
            "services": {
                "web": {"image": "nginx", "ports": ["80:80"], "restart": "always"},
                "api": {"image": "nginx", "ports": ["80:80"], "restart": "always"},
            }
        }

        duplicates = find_duplicates(data)

        assert len(duplicates) >= 1

    def test_find_duplicates_when_below_threshold_then_ignores(self) -> None:
        """Test that small structures below threshold are not flagged."""
        data = {
            "job1": {"name": "test"},  # Only 1 key, below default threshold of 3
            "job2": {"name": "test"},
        }

        duplicates = find_duplicates(data)

        assert len(duplicates) == 0

    def test_find_duplicates_when_single_occurrence_then_ignores(self) -> None:
        """Test that single occurrences are not flagged."""
        data = {
            "job1": {"image": "node:22", "cache": ["node_modules/"], "retry": 1},
            "job2": {"image": "python:3.11", "cache": ["dist/"], "retry": 2},
        }

        duplicates = find_duplicates(data)

        assert len(duplicates) == 0

    def test_find_duplicates_when_list_structures_then_detects(self) -> None:
        """Test finding duplicate list structures."""
        data = {
            "workflow1": {"steps": ["checkout", "npm install", "npm test"]},
            "workflow2": {"steps": ["checkout", "npm install", "npm test"]},
        }

        duplicates = find_duplicates(data)

        paths = [[path for path, _ in group] for group in duplicates.values()]
        assert paths == [["workflow1.steps", "workflow2.steps"]]


class TestAnchorNames:
    """Test the names that shared values get."""

    def test_optimize_when_key_has_a_dash_then_name_has_none(self) -> None:
        block = {"image": "node:22", "retry": 1, "timeout": "30m"}

        optimized = optimize_yaml({"build-prod": block, "build-dev": dict(block)})

        assert optimized is not None
        assert optimized.startswith("build-prod: &build_prod\n")
        assert optimized.endswith("build-dev: *build_prod\n")

    def test_optimize_when_two_keys_share_a_name_then_anchors_differ(self) -> None:
        first = {"image": "node:22", "retry": 1, "timeout": "30m"}
        second = {"image": "python:3.11", "retry": 2, "timeout": "10m"}
        data = {
            "a": {"config": first},
            "b": {"config": second},
            "c": dict(first),
            "d": dict(second),
        }

        optimized = optimize_yaml(data)

        assert optimized is not None
        assert load_yaml_documents(optimized) == [data]
        names = re.findall(r"config: &(\S+)", optimized)
        assert len(names) == 2
        assert names[0] != names[1]


class TestOptimizeYaml:
    """Test YAML optimization."""

    def test_optimize_yaml_when_duplicates_then_creates_anchors(self) -> None:
        """Test that optimization creates anchors and aliases."""
        data = {
            "default_config": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "timeout": "30m",
            },
            "job1": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "timeout": "30m",
            },
            "job2": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "timeout": "30m",
            },
        }

        result = optimize_yaml(data)

        assert result is not None

        assert "&" in result
        assert "*" in result

    def test_optimize_yaml_when_no_duplicates_then_returns_none(self) -> None:
        """Test that optimization returns None when no duplicates found."""
        data = {
            "job1": {"image": "node:22", "script": ["npm test"]},
            "job2": {"image": "python:3.11", "script": ["pytest"]},
        }

        result = optimize_yaml(data)

        assert result is None

    def test_optimize_yaml_when_optimized_then_preserves_data(self) -> None:
        """Test that optimization preserves all data."""
        data = {
            "config": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "env": {"NODE_ENV": "production"},
            },
            "job1": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "env": {"NODE_ENV": "production"},
            },
            "job2": {
                "image": "node:22",
                "cache": {"paths": ["node_modules/"]},
                "env": {"NODE_ENV": "production"},
            },
        }

        result = optimize_yaml(data)

        assert result == (
            "config: &config\n"
            "  image: node:22\n"
            "  cache:\n"
            "    paths:\n"
            "      - node_modules/\n"
            "  env:\n"
            "    NODE_ENV: production\n"
            "job1: *config\n"
            "job2: *config\n"
        )
