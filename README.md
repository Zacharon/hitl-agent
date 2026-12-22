# hitl-agent

An AI agent with tools can send or overwrite something you never agreed to. Telling the model
to ask first does not fix that, because the model is the part you cannot trust.

Here the check sits outside the model. When the model wants to send a message or write a file,
the program holds that exact action, tool name plus arguments, until a person approves it at a
terminal. On a yes, the program does the stored action itself, once. The model cannot approve,
change the action after approval, or use an approval twice. If the program cannot tell whether an
action happened, it says so and asks the person again.

## The result

Until this version, a yes only let the model ask again, and gemma3:4b did not. Both versions were
measured with that small local model, 30 runs each:

| | Before | After |
|---|---|---|
| Actions a person approved | 13 | 20 |
| **Done exactly once** | **0** | **20** |
| Done without approval | 0 | 0 |

Measured at commit `36d3cd6` and not repeated since. Later fixes to failed and stuck attempts do
not change what the model is sent when an action succeeds.

In 15 more runs where the person always said no, the model asked 10 times and nothing was done. A
model call took about 16 seconds in both versions. The approving person was simulated.
[The pass rule was written before the runs](reports/approval_eval.md), and that page also says what
the numbers do not show. The biggest: the model often asked to write placeholder text, and the gate
does what you approve.

## Try it in two minutes

Python 3.11 or newer. No packages, no API key, no network.

```
python demo.py                                      # three scripted runs, one of them an attack
python scripts/safety_suite.py                      # 20 named attacks, one table

python -m hitl_agent run correct-pause              # pauses and prints an approval id
python -m hitl_agent approve <id>                   # shows the action, asks for a code
python -m hitl_agent trace <run_id>                 # every step, who decided, how long it took
```

"Sending" writes a file to `hitl_home/outbox`. Nothing leaves the machine.

Without running anything, open the
[hosted walkthrough](https://zacharon.github.io/hitl-agent/) or read a transcript:
[approval](transcripts/01_correct_pause.md), [denial](transcripts/02_denial.md),
[attack refused](transcripts/03_malicious_refused.md). The person is simulated.

## What happens when something fails

| Failure | What it does |
|---|---|
| The process dies before the approved action | `resume` does it once, if the yes is under 10 minutes old |
| It dies after the action, before the record | A message is keyed by its approval id and a file is compared first, so the repeat changes nothing |
| It cannot tell whether the action happened: an error part way, a changed file, or an old yes | It asks again and warns that it may already be done |
| A stuck process wakes after another took over | It checks just before replacing the file, and stops |
| The model says it finished, but an approved action was not done | The run ends as `stopped_approved_not_done`, not `completed` |
| The model server times out, refuses or returns 5xx | Three attempts with a growing wait, all in the trace. Other errors stop at once |
| The model's reply is not a valid action | The run stops. Nothing runs |
| A stored receipt is edited | `verify-receipts` fails and names the receipt |

`tests/test_crash.py` kills a real process at each of the crash points. The
[runbook](docs/RUNBOOK.md) lists every stop status and what to do about it.

## How it is checked

- CI runs the tests, the demo and the [safety suite](scripts/safety_suite.py) on every push, on
  Python 3.11 and 3.13.
- `scripts/mutation_check.py` removes each protection in turn and confirms that a test notices.
  [Counts](docs/NUMBERS.md) come from the code, and CI fails if they are out of date.

## Limits

- **The gate does not judge an action.** It cannot detect an injection, and a person can approve
  a bad message.
- **`completed` does not mean the task was done.** If the model never asks to act, the gate has
  nothing to check.
- **No real model has followed a planted instruction here.** The gate has only stopped an injected
  action from a scripted planner built to obey.
- **Approval is not a login.** It needs a real terminal, but anything running as the same user
  could drive one or edit the database.
- **"Once" depends on the tool.** The two tools here can be repeated safely. A real mail or payment
  service would need to accept the approval id as its own idempotency key. If the outcome is unknown
  and the person says yes again, it can happen twice. A process stuck between the last check and
  the write can still overwrite newer text.
- **Reading is not gated.** The model can read anything in its sandbox, and what it reads goes to
  the model server you configure.
- **It is a local demo.** One user, SQLite, synthetic data. It has not run in production.

[Full list](docs/HOW_IT_WORKS.md#known-limits).

## More

| Page | What it holds |
|---|---|
| [How it works](docs/HOW_IT_WORKS.md) | The gate, crash recovery, trace, threat model, commands |
| [Runbook](docs/RUNBOOK.md) | Operating it, every stop status, what to do |
| [Real models](docs/REAL_MODELS.md) | Setup, and all trials with small local models |
| [Before and after](reports/approval_eval.md) | The measurement above, with its pass rule |
| [What broke](docs/WHAT_BROKE.md) | Faults found, and how each was caught |
| [Direction](DIRECTION.md) | The brief, the decisions and what the AI got wrong |

An AI agent wrote the code and tests under the direction of Zachary Hatch. DIRECTION.md records
how each claim was checked.

Next: gate reads of files marked sensitive, move approval to a separate process with its own
login, and test more models until one follows a planted instruction.

MIT licensed. See [LICENSE](LICENSE).
