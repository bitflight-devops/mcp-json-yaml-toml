# Client Configuration Guide

**Audience:** End users and developers configuring MCP clients (Claude Desktop, Cursor, VS Code, etc.) to use the `mcp-json-yaml-toml` server.

This guide shows how to configure `mcp-json-yaml-toml` with various MCP clients. All examples use `uvx` for automatic dependency management.

## Claude Desktop

### Installation

Claude Desktop uses `uvx` to automatically manage the MCP server.

#### Configuration File Location

- **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`
- **Linux**: `~/.config/Claude/claude_desktop_config.json`

#### Basic Configuration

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

#### With Environment Variables

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "env": {
        "MCP_CONFIG_FORMATS": "json,yaml"
      }
    }
  }
}
```

### Restart Required

After modifying the configuration, restart Claude Desktop for changes to take effect.

---

## Claude Code

### Installation

Install [uv](https://docs.astral.sh/uv/), then run these commands in Claude Code:

```text
/plugin marketplace add bitflight-devops/mcp-json-yaml-toml
/plugin install json-yaml-toml@mcp-json-yaml-toml
```

The plugin adds the server and a hook. After Claude edits a JSON, JSON Lines, YAML or TOML file, the hook tells Claude if the edit broke the file, and what in it breaks its schema. If the schema is only a guess from the file's name, the message calls it a guessed schema. If several schemas fit equally, the message lists them. The hook never blocks or undoes an edit.

The hook also checks files that a shell command changed, if the command names them.

A file is broken if it cannot be parsed. This needs no schema. The hook compares the file with the last Git commit from before the edit:

| In the last commit | What the hook reports                                                                                                                                             |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Could be parsed    | The file is broken. A template in a `templates` folder, or with `{{` in its path, is left out.                                                                    |
| Did not exist      | The file is broken. A template is left out.                                                                                                                       |
| Was broken too     | The file is still broken. A template is left out, and so is a YAML file whose only fault is a repeated key. In JSON Lines, only bad lines that are new are named. |
| Had content        | The file is empty, or it is no longer UTF-8 text.                                                                                                                 |

A template is a file with `{{`, `{%`, `<%` or `<$` in it. The `${{ }}` of GitHub does not count. Outside a Git repository, every file counts as new. JSON can have comments and trailing commas, and they are not a fault. If an edit brings the first one into a `.json` file, the hook sends a note about it once. [JSON with comments](tools.md#json-with-comments) says what is in the note. TOML is judged as Python's own reader reads it, so a lone carriage return, a control character, and a key or a table that the file fills twice are faults. That reader takes TOML 1.1 from Python 3.15 on. On an older Python a file in TOML 1.1 is accepted, and a key or a table that the file fills twice is missed when the 1.1 syntax stands before it.

The hook stays silent when a file that can be parsed has no schema, when its schema cannot be downloaded, and when a link inside its schema cannot be resolved. It also stays silent about a value that the schema [cannot decide](tools.md#validate), such as a TOML date without quotes or a YAML value with a tag like `!Ref`. JSON Lines, TOML and YAML files over 1 MB, and JSON files over 10 MB are not checked, and the hook says so once. If yq does not work on a YAML file, for example because it could not be downloaded, the hook gives the reason once. If the project's [schema catalog](tools.md#project-schema-associations) cannot be used, or if a schema file on your machine that was chosen for the file is missing or is not a valid schema, the hook says so. A schema that is only a guess does not count as chosen. Errors in a file that breaks its schema are left out if the last Git commit had them too.

The hook describes an error in full once. If a later edit leaves everything that is wrong with the file as it was, the hook sends one short reminder with the first error and the number of others, so that a fix that failed does not look like one that worked. If anything changed, it reports all errors again. It does not remind of errors under a guessed schema, or that a file was not checked.

---

## Codex, OMP and Pi

These agents get the same check after each edit. Install [uv](https://docs.astral.sh/uv/) first.

Codex:

```bash
codex plugin marketplace add bitflight-devops/mcp-json-yaml-toml
codex plugin add json-yaml-toml@mcp-json-yaml-toml
```

Codex runs a hook only after you have approved it. Until then the check does not run, and Codex may not say so.

OMP (Oh My Pi):

```bash
omp plugin marketplace add bitflight-devops/mcp-json-yaml-toml
omp plugin install json-yaml-toml@mcp-json-yaml-toml
```

Pi:

```bash
pi install git:github.com/bitflight-devops/mcp-json-yaml-toml
```

For Codex and OMP, the plugin also adds the server's tools. For Pi, it only adds the check. OMP and Pi run a second server process for it. If that server cannot start, for example without a network, the agent waits for it once, for at most 8 seconds, and then works without the check. In Codex, a check can take up to 15 seconds. If one check in OMP or Pi takes more than 12 seconds, the agent is told that the check is off until the session ends.

---

## Cursor IDE

### Installation

Cursor uses the same MCP protocol but with a slightly different configuration format.

#### Configuration File

Edit `.cursor/mcp.json` in your project root:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "cwd": "${workspaceFolder}"
    }
  }
}
```

#### Global Configuration

For global installation, edit `~/.cursor/mcp.json`:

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

---

## VS Code with Continue

### Installation

The Continue extension for VS Code supports MCP servers.

#### Configuration

Edit `~/.continue/config.json`:

```json
{
  "models": [
    // Your model configuration
  ],
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"]
    }
  }
}
```

#### Workspace Configuration

For project-specific configuration, create `.continue/config.json` in your workspace:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "env": {
        "MCP_SCHEMA_CACHE_DIRS": "${workspaceFolder}/.schemas"
      }
    }
  }
}
```

---

## Windsurf Editor

### Installation

Windsurf has native MCP support with automatic server discovery.

#### Configuration

Edit `~/.windsurf/mcp/servers.json`:

```json
{
  "servers": [
    {
      "name": "json-yaml-toml",
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "enabled": true
    }
  ]
}
```

#### Project Configuration

Create `.windsurf/mcp.json` in your project:

```json
{
  "servers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "autoStart": true
    }
  }
}
```

---

## Zed Editor

### Installation

Zed supports MCP through its assistant panel.

#### Configuration

Edit `~/.config/zed/settings.json`:

```json
{
  "assistant": {
    "mcp_servers": {
      "json-yaml-toml": {
        "command": "uvx",
        "args": ["mcp-json-yaml-toml"]
      }
    }
  }
}
```

---

## Terminal/CLI Usage

### Using MCP Inspector for Testing

For interactive testing and debugging, use the official MCP Inspector:

```bash
# Install the inspector
npm install -g @modelcontextprotocol/inspector

# Test the server (opens browser UI at localhost:5173)
mcp-inspector uvx mcp-json-yaml-toml
```

---

## Local Development

When developing or testing locally, use `uv run` instead of `uvx`:

### Development Configuration

Create `.mcp.json` in your project root:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uv",
      "args": ["run", "mcp-json-yaml-toml"]
    }
  }
}
```

This uses your local development version instead of the published package.

---

## Environment Variables

All clients support passing environment variables to customize behavior:

| Variable                | Purpose                       | Example                   |
| ----------------------- | ----------------------------- | ------------------------- |
| `MCP_CONFIG_FORMATS`    | Enable specific formats       | `"json,yaml"`             |
| `MCP_SCHEMA_CACHE_DIRS` | Additional schema directories | `"/schemas:/app/schemas"` |

### Example with Multiple Variables

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "env": {
        "MCP_CONFIG_FORMATS": "yaml,toml",
        "MCP_SCHEMA_CACHE_DIRS": "/schemas"
      }
    }
  }
}
```

---

## Troubleshooting

### Server Not Starting

1. **Check Installation**:

   ```bash
   uvx mcp-json-yaml-toml
   ```

   The server waits for a client. Press Ctrl+C to stop it.

2. **Verify Configuration Path**:
   - Ensure config file is in correct location
   - Check JSON syntax is valid

3. **Check Configuration**:
   - Review your MCP client's configuration file for syntax errors
   - Ensure the server command path is correct

### Permission Issues

If the server can't access files:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "cwd": "/path/to/config/files"
    }
  }
}
```

### Format Not Supported

Check enabled formats:

```bash
MCP_CONFIG_FORMATS=json,yaml,toml uvx mcp-json-yaml-toml
```

### Schema Validation Issues

Add schema directories:

```json
{
  "env": {
    "MCP_SCHEMA_CACHE_DIRS": "~/.schemas:/usr/share/schemas"
  }
}
```

---

## Advanced Configurations

### Custom Working Directory

Set specific working directory for file operations:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"],
      "cwd": "${workspaceFolder}/configs"
    }
  }
}
```

---

## Platform-Specific Notes

### Windows

- Use forward slashes in paths: `C:/Users/name/configs`
- Or escape backslashes: `C:\\Users\\name\\configs`

### macOS

- Grant terminal/IDE permissions for file access if prompted
- Homebrew Python may require additional PATH configuration

### Linux

- Ensure `~/.local/bin` is in PATH for uvx
- May need to install `python3-venv` package on some distributions

---

## Getting Help

1. **Check server is accessible**:

   ```bash
   which uvx
   uvx --version
   ```

2. **Test server directly**:

   ```bash
   uvx mcp-json-yaml-toml
   ```

3. **Report issues**:
   <https://github.com/bitflight-devops/mcp-json-yaml-toml/issues>
