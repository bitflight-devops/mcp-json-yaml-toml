---
paths:
  - "blood/**"
  - "hatch_build.py"
  - "scripts/*.sh"
  - "packages/mcp_json_yaml_toml/backends/core.py"
  - "packages/mcp_json_yaml_toml/services/outline.py"
  - "packages/mcp_json_yaml_toml/tests/test_core.py"
---

# jyt-core, the Program in Blood

[Blood](https://blood-lang.org) is young and changes almost daily, so look things up in the installed version: `blood guide list`, `blood guide std`, and `blood show <name>`.

```bash
scripts/install_blood.sh                 # the pinned compiler, into ~/.blood
export PATH="$HOME/.blood/bin:$PATH"
(cd blood && blood check && blood lint && blood test)
scripts/build_core.sh                    # needs musl-dev on Debian and Ubuntu
uv run pytest --no-cov -k "test_core or test_outline"
```

`scripts/build_core.sh` puts the program where the package looks for it. Git ignores it there. The tests that need it are skipped until it is built, and it is not rebuilt for you: build it again after each change in `blood/`.

## Two versions of the outline

`outline_in_python` answers where no program is: on Windows, Intel Macs, and other systems without a wheel of their own, in a package built from source, and when the program fails. Both versions have to give the same text for the same data (goal 4), so change both in one pull request. `test_core.py` compares them on generated data. When you add a case to the outline, add data that reaches it to `Generator`, and then break the Blood code on purpose to see that the comparison notices.

The Python version can go when every system that `manifest.json` names has a wheel, and the bundle runs such a wheel.

## What crosses the boundary

Python reads the file and hands over compact JSON, so numbers are written once, by Python. The Blood code compares and measures slices of that text, and never parses a number. Keep it that way: Python writes `1e-07` where Blood writes `0.0000001`.

## A new version of Blood

Change `toolchain` in `blood/package.blood`, and the three lines in `blood/toolchain.sha256`. The digests are in `https://anoma.ly/release/blood/cli/stable.json`. Compare them with `.github/release/seed.json` on the main branch of `anomalyco/blood`, which comes from another host.
