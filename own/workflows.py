"""The 300 real workflows, by the program and by today's check."""
import sys, json, subprocess, collections, time
sys.dont_write_bytecode = True
from pathlib import Path
from mcp_json_yaml_toml.services.file_check import parse_file, check_data
from mcp_json_yaml_toml.formats.base import detect_file_format
T = collections.Counter(); a = b = 0
for p in open('bench/workflows.txt').read().split():
    t = time.perf_counter(); r = subprocess.run(['./jyt-core', 'check', p, '--schema', 'bench/workflow.schema.json'], capture_output=True); a += time.perf_counter() - t
    ours = json.loads(r.stdout)['result'] if r.returncode == 0 else 'exit %d' % r.returncode
    t = time.perf_counter()
    try: d, _ = parse_file(Path(p), detect_file_format(p)); today = check_data(d, Path('bench/workflow.schema.json'), None, float('inf')).whole_result
    except Exception as e: today = type(e).__name__
    b += time.perf_counter() - t; T[ours, today] += 1
    if ours != today: print(p, ours, '|', today, '|', r.stdout.decode()[:300])
print(dict(T), f'program {a/300*1000:.1f} ms for each file, today {b/300*1000:.1f} ms without its start')
