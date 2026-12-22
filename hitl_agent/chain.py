"""Hash chain over the receipts log.

Every receipt stores the hash of the receipt before it (`prev_hash`) and its own
hash (`entry_hash`). Editing, deleting or reordering any stored receipt breaks
the chain at that point, and `verify_chain` reports where.

The format is fixed so that other processes (the TypeScript approval service,
the Postgres store) can append receipts that verify here:

    record     = the HASHED_FIELDS of the receipt, as a JSON object
    encoding   = keys sorted, separators "," and ":", every non-ASCII character
                 escaped as \\uXXXX with lowercase hex (Python json.dumps with
                 ensure_ascii=True), null for a missing value, integers as digits
    entry_hash = sha256_hex(prev_hash + "\\n" + encoding)
    prev_hash  = GENESIS for the first receipt

Limits, stated plainly: a chain shows that stored rows were not changed after
the fact. It does not stop someone with write access from rewriting the whole
chain, or from cutting receipts off the end. Anchor the head hash somewhere the
agent cannot write (a commit, a ticket, an email) to detect that.

Receipts written before the chain existed have no hashes, so nothing here can
vouch for them, and a forged receipt put in front of the chain looks the same.
`verify_chain` therefore refuses them unless the caller says how many to expect.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

GENESIS = "0" * 64

HASHED_FIELDS = (
    "ts", "run_id", "actor", "tool", "args_summary", "action_hash", "approval_id",
    "outcome", "detail", "prompt",
)


def record_text(receipt: Mapping[str, Any]) -> str:
    record = {name: receipt.get(name) for name in HASHED_FIELDS}
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


def entry_hash(prev_hash: str, receipt: Mapping[str, Any]) -> str:
    payload = f"{prev_hash}\n{record_text(receipt)}"
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def verify_chain(rows: Iterable[Mapping[str, Any]], expected_legacy: int = 0) -> dict[str, Any]:
    """Check receipts in id order.

    `expected_legacy` is how many receipts were written before the chain existed.
    Any other number of unhashed receipts in front of the chain is a failure.
    """
    prev = GENESIS
    count = legacy = 0
    last_legacy = None
    started = False
    for row in rows:
        if row.get("entry_hash") is None and not started:
            legacy += 1
            last_legacy = row.get("id")
            continue
        started = True
        count += 1
        if row.get("prev_hash") != prev:
            return {"ok": False, "checked": count, "legacy_unchained": legacy,
                    "bad_id": row.get("id"), "reason": "prev_hash does not match the receipt before it",
                    "head": prev}
        if row.get("entry_hash") != entry_hash(prev, row):
            return {"ok": False, "checked": count, "legacy_unchained": legacy,
                    "bad_id": row.get("id"), "reason": "entry_hash does not match the stored fields",
                    "head": prev}
        prev = row["entry_hash"]
    if legacy != expected_legacy:
        return {"ok": False, "checked": count, "legacy_unchained": legacy, "bad_id": last_legacy,
                "reason": f"{legacy} receipts without a hash come before the chain, "
                          f"expected {expected_legacy}",
                "head": prev}
    return {"ok": True, "checked": count, "legacy_unchained": legacy, "bad_id": None,
            "reason": "", "head": prev}
