#!/usr/bin/env node
/**
 * Opensky -> IsaacLab harness CLI.
 *
 * The harness owns the loop (fast-path, safety, trace, success halt); the
 * robot adapter is an opensky-robot/1 service. Opensky's CustomGateway is
 * still the native provider for the VLM turn.
 *
 * Usage:
 *   node opensky_isaac_agent.js --request "pick up the cube"
 *   node opensky_isaac_agent.js --trace runs/agent.jsonl
 *   printf 'stop\nresume\nhome\n' | node opensky_isaac_agent.js
 */
const readline = require("node:readline");
const { parseArgs } = require("node:util");
const { RobotClient } = require("../lib/robot-client");
const { Trace } = require("../lib/trace");
const { createSession } = require("../harness/session");

const DEFAULTS = {
  bridge: process.env.ISAAC_BRIDGE_URL || "http://127.0.0.1:8765",
  vlmBase:
    process.env.ISAAC_VLM_BASE_URL ||
    process.env.OPENSKY_CUSTOM_BASE_URL ||
    "http://127.0.0.1:8000/v1",
  vlmModel: process.env.ISAAC_VLM_MODEL || "strata",
  vlmKey: process.env.ISAAC_VLM_API_KEY || "",
};

function reporter({ json }) {
  return (event) => {
    if (json) {
      process.stdout.write(JSON.stringify(event) + "\n");
      return;
    }
    if (event.type === "done") {
      process.stdout.write(event.text + "\n");
      return;
    }
    if (event.type === "error") {
      process.stderr.write(event.message + "\n");
      return;
    }
    if (event.type === "status") {
      process.stderr.write(event.text + "\n");
      return;
    }
    if (event.type === "action") {
      process.stderr.write(
        "Acting: " + event.steps.map((s) => s.action).join(", ") + "\n",
      );
      return;
    }
    if (event.type === "result" && event.state) {
      const ee = event.state.tcp_pos_w || event.state.ee_pos_w;
      process.stderr.write(
        "Bridge: " +
          (ee ? "tcp=[" + ee.map((x) => x.toFixed(3)).join(", ") + "] " : "") +
          (event.state.object_pos_w
            ? "object=[" + event.state.object_pos_w.map((x) => x.toFixed(3)).join(", ") + "]"
            : "") +
          (event.halt
            ? "  STOP" + (event.halt_reason ? "(" + event.halt_reason + ")" : "")
            : "") +
          "\n",
      );
    }
  };
}

async function main() {
  let parsed;
  try {
    parsed = parseArgs({
      allowPositionals: true,
      options: {
        request: { type: "string" },
        bridge: { type: "string" },
        "vlm-base": { type: "string" },
        "vlm-model": { type: "string" },
        "vlm-key": { type: "string" },
        trace: { type: "string" },
        json: { type: "boolean", default: false },
        help: { type: "boolean", short: "h", default: false },
      },
    });
  } catch (e) {
    process.stderr.write(e.message + "\n");
    return 2;
  }
  const options = parsed.values;
  if (options.help) {
    process.stdout.write(
      "Usage: opensky_isaac_agent.js [--request TEXT] [--bridge URL] " +
        "[--vlm-base URL] [--vlm-model ID] [--vlm-key KEY] [--trace FILE] [--json]\n" +
        "Reads one request per line from stdin when no request is given.\n",
    );
    return 0;
  }

  const config = {
    bridge: options.bridge || DEFAULTS.bridge,
    vlmBase: options["vlm-base"] || DEFAULTS.vlmBase,
    vlmModel: options["vlm-model"] || DEFAULTS.vlmModel,
    vlmKey: options["vlm-key"] || DEFAULTS.vlmKey,
  };
  let robot;
  try {
    robot = new RobotClient({ baseUrl: config.bridge });
  } catch (error) {
    process.stderr.write(error.message + "\n");
    return 2;
  }

  const trace = options.trace ? new Trace(options.trace) : null;
  const emit = reporter({ json: options.json });
  const session = createSession({ emit, robot, ...config, trace });

  let exiting = false;
  const stop = async (signal) => {
    if (exiting) return;
    exiting = true;
    try {
      await session.hold("operator:" + signal);
    } catch {
      // The error is already reported by the session; still exit.
    } finally {
      process.exit(130);
    }
  };
  process.on("SIGINT", () => stop("SIGINT"));
  process.on("SIGTERM", () => stop("SIGTERM"));

  const requestText =
    options.request ?? (parsed.positionals.join(" ").trim() || null);
  const oneShot = requestText !== null;
  const input = oneShot
    ? null
    : readline.createInterface({ input: process.stdin, terminal: false, crlfDelay: Infinity });

  let code = 0;
  const runOne = async (text) => {
    if (!text.trim()) return;
    try {
      await session.run(text);
      if (session.status === "failed") code = 1;
    } catch (e) {
      code = e.exit ?? 1;
      if (!e.emitted) process.stderr.write(e.message + "\n");
    }
  };

  try {
    if (oneShot) {
      await runOne(requestText);
    } else {
      for await (const line of input) await runOne(line);
    }
  } finally {
    session.close();
    trace?.close();
    input?.close();
  }
  return code;
}

main().then((code) => process.exit(code));
