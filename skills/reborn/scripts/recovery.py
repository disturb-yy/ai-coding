"""Bounded transitions. Called under the same lock as the attempt that failed."""

from engine import READ, REVIEW, WRITE, registry


def schedule_repair(batch, review):
    """Reopen only an unambiguous, terminal build -> review pair."""
    tasks = batch["tasks"]
    if (
        batch.get("repair")
        or review["skill"] != REVIEW
        or review["state"] != "failed"
        or len(review["needs"]) != 1
        or not review["history"][-1]["evidence"]
        or any(t["state"] != "passed" for t in tasks.values() if t != review)
    ):
        return
    build = tasks[review["needs"][0]]
    if (
        build.get("inspect_version")
        or len(build["history"]) != 1
        or not build["history"][0].get("in_place_edit")
        or build["skill"] != "reborn-build"
        or build["mode"] != WRITE
        or any(t is not build and t["mode"] == WRITE for t in tasks.values())
        or any(build["id"] in t["needs"] and t is not review for t in tasks.values())
    ):
        return
    diagnosis = registry().get("reborn-trace")
    if not diagnosis:
        return
    issue = review["history"][-1]
    key = "diagnose-" + issue["token"][:12]
    if key in tasks:
        return
    context = {
        "build_goal": build["goal"],
        "review_goal": review["goal"],
        "finding": issue["summary"],
        "evidence": issue["evidence"],
    }
    tasks[key] = {
        "id": key,
        "skill": "reborn-trace",
        "mode": READ,
        "needs": [],
        "goal": "只读核对验收缺陷，确认根因及原范围内的修复依据。不能确认时返回 blocked。",
        "state": "pending",
        "version": diagnosis["version"],
        "history": [],
        "feedback": context,
        "baseline": issue["after"],
    }
    build["needs"].append(key)
    build.update(state="pending", feedback=context, baseline=issue["after"])
    review.update(state="pending", feedback=context)
    batch["repair"] = {"diagnosis": key, "build": build["id"], "review": review["id"]}


def recover(task, kind):
    last = task["history"][-1]
    if last.get("reason"):
        return False
    last["failure"] = kind
    if task.get("automatic_recovery"):
        return False
    if kind in ("receipt", "transient_provider") and task["mode"] == READ:
        action = "retry_read_only"
    elif (
        kind == "receipt"
        and task["skill"] == "reborn-build"
        and task["mode"] == WRITE
        and last["before"] != last["after"]
        and REVIEW in registry()
    ):
        # Never repeat the edit in order to obtain a better response.
        action = "inspect_existing"
        task["inspect_version"] = registry()[REVIEW]["version"]
    else:
        return False
    task.update(state="pending", automatic_recovery=action, baseline=last["after"])
    last["retry_reason"] = action
    return True
