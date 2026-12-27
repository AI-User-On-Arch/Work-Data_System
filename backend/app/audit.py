"""Append-only admin audit log: record helper and admin read query."""

from __future__ import annotations

import json
from typing import Any

from . import work
from .ids import new_id

AUDIT_DEFAULT_LIMIT = 50
AUDIT_MAX_LIMIT = 200
AUDIT_FIELDS = (
    "id", "at", "actor_label", "action", "entity_kind", "entity_id", "details",
)


def record(
    conn: Any,
    *,
    actor_user_id: str | None,
    actor_label: str,
    action: str,
    entity_kind: str,
    entity_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> str:
    """Insert one audit row (call inside the mutation transaction)."""
    audit_id = new_id("aud")
    conn.execute(
        """
        INSERT INTO audit_log
            (id, at, actor_user_id, actor_label, action, entity_kind,
             entity_id, details)
        VALUES (%s, clock_timestamp(), %s, %s, %s, %s, %s, %s::jsonb)
        """,
        (
            audit_id,
            actor_user_id,
            actor_label or "System",
            action,
            entity_kind,
            entity_id,
            json.dumps(work._safe(details or {}), default=str),
        ),
    )
    return audit_id


def _int_param(
    value: Any, name: str, default: int, *, min_value: int, max_value: int | None
) -> int:
    if value is None:
        return default
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, int):
            parsed = value
        else:
            text = str(value).strip()
            if not text or not text.lstrip("-").isdigit():
                raise ValueError
            parsed = int(text)
    except (TypeError, ValueError) as exc:
        raise work.WorkError(f"invalid {name}: {value}") from exc
    if parsed < min_value or (max_value is not None and parsed > max_value):
        if max_value is None:
            raise work.WorkError(f"{name} must be at least {min_value}")
        raise work.WorkError(f"{name} must be between {min_value} and {max_value}")
    return parsed


def list_audit(
    conn: Any,
    *,
    limit: Any = None,
    offset: Any = None,
    kind: Any = None,
    entity_id: Any = None,
) -> dict[str, Any]:
    limit_n = _int_param(
        limit, "limit", AUDIT_DEFAULT_LIMIT,
        min_value=1, max_value=AUDIT_MAX_LIMIT,
    )
    offset_n = _int_param(offset, "offset", 0, min_value=0, max_value=None)
    kind_filter = str(kind).strip() if kind is not None else ""
    entity_filter = str(entity_id).strip() if entity_id is not None else ""
    clauses: list[str] = []
    params: list[Any] = []
    if kind_filter:
        clauses.append("(action = %s OR entity_kind = %s)")
        params.extend([kind_filter, kind_filter])
    if entity_filter:
        clauses.append("entity_id = %s")
        params.append(entity_filter)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total_row = conn.execute(
        "SELECT count(*) AS n FROM audit_log" + where, params
    ).fetchone()
    total = int(total_row["n"]) if total_row else 0
    rows = conn.execute(
        "SELECT " + ", ".join(AUDIT_FIELDS) + " FROM audit_log"
        + where
        + " ORDER BY at DESC, id DESC LIMIT %s OFFSET %s",
        [*params, limit_n, offset_n],
    ).fetchall()
    entries = [work._safe({key: row[key] for key in AUDIT_FIELDS}) for row in rows]
    return {
        "entries": entries,
        "items": entries,
        "total": total,
        "limit": limit_n,
        "offset": offset_n,
    }
