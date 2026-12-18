import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("session.py").resolve()


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, payload=None, fail=False):
        result = subprocess.run([sys.executable, SCRIPT, *args], cwd=self.root,
                                input=json.dumps(payload), text=True, capture_output=True)
        if fail:
            self.assertNotEqual(result.returncode, 0)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def digest(self, revision, **extra):
        return dict({"revision": revision, "summary": "", "hypotheses": [],
                     "next": [], "candidates": []}, **extra)

    def test_resume_and_distill(self):
        self.assertEqual(self.cli("list"), [])
        self.assertFalse((self.root / ".discovery").exists())
        sid = self.cli("start", "选股")["id"]
        self.cli("note", sid, "hypothesis", "临时猜想")
        self.assertEqual(self.cli("list")[0]["status"], "active")
        digest = self.digest(2, hypotheses=["分红稳定性待验证"] * 2)
        self.cli("finish", sid, payload=digest)
        result = self.cli("show", sid)
        self.assertEqual(result["digest"]["hypotheses"], ["分红稳定性待验证"])
        self.assertNotIn("临时猜想", str(result))
        self.cli("finish", sid, payload=self.digest(3), fail=True)
        receipt = self.cli("note", sid, "feedback", "考虑利润波动")
        self.assertNotIn("digest", receipt)
        resumed = self.cli("show", sid)
        self.assertEqual(resumed["digest"], result["digest"])
        self.assertEqual(resumed["status"], "active")

    def test_reject_stale_or_partial(self):
        sid = self.cli("start", "测试")["id"]
        self.cli("note", sid, "input", "新反馈")
        before = self.cli("show", sid)
        for payload in (self.digest(1), {}, self.digest(2, next="invalid")):
            self.cli("finish", sid, payload=payload, fail=True)
            self.assertEqual(self.cli("show", sid), before)

    def test_parallel(self):
        sid = self.cli("start", "并发")["id"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i: self.cli("note", sid, "input", str(i)), range(8)))
        self.assertEqual(self.cli("show", sid)["revision"], 9)

    def test_cleanup(self):
        sid = self.cli("start", "临时")["id"]
        other = self.cli("start", "保留")
        self.cli("finish", sid, payload=self.digest(1))
        self.assertEqual(self.cli("show", other["id"]), other)
        self.assertEqual(len(self.cli("list")), 1)

    def test_unsafe_paths(self):
        (self.root / ".discovery").symlink_to(self.root)
        self.cli("start", "bad", fail=True)
        self.assertFalse((self.root / ".gitignore").exists())


if __name__ == "__main__":
    unittest.main()
