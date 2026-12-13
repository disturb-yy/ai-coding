"use strict";

const path = require("node:path");
const { digest } = require("./goal-evaluator.js");
const { snapshot } = require("./stage-planner.js");
const { git } = require("./worktree.js");
const { save } = require("./worker-process.js");

function identity(config, job, route) {
  const inputs = [job, config.workspace, route, config.verify];
  if (config.skills) inputs.push(config.skills);
  return digest(inputs);
}

// The queue is a host-owned input. Rebuild progress from committed receipts so
// a restart between recording success and exporting state cannot lose a stage.
function resume(config, source, records) {
  if (!source.state.workflow) return source;
  const job = structuredClone(source);
  const { state } = job;
  let view = snapshot(state);
  const history = records.filter(row => row.item === state.work_item.id && row.before &&
    row.workspace === config.workspace && ["checked", "integrated"].includes(row.status));
  while (view.next) {
    const row = history.find(entry => entry.before === view.fingerprint && entry.stage === view.next);
    if (!row) break;
    if (row.branch !== git(config.workspace, "symbolic-ref", "--short", "HEAD").trim()) {
      throw new Error("Prior stage belongs to a different target branch");
    }
    git(config.workspace, "merge-base", "--is-ancestor", row.verified ?? row.base, "HEAD");
    state.workflow.definition = view.definition;
    state.workflow.events.push({
      id: row.id, revision: view.revision, work_item_id: row.item, stage: row.stage,
      detail: "Queue verification passed", outcome: "passed", artifact: row.verified ?? row.base,
      evidence: path.join(row.id, row.verified ? "integration.log" : "verification.log"),
    });
    view = snapshot(state);
  }
  if (!view.next || view.action === "reconcile") return { state, progress: view };
  if (Object.hasOwn(source.stage_contracts ?? {}, view.next)) {
    job.contract = structuredClone(source.stage_contracts[view.next]);
    const stage = view.stages.find(entry => entry.id === view.next);
    const task = job.contract.task;
    if (task.stage && (task.stage.id !== stage.id || task.stage.acceptance !== stage.acceptance ||
        task.stage.revision !== view.revision)) {
      throw new Error("Stage template differs from current acceptance");
    }
    task.stage = { ...task.stage, id: stage.id, revision: view.revision, acceptance: stage.acceptance };
  }
  if (!job.contract || job.contract.task.stage?.id !== view.next) return { state, progress: view };
  const stage = view.stages.find(entry => entry.id === view.next);
  if (stage.remaining?.length && job.contract.task.stage.revision === view.revision) {
    job.contract.task.stage.acceptance = stage.acceptance;
    job.contract.task.objective = stage.acceptance;
  }
  return job;
}

function exportProgress(config, records) {
  const results = [];
  for (const source of config.jobs) {
    if (!source.state?.workflow) continue;
    const { state } = resume(config, source, records);
    const view = snapshot(state);
    const file = path.join(config.root, "workflow-" + digest([config.workspace, state.work_item.id]) + ".json");
    save(file, state);
    results.push({ item: state.work_item.id, file, revision: view.revision, next: view.next, action: view.action });
  }
  return results;
}

module.exports = { resume, identity, exportProgress };
