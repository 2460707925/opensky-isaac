const test = require("node:test");
const assert = require("node:assert/strict");
const { fastCommand } = require("../lib/fast-path");

test("fast-path commands are exact and deterministic", () => {
  assert.deepEqual(fastCommand("stop"), { kind: "hold", reason: "operator" });
  assert.deepEqual(fastCommand("E-STOP!"), { kind: "hold", reason: "operator" });
  assert.deepEqual(fastCommand("急停"), { kind: "hold", reason: "operator" });
  assert.deepEqual(fastCommand("resume"), { kind: "resume" });
  assert.deepEqual(fastCommand("reset scene"), { kind: "reset" });
  assert.deepEqual(fastCommand("home"), {
    kind: "act",
    steps: [{ action: "type", text: "home" }],
  });
  assert.deepEqual(fastCommand("close"), {
    kind: "act",
    steps: [{ action: "type", text: "close" }],
  });
});

test("natural language that mentions stop does not reach hardware", () => {
  for (const text of [
    "stop the robot",
    "please close the gripper",
    "can you reset the scene",
    "pick up the cube",
    "",
  ])
    assert.equal(fastCommand(text), null);
});
