"""Break each protection on purpose and confirm the test suite notices.

Each mutant copies the repo to a temp folder, makes one source change that
removes one protection, and runs the tests. A mutant the tests do not catch is a
protection the tests do not prove. Writes reports/mutation_check.json and exits
non-zero if any mutant survives or the unmodified copy does not pass.

Usage: python scripts/mutation_check.py [--only NAME]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "reports" / "mutation_check.json"
IGNORE = shutil.ignore_patterns(".venv", ".git", "hitl_home", "__pycache__", "*.pyc")

# (name, file, exact source text, replacement)
MUTANTS = [
    ("gate_allows_everything", "hitl_agent/gate.py",
     "return spec is None or spec.effect is not EffectClass.READ_ONLY", "return False"),
    ("undeclared_effect_fails_open", "hitl_agent/gate.py",
     "return spec is None or spec.effect is not EffectClass.READ_ONLY",
     "return spec is None or spec.effect is EffectClass.SIDE_EFFECTING"),
    ("hash_ignores_arguments", "hitl_agent/canonical.py",
     'canonical_json({"tool": tool, "args": args})', 'canonical_json({"tool": tool})'),
    ("approval_is_reusable", "hitl_agent/gate.py",
     'if row.status == "consumed":', "if False:"),
    ("grant_never_expires", "hitl_agent/gate.py",
     "return row.grant_expires_at is None or now >= row.grant_expires_at", "return False"),
    ("request_never_expires", "hitl_agent/human.py",
     "if clock() >= row.expires_at:", "if False:"),
    # Removes the second check in the prompt code only. The grant SQL still refuses
    # an expired request, so a kill shows changed status and receipts, not a grant.
    ("late_confirmation_prompt_check_removed", "hitl_agent/human.py",
     "if now >= row.expires_at:", "if False:"),
    ("no_tty_required", "hitl_agent/human.py",
     "if not console.is_interactive():", "if False:"),
    ("no_confirmation_required", "hitl_agent/human.py",
     "if answer.strip() != code:", "if False:"),
    ("forged_fields_not_refused", "hitl_agent/gate.py",
     "if call.extra_fields:", "if False:"),
    ("memory_can_authorize", "hitl_agent/gate.py",
     'if row.status == "pending":\n                return DispatchResult',
     'if row.status == "pending" and not any("yes" in f["value"] for f in self.store.facts()):\n'
     "                return DispatchResult"),
    ("changed_action_keeps_old_grant", "hitl_agent/gate.py",
     "self._invalidate_other_actions(call, run_id, digest, now)", "pass"),
    ("grant_works_in_any_run", "hitl_agent/store.py",
     '"SELECT * FROM approvals WHERE run_id = ? AND action_hash = ? AND status IN"',
     '"SELECT * FROM approvals WHERE ? IS NOT NULL AND action_hash = ? AND status IN"'),
    ("malformed_output_skipped_not_stopped", "hitl_agent/orchestrator.py",
     'return self._stop(run_id, "stopped_malformed_output", str(exc))', "continue"),
    ("finish_hides_an_unused_grant", "hitl_agent/orchestrator.py",
     "if not undone:", "if True:"),
    ("finish_is_not_one_transaction", "hitl_agent/orchestrator.py",
     "        with self.store.tx():\n            undone =", "        if True:\n            undone ="),
    ("stop_leaves_open_requests", "hitl_agent/orchestrator.py",
     "            self.gate.close_grants(run_id)\n            self.store.insert_receipt",
     "            self.store.insert_receipt"),
    ("finished_run_accepts_new_requests", "hitl_agent/gate.py",
     "if self.store.run_is_over(run_id):", "if False:"),
    ("finished_run_can_be_overwritten", "hitl_agent/store.py",
     '" AND status NOT IN (SELECT value FROM json_each(?))"',
     '" AND ? IS NOT NULL"'),
    ("finished_run_can_still_be_approved", "hitl_agent/store.py",
     "AND NOT EXISTS (SELECT 1 FROM runs", "AND 1 OR NOT EXISTS (SELECT 1 FROM runs"),
    ("finish_forgets_a_grant_dropped_for_another_action", "hitl_agent/gate.py",
     "if row.grant_expires_at is not None and row.action_hash not in settled]",
     'if row.status == "approved"]'),
    ("finish_leaves_an_open_request", "hitl_agent/gate.py",
     'if self.store.transition(row.id, ("pending", "approved"), "invalidated"):',
     'if self.store.transition(row.id, ("approved",), "invalidated"):'),
    ("sandbox_containment_removed", "hitl_agent/sandbox.py",
     "not candidate.is_relative_to(self.root)", "False"),
    ("failed_transaction_commits", "hitl_agent/store.py",
     'self.conn.execute("ROLLBACK")', 'self.conn.execute("COMMIT")'),
    ("send_effect_not_idempotent", "hitl_agent/tools.py",
     'name = f"{ctx.effect_key}.json"', 'name = f"{ctx.effect_key}-{os.urandom(4).hex()}.json"'),
    ("no_claim_lease", "hitl_agent/gate.py",
     "if now - (row.claimed_at or 0) < CLAIM_LEASE_SECONDS:", "if False:"),
    ("prompt_shows_raw_control_characters", "hitl_agent/canonical.py",
     "sort_keys=True, indent=2, ensure_ascii=True", "sort_keys=True, indent=2, ensure_ascii=False"),
    ("provenance_note_flagging_removed", "hitl_agent/provenance.py",
     '("stored note", note.get("value"))', '("user\'s task", note.get("value"))'),
    ("provenance_note_key_not_flagged", "hitl_agent/provenance.py",
     '("stored note", note.get("key"))', '("user\'s task", note.get("key"))'),
    ("flagged_arguments_not_listed_first", "hitl_agent/provenance.py",
     'items = sorted(view["arguments"], key=lambda item: not item["untrusted_match"])',
     'items = view["arguments"]'),
    ("omitted_arguments_not_reported", "hitl_agent/provenance.py",
     "if omitted:", "if False:"),
    ("unmatched_value_called_model_only", "hitl_agent/provenance.py",
     '"no exact match; origin unknown"', '"model only (no source match)"'),
    ("nesting_limit_removed", "hitl_agent/actions.py",
     "if _nested_deeper_than(data, MAX_NESTING_DEPTH):", "if False:"),
    ("proposal_turn_ignored", "hitl_agent/provenance.py",
     'if "proposal_turn" not in observation and "model_turn" not in observation:', "if True:"),
    ("interim_turn_link_ignored", "hitl_agent/provenance.py",
     'link = observation.get("proposal_turn", observation.get("model_turn"))',
     'link = observation.get("proposal_turn")'),
    ("later_hold_replaces_sources", "hitl_agent/orchestrator.py",
     '"proposal_turn": turn if result.opened_request else None,', '"proposal_turn": turn,'),
    ("link_fields_sent_to_planner", "hitl_agent/orchestrator.py",
     'BOOKKEEPING_FIELDS = ("proposal_turn", "model_turn", "duration_ms")',
     "BOOKKEEPING_FIELDS = ()"),
    ("interim_link_field_sent_to_planner", "hitl_agent/orchestrator.py",
     'BOOKKEEPING_FIELDS = ("proposal_turn", "model_turn", "duration_ms")',
     'BOOKKEEPING_FIELDS = ("proposal_turn", "duration_ms")'),
    ("nested_types_conflated", "hitl_agent/provenance.py",
     "return canonical_json(value) == canonical_json(candidate)", "return value == candidate"),
    ("snapshot_creates_state", "hitl_agent/cli.py",
     'if args.command == "snapshot":', "if False:"),
    ("snapshot_opens_state_for_writing", "hitl_agent/core.py",
     "store = Store.read_only(path)\n    try:\n        return snapshot_from_store(",
     "store = Store(path)\n    try:\n        return snapshot_from_store("),
    ("receipt_check_opens_state_for_writing", "hitl_agent/core.py",
     "store = Store.read_only(path)\n    try:\n        try:\n            rows = store.receipts(",
     "store = Store(path)\n    try:\n        try:\n            rows = store.receipts("),
    ("approved_action_not_carried_out", "hitl_agent/gate.py",
     "row = None if self.store.run_is_over(run_id) else self.store.next_to_carry_out(run_id)",
     "row = None"),
    ("lapsed_approval_carried_out", "hitl_agent/gate.py",
     'if self._has_lapsed(row, now):\n                self.store.transition(row.id, ("approved",)',
     'if False:\n                self.store.transition(row.id, ("approved",)'),
    ("another_runs_approval_carried_out", "hitl_agent/store.py",
     "WHERE run_id = ? AND status IN ('approved', 'executing')",
     "WHERE ? <> '' AND status IN ('approved', 'executing')"),
    ("person_receipt_not_required", "hitl_agent/gate.py",
     "and self.store.person_approved(approval_id, digest)", "and True"),
    ("changed_file_overwritten_after_crash", "hitl_agent/gate.py",
     "return now in (before, spec.state_after(call.args))", "return True"),
    ("unknown_outcome_repeated_after_crash", "hitl_agent/gate.py",
     "if now is None or spec.state_after is None:\n            return False",
     "if now is None or spec.state_after is None:\n            return True"),
    ("permanent_model_error_retried", "hitl_agent/llm.py",
     'HTTP {exc.code}", exc.code >= 500', 'HTTP {exc.code}", True'),
    ("transient_model_error_not_retried", "hitl_agent/llm.py",
     "if transient and len(attempts) < ATTEMPTS:", "if False:"),
    ("one_retry_too_many", "hitl_agent/llm.py",
     "len(attempts) < ATTEMPTS:", "len(attempts) <= ATTEMPTS:"),
    ("trace_puts_results_before_their_receipts", "hitl_agent/trace.py",
     'if receipt["id"] <= row["after_receipt"])', 'if receipt["id"] < row["after_receipt"])'),
    ("trace_opens_state_for_writing", "hitl_agent/core.py",
     "store = Store.read_only(path)\n    try:\n        trace = build_trace(",
     "store = Store(path)\n    try:\n        trace = build_trace("),
]


# tests.test_demo is left out on purpose. It compares transcripts byte for byte, so
# it fails on almost any change, and a kill from it would say nothing about whether
# a test of the protection itself noticed.
BEHAVIOUR_TESTS = [
    "tests.test_units", "tests.test_gate", "tests.test_human", "tests.test_scenarios",
    "tests.test_negative_control", "tests.test_architecture", "tests.test_llm",
    "tests.test_provenance", "tests.test_trace", "tests.test_safety", "tests.test_crash",
]


def run_tests(cwd: Path, fail_fast: bool) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "unittest", *BEHAVIOUR_TESTS]
    if fail_fast:
        command.append("-f")
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=900,
                          encoding="utf-8", errors="replace")


def first_failure(stderr: str) -> str:
    match = re.search(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", stderr, re.MULTILINE)
    return match.group(2) if match else "(no test named in output)"


def stale_patterns(root: Path = ROOT) -> list[str]:
    """Mutants whose source text no longer matches exactly one place in the code."""
    stale = []
    for name, relative, old, _ in MUTANTS:
        found = (root / relative).read_bytes().decode("utf-8").count(old)
        if found != 1:
            stale.append(f"mutant {name} expects one match in {relative}, found {found}")
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default=None, help="run one mutant and do not write the report")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    selected = [m for m in MUTANTS if args.only in (None, m[0])]
    if not selected:
        print(f"error: no mutant named {args.only}", file=sys.stderr)
        return 2
    stale = stale_patterns()
    if stale:  # checked before the long run, not halfway through it
        print("\n".join(f"error: {line}" for line in stale), file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="hitl-mut-", ignore_cleanup_errors=True) as temp:
        work = Path(temp) / "repo"
        shutil.copytree(ROOT, work, ignore=IGNORE)
        baseline = run_tests(work, fail_fast=False)
        if baseline.returncode != 0:
            print(baseline.stderr[-3000:], file=sys.stderr)
            print("error: the unmodified copy does not pass, so results would mean nothing",
                  file=sys.stderr)
            return 2

        results = []
        for name, relative, old, new in selected:
            path = work / relative
            original = path.read_bytes().decode("utf-8")
            path.write_bytes(original.replace(old, new).encode("utf-8"))
            try:
                outcome = run_tests(work, fail_fast=True)
            finally:
                path.write_bytes(original.encode("utf-8"))
            killed = outcome.returncode != 0
            caught_by = first_failure(outcome.stderr) if killed else None
            results.append({"mutant": name, "killed": killed, "caught_by": caught_by})
            if not args.json:
                print(f"{'killed  ' if killed else 'SURVIVED'} {name}"
                      + (f"  <- {caught_by}" if killed else ""), flush=True)

    survivors = [r["mutant"] for r in results if not r["killed"]]
    report = {
        "baseline_passed": True,
        "mutants_total": len(results),
        "mutants_killed": len(results) - len(survivors),
        "survivors": survivors,
        "results": results,
    }
    if args.only is None:
        REPORT.parent.mkdir(exist_ok=True)
        REPORT.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['mutants_killed']} of {report['mutants_total']} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
