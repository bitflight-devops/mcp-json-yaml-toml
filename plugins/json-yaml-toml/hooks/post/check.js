// Tells Pi and Oh My Pi (OMP) which values break the schema after an edit.
//
// An event handler cannot call the MCP servers of the agent, so this starts its own.

import { spawn } from "node:child_process";
import { resolve } from "node:path";
import { createInterface } from "node:readline";

const COMMAND = "uvx";
const ARGS = ["mcp-json-yaml-toml@latest", "--hook"];
const ANSWER_MS = 30_000;

function startServer() {
  const child = spawn(COMMAND, ARGS, { stdio: ["pipe", "pipe", "ignore"] });
  const waiting = new Map();
  const server = { running: true, stop: () => child.kill() };
  let lastId = 0;

  const end = () => {
    server.running = false;
    for (const answer of waiting.values()) answer(undefined);
    waiting.clear();
  };
  child.on("error", end);
  child.on("exit", end);
  child.stdin.on("error", end);

  createInterface({ input: child.stdout }).on("line", (line) => {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      return; // Not from the server
    }
    waiting.get(message?.id)?.(message.result);
    waiting.delete(message?.id);
  });

  const send = (message) =>
    child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
  const ask = (method, params) =>
    new Promise((answer) => {
      if (!server.running) return answer(undefined);
      waiting.set(++lastId, answer);
      send({ id: lastId, method, params });
    });

  const ready = ask("initialize", {
    protocolVersion: "2025-06-18",
    capabilities: {},
    clientInfo: { name: "json-yaml-toml-hook", version: "1" },
  }).then(() => server.running && send({ method: "notifications/initialized" }));

  server.check = async (change) => {
    await ready;
    const result = await ask("tools/call", {
      name: "check_changed_files",
      arguments: change,
    });
    if (!result || result.isError) return undefined;
    return JSON.parse(result.content[0].text).hookSpecificOutput
      ?.additionalContext;
  };
  return server;
}

export default function (agent) {
  const began = new Map();
  let server;
  const start = () => {
    if (!server?.running) server = startServer();
  };

  // The first start can take long, because uvx downloads the server
  agent.on("session_start", start);
  agent.on("session_shutdown", () => server?.stop());
  agent.on("tool_call", (event) => {
    began.set(event.toolCallId, Date.now());
  });

  agent.on("tool_result", async (event, context) => {
    const duration = Date.now() - (began.get(event.toolCallId) ?? Date.now());
    began.delete(event.toolCallId);
    if (!["bash", "edit", "write"].includes(event.toolName)) return undefined;

    start();
    const { path, command, input } = event.input;
    let timer;
    const report = await Promise.race([
      server.check({
        cwd: context.cwd,
        file_path: path ? resolve(context.cwd, path) : "",
        // The edit tool of OMP takes a script that names the files
        command: command ?? input ?? "",
        duration_ms: duration,
      }),
      new Promise((giveUp) => {
        timer = setTimeout(giveUp, ANSWER_MS);
      }),
    ]);
    clearTimeout(timer);
    if (!report) return undefined;
    return { content: [...event.content, { type: "text", text: report }] };
  });
}
