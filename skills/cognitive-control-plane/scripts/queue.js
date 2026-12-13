#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { spawn, execFileSync } = require("node:child_process");
const { setTimeout: delay } = require("node:timers/promises");
const { brief } = require("./task-context.js");
const { resume, identity, exportProgress } = require("./workflow-progress.js");
const { digest } = require("./goal-evaluator.js");
const { runLoop } = require("./work-item-loop.js");
const { prepare } = require("./ccp-adapter.js");
const { reporter, runProcess, save } = require("./worker-process.js");
const { git, inside, createTree, collect, verify, integrate } = require("./worktree.js");

function read(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

function load(file) {
  const config = read(file);
  const repo = fs.realpathSync(config.workspace);
  const root = path.resolve(file, "..", ".ccp-runs");
  if (inside(root, repo)) throw new Error("Place trusted queue and logs outside the project");
  if (config.require_review !== undefined && typeof config.require_review !== "boolean") {
    throw new Error("Expected boolean require_review");
  }
  const limit = config.concurrency ?? 1;
  if (!Number.isInteger(limit) || limit < 1 || !Array.isArray(config.jobs) ||
      !["manual", "supervised", "auto"].includes(config.mode ?? "supervised")) {
    throw new Error("Invalid queue settings");
  }
  if (!Array.isArray(config.verify) || !config.verify.length ||
      !config.verify.every(value => typeof value === "string")) throw new Error("Expected verify command array");
  if (git(repo, "rev-parse", "--show-toplevel").trim() !== repo) throw new Error("Expected Git root");
  return { ...config, workspace: repo, root, limit, file };
}

function shortlist(config, task) {
  if (!config.skills?.roots?.length) return [];
  const options = [path.join(__dirname, "skill-catalog.py"), ...config.skills.roots,
    "--query", [task.objective, task.stage?.acceptance].filter(Boolean).join(" "), "--limit", "3"];
  if (config.skills.available) options.push("--available", config.skills.available);
  for (const input of config.skills.inputs ?? []) options.push("--input", input);
  if (task.stage) options.push("--stage", task.stage.id);
  for (const name of config.skills.failed ?? []) options.push("--failed", name);
  const output = execFileSync("python3", options, { encoding: "utf8", timeout: 10000 });
  return JSON.parse(output).map(skill => skill.name);
}

function inspect(config, job) {
  const { state, contract } = job;

  const task = contract.task;
  const key = task.stage?.id ?? task.phase;
  if (state.run?.state === "expired" && !state.run.checkpoint?.ref) throw new Error("Reconcile expired run");
  if (task.edits_allowed && state.work_item.objective !== task.work_item.objective) {
    throw new Error("Missing authoritative objective");
  }
  const route = Object.hasOwn(config.routes ?? {}, key) ? config.routes[key] : config.default_route;
  if (!route?.platform) throw new Error("Missing platform route");
  const args = { ...route, workspace: config.workspace, execute: false };
  const current = { ...state, now: new Date().toISOString() };
  const preview = runLoop(current, contract, args);
  if (preview.status !== "dry_run") {
    throw new Error(preview.reason || preview.launch?.reason || preview.scheduling?.reason || preview.status);
  }
  const item = state.work_item;
  const scope = task.ownership;
  for (const entry of [...scope.writable_paths, ...scope.read_only_paths, ...scope.forbidden_paths]) {
    if (typeof entry !== "string" || !entry || path.isAbsolute(entry) ||
        entry.split("/").some(part => ["", ".", "..", ".git"].includes(part))) {
      throw new Error("Invalid repository-relative scope");
    }
  }
  if (preview.scheduling.action === "continue" && !state.run.checkpoint.ref) {
    throw new Error("Bind the checkpoint reference before queued continuation");
  }
  const claim = [config.workspace, item.id, task.run.attempt];
  if (task.stage) claim.push(task.stage.id, task.stage.revision);
  const id = digest(claim);
  const dir = path.join(config.root, id);
  const progress = preview.scheduling.workflow;
  if (progress) {
    if (state.decisions?.some(entry => entry.blocks?.includes(key) && entry.status === "unresolved")) {
      throw new Error("Resolve the blocking decision before dispatch");
    }
    args.context = brief(state, progress);
  }
  if (job.resources && (!Array.isArray(job.resources) || job.resources.some(name => typeof name !== "string" || !name.trim()))) {
    throw new Error("Expected resource names");
  }
  let suggested = [];
  try {
    suggested = shortlist(config, task);
  } catch (error) {
    console.error("Optional skill lookup unavailable:", error.code ?? error.status);
  }
  args.suggested = suggested;
  const review = item.review ?? {};
  if (review.required !== undefined && typeof review.required !== "boolean") throw new Error("Invalid review requirement");
  const info = { id, suggested, automatic: config.mode === "auto", binding: identity(config, job, route), item: item.id,
    actor: task.actor_id, review_required: review.required === true || config.require_review === true,
    contributors: review.contributors ?? [],
    workspace: config.workspace, before: progress?.fingerprint, scope,
    resources: job.resources ?? [], attempt: task.run.attempt, run: task.run.id,
    stage: key, platform: route.platform, model: route.model, reason: preview.scheduling.reason,
    next: progress?.action, revision: progress?.revision, skills: task.required_skills.map(skill => skill.name),
    authorization: digest([item.authorization, scope]), transaction: item.idempotency_key && digest(item.idempotency_key) };
  return { dir, info, scope, args, contract };
}

function conflict(a, b) {
  if (a.info.item === b.info.item || (a.info.transaction && a.info.transaction === b.info.transaction)) return true;
  if (a.info.resources?.some(key => b.info.resources?.includes(key))) return true;
  const overlaps = (writes, others) => writes.some(w => others.some(p => inside(p,w) || inside(w,p)));
  return overlaps(a.scope.writable_paths, [...b.scope.writable_paths, ...b.scope.read_only_paths]) ||
    overlaps(b.scope.writable_paths, a.scope.read_only_paths);
}

async function execute(config, candidate) {
  const { dir, info, contract, args, scope } = candidate;
  fs.mkdirSync(dir, { mode: 0o700 });
  const report = reporter(dir, info);
  try {
    const base = git(config.workspace, "rev-parse", "HEAD").trim();
    const branch = git(config.workspace, "symbolic-ref", "--short", "HEAD").trim();
    const tree = path.join(dir, "work");
    report({ status: "claimed", base, branch, tree, owner: process.pid });
    createTree(config.workspace, tree, base);
    const prepared = prepare(contract, { ...args, workspace: tree });
    if (prepared.status !== "prepared") throw new Error(prepared.reason);
    const duration = Math.min(config.timeout_ms ?? 1800000, Date.parse(contract.task.run.lease_expires_at) - Date.now());
    await runProcess(prepared.command, tree, path.join(dir, "worker.log"), duration,
      pid => report({ status: "running", pid }));
    report({ status: "checking", exit: 0 });
    const commit = collect(tree, base, scope);
    if (contract.task.edits_allowed && !commit) throw new Error("No change returned. Reconcile as a diagnostic conclusion.");
    await verify(config, tree, dir, "verification");
    if (git(tree, "status", "--porcelain") || git(tree, "rev-parse", "HEAD").trim() !== (commit ?? base)) {
      throw new Error("Verification changed the target");
    }
    let status = commit ? "review" : "checked";
    if (info.next === "diagnose") status = "diagnosed";
    return report({ status, commit, evidence: "verification.log" });
  } catch (error) {
    return report({ status: "failed", error: error.message });
  }
}

function statuses(root) {
  if (!fs.existsSync(root)) return [];
  return fs.readdirSync(root).filter(name => /^[a-f0-9]{64}$/.test(name)).map(id => {
    const file = path.join(root, id, "status.json");
    if (!fs.existsSync(file)) return { id, status: "interrupted" };
    const entry = read(file);
    if (["claimed", "running", "checking", "integrating"].includes(entry.status)) {
      try { process.kill(entry.owner, 0); }
      catch (error) { if (error.code === "ESRCH") entry.status = "interrupted"; }
    }
    return entry;
  });
}

function reviewPassed(config, row) {
  const job = config.jobs.find(source => source.state.work_item.id === row.item);
  if (!row.review_required && !config.require_review && !job?.state.work_item.review?.required) return true;
  const decision = config.reviews?.[row.id];
  if (decision?.status !== "passed" || decision.commit !== row.commit || decision.base !== row.base ||
      decision.read_only !== true || decision.blocking !== false ||
      typeof decision.evidence !== "string" || !decision.evidence.trim() ||
      typeof decision.reviewer_id !== "string" || !decision.reviewer_id.trim()) return false;
  const actor = row.actor ?? job?.contract?.task.actor_id;
  const contributors = row.contributors ?? job?.state.work_item.review?.contributors ?? [];
  return Boolean(actor) && Array.isArray(contributors) &&
    ![actor, ...contributors].some(id => typeof id !== "string" || id.trim() === decision.reviewer_id.trim());
}

async function cycle(config, executeJobs) {
  const previous = statuses(config.root);
  if (executeJobs && config.mode === "auto") {
    for (const row of previous) {
      if (row.status !== "review" || !row.automatic || !row.review_required || !reviewPassed(config, row)) continue;
      const live = load(config.file);
      if (live.mode !== "auto" || !authorized(live, row)) continue;
      const integrated = await approve(live, row.id, true);
      exportProgress(live, statuses(live.root));
      return [integrated];
    }
  }
  const selected = [];
  const results = [];
  const held = previous.filter(row => ["review", "integrating", "integration_failed", "claimed", "running", "checking", "reconcile"].includes(row.status));
  for (const source of config.jobs) {
    try {
      const job = resume(config, source, previous);
      if (job.progress) {
        const { next, action } = job.progress;
        results.push({ item: job.state.work_item.id, status: next && action !== "reconcile" ? "needs_contract" : action, next });
        continue;
      }
      const candidate = inspect(config, job);
      const { info } = candidate;
      const existing = previous.find(row => row.id === info.id ||
        (info.before && !row.before && row.item === info.item && row.stage === info.stage && row.attempt === info.attempt) ||
        (row.transaction && row.transaction === info.transaction));
      if (existing) {
        if (existing.binding !== info.binding) {
          results.push({ ...info, status: "withheld", reason: "Attempt or transaction already claimed by another contract" });
        } else {
          results.push(existing);
        }
        continue;
      }
      if (selected.length >= config.limit || selected.some(other => conflict(other, candidate)) ||
          held.some(row => !row.scope || conflict({ info: row, scope: row.scope }, candidate)) ||
          previous.some(row => row.status === "interrupted")) {
        results.push({ ...info, status: "waiting" });
        continue;
      }
      selected.push(candidate);
    } catch (error) {
      results.push({ status: "withheld", reason: error.message });
    }
  }
  if (!executeJobs || config.mode === "manual") {
    return results.concat(selected.map(job => ({ ...job.info, status: "preview" })));
  }
  fs.mkdirSync(config.root, { recursive: true, mode: 0o700 });
  const finished = await Promise.allSettled(selected.map(job => execute(config, job)));
  for (const [index, outcome] of finished.entries()) {
    if (outcome.status === "rejected") throw outcome.reason;
    let result = outcome.value;
    if (config.mode === "auto" && result.status === "review" && reviewPassed(config, result)) {
      const dir = selected[index].dir;
      const report = reporter(dir, result);
      try {
        const live = load(config.file);
        if (live.mode !== "auto" || !authorized(live, result)) throw new Error("Queue authorization changed");
        result = await integrate(live, dir, result, report, () => {
          const current = load(config.file);
          return current.mode === "auto" && authorized(current, result);
        });
      } catch (error) {
        result = report({ status: "integration_failed", error: error.message });
      }
    }
    results.push(result);
  }
  exportProgress(config, statuses(config.root));
  return results;
}

function authorized(config, result) {
  if (!reviewPassed(config, result)) return false;
  return config.jobs.some(source => {
    if (source.state.work_item.id !== result.item) return false;
    const job = resume(config, source, statuses(config.root));
    if (!job.contract || job.progress) return false;
    const route = Object.hasOwn(config.routes ?? {}, result.stage) ? config.routes[result.stage] : config.default_route;
    const binding = result.workspace ? identity(config, job, route) : digest([job, config.workspace, route, config.verify]);
    return binding === result.binding;
  });
}

async function approve(config, id, automatic = false) {
  if (!/^[a-f0-9]{64}$/.test(id)) throw new Error("Expected run directory id");
  const dir = path.join(config.root, id);
  const row = read(path.join(dir, "status.json"));
  if (!reviewPassed(config, row)) throw new Error("Pending independent review for this commit");
  if (row.status !== "review" || row.id !== id || !authorized(config, row)) throw new Error("Review target unavailable or changed");
  const report = reporter(dir, { ...row, owner: process.pid });
  try {
    return await integrate(config, dir, row, report, () => {
      const live = load(config.file);
      return (!automatic || live.mode === "auto") && authorized(live, row);
    });
  } catch (error) {
    report({ status: "integration_failed", error: error.message });
    throw error;
  }
}

function requireStopped(pid) {
  if (!Number.isSafeInteger(pid) || pid < 1) throw new Error("Unknown owner. Inspect the run directory");
  try {
    process.kill(pid, 0);
  } catch (error) {
    if (error.code === "ESRCH") return;
    throw error;
  }
  throw new Error("Process still exists: " + pid);
}

function recover(root, lock) {
  const guard = path.join(root, "recovery");
  fs.writeFileSync(guard, String(process.pid), { flag: "wx", mode: 0o600 });
  try {
    if (fs.existsSync(lock)) requireStopped(Number(fs.readFileSync(lock, "utf8")));
    const interrupted = statuses(root).filter(row => row.status === "interrupted");
    for (const row of interrupted) {
      if (row.pid) requireStopped(row.pid);
      reporter(path.join(root, row.id), row)({ status: "reconcile", reason: "Inspect partial effects before continuation" });
    }
    if (fs.existsSync(lock)) {
      requireStopped(Number(fs.readFileSync(lock, "utf8")));
      fs.unlinkSync(lock);
    }
    return interrupted.map(row => row.id);
  } finally {
    fs.unlinkSync(guard);
  }
}

function dashboard(rows) {
  console.clear();
  console.table(rows.map(row => ({
    item: row.item, stage: row.stage, run: row.run, model: row.model ?? row.platform,
    status: row.status, pid: row.pid, updated: row.updated, detail: row.error ?? row.reason,
  })));
}

async function main() {
  const [, , action, file, flag] = process.argv;
  if (!["preview", "run", "watch", "start", "status", "dashboard", "stop", "approve", "release", "recover"].includes(action) || !file) {
    throw new Error("Usage: queue.js preview|run|watch|start|status|dashboard|stop|approve|release|recover QUEUE.json [--execute] [ID]");
  }
  const config = load(file);
  const root = config.root;
  const stop = path.join(root, "stop");
  if (action === "status") return console.log(JSON.stringify(statuses(root), null, 2));
  if (action === "dashboard") {
    for (;;) {
      const decisions = path.join(root, "decisions.json");
      const waiting = fs.existsSync(decisions) ? read(decisions).filter(row => ["waiting", "withheld", "preview", "needs_contract", "verify"].includes(row.status)) : [];
      dashboard(statuses(root).concat(waiting));
      await delay(1500);
    }
  }
  if (action === "preview") return console.log(JSON.stringify(await cycle(config, false), null, 2));
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  if (action === "stop") return fs.writeFileSync(stop, "drain");
  if (flag !== "--execute") throw new Error("Execution requires --execute");
  const lock = path.join(root, "owner");
  if (action === "recover") return console.log(JSON.stringify(recover(root, lock)));
  if (fs.existsSync(path.join(root, "recovery"))) throw new Error("Queue recovery in progress");
  if (action === "start") {
    if (fs.existsSync(lock)) throw new Error("Queue already owned");
    const fd = fs.openSync(path.join(root, "queue.log"), "a", 0o600);
    const child = spawn(process.execPath, [__filename, "watch", path.resolve(file), "--execute"],
      { detached: true, stdio: ["ignore", fd, fd] });
    fs.closeSync(fd);
    child.unref();
    for (let i = 0; i < 50; i++) {
      await delay(100);
      if (fs.existsSync(lock) && fs.readFileSync(lock, "utf8") === String(child.pid)) {
        return console.log(JSON.stringify({ status: "watching", pid: child.pid }));
      }
    }
    throw new Error("Queue startup unconfirmed. Inspect queue.log");
  }
  fs.writeFileSync(lock, String(process.pid), { flag: "wx", mode: 0o600 });
  try {
    if (action === "approve") {
      const result = await approve(config, process.argv[5]);
      exportProgress(config, statuses(root));
      return console.log(JSON.stringify(result));
    }
    if (action === "release") {
      const row = statuses(root).find(entry => entry.id === process.argv[5]);
      if (!row || !["review", "integration_failed", "reconcile"].includes(row.status)) throw new Error("No releasable claim");
      const record = reporter(path.join(root, row.id), row);
      return console.log(JSON.stringify(record({ status: "released", reason: "Operator reconciled without integration" })));
    }
    fs.rmSync(stop, { force: true });
    do {
      const current = load(file);
      const rows = await cycle(current, true);
      save(path.join(root, "decisions.json"), rows);
      if (action === "run") {
        console.log(JSON.stringify(rows, null, 2));
        if (rows.some(row => ["failed", "integration_failed", "withheld"].includes(row.status))) process.exitCode = 1;
        return;
      }
      await delay(1500);
    } while (!fs.existsSync(stop));
  } finally {
    fs.unlinkSync(lock);
  }
}

if (require.main === module) main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});

module.exports = { load, inspect, cycle, statuses, approve };
