#!/usr/bin/env node
/**
 * 用 Opensky 的 agent 循环驱动 IsaacLab。
 *
 * - 复用 opensky 的 CustomGateway（OpenAI-compatible provider）：
 *   VLM 走本地 strata 或任意兼容 /v1/chat/completions 的服务。
 * - “屏幕”来自 IsaacLab 桥接服务 /screen（相机 RGB）。
 * - 模型输出的 desktop 工具动作原样 POST 给 /act，由桥接层映射成
 *   末端 IK 目标 / 夹爪 / 重置。
 *
 * 用法：
 *   node opensky_isaac_agent.js --request "find the cube and pick it up"
 *   node opensky_isaac_agent.js --vlm-base http://127.0.0.1:8000/v1 --vlm-model strata
 *   printf 'look at the cube\nclick the cube\ntype close\n' | node opensky_isaac_agent.js
 */
const path = require("node:path");
const readline = require("node:readline");
const { parseArgs } = require("node:util");

const openskyDir =
  process.env.OPENSKY_DIR || path.resolve(__dirname, "../../opensky");
const { CustomGateway } = require(path.join(openskyDir, "app/vercel.js"));

const DEFAULTS = {
  bridge: process.env.ISAAC_BRIDGE_URL || "http://127.0.0.1:8765",
  vlmBase:
    process.env.ISAAC_VLM_BASE_URL ||
    process.env.OPENSKY_CUSTOM_BASE_URL ||
    "http://127.0.0.1:8000/v1",
  vlmModel: process.env.ISAAC_VLM_MODEL || "strata",
  vlmKey: process.env.ISAAC_VLM_API_KEY || "",
};

// 追加在 desktop agent 系统提示之后，说明“屏幕”和动作在仿真里的含义。
const ISAAC_PREFERENCES = `You are driving a Franka Panda in an IsaacLab simulation. The screenshot is the simulation camera; there is no real desktop.
The screenshot is 640 x 480 in this setup. Coordinates are normalized to 1000 x 1000, origin top-left. Convert image pixels to normalized coordinates using the actual image size: x_norm = x_pixel / (width - 1) * 1000, y_norm = y_pixel / (height - 1) * 1000. Never send raw pixel coordinates.
- click / move: move the end-effector TCP to the 3D point under that pixel (the bridge raycasts the camera depth image), then step the sim.
- double_click: move to the point and close the gripper (pick).
- right_click: move to the point and open the gripper (release).
- type: only the words close, open, home, reset are robot commands. Do not type free text.
- label: highlight a point in the reply only; it does not move the robot.
- wait: let the simulation run briefly.
Use one or two actions per call, then inspect the new screenshot. To pick the cube: click its top center, then double_click the same point. Avoid open/press/scroll unless nothing else works.`;

function dataUrl(buffer) {
  return "data:image/jpeg;base64," + Buffer.from(buffer).toString("base64");
}

async function fetchJson(url, options, timeoutMs = 60000) {
  const signal = AbortSignal.timeout(timeoutMs);
  const res = await fetch(url, { ...options, signal });
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  return { res, body };
}

function createSession({ emit, bridge, vlmBase, vlmModel, vlmKey }) {
  let client = null;
  let current = null;

  function settle(result) {
    const request = current;
    if (!request) return;
    current = null;
    request.controller.abort();
    if (result.ok) {
      emit({ type: "done", text: result.text });
      request.resolve(result.text);
    } else {
      const error = Object.assign(Error(result.message), {
        exit: result.exit,
        emitted: true,
      });
      emit({ type: "error", message: result.message });
      request.reject(error);
    }
  }

  const callbacks = {
    provider: "custom",
    model: vlmModel,
    baseUrl: vlmBase,
    language: "en",
    preferences: ISAAC_PREFERENCES,
    options: () => ({ temperature: 0 }),
    arm() {},
    cancel() {
      current?.controller.abort();
    },
    status(text) {
      if (current && text) emit({ type: "status", text });
    },
    selected() {},
    async frame() {
      const request = current;
      if (!request) return "";
      const res = await fetch(bridge + "/screen", {
        signal: request.controller.signal,
        headers: { Accept: "image/jpeg" },
      });
      if (!res.ok) throw Error("IsaacLab bridge did not return a screen (" + res.status + ").");
      const buf = Buffer.from(await res.arrayBuffer());
      return request === current ? dataUrl(buf) : "";
    },
    async act(steps) {
      const request = current;
      if (!request) throw Error("Cancelled");
      emit({ type: "action", steps });
      const { res, body } = await fetchJson(
        bridge + "/act",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ steps }),
        },
        180000,
      );
      if (!res.ok || !body?.ok) {
        throw Error(body?.error || "IsaacLab bridge rejected the action.");
      }
      const text = body.text || "Executed.";
      emit({ type: "result", text, state: body.state });
      return text;
    },
    done(text) {
      settle({ ok: true, text });
    },
    error(message) {
      settle({ ok: false, message });
    },
  };

  return {
    get busy() {
      return !!current;
    },
    run(text) {
      return new Promise((resolve, reject) => {
        const request = (current = { controller: new AbortController(), resolve, reject });
        client ??= new CustomGateway(vlmKey, callbacks);
        client.ask(text).catch((e) => {
          if (current === request) client?.fail(e.message);
        });
      });
    },
    close() {
      current?.controller.abort();
      client?.close();
      client = null;
    },
  };
}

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
        "[--vlm-base URL] [--vlm-model ID] [--vlm-key KEY] [--json]\n" +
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
  if (!/^http:\/\/(?:127\.0\.0\.1|localhost):\d+/.test(config.bridge)) {
    process.stderr.write("Refusing a non-local bridge URL: " + config.bridge + "\n");
    return 2;
  }

  const emit = reporter({ json: options.json });
  const session = createSession({ emit, ...config });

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
    } catch (e) {
      code = e.exit ?? 1;
      // 会话内的错误已由 settle() 发出；这里只兜底 UnexpectedPromiseRejection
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
    input?.close();
  }
  return code;
}

main().then((code) => process.exit(code));
