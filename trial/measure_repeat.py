"""Time a repeated `check` in projects that share the catalogs of 0, 5, and 20 repositories."""
import json, os, pathlib, shutil, statistics, subprocess, sys, tempfile, time

program = shutil.which("mcp-json-yaml-toml") or sys.argv[1]
top = pathlib.Path(tempfile.mkdtemp())
home = top / "home"; home.mkdir()
host = top / "host"; host.mkdir()
env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "XDG_CACHE_HOME": str(home / "c"),
       "LOCALAPPDATA": str(home / "c"), "GIT_CONFIG_GLOBAL": str(top / "gitconfig"), "GIT_ALLOW_PROTOCOL": "file"}
(top / "gitconfig").write_text(f'[user]\nname=t\nemail=t@example.com\n[uploadpack]\nallowFilter=true\n[init]\ndefaultBranch=main\n[url "{host.as_uri()}/"]\ninsteadOf = https://git.example.com/\n')

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))

def git(where, *args):
    subprocess.run(["git", *args], cwd=where, env=env, check=True, capture_output=True)

for n in range(20):
    work = top / "work" / f"r{n}"
    write(work / ".schemas/catalog.json", {"$schema": "https://json.schemastore.org/schema-catalog.json", "version": 1, "schemas": []})
    for m in range(10):
        write(work / f".schemas/s{m}.json", {"$id": f"https://s.example.com/r{n}/s{m}.json", "properties": {"id": {"type": "string"}}})
    git(work, "init", "-q"); git(work, "add", "-A"); git(work, "commit", "-qm", "x")
    git(top, "clone", "-q", "--bare", str(work), str(host / f"r{n}.git"))

def run(project, **more):
    start = time.perf_counter()
    done = subprocess.run([program, "check", "a.json"], cwd=project, env=env | more, capture_output=True, text=True)
    return time.perf_counter() - start, done.stdout

for count in 0, 5, 20:
    project = top / f"p{count}"
    (project / ".git").mkdir(parents=True)
    write(project / ".schemas/config.json", {"extends": [f"git+https://git.example.com/r{n}.git" for n in range(count)]})
    write(project / ".schemas/own.json", {"$id": "https://s.example.com/own.json", "properties": {"id": {"type": "string"}}})
    write(project / "a.json", {"$schema": f"https://s.example.com/{f'r{count-1}/s3' if count else 'own'}.json", "id": 7})
    first, said = run(project)
    times = [run(project)[0] for _ in range(9)]
    trace = top / f"trace{count}"
    run(project, GIT_TRACE=str(trace))
    programs = trace.read_text().count("built-in: git") if trace.exists() else 0
    print(f"{count:2} repositories: first {first:.2f} s, then {statistics.median(times):.3f} s (min {min(times):.3f}), {programs} Git programs; invalid={'1 invalid' in said}", flush=True)
