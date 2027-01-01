import json,glob,os,sys,re
root,out,drafts=sys.argv[1],sys.argv[2],sys.argv[3].split(',')
def compat(spec,v):
    if not spec: return True
    ok=True
    for c in spec.split(','):
        if c.startswith('<='): n=int(c[2:]); ok=v<=n
        elif c.startswith('='): n=int(c[1:]); ok=v==n
        else: n=int(c); ok=v>=n
        if v<=n: break
    return ok
URI={'7':'http://json-schema.org/draft-07/schema#','2020':'https://json-schema.org/draft/2020-12/schema'}
f=open(out,'w'); n=0
for d in drafts:
    for p in sorted(glob.glob(root+'/validation/tests/*.json')+glob.glob(root+'/validation/tests/optional/*.json')):
        name=os.path.relpath(p,root+'/validation/tests')
        for c in json.load(open(p),parse_float=lambda s:'@@NUM'+s+'@@')['tests']:
            if not compat(c.get('compatibility'),int(d)): continue
            s=c['schema']
            tags=c.get('tags',[])
            if isinstance(s,dict) and '$schema' not in s: s={'$schema':URI[d],**s}
            f.write(re.sub(r'"@@NUM(.*?)@@"',r'\1',json.dumps({'file':name,'desc':c['description'],'draft':d,'tags':tags,'format':'format-assertion' in tags,'schema':s,'ext':c.get('externalSchemas',{}),'data':[t['data'] for t in c['tests']],'want':[t['valid'] for t in c['tests']],'tdesc':[t['description'] for t in c['tests']]}))+'\n'); n+=1
print(n)
