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
- `backends/yq.py`: `execute_yq()` and error parsing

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
# Test nested TOML output (previously limited, now supported in v4.52.2+)
result = execute_yq('.section', input_file='test.toml', input_format=FormatType.TOML, output_format=FormatType.TOML)
print(result.stdout)
"
```

## yq Evolution Notes

- **v4.52.2+**: Supports nested TOML output (earlier versions only supported scalars)
- **TOML bug fixes**: Table scope after comments, subarray parsing

## TOML Output Flow

The server handles TOML output through yq with an auto-fallback mechanism:

```
1. User requests data from TOML file
2. Server calls execute_yq() with output_format=FormatType.TOML
3. yq serializes the result:
   - For scalars: outputs valid TOML key-value
   - For nested structures (v4.52.2+): outputs valid TOML table content
   - For nested structures (older versions): returns error "only scalars..."
4. If YQExecutionError with "only scalars" in stderr AND output_format was auto-selected:
   - Server retries with FormatType.JSON (auto-fallback)
5. If output_format was explicitly requested by user:
   - Server raises ToolError (no fallback)
```

Key code locations:

- `should_fallback_toml_to_json()` in `formats/base.py`: decides whether to fall back
- `_handle_data_get_value()` in `services/get_operations.py`: fallback for `data`
- `data_query()` in `tools/query.py`: fallback for `data_query`

The fallback ONLY triggers when:

1. `output_format_explicit=False` (user didn't explicitly request TOML)
2. `output_fmt == FormatType.TOML` (output was defaulted to TOML from input)
3. `input_format == FormatType.TOML` (input file is TOML)
4. `"only scalars" in str(e.stderr)` (yq returned the specific scalar limitation error)

## Binary Detection and Version Requirements

This project uses the Go-based mikefarah/yq, NOT the Python kislyuk/yq.

**System yq selection logic** (`_find_system_yq()`):

1. Check if yq is in PATH
2. Verify it's mikefarah/yq (contains "mikefarah/yq" in version output)
3. Check version is >= `DEFAULT_YQ_VERSION` (minimum required)
4. If version is older, download the pinned version instead

This ensures reproducible behavior - older system yq versions may lack required
features (e.g., nested TOML output support added in v4.52.2).

Key functions:

- `_get_yq_version_string()`: Extract version from yq binary
- `_version_meets_minimum()`: Compare versions using tuple comparison
- `_find_system_yq()`: Find compatible system yq or return None

## Weekly Update Workflow

The `.github/workflows/yq-update.yml` workflow:

1. Checks for a new yq release and validates its tag
2. Runs `.github/scripts/update_yq_pin.py <version>`, which updates `DEFAULT_YQ_VERSION` and `DEFAULT_YQ_CHECKSUMS`
3. Runs the tests against the new version and opens a pull request if they pass

The script reads checksums with `fetch_checksums_from_github()`, as the server does. Each line of the upstream file has one hash per algorithm, so the first 64-character hash is not the SHA-256. Do not parse the file anywhere else.
