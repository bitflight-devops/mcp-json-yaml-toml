# The yq program that the server runs

The server runs [mikefarah/yq](https://github.com/mikefarah/yq), a single program without dependencies, to read YAML in [the check after an edit](after-edit-check.md). The tools and the command `check` do not need it. This page says which version it uses, where it looks for it, and what it downloads. To install yq yourself, see [Run the server without downloading yq](install-yq.md). For the reasons to use yq, see [Why the server has each dependency](module-usage.md).

## Version

Each release of the server names the yq version that it was tested with, in `DEFAULT_YQ_VERSION` in [`backends/binary_manager.py`](../packages/mcp_json_yaml_toml/backends/binary_manager.py). Without `YQ_VERSION`, this command prints that version for the newest release of the server:

```bash
uvx --from mcp-json-yaml-toml@latest python -c "from mcp_json_yaml_toml.backends.binary_manager import get_yq_version; print(get_yq_version())"
```

A workflow looks for a new yq release every Monday. If the tests pass with it, the workflow opens a pull request that changes the version.

## Where the server looks

The server uses the first yq that it finds:

1. The file that `YQ_BINARY_PATH` names. If there is no such file, the server reports an error and looks no further.
2. An earlier download, in `~/.local/bin` or in the `binaries` folder of the installed package.
3. `yq` on the `PATH`, if it is mikefarah/yq in a version that fits.
4. A new download from GitHub.

A version on the `PATH` fits if it is `DEFAULT_YQ_VERSION` or newer. If `YQ_VERSION` is set, only that exact version fits.

[kislyuk/yq](https://github.com/kislyuk/yq), a Python program with the same name, never fits. The server leaves it alone and downloads the right one.

## Environment variables

| Variable                     | Effect                                                                                                                                                                                                           |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `YQ_BINARY_PATH`             | The path of a yq program. A leading `~` stands for the home folder. The server does not check the version, or that it is mikefarah/yq.                                                                           |
| `YQ_VERSION`                 | The version to use, with or without the `v`, such as `v4.55.1`. If the server neither finds nor can download that version, the check after an edit checks no YAML. Remove the variable, or set `YQ_BINARY_PATH`. |
| `GITHUB_TOKEN` or `GH_TOKEN` | A token that the server sends to `github.com` with the download. The download also works without one.                                                                                                            |

## Download

The server downloads yq when a check first needs it. The file is about 15 MB and comes from `github.com`, which redirects to `release-assets.githubusercontent.com`. If a proxy signs the connections of your computer, [Certificates](environment-variables.md#certificates) says how to make the server trust it.

The server checks the file against its SHA-256 checksum. The package holds the checksums of `DEFAULT_YQ_VERSION`. For another version, the server also downloads the list of checksums of that release.

If a second server starts during a download, it waits as long as the file grows. If the download ends early, the next server continues it. After 90 seconds without progress, a waiting server downloads a copy of its own.

## Files

The server saves yq in the first of these folders that it can write to:

- `~/.local/bin`
- the `binaries` folder of the installed package

| File                                     | Content                                                             |
| ---------------------------------------- | ------------------------------------------------------------------- |
| `yq-<system>-<processor>-<version>`      | The program, such as `yq-linux-amd64-v4.55.1`. Windows adds `.exe`. |
| `yq-<system>-<processor>-<version>.part` | A download that is not complete                                     |
| `yq-<system>-<processor>-<version>.lock` | Marks the server that downloads                                     |

The server never deletes an old version, because another server may still use it. After you stop every server, you can delete all of them. If the next server finds no other yq that fits, it downloads one.

## Time limit

The server stops each run of yq after 30 seconds, and the check says that the file was not checked because `yq command timed out after 30 seconds`. One check can run yq more than once.

## Systems

The server can find and download yq on Linux, macOS, and Windows, on x86-64 and ARM64 processors. On any other system, set `YQ_BINARY_PATH`. The server does not look at the `PATH` there.
