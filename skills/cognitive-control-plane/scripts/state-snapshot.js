#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const { randomUUID } = require("node:crypto");
const { isDeepStrictEqual } = require("node:util");
const { snapshot } = require("./stage-planner.js");

function read(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

function append(file, event) {
  const lock = file + ".lock";
  const temp = file + "." + randomUUID() + ".tmp";
  const descriptor = fs.openSync(lock, "wx", 0o600);
  try {
    const state = read(file);
    const current = snapshot(state);
    if (event.work_item_id !== current.work_item_id) throw new Error("Wrong work item");
    const prior = state.workflow.events.find(entry => entry.id === event.id);
    if (prior && isDeepStrictEqual(prior, event)) return current;
    state.workflow.definition = current.definition;
    state.workflow.events.push(event);
    const result = snapshot(state);
    fs.writeFileSync(temp, JSON.stringify(state, null, 2) + "\n", { flag: "wx", mode: 0o600 });
    fs.renameSync(temp, file);
    return result;
  } finally {
    fs.closeSync(descriptor);
    fs.rmSync(lock, { force: true });
    fs.rmSync(temp, { force: true });
  }
}

if (require.main === module) {
  try {
    const [, , file, event] = process.argv;
    if (!file || process.argv.length > 4) throw new Error("Usage: state-snapshot.js STATE.json [EVENT.json]");
    const result = event ? append(file, read(event)) : snapshot(read(file));
    console.log(JSON.stringify(result, null, 2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}

module.exports = { append };
