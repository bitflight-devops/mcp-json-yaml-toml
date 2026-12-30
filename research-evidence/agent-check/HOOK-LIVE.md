# The hook running inside a live Claude Code

Claude Code 2.1.358. The plugin is installed from a local marketplace
(`claude plugin marketplace add <arm>` then `claude plugin install json-yaml-toml@localshelf -s project`),
so the `PostToolUse` `mcp_tool` hook in `plugins/json-yaml-toml/hooks/hooks.json` is the one that runs.
`claude -p` reports it as `hook_started`/`hook_response` with `hook_name: "PostToolUse:Edit"`, and the
server's text reaches the model as `hookSpecificOutput.additionalContext`.

One prompt, three Edit calls, same session, both arms, model haiku:
`(1) in hallA.json set seats to 48; (2) in hallA.json change the name to Hall Alpha;
(3) in hallB.json delete the final closing brace.`

PR 172 (5b17098), run folder `probe-C`:

    Edit 1 hallA.json -> hallA.json breaks its schema (file://.../room.schema.json): $.seats: 48 is greater than the maximum of 40.
    Edit 2 hallA.json -> hallA.json still breaks its schema: $.seats: 48 is greater than the maximum of 40.
    Edit 3 hallB.json -> hallB.json cannot be parsed as JSON: Expecting ',' delimiter: line 5 column 1 (char 79).

main (5fe5391), run folder `probe-B`:

    Edit 1 hallA.json -> hallA.json breaks its schema (file://.../room.schema.json). $.seats: 48 is greater than the maximum of 40
    Edit 2 hallA.json -> {}
    Edit 3 hallB.json -> hallB.json cannot be parsed as JSON: Expecting ',' delimiter: line 5 column 1 (char 79).

So: the hook fires live, for a broken file and for a schema error; the model is given the text; and the
only behavioural difference between the arms shows up on the second edit, as PR 172 describes.

A separate finding: the dedup state lives in the MCP server process. `claude -p --resume` starts a new
server, so the reminder does not survive a resume; it only works inside one session.
