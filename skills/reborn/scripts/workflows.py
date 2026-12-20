"""The planner can select a workflow. It cannot supply tool calls, paths, or order text."""

import json
import tempfile
import time

import acceptance
import adapters
from catalog import chains, registry
from engine import ID, READ, WRITE, digest, require, submit, transaction, valid_text

DESCRIPTIONS = "explore 探索想法，analyze 拆需求，diagnose 只定位，review 只评审，build 实现明确任务，fix 定位并修复，feature 分析再开发，organize 整理知识。"


def choose(backend, goal, write, limit, model):
    require(
        backend in ("opencode", "claude"),
        "use --workflow for deterministic routing on this backend",
    )
    available = registry()
    choices = {
        k: [available[n].get("capabilities", [n]) for n in chain]
        for k, chain in chains(available).items()
        if write or "reborn-build" not in chain
    }
    text = (
        "你是无工具调度器。仅选择一个能满足原始请求的流程。不得执行任务，不得改写请求。"
        + DESCRIPTIONS
        + ' 仅返回一个 JSON 对象，例如 {"workflow":"analyze"}。'
        '不满足时返回 {"workflow":"blocked"}。允许选择：'
        + json.dumps(choices)
        + "。原始请求："
        + json.dumps(goal, ensure_ascii=False)
    )
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="reborn-route-") as tmp:
        job = {"project": tmp, "mode": READ}
        sid, result, _ = adapters.BACKENDS[backend].execute(
            job, text, limit, model, scheduler=True
        )
    require(
        isinstance(result, dict)
        and set(result) == {"workflow"}
        and isinstance(result["workflow"], str)
        and result["workflow"] in choices,
        "unsupported route or insufficient authorization",
    )
    return (
        result["workflow"],
        sid,
        {
            "start": start,
            "end": time.time(),
            "usage": job.get("_usage"),
            "requested_model": model,
        },
    )


def route(root, args, goal):
    require(valid_text(goal) and ID.fullmatch(args.batch), "invalid goal or batch")
    checks = json.loads(getattr(args, "checks", None) or "[]")
    acceptance.validate(checks)
    request = digest(
        json.dumps(
            [goal, args.write, args.workflow] + ([checks] if checks else [])
        ).encode()
    )
    with transaction(root) as book:
        if args.batch in book:
            require(
                book[args.batch].get("route", {}).get("request") == request,
                "batch already exists",
            )
            return
    name = args.workflow
    backend = "template"
    worker = None
    stats = {}
    if not name:
        backend = adapters.select(args.backend)
        name, worker, stats = choose(
            backend, goal, args.write, args.timeout, args.model
        )
    available = registry()
    chain = chains(available)[name]
    require(args.write or "reborn-build" not in chain, "build requires --write")
    orders = []
    for i, role in enumerate(chain):
        mode = WRITE if args.write and WRITE in available[role]["modes"] else READ
        orders.append(
            {
                "id": role.removeprefix("reborn-"),
                "skill": role,
                "goal": goal,
                "mode": mode,
                "needs": [chain[i - 1].removeprefix("reborn-")] if i else [],
            }
        )
    if checks:
        orders[-1]["checks"] = checks
    with transaction(root) as book:
        require(args.batch not in book, "batch concurrently created")
        submit(book, args.batch, orders, args.write)
        book[args.batch]["route"] = {
            **stats,
            "workflow": name,
            "backend": backend,
            "worker": worker,
            "request": request,
        }
