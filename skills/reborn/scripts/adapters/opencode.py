import json
import os

from engine import WRITE, require
from receipts import ProviderError, worker_answer
from telemetry import observe

from .base import check_exit, invoke, worker_prompt


def environment(writable, *, scheduler=False):
    env = os.environ.copy()
    config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
    name = "reborn-writer" if writable else "reborn-reader"
    perms = {
        "*": "deny",
        "read": "allow",
        "glob": "allow",
        "grep": "allow",
        "external_directory": "deny",
    }
    if writable:
        perms["edit"] = "allow"
    if scheduler:
        name = "reborn-scheduler"
        perms = {"*": "deny"}
    config.setdefault("agent", {})[name] = {"mode": "primary", "permission": perms}
    config["share"] = "disabled"
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    return name, env


def decode(raw, code, job=None):
    worker = None
    answer = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") == "step_finish":
            part = event.get("part", {})
            observe(job, part.get("tokens"), part.get("cost"))
        if event.get("type") == "error":
            detail = event.get("error", {}).get("data", {}).get("statusCode")
            raise ProviderError(detail)
        if event.get("type") == "text":
            sid = event.get("sessionID")
            require(
                sid and (worker is None or worker == sid), "invalid OpenCode session"
            )
            worker = sid
            answer = event["part"]["text"]
    check_exit(code, "opencode")
    require(worker and answer, "missing OpenCode final text or session id")
    return worker, worker_answer(worker, answer), []


def execute(job, text, limit, model, *, scheduler=False):
    name, env = environment(job["mode"] == WRITE, scheduler=scheduler)
    cmd = [
        "opencode",
        "run",
        "--format",
        "json",
        "--agent",
        name,
        "--dir",
        job["project"],
    ]
    if model:
        cmd.extend(["--model", model])
    code, raw = invoke(
        cmd, text if scheduler else worker_prompt(job, text), job, limit, env
    )
    return decode(raw, code, job)
