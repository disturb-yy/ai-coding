"""Project view and optimistic edits to an existing dependency graph."""

from engine import WRITE, require, snapshot, status, submit, valid_text

FIELDS = {"id", "skill", "mode", "needs", "goal", "checks"}


def brief(book, root):
    current = snapshot(root)
    batches = {}
    for name, b in book.items():
        s = status(book, name, root, current)
        batches[name] = {
            k: s[k]
            for k in (
                "revision",
                "cursor",
                "states",
                "ready",
                "expired",
                "stale_reviews",
                "stale_inputs",
                "unmet",
                "complete",
            )
        }
        batches[name]["active"] = {
            i: {
                "deadline": t["active"]["deadline"],
                "changed": current != t["active"]["before"],
                "mode": t["active"]["mode"],
            }
            for i, t in b["tasks"].items()
            if t["state"] == "running"
        }
        batches[name]["failures"] = {
            i: r.get("failure")
            for i, r in s["results"].items()
            if r["status"] != "passed"
        }
        batches[name]["recent"] = b.get("events", [])[-3:]
    return {"root": str(root), "snapshot": current, "batches": batches}


def revise(book, key, patch, write):
    b = book[key]
    require(
        isinstance(patch, dict)
        and not set(patch) - {"revision", "reason", "add", "replace", "cancel"}
        and valid_text(patch.get("reason")),
        "invalid revision or missing reason",
    )
    require(
        type(patch.get("revision")) is int
        and patch["revision"] == b.get("revision", 1),
        "stale revision",
    )
    old = b["tasks"]
    require(not any(t["state"] == "running" for t in old.values()), "active leases")
    require(not b.get("integration"), "integration review is fixed")
    rows = {
        i: {k: v for k, v in t.items() if k in FIELDS}
        for i, t in old.items()
        if not t.get("auto")
    }
    touched = set()
    for op in ("cancel", "replace", "add"):
        items = patch.get(op, [])
        require(isinstance(items, list), "expected list")
        for row in items:
            i = (
                row
                if op == "cancel"
                else row.get("id")
                if isinstance(row, dict)
                else None
            )
            require(
                isinstance(i, str)
                and i not in touched
                and ((i not in rows and i not in old) if op == "add" else i in rows),
                "unknown or duplicate task",
            )
            touched.add(i)
            if op == "cancel":
                del rows[i]
            else:
                rows[i] = row
    require(touched, "empty revision")
    new = {}
    submit(new, key, list(rows.values()), True)
    tasks = new[key]["tasks"]
    affected = touched | {
        i
        for i, t in tasks.items()
        if t.get("auto") and t["needs"] != old.get(i, {}).get("needs")
    }
    while more := (
        {i for i, t in tasks.items() if affected.intersection(t["needs"])} - affected
    ):
        affected.update(more)
    affected.update(old.keys() - tasks.keys())
    for i, t in tasks.items():
        if i not in affected:
            tasks[i] = old[i]
        else:
            require(t["mode"] != WRITE or write, "affected write requires --write")
            prev = old.get(i, {})
            require(
                not any(a["mode"] == WRITE for a in prev.get("history", [])),
                "cannot replay attempted write; use a new incremental task id",
            )
    retired = {i: t for i, t in old.items() if i in affected}
    require(
        not any(t["mode"] == WRITE and t["history"] for t in retired.values()),
        "cannot discard attempted write",
    )
    b.setdefault("archives", []).append(
        {
            "revision": patch["revision"],
            "reason": patch["reason"],
            "tasks": retired,
            "route": b.pop("route", None),
        }
    )
    b.setdefault("retired_workers", []).extend(
        a["worker"] for t in retired.values() for a in t["history"] if "worker" in a
    )
    if b["archives"][-1]["route"]:
        b["retired_workers"].append(b["archives"][-1]["route"].get("worker"))
    b.update(
        tasks=tasks, revision=patch["revision"] + 1, fingerprint=new[key]["fingerprint"]
    )
