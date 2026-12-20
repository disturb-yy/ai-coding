"""Crash-safe per-project checkpoint and ordered transition journal."""

import fcntl
import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def location(root):
    home = (
        Path(os.environ.get("REBORN_STATE", "~/.local/state/reborn"))
        .expanduser()
        .resolve()
    )
    if home.is_relative_to(root):
        raise ValueError("state must be outside project")
    directory = home / hashlib.sha256(os.fsencode(root)).hexdigest()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


def atomic(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def transitions(old, batch):
    events = batch.setdefault("events", [])

    def record(kind, task=None, **info):
        events.append(
            {
                "seq": len(events) + 1,
                "time": time.time(),
                "event": kind,
                "task": task,
                **info,
            }
        )

    if not old:
        record("batch.submitted")
    if batch.get("revision", 1) != old.get("revision", 1):
        record(
            "batch.revised",
            revision=batch["revision"],
            changed=list(batch["archives"][-1]["tasks"]),
        )
    if batch.get("repair") != old.get("repair"):
        record("repair.scheduled")
    prior = old.get("tasks", {})
    for i in prior.keys() - batch["tasks"].keys():
        record("task.cancelled", i)
    for i, t in batch["tasks"].items():
        prev = prior.get(i, {})
        for a in t["history"][len(prev.get("history", [])) :]:
            record(
                "attempt." + a["status"],
                i,
                backend=a["backend"],
                reason=a.get("failure"),
                version=a.get("after"),
            )
        if t["state"] != prev.get("state") or len(t["history"]) != len(
            prev.get("history", [])
        ):
            record(
                "task." + t["state"],
                i,
                attempt=len(t["history"]) + int(t["state"] == "running"),
            )
    batch["revision"] = batch.get("revision", 1)


@contextmanager
def transaction(root):
    directory = location(root)
    path = directory / "orders.json"
    checkpoint = directory / "checkpoint.json"
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # The checkpoint is authoritative. orders.json remains the legacy view.
        if checkpoint.exists():
            try:
                old = json.loads(checkpoint.read_text())
            except (ValueError, UnicodeError):
                raise ValueError(
                    "corrupt checkpoint; verify saved state before resuming"
                ) from None
            try:
                equal = json.loads(path.read_text()) == old
            except (FileNotFoundError, ValueError):
                equal = False
            if not equal:
                atomic(path, old)
        else:
            old = json.loads(path.read_text()) if path.exists() else {}
        data = json.loads(json.dumps(old))
        yield data
        if data != old:
            for key, batch in data.items():
                if old.get(key) != batch:
                    transitions(old.get(key, {}), batch)
            atomic(checkpoint, data)
            atomic(path, data)
