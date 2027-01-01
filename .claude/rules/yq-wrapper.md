---
paths:
  - "packages/mcp_json_yaml_toml/backends/**"
  - "packages/mcp_json_yaml_toml/tests/test_yq*.py"
  - ".github/workflows/yq-*.yml"
  - ".github/scripts/update_yq_pin.py"
---

# yq Backend Guidelines

- `backends/base.py`: `FormatType`, and the exceptions
- `backends/binary_manager.py`: version pin, checksums, download, and discovery
- `backends/shared_download.py`: one download of yq for servers that start at the same time
- `backends/yq_process.py`: `run_yq()`, which runs an expression on YAML text, and reads the errors of yq

Only the check after an edit runs yq, for a changed file in YAML and for a schema in YAML. `yaml_utils.py` has the expressions. The tools and `check` read files with `jyt-core`.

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
from mcp_json_yaml_toml.backends.yq_process import run_yq
print(run_yq('.section', 'section: {key: 010}'))
"
```

## TOML Handling

Do not trust yq to read TOML. Even in v4.55.1 it loses values of some valid files and refuses others. `docs/module-usage.md` lists the faults. So `run_yq()` takes only YAML.

## Binary Detection and Version Requirements

This project uses the Go-based mikefarah/yq, NOT the Python kislyuk/yq.

**System yq selection logic** (`find_system_yq()`):

1. Check if yq is in PATH
2. Verify it's mikefarah/yq (contains "mikefarah/yq" in version output)
3. If `YQ_VERSION` is set, accept only that exact version
4. Otherwise, accept `DEFAULT_YQ_VERSION` or newer
5. If the version does not fit, download the one from `get_yq_version()` instead

This ensures reproducible behavior - older system yq versions may read a file differently.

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
