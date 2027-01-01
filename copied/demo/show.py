"""Print an answer as a person would read it."""
import json, subprocess, sys
p = subprocess.run(sys.argv[2:], capture_output=True, text=True); f = sys.argv[1]
if p.returncode: sys.exit(p.stderr)
a = json.loads(p.stdout); print(f"{f}: {a['result']}" + (f", needs {a['needs']}" if a["needs"] else ""))
for p in a["problems"] + a["open"]:
    at = f":{p['line']}" if p["line"] else ""
    print(f"{f}{at} {p['path'] or 'the whole file'}: {p['said']}" + (f"  [{p['rule']}]" if p["rule"] else ""))
    for x in p["forms"]: print("      " + x)
