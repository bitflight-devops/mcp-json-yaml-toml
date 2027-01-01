# Run the server without downloading yq

[The check after an edit](after-edit-check.md) reads YAML with yq. By default, the server downloads yq from GitHub when that check first needs it. Install yq yourself if the computer cannot reach GitHub, or if you do not want the download.

1. Do not use `apt install yq` on Debian or Ubuntu. That package is another program with the same name, which the server cannot use. Install [mikefarah/yq](https://github.com/mikefarah/yq#install) with one of these commands:

   | System          | Command                                        |
   | --------------- | ---------------------------------------------- |
   | macOS and Linux | `brew install yq`                              |
   | Windows         | `winget install --id MikeFarah.yq`             |
   | Windows         | `choco install yq`                             |
   | Any, with Go    | `go install github.com/mikefarah/yq/v4@latest` |

2. Print the version:

   ```bash
   yq --version
   ```

   The output names `https://github.com/mikefarah/yq/` and a version.

3. Compare the version with [the one that the server needs](yq-wrapper.md#version). The server uses your yq and downloads nothing if all of these are true:

   - Your version is the same or newer. If `YQ_VERSION` is set, only that exact version counts.
   - Your client starts the server with a `PATH` that has `yq`.
   - The computer runs Linux, macOS, or Windows on an x86-64 or ARM64 processor. On any other computer, the server does not look at its `PATH`.
   - The server has not already downloaded the version that it needs. That copy comes first.

4. If one of them is not true, set `YQ_BINARY_PATH` to the path of the file, such as `/usr/local/bin/yq`. [Change the settings of the server](clients.md#change-the-settings-of-the-server) shows where your client reads it.

   The server then uses that file without a check of its version. A version older than the one that the server needs can fail or give wrong results.

If the computer has no network, or none of these package managers, download the file for its system from the [release page of yq](https://github.com/mikefarah/yq/releases). You can do that on another computer. Copy the file to the computer that runs the server, and set `YQ_BINARY_PATH`. On Linux and macOS, also make the file executable with `chmod +x`.
