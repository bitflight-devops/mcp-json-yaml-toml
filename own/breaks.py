import sys; p='broken/blood/check.blood'; s=open(p).read(); n=sys.argv[1]
if n=='dynamic': p='broken/blood/check.blood'
t=s.replace("let one = st.rule is .One","let one = false") if n=='one' else s.replace("if b is .Breaks && c is .Breaks { return r.node(s, t, st.b, at) }","").replace("if a is .Breaks { return if st.c == NONE { .Fits } else { r.node(s, t, st.c, at) } }","if a is .Breaks { return .Fits }")
assert t!=s; open(p,'w').write(t)
