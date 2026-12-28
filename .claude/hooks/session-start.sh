#!/bin/bash
set -euo pipefail

cd "${CLAUDE_PROJECT_DIR:-.}"

# Every worktree uses the Git hooks of the root worktree
if [ "$(git rev-parse --git-dir)" == "$(git rev-parse --git-common-dir)" ]; then
    uv run prek install --quiet
fi
