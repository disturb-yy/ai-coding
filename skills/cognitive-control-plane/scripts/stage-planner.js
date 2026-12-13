"use strict";

const { evaluate } = require("./goal-evaluator.js");

function symptom(event) {
  const text = event.detail.toLowerCase()
    .replace(/(?:\/tmp\/|\/var\/tmp\/|[a-z]:\\temp\\)\S+/gi, "<temp>")
    .replace(/\b(?:request|trace)[-_ ]?id[=: ]+[\w-]+/g, "<request>")
    .replace(/\b\d{4}-\d\d-\d\d[t ]\d\d:\d\d:\d\d[.\dz+-]*/g, "<time>")
    .replace(/\s+/g, " ").trim();
  const http = text.match(/\bhttp(?:\/\d(?:\.\d)?)?\s+(\d{3})\b/);
  const operation = text.match(/\b(get|post|put|delete|patch|head)\b/);
  const endpoint = text.match(/(?:^|\s)(\/[^\s?]*)/);
  return [event.failure_code || text, http?.[1], event.operation || operation?.[1],
    event.endpoint || endpoint?.[1]].join("|");
}

const accepted = new Set(["passed", "passed_with_findings"]);
const outcomes = new Set([...accepted, "rejected", "blocked", "unverified", "changed", "ready"]);

function requireText(value, name) {
  if (typeof value !== "string" || !value.trim()) throw new Error("Missing " + name);
}

function snapshot(state) {
  const { work_item, workflow } = state;
  requireText(work_item?.id, "work item id");
  if (workflow?.work_item_id !== work_item.id || !Array.isArray(workflow.stages) ||
      !workflow.stages.length || !Array.isArray(workflow.events)) {
    throw new Error("Invalid workflow or mismatched work item");
  }

  // Topological input order makes invalidation a single forward pass.
  const stages = new Map();
  for (const spec of workflow.stages) {
    requireText(spec.id, "stage id");
    requireText(spec.acceptance, "stage acceptance");
    const needs = spec.needs ?? [];
    if (stages.has(spec.id) || !Array.isArray(needs) || needs.some(id => !stages.has(id))) {
      throw new Error("Duplicate stage or prerequisite missing from earlier stages");
    }
    stages.set(spec.id, { id: spec.id, acceptance: spec.acceptance, needs, status: "pending" });
  }

  const seen = new Set();
  const ready = stage => stage.needs.every(id => accepted.has(stages.get(id).status));
  for (const [revision, event] of workflow.events.entries()) {
    requireText(event.id, "event id");
    requireText(event.detail, "event detail");
    if (event.skills_used !== undefined && (!Array.isArray(event.skills_used) ||
        event.skills_used.some(name => typeof name !== "string" || !name.trim()))) {
      throw new Error("Expected actual skill names");
    }
    const stage = stages.get(event.stage);
    if (event.work_item_id !== work_item.id || !stage || seen.has(event.id) || event.revision !== revision || !outcomes.has(event.outcome)) {
      throw new Error("Invalid event, duplicate id or stale revision");
    }
    seen.add(event.id);
    if (event.outcome === "changed") {
      const affected = new Set([stage.id]);
      for (const target of stages.values()) {
        if (target === stage || target.needs.some(id => affected.has(id))) {
          affected.add(target.id);
          target.status = "pending";
          delete target.result;
          delete target.repeatedFailure;
        }
      }
      stage.result = event;
      if (event.acceptance !== undefined) {
        requireText(event.acceptance, "updated acceptance");
        stage.acceptance = event.acceptance;
      }
      continue;
    }
    if (!ready(stage) || accepted.has(stage.status)) throw new Error("Stage is not open");
    if ((stage.status === "blocked") !== (event.outcome === "ready")) {
      throw new Error("Use ready to release a blocked stage");
    }
    if (accepted.has(event.outcome)) {
      requireText(event.artifact, "artifact identity");
      requireText(event.evidence, "validation evidence reference");
    }
    if (event.method !== undefined) requireText(event.method, "attempted method");
    const previous = stage.result;
    stage.repeatedFailure = ["rejected", "unverified"].includes(event.outcome) &&
      previous?.outcome === event.outcome && symptom(previous) === symptom(event) &&
      previous.artifact === event.artifact && previous.method === event.method &&
      previous.observation === event.observation;
    stage.status = event.outcome === "ready" ? "pending" : event.outcome;
    stage.result = event;
  }

  const all = [...stages.values()];
  for (const stage of all) {
    const current = state.artifacts?.[stage.id];
    if (accepted.has(stage.status) && (!ready(stage) ||
        (current !== undefined && current !== stage.result.artifact))) {
      stage.status = "stale";
    }
  }
  const assessment = evaluate(state, all);
  const open = all.filter(stage => !accepted.has(stage.status));
  const next = open.find(stage => stage.status !== "blocked" && stage.remaining?.length !== 0 && ready(stage));
  let action = open.length ? "wait" : "verify";
  if (next) {
    action = "execute";
    if (next.status === "stale") action = "reconcile";
    if (next.status === "rejected") action = "repair";
    if (next.status === "unverified") action = "verify_stage";
    if (next.repeatedFailure) action = "diagnose";
  }
  return { ...assessment, work_item_id: work_item.id, revision: seen.size, stages: all, action, next: next?.id ?? null };
}

module.exports = { snapshot, symptom };
