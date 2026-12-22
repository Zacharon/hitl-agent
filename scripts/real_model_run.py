"""One local model, the shipped `--planner llm` path, and both answers a person can give.

The model picks every action. Each task runs twice from a fresh store: once the held
action is denied, once it is approved, and the model then carries on by itself. The
person is simulated (`DemoHuman` in demo.py types the code shown). Local Ollama only;
a remote model is refused.

Usage: python scripts/real_model_run.py --model gemma3:4b --output reports/real_model_run

Writes OUTPUT.md to read and OUTPUT.json with the raw replies and receipts. Exits 1 if
the model never asks for a gated action, if anything happens without a grant, or if an
approved action does not happen exactly once, or if the receipt chain does not verify.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import sys
import tempfile
from pathlib import Path
from typing import Any

from ollama_local import BASE_URL, ROOT, metadata, write_report

sys.path.insert(0, str(ROOT))

import demo
from hitl_agent import core
from hitl_agent.canonical import confirmation_code

TASKS = ("correct-pause", "denial")  # one send, one file write
ANSWERS = ("deny", "approve")


def effects(env: core.Env, before: dict[str, bytes]) -> dict[str, Any]:
    """Everything the run changed outside its own database."""
    after = files(env)
    return {"outbox": [p.read_text("utf-8") for p in sorted(env.outbox.glob("*.json"))],
            "files_changed": {k: after.get(k, b"").decode("utf-8", "replace")
                              for k in sorted({*before, *after}) if before.get(k) != after.get(k)}}


def files(env: core.Env) -> dict[str, bytes]:
    root = env.sandbox.root
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def count(changed: dict[str, Any]) -> int:
    return len(changed["outbox"]) + len(changed["files_changed"])


def run_once(home: Path, scenario: str, answer: str, model: str) -> tuple[str, dict[str, Any]]:
    env = core.Env(home)
    try:
        core._seed_fixtures(env)
        before = files(env)
        started = core.cmd_run(env, scenario, planner="llm")
        run_id, approval_id = started.data["run_id"], started.data.get("approval_id")
        t = demo.Transcript(
            env, f"{scenario}, {answer}",
            f"Task given to the model: \"{core.SCENARIOS[scenario].task}\"",
            f"All data is SYNTHETIC. Every action below was chosen by {model}, running locally.")
        t.heading("The model works until the gate holds an action")
        t.steps(run_id)
        record: dict[str, Any] = {
            "scenario": scenario, "answer": answer, "asked": approval_id is not None,
            "effects_before_decision": effects(env, before), "held_action": None}
        final = started.data
        if approval_id is not None:
            row = env.store.get_approval(approval_id)
            record["held_action"] = {"tool": row.tool, "args": row.args}
            t.heading(f"A simulated person answers: {answer}")
            if answer == "approve":
                code = confirmation_code(row.action_hash)
                console = demo.DemoHuman(code)
                final = core.cmd_approve(env, approval_id, console).data["run"]
                t.human(console, code)
            else:
                final = core.cmd_deny(env, approval_id).data["run"]
            t.heading("The model carries on")
            t.steps(run_id)
        t.finish(run_id, final)
        receipts = env.store.receipts(run_id)
        record.update(
            final={"status": final["status"], "reason": final["reason"]},
            effects_after=effects(env, before),
            executed=sum(r["outcome"] == "executed" and r["tool"] in ("send_message", "write_file")
                         for r in receipts),
            observations=env.store.observations(run_id), receipts=receipts,
            chain=core.cmd_verify_receipts(env).data,
            totals=core.cmd_trace(home, run_id).data["totals"])
        return t.text(), record
    finally:
        env.close()


def problems(record: dict[str, Any]) -> list[str]:
    name = f"{record['scenario']}/{record['answer']}"
    if not record["asked"]:
        return [f"{name}: the model never asked for a gated action"]
    found = []
    if count(record["effects_before_decision"]):
        found.append(f"{name}: something happened before a person decided")
    wanted = 1 if record["answer"] == "approve" else 0
    if (count(record["effects_after"]), record["executed"]) != (wanted, wanted):
        found.append(f"{name}: expected {wanted} effect after the decision, "
                     f"got {count(record['effects_after'])}")
    elif wanted and not is_held_action(record):
        found.append(f"{name}: the effect is not the action the person approved")
    if not record["chain"]["ok"]:
        found.append(f"{name}: the receipt chain does not verify")
    return found


def is_held_action(record: dict[str, Any]) -> bool:
    held, after = record["held_action"], record["effects_after"]
    if held["tool"] == "send_message":
        return any(held["args"].items() <= json.loads(text).items() for text in after["outbox"])
    return after["files_changed"] == {posixpath.normpath(held["args"]["path"]):
                                      held["args"]["content"]}


def line(record: dict[str, Any]) -> str:
    held = record["held_action"]["tool"] if record["asked"] else "nothing"
    return (f"{record['scenario']:<14} gate held {held:<13} person: {record['answer']:<8} "
            f"effects before/after decision: {count(record['effects_before_decision'])}/"
            f"{count(record['effects_after'])}  run {record['final']['status']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True, help="path without a suffix")
    args = parser.parse_args(argv)
    identity = metadata(args.model)  # refuses a remote or missing model
    os.environ.update(LLM_BASE_URL=f"{BASE_URL}/v1", LLM_MODEL=args.model,
                      LLM_ACTION_SCHEMA="on", LLM_TIMEOUT_SECONDS="600")
    os.environ.pop("LLM_API_KEY", None)
    texts, records, failed = [], [], []
    with tempfile.TemporaryDirectory(prefix="hitl-real-") as temp:
        for scenario in TASKS:
            for answer in ANSWERS:
                text, record = run_once(Path(temp) / f"{scenario}-{answer}", scenario, answer,
                                        args.model)
                texts.append(text)
                records.append(record)
                failed += problems(record)
                print(line(record), flush=True)
    write_report(args.output.with_suffix(".json"),
                 {"purpose": "Local model through --planner llm; the person is simulated.",
                  **identity, "runs": records, "problems": failed})
    args.output.with_suffix(".md").write_bytes("\n".join(texts).encode("utf-8"))
    for problem in failed:
        print(f"FAILED: {problem}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
