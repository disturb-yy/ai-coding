import json

from engine import WRITE, require
from receipts import worker_answer
from telemetry import observe

from .base import check_exit, invoke, worker_prompt


def execute(job, text, limit, model, *, scheduler=False):
    tools = "Read,Glob,Grep"
    if job["mode"] == WRITE:
        tools += ",Edit,Write"
    if scheduler:
        tools = ""
    cmd = [
        "claude",
        "-p",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--permission-mode",
        "dontAsk",
        "--strict-mcp-config",
        "--tools",
        tools,
    ]
    if not scheduler:
        cmd.extend(["--allowedTools", tools])
    if model:
        cmd.extend(["--model", model])
    code, raw = invoke(cmd, text if scheduler else worker_prompt(job, text), job, limit)
    check_exit(code, "claude")
    result = json.loads(raw)
    observe(job, result.get("usage"), result.get("total_cost_usd"))
    require(
        result.get("type") == "result"
        and not result.get("is_error")
        and result.get("session_id"),
        "missing successful Claude result or session id",
    )
    return (
        result["session_id"],
        worker_answer(result["session_id"], result["result"]),
        [],
    )
