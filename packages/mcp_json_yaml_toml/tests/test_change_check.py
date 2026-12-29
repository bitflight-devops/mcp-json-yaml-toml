"""Tests for the check that the Claude Code hook runs after each edit."""

from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from mcp_json_yaml_toml.tools.claude_code import check_changed_files

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def config(tmp_path: Path) -> Path:
    schema = tmp_path / "app.schema.json"
    schema.write_text('{"properties": {"mode": {"enum": ["fast", "slow"]}}}', "utf-8")
    config = tmp_path / "app.json"
    config.write_text(
        json.dumps({"$schema": schema.as_uri(), "mode": "turbo"}), encoding="utf-8"
    )
    return config


def context(result: str) -> str:
    return json.loads(result)["hookSpecificOutput"]["additionalContext"]


def test_check_when_an_edit_tool_broke_the_schema_then_reports_the_allowed_values(
    config: Path,
) -> None:
    result = check_changed_files(str(config.parent), file_path=str(config))

    assert "'turbo' is not one of ['fast', 'slow']" in context(result)


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c \"open('app.json', 'w').write(x)\"",
        "sed -i s/fast/turbo/ ./app.json && echo done",
        "cat > app.json <<'EOF'\n{}\nEOF",
    ],
)
def test_check_when_a_command_names_the_file_that_it_changed_then_reports_it(
    config: Path, command: str
) -> None:
    result = check_changed_files(str(config.parent), command=command, duration_ms=50)

    assert str(config) in context(result)


def test_check_when_a_command_only_read_the_file_then_says_nothing(
    config: Path,
) -> None:
    os.utime(config, (1, 1))

    result = check_changed_files(
        str(config.parent), command="cat app.json", duration_ms=50
    )

    assert result == "{}"


@pytest.mark.parametrize(
    "content", ['{"mode": "fast"}', '{"mode": "turbo" // why\n}', "\xff"]
)
def test_check_when_the_file_is_fine_or_unreadable_then_says_nothing(
    config: Path, content: str
) -> None:
    config.write_bytes(content.encode("latin-1"))

    assert check_changed_files(str(config.parent), file_path=str(config)) == "{}"


def test_check_when_the_last_commit_had_the_same_errors_then_says_nothing(
    config: Path,
) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x", "--no-gpg-sign"]):
        subprocess.run([*git, *args], cwd=config.parent, check=True)
    config.write_text(
        json.dumps({**json.loads(config.read_text("utf-8")), "n": 1}), encoding="utf-8"
    )

    assert check_changed_files(str(config.parent), file_path=str(config)) == "{}"
