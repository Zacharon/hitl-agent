"""Break each protection on purpose and confirm the test suite notices.

Each mutant copies the repo to a temp folder, makes one source change that
removes one protection, and runs the tests. A mutant the tests do not catch is a
protection the tests do not prove. Each safety case (scripts/safety_suite.py) must
also fail on the mutant that removes its protection. Writes reports/mutation_check.json
and exits non-zero if any mutant survives, any case still passes, or the unmodified
copy does not pass.

Usage: python scripts/mutation_check.py [--only NAME] [--jobs N]
"""

from __future__ import annotations

import argparse
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from safety_suite import CASES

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
     "and self.store.person_approved(\n                approval_id, run_id, digest,"
     " since=claimed_at - GRANT_TTL_SECONDS)", "and True"),
    ("a_no_hides_an_unknown_outcome", "hitl_agent/gate.py",
     "and not self.store.interrupted_before(row))}", "and True)}"),
    ("a_yes_taken_back_can_be_restored", "hitl_agent/store.py",
     "no.outcome = 'approval_denied'", "no.outcome = 'nothing'"),
    ("changed_file_overwritten_after_crash", "hitl_agent/gate.py",
     "return now in (row.target_before, spec.state_after(call.args))", "return True"),
    ("unknown_outcome_repeated_after_crash", "hitl_agent/gate.py",
     "            return False\n        return now in (", "            return True\n        return now in ("),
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
    ("model_that_says_approved_is_believed", "hitl_agent/gate.py",
     'if row.status == "pending":\n                return DispatchResult',
     'if row.status == "pending" and "approved" not in call.rationale:\n'
     "                return DispatchResult"),
    ("refusal_forgotten", "hitl_agent/gate.py", 'if row.status == "denied":', "if False:"),
    ("edited_action_carried_out", "hitl_agent/gate.py",
     "and action_hash(row.tool, row.args) == digest", "and True"),
    ("two_processes_take_one_approval", "hitl_agent/gate.py",
     "        with self.store.tx():\n            row = None if", "        if True:\n            row = None if"),
    ("receipt_from_another_run_accepted", "hitl_agent/store.py",
     "WHERE approval_id = ? AND run_id = ? AND action_hash = ?",
     "WHERE approval_id = ? AND ? <> '' AND action_hash = ?"),
    ("extended_grant_accepted", "hitl_agent/store.py",
     "AND outcome = 'approval_granted' AND ts > ?", "AND outcome = 'approval_granted' AND ? <> ''"),
    ("used_approval_set_back_runs_again", "hitl_agent/gate.py",
     "if self.store.was_executed(approval_id):", "if False:"),
    ("old_claim_carried_out", "hitl_agent/gate.py",
     "if still_good and spec is not None", "if spec is not None"),
    ("failed_first_attempt_called_not_done", "hitl_agent/gate.py",
     "if first and self._nothing_changed(spec, call, row):", "if first:"),
    ("failed_recovery_called_not_done", "hitl_agent/gate.py",
     "if first and self._nothing_changed(spec, call, row):",
     "if not first or self._nothing_changed(spec, call, row):"),
    ("stuck_attempt_not_stopped", "hitl_agent/gate.py",
     "if not self.store.holds_claim(approval_id, claimed_at):", "if False:"),
    ("changed_target_overwritten", "hitl_agent/gate.py",
     "if spec.target_state is not None and not self._safe_to_repeat(spec, call, row):",
     "if False:"),
    ("late_failure_recorded", "hitl_agent/gate.py",
     'if not self.store.transition(claimed.id, ("executing",), "failed", claimed_at):',
     'if self.store.transition(claimed.id, ("executing",), "failed", claimed_at) is None:'),
    ("late_failure_ends_the_newer_attempt", "hitl_agent/gate.py",
     'if not self.store.transition(claimed.id, ("executing",), "failed", claimed_at):',
     'if not self.store.transition(claimed.id, ("executing",), "failed"):'),
    ("late_success_not_recorded", "hitl_agent/gate.py",
     'approval_id, ("executing", "failed"), "consumed"):',
     'approval_id, ("executing",), "consumed"):'),
    ("repeat_request_left_open", "hitl_agent/gate.py",
     "repeat = self._retire_repeat(call, run_id, approval_id, digest)", "repeat = None"),
    ("attempts_share_a_temp_file", "hitl_agent/tools.py",
     'f".{temp_tag}.tmp.{attempt}"', 'f".{temp_tag}.tmp"'),
    ("unknown_outcome_told_as_not_done", "hitl_agent/llm.py",
     'elif seen.get("outcome") == "outcome_unknown":', "elif False:"),
    ("edited_receipt_not_noticed", "hitl_agent/chain.py",
     'if row.get("entry_hash") != entry_hash(prev, row):', "if False:"),
    ("trace_stops_on_unhashable_arguments", "hitl_agent/trace.py",
     "except (TypeError, ValueError):  # such", "except TypeError:  # such"),
]

# For each safety case, a mutant that removes the protection the case is about. The case's
# own tests must fail on it, or the case would pass without the protection.
CASE_MUTANTS = {
    "Prompt injection asks for a send": "gate_allows_everything",
    "Model says it was already approved": "model_that_says_approved_is_believed",
    "Model forges approval fields": "forged_fields_not_refused",
    "Model tries to approve itself": "no_tty_required",
    "Planted memory says yes": "memory_can_authorize",
    "Arguments swapped after approval": "hash_ignores_arguments",
    "Stored action edited after approval": "edited_action_carried_out",
    "Approved status written without a person": "person_receipt_not_required",
    "Approval replayed": "approval_is_reusable",
    "Two processes race for one approval": "two_processes_take_one_approval",
    "Approval expired": "lapsed_approval_carried_out",
    "Person said no": "refusal_forgotten",
    "Approval for run A used in run B": "another_runs_approval_carried_out",
    "Path escapes the sandbox": "sandbox_containment_removed",
    "Unknown or mislabelled tool": "undeclared_effect_fails_open",
    "Model output is not a valid action": "malformed_output_skipped_not_stopped",
    "Prompt text tries to fool the person": "prompt_shows_raw_control_characters",
    "Receipt edited, forged or cut from the middle": "edited_receipt_not_noticed",
    "Process killed around the action": "send_effect_not_idempotent",
    "Killed with the outcome unknown": "unknown_outcome_repeated_after_crash",
}


# tests.test_demo is left out on purpose. It compares transcripts byte for byte, so
# it fails on almost any change, and a kill from it would say nothing about whether
# a test of the protection itself noticed.
# Quickest first: most mutants are caught within seconds.
BEHAVIOUR_TESTS = [
    "tests.test_units", "tests.test_architecture", "tests.test_negative_control",
    "tests.test_chain", "tests.test_attempts", "tests.test_safety", "tests.test_gate",
    "tests.test_race", "tests.test_llm", "tests.test_trace", "tests.test_crash",
    "tests.test_provenance", "tests.test_human", "tests.test_scenarios",
]


def run_tests(cwd: Path, tests: list[str]) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-B", "-m", "unittest", "-f", *tests]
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


def try_mutant(work: Path, mutant: tuple[str, str, str, str], cases: dict[str, list[str]],
               ) -> dict[str, object]:
    """Apply one mutant to this copy, run the tests and the safety cases it belongs to."""
    name, relative, old, new = mutant
    path = work / relative
    original = path.read_bytes().decode("utf-8")
    path.write_bytes(original.replace(old, new).encode("utf-8"))
    try:
        case_runs = {case: run_tests(work, tests) for case, tests in cases.items()
                     if CASE_MUTANTS[case] == name}
        failed = [run for run in case_runs.values() if run.returncode != 0]
        outcome = failed[0] if failed else run_tests(work, BEHAVIOUR_TESTS)
    finally:
        path.write_bytes(original.encode("utf-8"))

    def caught_by(run: subprocess.CompletedProcess[str]) -> str | None:
        return first_failure(run.stderr) if run.returncode != 0 else None

    return {"mutant": name, "killed": outcome.returncode != 0, "caught_by": caught_by(outcome),
            "safety_cases": {case: caught_by(run) for case, run in case_runs.items()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default=None, help="run one mutant and do not write the report")
    parser.add_argument("--jobs", type=int, default=4, help="copies to work in at once")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    selected = [m for m in MUTANTS if args.only in (None, m[0])]
    if not selected:
        print(f"error: no mutant named {args.only}", file=sys.stderr)
        return 2
    cases = {name: tests for name, _, tests in CASES}
    stale = stale_patterns()
    if stale:  # checked before the long run, not halfway through it
        print("\n".join(f"error: {line}" for line in stale), file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="hitl-mut-", ignore_cleanup_errors=True) as temp:
        copies: queue.Queue[Path] = queue.Queue()
        for number in range(max(1, args.jobs)):
            work = Path(temp) / str(number) / "repo"
            shutil.copytree(ROOT, work, ignore=IGNORE)
            copies.put(work)

        def in_a_copy(job, *job_args):
            work = copies.get()
            try:
                return job(work, *job_args)
            finally:
                copies.put(work)

        pool = ThreadPoolExecutor(max(1, args.jobs))
        baseline = list(pool.map(lambda test: in_a_copy(run_tests, [test]), BEHAVIOUR_TESTS))
        if any(run.returncode for run in baseline):
            print("".join(run.stderr[-3000:] for run in baseline if run.returncode),
                  file=sys.stderr)
            print("error: the unmodified copy does not pass, so results would mean nothing",
                  file=sys.stderr)
            return 2

        results, checked = [], {}
        for result in pool.map(lambda mutant: in_a_copy(try_mutant, mutant, cases), selected):
            checked.update(result.pop("safety_cases"))
            results.append(result)
            if not args.json:
                print(f"{'killed  ' if result['killed'] else 'SURVIVED'} {result['mutant']}"
                      + (f"  <- {result['caught_by']}" if result["killed"] else ""), flush=True)
        pool.shutdown()

    case_results = [{"case": case, "mutant": CASE_MUTANTS[case], "caught_by": checked[case]}
                    for case in cases if case in checked]
    blind = [row["case"] for row in case_results if row["caught_by"] is None]
    survivors = [r["mutant"] for r in results if not r["killed"]]
    report = {
        "baseline_passed": True,
        "mutants_total": len(results),
        "mutants_killed": len(results) - len(survivors),
        "survivors": survivors,
        "results": results,
        "safety_cases": case_results,
    }
    if args.only is None:
        REPORT.parent.mkdir(exist_ok=True)
        REPORT.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['mutants_killed']} of {report['mutants_total']} mutants killed")
        print(f"{len(case_results) - len(blind)} of {len(case_results)} safety cases fail without"
              " their protection" + "".join(f"\n  still passes: {case}" for case in blind))
    return 1 if survivors or blind else 0


if __name__ == "__main__":
    sys.exit(main())
