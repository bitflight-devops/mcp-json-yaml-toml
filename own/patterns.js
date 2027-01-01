// The patterns of SchemaStore on texts of its test files and on changed ones, by node. Writes cases for `suite`.
const fs = require('fs'); const [store, out] = process.argv.slice(2)
const pats = JSON.parse(fs.readFileSync('patterns.json')); const texts = new Set()
const walk = v => { if (typeof v === 'string') { if (v.length < 200) texts.add(v) } else if (v && typeof v === 'object') for (const k in v) { if (!Array.isArray(v)) texts.add(k); walk(v[k]) } }
for (const l of fs.readFileSync(store, 'utf8').split('\n')) if (l) walk(JSON.parse(l).data)
const vm = require('vm'), slow = []
// node goes back and tries again, which can take forever, so each pattern gets a time
const tests = (r, list) => { try { return vm.runInNewContext('list.map(t => r.test(t))', { r, list }, { timeout: 400 }) } catch { return null } }
const all = [...texts].filter((_, i) => i % 6 == 0); let seed = 7; const rnd = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n
const odd = ['', ' ', '\n', 'a\n', 'é', 'Ünï', '\u2028', '٣', '😀', '-', '1.2.3', 'x'.repeat(150), 'A_b-9', '/a/b', '$x', '{{ a }}', 'K', 'ſ', '1.0.0-rc.1+b', '#fff', '\u00a0']
let w = '', bad = 0, n = 0
for (const p of pats) {
  let r; try { r = new RegExp(p, 'u') } catch { try { r = new RegExp(p) } catch { bad++; r = null } }
  const pick = [...odd]; for (let i = 0; i < 60; i++) pick.push(all[rnd(all.length)])
  // texts that fit, and the same with one character changed
  const hits = r ? tests(r, all) : []; if (!hits) { slow.push(p); r = null }
  const fit = r ? all.filter((_, i) => hits[i]).slice(0, 15) : []; for (const t of fit) { pick.push(t); const i = rnd(t.length + 1); pick.push(t.slice(0, i) + odd[rnd(odd.length)] + t.slice(i + 1)) }
  const want = r ? tests(r, pick) : pick.map(_ => false); if (!want) { slow.push(p); continue }
  w += JSON.stringify({ file: r ? 'node' : 'node refuses', desc: p, draft: '2020-12', format: false, schema: { pattern: p }, ext: {}, data: pick, want, tdesc: pick }) + '\n'; n += pick.length
}
fs.writeFileSync(out, w); console.log(pats.length, 'patterns', bad, 'refused by node', n, 'pairs, too slow in node:', slow)
