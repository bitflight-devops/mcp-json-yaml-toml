"""Recompute the counts that docs/research states from the files in this folder.

Run `uv run python research-evidence/check_counts.py`. Each line gives a claim, the
documented value and the recomputed one. The exit code is 1 if any pair differs.
"""

from __future__ import annotations

import ast
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
Row = dict[str, str]


def read(name: str) -> list[Row]:
    """Read a tab-separated file."""
    with (HERE / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file, delimiter="\t"))


def total(rows: list[Row], **wanted: str) -> int:
    """Add up the count column of the rows that have the wanted values."""
    return sum(
        int(row["count"])
        for row in rows
        if all(row[key] == value for key, value in wanted.items())
    )


def first_study() -> dict[str, tuple[object, object]]:
    """Broken files: the study that the first rule was fitted to."""
    edits = [row for row in read("hook/hist.counts.tsv") if row["st"] == "M"]
    added = [row for row in read("hook/hist.counts.tsv") if row["st"] == "A"]
    scan = read("hook/scan.counts.tsv")
    broken = read("hook/broken.counts.tsv")
    missed = total(broken, parses="false", mark="true", template_path="true")
    return {
        "edits read": (10096, total(edits)),
        "edits that broke a file": (9, total(edits, old_ok="true", ok="false")),
        "edits of files with marks that parse": (
            4125,
            total(edits, mark="true", ok="true"),
        ),
        "added files": (2187, total(added)),
        "added files that do not parse": (233, total(added, ok="false")),
        "repositories with history": (20, len({row["repo"] for row in edits})),
        "files scanned": (9839, total(scan)),
        "scanned files that do not parse": (1533, total(scan, ok="false")),
        "repositories scanned": (62, len({row["repo"] for row in scan})),
        "deliberate breaks": (9878, total(broken)),
        "deliberate breaks that no longer parse": (9400, total(broken, parses="false")),
        "deliberate breaks that still parse": (478, total(broken, parses="true")),
        "breaks with marks in a template path": (101, missed),
    }


def held_out() -> dict[str, tuple[object, object]]:
    """Broken files: the check of the first study."""
    rows = read("validate-hook/held.counts.tsv")
    text = (HERE / "validate-hook/final.out.txt").read_text(encoding="utf-8")
    labels = [
        ast.literal_eval(match)
        for match in re.findall(
            r"^(?:outside )?feedstocks files (\{.*?\})", text, re.MULTILINE
        )
    ]
    return {
        "held-out repositories": (23, len({row["repo"] for row in rows})),
        "held-out versions": (12588, total(rows)),
        "held-out reports, 20 repositories": (26, sum(labels[0].values())),
        "held-out reports that are real": (5, labels[0]["real"]),
        "held-out reports, 3 feedstocks": (8, sum(labels[1].values())),
    }


def frozen_rules() -> dict[str, tuple[object, object]]:
    """Broken files: four frozen rules on unseen repositories."""
    rows = read("validate-hook2/data.counts.tsv")
    text = (HERE / "validate-hook2/result.txt").read_text(encoding="utf-8")
    reports = re.findall(
        r"^([ABCD]+) (real|template|other) (sure|unsure) (.*)$",
        text.split("every report\n")[1],
        re.MULTILINE,
    )
    real = {
        rule: sum(rule in rules and label == "real" for rules, label, *_ in reports)
        for rule in "ABCD"
    }
    wrong = {
        rule: sum(rule in rules and label != "real" for rules, label, *_ in reports)
        for rule in "ABCD"
    }
    return {
        "unseen repositories": (67, len({row["repo"] for row in rows})),
        "unseen versions": (22870, total(rows)),
        "unseen versions that do not parse": (1992, total(rows, ok="false")),
        "reports by any rule": (117, len(reports)),
        "real reports by rule": ({"A": 74, "B": 74, "C": 85, "D": 85}, real),
        "wrong reports by rule": ({"A": 32, "B": 23, "C": 23, "D": 14}, wrong),
        "unsure labels among the real ones": (
            22,
            sum(label == "real" and sure == "unsure" for _, label, sure, _ in reports),
        ),
    }


def tags() -> dict[str, tuple[object, object]]:
    """YAML tags: files blamed, and mistakes found."""
    files = [
        row
        for row in read("values/out/run.tsv")
        if not row["unparsed"] and row["tags"] != "0"
    ]
    blamed = {
        key: sum(row[key] not in {"", "0"} for row in files)
        for key in ("today", "dates", "skip", "long")
    }
    aws = [row for row in files if row["kind"] in {"CloudFormation", "SAM"}]
    paired: Counter[str] = Counter()
    unpaired: Counter[str] = Counter()
    for row in read("values/out/mut.counts.tsv"):
        if row["tagged"] != "true":
            continue
        before, after = json.loads(row["before"]), json.loads(row["after"])
        count = int(row["count"])
        for arm, name in enumerate(("today", "skip")):
            if before[arm]:
                unpaired["n " + name] += count
                unpaired[name] += count * (not after[arm])
        if before[0] and before[1]:
            paired["n"] += count
            paired["today"] += count * (not after[0])
            paired["skip"] += count * (not after[1])
            paired["disagree"] += count * (after[0] != after[1])
    at_tag: Counter[str] = Counter()
    for part in sorted((HERE / "validate-values/o").glob("obj?.json")):
        for _, what, count in json.loads(part.read_text(encoding="utf-8")):
            at_tag[what] += count
    return {
        "tagged files": (1151, len(files)),
        "tagged AWS files": (1088, len(aws)),
        "files blamed by each option": (
            {"today": 543, "dates": 503, "skip": 350, "long": 784},
            blamed,
        ),
        "files valid whatever the tag is": (
            122,
            sum(row["sure"] == "True" for row in files),
        ),
        "mistakes found, counted twice": (
            {"n today": 1332, "today": 750, "n skip": 1798, "skip": 1039},
            dict(unpaired),
        ),
        "mistakes found, same units": (
            {"n": 1332, "today": 750, "skip": 750, "disagree": 0},
            dict(paired),
        ),
        "mistakes put at the tag": (
            (239, 160, 0),
            (at_tag["n"], at_tag["today finds"], at_tag["skip finds"]),
        ),
    }


def unions() -> dict[str, tuple[object, object]]:
    """Messages for anyOf and oneOf: what each way of choosing names."""
    found: dict[str, tuple[object, object]] = {}
    expected = {
        "test": {
            "today (4037832)": (1768, 0, 28, 1333, 14),
            "best_match": (1908, 0, 31, 1029, 175),
            "prototype 2": (2374, 0, 58, 646, 65),
            "prototype 1": (2447, 160, 61, 397, 78),
            "facts": (2760, 171, 22, 147, 43),
        },
        "fresh": {"today (4037832)": (35, 0, 0, 304, 0), "facts": (290, 3, 0, 46, 0)},
    }
    for name, methods in expected.items():
        rows = read(f"wording/w/rows_{name}.counts.tsv")
        for method, documented in methods.items():
            counts = tuple(
                total(rows, **{method: verdict})
                for verdict in ("right", "choice", "mixed", "vague", "wrong")
            )
            found[f"{name}, {method}"] = (documented, counts)
    return found


def numbers() -> dict[str, tuple[object, object]]:
    """Long whole numbers: how often they occur, and whether they come back exact."""
    text = (HERE / "numbers/result_freq.txt").read_text(encoding="utf-8")
    counted = ast.literal_eval(re.findall(r"^TOTAL (.*)$", text, re.MULTILINE)[0])
    equal = (HERE / "numbers/result_equal.txt").read_text(encoding="utf-8")
    swaps = [ast.literal_eval(line) for line in equal.splitlines() if line[:2] == "{("]
    return {
        "JSON files counted": (29150, counted["files"]),
        "long integers, and changed by yq": (
            (2376, 1925),
            (counted["n_le_int64"], counted["n_changed_le_int64"]),
        ),
        "made files, exact and wrong": (
            (7230, 0),
            (
                sum(s["F", "exact"] for s in swaps),
                sum(s.get(("F", "WRONG"), 0) for s in swaps),
            ),
        ),
        "the same without the change, wrong": (
            5307,
            sum(s["plain", "WRONG"] for s in swaps),
        ),
        "outputs equal to plain yq": (
            [10244, 8703],
            [int(n) for n in re.findall(r"\('F', 'same'\) (\d+)", equal)],
        ),
    }


def tools() -> dict[str, tuple[object, object]]:
    """Tools: jobs that ended right, for each group of agents."""
    text = (HERE / "tools/report.out.txt").read_text(encoding="utf-8")
    right = re.findall(r"^all\s+(\S+)\s+(\S+)\s+(\S+)", text, re.MULTILINE)[0]
    return {"jobs right: without, tool, choice": (("58/60", "52/60", "59/60"), right)}


def main() -> int:
    """Print every claim with both values."""
    failed = False
    for study in (first_study, held_out, frozen_rules, tags, unions, numbers, tools):
        print(f"\n{study.__doc__}")
        for claim, (documented, recomputed) in study().items():
            same = documented == recomputed
            failed |= not same
            print(
                f"  {'same' if same else 'DIFFERENT'}: {claim}: {documented} {'' if same else recomputed}"
            )
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
