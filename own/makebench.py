"""Make the files for the times: real GitHub workflows, 50 MB of them as one list and as JSON Lines."""
import json, sys, os, yaml
src, store, out = sys.argv[1:4]
class L(yaml.CSafeLoader): pass
# YAML 1.2: dates are texts, and `on` is no boolean
L.yaml_implicit_resolvers = {k: [x for x in v if x[0] not in ('tag:yaml.org,2002:timestamp', 'tag:yaml.org,2002:bool')] for k, v in yaml.CSafeLoader.yaml_implicit_resolvers.items()}
L.add_implicit_resolver('tag:yaml.org,2002:bool', __import__('re').compile('^(?:true|false)$'), 'tf')
docs = []; names = open(out + '/workflows.txt', 'w')
for line in open(src + '/names.tsv'):
    h, _, name = line.rstrip('\n').split('\t')[:3]
    if '.github/workflows/' not in name: continue
    p = f'{src}/{h[-3:] if h.endswith("yml") else "yaml"}/{h}'
    try: d = yaml.load(open(p, encoding='utf-8'), L); json.dumps(d)
    except Exception: continue
    if isinstance(d, dict): docs.append(d); names.write(p + '\n')
docs.sort(key=lambda d: len(json.dumps(d))); print(len(docs), 'real workflows')
json.dump(docs[len(docs) // 2], open(out + '/small.json', 'w'), indent=2); print('small', os.path.getsize(out + '/small.json'))
size = i = 0
with open(out + '/big.jsonl', 'w') as l, open(out + '/big.json', 'w') as f:
    f.write('[\n')
    while size < 50_000_000:
        t = json.dumps(docs[i % len(docs)]); l.write(t + '\n'); f.write((',\n' if i else '') + t); size += len(t); i += 1
    f.write('\n]\n')
print(i, 'records', os.path.getsize(out + '/big.jsonl'), os.path.getsize(out + '/big.json'))
s = json.load(open(store + '/github-workflow.json')); json.dump(s, open(out + '/workflow.schema.json', 'w'), indent=2)
json.dump({'$schema': 'http://json-schema.org/draft-07/schema#', 'type': 'array', 'items': {'$ref': s['$id']}}, open(out + '/list.schema.json', 'w'))
print(s['$id'], {r for r in __import__('re').findall(r'"\$ref": "([^"]+)"', json.dumps(s)) if not r.startswith('#')})
