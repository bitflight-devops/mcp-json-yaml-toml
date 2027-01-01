import json,sys,subprocess,collections
bin_,cases=sys.argv[1],sys.argv[2]; show=int(sys.argv[3]) if len(sys.argv)>3 else 10
# run one case per process only if the whole run dies
lines=open(cases).read().splitlines()
def run(ls):
    import tempfile,os
    f=tempfile.NamedTemporaryFile('w',delete=False,suffix='.jsonl'); f.write('\n'.join(ls)+'\n'); f.close()
    try: p=subprocess.run([bin_,f.name],capture_output=True,timeout=300)
    except subprocess.TimeoutExpired as e: return None,'timeout'
    return p.stdout.decode(errors="replace").split("\n")[:-1],(p.returncode,p.stderr.decode(errors='replace')[:300])
out,err=run(lines)
if out is None or len(out)!=len(lines):
    print('whole run stopped',err,len(out or [])); out=[]
    for l in lines:
        o,e=run([l]); out.append(o[0] if o else json.dumps(['CRASH '+str(e)]))
T=collections.Counter(); fails=[]
for l,o in zip(lines,out):
    c=json.loads(l); r=json.loads(o)
    grp=('optional/' if c['file'].startswith('optional/') else 'format' if c['format'] else 'required')
    for i,w in enumerate(c['want']):
        T[grp,'total']+=1
        if r and r[0].startswith(('COMPILE','CRASH')): got=r[0][:160]; ok=False
        else:
            got=r[i]; a=got.split('\n')[0].split(' '); ok=(a[0]==('true' if w else 'false') and len(a)>1 and a[1]==a[0])
        if ok: T[grp,'pass']+=1
        else: fails.append((c['file'],c['desc'],c['tdesc'][i],w,got[:200]))
for g in('required','format','optional/'): print(g,T[g,'pass'],'of',T[g,'total'])
byf=collections.Counter(f[0] for f in fails); print(dict(byf))
for f in fails[:show]: print('  ',f)
