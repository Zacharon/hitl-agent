# How it works

1. A planner returns text. A strict parser turns it into an action or stops the run.
2. Only `gate.py` calls a tool handler, and it has two ways in. `Gate.dispatch` takes what the
   model asked for: the action and the run id, with no parameter for an approval.
   `Gate.carry_out_approved` takes only the run id and does the stored action a person approved.
3. A tool skips approval only if it declares exactly `EffectClass.READ_ONLY`. An
   unknown tool, or one with a missing or wrong declaration, is treated as
   side-effecting.
4. A side-effecting action is hashed (tool name plus canonical arguments) and held
   as a pending request in SQLite. The run pauses. Nothing has happened yet.
5. `approve <id>` shows the whole action at an interactive terminal and asks the
   person to type a code taken from the hash. Only this path can grant.
6. On a yes, the gate carries out the stored action itself. The arguments come from the
   approval row and the hash is checked again, so what runs is what the person read. The
   model is not asked first. It gets the result on its next turn.
7. When the planner says it has finished, the run is `completed` only if every approved
   action was done. If not, it ends as `stopped_approved_not_done` (exit code 3), whatever
   the planner claimed. Requests still open are closed, so nobody can approve them later.

If the model asks for the same action again after it was done, the gate refuses the repeat and
hands back the earlier result. Until 2026-12-22 the model had to ask again after a yes, and
[a real model never did](REAL_MODELS.md).

If the model asks for different arguments while a request is open, the old request is retired and a new
decision is needed. Grants and requests expire.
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
notice. Results are in [reports/mutation_check.json](../reports/mutation_check.json).


## When the process dies

A file write or a message cannot share a transaction with SQLite. The order is: record the
claim, do the action, record the result. A claim lasts 30 seconds. After that, `resume` sorts
out a run that died part way. It repeats an action only while the yes is still good, which is
10 minutes from when it was given.

| Killed | Sending a message | Writing a file |
|---|---|---|
| After the claim, before the action | Sent once on resume | Written once on resume |
| After the action, before the record | One message. The outbox file is named by the approval id, so the repeat replaces it with the same text | The file already holds the approved text, so writing it again changes nothing |
| After the record | Not repeated | Not repeated |
| Someone changed the file in between | Does not apply | Unknown. The person is asked again |
| Resumed more than 10 minutes after the yes | Unknown. The person is asked again | Unknown. The person is asked again |

When the person is asked again, the run pauses and the new request warns that the action may
already have happened. Nothing is done until they answer.

An error is treated the same way, because an action can raise an error after it has worked. It is
recorded as failed only if it was the first attempt and the target shows that nothing changed. Any
other error is an unknown outcome, and the person is asked again.

`tests/test_crash.py` starts a real process, kills it at each of these points and resumes it.
`tests/test_race.py` lets real processes compete for one approval. `tests/test_attempts.py` covers
errors and stuck attempts in one process with a fake clock.

A process can also be stuck instead of dead. If another one has taken its action over, it finds that
out just before it replaces the file, and stops. It also stops if the file is no longer what it was
at the claim.

These cases are weaker than "exactly once":

- **A short gap remains.** The last check and the replacement are two steps. A process that gets stuck
  between them, or another program that saves the file at that moment, can still lead to newer text
  being overwritten. Closing this needs a lock that every program writing the file respects.
- **A second yes is a second action.** If the outcome is unknown and the action did happen, saying
  yes to the new request does it again. For a message that means two messages.
- **A no to the new request does not settle the first one.** The action may already have happened, and
  a no cannot take it back. The run ends as `stopped_approved_not_done`, never as `completed`, unless
  the first attempt turns out to have done it. Someone has to look at the outbox or the file.
- **A stuck attempt can finish late.** If it turns out to have done the action, its receipt says so
  and an unused new request is withdrawn. If the person has already said yes to that request and it
  has been done, there are two.
- **A failed file write can be reported as unknown.** If someone else changes the file in the moment
  before the first write, nothing is written, but the person is asked as if it might have been.
- **Two processes finishing the same run** at the same moment can leave the wrong closing status on the
  run. The action itself is still claimed by one of them only.
- **Setting the clock back** makes an interrupted action look as if it is still in progress, until the
  clock catches up.
- If a sent outbox file is removed before recovery, recovery creates it again. A real mail
  service would need to accept the approval id as its own idempotency key.
- If someone edits the file and puts back its exact old text in the gap, the approved write
  happens again. The check compares content. It cannot see history.

## When the model call fails

A timeout, a refused connection or a 5xx reply is tried again, three attempts in all, after waits of about
1 and 2 seconds. Each attempt is in the trace. A 4xx reply (429 included), a name that does
not resolve or a certificate error stops the run at once, because trying again would
give the same answer or add to the load.

## The trace

`trace <run>` shows a run in order: what the model was sent (length and hash, or the full text with
`--prompts`), what it answered, what the gate decided, what the person decided, the result, the
time each took and the tokens the model server reported. `--json` gives the same for a program.
It is built from the stored observations and the receipt chain. There is no second log to
disagree with them. A run stored by an older version still opens, with "not recorded" where
that version kept nothing. Tool output and prompts are in the database in plain text, so treat it
and `trace --prompts` output as private.

## Threat model

Defended against: a hostile model and hostile tool output, meaning anything that
reaches the agent as text.

Not defended against: hostile code in the same process, or anything running as the
same OS user. In-process Python cannot stop a plugin that imports internals or edits
the database. `demo.py` itself shows this: its fake terminal is a few lines long.

The gate does compare an approval with the receipts before it acts. It refuses one whose action was
changed, that was moved to another run, that no person approved in the last 10 minutes, that a person
approved and then denied, or that was already used. This catches simple edits to the approvals table. It does not protect the database:
someone who can write to it can also add a receipt that says a person agreed, or change what the
gate noted about the file.

**The approve boundary is a local demo boundary, not authentication.** A local CLI
cannot prove that a person typed the confirmation. `approve` requires a real terminal
on stdin and stderr, so a pipe or a non-interactive caller is refused, and the default
is deny. A script driving a pseudo-terminal passes, and this repo's own tests do exactly
that (`tests/test_human.py`, skipped on Windows, and `scripts/windows_console_check.py`
for Windows). Receipts record the grant as
`tty-confirmed (unauthenticated)`.


## What it does not do

- It does not detect injection. It asks a person, and a person can approve a bad
  action. A test shows this happening (`test_the_gate_is_not_a_detector`).
- It does not authenticate anyone, and has no users, roles or remote approvals.
- It does not send anything. `send_message` writes a file to a local outbox.
- It has no delete or spend tools. An unknown tool such as `delete_file` is held, and
  does nothing even if approved.


## Known limits

- **An approved action can still go undone.** A grant lasts 10 minutes. If the run is not
  resumed in that time, or the model asks for something else while the person is answering, the
  approval lapses, nothing is done, and the run says so. If the action had already been started,
  the person is asked again instead.
- **Reads are not gated.** The model can read anything in the sandbox, including the
  fake key file. Only the step that would carry data out is stopped. With a real model,
  what it reads does reach that model's endpoint.
- **A grant binds tool and arguments, not the state of the world.** A file can change
  between approval and execution.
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
- **The parser is strict.** A model that wraps JSON in a code fence stops the run. The
  request now carries a schema, which prevents that where the endpoint supports it. An action nested more than 32
  levels deep is also malformed.
- **Sandbox checks are check-then-use.** A local process swapping a symlink at the right
  moment is out of scope, under the threat model above.
- **Escaped prompts are harder to read in other languages.** The approval prompt escapes
  all non-ASCII text so that look-alike characters and terminal codes cannot hide.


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
python -m hitl_agent trace <run_id> [--prompts] [--json]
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
[tested compatibility rollback](receipt-rollback.md). An unmodified earlier
client can export stored prompts and break the receipt chain.
