"""Opt-in linked checkout for a separate order book and working directory."""

import subprocess
from pathlib import Path

from engine import require, running, transaction


def git(root, *args):
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    require(
        proc.returncode == 0,
        "git " + args[0] + " failed; check repository, hooks and destination",
    )
    return proc.stdout.strip()


def isolate(root, destination):
    require(destination.is_absolute(), "destination must be absolute")
    require(not destination.is_symlink(), "destination must not be a symlink")
    destination = destination.resolve()
    require(
        not destination.is_relative_to(root)
        and not destination.exists()
        and destination.parent.is_dir(),
        "use a new directory outside the source tree under an existing parent",
    )
    with transaction(root) as book:
        require(not running(book), "active workers on source checkout")
        require(
            Path(git(root, "rev-parse", "--show-toplevel")).resolve() == root,
            "use git root",
        )
        require(
            not git(root, "status", "--porcelain", "--untracked-files=normal"),
            "source checkout has local changes",
        )
        base = git(root, "rev-parse", "--verify", "HEAD")
        git(root, "worktree", "add", "--detach", str(destination), base)
        require(git(destination, "rev-parse", "HEAD") == base, "worktree HEAD changed")
    return {"root": str(destination), "base": base, "source": str(root)}


def collect(root, source, key, base):
    import os
    import tempfile

    from engine import REVIEW, WRITE, snapshot, status

    require(
        source != root
        and Path(git(source, "rev-parse", "--show-toplevel")).resolve() == source,
        "expected linked root",
    )
    require(
        git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")
        == git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        and git(source, "rev-parse", "HEAD") == base,
        "different repository or base",
    )
    with transaction(source) as book, tempfile.TemporaryDirectory() as tmp:
        s = status(book, key, source)
        tasks = book[key]["tasks"]
        writers = {i for i, t in tasks.items() if t["mode"] == WRITE}
        require(
            s["complete"]
            and not running(book)
            and writers
            and any(
                t["skill"] == REVIEW and writers <= set(t["needs"])
                for t in tasks.values()
            ),
            "source needs current independent review",
        )
        env = dict(os.environ, GIT_INDEX_FILE=tmp + "/index")

        def index(*args):
            p = subprocess.run(
                ["git", "-C", str(source), *args],
                env=env,
                capture_output=True,
                check=False,
            )
            require(p.returncode == 0, "cannot prepare integration patch")
            return p.stdout

        index("read-tree", base)
        index("add", "-A")
        diff = ("diff", "--no-ext-diff", "--cached", "--no-renames", base)
        names = set(index(*diff, "--name-only", "-z").split(b"\0")) - {b""}
        patch = index(*diff, "--binary")
        require(
            names
            and snapshot(source) == s["snapshot"]
            and git(source, "rev-parse", "HEAD") == base,
            "empty or unstable source",
        )
        changed = set()
        for i in writers:
            for a in tasks[i]["history"]:
                for delta in a.get("changes", {}).values():
                    require(
                        len(delta["paths"]) == delta["count"], "truncated change list"
                    )
                    changed.update(os.fsencode(n) for n in delta["paths"])
        require(names == changed, "unattributed or truncated changes")
        return (
            names,
            patch,
            [c for t in tasks.values() for c in t.get("checks", [])],
            s["snapshot"],
        )


def integrate(root, args):
    import json

    import acceptance
    from engine import REVIEW, snapshot, submit

    require(args.write, "integration requires --write")
    base = git(root, "rev-parse", "HEAD")
    checks = json.loads(args.checks or "[]")
    acceptance.validate(checks)
    seen = set()
    patches = []
    sources = []
    for path, key in args.source:
        source = Path(path).resolve(strict=True)
        require(
            not args.destination.resolve().is_relative_to(source),
            "destination inside source",
        )
        names, patch, extra, version = collect(root, source, key, base)
        require(not seen.intersection(names), "overlapping paths; resolve separately")
        seen.update(names)
        patches.append(patch)
        checks.extend(extra)
        sources.append({"root": str(source), "batch": key, "snapshot": version})
    batch = {}
    submit(
        batch,
        args.batch,
        [{"id": "review", "skill": REVIEW, "goal": args.goal, "checks": checks}],
    )
    dest = args.destination.resolve()
    require(not dest.is_relative_to(root) and not dest.exists(), "invalid destination")
    with transaction(dest) as book:
        require(not book, "destination already has orders")
        result = isolate(root, args.destination)
        require(result["base"] == base, "source moved")
        for flags in (["--check"], []):
            p = subprocess.run(
                ["git", "-C", str(dest), "apply", *flags, "-"],
                input=b"".join(patches),
                capture_output=True,
                check=False,
            )
            require(
                p.returncode == 0, "cannot apply patches; isolated destination retained"
            )
        b = batch[args.batch]
        b["integration"] = {"base": base, "sources": sources}
        b["tasks"]["review"]["baseline"] = snapshot(dest)
        book.update(batch)
    return {**result, "batch": args.batch, "sources": sources, "complete": False}
