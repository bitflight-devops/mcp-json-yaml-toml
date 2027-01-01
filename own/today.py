"""The check as it is today, in Python, on the same files. Run with the Python of the repository's .venv."""
import sys, time, json
sys.dont_write_bytecode = True
t0 = time.perf_counter()
from pathlib import Path
from mcp_json_yaml_toml.services.file_check import parse_file, check_data
from mcp_json_yaml_toml.formats.base import detect_file_format
print(f'import {(time.perf_counter()-t0)*1000:.0f} ms')
for name, file, schema in json.loads(sys.argv[1]):
    best = 9e9
    for _ in range(3 if 'MB' not in name else 1):
        t = time.perf_counter(); data, _ = parse_file(Path(file), detect_file_format(file)); p = time.perf_counter()
        r = check_data(data, Path(schema), None, float('inf')); e = time.perf_counter()
        if e - t < best: best = e - t; parts = (p - t, e - p)
    print(f'{name:36} {best*1000:9.1f} ms (read {parts[0]*1000:.0f}, check {parts[1]*1000:.0f})  {r.whole_result} {(r.valid_part or r.message)[:200]!r}')
