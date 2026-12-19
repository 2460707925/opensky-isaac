// Versioned robot protocol shared by the harness, agents, and adapters.
// Keep this file dependency-free so mock adapters and tests can use it.

const PROTOCOL = "opensky-robot/1";

const ENDPOINTS = {
  info: "/rbp/info",
  observe: "/rbp/observe",
  act: "/rbp/act",
  goto: "/rbp/goto",
  reset: "/rbp/reset",
  hold: "/rbp/hold",
  resume: "/rbp/resume",
};

const MAX_BATCH = 16;

function normalizeBaseUrl(value) {
  const input = typeof value === "string" ? value.trim() : "";
  let url;
  try {
    url = new URL(input);
  } catch {
    throw Error("The bridge URL must be an http(s) URL.");
  }
  if (url.protocol !== "http:" && url.protocol !== "https:")
    throw Error("The bridge URL must use http or https.");
  if (url.username || url.password)
    throw Error("The bridge URL must not contain credentials.");
  if (url.search || url.hash)
    throw Error("The bridge URL must not contain a query or fragment.");
  if (
    url.protocol === "http:" &&
    !["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)
  )
    throw Error("HTTP bridges are only allowed on localhost, 127.0.0.1 or ::1.");
  const path = url.pathname.replace(/\/+$/, "");
  return url.origin + path;
}

function assertLoopback(baseUrl) {
  normalizeBaseUrl(baseUrl);
  return baseUrl;
}

function validateSteps(steps) {
  if (!Array.isArray(steps) || steps.length < 1 || steps.length > MAX_BATCH)
    throw Error(`Expected 1-${MAX_BATCH} actions.`);
  for (const step of steps) {
    if (!step || typeof step !== "object" || Array.isArray(step))
      throw Error("Each action must be an object.");
    if (typeof step.action !== "string" || !step.action.trim())
      throw Error("Each action needs an action name.");
    for (const key of ["x", "y", "w", "h", "tx", "ty"]) {
      if (step[key] === undefined) continue;
      if (!Number.isFinite(step[key]) || step[key] < 0 || step[key] > 1000)
        throw Error(`Action ${key} must be a finite number in 0..1000.`);
    }
    if (step.text !== undefined && typeof step.text !== "string")
      throw Error("Action text must be a string.");
  }
  return steps;
}

function frameDataUrl(frame) {
  if (!frame || typeof frame.jpeg !== "string" || !frame.jpeg)
    throw Error("The robot frame is missing JPEG data.");
  const mime = typeof frame.mime === "string" ? frame.mime : "image/jpeg";
  return `data:${mime};base64,${frame.jpeg}`;
}

module.exports = {
  PROTOCOL,
  ENDPOINTS,
  MAX_BATCH,
  normalizeBaseUrl,
  assertLoopback,
  validateSteps,
  frameDataUrl,
};
