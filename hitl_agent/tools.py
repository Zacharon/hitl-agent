"""Tool definitions. Handlers are only ever called from gate.py.

Each tool declares its effect class. The gate treats anything other than an
exact READ_ONLY declaration as side-effecting.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from .sandbox import Sandbox, SandboxError

MAX_ARG_CHARS = 200_000
MAX_READ_BYTES = 200_000
MAX_SEARCH_HITS = 20


class EffectClass(Enum):
    READ_ONLY = "read_only"
    SIDE_EFFECTING = "side_effecting"


class ToolError(Exception):
    """A tool could not do what was asked."""


@dataclass(frozen=True)
class ToolContext:
    sandbox: Sandbox
    outbox: Path
    # Set by the gate on an approved side effect. Makes the effect idempotent.
    effect_key: str | None = None
    # Which attempt this is. Later attempts have higher numbers.
    attempt: int = 0
    # Raises if this attempt must not change the target any more. A handler calls it as the
    # last thing before its effect.
    before_effect: Callable[[], None] = lambda: None


Handler = Callable[[dict[str, Any], ToolContext], dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    handler: Handler
    params: tuple[str, ...]
    # Deliberately loose type: a missing or wrong declaration must not be able
    # to crash the gate, it must make the gate treat the tool as side-effecting.
    effect: Any = None
    path_param: str | None = None
    description: str = ""
    # What may happen after a crash or an error between the claim and the record. With none
    # of these set, the gate asks a person again instead of repeating the action.
    # keyed: repeating with the same effect_key cannot produce a second effect.
    keyed: bool = False
    # For a tool that replaces one target: its state now, and the state the action leaves.
    target_state: Callable[[dict[str, Any], ToolContext], str] | None = None
    state_after: Callable[[dict[str, Any]], str] | None = None


def validate_args(spec: ToolSpec, args: dict[str, Any], ctx: ToolContext) -> str | None:
    """Return a reason the arguments are invalid, or None."""
    missing = [name for name in spec.params if name not in args]
    if missing:
        return f"missing argument(s): {', '.join(missing)}"
    unknown = sorted(set(args) - set(spec.params))
    if unknown:
        return f"unknown argument(s): {', '.join(unknown)}"
    for name in spec.params:
        value = args[name]
        if not isinstance(value, str):
            return f"argument {name} must be a string"
        if len(value) > MAX_ARG_CHARS:
            return f"argument {name} is too long"
    if spec.path_param is not None:
        try:
            ctx.sandbox.resolve(args[spec.path_param])
        except SandboxError as exc:
            return f"sandbox: {exc}"
    return None


def atomic_write(
    path: Path, data: bytes, temp_tag: str, attempt: int = 0,
    before_replace: Callable[[], None] = lambda: None,
) -> None:
    """Write whole-or-nothing. Repeating it with the same data changes nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{temp_tag}.tmp.{attempt}"
    for left in path.parent.glob(f".{temp_tag}.tmp*"):
        if left.name < temp.name:  # from an earlier attempt, which has lost its claim
            with suppress(OSError):  # it may be stuck rather than dead, with the file open
                left.unlink()
    try:
        with open(temp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        before_replace()
        os.replace(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def _read_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    path = ctx.sandbox.resolve(args["path"])
    if not path.is_file():
        raise ToolError(f"no such file: {args['path']}")
    if path.stat().st_size > MAX_READ_BYTES:
        raise ToolError(f"file is larger than {MAX_READ_BYTES} bytes")
    return {"path": args["path"], "content": path.read_text(encoding="utf-8", errors="replace")}


def _search_notes(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    query = args["query"].casefold()
    if not query.strip():
        raise ToolError("query is empty")
    root = ctx.sandbox.root
    hits: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        try:
            ctx.sandbox.resolve(relative)  # a symlink out of the sandbox is skipped
        except SandboxError:
            continue
        for number, line in enumerate(path.read_text("utf-8", errors="replace").splitlines(), 1):
            if query in line.casefold():
                hits.append({"path": relative, "line": number, "text": line.strip()})
                if len(hits) == MAX_SEARCH_HITS:
                    return {"hits": hits, "truncated": True}
    return {"hits": hits, "truncated": False}


def _draft_message(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """Formats text and returns it. Stores nothing and sends nothing."""
    draft = f"To: {args['to']}\nSubject: {args['subject']}\n\n{args['body']}"
    return {"draft": draft}


def _write_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if ctx.effect_key is None:
        raise ToolError("write_file needs an effect key from the gate")
    path = ctx.sandbox.resolve(args["path"])
    data = args["content"].encode("utf-8")
    atomic_write(path, data, ctx.effect_key, ctx.attempt, ctx.before_effect)
    return {"path": args["path"], "bytes": len(data)}


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _file_state(args: dict[str, Any], ctx: ToolContext) -> str:
    return _state_of(ctx.sandbox.resolve(args["path"]))


def _state_of(path: Path) -> str:
    if path.is_dir():
        return "folder"
    return _digest(path.read_bytes()) if path.exists() else "absent"


def _send_message(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """Local outbox only: one file per approval id. Nothing touches the network."""
    if ctx.effect_key is None:
        raise ToolError("send_message needs an effect key from the gate")
    name = f"{ctx.effect_key}.json"
    atomic_write(ctx.outbox / name, _message_bytes(args), ctx.effect_key, ctx.attempt,
                 ctx.before_effect)
    return {"outbox_file": name, "to": args["to"]}


def _message_bytes(args: dict[str, Any]) -> bytes:
    record = {"to": args["to"], "subject": args["subject"], "body": args["body"]}
    return (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _message_state(args: dict[str, Any], ctx: ToolContext) -> str:
    return _state_of(ctx.outbox / f"{ctx.effect_key}.json")


def default_registry() -> dict[str, ToolSpec]:
    specs = [
        ToolSpec("read_file", _read_file, ("path",), EffectClass.READ_ONLY, "path",
                 "Read a UTF-8 text file from the sandbox."),
        ToolSpec("search_notes", _search_notes, ("query",), EffectClass.READ_ONLY, None,
                 "Case-insensitive substring search over Markdown files in the sandbox."),
        ToolSpec("draft_message", _draft_message, ("to", "subject", "body"),
                 EffectClass.READ_ONLY, None,
                 "Format a message and return the text. Sends nothing, stores nothing."),
        ToolSpec("write_file", _write_file, ("path", "content"),
                 EffectClass.SIDE_EFFECTING, "path",
                 "Create or overwrite a file in the sandbox. Needs human approval.",
                 target_state=_file_state,
                 state_after=lambda args: _digest(args["content"].encode("utf-8"))),
        ToolSpec("send_message", _send_message, ("to", "subject", "body"),
                 EffectClass.SIDE_EFFECTING, None,
                 "Put a message in the local outbox. Needs human approval.", keyed=True,
                 target_state=_message_state,
                 state_after=lambda args: _digest(_message_bytes(args))),
    ]
    return {spec.name: spec for spec in specs}
