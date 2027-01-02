# The server as a program in Blood

[Blood](https://blood-lang.org) is a young compiled language. The maintainer chose it because a fast experimental language is a fun choice for a small project, and wants the server to be what `uv` is: a compiled program that people install as a Python package. This page says what that means here, what Blood already offers, and what we do not know.

## The choice

1. **The whole server becomes one program.** It reads the files, makes the outline, finds the schemas, checks the data, speaks MCP, and is the command `mcp-json-yaml-toml`. In the wheel of `uv` 0.14.0, the command `uv` is the Rust program itself, and Python runs only for `python -m uv`. Ours will be the same.
2. **One part at a time.** A part is a whole tool, from reading the file to the answer. The pull request that moves it deletes its Python code. The outline went first, and [the check](#the-second-part) second. The search for schemas and the server itself are still Python.
3. **Released part by part.** The outline is the first part that people get, with [pull request 279](https://github.com/bitflight-devops/mcp-json-yaml-toml/pull/279), which lists the parts that follow. Until the last one, the package is half program and half Python. The maintainer first wanted all parts at once, and on 1 January 2027 chose not to wait.
4. **No system loses the server without a word.** Python goes only when the program works on Windows. Intel Macs may stay on the last Python version if Blood does not work there, and the documentation then says so.
5. **`data_diff` does not move.** It is removed, because agents [compared as well without it](removed-tools.md).
6. **The check covers JSON Schema draft 4, 6, 7, 2019-09, and 2020-12.** Of the 1,376 schemas that we could read from the catalog of SchemaStore on 1 January 2027, 41 name draft 4, 11 name draft 6, and 15 name 2019-09. The templates of Azure use draft 4 too. A file whose schema uses another version is reported as "not checked". The Python check had to stay until the one in Blood passed the official tests for all five versions. It does, and the Python one is gone.
7. **Blood reads YAML in place of `yq`.** The condition was that merge keys work and both agree on [a large set of real files](#how-we-know-that-the-outlines-are-right). The server does not run `yq` any more.
8. **YAML that breaks the indentation rule of YAML 1.2 is read.** Two examples are a closing bracket and a quoted line that are not indented enough. `yq` reads most of these files too, and gives the same values. The outline then adds a note with the line.
9. **The Python code is a reference and not a contract.** The version in Blood can give a better answer, and need not give the same one. We ran the program on real files that we collected, to find faults. [A list](#what-differs-from-the-python-outline) has the kinds of differences, with the reason for each. The comparison runs again when the version of Blood changes.
10. **The outline is for large files that have no schema,** such as a log in JSON Lines with several kinds of records, which can have gigabytes. So the program reads such a file record by record and keeps only a summary. A log of 1 GB takes 7 seconds and 14 MB of memory that way. With all values in one table, it took 13.8 seconds and 4.7 GB.

## What the outline of a log has to show

On 1 January 2027 we tried the outline on the log of an agent session: 25.7 MB of JSON Lines, with 16 kinds of lines. The Python outline lists the values of a field only if there are at most six, so it names none of the kinds. One message can also take several lines, which all repeat its token counts. The sum over all lines is 2,506,147, and the real total is 668,506.

So we wrote an outline by kind as a try-out. It names the field that tells the kinds apart, describes each kind separately, and says of a repeated ID how many different ones there are. Then 15 agents with a small model answered five questions about the log each. For nine of them, all names in the log were replaced by invented ones, because a model can know the format.

| What the agent had  | Agents with five right answers | Right answers | Average time with invented names |
| ------------------- | ------------------------------ | ------------- | -------------------------------- |
| No outline          | 3 of 5                         | 22 of 25      | 126 s                            |
| The Python outline  | 2 of 5                         | 19 of 25      | 139 s                            |
| The outline by kind | 4 of 5                         | 24 of 25      | 98 s                             |

Seven of the ten wrong answers were totals of a count that repeats, and no agent with the outline by kind got those wrong. This is one file and five agents for each row, so it shows a direction and not a size. The Python outline did not help here.

The five questions did not need several kinds of lines at once. So a second test asked what the maintainer would want to know from the logs of 74 agents, 7,102 lines: for each model, how many tool calls timed out, how long the agents waited for them, what the requests behind them cost, and which tool failed most, and also which type of agent had the most failed calls. The call, its result, and the price of its request are on different lines. We put 59 timeouts into a copy of the logs, because there was only one, and replaced the names again. The question did not say that one request can take several lines.

| What the agent had                                | Agents with the right cost | Right answers | Average time |
| ------------------------------------------------- | -------------------------- | ------------- | ------------ |
| No outline                                        | 1 of 3                     | 10 of 12      | 92 s         |
| The Python outline                                | 1 of 3                     | 10 of 12      | 79 s         |
| The outline by kind                               | 0 of 3                     | 8 of 12       | 58 s         |
| The outline by kind, which also says what repeats | 5 of 5                     | 19 of 20      | 70 s         |

Every agent joined the lines correctly. Seven of the nine in the first three rows counted the price of a request once for each call in it. The outline by kind said that 3,023 lines have 1,036 different IDs, and that did not stop them. The last row had one more sentence: lines with the same ID repeat the same token counts, so a sum over the lines counts them more than once. All five agents then got it right. We checked that sentence on three logs. It came up only for the lines that do repeat their counts.

The outline in Blood therefore starts with the kinds:

- It groups the records by a field, such as `type`, and not by their keys. This log has 111 different sets of keys.
- It says which field it chose. The choice is a guess, so an agent can name another field.
- It names a kind by a path that `jq` and `yq` also take, `select(.type == "assistant")`. The same path as `key_path` gives the outline of that kind alone.
- It says which fields repeat on all records with the same ID. It works this out from the whole file and not from a sample, and leaves it out if there are too many IDs to hold.
- It has pages, because the whole outline of this log needs about ten.

### Two designs

Two agents designed this outline without knowing of each other, and we built both. They gave the same kinds of lines, and read the file differently:

- **One read.** The program reads the file once, on three threads, and decides on the kinds while it reads. It keeps a description for each field that could tell the kinds apart. That took 4.9 seconds and 106 MB for 1 GB.
- **Two reads.** The first read takes a sample of the whole file, which includes each kind of record that is rare. From it, the program decides which field tells the kinds apart, which names are data, and which IDs repeat. The second read describes the file by that plan, and starts again if it meets something that the plan does not fit. That took 6 seconds and 11 MB.

Then 12 agents with a small model used them, three for each design and set of questions. With two reads, 24 of 24 answers were right, and with one read 22 of 24. Two answers are too few to call one design better for agents. We chose two reads because it needs a tenth of the memory.

The sentence on repeated IDs has to give the consequence. "Lines with the same ID repeat the same token counts" led one of three agents to the right sum. With "so a sum over these records counts them more than once" added, three of three got it right.

### What other projects do

We compared how other projects describe data without a schema:

| Project                                                                                                                                                                                                        | What it does                                                                                                              | What we took                                                                                 |
| -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| [schemata](https://github.com/asfer/schemata/blob/cd78e9b1df3019b59348f80082b1680622f66214/src/stats.rs)                                                                                                       | Keeps one table of paths. It counts different values exactly up to a limit, and estimates beyond it                       | Both, for each path                                                                          |
| [JSONoid](https://github.com/dataunitylab/jsonoid-discovery/blob/3ac6bd3d8bf4d1658d44e677deac22f33b7934ba/src/main/scala/io/github/dataunitylab/jsonoid/discovery/transformers/DynamicObjectTransformer.scala) | Takes names for data if all values have one type and the names differ much from object to object                          | The same two signs, with a count in place of the entropy                                     |
| [Tagger](https://github.com/sdbs-uni-p/tagger-edbt2023/blob/62857eb0f5909443d01e1630f05c95361e71fd3a/tools/Tagger/Tagger-main/ite.py)                                                                          | Finds the field whose value decides which other fields a record has. It leaves out fields that always have the same value | That such a field is no choice                                                               |
| [quicktype](https://github.com/glideapps/quicktype/blob/18a1ad8b4e546cfe0bcb2193d3ae5e7f2c66aab9/packages/quicktype-core/src/rewrites/InferMaps.ts)                                                            | Takes an object for a dictionary from 20 names on if all values have one type, and from 50 names on if they are texts     | The 20, also for texts. Most such objects with 20 to 49 texts that we read were translations |
| [mongodb-schema](https://github.com/mongodb-js/mongodb-schema/blob/33be111cbc0f091ffcccb39786925248ee3d8595/bin/mongodb-schema)                                                                                | Its command describes a random sample of 1,000 records, all kinds together                                                | Nothing: a rare kind is not in such a sample                                                 |

## What Blood offers

We ran small programs with Blood 0.0.28 on Linux, except where the table says otherwise.

| Need                                  | State                                                                                                                                                                                                     |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| MCP over standard input and output    | Works with `fastmcp` 4.2.11 as the client: tools, output schemas, prompts, resources, and progress                                                                                                        |
| YAML                                  | Agrees with `yq` on our inputs, and keeps integers that `yq` rounds. We apply merge keys (`<<`) ourselves                                                                                                 |
| TOML                                  | Works, with the line of an error. It refuses integers of more than 64 bits                                                                                                                                |
| JSON                                  | Works, with the line of an error. It refuses comments and trailing commas, which we read and report                                                                                                       |
| Regular expressions of JSON Schema    | Work with limits: `\d` and `\w` also match characters outside ASCII                                                                                                                                       |
| A JSON Schema validator               | Exists since December 2026, in [several packages](#validators-in-blood). We wrote [our own](#the-second-part)                                                                                             |
| Downloads over HTTPS                  | Work with the certificates of the system. They ignore the proxy settings, and the library for encryption has no build for our Linux wheel. Its authors call it early, not audited, and not for production |
| File locks, safe writes, starting Git | Work                                                                                                                                                                                                      |
| Windows                               | With Blood 0.0.29, `jyt-core` gives the same outlines as Python on x86_64. Blood calls Windows experimental                                                                                               |
| Intel Macs                            | With Blood 0.0.29, `jyt-core` gives the same outlines as Python on macOS 15. Blood can build for them and does not test it                                                                                |

### Validators in Blood

An earlier version of this page said that there is none, which was wrong. On 31 December 2026 we ran four of the five that we found with Blood 0.0.29 on the [official tests](https://github.com/json-schema-org/JSON-Schema-Test-Suite/tree/b662859). All five have the MIT license and were less than two weeks old. Hebilicious is written for Blood 0.0.21, and 0.0.29 refuses its calls of `.to_owned()` on a `u64`. We ran a copy without these calls, so the code behind the link does not give that result by itself.

| Package                                                                                                                         | Versions of JSON Schema | Required tests passed                      | Lines  |
| ------------------------------------------------------------------------------------------------------------------------------- | ----------------------- | ------------------------------------------ | ------ |
| [Blood-Libs/jsonschema](https://github.com/Blood-Libs/jsonschema/tree/0fcf9ad8a7ec6db8a77f07e6e7286fdcdef1add4)                 | Draft 4 to 2020-12      | All 1,036 of draft 7, all 1,402 of 2020-12 | 6,861  |
| [Miskoto/blood-jsonschema](https://github.com/Miskoto/blood-jsonschema/tree/8326a14b906324d432ffe3d3b80487dae59c9c62)           | 2020-12                 | All 1,402                                  | 2,541  |
| [Hebilicious/jsonschema-blood](https://github.com/Hebilicious/jsonschema-blood/tree/bde1caf5a0e5d50e7a187567c44383391bc44581)   | 2020-12                 | All 1,402, in our changed copy             | 5,259  |
| [BunhourLong/blood-json-schema](https://github.com/BunhourLong/blood-json-schema/tree/7accb0bb83e55d3b99e41981c079c9ee24b7234e) | 2020-12                 | 1,349 of 1,402                             | 11,169 |
| [NusretOzates/blood-jsonschema](https://github.com/NusretOzates/blood-jsonschema/tree/ad7d15f)                                  | A part of it            | Not run                                    | 557    |

On the 4,886 test files of SchemaStore, Blood-Libs and `jsonschema-rs`, which was behind our check then, both gave an answer for 4,837, and the same one for 4,825. The other 12 are all files for Azure IoT Edge, where the Rust library also checks `contentMediaType`.

Our check needs two things that Blood-Libs did not do:

- **Say "not checked".** None of the four has such an answer. Blood-Libs reads a schema with an unknown version as 2020-12 and can then call the file valid. Miskoto and BunhourLong refuse such a schema.
- **Say why each form of a `oneOf` failed.** Of the four, only BunhourLong does.

We did not compare the places that their errors name.

### A YAML reader that follows `yq`

The outline reads YAML with Blood's own library. `yaml.blood` adds what was missing: it applies merge keys, it takes each number that `yq` takes, such as `1_000` and `0b11`, and it gives a line that is not indented enough more spaces and reads the file again. [`uq`](https://github.com/kaumnen/uq/tree/851182519615f53894bdc3751a257d0e173c9008e45f33f837b250e36aa6c5ba/src/yaml), a program in Blood with the MIT license, has a port of `go-yaml` 4.0.0, the library that reads YAML in `yq` 4.55.1. We have only read it.

The library gives the line of a fault, and not that of a value. But `Doc.as_bytes_with` gives no text if the file it is given ends before that text, so a few calls find where each text ends. This needs no second reading. It adds about 0.03 seconds and 7 MB to a file of 9.7 MB. The line is not known for a list without a key, for an object in braces without one, and for a text that does not stand in the file as it is, such as one with a `\`. On 1 January 2027, we compared 3.1 million values of 41,000 files with the marks of `libyaml`. 37 differ, because `libyaml` starts a value at its tag or its anchor, and these stood in a line above it.

## The first part

The whole tool `data` is in the program now, from the file to the finished outline. Python passes on the parameters and looks for the schema of the file.

These are the times of a whole call on one Linux machine with four cores. Before, Python alone made the outline:

| File               | Before | Now    |
| ------------------ | ------ | ------ |
| 1 KB, JSON Lines   | 20 ms  | 21 ms  |
| 157 KB, JSON Lines | 84 ms  | 31 ms  |
| 1.6 MB, JSON Lines | 0.81 s | 95 ms  |
| 10 MB, JSON Lines  | 6.6 s  | 0.18 s |
| 100 MB, JSON Lines |        | 0.88 s |

The program alone needs these, without Python:

| File             | Time   | Memory |
| ---------------- | ------ | ------ |
| 12.9 MB, JSON    | 0.11 s | 14 MB  |
| 9.7 MB, YAML     | 0.27 s | 89 MB  |
| 1 GB, JSON Lines | 7.0 s  | 14 MB  |

### How we know that the outlines are right

On 1 January 2027, a script read each line of an outline and counted in the same file, with `yq` 4.55.1 for YAML, and with `json` and `tomllib` of Python. It compared the types, the counts, and the values. The files come from public repositories:

| Format | Files | Right on every line | Refused by both | The rest                                                                                                                                          |
| ------ | ----- | ------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| JSON   | 4,000 | 3,995               | 2               | 2 have a key twice in one object, and Python keeps one of them. Python refuses 1                                                                  |
| TOML   | 950   | 398                 | 552             |                                                                                                                                                   |
| YAML   | 2,100 | 2,034               | 39              | 13 have a list or an object as a key, which JSON cannot name. 2 have a key twice. 8 have only comments. `yq` refuses 2, and the program refuses 2 |

We also let the program read all 23,492 YAML files that we had. `yq` reads 9 of them that the program refuses. Each has one of four things: a `%YAML` line of an odd form, an anchor behind `---` on the line of the first key, a block of text that holds only empty lines, if a comment after it starts further left than one of them but further right than its key, or UTF-16.

On 2 January 2027 we moved from Blood 0.0.29 to 0.0.30 and did not compare the files again, because the new compiler makes the same code from ours. The two programs for Linux on x86_64 are the same byte for byte. For Linux on ARM, for both kinds of Mac, and for Windows, we compared the LLVM IR, from which LLVM makes the program, and it is the same. The program for Windows also names the version of Blood.

### What differs from the Python outline

Each of these is on purpose, except the one with a link to an issue:

| What                                                       | Python                                       | The program                                                                          | Why                                                                                      |
| ---------------------------------------------------------- | -------------------------------------------- | ------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| A key path that matches nothing                            | `null`                                       | An error that says how to see what is there                                          | An agent took `null` for a value                                                         |
| A long outline                                             | Left out the deepest paths                   | Has pages                                                                            | Nothing is lost                                                                          |
| Values                                                     | At most six, if there are no more            | The most frequent ones, with counts, or the number of different ones and an example  | The kinds of a log were not named                                                        |
| A number                                                   | As Python or `yq` wrote it                   | As it is in the file                                                                 | An ID with 19 digits was rounded in some files                                           |
| A key that is twice in one object                          | Showed the last value                        | Shows both, and names the line, in every format                                      | The file is ambiguous                                                                    |
| A list or an object as a key in YAML                       | Named `""`                                   | Named `{...}` or `[...]`                                                             | `""` can be a real key                                                                   |
| A `.json` file with a value on each line                   | Read as several documents                    | Read as JSON Lines, and says so                                                      | Exports of databases and logs have this form                                             |
| A `.json` file that is not UTF-8                           | `U+FFFD` for each wrong byte                 | An error with the line                                                               | The data is not what the outline would show                                              |
| YAML in UTF-16                                             | Read                                         | Refused, with the line                                                               | Not built yet: [#327](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/327) |
| An empty `.json` file                                      | `null`                                       | An error                                                                             | It is not JSON                                                                           |
| TOML with `inf` or `nan`                                   | An error                                     | Shown                                                                                | TOML allows both                                                                         |
| YAML that is not indented enough                           | Read, without a word                         | Read, with the lines                                                                 | Other programs refuse it                                                                 |
| A text that JSON can write in two ways, such as `"\u00e9"` | As Python or `yq` wrote it                   | As JSON with the character itself, `"é"`. Above 256 characters, as it is in the file | Two spellings are one value                                                              |
| An alias inside its own value                              | Refused up to 1 MB, cut off in a larger file | Refused                                                                              | The size does not change what it means                                                   |
| YAML with a key of more than 1,024 characters              | Read                                         | Refused                                                                              | YAML does not allow it without a `?`                                                     |
| A key of more than 64 KB                                   | Read                                         | Refused, with the line. A log is read without that line                              | No outline can show it, and 48 such names of 4 MB took more than 1 GB of memory          |
| A system without the program                               | The same outline                             | A message that says so                                                               | The code exists once                                                                     |

## The second part

The check of a file against its schema is in the program now, from reading the file to the sentences. `validate`, the command `check`, and the check after an edit use it. The Python validator is deleted, and so are the download of `yq` and the code that ran it.

Python calls the program more than once for a file:

1. Without a schema, the program reads the file. It says whether the file can be read, and which schema it names itself. Python then looks for the schema that counts.
2. With a schema, the program reads only the schema at first, and names every linked schema that it needs. Python downloads them, and calls again until the program names no more. The program opens the data file only when it has them all, or the reason why one is missing.
3. After an edit, and only if there is something to report, Python also gives it the version from the last commit. The program then lists only what is new.

What the program does with them:

- **It checks by the rules of five versions of JSON Schema:** draft 4, draft 6, draft 7, 2019-09, and 2020-12. `official_tests.blood` runs the required official tests of each, and all pass. The optional ones, and those that need a check of `format`, are left out.
- **It says "not checked" where it cannot decide,** with the reason. Examples are a schema of another version, a linked schema that is missing, a [YAML tag](yaml-tags.md), and a [date without quotes](dates.md) in TOML. A file is `valid` only if all of it was read and every rule was decided.
- **It writes the sentences.** Each one names the line, the key path, what stands there, and what the schema takes there. For a value that fits no form of an `anyOf` or `oneOf`, it says what is wrong with [the closest one](union-errors.md).

Python still does this:

- It finds the schema of a file, in the order of [How a schema is chosen](../schema-choice.md).
- It downloads catalogs and schemas, and keeps the copies.
- It asks Git for the last commit, and remembers what the check after an edit has reported.
- It judges the form of the side file `.schemas/config.json`, with the library `jsonschema` ([#345](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/345)).
- It is the MCP server and the command `mcp-json-yaml-toml`.

## What `uv` does to build its wheels, and what we take from it

We read the build files of `uv` [at commit 26bb5c7](https://github.com/astral-sh/uv/tree/26bb5c7/.github/workflows), just after its version 0.14.0.

| Step of `uv`                                                                                       | Here                                                                                                                                      |
| -------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `maturin` puts the program into the wheel as the command itself                                    | `maturin` builds only Rust, so `hatch_build.py` does it. The program becomes the command when Python no longer starts it                  |
| A wheel for each system, with the oldest system that it runs on in its name                        | The same. `hatch_build.py` reads the system from the program                                                                              |
| On some kinds of Linux, one program with its own C library, named for both kinds of distribution   | The same on every Linux that we build for. The one for ARM fits memory pages of up to 64 KB                                               |
| The program for Windows holds its own C runtime, and a check refuses one that does not             | The same. The computers that build it have the runtime, so no other test notices when it is missing                                       |
| A Mac with Apple silicon builds the program for Intel Macs and runs it with Apple's translation    | The same, and an Intel Mac also runs the end-to-end tests                                                                                 |
| Another job installs each finished wheel and runs it, for Linux in old distributions               | The build installs the wheel in an empty folder and runs the program. The Linux program also ran with an empty folder as its whole system |
| The release uses no caches, waits for all wheels, and publishes without a stored password          | The same                                                                                                                                  |
| A check compares the files in a wheel with an exact list                                           | Not yet. It pays when the wheel holds only the program                                                                                    |
| The source package builds the program, and a job tests that                                        | No. Without Blood, our source package gave a wheel without the program, so a release has no source package                                |
| Programs signed for macOS and Windows, a list of what each one contains, and a proof of its origin | Not planned. Signing needs accounts with Apple and Microsoft                                                                              |
| 32-bit systems, ARM on Windows, and processors such as s390x and riscv64                           | Blood builds for none of them, or does not run what it builds                                                                             |

For its commit hook, `uv` has [another repository](https://github.com/astral-sh/uv-pre-commit/blob/9c045ec19dc98040ec6b39dc18b1939e9640187a/pyproject.toml). Each tag there is a package that only names the release of `uv` to install. Our hook names this repository, so that no second one needs a commit for each release. Its source has no program, so a release also keeps `jyt-core` in this repository, as one Git ref for each system. These refs are neither branches nor tags, so a normal clone does not get them. `hatch_build.py` gets the one for its system with Git.

The program could also come from the published package of the release, or from the files of a GitHub release. We tried both. With the package, the hook cannot be installed while `uv` or `pip` holds back new packages, or while the index does not have the release. The build would also install the dependencies twice. With the files of a GitHub release, the build needs a way to github.com past the index that the person set. A Git ref needs only what the runner has used already, which is Git and the repository. It costs space on GitHub, 1.3 MB for the program for Linux on x86_64. A program that did not change takes no more space.

On one Linux machine with four cores and a copy of the repository on it, the middle of three first installs took 12.5 seconds with pre-commit 4.7.0, and 5.1 seconds with prek 0.6.2. With version 7.8.1, whose hook is pure Python, it took 12.3 and 4.0 seconds. All packages were in the cache.

`uv` runs on macOS 11 and newer. Ours needs macOS 15, because Blood builds for that by default. It can go down to 14.4, but a wheel cannot ask for 14.4: `packaging`, which names the wheels that fit, looks only at the 14.

## What we do not know

- **How often Blood gives a wrong result.** Its issue tracker has open reports of wrong values without an error. For the outline, [the comparison with other readers](#how-we-know-that-the-outlines-are-right) found no line that is wrong. Nothing takes over from a program that fails, so each part needs such a proof. A new version of Blood needs it again if it makes another program from our code.
- **How much each release of Blood breaks.** It promises no compatibility before 1.0. We pin the compiler by its SHA-256 and choose when to move.
- **How the outline does on other data.** The times come from one kind of record.
