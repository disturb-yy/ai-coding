#!/usr/bin/env node
"use strict";

const { isDeepStrictEqual } = require("node:util");
const fs = require("fs");
const path = require("path");
const { launch, validateContract } = require("./ccp-adapter.js");
const { plan } = require("./work-item-scheduler.js");

function usage() {
  return "Usage: work-item-loop.js --platform codex|opencode --workspace WORKSPACE [--sandbox MODE] [--approval POLICY] [--executable PATH] [--execute] STATE.json CONTRACT.json";
}

function parseArgs(argv) {
  const args = {
    _: [],
    approval: "on-request",
    execute: false,
    executable: "",
    platform: "",
    sandbox: "workspace-write",
    workspace: "",
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (["--platform", "--workspace", "--sandbox", "--approval", "--executable"].includes(arg)) {
      const value = argv[++index];
      if (!value || value.startsWith("--")) throw new Error(`${arg} requires a value`);
      args[arg.slice(2)] = value;
    } else if (arg === "--execute") {
      args.execute = true;
    } else {
      args._.push(arg);
    }
  }
  if (args._.length !== 2 || !args.platform || !args.workspace) throw new Error(usage());
  return args;
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(path.resolve(file), "utf8"));
}

function invalid(reason, scheduling) {
  return { status: "invalid", reason, scheduling: scheduling || null };
}

function validateDispatchContract(state, contract, scheduling) {
  const errors = validateContract(contract);
  if (errors.length) return errors.join("; ");
  const task = contract.task;
  if (task.phase !== "work_item") return "dispatch contract must use work_item phase";
  if (task.work_item.id !== state.work_item.id || task.work_item.kind !== state.work_item.kind) {
    return "dispatch contract must match the scheduled work item id and kind";
  }
  const item = state.work_item;
  for (const field of ["objective", "authorization", "acceptance_criteria", "idempotency_key"]) {
    if (item[field] !== undefined && !isDeepStrictEqual(item[field], task.work_item[field])) {
      return "dispatch differs from work item " + field;
    }
  }
  const deps = (item.dependencies || []).map(dep => dep.id);
  if (!isDeepStrictEqual(deps, task.work_item.dependencies)) return "dependency identity mismatch";
  if (task.edits_allowed && (!item.authorization?.includes("write") ||
      !item.ownership?.writable_paths?.length || item.edits_allowed === false)) {
    return "write requires explicit authorization and writable scope";
  }
  let expectedScope = item.ownership;
  if (expectedScope && scheduling.workflow?.action === "diagnose") {
    expectedScope = { ...expectedScope, writable_paths: [], read_only_paths: [
      ...expectedScope.read_only_paths, ...expectedScope.writable_paths,
    ] };
  }
  if (expectedScope && !isDeepStrictEqual(expectedScope, task.ownership)) return "ownership mismatch";
  if (!task.edits_allowed && task.ownership.writable_paths.length) return "read-only contract has writable paths";
  if (!["delegate_write", "delegate_read_only"].includes(contract.next_action)) return "not a delegation";
  const expiry = Date.parse(task.run.lease_expires_at);
  const now = Date.parse(state.now ?? new Date().toISOString());
  if (!Number.isFinite(expiry) || expiry <= now) return "expired or invalid dispatch lease";
  if (state.reservation && (state.reservation.lease_id !== task.run.lease_id ||
      state.reservation.run_id !== task.run.id || state.reservation.expires_at !== task.run.lease_expires_at)) {
    return "dispatch reservation mismatch";
  }
  if (scheduling.workflow) {
    const progress = scheduling.workflow;
    const next = progress.stages.find(stage => stage.id === progress.next);
    if (!next || task.stage?.id !== next.id || task.stage.revision !== progress.revision ||
        task.stage.acceptance !== next.acceptance) {
      return "dispatch contract must match the next stage, revision and acceptance";
    }
    if (next.remaining && task.objective !== next.acceptance) return "Use only remaining requirements";
    if (progress.action === "diagnose") {
      const method = task.stage.diagnostic_method?.trim().toLowerCase();
      const previous = next.result.method?.trim().toLowerCase();
      if (task.edits_allowed || !method || method === previous) {
        return "Repeated failure requires a different read-only diagnostic method";
      }
    } else if (task.stage.diagnostic_method !== undefined) {
      return "Diagnostic method requires a diagnosis decision";
    }
  } else if (task.stage !== undefined) {
    return "stage binding requires workflow state";
  }
  if (task.run.attempt !== scheduling.expected_run_attempt) {
    return "dispatch contract run attempt must match the scheduler expected attempt";
  }
  if (scheduling.action === "continue") {
    if (!scheduling.source_run_id || task.run.id === scheduling.source_run_id) {
      return "continuation must use a new run id instead of native resume";
    }
    if (!task.run.resume_checkpoint_ref.trim()) {
      return "continuation requires a durable resume_checkpoint_ref";
    }
    const checkpointRef = state.run.checkpoint.ref;
    if (checkpointRef !== undefined && task.run.resume_checkpoint_ref !== checkpointRef) {
      return "continuation must match the scheduled checkpoint reference";
    }
  }
  return "";
}

function runLoop(state, contract, args) {
  if (args.execute) state = { ...state, now: new Date().toISOString() };
  const scheduling = plan(state, { dryRun: !args.execute });
  if (!scheduling.ok) return invalid(scheduling.reason, scheduling);
  if (!["dispatch", "continue"].includes(scheduling.action)) {
    return { status: "not_dispatched", scheduling };
  }
  if (!scheduling.requires_fresh_session) {
    return invalid("scheduler dispatch lacked a fresh-session requirement", scheduling);
  }
  const mismatch = validateDispatchContract(state, contract, scheduling);
  if (mismatch) return invalid(mismatch, scheduling);
  if (args.execute && scheduling.action === "continue" && !state.run.checkpoint.ref) {
    return invalid("Persist the checkpoint reference before execution", scheduling);
  }
  const launched = launch(contract, args);
  return { status: launched.status, scheduling, launch: launched };
}

function main() {
  try {
    const args = parseArgs(process.argv.slice(2));
    const result = runLoop(readJson(args._[0]), readJson(args._[1]), args);
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
    process.exit(["dry_run", "started", "not_dispatched"].includes(result.status) ? 0 : 2);
  } catch (error) {
    process.stdout.write(`${JSON.stringify(invalid(error.message))}\n`);
    process.exit(2);
  }
}

if (require.main === module) main();

module.exports = { parseArgs, runLoop, validateDispatchContract };
