#!/bin/sh
# Times and memory of the program alone. Argument: the folder of SchemaStore's `src`
cd "$(dirname "$0")"
t() { name=$1; shift; python3 -I - "$name" "$@" <<'P'
import sys, subprocess, time, resource, json
name, *cmd = sys.argv[1:]; best = 9e9
for _ in range(5 if 'MB' in name else 20):
    a = time.perf_counter(); p = subprocess.run(cmd, capture_output=True); best = min(best, time.perf_counter() - a)
out = p.stdout.decode() or p.stderr.decode(); r = json.loads(out) if out.startswith('{') else {'result': out[:200]}
print(f"{name:42} {best*1000:8.1f} ms  {resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss/1024:6.0f} MB  {r['result']} {r.get('checked')} {r.get('invalid')} faults {len(r.get('faults', []))}")
P
}
A=https://json.schemastore.org/github-workflow.json
t "start, and an empty schema refused" ./jyt-core check bench/small.json --schema /dev/null
t "1.6 KB JSON, schema of 124 KB" ./jyt-core check bench/small.json --schema bench/workflow.schema.json --address $A
t "  same, schema not judged" ./jyt-core check bench/small.json --schema bench/workflow.schema.json --address $A --trust yes
t "50 MB JSON Lines" ./jyt-core check bench/big.jsonl --schema bench/workflow.schema.json --address $A
t "50 MB JSON, one list" ./jyt-core check bench/big.json --schema bench/list.schema.json --linked $A bench/workflow.schema.json
t "0.7 KB YAML, schema of 7.6 MB" ./jyt-core check $1/test/kestra-0.19.0/hello_world.yaml --schema $1/schemas/json/kestra-0.19.0.json
t "  same, schema not judged" ./jyt-core check $1/test/kestra-0.19.0/hello_world.yaml --schema $1/schemas/json/kestra-0.19.0.json --trust yes
