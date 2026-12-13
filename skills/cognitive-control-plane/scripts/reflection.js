"use strict";

const fs = require("node:fs");
const { digest } = require("./goal-evaluator.js");
const { snapshot, symptom } = require("./stage-planner.js");

const destinations = {
  preference: "memory", convention: "project", method: "specialist",
  routing: "cognitive", defect: "regression-test",
};

function candidates(state) {
  snapshot(state);
  const known = new Set(state.known_lessons ?? []);
  const results = [];
  const seen = new Set();
  for (const event of state.workflow.events) {
    const failure = ["rejected", "unverified"].includes(event.outcome);
    const signature = digest([event.stage, symptom(event)]);
    const repeated = failure && seen.has(signature);
    if (failure) seen.add(signature);
    const lesson = event.lesson;
    if (!lesson && !repeated) continue;
    const kind = lesson?.kind ?? "defect";
    if (!Object.hasOwn(destinations, kind)) throw new Error("Unknown lesson category");
    const summary = lesson?.summary ?? "Reproduce recurring failure in " + event.stage;
    if (typeof summary !== "string" || !summary.trim()) throw new Error("Missing lesson summary");
    const id = digest([kind, summary.trim().toLowerCase(), lesson ? null : signature]);
    if (known.has(id)) continue;
    known.add(id);
    results.push({ id, destination: destinations[kind], summary, source_event: event.id });
  }
  return results;
}

if (require.main === module) {
  const state = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  console.log(JSON.stringify(candidates(state), null, 2));
}
module.exports = { candidates };
