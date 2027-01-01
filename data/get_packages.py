"""Download packages and keep only their data files, by their hash, so that no file is there twice."""
import hashlib, io, json, sys, tarfile, zipfile, urllib.request, concurrent.futures as cf
from pathlib import Path
out = Path(sys.argv[1]); SUF = {".yaml", ".yml", ".toml", ".json", ".jsonc", ".jsonl", ".ndjson"}
def fetch(url):
    with urllib.request.urlopen(url, timeout=60) as r: return r.read()
def url_of(spec):
    kind, name = spec.split(":", 1)
    if kind == "pypi":
        d = json.loads(fetch(f"https://pypi.org/pypi/{name}/json"))
        return next(u["url"] for u in d["urls"] if u["packagetype"] == "sdist")
    if kind == "npm":
        return json.loads(fetch(f"https://registry.npmjs.org/{name}/latest"))["dist"]["tarball"]
    if kind == "crate":
        v = json.loads(fetch(f"https://index.crates.io/{name[:2]}/{name[2:4]}/{name}").decode().strip().split("\n")[-1])["vers"]
        return f"https://static.crates.io/crates/{name}/{name}-{v}.crate"
    v = json.loads(fetch(f"https://proxy.golang.org/{name}/@latest"))["Version"]
    return f"https://proxy.golang.org/{name}/@v/{v}.zip"
def members(blob, url):
    if url.endswith(".zip"):
        z = zipfile.ZipFile(io.BytesIO(blob))
        for i in z.infolist():
            if Path(i.filename).suffix.lower() in SUF: yield i.filename, z.read(i)
    else:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as t:
            for m in t:
                if m.isfile() and Path(m.name).suffix.lower() in SUF: yield m.name, t.extractfile(m).read()
def one(spec):
    try:
        url = url_of(spec); blob = fetch(url); n = {}
        for name, data in members(blob, url):
            suf = Path(name).suffix.lower(); h = hashlib.sha256(data).hexdigest()[:20]
            d = out / suf[1:]; d.mkdir(parents=True, exist_ok=True)
            p = d / f"{h}{suf}"
            if not p.exists():
                p.write_bytes(data); n[suf] = n.get(suf, 0) + 1
                with open(out / "names.tsv", "a") as f: f.write(f"{p.name}\t{spec}\t{name}\n")
        return spec, url.rsplit("/", 1)[1], n
    except Exception as e: return spec, "FAILED", repr(e)[:120]
with cf.ThreadPoolExecutor(8) as ex:
    for r in ex.map(one, sys.argv[2:]): print(*r)
