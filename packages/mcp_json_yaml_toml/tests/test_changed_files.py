"""Tests for how the hook finds the files that a shell command changed."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from mcp_json_yaml_toml.tests.test_change_check import commit, git, now
from mcp_json_yaml_toml.tools.hook import check_changed_files

GOOD = '{"a": 1}\n'
BROKEN = "{\n"
COMMIT = "git -c user.name=t -c user.email=t@example.org commit -q --no-gpg-sign"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A repository beside another one and a folder without Git."""
    for folder in ("repository", "other", "plain/sub"):
        (tmp_path / folder / "conf").mkdir(parents=True)
        for name in ("app.json", "my app.json", "conf/a.json", "conf/b.json"):
            (tmp_path / folder / name).write_text(GOOD, "utf-8")
        script = 'for name in "$@"; do echo \'{\' > "$name"; done'
        (tmp_path / folder / "break.sh").write_text(script, "utf-8")
        (tmp_path / folder / "script.sh").write_text("echo '{' > app.json", "utf-8")
    repository = tmp_path / "repository"
    (repository / ".gitignore").write_text("out/\n", "utf-8")
    commit(repository)
    commit(tmp_path / "other")
    (repository / "out").mkdir()
    (repository / "out" / "ignored.json").write_text(GOOD, "utf-8")
    for path in tmp_path.rglob("*.json"):
        os.utime(path, (1, 1))
    return repository


def check(folder: Path, command: str = "ls") -> str:
    result = json.loads(check_changed_files(str(folder), command=command))
    return result.get("hookSpecificOutput", {}).get("additionalContext", "")


def run(folder: Path, command: str) -> str:
    """Run a shell command, and get what the check after it then tells the agent."""
    subprocess.run(["bash", "-c", command], cwd=folder, check=False)
    return check(folder, command)


def broken_in(report: str, folder: Path) -> list[str]:
    """Get the files that a report calls broken, each as often as it does."""
    names = [line.split(" cannot be parsed")[0] for line in report.splitlines()]
    return sorted(os.path.relpath(name, folder).replace(os.sep, "/") for name in names)


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("sh script.sh", ["app.json"]),
        ("sh script.sh && git add -A", ["app.json"]),
        (f"sh script.sh && {COMMIT} -am x", ["app.json"]),
        (f"sh script.sh && {COMMIT} -a --amend -m x", ["app.json"]),
        ("cd conf && echo '{' > new.json", ["conf/new.json"]),
        ("cp -r conf copy && sh break.sh copy/*", ["copy/a.json", "copy/b.json"]),
        ("sh break.sh conf/*.json", ["conf/a.json", "conf/b.json"]),
        ("D=conf; echo '{' > $D/a.json", ["conf/a.json"]),
        ("echo '{' > my\\ app.json", ["my app.json"]),
        ("cd ../other && sh script.sh", ["../other/app.json"]),
        (
            "(cd ../other; sh script.sh); sh script.sh",
            ["../other/app.json", "app.json"],
        ),
        ("env --chdir=../other sh script.sh", ["../other/app.json"]),
    ],
)
def test_check_when_a_command_does_not_name_the_files_then_reports_them(
    repository: Path, command: str, files: list[str]
) -> None:
    assert broken_in(run(repository, command), repository) == files


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("echo '{' > out/ignored.json", ["out/ignored.json"]),
        ("cd out && echo '{' >ignored.json", ["out/ignored.json"]),
        ("echo '{' > ../plain/sub/app.json", ["../plain/sub/app.json"]),
        ("sh break.sh '../plain/sub/my app.json'", ["../plain/sub/my app.json"]),
        ("echo '{' > ../plain/sub/my\\ app.json", ["../plain/sub/my app.json"]),
        ("(cd ../plain; cd sub; echo '{' > app.json)", ["../plain/sub/app.json"]),
        ("cd ../plain/sub; cat > app.json <<X\nit's {\nX", ["../plain/sub/app.json"]),
        (
            "cd ../plain/sub; cat > t <<X\nit's\nX\necho '{' > app.json",
            ["../plain/sub/app.json"],
        ),
        (
            "python3 -c \"open('../plain/sub/my app.json', 'w').write('{')\"",
            ["../plain/sub/my app.json"],
        ),
        (
            "python3 - <<X\nfor f in ['out/ignored.json']: open(f, 'w').write('{')\nX",
            ["out/ignored.json"],
        ),
        ("X=../plain/sub/app.json; echo '{' > $X", ["../plain/sub/app.json"]),
    ],
)
def test_check_when_git_does_not_list_a_file_that_is_named_then_reports_it(
    repository: Path, command: str, files: list[str]
) -> None:
    assert broken_in(run(repository, command), repository) == files


def test_check_when_nothing_changed_since_the_start_then_says_nothing(
    repository: Path,
) -> None:
    path = repository / "app.json"
    path.write_text(BROKEN, "utf-8")
    os.utime(path, (1, 1))

    assert not run(repository, "ls; cat app.json conf/*.json")


@pytest.fixture
def theirs(repository: Path) -> Path:
    """The branch of somebody else, who just committed a broken file."""
    git(repository, "branch", "ours")
    git(repository, "checkout", "-qb", "theirs")
    (repository / "conf" / "a.json").write_text(BROKEN, "utf-8")
    (repository / "app.json").write_text('{"a": 2}\n', "utf-8")
    git(repository, "commit", "-qam", "x", "--no-gpg-sign", date=now())
    git(repository, "checkout", "-q", "ours")
    git(repository, "reflog", "expire", "--expire=now", "--all")
    return repository


AS_US = "git -c user.name=t -c user.email=t@example.org"


@pytest.mark.parametrize(
    "command",
    [
        "git checkout -q theirs",
        "git merge -q theirs",
        "git pull -q . theirs",
        f"echo > note.txt; git add note.txt; {COMMIT} -m y; {AS_US} pull -q --no-rebase --no-edit . theirs",
        f"echo > note.txt; git add note.txt; {COMMIT} -m y; {AS_US} pull -q --rebase . theirs",
    ],
    ids=["checkout", "fast-forward", "pull", "merge-commit", "rebase"],
)
def test_check_when_git_writes_what_others_committed_then_says_nothing(
    theirs: Path, command: str
) -> None:
    report = run(theirs, command)

    assert (theirs / "conf" / "a.json").read_text("utf-8") == BROKEN
    assert not report


def test_check_when_a_merge_stops_at_a_conflict_then_reports_only_that_file(
    theirs: Path,
) -> None:
    (theirs / "app.json").write_text('{"a": 3}\n', "utf-8")
    git(theirs, "commit", "-qam", "y", "--no-gpg-sign")

    report = run(theirs, f"{AS_US} merge -q theirs")

    assert (theirs / "conf" / "a.json").read_text("utf-8") == BROKEN
    assert broken_in(report, theirs) == ["app.json"]


@pytest.mark.parametrize("then", ["", "; git add -A", f"; git add -A; {COMMIT} -m z"])
def test_check_when_a_script_changes_files_during_a_merge_then_reports_them(
    theirs: Path, then: str
) -> None:
    (theirs / "app.json").write_text('{"a": 3}\n', "utf-8")
    git(theirs, "commit", "-qam", "y", "--no-gpg-sign")
    subprocess.run(["git", "merge", "-q", "theirs"], cwd=theirs, check=False)

    report = run(theirs, f"sh script.sh; sh break.sh new{{1,2}}.json{then}")

    assert broken_in(report, theirs) == ["app.json", "new1.json", "new2.json"]


@pytest.mark.parametrize("path", ["", "slow"])
def test_check_when_git_is_missing_or_too_slow_then_still_checks_the_named_files(
    repository: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    if path:
        (tmp_path / path).mkdir()
        fake = tmp_path / path / "git"
        real = shlex.quote(str(shutil.which("git")))
        fake.write_text(
            f'#!/bin/sh\ncase "$*" in *status*) sleep 30;; esac\nexec {real} "$@"\n',
            "utf-8",
        )
        fake.chmod(0o755)
    (repository / "app.json").write_text(BROKEN, "utf-8")
    monkeypatch.setenv("PATH", f"{tmp_path / path}:/usr/bin:/bin" if path else "")
    started = time.monotonic()

    report = check(repository, "touch app.json; ls ../other")

    assert broken_in(report, repository) == ["app.json"]
    assert time.monotonic() - started < 4


@pytest.mark.parametrize("word", ["a" * 5000, "\0", "~nobody-has-this-name/x"])
def test_check_when_a_word_cannot_be_a_path_then_still_reports_the_named_file(
    repository: Path, word: str
) -> None:
    (repository / "app.json").write_text(BROKEN, "utf-8")

    report = check(repository, f"echo {word} {word}.json > app.json")

    assert broken_in(report, repository) == ["app.json"]


@pytest.mark.parametrize(
    ("settings", "attack"),
    [
        ('[filter "x"]\nclean = {program}', ["status"]),
        ('[filter "x"]\nprocess = {program}\nrequired = true', ["status"]),
        ('[filter "a=b"]\nclean = {program}', ["status"]),
        ("[core]\nfsmonitor = {program}", ["status"]),
        ("[core]\nhooksPath = {hooks}", ["status"]),
        ("[log]\nshowSignature = true\n[gpg]\nprogram = {program}", ["log"]),
    ],
    ids=["clean", "process", "filter-with-a-sign", "fsmonitor", "hook", "signature"],
)
def test_check_when_a_repository_names_a_program_then_git_does_not_run_it(
    repository: Path, tmp_path: Path, settings: str, attack: list[str]
) -> None:
    """Each program does run when Git is asked without care."""
    ran = tmp_path / "ran"
    program = tmp_path / "hooks" / "post-index-change"
    program.parent.mkdir()
    program.write_text(f"#!/bin/sh\necho > {ran}\ncat\n", "utf-8")
    program.chmod(0o755)
    name = "a=b" if "a=b" in settings else "x"
    git(repository, "config", "user.name", "t")
    (repository / ".gitattributes").write_text(f"*.json filter={name}\n", "utf-8")
    signed = git(repository, "cat-file", "commit", "HEAD").replace(
        "\n\n", "\ngpgsig -----BEGIN PGP SIGNATURE-----\n x\n\n", 1
    )
    (tmp_path / "signed").write_text(f"{signed}\n", "utf-8")
    made = git(
        repository, "hash-object", "-t", "commit", "-w", str(tmp_path / "signed")
    )
    git(repository, "update-ref", "-m", "commit: x", "HEAD", made, date=now())
    with (repository / ".git" / "config").open("a", encoding="utf-8") as config:
        config.write(settings.format(program=program, hooks=program.parent) + "\n")

    def touch() -> None:
        (repository / "app.json").touch()
        (repository / "conf" / "a.json").write_text(BROKEN, "utf-8")

    touch()
    subprocess.run(
        ["git", *attack],
        cwd=repository,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    assert ran.exists()
    ran.unlink()

    touch()
    check(repository)

    assert not ran.exists()


@pytest.mark.e2e
def test_check_when_a_command_ends_then_finds_files_by_git_and_by_name_on_any_system(
    repository: Path,
) -> None:
    listed = repository / "conf" / "a.json"
    named = repository.with_name("plain") / "sub" / "app.json"
    for path in (listed, named):
        path.write_text(BROKEN, "utf-8")

    report = check(repository, f"update {named}")

    assert broken_in(report, repository) == ["../plain/sub/app.json", "conf/a.json"]


@pytest.mark.e2e
@pytest.mark.parametrize(
    "command", ["cd link; update a.json", "cd link; update", "update link/../app.json"]
)
def test_check_when_a_command_goes_through_a_link_then_reports_the_file_once(
    repository: Path, command: str
) -> None:
    other = repository.with_name("other")
    (repository / "link").symlink_to(other / "conf", target_is_directory=True)
    changed = other / ("app.json" if "app.json" in command else "conf/a.json")
    changed.write_text(BROKEN, "utf-8")

    report = check(repository, command)

    assert report.count("cannot be parsed") == 1


def test_check_when_a_command_names_many_folders_then_still_ends_in_time(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mcp_json_yaml_toml.services.change_check.SEARCH_SECONDS", 0.2)
    names = [f"d{number}" for number in range(1500)]
    for name in names:
        (repository / name).mkdir()
    (repository / "app.json").write_text(BROKEN, "utf-8")
    files = " ".join(f"{name}/x.json" for name in names)
    started = time.monotonic()

    report = check(repository, f"mv {' '.join(names)} {files} app.json")

    assert broken_in(report, repository) == ["app.json"]
    assert time.monotonic() - started < 3


def test_check_when_a_submodule_names_a_filter_then_git_does_not_run_it(
    repository: Path, tmp_path: Path
) -> None:
    allow = ("-c", "protocol.file.allow=always")
    git(repository, *allow, "submodule", "add", "-q", str(tmp_path / "other"), "sub")
    git(repository, "commit", "-qm", "x", "--no-gpg-sign")
    submodule = repository / "sub"
    ran = tmp_path / "ran"
    git(submodule, "config", "filter.x.clean", f"echo > {ran}; cat")
    (submodule / ".gitattributes").write_text("*.json filter=x\n", "utf-8")
    (submodule / "app.json").touch()
    git(repository, "--no-optional-locks", "status")
    assert ran.exists()
    ran.unlink()

    check(repository)

    assert not ran.exists()
