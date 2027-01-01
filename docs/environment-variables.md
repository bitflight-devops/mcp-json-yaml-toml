# Environment variables

The server reads these variables when it starts. [Change the settings of the server](clients.md#change-the-settings-of-the-server) says where to set them in your client.

## Formats and schemas

| Variable                | Default          | Effect                                                                                                                                                                                                                                                                                     |
| ----------------------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `MCP_CONFIG_FORMATS`    | `json,yaml,toml` | The formats that the tools accept, separated by commas. `json` includes JSON Lines. The server ignores a name that it does not know. If it knows none of the names, it uses the default. The [check after each edit](after-edit-check.md) covers all formats, whatever this variable says. |
| `MCP_SCHEMA_CACHE_DIRS` | None             | More folders with schemas, separated by `:`, or by `;` on Windows. A leading `~` stands for the home folder. The server ignores a folder that does not exist or that it cannot open. The command [`check`](commit-hook.md#copies-of-schemas) uses these schemas too, and names them.       |
| `NETRC`                 | `~/.netrc`       | The file with your [logins for schemas](schema-choice.md#schemas-that-need-a-login). A leading `~` stands for the home folder. Git reads this variable too, if its curl is version 8.16 or newer, but takes a `~` as it is.                                                                |

## yq

`YQ_BINARY_PATH`, `YQ_VERSION`, `GITHUB_TOKEN`, and `GH_TOKEN` decide which yq program the server runs and how it downloads it. [The yq program that the server runs](yq-wrapper.md#environment-variables) describes them.

## Certificates

When the server downloads yq, a schema, or a schema catalog, it trusts the certificates of the operating system, the public ones in [certifi](https://github.com/certifi/python-certifi), and those that you name here. Each variable adds certificates and takes none away, so neither one limits the server to the certificates that it names.

| Variable        | Default | Effect                                                                                                                                                  |
| --------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SSL_CERT_FILE` | None    | A PEM file with more certificates, such as the CA certificate of a proxy that signs the connections. The server passes over a file that it cannot read. |
| `SSL_CERT_DIR`  | None    | Folders with more certificates in PEM files, separated by `:`, or by `;` on Windows. The names of the files do not matter.                              |

The downloads go through the proxy that `HTTPS_PROXY` names, except those from the hosts in `NO_PROXY`.

If you start the server with `uvx`, uv first downloads the server itself, and has [its own rules for certificates](https://docs.astral.sh/uv/concepts/authentication/certificates/).

## Logging

| Variable              | Default                                               | Effect                                                                                                                                                    |
| --------------------- | ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MCP_JYT_LOG_LEVEL`   | `WARNING`                                             | The lowest level that is logged: `TRACE`, `DEBUG`, `INFO`, `SUCCESS`, `WARNING`, `ERROR`, or `CRITICAL`. Any other value stops the server when it starts. |
| `MCP_JYT_LOG_FILE`    | `~/.local/share/mcp-json-yaml-toml/logs/server.jsonl` | The log file. It holds one JSON object for each line. A leading `~` stands for the home folder.                                                           |
| `MCP_JYT_LOG_CONSOLE` | None                                                  | `1`, `true`, or `yes` also writes the log to the standard error output.                                                                                   |

The server starts a new log file after 10 MB and keeps five old ones.
