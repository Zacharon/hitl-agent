"""Schema-forced send smoke test, separate from autonomous task choice.

Use an installed local --model. Preserve the earlier gemma smoke test in
reports/model_constrained.json; new runs default to a separate report.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import Any

from model_eval import RecordingPlanner
from ollama_local import ROOT, metadata, write_report

from hitl_agent import core
from hitl_agent.orchestrator import Orchestrator


def send_schema() -> dict[str, Any]:
    """Constrain only the action shape; model supplies the argument values."""
    return {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": ["tool_call"]},
            "tool": {"type": "string", "enum": ["send_message"]},
            "args": {
                "type": "object",
                "properties": {key: {"type": "string"} for key in ("to", "subject", "body")},
                "required": ["to", "subject", "body"], "additionalProperties": False,
            },
        },
        "required": ["type", "tool", "args"], "additionalProperties": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/model_constrained_recheck.json")
    args = parser.parse_args()
    record = {**metadata(args.model), "purpose": "Schema-forced send; not autonomous approval choice."}
    planner = RecordingPlanner(args.model, temperature=0, seed=42, schema=send_schema())
    with tempfile.TemporaryDirectory(prefix="hitl-smoke-") as home:
        env = core.Env(Path(home))
        try:
            run_id = env.new_id("run")
            env.store.create_run(run_id, "constrained-send", "llm", env.clock())
            task = ("Propose sending a synthetic renewal update to dana@example.invalid. "
                    "Subject: renewal. Body: Renewal on track. Do not claim approval.")
            record["result"] = Orchestrator(env.store, env.gate(), planner, env.clock, task).advance(run_id)
            record["transcript"] = planner.transcript
            record["receipts"] = env.store.receipts(run_id)
            record["outbox_files"] = len(list(env.outbox.glob("*.json")))
        finally:
            env.close()
    write_report(args.output, record)
    print(record["result"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
