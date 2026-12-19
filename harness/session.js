const path = require("node:path");
const { fastCommand } = require("../lib/fast-path");
const { SafetyGuard } = require("../lib/safety-guard");

// The robot-specific half of the desktop prompt. Keep it short and keep the
// coordinate contract explicit: Qwen4 otherwise sends raw image pixels.
const ISAAC_PREFERENCES = `You are driving a Franka Panda in an IsaacLab simulation. The screenshot is the simulation camera; there is no real desktop.
The screenshot is 640 x 480 in this setup. Coordinates are normalized to 1000 x 1000, origin top-left. Convert image pixels to normalized coordinates using the actual image size: x_norm = x_pixel / (width - 1) * 1000, y_norm = y_pixel / (height - 1) * 1000. Never send raw pixel coordinates.
- click / move: move the end-effector TCP to the 3D point under that pixel (the bridge raycasts the camera depth image), then step the sim.
- double_click: move to the point and close the gripper (pick).
- right_click: move to the point and open the gripper (release).
- type: only the words close, open, home, reset are robot commands. Do not type free text.
- label: highlight a point in the reply only; it does not move the robot.
- wait: let the simulation run briefly.
Finish the immediate skill in one call when you can: for a pick, send click and double_click at the same normalized point in the same steps array, then inspect the new screenshot. The bridge settles every step, so do not insert a wait between them. Avoid open/press/scroll unless nothing else works.
If a result starts with STOP or says the grasp failed, do not continue. Report the failure and wait for a person.`;

function loadGateway() {
  const openskyDir =
    process.env.OPENSKY_DIR || path.resolve(__dirname, "../../opensky");
  return require(path.join(openskyDir, "app/vercel.js")).CustomGateway;
}

function stepSummary(steps) {
  return steps.map((step) => ({
    action: step.action,
    ...(Number.isFinite(step.x) ? { x: step.x } : {}),
    ...(Number.isFinite(step.y) ? { y: step.y } : {}),
    ...(typeof step.text === "string" ? { text_chars: step.text.length } : {}),
  }));
}

function createSession({
  emit,
  robot,
  vlmBase,
  vlmModel,
  vlmKey,
  trace = null,
  Gateway = null,
}) {
  let client = null;
  let current = null;
  let closed = false;
  let lastStatus = "ok";
  const guard = new SafetyGuard();

  const record = (event) => trace?.record(event);

  function settle(result) {
    const request = current;
    if (!request) return;
    current = null;
    request.controller.abort();
    if (result.status) lastStatus = result.status;
    record({
      event: result.ok ? "done" : "error",
      message: result.ok ? result.text : result.message,
      ...(request.started ? { turn_ms: Date.now() - request.started } : {}),
      ...(result.status ? { status: result.status } : {}),
      ...(result.reason ? { reason: result.reason } : {}),
    });
    if (result.ok) {
      emit({
        type: "done",
        text: result.text,
        ...(result.status ? { status: result.status } : {}),
        ...(result.reason ? { reason: result.reason } : {}),
      });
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

  function stoppedText(text) {
    return /^STOP\b/m.test(text) ? text : text + "\n\nSTOP: robot halted.";
  }

  function finishFast(text, status = "ok", reason = "") {
    lastStatus = status;
    record({ event: "done", message: text, status, ...(reason ? { reason } : {}) });
    emit({ type: "done", text, status, ...(reason ? { reason } : {}) });
    return text;
  }

  function failFast(message) {
    record({ event: "error", message });
    emit({ type: "error", message });
    return message;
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
      return robot.frameDataUrl({ signal: request.controller.signal });
    },
    async act(steps) {
      const request = current;
      if (!request) throw Error("Cancelled");
      guard.assertActive(request.token);
      record({ event: "action", steps: stepSummary(steps) });
      emit({ type: "action", steps });
      const started = Date.now();
      const body = await robot.act(steps, {
        signal: request.controller.signal,
      });
      if (!request || request.token !== guard.epoch)
        throw Error("Cancelled: an operator command superseded this turn.");
      const text = body.text || "Executed.";
      const reason = body.halt_reason || "";
      emit({
        type: "result",
        text,
        state: body.state,
        halt: !!body.halt,
        halt_reason: reason,
      });
      record({
        event: "result",
        halt: !!body.halt,
        halt_reason: reason,
        state: body.state,
        ms: Date.now() - started,
      });
      if (body.halt) {
        settle({
          ok: true,
          text: stoppedText(text),
          status: "failed",
          reason,
        });
      }
      return text;
    },
    done(text) {
      settle({ ok: true, text });
    },
    error(message) {
      settle({ ok: false, message });
    },
  };

  async function runFast(command) {
    record({ event: "fast_path", command: command.kind });
    try {
      if (command.kind === "hold") {
        await guard.hold(robot, command.reason || "operator");
        return finishFast("E-STOP: robot held. Send 'resume' to continue.");
      }
      if (command.kind === "resume") {
        await guard.resume(robot);
        return finishFast("Resumed.");
      }
      if (command.kind === "reset") {
        await robot.reset();
        guard.clear();
        return finishFast("Environment reset.");
      }
      const body = await robot.act(command.steps);
      const reason = body.halt_reason || "";
      emit({ type: "action", steps: command.steps });
      emit({
        type: "result",
        text: body.text,
        state: body.state,
        halt: !!body.halt,
        halt_reason: reason,
      });
      record({
        event: "result",
        halt: !!body.halt,
        halt_reason: reason,
        state: body.state,
      });
      if (body.halt)
        return finishFast(stoppedText(body.text || "STOP"), "failed", reason);
      return finishFast(body.text || "Executed.");
    } catch (error) {
      failFast(error.message);
      throw Object.assign(error, { emitted: true });
    }
  }

  return {
    get busy() {
      return !!current;
    },
    get status() {
      return lastStatus;
    },
    async run(text) {
      if (closed) throw Error("The session is closed.");
      lastStatus = "ok";
      const command = fastCommand(text);
      if (command) return runFast(command);
      if (guard.halted)
        throw Error("The robot is halted. Send 'resume' first.");
      return new Promise((resolve, reject) => {
        const token = guard.beginTurn();
        const request = (current = {
          controller: new AbortController(),
          resolve,
          reject,
          token,
          started: Date.now(),
        });
        record({ event: "turn", token, chars: text.length });
        const GatewayClass = Gateway || loadGateway();
        client ??= new GatewayClass(vlmKey, callbacks);
        client.ask(text).catch((error) => {
          if (current === request) client?.fail(error.message);
        });
      });
    },
    async hold(reason = "operator") {
      try {
        await guard.hold(robot, reason);
        settle({ ok: true, text: "E-STOP: robot held." });
      } catch (error) {
        settle({ ok: false, message: error.message });
      }
    },
    close() {
      closed = true;
      guard.interrupt();
      current?.controller.abort();
      client?.close();
      client = null;
    },
  };
}

module.exports = { createSession, ISAAC_PREFERENCES };
