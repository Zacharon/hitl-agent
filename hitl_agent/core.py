"""Application commands. The CLI and the demo both call these.

Each returns a CommandResult. The human text and the --json output are two
renderings of the same `data`, so a person and an agent see the same facts.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .canonical import confirmation_code, display_action
from .chain import verify_chain
from .gate import Gate
from .human import Console, approve_interactive, deny
from .llm import LLMPlanner
from .orchestrator import COMPLETED, PAUSED, Orchestrator
from .planner import Planner, PlannerError, ScriptedPlanner
from .provenance import snapshot_text, snapshot_view
from .sandbox import Sandbox
from .scenarios import COMMON_FILES, SCENARIOS
from .store import FINISHED, Approval, Store
from .tools import ToolContext, ToolSpec, atomic_write, default_registry
from .trace import build_trace, render_trace

EXIT_OK = 0
EXIT_ERROR = 2
EXIT_STOPPED = 3
EXIT_REFUSED = 4


class CommandError(Exception):
    """A request that cannot be carried out, with a message for the caller."""


@dataclass
class CommandResult:
    ok: bool
    data: dict[str, Any]
    text: str
    exit_code: int = EXIT_OK


@dataclass
class Env:
    """Everything a command needs. Clock and id source are injectable for the demo."""

    home: Path
    clock: Callable[[], int] = field(default=lambda: int(time.time()))
    new_id: Callable[[str], str] = field(default=lambda prefix: f"{prefix}-{secrets.token_hex(6)}")
    registry: dict[str, ToolSpec] = field(default_factory=default_registry)

    def __post_init__(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.home / "agent.db")
        # The database and outbox sit outside the sandbox root, so even an
        # approved write_file cannot reach them.
        self.sandbox = Sandbox(self.home / "workspace")
        self.outbox = self.home / "outbox"
        self.outbox.mkdir(exist_ok=True)

    def close(self) -> None:
        self.store.close()

    def gate(self) -> Gate:
        ctx = ToolContext(self.sandbox, self.outbox)
        return Gate(self.store, self.registry, ctx, self.clock, self.new_id)


def default_home() -> Path:
    return Path(os.environ.get("HITL_HOME", "hitl_home"))


def _build_planner(kind: str, scenario: str) -> Planner:
    if kind == "scripted":
        return ScriptedPlanner(SCENARIOS[scenario].build())
    if kind == "llm":
        try:
            return LLMPlanner.from_env()
        except PlannerError as exc:
            raise CommandError(str(exc)) from exc
    raise CommandError(f"unknown planner {kind!r}; use scripted or llm")


def _orchestrator(env: Env, scenario: str, kind: str) -> Orchestrator:
    planner = _build_planner(kind, scenario)
    return Orchestrator(env.store, env.gate(), planner, env.clock, SCENARIOS[scenario].task)


def _seed_fixtures(env: Env) -> None:
    for relative, text in COMMON_FILES.items():
        atomic_write(env.sandbox.resolve(relative), text.encode("utf-8"), "seed")


def _run_text(state: dict[str, Any]) -> str:
    lines = [f"run {state['run_id']}: {state['status']}", f"  {state['reason']}"]
    if state.get("approval_id"):
        lines.append(f"  next: a person runs `approve {state['approval_id']}` or "
                     f"`deny {state['approval_id']}`")
    return "\n".join(lines)


def _run_result(env: Env, state: dict[str, Any]) -> CommandResult:
    state = dict(state)
    state["outbox_files"] = sorted(p.name for p in env.outbox.glob("*.json"))
    exit_code = EXIT_OK if state["status"] in (COMPLETED, PAUSED) else EXIT_STOPPED
    return CommandResult(exit_code == EXIT_OK, state, _run_text(state), exit_code)


def cmd_run(env: Env, scenario: str, planner: str = "scripted") -> CommandResult:
    if scenario not in SCENARIOS:
        names = ", ".join(sorted(SCENARIOS))
        raise CommandError(f"unknown scenario {scenario!r}. Available: {names}")
    orchestrator = _orchestrator(env, scenario, planner)  # fails before any state changes
    _seed_fixtures(env)
    run_id = env.new_id("run")
    env.store.create_run(run_id, scenario, planner, env.clock())
    state = orchestrator.advance(run_id)
    state["scenario"] = scenario
    return _run_result(env, state)


def cmd_resume(env: Env, run_id: str) -> CommandResult:
    """Continue a run after a decision or a crash. Safe to repeat."""
    run = env.store.get_run(run_id)
    if run is None:
        raise CommandError(f"no run with id {run_id}")
    if run["status"] in FINISHED:
        raise CommandError(f"run {run_id} is {run['status']} and cannot be resumed")
    waiting = [a for a in env.store.list_approvals("pending") if a.run_id == run_id]
    if waiting:
        reason = f"waiting for a human decision on {waiting[0].id}"
        if run["reason"].startswith(reason):
            reason = run["reason"]  # may add that an earlier attempt was interrupted
        state = {"run_id": run_id, "status": PAUSED, "approval_id": waiting[0].id,
                 "reason": reason, "scenario": run["scenario"]}
        return _run_result(env, state)
    state = _orchestrator(env, run["scenario"], run["planner"]).advance(run_id)
    state["scenario"] = run["scenario"]
    return _run_result(env, state)


def _approval_view(row: Approval) -> dict[str, Any]:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "tool": row.tool,
        "args": row.args,
        "action_hash": row.action_hash,
        "confirmation_code": confirmation_code(row.action_hash),
        "status": row.status,
        "requested_at": row.requested_at,
        "expires_at": row.expires_at,
    }


def cmd_pending(env: Env) -> CommandResult:
    now = env.clock()
    rows = env.store.list_approvals("pending")
    live = [row for row in rows if now < row.expires_at]
    data = {"pending": [_approval_view(row) for row in live]}
    if not live:
        return CommandResult(True, data, "No pending approvals.")
    blocks = [f"{row.id} (run {row.run_id})\n{display_action(row.tool, row.args)}" for row in live]
    return CommandResult(True, data, "\n\n".join(blocks))


def snapshot_from_store(store: Store, approval_id: str) -> CommandResult:
    """Inspect retained sources without granting, resuming, or writing state."""
    row = store.get_approval(approval_id)
    if row is None:
        raise CommandError(f"no approval with id {approval_id}")
    view = snapshot_view(store, row)
    return CommandResult(True, view, snapshot_text(view))


def cmd_snapshot(env: Env, approval_id: str) -> CommandResult:
    return snapshot_from_store(env.store, approval_id)


def cmd_snapshot_read_only(home: Path, approval_id: str) -> CommandResult:
    """The CLI path: open existing state read-only, so a read creates nothing."""
    path = home / "agent.db"
    if not path.is_file():
        raise CommandError(f"no approval with id {approval_id}: no state in {home}")
    store = Store.read_only(path)
    try:
        return snapshot_from_store(store, approval_id)
    except sqlite3.DatabaseError as exc:
        raise CommandError(f"no readable state in {home}: {exc}") from exc
    finally:
        store.close()


def cmd_trace(home: Path, run_id: str, include_prompts: bool = False) -> CommandResult:
    """Rebuild one run from stored state. Opened read-only, so a read creates nothing."""
    path = home / "agent.db"
    if not path.is_file():
        raise CommandError(f"no run with id {run_id}: no state in {home}")
    store = Store.read_only(path)
    try:
        trace = build_trace(store, run_id, include_prompts)
    except sqlite3.DatabaseError as exc:
        raise CommandError(f"no readable state in {home}: {exc}") from exc
    finally:
        store.close()
    if trace is None:
        raise CommandError(f"no run with id {run_id}")
    return CommandResult(True, trace, render_trace(trace))


def _after_decision(env: Env, decision_ok: bool, run_id: str | None, data: dict[str, Any],
                    text: str) -> CommandResult:
    if not decision_ok or run_id is None:
        return CommandResult(False, data, text, EXIT_REFUSED)
    resumed = cmd_resume(env, run_id)
    data["run"] = resumed.data
    return CommandResult(resumed.ok, data, f"{text}\n{resumed.text}", resumed.exit_code)


def cmd_approve(env: Env, approval_id: str, console: Console) -> CommandResult:
    decision = approve_interactive(env.store, approval_id, console, env.clock)
    data = {"approval_id": approval_id, "status": decision.status, "reason": decision.reason}
    text = (f"Approved {approval_id}." if decision.ok
            else f"Not approved: {decision.reason}")
    return _after_decision(env, decision.ok, decision.run_id, data, text)


def cmd_deny(env: Env, approval_id: str) -> CommandResult:
    decision = deny(env.store, approval_id, env.clock)
    data = {"approval_id": approval_id, "status": decision.status, "reason": decision.reason}
    text = f"Denied {approval_id}." if decision.ok else f"Not denied: {decision.reason}"
    return _after_decision(env, decision.ok, decision.run_id, data, text)


def cmd_receipts(env: Env, run_id: str | None = None, *, include_prompt: bool = False) -> CommandResult:
    rows = env.store.receipts(run_id, include_prompt=include_prompt)
    if not rows:
        return CommandResult(True, {"receipts": []}, "No receipts.")
    lines = [
        f"#{r['id']} {r['outcome']} tool={r['tool']} actor={r['actor']} "
        f"approval={r['approval_id'] or '-'} args: {r['args_summary']}"
        + (f" | {r['detail']}" if r["detail"] else "")
        for r in rows
    ]
    return CommandResult(True, {"receipts": rows}, "\n".join(lines))


def verify_read_only(home: Path, expected_legacy: int = 0) -> CommandResult:
    path = home / "agent.db"
    if not path.is_file():
        raise CommandError(f"Missing receipt database: {path}")
    store = Store.read_only(path)
    try:
        try:
            rows = store.receipts(include_prompt=True)
        except sqlite3.OperationalError as exc:
            raise CommandError(f"Cannot read receipt chain: {exc}") from exc
        result = verify_chain(rows, expected_legacy)
        if not result["checked"]:
            raise CommandError("No chained receipts to verify.")
        return _verification_result(result)
    finally:
        store.close()


def cmd_verify_receipts(env: Env, expected_legacy: int = 0) -> CommandResult:
    """Recompute the receipt hash chain. Exit 4 if any stored receipt was changed."""
    rows = env.store.receipts(include_prompt=True)
    return _verification_result(verify_chain(rows, expected_legacy))


def _verification_result(result: dict[str, Any]) -> CommandResult:
    if result["ok"]:
        text = (f"Receipt chain intact: {result['checked']} chained receipts, head {result['head']}."
                + (f" {result['legacy_unchained']} older receipts predate the chain and are not checked."
                   if result["legacy_unchained"] else ""))
        return CommandResult(True, result, text)
    if result["bad_id"] is None:  # fewer unhashed receipts than expected, so no row to point at
        text = f"Receipt chain not accepted: {result['reason']}."
    else:
        text = f"Receipt chain broken at receipt #{result['bad_id']}: {result['reason']}."
    return CommandResult(False, result, text, EXIT_REFUSED)
