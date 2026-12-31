# A part of the server in Blood

[Blood](https://blood-lang.org) is a young compiled language. This page says which part of the server is written in it, how that part gets to people, and why the rest stays in Python.

## The question

An agent asks for an outline before it reads a large file. On a JSON file of 95 MB, that call took 31 seconds, and 25 of them went into the outline itself. Would a compiled program do better, and can people still install the server with `uvx` and nothing else?

## Where the line runs

| Option                           | Why it lost or won                                                                                                                                  |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| Speed up the Python              | Measuring all values of a path in one step gives the same text in 17 seconds. That is worth having, and still slow.                                 |
| A library that Python loads      | A fault in it ends the server. Blood also cannot build such a library for the C library that lets one file run on every Linux distribution.         |
| The whole server in Blood        | It needs a JSON Schema validator. We found none in Blood. `jsonschema-rs` already checks 92 MB in [0.07 seconds](other-projects.md).                |
| **A program that Python starts** | If it fails, Python does the work. A start takes about a millisecond. Python still reads the file and writes the messages, so nothing else changes. |

## What it gives

These are times on one Linux machine with four cores, for records with the same keys. The program and Python gave the same text each time.

| File   | Outline in Python | Outline in Blood | Whole call before | Whole call after |
| ------ | ----------------- | ---------------- | ----------------- | ---------------- |
| 1 KB   |                   |                  | 14 ms             | 15 ms            |
| 157 KB |                   |                  | 45 ms             | 23 ms            |
| 1.6 MB |                   |                  | 398 ms            | 91 ms            |
| 10 MB  | 2.3 s             | 0.14 s           | 2.8 s             | 0.64 s           |
| 95 MB  | 25 s              | 1.3 s            | 31 s              | 6.8 s            |

What is left of a call is Python that reads the file and looks for its schema.

## The choice

1. The outline is written in Blood, and Python hands it the data as compact JSON. The other parts stay in Python until one of them is slow for a person.
2. Each system that can run the program gets a wheel with it inside, as `uv` does for its Rust program. A wheel without it serves all others. Nobody needs Blood to install the server or to build it from source.
3. Python can still make the same outline. A test compares both on generated data on each system that has the program, because everyone has to get the same answer.

## What we do not know

- **How often Blood gives a wrong result.** Its issue tracker has open reports of wrong values without an error. The comparison covers 400 generated documents in each test run, and 24,000 once, without a difference. It cannot rule out others.
- **How it does on other data.** The times come from one kind of record.
- **Windows.** Blood calls its Windows build experimental, so Windows gets the Python version.
