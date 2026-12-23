"""Kill a real process part way through an approved action, then resume.

The child is stopped by the operating system, so no handler, `finally` or rollback runs.
"""

import json
import subprocess
import sys
from pathlib import Path

from hitl_agent import core
from hitl_agent.canonical import confirmation_code
from hitl_agent.gate import CLAIM_LEASE_SECONDS
from hitl_agent.human import approve_interactive, deny

from . import crash_child
from .crash_child import DONE, LOG, MID_WRITE, POINTS, RECORDED, SEND, WRITE
from .helpers import EnvTestCase, FakeConsole, outbox_files

ROOT = Path(__file__).resolve().parent.parent


class CrashTests(EnvTestCase):
    def make_env(self, **kwargs):
        return super().make_env(registry=crash_child.registry(), **kwargs)

    def approved(self, action, run_id):
        """A run with one approved action that nothing has carried out yet."""
        approval_id = self.advance(action, run_id)["approval_id"]
        self.assertTrue(self.human_approve(approval_id).ok)
        return approval_id

    def advance(self, action, run_id):
        return crash_child.orchestrator(self.env, action).advance(run_id)

    def kill_at(self, point, action, run_id):
        child = subprocess.Popen(
            [sys.executable, "-m", "tests.crash_child", str(self.home), run_id, action, point,
             str(self.clock())],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        try:
            said = child.stdout.readline().strip()
        finally:
            child.kill()
            child.wait(timeout=30)
            child.stdout.close()
        self.assertEqual(said, point)
        self.assertNotEqual(child.returncode, 0)

    def outcomes(self, run_id):
        return [r["outcome"] for r in self.env.store.receipts(run_id)]

    def assert_done_once(self, action, run_id, approval_id):
        self.assertEqual(self.outcomes(run_id).count("executed"), 1)
        self.assertEqual(self.env.store.get_approval(approval_id).status, "consumed")
        results = [o for o in self.env.store.observations(run_id)
                   if o["kind"] == "result" and o["outcome"] == "executed"]
        self.assertEqual(len(results), 1)  # the model is told, once
        if action == "send_message":
            files = [f for f in outbox_files(self.env) if f.stem == approval_id]
            self.assertEqual(len(files), 1)
            self.assertEqual(json.loads(files[0].read_text()), SEND)
            self.assertEqual(len(outbox_files(self.env)), self.sends)
        else:
            path = self.env.sandbox.resolve(WRITE["path"])
            self.assertEqual(path.read_text(), WRITE["content"])
            self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])
        self.assertTrue(core.cmd_verify_receipts(self.env).ok)

    def test_a_kill_at_any_point_ends_with_the_action_done_once(self):
        self.sends = 0
        for action in ("send_message", "write_file"):
            for number, point in enumerate(POINTS):
                with self.subTest(action=action, killed=point):
                    self.env.sandbox.resolve(WRITE["path"]).unlink(missing_ok=True)
                    run_id = f"run-{action}-{number}"
                    self.env.store.create_run(run_id, "correct-pause", "scripted", self.clock())
                    approval_id = self.approved(action, run_id)
                    self.sends += action == "send_message"
                    self.kill_at(point, action, run_id)
                    if point != RECORDED:
                        # The dead process might still be alive, so nothing is touched yet.
                        self.assertEqual(self.advance(action, run_id)["status"], "paused")
                        self.assertNotIn("effect_recovery", self.outcomes(run_id))
                        self.clock.now += CLAIM_LEASE_SECONDS
                    self.assertEqual(self.advance(action, run_id)["status"], "completed")
                    self.assertEqual(self.outcomes(run_id).count("effect_recovery"),
                                     int(point != RECORDED))
                    self.assert_done_once(action, run_id, approval_id)

    def test_a_second_kill_during_recovery_still_ends_with_one(self):
        self.sends = 1
        approval_id = self.approved("send_message", self.run_id)
        self.kill_at(DONE, "send_message", self.run_id)
        self.clock.now += CLAIM_LEASE_SECONDS
        self.kill_at(MID_WRITE, "send_message", self.run_id)
        self.clock.now += CLAIM_LEASE_SECONDS
        self.assertEqual(self.advance("send_message", self.run_id)["status"], "completed")
        self.assert_done_once("send_message", self.run_id, approval_id)

    def interrupted_unknown(self, action):
        approval_id = self.approved(action, self.run_id)
        self.kill_at(DONE, action, self.run_id)
        return approval_id

    def ask_again(self, action, approval_id):
        """Resume after the lease. Checks that a person is asked and nothing is repeated."""
        self.clock.now += CLAIM_LEASE_SECONDS
        state = self.advance(action, self.run_id)
        self.assertEqual(state["status"], "paused")
        self.assertIn("may already have been done", state["reason"])
        self.assertNotEqual(state["approval_id"], approval_id)
        self.assertEqual(self.outcomes(self.run_id)[-2:], ["outcome_unknown", "held_for_approval"])
        self.assertNotIn("executed", self.outcomes(self.run_id))
        return state["approval_id"]

    def test_an_unknown_outcome_is_put_to_the_person_and_a_no_leaves_it_alone(self):
        first = self.interrupted_unknown("append_log")
        second = self.ask_again("append_log", first)
        deny(self.env.store, second, self.clock)
        # The line is there and no receipt says so. The run must not claim that all is well.
        ended = self.advance("append_log", self.run_id)
        self.assertEqual(ended["status"], "stopped")
        self.assertIn(f"stopped_approved_not_done: a person approved append_log ({first})",
                      ended["reason"])
        self.assertEqual(self.env.sandbox.resolve(LOG).read_text().splitlines(), ["one line"])

    def test_the_person_is_warned_and_a_yes_does_it_again(self):
        first = self.interrupted_unknown("append_log")
        second = self.ask_again("append_log", first)
        code = confirmation_code(self.env.store.get_approval(second).action_hash)
        console = FakeConsole(code + "\n")
        self.assertTrue(approve_interactive(self.env.store, second, console, self.clock).ok)
        self.assertIn(f"WARNING: {first}", console.shown)
        self.assertEqual(self.advance("append_log", self.run_id)["status"], "completed")
        self.assertEqual(self.env.sandbox.resolve(LOG).read_text().splitlines(), ["one line"] * 2)

    def test_a_file_changed_by_someone_else_since_is_not_overwritten(self):
        first = self.interrupted_unknown("write_file")
        path = self.env.sandbox.resolve(WRITE["path"])
        path.write_text("someone else's later edit\n")
        self.ask_again("write_file", first)
        self.assertEqual(path.read_text(), "someone else's later edit\n")

    def test_a_waiting_run_keeps_saying_the_outcome_is_unknown(self):
        first = self.interrupted_unknown("append_log")
        self.ask_again("append_log", first)
        again = core.cmd_resume(self.env, self.run_id)
        self.assertEqual(again.data["status"], "paused")
        self.assertIn("may already have been done", again.data["reason"])
