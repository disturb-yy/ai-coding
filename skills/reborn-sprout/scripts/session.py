"""Project-local discovery notes. Run from the project root on Linux or WSL."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid

ROOT = Path(".discovery")
KINDS = ("input", "hypothesis", "decision", "evidence", "feedback", "next")
FIELDS = ("hypotheses", "candidates", "next")


def clean(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected nonempty text")
    return value.strip()


def parse_digest(data, revision):
    if not isinstance(data, dict) or set(data) != {"revision", "summary", *FIELDS}:
        raise ValueError("Incomplete or unknown digest fields")
    if type(data["revision"]) is not int or data["revision"] != revision:
        raise ValueError("Revision changed. Read the session again.")
    if not isinstance(data["summary"], str):
        raise ValueError("Expected a summary string")
    result = {"summary": data["summary"].strip()}
    for field in FIELDS:
        if not isinstance(data[field], list):
            raise ValueError("Expected an array for " + field)
        result[field] = list(dict.fromkeys(clean(item) for item in data[field]))
    return result


def load(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing or unsafe session")
    data = json.loads(path.read_text(encoding="utf8"))
    if data.get("format") != "iterative-discovery-v1" or data.get("id") != path.stem:
        raise ValueError("Unrecognized session")
    return data


def save(path, data):
    data["revision"] += 1
    data["updated"] = datetime.now(timezone.utc).isoformat()
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False, mode="w", encoding="utf8") as tmp:
        temp = Path(tmp.name)
        try:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return data


def verify_settlement(data, payload):
    """Validate the reviewed destinations before replacing a single shadow."""
    if not isinstance(payload, dict) or set(payload) != {
            "revision", "targets", "discard", *FIELDS}:
        raise ValueError("Expected revision, targets, discard and all pending fields")
    pending = parse_digest({k: payload[k] for k in ("revision", *FIELDS)}
                           | {"summary": ""}, data["revision"])
    targets = payload["targets"]
    discard = payload["discard"]
    if not isinstance(targets, dict) or not isinstance(discard, str):
        raise ValueError("Invalid targets or discard reason")
    if not targets and not discard.strip() and not any(pending.values()):
        raise ValueError("Missing verified destination or discard reason")
    for name, expected in targets.items():
        path = Path(clean(name))
        if path.is_symlink() or not path.is_file() or ".discovery" in path.resolve().parts:
            raise ValueError("Expected a regular destination outside .discovery")
        content = path.read_bytes()
        if not content.strip() or hashlib.sha256(content).hexdigest() != expected:
            raise ValueError("Destination empty or changed. Review again.")
    return pending


def run(args, digest):
    if args.action == "list":
        sessions = [load(p) for p in ROOT.glob("*.json") if re.fullmatch("[a-f0-9]{32}", p.stem)]
        return sorted([{k: d[k] for k in ("id", "goal", "revision", "updated", "status")}
                       for d in sessions], key=lambda x: x["updated"], reverse=True)
    if args.action == "start":
        sid = uuid.uuid4().hex
        return save(ROOT / (sid + ".json"), dict(format="iterative-discovery-v1",
                    id=sid, goal=clean(args.goal), revision=0, notes=[], status="active"))
    if not re.fullmatch("[a-f0-9]{32}", args.id):
        raise ValueError("Invalid session ID")
    path = ROOT / (args.id + ".json")
    data = load(path)
    if args.action == "show":
        return data
    if args.action == "note":
        data["status"] = "active"
        data["notes"].append(dict(kind=args.kind, text=clean(args.text),
                                  time=datetime.now(timezone.utc).isoformat()))
    else:
        if args.action == "settle":
            if data["status"] not in {"active", "distilled"}:
                raise ValueError("Unexpected session status")
            result = verify_settlement(data, digest)
        else:
            result = parse_digest(digest, data["revision"])
            if data["status"] != "active":
                raise ValueError("Already finished")
        if not any(result.values()):
            path.unlink()
            return {"removed": args.id}
        data.update(status="distilled", digest=result, notes=[])
    save(path, data)
    return {k: data[k] for k in ("id", "revision", "status")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    sub.add_parser("start").add_argument("goal")
    for name in ("show", "finish", "settle", "note"):
        command = sub.add_parser(name)
        command.add_argument("id")
    command.add_argument("kind", choices=KINDS)
    command.add_argument("text")
    args = parser.parse_args()
    digest = json.load(sys.stdin) if args.action in {"finish", "settle"} else None
    if args.action == "list" and not ROOT.exists():
        return []
    if args.action == "start" and not ROOT.exists():
        ROOT.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        marker = ROOT / ".gitignore"
        if args.action == "start" and not marker.exists():
            with marker.open("x") as out:
                out.write("*\n")
        return run(args, digest)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (OSError, ValueError, AttributeError, KeyError) as error:
        sys.exit(str(error))
