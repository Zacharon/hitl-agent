"""Real processes race to carry out one approved action."""

from __future__ import annotations

import subprocess
import sys
from collections import Counter
from pathlib import Path

from hitl_agent.actions import ToolCall
from hitl_agent.gate import CLAIM_LEASE_SECONDS

from .helpers import SEND_ARGS, EnvTestCase, SimulatedCrash, outbox_files

ROOT = Path(__file__).resolve().parent.parent
PROCESSES = 4


class RaceTests(EnvTestCase):
    def race(self) -> Counter:
        """What each process said, after all of them were let go at the same moment."""
        children = [subprocess.Popen(
            [sys.executable, "-m", "tests.race_child", str(self.home), self.run_id,
             str(self.clock())],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True) for _ in range(PROCESSES)]
        try:
            for child in children:
                self.assertEqual(child.stdout.readline().strip(), "ready")
            for child in children:
                child.stdin.write("go\n")
                child.stdin.flush()
            said = [child.communicate(timeout=60)[0].strip() for child in children]
        finally:
            for child in children:
                child.kill()
                child.wait(timeout=30)
                child.stdin.close()
                child.stdout.close()
        self.assertEqual([child.returncode for child in children], [0] * PROCESSES, said)
        return Counter(said)

    def assert_one_did_it(self, said: Counter, took: str) -> None:
        outcomes = Counter(r["outcome"] for r in self.env.store.receipts(self.run_id))
        self.assertEqual((outcomes[took], outcomes["executed"]), (1, 1), outcomes)
        self.assertEqual(said["executed"], 1, said)
        self.assertLessEqual(set(said), {"executed", "in_progress", "nothing to do"})
        self.assertEqual(len(outbox_files(self.env)), 1)

    def test_only_one_process_takes_an_approved_action(self):
        self.human_approve(self.send().approval_id)
        self.assert_one_did_it(self.race(), "effect_claimed")

    def test_only_one_process_takes_over_an_interrupted_action(self):
        self.human_approve(self.send().approval_id)

        def die(*_):
            raise SimulatedCrash

        self.gate._perform = die
        with self.assertRaises(SimulatedCrash):
            self.gate.dispatch(ToolCall("send_message", dict(SEND_ARGS)), self.run_id)
        self.clock.now += CLAIM_LEASE_SECONDS
        self.assert_one_did_it(self.race(), "effect_recovery")
