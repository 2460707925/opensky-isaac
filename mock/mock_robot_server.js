// Zero-GPU robot adapter used by tests and by `npm run mock`.
// It implements the same opensky-robot/1 endpoints as the IsaacLab bridge.
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { PROTOCOL, ENDPOINTS } = require("../lib/protocol");

function startMockRobot({ port = 0, framePath = path.join(__dirname, "frame.jpg") } = {}) {
  const frame = fs.readFileSync(framePath);
  const view = fs.readFileSync(path.join(__dirname, "..", "docs", "view.html"));
  let state;

  function resetWorld() {
    state = {
      frame_id: 0,
      halted: false,
      halt_reason: "",
      gripper: "OPEN",
      object_z: 0.021,
      tcp: [0.466, 0, 0.383],
      last_point: null,
      success: false,
    };
  }
  resetWorld();

  function snapshot() {
    return {
      frame_id: state.frame_id,
      tcp_pos_w: state.tcp.slice(),
      object_pos_w: [0.5, 0, state.object_z],
      gripper: state.gripper === "CLOSED" ? -1 : 1,
      holding: state.gripper === "CLOSED" && state.object_z > 0.05,
      halted: state.halted,
      halt_reason: state.halt_reason,
      last_point_w: state.last_point,
      success: state.success,
    };
  }

  function observe() {
    return {
      protocol: PROTOCOL,
      frame: {
        mime: "image/jpeg",
        jpeg: frame.toString("base64"),
        w: 640,
        h: 480,
        frame_id: state.frame_id,
      },
      state: snapshot(),
    };
  }

  function stepResult(text, halt = false, reason = "") {
    return { text, halt, reason };
  }

  function applyClick(step) {
    const x = Number(step.x ?? 500);
    const y = Number(step.y ?? 500);
    state.last_point = [x, y];
    state.tcp = [0.5, 0, 0.3];
    return stepResult(`click at (${x}, ${y})`);
  }

  function applyStep(step) {
    const action = String(step.action ?? "");
    switch (action) {
      case "click":
      case "move":
        return applyClick(step);
      case "double_click": {
        const x = Number(step.x ?? 500);
        const y = Number(step.y ?? 500);
        state.last_point = [x, y];
        if (x >= 450 && x <= 550 && y >= 450 && y <= 550) {
          state.object_z = 0.113;
          state.gripper = "CLOSED";
          state.success = true;
          return stepResult(
            `double_click at (${x}, ${y}); object lifted to z=${state.object_z.toFixed(3)}.`,
          );
        }
        return stepResult(
          "Grasp failed: object did not lift. Do not repeat blindly; inspect the screen.",
          true,
          "grasp_failed",
        );
      }
      case "right_click":
        state.gripper = "OPEN";
        return stepResult("gripper opened");
      case "type": {
        const text = String(step.text ?? "").trim().toLowerCase();
        if (["close", "grasp", "pick", "hold"].includes(text)) {
          state.gripper = "CLOSED";
          return stepResult("gripper closed");
        }
        if (["open", "release", "drop"].includes(text)) {
          state.gripper = "OPEN";
          return stepResult("gripper opened");
        }
        if (["home", "arm home", "return"].includes(text)) {
          state.tcp = [0.466, 0, 0.383];
          return stepResult("arm home");
        }
        if (["reset", "reset scene", "restart"].includes(text)) {
          resetWorld();
          return stepResult("environment reset");
        }
        return stepResult(`type '${text}' is not a robot command`);
      }
      case "wait":
        return stepResult("waited");
      case "label":
      case "box":
      case "line":
        return stepResult(`${action} recorded`);
      default:
        return stepResult(`action '${action}' is not supported`);
    }
  }

  function act(steps) {
    if (state.halted)
      return {
        ok: true,
        halt: true,
        halt_reason: "operator_hold",
        text: "STOP: robot is halted. Resume before acting.",
        state: snapshot(),
      };
    const parts = [];
    let halt = false;
    let haltReason = "";
    for (const step of steps) {
      const result = applyStep(step);
      parts.push(result.text);
      if (result.halt) {
        halt = true;
        haltReason = result.reason || "halted";
        break;
      }
    }
    state.frame_id += 1;
    return {
      ok: true,
      halt,
      halt_reason: haltReason,
      text: parts.join("\n"),
      state: snapshot(),
    };
  }

  function reset() {
    resetWorld();
    return { ok: true, text: "Environment reset.", state: snapshot() };
  }

  function sendJson(res, code, payload) {
    const body = JSON.stringify(payload);
    res.writeHead(code, {
      "Content-Type": "application/json; charset=utf-8",
      "Content-Length": Buffer.byteLength(body),
      "Cache-Control": "no-store",
    });
    res.end(body);
  }

  function readJson(req) {
    return new Promise((resolve, reject) => {
      let raw = "";
      req.on("data", (chunk) => {
        raw += chunk;
        if (raw.length > 4 * 1024 * 1024) reject(Error("body too large"));
      });
      req.on("end", () => {
        if (!raw) return resolve({});
        try {
          const value = JSON.parse(raw);
          if (!value || typeof value !== "object" || Array.isArray(value))
            return reject(Error("expected a JSON object"));
          resolve(value);
        } catch {
          reject(Error("invalid JSON"));
        }
      });
      req.on("error", reject);
    });
  }

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    const route = url.pathname;
    try {
      if (req.method === "GET" && route === "/health") {
        return sendJson(res, 200, {
          ok: true,
          task: "Lift the cube",
          step_dt: 0.02,
          state: snapshot(),
        });
      }
      if (req.method === "GET" && route === "/state") {
        return sendJson(res, 200, { ok: true, state: snapshot() });
      }
      if (req.method === "GET" && route === ENDPOINTS.info) {
        return sendJson(res, 200, {
          protocol: PROTOCOL,
          name: "mock-franka",
          task: "Lift the cube",
          arms: ["franka"],
          pointer: true,
          units: ["click", "double_click", "right_click", "type", "wait"],
        });
      }
      if (req.method === "GET" && route === ENDPOINTS.observe) {
        return sendJson(res, 200, observe());
      }
      if (req.method === "GET" && route === "/screen") {
        res.writeHead(200, {
          "Content-Type": "image/jpeg",
          "Content-Length": frame.length,
          "X-Frame-Id": String(state.frame_id),
          "Cache-Control": "no-store",
        });
        return res.end(frame);
      }
      if (req.method === "GET" && (route === "/view" || route === "/view/")) {
        res.writeHead(200, {
          "Content-Type": "text/html; charset=utf-8",
          "Content-Length": view.length,
          "Cache-Control": "no-store",
        });
        return res.end(view);
      }

      if (req.method !== "POST") return sendJson(res, 404, { ok: false, error: "not found" });
      const body = await readJson(req);

      if (route === ENDPOINTS.act || route === "/act") {
        const steps = body.steps;
        if (!Array.isArray(steps) || !steps.length || steps.length > 16)
          return sendJson(res, 400, { ok: false, error: "steps must be 1..16" });
        return sendJson(res, 200, act(steps));
      }
      if (route === ENDPOINTS.goto) {
        const x = Number(body.x);
        const y = Number(body.y);
        if (![x, y].every((n) => Number.isFinite(n) && n >= 0 && n <= 1000))
          return sendJson(res, 400, { ok: false, error: "goto needs x/y in 0..1000" });
        if (state.halted)
          return sendJson(res, 200, {
            ok: true,
            halt: true,
            halt_reason: "operator_hold",
            text: "STOP: robot is halted. Resume before acting.",
            state: snapshot(),
          });
        const result = act([{ action: "click", x, y }]);
        return sendJson(res, 200, result);
      }
      if (route === ENDPOINTS.reset || route === "/reset") {
        return sendJson(res, 200, reset());
      }
      if (route === ENDPOINTS.hold) {
        state.halted = true;
        state.halt_reason = String(body.reason || "operator").slice(0, 200);
        return sendJson(res, 200, { ok: true, halted: true, state: snapshot() });
      }
      if (route === ENDPOINTS.resume) {
        state.halted = false;
        state.halt_reason = "";
        return sendJson(res, 200, { ok: true, halted: false, state: snapshot() });
      }
      return sendJson(res, 404, { ok: false, error: "not found" });
    } catch (error) {
      return sendJson(res, 400, { ok: false, error: error.message });
    }
  });

  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => {
      const address = server.address();
      resolve({
        url: `http://127.0.0.1:${address.port}`,
        get state() {
          return snapshot();
        },
        observe,
        close: () =>
          new Promise((done, fail) =>
            server.close((error) => (error ? fail(error) : done())),
          ),
      });
    });
  });
}

if (require.main === module) {
  const port = Number(process.argv[2] || 8765);
  startMockRobot({ port }).then((robot) => {
    console.log(`mock robot listening on ${robot.url}`);
    process.on("SIGINT", async () => {
      await robot.close();
      process.exit(0);
    });
  });
}

module.exports = { startMockRobot };
