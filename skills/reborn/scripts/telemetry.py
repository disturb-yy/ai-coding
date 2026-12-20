"""Only store counts reported by the selected CLI. Missing cost stays unknown."""

import json
import math


def models(path):
    if not path:
        return {}
    m = json.loads(path.read_text())
    if not isinstance(m, dict) or not all(
        isinstance(v, str) and v.strip() and not v.startswith("-") for v in m.values()
    ):
        raise ValueError("expected a skill to model map")
    return m


def observe(job, usage, cost=None):
    if job is None:
        return
    usage = usage or {}
    fields = {
        "input": usage.get("input_tokens", usage.get("input")),
        "output": usage.get("output_tokens", usage.get("output")),
        "usd": cost,
    }
    counts = job.setdefault("_usage", {})
    for k, v in fields.items():
        if (
            type(v) in (int, float)
            and 0 <= v < 1e15
            and math.isfinite(v)
            and counts.get(k, 0) is not None
        ):
            counts[k] = counts.get(k, 0) + v
        else:
            counts[k] = None


def metrics(book):
    groups = {}
    for b in book.values():
        for section in [*b.get("archives", []), b]:
            tasks = list(section["tasks"].values())
            route = section.get("route")
            if route and route.get("start"):
                tasks.append(
                    {"skill": "reborn", "history": [dict(route, status="passed")]}
                )
            for t in tasks:
                for a in t["history"]:
                    k = (
                        a["backend"],
                        a.get("requested_model"),
                        a.get("skill", t["skill"]),
                    )
                    g = groups.setdefault(
                        k,
                        {
                            "backend": k[0],
                            "requested_model": k[1],
                            "skill": k[2],
                            "attempts": 0,
                            "passed": 0,
                            "failures": {},
                            "seconds": 0,
                            "reported": {},
                            "coverage": {},
                        },
                    )
                    g["attempts"] += 1
                    g["seconds"] += round(a["end"] - a["start"], 3)
                    g["passed"] += int(a["status"] == "passed")
                    if a.get("failure"):
                        f = a["failure"]
                        g["failures"][f] = g["failures"].get(f, 0) + 1
                    for name in ("usd", "input", "output"):
                        v = (a.get("usage") or {}).get(name)
                        if v is not None:
                            g["reported"][name] = g["reported"].get(name, 0) + v
                            g["coverage"][name] = g["coverage"].get(name, 0) + 1
                    g["cost_usd"] = (
                        g["reported"].get("usd")
                        if g["coverage"].get("usd") == g["attempts"]
                        else None
                    )
    return {"workers": list(groups.values())}
