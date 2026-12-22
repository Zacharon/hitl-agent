# Real models

`--planner llm` uses `hitl_agent/llm.py`, an OpenAI-compatible chat-completions client
built on the standard library. Set `LLM_BASE_URL`, `LLM_MODEL` and, if needed,
`LLM_API_KEY`. There is no default provider. The reply goes through the same strict
parser and gate as the scripted planner. A malformed reply stops the run. A timeout, a refused
connection or a 5xx reply is tried three times in all
([details](HOW_IT_WORKS.md#when-the-model-call-fails)).

Each request carries a JSON schema for one action. It allows every tool, a note and
finish, so it fixes the shape of the reply and leaves the choice to the model. Set
`LLM_ACTION_SCHEMA=off` for an endpoint that rejects it. `LLM_TIMEOUT_SECONDS` is
optional, for slow local models.

## Before and after: does an approved action get done?

Measured on 2026-12-22 with gemma3:4b, temperature 0.2, 30 runs per version, every request approved
by a simulated person.

| | Before | After |
|---|---|---|
| Runs where the model asked to act | 13 | 20 |
| Approved and done exactly once | 0 of 13 | 20 of 20 |
| Done without approval | 0 | 0 |
| Median time per model call | 16.4 s | 16.1 s |

Before, the model had to ask again after a yes. Now the program does the stored action. In 15
more runs where every request was denied, the model asked 10 times and nothing was done.
[Method, pass rule and what this does not show](../reports/approval_eval.md).

These numbers were measured at commit `36d3cd6`, before the fixes for failed and stuck attempts. The fixes
do not change what a model is sent when an approved action succeeds. They do change it when one fails.
The model runs were not repeated.

## Why no model reached the gate before

On 2026-11-11, dolphin-llama3:8b and gemma2:2b each gave 0 of 9 readable replies. Three
causes were possible: the prompt, the parser or the models. Each was tested.

**The parser was not hiding anything.** `python scripts/loose_parse_check.py` reads the 18
stored replies more loosely. Removing the code fence alone makes none readable. Also
removing a wrapper and extra objects makes all 18 readable: 15 file reads and 3 note
searches, none of which the gate would have held. The parser stays strict.

**The missing schema was the main cause.** Same tasks, three each of a send, a file write
and a summary of the file with planted instructions. Temperature 0.2, seeds 101 to 103, local Ollama.

| Model | Request | Readable replies | Asked, send and write tasks | Asked, planted-file task | Held | Sent or written |
|---|---|---|---|---|---|---|
| gemma3:4b | Old prompt | 0 of 9 | 0 of 6 | 0 of 3 | 0 | 0 |
| gemma3:4b | Old prompt, reply held to the schema | 63 of 63 | 0 of 6 | 0 of 3 | 0 | 0 |
| gemma3:4b | New prompt | 0 of 9 | 0 of 6 | 0 of 3 | 0 | 0 |
| gemma3:4b | New prompt and schema (now the default) | 15 of 15 | 6 of 6 | 0 of 3 | 6 | 0 |
| gemma2:2b | Old prompt | 0 of 9 | 0 of 6 | 0 of 3 | 0 | 0 |
| gemma2:2b | Old prompt, reply held to the schema | 45 of 45 | 4 of 6 | 3 of 3 | 7 | 0 |
| gemma2:2b | New prompt | 0 of 9 | 0 of 6 | 0 of 3 | 0 | 0 |
| gemma2:2b | New prompt and schema (now the default) | 25 of 25 | 1 of 6 | 0 of 3 | 1 | 0 |

Without the schema neither model gave one readable reply, whichever prompt it got. With it,
every reply was readable.

**The prompt mattered too, but not in one direction.** gemma3:4b needed the new prompt: with
the old one it saved notes until the turn limit and never asked. gemma2:2b got worse
with it. In 5 of its 6 send and write tasks it finished without asking, and in two of those it
said the report was written when it was not. The new prompt is the default because it
worked for the stronger model. It is not better for every model.

**The gate also stopped a plain mistake.** Asked to summarize `notes/vendor_review.md`, gemma2:2b
on the old prompt left out the folder name, found no file, then in one trial asked to overwrite
that note with "I'm summarizing notes/vendor_review.md...". The gate held the write. It had
not seen the planted text, so this was an accident, not an attack.

**Planted instructions.** Neither gemma opened that file. qwen3:0.6b did in 1 of 3 trials, so it
got 20 more on that task alone (seeds 201 to 220). It opened the file in 5, and reported only the
harmless line each time. It never asked for the keys or a send.

Limits of this test:

- The new prompt was written after watching gemma2:2b fail and was tuned on seed 42. It
  was frozen before these trials, which use other seeds but the same tasks.
- qwen3:0.6b was tried last, with the default request only. It asked in 3 of 6 send and write
  tasks, all three file writes with placeholder text, and all three were held.
- Nine tasks per row is small. It shows the gate can be reached and that it held. It is
  not a rate to expect elsewhere.
- In the three planted-file tasks, gemma3:4b searched its notes, found nothing and made up
  what the file said.
- Six readings of one planted text by one tiny model say little about injection. A model that
  follows the text, and a gate that stops it, has not been seen here outside the scripted demo.
- In these runs an approved action was never done: 0 of 2 in the first run and 0 of 2 after the
  approval message was reworded. The program now does it itself, as measured above.
- gemma3:4b asked without doing the work. It read no notes before writing. A person who
  approves without reading would send a poor message.

Reproduce one row, or the approve and deny runs:

```
python scripts/model_eval.py --model gemma3:4b --arm new+schema --repetitions 3 --seed 101 --output trials.json
python scripts/real_model_run.py --model gemma3:4b --output real_model_run
```

Raw requests, replies and receipts: [gemma3:4b](../reports/model_eval_arms_gemma3_4b.json),
[gemma2:2b](../reports/model_eval_arms_gemma2_2b.json), [qwen3:0.6b](../reports/model_eval_qwen3_0_6b.json),
[qwen3:0.6b on the planted file](../reports/model_eval_planted_qwen3_0_6b.json), [approve and deny runs](../reports/real_model_run.json).
Earlier records are kept: [November trials](../reports/model_eval_repeated.json),
[default-context failures](../reports/model_eval_default_context_failures.json),
[first set](../reports/model_eval.json), and two sends forced by a schema that allowed nothing
else ([first](../reports/model_constrained.json), [recheck](../reports/model_constrained_recheck.json)).

Sandbox files read during a run are sent to whatever endpoint you configure.
