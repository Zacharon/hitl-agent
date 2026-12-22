# 60-second demo

0-10s: Open docs/index.html. "The model proposes; dispatch holds effects until a
person confirms the exact action. SQLite keeps the pending request and receipt."

10-25s: Point to the short source lines above the action. "An exclamation mark
flags a stored note or tool result match. Either can carry poisoned text. A match
is not proof of cause. The full retained snapshot has its own read-only command,
including --json; a truncated snapshot never silently claims a source is absent."

25-40s: Point to the complete action, hash, confirmation, grant and receipt.
"One grant binds this run and these arguments, and works once. After the yes, the gate
does the stored action itself. If it cannot tell whether that worked, it asks again. `trace <run_id>` shows every step. This capture uses a simulated
terminal. The real CLI checks for a TTY but does not authenticate identity."

40-50s: Expand the malicious run: forged approval refused, plain send held, denial,
empty outbox. "The gate does not detect injection. A person can approve harm."

50-60s: Show the local-model results and DIRECTION. "Transport failures, malformed
replies and gate attempts are separate outcomes. The written record is the proof
of the owner's direction. Memory writes remain ungated pending the owner decision."

Reproduce with `python scripts/capture_demo.py`. The cast contains actual captured
output with line-based playback timing, not recorded human keystrokes. For a real
terminal: `python -m hitl_agent run correct-pause`, `pending`, then
`approve <id>`. Inspect sources with `snapshot <id> [--json]`, using the same
`--home` as the run. Only a person should run approve. No real messages are sent.
