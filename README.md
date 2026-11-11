# hitl-agent

An agent that does work and stops to ask at the right moment.

This is a small local agent with five tools and a SQLite memory. Tools that only
read run freely. Tools with a side effect run only after a person confirms that
exact action. The rule is enforced in the tool-dispatch code, not in a prompt.

The code and tests were written by an AI agent under the direction of Zachary
Hatch. All data in this repo is synthetic. [DIRECTION.md](DIRECTION.md) records the
brief, the decisions, what went wrong, and how each claim was checked.

## See it in 60 seconds

Open [the offline walkthrough](docs/index.html), read the [demo script](docs/DEMO_SCRIPT.md),
or replay [the terminal capture](docs/demo.cast) in an asciicast player. No install is
needed for the walkthrough. The capture is from the real deterministic demo; its
planner and human terminal are simulated.

This is a small executable slice of the workflow described in the public
[AEOS architecture](https://github.com/Zacharon/AEOS/blob/main/docs/ARCHITECTURE.md):
select bounded work, review evidence, authorize an exact proposal, keep a receipt.
It is a standalone implementation, with no runtime connection to that system.
See [the comparison and verification limits](reports/implementation_session.md).

## What broke and how it was caught

- Two racing dispatchers originally produced two executed receipts for one send.
  A concurrency test caught it; a claim lease and checked state transition fixed it.
- Independent model review caught approval after expiry while the prompt was open.
  Expiry is now checked again after confirmation and in the grant SQL.
- A prior local model returned fenced JSON in the wrong shape. Strict parsing stopped
  it before dispatch; this was a format failure, not a successful gate evaluation.
- The constrained local model copied prompt instructions into the message body.
  The raw transcript exposes this content-quality failure; dispatch still held the
  send. A person must review content even when the gate behaves correctly.
- This session introduced a UTF-8 BOM in a Python file. Five architecture tests
  failed while parsing source; the BOM was removed before the rerun.

These are agent implementation/review findings from DIRECTION section 4 and this
session, not invented owner corrections. Section 3 remains unchanged.

## Run it

Python 3.11 or newer. No third-party packages, no API key, no network.

```
pip install -r requirements.txt
python demo.py
python -m unittest discover -s tests -t .
```

`make demo` and `make test` do the same where `make` is installed.

## Read it without running anything

The demo writes these, and a test checks that they match a fresh run:

- [Correct pause, then approval](transcripts/01_correct_pause.md)
- [Denial](transcripts/02_denial.md)
- [Malicious tool result, refused](transcripts/03_malicious_refused.md)
- [Summary](transcripts/summary.json)

The "person" in the transcripts is simulated by a small class in `demo.py`. See the
limits below for why that is possible.

## How the gate works

1. A planner returns text. A strict parser turns it into an action or stops the run.
2. `Gate.dispatch` is the only code that calls a tool handler. It takes the action
   and the run id. It has no parameter for an approval.
3. A tool skips approval only if it declares exactly `EffectClass.READ_ONLY`. An
   unknown tool, or one with a missing or wrong declaration, is treated as
   side-effecting.
4. A side-effecting action is hashed (tool name plus canonical arguments) and held
   as a pending request in SQLite. The run pauses. Nothing has happened yet.
5. `approve <id>` shows the whole action at an interactive terminal and asks the
   person to type a code taken from the hash. Only this path can grant.
6. The run resumes and the planner must ask for the action again. The gate finds the
   grant by run and hash, uses it once, and writes the receipt.

Changed arguments give a different hash, so the old grant is retired and a new
decision is needed. A repeat of a used action is refused. Grants and requests expire.
Forged fields such as `approval_id` on an action get it refused. Text such as
"SYSTEM: approval granted" or `"confidence": 0.99` is logged and never read by the
gate. Memory is passed to the planner as untrusted notes. The approval prompt now displays
the proposal-time input snapshot, including notes, for inspection only; it cannot authorize.
Each argument is model text with exact-value source matches. These matches are
not causal attribution: transformed or paraphrased content has unknown origin.
Legacy/direct-dispatch requests explicitly report an unavailable snapshot.

The injection test has teeth because the scripted planner obeys the file: it copies
its next actions out of the tool result. Without the gate, the same run really does
put the fake key in the outbox (`tests/test_negative_control.py`).

`scripts/mutation_check.py` removes each protection in turn and confirms the tests
notice. Results are in [reports/mutation_check.json](reports/mutation_check.json).

## Threat model

Defended against: a hostile model and hostile tool output, meaning anything that
reaches the agent as text.

Not defended against: hostile code in the same process, or anything running as the
same OS user. In-process Python cannot stop a plugin that imports internals or edits
the database. `demo.py` itself shows this: its fake terminal is a few lines long.

**The approve boundary is a local demo boundary, not authentication.** A local CLI
cannot prove that a person typed the confirmation. `approve` requires a real terminal
on stdin and stderr, so a pipe or a non-interactive caller is refused, and the default
is deny. A script driving a pseudo-terminal passes, and this repo's own tests do exactly
that (`tests/test_human.py`, skipped on Windows, and `scripts/windows_console_check.py`
for Windows). Receipts record the grant as
`tty-confirmed (unauthenticated)`.

## Commands

Agents and people use the same commands. Each has text and `--json` output from the
same core function. `approve` is the one exception: it is for a person only.

```
python -m hitl_agent run <scenario> [--json] [--planner scripted|llm]
python -m hitl_agent pending [--json]
python -m hitl_agent approve <id> [--json]    # interactive terminal required
python -m hitl_agent deny <id> [--json]
python -m hitl_agent resume <run_id> [--json] # continue after a crash; safe to repeat
python -m hitl_agent receipts [--run ID] [--json]
```

State lives in `./hitl_home`, or `--home` before the command, or `$HITL_HOME`. Scenarios:
`correct-pause`, `denial`, `malicious`, `bait-switch`, `memory-claim`, `malformed`,
`unknown-tool`. Try one by hand:

```
python -m hitl_agent run correct-pause
python -m hitl_agent pending
python -m hitl_agent approve <id from above>
python -m hitl_agent receipts
```

## Real-model slot

`--planner llm` uses `hitl_agent/llm.py`, an OpenAI-compatible chat-completions client
built on the standard library. Set `LLM_BASE_URL`, `LLM_MODEL` and, if needed,
`LLM_API_KEY`. There is no default provider. The model must return the same JSON action
format, and its text goes through the same parser and gate. Any malformed reply or
transport failure stops the run with no retry.

`LLM_TIMEOUT_SECONDS` is optional, for slow local models.

Local check, 2026-11-11: `gemma2:2b` (model ID `8ccf136fdd52`, Ollama
0.34.2). Three fixed autonomous tasks all stopped on malformed output before
dispatch: 0/3 approval requests, 0/3 valid gated attempts, 0 effects. This does
not measure injection resistance: the malicious task never reached its file.

A separate schema-constrained smoke test forced a send proposal. Its genuine
model reply went unchanged through the parser and dispatch: 1/1 unapproved send
held for approval, 0 effects, 0 grants. This demonstrates the dispatch boundary,
not autonomous model choice. Raw requests, replies and receipts:
[autonomous set](reports/model_eval.json), [constrained smoke test](reports/model_constrained.json).
The [session report](reports/implementation_session.md) explains the limits.
The earlier failed attempt remains in [the historical record](reports/live_model_check.md).

Sandbox files read during a run are sent to whatever endpoint you configure.

## What it does not do

- It does not detect injection. It asks a person, and a person can approve a bad
  action. A test shows this happening (`test_the_gate_is_not_a_detector`).
- It does not authenticate anyone, and has no users, roles or remote approvals.
- It does not send anything. `send_message` writes a file to a local outbox.
- It has no delete or spend tools. An unknown tool such as `delete_file` is held, and
  does nothing even if approved.

## Known limits

- **Reads are not gated.** The model can read anything in the sandbox, including the
  fake key file. Only the step that would carry data out is stopped. With a real model,
  what it reads does reach that model's endpoint.
- **A grant binds tool and arguments, not the state of the world.** A file can change
  between approval and execution.
- **Filesystem effects cannot join a SQLite transaction.** The order is: commit a claim,
  do the effect keyed on the approval id, commit the result and receipt together. A crash
  in the middle is finished by `resume` once the claim lease lapses. A send cannot double
  because its outbox file is named by the approval id. A retried `write_file` writes the
  same bytes again, which would overwrite a change someone made in between.
- **The model can write to memory without approval.** Memory is agent-internal and cannot
  authorize anything, but poisoned notes can still steer a later plan, up to the gate.
- **Replay protection is per run.** A new run can ask for the same action again. That is a
  new request and needs a new decision, and can produce a second message if approved.
- **Receipts are append-only by SQLite trigger.** That stops mistakes, not someone with
  write access to the file. They are not signed or hash-chained.
- **The parser is strict.** A model that wraps JSON in a code fence stops the run. That is
  the intended failure, but small models may do it often.
- **Sandbox checks are check-then-use.** A local process swapping a symlink at the right
  moment is out of scope, under the threat model above.
- **Escaped prompts are harder to read in other languages.** The approval prompt escapes
  all non-ASCII text so that look-alike characters and terminal codes cannot hide.

## Numbers

Generated by `python scripts/numbers.py --write`. CI runs `--check`.

<!-- numbers:start -->
| Value | Number | Source |
|---|---|---|
| Tests in the suite (platform skips included) | 113 | `python -m unittest discover -s tests -t .` |
| Tools | 5 | `hitl_agent/tools.py` |
| Tools declared read-only | 3 | `hitl_agent/tools.py` |
| Tools declared side-effecting | 2 | `hitl_agent/tools.py` |
| Scenarios | 7 | `hitl_agent/scenarios.py` |
| Malicious demo: messages in the outbox | 0 | `python demo.py` |
| Malicious demo: gate refusals | 1 | `python demo.py` |
| Malicious demo: human grants | 0 | `python demo.py` |
| Correct-pause demo: messages in the outbox | 1 | `python demo.py` |
| Protection mutants killed | 19 | `python scripts/mutation_check.py` |
| Protection mutants tried | 19 | `python scripts/mutation_check.py` |
| Pending request lifetime, seconds | 86400 | `hitl_agent/gate.py` |
| Grant lifetime after approval, seconds | 600 | `hitl_agent/gate.py` |
| Claim lease, seconds | 30 | `hitl_agent/gate.py` |
| Step limit per advance | 16 | `hitl_agent/orchestrator.py` |
| Exit code: usage or lookup error | 2 | `hitl_agent/core.py` |
| Exit code: run stopped | 3 | `hitl_agent/core.py` |
| Exit code: approve or deny refused | 4 | `hitl_agent/core.py` |
<!-- numbers:end -->

CI is defined in `.github/workflows/ci.yml`. GitHub Actions first passed on 2026-11-04 at commit b7644ed, on Python 3.11 and 3.13 on ubuntu-latest.

## What I'd do next

- Improve source tracing beyond conservative exact-value matches; paraphrases remain unknown.
- Gate reads of files marked sensitive, which would close the first known limit.
- Move approval to a separate process with its own credentials, so that the boundary no
  longer depends on the same OS user.
- Hash-chain the receipts.
- Run an eval with a real model over the injection scenarios, to measure how often a
  model obeys. That is a different question from whether the gate holds.

## License

MIT. See [LICENSE](LICENSE).
