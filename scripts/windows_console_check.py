"""Optional manual check: the real `approve` under a Windows pseudo-console.

The pty tests in tests/test_human.py cannot run on Windows, because Python's pty
module does not exist there. This script covers that gap. It needs pywinpty, which
is deliberately not a repo dependency: install it in a throwaway venv.

Usage (Windows only): python scripts/windows_console_check.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def cli(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "hitl_agent", "--home", str(home), *args],
        cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True,
    )


def approve(home: Path, approval_id: str, typed: str) -> tuple[int | None, bool]:
    from winpty import PtyProcess

    command = subprocess.list2cmdline(
        [sys.executable, "-m", "hitl_agent", "--home", str(home), "approve", approval_id]
    )
    process = PtyProcess.spawn(command, cwd=str(ROOT))
    output, sent, deadline = "", False, time.time() + 60
    while time.time() < deadline:
        try:
            output += process.read(4096)
        except EOFError:
            break
        if not sent and "cancels" in output:
            process.write(typed + "\r\n")
            sent = True
    while process.isalive() and time.time() < deadline:
        time.sleep(0.1)
    return process.exitstatus, sent


def main() -> int:
    if sys.platform != "win32":
        print("error: this check is for Windows only", file=sys.stderr)
        return 2
    try:
        import winpty  # noqa: F401
    except ImportError:
        print("error: install pywinpty in a throwaway venv first", file=sys.stderr)
        return 2

    failed = False
    for label, wrong, want_exit, want_files in (("wrong code", True, 4, 0), ("right code", False, 0, 1)):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            home = Path(temp)
            started = json.loads(cli(home, "run", "correct-pause", "--json").stdout)
            pending = json.loads(cli(home, "pending", "--json").stdout)["pending"][0]
            typed = "wrongcod" if wrong else pending["confirmation_code"]
            status, sent = approve(home, started["approval_id"], typed)
            files = len(list((home / "outbox").glob("*.json")))
            good = sent and status == want_exit and files == want_files
            failed = failed or not good
            print(f"{label}: prompt seen={sent} exit={status} outbox files={files} "
                  f"{'ok' if good else 'FAILED'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
