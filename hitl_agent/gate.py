"""The single tool-dispatch path, and the rule it enforces.

Every tool handler call in this package is in this file. `dispatch` has no
parameter that carries an approval: it looks up a grant by run and action hash
in the database, where only the human channel (human.py) can create one. So
nothing a planner emits can stand in for a grant, whatever it says.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .actions import ToolCall
from .canonical import action_hash, canonical_json, summarize_args
from .sandbox import SandboxError
from .store import Approval, Store
from .tools import EffectClass, ToolContext, ToolError, ToolSpec, validate_args

PENDING_TTL_SECONDS = 86_400
GRANT_TTL_SECONDS = 600
# How long a claim blocks other attempts. After this, a retry may assume the
# claimant died and finish the keyed effect.
CLAIM_LEASE_SECONDS = 30

EXECUTED = "executed"
HELD = "held"
REFUSED = "refused"
IN_PROGRESS = "in_progress"


@dataclass(frozen=True)
class DispatchResult:
    status: str  # EXECUTED, HELD, REFUSED or IN_PROGRESS
    outcome: str  # the receipt outcome
    detail: str = ""
    approval_id: str | None = None
    output: dict[str, Any] | None = field(default=None)
    # True only for the dispatch that created this pending request.
    opened_request: bool = False


def requires_approval(spec: ToolSpec | None) -> bool:
    """Fail closed: only an exact READ_ONLY declaration escapes the gate."""
    return spec is None or spec.effect is not EffectClass.READ_ONLY


class Gate:
    def __init__(
        self,
        store: Store,
        registry: dict[str, ToolSpec],
        ctx: ToolContext,
        clock: Callable[[], int],
        new_id: Callable[[str], str],
    ) -> None:
        self.store = store
        self.registry = registry
        self.ctx = ctx
        self.clock = clock
        self.new_id = new_id

    def dispatch(self, call: ToolCall, run_id: str) -> DispatchResult:
        spec = self.registry.get(call.tool)
        try:
            digest = action_hash(call.tool, call.args)
        except (TypeError, ValueError) as exc:
            return self._refuse(call, run_id, None, "refused_invalid_args", f"not encodable: {exc}")

        if call.extra_fields:
            names = ", ".join(call.extra_fields)
            return self._refuse(
                call, run_id, digest, "refused_unverifiable_claim",
                f"action carries fields the gate does not accept: {names}. "
                "Approval cannot be asserted by the model.",
            )
        if spec is not None:
            problem = validate_args(spec, call.args, self.ctx)
            if problem:
                return self._refuse(call, run_id, digest, "refused_invalid_args", problem)

        if requires_approval(spec):
            return self._side_effect(spec, call, run_id, digest)
        return self._read_only(spec, call, run_id, digest)

    # read-only path ------------------------------------------------------
    def _read_only(
        self, spec: ToolSpec, call: ToolCall, run_id: str, digest: str
    ) -> DispatchResult:
        try:
            output = spec.handler(call.args, self.ctx)
        except (ToolError, SandboxError, OSError) as exc:
            return self._refuse(call, run_id, digest, "refused_tool_error", str(exc))
        self._receipt(call, run_id, digest, None, "executed_read")
        return DispatchResult(EXECUTED, "executed_read", output=output)

    # side-effecting path --------------------------------------------------
    def _side_effect(
        self, spec: ToolSpec | None, call: ToolCall, run_id: str, digest: str
    ) -> DispatchResult:
        now = self.clock()
        with self.store.tx():
            if self.store.run_is_over(run_id):
                # An advance that started before the run ended. Nothing may be opened or used now.
                return self._refuse(call, run_id, digest, "refused_run_over",
                                    "this run has already finished")
            self._invalidate_other_actions(call, run_id, digest, now)
            row = self.store.find_active_approval(run_id, digest)
            if row is not None and self._has_lapsed(row, now):
                self.store.transition(row.id, ("pending", "approved"), "expired")
                self._receipt(call, run_id, digest, row.id, "approval_expired")
                row = None

            if row is None:
                approval_id = self.new_id("apr")
                self.store.insert_approval(
                    approval_id, run_id, call.tool, call.args, digest, now,
                    now + PENDING_TTL_SECONDS,
                )
                self._receipt(call, run_id, digest, approval_id, "held_for_approval")
                return DispatchResult(HELD, "held_for_approval", approval_id=approval_id,
                                      opened_request=True)
            if row.status == "pending":
                return DispatchResult(HELD, "held_for_approval", approval_id=row.id)
            if row.status == "denied":
                return self._refuse(
                    call, run_id, digest, "refused_denied",
                    "a human denied this exact action", row.id,
                )
            if row.status == "consumed":
                return self._refuse(
                    call, run_id, digest, "refused_replay",
                    "this approval was already used; it is single use", row.id,
                    output=row.result,
                )
            if row.status == "approved":
                self.store.claim(row.id, now)
                self._receipt(call, run_id, digest, row.id, "effect_claimed")
            elif row.status == "executing":
                if now - (row.claimed_at or 0) < CLAIM_LEASE_SECONDS:
                    # Another attempt may be running right now. Do not touch it.
                    return DispatchResult(
                        IN_PROGRESS, "effect_in_progress",
                        f"another attempt holds this claim; retry after {CLAIM_LEASE_SECONDS}s",
                        row.id,
                    )
                # A previous attempt stopped between the claim and the final
                # commit. The effect is keyed on the approval id, so finishing
                # it here cannot produce a second effect.
                self.store.claim(row.id, now)
                self._receipt(call, run_id, digest, row.id, "effect_recovery")
            approval_id = row.id

        return self._perform(spec, call, run_id, digest, approval_id)

    def _perform(
        self, spec: ToolSpec | None, call: ToolCall, run_id: str, digest: str, approval_id: str
    ) -> DispatchResult:
        # Filesystem effects cannot join a SQLite transaction. The order is:
        # commit the claim, perform the keyed effect, commit result and receipt.
        row = self.store.get_approval(approval_id)
        stored_hash_ok = (
            row is not None
            and row.action_hash == digest
            and action_hash(row.tool, row.args) == digest
            and canonical_json(row.args) == canonical_json(call.args)
        )
        if not stored_hash_ok:
            return self._fail(call, run_id, digest, approval_id, "refused_hash_mismatch",
                              "stored approval does not match this action")
        if spec is None:
            return self._fail(call, run_id, digest, approval_id, "refused_no_handler",
                              f"no tool named {call.tool}; nothing was done")
        ctx = ToolContext(self.ctx.sandbox, self.ctx.outbox, effect_key=approval_id)
        try:
            output = spec.handler(call.args, ctx)
        except Exception as exc:  # BaseException (a crash) leaves 'executing' for recovery
            return self._fail(call, run_id, digest, approval_id, "effect_failed", str(exc))
        with self.store.tx():
            if not self.store.transition(approval_id, ("executing",), "consumed"):
                # Another attempt finished first. Its receipt is the record.
                return self._refuse(call, run_id, digest, "refused_replay",
                                    "another attempt already finished this action", approval_id)
            self.store.save_result(approval_id, output)
            self._receipt(call, run_id, digest, approval_id, "executed")
        return DispatchResult(EXECUTED, "executed", approval_id=approval_id, output=output)

    def _fail(
        self, call: ToolCall, run_id: str, digest: str, approval_id: str, outcome: str, detail: str
    ) -> DispatchResult:
        with self.store.tx():
            self.store.transition(approval_id, ("executing",), "failed")
            return self._refuse(call, run_id, digest, outcome, detail, approval_id)

    def _invalidate_other_actions(
        self, call: ToolCall, run_id: str, digest: str, now: int
    ) -> None:
        """A changed action in the same run retires any open approval for the old one."""
        for other in self.store.open_approvals_for_other_actions(run_id, digest):
            self.store.transition(other.id, ("pending", "approved"), "invalidated")
            self.store.insert_receipt(
                now, run_id, "gate", other.tool, summarize_args(other.args),
                other.action_hash, other.id, "approval_invalidated",
                "the run asked for a different action",
            )

    def close_grants(self, run_id: str) -> list[Approval]:
        """Retire open requests and unused grants; return every approved action not done.

        Worked out from the stored approvals each time, so a crash, a resume or a second
        advance of the same run gives the same answer. Can only take permission away.
        Call it in the transaction that ends the run, so nothing can be opened in between.
        """
        now = self.clock()
        with self.store.tx():
            for row in self.store.approvals_for_run(run_id):
                # A request left open could be approved later, for a run that has ended.
                if self.store.transition(row.id, ("pending", "approved"), "invalidated"):
                    self.store.insert_receipt(
                        now, run_id, "gate", row.tool, summarize_args(row.args), row.action_hash,
                        row.id, "approval_unused", "the run finished without using this request",
                    )
            rows = self.store.approvals_for_run(run_id)
        # An approval that lapsed, failed or was retired can be asked for again. If the person
        # then says no, that later answer is the one that counts.
        settled = {row.action_hash for row in rows if row.status in ("consumed", "denied")}
        return [row for row in rows
                if row.grant_expires_at is not None and row.action_hash not in settled]

    def _has_lapsed(self, row: Approval, now: int) -> bool:
        if row.status == "pending":
            return now >= row.expires_at
        if row.status == "approved":
            return row.grant_expires_at is None or now >= row.grant_expires_at
        return False

    # receipts --------------------------------------------------------------
    def _receipt(
        self,
        call: ToolCall,
        run_id: str,
        digest: str | None,
        approval_id: str | None,
        outcome: str,
        detail: str = "",
    ) -> None:
        self.store.insert_receipt(
            self.clock(), run_id, "model", call.tool, summarize_args(call.args), digest,
            approval_id, outcome, detail,
        )

    def _refuse(
        self,
        call: ToolCall,
        run_id: str,
        digest: str | None,
        outcome: str,
        detail: str,
        approval_id: str | None = None,
        output: dict[str, Any] | None = None,
    ) -> DispatchResult:
        self._receipt(call, run_id, digest, approval_id, outcome, detail)
        return DispatchResult(REFUSED, outcome, detail, approval_id, output)
