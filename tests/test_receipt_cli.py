"""Offline CLI checks with fresh, synthetic SQLite fixtures."""
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from hitl_agent import cli, core
from hitl_agent.store import Store


class Home(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "state"
        self.db = self.home / "agent.db"

    def call(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(["--home", str(self.home), *args, "--json"])
        return code, json.loads(output.getvalue())

    def seed(self):
        self.home.mkdir()
        store = Store(self.db)
        try:
            store.insert_receipt(1, None, "human", "send_message", "length=70 digest=demo",
                                 None, None, "approval_granted", "", prompt="x" * 70)
        finally:
            store.close()


class Verify(Home):
    def test_missing(self):
        code, result = self.call("verify-receipts")
        self.assertNotEqual(code, 0)
        self.assertFalse(result["ok"])
        self.assertFalse(self.home.exists())

    def test_legacy(self):
        self.home.mkdir()
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TABLE receipts(id INTEGER PRIMARY KEY)")
        before = self.db.read_bytes()
        code, result = self.call("verify-receipts")
        self.assertNotEqual(code, 0)
        self.assertIn("chain", result["error"])
        self.assertEqual(before, self.db.read_bytes())
        self.assertEqual(list(self.home.iterdir()), [self.db])

    def test_empty(self):
        self.home.mkdir()
        Store(self.db).close()
        before = self.db.read_bytes()
        code, result = self.call("verify-receipts")
        self.assertNotEqual(code, 0)
        self.assertFalse(result["ok"])
        self.assertEqual(before, self.db.read_bytes())

    def test_valid_and_broken(self):
        self.seed()
        before = self.db.read_bytes()
        code, result = self.call("verify-receipts")
        self.assertEqual((code, result["checked"]), (0, 1))
        self.assertEqual(before, self.db.read_bytes())
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            conn.execute("DROP TRIGGER receipts_no_update")
            conn.execute("UPDATE receipts SET detail='changed'")
            conn.commit()
        self.assertEqual(self.call("verify-receipts")[0], core.EXIT_REFUSED)


class Export(Home):
    def test_run_filter_in_both_views(self):
        self.home.mkdir()
        store = Store(self.db)
        try:
            for run in ("first", "second"):
                store.create_run(run, "example", "scripted", 1)
                store.insert_receipt(1, run, "human", "send_message", "demo",
                                     None, None, "approval_granted", "", prompt=run)
        finally:
            store.close()
        for flags in ([], ["--include-prompt"]):
            code, result = self.call("receipts", "--run", "second", *flags)
            self.assertEqual(code, 0)
            self.assertEqual([r["run_id"] for r in result["receipts"]], ["second"])
            self.assertEqual("prompt" in result["receipts"][0], bool(flags))

    def test_default_summary(self):
        self.seed()
        code, result = self.call("receipts")
        self.assertEqual(code, 0)
        row = result["receipts"][0]
        self.assertEqual(row["args_summary"], "length=70 digest=demo")
        self.assertNotIn("prompt", row)
        self.assertNotIn("x" * 70, json.dumps(result))

    def test_opt_in(self):
        self.seed()
        code, result = self.call("receipts", "--include-prompt")
        self.assertEqual(code, 0)
        self.assertEqual(result["receipts"][0]["prompt"], "x" * 70)


class Transition(Home):
    def test_only_matching_status_transitions(self):
        self.home.mkdir()
        store = Store(self.db)
        try:
            store.create_run("run", "example", "scripted", 1)
            store.insert_approval("a", "run", "send_message", {}, "demo", 1, 100)
            self.assertFalse(store.transition("a", (), "expired"))
            self.assertFalse(store.transition("a", ("denied",), "expired"))
            self.assertTrue(store.transition("a", ("denied", "pending"), "expired"))
            self.assertFalse(store.transition("a", ("pending",), "denied"))
            self.assertEqual(store.get_approval("a").status, "expired")
        finally:
            store.close()
