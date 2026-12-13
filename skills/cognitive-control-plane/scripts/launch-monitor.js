"use strict";

const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { spawn } = require("node:child_process");
const { digest } = require("./goal-evaluator.js");
const { reporter, runProcess } = require("./worker-process.js");

function start(prepared, task) {
  const { base, workspace, command } = prepared;
  const root = process.env.CCP_RUN_DIR || path.join(os.homedir(), ".local", "state", "cognitive-control-plane");
  const id = task.run ? [base.work_id, task.run.attempt] : [base.work_id, Date.now(), process.pid];
  const dir = path.join(root, digest([workspace, ...id]));
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  try {
    fs.mkdirSync(dir, { mode: 0o700 });
  } catch (error) {
    if (error.code !== "EEXIST") throw error;
    return { ...base, status: "invalid", reason: "Attempt already claimed", dir };
  }
  const deadline = task.run ? Date.parse(task.run.lease_expires_at) : Date.now() + 2147483647;
  const file = path.join(dir, "input.json");
  fs.writeFileSync(file, JSON.stringify({ command, workspace, deadline, base }), { mode: 0o600 });
  const monitor = spawn(process.execPath, [__filename, dir], { detached: true, stdio: "ignore" });
  monitor.unref();
  const pause = new Int32Array(new SharedArrayBuffer(4));
  const status = path.join(dir, "status.json");
  for (let i = 0; i < 100; i++) {
    if (fs.existsSync(status)) {
      const row = JSON.parse(fs.readFileSync(status, "utf8"));
      if (row.status === "failed") return { ...base, status: "unavailable", reason: row.error, dir };
      return { ...base, status: "started", subagent_started: true, pid: row.pid, dir };
    }
    Atomics.wait(pause, 0, 0, 50);
  }
  return { ...base, status: "unavailable", reason: "Startup unconfirmed. Reconcile before retry.", dir };
}

async function monitor(dir) {
  const file = path.join(dir, "input.json");
  const input = JSON.parse(fs.readFileSync(file, "utf8"));
  fs.unlinkSync(file);
  const report = reporter(dir, { ...input.base, owner: process.pid });
  try {
    await runProcess(input.command, input.workspace, path.join(dir, "worker.log"),
      input.deadline - Date.now(), pid => report({ status: "running", pid, subagent_started: true }));
    report({ status: "exited", exit: 0 });
  } catch (error) {
    report({ status: "failed", error: error.message });
  }
}

if (require.main === module) monitor(process.argv[2]);
module.exports = { start };
