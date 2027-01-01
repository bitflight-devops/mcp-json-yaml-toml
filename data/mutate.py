import json,sys,random,copy
random.seed(7); out=open(sys.argv[2],'w'); n=0
def walk(x,p,o):
    if isinstance(x,dict):
        for k,v in x.items(): o.append((x,k)); walk(v,p,o)
    elif isinstance(x,list):
        for i,v in enumerate(x): o.append((x,i)); walk(v,p,o)
def mut(d):
    d=copy.deepcopy(d); o=[]; walk(d,None,o)
    if not o: return None
    x,k=random.choice(o); m=random.randrange(7)
    if m==0: del x[k]
    elif m==1 and isinstance(x,dict) and len(k)>2: i=random.randrange(len(k)); x[k[:i]+k[i+1:]]=x.pop(k)
    elif m==2: x[k]=random.choice([None,True,3,-1,2.5,'zzz',[],{},[1],{'a':1}])
    elif m==3 and isinstance(x,dict): x['unknownKey']=1
    elif m==4 and isinstance(x[k],str): x[k]=x[k]+'!' if random.random()<.5 else x[k][:-1]
    elif m==5 and isinstance(x[k],list): x[k]=x[k]+x[k]
    else: x[k]=[x[k]]
    return d
for l in open(sys.argv[1]):
    c=json.loads(l); ds=[]
    for d in c['data']:
        if len(json.dumps(d))>200000: continue
        for _ in range(5):
            m=mut(d)
            if m is not None: ds.append(m)
    if not ds: continue
    c['data']=ds; c['want']=[True]*len(ds); c['tdesc']=[f'{i}' for i in range(len(ds))]; n+=len(ds); out.write(json.dumps(c)+'\n')
print(n)
