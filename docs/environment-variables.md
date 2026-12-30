# Environment variables

The server reads these variables when it starts. [Change the settings of the server](clients.md#change-the-settings-of-the-server) says where to set them in your client.

## Formats and schemas

| Variable                | Default          | Effect                                                                                                                                                                                                                                                                                     |
| ----------------------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `MCP_CONFIG_FORMATS`    | `json,yaml,toml` | The formats that the tools accept, separated by commas. `json` includes JSON Lines. The server ignores a name that it does not know. If it knows none of the names, it uses the default. The [check after each edit](after-edit-check.md) covers all formats, whatever this variable says. |
| `MCP_SCHEMA_CACHE_DIRS` | None             | More folders with schemas, separated by `:`, or by `;` on Windows. A leading `~` stands for the home folder. The server ignores a folder that does not exist.                                                                                                                              |

## yq

`YQ_BINARY_PATH`, `YQ_VERSION`, `GITHUB_TOKEN`, and `GH_TOKEN` decide which yq program the server runs and how it downloads it. [The yq program that the server runs](yq-wrapper.md#environment-variables) describes them.

## Logging

| Variable              | Default                                               | Effect                                                                                                                                                    |
| --------------------- | ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MCP_JYT_LOG_LEVEL`   | `WARNING`                                             | The lowest level that is logged: `TRACE`, `DEBUG`, `INFO`, `SUCCESS`, `WARNING`, `ERROR`, or `CRITICAL`. Any other value stops the server when it starts. |
| `MCP_JYT_LOG_FILE`    | `~/.local/share/mcp-json-yaml-toml/logs/server.jsonl` | The log file. It holds one JSON object for each line. A leading `~` stands for the home folder.                                                           |
| `MCP_JYT_LOG_CONSOLE` | None                                                  | `1`, `true`, or `yes` also writes the log to the standard error output.                                                                                   |

The server starts a new log file after 10 MB and keeps five old ones.
