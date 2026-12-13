"use strict";

const path = require("node:path");
const { execFileSync } = require("node:child_process");
const { runProcess } = require("./worker-process.js");

function git(dir, ...args) {
  return execFileSync("git", ["-C", dir, ...args], { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
}

function clean(repo) {
  if (git(repo, "status", "--porcelain")) throw new Error("Integration requires a clean target");
}

function inside(file, root) {
  return file === root || file.startsWith(root + "/");
}

function checkScope(tree, base, scope) {
  const paths = [
    git(tree, "diff", "--no-renames", "--name-only", "-z", base, "--"),
    git(tree, "ls-files", "--others", "--exclude-standard", "-z"),
  ].join("").split("\0").filter(Boolean);
  for (const file of paths) {
    if (!scope.writable_paths.some(root => inside(file, root)) ||
        [...scope.read_only_paths, ...scope.forbidden_paths].some(root => inside(file, root))) {
      throw new Error("Out-of-scope change: " + file);
    }
  }
  return paths;
}

function createTree(repo, tree, revision) {
  git(repo, "worktree", "add", "--detach", tree, revision);
}

function collect(tree, base, scope) {
  const files = checkScope(tree, base, scope);
  if (!files.length) return null;
  git(tree, "add", "-A", "--", ".");
  if (git(tree, "diff", "--cached", "--name-only")) git(tree, "commit", "-m", "Collect verified task changes");
  clean(tree);
  checkScope(tree, base, scope);
  const commit = git(tree, "rev-parse", "HEAD").trim();
  if (git(tree, "merge-base", base, commit).trim() !== base) throw new Error("Unexpected worktree history");
  return commit;
}

async function verify(config, tree, dir, label) {
  const [command, ...args] = config.verify;
  await runProcess({ command, args }, tree, path.join(dir, label + ".log"),
    config.timeout_ms ?? 1800000, () => {});
}

async function integrate(config, dir, result, report, authorized) {
  const repo = config.workspace;
  clean(repo);
  if (git(repo, "symbolic-ref", "--short", "HEAD").trim() !== result.branch) throw new Error("Target branch changed");
  const head = git(repo, "rev-parse", "HEAD").trim();
  const tree = path.join(dir, "integration");
  createTree(repo, tree, head);
  report({ status: "integrating", target: head, integration: tree });
  git(tree, "merge", "--no-edit", "--no-ff", result.commit);
  const verified = git(tree, "rev-parse", "HEAD").trim();
  await verify(config, tree, dir, "integration");
  clean(tree);
  clean(repo);
  if (git(repo, "rev-parse", "HEAD").trim() !== head || git(tree, "rev-parse", "HEAD").trim() !== verified) {
    throw new Error("Integration target moved during validation");
  }
  if (!authorized() || git(repo, "symbolic-ref", "--short", "HEAD").trim() !== result.branch) {
    throw new Error("Target or integration authorization changed");
  }
  git(repo, "merge", "--ff-only", verified);
  return report({ status: "integrated", verified });
}

module.exports = { git, inside, createTree, checkScope, collect, verify, integrate };
