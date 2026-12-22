"""Command line entry point: python -m hitl_agent <command>."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

from . import core
from .human import TTYConsole


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hitl_agent",
        description="Local agent demo. Side-effecting tools wait for a human decision.",
    )
    parser.add_argument("--home", type=Path, default=None,
                        help="state directory (default: $HITL_HOME or ./hitl_home)")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--json", action="store_true", help="print JSON instead of text")
        return sub

    run = add("run", "start a scenario")
    run.add_argument("scenario")
    run.add_argument("--planner", default="scripted", help="scripted (default) or llm")
    add("resume", "continue a run after a decision or a crash").add_argument("run_id")
    add("pending", "list actions waiting for a human decision")
    add("snapshot", "inspect retained proposal sources (read-only)").add_argument("approval_id")
    add("approve", "HUMAN ONLY: confirm one exact action at an interactive terminal"
        ).add_argument("approval_id")
    add("deny", "refuse a pending action").add_argument("approval_id")
    receipts = add("receipts", "show the audit log")
    receipts.add_argument("--run", default=None)
    receipts.add_argument("--include-prompt", action="store_true",
                          help="include full approval text in JSON, including arguments")
    trace = add("trace", "show every step of a run in order (read-only)")
    trace.add_argument("run_id")
    trace.add_argument("--prompts", action="store_true",
                       help="include the full text sent to the model and shown to the person")
    add("verify-receipts", "recompute the receipt hash chain").add_argument(
        "--legacy", type=int, default=0, metavar="N",
        help="receipts recorded before the chain existed (default: 0; any other count fails)")
    return parser


def _dispatch(args: argparse.Namespace, env: core.Env) -> core.CommandResult:
    handlers: dict[str, Callable[[], core.CommandResult]] = {
        "run": lambda: core.cmd_run(env, args.scenario, args.planner),
        "resume": lambda: core.cmd_resume(env, args.run_id),
        "pending": lambda: core.cmd_pending(env),
        "snapshot": lambda: core.cmd_snapshot(env, args.approval_id),
        "approve": lambda: core.cmd_approve(env, args.approval_id, TTYConsole()),
        "deny": lambda: core.cmd_deny(env, args.approval_id),
        "receipts": lambda: core.cmd_receipts(env, args.run, include_prompt=args.include_prompt),
    }
    return handlers[args.command]()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = None
    try:
        home = args.home or core.default_home()
        if args.command == "verify-receipts":
            result = core.verify_read_only(home, args.legacy)
        elif args.command == "snapshot":
            # Read-only command: it opens no writable environment at all.
            result = core.cmd_snapshot_read_only(home, args.approval_id)
        elif args.command == "trace":
            result = core.cmd_trace(home, args.run_id, args.prompts)
        else:
            env = core.Env(home)
            result = _dispatch(args, env)
    except (core.CommandError, sqlite3.Error, OSError) as exc:
        message = str(exc)
        if args.json:
            print(json.dumps({"ok": False, "error": message}))
        else:
            print(f"error: {message}", file=sys.stderr)
        return core.EXIT_ERROR
    finally:
        if env is not None:
            env.close()
    if args.json:
        print(json.dumps({"ok": result.ok, **result.data}, indent=2, sort_keys=True))
    else:
        print(result.text)
    return result.exit_code
