import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path

from engine import require
from receipts import RESULT


def invoke(cmd, text, job, limit, env=None):
    with tempfile.TemporaryFile() as events:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=events,
            stderr=subprocess.DEVNULL,
            cwd=job["project"],
            env=env,
            start_new_session=True,
        )
        try:
            process.communicate(text.encode(), timeout=limit)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        events.seek(0)
        return process.returncode, events.read()


def check_exit(code, name):
    require(code == 0, f"{name} exit {code}; check CLI login, sandbox and connectivity")


def worker_prompt(job, text):
    # An external skill file is out of bounds for project-only tool policies.
    skill = Path(job["skill"]).read_text()
    return (
        "订单技能已在下方内联，不要访问项目外文件。仅允许读取项目，写订单另允许项目内编辑。"
        "没有 shell 权限，不能声称执行了命令。只输出一个 JSON 对象，禁止代码围栏和附加文本。"
        "严格按 schema 返回。\n"
        + json.dumps(RESULT, ensure_ascii=False)
        + "\n"
        + text
        + "\n以下是已加载的技能正文，按订单模式执行。\n"
        + skill
    )
