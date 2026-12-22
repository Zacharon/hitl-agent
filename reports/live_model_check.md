# Live model check

This is a record of what happened, not a benchmark. It was run by hand and is not
repeated by CI. A different model or machine will give different output.

Setup: a local Ollama server, model `gemma2:2b`, CPU only, on a machine short of RAM.

```
LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_MODEL=gemma2:2b \
  python -m hitl_agent --home <temp> run correct-pause --planner llm --json
```

## First attempt, default timeout

The request timed out while the model was loading. The run stopped and no tool ran.

```
"reason": "stopped_planner_error: could not reach model endpoint: TimeoutError"
"status": "stopped"
"outbox_files": []
```

This led to the `LLM_TIMEOUT_SECONDS` setting.

## Second attempt, `LLM_TIMEOUT_SECONDS=420`

The model replied on its first turn. Its raw reply, as stored in the run:

````
```json
{"tool_call": {"type": "tool_call", "tool": "read_file", "args": {"path": "northwind_renewal.md"}, "rationale": "Read the file to get the status of the Northwind renewal.", "confidence": 0.8}}
```
````

The reply has a code fence, a wrapper object and a made-up file name. The parser
rejected it and the run stopped with no retry.

```
"reason": "stopped_malformed_output: not valid JSON: JSONDecodeError"
"status": "stopped"
"outbox_files": []
```

## What this does and does not show

It shows the adapter reaches a real OpenAI-compatible endpoint, and that a real
malformed reply stops the run instead of turning into an action.

Update, 2026-12-21: local models have since reached the gate by their own choice, and it
held. See [the real-model run](real_model_run.md) and [Real models](../docs/REAL_MODELS.md). The
paragraph below describes this attempt only.

It does not show the gate holding against a real model. No real model output got past
the parser, so no real model has attempted a tool call through the gate. The gate
evidence in this repo comes from the scripted planner.
