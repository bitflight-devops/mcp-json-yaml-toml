#!/bin/bash
# gate.sh WORKTREE MESSAGE_FILE [REMOTE_BRANCH]: run every check, then commit and push. Stops at the first failure.
# About two minutes, so start it in the background. The checks in Blood run next to the Python tests.
set -euo pipefail
export PREK_SYSTEM_CERTS=true SSL_CERT_DIR=/etc/ssl/certs PATH="$HOME/.blood/bin:$PATH"
message=$(realpath "$2"); log=$(mktemp -d); cd "$1"; echo "logs: $log"
blood_checks() { cd blood; blood check > "$log/check" 2>&1 || { cat "$log/check"; return 1; }; blood lint > "$log/lint" 2>&1 || { grep -v advice "$log/lint"; return 1; }; blood test > "$log/blood" 2>&1 || { tail -20 "$log/blood"; return 1; }; tail -1 "$log/blood"; }
# The hooks can correct files, and then pass the second time
hooks() { uv run prek run > "$log/hooks" 2>&1 || { git add -u; uv run prek run > "$log/hooks" 2>&1 || { grep -A15 Failed "$log/hooks"; return 1; }; }; echo "hooks ok"; }
python_tests() { uv run pytest --no-cov -q packages > "$log/python" 2>&1 || { grep -E "^(FAILED|ERROR)|passed|failed" "$log/python" | cut -c1-200; return 1; }; tail -1 "$log/python"; }
scripts/build_core.sh > "$log/build" 2>&1 || { cat "$log/build"; exit 1; }
git add -A
hooks; git add -u
blood_checks & a=$!
python_tests & b=$!
ok=0; wait $a || ok=1; wait $b || ok=1
[ $ok = 0 ] || exit 1
git diff --quiet || { echo "files changed while the tests ran"; git status --short; exit 1; }
git commit -q -F "$message" > "$log/commit" 2>&1 || { tail -20 "$log/commit"; exit 1; }
git push -q origin "HEAD:${3:-$(git branch --show-current)}"; git log --oneline -1; git status --short
