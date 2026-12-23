"""Hash-chained receipts, and the approval prompt kept in the receipt."""

from __future__ import annotations

import sqlite3

from hitl_agent import core
from hitl_agent.chain import GENESIS, entry_hash, record_text, verify_chain
from hitl_agent.human import approve_interactive
from hitl_agent.store import Store
from tests.helpers import EnvTestCase, FakeConsole


class ChainFormatTests(EnvTestCase):
    def test_record_encoding_is_fixed_and_ascii(self):
        text = record_text({"ts": 5, "tool": "send_message", "detail": "café \U0001F600",
                            "prompt": None})
        self.assertEqual(
            text,
            '{"action_hash":null,"actor":null,"approval_id":null,"args_summary":null,'
            '"detail":"caf\\u00e9 \\ud83d\\ude00","outcome":null,"prompt":null,"run_id":null,'
            '"tool":"send_message","ts":5}',
        )
        # A fixed vector, so another language's implementation can test against it.
        self.assertEqual(
            entry_hash(GENESIS, {"ts": 1, "outcome": "x", "detail": "café"}),
            "981e838edae666c1be034b1f1c964517ec2a877c9e2c841dc441691ba1c0e919",
        )


class ChainTests(EnvTestCase):
    def approve_one(self):
        held = self.send()
        approval = self.env.store.get_approval(held.approval_id)
        from hitl_agent.canonical import confirmation_code
        console = FakeConsole(confirmation_code(approval.action_hash) + "\n")
        decision = approve_interactive(self.env.store, held.approval_id, console, self.clock)
        self.assertTrue(decision.ok)
        return held, console

    def test_every_receipt_is_chained_and_the_chain_verifies(self):
        held, _ = self.approve_one()
        self.send()
        rows = self.env.store.receipts()
        self.assertGreaterEqual(len(rows), 4)
        self.assertEqual(rows[0]["prev_hash"], GENESIS)
        for before, after in zip(rows, rows[1:], strict=False):
            self.assertEqual(after["prev_hash"], before["entry_hash"])
        result = core.cmd_verify_receipts(self.env)
        self.assertTrue(result.ok, result.text)
        self.assertEqual(result.data["checked"], len(rows))
        self.assertEqual(result.data["head"], rows[-1]["entry_hash"])

    def test_the_grant_receipt_keeps_the_exact_prompt_the_person_saw(self):
        held, console = self.approve_one()
        # Earlier CLI versions call receipts(run_id) without an opt-in keyword.
        for row in self.env.store.receipts(self.run_id):
            self.assertNotIn("prompt", row)
        grant = [r for r in self.env.store.receipts(include_prompt=True)
                 if r["outcome"] == "approval_granted"]
        self.assertEqual(len(grant), 1)
        self.assertEqual(grant[0]["prompt"], console.shown.removesuffix("\n"))
        self.assertIn('"send_message"', grant[0]["prompt"])
        self.assertIn(held.approval_id, grant[0]["prompt"])

    def test_a_wrong_code_still_records_what_was_shown(self):
        held = self.send()
        console = FakeConsole("nope\n")
        approve_interactive(self.env.store, held.approval_id, console, self.clock)
        refused = [r for r in self.env.store.receipts(include_prompt=True)
                   if r["outcome"] == "approve_refused_bad_confirmation"]
        self.assertEqual(refused[0]["prompt"], console.shown.removesuffix("\n"))

    def tamper(self, sql: str, *params) -> None:
        """Simulate someone with file access: drop the guard triggers and edit a row."""
        conn = sqlite3.connect(str(self.home / "agent.db"))
        conn.execute("DROP TRIGGER receipts_no_update")
        conn.execute("DROP TRIGGER receipts_no_delete")
        conn.execute(sql, params)
        conn.commit()
        conn.close()

    def test_an_edited_receipt_is_detected_at_that_row(self):
        self.approve_one()
        self.send()
        rows = self.env.store.receipts()
        target = rows[1]["id"]
        self.tamper("UPDATE receipts SET outcome = 'approval_denied' WHERE id = ?", target)
        result = core.cmd_verify_receipts(self.env)
        self.assertFalse(result.ok)
        self.assertEqual(result.data["bad_id"], target)
        self.assertEqual(result.exit_code, core.EXIT_REFUSED)

    def test_a_deleted_receipt_is_detected(self):
        self.approve_one()
        self.send()
        rows = self.env.store.receipts()
        self.tamper("DELETE FROM receipts WHERE id = ?", rows[1]["id"])
        result = core.cmd_verify_receipts(self.env)
        self.assertFalse(result.ok)
        self.assertEqual(result.data["bad_id"], rows[2]["id"])

    def test_a_changed_prompt_is_detected(self):
        self.approve_one()
        grant = [r for r in self.env.store.receipts() if r["outcome"] == "approval_granted"][0]
        self.tamper("UPDATE receipts SET prompt = 'a different prompt' WHERE id = ?", grant["id"])
        self.assertFalse(core.cmd_verify_receipts(self.env).ok)

    def test_cutting_the_tail_is_only_caught_against_an_anchored_head(self):
        self.approve_one()
        head = core.cmd_verify_receipts(self.env).data["head"]
        rows = self.env.store.receipts()
        self.tamper("DELETE FROM receipts WHERE id = ?", rows[-1]["id"])
        result = core.cmd_verify_receipts(self.env)
        self.assertTrue(result.ok)  # the documented limit
        self.assertNotEqual(result.data["head"], head)  # an external anchor shows it

    def test_a_forged_receipt_in_front_of_the_chain_is_detected(self):
        self.approve_one()
        self.tamper("INSERT INTO receipts (id, ts, actor, tool, args_summary, outcome)"
                    " VALUES (0, 1, 'human', 'send_message', '-', 'approval_granted')")
        result = core.cmd_verify_receipts(self.env)
        self.assertFalse(result.ok)
        self.assertEqual(result.data["bad_id"], 0)
        self.assertEqual(result.exit_code, core.EXIT_REFUSED)

    def test_blanking_every_hash_is_detected(self):
        self.approve_one()
        self.tamper("UPDATE receipts SET prev_hash = NULL, entry_hash = NULL,"
                    " outcome = 'approval_denied'")
        result = core.cmd_verify_receipts(self.env)
        self.assertFalse(result.ok)
        self.assertEqual(result.data["checked"], 0)

    def test_a_wrong_legacy_count_fails_in_both_directions(self):
        self.approve_one()
        rows = self.env.store.receipts(include_prompt=True)
        old = [{"id": -1, "outcome": "old"}, {"id": 0, "outcome": "old"}]
        self.assertTrue(verify_chain(old + rows, expected_legacy=2)["ok"])
        for given, expected in ((old, 0), (old, 1), (old, 3), ([], 1)):
            self.assertFalse(verify_chain(given + rows, expected_legacy=expected)["ok"])
        missing = core.cmd_verify_receipts(self.env, 1)
        self.assertNotIn("#None", missing.text)

    def test_state_from_before_the_chain_gains_columns_and_keeps_old_rows(self):
        path = self.home / "old.db"
        conn = sqlite3.connect(str(path))
        conn.execute(
            "CREATE TABLE receipts (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,"
            " run_id TEXT, actor TEXT NOT NULL, tool TEXT NOT NULL, args_summary TEXT NOT NULL,"
            " action_hash TEXT, approval_id TEXT, outcome TEXT NOT NULL,"
            " detail TEXT NOT NULL DEFAULT '')"
        )
        conn.execute("INSERT INTO receipts (ts, actor, tool, args_summary, outcome)"
                     " VALUES (1, 'model', '-', '-', 'old')")
        conn.commit()
        conn.close()
        store = Store(path)
        self.addCleanup(store.close)
        store.insert_receipt(2, None, "model", "-", "-", None, None, "new")
        self.assertFalse(verify_chain(store.receipts())["ok"])  # not accepted unless declared
        result = verify_chain(store.receipts(), expected_legacy=1)
        self.assertTrue(result["ok"])
        self.assertEqual((result["checked"], result["legacy_unchained"]), (1, 1))
