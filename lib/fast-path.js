// Deterministic robot commands that must not wait for a model call.
// Match the whole utterance only: "stop the robot" never reaches hardware.

function normalize(text) {
  return String(text ?? "")
    .trim()
    .toLowerCase()
    .replace(/[.!?。！？]+$/g, "")
    .replace(/\s+/g, " ");
}

function fastCommand(text) {
  const value = normalize(text);
  if (!value) return null;
  if (/^(?:stop|estop|e-stop|halt|abort|急停|停止|停下)$/.test(value))
    return { kind: "hold", reason: "operator" };
  if (/^(?:resume|continue|继续|恢复)$/.test(value)) return { kind: "resume" };
  if (/^(?:reset|reset scene|restart|重置|重置场景)$/.test(value))
    return { kind: "reset" };
  if (/^(?:home|go home|回零|归位)$/.test(value))
    return { kind: "act", steps: [{ action: "type", text: "home" }] };
  if (/^(?:open|release|松开|打开夹爪|张开)$/.test(value))
    return { kind: "act", steps: [{ action: "type", text: "open" }] };
  if (/^(?:close|grasp|夹住|闭合夹爪|合上)$/.test(value))
    return { kind: "act", steps: [{ action: "type", text: "close" }] };
  return null;
}

module.exports = { fastCommand };
