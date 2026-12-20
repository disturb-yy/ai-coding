"""Local order book. One project lock, short transactions, no model dependency."""

import hashlib
import json
import os
import stat
import time
import uuid
from pathlib import Path

import acceptance
from catalog import ID, READ, WRITE, registry
from ledger import transaction
from receipts import normalize, valid_text

__all__ = [
    "ID",
    "READ",
    "REVIEW",
    "WRITE",
    "candidates",
    "claim",
    "digest",
    "finish",
    "in_place_edit",
    "mode_for",
    "registry",
    "require",
    "retry",
    "running",
    "snapshot",
    "status",
    "submit",
    "transaction",
    "used_worker",
    "valid_text",
]
REVIEW = "reborn-review"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(root, manifest=None):
    def fail(error):
        raise error

    h = hashlib.sha256()
    for base, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = sorted(
            d for d in dirs if d not in {".git", ".venv", "node_modules", "__pycache__"}
        )
        for name in sorted(files + dirs):
            p = Path(base) / name
            info = p.lstat()
            mode = info.st_mode
            if stat.S_ISREG(mode):
                with p.open("rb") as f:
                    value = hashlib.file_digest(f, "sha256").hexdigest()
            elif stat.S_ISLNK(mode):
                value = os.readlink(p)
            else:
                continue
            name = str(p.relative_to(root))
            entry = json.dumps([name, mode, value]).encode()
            h.update(entry)
            if manifest is not None:
                manifest[name] = [
                    digest(entry),
                    info.st_size if stat.S_ISREG(mode) else None,
                ]
    return h.hexdigest()


def submit(book, key, orders, write=False):
    require(isinstance(key, str) and ID.fullmatch(key), "bad batch id")
    require(
        isinstance(orders, list) and 0 < len(orders) <= 100, "expected 1..100 orders"
    )
    fingerprint = digest(json.dumps(orders, sort_keys=True).encode())
    if key in book:
        require(
            book[key]["fingerprint"] == fingerprint,
            "batch id reused with different orders",
        )
        return
    available = registry()
    tasks = {}
    for index, row in enumerate(orders, 1):
        require(
            isinstance(row, dict)
            and not set(row) - {"id", "skill", "goal", "needs", "mode", "checks"},
            "bad order fields",
        )
        i, skill = row.get("id", f"T{index:02d}"), row.get("skill")
        mode, needs = row.get("mode", READ), row.get("needs", [])
        require(
            isinstance(i, str) and ID.fullmatch(i) and i not in tasks,
            "bad or duplicate id",
        )
        require(valid_text(skill) and skill in available, "unknown skill")
        require(valid_text(row.get("goal")), "missing goal")
        require(
            skill != "reborn-build" or mode == WRITE, "build requires workspace-write"
        )
        require(
            mode in available[skill]["modes"] and (write or mode == READ),
            "write denied",
        )
        require(
            isinstance(needs, list)
            and all(valid_text(x) for x in needs)
            and len(needs) == len(set(needs)),
            "bad dependencies",
        )
        acceptance.validate(row.get("checks", []))
        tasks[i] = dict(
            row,
            id=i,
            mode=mode,
            needs=needs,
            version=available[skill]["version"],
            state="pending",
            history=[],
        )
    # An implementation batch must end with a read-only review of all writes.
    writers = [i for i, t in tasks.items() if t["mode"] == WRITE]
    if any(tasks[i]["skill"] == "reborn-build" for i in writers) and not any(
        t["skill"] == REVIEW and set(writers) <= set(t["needs"]) for t in tasks.values()
    ):
        require(REVIEW in available, "missing independent review skill")
        review_id = "review"
        while review_id in tasks:
            review_id += "-1"
        tasks[review_id] = {
            "id": review_id,
            "auto": True,
            "skill": REVIEW,
            "mode": READ,
            "needs": writers,
            "goal": "独立复核输入订单的各项要求和实际变更，验证原场景。缺陷返回 failed，证据不足返回 blocked。",
            "state": "pending",
            "history": [],
            "version": available[REVIEW]["version"],
        }
    done = set()
    while len(done) < len(tasks):
        ready = {i for i, t in tasks.items() if set(t["needs"]) <= done} - done
        require(ready, "cycle or missing dependency")
        done.update(ready)
    book[key] = {"fingerprint": fingerprint, "tasks": tasks}


def running(book):
    return [
        t for b in book.values() for t in b["tasks"].values() if t["state"] == "running"
    ]


def mode_for(t):
    return READ if t.get("inspect_version") else t["mode"]


def candidates(book, key, snapshot_root):
    active = running(book)
    tasks = book[key]["tasks"]
    for t in tasks.values():
        if t["state"] != "pending" or any(
            tasks[i]["state"] != "passed" for i in t["needs"]
        ):
            continue
        if any(
            tasks[i]["skill"] == REVIEW
            and tasks[i]["history"][-1]["after"] != snapshot_root
            for i in t["needs"]
        ):
            continue
        if t.get("baseline", snapshot_root) != snapshot_root:
            continue
        if any(a["mode"] == WRITE or mode_for(t) == WRITE for a in active):
            continue
        yield t


def claim(book, key, root, backend, limit, write=False):
    manifest = {}
    before = snapshot(root, manifest)
    t = next(candidates(book, key, before), None)
    if not t:
        return None
    mode = mode_for(t)
    require(write or mode == READ, "write dispatch needs --write")
    role = REVIEW if t.get("inspect_version") else t["skill"]
    skill = registry().get(role)
    require(
        skill and skill["version"] == t.get("inspect_version", t["version"]),
        "skill changed, submit fresh batch",
    )
    tasks = book[key]["tasks"]
    deps = {i: tasks[i]["history"][-1] for i in t["needs"]}
    if t["skill"] == REVIEW:
        writes = [a for i, a in deps.items() if tasks[i]["mode"] == WRITE]
        if writes:
            # Do not bind a review to a version its dependencies never produced.
            require(
                max(writes, key=lambda a: a["end"])["after"] == before,
                "review input changed; replan",
            )
    run = {
        "token": uuid.uuid4().hex,
        "backend": backend,
        "start": time.time(),
        "mode": mode,
        "before": before,
    }
    run["skill"] = role
    if mode == WRITE:
        run["manifest"] = manifest
    run["deadline"] = run["start"] + limit + 30
    t.update(state="running", active=run)
    payload = {
        "project": str(root),
        "skill": skill["path"],
        "goal": t["goal"],
        "checks": t.get("checks", []),
        "mode": mode,
        "inputs": {
            i: dict(
                goal=tasks[i]["goal"],
                verified=a.get("verified", []),
                runtime_changes=[
                    attempt.get("changes")
                    for attempt in tasks[i]["history"]
                    if attempt["mode"] == WRITE
                ],
                command_exits=a.get("command_exits"),
                **{k: a[k] for k in ("summary", "evidence", "after")},
            )
            for i, a in deps.items()
        },
        "prior": t["history"][-1].get("retry_reason") if t["history"] else None,
    }
    if t.get("feedback"):
        payload["previous_review"] = t["feedback"]
        if role == "reborn-build":
            payload["goal"] = (
                "只修正诊断确认的缺陷，先核对已完成的改动，不得重做原操作或重复追加。不能安全增量修正则返回 blocked。原始验收范围："
                + t["goal"]
            )
            payload["previous_changes"] = [
                a.get("changes") for a in t["history"] if a["mode"] == WRITE
            ]
    if t.get("inspect_version"):
        payload["goal"] = (
            "仅只读核实已经写入的成果是否满足下述原目标。不得重复执行。无法独立证明时返回 blocked。原目标："
            + t["goal"]
        )
        payload["previous_changes"] = [
            a.get("changes") for a in t["history"] if a["mode"] == WRITE
        ]
    return {"id": t["id"], "token": run["token"], "payload": payload}


def in_place_edit(root, previous, current, changes):
    """Only known replacements can enter the automatic correction loop."""
    if (
        changes["added"]["count"]
        or changes["deleted"]["count"]
        or not 0 < changes["modified"]["count"] <= 200
    ):
        return False
    for name in changes["modified"]["paths"]:
        old = previous[name]
        if not isinstance(old, list) or not old[1] or not current[name][1]:
            return False
        if old[1] >= current[name][1]:
            continue
        # Do not replay an append. Refuse ambiguous large files rather than buffer them.
        if old[1] > 8 * 1024 * 1024:
            return False
        path = root / name
        try:
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode):
                return False
            with path.open("rb") as stream:
                prefix = digest(stream.read(old[1]))
        except OSError:
            return False
        if digest(json.dumps([name, mode, prefix]).encode()) == old[0]:
            return False
    return True


def used_worker(book, worker):
    return any(
        b.get("route", {}).get("worker") == worker
        or worker in b.get("retired_workers", [])
        or any(
            worker == a.get("worker")
            for task in b["tasks"].values()
            for a in task["history"]
        )
        for b in book.values()
    )


def finish(t, token, worker, result, root, book):
    require(t["state"] == "running" and token == t["active"]["token"], "stale attempt")
    require(valid_text(worker), "missing worker id")
    require(not used_worker(book, worker), "each attempt needs a fresh worker")
    result, normalizations = normalize(result)
    current = {}
    after = snapshot(root, current)
    a = t.pop("active")
    previous = a.pop("manifest", None)
    if previous is not None:
        # Pre-upgrade active leases have only entry digests.
        for name, entry in previous.items():
            if isinstance(entry, str) and current.get(name, [None])[0] == entry:
                previous[name] = current[name]
        changes = {}
        for kind, paths in {
            "added": current.keys() - previous.keys(),
            "deleted": previous.keys() - current.keys(),
            "modified": {
                k for k in current.keys() & previous.keys() if current[k] != previous[k]
            },
        }.items():
            changes[kind] = {"count": len(paths), "paths": sorted(paths)[:200]}
        a["changes"] = changes
        a["in_place_edit"] = in_place_edit(root, previous, current, changes)
    if result["status"] == "passed":
        verified = acceptance.evaluate(root, t.get("checks", []))
        if t["skill"] == "reborn-build" and a["mode"] == WRITE and not verified:
            verified = [{"op": "workspace_change", "passed": a["before"] != after}]
        if verified:
            a["verified"] = verified
            if not all(x["passed"] for x in verified):
                a["worker_status"] = "passed"
                a["reason"] = "acceptance checks failed"
                result["status"] = "failed"
    if normalizations:
        a["normalizations"] = normalizations
    a.update(result, worker=worker, after=after, end=time.time())
    if a["mode"] == READ and after != a["before"]:
        a.update(status="blocked", reason="project changed during read-only work")
    if a["end"] > a["deadline"]:
        a.update(status="blocked", reason="late result")
    if a["status"] != "passed":
        a["failure"] = (
            "acceptance"
            if "worker_status" in a
            else "stale"
            if a.get("reason")
            else "rejected"
            if a["status"] == "failed"
            else "worker_blocked"
        )
    t["state"] = a["status"]
    t["history"].append(a)
    if a["status"] == "passed":
        t.pop("baseline", None)


def retry(t, reason):
    require(valid_text(reason), "explain why retry is safe")
    if t["state"] == "running":
        require(time.time() > t["active"]["deadline"], "live lease")
        a = t.pop("active")
        a.pop("manifest", None)
        a.update(
            status="blocked",
            failure="expired",
            end=time.time(),
            reason="expired; worker stopped by host",
        )
        t["history"].append(a)
    else:
        require(t["state"] in ("failed", "blocked"), "not retryable")
    t["history"][-1]["retry_reason"] = reason
    t["state"] = "pending"


def status(book, key, root, current=None):
    tasks = book[key]["tasks"]
    current = current or snapshot(root)
    stale_inputs = []
    for i, t in tasks.items():
        if t["state"] != "pending":
            continue
        writes = [tasks[n] for n in t["needs"] if tasks[n]["mode"] == WRITE]
        if t.get("baseline", current) != current or (
            t["skill"] == REVIEW
            and writes
            and all(w["state"] == "passed" for w in writes)
            and max((w["history"][-1] for w in writes), key=lambda a: a["end"])["after"]
            != current
        ):
            stale_inputs.append(i)
    stale = [
        i
        for i, t in tasks.items()
        if t["state"] == "passed"
        and t["skill"] == REVIEW
        and current != t["history"][-1]["after"]
    ]
    checks = {
        i: acceptance.evaluate(root, t["checks"])
        for i, t in tasks.items()
        if t.get("checks")
    }
    unmet = [i for i, items in checks.items() if any(not x["passed"] for x in items)]
    complete = (
        not stale and not unmet and all(t["state"] == "passed" for t in tasks.values())
    )
    return {
        "batch": key,
        "revision": book[key].get("revision", 1),
        "cursor": len(book[key].get("events", [])),
        "checks": checks,
        "unmet": unmet,
        "snapshot": current,
        "route": book[key].get("route"),
        "recoveries": {
            i: t["automatic_recovery"]
            for i, t in tasks.items()
            if "automatic_recovery" in t
        },
        "repair": book[key].get("repair"),
        "attempts": {
            i: len(t["history"]) + int(t["state"] == "running")
            for i, t in tasks.items()
        },
        "expired": [
            i
            for i, t in tasks.items()
            if t["state"] == "running" and t["active"]["deadline"] < time.time()
        ],
        "stale_inputs": stale_inputs,
        "integration": book[key].get("integration"),
        "waiting": {
            i: [n for n in t["needs"] if tasks[n]["state"] != "passed"]
            for i, t in tasks.items()
            if t["state"] == "pending"
        },
        "skills": {i: t["skill"] for i, t in tasks.items()},
        "goals": {i: t["goal"] for i, t in tasks.items()},
        "states": {i: t["state"] for i, t in tasks.items()},
        "ready": [
            t["id"]
            for t in candidates(book, key, current)
            if t["id"] not in stale_inputs
        ],
        "stale_reviews": stale,
        "complete": complete,
        "results": {
            i: {k: v for k, v in t["history"][-1].items() if k != "token"}
            for i, t in tasks.items()
            if t["history"] and t["state"] in ("passed", "blocked", "failed")
        },
        "leases": {
            i: t["active"]["deadline"]
            for i, t in tasks.items()
            if t["state"] == "running"
        },
    }
