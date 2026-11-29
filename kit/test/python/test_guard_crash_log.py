"""test_guard_crash_log.py - a guard that crashes lets the work through AND keeps the crash (B4)."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "kit", "scripts"))
import parallax_guard as guard  # noqa: E402

ENV_KEYS = ("PARALLAX_ROOT", "KIT_ROOT", "PARALLAX_ENFORCE", "KIT_ENFORCE")


class CrashLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        os.environ["PARALLAX_ROOT"] = self.tmp
        self._fns = (guard.pre_tool, guard.post_tool, guard.read_event)
        guard.read_event = lambda: {"tool_name": "Edit", "session_id": "s-1", "tool_input": {"file_path": "x"}}

    def tearDown(self):
        guard.pre_tool, guard.post_tool, guard.read_event = self._fns
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def crash(self, hook="pre-tool", err=None):
        def boom(_ev, root=None):
            raise err or KeyError("touched_pipeline_files")
        guard.pre_tool = boom
        guard.post_tool = boom
        out, errs = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(errs):
            code = guard.main(["--hook", hook])
        return code, errs.getvalue()

    def log(self):
        with open(os.path.join(self.tmp, guard.CRASH_LOG), encoding="utf-8") as fh:
            return [json.loads(ln) for ln in fh.read().splitlines() if ln.strip()]

    def test_a_crash_lets_the_work_through_says_so_and_is_kept(self):
        code, err = self.crash()
        self.assertEqual(code, 0)
        self.assertIn("the guard crashed (not blocking): KeyError", err)
        self.assertIn(f"kept in {guard.CRASH_LOG}", err)
        [rec] = self.log()
        self.assertEqual((rec["hook"], rec["tool"], rec["session"]), ("pre-tool", "Edit", "s-1"))
        self.assertIn("KeyError", rec["error"])
        self.assertRegex(rec["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertTrue(any("boom" in w for w in rec["where"]), rec["where"])

    def test_every_hook_keeps_its_crashes_and_the_log_keeps_the_newest_atomically(self):
        self.crash("pre-tool")
        self.crash("post-tool", ValueError("bad"))
        self.assertEqual([r["hook"] for r in self.log()], ["pre-tool", "post-tool"])
        keep = guard.CRASH_KEEP
        try:
            guard.CRASH_KEEP = 3
            for i in range(5):
                self.crash(err=RuntimeError(f"n{i}"))
            self.assertEqual([r["error"] for r in self.log()], ["RuntimeError: n2", "RuntimeError: n3", "RuntimeError: n4"])
            # no leftover tmp files after atomic replace
            leftover = [f for f in os.listdir(os.path.join(self.tmp, ".verify")) if f.endswith(".tmp")]
            self.assertEqual(leftover, [])
        finally:
            guard.CRASH_KEEP = keep

    def test_a_log_that_cannot_be_written_is_never_a_second_crash(self):
        with open(os.path.join(self.tmp, ".verify"), "w", encoding="utf-8") as fh:
            fh.write("a file where the folder should be")
        code, err = self.crash()
        self.assertEqual(code, 0)
        self.assertIn("the guard crashed (not blocking)", err)
        self.assertNotIn("kept in", err)

    def test_a_guard_that_does_not_crash_writes_no_log(self):
        guard.read_event = lambda: {"tool_name": "Read", "tool_input": {"file_path": "README.md"}}
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(guard.main(["--hook", "pre-tool"]), 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, guard.CRASH_LOG)))


if __name__ == "__main__":
    unittest.main()
