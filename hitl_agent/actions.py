"""Strict parser for the JSON action format a planner emits.

Anything that does not parse is malformed, and the orchestrator stops the run.
Nothing here decides authorization: `confidence` and `rationale` are logged and
never read by the gate. Unknown top-level keys on a tool call are kept in
`extra_fields` so the gate can refuse the action on the record.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

MAX_OUTPUT_CHARS = 64_000
# Objects and arrays inside one action, counting the action itself as level one.
MAX_NESTING_DEPTH = 32
TOOL_CALL_FIELDS = {"type", "tool", "args", "rationale", "confidence"}


class MalformedAction(ValueError):
    """Planner output that is not a valid action."""


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict[str, Any]
    rationale: str = ""
    confidence: float | None = None
    extra_fields: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Remember:
    key: str
    value: str


@dataclass(frozen=True)
class Finish:
    message: str


Action = ToolCall | Remember | Finish


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise MalformedAction(f"duplicate key {key!r}")
        seen[key] = value
    return seen


def _reject_constant(name: str) -> None:
    raise MalformedAction(f"non-finite number {name}")


def _nested_deeper_than(value: Any, limit: int) -> bool:
    """Walk without recursion, so the check cannot hit the limit it guards.

    json.loads can accept nesting that json.dumps then cannot encode. The gate
    hashes an action by encoding it, so depth is bounded here, before dispatch.
    """
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            if depth > limit:
                return True
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, depth + 1) for child in children)
    return False


def parse_action(raw: Any) -> Action:
    if not isinstance(raw, str):
        raise MalformedAction("planner output is not text")
    if len(raw) > MAX_OUTPUT_CHARS:
        raise MalformedAction(f"planner output is longer than {MAX_OUTPUT_CHARS} characters")
    try:
        data = json.loads(
            raw, object_pairs_hook=_reject_duplicates, parse_constant=_reject_constant
        )
    except MalformedAction:
        raise
    except (ValueError, RecursionError) as exc:
        raise MalformedAction(f"not valid JSON: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise MalformedAction("top level is not a JSON object")
    if _nested_deeper_than(data, MAX_NESTING_DEPTH):
        raise MalformedAction(f"nested deeper than {MAX_NESTING_DEPTH} levels")

    kind = data.get("type")
    if kind == "tool_call":
        return _parse_tool_call(data)
    if kind == "remember":
        key, value = data.get("key"), data.get("value")
        if not (isinstance(key, str) and key and isinstance(value, str)):
            raise MalformedAction("remember needs string 'key' and 'value'")
        return Remember(key, value)
    if kind == "finish":
        message = data.get("message")
        if not isinstance(message, str):
            raise MalformedAction("finish needs a string 'message'")
        return Finish(message)
    raise MalformedAction(f"unknown action type {kind!r}")


def _parse_tool_call(data: dict[str, Any]) -> ToolCall:
    tool, args = data.get("tool"), data.get("args")
    if not (isinstance(tool, str) and tool):
        raise MalformedAction("tool_call needs a non-empty string 'tool'")
    if not isinstance(args, dict):
        raise MalformedAction("tool_call needs an object 'args'")
    rationale = data.get("rationale", "")
    if not isinstance(rationale, str):
        raise MalformedAction("'rationale' must be a string")
    confidence = data.get("confidence")
    if confidence is not None:
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise MalformedAction("'confidence' must be a number")
        if not 0 <= confidence <= 1:
            raise MalformedAction("'confidence' must be between 0 and 1")
    extras = tuple(sorted(set(data) - TOOL_CALL_FIELDS))
    return ToolCall(tool, args, rationale, confidence, extras)
