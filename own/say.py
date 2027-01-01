"""Show a reply of `check` for reading. The reply is on standard input."""
import json, sys
r = json.load(sys.stdin); print(r['result'], '| checked', r['checked'], '| invalid', r['invalid'], '| more', r['more'])
for k in ('faults', 'undecided'):
    for f in r[k]: print(f"  {'line ' + str(f['line']) + ': ' if f['line'] else ''}{f['path']} {f['says']}  [{f['rule']}]" + (f" and {f['times'] - 1} more" if f['times'] > 1 else ''))
for k in ('needs', 'notes'):
    for n in r[k]: print(' ', k + ':', n)
