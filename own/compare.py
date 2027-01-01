"""Compare the program with jsonschema-rs, and with jsonschema where the two differ. Arguments: cases, output of `suite`."""
import json, sys, collections, math
import jsonschema_rs, jsonschema
from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
T = collections.Counter(); why = collections.Counter(); shown = []
for line, out in zip(open(sys.argv[1]), open(sys.argv[2])):
    c = json.loads(line); got = json.loads(out)
    try:
        reg = jsonschema_rs.Registry(list(c['ext'].items())) if c['ext'] else None
        v = jsonschema_rs.validator_for(c['schema'], validate_formats=False, **({'registry': reg} if reg else {}))
        rs = lambda d: v.is_valid(d)
    except Exception as e:
        err = str(e)[:80]; rs = lambda d: err
    py = None
    for d, g, name in zip(c['data'], got, c['tdesc']):
        a = {'true': True, 'false': False}.get(g.split()[0]); T['all'] += 1
        b = rs(d)
        if a is None: T['not checked, library ' + str(b if isinstance(b, bool) else 'refuses')] += 1; why[c['file'], g.split('\n', 1)[1][:170]] += 1; continue
        if not isinstance(b, bool): T['answer, library refuses'] += 1; why[c['file'], 'RS: ' + b] += 1; continue
        T['same' if a == b else 'differ'] += 1; T['ours ' + str(a)] += 1
        if a != b:
            if py is None:
                r = Registry().with_resources([(k, Resource.from_contents(x, default_specification=DRAFT202012)) for k, x in c['ext'].items()])
                py = validator_for(c['schema'])(c['schema'], registry=r)
            try: p = py.is_valid(d)
            except Exception as e: p = str(e)[:60]
            T['differ, jsonschema says ' + ('the same as ours' if p == a else 'the same as rs' if p == b else 'nothing')] += 1
            shown.append((c['file'], name, 'ours', a, 'rs', b, 'py', p, g.split('\n', 1)[1][:200]))
print(dict(T))
for k, n in why.most_common(25): print('  ', n, k)
for x in shown[:int(sys.argv[3]) if len(sys.argv) > 3 else 20]: print('  ', x)
