"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { setTimeout: delay } = require("node:timers/promises");
const { git } = require("./worktree.js");
const { plan, DEFAULT_BUDGET } = require("./work-item-scheduler.js");
const { runLoop } = require("./work-item-loop.js");
const { nativeCommand } = require("./ccp-adapter.js");
const { snapshot } = require("./stage-planner.js");
const { inspect, load, cycle, statuses } = require("./queue.js");

function job(name) {
  const ownership = { writable_paths: [name], read_only_paths: [], forbidden_paths: [] };
  const item = { id: name, kind: "request", objective: name, dependencies: [], authorization: ["write"],
    acceptance_criteria: ["file exists"] };
  const task = {
    task_id: name, actor_id: name, role: "runner", phase: "work_item", objective: name,
    constraints: [], validation: [], stop_if: [], edits_allowed: true, ownership,
    required_skills: [], required_tools: [], required_references: [], required_mcp: [],
    expected_output: { format: "text", required_fields: [], must_report: [] },
    work_item: structuredClone(item),
    run: { id: name, attempt: 1, lease_id: name, lease_expires_at: new Date(Date.now()+60000).toISOString(),
      resume_checkpoint_ref: "", budget: DEFAULT_BUDGET },
  };
  const state = { work_item: { ...item, ownership: structuredClone(ownership) } };
  return { state, contract: { ccp_version: 1, next_action: "delegate_write", task } };
}

function fixture(t, names) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ccp-runtime-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const workspace = path.join(root, "repo");
  fs.mkdirSync(workspace);
  git(workspace, "init");
  git(workspace, "config", "user.email", "test@example.com");
  git(workspace, "config", "user.name", "CCP test");
  git(workspace, "commit", "--allow-empty", "-m", "initial");
  const executable = path.join(root, "mock");
  fs.writeFileSync(executable, `#!/usr/bin/env node
const task = JSON.parse(process.argv.at(-1).split("\\n\\n").at(-1)).task;
if (task.objective === "exit") process.exit(4);
require("fs").writeFileSync(task.objective, "ok");
`, { mode: 0o700 });
  const file = path.join(root, "queue.json");
  fs.writeFileSync(file, JSON.stringify({
    workspace, concurrency: 2, mode: "auto", verify: [process.execPath, "-e", "process.exit(0)"],
    default_route: { platform: "codex", executable, model: "test-model" }, jobs: names.map(job),
  }));
  return { root, workspace, file, config: load(file) };
}

test("real Codex CLI parses generated preview flags without starting a model", t => {
  const cmd = nativeCommand("codex", "codex", process.cwd(), "read-only", "on-request", "--help", "example");
  const check = spawnSync(cmd.command, cmd.args);
  if (check.error?.code === "ENOENT") return t.skip("Codex CLI absent");
  if (check.error) throw check.error;
  assert.equal(check.status, 0, check.stderr.toString());
});

test("blocked dependencies, malformed leases, scope drift and stale transactions fail closed", t => {
  const { config } = fixture(t, []);
  for (const patch of [{ dependencies: {} }, { lease: { expires_at: "?" } }]) {
    assert.equal(plan({ work_item: { ...job("a").state.work_item, ...patch } }).ok, false);
  }
  const input = job("a").state;
  input.work_item.dependencies.push({ state: "running" });
  input.requested_terminal_state = "resolved";
  input.run = { validation: { passed: true, evidence_refs: ["old"] } };
  assert.equal(plan(input).action, "wait");
  const value = job("a");
  value.contract.task.run.lease_expires_at = "2020-01-01T00:00:00Z";
  assert.throws(() => inspect(config, value), /lease/);
  const transaction = job("b");
  Object.assign(transaction.state.work_item, { kind: "transaction", idempotency_key: "a" });
  Object.assign(transaction.contract.task.work_item, { kind: "transaction", idempotency_key: "b" });
  assert.throws(() => inspect(config, transaction), /idempotency/);
  const other = job("c");
  other.state.work_item.authorization = ["read"];
  assert.throws(() => inspect(config, other), /authorization/);
  const ownership = job("d");
  ownership.contract.task.ownership.writable_paths.push("extra");
  assert.throws(() => inspect(config, ownership), /ownership/);
});

test("changed definition, artifact and unmet goals invalidate completion", () => {
  const input = job("a").state;
  input.workflow = { work_item_id: "a", stages: [{ id: "ui", acceptance: "restore" }],
    goals: [{ id: "goal", outcome: "saved", requires: ["ui"] }],
    events: [{ work_item_id: "a", stage: "ui", outcome: "passed", detail: "ok",
      artifact: "v1", evidence: "trace", id: "check", revision: 0 }] };
  input.requested_terminal_state = "resolved";
  input.run = { validation: { passed: true, evidence_refs: ["trace"] },
    verified_workflow_revision: 1, verified_fingerprint: snapshot(input).fingerprint };
  assert.equal(plan(input).action, "close");
  input.workflow.stages[0].acceptance = "new";
  assert.equal(plan(input).action, "verify");
  input.artifacts = { ui: "v2" };
  assert.equal(snapshot(input).goals[0].complete, false);
});

test("parallel isolated writers integrate serially, verified attempts are not relaunched", async t => {
  const { workspace, config } = fixture(t, ["first", "second"]);
  const rows = await cycle(config, true);
  assert.deepEqual(rows.map(row => row.status), ["integrated", "integrated"]);
  for (const name of ["first", "second"]) assert.equal(fs.readFileSync(path.join(workspace, name), "utf8"), "ok");
  await cycle(config, true);
  assert.equal(statuses(config.root).length, 2);
});

test("failed worker and out-of-scope edits retain isolated logs without integration", async t => {
  const { workspace, config } = fixture(t, ["exit", "expected"]);
  config.jobs[1].contract.task.objective = "unwanted";
  const results = await cycle(config, true);
  assert.match(results[0].error, /exited 4/);
  assert.match(results[1].error, /Out-of-scope/);
  assert.equal(fs.existsSync(path.join(workspace,"unwanted")), false);
});

test("failed integration check leaves target unchanged", async t => {
  const { workspace, config } = fixture(t, ["a"]);
  config.verify = [process.execPath, "-e", "if(process.cwd().endsWith('integration')) process.exit(2)"];
  fs.writeFileSync(config.file, JSON.stringify(config));
  const [result] = await cycle(config,true);
  assert.equal(result.status, "integration_failed");
  assert.equal(fs.existsSync(path.join(workspace,"a")), false);
});

test("standalone launcher records process exit and blocks duplicate attempts", async t => {
  const { workspace, config, root } = fixture(t, ["file"]);
  const { state, contract } = config.jobs[0];
  const saved = process.env.CCP_RUN_DIR;
  process.env.CCP_RUN_DIR = path.join(root, "standalone");
  t.after(() => {
    if (saved === undefined) delete process.env.CCP_RUN_DIR;
    else process.env.CCP_RUN_DIR = saved;
  });
  const args = { ...config.default_route, workspace, execute: true };
  const result = runLoop(state, contract, args);
  assert.equal(result.status, "started");
  assert.equal(runLoop(state, contract, args).status, "invalid");
  for (let i=0; i<100; i++) {
    const row = JSON.parse(fs.readFileSync(path.join(result.launch.dir, "status.json")));
    if (row.status === "exited") return;
    await delay(30);
  }
  assert.fail("missing exit status");
});

test("background watcher claims once, drains and accepts reviewed work", async t => {
  const { workspace, file, config } = fixture(t, ["draft"]);
  config.mode = "supervised";
  fs.writeFileSync(file, JSON.stringify(config));
  const cli = (action, ...args) => {
    const result = spawnSync(process.execPath, [path.join(__dirname, "queue.js"), action, file, ...args], { encoding: "utf8" });
    if (result.error) throw result.error;
    assert.equal(result.status, 0, result.stderr);
    return result.stdout;
  };
  assert.match(cli("preview"), /preview/);
  assert.match(cli("start", "--execute"), /watching/);
  try {
    for (let i = 0; i < 100; i++) {
      if (statuses(config.root)[0]?.status === "review") break;
      await delay(50);
    }
    assert.equal(fs.existsSync(path.join(workspace, "draft")), false);
    assert.match(cli("status"), /review/);
  } finally {
    cli("stop");
    for (let i = 0; i < 100 && fs.existsSync(path.join(config.root, "owner")); i++) await delay(50);
  }
  assert.match(cli("approve", "--execute", statuses(config.root)[0].id), /integrated/);
  assert.equal(fs.readFileSync(path.join(workspace, "draft"), "utf8"), "ok");
});

test("catalog resolves aliases and respects host inventory and required inputs", t => {
  const { root, config } = fixture(t, ["review"]);
  const skills = path.join(root, "skills");
  for (const [name, description] of [["review", "Review UI"], ["hidden", "Review project"]]) {
    fs.mkdirSync(path.join(skills, name), { recursive: true });
    fs.writeFileSync(path.join(skills, name, "SKILL.md"),
      "---\nname: " + name + "\ndescription: " + description + "\nmetadata:\n  cognitive:\n    requires: [page]\n    excludes: [offline]\n    aliases: [reviewer]\n---\n");
  }
  const available = path.join(root, "names.json");
  fs.writeFileSync(available, JSON.stringify(["review"]));
  config.skills = { roots: [skills], available };
  const candidate = config.jobs[0];
  candidate.contract.task.objective = "reviewer";
  assert.deepEqual(inspect(config, candidate).info.suggested, []);
  config.skills.inputs = ["page"];
  assert.deepEqual(inspect(config, candidate).info.suggested, ["review"]);
  config.skills.inputs.push("offline");
  assert.deepEqual(inspect(config, candidate).info.suggested, []);
});

test("reflection deduplicates, routes and excludes known improvements", () => {
  const { candidates } = require("./reflection.js");
  const input = job("a").state;
  input.workflow = { work_item_id: "a", stages: [{ id: "ui", acceptance: "restore" }],
    events: [0, 1].map(revision => ({ work_item_id: "a", stage: "ui", outcome: "rejected",
      detail: "failed", lesson: { kind: "routing", summary: "Check browser" }, id: String(revision), revision })) };
  const findings = candidates(input);
  assert.equal(findings.length, 1);
  assert.equal(findings[0].destination, "cognitive");
  input.known_lessons = [findings[0].id];
  assert.deepEqual(candidates(input), []);
});

test("manual scheduling, conflicting paths, stale owner reconciliation and budget boundaries", async t => {
  const { config, file } = fixture(t, ["one", "two"]);
  const second = config.jobs[1];
  second.state.work_item.ownership.writable_paths = ["one/sub"];
  second.contract.task.ownership.writable_paths = ["one/sub"];
  config.mode = "manual";
  const rows = await cycle(config, true);
  assert.deepEqual(rows.map(row => row.status).sort(), ["preview", "waiting"]);
  const state = config.jobs[0].state;
  state.run = { state: "running", usage_fraction: 0.51, checkpoint: { written: true } };
  assert.equal(plan(state).stop_run, true);
  fs.mkdirSync(config.root);
  fs.writeFileSync(path.join(config.root, "owner"), "99999999");
  const check = spawnSync(process.execPath, [path.join(__dirname, "queue.js"), "recover", file, "--execute"]);
  if (check.error) throw check.error;
  assert.equal(check.status, 0, check.stderr.toString());
  assert.equal(fs.existsSync(path.join(config.root, "owner")), false);
});

test("second stage reuses item attempt, persists verified evidence and survives replay", async t => {
  const { config, file, workspace } = fixture(t, ["first"]);
  const source = config.jobs[0];
  const { state, contract } = source;
  state.workflow = { work_item_id: "first", stages: [
    { id: "api", acceptance: "api ready" },
    { id: "ui", acceptance: "ui ready", needs: ["api"] },
  ], events: [] };
  state.work_item.ownership.writable_paths.push("second");
  contract.task.ownership.writable_paths.push("second");
  contract.task.stage = { id: "api", revision: 0, acceptance: "api ready" };
  const next = structuredClone(contract);
  delete next.task.stage;
  next.task.objective = "second";
  next.task.run.id = "second";
  source.stage_contracts = { ui: next };
  fs.writeFileSync(file, JSON.stringify(config));
  for (const stage of ["api", "ui"]) {
    const [row] = await cycle(load(file), true);
    assert.equal(row.stage, stage);
    assert.equal(row.status, "integrated", row.error);
  }
  assert.equal((await cycle(load(file), true))[0].status, "verify");
  const saved = fs.readdirSync(config.root).find(name => name.startsWith("workflow-"));
  const progress = JSON.parse(fs.readFileSync(path.join(config.root, saved)));
  assert.equal(snapshot(progress).revision, 2);
  assert.equal(fs.readFileSync(path.join(workspace, "second"), "utf8"), "ok");
  const { history } = require("./history.js");
  const preview = history(config, 0);
  assert.ok(preview.every(row => row.actions.some(action => action.type === "worktree")));
  const tree = statuses(config.root)[0].tree;
  fs.writeFileSync(path.join(tree, "uncommitted"), "retain");
  assert.equal(history(config, 0)[0].actions.length, 0);
  assert.ok(fs.existsSync(tree));
});

test("pending review holds scope across batches and approval outlives execution lease", async t => {
  const { config, file } = fixture(t, ["one","two"]);
  config.mode = "supervised";
  const second = config.jobs[1];
  second.state.work_item.ownership.writable_paths = ["one/sub"];
  second.contract.task.ownership.writable_paths = ["one/sub"];
  fs.writeFileSync(file, JSON.stringify(config));
  await cycle(config, true);
  const rows = await cycle(config, true);
  assert.equal(rows.find(row => row.item === "two").status, "waiting");
  const review = statuses(config.root)[0];
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() + 120000 });
  try {
    const { approve } = require("./queue.js");
    const changed = load(file);
    changed.jobs[0].state.work_item.authorization = [];
    await assert.rejects(approve(changed, review.id), /changed/);
    assert.equal((await approve(config, review.id)).status, "integrated");
  } finally {
    t.mock.timers.reset();
  }
});

test("failure identity, corrections, handoff and evidence-backed metrics", () => {
  const { symptom } = require("./stage-planner.js");
  const { brief } = require("./task-context.js");
  const { report } = require("./skill-metrics.js");
  assert.notEqual(symptom({detail:"HTTP 404 /api/items"}), symptom({detail:"HTTP 500 /api/items"}));
  assert.equal(symptom({detail:"error /tmp/log-123"}), symptom({detail:"error /tmp/log-789"}));
  const state = job("a").state;
  const base = { stage: "ui", work_item_id: "a", detail: "HTTP 404 /items", outcome: "rejected" };
  state.workflow = {
    work_item_id: "a", stages: [{ id: "ui", acceptance: "reload" }],
    requirements: [{ id: "history", stage: "ui", source: "user", text: "history" }],
    events: [
      { ...base, id: "1", revision: 0, evidence: "trace", skills_used: ["diagnose"], ruled_out: ["network"] },
      { ...base, id: "2", revision: 1, skills_used: ["ignored"] },
      { ...base, id: "3", revision: 2, outcome: "changed", detail: "withdrawn",
        requirement: { id: "history", source: "user", text: "history", status: "cancelled" } },
    ],
  };
  const context = brief(state, snapshot(state));
  assert.deepEqual(context.recent_failures[0].ruled_out, ["network"]);
  assert.equal(context.requirements[0].status, "cancelled");
  const metrics = report([state, state]);
  assert.equal(metrics.skills.length, 1);
  assert.equal(metrics.skills[0].rejected, 1);
  assert.equal(metrics.regression_candidates[0].occurrences, 2);
});

test("mandatory review gates auto and manual merge on the exact independent decision", async t => {
  const { config, file, workspace } = fixture(t, ["draft"]);
  const { approve } = require("./queue.js");
  config.jobs[0].state.work_item.review = { required: true, contributors: ["fixer"] };
  fs.writeFileSync(file, JSON.stringify(config));
  const [row] = await cycle(config, true);
  assert.equal(row.status, "review");
  const valid = { reviewer_id: "other", status: "passed", commit: row.commit, base: row.base,
    read_only: true, blocking: false, evidence: "review-42" };
  for (const patch of [{ reviewer_id: row.actor }, { reviewer_id: "fixer" }, { commit: "stale" },
      { base: "different" }, { read_only: false }, { evidence: "" }, { blocking: true }, { status: "pending" }]) {
    config.reviews = { [row.id]: { ...valid, ...patch } };
    await assert.rejects(approve(config, row.id), /independent review/);
    assert.equal(fs.existsSync(path.join(workspace, "draft")), false);
  }
  config.reviews = { [row.id]: valid };
  fs.writeFileSync(file, JSON.stringify(config));
  assert.equal((await cycle(config, false))[0].status, "review");
  assert.equal((await cycle(config, true))[0].status, "integrated");
  assert.equal(statuses(config.root).length, 1);
});

test("unchanged failure blocks ordinary writes and only accepts a different diagnostic method", t => {
  const { config } = fixture(t, ["draft"]);
  const source = config.jobs[0];
  const { state, contract } = source;
  state.workflow = { work_item_id: "draft", stages: [{ id: "ui", acceptance: "reload" }],
    events: [0, 1].map(revision => ({ stage: "ui", work_item_id: "draft", id: String(revision),
      revision, outcome: "rejected", method: "restart", detail: "HTTP 500" })) };
  const task = contract.task;
  task.stage = { id: "ui", revision: 2, acceptance: "reload" };
  assert.throws(() => inspect(config, source));
  task.edits_allowed = false;
  task.ownership.read_only_paths = task.ownership.writable_paths;
  task.ownership.writable_paths = [];
  contract.next_action = "delegate_read_only";
  task.stage.diagnostic_method = " Restart ";
  assert.throws(() => inspect(config, source), /different read-only/);
  task.stage.diagnostic_method = "compare request and server trace";
  assert.equal(inspect(config, source).info.next, "diagnose");
});

test("partial withdrawal preserves unrelated work and narrows the next stage", t => {
  const { config } = fixture(t, ["draft"]);
  const { resume } = require("./workflow-progress.js");
  const source = config.jobs[0];
  const { state, contract } = source;
  const requirements = ["list", "export", "search"].map(id => ({ id, stage: "ui", text: id, source: "user" }));
  state.workflow = { work_item_id: "draft", requirements,
    stages: [{ id: "api", acceptance: "read" }, { id: "ui", acceptance: "list, export, search" }],
    events: [{ stage: "api", work_item_id: "draft", revision: 0, id: "api", outcome: "passed",
      detail: "ok", evidence: "test", artifact: "v1" },
    { stage: "ui", work_item_id: "draft", revision: 1, id: "withdraw", outcome: "changed",
      detail: "withdrawn", requirement: { ...requirements[1], status: "cancelled" } }] };
  source.stage_contracts = { ui: contract };
  const candidate = inspect(config, resume(config, source, []));
  assert.equal(candidate.contract.task.objective, "list\nsearch");
  assert.equal(candidate.contract.task.stage.acceptance, "list\nsearch");
  assert.equal(candidate.args.context.evidence[0].stage, "api");
  assert.equal(contract.task.objective, "draft");
});
