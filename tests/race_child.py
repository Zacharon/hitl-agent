"""A child process for test_race.py. It waits for the word to go, then tries to carry out
the approved action. Run by the tests only:

    python -m tests.race_child HOME RUN_ID CLOCK
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from hitl_agent import core
from hitl_agent.store import Store


def main(home: str, run_id: str, clock: str) -> None:
    env = core.Env(Path(home), clock=lambda: int(clock))
    look = Store.next_to_carry_out

    def look_slowly(self, run_id):
        """Give the others time to see the same free action before this one claims it."""
        row = look(self, run_id)
        time.sleep(0.3)
        return row

    Store.next_to_carry_out = look_slowly
    print("ready", flush=True)
    sys.stdin.readline()
    result = env.gate().carry_out_approved(run_id, lambda call, result: None)
    print(result.status if result else "nothing to do", flush=True)
    env.close()


if __name__ == "__main__":
    main(*sys.argv[1:])
