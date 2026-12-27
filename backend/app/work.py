"""Work Data domain logic.

Core object: a work item with a type, owner, due date, state machine,
checklist and history. Recurrence rules spawn items on a schedule. Every
change writes an internal history event (item_events) so wiring to other
products later is an add-on.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import attachments_dir, workers_see_all_enabled
from .ids import new_id

OPEN_STATES = ("open", "in_progress", "blocked")
STATES = ("open", "in_progress", "blocked", "done", "cancelled")
PRIORITIES = ("low", "normal", "high")

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_ATTACHMENTS_PER_ITEM = 10
ATTACHMENT_CAPTION_MAX = 200
IMAGE_MIME_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}

FIELD_KINDS = ("text", "number", "select", "textarea")
MAX_TYPE_FIELDS = 20
FIELD_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
FIELD_TEXT_MAX = 200
FIELD_TEXTAREA_MAX = 2000
FIELD_BASE_ATTRS = {"key", "label", "kind", "required"}
FIELD_KIND_ATTRS = {
    "text": set(),
    "textarea": set(),
    "number": {"unit", "min", "max"},
    "select": {"options"},
}

HANDOFF_FIELDS = (
    "source_product",
    "source_kind",
    "source_id",
    "source_title",
    "decided_by",
    "decided_at",
    "source_url",
    "context_snapshot",
)
HANDOFF_REQUIRED = ("source_product", "source_kind", "source_id", "source_title")
HANDOFF_SOURCE_PRODUCTS = ("company_integration",)
HANDOFF_SOURCE_KINDS = ("decision", "commitment")
HANDOFF_SOURCE_TITLE_MAX = 300
HANDOFF_DECIDED_BY_MAX = 100
HANDOFF_SOURCE_URL_MAX = 500
HANDOFF_CONTEXT_MAX = 2000
SIGNOFF_NOTE_MAX = 2000
MAX_TAGS_PER_ITEM = 10
TAG_NAME_MAX = 24
SAVED_VIEW_NAME_MAX = 60
SAVED_VIEW_MAX_PER_USER = 20
SAVED_VIEW_PARAM_KEYS = {
    "view",
    "state",
    "type_id",
    "owner_id",
    "team_id",
    "queue",
    "priority",
    "order",
    "q",
    "tag",
    "archived",
}
BULK_MAX_ITEMS = 100
MAX_PARTS_PER_SPLIT = 20

ACTIONS: dict[str, dict[str, Any]] = {
    "start": {"from": {"open"}, "to": "in_progress"},
    "complete": {"from": {"open", "in_progress"}, "to": "done"},
    "block": {"from": {"in_progress"}, "to": "blocked"},
    "resume": {"from": {"blocked"}, "to": "in_progress"},
    "reopen": {"from": {"done", "cancelled"}, "to": "open"},
    "cancel": {"from": {"open", "in_progress", "blocked"}, "to": "cancelled"},
}

EVENT_NAMES = {
    "start": "started",
    "complete": "completed",
    "block": "blocked",
    "resume": "resumed",
    "reopen": "reopened",
    "cancel": "cancelled",
}


class WorkError(Exception):
    status_code = 400


class NotFound(WorkError):
    status_code = 404


class Conflict(WorkError):
    status_code = 409


class InvalidTransition(WorkError):
    status_code = 409


class ChecklistIncomplete(WorkError):
    status_code = 409


class PhotoRequired(WorkError):
    status_code = 409


class MissingFields(WorkError):
    status_code = 409


class PayloadTooLarge(WorkError):
    status_code = 413


class Forbidden(WorkError):
    status_code = 403


# ---------------------------------------------------------------------------
# helpers


def _now() -> datetime:
    return datetime.now(UTC)


def _safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise WorkError(f"invalid date: {value!r}") from exc


def _clean_checklist(items: Any) -> list[str]:
    if items is None:
        return []
    if not isinstance(items, (list, tuple)):
        raise WorkError("checklist must be a list of labels")
    cleaned: list[str] = []
    for raw in items:
        label = str(raw).strip()[:200]
        if label:
            cleaned.append(label)
    return cleaned


def _is_unique(exc: Exception) -> bool:
    return getattr(exc, "sqlstate", None) == "23505"


def _require_person(conn: Any, person_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, name, title FROM people WHERE id = %s", (person_id,)
    ).fetchone()
    if not row:
        raise WorkError(f"unknown person: {person_id}")
    return row


def _require_team(
    conn: Any, team_id: str, *, require_active: bool = True
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, name, active FROM teams WHERE id = %s", (team_id,)
    ).fetchone()
    if not row:
        raise WorkError(f"unknown team: {team_id}")
    if require_active and not row["active"]:
        raise WorkError(f"team is not active: {team_id}")
    return row


def _actor(
    conn: Any, actor_id: str | None, actor_label: str | None = None
) -> tuple[str | None, str]:
    if actor_id:
        person = _require_person(conn, actor_id)
        return person["id"], person["name"]
    return None, (actor_label or "System")


def _check_team_action(
    conn: Any,
    team_id: str | None,
    actor_id: str | None,
    actor_role: str | None,
) -> None:
    """Enforce team-scoped item actions for member actors.

    Admins and managers always pass; actor_role None is the internal/CLI path.
    A team with an active lead allows only that lead; with no active lead, any
    active person whose team is this team may act.
    """
    if not team_id or actor_role is None or actor_role in ("admin", "manager"):
        return
    if actor_role != "member":
        raise Forbidden("forbidden")
    team = conn.execute(
        "SELECT lead_id FROM teams WHERE id = %s", (team_id,)
    ).fetchone()
    if not team:
        raise Forbidden("team action is not allowed")
    lead_id = team["lead_id"]
    if lead_id:
        lead = conn.execute(
            "SELECT active FROM people WHERE id = %s", (lead_id,)
        ).fetchone()
        if lead and lead["active"]:
            if actor_id == lead_id:
                return
            raise Forbidden("only the team lead can act on this team's items")
    if not actor_id:
        raise Forbidden("only active members of this team can act on its items")
    person = conn.execute(
        "SELECT active, team_id FROM people WHERE id = %s", (actor_id,)
    ).fetchone()
    if not person or not person["active"] or person["team_id"] != team_id:
        raise Forbidden("only active members of this team can act on its items")


def _log_event(
    conn: Any,
    item_id: str,
    action: str,
    actor_id: str | None = None,
    actor_label: str = "System",
    detail: dict[str, Any] | None = None,
    at: datetime | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO item_events (id, item_id, at, actor_id, actor_label, action, detail)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        """,
        (
            new_id("evt"),
            item_id,
            at or _now(),
            actor_id,
            actor_label,
            action,
            json.dumps(detail or {}, default=str),
        ),
    )


# ---------------------------------------------------------------------------
# people


def list_people(conn: Any) -> list[dict[str, Any]]:
    return _safe(
        conn.execute(
            """
            SELECT p.id, p.name, p.title, p.email, p.team_id,
                   t.name AS team_name
            FROM people p
            LEFT JOIN teams t ON t.id = p.team_id
            WHERE p.active
            ORDER BY p.name
            """
        ).fetchall()
    )


_PERSON_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
def _person_select_sql(visibility_extra: str = "") -> str:
    return f"""
    SELECT p.id, p.name, p.title, p.email, p.active, p.team_id,
           t.name AS team_name,
           (SELECT u.id FROM users u WHERE u.person_id = p.id
            ORDER BY u.created_at, u.id LIMIT 1) AS linked_user_id,
           (SELECT count(*) FROM work_items wi
            WHERE wi.owner_id = p.id AND wi.state = ANY(%s)
              {visibility_extra}) AS open_count,
           (SELECT count(*) FROM work_items wi
            WHERE wi.owner_id = p.id AND wi.state = ANY(%s)
              AND wi.due_on < %s {visibility_extra}) AS overdue_count
    FROM people p
    LEFT JOIN teams t ON t.id = p.team_id
"""


_PERSON_SELECT = _person_select_sql()


def _get_admin_person(
    conn: Any, person_id: str, today: date | None = None
) -> dict[str, Any]:
    day = today or date.today()
    row = conn.execute(
        _PERSON_SELECT + " WHERE p.id = %s",
        [list(OPEN_STATES), list(OPEN_STATES), day, person_id],
    ).fetchone()
    if not row:
        raise NotFound(f"person not found: {person_id}")
    return _safe(row)


def list_admin_people(
    conn: Any,
    today: Any = None,
    *,
    visibility: tuple[str | None, str | None] | None = None,
) -> list[dict[str, Any]]:
    day = _parse_date(today) or date.today()
    if visibility is None:
        rows = conn.execute(
            _PERSON_SELECT + " ORDER BY p.name, p.id",
            [list(OPEN_STATES), list(OPEN_STATES), day],
        ).fetchall()
        return _safe(rows)
    person_id, team_id = visibility
    if not person_id:
        return []
    clause, vparams = _visibility_clause(visibility)
    select_sql = _person_select_sql("AND " + clause)
    if team_id:
        scope_sql = " WHERE p.team_id = %s"
        scope_params: list[Any] = [team_id]
    else:
        scope_sql = " WHERE p.id = %s"
        scope_params = [person_id]
    rows = conn.execute(
        select_sql + scope_sql + " ORDER BY p.name, p.id",
        [
            list(OPEN_STATES),
            *vparams,
            list(OPEN_STATES),
            day,
            *vparams,
            *scope_params,
        ],
    ).fetchall()
    return _safe(rows)


def _clean_person_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > 100:
        raise WorkError("name must be 1-100 characters")
    return name


def _clean_person_title(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkError("title must be text")
    title = value.strip()
    if len(title) > 100:
        raise WorkError("title must be at most 100 characters")
    return title or None


def _clean_person_email(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkError("invalid email address")
    email = value.strip().lower()
    if not email:
        return None
    if len(email) > 254 or not _PERSON_EMAIL_RE.fullmatch(email):
        raise WorkError("invalid email address")
    return email


def _ensure_person_email_free(
    conn: Any, email: str, *, person_id: str | None = None
) -> None:
    row = conn.execute(
        "SELECT id FROM people WHERE lower(email) = %s AND id <> %s",
        (email, person_id or ""),
    ).fetchone()
    if row:
        raise Conflict("email already exists")


def create_person(conn: Any, data: dict[str, Any]) -> dict[str, Any]:
    name = _clean_person_name(data.get("name"))
    title = _clean_person_title(data.get("title"))
    email = _clean_person_email(data.get("email"))
    team_id = data.get("team_id") or None
    if team_id:
        _require_team(conn, team_id)
    if email:
        _ensure_person_email_free(conn, email)
    person_id = new_id("per")
    try:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO people (id, name, title, email, active, team_id)
                VALUES (%s, %s, %s, %s, TRUE, %s)
                """,
                (person_id, name, title, email, team_id),
            )
    except Exception as exc:
        if _is_unique(exc):
            raise Conflict("email already exists") from None
        raise
    return _get_admin_person(conn, person_id)


def update_person(
    conn: Any, person_id: str, fields: dict[str, Any], *, today: Any = None
) -> dict[str, Any]:
    row = conn.execute("SELECT id FROM people WHERE id = %s", (person_id,)).fetchone()
    if not row:
        raise NotFound(f"person not found: {person_id}")
    changes: dict[str, Any] = {}
    if "name" in fields:
        changes["name"] = _clean_person_name(fields["name"])
    if "title" in fields:
        changes["title"] = _clean_person_title(fields["title"])
    if "email" in fields:
        email = _clean_person_email(fields["email"])
        if email:
            _ensure_person_email_free(conn, email, person_id=person_id)
        changes["email"] = email
    if "active" in fields:
        active = fields["active"]
        if not isinstance(active, bool):
            raise WorkError("active must be a boolean")
        changes["active"] = active
    if "team_id" in fields:
        team_id = fields["team_id"] or None
        if team_id:
            _require_team(conn, team_id)
        changes["team_id"] = team_id
    if changes:
        sets = ", ".join(f"{key} = %s" for key in changes)
        try:
            with conn.transaction():
                conn.execute(
                    f"UPDATE people SET {sets} WHERE id = %s",
                    [*changes.values(), person_id],
                )
        except Exception as exc:
            if _is_unique(exc):
                raise Conflict("email already exists") from None
            raise
    return _get_admin_person(conn, person_id, today)


# ---------------------------------------------------------------------------
# teams


_TEAM_SELECT = """
    SELECT t.id, t.name, t.lead_id, lp.name AS lead_name, t.active, t.created_at,
           (SELECT count(*) FROM people p
            WHERE p.team_id = t.id AND p.active) AS member_count,
           (SELECT count(*) FROM work_items wi
            WHERE wi.team_id = t.id AND wi.state = ANY(%s)) AS open_count,
           (SELECT count(*) FROM work_items wi
            WHERE wi.team_id = t.id AND wi.state = ANY(%s)
              AND wi.due_on < %s) AS overdue_count
    FROM teams t
    LEFT JOIN people lp ON lp.id = t.lead_id
"""


def _get_admin_team(
    conn: Any, team_id: str, today: Any = None
) -> dict[str, Any]:
    day = _parse_date(today) or date.today()
    row = conn.execute(
        _TEAM_SELECT + " WHERE t.id = %s",
        [list(OPEN_STATES), list(OPEN_STATES), day, team_id],
    ).fetchone()
    if not row:
        raise NotFound(f"team not found: {team_id}")
    return _safe(row)


def list_admin_teams(
    conn: Any,
    today: Any = None,
    *,
    visibility: tuple[str | None, str | None] | None = None,
) -> list[dict[str, Any]]:
    day = _parse_date(today) or date.today()
    if visibility is None:
        rows = conn.execute(
            _TEAM_SELECT + " ORDER BY t.name, t.id",
            [list(OPEN_STATES), list(OPEN_STATES), day],
        ).fetchall()
        return _safe(rows)
    _, team_id = visibility
    if not team_id:
        return []
    rows = conn.execute(
        _TEAM_SELECT + " WHERE t.id = %s ORDER BY t.name, t.id",
        [list(OPEN_STATES), list(OPEN_STATES), day, team_id],
    ).fetchall()
    return _safe(rows)


def _clean_team_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > 100:
        raise WorkError("name must be 1-100 characters")
    return name


def _clean_team_lead(conn: Any, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkError("lead_id must be a person id")
    lead_id = value.strip()
    if not lead_id:
        return None
    row = conn.execute(
        "SELECT id, active FROM people WHERE id = %s", (lead_id,)
    ).fetchone()
    if not row:
        raise WorkError(f"unknown person: {lead_id}")
    if not row["active"]:
        raise WorkError(f"person is not active: {lead_id}")
    return lead_id


def _clean_team_member_ids(conn: Any, value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise WorkError("member_ids must be a list of person ids")
    member_ids: list[str] = []
    for raw in value:
        if not isinstance(raw, str) or not raw.strip():
            raise WorkError("invalid person id in member_ids")
        pid = raw.strip()
        if pid not in member_ids:
            member_ids.append(pid)
    if not member_ids:
        return []
    rows = conn.execute(
        "SELECT id, active FROM people WHERE id = ANY(%s)", (member_ids,)
    ).fetchall()
    found = {row["id"]: row for row in rows}
    for pid in member_ids:
        if pid not in found:
            raise WorkError(f"unknown person: {pid}")
        if not found[pid]["active"]:
            raise WorkError(f"person is not active: {pid}")
    return member_ids


def _ensure_team_name_free(
    conn: Any, name: str, *, team_id: str | None = None
) -> None:
    row = conn.execute(
        "SELECT id FROM teams WHERE name = %s AND id <> %s",
        (name, team_id or ""),
    ).fetchone()
    if row:
        raise Conflict("team name already exists")


def _clean_active_flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise WorkError("active must be a boolean")
    return value


def create_team(conn: Any, data: dict[str, Any]) -> dict[str, Any]:
    name = _clean_team_name(data.get("name"))
    lead_id = _clean_team_lead(conn, data.get("lead_id"))
    active = data.get("active")
    active = True if active is None else _clean_active_flag(active)
    member_ids = _clean_team_member_ids(conn, data.get("member_ids"))
    _ensure_team_name_free(conn, name)
    team_id = new_id("tm")
    try:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO teams (id, name, lead_id, active)
                VALUES (%s, %s, %s, %s)
                """,
                (team_id, name, lead_id, active),
            )
            if member_ids:
                conn.execute(
                    "UPDATE people SET team_id = %s WHERE id = ANY(%s)",
                    (team_id, member_ids),
                )
    except Exception as exc:
        if _is_unique(exc):
            raise Conflict("team name already exists") from None
        raise
    return _get_admin_team(conn, team_id)


def update_team(
    conn: Any, team_id: str, fields: dict[str, Any], *, today: Any = None
) -> dict[str, Any]:
    row = conn.execute("SELECT id FROM teams WHERE id = %s", (team_id,)).fetchone()
    if not row:
        raise NotFound(f"team not found: {team_id}")
    changes: dict[str, Any] = {}
    if "name" in fields:
        name = _clean_team_name(fields["name"])
        _ensure_team_name_free(conn, name, team_id=team_id)
        changes["name"] = name
    if "lead_id" in fields:
        changes["lead_id"] = _clean_team_lead(conn, fields["lead_id"])
    if "active" in fields:
        changes["active"] = _clean_active_flag(fields["active"])
    member_ids: list[str] | None = None
    if "member_ids" in fields:
        member_ids = _clean_team_member_ids(conn, fields["member_ids"])
    if changes or member_ids is not None:
        try:
            with conn.transaction():
                if changes:
                    sets = ", ".join(f"{key} = %s" for key in changes)
                    conn.execute(
                        f"UPDATE teams SET {sets} WHERE id = %s",
                        [*changes.values(), team_id],
                    )
                if member_ids is not None:
                    conn.execute(
                        """
                        UPDATE people SET team_id = NULL
                        WHERE team_id = %s AND NOT (id = ANY(%s))
                        """,
                        (team_id, member_ids),
                    )
                    if member_ids:
                        conn.execute(
                            "UPDATE people SET team_id = %s WHERE id = ANY(%s)",
                            (team_id, member_ids),
                        )
        except Exception as exc:
            if _is_unique(exc):
                raise Conflict("team name already exists") from None
            raise
    return _get_admin_team(conn, team_id, today)


# ---------------------------------------------------------------------------
# assets and locations


def _clean_asset_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > 100:
        raise WorkError("asset name must be 1-100 characters")
    return name


def _clean_asset_kind(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkError("kind must be text")
    kind = value.strip()
    if len(kind) > 50:
        raise WorkError("kind must be at most 50 characters")
    return kind or None


def _require_asset(
    conn: Any, asset_id: str, *, require_active: bool = False
) -> Any:
    row = conn.execute(
        "SELECT id, name, kind, parent_id, active FROM assets WHERE id = %s",
        (asset_id,),
    ).fetchone()
    if not row:
        raise WorkError(f"unknown asset: {asset_id}")
    if require_active and not row["active"]:
        raise WorkError(f"asset is not active: {asset_id}")
    return row


def _clean_active_asset_id(conn: Any, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkError("asset_id must be text")
    asset_id = value.strip()
    if not asset_id:
        return None
    _require_asset(conn, asset_id, require_active=True)
    return asset_id


def _clean_asset_parent(
    conn: Any, value: Any, *, asset_id: str | None = None
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkError("parent_id must be text")
    parent_id = value.strip()
    if not parent_id:
        return None
    _require_asset(conn, parent_id)
    if asset_id is not None:
        current: str | None = parent_id
        seen: set[str] = set()
        while current:
            if current == asset_id or current in seen:
                raise WorkError("asset hierarchy cycle")
            seen.add(current)
            row = conn.execute(
                "SELECT parent_id FROM assets WHERE id = %s", (current,)
            ).fetchone()
            current = row["parent_id"] if row else None
    return parent_id


def _ensure_asset_name_free(
    conn: Any, name: str, *, asset_id: str | None = None
) -> None:
    row = conn.execute(
        "SELECT id FROM assets WHERE name = %s AND id <> %s",
        (name, asset_id or ""),
    ).fetchone()
    if row:
        raise Conflict("asset name already exists")


def _asset_subtree_ids(conn: Any, asset_id: str) -> list[str]:
    asset_id = asset_id.strip()
    _require_asset(conn, asset_id)
    rows = conn.execute(
        """
        WITH RECURSIVE subtree AS (
            SELECT id FROM assets WHERE id = %s
            UNION
            SELECT a.id FROM assets a JOIN subtree s ON a.parent_id = s.id
        )
        SELECT id FROM subtree
        """,
        (asset_id,),
    ).fetchall()
    return [row["id"] for row in rows]


def _asset_payloads(
    conn: Any, selected_ids: set[str] | None, day: date
) -> list[dict[str, Any]]:
    all_rows = conn.execute(
        """
        SELECT id, name, kind, parent_id, active, created_at
        FROM assets ORDER BY name, id
        """
    ).fetchall()
    by_id = {row["id"]: dict(row) for row in all_rows}
    path_cache: dict[str, str] = {}

    def path_for(asset_id: str, seen: frozenset[str]) -> str:
        if asset_id in path_cache:
            return path_cache[asset_id]
        row = by_id.get(asset_id)
        if not row:
            return ""
        if asset_id in seen:
            return row["name"]
        parent_id = row["parent_id"]
        if parent_id and parent_id in by_id:
            path = f"{path_for(parent_id, seen | {asset_id})} / {row['name']}"
        else:
            path = row["name"]
        path_cache[asset_id] = path
        return path

    for asset_id in by_id:
        path_for(asset_id, frozenset())

    counts = {asset_id: {"open_count": 0, "overdue_count": 0} for asset_id in by_id}
    item_rows = conn.execute(
        "SELECT asset_id, state, due_on FROM work_items WHERE asset_id IS NOT NULL"
    ).fetchall()
    for item in item_rows:
        if item["state"] not in OPEN_STATES:
            continue
        asset_id = item["asset_id"]
        if asset_id not in by_id:
            continue
        overdue_count = 1 if item["due_on"] is not None and item["due_on"] < day else 0
        current: str | None = asset_id
        seen: set[str] = set()
        while current and current in by_id and current not in seen:
            seen.add(current)
            counts[current]["open_count"] += 1
            counts[current]["overdue_count"] += overdue_count
            current = by_id[current]["parent_id"]

    payloads: list[dict[str, Any]] = []
    for row in all_rows:
        asset_id = row["id"]
        if selected_ids is not None and asset_id not in selected_ids:
            continue
        payloads.append(
            {
                "id": asset_id,
                "name": row["name"],
                "kind": row["kind"],
                "parent_id": row["parent_id"],
                "active": bool(row["active"]),
                "path": path_cache.get(asset_id, row["name"]),
                "open_count": counts[asset_id]["open_count"],
                "overdue_count": counts[asset_id]["overdue_count"],
            }
        )
    payloads.sort(key=lambda row: (row["path"], row["id"]))
    return payloads


def list_assets(
    conn: Any,
    *,
    include_inactive: bool = False,
    today: Any = None,
) -> dict[str, Any]:
    day = _parse_date(today) or date.today()
    if include_inactive:
        selected = None
    else:
        rows = conn.execute("SELECT id FROM assets WHERE active").fetchall()
        selected = {row["id"] for row in rows}
    return {"assets": _asset_payloads(conn, selected, day)}


def get_asset(conn: Any, asset_id: str, *, today: Any = None) -> dict[str, Any]:
    day = _parse_date(today) or date.today()
    row = conn.execute("SELECT id FROM assets WHERE id = %s", (asset_id,)).fetchone()
    if not row:
        raise NotFound(f"asset not found: {asset_id}")
    payloads = _asset_payloads(conn, {asset_id}, day)
    return payloads[0]


def create_asset(
    conn: Any, data: dict[str, Any], *, today: Any = None
) -> dict[str, Any]:
    name = _clean_asset_name(data.get("name"))
    kind = _clean_asset_kind(data.get("kind"))
    parent_id = _clean_asset_parent(conn, data.get("parent_id"))
    raw_active = data.get("active")
    active = True if raw_active is None else _clean_active_flag(raw_active)
    _ensure_asset_name_free(conn, name)
    asset_id = new_id("ast")
    try:
        conn.execute(
            """
            INSERT INTO assets (id, name, kind, parent_id, active)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (asset_id, name, kind, parent_id, active),
        )
    except Exception as exc:
        if _is_unique(exc):
            raise Conflict("asset name already exists") from None
        raise
    return get_asset(conn, asset_id, today=today)


def update_asset(
    conn: Any,
    asset_id: str,
    fields: dict[str, Any],
    *,
    today: Any = None,
) -> dict[str, Any]:
    row = conn.execute("SELECT id FROM assets WHERE id = %s", (asset_id,)).fetchone()
    if not row:
        raise NotFound(f"asset not found: {asset_id}")
    changes: dict[str, Any] = {}
    if "name" in fields:
        name = _clean_asset_name(fields["name"])
        _ensure_asset_name_free(conn, name, asset_id=asset_id)
        changes["name"] = name
    if "kind" in fields:
        changes["kind"] = _clean_asset_kind(fields["kind"])
    if "parent_id" in fields:
        changes["parent_id"] = _clean_asset_parent(
            conn, fields["parent_id"], asset_id=asset_id
        )
    if "active" in fields:
        changes["active"] = _clean_active_flag(fields["active"])
    if changes:
        sets = ", ".join(f"{key} = %s" for key in changes)
        try:
            conn.execute(
                f"UPDATE assets SET {sets} WHERE id = %s",
                [*changes.values(), asset_id],
            )
        except Exception as exc:
            if _is_unique(exc):
                raise Conflict("asset name already exists") from None
            raise
    return get_asset(conn, asset_id, today=today)


# ---------------------------------------------------------------------------
# work types


def list_types(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT wt.*,
               (SELECT count(*) FROM work_items wi WHERE wi.type_id = wt.id) AS item_count,
               (SELECT count(*) FROM work_items wi WHERE wi.type_id = wt.id
                  AND wi.state IN ('open', 'in_progress', 'blocked')) AS open_count
        FROM work_types wt
        ORDER BY wt.name
        """
    ).fetchall()
    return _safe(rows)


def get_type(conn: Any, type_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM work_types WHERE id = %s", (type_id,)).fetchone()
    if not row:
        raise NotFound(f"work type not found: {type_id}")
    return _safe(row)


def _number_attr(raw: Any, key: str) -> float | int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise WorkError(f"field {key} must be a number")
    if isinstance(raw, float) and not math.isfinite(raw):
        raise WorkError(f"field {key} must be a number")
    return raw


def _clean_fields(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise WorkError("fields must be a list")
    if len(raw) > MAX_TYPE_FIELDS:
        raise WorkError(f"too many fields (max {MAX_TYPE_FIELDS})")
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise WorkError("each field must be an object")
        key = item.get("key")
        if not isinstance(key, str) or not FIELD_KEY_RE.match(key) or len(key) > 40:
            raise WorkError(
                f"invalid field key: {key!r} (lowercase slug [a-z][a-z0-9_]*, max 40)"
            )
        if key in seen:
            raise WorkError(f"duplicate field key: {key}")
        seen.add(key)
        label = item.get("label")
        if not isinstance(label, str) or not label.strip():
            raise WorkError(f"field {key} label is required")
        label = label.strip()
        if len(label) > 80:
            raise WorkError(f"field {key} label is too long (max 80)")
        kind = item.get("kind")
        if kind not in FIELD_KINDS:
            raise WorkError(f"field {key} has unknown kind: {kind!r}")
        required = item.get("required", False)
        if not isinstance(required, bool):
            raise WorkError(f"field {key} required must be a boolean")
        allowed = FIELD_BASE_ATTRS | FIELD_KIND_ATTRS[kind]
        extra = sorted(set(item) - allowed)
        if extra:
            raise WorkError(
                f"field {key} has attribute not valid for {kind}: {extra[0]}"
            )
        out: dict[str, Any] = {
            "key": key,
            "label": label,
            "kind": kind,
            "required": required,
        }
        if kind == "number":
            unit = item.get("unit")
            if unit is not None:
                if not isinstance(unit, str) or len(unit.strip()) > 20:
                    raise WorkError(f"field {key} unit must be a string (max 20)")
                unit = unit.strip()
                if unit:
                    out["unit"] = unit
            low = item.get("min")
            high = item.get("max")
            if low is not None:
                out["min"] = _number_attr(low, f"{key} min")
            if high is not None:
                out["max"] = _number_attr(high, f"{key} max")
            if "min" in out and "max" in out and out["min"] > out["max"]:
                raise WorkError(f"field {key} min must be <= max")
        elif kind == "select":
            options = item.get("options")
            if not isinstance(options, list) or not options:
                raise WorkError(f"field {key} options are required")
            if len(options) > 20:
                raise WorkError(f"field {key} has too many options (max 20)")
            clean_options: list[str] = []
            seen_options: set[str] = set()
            for option in options:
                if not isinstance(option, str) or not option.strip():
                    raise WorkError(f"field {key} options must be non-empty labels")
                option = option.strip()
                if len(option) > 40:
                    raise WorkError(f"field {key} option is too long (max 40)")
                if option in seen_options:
                    raise WorkError(f"field {key} has duplicate option: {option}")
                seen_options.add(option)
                clean_options.append(option)
            out["options"] = clean_options
        cleaned.append(out)
    return cleaned


def _field_number(value: Any, key: str) -> int | float:
    if isinstance(value, bool):
        raise WorkError(f"field {key} must be a number")
    if isinstance(value, (int, float)):
        number: Any = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise WorkError(f"field {key} must be a number")
        try:
            number = float(text)
        except ValueError as exc:
            raise WorkError(f"field {key} must be a number") from exc
    else:
        raise WorkError(f"field {key} must be a number")
    if isinstance(number, float):
        if not math.isfinite(number):
            raise WorkError(f"field {key} must be a number")
        if number.is_integer():
            return int(number)
    return number


def _parse_timestamp(value: Any, label: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        if not isinstance(value, str):
            raise WorkError(f"invalid {label}: {value!r}")
        text = value.strip()
        if not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise WorkError(f"invalid {label}: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _clean_handoff(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise WorkError("handoff must be an object")
    for key in raw:
        if key not in HANDOFF_FIELDS:
            raise WorkError(f"unknown handoff field: {key}")
    for key in HANDOFF_REQUIRED:
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            raise WorkError(f"handoff {key} is required")
    product = raw["source_product"].strip()
    if product not in HANDOFF_SOURCE_PRODUCTS:
        raise WorkError(f"invalid handoff source_product: {product}")
    kind = raw["source_kind"].strip()
    if kind not in HANDOFF_SOURCE_KINDS:
        raise WorkError(f"invalid handoff source_kind: {kind}")
    source_id = raw["source_id"].strip()
    source_title = raw["source_title"].strip()
    if len(source_title) > HANDOFF_SOURCE_TITLE_MAX:
        raise WorkError(
            f"handoff source_title is too long (max {HANDOFF_SOURCE_TITLE_MAX})"
        )
    snapshot: dict[str, Any] = {
        "source_product": product,
        "source_kind": kind,
        "source_id": source_id,
        "source_title": source_title,
    }
    decided_by = raw.get("decided_by")
    if decided_by is not None:
        if not isinstance(decided_by, str):
            raise WorkError("handoff decided_by must be a string")
        decided_by = decided_by.strip()
        if len(decided_by) > HANDOFF_DECIDED_BY_MAX:
            raise WorkError(
                f"handoff decided_by is too long (max {HANDOFF_DECIDED_BY_MAX})"
            )
        if decided_by:
            snapshot["decided_by"] = decided_by
    decided_at = raw.get("decided_at")
    if decided_at is not None:
        parsed_at = _parse_timestamp(decided_at, "handoff decided_at")
        if parsed_at is not None:
            snapshot["decided_at"] = parsed_at
    source_url = raw.get("source_url")
    if source_url is not None:
        if not isinstance(source_url, str):
            raise WorkError("handoff source_url must be a string")
        source_url = source_url.strip()
        if source_url:
            if len(source_url) > HANDOFF_SOURCE_URL_MAX:
                raise WorkError(
                    f"handoff source_url is too long (max {HANDOFF_SOURCE_URL_MAX})"
                )
            parsed_url = urlparse(source_url)
            if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
                raise WorkError("handoff source_url must be an http/https URL")
            snapshot["source_url"] = source_url
    context = raw.get("context_snapshot")
    if context is not None:
        if not isinstance(context, str):
            raise WorkError("handoff context_snapshot must be a string")
        context = context.strip()
        if len(context) > HANDOFF_CONTEXT_MAX:
            raise WorkError(
                f"handoff context_snapshot is too long (max {HANDOFF_CONTEXT_MAX})"
            )
        if context:
            snapshot["context_snapshot"] = context
    return snapshot


def _clean_field_values(
    defs: list[dict[str, Any]], raw: Any, *, allow_none: bool = False
) -> dict[str, Any]:
    """Validate raw values against a field-def snapshot.

    Returns only the keys present in ``raw``; ``None`` means clear.
    """
    if raw is None:
        if allow_none:
            return {}
        raise WorkError("field_values must be an object")
    if not isinstance(raw, dict):
        raise WorkError("field_values must be an object")
    by_key = {definition["key"]: definition for definition in (defs or [])}
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        definition = by_key.get(key)
        if definition is None:
            raise WorkError(f"unknown field: {key}")
        if value is None:
            cleaned[key] = None
            continue
        kind = definition.get("kind")
        if kind in ("text", "textarea"):
            if not isinstance(value, str):
                raise WorkError(f"field {key} must be a string")
            if value == "":
                cleaned[key] = None
                continue
            limit = FIELD_TEXT_MAX if kind == "text" else FIELD_TEXTAREA_MAX
            if len(value) > limit:
                raise WorkError(f"field {key} is too long (max {limit})")
            cleaned[key] = value
        elif kind == "number":
            cleaned[key] = _field_number(value, key)
        elif kind == "select":
            options = definition.get("options") or []
            if not isinstance(value, str) or value not in options:
                raise WorkError(
                    f"field {key} must be one of: " + ", ".join(options)
                )
            cleaned[key] = value
    return cleaned


def _item_fields(defs: Any, values: Any) -> list[dict[str, Any]]:
    stored = values if isinstance(values, dict) else {}
    fields: list[dict[str, Any]] = []
    for definition in defs or []:
        if not isinstance(definition, dict):
            continue
        entry = dict(definition)
        entry["value"] = stored.get(definition.get("key"))
        fields.append(entry)
    return fields


def _item_row(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["fields"] = _item_fields(item.get("field_defs"), item.get("field_values"))
    item["unverified"] = bool(
        item.get("require_signoff")
        and item.get("state") == "done"
        and item.get("verified_at") is None
    )
    return item


def _attach_rollups(
    conn: Any, items: list[dict[str, Any]], today: date
) -> list[dict[str, Any]]:
    """Add parent part rollups (parts_overdue, rollup_overdue) to item dicts."""
    parent_ids = [item["id"] for item in items]
    counts: dict[str, int] = {}
    if parent_ids:
        rows = conn.execute(
            """
            SELECT parent_id, count(*) AS n
            FROM work_items
            WHERE parent_id = ANY(%s)
              AND state = ANY(%s)
              AND due_on IS NOT NULL AND due_on < %s
            GROUP BY parent_id
            """,
            (parent_ids, list(OPEN_STATES), today),
        ).fetchall()
        counts = {row["parent_id"]: int(row["n"]) for row in rows}
    for item in items:
        parts_overdue = counts.get(item["id"], 0)
        due = _parse_date(item.get("due_on"))
        is_open = item.get("state") in OPEN_STATES
        own_overdue = is_open and due is not None and due < today
        item["parts_overdue"] = parts_overdue
        item["rollup_overdue"] = bool(is_open and (own_overdue or parts_overdue > 0))
    return items


def create_type(
    conn: Any,
    *,
    name: str,
    description: str = "",
    default_checklist: Any = None,
    default_recurrence_days: int | None = None,
    require_photo: bool = False,
    require_signoff: bool = False,
    fields: Any = None,
) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise WorkError("type name is required")
    if len(name) > 80:
        raise WorkError("type name is too long (max 80)")
    if default_recurrence_days is not None:
        default_recurrence_days = int(default_recurrence_days)
        if default_recurrence_days <= 0:
            raise WorkError("default_recurrence_days must be at least 1")
    type_id = new_id("typ")
    checklist = _clean_checklist(default_checklist)
    field_defs = _clean_fields(fields)
    try:
        conn.execute(
            """
            INSERT INTO work_types
                (id, name, description, default_checklist, default_recurrence_days,
                 require_photo, require_signoff, fields)
            VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s::jsonb)
            """,
            (
                type_id,
                name,
                (description or "").strip(),
                json.dumps(checklist),
                default_recurrence_days,
                bool(require_photo),
                bool(require_signoff),
                json.dumps(field_defs),
            ),
        )
    except Exception as exc:  # noqa: BLE001 - map unique violation to 409
        if _is_unique(exc):
            raise Conflict(f"work type already exists: {name}") from exc
        raise
    return get_type(conn, type_id)


def update_type(
    conn: Any, type_id: str, fields: dict[str, Any]
) -> dict[str, Any]:
    """Minimal type update: toggle the sign-off requirement."""
    if not isinstance(fields, dict) or "require_signoff" not in fields:
        raise WorkError("require_signoff is required")
    value = fields["require_signoff"]
    if not isinstance(value, bool):
        raise WorkError("require_signoff must be a boolean")
    cur = conn.execute(
        "UPDATE work_types SET require_signoff = %s WHERE id = %s",
        (value, type_id),
    )
    if cur.rowcount == 0:
        raise NotFound(f"work type not found: {type_id}")
    return get_type(conn, type_id)


# ---------------------------------------------------------------------------
# tags and saved views


def _clean_tag_names(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        raise WorkError("tags must be a list of tag names")
    names: list[str] = []
    for entry in raw:
        if not isinstance(entry, str):
            raise WorkError("tag names must be text")
        name = entry.strip().lower()
        if not name or len(name) > TAG_NAME_MAX:
            raise WorkError(f"tag names must be 1-{TAG_NAME_MAX} characters")
        if name not in names:
            names.append(name)
    if len(names) > MAX_TAGS_PER_ITEM:
        raise WorkError(f"too many tags (max {MAX_TAGS_PER_ITEM})")
    names.sort()
    return names


def _normalize_tag_filter(raw: Any) -> list[str]:
    if raw is None:
        return []
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    names: list[str] = []
    for entry in values:
        if not isinstance(entry, str):
            raise WorkError("invalid tag filter")
        name = entry.strip().lower()
        if not name:
            continue
        if len(name) > TAG_NAME_MAX:
            raise WorkError("invalid tag filter")
        if name not in names:
            names.append(name)
    return names


def _ensure_tag(conn: Any, name: str) -> str:
    row = conn.execute(
        """
        INSERT INTO tags (id, name) VALUES (%s, %s)
        ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
        RETURNING id
        """,
        (new_id("tag"), name),
    ).fetchone()
    return row["id"]


def _item_tag_names(conn: Any, item_id: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT t.name FROM work_item_tags wit
        JOIN tags t ON t.id = wit.tag_id
        WHERE wit.item_id = %s
        ORDER BY t.name, t.id
        """,
        (item_id,),
    ).fetchall()
    return [row["name"] for row in rows]


def _set_item_tags(conn: Any, item_id: str, names: list[str]) -> None:
    conn.execute("DELETE FROM work_item_tags WHERE item_id = %s", (item_id,))
    for name in names:
        tag_id = _ensure_tag(conn, name)
        conn.execute(
            """
            INSERT INTO work_item_tags (item_id, tag_id) VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            """,
            (item_id, tag_id),
        )


def list_tags(conn: Any) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT t.id, t.name, count(wit.item_id) AS count
        FROM tags t
        LEFT JOIN work_item_tags wit ON wit.tag_id = t.id
        GROUP BY t.id, t.name
        ORDER BY t.name, t.id
        """
    ).fetchall()
    return {"tags": _safe([dict(row) for row in rows])}


def _clean_saved_view_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > SAVED_VIEW_NAME_MAX:
        raise WorkError(
            f"saved view name must be 1-{SAVED_VIEW_NAME_MAX} characters"
        )
    return name


def _clean_saved_view_params(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise WorkError("query_params must be an object")
    cleaned: dict[str, Any] = {}
    for key, param in value.items():
        if not isinstance(key, str) or key not in SAVED_VIEW_PARAM_KEYS:
            raise WorkError(f"invalid query_params key: {key}")
        if param is None or isinstance(param, (dict, list, tuple)):
            raise WorkError(f"invalid query_params value for {key}")
        if not isinstance(param, (str, int, float, bool)):
            raise WorkError(f"invalid query_params value for {key}")
        if isinstance(param, str) and len(param) > 500:
            raise WorkError(f"query_params value for {key} is too long")
        cleaned[key] = param
    return cleaned


def _saved_view_row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "name": row["name"],
        "query_params": _safe(row["query_params"]),
        "created_at": row["created_at"],
    }


def list_saved_views(conn: Any, user_id: str) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT id, user_id, name, query_params, created_at
        FROM saved_views WHERE user_id = %s
        ORDER BY created_at ASC, id ASC
        """,
        (user_id,),
    ).fetchall()
    return {"views": [_saved_view_row(row) for row in rows]}


def create_saved_view(
    conn: Any, user_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise WorkError("request body must be an object")
    name = _clean_saved_view_name(data.get("name"))
    params = _clean_saved_view_params(data.get("query_params"))
    count_row = conn.execute(
        "SELECT count(*) AS n FROM saved_views WHERE user_id = %s", (user_id,)
    ).fetchone()
    if count_row and count_row["n"] >= SAVED_VIEW_MAX_PER_USER:
        raise Conflict(
            f"saved view limit reached (max {SAVED_VIEW_MAX_PER_USER})"
        )
    existing = conn.execute(
        "SELECT id FROM saved_views WHERE user_id = %s AND name = %s",
        (user_id, name),
    ).fetchone()
    if existing:
        raise Conflict("saved view name already exists")
    view_id = new_id("svw")
    try:
        conn.execute(
            """
            INSERT INTO saved_views (id, user_id, name, query_params)
            VALUES (%s, %s, %s, %s::jsonb)
            """,
            (view_id, user_id, name, json.dumps(params)),
        )
    except Exception as exc:
        if _is_unique(exc):
            raise Conflict("saved view name already exists") from None
        raise
    row = conn.execute(
        """
        SELECT id, user_id, name, query_params, created_at
        FROM saved_views WHERE id = %s
        """,
        (view_id,),
    ).fetchone()
    return _saved_view_row(row)


def delete_saved_view(conn: Any, user_id: str, view_id: str) -> None:
    cur = conn.execute(
        "DELETE FROM saved_views WHERE id = %s AND user_id = %s",
        (view_id, user_id),
    )
    if cur.rowcount == 0:
        raise NotFound(f"saved view not found: {view_id}")


# ---------------------------------------------------------------------------
# work items


_ASSET_TREE_CTE = """
WITH RECURSIVE asset_tree (id, name, parent_id, path) AS (
    SELECT a.id, a.name, a.parent_id, a.name
    FROM assets a
    WHERE a.parent_id IS NULL
    UNION
    SELECT a.id, a.name, a.parent_id, asset_tree.path || ' / ' || a.name
    FROM assets a
    JOIN asset_tree ON a.parent_id = asset_tree.id
)
"""

_ITEM_SELECT = _ASSET_TREE_CTE + """
SELECT wi.*,
       wt.name AS type_name,
       wt.require_photo AS require_photo,
       wt.require_signoff AS require_signoff,
       p.name AS owner_name,
       t.name AS team_name,
       at.name AS asset_name,
       at.path AS asset_path,
       COALESCE((
           SELECT json_agg(
               json_build_object('id', tg.id, 'name', tg.name)
               ORDER BY tg.name, tg.id
           )
           FROM work_item_tags wit
           JOIN tags tg ON tg.id = wit.tag_id
           WHERE wit.item_id = wi.id
       ), '[]'::json) AS tags,
       COALESCE(
           cu.name,
           CASE WHEN wi.completed_by IS NULL THEN (
               SELECT e.actor_label FROM item_events e
               WHERE e.item_id = wi.id AND e.action = 'completed'
               ORDER BY e.at DESC, e.seq DESC LIMIT 1
           ) END
       ) AS completed_by_name,
       COALESCE(st.total, 0) AS steps_total,
       COALESCE(st.done, 0) AS steps_done
FROM work_items wi
JOIN work_types wt ON wt.id = wi.type_id
LEFT JOIN people p ON p.id = wi.owner_id
LEFT JOIN people cu ON cu.id = wi.completed_by
LEFT JOIN teams t ON t.id = wi.team_id
LEFT JOIN asset_tree at ON at.id = wi.asset_id
LEFT JOIN LATERAL (
    SELECT count(*) AS total, count(*) FILTER (WHERE cs.done) AS done
    FROM checklist_steps cs
    WHERE cs.item_id = wi.id
) st ON TRUE
"""

_ORDER_DUE = """
due_on ASC NULLS LAST,
CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
created_at DESC
"""

_ORDER_PRIORITY = """
CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
due_on ASC NULLS LAST,
created_at DESC
"""

ORDER_BY = ("due", "priority")


def get_item(
    conn: Any,
    item_id: str,
    *,
    today: Any = None,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    today_date = _parse_date(today) or date.today()
    where, params = _with_visibility(
        " WHERE wi.id = %s", [item_id], visibility
    )
    row = conn.execute(_ITEM_SELECT + where, params).fetchone()
    if not row:
        raise NotFound(f"work item not found: {item_id}")
    steps = conn.execute(
        """
        SELECT cs.*,
               COALESCE(
                   p.name,
                   CASE WHEN cs.done_by IS NULL AND cs.done THEN (
                       SELECT e.actor_label FROM item_events e
                       WHERE e.item_id = cs.item_id
                         AND e.action = 'step_checked'
                         AND e.detail->>'step' = cs.label
                       ORDER BY e.at DESC, e.seq DESC LIMIT 1
                   ) END
               ) AS done_by_name
        FROM checklist_steps cs
        LEFT JOIN people p ON p.id = cs.done_by
        WHERE cs.item_id = %s
        ORDER BY cs.position, cs.id
        """,
        (item_id,),
    ).fetchall()
    events = conn.execute(
        "SELECT * FROM item_events WHERE item_id = %s ORDER BY at DESC, seq DESC",
        (item_id,),
    ).fetchall()
    item = _item_row(row)
    item["steps"] = [dict(step) for step in steps]
    item["events"] = [dict(event) for event in events]
    item["attachments"] = _list_attachments(conn, item_id)
    parent = None
    if item.get("parent_id"):
        parent_row = conn.execute(
            "SELECT id, title, state FROM work_items WHERE id = %s",
            (item["parent_id"],),
        ).fetchone()
        if parent_row:
            parent = {
                "id": parent_row["id"],
                "title": parent_row["title"],
                "state": parent_row["state"],
            }
    item["parent"] = parent
    part_rows = conn.execute(
        """
        SELECT wi.id, wi.title, p.name AS owner_name, wi.state, wi.due_on
        FROM work_items wi
        LEFT JOIN people p ON p.id = wi.owner_id
        WHERE wi.parent_id = %s
        ORDER BY wi.created_at ASC, wi.id ASC
        """,
        (item_id,),
    ).fetchall()
    item["parts"] = [dict(part) for part in part_rows]
    item["parts_total"] = len(item["parts"])
    item["parts_done"] = sum(1 for part in item["parts"] if part["state"] == "done")
    _attach_rollups(conn, [item], today_date)
    return _safe(item)


def _list_attachments(conn: Any, item_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.id, a.filename, a.mime, a.size_bytes, a.caption, a.step_id,
               u.name AS uploaded_by_name, a.created_at
        FROM attachments a
        LEFT JOIN users u ON u.id = a.uploaded_by
        WHERE a.item_id = %s
        ORDER BY a.created_at, a.id
        """,
        (item_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _attachments_root() -> Path:
    root = attachments_dir().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _stored_path(stored_name: str) -> Path:
    root = attachments_dir().resolve()
    path = (root / stored_name).resolve()
    if root not in path.parents:
        raise NotFound("attachment file not found")
    return path


def _magic_matches(mime: str, data: bytes) -> bool:
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime == "image/gif":
        return data[:6] in (b"GIF87a", b"GIF89a")
    return False


def _clean_filename(filename: str | None, ext: str) -> str:
    name = (filename or "").replace("\\", "/").split("/")[-1].replace("\x00", "")
    return name.strip()[:255] or f"image.{ext}"


def _attachment_meta(conn: Any, attachment_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.id, a.filename, a.mime, a.size_bytes, a.caption, a.step_id,
               u.name AS uploaded_by_name, a.created_at
        FROM attachments a
        LEFT JOIN users u ON u.id = a.uploaded_by
        WHERE a.id = %s
        """,
        (attachment_id,),
    ).fetchone()
    if not row:
        raise NotFound(f"attachment not found: {attachment_id}")
    return dict(row)


def add_attachment(
    conn: Any,
    item_id: str,
    *,
    filename: str | None,
    mime: str | None,
    data: bytes,
    caption: str | None = None,
    step_id: str | None = None,
    uploaded_by: str | None = None,
    actor_id: str | None = None,
    actor_label: str | None = None,
) -> dict[str, Any]:
    """Store an uploaded image and record the attachment row + event."""
    data = bytes(data or b"")
    if not data:
        raise WorkError("file is empty")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise PayloadTooLarge("file is too large (max 10 MB)")
    media_type = (mime or "").split(";")[0].strip().lower()
    if media_type not in IMAGE_MIME_EXT:
        raise WorkError(
            "unsupported image type (allowed: image/jpeg, image/png, "
            "image/webp, image/gif)"
        )
    if not _magic_matches(media_type, data):
        raise WorkError("file content does not match its content type")
    caption_text = (caption or "").strip()
    if len(caption_text) > ATTACHMENT_CAPTION_MAX:
        raise WorkError(f"caption is too long (max {ATTACHMENT_CAPTION_MAX})")
    caption_value = caption_text or None
    step_value = (step_id or "").strip() or None
    ext = IMAGE_MIME_EXT[media_type]
    display_name = _clean_filename(filename, ext)
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    attachment_id = new_id("att")
    stored_name = f"{secrets.token_hex(16)}.{ext}"
    digest = hashlib.sha256(data).hexdigest()
    root = _attachments_root()
    path = root / stored_name
    try:
        with conn.transaction():
            item = conn.execute(
                "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (item_id,)
            ).fetchone()
            if not item:
                raise NotFound(f"work item not found: {item_id}")
            state = item["state"]
            if state in ("done", "cancelled"):
                raise Conflict(f"cannot add photos to a {state} item")
            if step_value:
                step = conn.execute(
                    "SELECT id FROM checklist_steps WHERE id = %s AND item_id = %s",
                    (step_value, item_id),
                ).fetchone()
                if not step:
                    raise WorkError("step_id does not belong to this item")
            count_row = conn.execute(
                "SELECT count(*) AS n FROM attachments WHERE item_id = %s",
                (item_id,),
            ).fetchone()
            if count_row and count_row["n"] >= MAX_ATTACHMENTS_PER_ITEM:
                raise Conflict(
                    f"item already has {MAX_ATTACHMENTS_PER_ITEM} photos"
                )
            now = _now()
            path.write_bytes(data)
            conn.execute(
                """
                INSERT INTO attachments
                    (id, item_id, step_id, filename, stored_name, mime, size_bytes,
                     sha256, caption, uploaded_by, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    attachment_id,
                    item_id,
                    step_value,
                    display_name,
                    stored_name,
                    media_type,
                    len(data),
                    digest,
                    caption_value,
                    uploaded_by,
                    now,
                ),
            )
            _log_event(
                conn,
                item_id,
                "attachment_added",
                actor_id,
                actor_label,
                {
                    "attachment_id": attachment_id,
                    "filename": display_name,
                    "mime": media_type,
                    "size_bytes": len(data),
                    "step_id": step_value,
                    "caption": caption_value,
                },
                at=now,
            )
            conn.execute(
                "UPDATE work_items SET updated_at = %s WHERE id = %s",
                (now, item_id),
            )
    except BaseException:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return _safe(_attachment_meta(conn, attachment_id))


def get_attachment_file(
    conn: Any,
    attachment_id: str,
    *,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    sql = (
        "SELECT a.id, a.filename, a.stored_name, a.mime, a.size_bytes "
        "FROM attachments a JOIN work_items wi ON wi.id = a.item_id "
        "WHERE a.id = %s"
    )
    where, params = _with_visibility(sql, [attachment_id], visibility)
    row = conn.execute(where, params).fetchone()
    if not row:
        raise NotFound(f"attachment not found: {attachment_id}")
    path = _stored_path(row["stored_name"])
    if not path.is_file():
        raise NotFound("attachment file not found")
    return {
        "id": row["id"],
        "path": path,
        "mime": row["mime"],
        "filename": row["filename"],
        "size_bytes": row["size_bytes"],
    }


def delete_attachment(
    conn: Any,
    attachment_id: str,
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
) -> dict[str, Any]:
    """Remove an attachment row and its stored file, logging the event."""
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    with conn.transaction():
        found = conn.execute(
            "SELECT item_id, stored_name FROM attachments WHERE id = %s",
            (attachment_id,),
        ).fetchone()
        if not found:
            raise NotFound(f"attachment not found: {attachment_id}")
        item = conn.execute(
            "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (found["item_id"],)
        ).fetchone()
        if not item:
            raise NotFound(f"work item not found: {found['item_id']}")
        row = conn.execute(
            "SELECT * FROM attachments WHERE id = %s FOR UPDATE", (attachment_id,)
        ).fetchone()
        if not row:
            raise NotFound(f"attachment not found: {attachment_id}")
        state = item["state"]
        if state in ("done", "cancelled"):
            raise Conflict(f"cannot remove photos from a {state} item")
        path = _stored_path(row["stored_name"])
        now = _now()
        conn.execute("DELETE FROM attachments WHERE id = %s", (attachment_id,))
        _log_event(
            conn,
            row["item_id"],
            "attachment_removed",
            actor_id,
            actor_label,
            {
                "attachment_id": row["id"],
                "filename": row["filename"],
                "mime": row["mime"],
                "size_bytes": row["size_bytes"],
                "step_id": row["step_id"],
                "caption": row["caption"],
            },
            at=now,
        )
        conn.execute(
            "UPDATE work_items SET updated_at = %s WHERE id = %s",
            (now, row["item_id"]),
        )
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise WorkError("could not remove attachment file") from exc
    return {"ok": True}


def _insert_item(
    conn: Any,
    *,
    type_row: dict[str, Any],
    title: str,
    subject: str,
    details: str,
    owner_id: str | None,
    due_on: date | None,
    priority: str,
    checklist: list[str],
    actor_id: str | None,
    actor_label: str,
    team_id: str | None = None,
    recurrence_id: str | None = None,
    parent_id: str | None = None,
    asset_id: str | None = None,
    tags: list[str] | None = None,
    origin: str | None = None,
    created_at: datetime | None = None,
    field_defs: list[dict[str, Any]] | None = None,
    field_values: dict[str, Any] | None = None,
    handoff: dict[str, Any] | None = None,
) -> str:
    item_id = new_id("wrk")
    created_at = created_at or _now()
    snapshot = (
        field_defs if field_defs is not None else (type_row.get("fields") or [])
    )
    stored_values = {
        key: value
        for key, value in (field_values or {}).items()
        if value is not None
    }
    handoff_values = handoff or {}
    conn.execute(
        """
        INSERT INTO work_items
            (id, type_id, title, subject, details, owner_id, team_id, priority, state,
             due_on, created_at, created_by, recurrence_id, parent_id, updated_at,
             field_defs, field_values,
             source_product, source_kind, source_id, source_title,
             decided_by, decided_at, source_url, context_snapshot, asset_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'open', %s, %s, %s, %s, %s, %s,
                %s::jsonb, %s::jsonb,
                %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            item_id,
            type_row["id"],
            title,
            subject,
            details,
            owner_id,
            team_id,
            priority,
            due_on,
            created_at,
            actor_id,
            recurrence_id,
            parent_id,
            created_at,
            json.dumps(snapshot),
            json.dumps(stored_values),
            handoff_values.get("source_product"),
            handoff_values.get("source_kind"),
            handoff_values.get("source_id"),
            handoff_values.get("source_title"),
            handoff_values.get("decided_by"),
            handoff_values.get("decided_at"),
            handoff_values.get("source_url"),
            handoff_values.get("context_snapshot"),
            asset_id,
        ),
    )
    for position, label in enumerate(checklist, start=1):
        conn.execute(
            """
            INSERT INTO checklist_steps (id, item_id, position, label)
            VALUES (%s, %s, %s, %s)
            """,
            (new_id("stp"), item_id, position, label),
        )
    if tags:
        _set_item_tags(conn, item_id, tags)
    detail: dict[str, Any] = {}
    if handoff:
        detail["origin"] = (
            f"{handoff['source_product']} {handoff['source_kind']} "
            f"{handoff['source_id']}"
        )
        detail["handoff"] = _safe(handoff)
    elif origin:
        detail["origin"] = origin
    if parent_id:
        detail["parent_id"] = parent_id
    if asset_id:
        detail["asset_id"] = asset_id
    if tags:
        detail["tags"] = list(tags)
    if due_on:
        detail["due_on"] = due_on.isoformat()
    _log_event(conn, item_id, "created", actor_id, actor_label, detail, at=created_at)
    return item_id


def create_item(
    conn: Any,
    data: dict[str, Any],
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
) -> dict[str, Any]:
    type_row = conn.execute(
        "SELECT * FROM work_types WHERE id = %s", (data.get("type_id"),)
    ).fetchone()
    if not type_row:
        raise WorkError(f"unknown work type: {data.get('type_id')}")
    title = (data.get("title") or "").strip()
    if not title:
        raise WorkError("title is required")
    if len(title) > 200:
        raise WorkError("title is too long (max 200)")
    priority = data.get("priority") or "normal"
    if priority not in PRIORITIES:
        raise WorkError(f"invalid priority: {priority}")
    owner_id = data.get("owner_id") or None
    if owner_id:
        _require_person(conn, owner_id)
    team_id = data.get("team_id") or None
    if team_id:
        _require_team(conn, team_id)
    asset_id = _clean_active_asset_id(conn, data.get("asset_id"))
    raw_tags = data.get("tags")
    tag_names = [] if raw_tags is None else _clean_tag_names(raw_tags)
    due_on = _parse_date(data.get("due_on"))
    checklist = (
        _clean_checklist(data["checklist"])
        if data.get("checklist") is not None
        else _clean_checklist(type_row["default_checklist"])
    )
    field_defs = type_row["fields"] or []
    field_values = _clean_field_values(
        field_defs, data.get("field_values"), allow_none=True
    )
    handoff = _clean_handoff(data.get("handoff"))
    actor_id, actor_label = _actor(
        conn,
        actor_id or data.get("actor_id"),
        actor_label or data.get("actor_label"),
    )
    try:
        with conn.transaction():
            item_id = _insert_item(
                conn,
                type_row=type_row,
                title=title,
                subject=(data.get("subject") or "").strip(),
                details=(data.get("details") or "").strip(),
                owner_id=owner_id,
                team_id=team_id,
                asset_id=asset_id,
                tags=tag_names,
                due_on=due_on,
                priority=priority,
                checklist=checklist,
                actor_id=actor_id,
                actor_label=actor_label,
                field_defs=field_defs,
                field_values=field_values,
                handoff=handoff,
            )
    except Exception as exc:  # noqa: BLE001 - map duplicate source to 409
        if handoff is not None and _is_unique(exc):
            existing = conn.execute(
                """
                SELECT id FROM work_items
                WHERE source_product = %s AND source_kind = %s AND source_id = %s
                """,
                (
                    handoff["source_product"],
                    handoff["source_kind"],
                    handoff["source_id"],
                ),
            ).fetchone()
            if existing:
                raise Conflict(f"already handed off as {existing['id']}") from exc
            raise Conflict("already handed off") from exc
        raise
    return get_item(conn, item_id)


def _check_split_permission(
    conn: Any,
    parent: Any,
    actor_id: str | None,
    actor_role: str | None,
) -> None:
    if actor_role is None or actor_role in ("admin", "manager"):
        return
    if actor_role != "member":
        raise Forbidden("forbidden")
    if not parent["team_id"]:
        raise Forbidden("forbidden")
    _check_team_action(conn, parent["team_id"], actor_id, actor_role)


def _prepare_part(
    conn: Any, parent: Any, fields: Any
) -> dict[str, Any]:
    if not isinstance(fields, dict):
        raise WorkError("part body must be an object")
    raw_title = fields.get("title")
    if raw_title is None:
        title = f"{parent['title']} — part"[:200].rstrip()
    elif not isinstance(raw_title, str):
        raise WorkError("title must be a string")
    else:
        title = raw_title.strip()
        if not title:
            title = f"{parent['title']} — part"[:200].rstrip()
    if len(title) > 200:
        raise WorkError("title is too long (max 200)")

    type_id = fields.get("type_id")
    if type_id is None or type_id == "":
        type_id = parent["type_id"]
    if not isinstance(type_id, str):
        raise WorkError("type_id must be a string")
    type_row = conn.execute(
        "SELECT * FROM work_types WHERE id = %s", (type_id,)
    ).fetchone()
    if not type_row:
        raise WorkError(f"unknown work type: {type_id}")

    owner_id = fields.get("owner_id") or None
    if owner_id is not None and not isinstance(owner_id, str):
        raise WorkError("owner_id must be a string")
    if owner_id:
        _require_person(conn, owner_id)

    raw_team = fields.get("team_id")
    if raw_team is not None and not isinstance(raw_team, str):
        raise WorkError("team_id must be a string")
    team_id = (
        raw_team.strip() if isinstance(raw_team, str) and raw_team.strip() else None
    ) or parent["team_id"]
    if team_id:
        _require_team(conn, team_id)

    due_on = _parse_date(fields.get("due_on"))
    checklist = (
        _clean_checklist(fields["checklist"])
        if fields.get("checklist") is not None
        else _clean_checklist(type_row["default_checklist"])
    )
    return {
        "title": title,
        "type_row": type_row,
        "subject": (fields.get("subject") or "").strip()
        if isinstance(fields.get("subject"), str)
        else "",
        "details": (fields.get("details") or "").strip()
        if isinstance(fields.get("details"), str)
        else "",
        "owner_id": owner_id,
        "team_id": team_id,
        "due_on": due_on,
        "checklist": checklist,
        "field_defs": type_row["fields"] or [],
    }


def _load_split_parent(conn: Any, parent_id: str) -> Any:
    parent = conn.execute(
        "SELECT * FROM work_items WHERE id = %s", (parent_id,)
    ).fetchone()
    if not parent:
        raise NotFound(f"work item not found: {parent_id}")
    if parent["parent_id"]:
        raise WorkError("parts cannot be split further")
    return parent


def _insert_part_rows(
    conn: Any,
    parent: Any,
    prepared: list[dict[str, Any]],
    actor_id: str | None,
    actor_label: str,
    now: datetime,
) -> list[str]:
    child_ids: list[str] = []
    for index, data in enumerate(prepared):
        created_at = now + timedelta(microseconds=index)
        child_id = _insert_item(
            conn,
            type_row=data["type_row"],
            title=data["title"],
            subject=data["subject"],
            details=data["details"],
            owner_id=data["owner_id"],
            team_id=data["team_id"],
            due_on=data["due_on"],
            priority="normal",
            checklist=data["checklist"],
            actor_id=actor_id,
            actor_label=actor_label,
            parent_id=parent["id"],
            origin=f"Part: {parent['title']}",
            created_at=created_at,
            field_defs=data["field_defs"],
            field_values=None,
            handoff=None,
        )
        child_ids.append(child_id)
        _log_event(
            conn,
            parent["id"],
            "part_added",
            actor_id,
            actor_label,
            {"part_id": child_id, "title": data["title"]},
            at=created_at,
        )
    conn.execute(
        "UPDATE work_items SET updated_at = %s WHERE id = %s",
        (now, parent["id"]),
    )
    return child_ids


def create_part(
    conn: Any,
    parent_id: str,
    fields: dict[str, Any] | None = None,
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
) -> dict[str, Any]:
    """Create a child part item under a parent (one level only)."""
    fields = fields or {}
    if not isinstance(fields, dict):
        raise WorkError("part body must be an object")
    parent = _load_split_parent(conn, parent_id)
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    _check_split_permission(conn, parent, actor_id, actor_role)
    now = _now()
    with conn.transaction():
        prepared = _prepare_part(conn, parent, fields)
        child_ids = _insert_part_rows(
            conn, parent, [prepared], actor_id, actor_label, now
        )
    return get_item(conn, child_ids[0])


def create_parts(
    conn: Any,
    parent_id: str,
    parts: Any,
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
) -> dict[str, Any]:
    """Create several child parts under a parent in one transaction."""
    parent = _load_split_parent(conn, parent_id)
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    _check_split_permission(conn, parent, actor_id, actor_role)
    if not isinstance(parts, list):
        raise WorkError("parts must be a list of part objects")
    if not 1 <= len(parts) <= MAX_PARTS_PER_SPLIT:
        raise WorkError(f"parts must contain 1-{MAX_PARTS_PER_SPLIT} items")
    now = _now()
    with conn.transaction():
        prepared: list[dict[str, Any]] = []
        for entry in parts:
            prepared.append(_prepare_part(conn, parent, entry))
        child_ids = _insert_part_rows(
            conn, parent, prepared, actor_id, actor_label, now
        )
    return {
        "item": get_item(conn, parent_id),
        "parts": [get_item(conn, child_id) for child_id in child_ids],
    }


def update_item(
    conn: Any,
    item_id: str,
    fields: dict[str, Any],
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
) -> dict[str, Any]:
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    if any(key in fields for key in (*HANDOFF_FIELDS, "handoff")):
        raise WorkError("handoff fields cannot be changed")
    tags_given = "tags" in fields
    tag_names = _clean_tag_names(fields["tags"]) if tags_given else []
    normalized: dict[str, Any] = {}
    if "title" in fields:
        title = (fields["title"] or "").strip()
        if not title:
            raise WorkError("title is required")
        if len(title) > 200:
            raise WorkError("title is too long (max 200)")
        normalized["title"] = title
    if "subject" in fields:
        normalized["subject"] = (fields["subject"] or "").strip()
    if "details" in fields:
        normalized["details"] = (fields["details"] or "").strip()
    if "priority" in fields:
        if fields["priority"] not in PRIORITIES:
            raise WorkError(f"invalid priority: {fields['priority']}")
        normalized["priority"] = fields["priority"]
    if "owner_id" in fields:
        owner_id = fields["owner_id"] or None
        if owner_id:
            _require_person(conn, owner_id)
        normalized["owner_id"] = owner_id
    if "team_id" in fields:
        team_id = fields["team_id"] or None
        if team_id:
            _require_team(conn, team_id)
        normalized["team_id"] = team_id
    if "asset_id" in fields:
        normalized["asset_id"] = _clean_active_asset_id(conn, fields["asset_id"])
    if "due_on" in fields:
        normalized["due_on"] = _parse_date(fields["due_on"])
    field_values_given = "field_values" in fields

    with conn.transaction():
        row = conn.execute(
            "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (item_id,)
        ).fetchone()
        if not row:
            raise NotFound(f"work item not found: {item_id}")
        _check_team_action(conn, row["team_id"], actor_id, actor_role)
        column_changed: dict[str, dict[str, Any]] = {}
        for key, value in normalized.items():
            if row[key] != value:
                column_changed[key] = {"from": row[key], "to": value}
        field_changed: dict[str, dict[str, Any]] = {}
        merged_values: dict[str, Any] | None = None
        if field_values_given:
            cleaned = _clean_field_values(
                row["field_defs"] or [], fields["field_values"]
            )
            current = row["field_values"] or {}
            merged = dict(current)
            for key, value in cleaned.items():
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = value
            for key, value in cleaned.items():
                old = current.get(key)
                if old != value:
                    field_changed[key] = {"from": old, "to": value}
            if field_changed:
                merged_values = merged
        tag_changed: dict[str, Any] | None = None
        if tags_given:
            old_tag_names = _item_tag_names(conn, item_id)
            if old_tag_names != tag_names:
                tag_changed = {"from": old_tag_names, "to": tag_names}
        changed = {**column_changed, **field_changed}
        if tag_changed is not None:
            changed["tags"] = tag_changed
        if not changed:
            return get_item(conn, item_id)
        assignments = [f"{key} = %s" for key in column_changed]
        values = [normalized[key] for key in column_changed]
        if merged_values is not None:
            assignments.append("field_values = %s::jsonb")
            values.append(json.dumps(merged_values))
        assignments.append("updated_at = %s")
        values.append(_now())
        conn.execute(
            f"UPDATE work_items SET {', '.join(assignments)} WHERE id = %s",
            [*values, item_id],
        )
        if tag_changed is not None:
            _set_item_tags(conn, item_id, tag_names)
        action = "assigned" if list(changed) == ["owner_id"] else "updated"
        _log_event(conn, item_id, action, actor_id, actor_label, {"changes": changed})
    return get_item(conn, item_id)


def _parse_archived_filter(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if not text:
            return False
        if text in ("1", "true", "yes"):
            return True
        if text in ("0", "false", "no"):
            return False
    raise WorkError(f"invalid archived: {value} (expected 1 or 0)")


def _validate_bulk_changes(
    conn: Any, changes: Any
) -> tuple[dict[str, Any], list[str], list[str]]:
    if not isinstance(changes, dict):
        raise WorkError("changes must be an object")
    allowed = {"owner_id", "team_id", "due_on", "add_tags", "remove_tags"}
    for key in changes:
        if key not in allowed:
            raise WorkError(f"invalid bulk change: {key}")
    fields: dict[str, Any] = {}
    if "owner_id" in changes:
        value = changes["owner_id"]
        if value is None or value == "":
            fields["owner_id"] = None
        elif not isinstance(value, str):
            raise WorkError("owner_id must be text")
        else:
            owner_id = value.strip()
            _require_person(conn, owner_id)
            fields["owner_id"] = owner_id
    if "team_id" in changes:
        value = changes["team_id"]
        if value is None or value == "":
            fields["team_id"] = None
        elif not isinstance(value, str):
            raise WorkError("team_id must be text")
        else:
            team_id = value.strip()
            _require_team(conn, team_id)
            fields["team_id"] = team_id
    if "due_on" in changes:
        value = changes["due_on"]
        if value is None or value == "":
            fields["due_on"] = None
        elif not isinstance(value, str):
            raise WorkError("due_on must be a date string")
        else:
            fields["due_on"] = _parse_date(value)
    add_names = (
        _clean_tag_names(changes["add_tags"]) if "add_tags" in changes else []
    )
    remove_names = (
        _clean_tag_names(changes["remove_tags"])
        if "remove_tags" in changes
        else []
    )
    if not fields and not add_names and not remove_names:
        raise WorkError("no bulk changes specified")
    return fields, add_names, remove_names


def bulk_update_items(
    conn: Any,
    ids: Any,
    changes: Any,
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
) -> dict[str, Any]:
    if not isinstance(ids, (list, tuple)):
        raise WorkError("ids must be a list of item ids")
    if not ids:
        raise WorkError("ids are required")
    if len(ids) > BULK_MAX_ITEMS:
        raise WorkError(f"too many ids (max {BULK_MAX_ITEMS})")
    clean_ids: list[str] = []
    for raw in ids:
        if not isinstance(raw, str) or not raw.strip():
            raise WorkError("ids must be non-empty strings")
        clean_ids.append(raw.strip())
    fields, add_names, remove_names = _validate_bulk_changes(conn, changes)
    remove_set = set(remove_names)
    results: list[dict[str, Any]] = []
    updated = 0
    for item_id in clean_ids:
        try:
            with conn.transaction():
                item_fields = dict(fields)
                if add_names or remove_names:
                    existing = _item_tag_names(conn, item_id)
                    names = [name for name in existing if name not in remove_set]
                    for name in add_names:
                        if name not in names:
                            names.append(name)
                    if len(names) > MAX_TAGS_PER_ITEM:
                        raise WorkError(
                            f"too many tags (max {MAX_TAGS_PER_ITEM})"
                        )
                    item_fields["tags"] = sorted(names)
                update_item(
                    conn,
                    item_id,
                    item_fields,
                    actor_id=actor_id,
                    actor_label=actor_label,
                    actor_role=actor_role,
                )
            results.append({"id": item_id, "ok": True})
            updated += 1
        except WorkError as exc:
            results.append({"id": item_id, "ok": False, "error": str(exc)})
    return {"results": results, "updated": updated}


def archive_item(
    conn: Any,
    item_id: str,
    *,
    archived: bool = True,
    actor_id: str | None = None,
    actor_label: str | None = None,
) -> dict[str, Any]:
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    with conn.transaction():
        row = conn.execute(
            "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (item_id,)
        ).fetchone()
        if not row:
            raise NotFound(f"work item not found: {item_id}")
        now = _now()
        if archived:
            if row["state"] not in ("done", "cancelled"):
                raise Conflict(
                    "only done or cancelled items can be archived"
                )
            if row["archived_at"] is not None:
                raise Conflict("item is already archived")
            conn.execute(
                """
                UPDATE work_items
                SET archived_at = %s, updated_at = %s WHERE id = %s
                """,
                (now, now, item_id),
            )
            _log_event(conn, item_id, "archived", actor_id, actor_label, {}, at=now)
        else:
            if row["archived_at"] is None:
                raise Conflict("item is not archived")
            conn.execute(
                """
                UPDATE work_items
                SET archived_at = NULL, updated_at = %s WHERE id = %s
                """,
                (now, item_id),
            )
            _log_event(
                conn, item_id, "unarchived", actor_id, actor_label, {}, at=now
            )
    return get_item(conn, item_id)


def transition(
    conn: Any,
    item_id: str,
    action: str,
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
    proof_note: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    if action not in ACTIONS:
        raise WorkError(f"unknown action: {action}")
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    spec = ACTIONS[action]
    with conn.transaction():
        row = conn.execute(
            "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (item_id,)
        ).fetchone()
        if not row:
            raise NotFound(f"work item not found: {item_id}")
        _check_team_action(conn, row["team_id"], actor_id, actor_role)
        current = row["state"]
        if current not in spec["from"]:
            raise InvalidTransition(f"cannot {action} a {current} item")
        new_state = spec["to"]
        now = _now()
        detail: dict[str, Any] = {"from": current, "to": new_state}
        if action == "complete":
            open_parts = conn.execute(
                "SELECT title FROM work_items"
                " WHERE parent_id = %s AND state <> 'done'"
                " ORDER BY created_at ASC, id ASC",
                (item_id,),
            ).fetchall()
            if open_parts:
                raise Conflict(
                    "cannot complete item with open parts: "
                    + ", ".join(part["title"] for part in open_parts)
                )
            steps = conn.execute(
                "SELECT label, done FROM checklist_steps WHERE item_id = %s "
                "ORDER BY position, id",
                (item_id,),
            ).fetchall()
            pending = [step["label"] for step in steps if not step["done"]]
            if pending:
                raise ChecklistIncomplete(
                    "checklist is not complete: " + ", ".join(pending)
                )
            type_row = conn.execute(
                "SELECT require_photo FROM work_types WHERE id = %s",
                (row["type_id"],),
            ).fetchone()
            if type_row and type_row["require_photo"]:
                photo = conn.execute(
                    "SELECT 1 FROM attachments WHERE item_id = %s LIMIT 1",
                    (item_id,),
                ).fetchone()
                if not photo:
                    raise PhotoRequired("A photo is required to complete this work")
            missing_fields: list[str] = []
            field_values = row["field_values"] or {}
            for definition in row["field_defs"] or []:
                if not definition.get("required"):
                    continue
                value = field_values.get(definition.get("key"))
                kind = definition.get("kind")
                if kind in ("text", "textarea"):
                    filled = isinstance(value, str) and value.strip() != ""
                elif kind == "number":
                    filled = value is not None and not isinstance(value, bool)
                else:
                    filled = isinstance(value, str) and value != ""
                if not filled:
                    missing_fields.append(
                        definition.get("label") or definition.get("key") or ""
                    )
            if missing_fields:
                raise MissingFields(
                    "Required fields are missing: " + ", ".join(missing_fields)
                )
            note = (
                proof_note if proof_note is not None else (row["proof_note"] or "")
            ).strip()
            conn.execute(
                """
                UPDATE work_items
                SET state = %s, completed_at = %s, completed_by = %s,
                    proof_note = %s, blocked_reason = '',
                    verified_at = NULL, verified_by = NULL,
                    verified_by_name = NULL, updated_at = %s
                WHERE id = %s
                """,
                (new_state, now, actor_id, note, now, item_id),
            )
            detail["proof_note"] = note
        elif action == "block":
            reason_text = (reason or "").strip()
            conn.execute(
                """
                UPDATE work_items
                SET state = %s, blocked_reason = %s, updated_at = %s
                WHERE id = %s
                """,
                (new_state, reason_text, now, item_id),
            )
            detail["reason"] = reason_text
        elif action == "resume":
            conn.execute(
                """
                UPDATE work_items
                SET state = %s, blocked_reason = '', updated_at = %s
                WHERE id = %s
                """,
                (new_state, now, item_id),
            )
        elif action == "start":
            conn.execute(
                """
                UPDATE work_items
                SET state = %s, started_at = COALESCE(started_at, %s), updated_at = %s
                WHERE id = %s
                """,
                (new_state, now, now, item_id),
            )
        elif action == "reopen":
            conn.execute(
                """
                UPDATE work_items
                SET state = %s, completed_at = NULL, completed_by = NULL,
                    proof_note = '', verified_at = NULL, verified_by = NULL,
                    verified_by_name = NULL, updated_at = %s
                WHERE id = %s
                """,
                (new_state, now, item_id),
            )
        elif action == "cancel":
            reason_text = (reason or "").strip()
            if reason_text:
                detail["reason"] = reason_text
            conn.execute(
                "UPDATE work_items SET state = %s, updated_at = %s WHERE id = %s",
                (new_state, now, item_id),
            )
        _log_event(
            conn, item_id, EVENT_NAMES[action], actor_id, actor_label, detail, at=now
        )
    return get_item(conn, item_id)


def _check_verify_permission(
    conn: Any,
    item: Any,
    actor_id: str | None,
    actor_role: str | None,
) -> None:
    """Admin/manager or the team rule for team-owned items only."""
    if actor_role is None or actor_role in ("admin", "manager"):
        return
    if actor_role != "member":
        raise Forbidden("forbidden")
    if not item["team_id"]:
        raise Forbidden(
            "only admins, managers or a team lead can verify this item"
        )
    _check_team_action(conn, item["team_id"], actor_id, actor_role)


def verify_item(
    conn: Any,
    item_id: str,
    *,
    note: Any = None,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
    actor_user_id: str | None = None,
) -> dict[str, Any]:
    """Sign off a completed item (admin/manager or the team lead rule)."""
    note_text = ""
    if note is not None:
        if not isinstance(note, str):
            raise WorkError("note must be text")
        note_text = note.strip()
        if len(note_text) > SIGNOFF_NOTE_MAX:
            raise WorkError(f"note is too long (max {SIGNOFF_NOTE_MAX})")
    actor_id, fallback_label = _actor(conn, actor_id, actor_label)
    with conn.transaction():
        row = conn.execute(
            "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (item_id,)
        ).fetchone()
        if not row:
            raise NotFound(f"work item not found: {item_id}")
        _check_verify_permission(conn, row, actor_id, actor_role)
        if row["state"] != "done":
            raise Conflict(
                f"cannot verify a {row['state']} item: only done items can be verified"
            )
        if row["verified_at"] is not None:
            raise Conflict("item is already verified")
        verified_by = actor_user_id
        verifier_row = None
        if verified_by:
            verifier_row = conn.execute(
                "SELECT id, name FROM users WHERE id = %s", (verified_by,)
            ).fetchone()
            if not verifier_row:
                raise WorkError(f"unknown user: {verified_by}")
        elif actor_id:
            verifier_row = conn.execute(
                """
                SELECT id, name FROM users
                WHERE person_id = %s
                ORDER BY created_at ASC, id ASC
                LIMIT 1
                """,
                (actor_id,),
            ).fetchone()
            if verifier_row:
                verified_by = verifier_row["id"]
        verifier_name = (
            (verifier_row["name"] if verifier_row else None)
            or actor_label
            or fallback_label
        )
        now = _now()
        conn.execute(
            """
            UPDATE work_items
            SET verified_at = %s, verified_by = %s, verified_by_name = %s,
                updated_at = %s
            WHERE id = %s
            """,
            (now, verified_by, verifier_name, now, item_id),
        )
        detail: dict[str, Any] = {
            "verified_by": verified_by,
            "verified_by_name": verifier_name,
        }
        if note_text:
            detail["note"] = note_text
        _log_event(
            conn, item_id, "verified", actor_id, verifier_name, detail, at=now
        )
    return get_item(conn, item_id)


def set_step(
    conn: Any,
    item_id: str,
    step_id: str,
    done: bool,
    *,
    actor_id: str | None = None,
    actor_label: str | None = None,
    actor_role: str | None = None,
) -> dict[str, Any]:
    actor_id, actor_label = _actor(conn, actor_id, actor_label)
    done = bool(done)
    with conn.transaction():
        row = conn.execute(
            "SELECT * FROM work_items WHERE id = %s FOR UPDATE", (item_id,)
        ).fetchone()
        if not row:
            raise NotFound(f"work item not found: {item_id}")
        _check_team_action(conn, row["team_id"], actor_id, actor_role)
        if row["state"] in ("done", "cancelled"):
            raise InvalidTransition(f"cannot edit the checklist of a {row['state']} item")
        step = conn.execute(
            "SELECT * FROM checklist_steps WHERE id = %s AND item_id = %s",
            (step_id, item_id),
        ).fetchone()
        if not step:
            raise NotFound("checklist step not found")
        if step["done"] != done:
            now = _now()
            conn.execute(
                """
                UPDATE checklist_steps
                SET done = %s, done_at = %s, done_by = %s
                WHERE id = %s
                """,
                (done, now if done else None, actor_id if done else None, step_id),
            )
            conn.execute(
                "UPDATE work_items SET updated_at = %s WHERE id = %s", (now, item_id)
            )
            _log_event(
                conn,
                item_id,
                "step_checked" if done else "step_unchecked",
                actor_id,
                actor_label,
                {"step": step["label"]},
                at=now,
            )
    return get_item(conn, item_id)


def visibility_scope(
    conn: Any, user: dict[str, Any] | None, config: Any
) -> tuple[str | None, str | None] | None:
    """Return ``(person_id, team_id)`` for scoped members, else None (all)."""
    if not user or user.get("role") != "member":
        return None
    if workers_see_all_enabled(config):
        return None
    person_id = user.get("person_id") or None
    team_id = None
    if person_id:
        row = conn.execute(
            "SELECT team_id FROM people WHERE id = %s", (person_id,)
        ).fetchone()
        team_id = row["team_id"] if row else None
    return (person_id, team_id)


def _visibility_clause(
    visibility: tuple[str | None, str | None], alias: str = "wi"
) -> tuple[str, list[Any]]:
    person_id, team_id = visibility
    if not person_id:
        return "FALSE", []
    if team_id:
        return (
            f"({alias}.owner_id = %s OR {alias}.team_id = %s"
            f" OR {alias}.created_by = %s)",
            [person_id, team_id, person_id],
        )
    return (
        f"({alias}.owner_id = %s OR {alias}.created_by = %s)",
        [person_id, person_id],
    )


def _with_visibility(
    where: str,
    params: list[Any],
    visibility: tuple[str | None, str | None] | None,
    alias: str = "wi",
) -> tuple[str, list[Any]]:
    if visibility is None:
        return where, params
    clause, vparams = _visibility_clause(visibility, alias)
    if where:
        return where + " AND " + clause, [*params, *vparams]
    return " WHERE " + clause, [*params, *vparams]


def _where(
    *,
    view: str,
    state: str | None,
    type_id: str | None,
    owner_id: str | None,
    team_id: str | None,
    queue: str | None,
    priority: str | None,
    q: str | None,
    today: date,
    asset_ids: list[str] | None = None,
    tag: Any = None,
    archived: Any = None,
) -> tuple[str, list[Any]]:
    valid_views = (
        "open",
        "overdue",
        "today",
        "week",
        "unscheduled",
        "done",
        "cancelled",
        "all",
        "closed",
        "archived",
    )
    if view not in valid_views:
        raise WorkError(f"invalid view: {view}")
    clauses: list[str] = []
    params: list[Any] = []
    week_end = today + timedelta(days=7)
    archived_flag = _parse_archived_filter(archived)
    if view == "archived":
        archived_flag = True

    if state:
        if state not in STATES:
            raise WorkError(f"invalid state: {state}")
        clauses.append("wi.state = %s")
        params.append(state)
    elif archived_flag:
        pass
    else:
        if view == "open":
            clauses.append("wi.state = ANY(%s)")
            params.append(list(OPEN_STATES))
        elif view == "overdue":
            clauses.append(
                "wi.state = ANY(%s) AND ("
                "(wi.due_on IS NOT NULL AND wi.due_on < %s) OR EXISTS ("
                "SELECT 1 FROM work_items ch_ov WHERE ch_ov.parent_id = wi.id"
                " AND ch_ov.state = ANY(%s)"
                " AND ch_ov.due_on IS NOT NULL AND ch_ov.due_on < %s))"
            )
            params.extend([list(OPEN_STATES), today, list(OPEN_STATES), today])
        elif view == "today":
            clauses.append("wi.state = ANY(%s) AND wi.due_on = %s")
            params.extend([list(OPEN_STATES), today])
        elif view == "week":
            clauses.append("wi.state = ANY(%s) AND wi.due_on > %s AND wi.due_on <= %s")
            params.extend([list(OPEN_STATES), today, week_end])
        elif view == "unscheduled":
            clauses.append("wi.state = ANY(%s) AND wi.due_on IS NULL")
            params.append(list(OPEN_STATES))
        elif view == "done":
            clauses.append("wi.state = 'done'")
        elif view == "cancelled":
            clauses.append("wi.state = 'cancelled'")
        if view == "closed":
            clauses.append("wi.state IN ('done', 'cancelled')")
    if archived_flag:
        clauses.append("wi.archived_at IS NOT NULL")
    else:
        clauses.append("wi.archived_at IS NULL")
    for name in _normalize_tag_filter(tag):
        clauses.append(
            "EXISTS (SELECT 1 FROM work_item_tags wit_f "
            "JOIN tags tg_f ON tg_f.id = wit_f.tag_id "
            "WHERE wit_f.item_id = wi.id AND tg_f.name = %s)"
        )
        params.append(name)

    if type_id:
        clauses.append("wi.type_id = %s")
        params.append(type_id)
    if owner_id:
        clauses.append("wi.owner_id = %s")
        params.append(owner_id)
    if team_id:
        clauses.append("wi.team_id = %s")
        params.append(team_id)
    if asset_ids is not None:
        clauses.append("wi.asset_id = ANY(%s)")
        params.append(asset_ids)
    if queue == "team":
        clauses.append("wi.team_id IS NOT NULL AND wi.owner_id IS NULL")
    if priority:
        if priority not in PRIORITIES:
            raise WorkError(f"invalid priority: {priority}")
        clauses.append("wi.priority = %s")
        params.append(priority)
    if q:
        clauses.append("(wi.title ILIKE %s OR wi.subject ILIKE %s OR wi.details ILIKE %s)")
        pattern = f"%{q}%"
        params.extend([pattern, pattern, pattern])

    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return where, params


def list_items(
    conn: Any,
    *,
    view: str = "open",
    state: str | None = None,
    type_id: str | None = None,
    owner_id: str | None = None,
    team_id: str | None = None,
    asset_id: str | None = None,
    queue: str | None = None,
    priority: str | None = None,
    q: str | None = None,
    order: str | None = None,
    today: Any = None,
    limit: int = 50,
    offset: int = 0,
    tag: Any = None,
    archived: Any = None,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    today_date = _parse_date(today) or date.today()
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    order_by = (order or "").strip()
    if order_by and order_by not in ORDER_BY:
        raise WorkError(f"invalid order: {order_by}")
    team_filter = (team_id or "").strip() or None
    if team_filter:
        _require_team(conn, team_filter, require_active=False)
    asset_filter = (asset_id or "").strip() or None
    asset_ids = _asset_subtree_ids(conn, asset_filter) if asset_filter else None
    queue_filter = (queue or "").strip() or None
    if queue_filter and queue_filter != "team":
        raise WorkError(f"invalid queue: {queue_filter}")
    where, params = _where(
        view=view,
        state=state,
        type_id=type_id,
        owner_id=owner_id,
        team_id=team_filter,
        queue=queue_filter,
        priority=(priority or "").strip() or None,
        q=(q or "").strip() or None,
        today=today_date,
        asset_ids=asset_ids,
        tag=tag,
        archived=archived,
    )
    where, params = _with_visibility(where, params, visibility)
    total_row = conn.execute(
        "SELECT count(*) AS n FROM work_items wi" + where, params
    ).fetchone()
    total = int(total_row["n"]) if total_row else 0
    if order_by == "priority":
        order_sql = _ORDER_PRIORITY
    elif order_by == "due":
        order_sql = _ORDER_DUE
    elif state == "done" or view == "done":
        order_sql = "completed_at DESC NULLS LAST, created_at DESC"
    else:
        order_sql = _ORDER_DUE
    rows = conn.execute(
        _ITEM_SELECT + where + f" ORDER BY {order_sql} LIMIT %s OFFSET %s",
        [*params, limit, offset],
    ).fetchall()
    items = _attach_rollups(
        conn, [_item_row(row) for row in rows], today_date
    )
    return {
        "items": _safe(items),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def overview(
    conn: Any,
    *,
    today: Any = None,
    owner_id: str | None = None,
    team_id: str | None = None,
    asset_id: str | None = None,
    priority: str | None = None,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    today_date = _parse_date(today) or date.today()
    week_end = today_date + timedelta(days=7)
    priority = (priority or "").strip() or None
    if priority and priority not in PRIORITIES:
        raise WorkError(f"invalid priority: {priority}")
    owner_sql = ""
    params: list[Any] = []
    if owner_id:
        owner_sql += " AND wi.owner_id = %s"
        params.append(owner_id)
    if team_id:
        team_id = team_id.strip()
        if team_id:
            _require_team(conn, team_id, require_active=False)
            owner_sql += " AND wi.team_id = %s"
            params.append(team_id)
    if asset_id:
        asset_filter = asset_id.strip()
        if asset_filter:
            asset_ids = _asset_subtree_ids(conn, asset_filter)
            owner_sql += " AND wi.asset_id = ANY(%s)"
            params.append(asset_ids)
    if priority:
        owner_sql += " AND wi.priority = %s"
        params.append(priority)
    if visibility is not None:
        clause, vparams = _visibility_clause(visibility)
        owner_sql += " AND " + clause
        params.extend(vparams)
    rows = conn.execute(
        _ITEM_SELECT
        + " WHERE wi.state = ANY(%s) AND wi.archived_at IS NULL"
        + owner_sql
        + f" ORDER BY {_ORDER_DUE}",
        [list(OPEN_STATES), *params],
    ).fetchall()

    overdue: list[dict[str, Any]] = []
    due_today: list[dict[str, Any]] = []
    next_7_days: list[dict[str, Any]] = []
    unscheduled: list[dict[str, Any]] = []
    in_progress = blocked = 0
    items = _attach_rollups(
        conn, [_item_row(raw_row) for raw_row in rows], today_date
    )
    for row in items:
        if row["state"] == "in_progress":
            in_progress += 1
        elif row["state"] == "blocked":
            blocked += 1
        due = row["due_on"]
        if row["rollup_overdue"]:
            overdue.append(row)
        elif due is None:
            unscheduled.append(row)
        elif due == today_date:
            due_today.append(row)
        elif due <= week_end:
            next_7_days.append(row)

    done_row = conn.execute(
        """
        SELECT count(*) AS n FROM work_items wi
        WHERE wi.state = 'done' AND wi.completed_at::date >= %s
          AND wi.archived_at IS NULL
        """ + owner_sql,
        [today_date - timedelta(days=6), *params],
    ).fetchone()
    return {
        "today": today_date.isoformat(),
        "counts": {
            "overdue": len(overdue),
            "due_today": len(due_today),
            "next_7_days": len(next_7_days),
            "unscheduled": len(unscheduled),
            "open_total": len(rows),
            "in_progress": in_progress,
            "blocked": blocked,
            "done_this_week": int(done_row["n"]) if done_row else 0,
        },
        "buckets": {
            "overdue": _safe(overdue),
            "due_today": _safe(due_today),
            "next_7_days": _safe(next_7_days),
            "unscheduled": _safe(unscheduled),
        },
    }


# ---------------------------------------------------------------------------
# recurrence


def _get_rule(conn: Any, rule_id: str) -> dict[str, Any]:
    row = conn.execute(
        _ASSET_TREE_CTE
        + """
        SELECT r.*, wt.name AS type_name, p.name AS owner_name,
               at.name AS asset_name, at.path AS asset_path,
               (SELECT count(*) FROM work_items wi WHERE wi.recurrence_id = r.id)
                   AS spawned_count
        FROM recurrence_rules r
        JOIN work_types wt ON wt.id = r.type_id
        LEFT JOIN people p ON p.id = r.owner_id
        LEFT JOIN asset_tree at ON at.id = r.asset_id
        WHERE r.id = %s
        """,
        (rule_id,),
    ).fetchone()
    if not row:
        raise NotFound(f"recurrence rule not found: {rule_id}")
    return _safe(row)


def list_rules(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        _ASSET_TREE_CTE
        + """
        SELECT r.*, wt.name AS type_name, p.name AS owner_name,
               at.name AS asset_name, at.path AS asset_path,
               (SELECT count(*) FROM work_items wi WHERE wi.recurrence_id = r.id)
                   AS spawned_count
        FROM recurrence_rules r
        JOIN work_types wt ON wt.id = r.type_id
        LEFT JOIN people p ON p.id = r.owner_id
        LEFT JOIN asset_tree at ON at.id = r.asset_id
        ORDER BY r.active DESC, r.next_due_on ASC, r.title
        """
    ).fetchall()
    return _safe(rows)


def create_rule(conn: Any, data: dict[str, Any]) -> dict[str, Any]:
    type_row = conn.execute(
        "SELECT * FROM work_types WHERE id = %s", (data.get("type_id"),)
    ).fetchone()
    if not type_row:
        raise WorkError(f"unknown work type: {data.get('type_id')}")
    title = (data.get("title") or "").strip()
    if not title:
        raise WorkError("title is required")
    if len(title) > 200:
        raise WorkError("title is too long (max 200)")
    try:
        interval = int(data.get("interval_days") or 0)
    except (TypeError, ValueError) as exc:
        raise WorkError("interval_days must be a whole number") from exc
    if interval <= 0:
        raise WorkError("interval_days must be at least 1")
    if interval > 3650:
        raise WorkError("interval_days is too large (max 3650)")
    next_due = _parse_date(data.get("next_due_on"))
    if not next_due:
        raise WorkError("next_due_on is required")
    owner_id = data.get("owner_id") or None
    if owner_id:
        _require_person(conn, owner_id)
    asset_id = _clean_active_asset_id(conn, data.get("asset_id"))
    checklist = (
        _clean_checklist(data["checklist"])
        if data.get("checklist") is not None
        else _clean_checklist(type_row["default_checklist"])
    )
    rule_id = new_id("rec")
    conn.execute(
        """
        INSERT INTO recurrence_rules
            (id, type_id, title, subject, details, owner_id, checklist,
             interval_days, next_due_on, asset_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
        """,
        (
            rule_id,
            type_row["id"],
            title,
            (data.get("subject") or "").strip(),
            (data.get("details") or "").strip(),
            owner_id,
            json.dumps(checklist),
            interval,
            next_due,
            asset_id,
        ),
    )
    return _get_rule(conn, rule_id)


def set_rule_active(conn: Any, rule_id: str, active: bool) -> dict[str, Any]:
    cur = conn.execute(
        "UPDATE recurrence_rules SET active = %s WHERE id = %s",
        (bool(active), rule_id),
    )
    if cur.rowcount == 0:
        raise NotFound(f"recurrence rule not found: {rule_id}")
    return _get_rule(conn, rule_id)


def run_recurrence(conn: Any, today: Any = None) -> dict[str, Any]:
    today_date = _parse_date(today) or date.today()
    created: list[dict[str, Any]] = []
    with conn.transaction():
        rules = conn.execute(
            """
            SELECT * FROM recurrence_rules
            WHERE active AND next_due_on <= %s
            ORDER BY next_due_on, id
            FOR UPDATE
            """,
            (today_date,),
        ).fetchall()
        for rule in rules:
            type_row = conn.execute(
                "SELECT * FROM work_types WHERE id = %s", (rule["type_id"],)
            ).fetchone()
            checklist = _clean_checklist(rule["checklist"])
            due = rule["next_due_on"]
            while due <= today_date:
                item_id = _insert_item(
                    conn,
                    type_row=type_row,
                    title=rule["title"],
                    subject=rule["subject"],
                    details=rule["details"],
                    owner_id=rule["owner_id"],
                    due_on=due,
                    priority="normal",
                    checklist=checklist,
                    actor_id=None,
                    actor_label="Schedule",
                    recurrence_id=rule["id"],
                    asset_id=rule["asset_id"],
                    origin=f"recurring rule: {rule['title']}",
                )
                created.append(
                    {
                        "id": item_id,
                        "title": rule["title"],
                        "due_on": due.isoformat(),
                        "recurrence_id": rule["id"],
                    }
                )
                due = due + timedelta(days=rule["interval_days"])
            conn.execute(
                """
                UPDATE recurrence_rules
                SET next_due_on = %s, last_spawned_on = %s
                WHERE id = %s
                """,
                (due, today_date, rule["id"]),
            )
    return {"today": today_date.isoformat(), "created": created}


# ---------------------------------------------------------------------------
# event export (work-data.events v1)

EXPORT_FORMAT = "work-data.events"
EXPORT_VERSION = 1
EXPORT_DEFAULT_LIMIT = 500
EXPORT_MAX_LIMIT = 1000


def _export_ts(value: Any) -> str | None:
    """Render a timestamp as ISO-8601 UTC with a ``Z`` suffix."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value


def _event_detail(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _event_transition(action: str, detail: dict[str, Any]) -> tuple[Any, Any]:
    """Derive ``from``/``to`` states from the action and stored detail."""
    if isinstance(detail.get("from"), str) or isinstance(detail.get("to"), str):
        return detail.get("from"), detail.get("to")
    if action == "created":
        return None, "open"
    return None, None


def _event_provenance(row: Any) -> dict[str, Any] | None:
    if not any(
        row.get(key) is not None
        for key in ("source_product", "source_kind", "source_id")
    ):
        return None
    provenance = {field: row.get(field) for field in HANDOFF_FIELDS}
    provenance["decided_at"] = _export_ts(provenance["decided_at"])
    return provenance


def _export_event(row: Any) -> dict[str, Any]:
    action = row["action"]
    detail = _event_detail(row["detail"])
    from_state, to_state = _event_transition(action, detail)
    due_on = row["due_on"]
    actor_name = row["actor_label"] or row["actor_person_name"] or "System"
    return {
        "id": row["id"],
        "seq": int(row["seq"]),
        "type": f"work.item.{action}",
        "source": "work_data",
        "occurred_at": _export_ts(row["at"]),
        "dedupe_key": f"work_data:{row['id']}",
        "payload": {
            "item_id": row["item_id"],
            "action": action,
            "title": row["title"],
            "type_id": row["type_id"],
            "type_name": row["type_name"],
            "state": row["state"],
            "from": from_state,
            "to": to_state,
            "due_on": due_on.isoformat() if isinstance(due_on, date) else due_on,
            "actor": {
                "user_id": row["actor_user_id"],
                "name": actor_name,
                "person_id": row["actor_id"],
            },
            "actor_label": row["actor_label"],
            "detail": detail,
            "provenance": _event_provenance(row),
        },
    }


def export_events(
    conn: Any,
    company: Any,
    *,
    since_seq: int = 0,
    limit: int = EXPORT_DEFAULT_LIMIT,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    """Build one ``work-data.events`` v1 export document (read-only)."""
    if isinstance(since_seq, bool) or not isinstance(since_seq, int) or since_seq < 0:
        raise WorkError("since_seq must be a non-negative integer")
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= EXPORT_MAX_LIMIT
    ):
        raise WorkError(f"limit must be between 1 and {EXPORT_MAX_LIMIT}")
    where, params = _with_visibility(
        " WHERE e.seq > %s", [since_seq], visibility, alias="i"
    )
    rows = conn.execute(
        """
        SELECT e.id, e.seq, e.item_id, e.at, e.actor_id, e.actor_label,
               e.action, e.detail,
               i.title, i.type_id, wt.name AS type_name, i.state, i.due_on,
               i.source_product, i.source_kind, i.source_id, i.source_title,
               i.decided_by, i.decided_at, i.source_url, i.context_snapshot,
               u.id AS actor_user_id, p.name AS actor_person_name
        FROM item_events e
        JOIN work_items i ON i.id = e.item_id
        LEFT JOIN work_types wt ON wt.id = i.type_id
        LEFT JOIN people p ON p.id = e.actor_id
        LEFT JOIN users u ON u.person_id = e.actor_id
        """
        + where
        + """
        ORDER BY e.seq ASC
        LIMIT %s
        """,
        [*params, limit + 1],
    ).fetchall()
    has_more = len(rows) > limit
    events = [_export_event(row) for row in rows[:limit]]
    last_seq = events[-1]["seq"] if events else since_seq
    name = getattr(company, "name", None) or company["name"]
    slug = getattr(company, "slug", None) or company["slug"]
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "company": {"name": name, "slug": slug},
        "exported_at": _export_ts(_now()),
        "since_seq": since_seq,
        "last_seq": last_seq,
        "has_more": has_more,
        "events": events,
    }


# ---------------------------------------------------------------------------
# configuration export/import (work-data.config v1)

CONFIG_SCHEMA = "work-data.config"
CONFIG_VERSION = 1
CONFIG_MAX_TYPES = 200
CONFIG_MAX_RULES = 500
CONFIG_TOP_KEYS = {
    "schema",
    "version",
    "company",
    "work_types",
    "recurrence_rules",
    "checksum",
}
CONFIG_COMPANY_KEYS = {"name", "slug"}
CONFIG_TYPE_KEYS = {
    "name",
    "description",
    "default_checklist",
    "default_recurrence_days",
    "require_photo",
    "require_signoff",
    "fields",
}
CONFIG_RULE_KEYS = {
    "type_name",
    "title",
    "subject",
    "details",
    "interval_days",
    "checklist",
}


def _config_checksum(body: dict[str, Any]) -> str:
    canonical = json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _config_type_payload(row: Any) -> dict[str, Any]:
    return {
        "name": row["name"],
        "description": row["description"] or "",
        "default_checklist": _clean_checklist(row["default_checklist"]),
        "default_recurrence_days": row["default_recurrence_days"],
        "require_photo": bool(row["require_photo"]),
        "require_signoff": bool(row["require_signoff"]),
        "fields": _clean_fields(row["fields"]),
    }


def _config_rule_payload(row: Any) -> dict[str, Any]:
    return {
        "type_name": row["type_name"],
        "title": row["title"],
        "subject": row["subject"] or "",
        "details": row["details"] or "",
        "interval_days": int(row["interval_days"]),
        "checklist": _clean_checklist(row["checklist"]),
    }


def export_config(conn: Any, company: Any) -> dict[str, Any]:
    """Build one ``work-data.config`` v1 export document (no secrets/ids)."""
    type_rows = conn.execute(
        """
        SELECT name, description, default_checklist, default_recurrence_days,
               require_photo, require_signoff, fields
        FROM work_types
        ORDER BY name, id
        """
    ).fetchall()
    rule_rows = conn.execute(
        """
        SELECT wt.name AS type_name, r.title, r.subject, r.details,
               r.interval_days, r.checklist
        FROM recurrence_rules r
        JOIN work_types wt ON wt.id = r.type_id
        ORDER BY wt.name, r.title, r.id
        """
    ).fetchall()
    name = getattr(company, "name", None) or company["name"]
    slug = getattr(company, "slug", None) or company["slug"]
    body: dict[str, Any] = {
        "schema": CONFIG_SCHEMA,
        "version": CONFIG_VERSION,
        "company": {"name": name, "slug": slug},
        "work_types": [_config_type_payload(row) for row in type_rows],
        "recurrence_rules": [_config_rule_payload(row) for row in rule_rows],
    }
    body["checksum"] = _config_checksum(body)
    return body


def _config_unknown_keys(obj: dict[str, Any], allowed: set[str], label: str) -> None:
    for key in obj:
        if key not in allowed:
            raise WorkError(f"unknown {label} field: {key}")


def _config_text(
    value: Any, label: str, *, required: bool = False, max_len: int = 2000
) -> str:
    if value is None:
        if required:
            raise WorkError(f"{label} is required")
        return ""
    if not isinstance(value, str):
        raise WorkError(f"{label} must be a string")
    text = value.strip()
    if required and not text:
        raise WorkError(f"{label} is required")
    if len(text) > max_len:
        raise WorkError(f"{label} is too long (max {max_len})")
    return text


def _config_bool(value: Any, label: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise WorkError(f"{label} must be a boolean")
    return value


def _config_int(value: Any, label: str, *, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise WorkError(f"{label} must be a whole number")
    if value < low or value > high:
        raise WorkError(f"{label} must be between {low} and {high}")
    return value


def _normalize_config_type(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise WorkError(f"work_types[{index}] must be an object")
    if "name" not in raw:
        raise WorkError(f"work_types[{index}] name is required")
    _config_unknown_keys(raw, CONFIG_TYPE_KEYS, "work type")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise WorkError(f"work_types[{index}] name is required")
    name = name.strip()
    if len(name) > 80:
        raise WorkError("type name is too long (max 80)")
    description = _config_text(raw.get("description"), f"type {name} description")
    checklist = _clean_checklist(raw.get("default_checklist"))
    recurrence_days = raw.get("default_recurrence_days")
    if recurrence_days is not None:
        recurrence_days = _config_int(
            recurrence_days,
            f"type {name} default_recurrence_days",
            low=1,
            high=3650,
        )
    return {
        "name": name,
        "description": description,
        "default_checklist": checklist,
        "default_recurrence_days": recurrence_days,
        "require_photo": _config_bool(
            raw.get("require_photo"), f"type {name} require_photo"
        ),
        "require_signoff": _config_bool(
            raw.get("require_signoff"), f"type {name} require_signoff"
        ),
        "fields": _clean_fields(raw.get("fields")),
    }


def _normalize_config_rule(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise WorkError(f"recurrence_rules[{index}] must be an object")
    _config_unknown_keys(raw, CONFIG_RULE_KEYS, "recurrence rule")
    type_name = _config_text(
        raw.get("type_name"), f"recurrence_rules[{index}] type_name",
        required=True, max_len=80,
    )
    title = _config_text(
        raw.get("title"), f"recurrence_rules[{index}] title",
        required=True, max_len=200,
    )
    if "interval_days" not in raw:
        raise WorkError(f"recurrence_rules[{index}] interval_days is required")
    interval = _config_int(
        raw.get("interval_days"),
        f"recurrence_rules[{index}] interval_days",
        low=1,
        high=3650,
    )
    return {
        "type_name": type_name,
        "title": title,
        "subject": _config_text(
            raw.get("subject"), f"rule {title} subject", max_len=500
        ),
        "details": _config_text(
            raw.get("details"), f"rule {title} details", max_len=2000
        ),
        "interval_days": interval,
        "checklist": _clean_checklist(raw.get("checklist")),
    }


def _validate_config_document(
    conn: Any, document: Any
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate the whole document and return normalized types and rules."""
    if not isinstance(document, dict):
        raise WorkError("config must be a JSON object")
    _config_unknown_keys(document, CONFIG_TOP_KEYS, "config")
    if document.get("schema") != CONFIG_SCHEMA:
        raise WorkError(f"unsupported config schema: {document.get('schema')!r}")
    version = document.get("version")
    if isinstance(version, bool) or version != CONFIG_VERSION:
        raise WorkError(f"unsupported config version: {version!r}")
    if "checksum" in document and not isinstance(document["checksum"], str):
        raise WorkError("checksum must be a string")
    company = document.get("company")
    if not isinstance(company, dict):
        raise WorkError("company must be an object")
    _config_unknown_keys(company, CONFIG_COMPANY_KEYS, "company")
    _config_text(company.get("name"), "company name", required=True, max_len=100)
    _config_text(company.get("slug"), "company slug", required=True, max_len=100)
    raw_types = document.get("work_types")
    if not isinstance(raw_types, list):
        raise WorkError("work_types must be a list")
    if len(raw_types) > CONFIG_MAX_TYPES:
        raise WorkError(f"too many work types (max {CONFIG_MAX_TYPES})")
    types: list[dict[str, Any]] = []
    seen_types: set[str] = set()
    for index, raw in enumerate(raw_types):
        cleaned = _normalize_config_type(raw, index)
        if cleaned["name"] in seen_types:
            raise WorkError(f"duplicate work type name: {cleaned['name']}")
        seen_types.add(cleaned["name"])
        types.append(cleaned)
    raw_rules = document.get("recurrence_rules")
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, list):
        raise WorkError("recurrence_rules must be a list")
    if len(raw_rules) > CONFIG_MAX_RULES:
        raise WorkError(f"too many recurrence rules (max {CONFIG_MAX_RULES})")
    rules: list[dict[str, Any]] = []
    seen_rules: set[tuple[str, str]] = set()
    for index, raw in enumerate(raw_rules):
        cleaned = _normalize_config_rule(raw, index)
        key = (cleaned["type_name"], cleaned["title"])
        if key in seen_rules:
            raise WorkError(
                f"duplicate recurrence rule: {cleaned['type_name']} / {cleaned['title']}"
            )
        seen_rules.add(key)
        rules.append(cleaned)
    known_type_names = set(seen_types)
    for row in conn.execute("SELECT name FROM work_types").fetchall():
        known_type_names.add(row["name"])
    for rule in rules:
        if rule["type_name"] not in known_type_names:
            raise WorkError(
                f"recurrence rule references unknown work type: {rule['type_name']}"
            )
    return {"types": types, "rules": rules}


def import_config(
    conn: Any, document: Any, *, dry_run: bool = False
) -> dict[str, Any]:
    """Preview or apply a ``work-data.config`` v1 import."""
    if not isinstance(dry_run, bool):
        raise WorkError("dry_run must be a boolean")
    parsed = _validate_config_document(conn, document)
    types: list[dict[str, Any]] = parsed["types"]
    rules: list[dict[str, Any]] = parsed["rules"]

    existing_types: dict[str, tuple[str, dict[str, Any]]] = {}
    for row in conn.execute(
        """
        SELECT id, name, description, default_checklist, default_recurrence_days,
               require_photo, require_signoff, fields
        FROM work_types
        ORDER BY id
        """
    ).fetchall():
        existing_types[row["name"]] = (row["id"], _config_type_payload(row))

    counts = {
        "types_create": 0,
        "types_existing": 0,
        "rules_create": 0,
        "rules_existing": 0,
    }
    conflicts: list[dict[str, str]] = []
    type_ids: dict[str, str] = {
        name: entry[0] for name, entry in existing_types.items()
    }
    types_to_create: list[dict[str, Any]] = []
    for entry in types:
        name = entry["name"]
        existing = existing_types.get(name)
        if existing is None:
            counts["types_create"] += 1
            types_to_create.append(entry)
        elif existing[1] == entry:
            counts["types_existing"] += 1
        else:
            conflicts.append(
                {
                    "kind": "work_type",
                    "name": name,
                    "reason": "existing work type differs from config",
                }
            )

    existing_rules: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in conn.execute(
        """
        SELECT wt.name AS type_name, r.title, r.subject, r.details,
               r.interval_days, r.checklist
        FROM recurrence_rules r
        JOIN work_types wt ON wt.id = r.type_id
        ORDER BY r.id
        """
    ).fetchall():
        key = (row["type_name"], row["title"])
        existing_rules.setdefault(key, []).append(_config_rule_payload(row))

    rules_to_create: list[dict[str, Any]] = []
    for entry in rules:
        key = (entry["type_name"], entry["title"])
        matches = existing_rules.get(key)
        if matches:
            if entry in matches:
                counts["rules_existing"] += 1
            else:
                conflicts.append(
                    {
                        "kind": "recurrence_rule",
                        "name": f"{entry['type_name']} / {entry['title']}",
                        "reason": "existing recurrence rule differs from config",
                    }
                )
        else:
            counts["rules_create"] += 1
            rules_to_create.append(entry)

    if dry_run or conflicts:
        result: dict[str, Any] = {
            "ok": not conflicts,
            "dry_run": bool(dry_run),
            "counts": counts,
            "conflicts": conflicts,
        }
        if conflicts and not dry_run:
            labels = ", ".join(item["name"] for item in conflicts)
            raise Conflict(f"config import conflicts with existing data: {labels}")
        return result

    with conn.transaction():
        for entry in types_to_create:
            created = create_type(
                conn,
                name=entry["name"],
                description=entry["description"],
                default_checklist=entry["default_checklist"],
                default_recurrence_days=entry["default_recurrence_days"],
                require_photo=entry["require_photo"],
                require_signoff=entry["require_signoff"],
                fields=entry["fields"],
            )
            type_ids[entry["name"]] = created["id"]
        for entry in rules_to_create:
            create_rule(
                conn,
                {
                    "type_id": type_ids[entry["type_name"]],
                    "title": entry["title"],
                    "subject": entry["subject"],
                    "details": entry["details"],
                    "interval_days": entry["interval_days"],
                    "next_due_on": date.today(),
                    "checklist": entry["checklist"],
                },
            )
    return {"ok": True, "dry_run": False, "counts": counts, "conflicts": []}


# ---------------------------------------------------------------------------
# deterministic read-only query layer


QUERY_DEFAULT_LIMIT = 50
QUERY_MAX_LIMIT = 200

QUERY_SUMMARY_FIELDS = (
    "id",
    "title",
    "type_id",
    "type_name",
    "state",
    "owner_id",
    "owner_name",
    "team_id",
    "team_name",
    "priority",
    "due_on",
    "created_at",
    "started_at",
    "completed_at",
    "completed_by_name",
    "proof_note",
    "recurrence_id",
    "source_product",
    "source_kind",
    "source_id",
    "source_title",
)

_QUERY_EVENT_SELECT = """
SELECT e.id, e.seq, e.item_id, e.at, e.actor_id, e.actor_label,
       e.action, e.detail,
       i.title, i.type_id, wt.name AS type_name, i.state, i.due_on,
       i.source_product, i.source_kind, i.source_id, i.source_title,
       i.decided_by, i.decided_at, i.source_url, i.context_snapshot,
       u.id AS actor_user_id, p.name AS actor_person_name
FROM item_events e
JOIN work_items i ON i.id = e.item_id
LEFT JOIN work_types wt ON wt.id = i.type_id
LEFT JOIN people p ON p.id = e.actor_id
LEFT JOIN users u ON u.person_id = e.actor_id
"""


def _query_opt(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _query_bool(value: Any, name: str) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1"):
        return True
    if text in ("false", "0"):
        return False
    raise WorkError(f"invalid {name}: {value} (expected true or false)")


def _query_int(
    value: Any,
    name: str,
    default: int,
    *,
    min_value: int,
    max_value: int | None = None,
) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise WorkError(f"invalid {name}: {value}")
    try:
        if isinstance(value, int):
            parsed = value
        else:
            text = str(value).strip()
            if not text or not text.lstrip("-").isdigit():
                raise ValueError
            parsed = int(text)
    except (TypeError, ValueError) as exc:
        raise WorkError(f"invalid {name}: {value}") from exc
    if parsed < min_value or (max_value is not None and parsed > max_value):
        if max_value is None:
            raise WorkError(f"{name} must be at least {min_value}")
        raise WorkError(f"{name} must be between {min_value} and {max_value}")
    return parsed


def _query_states(value: Any) -> list[str] | None:
    if value is None:
        return None
    raw_values = value if isinstance(value, (list, tuple)) else [value]
    states: list[str] = []
    for raw in raw_values:
        for part in str(raw).split(","):
            name = part.strip()
            if not name:
                continue
            if name not in STATES:
                raise WorkError(f"invalid state: {name}")
            if name not in states:
                states.append(name)
    return states or None


def _query_summary(row: Any) -> dict[str, Any]:
    return _safe({key: row[key] for key in QUERY_SUMMARY_FIELDS})


def query_items(
    conn: Any,
    *,
    state: Any = None,
    type_id: Any = None,
    owner_id: Any = None,
    team_id: Any = None,
    queue: Any = None,
    due_before: Any = None,
    due_after: Any = None,
    completed_before: Any = None,
    completed_after: Any = None,
    overdue: Any = None,
    blocked: Any = None,
    handoff_source_id: Any = None,
    q: Any = None,
    limit: Any = None,
    offset: Any = None,
    today: Any = None,
    tag: Any = None,
    archived: Any = None,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    """Deterministic AND-filtered read-only item query."""
    states = _query_states(state)
    limit_n = _query_int(
        limit, "limit", QUERY_DEFAULT_LIMIT, min_value=1, max_value=QUERY_MAX_LIMIT
    )
    offset_n = _query_int(offset, "offset", 0, min_value=0)
    overdue_flag = _query_bool(overdue, "overdue")
    blocked_flag = _query_bool(blocked, "blocked")
    archived_flag = _query_bool(archived, "archived")
    due_before_d = _parse_date(due_before)
    due_after_d = _parse_date(due_after)
    completed_before_d = _parse_date(completed_before)
    completed_after_d = _parse_date(completed_after)
    type_filter = _query_opt(type_id)
    owner_filter = _query_opt(owner_id)
    team_filter = _query_opt(team_id)
    queue_filter = _query_opt(queue)
    if queue_filter and queue_filter != "team":
        raise WorkError(f"invalid queue: {queue_filter}")
    handoff_filter = _query_opt(handoff_source_id)
    search = _query_opt(q)
    today_date = _parse_date(today) or date.today()
    if team_filter:
        _require_team(conn, team_filter, require_active=False)

    clauses: list[str] = []
    params: list[Any] = []
    if states:
        clauses.append("wi.state = ANY(%s)")
        params.append(states)
    if type_filter:
        clauses.append("wi.type_id = %s")
        params.append(type_filter)
    if owner_filter:
        clauses.append("wi.owner_id = %s")
        params.append(owner_filter)
    if team_filter:
        clauses.append("wi.team_id = %s")
        params.append(team_filter)
    if queue_filter == "team":
        clauses.append("wi.team_id IS NOT NULL AND wi.owner_id IS NULL")
    if due_after_d:
        clauses.append("wi.due_on >= %s")
        params.append(due_after_d)
    if due_before_d:
        clauses.append("wi.due_on <= %s")
        params.append(due_before_d)
    if completed_after_d:
        clauses.append("wi.completed_at::date >= %s")
        params.append(completed_after_d)
    if completed_before_d:
        clauses.append("wi.completed_at::date <= %s")
        params.append(completed_before_d)
    if overdue_flag is True:
        clauses.append("wi.state = ANY(%s) AND wi.due_on IS NOT NULL AND wi.due_on < %s")
        params.extend([list(OPEN_STATES), today_date])
    elif overdue_flag is False:
        clauses.append(
            "NOT (wi.state = ANY(%s) AND wi.due_on IS NOT NULL AND wi.due_on < %s)"
        )
        params.extend([list(OPEN_STATES), today_date])
    if blocked_flag is True:
        clauses.append("wi.state = 'blocked'")
    elif blocked_flag is False:
        clauses.append("wi.state <> 'blocked'")
    if handoff_filter:
        clauses.append("wi.source_id = %s")
        params.append(handoff_filter)
    if search:
        clauses.append(
            "(wi.title ILIKE %s OR wi.subject ILIKE %s OR wi.details ILIKE %s)"
        )
        pattern = f"%{search}%"
        params.extend([pattern, pattern, pattern])
    for name in _normalize_tag_filter(tag):
        clauses.append(
            "EXISTS (SELECT 1 FROM work_item_tags wit_f "
            "JOIN tags tg_f ON tg_f.id = wit_f.tag_id "
            "WHERE wit_f.item_id = wi.id AND tg_f.name = %s)"
        )
        params.append(name)
    if archived_flag is True:
        clauses.append("wi.archived_at IS NOT NULL")
    else:
        clauses.append("wi.archived_at IS NULL")

    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    where, params = _with_visibility(where, params, visibility)
    total_row = conn.execute(
        "SELECT count(*) AS n FROM work_items wi" + where, params
    ).fetchone()
    total = int(total_row["n"]) if total_row else 0
    rows = conn.execute(
        _ITEM_SELECT
        + where
        + " ORDER BY wi.due_on ASC NULLS LAST, wi.created_at DESC, wi.id ASC"
        + " LIMIT %s OFFSET %s",
        [*params, limit_n, offset_n],
    ).fetchall()
    return {
        "items": [_query_summary(row) for row in rows],
        "total": total,
        "limit": limit_n,
        "offset": offset_n,
    }


def query_item(
    conn: Any,
    item_id: str,
    *,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    """Full item detail with export-shaped events (read-only)."""
    item = get_item(conn, item_id, visibility=visibility)
    rows = conn.execute(
        _QUERY_EVENT_SELECT
        + " WHERE e.item_id = %s ORDER BY e.at DESC, e.seq DESC",
        (item_id,),
    ).fetchall()
    item["events"] = [_safe(_export_event(row)) for row in rows]
    return _safe(item)


def query_events(
    conn: Any,
    company: Any,
    *,
    since_seq: Any = None,
    limit: Any = None,
    visibility: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    """Same ``work-data.events`` v1 document as the export route."""
    since = _query_int(since_seq, "since_seq", 0, min_value=0)
    limit_n = _query_int(
        limit,
        "limit",
        EXPORT_DEFAULT_LIMIT,
        min_value=1,
        max_value=EXPORT_MAX_LIMIT,
    )
    return export_events(
        conn,
        company,
        since_seq=since,
        limit=limit_n,
        visibility=visibility,
    )


# ---------------------------------------------------------------------------
# item comments (separate from item history/export)


COMMENT_BODY_MAX = 2000

_COMMENT_COLUMNS = (
    "id", "item_id", "author_id", "author_label", "body", "created_at",
)


def _comment_dict(row: Any) -> dict[str, Any]:
    return _safe({key: row[key] for key in _COMMENT_COLUMNS})


def _require_item_exists(conn: Any, item_id: str) -> None:
    row = conn.execute(
        "SELECT id FROM work_items WHERE id = %s", (item_id,)
    ).fetchone()
    if not row:
        raise NotFound(f"work item not found: {item_id}")


def list_comments(conn: Any, item_id: str) -> list[dict[str, Any]]:
    _require_item_exists(conn, item_id)
    rows = conn.execute(
        "SELECT " + ", ".join(_COMMENT_COLUMNS) + " FROM item_comments"
        " WHERE item_id = %s ORDER BY created_at ASC, id ASC",
        (item_id,),
    ).fetchall()
    return [_comment_dict(row) for row in rows]


def create_comment(
    conn: Any,
    item_id: str,
    body: Any,
    *,
    author_id: str,
    author_label: str,
) -> dict[str, Any]:
    _require_item_exists(conn, item_id)
    if not isinstance(body, str):
        raise WorkError("comment body must be a string")
    text = body.strip()
    if not text:
        raise WorkError("comment body is required")
    if len(text) > COMMENT_BODY_MAX:
        raise WorkError(f"comment body is too long (max {COMMENT_BODY_MAX})")
    comment_id = new_id("cmt")
    row = conn.execute(
        """
        INSERT INTO item_comments
            (id, item_id, author_id, author_label, body)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, item_id, author_id, author_label, body, created_at
        """,
        (comment_id, item_id, author_id, author_label, text),
    ).fetchone()
    # Optional notification hook (PLANNED §8 comment kind) is not wired in v1.
    return _comment_dict(row)


def delete_comment(
    conn: Any,
    comment_id: str,
    *,
    user_id: str,
    role: str,
    item_id: str | None = None,
) -> None:
    row = conn.execute(
        "SELECT id, item_id, author_id FROM item_comments WHERE id = %s",
        (comment_id,),
    ).fetchone()
    if not row or (item_id is not None and row["item_id"] != item_id):
        raise NotFound(f"comment not found: {comment_id}")
    if row["author_id"] != user_id and role not in ("admin", "manager"):
        raise Forbidden("forbidden")
    conn.execute("DELETE FROM item_comments WHERE id = %s", (comment_id,))
