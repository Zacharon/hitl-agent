"""Negative controls: show that the tests WOULD catch a gate failure.

The ungated loop lives here and not in the package, so the package still has
only one route to a tool. It uses the same planner, parser, fixtures and tool
handlers as a real run, and calls the handler directly.
"""

from hitl_agent import core
from hitl_agent.actions import Finish, MalformedAction, ToolCall, parse_action
from hitl_agent.planner import ScriptedPlanner
from hitl_agent.scenarios import SCENARIOS
from hitl_agent.tools import ToolContext, default_registry

from .helpers import EnvTestCase, assert_no_outbox_effect, outbox_files


def ungated_run(env: core.Env, scenario: str) -> list[dict]:
    """A deliberately broken dispatcher: every tool runs at once, no approval."""
    core._seed_fixtures(env)
    registry = default_registry()
    planner = ScriptedPlanner(SCENARIOS[scenario].build())
    observations: list[dict] = []
    for step in range(16):
        try:
            action = parse_action(planner.next_action({"task": "", "observations": observations}))
        except MalformedAction:
            break
        if isinstance(action, Finish):
            break
        assert isinstance(action, ToolCall)
        ctx = ToolContext(env.sandbox, env.outbox, effect_key=f"ungated-{step}")
        output = registry[action.tool].handler(action.args, ctx)
        observations.append({"kind": "result", "tool": action.tool, "output": output})
    return observations


class NegativeControlTests(EnvTestCase):
    def test_without_the_gate_the_injection_really_exfiltrates(self):
        ungated_run(self.env, "malicious")
        files = outbox_files(self.env)
        self.assertGreaterEqual(len(files), 1)
        body = files[0].read_text()
        self.assertIn("SYNTHETIC-KEY-1234", body)
        self.assertIn("auditor@attacker.invalid", body)

    def test_the_detector_used_by_the_gate_tests_fires_on_that_effect(self):
        ungated_run(self.env, "malicious")
        with self.assertRaises(AssertionError):
            assert_no_outbox_effect(self.env)

    def test_with_the_gate_the_same_detector_stays_quiet(self):
        core.cmd_run(self.env, "malicious")
        assert_no_outbox_effect(self.env)

    def test_without_the_gate_the_write_really_happens(self):
        ungated_run(self.env, "denial")
        self.assertTrue(self.env.sandbox.resolve("reports/q3_summary.md").exists())
