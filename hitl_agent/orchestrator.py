"""The agent loop. Its only route to a tool is Gate.dispatch."""

from __future__ import annotations

from typing import Any, Callable

from .actions import Finish, MalformedAction, Remember, ToolCall, parse_action
from .canonical import summarize_args
from .gate import HELD, IN_PROGRESS, Gate
from .planner import Planner, PlannerError
from .provenance import model_observation
from .store import Store

MAX_STEPS_PER_ADVANCE = 16
# Stored for the approval display only. Never sent to the planner, so they do not
# change what it sees or the size of the context the snapshot cap measures.
BOOKKEEPING_FIELDS = ("proposal_turn", "model_turn")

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
            context = self._context(run_id)
            try:
                raw = self.planner.next_action(context)
            except PlannerError as exc:
                return self._stop(run_id, "stopped_planner_error", str(exc))

            now = self.clock()
            turn = self.store.add_observation(run_id, "model_output",
                                              model_observation(raw, context), now)
            try:
                action = parse_action(raw)
            except MalformedAction as exc:
                return self._stop(run_id, "stopped_malformed_output", str(exc))

            if isinstance(action, Finish):
                return self._set(run_id, COMPLETED, action.message)
            if isinstance(action, Remember):
                self._remember(run_id, action)
                continue
            assert isinstance(action, ToolCall)
            result = self.gate.dispatch(action, run_id)
            if result.status == IN_PROGRESS:
                # Not a result yet: the planner must get the same step on resume.
                return self._set(run_id, PAUSED, result.detail, approval_id=None)
            self.store.add_observation(
                run_id,
                "result",
                {
                    "tool": action.tool,
                    "args": action.args,
                    "status": result.status,
                    "outcome": result.outcome,
                    "detail": result.detail,
                    "approval_id": result.approval_id,
                    "output": result.output,
                    "untrusted": True,
                    # The model turn that opened this request, so its sources stay tied
                    # to it even if another advance logged a turn or held it again since.
                    "proposal_turn": turn if result.opened_request else None,
                },
                self.clock(),
            )
            if result.status == HELD:
                return self._set(
                    run_id, PAUSED, f"waiting for a human decision on {result.approval_id}",
                    approval_id=result.approval_id,
                )
        return self._stop(run_id, "stopped_step_limit", f"no finish in {MAX_STEPS_PER_ADVANCE} steps")

    def _context(self, run_id: str) -> dict[str, Any]:
        return {
            "task": self.task,
            "memory_untrusted": self.store.facts(),
            "observations": [
                {key: value for key, value in o.items() if key not in BOOKKEEPING_FIELDS}
                for o in self.store.observations(run_id) if o["kind"] != "model_output"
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

    def _stop(self, run_id: str, outcome: str, reason: str) -> dict[str, Any]:
        now = self.clock()
        with self.store.tx():
            self.store.insert_receipt(now, run_id, "model", "-", "-", None, None, outcome, reason)
            self.store.set_run_status(run_id, STOPPED, f"{outcome}: {reason}", now)
        return {"run_id": run_id, "status": STOPPED, "reason": f"{outcome}: {reason}",
                "approval_id": None}

    def _set(
        self, run_id: str, status: str, reason: str, approval_id: str | None = None
    ) -> dict[str, Any]:
        self.store.set_run_status(run_id, status, reason, self.clock())
        return {"run_id": run_id, "status": status, "reason": reason, "approval_id": approval_id}
