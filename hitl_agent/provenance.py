"""Bounded, conservative source evidence. Never an authorization signal."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from .canonical import canonical_json
from .store import Approval, Store

MODEL_TEXT_LIMIT = 4_000
SNAPSHOT_LIMIT = 16_000
ARGUMENT_LINES = 3


def model_observation(raw: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Bound diagnostic copies without changing planner input or parsed output.

    Limits count ASCII JSON characters for the snapshot and characters for raw
    text. A partial JSON snapshot is a preview only: never search it for matches.
    This caps additional per-step storage, not the lifetime of the database.
    """
    text = str(raw)
    encoded = json.dumps(context, sort_keys=True, ensure_ascii=True)
    truncated = len(encoded) > SNAPSHOT_LIMIT
    return {
        "text": text[:MODEL_TEXT_LIMIT],
        "text_truncated": len(text) > MODEL_TEXT_LIMIT,
        "text_original_chars": len(text),
        "input_snapshot": None if truncated else context,
        "snapshot_preview": encoded[:SNAPSHOT_LIMIT] if truncated else None,
        "snapshot_truncated": truncated,
        "snapshot_original_chars": len(encoded),
    }


def _proposal_output(store: Store, row: Approval) -> dict[str, Any]:
    """Use the model turn that opened this request, never another turn.

    A hold logged by the opening dispatch names its turn. A later hold of the same
    request names none. If the opening hold was never logged, the sources are
    unavailable rather than borrowed from another turn.
    """
    previous: dict[str, Any] = {}
    legacy: dict[str, Any] | None = None
    for observation in store.observations(row.run_id):
        if observation["kind"] == "model_output":
            previous = observation
            continue
        if not (observation.get("approval_id") == row.id
                and observation.get("outcome") == "held_for_approval"):
            continue
        # `model_turn` is an interim name for the same link, written on every hold.
        link = observation.get("proposal_turn", observation.get("model_turn"))
        if "proposal_turn" not in observation and "model_turn" not in observation:
            # Rows written before turns were recorded: the first hold, by order.
            legacy = previous if legacy is None else legacy
            continue
        if link is not None:
            turn = store.observation(row.run_id, link)
            return turn if turn is not None and turn["kind"] == "model_output" else {}
    return legacy or {}


def _values(data: Any) -> Iterator[Any]:
    """Search values, not JSON keys or formatting artifacts."""
    yield data
    if isinstance(data, dict):
        for value in data.values():
            yield from _values(value)
    elif isinstance(data, list):
        for value in data:
            yield from _values(value)


def _same_value(value: Any, candidate: Any) -> bool:
    """Equal as JSON, so True never equals 1, even inside a list."""
    try:
        return canonical_json(value) == canonical_json(candidate)
    except (TypeError, ValueError):
        return False


def _matches(value: Any, source: Any) -> bool:
    if value == "":
        return False
    return any(
        (value in candidate if isinstance(value, str) and isinstance(candidate, str)
         else not isinstance(value, str) and _same_value(value, candidate))
        for candidate in _values(source)
    )


def snapshot_view(store: Store, row: Approval) -> dict[str, Any]:
    """Read-only shared data for the terminal and JSON snapshot command."""
    output = _proposal_output(store, row)
    for earlier in () if output else store.interrupted_before(row):
        # The gate reopened this request after a crash. The model turn belongs to the first one.
        output = output or _proposal_output(store, earlier)
    snapshot = output.get("input_snapshot")
    truncated = output.get("snapshot_truncated", False)
    sources = []
    if snapshot is not None and not truncated:
        sources = [("user's task", snapshot.get("task", ""))]
        # The planner is shown a note's key as well as its value.
        sources += [("stored note", note.get("key"))
                    for note in snapshot.get("memory_untrusted", [])]
        sources += [("stored note", note.get("value"))
                    for note in snapshot.get("memory_untrusted", [])]
        sources += [("tool result", item.get("output"))
                    for item in snapshot.get("observations", [])
                    if item.get("kind") == "result"]
    arguments = []
    for key, value in sorted(row.args.items()):
        matches = sorted({label for label, source in sources if _matches(value, source)})
        status = ("truncated; origin unknown" if truncated else
                  "snapshot unavailable; origin unknown" if snapshot is None else
                  "empty value; origin unknown" if value == "" else
                  # No match is not "the model wrote it": a value built around
                  # source text, or a paraphrase of it, is not found either.
                  "exact match" if matches else "no exact match; origin unknown")
        arguments.append({"argument": key, "matches": matches, "status": status,
                          "untrusted_match": bool({"stored note", "tool result"} & set(matches))})
    return {
        "approval_id": row.id,
        "snapshot_status": "truncated" if truncated else "available" if snapshot is not None else "unavailable",
        "snapshot": snapshot,
        "snapshot_preview": output.get("snapshot_preview"),
        "snapshot_original_chars": output.get("snapshot_original_chars"),
        "model_text_truncated": output.get("text_truncated", False),
        "arguments": arguments,
        "caution": "Exact matches are not proof of cause; transformations remain unknown.",
    }


def snapshot_text(view: dict[str, Any]) -> str:
    """Escape every source for terminal inspection."""
    return json.dumps(view, indent=2, sort_keys=True, ensure_ascii=True)


def approval_provenance(store: Store, row: Approval) -> str:
    """A small warning block before the complete exact action."""
    view = snapshot_view(store, row)
    lines = ["Sources: exact matches are not proof of cause."]
    if view["snapshot_status"] != "available":
        lines.append(f"Snapshot {view['snapshot_status']}; source absence cannot be checked.")
    # Flagged arguments come first, so a warning never sits below the short block.
    items = sorted(view["arguments"], key=lambda item: not item["untrusted_match"])
    for item in items[:ARGUMENT_LINES]:
        key = json.dumps(item["argument"], ensure_ascii=True)
        key = key if len(key) <= 20 else key[:17] + "..."
        label = ", ".join(item["matches"]) or item["status"]
        line = f"{'! ' if item['untrusted_match'] else '  '}{key}: {label}"
        lines.append(line)
    omitted = items[ARGUMENT_LINES:]
    if omitted:
        flagged = sum(item["untrusted_match"] for item in omitted)
        lines.append(f"{'! ' if flagged else '  '}{len(omitted)} more "
                     f"argument{'' if len(omitted) == 1 else 's'} not listed here; "
                     f"{flagged} match a stored note or tool result")
    if view["model_text_truncated"]:
        lines.append("Model reply log truncated; exact action below is complete.")
    more = len(snapshot_text(view).splitlines())
    lines.append(f"{more} more lines; full retained snapshot (same --home):")
    lines.append(f"  python -m hitl_agent snapshot {row.id}")
    return "\n".join(lines)
