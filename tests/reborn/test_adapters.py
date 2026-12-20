import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/reborn/scripts"))
import adapters
from adapters import claude, opencode

OK = {"status": "passed", "summary": "ok", "evidence": ["x"]}
JOB = {"project": "/tmp", "mode": "read-only", "skill": __file__}


def text(sid):
    return json.dumps(
        {"type": "text", "sessionID": sid, "part": {"text": json.dumps(OK)}}
    ).encode()


class Adapters(unittest.TestCase):
    def test_selection(self):
        with patch.dict(
            os.environ, {"OPENCODE": "1", "CODEX_THREAD_ID": "x"}, clear=True
        ):
            self.assertEqual(adapters.select(), "opencode")
            os.environ["REBORN_BACKEND"] = "claude"
            self.assertEqual(adapters.select(), "claude")
            self.assertEqual(adapters.select("codex"), "codex")
            os.environ["REBORN_BACKEND"] = "unknown"
            with self.assertRaises(ValueError):
                adapters.select()

    def test_ambiguous(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("shutil.which", return_value="tool"),
            self.assertRaises(ValueError),
        ):
            adapters.select()

    def test_masks_error(self):
        err = {
            "type": "error",
            "error": {"data": {"message": "private", "statusCode": 401}},
        }
        with self.assertRaisesRegex(ValueError, "HTTP 401$") as exc:
            opencode.decode(json.dumps(err).encode(), 1)
        self.assertNotIn("private", str(exc.exception))

    def test_accepts_single_session(self):
        self.assertEqual(opencode.decode(text("native"), 0), ("native", OK, []))
        for data in [b"", text("a") + b"\n" + text("b"), text("")]:
            with self.assertRaises(ValueError):
                opencode.decode(data, 0)

    def test_permissions_and_model(self):
        with patch.object(opencode, "invoke", return_value=(0, text("ok"))) as invoke:
            opencode.execute(JOB, "test", 1, "provider/model")
            cmd, _, _, _, env = invoke.call_args.args
            self.assertIn("provider/model", cmd)
            self.assertNotIn("--auto", cmd)
            perms = json.loads(env["OPENCODE_CONFIG_CONTENT"])["agent"][
                "reborn-reader"
            ]["permission"]
            self.assertEqual(perms["*"], "deny")
            self.assertNotIn("edit", perms)
            self.assertEqual(perms["external_directory"], "deny")

    def test_claude(self):
        event = {"type": "result", "result": json.dumps(OK), "session_id": "s"}
        with patch.object(
            claude, "invoke", return_value=(0, json.dumps(event))
        ) as invoke:
            self.assertEqual(claude.execute(JOB, "test", 1, None), ("s", OK, []))
            cmd = invoke.call_args.args[0]
            self.assertIn("dontAsk", cmd)
            self.assertEqual(cmd[cmd.index("--tools") + 1], "Read,Glob,Grep")
            invoke.return_value = (0, json.dumps(dict(event, is_error=True)))
            with self.assertRaises(ValueError):
                claude.execute(JOB, "test", 1, None)
