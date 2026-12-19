const test = require("node:test");
const assert = require("node:assert/strict");
const { startMockRobot } = require("../mock/mock_robot_server");
const { RobotClient, RobotError } = require("../lib/robot-client");
const { PROTOCOL } = require("../lib/protocol");

test("robot client speaks opensky-robot/1 against the zero-GPU mock", async (t) => {
  const robot = await startMockRobot();
  t.after(() => robot.close());
  const client = new RobotClient({ baseUrl: robot.url });

  const info = await client.info();
  assert.equal(info.protocol, PROTOCOL);

  const observation = await client.observe();
  assert.equal(observation.protocol, PROTOCOL);
  assert.equal(observation.frame.w, 640);
  const frame = await client.frameDataUrl();
  assert.match(frame, /^data:image\/jpeg;base64,/);

  const click = await client.act([{ action: "click", x: 500, y: 500 }]);
  assert.equal(click.ok, true);
  assert.equal(click.halt, false);

  const grasp = await client.act([{ action: "double_click", x: 500, y: 500 }]);
  assert.equal(grasp.ok, true);
  assert.equal(grasp.state.object_pos_w[2], 0.113);

  const missed = await client.act([
    { action: "double_click", x: 100, y: 100 },
  ]);
  assert.equal(missed.halt, true);
  assert.equal(missed.halt_reason, "grasp_failed");
  assert.match(missed.text, /did not lift/);

  await client.reset();
  const state = await client.observe();
  assert.equal(state.state.object_pos_w[2], 0.021);
});

test("hold is fail-closed until resume", async (t) => {
  const robot = await startMockRobot();
  t.after(() => robot.close());
  const client = new RobotClient({ baseUrl: robot.url });

  await client.hold("test");
  const blocked = await client.act([{ action: "click", x: 500, y: 500 }]);
  assert.equal(blocked.halt, true);
  assert.equal(blocked.halt_reason, "operator_hold");
  assert.match(blocked.text, /halted/);

  await client.resume();
  const allowed = await client.act([{ action: "click", x: 500, y: 500 }]);
  assert.equal(allowed.halt, false);
});

test("the client refuses remote HTTP and invalid batches", async () => {
  assert.throws(
    () => new RobotClient({ baseUrl: "http://example.com" }),
    /localhost, 127.0.0.1 or ::1/,
  );
  await assert.rejects(
    new RobotClient({ baseUrl: "http://127.0.0.1:8765" }).act([]),
    /1-16 actions/,
  );
  await assert.rejects(
    new RobotClient({ baseUrl: "http://127.0.0.1:8765" }).act([
      { action: "click", x: 1001, y: 0 },
    ]),
    /0\.\.1000/,
  );
});

test("unreachable bridges report a clean local error", async () => {
  const client = new RobotClient({
    baseUrl: "http://127.0.0.1:1",
    timeoutMs: 2000,
    fetchImpl: async () => {
      throw new TypeError("private network detail");
    },
  });
  await assert.rejects(client.info(), (error) => {
    assert(error instanceof RobotError);
    assert.match(error.message, /Could not reach/);
    assert.doesNotMatch(error.message, /private network/);
    return true;
  });
});
