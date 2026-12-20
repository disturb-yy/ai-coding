import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[2] / "skills/reborn/scripts"
sys.path.insert(0, str(SCRIPTS))
import engine as e

FIX = {"id": "fix", "skill": "reborn-build", "mode": e.WRITE, "goal": "fix"}
CHECK = {"id": "test", "skill": e.REVIEW, "needs": ["fix"], "goal": "verify"}
TRACE = {"id": "trace", "skill": "reborn-trace", "goal": "why"}
OK = {"status": "passed", "summary": "done", "evidence": ["observed 1"]}


class Runtime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.env = dict(os.environ, REBORN_STATE=str(self.root.parent / "state"))
        self.book = {}
        e.submit(self.book, "a", [FIX, CHECK], True)
        self.tasks = self.book["a"]["tasks"]

    def cli(self, *args, data=None, code=0):
        r = subprocess.run(
            [sys.executable, "-B", SCRIPTS / "runtime.py", *args],
            env=self.env,
            cwd=self.root,
            input=json.dumps(data),
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(r.returncode, code, r.stderr + r.stdout)
        return json.loads(r.stdout if r.stdout else r.stderr)

    def claim(self):
        return e.claim(self.book, "a", self.root, "host", 60, True)

    def report(self, packet, worker="one", result=OK):
        e.finish(
            self.tasks[packet["id"]],
            packet["token"],
            worker,
            result,
            self.root,
            self.book,
        )

    def test_reject_orders(self):
        for rows in (
            [TRACE, TRACE],
            [CHECK],
            [dict(TRACE, needs=["trace"])],
            [dict(TRACE, skill="reborn")],
            [dict(TRACE, mode=e.WRITE)],
            [dict(TRACE, command="bad")],
            [dict(TRACE, skill="missing")],
        ):
            with self.assertRaises(ValueError):
                e.submit(self.book, "bad", rows, True)
            self.assertNotIn("bad", self.book)

    def test_write_guard(self):
        with self.assertRaises(ValueError):
            e.submit(self.book, "w", [FIX, CHECK])
        with self.assertRaises(ValueError):
            e.claim(self.book, "a", self.root, "host", 60)
        self.assertEqual(self.tasks["fix"]["state"], "pending")

    def test_idempotent(self):
        self.claim()
        e.submit(self.book, "a", [FIX, CHECK], True)
        self.assertIsNone(self.claim())
        with self.assertRaises(ValueError):
            e.submit(self.book, "a", [TRACE])

    def test_independent_review_and_drift(self):
        fix = self.claim()
        target = self.root / "out"
        target.write_text("first")
        self.report(fix)
        check = self.claim()
        self.assertEqual(check["payload"]["inputs"]["fix"]["evidence"], OK["evidence"])
        with self.assertRaises(ValueError):
            self.report(check)
        self.report(check, "two")
        self.assertTrue(e.status(self.book, "a", self.root)["complete"])
        target.write_text("second")
        status = e.status(self.book, "a", self.root)
        self.assertFalse(status["complete"])
        self.assertEqual(status["stale_reviews"], ["test"])

    def test_changed_before_review(self):
        ticket = self.claim()
        (self.root / "implemented").touch()
        self.report(ticket)
        (self.root / "new").touch()
        with self.assertRaises(ValueError):
            self.claim()

    def test_read_only_drift(self):
        ticket = self.claim()
        (self.root / "implemented").touch()
        self.report(ticket)
        check = self.claim()
        (self.root / "changed").touch()
        self.report(check, "reviewer")
        self.assertEqual(self.tasks["test"]["state"], "blocked")

    def test_evidence_and_retry(self):
        p = self.claim()
        with self.assertRaises(ValueError):
            self.report(p, result=dict(OK, evidence=[]))
        self.report(p, result=dict(OK, status="failed"))
        self.assertIsNone(self.claim())
        e.retry(self.tasks["fix"], "input corrected")
        other = self.claim()
        with self.assertRaises(ValueError):
            self.report(p)
        self.report(other, "new")

    def test_lease(self):
        p = self.claim()
        t = self.tasks["fix"]
        with self.assertRaises(ValueError):
            e.retry(t, "still running")
        with patch("engine.time.time", return_value=t["active"]["deadline"] + 1):
            e.retry(t, "stopped and reconciled")
        self.assertNotEqual(p["token"], self.claim()["token"])

    def test_process_race_and_resume(self):
        self.cli("submit", "r", data=[TRACE])
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            claims = list(pool.map(lambda _: self.cli("claim", "r"), range(4)))
        (ticket,) = [x for x in claims if "token" in x]
        args = [
            "report",
            "r",
            "trace",
            "--token",
            ticket["token"],
            "--worker",
            "native",
        ]
        self.assertTrue(self.cli(*args, data=OK)["complete"])
        self.cli(*args, data=OK, code=1)

    def test_writer_exclusion(self):
        e.submit(self.book, "b", [TRACE, dict(TRACE, id="two")])
        for _ in range(2):
            self.assertTrue(e.claim(self.book, "b", self.root, "host", 60))
        self.assertIsNone(self.claim())

    def test_cli_unavailable(self):
        self.cli("submit", "m", data=[TRACE])
        self.env["PATH"] = ""
        answer = self.cli("run", "m", "--backend", "codex", code=2)
        self.assertEqual(answer["states"]["trace"], "blocked")
        self.assertFalse(answer["complete"])

    def test_registry_pinning(self):
        with patch("engine.registry", return_value={}), self.assertRaises(ValueError):
            self.claim()

    def test_auto_review(self):
        e.submit(
            self.book,
            "auto",
            [{"skill": "reborn-build", "mode": e.WRITE, "goal": "fix"}],
            True,
        )
        tasks = self.book["auto"]["tasks"]
        self.assertEqual(tasks["review"]["needs"], ["T01"])
        self.assertEqual(tasks["review"]["mode"], e.READ)
        self.assertEqual(tasks["review"]["skill"], e.REVIEW)

    def test_review_gets_file_changes_without_git(self):
        old = self.root / "old"
        old.write_text("first")
        removed = self.root / "gone"
        removed.touch()
        ticket = self.claim()
        removed.unlink()
        old.write_text("other")
        (self.root / "new").touch()
        self.report(ticket)
        check = self.claim()
        changes = check["payload"]["inputs"]["fix"]["runtime_changes"][0]
        self.assertEqual(changes["modified"]["paths"], ["old"])
        self.assertEqual(changes["added"]["paths"], ["new"])
        self.assertEqual(changes["deleted"]["paths"], ["gone"])
        self.assertNotIn("manifest", self.tasks["fix"]["history"][0])

    def test_two_isolated_writers(self):
        def git(*args):
            subprocess.run(
                ["git", "-C", self.root, *args], capture_output=True, check=True
            )

        git("init")
        (self.root / "f").write_text("base")
        git("add", "f")
        git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "base",
        )
        self.cli("isolate", str(self.root / "bad"), code=1)
        first, second = [self.root.parent / name for name in ("alpha", "beta")]
        self.cli("isolate", str(first))
        self.cli("isolate", str(first), code=1)
        self.cli("isolate", str(second))
        for folder in (first, second):
            self.cli("--root", str(folder), "submit", "work", "--write", data=[FIX])
            claim = self.cli("--root", str(folder), "claim", "work", "--write")
            self.assertEqual(claim["task"], "fix")
            (folder / "f").write_text(folder.name)
        self.assertEqual(
            [(p / "f").read_text() for p in (first, second, self.root)],
            ["alpha", "beta", "base"],
        )
        (self.root / "f").write_text("dirty")
        self.cli("isolate", str(self.root.parent / "third"), code=1)
