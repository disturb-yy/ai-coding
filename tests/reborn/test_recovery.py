import argparse
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/reborn/scripts"))
import adapters
import engine as e
import runtime
import workflows
from receipts import InvalidReceipt, ProviderError, normalize, parse_answer

OK = {"status": "passed", "summary": "done", "evidence": ["verified"]}
FAIL = {"status": "failed", "summary": "defect", "evidence": ["missing output"]}
BUILD = {"id": "build", "skill": "reborn-build", "mode": e.WRITE, "goal": "implement"}
TRACE = {"id": "read", "skill": "reborn-trace", "goal": "inspect"}


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        (self.root / "file").write_text("0")
        state = patch.dict(os.environ, REBORN_STATE=tmp.name + "/state")
        state.start()
        self.addCleanup(state.stop)
        self.args = argparse.Namespace(
            batch="one",
            write=True,
            repair=True,
            backend="opencode",
            model=None,
            timeout=5,
            max_tasks=20,
            workflow=None,
        )
        self.calls = []

    def run_queue(self, outputs, orders=None):
        if orders:
            with e.transaction(self.root) as book:
                e.submit(book, "one", orders, True)
        iterator = iter(outputs)

        def execute(job, text, limit, model):
            self.calls.append((Path(job["skill"]).parent.name, job["mode"]))
            result = next(iterator)
            if job["mode"] == e.WRITE:
                (self.root / "file").write_text(str(len(self.calls)))
            if isinstance(result, Exception):
                raise result
            return f"worker-{len(self.calls)}", result, []

        with (
            patch.object(adapters.opencode, "execute", side_effect=execute),
            patch("runtime.time.sleep"),
        ):
            runtime.dispatch(self.root, self.args)
        with e.transaction(self.root) as book:
            return e.status(book, "one", self.root)

    def test_exact_provider_issue(self):
        response = self.run_queue([dict(OK, evidence_note=None), OK], [BUILD])
        self.assertTrue(response["complete"])
        self.assertEqual(
            response["results"]["build"]["normalizations"],
            ["ignored_null_evidence_note"],
        )
        self.assertEqual(len(self.calls), 2)

    def test_reject_ambiguous(self):
        for bad in [
            dict(OK, evidence_note="however"),
            dict(OK, warning=None),
            dict(OK, evidence=[]),
            dict(OK, status=True),
        ]:
            with self.assertRaises(InvalidReceipt):
                normalize(bad)
        with self.assertRaises(InvalidReceipt):
            parse_answer('{"status":"blocked","status":"passed"}')
        self.assertEqual(parse_answer('```JSON\r\n{"a":1}\r\n```'), {"a": 1})

    def test_recover_write_read_only(self):
        status = self.run_queue([InvalidReceipt("truncated"), OK, OK], [BUILD])
        self.assertTrue(status["complete"])
        self.assertEqual(
            self.calls,
            [
                ("reborn-build", e.WRITE),
                ("reborn-review", e.READ),
                ("reborn-review", e.READ),
            ],
        )
        self.assertEqual((self.root / "file").read_text(), "1")

    def test_no_inspection_for_negative(self):
        status = self.run_queue([dict(FAIL, reason="x")], [BUILD])
        self.assertFalse(status["complete"])
        self.assertEqual(
            status["results"]["build"]["failure"], "invalid_negative_receipt"
        )

    def test_repair_round(self):
        status = self.run_queue([OK, FAIL, OK, OK, OK], [BUILD])
        self.assertTrue(status["complete"])
        self.assertEqual(
            [x[0] for x in self.calls],
            [
                "reborn-build",
                "reborn-review",
                "reborn-trace",
                "reborn-build",
                "reborn-review",
            ],
        )

    def test_one_repair_limit(self):
        status = self.run_queue([OK, FAIL, OK, OK, FAIL], [BUILD])
        self.assertFalse(status["complete"])
        self.assertEqual(status["attempts"]["review"], 2)
        self.assertEqual(status["states"]["review"], "failed")

    def test_no_correction_without_permission(self):
        self.args.repair = False
        self.assertFalse(self.run_queue([OK, FAIL], [BUILD])["complete"])
        self.assertEqual(len(self.calls), 2)

    def test_stale_repair_input(self):
        self.args.max_tasks = 3
        self.run_queue([OK, FAIL, OK], [BUILD])
        (self.root / "outside").touch()
        status = self.run_queue([])
        self.assertEqual(status["stale_inputs"], ["build"])
        self.assertFalse(status["complete"])

    def test_stop_if_diagnosis_inconclusive(self):
        status = self.run_queue([OK, FAIL, dict(FAIL, status="blocked")], [BUILD])
        self.assertFalse(status["complete"])
        self.assertEqual(len(self.calls), 3)

    def test_transient_read_limit(self):
        status = self.run_queue([ProviderError(503), ProviderError(503)], [TRACE])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(status["results"]["read"]["failure"], "transient_provider")

    def test_auth_no_retry(self):
        status = self.run_queue([ProviderError(401)], [TRACE])
        self.assertEqual(status["results"]["read"]["failure"], "authentication")

    def test_no_replay_after_write_on_transport_error(self):
        status = self.run_queue([ProviderError(503)], [BUILD])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(status["states"]["build"], "blocked")

    def test_scheduler_route_idempotent(self):
        with patch.object(
            adapters.opencode, "execute", return_value=("id", {"workflow": "fix"}, [])
        ) as call:
            workflows.route(self.root, self.args, "原始目标")
            workflows.route(self.root, self.args, "原始目标")
            self.assertEqual(call.call_count, 1)
            self.assertTrue(call.call_args.kwargs["scheduler"])
            self.assertNotEqual(call.call_args.args[0]["project"], str(self.root))
        with e.transaction(self.root) as book:
            tasks = book["one"]["tasks"]
            self.assertEqual(list(tasks), ["trace", "build", "review"])
            self.assertEqual(tasks["build"]["goal"], "原始目标")

    def test_scheduler_has_no_tools(self):
        for module in [adapters.opencode, adapters.claude]:
            with (
                patch.object(module, "invoke", side_effect=RuntimeError) as call,
                self.assertRaises(RuntimeError),
            ):
                module.execute(
                    {"project": str(self.root), "mode": e.READ},
                    "route",
                    5,
                    None,
                    scheduler=True,
                )
            args = call.call_args.args
            if module == adapters.claude:
                self.assertEqual(args[0][args[0].index("--tools") + 1], "")
            else:
                import json

                perms = json.loads(args[-1]["OPENCODE_CONFIG_CONTENT"])["agent"][
                    "reborn-scheduler"
                ]["permission"]
                self.assertEqual(perms, {"*": "deny"})

    def test_planner_cannot_add_orders_or_grant_write(self):
        self.args.write = False
        for result in [
            {"workflow": "build"},
            {"workflow": "diagnose", "goal": "mutate"},
            {"workflow": "exec"},
        ]:
            with (
                patch.object(
                    adapters.opencode, "execute", return_value=("id", result, [])
                ),
                self.assertRaises(ValueError),
            ):
                workflows.route(self.root, self.args, "read")
        with e.transaction(self.root) as book:
            self.assertFalse(book)

    def test_no_repair_for_new_files(self):
        (self.root / "file").unlink()
        self.assertFalse(self.run_queue([OK, FAIL], [BUILD])["complete"])
        self.assertEqual(len(self.calls), 2)

    def test_no_repair_for_append(self):
        from recovery import schedule_repair

        book = {}
        e.submit(book, "a", [BUILD], True)
        tasks = book["a"]["tasks"]
        for i, reply in enumerate([OK, FAIL]):
            run = e.claim(book, "a", self.root, "host", 60, True)
            if i == 0:
                (self.root / "file").write_text("01")
            t = tasks[run["id"]]
            e.finish(t, run["token"], str(i), reply, self.root, book)
            schedule_repair(book["a"], t)
        self.assertNotIn("repair", book["a"])

    def test_no_further_repair_after_unknown_write(self):
        s = self.run_queue([InvalidReceipt("broken"), OK, FAIL], [BUILD])
        self.assertFalse(s["complete"])
        self.assertIsNone(s["repair"])

    def test_bad_session_cannot_be_inspector(self):
        from receipts import worker_answer

        with self.assertRaises(InvalidReceipt) as raised:
            worker_answer("worker-2", "invalid")
        s = self.run_queue([raised.exception, OK], [BUILD])
        self.assertFalse(s["complete"])
        self.assertEqual(s["results"]["build"]["failure"], "session_reuse")

    def test_ambiguous_failure_not_retried(self):
        from receipts import worker_answer

        with self.assertRaises(InvalidReceipt) as raised:
            worker_answer("w", '{"status":"failed",}')
        s = self.run_queue([raised.exception], [BUILD])
        self.assertFalse(s["complete"])
        self.assertEqual(s["results"]["build"]["failure"], "ambiguous_receipt")
