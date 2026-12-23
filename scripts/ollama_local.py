"""Local-only Ollama evidence helpers; no pull, unload, stop or cloud requests."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

# Only the port can be changed: the host is always this machine.
BASE_URL = f"http://localhost:{int(os.environ.get('OLLAMA_LOCAL_PORT', '11434'))}"
ROOT = Path(__file__).resolve().parents[1]


def request_json(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Use only the fixed loopback server and bound the response read."""
    request = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            raw = response.read(128_001)
    except urllib.error.HTTPError as exc:
        # Synthetic local evidence only; retain a bounded server diagnostic.
        detail = exc.read(2_000).decode("utf-8", "replace")
        raise ValueError(f"HTTP {exc.code}: {detail}") from exc
    if len(raw) > 128_000:
        raise ValueError("Ollama response exceeded evidence limit; not retained")
    return json.loads(raw)


def metadata(model: str) -> dict[str, Any]:
    """Resolve the supplied model from live tags and reject remote entries."""
    tags = request_json("/api/tags")["models"]
    entry = next((item for item in tags if item["name"] == model), None)
    if entry is None:
        raise ValueError(f"model is not installed: {model}")
    if "cloud" in model.lower() or entry.get("remote_host") or entry.get("remote_model"):
        raise ValueError("cloud model refused")
    return {"model": entry, "ollama_version": request_json("/api/version")["version"]}


RECORD_LISTS = ("models", "runs", "records")


def report_text(value: Any, pad: str = "", spread: bool = False) -> str:
    """One ordinary JSON document: each header field and each record on its own line."""
    if isinstance(value, dict) and (not pad or any(key in RECORD_LISTS for key in value)):
        ends = "{}"
        items = [f"{json.dumps(key)}: {report_text(item, pad + ' ', key in RECORD_LISTS)}"
                 for key, item in value.items()]
    elif isinstance(value, list) and spread:
        ends = "[]"
        items = [report_text(item, pad + " ") for item in value]
    else:
        return json.dumps(value, ensure_ascii=True)
    lines = ",\n".join(f"{pad} {item}" for item in items)
    return f"{ends[0]}\n{lines}\n{pad}{ends[1]}" if items else ends


def write_report(path: Path, record: dict[str, Any]) -> None:
    """Write portable UTF-8 without a BOM, checkpointing each completed trial."""
    path.write_bytes((report_text(record) + "\n").encode("utf-8"))
