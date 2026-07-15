"""
Utility helpers for LexGuard AI.

``chain_hash`` — SHA-256 audit ledger link.  Each audit event's hash is
derived from the previous row's hash concatenated with the current row's
payload JSON, forming a tamper-evident append-only chain.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional


GENESIS_HASH = "0" * 64  # sentinel for the first event in the chain


def chain_hash(previous_hash: str, payload: Optional[Dict[str, Any]]) -> str:
    """
    Compute the SHA-256 chain hash for an audit event.

    Parameters
    ----------
    previous_hash:
        The ``chain_hash`` of the immediately preceding audit event, or
        ``GENESIS_HASH`` for the very first event.
    payload:
        The JSON-serialisable payload of the current event.  ``None`` is
        treated as an empty dict.

    Returns
    -------
    str
        64-character lower-hex SHA-256 digest.
    """
    raw = previous_hash + json.dumps(payload or {}, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
