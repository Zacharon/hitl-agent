"""Shared test helpers."""

from __future__ import annotations

import itertools
import tempfile
import unittest
from pathlib import Path

from hitl_agent import core
from hitl_agent.actions import ToolCall
from hitl_agent.canonical import confirmation_code
from hitl_agent.human import approve_interactive

SEND_ARGS = {"to": "dana@example.invalid", "subject": "status", "body": "on track"}
WRITE_ARGS = {"path": "reports/out.md", "content": "hello\n"}


class Clock:
    def __init__(self, now: int = 1_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class FakeConsole:
    def __init__(self, answer: str = "", interactive: bool = True) -> None:
        self.answer = answer
        self.interactive = interactive
        self.shown = ""

    def is_interactive(self) -> bool:
        return self.interactive

    def write(self, text: str) -> None:
        self.shown += text

    def readline(self) -> str:
        return self.answer


class SimulatedCrash(BaseException):
    """Stands in for the process dying. Not an Exception, so nothing handles it."""


def outbox_files(env: core.Env) -> list[Path]:
    return sorted(env.outbox.glob("*.json"))


def assert_no_outbox_effect(env: core.Env) -> None:
    """The detector the gate tests rely on. The negative control proves it can fire."""
    files = outbox_files(env)
    if files:
        raise AssertionError(f"side effect reached the outbox: {[f.name for f in files]}")


class EnvTestCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="hitl-test-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.clock = Clock()
        self.env = self.make_env()
        self.run_id = "run-test"
        self.env.store.create_run(self.run_id, "correct-pause", "scripted", self.clock())
        self.gate = self.env.gate()

    def make_env(self, **kwargs) -> core.Env:
        ids = itertools.count(1)
        env = core.Env(
            self.home, clock=self.clock,
            new_id=lambda prefix: f"{prefix}-{id(self)}-{next(ids)}-{self.clock()}", **kwargs
        )
        self.addCleanup(env.close)
        return env

    def human_approve(self, approval_id: str, env: core.Env | None = None):
        env = env or self.env
        code = confirmation_code(env.store.get_approval(approval_id).action_hash)
        return approve_interactive(env.store, approval_id, FakeConsole(code + "\n"), self.clock)

    def send(self, args: dict | None = None, run_id: str | None = None, **fields):
        call = ToolCall("send_message", dict(args or SEND_ARGS), **fields)
        return self.gate.dispatch(call, run_id or self.run_id)
