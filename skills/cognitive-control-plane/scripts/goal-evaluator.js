"use strict";

const { requirements } = require("./task-context.js");
const { createHash } = require("node:crypto");

function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
}

function digest(value) {
  return createHash("sha256").update(JSON.stringify(canonical(value))).digest("hex");
}

function definition(state) {
  const { id, objective, acceptance_criteria } = state.work_item;
  return digest({ id, objective, acceptance_criteria, stages: state.workflow.stages, goals: state.workflow.goals,
    ...(state.workflow.requirements ? { requirements: state.workflow.requirements } : {}) });
}

function evaluate(state, stages) {
  const { workflow } = state;
  const spec = definition(state);
  if (workflow.definition && workflow.definition !== spec) {
    throw new Error("Workflow definition changed outside the event log. Reconcile the plan.");
  }
  const current = requirements(state);
  for (const stage of stages) {
    const scoped = current.filter(item => item.stage === stage.id);
    if (!scoped.some(item => item.status !== "active")) continue;
    const remaining = scoped.filter(item => item.status === "active");
    stage.remaining = remaining.map(item => item.text);
    if (remaining.length) stage.acceptance = stage.remaining.join("\n");
  }
  const goals = workflow.goals ?? stages.map(stage => ({
    id: stage.id, outcome: stage.acceptance, requires: [stage.id],
  }));
  if (!Array.isArray(goals) || !goals.length) throw new Error("Missing goals");
  const byId = new Map(stages.map(stage => [stage.id, stage]));
  const ids = new Set();
  const results = goals.map(goal => {
    if (typeof goal.id !== "string" || !goal.id.trim() || ids.has(goal.id) ||
        typeof goal.outcome !== "string" || !goal.outcome.trim() ||
        !Array.isArray(goal.requires) || !goal.requires.length || goal.requires.some(id => !byId.has(id))) {
      throw new Error("Invalid goal or missing prerequisite");
    }
    ids.add(goal.id);
    const pending = goal.requires.filter(id => !["passed", "passed_with_findings"].includes(byId.get(id).status));
    return { ...goal, pending, complete: pending.length === 0 };
  });
  const fingerprint = digest({ spec, events: workflow.events, artifacts: state.artifacts,
    ...(state.decisions ? { decisions: state.decisions } : {}) });
  return { requirements: current, goals: results, fingerprint, definition: spec };
}

module.exports = { digest, definition, evaluate };
