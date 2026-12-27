"""Stable and random identifiers for records."""

from __future__ import annotations

import hashlib
import uuid


def stable_id(prefix: str, value: str) -> str:
    """Deterministic identifier for generated data and natural keys."""
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
