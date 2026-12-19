const test = require("node:test");
const assert = require("node:assert/strict");
const { startMockRobot } = require("../mock/mock_robot_server");

test("the human view serves the camera, E-STOP and teleop buttons", async (t) => {
  const robot = await startMockRobot();
  t.after(() => robot.close());
  const response = await fetch(robot.url + "/view");
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type"), /text\/html/);
  const html = await response.text();
  for (const text of ["E-STOP", "Resume", "Home", "Close", "Open", "Reset"])
    assert.match(html, new RegExp(text));
  assert.match(html, /\/rbp\/observe/);
  assert.match(html, /Software hold only/);

  const observation = await fetch(robot.url + "/rbp/observe").then((r) => r.json());
  for (const key of ["halted", "halt_reason", "holding", "success"])
    assert.equal(Object.hasOwn(observation.state, key), true);
});
