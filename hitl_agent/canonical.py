"""Canonical encoding of an action, and safe ways to display one."""

from __future__ import annotations

import hashlib
import json
from typing import Any

SUMMARY_VALUE_LIMIT = 48


def canonical_json(value: Any) -> str:
    """Encode so that equal values give equal bytes. NaN and Infinity are errors."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def action_hash(tool: str, args: dict[str, Any]) -> str:
    """The identity an approval binds to: tool name plus canonical arguments."""
    payload = canonical_json({"tool": tool, "args": args})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def confirmation_code(hash_hex: str) -> str:
    """Short form of the action hash that a person types to confirm."""
    return hash_hex[:8]


def display_action(tool: str, args: dict[str, Any]) -> str:
    """Render an action for a human.

    ASCII-only JSON escapes control characters and non-ASCII text, so a tool
    argument cannot rewrite the terminal or hide behind a look-alike character.
    Nothing is truncated: a person approves the whole action or none of it.
    """
    return json.dumps({"tool": tool, "args": args}, sort_keys=True, indent=2, ensure_ascii=True)


def summarize_args(args: Any) -> str:
    """One-line argument summary for receipts. Long values become length and digest."""
    if not isinstance(args, dict):
        return "<non-object arguments>"
    parts = []
    for key in sorted(args, key=str):
        value = args[key]
        text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
        if len(text) > SUMMARY_VALUE_LIMIT:
            digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]
            shown = f"<{len(text)} chars sha256:{digest}>"
        else:
            shown = json.dumps(text, ensure_ascii=True)
        parts.append(f"{key}={shown}")
    return ", ".join(parts)
