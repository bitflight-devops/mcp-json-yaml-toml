// Tells Pi and Oh My Pi (OMP) which values break the schema after an edit.
//
// An event handler cannot call the MCP servers of the agent, so this starts its own.

import { spawn } from "node:child_process";
import { accessSync, constants, statSync } from "node:fs";
import { delimiter, isAbsolute, join } from "node:path";
import { createInterface } from "node:readline";

const COMMAND = process.platform === "win32" ? "uvx.exe" : "uvx";
const ARGS = ["mcp-json-yaml-toml@latest", "--hook"];
// OMP does not say when the user cancels, so these limits are also the longest wait
const START_MS = 8_000;
// The server can take 8 seconds to ask Git repositories and then 10 to download a schema
const CHECK_MS = 25_000;
const DATA_FILE = /\.(json[cl]?|ndjson|ya?ml|toml)\b/;
const TOO_SLOW =
  "The schema check of JSON, YAML and TOML files took too long. " +
  "This change was not checked, and the check is off until the session ends.";
const STOPPED = Symbol("stopped");

// OMP loads this file again for each subagent. All of them use one server.
const shared = (globalThis[Symbol.for("json-yaml-toml-hook")] ??= {
  sessions: 0,
  server: undefined,
});

// Gives STOPPED if the answer is late or the user cancels
function waitFor(answer, limitMs, cancelled) {
  const signals = [AbortSignal.timeout(limitMs)];
  if (cancelled) signals.push(cancelled);
  const signal = AbortSignal.any(signals);
  const stopped = new Promise((stop) => {
    if (signal.aborted) stop(STOPPED);
    signal.addEventListener("abort", () => stop(STOPPED), { once: true });
  });
  return Promise.race([answer, stopped]);
}

function canRun(path) {
  try {
    accessSync(path, constants.X_OK);
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

// Windows looks in the current folder first, where a project can have a uvx of its own
function findCommand() {
  return (process.env.PATH ?? "")
    .split(delimiter)
    .map((folder) => folder.replace(/^"(.*)"$/, "$1"))
    .filter(isAbsolute)
    .map((folder) => join(folder, COMMAND))
    .find(canRun);
}

function startServer(command) {
  const child = spawn(command, ARGS, { stdio: ["pipe", "pipe", "ignore"] });
  const waiting = new Map();
  const server = {
    running: true,
    answered: false,
    late: false,
    stop: () => {
      child.kill();
      end();
    },
  };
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
  }).then(() => {
    if (!server.running) return;
    server.answered = true;
    server.late = false;
    send({ method: "notifications/initialized" });
  });

  server.check = async (change, began, cancelled) => {
    if ((await waitFor(ready, START_MS, cancelled)) === STOPPED) {
      server.late = !cancelled?.aborted;
      return undefined;
    }
    if (!server.running) return undefined;
    const call = ask("tools/call", {
      name: "check_changed_files",
      arguments: { ...change, duration_ms: Date.now() - began },
    });
    const result = await waitFor(call, CHECK_MS, cancelled);
    if (result === STOPPED) {
      server.late = !cancelled?.aborted;
      // The server says it all only once, so it must forget the report that is lost
      server.stop();
      return server.late ? TOO_SLOW : undefined;
    }
    if (!result || result.isError) return undefined;
    return JSON.parse(result.content[0].text).hookSpecificOutput
      ?.additionalContext;
  };
  return server;
}

// Gives nothing if an edit would only wait for a server that does not work
function getServer() {
  const { server } = shared;
  if (!server || (!server.running && server.answered && !server.late)) {
    const command = findCommand();
    shared.server = command && startServer(command);
    return shared.server;
  }
  return server.running && (server.answered || !server.late)
    ? server
    : undefined;
}

export default function (agent) {
  const began = new Map();

  agent.on("session_start", () => {
    shared.sessions += 1;
    // The first start can take long, because uvx downloads the server
    getServer();
  });
  agent.on("session_shutdown", () => {
    shared.sessions -= 1;
    if (shared.sessions > 0) return;
    shared.server?.stop();
    shared.server = undefined;
  });
  agent.on("tool_call", (event) => {
    began.set(event.toolCallId, Date.now());
  });

  agent.on("tool_result", async (event, context) => {
    const start = began.get(event.toolCallId) ?? Date.now();
    began.delete(event.toolCallId);
    if (!["edit", "write"].includes(event.toolName)) return undefined;
    const { path, paths = [], input = "" } = event.input;
    const names = path ? [path] : paths;
    // In the form of a patch, the server leaves out a file that did not change.
    // Only the script of the edit surely names the files in an OMP before 19.9.1.
    const headers = names.map((name) => `*** Update File: ${name}`);
    const command = [...headers, input].join("\n");
    if (!DATA_FILE.test(command)) return undefined;

    const server = getServer();
    if (!server) return undefined;
    const report = await server.check(
      { cwd: context.cwd, command },
      start,
      context.signal,
    );
    if (!report) return undefined;
    return { content: [...event.content, { type: "text", text: report }] };
  });
}
