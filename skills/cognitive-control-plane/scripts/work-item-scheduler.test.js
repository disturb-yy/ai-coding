"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { plan, DEFAULT_BUDGET } = require("./work-item-scheduler.js");
const { runLoop } = require("./work-item-loop.js");

const now = "2026-12-13T05:00:00Z";
const live = { expires_at: "2026-12-13T05:05:00Z" };
const expired = { expires_at: now };
const item = { id: "item", kind: "ticket" };
const prior = {
  id: "r1", attempt: 1, state: "checkpointed", usage_fraction: 0.2,
  checkpoint: { written: true, ref: "checkpoint-1" },
};

function decision(run, lease, overrides = {}) {
  return plan({ now, work_item: { ...item, lease, ...overrides }, run }, { dryRun: true });
}

test("only ready work starts a first attempt", () => {
  assert.equal(decision().action, "dispatch");
  assert.equal(decision(undefined, live).action, "wait");
  assert.equal(decision(undefined, expired, { dependencies: [{ state: "running" }] }).action, "wait");
  for (const state of ["running", "leased", "cancelled"]) {
    assert.equal(decision({ state, id: "r1" }, expired).action, "wait");
  }
  assert.equal(decision({ state: "completed" }).action, "verify");
});

test("a live lease allows checkpointing without starting another runner", () => {
  const run = { id: "r1", state: "running" };
  assert.equal(decision({ ...run, usage_fraction: 0.39 }, live).action, "wait");
  for (const usage_fraction of [0.4, 0.42, 0.45, 0.5]) {
    const result = decision({ ...run, usage_fraction }, live);
    assert.equal(result.action, "checkpoint");
    assert.equal(result.requires_fresh_session, false);
    assert.equal(decision({ ...prior, state: "running", usage_fraction }, live).action, "wait");
  }
  assert.equal(decision(prior, live).action, "wait");
});

test("early and budget-triggered handoffs advance the same item", () => {
  for (const state of ["checkpointed", "expired"]) {
    for (const usage_fraction of [0.2, 0.45, 0.5]) {
      const result = decision({ ...prior, state, usage_fraction }, expired);
      assert.equal(result.action, "continue");
      assert.equal(result.expected_run_attempt, 2);
      assert.equal(result.source_run_id, "r1");
    }
  }
  for (const field of ["checkpoint", "id", "attempt"]) {
    assert.equal(decision({ ...prior, [field]: undefined }, expired).action, "wait_for_human");
  }
});

test("dry-run dispatch checks the successor identity and checkpoint", () => {
  const state = { now, work_item: item, run: prior };
  const contract = {
    ccp_version: 1, next_action: "delegate_read_only",
    task: {
      task_id: "t", actor_id: "worker", role: "runner", phase: "work_item",
      objective: "inspect", constraints: [], validation: [], stop_if: [], edits_allowed: false,
      required_skills: [], required_tools: [], required_references: [], required_mcp: [],
      ownership: { writable_paths: [], read_only_paths: [], forbidden_paths: [] },
      expected_output: { format: "text", required_fields: [], must_report: [] },
      work_item: { ...item, objective: "inspect", acceptance_criteria: [], dependencies: [], authorization: [] },
      run: {
        id: "r2", attempt: 2, lease_id: "lease2", lease_expires_at: live.expires_at,
        resume_checkpoint_ref: "checkpoint-1", budget: DEFAULT_BUDGET,
      },
    },
  };
  const args = { platform: "codex", workspace: process.cwd(), execute: false };
  assert.equal(runLoop(state, contract, args).status, "dry_run");
  for (const patch of [{ id: "r1" }, { attempt: 1 }, { resume_checkpoint_ref: "other" }, { resume_checkpoint_ref: " " }]) {
    const invalid = structuredClone(contract);
    Object.assign(invalid.task.run, patch);
    assert.equal(runLoop(state, invalid, args).status, "invalid");
  }
  state.workflow = { work_item_id: item.id, stages: [{ id: "ui", acceptance: "reload" }], events: [] };
  assert.equal(runLoop(state, contract, args).status, "invalid");
  contract.task.stage = { id: "ui", revision: 0, acceptance: "reload" };
  assert.equal(runLoop(state, contract, args).status, "dry_run");
  contract.task.stage.revision = 1;
  assert.equal(runLoop(state, contract, args).status, "invalid");
  delete contract.task.stage;
  delete state.workflow;
  state.run = { ...prior, checkpoint: { written: true } };
  assert.equal(runLoop(state, contract, args).status, "dry_run");
});

test("missing telemetry suggests one checkpoint and a hard stop signals immediate exit", () => {
  const run = { id: "r1", state: "running" };
  const unknown = decision(run, live);
  assert.equal(unknown.action, "checkpoint");
  assert.equal(unknown.telemetry_available, false);
  assert.equal(decision({ ...run, checkpoint: { written: true } }, live).action, "wait");
  assert.equal(decision({ ...run, usage_fraction: 0.5 }, live).stop_run, true);
});
