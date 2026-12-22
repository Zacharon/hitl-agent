"""The human channel. The only module that may grant an approval.

No planner, tool or orchestrator code imports this module. Its entry points are
the `approve` and `deny` CLI commands.

Limit, stated plainly: a TTY check shows that an interactive terminal is
attached. It does not show who is at it. A script driving a pseudo-terminal
passes. This is a local demo boundary, not authentication.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .canonical import action_hash, confirmation_code, display_action, summarize_args
from .gate import GRANT_TTL_SECONDS
from .provenance import approval_provenance
from .store import Approval, Store

GRANTED_BY = "tty-confirmed (unauthenticated)"
DENIED_BY = "cli (unauthenticated)"


class Console(Protocol):
    def is_interactive(self) -> bool: ...

    def write(self, text: str) -> None: ...

    def readline(self) -> str: ...


class TTYConsole:
    """The real terminal. The prompt goes to stderr so stdout can carry --json."""

    def is_interactive(self) -> bool:
        return sys.stdin.isatty() and sys.stderr.isatty()

    def write(self, text: str) -> None:
        sys.stderr.write(text)
        sys.stderr.flush()

    def readline(self) -> str:
        return sys.stdin.readline()


@dataclass(frozen=True)
class Decision:
    ok: bool
    approval_id: str
    run_id: str | None
    status: str
    reason: str = ""


def _refusal_receipt(
    store: Store, now: int, row: Approval | None, approval_id: str, outcome: str, detail: str,
    prompt: str | None = None,
) -> None:
    store.insert_receipt(
        now,
        row.run_id if row else None,
        "cli",
        row.tool if row else "-",
        summarize_args(row.args) if row else "-",
        row.action_hash if row else None,
        approval_id,
        outcome,
        detail,
        prompt,
    )


def approve_interactive(
    store: Store, approval_id: str, console: Console, clock: Callable[[], int]
) -> Decision:
    row = store.get_approval(approval_id)

    def refuse(outcome: str, reason: str) -> Decision:
        with store.tx():
            _refusal_receipt(store, clock(), row, approval_id, outcome, reason)
        status = row.status if row else "unknown"
        return Decision(False, approval_id, row.run_id if row else None, status, reason)

    if not console.is_interactive():
        return refuse(
            "approve_refused_no_tty",
            "approve needs an interactive terminal to confirm the exact action; "
            "a non-interactive caller gets deny by default",
        )
    if row is None:
        return refuse("approve_refused_unknown_id", f"no approval with id {approval_id}")
    if row.status != "pending":
        return refuse("approve_refused_not_pending", f"approval is {row.status}, not pending")
    if clock() >= row.expires_at:
        with store.tx():
            store.transition(row.id, ("pending",), "expired")
            _refusal_receipt(store, clock(), row, approval_id, "approval_expired", "request expired")
        return Decision(False, approval_id, row.run_id, "expired", "this request has expired")
    if action_hash(row.tool, row.args) != row.action_hash:
        return refuse("approve_refused_hash_mismatch", "stored action does not match its hash")

    code = confirmation_code(row.action_hash)
    # The receipt keeps this exact text, so the record shows what the person saw.
    interrupted = "".join(
        f"WARNING: {earlier.id} approved this same action and was interrupted. It may already "
        "have been done.\nCheck before you answer: approving does it again.\n"
        for earlier in store.interrupted_before(row))
    prompt = (
        f"{interrupted}{approval_provenance(store, row)}\n"
        f"Approval {row.id} (run {row.run_id}) asks to perform exactly this action:\n"
        f"{display_action(row.tool, row.args)}\n"
        f"action hash: {row.action_hash}\n"
        f"Type {code} to approve this action once. Anything else cancels: "
    )
    console.write(prompt)
    answer = console.readline()
    console.write("\n")
    if answer.strip() != code:
        with store.tx():
            _refusal_receipt(store, clock(), row, approval_id, "approve_refused_bad_confirmation",
                             "confirmation did not match; nothing changed", prompt)
        return Decision(False, approval_id, row.run_id, row.status,
                        "confirmation did not match; nothing changed")

    now = clock()
    if now >= row.expires_at:
        # The person may have left the prompt open past the request's expiry.
        with store.tx():
            store.transition(row.id, ("pending",), "expired")
            _refusal_receipt(store, now, row, approval_id, "approval_expired",
                             "request expired at the prompt", prompt)
        return Decision(False, approval_id, row.run_id, "expired", "this request expired while waiting")
    with store.tx():
        granted = store.human_grant(
            row.id, row.action_hash, GRANTED_BY, now, now + GRANT_TTL_SECONDS
        )
        if not granted:
            _refusal_receipt(store, now, row, approval_id, "approve_refused_not_pending",
                             "approval changed while waiting for confirmation", prompt)
            return Decision(False, approval_id, row.run_id, "unknown", "approval changed")
        store.insert_receipt(
            now, row.run_id, GRANTED_BY, row.tool, summarize_args(row.args), row.action_hash,
            row.id, "approval_granted", prompt=prompt,
        )
        store.add_observation(row.run_id, "decision", _decision_body(row, "approved"), now)
    return Decision(True, approval_id, row.run_id, "approved")


def deny(store: Store, approval_id: str, clock: Callable[[], int]) -> Decision:
    """Denying is always safe, so any caller may do it. It also revokes an unused grant."""
    row = store.get_approval(approval_id)
    now = clock()
    with store.tx():
        if row is None:
            _refusal_receipt(store, now, None, approval_id, "deny_refused_unknown_id", "no such id")
            return Decision(False, approval_id, None, "unknown", f"no approval with id {approval_id}")
        if not store.transition(row.id, ("pending", "approved"), "denied"):
            current = store.get_approval(approval_id)
            status = current.status if current else "unknown"
            _refusal_receipt(store, now, row, approval_id, "deny_refused_not_open", f"status {status}")
            return Decision(False, approval_id, row.run_id, status, f"approval is {status}, not open")
        store.record_decision(row.id, DENIED_BY, now)
        store.insert_receipt(
            now, row.run_id, DENIED_BY, row.tool, summarize_args(row.args), row.action_hash,
            row.id, "approval_denied",
        )
        store.add_observation(row.run_id, "decision", _decision_body(row, "denied"), now)
    return Decision(True, approval_id, row.run_id, "denied")


def _decision_body(row: Approval, decision: str) -> dict[str, Any]:
    return {"decision": decision, "approval_id": row.id, "tool": row.tool, "args": row.args}
