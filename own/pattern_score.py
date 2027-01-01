import json, collections
T=collections.Counter(); shown=[]; un=collections.Counter(); W='bench/'
for l,o in zip(open(W+'pattern_cases.jsonl'),open(W+'pattern.out')):
    c=json.loads(l)
    for t,w,g in zip(c['data'],c['want'],json.loads(o)):
        a=g.split()[0]
        if c['file']!='node': T['node refuses, we say '+a]+=1; continue
        if a=='unsure': T['not checked']+=1; un[g.split('\n',1)[1][:110]]+=1; continue
        T['fits' if w else 'fits not']+=1
        if (a=='true')!=w: T['WRONG']+=1; shown.append((c['desc'][:120],t[:60],'node',w,'ours',a))
print(dict(T)); print(un.most_common(5)); seen=set()
for x in shown:
    if x[0] not in seen and len(seen)<14: seen.add(x[0]); print(x)
