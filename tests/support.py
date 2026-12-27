"""Shared helpers for the Work Data test suite.

Tests run against the dedicated PostgreSQL test database
(``TEST_DATABASE_URL``, default ``work_data_test`` on localhost:5433). Each
test starts from the applied schema and empty tables, and leaves the tables
empty again after itself.
"""

from __future__ import annotations

import os
import unittest
from datetime import UTC, date, datetime
from typing import Any

from backend.app import auth, db, work

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://work:work@localhost:5433/work_data_test",
)

# Child tables first so a plain TRUNCATE without CASCADE also works.
TABLES = (
    "work_item_tags",
    "saved_views",
    "tags",
    "attachments",
    "notifications",
    "notification_prefs",
    "notification_config",
    "notification_escalations",
    "audit_log",
    "assets",
    "sessions",
    "users",
    "item_events",
    "item_comments",
    "checklist_steps",
    "work_items",
    "recurrence_rules",
    "work_types",
    "people",
    "teams",
    "context_items",
)

FIXED_TODAY = date(2026, 12, 23)
DEFAULT_PASSWORD = "test-password-123"


def connect() -> Any:
    """Connect to the test database, or skip when PostgreSQL is unavailable."""
    try:
        conn = db.connect(TEST_DATABASE_URL)
    except Exception as exc:  # noqa: BLE001 - skip instead of failing without a DB
        raise unittest.SkipTest(f"test database unavailable: {exc}") from exc
    return conn


def at(day: date, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


class DBTestCase(unittest.TestCase):
    """Base test case: clean test database, migrations applied, fixtures."""

    conn: Any

    def setUp(self) -> None:
        self.conn = connect()
        self.addCleanup(self.conn.close)
        db.apply_migrations(self.conn)
        self.truncate()

    def truncate(self) -> None:
        self.conn.execute(
            "TRUNCATE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE"
        )

    # -- fixtures ---------------------------------------------------------

    def add_person(
        self,
        key: str,
        name: str | None = None,
        title: str = "",
        email: str | None = None,
        active: bool = True,
        team_id: str | None = None,
    ) -> str:
        person_id = f"per_{key}"
        self.conn.execute(
            """
            INSERT INTO people (id, name, title, email, active, team_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                person_id,
                name or key.title(),
                title,
                email or f"{key}@example.com",
                active,
                team_id,
            ),
        )
        return person_id

    def add_team(
        self,
        key: str,
        name: str | None = None,
        lead_id: str | None = None,
        active: bool = True,
    ) -> str:
        team_id = f"tm_{key}"
        self.conn.execute(
            """
            INSERT INTO teams (id, name, lead_id, active)
            VALUES (%s, %s, %s, %s)
            """,
            (team_id, name or key.title(), lead_id, active),
        )
        return team_id

    def add_asset(
        self,
        key: str,
        name: str | None = None,
        *,
        kind: str | None = None,
        parent_id: str | None = None,
        active: bool = True,
    ) -> str:
        asset = work.create_asset(
            self.conn,
            {
                "name": name or key,
                "kind": kind,
                "parent_id": parent_id,
                "active": active,
            },
        )
        return asset["id"]

    def add_user(
        self,
        key: str,
        role: str = "admin",
        *,
        name: str | None = None,
        email: str | None = None,
        password: str = DEFAULT_PASSWORD,
        person_id: str | None = None,
        active: bool = True,
        is_tester: bool = False,
    ) -> dict[str, Any]:
        email = (email or f"{key}@example.com").strip().lower()
        name = name or key.title()
        user_id = f"usr_{key}"
        self.conn.execute(
            """
            INSERT INTO users
                (id, email, name, password_hash, role, active, person_id,
                 is_tester)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                user_id,
                email,
                name,
                auth.hash_password(password),
                role,
                active,
                person_id,
                is_tester,
            ),
        )
        return {
            "id": user_id,
            "email": email,
            "name": name,
            "role": role,
            "person_id": person_id,
            "active": active,
            "is_tester": is_tester,
            "password": password,
        }

    def login(self, client: Any, user: dict[str, Any]) -> Any:
        """Sign a TestClient in via the real login route."""
        response = client.post(
            "/api/auth/login",
            json={"email": user["email"], "password": user["password"]},
        )
        if response.status_code != 200:
            raise AssertionError(f"login failed: {response.status_code} {response.text}")
        return client

    def add_type(
        self,
        name: str = "Task",
        *,
        description: str = "",
        default_checklist: list[str] | None = None,
        default_recurrence_days: int | None = None,
        require_photo: bool = False,
        require_signoff: bool = False,
        fields: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return work.create_type(
            self.conn,
            name=name,
            description=description,
            default_checklist=default_checklist or [],
            default_recurrence_days=default_recurrence_days,
            require_photo=require_photo,
            require_signoff=require_signoff,
            fields=fields,
        )

    def make_item(
        self, type_id: str, title: str = "Test item", **fields: Any
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"type_id": type_id, "title": title}
        data.update(fields)
        return work.create_item(self.conn, data)

    def mark_done_at(
        self, item_id: str, completed_at: datetime, *, by: str | None = None
    ) -> None:
        """Fixture: place a finished item's completion timestamp at a fixed time."""
        self.conn.execute(
            "UPDATE work_items SET completed_at = %s, completed_by = %s WHERE id = %s",
            (completed_at, by, item_id),
        )
