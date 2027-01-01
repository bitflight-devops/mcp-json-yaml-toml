#!/bin/sh
# again.sh WORK REPOSITORY: repeat the measurements of reports/validator-own.md. Takes about a minute.
# WORK is the folder that data/setup.sh filled. REPOSITORY is a checkout with its .venv
set -eu
cd "$(dirname "$0")"; S=$1; PY=$2/.venv/bin/python; STORE=$S/schemastore/src
export PYTHONDONTWRITEBYTECODE=1
./build.sh; mkdir -p bench
for s in suite7 suite2020; do echo "== official tests, $s"; python3 -I score.py "$PWD/suite.sh" "$S/$s.jsonl" 0 | head -3; done
for f in store0 mut0; do echo "== $f against jsonschema-rs and jsonschema"; ./jyt-core suite "$S/$f.jsonl" > bench/$f.out; $PY -I compare.py "$S/$f.jsonl" bench/$f.out 0 | head -1; done
echo "== patterns against node"; node patterns.js "$S/store0.jsonl" bench/pattern_cases.jsonl; ./jyt-core suite bench/pattern_cases.jsonl > bench/pattern.out; python3 -I pattern_score.py | head -1
echo "== times"; python3 -I makebench.py "$S/packages" "$STORE/schemas/json" bench; ./bench.sh "$STORE"
$PY today.py "[[\"1.6 KB JSON\",\"bench/small.json\",\"bench/workflow.schema.json\"],[\"YAML, schema 7.6 MB\",\"$STORE/test/kestra-0.19.0/hello_world.yaml\",\"$STORE/schemas/json/kestra-0.19.0.json\"],[\"50 MB JSON Lines\",\"bench/big.jsonl\",\"bench/workflow.schema.json\"]]"
$PY workflows.py
echo "== hostile"; for s in many loop; do ./jyt-core check demo/text.json --schema demo/$s.schema.json | cut -c1-160; done
(ulimit -s 1024; for s in deep worst union; do ./jyt-core check demo/deep5000.json --schema demo/$s.schema.json | cut -c1-25; done)
