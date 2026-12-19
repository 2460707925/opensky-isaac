const fs = require("node:fs");
const path = require("node:path");

// Structured, line-delimited run evidence. Do not record model prompts or
// credentials here; action text and robot state are enough to replay a run.
class Trace {
  constructor(file = null) {
    this.file = file;
    if (file) fs.mkdirSync(path.dirname(file), { recursive: true });
  }

  record(event) {
    if (!this.file) return;
    const entry = { t: Date.now(), ...event };
    fs.appendFileSync(this.file, JSON.stringify(entry) + "\n");
  }

  close() {}
}

module.exports = { Trace };
