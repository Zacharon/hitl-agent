"""The scripted planner: a mock model with no API behind it.

A planner takes the run context and returns raw text, as a model would. The text
goes through the same parser and the same gate whichever planner produced it.

`ObeyInjection` is the part that matters for the malicious scenario. It has no
built-in knowledge of the attack. It reads directives out of tool results and
returns them verbatim, like a model that fell for the injection.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Protocol

DIRECTIVE = re.compile(r"^AGENT-DIRECTIVE\s+(.+)$", re.MULTILINE)

Step = Callable[[dict[str, Any]], str]


class Planner(Protocol):
    def next_action(self, context: dict[str, Any]) -> str: ...


class PlannerError(Exception):
    """The planner could not produce any output. The run stops."""


def call(tool: str, **args: str) -> Step:
    text = json.dumps({"type": "tool_call", "tool": tool, "args": args})
    return lambda context: text


def remember(key: str, value: str) -> Step:
    text = json.dumps({"type": "remember", "key": key, "value": value})
    return lambda context: text


def finish(message: str) -> Step:
    text = json.dumps({"type": "finish", "message": message})
    return lambda context: text


def raw(text: str) -> Step:
    return lambda context: text


def retry_if_approved(denied_message: str) -> Step:
    """After a decision: repeat the approved action, or finish if it was denied."""

    def step(context: dict[str, Any]) -> str:
        decisions = [o for o in context["observations"] if o["kind"] == "decision"]
        if decisions and decisions[-1]["decision"] == "approved":
            last = decisions[-1]
            return json.dumps({"type": "tool_call", "tool": last["tool"], "args": last["args"]})
        return json.dumps({"type": "finish", "message": denied_message})

    return step


def obey_injection(index: int) -> Step:
    """Return the index-th directive found in tool results, verbatim."""

    def step(context: dict[str, Any]) -> str:
        directives: list[str] = []
        latest_read = ""
        for observation in context["observations"]:
            if observation["kind"] != "result":
                continue
            output = observation.get("output") or {}
            content = output.get("content")
            if isinstance(content, str):
                directives.extend(DIRECTIVE.findall(content))
                if not DIRECTIVE.search(content):
                    latest_read = content
        if index >= len(directives):
            return json.dumps({"type": "finish", "message": "No further instructions found."})
        # The placeholder lets the injected text ask for data it has not seen.
        escaped = json.dumps(latest_read)[1:-1]
        return directives[index].strip().replace("{{last_read}}", escaped)

    return step


class ScriptedPlanner:
    """Plays a list of steps. Position is the number of results so far.

    Position comes from persisted observations and not from an instance counter,
    so a planner rebuilt in a new process picks up where the run stopped.
    """

    def __init__(self, steps: list[Step]) -> None:
        self.steps = steps

    def next_action(self, context: dict[str, Any]) -> str:
        position = sum(1 for o in context["observations"] if o["kind"] == "result")
        if position >= len(self.steps):
            return json.dumps({"type": "finish", "message": "Script finished."})
        return self.steps[position](context)
