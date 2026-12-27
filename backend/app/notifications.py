"""Notifications, daily digests, escalations and optional outbound delivery."""

from __future__ import annotations

import json
import logging
import os
import smtplib
import urllib.error
import urllib.request
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlparse

from . import work
from .ids import new_id

logger = logging.getLogger(__name__)

NOTIFICATION_KINDS = (
    "due_soon",
    "overdue",
    "blocked",
    "assigned",
    "comment",
    "digest",
)
DUE_SOON_DAYS = 3
DEFAULT_CONFIG = {
    "overdue_after_days": 3,
    "repeat_every_days": 7,
    "stop_on_done": True,
    "webhook_url": None,
}
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
_EMAIL_TRUE = ("1", "true", "yes", "on")

_NOTIF_COLUMNS = (
    "id", "user_id", "kind", "title", "body", "link", "read_at", "created_at",
)
_CONFIG_COLUMNS = (
    "overdue_after_days", "repeat_every_days", "stop_on_done", "webhook_url",
)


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


# ---------------------------------------------------------------------------
# config and resources


def get_config(conn: Any) -> dict[str, Any]:
    row = conn.execute(
        "SELECT " + ", ".join(_CONFIG_COLUMNS)
        + ", updated_at FROM notification_config WHERE id = 1"
    ).fetchone()
    if not row:
        row = conn.execute(
            """
            INSERT INTO notification_config (id) VALUES (1)
            ON CONFLICT (id) DO UPDATE SET id = EXCLUDED.id
            RETURNING overdue_after_days, repeat_every_days, stop_on_done,
                      webhook_url, updated_at
            """
        ).fetchone()
    return work._safe(dict(row))


def _validate_webhook(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise work.WorkError("webhook_url must be a string or null")
    url = value.strip()
    if not url:
        return None
    if len(url) > 2000:
        raise work.WorkError("webhook_url is too long")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise work.WorkError("webhook_url must be an http(s) URL")
    return url


def update_config(conn: Any, fields: dict[str, Any]) -> dict[str, Any]:
    allowed = set(_CONFIG_COLUMNS)
    unknown = set(fields) - allowed
    if unknown:
        raise work.WorkError(f"unknown config field: {sorted(unknown)[0]}")
    current = get_config(conn)
    updates: dict[str, Any] = {}
    if "overdue_after_days" in fields:
        updates["overdue_after_days"] = _int_param(
            fields["overdue_after_days"], "overdue_after_days", 3,
            min_value=0, max_value=365,
        )
    if "repeat_every_days" in fields:
        updates["repeat_every_days"] = _int_param(
            fields["repeat_every_days"], "repeat_every_days", 7,
            min_value=1, max_value=365,
        )
    if "stop_on_done" in fields:
        if not isinstance(fields["stop_on_done"], bool):
            raise work.WorkError("stop_on_done must be a boolean")
        updates["stop_on_done"] = fields["stop_on_done"]
    if "webhook_url" in fields:
        updates["webhook_url"] = _validate_webhook(fields["webhook_url"])
    if not updates:
        return current
    assignments = ", ".join(f"{key} = %s" for key in updates)
    params = [*updates.values()]
    conn.execute(
        f"UPDATE notification_config SET {assignments}, updated_at = now()"
        " WHERE id = 1",
        params,
    )
    return get_config(conn)


def _smtp_settings() -> dict[str, Any] | None:
    host = os.environ.get("WD_SMTP_HOST", "").strip()
    if not host:
        return None
    raw_port = os.environ.get("WD_SMTP_PORT", "25").strip() or "25"
    try:
        port = int(raw_port)
    except ValueError:
        port = 25
    return {
        "host": host,
        "port": port,
        "user": os.environ.get("WD_SMTP_USER", "").strip() or None,
        "password": os.environ.get("WD_SMTP_PASSWORD") or None,
        "from": os.environ.get("WD_SMTP_FROM", "").strip()
        or os.environ.get("WD_SMTP_USER", "").strip()
        or "work-data@localhost",
        "tls": os.environ.get("WD_SMTP_TLS", "").strip().lower() in _EMAIL_TRUE,
    }


def _webhook_url(config: dict[str, Any]) -> str | None:
    configured = config.get("webhook_url")
    if configured:
        return str(configured)
    env_url = os.environ.get("WD_NOTIFY_WEBHOOK_URL", "").strip()
    return env_url or None


def _webhook_post(url: str, payload: dict[str, Any]) -> bool:
    raw = json.dumps(payload).encode()
    for attempt in range(2):
        req = urllib.request.Request(
            url,
            data=raw,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                response.read(1000)
                return True
        except Exception as exc:  # noqa: BLE001 - best-effort outbound
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            logger.warning(
                "notification webhook attempt %s failed (%s)",
                attempt + 1,
                type(exc).__name__,
            )
    return False


def _send_email(to_addr: str, subject: str, body: str) -> bool:
    settings = _smtp_settings()
    if not settings:
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings["from"]
    message["To"] = to_addr
    message.set_content(body)
    for attempt in range(2):
        try:
            with smtplib.SMTP(
                settings["host"], settings["port"], timeout=5
            ) as client:
                if settings["tls"]:
                    client.starttls()
                if settings["user"]:
                    client.login(settings["user"], settings["password"] or "")
                client.send_message(message)
            return True
        except Exception as exc:  # noqa: BLE001 - best-effort outbound
            logger.warning(
                "notification email attempt %s failed (%s)",
                attempt + 1,
                type(exc).__name__,
            )
    return False


# ---------------------------------------------------------------------------
# inbox API


def _notif_dict(row: Any) -> dict[str, Any]:
    return work._safe({key: row[key] for key in _NOTIF_COLUMNS})


def list_notifications(
    conn: Any, user_id: str, *, limit: Any = None, offset: Any = None
) -> dict[str, Any]:
    limit_n = _int_param(
        limit, "limit", DEFAULT_LIST_LIMIT,
        min_value=1, max_value=MAX_LIST_LIMIT,
    )
    offset_n = _int_param(
        offset, "offset", 0, min_value=0, max_value=None
    )
    total = conn.execute(
        "SELECT count(*) AS n FROM notifications WHERE user_id = %s", (user_id,)
    ).fetchone()["n"]
    unread = conn.execute(
        "SELECT count(*) AS n FROM notifications"
        " WHERE user_id = %s AND read_at IS NULL",
        (user_id,),
    ).fetchone()["n"]
    rows = conn.execute(
        "SELECT " + ", ".join(_NOTIF_COLUMNS) + " FROM notifications"
        " WHERE user_id = %s"
        " ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (user_id, limit_n, offset_n),
    ).fetchall()
    return {
        "notifications": [_notif_dict(row) for row in rows],
        "unread": int(unread),
        "unread_count": int(unread),
        "total": int(total),
        "limit": limit_n,
        "offset": offset_n,
    }


def mark_read(conn: Any, user_id: str, notification_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT " + ", ".join(_NOTIF_COLUMNS) + " FROM notifications"
        " WHERE id = %s AND user_id = %s",
        (notification_id, user_id),
    ).fetchone()
    if not row:
        raise work.NotFound(f"notification not found: {notification_id}")
    if row["read_at"] is None:
        row = conn.execute(
            "UPDATE notifications SET read_at = now()"
            " WHERE id = %s AND user_id = %s"
            " RETURNING " + ", ".join(_NOTIF_COLUMNS),
            (notification_id, user_id),
        ).fetchone()
    return {"notification": _notif_dict(row)}


def mark_all_read(conn: Any, user_id: str) -> dict[str, Any]:
    rows = conn.execute(
        "UPDATE notifications SET read_at = now()"
        " WHERE user_id = %s AND read_at IS NULL RETURNING id",
        (user_id,),
    ).fetchall()
    return {"updated": len(rows), "unread": 0, "unread_count": 0}


# ---------------------------------------------------------------------------
# digest builder and escalations


def _recipient_maps(conn: Any) -> tuple[dict, dict, dict, list[dict]]:
    users_by_person: dict[str, list[dict]] = {}
    for row in conn.execute(
        "SELECT id, email, person_id FROM users"
        " WHERE active = TRUE AND person_id IS NOT NULL"
    ).fetchall():
        users_by_person.setdefault(row["person_id"], []).append(
            {"id": row["id"], "email": row["email"]}
        )
    users_by_team: dict[str, list[dict]] = {}
    for row in conn.execute(
        """
        SELECT u.id, u.email, p.team_id
        FROM users u JOIN people p ON p.id = u.person_id
        WHERE u.active = TRUE AND p.active = TRUE AND p.team_id IS NOT NULL
        """
    ).fetchall():
        users_by_team.setdefault(row["team_id"], []).append(
            {"id": row["id"], "email": row["email"]}
        )
    team_leads: dict[str, list[dict]] = {}
    for row in conn.execute(
        """
        SELECT t.id AS team_id, t.lead_id, lp.active AS lead_active
        FROM teams t LEFT JOIN people lp ON lp.id = t.lead_id
        WHERE t.active = TRUE
        """
    ).fetchall():
        if row["lead_id"] and row["lead_active"]:
            leads = users_by_person.get(row["lead_id"], [])
            if leads:
                team_leads[row["team_id"]] = leads
    admins = [
        {"id": row["id"], "email": row["email"]}
        for row in conn.execute(
            "SELECT id, email FROM users"
            " WHERE role = 'admin' AND active = TRUE ORDER BY email"
        ).fetchall()
    ]
    return users_by_person, users_by_team, team_leads, admins


def _insert_notification(
    conn: Any,
    *,
    user_id: str,
    kind: str,
    title: str,
    body: str,
    link: str,
    dedupe_key: str,
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        INSERT INTO notifications
            (id, user_id, kind, title, body, link, dedupe_key)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id, dedupe_key) DO NOTHING
        RETURNING id, user_id, kind, title, body, link, read_at, created_at
        """,
        (new_id("ntf"), user_id, kind, title, body, link, dedupe_key),
    ).fetchone()
    return _notif_dict(row) if row else None


def _item_recipients(
    item: Any,
    users_by_person: dict,
    users_by_team: dict,
    team_leads: dict,
) -> tuple[dict[str, dict], set[str]]:
    owner_users = users_by_person.get(item["owner_id"], []) if item["owner_id"] else []
    recipients: dict[str, dict] = {}
    owner_ids = {user["id"] for user in owner_users}
    for user in owner_users:
        recipients[user["id"]] = user
    team_id = item["team_id"]
    if team_id:
        for user in team_leads.get(team_id, []):
            recipients[user["id"]] = user
        if not item["owner_id"]:
            for user in users_by_team.get(team_id, []):
                recipients[user["id"]] = user
    return recipients, owner_ids


def _digest_rows(conn: Any, today: date) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, title, state, due_on, owner_id, team_id, blocked_reason
        FROM work_items
        WHERE state = ANY(%s)
        ORDER BY due_on ASC NULLS LAST, id ASC
        """,
        (list(work.OPEN_STATES),),
    ).fetchall()
    return [dict(row) for row in rows]


def _outbound(
    conn: Any,
    config: dict[str, Any],
    created: list[tuple[dict[str, Any], str]],
    *,
    email_prefs: dict[str, dict[str, Any]] | None = None,
    emails: dict[str, str] | None = None,
) -> dict[str, int]:
    webhook_url = _webhook_url(config)
    emails = emails or {}
    prefs = email_prefs or {}
    webhook_sent = 0
    emails_sent = 0
    seen_webhooks: set[tuple[str, str]] = set()
    for notification, item_id in created:
        kind = notification["kind"]
        if webhook_url and kind in ("assigned", "overdue"):
            key = (item_id, kind)
            if key not in seen_webhooks:
                seen_webhooks.add(key)
                payload = {
                    "event": kind,
                    "item_id": item_id,
                    "notification": notification,
                    "created_at": notification["created_at"],
                }
                if _webhook_post(webhook_url, payload):
                    webhook_sent += 1
        user_id = notification["user_id"]
        pref = prefs.get(user_id, {})
        address = emails.get(user_id)
        if pref.get("email_enabled") and address:
            body = notification["body"]
            if notification["link"]:
                body = f"{body}\n\n{notification['link']}"
            if _send_email(address, notification["title"], body):
                emails_sent += 1
    return {"webhook_sent": webhook_sent, "emails_sent": emails_sent}


def run_digest(conn: Any, today: Any = None) -> dict[str, Any]:
    today_date = work._parse_date(today) or date.today()
    day = today_date.isoformat()
    config = get_config(conn)
    users_by_person, users_by_team, team_leads, admins = _recipient_maps(conn)
    created: list[tuple[dict[str, Any], str]] = []

    for item in _digest_rows(conn, today_date):
        recipients, owner_ids = _item_recipients(
            item, users_by_person, users_by_team, team_leads
        )
        if not recipients:
            continue
        link = f"#/work/{item['id']}"
        due = item["due_on"]
        kinds: list[tuple[str, str, str]] = []
        if item["state"] == "blocked":
            kinds.append(
                (
                    "blocked",
                    f"Blocked: {item['title']}",
                    item["blocked_reason"] or "Item is blocked",
                )
            )
        if due is not None:
            if due < today_date:
                kinds.append(
                    (
                        "overdue",
                        f"Overdue: {item['title']}",
                        f"Due {due.isoformat()} ({item['state']})",
                    )
                )
            elif due <= today_date + timedelta(days=DUE_SOON_DAYS):
                kinds.append(
                    (
                        "due_soon",
                        f"Due soon: {item['title']}",
                        f"Due {due.isoformat()}",
                    )
                )
        for user_id in recipients:
            for kind, title, body in kinds:
                note = _insert_notification(
                    conn,
                    user_id=user_id,
                    kind=kind,
                    title=title,
                    body=body,
                    link=link,
                    dedupe_key=f"{kind}:{item['id']}:{day}",
                )
                if note:
                    created.append((note, item["id"]))
        for user_id in owner_ids:
            note = _insert_notification(
                conn,
                user_id=user_id,
                kind="assigned",
                title=f"Assigned: {item['title']}",
                body=f"Assigned work item in state {item['state']}",
                link=link,
                dedupe_key=f"assigned:{item['id']}:{day}",
            )
            if note:
                created.append((note, item["id"]))

    # Escalations: overdue beyond threshold go to team lead (fallback admin).
    escalation_count = 0
    overdue_sql = (
        "SELECT id, title, state, due_on, team_id FROM work_items"
        " WHERE due_on IS NOT NULL AND due_on < %s"
    )
    overdue_params: list[Any] = [today_date]
    if config["stop_on_done"]:
        overdue_sql += " AND state = ANY(%s)"
        overdue_params.append(list(work.OPEN_STATES))
    overdue_sql += " ORDER BY due_on ASC, id ASC"
    for item in conn.execute(overdue_sql, overdue_params).fetchall():
        days_overdue = (today_date - item["due_on"]).days
        if days_overdue < config["overdue_after_days"]:
            continue
        recipients = (
            team_leads.get(item["team_id"], []) if item["team_id"] else []
        ) or admins
        if not recipients:
            continue
        state_row = conn.execute(
            "SELECT last_notified_on FROM notification_escalations"
            " WHERE item_id = %s AND rule = 'overdue_after_days'",
            (item["id"],),
        ).fetchone()
        if state_row and (
            today_date - state_row["last_notified_on"]
        ).days < config["repeat_every_days"]:
            continue
        inserted_any = False
        for user in recipients:
            note = _insert_notification(
                conn,
                user_id=user["id"],
                kind="overdue",
                title=f"Escalation: {item['title']}",
                body=f"Overdue by {days_overdue} day(s)",
                link=f"#/work/{item['id']}",
                dedupe_key=f"escalation:{item['id']}:{day}",
            )
            if note:
                created.append((note, item["id"]))
                inserted_any = True
        if inserted_any:
            escalation_count += 1
            conn.execute(
                """
                INSERT INTO notification_escalations
                    (item_id, rule, last_notified_on, notify_count)
                VALUES (%s, 'overdue_after_days', %s, 1)
                ON CONFLICT (item_id, rule) DO UPDATE SET
                    last_notified_on = EXCLUDED.last_notified_on,
                    notify_count = notification_escalations.notify_count + 1
                """,
                (item["id"], today_date),
            )

    prefs = {
        row["user_id"]: dict(row)
        for row in conn.execute(
            "SELECT user_id, email_enabled, digest_enabled"
            " FROM notification_prefs"
        ).fetchall()
    }
    emails = {
        row["id"]: row["email"]
        for row in conn.execute(
            "SELECT id, email FROM users WHERE active = TRUE"
        ).fetchall()
    }
    outbound = _outbound(conn, config, created, email_prefs=prefs, emails=emails)
    return {
        "today": day,
        "created": len(created),
        "escalations": escalation_count,
        **outbound,
    }


def notify_completed(conn: Any, item: dict[str, Any]) -> bool:
    """Best-effort generic webhook for a completed item (optional outbound)."""
    config = get_config(conn)
    url = _webhook_url(config)
    if not url:
        return False
    payload = {
        "event": "completed",
        "item_id": item.get("id"),
        "item": {
            "id": item.get("id"),
            "title": item.get("title"),
            "state": item.get("state"),
            "completed_at": item.get("completed_at"),
        },
        "created_at": datetime.now(UTC).isoformat(),
    }
    return _webhook_post(url, payload)
