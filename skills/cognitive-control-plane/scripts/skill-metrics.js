"use strict";

const fs = require("node:fs");
const { snapshot, symptom } = require("./stage-planner.js");
const { digest } = require("./goal-evaluator.js");

function report(states) {
  const usage = new Map();
  const scenarios = new Map();
  const seen = new Set();
  for (const state of states) {
    snapshot(state);
    const criteria = new Map(state.workflow.stages.map(stage => [stage.id, stage.acceptance]));
    for (const event of state.workflow.events) {
      if (event.outcome === "changed" && event.acceptance) criteria.set(event.stage, event.acceptance);
      const key = digest([event.work_item_id, event.id]);
      if (seen.has(key)) continue;
      seen.add(key);
      const failed = ["rejected", "unverified"].includes(event.outcome);
      const passed = ["passed", "passed_with_findings"].includes(event.outcome);
      if (failed || event.requirement) {
        const signature = digest([event.work_item_id, event.stage, symptom(event), event.requirement?.text ?? criteria.get(event.stage)]);
        const scenario = scenarios.get(signature) ?? {
          id: signature, stage: event.stage, observed: event.detail,
          expected: event.requirement?.text ?? criteria.get(event.stage),
          occurrences: 0, evidence: event.evidence, source: key,
        };
        scenario.occurrences++;
        scenarios.set(signature, scenario);
      }
      for (const skill of new Set(event.skills_used ?? [])) {
        if (typeof skill !== "string" || !skill.trim() || !event.evidence?.trim()) continue;
        const counts = usage.get(skill) ?? { skill, observed: 0, passed: 0, rejected: 0, unresolved: 0 };
        counts.observed++;
        if (passed) counts.passed++;
        else if (event.outcome === "rejected") counts.rejected++;
        else counts.unresolved++;
        usage.set(skill, counts);
      }
    }
  }
  return { skills: [...usage.values()], regression_candidates: [...scenarios.values()] };
}
if (require.main === module) {
  const states = process.argv.slice(2).map(file => JSON.parse(fs.readFileSync(file, "utf8")));
  console.log(JSON.stringify(report(states), null, 2));
}
module.exports = { report };
