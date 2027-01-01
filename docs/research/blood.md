# The server as a program in Blood

[Blood](https://blood-lang.org) is a young compiled language. The maintainer chose it because a fast experimental language is a fun choice for a small project, and wants the server to be what `uv` is: a compiled program that people install as a Python package. This page says what that means here, what Blood already offers, and what we do not know.

## The choice

1. **The whole server becomes one program.** It reads the files, makes the outline, finds the schemas, checks the data, speaks MCP, and is the command `mcp-json-yaml-toml`. In the wheel of `uv` 0.14.0, the command `uv` is the Rust program itself, and Python runs only for `python -m uv`. Ours will be the same.
2. **One part at a time.** A part is a whole tool, from reading the file to the answer. The pull request that moves it deletes its Python code. The outline goes first, then the schemas, then the server itself.
3. **On a branch of its own.** The parts meet on the branch of [pull request 279](https://github.com/bitflight-devops/mcp-json-yaml-toml/pull/279). It goes to `main` when the program does all that `main` does, so nobody gets a release that is half one and half the other. That pull request lists the parts.
4. **No system loses the server without a word.** Python goes only when the program works on Windows. Intel Macs may stay on the last Python version if Blood does not work there, and the documentation then says so.
5. **`data_diff` does not move.** It is removed, because agents [compared as well without it](removed-tools.md).
6. **The check covers JSON Schema draft 7 and 2020-12 first.** We read `$schema` in 357 of the 714 schemas that SchemaStore hosts: 332 name draft 7, 20 name 2020-12, and 5 name another version or none. A file whose schema uses another version is reported as "not checked". The Python check goes only when the Blood one passes the official tests for both versions.
7. **Blood reads YAML in place of `yq`,** when merge keys work and both agree on a large set of real files.
8. **YAML that breaks the indentation rule of YAML 1.2 is read as `yq` reads it.** Two examples are a closing bracket and a quoted line that are not indented enough. The outline then adds a note with the line.
9. **The Python code is a reference and not a contract.** The version in Blood can give a better answer, and need not give the same one. We run both on the real files that we collected, to find faults. The pull request that deletes the Python outline lists the kinds of differences, with the reason for each. The comparison runs again when the version of Blood changes.
10. **The outline is for large files that have no schema,** such as a log in JSON Lines with several kinds of records, which can have gigabytes. So the program reads such a file record by record and keeps only a summary. In a try-out, a log of 1 GB took 4.8 seconds and 17 MB of memory that way. With all values in one table, it took 13.8 seconds and 4.7 GB.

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

## What Blood offers

We ran small programs with Blood 0.0.28 on Linux, except where the table says otherwise.

| Need                                  | State                                                                                                                                                                                                     |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| MCP over standard input and output    | Works with `fastmcp` 4.2.11 as the client: tools, output schemas, prompts, resources, and progress                                                                                                        |
| YAML                                  | Agrees with `yq` on our inputs, and keeps integers that `yq` rounds. It does not apply merge keys (`<<`)                                                                                                  |
| TOML                                  | Works, with the line of an error. It refuses integers of more than 64 bits                                                                                                                                |
| JSON                                  | Works, with the line of an error. It refuses comments and trailing commas, which we accept                                                                                                                |
| Regular expressions of JSON Schema    | Work with limits: `\d` and `\w` also match characters outside ASCII                                                                                                                                       |
| A JSON Schema validator               | Exists since December 2026, in [several packages](#validators-in-blood). One covers both of our versions                                                                                                  |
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

On the 4,886 test files of SchemaStore, Blood-Libs and the Rust library behind our check both gave an answer for 4,837, and the same one for 4,825. The other 12 are all files for Azure IoT Edge, where the Rust library also checks `contentMediaType`.

Our check needs two things that Blood-Libs does not do:

- **Say "not checked".** None of the four has such an answer. Blood-Libs reads a schema with an unknown version as 2020-12 and can then call the file valid. Miskoto and BunhourLong refuse such a schema.
- **Say why each form of a `oneOf` failed.** Of the four, only BunhourLong does.

We did not compare the places that their errors name.

### A YAML reader that follows `yq`

[`uq`](https://github.com/kaumnen/uq/tree/851182519615f53894bdc3751a257d0e173c9008e45f33f837b250e36aa6c5ba/src/yaml) is a program in Blood with the MIT license. Its YAML reader is a port of `go-yaml` 4.0.0, the library that reads YAML in `yq` 4.55.1. If it agrees with `yq` on our files, it is a shorter way to points 7 and 8 than changing the reader of Blood's library. We have only read it.

## The first part

The outline was the slowest part. Today Python still reads the file and hands the data to the program as compact JSON.

These are times on one Linux machine with four cores, for records with the same keys. The program and Python gave the same text each time.

| File   | Outline in Python | Outline in Blood | Whole call before | Whole call after |
| ------ | ----------------- | ---------------- | ----------------- | ---------------- |
| 1 KB   |                   |                  | 14 ms             | 15 ms            |
| 157 KB |                   |                  | 45 ms             | 23 ms            |
| 1.6 MB |                   |                  | 398 ms            | 91 ms            |
| 10 MB  | 2.3 s             | 0.14 s           | 2.8 s             | 0.64 s           |
| 95 MB  | 25 s              | 1.3 s            | 31 s              | 6.8 s            |

What is left of a call is Python that reads the file and looks for its schema. A library that Python loads was the other option. A fault in it ends the server, and Blood cannot build such a library for the C library that lets one file run on every Linux distribution.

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
| The source package builds the program, and a job tests that                                        | Not yet. Without Blood, our source package gives a wheel without the program, so it has to go before the Python code does                 |
| Programs signed for macOS and Windows, a list of what each one contains, and a proof of its origin | Not planned. Signing needs accounts with Apple and Microsoft                                                                              |
| 32-bit systems, ARM on Windows, and processors such as s390x and riscv64                           | Blood builds for none of them, or does not run what it builds                                                                             |

`uv` runs on macOS 11 and newer. Ours needs macOS 15, because Blood builds for that by default. It can go down to 14.4, but a wheel cannot ask for 14.4: `packaging`, which names the wheels that fit, looks only at the 14.

## What we do not know

- **How often Blood gives a wrong result.** Its issue tracker has open reports of wrong values without an error. For the outline, the comparison with Python covers 400 generated documents in each test run, and 24,000 once, without a difference. When the Python code is gone, nothing takes over from a program that fails, so each part needs its own proof before that.
- **Whether we write the validator or take one.** All of them are too new to trust without our own tests.
- **How much each release of Blood breaks.** It promises no compatibility before 1.0. We pin the compiler by its SHA-256 and choose when to move.
- **How the outline does on other data.** The times come from one kind of record.
