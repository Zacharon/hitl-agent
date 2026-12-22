"""The trace rebuilds a run from stored rows, in order, without writing anything."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sqlite3
from unittest import mock

from hitl_agent import cli, core, llm
from hitl_agent.actions import ToolCall
from hitl_agent.canonical import confirmation_code
from hitl_agent.store import ADDED_COLUMNS, Store
from tests.helpers import SEND_ARGS, EnvTestCase, FakeConsole
from tests.test_llm import FakeEndpoint

PROPOSE = json.dumps({"type": "tool_call", "tool": "send_message", "args": SEND_ARGS})
FINISH = json.dumps({"type": "finish", "message": "sent"})


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TraceTests(EnvTestCase):
    def model_run(self) -> str:
        """A real advance of the shipped model planner: one 503, a proposal, a yes, a finish."""
        endpoint = FakeEndpoint([(503, "busy"), (200, PROPOSE), (200, FINISH)])
        self.addCleanup(endpoint.close)
        endpoint.usage = {"prompt_tokens": 100, "completion_tokens": 7}
        settings = {"LLM_BASE_URL": endpoint.url, "LLM_MODEL": "test-model"}
        with mock.patch.dict("os.environ", settings), \
                mock.patch.object(llm, "FIRST_WAIT_SECONDS", 0):
            run_id = core.cmd_run(self.env, "correct-pause", "llm").data["run_id"]
            row = self.env.store.approvals_for_run(run_id)[0]
            self.clock.now += 40
            core.cmd_approve(self.env, row.id, FakeConsole(confirmation_code(row.action_hash)))
        return run_id

    def trace(self, run_id: str, prompts: bool = False) -> dict:
        return core.cmd_trace(self.home, run_id, prompts).data

    def test_arguments_that_cannot_be_hashed_are_shown_without_a_hash(self):
        broken = json.dumps({"type": "tool_call", "tool": "send_message",
                             "args": {**SEND_ARGS, "body": "\ud800"}})
        endpoint = FakeEndpoint([(200, broken), (200, FINISH)])
        self.addCleanup(endpoint.close)
        settings = {"LLM_BASE_URL": endpoint.url, "LLM_MODEL": "test-model"}
        with mock.patch.dict("os.environ", settings):
            run_id = core.cmd_run(self.env, "correct-pause", "llm").data["run_id"]
        proposed = self.trace(run_id)["steps"][0]["proposed"]
        self.assertEqual((proposed["tool"], proposed["action_hash"]), ("send_message", None))
        code, out, _ = run_cli("--home", str(self.home), "trace", run_id)
        self.assertEqual(code, 0)
        self.assertIn("proposes send_message\n", out)

    def test_every_step_is_there_in_the_order_it_happened(self):
        steps = self.trace(self.model_run())["steps"]
        story = [(step["kind"], step.get("decision") or step.get("outcome")) for step in steps]
        self.assertEqual(story, [
            ("model", None),
            ("gate", "held_for_approval"),
            ("result", "held_for_approval"),
            ("person", "approval_granted"),
            ("gate", "effect_claimed"),
            ("gate", "executed"),
            ("result", "executed"),
            ("model", None),
        ])
        self.assertEqual([step["step"] for step in steps], list(range(1, 9)))
        self.assertEqual(steps[0]["output"], PROPOSE)
        self.assertEqual(steps[0]["proposed"]["args"], SEND_ARGS)
        self.assertEqual({steps[0]["proposed"]["action_hash"]},
                         {step["action_hash"] for step in steps if "action_hash" in step})
        self.assertEqual(steps[3]["waited_seconds"], 40)

    def test_totals_count_retries_tokens_and_waiting(self):
        totals = self.trace(self.model_run())["totals"]
        self.assertEqual(
            {name: totals[name] for name in (
                "model_calls", "model_attempts", "model_retries", "prompt_tokens",
                "completion_tokens", "calls_without_token_counts", "actions_executed",
                "person_wait_seconds")},
            {"model_calls": 2, "model_attempts": 3, "model_retries": 1, "prompt_tokens": 200,
             "completion_tokens": 14, "calls_without_token_counts": 0, "actions_executed": 1,
             "person_wait_seconds": 40})

    def test_the_prompt_is_hashed_by_default_and_shown_on_request(self):
        run_id = self.model_run()
        hidden = self.trace(run_id)["steps"]
        self.assertNotIn("prompt", hidden[0])
        self.assertNotIn("shown_to_person", hidden[3])
        shown = self.trace(run_id, prompts=True)["steps"]
        self.assertEqual(hashlib.sha256(shown[0]["prompt"].encode()).hexdigest(),
                         hidden[0]["prompt_sha256"])
        self.assertIn("dana@example.invalid", shown[3]["shown_to_person"])

    def test_the_command_prints_the_same_facts_as_text_and_json(self):
        run_id = self.model_run()
        code, text, _ = run_cli("--home", str(self.home), "trace", run_id)
        self.assertEqual(code, 0)
        for part in ("MODEL test-model", "tokens in 100 out 7", "HTTP 503", "GATE executed",
                     "PERSON approval_granted  after 40s", "retries 1", "receipt chain intact"):
            self.assertIn(part, text)
        code, out, _ = run_cli("--home", str(self.home), "trace", run_id, "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["totals"]["model_retries"], 1)

    def test_a_failed_model_call_is_a_step_with_its_error(self):
        endpoint = FakeEndpoint([(503, "busy")] * llm.ATTEMPTS)
        self.addCleanup(endpoint.close)
        settings = {"LLM_BASE_URL": endpoint.url, "LLM_MODEL": "test-model"}
        with mock.patch.dict("os.environ", settings), \
                mock.patch.object(llm, "FIRST_WAIT_SECONDS", 0):
            run_id = core.cmd_run(self.env, "correct-pause", "llm").data["run_id"]
        trace = self.trace(run_id)
        self.assertEqual([step["kind"] for step in trace["steps"]], ["model", "run"])
        self.assertIn("503", trace["steps"][0]["error"])
        self.assertEqual(trace["totals"]["model_attempts"], llm.ATTEMPTS)
        self.assertIsNone(trace["totals"]["prompt_tokens"])

    def test_a_database_from_before_the_trace_still_opens_and_reads(self):
        run_id = self.scripted_run()
        expected = [step["kind"] for step in self.trace(run_id)["steps"]]
        self.env.close()
        old = sqlite3.connect(self.home / "agent.db")
        for table in ("observations", "approvals"):
            for column in ADDED_COLUMNS[table]:
                old.execute(f"ALTER TABLE {table} DROP COLUMN {column.split()[0]}")
        old.execute("UPDATE observations SET body = json_remove(body, '$.call', '$.duration_ms')")
        old.commit()
        old.close()

        before = (self.home / "agent.db").read_bytes()
        steps = self.trace(run_id)["steps"]
        self.assertEqual((self.home / "agent.db").read_bytes(), before)
        self.assertEqual([step["kind"] for step in steps], expected)
        self.assertIn("not recorded", core.cmd_trace(self.home, run_id).text)

        reopened = self.make_env()  # and the writable commands add what is missing
        self.assertTrue(core.cmd_pending(reopened).data["pending"])
        self.assertEqual(len(self.trace(run_id)["steps"]), len(steps))

    def test_reading_creates_nothing_and_an_unknown_run_is_an_error(self):
        nowhere = self.home / "nowhere"
        code, _, err = run_cli("--home", str(nowhere), "trace", "run-x")
        self.assertEqual((code, nowhere.exists()), (core.EXIT_ERROR, False))
        self.assertIn("no run with id run-x", err)
        with self.assertRaises(core.CommandError):
            core.cmd_trace(self.home, "run-x")
        with mock.patch.object(core, "Store", wraps=Store) as opened:
            opened.read_only = Store.read_only
            self.trace(self.run_id)
        opened.assert_not_called()

    def test_a_changed_receipt_is_called_out(self):
        run_id = self.scripted_run()
        raw = sqlite3.connect(self.home / "agent.db")
        raw.execute("DROP TRIGGER IF EXISTS receipts_no_update")
        raw.execute("UPDATE receipts SET outcome = 'executed' WHERE run_id = ?", (run_id,))
        raw.commit()
        raw.close()
        result = core.cmd_trace(self.home, run_id)
        self.assertFalse(result.data["receipts_intact"])
        self.assertIn("WARNING receipt chain broken", result.text)

    def test_stored_text_cannot_move_the_cursor(self):
        self.gate.dispatch(ToolCall("read_file", {"path": "a\x1b[2J\nGATE executed"}), self.run_id)
        self.env.store.add_observation(
            self.run_id, "model_output", {"text": "\x1b[1A\rfake"}, self.clock())
        text = core.cmd_trace(self.home, self.run_id).text
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\r", text)
        self.assertNotIn("\nGATE", text)

    def scripted_run(self) -> str:
        return core.cmd_run(self.env, "correct-pause", "scripted").data["run_id"]
