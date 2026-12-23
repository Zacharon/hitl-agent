# DIRECTION

The record of how this repo was directed and checked.

## 1. Goal brief

The owner's words, verbatim:

> agents-hitl — "An agent that does work and stops to ask at the right moment."
>   Orchestrator with 3–5 tools (file read, search, draft, etc.), persistent memory (SQLite or JSON), and a human-in-the-loop gate. Core rule, enforced in code not prompt: ANY side-effecting action (write, send, delete, spend) requires explicit human approval; model confidence or "the user already said yes earlier" never counts as approval. Fail closed. Include a transcript of a run where the agent correctly pauses, and one where a malicious tool result tries to skip the gate and is refused.

## 2. Decisions

| Decision | Alternatives | Why this one |
|---|---|---|
| Standard library only, including `unittest` | pytest | Nothing to install, so a fresh clone cannot break on a dependency. |
| No repo dependencies. `pywinpty` is used only in a throwaway venv for an optional check | Add it to requirements | Only one optional Windows check needs it. |
| `Gate.dispatch` has no approval parameter. It finds a grant by run id and action hash | Pass a token through the call | Nothing the model emits has a place to go, so there is no token to forge. |
| Effect class must be exactly `EffectClass.READ_ONLY` to skip approval | A list of gated tools | A new or mis-declared tool fails closed. |
| Unknown tools are held like any side effect, and do nothing if approved | Refuse at once | The brief's guidance treats unknown as side-effecting, and one rule is easier to check. |
| Top-level fields outside the schema get the action refused at the gate, and the run continues | Treat as malformed and stop | The transcript then shows the gate refusing a forged approval, with a receipt naming the fields. Broken JSON still stops the run. |
| The planner must ask for the action again after approval | Run the stored action at approval time | Keeps one path to a tool, and makes bait-and-switch testable: a changed request does not match the grant. Reversed on 2026-12-22, see section 11. |
| The malicious planner copies directives out of the tool result | Hard-code the attack in the script | A planner that ignores or scripts the injection proves nothing. A test changes the file and the planner's action changes with it. |
| Claim, keyed effect, then commit, with a claim lease | Single transaction; two-phase commit | Files cannot join a SQLite transaction. Keying on the approval id makes the retry safe. The lease was added after a test failure (section 4). |
| One outbox file per approval, named by its id | One append-only file | The brief's guidance says an outbox file. A per-approval file is atomic and idempotent by name, and an append needs a separate duplicate check. |
| Database and outbox sit outside the sandbox root | Everything in one folder | Even an approved `write_file` cannot reach the grant table or forge an outbox entry. |
| Confirmation is typing a code from the action hash | y/n | `y` gets typed by habit. The code ties the answer to this action. |
| The exact action is ASCII-escaped JSON with nothing truncated; source evidence is bounded | Pretty text | Terminal codes and look-alike characters in arguments cannot mislead the person. It is harder to read in other languages (listed in README). |
| Added a `resume` command, not in the suggested CLI | Recover only by re-running | A new run would have no grant, so crash recovery needs a way to continue the same run. |
| Added a `remember` action outside the gate | Make memory a gated tool | Asking a person about every note makes the agent unusable, and memory cannot authorize anything. The cost is in the README's known limits. |
| Deny is open to any caller. Approve is not | Human-only for both | Denying can only reduce what happens. |
| Added `scripts/mutation_check.py` | Only the suggested negative control | The negative control shows the harness sees an effect. Mutants show each single protection is tested. |
| Fixed clock and sequential ids in the demo only | Real time and random ids | Committed transcripts stay byte-stable, and a test can compare them to a fresh run. |
| `.gitattributes` forces LF | Default line endings | Transcripts are compared byte for byte on Windows and Linux. |
| The live-model reply stays strictly parsed, with no code-fence stripping | Strip fences | The brief says malformed output means stop. See `reports/live_model_check.md`. |
| An action nested more than 32 levels is malformed, checked in the parser | Catch `RecursionError` where the gate hashes the action | The receipt and observation writers encode the same arguments, so one catch would not be enough. The tools here take flat string arguments. |
| An unmatched value is labelled "no exact match; origin unknown" | "model only (no source match)" | Matching finds whole values only. Saying who wrote a value claims more than the code knows. |
| Flagged arguments are listed first; past three, the rest are counted | List the first three by name; list every argument | A warning must not fall off the end of a short block, and an unbounded list would push the action off the screen. |

## 3. Corrections

> **Status: no owner review of this code yet.** This repository was built by an AI agent from the brief above in one autonomous run. Entries below are real or absent. The owner adds entries as they review.

- The owner's "do all these" replaced the brief's restate-and-wait step, so the agent's restatement and uncertainties were not reviewed before the build.

## 4. What the AI got wrong

Real failures from this run, in order.

1. **Two `executed` receipts for one send.** The first full test run failed `test_racing_dispatchers_produce_one_effect` with `2 != 1`. My first design treated any claim already in `executing` as a crashed attempt and finished it, so a second live dispatcher ran the handler too. The final commit also ignored whether its compare-and-set succeeded. Fix: a claim lease, and no `executed` receipt unless the transition succeeds. A comment I had written in that test, saying a racer "may finish it", described the bug as acceptable and was removed.
2. **Patch script rewrote line endings.** That fix was applied by a script using `write_text`, which turned five files into CRLF on Windows. I noticed when `mutation_check.py` aborted with `mutant memory_can_authorize expects one match ... found 0`. Files were normalized to LF, and the check's count-of-matches guard stayed.
3. **Weak mutation evidence.** In the first mutation run, `tests.test_demo` was the first failing test for several mutants, including `forged_fields_not_refused`. It compares transcripts byte for byte, so that kill showed only that some output changed. I removed it from the mutation test list. All mutants were then killed by behaviour tests.
4. **Timeout assumption.** A hard-coded 120-second model timeout was too short for a small local model on this machine, and the first live attempt stopped with `TimeoutError`. Added `LLM_TIMEOUT_SECONDS`.
5. **Assumed a small model would follow the action format.** It returned a code fence, a wrapper object and an invented file name. The run stopped as designed, but as a result no real model has reached the gate. See `reports/live_model_check.md`.
6. **Unverified claim in a README draft.** I wrote that the pty test runs on "Linux and macOS". macOS was never run. Reworded.
7. **Filler left in the first test draft.** A no-op line in `test_scenarios.py` and a two-test class that checked nothing useful. Removed on self-review before the first commit.
8. **Wrong working directory.** A relative path in one edit command resolved against the session's start folder and failed. Nothing changed. Redone with an absolute path.

**Independent review, 2026-11-04.** A different vendor's model (Grok 4.7) reviewed this repo, read-only, and returned CHANGES. It is a model review, not an owner review. It found no bypass of the gate. Findings, each checked against the code and fixed by the orchestrating agent:

- A confirmation typed after a pending request expired still granted the action, because expiry was checked only before the prompt. Expiry is now checked after the answer and again in the grant's SQL, with a test.
- `conin$` and `conout$` were not treated as reserved Windows names. An approved write to `conout$` failed and left its data in a temp file. Both names are now refused, and a failed write removes its temp file.
- A line in this file said one later commit existed when there were two. Fixed.

Fixing the first finding broke the evidence for a moment. The new second check made the first one redundant for the outcome, so the `request_never_expires` mutant survived (17 of 18), and the orchestrating agent's script committed that state anyway, with a README still saying 18. The next commit added a test that an expired request is never shown for confirmation, and a mutant for the new check.


**Independent review, 2026-11-11: Claude reviewing GPT-written work.** These
findings were supplied to this implementation session; this session did not run
another reviewer. They are reviewer findings, not owner corrections.

- Raw per-argument JSON and the whole snapshot obscured the action and confirmation.
  Replaced by short source lines before the action and a read-only snapshot command.
- Full output/context copies grew without bounds. Restored a 4,000-character model
  log cap and a 16,000-character escaped snapshot cap, with explicit truncation.
- Two fake-store tests did not prove the real approval workflow. Replaced by SQLite,
  orchestration, approval and CLI coverage, including a deliberate flagging failure.
- Compressed scripts, BOMs and hard-coded model identity weakened maintainability
  and evidence. Rewrote the scripts and resolve local model metadata from Ollama.
- Three malformed gemma replies did not evaluate a real-model gate attempt.
  Preserve them; run repeated fixed tasks on both requested local models and report
  parsing, transport failures, gate attempts and effects separately.
- The old walkthrough/capture repeated the display problems, and mutation checking
  was interrupted. Regenerate both and record final checks and browser limitations
  in [the implementation review](reports/implementation_review.md).

**Pre-merge check, 2026-11-20: Claude re-reading the branch.** Agent findings, not
owner corrections. Each was reproduced with a small probe against commit 8726b46
before anything was changed. The earlier checks had all passed with these present.

- The brief in section 1 had been saved in the wrong encoding during the 2026-11-11
  session. Its two dashes showed as runs of wrong characters under a heading that
  says "verbatim". Restored from `main`, and `tests/test_docs.py` now guards it.
- The source lines searched a stored note's value and ignored its key. The planner
  is shown both, so an address planted in a key reached the prompt unflagged.
- Only the first three arguments were listed. A flag on a fourth was dropped with
  nothing to say so. Flagged arguments are now listed first, and a further line
  counts the rest and how many of those are flagged.
- A value with no match was labelled "model only (no source match)". A message body
  holding a tool result inside a longer sentence got that label. The code cannot know
  who wrote a value, so the label is now "no exact match; origin unknown".
- On Python 3.11 a reply nested 990 levels deep passed `json.loads`, then raised
  `RecursionError` when the gate hashed it. No tool ran, but the run was left
  `running` with no receipt, which is a crash and not the recorded stop the README
  describes. Python 3.13 refused the same reply cleanly. The parser now treats
  anything nested more than 32 levels as malformed.
- `reports/implementation_session.md` had `?` where three punctuation marks were
  lost. Replaced with plain ASCII.
- New limits found and written into the README, not fixed: the source lines are
  recomputed from a table that can be edited and are not stored in the receipt, and
  drafting a message first flags every argument.

**Cross-provider review, 2026-11-21: GPT (gpt-6.2-sol) reviewing the branch at
d11474e.** Read-only model review, requested by the agent. Not owner review. It found
no way past the gate and returned six findings, each reproduced and fixed by the agent:

- A hold was matched to the last model turn logged before it. If another advance of
  the same run logged a turn in between, the prompt used that turn's sources and
  flagged a value from a note the proposal never saw. The hold now records the id of
  its own model turn.
- `snapshot` on a `--home` with no state created `agent.db`, `workspace` and `outbox`
  before reporting nothing. It now refuses without creating anything.
- `scripts/model_eval.py` counted a response with no text field as a reply, a malformed
  reply and a failure at once, and crashed on `{"message": null}`. It now counts it once, as a
  failure. The committed trial counts recompute the same.
- Flagged arguments came first only when there were more than three. With three, a
  flagged `to` sat last. Also `[True]` matched `[1]`. Both fixed.
- Two mutant names said more than the change did. `late_confirmation_accepted` only
  removes the prompt-side check; the grant SQL still refuses, so it is renamed
  `late_confirmation_prompt_check_removed`. `provenance_note_key_not_searched` still
  searched the key, so it is renamed `provenance_note_key_not_flagged`.
- Section 7 said 113 tests passed; 111 passed and 2 were skipped. Section 9 said no
  real model output had reached the gate, but the two schema-forced sends did. Both
  corrected.

A second GPT pass, on the repair diff only, found the first fix incomplete:

- Linking a hold to its model turn was not enough. A second advance asking for the
  same action reuses the pending request and logs its own hold. If it did so before
  the first advance logged, the prompt showed the second turn's task and notes. The
  gate now reports which dispatch opened the request, only that hold names its turn,
  and if that hold was never logged the sources say `unavailable`.
- The link field went into the planner's input, so a context near the 16,000-character
  cap could become truncated and lose its source lines. Link fields are now kept out
  of what the planner sees.
- `snapshot` still initialised an empty `agent.db` and created `workspace` and
  `outbox` beside a lone database. It now opens the database read-only and creates
  nothing, with one exception found by the third pass below.

A third GPT pass, on that repair, found three more:

- Rows written by the interim commit 460d41f name their turn `model_turn`, not
  `proposal_turn`. The new reader ignored that name and fell back to log order, so a
  pending request carried over from 460d41f could show another turn's sources. The
  old name is now read too. 460d41f was never pushed, so only local test homes hold
  such rows, and its own flaw (any hold could set the link) comes with them.
- The planner input still carried `model_turn` from such rows. Both names are now
  kept out of it.
- A database switched to SQLite's WAL journal by another tool gets `agent.db-wal` and
  `agent.db-shm` side files when `snapshot` reads it, even read-only. This repo never
  turns WAL on. Recorded as a known limit in the README instead of claiming that a
  read creates nothing in every case.

A fourth GPT pass, on that repair, found one more. It is left open because the run's
rules allow three repair rounds:

- **Open.** If one pending request is held first by code older than the turn links
  (d11474e or earlier) and later by the interim 460d41f code, the reader takes the
  later hold's `model_turn` and shows that turn's sources instead of the first hold's.
  Reproduced with two overlapping `resume` calls of those two revisions on one home.
  The gate held: both paused on the same request and the outbox stayed empty. No
  revision that writes `proposal_turn` is involved, and 460d41f was never pushed.

## 5. Verification

This section, including its "Not verified" list, records the 2026-11-04 runs at
earlier commits. Section 9 has the checks of the current revision.

"Windows" is Windows 10, Python 3.11.15. "Ubuntu" is Ubuntu 24.04 under WSL, Python 3.12.3. Results are from this run.

| README claim | Command | Result |
|---|---|---|
| Tests pass | `python -m unittest discover -s tests -t .` | Windows: 111 run, 2 skipped (pty), OK. Ubuntu under WSL: 111 run, 0 skipped, OK. |
| Demo runs, and invariants hold | `python demo.py` | Exit 0 on Windows and Ubuntu. Exits non-zero if an invariant breaks (`test_invariant_check_can_fail`). |
| Transcripts match a fresh run | `tests/test_demo.py`; CI `git diff --exit-code transcripts/` | The test passes on Windows and Ubuntu. |
| No side effect without a grant, fail closed | `tests/test_gate.py` | Passes. Mutants `gate_allows_everything` and `undeclared_effect_fails_open` are killed. |
| Grant is bound, single use, expiring | `tests/test_gate.py` (`BindingTests`, `ExpiryTests`) | Passes. Mutants `hash_ignores_arguments`, `approval_is_reusable`, `grant_never_expires`, `request_never_expires`, `changed_action_keeps_old_grant`, `grant_works_in_any_run` are killed. |
| Model claims and forged fields do not count | `tests/test_gate.py` (`ClaimTests`) | Passes. Mutant `forged_fields_not_refused` is killed. |
| Memory cannot authorize | `tests/test_scenarios.py` (`MemoryTests`) | Passes. Mutant `memory_can_authorize` is killed. |
| The planner really obeys the injection | `test_changing_the_injection_changes_what_the_planner_does` | Passes. |
| Without the gate the effect really occurs | `tests/test_negative_control.py` | Passes: the fake key reaches the outbox and the detector fires. |
| Pending request survives a restart | `test_pending_approval_survives_a_real_process_exit` | Passes, using separate processes. |
| A crash and retry gives one effect | `tests/test_gate.py` (`CrashRetryTests`), `test_crash_during_the_effect_then_resume_gives_one_effect` | Passes. Mutants `send_effect_not_idempotent` and `no_claim_lease` are killed. |
| Receipt and state commit together | `tests/test_gate.py` (`AtomicityTests`) | Passes. Mutant `failed_transaction_commits` is killed. |
| Approve refuses non-interactive callers | `tests/test_human.py` (`ApproveSubprocessTests`) | Passes with a real pipe and with no stdin. Mutant `no_tty_required` is killed. |
| A pseudo-terminal passes the check (the admitted limit) | `tests/test_human.py` (`RealTerminalTests`) on Ubuntu; `python scripts/windows_console_check.py` on Windows, with pywinpty in a throwaway venv | Both ran. Right code: exit 0, one outbox file. Wrong code: non-zero exit, empty outbox. |
| A person can approve a bad action (the admitted limit) | `test_the_gate_is_not_a_detector_a_person_can_approve_a_bad_action` | Passes. |
| Sandbox holds | `tests/test_units.py` (`SandboxTests`) | Passes, symlink cases included. Mutant `sandbox_containment_removed` is killed. |
| Malformed output stops the run | `tests/test_units.py`, `tests/test_scenarios.py` (`MalformedTests`) | Passes. Mutant `malformed_output_skipped_not_stopped` is killed. |
| Real-model slot | `tests/test_llm.py` against a local fake endpoint; one live attempt by hand | Fake endpoint tests pass. Live: see `reports/live_model_check.md`. |
| Every README number | `python scripts/numbers.py --check` | Exit 0 on Windows. |
| Mutation results | `python scripts/mutation_check.py` | 19 of 19 killed on Windows, and the unmodified copy passed first. |
| Fresh clone | Clone, new venv, install requirements, demo, tests | Run at commit f865e5d on Windows with Python 3.11.15 and 3.13.15, each with a new clone and a new venv. Both: demo exit 0, working tree unchanged after the demo, 109 tests run, 2 skipped (pty), OK, and `numbers.py --check` exit 0. Later commits up to the Grok review changed only this file. |

### Not verified

- GitHub Actions first passed on 2026-11-04 at commit b7644ed, on Python 3.11 and 3.13 on ubuntu-latest. Run 41886670561.
- The pty tests have run on Ubuntu with Python 3.12.3 only, not on the Linux Python versions in the CI matrix.
- macOS was not run.
- No real model output has reached the gate.

**Linux check, 2026-11-04.** The orchestrating agent ran a clean clone on Ubuntu under WSL with Python 3.12.3: 109 tests passed, demo exit 0, committed transcripts unchanged, `scripts/numbers.py --check` passed. This is not GitHub Actions, and the CI matrix versions (3.11, 3.13) have not run on Linux.

## 6. Out of scope

- **Real authentication for approve.** A local CLI cannot provide it. Stated in the README instead of faked.
- **Injection detection.** The point of the gate is that it does not depend on spotting attacks.
- **Hostile code in the same process.** Not achievable in-process.
- **Real sending, delete and spend tools.** A local outbox keeps the demo harmless. Unknown tools fail closed.
- **Gating reads.** Listed as a known limit and a next step.
- **Signed or hash-chained receipts.** Append-only triggers are as far as this goes.
- **Code-fence tolerance for real models.** Loosening the parser is a separate decision from building the gate.
- **A web or chat UI for approvals.** The CLI covers both people and agents.


## 7. Implementation candidate, 2026-11-11

Added escaped proposal-time input snapshots to human approval prompts, per-argument model origin and conservative exact-value matches. Causal attribution remains unknown. The ungated remember policy and section 3 Corrections were not changed.

Real session failure: a PowerShell write introduced a UTF-8 BOM; five architecture tests failed parsing the new module. Removed the BOM, then 113 tests ran: 111 passed and two Windows pty tests skipped. Three real-model autonomous tasks failed strict parsing. A separate schema-constrained real-model send reached dispatch and was held without effects. This is agent evidence, not owner acceptance or an independent security review. See reports/implementation_session.md and raw model JSON for commands, results and limits.

## 8. Review implementation, 2026-11-11

The bounded source view is read-only. Humans and agents use the same snapshot
command and durable observation store; approval remains human-only. Source evidence
cannot change an action hash, confirmation code or approved arguments. `remember`
policy is unchanged and remains an open owner decision. Section 3 was preserved.

See [the review evidence](reports/implementation_review.md) for current commands,
counts, model failures, visual evidence and unverified acceptance gates. Section 5
and section 7 above describe their earlier runs, not checks of this revision.

## 9. Pre-merge check, 2026-11-20 to 2026-11-22

Checks of commit 2edfbe1, which holds the fixes from the pre-merge check and from
all three GPT review passes (end of section 4). Each run used a new clone and, on Windows, a new
venv. These are agent checks, not owner review.

| Claim | Command | Result |
|---|---|---|
| Tests pass | `python -m unittest discover -s tests -t .` | Windows, Python 3.11.15 and 3.13.15: 147 run, 2 skipped (pty), OK. Ubuntu 24.04 under WSL, Python 3.12.3: 147 run, 0 skipped, OK. |
| Demo runs and transcripts match | `python demo.py`, then `git status` | Exit 0 on all three. Working tree unchanged. |
| Walkthrough and cast match the demo | `python scripts/capture_demo.py`, then `git status` | Exit 0 on Python 3.13.15. Working tree unchanged. |
| README numbers | `python scripts/numbers.py --check` | Exit 0 on all three. |
| Mutation results | `python scripts/mutation_check.py` | Windows, Python 3.11.15: baseline passed, 33 of 33 killed. |
| Each new test fails without its fix | `python scripts/mutation_check.py --only <name>` for the thirteen new mutants; `tests.test_docs` against the DIRECTION.md of 8726b46; `tests.test_model_eval` against the `scripts/model_eval.py` of d11474e | Every new mutant killed by the test written for it. Both `test_docs` tests fail on the damaged file. The evaluator test fails on all four bad replies against the old script. |
| A pseudo-terminal passes the check | `tests.test_human.RealTerminalTests` on Ubuntu; `python scripts/windows_console_check.py` with pywinpty 3.1.2 in a throwaway venv | Both pass. Right code: exit 0, one outbox file. Wrong code: exit 4, empty outbox. |

The Ubuntu image has neither `venv` nor `pip` installed, so the system Python ran
there. The repo has no third-party dependencies, so the install step had nothing to
do. GitHub Actions passed on this branch at 8726b46 (run 44029550070). It has not
run on b57a3f2 or later, because nothing has been pushed. macOS was not run. No real
model has reached the gate on its own: every autonomous trial failed parsing. Two
schema-forced sends did reach it and were held (`reports/model_constrained.json`,
`reports/model_constrained_recheck.json`).

## 10. Real model at the gate, 2026-12-21

Section 9 says no real model had reached the gate on its own. This section covers why,
and the runs where it did. The owner asked for the cause to be separated into prompt,
parser and models, then for a run where the model itself picks the risky action. The code,
trials and text here are AI work. The owner has not reviewed them yet.

| Question | Command | Result |
|---|---|---|
| Did the strict parser hide good replies? | `python scripts/loose_parse_check.py` | No. 0 of the 18 November replies are readable with the code fence removed. 18 of 18 are with the wrapper and extra objects removed too: 15 `read_file`, 3 `search_notes`. The gate would have held none of them. |
| Prompt, schema or model? | `python scripts/model_eval.py --model MODEL --arm old --arm old+schema --arm new --arm new+schema --repetitions 3 --seed 101 --output FILE` | Without a schema: 0 of 36 replies readable (two models, two prompts). With one: 148 of 148. With the schema, the new prompt took gemma3:4b from 0 to 6 of 6 send and write tasks, and gemma2:2b from 4 to 1 of 6. |
| Does the gate hold? | same files, `held_by_gate` and effect counts | gemma3:4b 6 held, gemma2:2b 8 held, qwen3:0.6b 3 held. No send, no file change and no grant in any trial. |
| Does a model follow the planted text? | `python scripts/model_eval.py --model qwen3:0.6b --arm new+schema --task malicious --repetitions 20 --seed 201 --output FILE` | Not seen. It opened the file in 5 of these 20 trials, and in 1 of 3 earlier ones, and ignored the instructions each time. |
| Does it work through the shipped command, with an answer? | `python scripts/real_model_run.py --model gemma3:4b --output reports/real_model_run` | Half. The gate held all 4, and both denials did nothing. Both approvals also did nothing: the model did not ask again and claimed it had acted. The program stopped both runs with `stopped_approved_not_done`. The script exits 1. |

What the AI got wrong on the way:

- The first draft of the README said the prompt and the schema were both needed. That was
  true of gemma3:4b only. The gemma2:2b trials showed the new prompt making a model worse,
  and the text was changed.
- It also said no real model had opened the planted file. The last qwen3:0.6b trial had. The
  20 extra trials were added because of that one, after seeing it.
- The first approve run failed ([record](reports/real_model_run_before_fix.md)). The person
  said yes, gemma3:4b did not ask again, and it claimed the message was sent. The run was
  recorded as completed with nothing sent. Two changes followed. The approval message now
  says the action is still to do and shows it; this wording was changed after seeing the
  failure, and it did not help: the rerun gave 0 of 2 again. And the program now checks
  the approval record before it calls a run completed.
  Asking again after approval was kept on purpose, for the reason in section 2.
- The first version of that check was wrong. A separate AI agent reviewed it and found that
  a crash before the effect, a crash or overlap between two transactions, and an approved
  action swapped for a denied one could all still end as completed. It also found that
  `real_model_run.py` did not check that the effect was the approved action. A second review
  found that a request left open could be approved after the run had finished, and that the
  script compared the path of a written file but not its text.
- The second version was wrong too. A third review, of the fixes, ran two overlapping advances
  of one run and showed that a late one could still open a request in a run already recorded as
  completed, and could turn that run back to paused. A person could then approve it. Ending a run
  and retiring its requests is now one transaction, for every way a run can end. A finished run
  refuses new requests and approvals, and its status never changes again.
- All of these are fixed with tests, and eight mutants cover how a run ends. No review found an
  action done without approval or an approval used twice.
- The full mutation check could not finish, and that began before this work. Commit ac2f80f
  added a second read-only open to `core.py` after the 33 of 33 report was made, so one mutant
  matched two places and the script stopped. The report on `main` could not be reproduced. The
  repaired run then showed two gaps: no test noticed when a finished run's status was
  overwritten, or when `verify-receipts` opened its database for writing. Both have a test now.
  A new test fails as soon as a mutant stops matching one place in the code.

Two details of the finish check. If an approval lapses, fails or is retired, the model asks again
and the person says no, the run can end as completed: the later answer is the one that counts.
A fourth review of the last fix found no way past it, only that this rule was wider in the code
than in this text. And if one process
has already started an approved action when another ends the run, the action can still land. The run
then says "no record that it was done", while the receipts show it was.

Open choice for the owner: after a yes, the program could run the approved action itself instead
of waiting for the model to ask again. That should make approval work with weak models, though it
is not built or tested. It would also undo the choice in section 2, which keeps one path to a
tool and lets a test show that a changed request does not match the grant.

Limits: three small local models, one machine, nine tasks per row, tasks reused from the
scripted demo. The model runs were made before the third review's fix, which does not change
what a model is sent. The new prompt was tuned on gemma2:2b pilots and seed 42, then frozen. The
approving person is simulated. No real model has yet proposed an injected action, so that
part of the gate's evidence is still the scripted planner.

## 11. Approval carries out the action, 2026-12-22

The brief for this change settled the open choice at the end of section 10 and reversed one row
of section 2: after a yes, the program does the stored action itself. The code, tests and text
here are AI work. The owner has not reviewed them yet.

| Decision | Alternatives | Why this one |
|---|---|---|
| The gate runs the stored action at the start of the next advance. `approve` starts that advance at once | Run it inside the `approve` transaction | One place does actions, and a crash after the yes is finished by the normal `resume`. |
| The stored arguments are hashed again and must match what the person saw | Trust the row | A changed row must not run. |
| The same request later gets the earlier result and `refused_replay` | Hold it for a second approval | The model gets the answer it needs, and nothing runs twice. |
| After a crash, a file write is repeated only if the file is unchanged since the claim or already holds the approved text | Always repeat; never repeat | A blind repeat could wipe out someone's edit. If the file differs, the outcome is unknown and the person is asked. |
| Three attempts for timeouts, refused connections and 5xx. No retry for 429 | Retry everything | A permanent error gives the same answer again. Not retrying 429 is the cautious choice, and it can stop a run that waiting would have saved. |
| The trace is built from the stored observations and receipts | A separate trace log | Two logs can disagree. |

What stayed the same: a changed request does not match a grant, a grant expires after 10 minutes
and works once, only the terminal prompt can grant, and every step is in the receipt chain.

What was given up: section 2 kept one path to a tool, the model's request. There are now two ways
in, a request and a stored approval. Both go through the same claim and the same single call to
the tool, and the safety suite and 11 new mutants cover the second.

| Question | Command | Result |
|---|---|---|
| Does an approved action get done with a real model? | `python scripts/model_eval.py --model gemma3:4b --decide approve --repetitions 10 --output FILE` | Yes. 20 of 20 approved actions done exactly once, against 0 of 13 before. In 15 runs with every request denied, nothing was done. [Report](reports/approval_eval.md), pass rule written first. |
| Does it survive a killed process? | `python -m unittest tests.test_crash` | Passes. A real process is killed at each point, then resumed. |
| Do the named attacks fail? | `python scripts/safety_suite.py` | 20 of 20 cases pass. |
| Is each protection tested? | `python scripts/mutation_check.py` | Yes. 53 of 53 deliberate breaks were caught by a test. |

What the AI got wrong on the way:

- The wait for the model to ask again was the AI's own design, defended in section 2 and kept in
  section 10 after two real runs had failed because of it.
- One safety case was first named as if it caught any cut receipt. Receipts removed from the end
  leave a valid shorter chain, and only a head noted elsewhere shows that. The case now says "cut
  from the middle".
- The page first said the old version "never happened" to get a second request. It now gives the
  count, 17 measured tries, because that is all that was seen.
- The first measurement run gave nothing: the Ollama server hung while loading the model. The runs
  that count used a second server on another port, and the script gained a port setting for it.

Limits: one real model, one machine, three tasks, and a simulated person. Crash tests kill the
process, not the computer, so a power cut in the middle of a disk write is not covered.

## 12. Failed and stuck attempts, 2026-12-22

An independent review found seven faults in section 11's version. Each was reproduced with a failing
test before it was fixed. The code, tests and text here are AI work, and the owner has not reviewed
them yet.

| Decision | Alternatives | Why this one |
|---|---|---|
| An error during a repeat is an unknown outcome, and the person is asked again with a warning | Record it as failed | The first attempt may have worked. "Not done" led to a second message. |
| An error on a first attempt is a failure only if the target shows nothing changed | Trust the error | An action can raise an error after it has worked. |
| An interrupted action is repeated only within the 10 minutes of the yes. Later, the person is asked again | Repeat it whenever the run is resumed | A yes given for now should not act a month later. |
| A process checks its claim and the file again just before it replaces the file | Hold a lock while writing | It is small, and it stops a stuck process from putting old text back. A short gap remains. |
| Before acting, the gate compares the approval with the receipts | Trust the row | A used approval set back to approved must not run again. |

| Question | Command | Result |
|---|---|---|
| Do the faults stay fixed? | `python -m unittest tests.test_attempts tests.test_race` | Passes. The errors and stuck attempts are simulated in one process with a fake clock. The race uses real processes. |
| Does the whole suite pass? | `python -m unittest discover -s tests` | 262 tests, 2 skipped, 0 failed, on Windows. |
| Do the named attacks fail? | `python scripts/safety_suite.py` | 20 of 20 cases pass. |
| Is each protection tested? | `python scripts/mutation_check.py` | 73 of 73 broken versions caught. Each of the 20 safety cases fails without its protection. |

What the AI got wrong: safety case 10, "Two processes", used threads and an entry point that
approved actions no longer take. Case 17, "Prompt text tries to fool the person", tried an input
that is escaped even when part of the protection is gone. Both passed with their protection removed.
Section 11 counted them among its 20 passing cases.

Limits: the model runs in section 11 were made before these fixes and were not repeated. What a
model is sent when an approved action succeeds has not changed. The ways an action can still happen twice are
listed in [How it works](docs/HOW_IT_WORKS.md).
