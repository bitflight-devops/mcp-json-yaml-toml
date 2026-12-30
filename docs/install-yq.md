# Run the server without downloading yq

By default, the server downloads yq from GitHub when a call first needs it. Install yq yourself if the computer cannot reach GitHub, or if you do not want the download.

1. Install [mikefarah/yq](https://github.com/mikefarah/yq#install) with one of these commands:

   Do not use `apt install yq` on Debian or Ubuntu. That package is another program with the same name, which the server cannot use.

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

3. Compare the version with [the one that the server needs](yq-wrapper.md#version). If yours is the same or newer, and the server finds `yq` on its `PATH`, the server does not download yq. A copy that the server downloaded earlier still comes first. To use yours, follow step 4. Follow it too if your client starts the server with another `PATH`, or if your computer runs another system than Linux, macOS, or Windows, or has another processor than x86-64 or ARM64. There, the server does not look at its `PATH`.

4. In any other case, name the file in the settings of your client:

   ```json
   {
     "mcpServers": {
       "json-yaml-toml": {
         "command": "uvx",
         "args": ["mcp-json-yaml-toml"],
         "env": {
           "YQ_BINARY_PATH": "/usr/local/bin/yq"
         }
       }
     }
   }
   ```

   The server then uses that file without a check of its version. A version older than the one that the server needs can fail or give wrong results.

If the computer has no network, or none of these package managers, download the file for its system from the [release page of yq](https://github.com/mikefarah/yq/releases). You can do that on another computer. Copy the file to the computer that runs the server, and set `YQ_BINARY_PATH`. On Linux and macOS, also make the file executable with `chmod +x`.
