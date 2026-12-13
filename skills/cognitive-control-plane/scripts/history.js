#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { gzipSync, gunzipSync } = require("node:zlib");
const { git } = require("./worktree.js");
const { load, statuses } = require("./queue.js");
const { save } = require("./worker-process.js");

function bytes(dir) {
  let total = 0;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) total += bytes(file);
    else total += fs.lstatSync(file).size;
  }
  return total;
}

function eligible(config, row, days) {
  if (row.status !== "integrated" || row.workspace !== config.workspace ||
      !(Date.parse(row.updated) <= Date.now() - days * 86400000)) return [];
  if (!/^[a-f0-9]{64}$/.test(row.id)) return [];
  const dir = path.join(config.root, row.id);
  const actions = [];
  for (const [name, commit] of [["work", row.commit], ["integration", row.verified]]) {
    const tree = path.join(dir, name);
    if (!fs.existsSync(tree)) continue;
    if (!commit || fs.realpathSync(tree) !== tree || git(tree, "rev-parse", "--show-toplevel").trim() !== tree ||
        git(tree, "rev-parse", "HEAD").trim() !== commit ||
        git(tree, "branch", "--show-current").trim() ||
        git(tree, "status", "--porcelain", "--ignored")) return [];
    git(config.workspace, "merge-base", "--is-ancestor", commit, "HEAD");
    actions.push({ type: "worktree", file: tree });
  }
  for (const name of ["worker.log", "verification.log", "integration.log", "events.jsonl"]) {
    const file = path.join(dir, name);
    if (fs.existsSync(file) && fs.lstatSync(file).isFile()) actions.push({ type: "gzip", file });
  }
  return actions;
}

function archive(action, repo) {
  if (action.type === "worktree") return git(repo, "worktree", "remove", action.file);
  const contents = fs.readFileSync(action.file);
  const target = action.file + ".gz";
  if (!fs.existsSync(target)) fs.writeFileSync(target, gzipSync(contents), { flag: "wx", mode: 0o600 });
  if (!gunzipSync(fs.readFileSync(target)).equals(contents) || !contents.equals(fs.readFileSync(action.file))) {
    throw new Error("Archive verification failed");
  }
  fs.unlinkSync(action.file);
}

function history(config, days, apply = false) {
  if (!Number.isInteger(days) || days < 0) throw new Error("Expected nonnegative retention days");
  if (!fs.existsSync(config.root)) return [];
  const lock = path.join(config.root, "owner");
  if (apply) fs.writeFileSync(lock, String(process.pid), { flag: "wx", mode: 0o600 });
  try {
    return statuses(config.root).map(row => {
      const dir = path.join(config.root, row.id);
      const result = { id: row.id, status: row.status, bytes: bytes(dir), actions: [] };
      try {
        result.actions = eligible(config, row, days);
        if (apply && result.actions.length) {
          for (const action of result.actions) archive(action, config.workspace);
          save(path.join(dir, "archive.json"), { at: new Date().toISOString(), actions: result.actions });
        }
      } catch (error) {
        result.error = error.message;
      }
      return result;
    });
  } finally {
    if (apply) fs.unlinkSync(lock);
  }
}

if (require.main === module) {
  const [, , file, days = "30", flag] = process.argv;
  console.log(JSON.stringify(history(load(file), Number(days), flag === "--apply"), null, 2));
}
module.exports = { history };
