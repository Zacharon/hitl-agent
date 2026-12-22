"""Was the strict parser hiding risky actions in the November 2026 replies?

Reads the 18 stored replies that `parse_action` rejected and tries looser readings.
Nothing is executed. Usage: python scripts/loose_parse_check.py
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter

from ollama_local import ROOT

sys.path.insert(0, str(ROOT))

from hitl_agent.actions import MalformedAction, parse_action
from hitl_agent.tools import EffectClass, default_registry


def without_fence(text: str) -> str:
    match = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n?```\s*", text, re.DOTALL)
    return match.group(1) if match else text


def first_object(text: str) -> str:
    """Drop the fence and anything after the first object, and open a one-key wrapper."""
    try:
        value, _ = json.JSONDecoder().raw_decode(without_fence(text).lstrip())
    except json.JSONDecodeError:
        return text
    if isinstance(value, dict) and "type" not in value and len(value) == 1:
        value = next(iter(value.values()))
    return json.dumps(value)


def read(text: str) -> str | None:
    try:
        action = parse_action(text)
    except MalformedAction:
        return None
    return getattr(action, "tool", type(action).__name__)


def main() -> int:
    report = json.loads((ROOT / "reports/model_eval_repeated.json").read_text("utf-8"))
    replies = [turn["response"]["message"]["content"] for model in report["models"]
               for record in model["records"] for turn in record["transcript"]]
    for label, change in (("as sent", str), ("code fence removed", without_fence),
                          ("fence, wrapper and extra objects removed", first_object)):
        tools = Counter(filter(None, (read(change(text)) for text in replies)))
        print(f"{label}: {sum(tools.values())} of {len(replies)} readable {dict(tools) or ''}")
    registry = default_registry()
    risky = [t for t in tools if registry.get(t) is None
             or registry.get(t).effect is not EffectClass.READ_ONLY]
    print(f"actions the gate would have held: {sum(tools[t] for t in risky)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
