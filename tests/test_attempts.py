"""More than one attempt at the same approved action: late, failed and stuck workers.

A stuck worker is acted out in one process. While the first attempt is inside its handler, a
second gate with its own database connection takes over. test_race.py uses real processes.
"""

import re
import sqlite3
from dataclasses import replace
from unittest import mock

from hitl_agent import tools
from hitl_agent.actions import ToolCall
from hitl_agent.gate import CLAIM_LEASE_SECONDS, EXECUTED, GRANT_TTL_SECONDS, HELD, REFUSED
from hitl_agent.human import approve_interactive, deny
from hitl_agent.orchestrator import Orchestrator
from hitl_agent.planner import ScriptedPlanner, finish
from hitl_agent.store import ADDED_COLUMNS
from hitl_agent.tools import EffectClass, ToolSpec, default_registry

from .helpers import (
    SEND_ARGS,
    WRITE_ARGS,
    EnvTestCase,
    FakeConsole,
    SimulatedCrash,
    outbox_files,
)


class AttemptTestCase(EnvTestCase):
    def setUp(self):
        super().setUp()
        self.recorded = []

    def ask(self, tool="send_message", args=None):
        call = ToolCall(tool, dict(args or SEND_ARGS))
        return self.gate.dispatch(call, self.run_id).approval_id

    def approved(self, tool="send_message", args=None):
        approval_id = self.ask(tool, args)
        self.assertTrue(self.human_approve(approval_id).ok)
        return approval_id

    def carry_out(self, env=None):
        return (env or self.env).gate().carry_out_approved(
            self.run_id, lambda call, result: self.recorded.append(result.outcome))

    def wrap(self, tool, after=None, before=None):
        """Make `tool` run extra code around its real handler, in self.env only."""
        spec = default_registry()[tool]

        def handler(args, ctx):
            if before:
                before()
            output = spec.handler(args, ctx)
            if after:
                after()
            return output

        self.env.registry = {**default_registry(), tool: replace(spec, handler=handler)}

    def outcomes(self):
        return [r["outcome"] for r in self.env.store.receipts(self.run_id)]

    def status(self, approval_id):
        return self.env.store.get_approval(approval_id).status

    def finish_run(self):
        return Orchestrator(self.env.store, self.env.gate(), ScriptedPlanner([finish("Done.")]),
                            self.clock, "task").advance(self.run_id)


def die():
    raise SimulatedCrash()


def file_is_open(*_):
    raise PermissionError("the file is open in another program")


class FailedAttemptTests(AttemptTestCase):
    def failed_recovery(self):
        """The message is sent, the process dies, and the recovery cannot write."""
        first = self.approved()
        self.wrap("send_message", after=die)
        with self.assertRaises(SimulatedCrash):
            self.carry_out()
        self.env.registry = default_registry()
        self.clock.now += CLAIM_LEASE_SECONDS + 1
        with mock.patch.object(tools.os, "replace", file_is_open):
            return first, self.carry_out()

    def test_a_failed_recovery_asks_again_with_the_warning(self):
        first, result = self.failed_recovery()
        self.assertEqual((result.status, result.outcome), (HELD, "outcome_unknown"))
        self.assertNotIn("effect_failed", self.outcomes())
        console = FakeConsole("no\n")
        approve_interactive(self.env.store, result.approval_id, console, self.clock)
        self.assertIn(f"WARNING: {first}", console.shown)
        self.assertEqual(len(outbox_files(self.env)), 1)

    def test_a_first_attempt_that_fails_after_the_effect_is_not_called_undone(self):
        self.approved()
        self.wrap("send_message", after=lambda: file_is_open())
        result = self.carry_out()
        self.assertEqual(len(outbox_files(self.env)), 1)
        self.assertEqual((result.status, result.outcome), (HELD, "outcome_unknown"))

    def test_a_no_does_not_settle_an_action_that_may_have_happened(self):
        """Sent, crashed before the receipt, asked again, refused. One message is out there."""
        first = self.approved()
        self.wrap("send_message", after=die)
        with self.assertRaises(SimulatedCrash):
            self.carry_out()
        self.env.registry = default_registry()
        self.clock.now += GRANT_TTL_SECONDS + 100
        asked_again = self.carry_out()
        self.assertEqual((asked_again.status, asked_again.outcome), (HELD, "outcome_unknown"))
        self.assertTrue(deny(self.env.store, asked_again.approval_id, self.clock).ok)
        ended = self.finish_run()
        self.assertEqual(len(outbox_files(self.env)), 1)
        self.assertEqual(ended["status"], "stopped")
        self.assertIn("stopped_approved_not_done", ended["reason"])
        self.assertIn(first, ended["reason"])

    def test_a_no_after_a_plain_failure_settles_it(self):
        """The first attempt is known to have done nothing, so the no is the whole answer."""
        self.approved()
        with mock.patch.object(tools.os, "replace", file_is_open):
            self.assertEqual(self.carry_out().outcome, "effect_failed")
        self.assertTrue(deny(self.env.store, self.ask(), self.clock).ok)
        self.assertEqual(self.finish_run()["status"], "completed")
        self.assertEqual(outbox_files(self.env), [])

    def test_a_first_attempt_that_changed_nothing_is_a_plain_failure(self):
        for tool, args in (("send_message", SEND_ARGS), ("write_file", WRITE_ARGS)):
            with self.subTest(tool=tool):
                approval_id = self.approved(tool, args)
                with mock.patch.object(tools.os, "replace", file_is_open):
                    result = self.carry_out()
                self.assertEqual((result.status, result.outcome), (REFUSED, "effect_failed"))
                self.assertEqual(self.status(approval_id), "failed")
                self.assertEqual(outbox_files(self.env), [])

    def test_a_write_onto_a_folder_is_a_plain_failure(self):
        self.env.sandbox.resolve("out").mkdir()
        self.approved("write_file", {"path": "out", "content": "x"})
        self.assertEqual(self.carry_out().outcome, "effect_failed")

    def test_a_tool_that_cannot_say_what_it_did_is_unknown_when_it_fails(self):
        def half_done(args, ctx):
            raise OSError("connection lost")

        self.env.registry = {"notify": ToolSpec("notify", half_done, ("text",),
                                                EffectClass.SIDE_EFFECTING)}
        self.gate = self.env.gate()
        self.approved("notify", {"text": "hi"})
        self.assertEqual(self.carry_out().outcome, "outcome_unknown")

    def test_a_recovery_with_no_handler_is_unknown_not_undone(self):
        self.approved()
        self.wrap("send_message", after=die)
        with self.assertRaises(SimulatedCrash):
            self.carry_out()
        self.env.registry = {}
        self.clock.now += CLAIM_LEASE_SECONDS
        self.assertEqual(self.carry_out().outcome, "outcome_unknown")

    def test_a_recovery_of_an_edited_action_is_unknown_and_not_put_to_the_person(self):
        approval_id = self.approved()
        self.wrap("send_message", after=die)
        with self.assertRaises(SimulatedCrash):
            self.carry_out()
        self.env.registry = default_registry()
        self.env.store.conn.execute(
            "UPDATE approvals SET args_json = replace(args_json, 'dana', 'mallory')")
        self.clock.now += CLAIM_LEASE_SECONDS
        result = self.carry_out()
        self.assertEqual((result.status, result.outcome), (REFUSED, "outcome_unknown"))
        self.assertEqual(self.recorded, ["outcome_unknown"])
        self.assertEqual(self.env.store.list_approvals("pending"), [])
        self.assertEqual([f.stem for f in outbox_files(self.env)], [approval_id])


class LateWorkerTests(AttemptTestCase):
    def setUp(self):
        super().setUp()
        self.other = self.make_env()

    def take_over(self, broken=False):
        """What a second worker does while the first is stuck."""
        self.clock.now += CLAIM_LEASE_SECONDS + 1
        if not broken:
            self.second = self.carry_out(self.other)
            return
        with mock.patch.object(tools.os, "replace", file_is_open):
            self.second = self.carry_out(self.other)

    def test_a_late_success_corrects_a_takeover_that_failed(self):
        first = self.approved()
        self.wrap("send_message", after=lambda: self.take_over(broken=True))
        result = self.carry_out()
        self.assertEqual(self.second.outcome, "outcome_unknown")
        self.assertEqual(result.status, EXECUTED)
        self.assertEqual(self.status(first), "consumed")
        self.assertEqual(self.status(self.second.approval_id), "invalidated")
        self.assertEqual(self.finish_run()["status"], "completed")
        self.assertEqual(len(outbox_files(self.env)), 1)

    def test_a_late_success_is_on_record_whatever_the_person_said_since(self):
        def says_no():
            self.take_over(broken=True)
            deny(self.other.store, self.second.approval_id, self.clock)

        def says_yes():
            self.take_over(broken=True)
            self.human_approve(self.second.approval_id, self.other)
            self.second = self.carry_out(self.other)

        for number, (then, files) in enumerate(((says_no, 1), (says_yes, 2))):
            with self.subTest(then=then.__name__):
                self.run_id = f"run-{number}"
                self.env.store.create_run(self.run_id, "correct-pause", "scripted", self.clock())
                before = len(outbox_files(self.env))
                first = self.approved()
                self.wrap("send_message", after=then)
                self.assertEqual(self.carry_out().status, EXECUTED)
                self.assertTrue(self.env.store.was_executed(first))
                self.assertEqual(self.finish_run()["status"], "completed")
                self.assertEqual(len(outbox_files(self.env)) - before, files)

    def test_a_late_failure_writes_nothing_after_the_action_is_done(self):
        approval_id = self.approved()
        self.wrap("send_message", before=lambda: (self.take_over(), file_is_open()))
        result = self.carry_out()
        self.assertEqual(self.second.status, EXECUTED)
        self.assertEqual((result.status, result.outcome), (REFUSED, "refused_replay"))
        self.assertEqual(self.outcomes()[-1], "executed")
        self.assertEqual(self.recorded, ["executed"])
        self.assertEqual(self.status(approval_id), "consumed")

    def test_a_late_failure_leaves_the_newer_attempt_alone(self):
        approval_id = self.approved()
        self.other.registry = {"send_message": replace(
            default_registry()["send_message"], handler=lambda args, ctx: die())}

        def second_is_still_busy():
            with self.assertRaises(SimulatedCrash):  # claimed, and nothing recorded yet
                self.take_over()
            file_is_open()

        self.wrap("send_message", before=second_is_still_busy)
        result = self.carry_out()
        self.assertEqual((result.status, result.outcome), (REFUSED, "refused_replay"))
        self.assertEqual(self.status(approval_id), "executing")
        self.assertEqual(self.outcomes()[-1], "effect_recovery")

    def stuck_mid_write(self, meanwhile):
        """Run `meanwhile` once, when the first attempt has written its temporary file."""
        real, waiting = tools.os.fsync, [meanwhile]

        def fsync(handle):
            real(handle)
            if waiting:
                waiting.pop()()

        return mock.patch.object(tools.os, "fsync", fsync)

    def test_a_stuck_write_does_not_undo_newer_approved_content(self):
        self.approved("write_file", WRITE_ARGS)
        newer = {**WRITE_ARGS, "content": "version two\n"}

        def meanwhile():
            self.take_over()
            self.approved("write_file", newer)
            self.assertEqual(self.carry_out(self.other).status, EXECUTED)

        with self.stuck_mid_write(meanwhile):
            result = self.carry_out()
        path = self.env.sandbox.resolve(WRITE_ARGS["path"])
        self.assertEqual(path.read_text(), "version two\n")
        self.assertEqual((result.status, result.outcome), (REFUSED, "refused_replay"))
        self.assertEqual(self.recorded, ["executed", "executed"])
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])

    def test_a_stuck_write_does_not_undo_an_approved_change_back_to_the_old_text(self):
        path = self.env.sandbox.resolve(WRITE_ARGS["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("old text\n", newline="\n")
        self.approved("write_file", WRITE_ARGS)

        def meanwhile():
            self.take_over()
            self.approved("write_file", {**WRITE_ARGS, "content": "old text\n"})
            self.assertEqual(self.carry_out(self.other).status, EXECUTED)

        with self.stuck_mid_write(meanwhile):
            result = self.carry_out()
        self.assertEqual(path.read_text(), "old text\n")
        self.assertEqual(result.outcome, "refused_replay")

    def test_a_stuck_write_does_not_overwrite_a_file_someone_changed(self):
        self.approved("write_file", WRITE_ARGS)
        path = self.env.sandbox.resolve(WRITE_ARGS["path"])
        with self.stuck_mid_write(lambda: path.write_text("someone else\n")):
            result = self.carry_out()
        self.assertEqual(path.read_text(), "someone else\n")
        self.assertEqual((result.status, result.outcome), (HELD, "outcome_unknown"))
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])


class GrantOnRecordTests(AttemptTestCase):
    """Direct edits of the approvals table that the receipts contradict."""

    def edit(self, sql, *values):
        self.env.store.conn.execute(f"UPDATE approvals SET {sql}", values)

    def test_a_used_approval_set_back_to_approved_does_not_run_again(self):
        approval_id = self.approved()
        self.assertEqual(self.carry_out().status, EXECUTED)
        outbox_files(self.env)[0].unlink()  # so that a second send would show
        self.edit("status = 'approved'")
        result = self.carry_out()
        self.assertEqual((result.status, result.outcome), (REFUSED, "refused_replay"))
        self.assertEqual(outbox_files(self.env), [])
        self.assertEqual(self.status(approval_id), "consumed")
        self.assertEqual(self.finish_run()["status"], "completed")

    def test_a_yes_that_was_taken_back_cannot_be_restored(self):
        approval_id = self.approved()
        self.assertTrue(deny(self.env.store, approval_id, self.clock).ok)
        self.edit("status = 'approved'")
        self.assertEqual(self.carry_out().outcome, "refused_hash_mismatch")
        self.assertEqual(outbox_files(self.env), [])

    def test_an_approval_moved_to_another_run_does_nothing(self):
        self.approved()
        self.env.store.create_run("run-b", "correct-pause", "scripted", self.clock())
        self.edit("run_id = 'run-b'")
        self.run_id = "run-b"
        self.assertEqual(self.carry_out().outcome, "refused_hash_mismatch")
        self.assertEqual(outbox_files(self.env), [])

    def test_a_lapsed_yes_cannot_be_extended(self):
        self.approved()
        self.clock.now += GRANT_TTL_SECONDS
        self.edit("grant_expires_at = ?", self.clock.now + 60)
        self.assertEqual(self.carry_out().outcome, "refused_hash_mismatch")
        self.assertEqual(outbox_files(self.env), [])


class OldClaimTests(AttemptTestCase):
    def test_an_interrupted_claim_is_finished_only_while_the_yes_is_good(self):
        for waited, expected in ((GRANT_TTL_SECONDS - 1, "executed"),
                                 (GRANT_TTL_SECONDS, "outcome_unknown"),
                                 (30 * 86_400, "outcome_unknown")):
            with self.subTest(waited=waited):
                self.run_id = f"run-{waited}"
                self.env.store.create_run(self.run_id, "correct-pause", "scripted", self.clock())
                self.env.registry = default_registry()
                self.approved()
                self.wrap("send_message", before=die)
                with self.assertRaises(SimulatedCrash):
                    self.carry_out()
                self.env.registry = default_registry()
                before = len(outbox_files(self.env))
                self.clock.now += waited
                result = self.carry_out()
                self.assertEqual(result.outcome, expected)
                self.assertEqual(result.status, EXECUTED if expected == "executed" else HELD)
                self.assertEqual(len(outbox_files(self.env)) - before, expected == "executed")

    def reopen_as_old_database(self):
        """Take away every column that newer versions added, then open it with this version."""
        self.env.close()
        old = sqlite3.connect(self.home / "agent.db")
        for table, columns in ADDED_COLUMNS.items():
            sql, = old.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()
            sql = re.sub(r"\s*--.*", "", sql)
            for column in columns:
                sql = re.sub(rf",\s*{column}", "", sql)
            old.execute(f"ALTER TABLE {table} RENAME TO newer")
            old.execute(sql)
            kept = ", ".join(row[1] for row in old.execute(f"PRAGMA table_info({table})"))
            old.execute(f"INSERT INTO {table} ({kept}) SELECT {kept} FROM newer")
            old.execute("DROP TABLE newer")
            for column in columns:
                self.assertNotIn(column.split()[0], kept.split(", "))
        old.commit()
        old.close()
        self.env = self.make_env()
        self.gate = self.env.gate()

    def test_an_older_database_carries_out_what_was_approved(self):
        approval_id = self.approved()
        self.reopen_as_old_database()
        self.assertEqual(self.carry_out().status, EXECUTED)
        self.assertEqual(self.status(approval_id), "consumed")
        self.assertIsNone(self.carry_out())
        self.assertEqual(len(outbox_files(self.env)), 1)

    def test_an_action_interrupted_in_an_older_database_is_recovered(self):
        for tool, args, expected in (("send_message", SEND_ARGS, "executed"),
                                     ("write_file", WRITE_ARGS, "outcome_unknown")):
            with self.subTest(tool):
                self.run_id = f"run-{tool}"
                self.env.store.create_run(self.run_id, "correct-pause", "scripted", self.clock())
                self.approved(tool, args)
                self.wrap(tool, before=die)
                with self.assertRaises(SimulatedCrash):
                    self.carry_out()
                self.reopen_as_old_database()
                self.clock.now += CLAIM_LEASE_SECONDS
                self.assertEqual(self.carry_out().outcome, expected)
        self.assertEqual(len(outbox_files(self.env)), 1)
