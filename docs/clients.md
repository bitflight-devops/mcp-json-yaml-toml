# Add the server to your client

Each client below starts the server with `uvx`, which downloads it on the first start. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) first.

The [check after each edit](after-edit-check.md) runs only after the edit tools of the agent. To check files that a shell command changes, set up the [check before a commit](commit-hook.md).

## Claude Code

Run these commands in Claude Code:

```text
/plugin marketplace add bitflight-devops/mcp-json-yaml-toml
/plugin install json-yaml-toml@mcp-json-yaml-toml
```

If Claude Code asks you to run `/reload-plugins`, run it.

The plugin adds the tools of the server and the check after each edit.

## Codex

Run these commands in a terminal:

```bash
codex plugin marketplace add bitflight-devops/mcp-json-yaml-toml
codex plugin add json-yaml-toml@mcp-json-yaml-toml
```

The plugin adds the tools and the check after each edit. Codex runs the check only after you have approved the hook of the plugin.

## OMP

Run these commands in a terminal:

```bash
omp plugin marketplace add bitflight-devops/mcp-json-yaml-toml
omp plugin install json-yaml-toml@mcp-json-yaml-toml
```

The plugin adds the tools and the check after each edit.

## Pi

Run this command in a terminal:

```bash
pi install git:github.com/bitflight-devops/mcp-json-yaml-toml
```

The package adds only the check after each edit. It does not add the tools.

## VS Code with GitHub Copilot

Create `.mcp.json` in the top folder of your project, or `~/.copilot/mcp-config.json` for all projects:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "type": "stdio",
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"]
    }
  }
}
```

The documentation of VS Code describes [both files](https://code.visualstudio.com/docs/agents/reference/mcp-configuration).

## Zed

Add this key to `~/.config/zed/settings.json`, or on Windows to `%APPDATA%\Zed\settings.json`:

```json
{
  "context_servers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "env": {}
    }
  }
}
```

The documentation of Zed describes [MCP servers](https://zed.dev/docs/ai/mcp).

## Continue

Create `.continue/mcpServers/json-yaml-toml.yaml` in your project:

```yaml
name: json-yaml-toml
version: 0.0.1
schema: v1
mcpServers:
  - name: json-yaml-toml
    command: uvx
    args:
      - mcp-json-yaml-toml
```

The documentation of Continue describes [MCP servers](https://docs.continue.dev/customize/deep-dives/mcp).

## Claude Desktop, Cursor, and Windsurf

These clients read the same JSON:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"]
    }
  }
}
```

Add it to the file of your client:

| Client                                                                                          | File                                                                         |
| ----------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) on macOS   | `~/Library/Application Support/Claude/claude_desktop_config.json`            |
| [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) on Windows | `%APPDATA%\Claude\claude_desktop_config.json`                                |
| [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) on Linux   | `~/.config/Claude/claude_desktop_config.json`                                |
| [Cursor](https://cursor.com/docs/mcp)                                                           | `.cursor/mcp.json` in your project, or `~/.cursor/mcp.json` for all projects |
| [Windsurf](https://docs.windsurf.com/windsurf/cascade/mcp)                                      | `~/.codeium/windsurf/mcp_config.json`                                        |

Quit Claude Desktop and start it again after you change the file.

## Change the settings of the server

Set the [environment variables](environment-variables.md) in the place that your client reads, and restart the client. Most of these examples turn JSON off.

### Claude Code settings

Add `env` to `~/.claude/settings.json`:

```json
{
  "env": {
    "MCP_CONFIG_FORMATS": "yaml,toml"
  }
}
```

### Codex settings

Codex does not pass the variables of your shell to the server. Run this command, which puts your own entry in place of the server of the plugin:

```bash
codex mcp add json-yaml-toml --env MCP_CONFIG_FORMATS=yaml,toml -- uvx mcp-json-yaml-toml@latest --hook
```

Without `--hook`, the check after each edit fails.

### OMP settings

Add this line to `~/.omp/agent/.env`:

```text
MCP_CONFIG_FORMATS=yaml,toml
```

### Pi settings

In Pi, the server only runs the check after each edit, so `MCP_CONFIG_FORMATS` has no effect. Set other variables in the shell that starts Pi:

```bash
MCP_JYT_LOG_LEVEL=DEBUG pi
```

### Settings of the other clients

Add `env` to the entry of the server. In a JSON file, it looks like this:

```json
"env": {
  "MCP_CONFIG_FORMATS": "yaml,toml"
}
```

In Continue, it looks like this:

```yaml
env:
  MCP_CONFIG_FORMATS: yaml,toml
```

## Install the server on an Intel Mac

Set `UV_NO_BUILD_PACKAGE` to `cryptography caio` before the first start, in the place that [Change the settings of the server](#change-the-settings-of-the-server) names for your client. It needs `uv` 0.6.5 or newer, because older versions ignore it. To try it in a terminal:

```bash
UV_NO_BUILD_PACKAGE="cryptography caio" uvx mcp-json-yaml-toml --help
```

The newest versions of these two libraries have no package for Intel Macs, so `uvx` compiles them. That takes a few minutes, and it fails if the Mac has no OpenSSL to build with. With the variable, `uvx` takes the last versions that have a package: `cryptography` 48.0.1 and `caio` 0.13.0. They are older, so they miss later security fixes.

## Run your own copy of the server

To try a change to the server, clone this repository and start the server from the clone. Replace the path with your own:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uv",
      "args": [
        "run",
        "--project",
        "/path/to/mcp-json-yaml-toml",
        "mcp-json-yaml-toml"
      ]
    }
  }
}
```

## Find out why the server does not start

1. Check that your client can find `uvx`:

   ```bash
   uvx --version
   ```

   If the command works in a terminal but not in the client, the client has another `PATH`. Use the absolute path of `uvx` as the `command`.

2. Start the MCP Inspector with the server:

   ```bash
   npx @modelcontextprotocol/inspector uvx mcp-json-yaml-toml
   ```

   The Inspector prints the address of a page. Open the page, connect the server that it lists, and open the tools of the server. If you see `data` and `data_schema`, the server works and the fault is in the settings of your client.

3. Read the [log file](environment-variables.md#logging) of the server.

If the server cannot download yq, see [Run the server without downloading yq](install-yq.md). For any other fault, [open an issue](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues).
