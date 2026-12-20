"""Each adapter starts one new worker and returns its actual session ID."""

import os
import shutil

from . import claude, codex, opencode

BACKENDS = {"codex": codex, "opencode": opencode, "claude": claude}


def select(explicit=None):
    chosen = explicit or os.environ.get("REBORN_BACKEND")
    if chosen:
        if chosen not in BACKENDS:
            raise ValueError("unsupported REBORN_BACKEND")
        return chosen
    if os.environ.get("OPENCODE") or os.environ.get("OPENCODE_CLIENT"):
        return "opencode"
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID"):
        return "codex"
    available = [name for name in BACKENDS if shutil.which(name)]
    if len(available) == 1:
        return available[0]
    raise ValueError("specify --backend codex|opencode|claude; no unambiguous host")
