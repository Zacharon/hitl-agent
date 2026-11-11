# 60-second demo

0?10s: Open docs/index.html. ?This is a local approval queue with durable SQLite state. The planner proposes; dispatch enforces.?

10?25s: Expand the successful run. Point to held_for_approval before any outbox file, then the escaped source snapshot at confirmation. ?Notes and tool output can be poisoned. Matches are evidence to inspect, not trusted attribution.?

25?40s: Point to the hash confirmation, simulated grant, and executed receipt. ?A grant is for this run and exact arguments, once. This recorded terminal is simulated; the real CLI requires a TTY but does not authenticate identity.?

40?50s: Show the malicious run: forged approval refused, plain send held, denial, empty outbox. ?The gate does not detect injection; a person can still approve harm.?

50?60s: Show README's failures and DIRECTION. ?The evidence is what broke and which checks caught it. Memory writes remain ungated pending the owner decision.?

Reproduce: `python scripts/capture_demo.py`. For an interactive terminal: `python -m hitl_agent run correct-pause`, `python -m hitl_agent pending`, then `python -m hitl_agent approve <id>`. Only a person should run approve. No real messages are sent.
