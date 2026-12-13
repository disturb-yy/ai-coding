"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { snapshot } = require("./stage-planner.js");
const { append } = require("./state-snapshot.js");
const { plan } = require("./work-item-scheduler.js");

function state() {
  return {
    work_item: { id: "save", kind: "request" },
    workflow: {
      work_item_id: "save",
      stages: [
        { id: "api", acceptance: "read saved record" },
        { id: "ui", acceptance: "reload record", needs: ["api"] },
        { id: "docs", acceptance: "describe usage" },
      ],
      events: [],
    },
  };
}

function event(revision, stage, outcome = "passed") {
  return {
    id: "event-" + revision, work_item_id: "save", revision, stage, outcome,
    detail: "observed result", artifact: "v1", evidence: "report-" + revision,
  };
}

test("dependent evidence expires selectively and incomplete work cannot close", () => {
  const input = state();
  input.requested_terminal_state = "resolved";
  input.run = { validation: { passed: true, evidence_refs: ["test"] } };
  const log = input.workflow.events;
  log.push(event(0, "api"), event(1, "ui"), event(2, "docs", "passed_with_findings"));
  assert.equal(plan(input).reason, "stale_final_evidence");
  input.run.verified_workflow_revision = 3;
  input.run.verified_fingerprint = snapshot(input).fingerprint;
  assert.equal(plan(input).action, "close");
  log.push({ ...event(3, "api", "changed"), acceptance: "read by new id" });
  assert.equal(plan(input).action, "verify");
  const progress = snapshot(input);
  assert.equal(progress.stages[0].acceptance, "read by new id");
  assert.equal(progress.stages[1].result, undefined);
  assert.equal(progress.stages[2].status, "passed_with_findings");
  log.push(event(4, "api"));
  assert.equal(snapshot(input).next, "ui");
});

test("blocked branch yields, repair and verification return to the original goal", () => {
  const input = state();
  const log = input.workflow.events;
  log.push(event(0, "api", "blocked"));
  assert.equal(snapshot(input).next, "docs");
  log.push(event(1, "docs"));
  assert.equal(plan(input).action, "wait");
  log.push(event(2, "api", "ready"), event(3, "api", "rejected"));
  assert.equal(snapshot(input).action, "repair");
  log.push(event(4, "api"), event(5, "ui", "unverified"));
  assert.equal(snapshot(input).action, "verify_stage");
  log.push(event(6, "ui"));
  assert.equal(plan(input).action, "verify");
  assert.equal(plan(input).requires_fresh_session, false);
});

test("invalid dependencies, evidence and out-of-order results fail before dispatch", () => {
  const input = state();
  for (const invalid of [event(0, "ui"), event(2, "api"), { ...event(0, "api"), evidence: "" }]) {
    input.workflow.events = [invalid];
    assert.equal(plan(input).ok, false);
  }
  input.workflow.events = [];
  input.workflow.stages[0].needs = ["ui"];
  assert.equal(plan(input).ok, false);
});

test("persisted events survive restart and reject conflicts without partial writes", t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ccp-stage-"));
  t.after(() => fs.rmSync(dir, { recursive: true }));
  const file = path.join(dir, "state.json");
  fs.writeFileSync(file, JSON.stringify(state()));
  const first = event(0, "api");
  assert.equal(append(file, first).next, "ui");
  const saved = fs.readFileSync(file, "utf8");
  assert.equal(append(file, first).revision, 1);
  assert.throws(() => append(file, { ...first, detail: "conflict" }));
  assert.throws(() => append(file, { ...first, id: "stale" }));
  fs.writeFileSync(file + ".lock", "");
  assert.throws(() => append(file, event(1, "ui")), /EEXIST/);
  assert.equal(fs.readFileSync(file, "utf8"), saved);
  assert.equal(snapshot(JSON.parse(saved)).next, "ui");
});

test("unchanged failure calls for diagnosis, new evidence permits a targeted retry", () => {
  const input = state();
  const failure = event(0, "api", "rejected");
  input.workflow.events.push(failure, { ...failure, revision: 1, id: "again" });
  assert.equal(snapshot(input).action, "diagnose");
  input.workflow.events.push({ ...event(2, "api", "rejected"), observation: "new symptom" });
  assert.equal(snapshot(input).action, "repair");
});
