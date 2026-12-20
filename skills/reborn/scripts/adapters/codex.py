import json
import tempfile
from pathlib import Path

from engine import require
from receipts import RESULT, worker_answer
from telemetry import observe

from .base import check_exit, invoke


def execute(job, text, limit, model):
    with tempfile.TemporaryDirectory(prefix="reborn-") as tmp:
        schema, out = Path(tmp) / "schema.json", Path(tmp) / "answer.json"
        schema.write_text(json.dumps(RESULT))
        cmd = [
            "codex",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            job["mode"],
            "-c",
            'approval_policy="never"',
            "--cd",
            job["project"],
            "--output-schema",
            str(schema),
            "--output-last-message",
            str(out),
            "--json",
        ]
        if model:
            cmd.extend(["--model", model])
        code, raw = invoke([*cmd, "-"], text, job, limit)
        check_exit(code, "codex")
        worker = None
        exits = []
        for line in raw.splitlines():
            event = json.loads(line)
            if event.get("type") == "turn.completed":
                observe(job, event.get("usage"))
            if event.get("type") == "thread.started":
                worker = event["thread_id"]
            if event.get("type") == "item.completed":
                item = event.get("item", {})
                if item.get("type") == "command_execution":
                    exits.append(item.get("exit_code"))
        require(worker, "missing independent Codex thread id")
        return worker, worker_answer(worker, out.read_text()), exits
