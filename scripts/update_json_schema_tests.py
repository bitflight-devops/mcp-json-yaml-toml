#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Write the official tests of JSON Schema into blood/json_schema_tests, for official_tests.blood.

Each draft has a file, and each line of it is a word and what belongs to it: a schema, another
file that the schema links to, or a value that fits the schema or breaks it. The optional tests
are left out, and so are those that need a check of `format`.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

COMMIT = "b66285956f2f5aa6115e2a320061a6151672c0c6"
SOURCE = f"https://codeload.github.com/json-schema-org/JSON-Schema-Test-Suite/tar.gz/{COMMIT}"
TARGET = Path(__file__).parent.parent / "blood" / "json_schema_tests"
DRAFTS = {
    4: ("draft-04.txt", "http://json-schema.org/draft-04/schema#"),
    6: ("draft-06.txt", "http://json-schema.org/draft-06/schema#"),
    7: ("draft-07.txt", "http://json-schema.org/draft-07/schema#"),
    2019: ("2019-09.txt", "https://json-schema.org/draft/2019-09/schema"),
    2020: ("2020-12.txt", "https://json-schema.org/draft/2020-12/schema"),
}
# Stands around a number, which a text in the tests never has
MARK = "\N{PRIVATE USE ONE}"


def as_written(number: str) -> str:
    """Keep a number as a text, because Python would round some of them."""
    return f"{MARK}{number}{MARK}"


def compact(value: Any) -> str:
    """Write a value in one line, with its numbers as they stand in the source."""
    text = json.dumps(value, separators=(",", ":"))
    mark = re.escape(json.dumps(MARK).strip('"'))
    return re.sub(f'"{mark}(.*?){mark}"', r"\1", text)


def belongs_to(draft: int, compatibility: str) -> bool:
    """Say whether a case is for a draft, by a list such as `<=3,7`, which leaves out 4 and 6."""
    fits = True
    for part in filter(None, compatibility.split(",")):
        limit = int(part.lstrip("<="))
        if part.startswith("<="):
            fits = draft <= limit
        elif part.startswith("="):
            fits = draft == limit
        else:
            fits = draft >= limit
        # The list goes up, so what follows is about later drafts
        if draft <= limit:
            break
    return fits


def lines_of(draft: int, version: str, name: str, source: str) -> list[str]:
    """List the lines for the cases of one file that are for a draft."""
    lines = []
    for case in json.loads(source, parse_float=as_written)["tests"]:
        if not belongs_to(draft, case.get("compatibility", "")):
            continue
        if "format-assertion" in case.get("tags", []):
            continue
        schema = case["schema"]
        if isinstance(schema, dict):
            schema = {"$schema": version} | schema
        lines += [f"# {name}: {case['description']}", f"schema {compact(schema)}"]
        for address, other in case.get("externalSchemas", {}).items():
            lines.append(f"other {address} {compact(other)}")
        for test in case["tests"]:
            word = "fits" if test["valid"] else "breaks"
            lines.append(f"{word} {compact(test['data'])}")
    return lines


def main() -> None:
    """Get the tests from the commit, and write what is needed of them."""
    with urllib.request.urlopen(SOURCE) as answer:
        content = io.BytesIO(answer.read())
    files = {}
    with tarfile.open(fileobj=content) as archive:
        for member in archive.getmembers():
            if file := archive.extractfile(member):
                files[member.name.split("/", 1)[1]] = file.read().decode()
    shutil.rmtree(TARGET, ignore_errors=True)
    TARGET.mkdir()
    (TARGET / "LICENSE").write_text(files["LICENSE"], encoding="utf-8")
    for draft, (target, version) in DRAFTS.items():
        lines = [
            f"# The required tests of github.com/json-schema-org/JSON-Schema-Test-Suite at {COMMIT}.",
            "# scripts/update_json_schema_tests.py writes this file.",
        ]
        for path in sorted(files):
            if PurePosixPath(path).match("validation/tests/*.json"):
                lines += lines_of(draft, version, PurePosixPath(path).name, files[path])
        text = "\n".join(lines) + "\n"
        (TARGET / target).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
