"""Deterministic canonical JSON serialization and SHA-256 helpers."""

from __future__ import annotations

import hashlib
import json


def canonical_json(value: object, *, ensure_ascii: bool = False) -> str:
    """Return canonical compact JSON with sorted keys and strict NaN/Inf rejection."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=ensure_ascii,
        allow_nan=False,
    )


def canonical_sha256(value: object, *, ensure_ascii: bool = False) -> str:
    """Return the hex SHA-256 digest of ``canonical_json(value)`` encoded as UTF-8."""
    return hashlib.sha256(
        canonical_json(value, ensure_ascii=ensure_ascii).encode("utf-8")
    ).hexdigest()
