const {
  ENDPOINTS,
  normalizeBaseUrl,
  validateSteps,
  frameDataUrl,
} = require("./protocol");

class RobotError extends Error {
  constructor(message, status = 0, body = null) {
    super(message);
    this.name = "RobotError";
    this.status = status;
    this.body = body;
  }
}

class RobotClient {
  constructor({
    baseUrl,
    fetchImpl = globalThis.fetch,
    timeoutMs = 60000,
    holdTimeoutMs = 5000,
  } = {}) {
    this.baseUrl = normalizeBaseUrl(baseUrl);
    this.fetchImpl = fetchImpl;
    this.timeoutMs = timeoutMs;
    this.holdTimeoutMs = holdTimeoutMs;
  }

  url(path) {
    return this.baseUrl + path;
  }

  async _request(
    path,
    { method = "GET", body, signal, timeoutMs = this.timeoutMs, raw = false } = {},
  ) {
    const timeout = AbortSignal.timeout(timeoutMs);
    const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
    let response;
    try {
      response = await this.fetchImpl(this.url(path), {
        method,
        redirect: "error",
        signal: combined,
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new RobotError(`Could not reach the robot bridge ${this.baseUrl}.`, 0);
    }
    if (!response.ok) {
      throw new RobotError(
        `Robot bridge ${path} returned ${response.status}.`,
        response.status,
      );
    }
    if (raw) return response;
    try {
      return await response.json();
    } catch {
      throw new RobotError(`Robot bridge ${path} returned invalid JSON.`, response.status);
    }
  }

  async info(options = {}) {
    return this._request(ENDPOINTS.info, options);
  }

  async observe({ signal } = {}) {
    return this._request(ENDPOINTS.observe, { signal });
  }

  // Prefer the JSON observation endpoint; keep the old /screen stream as a
  // compatibility fallback for bridges that predate opensky-robot/1.
  async frameDataUrl({ signal } = {}) {
    try {
      const observation = await this.observe({ signal });
      if (observation?.frame?.jpeg) return frameDataUrl(observation.frame);
    } catch (error) {
      if (!(error instanceof RobotError && error.status === 404)) throw error;
    }
    const response = await this._request("/screen", { signal, raw: true });
    const mime = response.headers.get("content-type") || "image/jpeg";
    const buffer = Buffer.from(await response.arrayBuffer());
    return `data:${mime};base64,${buffer.toString("base64")}`;
  }

  async act(steps, { signal } = {}) {
    validateSteps(steps);
    const body = await this._request(ENDPOINTS.act, {
      method: "POST",
      body: { steps },
      signal,
    });
    if (!body || body.ok !== true)
      throw new RobotError(
        body?.error || "Robot bridge rejected the action.",
        200,
        body,
      );
    return body;
  }

  async goto(x, y, { signal } = {}) {
    for (const value of [x, y]) {
      if (!Number.isFinite(value) || value < 0 || value > 1000)
        throw Error("goto coordinates must be finite numbers in 0..1000.");
    }
    const body = await this._request(ENDPOINTS.goto, {
      method: "POST",
      body: { x, y },
      signal,
    });
    if (!body || body.ok !== true)
      throw new RobotError(
        body?.error || "Robot bridge rejected goto.",
        200,
        body,
      );
    return body;
  }

  async reset({ seed, signal } = {}) {
    const body = await this._request(ENDPOINTS.reset, {
      method: "POST",
      body: seed === undefined ? {} : { seed },
      signal,
    });
    if (!body || body.ok !== true)
      throw new RobotError(
        body?.error || "Robot bridge rejected reset.",
        200,
        body,
      );
    return body;
  }

  async hold(reason = "operator") {
    const body = await this._request(ENDPOINTS.hold, {
      method: "POST",
      body: { reason },
      timeoutMs: this.holdTimeoutMs,
    });
    if (!body || body.ok !== true)
      throw new RobotError(body?.error || "Robot bridge rejected hold.", 200, body);
    return body;
  }

  async resume() {
    const body = await this._request(ENDPOINTS.resume, {
      method: "POST",
      body: {},
      timeoutMs: this.holdTimeoutMs,
    });
    if (!body || body.ok !== true)
      throw new RobotError(body?.error || "Robot bridge rejected resume.", 200, body);
    return body;
  }
}

module.exports = { RobotClient, RobotError };
