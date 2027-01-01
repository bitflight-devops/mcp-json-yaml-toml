"""same_answers.py OLD_PROGRAM NEW_PROGRAM FOLDER [COUNT] [ARGUMENT...]: list the files that two programs answer differently.

Compares output, errors, and exit code of `outline FILE ARGUMENT...` on COUNT random files of FOLDER (2,500 if not given).
"""
import concurrent.futures as cf, difflib, pathlib, random, subprocess, sys
old, new, folder, *rest = sys.argv[1:]
count, arguments = int(rest[0]) if rest else 2500, rest[1:]
files = sorted(str(p) for p in pathlib.Path(folder).rglob("*") if p.is_file() and p.suffix != ".tsv")
random.seed(7); files = random.sample(files, min(count, len(files)))
def both(f): return f, [subprocess.run([p, "outline", f, *arguments], capture_output=True, text=True, errors="replace") for p in (old, new)]
different = 0
with cf.ThreadPoolExecutor(3) as pool:
    for f, (a, b) in pool.map(both, files):
        if (a.stdout, a.stderr, a.returncode) != (b.stdout, b.stderr, b.returncode):
            different += 1
            if different < 6: print(f, a.returncode, b.returncode, *list(difflib.unified_diff((a.stdout + a.stderr).split("\\n"), (b.stdout + b.stderr).split("\\n"), lineterm="", n=0))[:6], sep="\n  ")
print(len(files), "files,", different, "differ")
