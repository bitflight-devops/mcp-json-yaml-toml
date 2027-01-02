# How the search for schemas is built in Blood

The search decides which schema a data file has, and gets the text of that schema. It moves from Python into the program `jyt-core`, as the second part of [the plan for Blood](blood.md). This page says how it is built, why, and what a user gets differently. The branch is `claude/blood-search`. Nothing in the Python package calls it yet.

## What is built

`jyt-core search FILE...` answers for all files of a run at once. It knows the schema of the call, the schema that the file names, `.schemas` in the project, in the folders above it, and in the home folder, and the catalogs that these extend, also in other Git repositories. The Python tests that ask for a schema only through the tools and the commands are on the branch `claude/search-tests`. They are the test for the switch.

Not built yet: the public fallback, the user schema associations and catalogs, the list that `find` shows, `refresh`, and the links from one schema to another.

## The interface

Three designs were compared on 2 January 2027. We chose the one in which the rules know no file and no download.

```blood
namespace jyt.search
pub fn find(subjects: Vec<Subject>, reach: Reach, upto: Upto, until: Timestamp) -> Vec<Answer>   // built
pub fn survey(place: Option<Subject>, words: str, until: Timestamp) -> Survey                    // planned
pub fn change(move what: Change, until: Timestamp) -> Changed fails { Refused }                  // planned
pub fn settings() -> Settings fails { Refused }                                                  // planned
pub fn refresh(until: Timestamp) -> Vec<Renewed>                                                 // planned
```

- `Reach.Everyone` is for `check`: only what everyone with the same project has. `Reach.Computer` adds the layer of this computer.
- `Upto` says how far to go. `Choice` names the schema, and `Text` also gets it. `Links` is planned, and also gets all that the schema links to.
- `find`, `survey`, and `refresh` never fail. What goes wrong is the answer of the files that need it, and of no other.
- In one call, each file, setting, and address is read at most once. Nothing is kept in memory between two calls.
- If everything is saved, the program starts neither Python nor Git.

`refresh` and `settings` stand beside `change`, because `refresh` changes no setting and `settings` changes nothing.

## The seam inside

`jyt.choice` holds every rule about which schema counts, and reads nothing. It answers, or fails with `Wants`, which names the facts that it lacks. `jyt.gather` gets those facts for all files side by side, and calls the choice again from the top. It is the only place that waits.

One rule keeps this right: a fact that is not known yet never counts as absent. So no lookup says "not known". It fails with `Wants`, and only `jyt.gather` catches that. A test gives the facts in many random orders and expects one answer. A new kind of fact belongs in that test.

`jyt.choice` asks for one step at a time. A first check through three repositories therefore waits three times. To ask ahead would be faster, and would ask servers for schemas that do not count.

## Schemas in other Git repositories

A commit is a list of file names, and the contents of the few files that count. No Git folder is kept. The other design was to fetch the whole commit and to lay it out as files. We measured both with one small schema, over the proxy of one computer:

| First check of a file             | The whole commit | The names, then the contents |
| --------------------------------- | ---------------- | ---------------------------- |
| SchemaStore, 6,170 files          | 1,970 ms, 7.4 MB | 345 ms, 348 KB for the names |
| home-assistant/core, 32,216 files | 14,652 ms, 46 MB | 809 ms, 1.4 MB for the names |

Each repository has a folder in `~/.cache/mcp-json-yaml-toml/git/`:

| File                  | Holds                              | Counts                         |
| --------------------- | ---------------------------------- | ------------------------------ |
| `<digits>.tip`        | The commit of a tag or branch      | An hour. For a full ID, always |
| `<digits>.tip.failed` | Why the last slow try failed       | A minute, for all processes    |
| `<commit>.list`       | The files of the commit, and a sum | While a tip leads to it        |
| `<ID>.<ending>`       | The content of one file            | Always                         |

Each file is written at once, and a damaged one counts as not there. So two processes need no lock. `.tip` does not name the tag or the repository yet. `refresh` needs both.

Git runs in a new folder that only this user can open, and nothing is checked out, so no filter and no hook can run. Git must not ask the user anything. Its message is not shown if it can hold a login.

## What a user gets differently from the Python search

1. After a download or a fetch that failed within 2 seconds, the next check asks again. A slower failure counts for a minute, for all processes. Python waits a minute in a running server, and asks again with each `check`.
2. If the branch of a shared repository has moved and its server sends no single files of the old commit, one check says so. The next one uses the new commit. Python keeps the whole old commit.
3. Each fetch gets at most half of the time that is left, so that the next repository and the web have time too. In Python, all repositories share 30 seconds, and 8 after an edit.
4. A repository in which the files of a folder are out of order or there twice is refused with that reason. `git fsck` reports it too. Python reads it.
5. Each repository is fetched once more after the switch, because the saved files have another form.

Each slice adds its own differences here. The maintainer sees the list before the switch.

## What we do not know

- Azure DevOps was not tried. GitHub, GitLab.com, and Bitbucket send the names without the contents.
- If a fetch takes so long that its process is killed, its folder stays in the folder for temporary files.
