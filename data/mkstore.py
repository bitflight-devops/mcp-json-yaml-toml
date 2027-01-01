import json,os,sys,glob,re,tomllib,yaml,datetime
R=sys.argv[1]; out=open(sys.argv[2],'w'); fmt=sys.argv[3]=='1'
S=R+'/src/schemas/json/'
class L(yaml.CSafeLoader): pass
L.yaml_implicit_resolvers={k:[x for x in v if x[0] not in('tag:yaml.org,2002:timestamp',)] for k,v in yaml.CSafeLoader.yaml_implicit_resolvers.items()}
def conv(x):
    if isinstance(x,dict): return {(k if isinstance(k,str) else json.dumps(k) if not isinstance(k,(datetime.date,)) else str(k)):conv(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)): return [conv(v) for v in x]
    if isinstance(x,(datetime.datetime,datetime.date,datetime.time)): return x.isoformat()
    return x
def load(p):
    t=open(p,encoding='utf-8-sig').read()
    if p.endswith('.json'): return json.loads(t)
    if p.endswith('.toml'): return conv(tomllib.loads(t))
    return conv(yaml.load(t,L))
def refs(x,o):
    if isinstance(x,dict):
        r=x.get('$ref')
        if isinstance(r,str): o.add(r)
        for v in x.values(): refs(v,o)
    elif isinstance(x,list):
        for v in x: refs(v,o)
skipped=0;n=0;nf=0;un=set()
for name in sorted(os.listdir(S)):
    if not name.endswith('.json'): continue
    b=name[:-5]
    try: s=json.load(open(S+name,encoding='utf-8-sig'))
    except Exception as e: skipped+=1; continue
    files=[]
    for k in('test','negative_test'):
        for p in sorted(glob.glob(f'{R}/src/{k}/{b}/**/*',recursive=True)):
            if p.endswith(('.json','.toml','.yaml','.yml')):
                try: d=load(p); json.dumps(d,allow_nan=False); files.append((k+p.split('/src/'+k)[1],d,k=='test'))
                except Exception as e: skipped+=1
    if not files: continue
    ext={}; todo=[s]
    while todo:
        o=set(); refs(todo.pop(),o)
        for r in o:
            u=r.split('#')[0]
            if not u: continue
            m=re.match(r'https?://(?:json|www)\.schemastore\.org/([\w.\-]+?)(?:\.json)?$',u) or re.match(r'^([\w.\-]+?)(?:\.json)?$',u)
            if m and os.path.exists(S+m[1]+'.json'):
                key=u if '://' in u else 'https://www.schemastore.org/'+u
                for kk in {key,re.sub(r'//(json|www)\.','//json.',key),re.sub(r'//(json|www)\.','//www.',key)}:
                    if kk not in ext:
                        ext[kk]=json.load(open(S+m[1]+'.json',encoding='utf-8-sig')); todo.append(ext[kk])
            else: un.add(u)
    if isinstance(s,dict) and '$id' not in s and 'id' not in s: pass
    for i in range(0,len(files),20):
        fs=files[i:i+20]; out.write(json.dumps({'file':name,'desc':name,'draft':'','format':fmt,'schema':s,'ext':ext,'data':[f[1] for f in fs],'want':[f[2] for f in fs],'tdesc':[f[0] for f in fs]})+'\n'); n+=1
    nf+=len(files)
print('lines',n,'files',nf,'skipped',skipped,'refs outside',len(un)); print(sorted(un)[:20])
