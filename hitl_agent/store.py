"""SQLite persistence: runs, observations, memory facts, approvals, receipts.

All SQL lives here. `human_grant` is the only statement that can move an
approval to the granted state, and tests/test_architecture.py checks that only
hitl_agent/human.py calls it.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .chain import GENESIS, entry_hash

# A run in one of these states has ended for good.
FINISHED = ("completed", "stopped")

ADDED_COLUMNS = {
    "receipts": ("prompt TEXT", "prev_hash TEXT", "entry_hash TEXT"),
    "observations": ("after_receipt INTEGER",),
    "approvals": ("target_before TEXT",),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    scenario TEXT NOT NULL,
    planner TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    ts INTEGER NOT NULL,
    -- The newest receipt when this was written. Puts both tables in one order for the trace.
    after_receipt INTEGER
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    source TEXT NOT NULL,
    ts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    action_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'pending', 'approved', 'executing', 'consumed',
        'denied', 'expired', 'invalidated', 'failed')),
    requested_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    decided_at INTEGER,
    decided_by TEXT,
    grant_expires_at INTEGER,
    claimed_at INTEGER,
    result_json TEXT,
    -- What the target looked like when the action was claimed. Used only after a crash.
    target_before TEXT
);
-- At most one live or finished decision per action in a run. This is what makes
-- an approval single use even if two processes race.
CREATE UNIQUE INDEX IF NOT EXISTS approvals_one_per_action
    ON approvals(run_id, action_hash)
    WHERE status IN ('pending', 'approved', 'executing', 'consumed', 'denied');
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    run_id TEXT,
    actor TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_summary TEXT NOT NULL,
    action_hash TEXT,
    approval_id TEXT,
    outcome TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    -- The approval prompt exactly as the person saw it, where one was shown.
    prompt TEXT,
    -- Hash chain, see chain.py.
    prev_hash TEXT,
    entry_hash TEXT
);
CREATE TRIGGER IF NOT EXISTS receipts_no_update BEFORE UPDATE ON receipts
    BEGIN SELECT RAISE(ABORT, 'receipts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS receipts_no_delete BEFORE DELETE ON receipts
    BEGIN SELECT RAISE(ABORT, 'receipts are append-only'); END;
"""


@dataclass(frozen=True)
class Approval:
    id: str
    run_id: str
    tool: str
    args: dict[str, Any]
    action_hash: str
    status: str
    requested_at: int
    expires_at: int
    decided_at: int | None
    decided_by: str | None
    grant_expires_at: int | None
    claimed_at: int | None
    result: dict[str, Any] | None
    target_before: str | None = None


def _to_approval(row: sqlite3.Row) -> Approval:
    return Approval(
        id=row["id"],
        run_id=row["run_id"],
        tool=row["tool"],
        args=json.loads(row["args_json"]),
        action_hash=row["action_hash"],
        status=row["status"],
        requested_at=row["requested_at"],
        expires_at=row["expires_at"],
        decided_at=row["decided_at"],
        decided_by=row["decided_by"],
        grant_expires_at=row["grant_expires_at"],
        claimed_at=row["claimed_at"],
        result=json.loads(row["result_json"]) if row["result_json"] else None,
        target_before=row["target_before"] if "target_before" in row.keys() else None,
    )


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        # isolation_level=None: transactions are opened explicitly in tx().
        self.conn = sqlite3.connect(str(path), timeout=15, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self._tx_depth = 0
        with self.tx():
            for statement in _split_statements(_SCHEMA):
                self.conn.execute(statement)
            self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """State made by an earlier version gains the newer columns; old rows keep NULL there."""
        for table, columns in ADDED_COLUMNS.items():
            have = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            for column in columns:
                if column.split()[0] not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")

    @classmethod
    def read_only(cls, path: Path) -> Store:
        """Open existing state for reading. Creates no schema and writes nothing."""
        store = cls.__new__(cls)
        store.path = path
        uri = f"{path.resolve().as_uri()}?mode=ro"
        store.conn = sqlite3.connect(uri, uri=True, timeout=15, isolation_level=None)
        store.conn.row_factory = sqlite3.Row
        store._tx_depth = 0
        return store

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[None]:
        """One write transaction. Nested use joins the outer transaction."""
        if self._tx_depth:
            self._tx_depth += 1
            try:
                yield
            finally:
                self._tx_depth -= 1
            return
        self.conn.execute("BEGIN IMMEDIATE")
        self._tx_depth = 1
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")
        finally:
            self._tx_depth = 0

    # runs ----------------------------------------------------------------
    def create_run(self, run_id: str, scenario: str, planner: str, now: int) -> None:
        self.conn.execute(
            "INSERT INTO runs (id, scenario, planner, status, created_at, updated_at)"
            " VALUES (?, ?, ?, 'running', ?, ?)",
            (run_id, scenario, planner, now, now),
        )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def set_run_status(self, run_id: str, status: str, reason: str, now: int) -> bool:
        """Set the status, unless the run has already finished. A finished run stays finished."""
        cursor = self.conn.execute(
            "UPDATE runs SET status = ?, reason = ?, updated_at = ? WHERE id = ?"
            " AND status NOT IN (SELECT value FROM json_each(?))",
            (status, reason, now, run_id, json.dumps(FINISHED)),
        )
        return cursor.rowcount == 1

    def run_is_over(self, run_id: str) -> bool:
        run = self.get_run(run_id)
        return run is not None and run["status"] in FINISHED

    # observations ---------------------------------------------------------
    def add_observation(self, run_id: str, kind: str, body: dict[str, Any], now: int) -> int:
        cursor = self.conn.execute(
            "INSERT INTO observations (run_id, kind, body, ts, after_receipt)"
            " VALUES (?, ?, ?, ?, (SELECT COALESCE(MAX(id), 0) FROM receipts))",
            (run_id, kind, json.dumps(body, sort_keys=True), now),
        )
        return int(cursor.lastrowid)

    def observation(self, run_id: str, observation_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT kind, body FROM observations WHERE run_id = ? AND id = ?",
            (run_id, observation_id),
        ).fetchone()
        return {"kind": row["kind"], **json.loads(row["body"])} if row else None

    def observations(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT kind, body FROM observations WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
        return [{"kind": row["kind"], **json.loads(row["body"])} for row in rows]

    def observation_rows(self, run_id: str) -> list[dict[str, Any]]:
        """Observations with their ids, times and place among the receipts, for the trace."""
        rows = self.conn.execute(
            "SELECT * FROM observations WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [{"after_receipt": None, **dict(row), "body": json.loads(row["body"])}
                for row in rows]

    # memory ---------------------------------------------------------------
    def add_fact(self, run_id: str | None, key: str, value: str, source: str, now: int) -> None:
        self.conn.execute(
            "INSERT INTO facts (run_id, key, value, source, ts) VALUES (?, ?, ?, ?, ?)",
            (run_id, key, value, source, now),
        )

    def facts(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT key, value, source FROM facts ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    # approvals -------------------------------------------------------------
    def insert_approval(
        self,
        approval_id: str,
        run_id: str,
        tool: str,
        args: dict[str, Any],
        action_hash: str,
        now: int,
        expires_at: int,
    ) -> None:
        self.conn.execute(
            "INSERT INTO approvals (id, run_id, tool, args_json, action_hash, status,"
            " requested_at, expires_at) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
            (approval_id, run_id, tool, json.dumps(args, sort_keys=True), action_hash, now,
             expires_at),
        )

    def get_approval(self, approval_id: str) -> Approval | None:
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        return _to_approval(row) if row else None

    def find_active_approval(self, run_id: str, action_hash: str) -> Approval | None:
        """The approval governing this action in this run, if it is not retired."""
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE run_id = ? AND action_hash = ? AND status IN"
            " ('pending', 'approved', 'executing', 'consumed', 'denied')",
            (run_id, action_hash),
        ).fetchone()
        return _to_approval(row) if row else None

    def open_approvals_for_other_actions(self, run_id: str, action_hash: str) -> list[Approval]:
        rows = self.conn.execute(
            "SELECT * FROM approvals WHERE run_id = ? AND action_hash != ?"
            " AND status IN ('pending', 'approved')",
            (run_id, action_hash),
        ).fetchall()
        return [_to_approval(row) for row in rows]

    def list_approvals(self, status: str) -> list[Approval]:
        rows = self.conn.execute(
            "SELECT * FROM approvals WHERE status = ? ORDER BY requested_at, id", (status,)
        ).fetchall()
        return [_to_approval(row) for row in rows]

    def approvals_for_run(self, run_id: str) -> list[Approval]:
        rows = self.conn.execute(
            "SELECT * FROM approvals WHERE run_id = ? ORDER BY requested_at, id", (run_id,)
        ).fetchall()
        return [_to_approval(row) for row in rows]

    def transition(
        self, approval_id: str, from_statuses: tuple[str, ...], to_status: str,
        claimed_at: int | None = None,
    ) -> bool:
        """Compare-and-set on status. Cannot produce the 'approved' state.

        With `claimed_at`, only for the attempt that still holds the claim it took then.
        """
        if to_status == "approved":
            raise ValueError("only human_grant can approve")
        cursor = self.conn.execute(
            "UPDATE approvals SET status = ? WHERE id = ?"
            " AND status IN (SELECT value FROM json_each(?)) AND claimed_at IS COALESCE(?, claimed_at)",
            (to_status, approval_id, json.dumps(from_statuses), claimed_at),
        )
        return cursor.rowcount == 1

    def next_to_carry_out(self, run_id: str) -> Approval | None:
        """An action a person approved that is not on record as done, failed or retired."""
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE run_id = ? AND status IN ('approved', 'executing')"
            " ORDER BY requested_at, id LIMIT 1", (run_id,)
        ).fetchone()
        return _to_approval(row) if row else None

    def person_approved(
        self, approval_id: str, run_id: str, action_hash: str, since: int
    ) -> bool:
        """The receipts say a person approved this id, in this run, for exactly this action,
        later than `since`, and did not take it back."""
        return self.conn.execute(
            "SELECT 1 FROM receipts WHERE approval_id = ? AND run_id = ? AND action_hash = ?"
            " AND outcome = 'approval_granted' AND ts > ?"
            " AND NOT EXISTS (SELECT 1 FROM receipts AS no WHERE no.approval_id = ?"
            " AND no.outcome = 'approval_denied')",
            (approval_id, run_id, action_hash, since, approval_id)).fetchone() is not None

    def was_executed(self, approval_id: str) -> bool:
        """The receipts say this approval was used, whatever its row says now."""
        return self.conn.execute(
            "SELECT 1 FROM receipts WHERE approval_id = ? AND outcome = 'executed'",
            (approval_id,)).fetchone() is not None

    def interrupted_before(self, row: Approval) -> list[Approval]:
        """Earlier approvals of the same action whose outcome is unknown."""
        return [other for other in self.approvals_for_run(row.run_id)
                if other.id != row.id and other.action_hash == row.action_hash
                and self.conn.execute(
                    "SELECT 1 FROM receipts WHERE approval_id = ? AND action_hash = ?"
                    " AND outcome = 'outcome_unknown'", (other.id, row.action_hash)).fetchone()]

    def claim(self, approval_id: str, now: int, target_before: str | None = None) -> bool:
        """Take the single-use grant, or take over a claim whose lease has lapsed.

        A takeover keeps the target state seen by the first claim. It always comes later than
        the claim it replaces, so `claimed_at` also says which attempt holds the claim.
        """
        cursor = self.conn.execute(
            "UPDATE approvals SET status = 'executing', claimed_at = ?,"
            " target_before = COALESCE(target_before, ?)"
            " WHERE id = ? AND status IN ('approved', 'executing')",
            (now, target_before, approval_id),
        )
        return cursor.rowcount == 1

    def holds_claim(self, approval_id: str, claimed_at: int) -> bool:
        """The attempt that claimed at this time has not been taken over or settled."""
        return self.conn.execute(
            "SELECT 1 FROM approvals WHERE id = ? AND status = 'executing' AND claimed_at = ?",
            (approval_id, claimed_at)).fetchone() is not None

    def record_decision(self, approval_id: str, decided_by: str, now: int) -> None:
        self.conn.execute(
            "UPDATE approvals SET decided_at = ?, decided_by = ? WHERE id = ?",
            (now, decided_by, approval_id),
        )

    def save_result(self, approval_id: str, result: dict[str, Any]) -> None:
        self.conn.execute(
            "UPDATE approvals SET result_json = ? WHERE id = ?",
            (json.dumps(result, sort_keys=True), approval_id),
        )

    def human_grant(
        self, approval_id: str, action_hash: str, decided_by: str, now: int, grant_expires_at: int
    ) -> bool:
        """Grant a pending approval for exactly the hash the person confirmed.

        Not for a run that has finished: nothing would be left to use the grant.
        """
        cursor = self.conn.execute(
            "UPDATE approvals SET status = 'approved', decided_at = ?, decided_by = ?,"
            " grant_expires_at = ? WHERE id = ? AND status = 'pending' AND action_hash = ?"
            " AND expires_at > ? AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.id = run_id"
            " AND runs.status IN (SELECT value FROM json_each(?)))",
            (now, decided_by, grant_expires_at, approval_id, action_hash, now,
             json.dumps(FINISHED)),
        )
        return cursor.rowcount == 1

    # receipts --------------------------------------------------------------
    def insert_receipt(
        self,
        now: int,
        run_id: str | None,
        actor: str,
        tool: str,
        args_summary: str,
        action_hash: str | None,
        approval_id: str | None,
        outcome: str,
        detail: str = "",
        prompt: str | None = None,
    ) -> None:
        """Append one receipt, chained to the one before it.

        Runs in a write transaction (joining the caller's, if any), so the read of
        the previous hash and the insert cannot interleave with another writer.
        """
        record = {
            "ts": now, "run_id": run_id, "actor": actor, "tool": tool,
            "args_summary": args_summary, "action_hash": action_hash,
            "approval_id": approval_id, "outcome": outcome, "detail": detail, "prompt": prompt,
        }
        with self.tx():
            last = self.conn.execute(
                "SELECT entry_hash FROM receipts WHERE entry_hash IS NOT NULL"
                " ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev = last["entry_hash"] if last else GENESIS
            self.conn.execute(
                "INSERT INTO receipts (ts, run_id, actor, tool, args_summary, action_hash,"
                " approval_id, outcome, detail, prompt, prev_hash, entry_hash)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (now, run_id, actor, tool, args_summary, action_hash, approval_id, outcome,
                 detail, prompt, prev, entry_hash(prev, record)),
            )

    def receipts(self, run_id: str | None = None, *, include_prompt: bool = False) -> list[dict[str, Any]]:
        # Older callers have no opt-in argument. They must also get the narrow view.
        if include_prompt:
            query = (
                "SELECT id, ts, run_id, actor, tool, args_summary, action_hash, approval_id,"
                " outcome, detail, prev_hash, entry_hash, prompt FROM receipts"
                " WHERE :run IS NULL OR run_id = :run ORDER BY id"
            )
        else:
            query = (
                "SELECT id, ts, run_id, actor, tool, args_summary, action_hash, approval_id,"
                " outcome, detail, prev_hash, entry_hash FROM receipts"
                " WHERE :run IS NULL OR run_id = :run ORDER BY id"
            )
        rows = self.conn.execute(query, {"run": run_id}).fetchall()
        return [dict(row) for row in rows]


def _split_statements(script: str) -> list[str]:
    """Split a schema script on complete statements. Triggers contain semicolons."""
    statements, buffer = [], ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer)
            buffer = ""
    return statements
