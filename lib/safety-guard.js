// Epoch-based cancellation plus a fail-closed software hold.
// A late model reply must not move the robot after a hold or takeover.

class SafetyGuard {
  constructor() {
    this.epoch = 0;
    this.halted = false;
    this.reason = "";
  }

  beginTurn() {
    if (this.halted)
      throw Error("The robot is halted. Send 'resume' before starting a new turn.");
    this.epoch += 1;
    return this.epoch;
  }

  assertActive(token) {
    if (this.halted) throw Error("The robot is halted.");
    if (token !== this.epoch)
      throw Error("Cancelled: an operator command superseded this turn.");
  }

  async hold(robot, reason = "operator") {
    this.halted = true;
    this.reason = reason;
    this.epoch += 1;
    await robot.hold(reason);
  }

  async resume(robot) {
    await robot.resume();
    this.halted = false;
    this.reason = "";
    this.epoch += 1;
  }

  clear() {
    this.halted = false;
    this.reason = "";
    this.epoch += 1;
  }

  interrupt() {
    this.epoch += 1;
  }
}

module.exports = { SafetyGuard };
