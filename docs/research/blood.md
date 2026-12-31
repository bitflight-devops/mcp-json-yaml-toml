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

## What Blood 0.0.28 offers

We ran small programs on Linux, except where the table says otherwise.

| Need                                  | State                                                                                                                                     |
| ------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| MCP over standard input and output    | Works with `fastmcp` 4.2.11 as the client: tools, output schemas, prompts, resources, and progress                                        |
| YAML                                  | Agrees with `yq` on our inputs, and keeps integers that `yq` rounds. It does not apply merge keys (`<<`)                                  |
| TOML                                  | Works, with the line of an error. It refuses integers of more than 64 bits                                                                |
| JSON                                  | Works, with the line of an error. It refuses comments and trailing commas, which we accept                                                |
| Regular expressions of JSON Schema    | Work with limits: `\d` and `\w` also match characters outside ASCII                                                                       |
| A JSON Schema validator               | Missing. We found none in its library, packages, and tools                                                                                |
| Downloads over HTTPS                  | Work with the certificates of the system. They ignore the proxy settings, and the library for encryption has no build for our Linux wheel |
| File locks, safe writes, starting Git | Work                                                                                                                                      |
| Windows                               | Blood calls it experimental. Not tried yet                                                                                                |
| Intel Macs                            | Blood can build for them and does not test it. Not tried yet                                                                              |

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

## What we do not know

- **How often Blood gives a wrong result.** Its issue tracker has open reports of wrong values without an error. For the outline, the comparison with Python covers 400 generated documents in each test run, and 24,000 once, without a difference. When the Python code is gone, nothing takes over from a program that fails, so each part needs its own proof before that.
- **How much work the validator is.** Our guess is 4,000 to 9,000 lines of Blood. The outline has about 500.
- **How much each release of Blood breaks.** It promises no compatibility before 1.0. We pin the compiler by its SHA-256 and choose when to move.
- **How the outline does on other data.** The times come from one kind of record.
