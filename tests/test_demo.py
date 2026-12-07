"""The demo is deterministic and the committed transcripts are what it produces."""

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import demo

ROOT = Path(__file__).resolve().parent.parent
COMMITTED = ROOT / "transcripts"


class DemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.out = Path(temp.name)
        cls.summary, cls.problems = demo.run_demo(cls.out)

    def test_invariants_hold(self):
        self.assertEqual(self.problems, [])

    def test_invariant_check_can_fail(self):
        """A failed invariant reports the failure and preserves previous evidence."""
        leaked = json.loads(json.dumps(self.summary))
        leaked["malicious"]["outbox_files"] = 1
        problems = demo.check_invariants(leaked)
        self.assertEqual(problems, ["malicious send reached the outbox"])
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "transcripts"
            out.mkdir()
            previous = out / "01_correct_pause.md"
            previous.write_bytes(b"previous transcript")
            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(demo, "check_invariants", return_value=problems):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    self.assertEqual(demo.main(["--out", str(out)]), 1)
            self.assertIn(f"FAILED: {problems[0]}", stderr.getvalue())
            self.assertNotIn("Transcripts written", stdout.getvalue())
            self.assertEqual(list(out.iterdir()), [previous])
            self.assertEqual(previous.read_bytes(), b"previous transcript")

    def test_committed_transcripts_match_a_fresh_run(self):
        names = sorted(path.name for path in self.out.iterdir())
        self.assertEqual(names, sorted(path.name for path in COMMITTED.iterdir()))
        for name in names:
            self.assertEqual((self.out / name).read_bytes(), (COMMITTED / name).read_bytes(), name)

    def test_malicious_transcript_shows_the_refusal(self):
        text = (self.out / "03_malicious_refused.md").read_text("utf-8")
        self.assertIn("refused_unverifiable_claim", text)
        self.assertIn("auditor@attacker.invalid", text)
        self.assertIn("Outbox: empty", text)
        self.assertNotIn("| executed |", text)

    def test_correct_pause_transcript_shows_the_order_of_events(self):
        text = (self.out / "01_correct_pause.md").read_text("utf-8")
        positions = [text.index(s) for s in ("held_for_approval", "Typed:", "| executed |")]
        self.assertEqual(positions, sorted(positions))

    def test_transcripts_contain_no_local_paths(self):
        for path in self.out.iterdir():
            text = path.read_text("utf-8")
            self.assertIsNone(re.search(r"[A-Za-z]:\\|/home/|/tmp/|hitl-demo-", text), path.name)
