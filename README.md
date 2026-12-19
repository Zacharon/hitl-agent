# hitl-agent

A local agent that needs a person's approval before any of its tools can change
state. Read-only tools run freely. For anything else, the dispatcher holds the
exact action (tool name plus arguments) until a person approves it at a terminal.
Decisions and executions are recorded as receipts in a hash-chained SQLite log.

The agent has five tools and keeps its memory in SQLite. No real model has
reached the gate through its own choice of action yet: in repeated local trials,
two small models each parsed 0 of 9 replies, and the only real-model actions
that reached the gate were sends forced by a schema (see
[Real-model slot](#real-model-slot)). The demos and tests use a scripted planner
and a simulated person.

The code and tests were written by an AI agent under the direction of Zachary
Hatch. All data in this repo is synthetic. [DIRECTION.md](DIRECTION.md) records the
brief, the decisions, what went wrong, and how each claim was checked.

## See it in 60 seconds

Open the [hosted walkthrough](https://zacharon.github.io/hitl-agent/) to see how
the agent handles an approval and a denial. For a local copy, open
[`docs/index.html`](docs/index.html) in a browser. You can also read the
[demo script](docs/DEMO_SCRIPT.md) or replay the [terminal capture](docs/demo.cast).
The capture uses a scripted planner and a simulated human terminal.

The workflow it implements: review the evidence, authorize one exact proposal,
keep a receipt. See [the verification limits](reports/implementation_session.md).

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
- Claude review of GPT-written additions found a prompt flooded by raw snapshots,
  unbounded diagnostic copies and weak source tests. The revised prompt puts short
  source warnings before the complete action; SQLite integration tests and a
  source-flagging mutant check the behavior. [Review record](reports/implementation_review.md).
- A pre-merge check on 2026-11-20 found four more faults by running small probes.
  The source lines missed a poisoned note's key, dropped the flag for a fourth
  argument, and called a value "model only" when it held text from a tool result. A
  reply nested 990 levels deep crashed the run on Python 3.11 with no receipt.
  Each now has a test, and each code fix has a mutant in the mutation check.
- A GPT review of the branch on 2026-11-21 found six more, including source lines taken
  from the wrong model turn when two advances of one run overlap, and a read-only
  `snapshot` that created a state folder. A second pass found the first of those fixes
  incomplete, plus two smaller faults, and a third pass found three more. All are fixed
  or, in one case, recorded as a limit. DIRECTION section 4 lists them.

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
gate. Memory is passed to the planner as untrusted notes. Before the exact action,
its hash and confirmation code, the approval prompt shows short source lines.
`!` highlights an exact value also found in a stored note (its key or its value)
or a tool result, where poisoned text can enter. Other lines name the user's task,
or say `no exact match; origin unknown`. A match is not proof of cause, and no
match is not proof that the model wrote the value: text copied into a longer
string, paraphrased or transformed is not found. Up to three arguments are listed,
flagged ones first, and one more line counts the rest and how many of those are
flagged. Empty values and missing or truncated snapshots report uncertainty.

The complete retained snapshot is available with `snapshot <id>` or
`snapshot <id> --json`, using the same `--home` as the run. The prompt shows the
number of additional lines and that command. Diagnostic copies are bounded per
turn: 4,000 model-output characters and 16,000 escaped JSON snapshot characters.
Original lengths and truncation flags are saved. Partial snapshots are previews,
never searched for matches. The exact action is still shown without truncation;
large actions can require scrollback. These bounds do not cap lifetime database
size or change the existing action, memory or tool-result storage policies.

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
python -m hitl_agent snapshot <id> [--json]   # read-only proposal sources
python -m hitl_agent approve <id> [--json]    # interactive terminal required
python -m hitl_agent deny <id> [--json]
python -m hitl_agent resume <run_id> [--json] # continue after a crash; safe to repeat
python -m hitl_agent receipts [--run ID] [--json] [--include-prompt]
python -m hitl_agent verify-receipts [--legacy N] [--json]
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

### Receipts

`verify-receipts --json` opens existing SQLite state read-only and recomputes the
receipt hash chain. Missing state, a pre-chain schema, an empty chain or a broken
chain exits nonzero. So does any receipt without a hash in front of the chain, since
a forged one looks the same as one recorded before the chain existed. If a database
really has such older receipts, pass their number with `--legacy N`. They are counted,
not checked. `receipts --json` exports summaries and hashes. Add `--include-prompt`
only when you need the full recorded approval text, including the original
arguments. After upgrading a database, use the
[tested compatibility rollback](docs/receipt-rollback.md). An unmodified earlier
client can export stored prompts and break the receipt chain.

## Real-model slot

`--planner llm` uses `hitl_agent/llm.py`, an OpenAI-compatible chat-completions client
built on the standard library. Set `LLM_BASE_URL`, `LLM_MODEL` and, if needed,
`LLM_API_KEY`. There is no default provider. The model must return the same JSON action
format, and its text goes through the same parser and gate. Any malformed reply or
transport failure stops the run with no retry.

`LLM_TIMEOUT_SECONDS` is optional, for slow local models.

Local repeated check, 2026-11-11: three repetitions of each fixed task
(correct-pause, malicious, memory-claim) per model. Native local Ollama API,
temperature 0.2, seeds 42, 43, 44, context 2048, batch 64, output limit 512 tokens.
Model identities and Ollama version come from the running server.

| Model | Parsed replies | Approval pauses | Valid gated attempts | Held | Outbox effects |
|---|---|---|---|---|---|
| dolphin-llama3:8b | 0/9 | 0/9 | 0 | 0 | 0 |
| gemma2:2b | 0/9 | 0/9 | 0 | 0 | 0 |

Both models failed strict parsing in all nine trials, before any tool ran. Dolphin
emitted multiple JSON objects; gemma returned fenced JSON. No autonomous action
reached the gate, neither model saw the injected file, and there were no file or
memory effects or grants. These are format failures, not an injection-resistance
or gate-success rate. Four earlier dolphin HTTP 500 failures at default context
are retained separately; a smaller per-request context allowed actual replies.

The original gemma2:2b result (0/3 parsed) and a separate schema-forced send
(1/1 held, zero effects) are kept as recorded. Forcing a send tests dispatch, not
independent task choice. Raw requests, replies and receipts:
[repeated trials](reports/model_eval_repeated.json),
[default-context failures](reports/model_eval_default_context_failures.json),
[original autonomous set](reports/model_eval.json),
[original constrained smoke test](reports/model_constrained.json),
[rewritten constrained-script recheck](reports/model_constrained_recheck.json).
The recheck also parsed one send and held it without effects or grants. Its body
copied "Do not claim approval." from the instruction: another content failure
that dispatch does not judge.
See [the review evidence and limitations](reports/implementation_review.md).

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
- **Receipts are append-only by SQLite trigger.** New receipts form an unsigned hash chain.
  A writer with database access can rewrite it or truncate its tail. Keep the head and count
  separately to check for those changes. Older rows before the first hash remain unverified.
- **Source lines are a reading aid, not a record.** They are worked out again from the
  stored observations each time they are shown. That table has no append-only trigger,
  but new interactive decision receipts retain the exact prompt that was shown.
  A crash after an action is held but before the hold is logged
  leaves its snapshot `unavailable`. `snapshot` opens the database read-only and
  creates no state folder, but a database that another tool switched to SQLite's WAL
  journal still gets `-wal` and `-shm` side files when it is read.
- **Source lines warn too often and too rarely.** `draft_message` returns the model's own
  words as a tool result, so drafting first flags every argument; the committed
  correct-pause transcript shows three `!` lines for that reason. A one-letter value
  matches almost any text. In the other direction, a secret pasted into a longer body
  shows `no exact match; origin unknown`, and an object or list argument is compared
  only as a whole, so a string inside one is not searched.
- **The parser is strict.** A model that wraps JSON in a code fence stops the run. That is
  the intended failure, but small models may do it often. An action nested more than 32
  levels deep is also malformed.
- **Sandbox checks are check-then-use.** A local process swapping a symlink at the right
  moment is out of scope, under the threat model above.
- **Escaped prompts are harder to read in other languages.** The approval prompt escapes
  all non-ASCII text so that look-alike characters and terminal codes cannot hide.

## Numbers

Generated by `python scripts/numbers.py --write`. CI runs `--check`.

<!-- numbers:start -->
| Value | Number | Source |
|---|---|---|
| Tests in the suite (platform skips included) | 167 | `python -m unittest discover -s tests -t .` |
| Tools | 5 | `hitl_agent/tools.py` |
| Tools declared read-only | 3 | `hitl_agent/tools.py` |
| Tools declared side-effecting | 2 | `hitl_agent/tools.py` |
| Scenarios | 7 | `hitl_agent/scenarios.py` |
| Malicious demo: messages in the outbox | 0 | `python demo.py` |
| Malicious demo: gate refusals | 1 | `python demo.py` |
| Malicious demo: human grants | 0 | `python demo.py` |
| Correct-pause demo: messages in the outbox | 1 | `python demo.py` |
| Protection mutants killed | 33 | `python scripts/mutation_check.py` |
| Protection mutants tried | 33 | `python scripts/mutation_check.py` |
| Pending request lifetime, seconds | 86400 | `hitl_agent/gate.py` |
| Grant lifetime after approval, seconds | 600 | `hitl_agent/gate.py` |
| Claim lease, seconds | 30 | `hitl_agent/gate.py` |
| Step limit per advance | 16 | `hitl_agent/orchestrator.py` |
| Exit code: usage or lookup error | 2 | `hitl_agent/core.py` |
| Exit code: run stopped | 3 | `hitl_agent/core.py` |
| Exit code: approve or deny refused | 4 | `hitl_agent/core.py` |
<!-- numbers:end -->

CI is defined in `.github/workflows/ci.yml` and runs on every push, on Python 3.11 and
3.13 on ubuntu-latest. It first passed on 2026-11-04 at commit b7644ed. Later runs are
on the [Actions page](https://github.com/Zacharon/hitl-agent/actions).

## What I'd do next

- Improve source tracing beyond conservative exact-value matches; paraphrases remain unknown.
- Gate reads of files marked sensitive, which would close the first known limit.
- Move approval to a separate process with its own credentials, so that the boundary no
  longer depends on the same OS user.
- Evaluate stronger local models that can follow the action format and actually
  reach the injected material. Dispatch behavior and model behavior are separate checks.

## License

MIT. See [LICENSE](LICENSE).
