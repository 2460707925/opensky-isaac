const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { startMockRobot } = require("../mock/mock_robot_server");
const { RobotClient } = require("../lib/robot-client");
const { createSession } = require("../harness/session");

class FakeGateway {
  constructor(_key, callbacks) {
    this.callbacks = callbacks;
  }
  async ask(text) {
    if (text === "pick") {
      await this.callbacks.act([{ action: "double_click", x: 500, y: 500 }]);
      this.callbacks.done("picked");
    } else if (text === "pick-one") {
      await this.callbacks.act([
        { action: "click", x: 500, y: 500 },
        { action: "double_click", x: 500, y: 500 },
      ]);
      this.callbacks.done("picked in one reply");
    } else if (text === "miss") {
      await this.callbacks.act([{ action: "double_click", x: 100, y: 100 }]);
    } else {
      this.callbacks.done("done");
    }
  }
  fail(message) {
    this.callbacks.error(message);
  }
  close() {}
}

function newSession(robot, events, trace) {
  return createSession({
    emit: (event) => events.push(event),
    robot,
    vlmBase: "http://127.0.0.1:1/v1",
    vlmModel: "fake",
    vlmKey: "",
    trace,
    Gateway: FakeGateway,
  });
}

test("fast-path commands bypass the model and hold the robot", async (t) => {
  const mock = await startMockRobot();
  t.after(() => mock.close());
  const robot = new RobotClient({ baseUrl: mock.url });
  const events = [];
  const session = newSession(robot, events, null);

  assert.match(await session.run("stop"), /E-STOP: robot held/);
  assert.equal(mock.state.halted, true);
  assert.match(events.at(-1).text, /E-STOP/);

  assert.equal(await session.run("resume"), "Resumed.");
  assert.equal(mock.state.halted, false);

  const home = await session.run("home");
  assert.match(home, /arm home/);
  assert.equal(events.filter((e) => e.type === "action").length, 1);

  const reset = await session.run("reset");
  assert.match(reset, /reset/i);
  session.close();
});

test("a model turn can pick, and a failed grasp stops the turn", async (t) => {
  const mock = await startMockRobot();
  t.after(() => mock.close());
  const robot = new RobotClient({ baseUrl: mock.url });
  const events = [];
  const session = newSession(robot, events, null);

  assert.equal(await session.run("pick"), "picked");
  assert.equal(mock.state.object_pos_w[2], 0.113);

  const missed = await session.run("miss");
  assert.match(missed, /Grasp failed|did not lift/);
  assert.match(missed, /STOP/);
  assert.equal(session.status, "failed");
  assert.equal(mock.state.object_pos_w[2], 0.113);
  const halted = events.find((e) => e.type === "result" && e.halt);
  assert.equal(halted.halt_reason, "grasp_failed");
  session.close();
});

test("one reply can click and double_click as a single skill", async (t) => {
  const mock = await startMockRobot();
  t.after(() => mock.close());
  const robot = new RobotClient({ baseUrl: mock.url });
  const events = [];
  const session = newSession(robot, events, null);

  assert.equal(await session.run("pick-one"), "picked in one reply");
  assert.equal(session.status, "ok");
  assert.equal(mock.state.object_pos_w[2], 0.113);
  const action = events.find((e) => e.type === "action");
  assert.equal(action.steps.length, 2);
  session.close();
});

test("a held robot refuses model turns until resume", async (t) => {
  const mock = await startMockRobot();
  t.after(() => mock.close());
  const robot = new RobotClient({ baseUrl: mock.url });
  const session = newSession(robot, [], null);
  await session.run("stop");
  await assert.rejects(session.run("pick"), /halted/i);
  await session.run("resume");
  session.close();
});

test("the trace records fast-path, actions and results without prompt text", async (t) => {
  const mock = await startMockRobot();
  t.after(() => mock.close());
  const robot = new RobotClient({ baseUrl: mock.url });
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "opensky-isaac-trace-"));
  const file = path.join(dir, "run.jsonl");
  const trace = new (require("../lib/trace").Trace)(file);
  const session = newSession(robot, [], trace);

  await session.run("home");
  await session.run("pick");
  session.close();

  const lines = fs
    .readFileSync(file, "utf8")
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line));
  assert.equal(lines.some((line) => line.event === "fast_path"), true);
  assert.equal(lines.some((line) => line.event === "action"), true);
  assert.equal(lines.some((line) => line.event === "done"), true);
  assert.equal(lines.some((line) => line.event === "request"), false);
  assert.equal(lines.some((line) => line.text === "pick"), false);
  fs.rmSync(dir, { recursive: true, force: true });
});
