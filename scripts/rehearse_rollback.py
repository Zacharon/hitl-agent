"""Rehearse the compatibility rollback on disposable state before saving a launcher."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OLD = "c5ce8c4a31142c041993a750742c4defb8f2c9bf"
KEEP = ("chain.py", "store.py", "human.py")
MARKER = "synthetic approval text for rollback"
BOOT = """from hitl_agent.cli import main
raise SystemExit(main())
"""
PREFLIGHT = """import os
from hitl_agent.cli import build_parser
from hitl_agent.chain import verify_chain
from hitl_agent.store import Store

home = build_parser().parse_args().home
if home is None:
    raise SystemExit("Use --home EXISTING_HOME followed by a command.")
db = home / "agent.db"
if not db.is_file():
    raise SystemExit("Missing upgraded database.")
legacy = os.environ.get("HITL_LEGACY_RECEIPTS", "0")
if not legacy.isdecimal():
    raise SystemExit("HITL_LEGACY_RECEIPTS must be a whole number.")
store = Store.read_only(db)
try:
    result = verify_chain(store.receipts(include_prompt=True), int(legacy))
finally:
    store.close()
if not result["ok"] or not result["checked"]:
    raise SystemExit("Stop: no intact receipt chain.")
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def launcher(files, boot):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, content in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(name), content)
        archive.writestr(zipfile.ZipInfo("__main__.py"), boot)
    return stream.getvalue()


def cli(app, home, *args, expected=0):
    env = {k: v for k, v in os.environ.items() if k != "HITL_LEGACY_RECEIPTS"}
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(app), "--home", str(home), *args, "--json"],
        capture_output=True, text=True, timeout=30, cwd=home.parent, env=env,
    )
    require(proc.returncode == expected, f"{args[0]} returned {proc.returncode}, expected {expected}")
    return json.loads(proc.stdout) if proc.stdout else None


def rehearse(folder):
    old_zip = subprocess.check_output(
        ["git", "archive", "--format=zip", OLD, "hitl_agent"], cwd=ROOT, timeout=30,
    )
    with zipfile.ZipFile(BytesIO(old_zip)) as archive:
        old = {name: archive.read(name) for name in archive.namelist() if name.endswith(".py")}
    current = {f"hitl_agent/{p.name}": p.read_bytes() for p in (ROOT / "hitl_agent").glob("*.py")}
    compatible = {**old, **{f"hitl_agent/{name}": current[f"hitl_agent/{name}"] for name in KEEP}}
    legacy, rollback, forward = (folder / name for name in ("old.pyz", "rollback.pyz", "current.pyz"))
    legacy.write_bytes(launcher(old, BOOT))
    rollback.write_bytes(launcher(compatible, PREFLIGHT + BOOT))
    forward.write_bytes(launcher(current, BOOT))

    # Only the rehearsal creates synthetic data. The saved launcher cannot initialize a home.
    sys.path.insert(0, str(ROOT))
    from hitl_agent.store import Store

    for app in (legacy, rollback):
        home = folder / app.stem
        home.mkdir()
        store = Store(home / "agent.db")
        try:
            store.insert_receipt(1, "trial", "human", "send_message", "sample", None,
                                 None, "approval_granted", prompt=MARKER)
        finally:
            store.close()
        start = cli(forward, home, "verify-receipts")
        rows = cli(app, home, "receipts")["receipts"]
        filtered = cli(app, home, "receipts", "--run", "trial")["receipts"]
        require(rows == filtered and len(rows) == 1, "Unexpected receipt selection")
        cli(app, home, "run", "correct-pause")
        if app == legacy:
            require(rows[0].get("prompt") == MARKER, "Raw rollback did not reproduce disclosure")
            broken = cli(forward, home, "verify-receipts", expected=4)
            require(not broken["ok"], "Raw rollback did not reproduce a broken chain")
            cli(rollback, home, "receipts", expected=1)
            print("Reproduced raw downgrade disclosure and broken chain. Launcher refused broken state.")
            continue

        require("prompt" not in rows[0] and MARKER not in json.dumps(rows), "Prompt exported")
        extended = cli(forward, home, "verify-receipts")
        after = cli(forward, home, "receipts", "--include-prompt")["receipts"]
        require(after[0]["prompt"] == MARKER and after[0]["entry_hash"] == start["head"],
                "Original receipt changed")
        require(extended["checked"] > start["checked"] and after[1]["prev_hash"] == start["head"],
                "Fallback failed to extend original chain")
        cli(forward, home, "run", "correct-pause")
        end = cli(forward, home, "verify-receipts")
        require(end["checked"] > extended["checked"], "Return to current release did not append")
        print("Original prompt preserved. Chained rows before, during and after rollback:",
              start["checked"], extended["checked"], end["checked"])
    missing = folder / "missing"
    cli(rollback, missing, "receipts", expected=1)
    cli(rollback, home, "--home", str(missing), "receipts", expected=1)
    require(not missing.exists(), "Launcher initialized missing state")
    return rollback.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Save the tested fallback as a new .pyz")
    args = parser.parse_args()
    if args.output and args.output.suffix != ".pyz":
        parser.error("Use a new .pyz file")
    with tempfile.TemporaryDirectory() as tmp:
        bundle = rehearse(Path(tmp))
    if args.output:
        with args.output.open("xb") as handle:
            handle.write(bundle)
    print("Compatibility launcher SHA-256:", sha256(bundle).hexdigest())


if __name__ == "__main__":
    main()
