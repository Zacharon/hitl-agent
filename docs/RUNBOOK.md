# Runbook

How to operate a run, what each ending means and what to do about it. This is a local demo.
Nothing here describes a production service.

## Normal operation

```
python -m hitl_agent run correct-pause   # pauses with an approval id
python -m hitl_agent pending             # what is waiting, across runs
python -m hitl_agent approve <id>        # or: deny <id>
python -m hitl_agent resume <run_id>     # only if the run did not continue by itself
python -m hitl_agent trace <run_id>      # what happened, step by step
python -m hitl_agent verify-receipts     # is the record intact
```

`approve` and `deny` continue the run for you. A yes is good for 10 minutes. An unanswered
request expires after 24 hours. Use the same `--home` for every command on one run.

To use a real model, set `LLM_BASE_URL` and `LLM_MODEL` and add `--planner llm`. Keep those
set when you approve, because the run continues with the same planner.

## A paused run

| `reason` says | Meaning | Do this |
|---|---|---|
| `waiting for a human decision on <id>` | An action is held. Nothing has happened. | Read it, then `approve` or `deny` |
| the same, plus `was interrupted and may already have been done` | An approved action was started, and the program cannot tell whether it finished. It raised an error part way, the file changed, or the run was resumed more than 10 minutes after the yes. | Look at the outbox or the file first. If the action is there, `deny`. If it is not, `approve` does it: a message is sent, or the file is written over whatever is in it now. Saying yes to something already done does it twice |
| `another attempt holds this claim; retry after 30s` | Another process may be doing the approved action now. | Wait 30 seconds, then `resume` |

## A stopped run

All of these exit with code 3. A stopped run is final: its open requests are closed and
`resume` will not restart it. Start a new run after fixing the cause.

| Status | Meaning | Do this |
|---|---|---|
| `stopped_approved_not_done` | A person said yes, and there is no record that the action was done. The yes expired before the run continued, the action failed and changed nothing, or the model asked for something else in between. Or nobody could tell whether it was done, and the person said no to doing it again. | Read `trace` for the reason. Check the outbox or file. Start a new run and answer within 10 minutes |
| `stopped_malformed_output` | The model's reply was not one valid action. It is not retried. | Read the raw reply in `trace`. If it is JSON inside a code fence, the endpoint is ignoring the schema |
| `stopped_planner_error` | The model could not be reached after three attempts, or the error was one that retrying cannot fix, such as HTTP 401 or a missing model. | `trace` lists each attempt. Fix the endpoint, model name or key |
| `stopped_step_limit` | 16 model turns without a finish. | Read `trace` for a loop. A smaller task or a stronger model is the usual fix |

## A refused approval

`approve` and `deny` exit with code 4 when they change nothing.

| Outcome | Meaning | Do this |
|---|---|---|
| `approve_refused_no_tty` | Not an interactive terminal. | Run it yourself in a terminal. This is deliberate |
| `approve_refused_bad_confirmation` | The typed code did not match. | The request is still open. Try again |
| `approve_refused_not_pending` | Already answered, expired or closed. | `trace` shows which |
| `deny_refused_not_open` | Nothing left to deny. It was done, or already denied, expired or closed. | `trace` shows which |
| `approve_refused_hash_mismatch` | The stored action no longer matches its hash. | Treat the database as tampered with. See below |
| `approve_refused_unknown_id` | No such request in this home folder. | Check the id and `--home` |

Exit code 2 is a usage or lookup error.

## The receipt check fails

1. Stop using that home folder and copy it somewhere safe.
2. Run `verify-receipts --json`. It names the first receipt that does not match.
3. Compare the outbox and files with `trace`. The database cannot be trusted alone.
4. If the database was made before the hash chain existed, old receipts have no hash. Pass how
   many you know there are with `--legacy N`. Do not guess the number.

A passing check does not rule out someone with write access who rebuilt the whole chain or cut
off its end. Keep the head hash and count somewhere else if that matters.

## Going back to an older version

Do not open an upgraded database with an unmodified older version. Follow the
[tested rollback](receipt-rollback.md).
