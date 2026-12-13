"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { randomUUID } = require("node:crypto");

function save(file, data) {
  const temp = file + "." + randomUUID();
  try {
    fs.writeFileSync(temp, JSON.stringify(data, null, 2) + "\n", { mode: 0o600, flag: "wx" });
    fs.renameSync(temp, file);
  } finally {
    fs.rmSync(temp, { force: true });
  }
}

function reporter(dir, initial) {
  let current = initial;
  return patch => {
    current = { ...current, ...patch, updated: new Date().toISOString() };
    save(path.join(dir, "status.json"), current);
    fs.appendFileSync(path.join(dir, "events.jsonl"), JSON.stringify({ ...patch, at: current.updated }) + "\n",
      { mode: 0o600 });
    return current;
  };
}

function runProcess(command, cwd, log, timeout, started) {
  if (!Number.isFinite(timeout) || timeout <= 0) throw new Error("Expired worker deadline");
  const fd = fs.openSync(log, "a", 0o600);
  let child;
  try {
    child = spawn(command.command, command.args, { cwd, detached: true, stdio: ["ignore", fd, fd] });
  } finally {
    fs.closeSync(fd);
  }
  return new Promise((resolve, reject) => {
    let timedOut = false;
    let killTimer;
    function stop(signal) {
      if (!child.pid) return;
      try {
        if (process.platform === "win32") child.kill(signal);
        else process.kill(-child.pid, signal);
      } catch (error) {
        if (error.code !== "ESRCH") reject(error);
      }
    }
    const timer = setTimeout(() => {
      timedOut = true;
      stop("SIGTERM");
      killTimer = setTimeout(() => stop("SIGKILL"), 2000);
    }, Math.min(timeout, 2147483647));
    child.once("spawn", () => {
      try {
        started(child.pid);
      } catch (error) {
        stop("SIGKILL");
        reject(error);
      }
    });
    child.once("error", reject);
    child.once("close", (code, signal) => {
      clearTimeout(timer);
      clearTimeout(killTimer);
      if (timedOut) reject(new Error("Worker deadline exceeded"));
      else if (code !== 0) reject(new Error("Process exited " + (signal || code)));
      else resolve();
    });
  });
}

module.exports = { save, reporter, runProcess };
