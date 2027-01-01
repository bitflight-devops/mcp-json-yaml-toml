# Third-Party Notices and Attribution

This package (`jsonschema`) is an independent, clean-room port written in Blood (`v0.0.26`)
inspired by the architecture, API design, and multi-draft conformance coverage of the Rust
`jsonschema` library, tested against the official JSON Schema Test Suite.

## Upstream Reference Library

- **Project:** `Stranger6667/jsonschema`
- **Repository:** <https://github.com/Stranger6667/jsonschema>
- **Commit Studied:** `ba46d554f6a655484a42028c26b1211693f8d8f1` (2026-12-29)
- **License:** MIT License
- **Original Copyright:** Copyright (c) 2020-2026 Dmitry Dygalo

## Conformance Test Vectors

- **Project:** `json-schema-org/JSON-Schema-Test-Suite`
- **Repository:** <https://github.com/json-schema-org/JSON-Schema-Test-Suite>
- **Commit Studied:** `5010d028b8ad1ae1cce4ee85e495730cd38f374a` (2026-12-21)
- **License:** MIT License
- **Original Copyright:** Copyright (c) 2012 Julian Berman

The official validation test vectors embedded in `suite_fixtures_tests.blood` are redistributed
under the MIT License of `JSON-Schema-Test-Suite`.

## Independent Port Notice

All Blood source files in this repository are implemented natively in pure Blood (`caps: []`,
`0 unsafe`, zero FFI) using Blood's `std` library and official `regex` package. No Rust source
files or compiled artifacts are included in this repository.
