---
paths:
  - "packages/mcp_json_yaml_toml/backends/**"
  - "packages/mcp_json_yaml_toml/tests/test_yq*.py"
  - ".github/workflows/yq-*.yml"
  - ".github/scripts/update_yq_pin.py"
---

# yq Backend Guidelines

- `backends/base.py`: `FormatType`, `YQResult`, and the exceptions
- `backends/binary_manager.py`: version pin, checksums, download, and discovery
- `backends/shared_download.py`: one download of yq for servers that start at the same time
- `backends/yq_process.py`: runs the yq binary, and reads its output and errors
- `backends/yq.py`: `execute_yq()`, and what it does around yq's TOML faults

## Version Pinning

`DEFAULT_YQ_VERSION` in `backends/binary_manager.py` pins yq. This ensures:

- Reproducible builds across all environments
- Consistent behavior regardless of GitHub API availability
- Known capabilities and limitations

## Checking yq Capabilities

Before making assumptions about yq limitations, verify against the pinned version:

```bash
# Check current pinned version
grep DEFAULT_YQ_VERSION packages/mcp_json_yaml_toml/backends/binary_manager.py

# Test specific behavior
uv run python -c "
from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import execute_yq
result = execute_yq('.section', input_file='test.toml', input_format=FormatType.TOML, output_format=FormatType.TOML)
print(result.stdout)
"
```

## yq Evolution Notes

- **v4.52.2+**: Supports nested TOML output (earlier versions only supported scalars)
- **TOML bug fixes**: Table scope after comments, subarray parsing

## TOML Handling

yq reads and queries TOML, but do not trust it to write TOML. Even in v4.55.1 it:

- drops nulls, or writes them as `""` inside arrays
- writes control characters as `\x01`, which TOML allows only since version 1.1
- can write a new top-level key into the last table of a list
- cannot read local dates and times (`unsupported type LocalDate`)
- turns `1.0` into `1` when the input is JSON

`execute_yq()` in `backends/yq.py` covers for this, so callers only ask for TOML:

1. yq evaluates the expression, and the result is parsed into Python data.
2. `dump_toml()` in `toml_utils.py` writes the data with tomlkit.
3. For TOML input, yq's own output is returned if it holds the same data, because it keeps comments.
4. A result TOML cannot represent (a null, a list, several tables) raises `TOMLOutputError`.

When the caller did not ask for TOML and got it only because the file is TOML, `should_fallback_toml_to_json()` in `formats/base.py` makes `data` and `data_query` return JSON instead of that error.

## Binary Detection and Version Requirements

This project uses the Go-based mikefarah/yq, NOT the Python kislyuk/yq.

**System yq selection logic** (`find_system_yq()`):

1. Check if yq is in PATH
2. Verify it's mikefarah/yq (contains "mikefarah/yq" in version output)
3. If `YQ_VERSION` is set, accept only that exact version
4. Otherwise, accept `DEFAULT_YQ_VERSION` or newer
5. If the version does not fit, download the one from `get_yq_version()` instead

This ensures reproducible behavior - older system yq versions may lack required features (e.g., nested TOML output support added in v4.52.2).

Key functions:

- `get_yq_version_string()`: Extract version from yq binary
- `version_meets_minimum()`: Compare versions using tuple comparison
- `find_system_yq()`: Find compatible system yq or return None

## Weekly Update Workflow

The `.github/workflows/yq-update.yml` workflow:

1. Checks for a new yq release and validates its tag
2. Runs `.github/scripts/update_yq_pin.py <version>`, which updates `DEFAULT_YQ_VERSION` and `DEFAULT_YQ_CHECKSUMS`
3. Runs the tests against the new version
4. Opens a pull request with the tested file, in a separate job

Only the second job can write to the repository, because the first one runs the new, unreviewed yq binary.

The script reads checksums with `fetch_checksums_from_github()`, as the server does. Each line of the upstream file has one hash per algorithm, so the first 64-character hash is not the SHA-256. Do not parse the file anywhere else.
