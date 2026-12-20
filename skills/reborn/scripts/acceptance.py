"""Declarative checks. Orders cannot supply shell commands or URLs."""

import hashlib
import json
import stat
from pathlib import PurePosixPath

TEXT_LIMIT = 4 * 1024 * 1024
EXCLUDED = {".git", ".venv", "node_modules", "__pycache__"}


def validate(checks):
    if not isinstance(checks, list) or len(checks) > 64:
        raise ValueError("checks must be a list of up to 64 predicates")
    for c in checks:
        if not isinstance(c, dict) or not isinstance(c.get("path"), str):
            raise TypeError("missing check path")
        name = c["path"]
        path = PurePosixPath(name)
        if (
            not path.parts
            or path.is_absolute()
            or str(path) != name
            or len(name) > 1024
            or any(x in EXCLUDED or x == ".." for x in path.parts)
            or "\x00" in name
        ):
            raise ValueError("unsafe check path")
        op = c.get("op")
        if op in ("exists", "nonempty", "absent", "python_syntax"):
            keys = {"op", "path"}
        elif op in ("contains", "equals", "sha256", "json_equals"):
            keys = {"op", "path", "value"}
            if op == "json_equals":
                keys.add("keys")
                if not isinstance(c.get("keys"), list) or not all(
                    type(x) in (int, str) for x in c["keys"]
                ):
                    raise ValueError("invalid JSON key path")
            elif not isinstance(c.get("value"), str) or (
                op != "equals" and not c["value"]
            ):
                raise ValueError("invalid expected value")
        else:
            raise ValueError("unknown acceptance predicate")
        if set(c) != keys:
            raise ValueError("invalid check fields")


def matches(root, c):
    op = c["op"]
    p = root
    for part in PurePosixPath(c["path"]).parts:
        p = p / part
        try:
            info = p.lstat()
        except FileNotFoundError:
            return op == "absent"
        if stat.S_ISLNK(info.st_mode):
            return False
    if not stat.S_ISREG(info.st_mode) or op == "absent":
        return False
    if op == "exists":
        return True
    if op == "nonempty":
        return info.st_size > 0
    if op == "sha256":
        with p.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == c["value"]
    if info.st_size > TEXT_LIMIT:
        return False
    text = p.read_bytes().decode("utf-8")
    if op == "contains":
        return c["value"] in text
    if op == "equals":
        return text == c["value"]
    if op == "python_syntax":
        compile(text, c["path"], "exec", dont_inherit=True)
        return True
    value = json.loads(text)
    for key in c["keys"]:
        if not isinstance(value, (list, dict)):
            return False
        value = value[key]
    return json.dumps(value, sort_keys=True) == json.dumps(c["value"], sort_keys=True)


def evaluate(root, checks):
    validate(checks)
    results = []
    for c in checks:
        try:
            ok = matches(root, c)
        except (
            OSError,
            ValueError,
            SyntaxError,
            TypeError,
            LookupError,
            RecursionError,
            OverflowError,
        ):
            ok = False
        results.append({"op": c["op"], "path": c["path"], "passed": ok})
    return results
