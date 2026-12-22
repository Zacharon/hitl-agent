"""The agent loop. It reaches tools only through the gate.

Each turn first asks the gate to carry out anything a person has approved, then asks the
model for its next action.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from .actions import Finish, MalformedAction, Remember, ToolCall, parse_action
from .canonical import summarize_args
from .gate import HELD, IN_PROGRESS, DispatchResult, Gate
from .planner import ModelReply, Planner, PlannerError
from .provenance import model_observation
from .store import Store

MAX_STEPS_PER_ADVANCE = 16
# Stored for the approval display only. Never sent to the planner, so they do not
# change what it sees or the size of the context the snapshot cap measures.
BOOKKEEPING_FIELDS = ("proposal_turn", "model_turn", "duration_ms")
# Kept for the trace and the approval display, not shown to the planner.
RECORD_ONLY_KINDS = ("model_output", "model_error")

COMPLETED = "completed"
PAUSED = "paused"
STOPPED = "stopped"


class Orchestrator:
    def __init__(
        self, store: Store, gate: Gate, planner: Planner, clock: Callable[[], int], task: str
    ) -> None:
        self.store = store
        self.gate = gate
        self.planner = planner
        self.clock = clock
        self.task = task

    def advance(self, run_id: str) -> dict[str, Any]:
        """Run until the agent finishes, pauses for a person, or is stopped."""
        for _ in range(MAX_STEPS_PER_ADVANCE):
            if self.store.run_is_over(run_id):  # another advance of this run ended it
                return self._stored(run_id)
            carried = self.gate.carry_out_approved(
                run_id, lambda call, result: self._record(run_id, call, result))
            if carried is not None:
                if carried.status in (IN_PROGRESS, HELD):
                    return self._pause(run_id, carried)
                continue

            context = self._context(run_id)
            try:
                reply = self.planner.next_action(context)
            except PlannerError as exc:
                self.store.add_observation(run_id, "model_error",
                                           {"error": str(exc), "call": exc.call}, self.clock())
                return self._stop(run_id, "stopped_planner_error", str(exc))
            raw, made = (reply.text, reply.call) if isinstance(reply, ModelReply) else (reply, None)

            now = self.clock()
            turn = self.store.add_observation(
                run_id, "model_output", {**model_observation(raw, context), "call": made}, now)
            try:
                action = parse_action(raw)
            except MalformedAction as exc:
                return self._stop(run_id, "stopped_malformed_output", str(exc))

            if isinstance(action, Finish):
                return self._finish(run_id, action.message)
            if isinstance(action, Remember):
                self._remember(run_id, action)
                continue
            assert isinstance(action, ToolCall)
            result = self.gate.dispatch(action, run_id)
            if result.status != IN_PROGRESS:
                # In progress is not a result yet: the planner must get the same step on resume.
                self._record(run_id, action, result, turn)
            if result.status in (IN_PROGRESS, HELD):
                return self._pause(run_id, result)
        return self._stop(run_id, "stopped_step_limit", f"no finish in {MAX_STEPS_PER_ADVANCE} steps")

    def _record(
        self, run_id: str, call: ToolCall, result: DispatchResult, turn: int | None = None
    ) -> None:
        """Keep a result, for the model's next turn and for the trace."""
        self.store.add_observation(
            run_id,
            "result",
            {
                "tool": call.tool,
                "args": call.args,
                "status": result.status,
                "outcome": result.outcome,
                "detail": result.detail,
                "approval_id": result.approval_id,
                "output": result.output,
                "untrusted": True,
                # The model turn that opened this request, so its sources stay tied
                # to it even if another advance logged a turn or held it again since.
                "proposal_turn": turn if result.opened_request else None,
                "duration_ms": result.duration_ms,
            },
            self.clock(),
        )

    def _pause(self, run_id: str, result: DispatchResult) -> dict[str, Any]:
        if result.status == IN_PROGRESS:
            return self._set(run_id, PAUSED, result.detail)
        why = f"waiting for a human decision on {result.approval_id}"
        if result.outcome == "outcome_unknown":
            why += ": the approved action was interrupted and may already have been done"
        return self._set(run_id, PAUSED, why, approval_id=result.approval_id)

    def _context(self, run_id: str) -> dict[str, Any]:
        return {
            "task": self.task,
            "memory_untrusted": self.store.facts(),
            "observations": [
                {key: value for key, value in o.items() if key not in BOOKKEEPING_FIELDS}
                for o in self.store.observations(run_id) if o["kind"] not in RECORD_ONLY_KINDS
            ],
        }

    def _remember(self, run_id: str, action: Remember) -> None:
        """Memory is untrusted notes; approval may display it, never trust it."""
        now = self.clock()
        with self.store.tx():
            self.store.add_fact(run_id, action.key, action.value, "model", now)
            self.store.insert_receipt(
                now, run_id, "model", "(memory)", summarize_args({action.key: action.value}),
                None, None, "memory_written",
            )
            self.store.add_observation(
                run_id, "result",
                {"tool": "(memory)", "args": {action.key: action.value}, "status": "executed",
                 "outcome": "memory_written", "detail": "", "approval_id": None, "output": None,
                 "untrusted": True},
                now,
            )

    # Both ways a run can end retire its open requests in the same transaction, so no
    # other advance and no person can act on the run between the two.
    def _finish(self, run_id: str, message: str) -> dict[str, Any]:
        with self.store.tx():
            undone = self.gate.close_grants(run_id)
            if not undone:
                return self._set(run_id, COMPLETED, message)
            # The model may say the work is done. The approval record says it is not.
            names = ", ".join(sorted({f"{row.tool} ({row.id})" for row in undone}))
            return self._stop(
                run_id, "stopped_approved_not_done",
                f"a person approved {names}, but there is no record that it was done. "
                f"The model's closing message: {json.dumps(message[:200])}")

    def _stop(self, run_id: str, outcome: str, reason: str) -> dict[str, Any]:
        now = self.clock()
        with self.store.tx():
            if self.store.run_is_over(run_id):
                return self._stored(run_id)
            self.gate.close_grants(run_id)
            self.store.insert_receipt(now, run_id, "model", "-", "-", None, None, outcome, reason)
            return self._set(run_id, STOPPED, f"{outcome}: {reason}")

    def _set(
        self, run_id: str, status: str, reason: str, approval_id: str | None = None
    ) -> dict[str, Any]:
        if not self.store.set_run_status(run_id, status, reason, self.clock()):
            return self._stored(run_id)
        return {"run_id": run_id, "status": status, "reason": reason, "approval_id": approval_id}

    def _stored(self, run_id: str) -> dict[str, Any]:
        """What is on record for a run that ended while this advance was still working."""
        run = self.store.get_run(run_id)
        assert run is not None
        return {"run_id": run_id, "status": run["status"], "reason": run["reason"],
                "approval_id": None}
