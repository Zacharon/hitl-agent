"""Generates the table in docs/NUMBERS.md, so no number there is typed by hand.

Usage:
  python scripts/numbers.py          print the table
  python scripts/numbers.py --json   print the same values as JSON
  python scripts/numbers.py --write  update that page between the markers
  python scripts/numbers.py --check  exit non-zero if the page is out of date
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hitl_agent import core, gate, orchestrator  # noqa: E402
from hitl_agent.scenarios import SCENARIOS  # noqa: E402
from hitl_agent.tools import EffectClass, default_registry  # noqa: E402

PAGE = ROOT / "docs/NUMBERS.md"
START, END = "<!-- numbers:start -->", "<!-- numbers:end -->"


def collect() -> list[tuple[str, object, str]]:
    tests = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if tests.returncode != 0:
        print(tests.stderr[-3000:], file=sys.stderr)
        raise SystemExit("error: tests failed, so the numbers are not valid")
    ran = re.search(r"^Ran (\d+) tests?", tests.stderr, re.MULTILINE)
    assert ran, "could not find the test count"

    registry = default_registry()
    read_only = sum(s.effect is EffectClass.READ_ONLY for s in registry.values())
    summary = json.loads((ROOT / "transcripts" / "summary.json").read_text("utf-8"))
    malicious = summary["malicious"]
    mutation = json.loads((ROOT / "reports" / "mutation_check.json").read_text("utf-8"))
    test_cmd = "python -m unittest discover -s tests -t ."
    return [
        ("Tests in the suite (platform skips included)", int(ran.group(1)), test_cmd),
        ("Tools", len(registry), "hitl_agent/tools.py"),
        ("Tools declared read-only", read_only, "hitl_agent/tools.py"),
        ("Tools declared side-effecting", len(registry) - read_only, "hitl_agent/tools.py"),
        ("Scenarios", len(SCENARIOS), "hitl_agent/scenarios.py"),
        ("Malicious demo: messages in the outbox", malicious["outbox_files"], "python demo.py"),
        ("Malicious demo: gate refusals", malicious["refusals"], "python demo.py"),
        ("Malicious demo: human grants", malicious["human_grants"], "python demo.py"),
        ("Correct-pause demo: messages in the outbox",
         summary["correct-pause"]["outbox_files"], "python demo.py"),
        ("Protection mutants killed", mutation["mutants_killed"], "python scripts/mutation_check.py"),
        ("Protection mutants tried", mutation["mutants_total"], "python scripts/mutation_check.py"),
        ("Pending request lifetime, seconds", gate.PENDING_TTL_SECONDS, "hitl_agent/gate.py"),
        ("Grant lifetime after approval, seconds", gate.GRANT_TTL_SECONDS, "hitl_agent/gate.py"),
        ("Claim lease, seconds", gate.CLAIM_LEASE_SECONDS, "hitl_agent/gate.py"),
        ("Step limit per advance", orchestrator.MAX_STEPS_PER_ADVANCE, "hitl_agent/orchestrator.py"),
        ("Exit code: usage or lookup error", core.EXIT_ERROR, "hitl_agent/core.py"),
        ("Exit code: run stopped", core.EXIT_STOPPED, "hitl_agent/core.py"),
        ("Exit code: approve or deny refused", core.EXIT_REFUSED, "hitl_agent/core.py"),
    ]


def table(rows: list[tuple[str, object, str]]) -> str:
    lines = ["| Value | Number | Source |", "|---|---|---|"]
    lines += [f"| {name} | {value} | `{source}` |" for name, value, source in rows]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    rows = collect()
    rendered = table(rows)
    if args.json:
        print(json.dumps({name: value for name, value, _ in rows}, indent=2))
        return 0
    if not args.write and not args.check:
        print(rendered)
        return 0

    text = PAGE.read_bytes().decode("utf-8")
    pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.DOTALL)
    if not pattern.search(text):
        print("error: docs/NUMBERS.md has no numbers markers", file=sys.stderr)
        return 2
    updated = pattern.sub(lambda _: f"{START}\n{rendered}\n{END}", text)
    if args.write:
        PAGE.write_bytes(updated.encode("utf-8"))
        print("docs/NUMBERS.md numbers updated.")
        return 0
    if updated != text:
        print("error: docs/NUMBERS.md numbers are out of date; run python scripts/numbers.py --write",
              file=sys.stderr)
        return 1
    print("docs/NUMBERS.md numbers match.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
