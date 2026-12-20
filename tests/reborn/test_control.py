import argparse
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
import acceptance
import catalog
import engine as e
import isolation
import ledger
import operations
import runtime
import telemetry
from adapters import opencode

FIX = {
    "id": "edit",
    "skill": "reborn-build",
    "mode": e.WRITE,
    "goal": "create missing.txt",
}
TRACE = {"id": "trace", "skill": "reborn-trace", "goal": "why"}
OK = {"status": "passed", "summary": "ok", "evidence": ["ok"]}


class Control(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "repo"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, REBORN_STATE=str(self.home / "state")))

    def cli(self, *args, data=None):
        r = subprocess.run(
            [sys.executable, "-B", SCRIPTS / "runtime.py", *args],
            cwd=self.root,
            input=json.dumps(data),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def attempt(self, book, root, worker, path=None):
        p = e.claim(book, "a", root, "host", 60, True)
        if path:
            (root / path).write_text("ok")
        e.finish(book["a"]["tasks"][p["id"]], p["token"], worker, OK.copy(), root, book)

    def test_build_requires_write(self):
        with self.assertRaises(ValueError):
            e.submit({}, "a", [dict(FIX, mode=e.READ)])

    def test_drift_before_review(self):
        book = {}
        e.submit(book, "a", [FIX], True)
        self.attempt(book, self.root, "one", "missing.txt")
        (self.root / "missing.txt").unlink()
        view = operations.brief(book, self.root)["batches"]["a"]
        self.assertEqual(view["ready"], [])
        self.assertEqual(view["stale_inputs"], ["review"])

    def test_usage(self):
        job = {}
        items = [
            {
                "type": "step_finish",
                "part": {"tokens": {"input": 11, "output": 3}, "cost": 0.1},
            },
            {"type": "step_finish", "part": {"tokens": {"input": 1, "output": 4}}},
            {"type": "text", "sessionID": "a", "part": {"text": json.dumps(OK)}},
        ]
        opencode.decode("\n".join(map(json.dumps, items)), 0, job)
        self.assertEqual(job["_usage"], {"input": 12, "output": 7, "usd": None})

    def test_false_positive(self):
        for checks, path in [
            ([], None),
            ([{"op": "nonempty", "path": "missing.txt"}], "other"),
        ]:
            book = {}
            e.submit(book, "a", [dict(FIX, checks=checks)], True)
            self.attempt(book, self.root, "one", path)
            s = e.status(book, "a", self.root)
            self.assertFalse(s["complete"])
            self.assertEqual(s["results"]["edit"]["failure"], "acceptance")
            self.assertFalse(s["ready"])

    def test_predicates(self):
        (self.root / "x").write_text('{"v":[1]}')
        (self.root / "link").symlink_to(self.root / "x")
        checks = [
            {"op": "json_equals", "keys": ["v", 0], "path": "x", "value": 1},
            {"op": "python_syntax", "path": "x"},
            {"op": "exists", "path": "link"},
        ]
        self.assertEqual(
            [c["passed"] for c in acceptance.evaluate(self.root, checks)],
            [True, True, False],
        )
        for op, path in [("exec", "x"), ("exists", "../x"), ("exists", "/etc/passwd")]:
            with self.assertRaises(ValueError):
                acceptance.validate([{"op": op, "path": path}])

    def test_revise(self):
        book = {}
        e.submit(book, "a", [FIX, TRACE], True)
        self.attempt(book, self.root, "one", "missing.txt")
        self.attempt(book, self.root, "two")
        change = {
            "revision": 1,
            "reason": "change goal",
            "replace": [dict(TRACE, goal="new goal")],
            "add": [dict(TRACE, id="more", needs=["trace"])],
        }
        operations.revise(book, "a", change, False)
        self.assertTrue(e.used_worker(book, "two"))
        self.assertEqual(book["a"]["tasks"]["edit"]["state"], "passed")
        self.assertEqual(book["a"]["tasks"]["trace"]["state"], "pending")
        for p in [
            change,
            {"revision": 2, "cancel": ["trace"]},
            {"revision": 2, "replace": [FIX]},
        ]:
            with self.assertRaises(ValueError):
                operations.revise(book, "a", dict(p, reason="update"), True)

    def test_events_and_restore(self):
        first = self.cli("submit", "a", data=[TRACE])
        self.assertGreater(first["cursor"], 0)
        self.cli(
            "revise",
            "a",
            data={
                "revision": 1,
                "reason": "new",
                "cancel": ["trace"],
                "add": [dict(TRACE, id="different")],
            },
        )
        directory = ledger.location(self.root)
        (directory / "orders.json").write_text("broken")
        s = self.cli("brief")["batches"]["a"]
        self.assertEqual(s["ready"], ["different"])
        events = self.cli("events", "a", "--since", str(first["cursor"]))
        self.assertEqual(events["cursor"], s["cursor"])
        self.assertEqual(events["events"][0]["event"], "batch.revised")
        self.assertEqual(
            json.loads((directory / "orders.json").read_text()),
            json.loads((directory / "checkpoint.json").read_text()),
        )

    def test_catalog(self):
        d = self.home / "aux"
        (d / "agents").mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: aux\n---\n")
        (d / "agents/reborn.json").write_text(
            json.dumps({"workflows": {"custom": []}, "permission": e.WRITE})
        )
        with patch.object(catalog, "SKILLS", self.home):
            meta = catalog.registry()
            self.assertEqual(meta["aux"]["modes"], [e.READ])
            self.assertEqual(catalog.chains(meta)["custom"], ("aux",))

    def test_loop(self):
        self.cli("submit", "a", "--write", data=[FIX])
        path = self.home / "models"
        path.write_text('{"reborn-build":"first","reborn-review":"second"}')
        args = argparse.Namespace(
            batch="a",
            cycles=3,
            interval=0,
            backend="opencode",
            model=None,
            models=path,
            max_tasks=1,
            write=True,
            repair=False,
            timeout=60,
            follow=False,
        )

        def execute(job, text, limit, model):
            if model == "first":
                (self.root / "missing.txt").write_text("ok")
            telemetry.observe(job, {"input_tokens": 10, "output_tokens": 2}, 0.002)
            return model, OK.copy(), []

        with (
            patch.object(opencode, "execute", execute),
            patch.object(runtime.adapters, "select", return_value="opencode"),
        ):
            self.assertEqual(runtime.loop(self.root, args), "complete")
        metrics = self.cli("metrics")["workers"]
        self.assertEqual([g["requested_model"] for g in metrics], ["first", "second"])
        self.assertEqual(metrics[1]["cost_usd"], 0.002)
        (self.root / "missing.txt").unlink()
        self.assertEqual(runtime.loop(self.root, args), "stale")

    def test_integrate(self):
        git = isolation.git
        git(self.root, "init", "-q")
        git(
            self.root,
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "--allow-empty",
            "-m",
            "initial",
        )
        sources = []
        for i, name in enumerate(["a", "b", "a"]):
            src = self.home / str(i)
            isolation.isolate(self.root, src)
            with e.transaction(src) as book:
                e.submit(
                    book,
                    "a",
                    [dict(FIX, checks=[{"op": "exists", "path": name}])],
                    True,
                )
                self.attempt(book, src, "first", name)
                self.attempt(book, src, "second")
            sources.append((src, "a"))
        dest = self.home / "dest"
        args = argparse.Namespace(
            destination=dest,
            source=sources,
            batch="a",
            write=True,
            checks=None,
            goal="review both",
        )
        with self.assertRaisesRegex(ValueError, "overlapping"):
            isolation.integrate(self.root, args)
        self.assertFalse(dest.exists())
        args.source = sources[:2]
        self.assertFalse(isolation.integrate(self.root, args)["complete"])
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        with e.transaction(dest) as book:
            self.attempt(book, dest, "third")
            self.assertTrue(e.status(book, "a", dest)["complete"])
            (dest / "a").unlink()
            self.assertEqual(e.status(book, "a", dest)["unmet"], ["review"])
