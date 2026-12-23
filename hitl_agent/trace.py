"""Rebuild one run, step by step, from what is already stored. Reads only.

There is no second log. Observations hold what the model was sent and what came
back; receipts hold what the gate and the person decided. Each observation names
the last receipt written before it, and that puts the two in one order.
"""

from __future__ import annotations

import json
from typing import Any

from .actions import MalformedAction, ToolCall, parse_action
from .canonical import action_hash
from .chain import verify_chain
from .human import DENIED_BY, GRANTED_BY
from .store import Store

NOT_RECORDED = "not recorded"
PERSON_ACTORS = (GRANTED_BY, DENIED_BY, "cli")
PERSON_ANSWERS = ("approval_granted", "approval_denied")
MODEL_KINDS = ("model_output", "model_error")


def build_trace(store: Store, run_id: str, include_prompts: bool = False) -> dict[str, Any] | None:
    """The run as ordered steps plus totals, or None if there is no such run."""
    run = store.get_run(run_id)
    if run is None:
        return None
    everything = store.receipts(include_prompt=True)
    receipts = [row for row in everything if row["run_id"] == run_id]
    asked_at = {row["approval_id"]: row["ts"] for row in reversed(receipts)
                if row["outcome"] == "held_for_approval"}
    settled = {row["approval_id"] for row in receipts
               if row["outcome"] in PERSON_ANSWERS}
    steps: list[dict[str, Any]] = []
    shown = 0

    def show_receipts(until: int) -> None:
        nonlocal shown
        steps.extend(_receipt_step(receipt, asked_at, include_prompts)
                     for receipt in receipts[shown:until])
        shown = max(shown, until)

    for row in store.observation_rows(run_id):
        show_receipts(_last_receipt_before(row, receipts, shown))
        # The receipt of a decision already says everything its observation does.
        if row["kind"] == "decision" and row["body"].get("approval_id") in settled:
            continue
        steps.append(_observation_step(row, include_prompts))
    show_receipts(len(receipts))
    for number, step in enumerate(steps, 1):
        step["step"] = number
    chain = verify_chain(everything, sum(1 for row in everything if row["entry_hash"] is None))
    return {
        "run": run,
        "steps": steps,
        "totals": _totals(run, steps),
        "receipts_intact": chain["ok"],
        "receipts_problem": chain["reason"],
    }


def _last_receipt_before(
    row: dict[str, Any], receipts: list[dict[str, Any]], shown: int
) -> int:
    """How many receipts were written before this observation."""
    if row["after_receipt"] is not None:
        return sum(1 for receipt in receipts if receipt["id"] <= row["after_receipt"])
    # Rows from before that link existed: take everything from an earlier second, then
    # look for the receipt this result came from.
    count = max(shown, sum(1 for receipt in receipts if receipt["ts"] < row["ts"]))
    body = row["body"]
    for index in range(shown, len(receipts)):
        receipt = receipts[index]
        if row["kind"] == "decision":
            found = (receipt["approval_id"] == body.get("approval_id")
                     and receipt["outcome"] in PERSON_ANSWERS)
        else:
            found = row["kind"] == "result" and (
                (receipt["tool"], receipt["outcome"]) == (body.get("tool"), body.get("outcome")))
        if found:
            return max(count, index + 1)
    return count


def _receipt_step(
    row: dict[str, Any], asked_at: dict[str, int], include_prompts: bool
) -> dict[str, Any]:
    if row["actor"] in PERSON_ACTORS:
        kind = "person"
    else:
        kind = "gate" if row["tool"] != "-" else "run"  # a stop receipt names no tool
    step = {
        "kind": kind,
        "ts": row["ts"], "receipt": row["id"], "actor": row["actor"], "tool": row["tool"],
        "args_summary": row["args_summary"], "action_hash": row["action_hash"],
        "approval_id": row["approval_id"], "decision": row["outcome"], "detail": row["detail"],
    }
    if step["kind"] == "person":
        asked = asked_at.get(row["approval_id"])
        step["waited_seconds"] = None if asked is None else row["ts"] - asked
        if include_prompts:
            step["shown_to_person"] = row["prompt"]
    return step


def _observation_step(row: dict[str, Any], include_prompts: bool) -> dict[str, Any]:
    body = row["body"]
    head = {"ts": row["ts"], "observation": row["id"]}
    if row["kind"] in MODEL_KINDS:
        return {"kind": "model", **head, **_model_step(body, include_prompts)}
    if row["kind"] == "result":
        return {"kind": "result", **head, **{
            name: body.get(name) for name in
            ("tool", "args", "status", "outcome", "detail", "approval_id", "output", "duration_ms")}}
    return {"kind": row["kind"], **head, "body": body}


def _model_step(body: dict[str, Any], include_prompts: bool) -> dict[str, Any]:
    call = body.get("call")
    text = body.get("text")
    step: dict[str, Any] = {
        "output": text,
        "output_truncated": bool(body.get("text_truncated")),
        "error": body.get("error"),
        "proposed": _proposal(text),
        "model": None, "attempts": [], "prompt_sha256": None, "prompt_chars": None,
        "prompt_tokens": None, "completion_tokens": None, "duration_ms": None,
    }
    if call:
        step.update({name: call.get(name) for name in (
            "model", "attempts", "prompt_sha256", "prompt_chars", "prompt_tokens",
            "completion_tokens")})
        step["duration_ms"] = sum(
            attempt["duration_ms"] + attempt.get("waited_ms", 0) for attempt in call["attempts"])
        if include_prompts:
            step["prompt"] = call["prompt"]
            step["prompt_truncated"] = call["prompt_chars"] > len(call["prompt"])
    return step


def _proposal(text: str | None) -> dict[str, Any] | None:
    try:
        action = parse_action(text)
    except MalformedAction:
        return None
    if not isinstance(action, ToolCall):
        return None
    try:
        digest = action_hash(action.tool, action.args)
    except (TypeError, ValueError):  # such as half of a surrogate pair; the gate refuses it too
        digest = None
    return {"tool": action.tool, "args": action.args, "action_hash": digest}


def _totals(run: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any]:
    calls = [step for step in steps if step["kind"] == "model" and step["model"]]
    attempts = sum(len(step["attempts"]) for step in calls)

    def total(name: str) -> int | None:
        known = [step[name] for step in calls if step[name] is not None]
        return sum(known) if known else None

    return {
        "planner_turns": sum(1 for step in steps if step["kind"] == "model"),
        "model_calls": len(calls),
        "model_attempts": attempts,
        "model_retries": attempts - len(calls),
        "model_ms": total("duration_ms"),
        "prompt_tokens": total("prompt_tokens"),
        "completion_tokens": total("completion_tokens"),
        # A provider may leave the counts out, so a sum can cover only some calls.
        "calls_without_token_counts": sum(1 for step in calls if step["prompt_tokens"] is None),
        "actions_executed": sum(1 for step in steps if step["kind"] == "gate"
                                and step["decision"] == "executed"),
        "tool_ms": sum(step["duration_ms"] or 0 for step in steps if step["kind"] == "result"),
        "person_wait_seconds": sum(step.get("waited_seconds") or 0 for step in steps
                                   if step["kind"] == "person"
                                   and step["decision"] in PERSON_ANSWERS),
        "run_seconds": run["updated_at"] - run["created_at"],
    }


def render_trace(trace: dict[str, Any]) -> str:
    run, totals = trace["run"], trace["totals"]
    lines = [f"run {run['id']}  scenario {_safe(run['scenario'])}  planner {_safe(run['planner'])}",
             f"status {run['status']}" + (f": {_safe(run['reason'])}" if run["reason"] else "")]
    for step in trace["steps"]:
        lines.append("")
        lines.extend(_RENDER.get(step["kind"], _render_other)(step))
    lines += [
        "", "totals",
        f"  model calls {totals['model_calls']}, attempts {totals['model_attempts']},"
        f" retries {totals['model_retries']}, model time {_ms(totals['model_ms'])}",
        f"  tokens in {_known(totals['prompt_tokens'])}, out {_known(totals['completion_tokens'])}"
        + (f" ({totals['calls_without_token_counts']} calls reported none)"
           if totals["calls_without_token_counts"] else ""),
        f"  approved actions executed {totals['actions_executed']}, tool time {_ms(totals['tool_ms'])}",
        f"  waited for a person {totals['person_wait_seconds']}s, whole run {totals['run_seconds']}s",
        "  receipt chain intact" if trace["receipts_intact"]
        else f"  WARNING receipt chain broken: {trace['receipts_problem']}",
    ]
    return "\n".join(lines)


def _title(step: dict[str, Any], text: str) -> str:
    return f"{step['step']:>3}. {text}"


def _render_model(step: dict[str, Any]) -> list[str]:
    if step["model"]:
        lines = [_title(step, f"MODEL {_safe(step['model'])}  {_ms(step['duration_ms'])}"
                              f"  tokens in {_known(step['prompt_tokens'])}"
                              f" out {_known(step['completion_tokens'])}"),
                 f"     prompt   sha256 {step['prompt_sha256'][:16]}  {step['prompt_chars']} characters"]
        for number, attempt in enumerate(step["attempts"], 1):
            if attempt["error"]:
                wait = f", waited {_ms(attempt['waited_ms'])}" if "waited_ms" in attempt else ""
                lines.append(f"     attempt  {number} failed after {_ms(attempt['duration_ms'])}{wait}:"
                             f" {_safe(attempt['error'])}")
    else:
        lines = [_title(step, "PLANNER  (no model call recorded)")]
    if "prompt" in step:
        lines.append(f"     sent     {_safe(step['prompt'])}")
    if step["error"]:
        lines.append(f"     error    {_safe(step['error'])}")
    else:
        lines.append(f"     output   {_safe(step['output'])}"
                     + (" (cut short)" if step["output_truncated"] else ""))
    if step["proposed"]:
        digest = step["proposed"]["action_hash"]
        lines.append(f"     proposes {_safe(step['proposed']['tool'])}"
                     + (f"  action {digest[:12]}" if digest else ""))
    return lines


def _render_receipt(step: dict[str, Any]) -> list[str]:
    who = step["kind"].upper()
    waited = f"  after {step['waited_seconds']}s" if step.get("waited_seconds") is not None else ""
    lines = [_title(step, f"{who} {step['decision']}{waited}  (receipt {step['receipt']})"),
             f"     action   {_safe(step['tool'])} {_safe(step['args_summary'])}"
             + (f"  action {step['action_hash'][:12]}" if step["action_hash"] else "")
             + (f"  approval {step['approval_id']}" if step["approval_id"] else "")]
    if step["kind"] == "run":
        lines = [_title(step, f"RUN {step['decision']}  (receipt {step['receipt']})")]
    if step["detail"]:
        lines.append(f"     detail   {_safe(step['detail'])}")
    if step.get("shown_to_person"):
        lines.append(f"     shown    {_safe(step['shown_to_person'])}")
    return lines


def _render_result(step: dict[str, Any]) -> list[str]:
    lines = [_title(step, f"RESULT {_safe(step['tool'])} {step['status']}"
                          f" ({step['outcome']})  {_ms(step['duration_ms'])}")]
    if step["output"] is not None:
        lines.append(f"     output   {_safe(json.dumps(step['output'], sort_keys=True))}")
    elif step["detail"]:
        lines.append(f"     detail   {_safe(step['detail'])}")
    return lines


def _render_other(step: dict[str, Any]) -> list[str]:
    return [_title(step, step["kind"].upper()),
            f"     {_safe(json.dumps(step.get('body'), sort_keys=True))}"]


_RENDER = {"model": _render_model, "gate": _render_receipt, "person": _render_receipt,
           "run": _render_receipt, "result": _render_result}


def _safe(value: Any) -> str:
    """One line of plain ASCII: stored text must not be able to move the cursor."""
    return json.dumps(str(value), ensure_ascii=True)[1:-1].replace('\\"', '"')


def _known(value: Any) -> str:
    return NOT_RECORDED if value is None else str(value)


def _ms(value: int | None) -> str:
    return NOT_RECORDED if value is None else f"{value} ms"
