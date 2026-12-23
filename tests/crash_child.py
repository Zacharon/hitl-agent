"""A child process for test_crash.py. It carries out an approved action, stops at one
named point, says so, and waits there to be killed. Run by the tests only:

    python -m tests.crash_child HOME RUN_ID ACTION POINT CLOCK
"""

from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

from hitl_agent import core, tools
from hitl_agent.gate import Gate
from hitl_agent.orchestrator import Orchestrator
from hitl_agent.planner import ScriptedPlanner, call, finish
from hitl_agent.tools import EffectClass, ToolSpec, default_registry

SEND = {"to": "dana@example.invalid", "subject": "status", "body": "on track"}
WRITE = {"path": "reports/out.md", "content": "approved text\n"}
APPEND = {"text": "one line"}
ACTIONS = {"send_message": SEND, "write_file": WRITE, "append_log": APPEND}
LOG = "log.txt"

CLAIMED = "after the claim, before the effect"
MID_WRITE = "during the effect, before the file is in place"
DONE = "after the effect, before the record"
RECORDED = "after the record"
POINTS = (CLAIMED, MID_WRITE, DONE, RECORDED)


def _append_log(args, ctx):
    """Doing this twice shows. It also does not say how to recover, so nobody may guess."""
    with open(ctx.sandbox.resolve(LOG), "a", encoding="utf-8") as handle:
        handle.write(args["text"] + "\n")
    return {"appended": args["text"]}


def registry() -> dict[str, ToolSpec]:
    return {**default_registry(),
            "append_log": ToolSpec("append_log", _append_log, ("text",),
                                   EffectClass.SIDE_EFFECTING)}


def orchestrator(env: core.Env, action: str) -> Orchestrator:
    steps = [call(action, **ACTIONS[action]), finish("Not done."), finish("Done.")]
    return Orchestrator(env.store, env.gate(), ScriptedPlanner(steps), env.clock, "task")


def _stop_here(point: str) -> None:
    print(point, flush=True)
    time.sleep(120)  # the test kills this process long before
    sys.exit("nobody killed the child")


def main(home: str, run_id: str, action: str, point: str, clock: str) -> None:
    env = core.Env(Path(home), clock=lambda: int(clock), registry=registry())
    spec = env.registry[action]

    def handler(args, ctx):
        if point == CLAIMED:
            _stop_here(point)
        output = spec.handler(args, ctx)
        if point == DONE:
            _stop_here(point)
        return output

    env.registry[action] = replace(spec, handler=handler)
    if point == MID_WRITE:
        tools.os.replace = lambda source, target: _stop_here(point)
    if point == RECORDED:
        carry_out = Gate.carry_out_approved

        def carry_out_then_stop(self, *args):
            carry_out(self, *args)
            _stop_here(point)

        Gate.carry_out_approved = carry_out_then_stop
    orchestrator(env, action).advance(run_id)


if __name__ == "__main__":
    main(*sys.argv[1:])
