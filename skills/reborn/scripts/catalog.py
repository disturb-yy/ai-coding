"""Skill declarations add capabilities but never grant host write privileges."""

import hashlib
import json
import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
READ, WRITE = "read-only", "workspace-write"
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
WRITERS = {"reborn-build", "reborn-sprout", "reborn-prune"}


def registry():
    out = {}
    for p in sorted(SKILLS.glob("*/SKILL.md")):
        n = p.parent.name
        if (
            p.parent.is_symlink()
            or p.is_symlink()
            or n == "reborn"
            or not ID.fullmatch(n)
        ):
            continue
        raw = p.read_bytes()
        parts = raw.decode().split("---", 2)
        if (
            len(parts) != 3
            or parts[0].strip()
            or not re.search(rf"(?m)^name:\s*{re.escape(n)}\s*$", parts[1])
        ):
            continue
        meta = p.parent / "agents/reborn.json"
        decl = {}
        if meta.exists():
            if meta.is_symlink() or meta.parent.is_symlink():
                raise ValueError("linked declaration not allowed")
            spec = meta.read_bytes()
            decl = json.loads(spec)
            if not isinstance(decl, dict) or set(decl) - {
                "capabilities",
                "produces",
                "requires",
                "permission",
                "workflows",
            }:
                raise ValueError(f"invalid declaration: {n}")
            for k in ("capabilities", "produces", "requires"):
                values = decl.get(k, [])
                if not isinstance(values, list) or not all(
                    isinstance(v, str) and ID.fullmatch(v) for v in values
                ):
                    raise ValueError(f"bad {k} for {n}")
            if decl.get("permission", READ) not in (READ, WRITE):
                raise ValueError("bad permission")
            raw += b"\0" + spec
        writable = n in WRITERS and decl.get("permission") == WRITE
        out[n] = {
            "path": str(p),
            "version": hashlib.sha256(raw).hexdigest(),
            "modes": ([WRITE] if n == "reborn-build" else [READ, WRITE])
            if writable
            else [READ],
            **decl,
        }
    return out


def chains(available):
    plans = {}
    for n, meta in available.items():
        routes = meta.get("workflows", {})
        if not isinstance(routes, dict):
            raise TypeError("invalid workflow declaration")
        for name, pre in routes.items():
            if (
                not ID.fullmatch(name)
                or name in plans
                or not isinstance(pre, list)
                or len(pre) > 10
            ):
                raise ValueError(f"invalid or duplicate workflow {name}")
            if not all(isinstance(dep, str) and ID.fullmatch(dep) for dep in pre):
                raise ValueError("invalid prerequisite")
            if name == "blocked" or len({*pre, n}) != len(pre) + 1:
                raise ValueError("reserved workflow or repeated stage")
            if all(dep in available for dep in pre):
                plans[name] = (*pre, n)
    return plans
