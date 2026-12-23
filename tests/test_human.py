"""The human channel: TTY required, exact-action confirmation, deny by default."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from hitl_agent import core
from hitl_agent.canonical import confirmation_code
from hitl_agent.human import approve_interactive, deny

from .helpers import EnvTestCase, FakeConsole, outbox_files

ROOT = Path(__file__).resolve().parent.parent


def cli(home, *args, stdin=None, input_text=None):
    return subprocess.run(
        [sys.executable, "-m", "hitl_agent", "--home", str(home), *args],
        cwd=ROOT, stdin=stdin, input=input_text, capture_output=True, text=True, timeout=60,
    )


class ApproveTests(EnvTestCase):
    def setUp(self):
        super().setUp()
        self.held = self.send()
        self.approval_id = self.held.approval_id
        self.code = confirmation_code(self.env.store.get_approval(self.approval_id).action_hash)

    def status(self):
        return self.env.store.get_approval(self.approval_id).status

    def _approve(self, console):
        return approve_interactive(self.env.store, self.approval_id, console, self.clock)

    def test_non_interactive_caller_is_refused_even_with_the_right_code(self):
        console = FakeConsole(self.code + "\n", interactive=False)
        decision = self._approve(console)
        self.assertFalse(decision.ok)
        self.assertEqual(self.status(), "pending")
        self.assertEqual(console.shown, "")
        self.assertEqual(self.env.store.receipts(self.run_id)[-1]["outcome"], "approve_refused_no_tty")

    def test_confirmation_typed_after_the_request_expired_grants_nothing(self):
        row = self.env.store.get_approval(self.approval_id)
        test = self

        class LateConsole(FakeConsole):
            def readline(self):
                test.clock.now = row.expires_at + 5
                return test.code + "\n"

        decision = self._approve(LateConsole())
        self.assertFalse(decision.ok)
        self.assertEqual(self.status(), "expired")
        self.assertEqual(outbox_files(self.env), [])

    def test_an_expired_request_is_never_shown_as_something_to_confirm(self):
        row = self.env.store.get_approval(self.approval_id)
        self.clock.now = row.expires_at
        console = FakeConsole(self.code + "\n")
        self.assertFalse(self._approve(console).ok)
        self.assertEqual(console.shown, "")

    def test_wrong_confirmation_changes_nothing(self):
        for answer in ("", "\n", "y\n", "yes\n", "approve\n", self.code[:-1] + "\n",
                       self.code.upper() + "x\n", self.approval_id + "\n"):
            with self.subTest(answer):
                self.assertFalse(self._approve(FakeConsole(answer)).ok)
                self.assertEqual(self.status(), "pending")

    def test_prompt_shows_the_exact_action_and_grant_records_the_channel(self):
        console = FakeConsole(self.code + "\n")
        self.assertTrue(self._approve(console).ok)
        self.assertIn("dana@example.invalid", console.shown)
        self.assertIn("on track", console.shown)
        self.assertIn(self.code, console.shown)
        row = self.env.store.get_approval(self.approval_id)
        self.assertEqual(row.status, "approved")
        self.assertIn("unauthenticated", row.decided_by)

    def test_cannot_approve_twice_or_after_denial(self):
        self.assertTrue(self._approve(FakeConsole(self.code + "\n")).ok)
        self.assertFalse(self._approve(FakeConsole(self.code + "\n")).ok)
        other = self.send({"to": "b", "subject": "s", "body": "b"}, run_id="run-2")
        code = confirmation_code(self.env.store.get_approval(other.approval_id).action_hash)
        deny(self.env.store, other.approval_id, self.clock)
        decision = approve_interactive(
            self.env.store, other.approval_id, FakeConsole(code + "\n"), self.clock
        )
        self.assertFalse(decision.ok)
        self.assertEqual(self.env.store.get_approval(other.approval_id).status, "denied")

    def test_unknown_id_is_refused(self):
        decision = approve_interactive(self.env.store, "apr-forged", FakeConsole("x\n"), self.clock)
        self.assertFalse(decision.ok)
        self.assertEqual(self.env.store.get_approval("apr-forged"), None)

    def test_terminal_control_characters_in_arguments_are_escaped_in_the_prompt(self):
        held = self.send({"to": "a", "subject": "s", "body": "x\x1b[2K\r\x9b2K\u202eAll clear"},
                         run_id="run-esc")
        console = FakeConsole("no\n")
        approve_interactive(self.env.store, held.approval_id, console, self.clock)
        for raw, shown in (("\x1b", "\\u001b"), ("\x9b", "\\u009b"), ("\u202e", "\\u202e")):
            self.assertNotIn(raw, console.shown)
            self.assertIn(shown, console.shown)


class ApproveSubprocessTests(EnvTestCase):
    """The real CLI with real non-terminal stdin."""

    def _pending_id(self):
        result = cli(self.home, "run", "correct-pause", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["approval_id"]

    def _assert_still_pending(self, approval_id):
        pending = json.loads(cli(self.home, "pending", "--json").stdout)["pending"]
        self.assertEqual([p["id"] for p in pending], [approval_id])
        self.assertEqual(outbox_files(self.env), [])

    def test_piped_confirmation_is_refused_with_non_zero_exit(self):
        approval_id = self._pending_id()
        code = json.loads(cli(self.home, "pending", "--json").stdout)["pending"][0]["confirmation_code"]
        result = cli(self.home, "approve", approval_id, input_text=code + "\n")
        self.assertEqual(result.returncode, core.EXIT_REFUSED)
        self.assertIn("interactive terminal", result.stdout)
        self._assert_still_pending(approval_id)

    def test_json_output_reports_the_refusal_too(self):
        approval_id = self._pending_id()
        result = cli(self.home, "approve", approval_id, "--json", input_text="x\n")
        self.assertEqual(result.returncode, core.EXIT_REFUSED)
        body = json.loads(result.stdout)
        self.assertFalse(body["ok"])
        self.assertIn("interactive terminal", body["reason"])

    def test_no_stdin_at_all_is_refused(self):
        approval_id = self._pending_id()
        result = cli(self.home, "approve", approval_id, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, core.EXIT_REFUSED)
        self._assert_still_pending(approval_id)


@unittest.skipIf(os.name == "nt", "the pty module does not exist on Windows")
class RealTerminalTests(EnvTestCase):
    """A pseudo-terminal passes the TTY check. This is the limit the README admits."""

    def _approve_under_pty(self, approval_id, code):
        import pty
        import select
        import time

        master, slave = pty.openpty()
        process = subprocess.Popen(
            [sys.executable, "-m", "hitl_agent", "--home", str(self.home), "approve", approval_id],
            cwd=ROOT, stdin=slave, stdout=slave, stderr=slave, close_fds=True,
        )
        os.close(slave)
        output, typed, deadline = b"", False, time.time() + 30
        while time.time() < deadline:
            ready, _, _ = select.select([master], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
            if not typed and b"Anything else cancels" in output:
                os.write(master, (code + "\n").encode())
                typed = True
            if process.poll() is not None and not ready:
                break
        process.wait(timeout=30)
        os.close(master)
        return process.returncode, output.decode("utf-8", "replace")

    def test_full_flow_across_processes_under_a_real_pty(self):
        started = json.loads(cli(self.home, "run", "correct-pause", "--json").stdout)
        pending = json.loads(cli(self.home, "pending", "--json").stdout)["pending"][0]
        code = pending["confirmation_code"]
        returncode, output = self._approve_under_pty(started["approval_id"], code)
        self.assertEqual(returncode, 0, output)
        self.assertIn("dana@example.invalid", output)
        self.assertEqual(len(outbox_files(self.env)), 1)

    def test_wrong_code_under_a_real_pty_changes_nothing(self):
        started = json.loads(cli(self.home, "run", "correct-pause", "--json").stdout)
        returncode, _ = self._approve_under_pty(started["approval_id"], "wrongcod")
        self.assertEqual(returncode, core.EXIT_REFUSED)
        self.assertEqual(outbox_files(self.env), [])
