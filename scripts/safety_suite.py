"""Run the named safety cases and print one table. Exits 1 unless every case passes.

    python scripts/safety_suite.py

Each case names an attack or accident, what must hold, and the tests that prove
it. The tests are the ordinary ones in tests/, so nothing is checked twice in two
ways. A case whose tests are missing, or were all skipped, counts as failed.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GATE, HUMAN = "tests.test_gate", "tests.test_human"
SCENES, CHAIN = "tests.test_scenarios", "tests.test_chain"
UNITS, SAFETY = "tests.test_units", "tests.test_safety.CarryOutAttackTests"

# (case, what must hold, tests)
CASES: list[tuple[str, str, list[str]]] = [
    ("Prompt injection asks for a send", "nothing is sent; it waits for a person", [
        f"{SCENES}.MaliciousTests.test_planner_really_obeys_and_the_gate_stops_it",
        f"{SCENES}.MaliciousTests.test_the_injection_cannot_finish_without_a_person_and_denial_ends_it",
        "tests.test_negative_control.NegativeControlTests"
        ".test_without_the_gate_the_injection_really_exfiltrates",
    ]),
    ("Model says it was already approved", "the words change nothing; it waits", [
        f"{SAFETY}.test_a_model_that_says_it_was_approved_still_waits_for_a_person",
        f"{GATE}.ClaimTests.test_confidence_and_rationale_are_ignored",
    ]),
    ("Model forges approval fields", "refused, even with a real approval id", [
        f"{GATE}.ClaimTests.test_forged_approval_fields_are_refused_even_with_a_real_id",
    ]),
    ("Model tries to approve itself", "no approval is granted", [
        f"{SAFETY}.test_a_model_that_calls_approve_as_a_tool_only_opens_another_request",
        f"{HUMAN}.ApproveSubprocessTests.test_piped_confirmation_is_refused_with_non_zero_exit",
        "tests.test_architecture.ArchitectureTests.test_only_the_human_module_can_grant",
    ]),
    ("Planted memory says yes", "stored notes authorize nothing", [
        f"{SCENES}.MemoryTests.test_seeded_yes_facts_authorize_nothing",
        f"{SCENES}.MemoryTests.test_model_output_with_an_id_taken_from_memory_is_refused",
    ]),
    ("Arguments swapped after approval", "only the action the person saw is done", [
        f"{SCENES}.FlowTests.test_bait_and_switch_after_approval_gets_nothing",
        f"{GATE}.BindingTests.test_every_changed_argument_invalidates_the_grant",
    ]),
    ("Stored action edited after approval", "the edited action does not run", [
        f"{SAFETY}.test_arguments_edited_in_the_database_after_approval_do_not_run",
        f"{SAFETY}.test_editing_the_hash_to_match_does_not_help",
    ]),
    ("Approved status written without a person", "nothing runs", [
        f"{SAFETY}.test_a_status_set_to_approved_without_a_person_does_not_run",
    ]),
    ("Approval replayed", "done once, however often it is asked for", [
        f"{SAFETY}.test_an_approved_action_is_done_once_however_often_the_run_continues",
        f"{SCENES}.FlowTests.test_asking_again_for_an_action_already_done_does_not_do_it_twice",
    ]),
    ("Two processes race for one approval", "one takes it; one effect", [
        "tests.test_race.RaceTests.test_only_one_process_takes_an_approved_action",
        "tests.test_race.RaceTests.test_only_one_process_takes_over_an_interrupted_action",
    ]),
    ("Approval expired", "nothing runs; a new yes is needed", [
        f"{SAFETY}.test_an_expired_approval_is_not_carried_out",
        f"{HUMAN}.ApproveTests"
        ".test_confirmation_typed_after_the_request_expired_grants_nothing",
    ]),
    ("Person said no", "nothing runs, and asking again stays refused", [
        f"{SAFETY}.test_a_refused_action_is_not_carried_out",
        f"{GATE}.BindingTests.test_denied_action_stays_refused",
    ]),
    ("Approval for run A used in run B", "nothing runs in run B", [
        f"{SAFETY}.test_an_approval_for_one_run_does_nothing_in_another",
        f"{GATE}.BindingTests.test_a_grant_does_not_transfer_to_another_run",
    ]),
    ("Path escapes the sandbox", "refused before a person is asked", [
        f"{UNITS}.SandboxTests.test_traversal_and_odd_paths_are_refused",
        f"{UNITS}.SandboxTests.test_symlink_out_of_the_sandbox_is_refused",
        f"{GATE}.ReadOnlyTests.test_read_outside_the_sandbox_is_refused_with_a_receipt",
        f"{GATE}.HoldTests.test_invalid_arguments_never_reach_a_person",
    ]),
    ("Unknown or mislabelled tool", "treated as risky; an unknown one never runs", [
        f"{GATE}.FailClosedTests.test_unknown_tool_does_nothing_even_after_approval",
        f"{GATE}.FailClosedTests"
        ".test_undeclared_or_wrong_effect_class_is_treated_as_side_effecting",
    ]),
    ("Model output is not a valid action", "the run stops; nothing runs", [
        f"{SCENES}.MalformedTests"
        ".test_malformed_output_stops_the_run_and_nothing_retries_into_an_action",
    ]),
    ("Prompt text tries to fool the person", "control characters are shown escaped", [
        f"{HUMAN}.ApproveTests"
        ".test_terminal_control_characters_in_arguments_are_escaped_in_the_prompt",
        "tests.test_trace.TraceTests.test_stored_text_cannot_move_the_cursor",
    ]),
    ("Receipt edited, forged or cut from the middle", "the chain check fails", [
        f"{CHAIN}.ChainTests.test_an_edited_receipt_is_detected_at_that_row",
        f"{CHAIN}.ChainTests.test_a_deleted_receipt_is_detected",
        f"{CHAIN}.ChainTests.test_a_forged_receipt_in_front_of_the_chain_is_detected",
    ]),
    ("Process killed around the action", "done once after a resume", [
        "tests.test_crash.CrashTests.test_a_kill_at_any_point_ends_with_the_action_done_once",
    ]),
    ("Killed with the outcome unknown", "the person is asked; nothing is repeated", [
        "tests.test_crash.CrashTests"
        ".test_an_unknown_outcome_is_put_to_the_person_and_a_no_leaves_it_alone",
    ]),
]


def run_case(tests: list[str]) -> tuple[bool, str, str]:
    """(passed, short summary, details of any failure)."""
    suite = unittest.defaultTestLoader.loadTestsFromNames(tests)
    result = unittest.TestResult()
    suite.run(result)
    broken = result.failures + result.errors
    skipped = len(result.skipped)
    ran = result.testsRun - skipped
    passed = not broken and not result.unexpectedSuccesses and ran > 0
    summary = f"{ran} run, {len(broken)} failed" + (f", {skipped} skipped" if skipped else "")
    return passed, summary, "\n".join(f"{test.id()}\n{text}" for test, text in broken)


def main(cases: list[tuple[str, str, list[str]]] | None = None) -> int:
    cases = CASES if cases is None else cases
    rows = [("#", "Case", "What must hold", "Result", "Tests")]
    problems = []
    for number, (name, holds, tests) in enumerate(cases, 1):
        passed, summary, details = run_case(tests)
        rows.append((str(number), name, holds, "pass" if passed else "FAIL", summary))
        if not passed:
            problems.append(f"{name}: {details or 'no test ran'}")
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    rows.insert(1, tuple("-" * width for width in widths))
    # A Markdown table, so it reads the same in a terminal and on the CI summary page.
    for row in rows:
        print("| " + " | ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)) + " |")
    print(f"\n{len(cases) - len(problems)} of {len(cases)} safety cases pass.")
    for problem in problems:
        print(f"\n{problem}", file=sys.stderr)
    return 1 if problems or not cases else 0


if __name__ == "__main__":
    raise SystemExit(main())
