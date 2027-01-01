#!/bin/bash
# setup.sh WORK [PYTHON]: download the pinned sources into WORK and make the test files there. Takes about a minute.
# PYTHON needs pyyaml: .venv/bin/python of the repository has it. With PACKAGES=all, the collected real files are complete
# (600 MB) and not only what the times need.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); work=$(mkdir -p "$1" && cd "$1" && pwd); py=${2:-python3}
get() { # OWNER/NAME COMMIT FOLDER
  [ -d "$work/$3" ] && return
  mkdir -p "$work/$3.new"; curl -fsSL "https://codeload.github.com/$1/tar.gz/$2" | tar xz --strip-components 1 -C "$work/$3.new"; mv "$work/$3.new" "$work/$3"
}
get json-schema-org/JSON-Schema-Test-Suite b66285956f2f5aa6115e2a320061a6151672c0c6 tests &
get SchemaStore/schemastore 5bedeb98aaf92e7515c3f78d7ed2e8fea31293cc schemastore &
packages="pypi:ansible go:github.com/prometheus/prometheus go:github.com/mikefarah/yq/v4 go:github.com/argoproj/argo-cd/v2 npm:yaml npm:js-yaml"
[ "${PACKAGES:-}" = all ] && packages=$(cat "$here/packages.txt")
[ -f "$work/packages/names.tsv" ] || "$py" -I "$here/get_packages.py" "$work/packages" $packages &
wait
cd "$work"
"$py" -I "$here/mkcases.py" tests suite7.jsonl 7
"$py" -I "$here/mkcases.py" tests suite2020.jsonl 2020
"$py" -I "$here/mkstore.py" schemastore store0.jsonl 0
"$py" -I "$here/mutate.py" store0.jsonl mut0.jsonl
