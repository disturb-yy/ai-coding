"use strict";

const fs = require("node:fs");

function requirements(state) {
  const baseline = state.workflow.requirements ?? [];
  if (!Array.isArray(baseline)) throw new Error("Expected requirements array");
  const items = new Map();
  const stages = new Set(state.workflow.stages.map(stage => stage.id));
  function apply(change, revision, stage) {
    const { id, text, source, status = "active" } = change;
    if (![id, text, source].every(value => typeof value === "string" && value.trim()) ||
        !["active", "cancelled", "excluded"].includes(status) || !stages.has(stage)) {
      throw new Error("Invalid requirement, source or stage");
    }
    const prior = items.get(id);
    if (prior && (revision === 0 || prior.stage !== stage)) throw new Error("Requirement identity mismatch");
    items.set(id, { id, text, source, status, stage, revision });
  }
  for (const item of baseline) apply(item, 0, item.stage);
  for (const event of state.workflow.events) {
    if (!event.requirement) continue;
    if (event.outcome !== "changed") throw new Error("A requirement change must invalidate its stage");
    apply(event.requirement, event.revision + 1, event.stage);
  }
  return [...items.values()];
}

function brief(state, view) {
  const history = state.workflow.events.filter(event => ["unverified", "rejected"].includes(event.outcome));
  return {
    objective: state.work_item.objective, authorization: state.work_item.authorization,
    requirements: view.requirements, decisions: state.decisions ?? [], goals: view.goals,
    evidence: view.stages.filter(stage => ["passed", "passed_with_findings"].includes(stage.status))
      .map(stage => ({ stage: stage.id, artifact: stage.result.artifact, evidence: stage.result.evidence })),
    recent_failures: history.slice(-5).map(({stage, failure_code, detail, method, observation, ruled_out}) =>
      ({ stage, failure_code, detail: detail.slice(0, 320), method, observation, ruled_out })),
    next: view.next, action: view.action, revision: view.revision,
  };
}

if (require.main === module) {
  const state = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const { snapshot } = require("./stage-planner.js");
  console.log(JSON.stringify(brief(state, snapshot(state)), null, 2));
}

module.exports = { requirements, brief };
