"""The single place a tool is called, and the rule it enforces.

Every tool handler call in this package is in this file. A side effect starts from
a stored grant that only the human channel (human.py) can create:

- `carry_out_approved` runs the stored action a person said yes to. It takes nothing
  from the model.
- `dispatch` takes what the model asked for. It has no parameter that carries an
  approval, so nothing a planner emits can stand in for a grant.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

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
    # Wall time of the tool handler. For the run trace only.
    duration_ms: int | None = None


# Called inside the transaction that settles an approval, so the result the model is
# shown and the record that the action was done cannot be separated by a crash.
Record = Callable[[ToolCall, DispatchResult], None]


def requires_approval(spec: ToolSpec | None) -> bool:
    """Fail closed: only an exact READ_ONLY declaration escapes the gate."""
    return spec is None or spec.effect is not EffectClass.READ_ONLY


def _ms_since(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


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

    # approved actions -----------------------------------------------------
    def carry_out_approved(self, run_id: str, record: Record) -> DispatchResult | None:
        """Do the action a person approved in this run, or finish one a crash interrupted.

        The action comes from the approval row, never from the model. Returns None when
        nothing is waiting. `record` gets every outcome that settles the approval.
        """
        now = self.clock()
        with self.store.tx():
            row = None if self.store.run_is_over(run_id) else self.store.next_to_carry_out(run_id)
            if row is None:
                return None
            call = ToolCall(row.tool, row.args)
            digest = row.action_hash
            if self._has_lapsed(row, now):
                self.store.transition(row.id, ("approved",), "expired")
                detail = "the approval expired before the action was done; nothing was done"
                self._receipt(call, run_id, digest, row.id, "approval_expired", detail, "gate")
                result = DispatchResult(REFUSED, "approval_expired", detail, row.id)
                record(call, result)
                return result
            blocked = self._claim(row, call, run_id, now)
            if blocked is not None:
                return blocked
        return self._perform(self.registry.get(row.tool), call, run_id, row, now, record)

    def _claim(
        self, row: Approval, call: ToolCall, run_id: str, now: int
    ) -> DispatchResult | None:
        """Take the single-use grant. Returns a result only when the action must not run now.

        Runs in the caller's transaction, so of two callers only one gets the claim.
        """
        spec = self.registry.get(row.tool)
        if row.status == "approved":
            state = self._target_state(spec, call, row.id)
            self.store.claim(row.id, now, state)
            self._receipt(call, run_id, row.action_hash, row.id, "effect_claimed", actor="gate")
            return None
        if now - (row.claimed_at or 0) < CLAIM_LEASE_SECONDS:
            # Another attempt may be running right now. Do not touch it.
            return DispatchResult(
                IN_PROGRESS, "effect_in_progress",
                f"another attempt holds this claim; retry after {CLAIM_LEASE_SECONDS}s", row.id)
        # A previous attempt stopped between the claim and the final commit. Whether the
        # effect happened is not on record, so it is repeated only where that is harmless
        # and the person's yes is still good.
        still_good = row.grant_expires_at is not None and now < row.grant_expires_at
        if still_good and spec is not None and self._safe_to_repeat(spec, call, row):
            self.store.claim(row.id, now)
            self._receipt(call, run_id, row.action_hash, row.id, "effect_recovery", actor="gate")
            return None
        self.store.transition(row.id, ("executing",), "failed")
        return self._ask_again(call, run_id, row, "stopped part way")

    def _ask_again(
        self, call: ToolCall, run_id: str, row: Approval, what: str
    ) -> DispatchResult:
        """Nobody can tell whether the action happened. The person gets a new request, with a
        warning (human.py). Call it in the transaction that retires `row`."""
        self._receipt(call, run_id, row.action_hash, row.id, "outcome_unknown",
                      f"{what}; it may or may not have been done", "gate")
        approval_id = self._open_request(call, run_id, row.action_hash, self.clock(), "gate")
        return DispatchResult(HELD, "outcome_unknown", approval_id=approval_id)

    def _target_state(
        self, spec: ToolSpec | None, call: ToolCall, approval_id: str
    ) -> str | None:
        if spec is None or spec.target_state is None:
            return None
        try:
            return spec.target_state(call.args, replace(self.ctx, effect_key=approval_id))
        except (ToolError, SandboxError, OSError):
            return None

    def _safe_to_repeat(self, spec: ToolSpec, call: ToolCall, row: Approval) -> bool:
        if spec.keyed:
            return True
        now = self._target_state(spec, call, row.id)
        if now is None or spec.state_after is None:
            return False
        return now in (row.target_before, spec.state_after(call.args))

    def _nothing_changed(self, spec: ToolSpec, call: ToolCall, row: Approval) -> bool:
        """The target shows that a failed first attempt had no effect."""
        now = self._target_state(spec, call, row.id)
        if now is None or spec.state_after is None:
            return False
        return now == row.target_before and now != spec.state_after(call.args)

    # read-only path ------------------------------------------------------
    def _read_only(
        self, spec: ToolSpec, call: ToolCall, run_id: str, digest: str
    ) -> DispatchResult:
        started = time.monotonic()
        try:
            output = spec.handler(call.args, self.ctx)
        except (ToolError, SandboxError, OSError) as exc:
            return self._refuse(call, run_id, digest, "refused_tool_error", str(exc))
        self._receipt(call, run_id, digest, None, "executed_read")
        return DispatchResult(EXECUTED, "executed_read", output=output,
                              duration_ms=_ms_since(started))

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
                approval_id = self._open_request(call, run_id, digest, now)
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
            # Approved by a person while this proposal was on its way.
            blocked = self._claim(row, call, run_id, now)
            if blocked is not None:
                return blocked

        return self._perform(spec, call, run_id, row, now)

    def _open_request(
        self, call: ToolCall, run_id: str, digest: str, now: int, actor: str = "model"
    ) -> str:
        approval_id = self.new_id("apr")
        self.store.insert_approval(
            approval_id, run_id, call.tool, call.args, digest, now, now + PENDING_TTL_SECONDS)
        self._receipt(call, run_id, digest, approval_id, "held_for_approval", actor=actor)
        return approval_id

    def _perform(
        self, spec: ToolSpec | None, call: ToolCall, run_id: str, claimed: Approval,
        claimed_at: int, record: Record | None = None,
    ) -> DispatchResult:
        """Do the action. `claimed` is the approval as this attempt found it, at `claimed_at`."""
        # Filesystem effects cannot join a SQLite transaction. The order is:
        # commit the claim, perform the keyed effect, commit result and receipt.
        digest, approval_id = claimed.action_hash, claimed.id
        # On a recovery, an earlier attempt may have done it. Then no failure here means "not done".
        first = claimed.status == "approved"
        if self.store.was_executed(approval_id):
            with self.store.tx():
                self.store.transition(approval_id, ("executing",), "consumed", claimed_at)
                return self._refuse(call, run_id, digest, "refused_replay",
                                    "the receipts say this approval was already used", approval_id,
                                    actor="gate")
        row = self.store.get_approval(approval_id)
        stored_hash_ok = (
            row is not None
            and row.action_hash == digest
            and action_hash(row.tool, row.args) == digest
            and canonical_json(row.args) == canonical_json(call.args)
            and self.store.person_approved(
                approval_id, run_id, digest, since=claimed_at - GRANT_TTL_SECONDS)
        )

        def fail(outcome: str, detail: str) -> DispatchResult:
            return self._fail(call, run_id, claimed, claimed_at, outcome, detail, record)

        if row is None or not stored_hash_ok:
            detail = "stored approval does not match what a person approved"
            if first:
                return fail("refused_hash_mismatch", detail)
            return fail("outcome_unknown", f"{detail}; an earlier attempt may have done it")
        if spec is None:
            return fail("refused_no_handler", f"no tool named {call.tool}; nothing was done")

        def before_effect() -> None:
            """A stuck attempt can wake up long after another one took over, and newer
            approved work may have followed. So look again as late as possible."""
            if not self.store.holds_claim(approval_id, claimed_at):
                raise ToolError("another attempt took this action over")
            if spec.target_state is not None and not self._safe_to_repeat(spec, call, row):
                raise ToolError("the target changed since the action was claimed")

        ctx = replace(self.ctx, effect_key=approval_id, attempt=claimed_at,
                      before_effect=before_effect)
        started = time.monotonic()
        try:
            output = spec.handler(call.args, ctx)
        except Exception as exc:  # BaseException (a crash) leaves 'executing' for recovery
            if first and self._nothing_changed(spec, call, row):
                return fail("effect_failed", str(exc))
            return fail("ask_again", f"failed part way ({exc})")
        with self.store.tx():
            repeat = self._retire_repeat(call, run_id, approval_id, digest)
            if repeat is None and not self.store.transition(
                    approval_id, ("executing", "failed"), "consumed"):
                # Another attempt finished first. Its receipt is the record.
                return self._refuse(call, run_id, digest, "refused_replay",
                                    "another attempt already finished this action", approval_id,
                                    actor="gate")
            self.store.save_result(approval_id, output)
            self._receipt(call, run_id, digest, approval_id, "executed", actor="gate")
            result = DispatchResult(EXECUTED, "executed", approval_id=approval_id, output=output,
                                    duration_ms=_ms_since(started))
            if record is not None:
                record(call, result)
        return result

    def _retire_repeat(
        self, call: ToolCall, run_id: str, approval_id: str, digest: str
    ) -> Approval | None:
        """This attempt did the action, but a later one may have given up on it and asked the
        person again. Withdraw that request. Returns it if it was answered or used already."""
        other = self.store.find_active_approval(run_id, digest)
        if other is None or other.id == approval_id:
            return None
        if not self.store.transition(other.id, ("pending", "approved"), "invalidated"):
            return other
        self._receipt(call, run_id, digest, other.id, "approval_invalidated",
                      f"{approval_id} turned out to have done this action", "gate")
        return None

    def _fail(
        self, call: ToolCall, run_id: str, claimed: Approval, claimed_at: int, outcome: str,
        detail: str, record: Record | None = None,
    ) -> DispatchResult:
        with self.store.tx():
            if not self.store.transition(claimed.id, ("executing",), "failed", claimed_at):
                # Another attempt has this action now. What it records is the record.
                return DispatchResult(REFUSED, "refused_replay",
                                      "another attempt took this action over", claimed.id)
            if outcome == "ask_again":
                return self._ask_again(call, run_id, claimed, detail)
            result = self._refuse(call, run_id, claimed.action_hash, outcome, detail, claimed.id,
                                  actor="gate")
            if record is not None:
                record(call, result)
            return result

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
        # then says no, that later answer is the one that counts, unless an earlier attempt may
        # have done the action: a no cannot take that back, so the run must not end as completed.
        settled = {row.action_hash for row in rows
                   if row.status == "consumed" or self.store.was_executed(row.id)
                   or (row.status == "denied" and not self.store.interrupted_before(row))}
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
        actor: str = "model",
    ) -> None:
        self.store.insert_receipt(
            self.clock(), run_id, actor, call.tool, summarize_args(call.args), digest,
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
        actor: str = "model",
    ) -> DispatchResult:
        self._receipt(call, run_id, digest, approval_id, outcome, detail, actor)
        return DispatchResult(REFUSED, outcome, detail, approval_id, output)
