"""Migration runner behavior: applying twice is safe and runs each file once."""

from __future__ import annotations

import tempfile
from pathlib import Path

from backend.app import db

from .support import DBTestCase


class MigrationTests(DBTestCase):
    def drop_schema(self) -> None:
        self.conn.execute(
            """
            DROP TABLE IF EXISTS attachments, sessions, users, item_events,
                                 item_comments, checklist_steps, work_items,
                                 recurrence_rules, work_types, people, teams,
                                 context_items, notifications, notification_prefs,
                                 notification_config, notification_escalations,
                                 audit_log, assets, saved_views, work_item_tags,
                                 tags, schema_migrations
            CASCADE
            """
        )

    def test_apply_migrations_twice_is_idempotent(self) -> None:
        self.drop_schema()

        first = db.apply_migrations(self.conn)
        self.assertEqual(
            first,
            [
                "0001_init",
                "0002_identity",
                "0003_attachments",
                "0005_fields",
                "0006_handoff",
                "0007_impersonation",
                "0008_teams",
                "0009_people_title_null",
                "0010_manager_role",
                "0011_context",
                "0012_multi_user_person",
                "0013_comments",
                "0014_notifications",
                "0015_split",
                "0016_audit",
                "0017_signoff",
                "0018_assets",
                "0019_tags_views",
                "0020_archive",
            ],
        )

        second = db.apply_migrations(self.conn)
        self.assertEqual(second, [])

        rows = self.conn.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        self.assertEqual(
            [row["version"] for row in rows],
            [
                "0001_init",
                "0002_identity",
                "0003_attachments",
                "0005_fields",
                "0006_handoff",
                "0007_impersonation",
                "0008_teams",
                "0009_people_title_null",
                "0010_manager_role",
                "0011_context",
                "0012_multi_user_person",
                "0013_comments",
                "0014_notifications",
                "0015_split",
                "0016_audit",
                "0017_signoff",
                "0018_assets",
                "0019_tags_views",
                "0020_archive",
            ],
        )

        tables = {
            row["tablename"]
            for row in self.conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            ).fetchall()
        }
        self.assertTrue(
            {
                "people",
                "teams",
                "work_types",
                "work_items",
                "checklist_steps",
                "recurrence_rules",
                "item_events",
                "users",
                "sessions",
                "attachments",
                "context_items",
                "item_comments",
                "notifications",
                "notification_config",
                "notification_prefs",
                "notification_escalations",
                "audit_log",
                "assets",
                "saved_views",
                "work_item_tags",
                "tags",
                "schema_migrations",
            }
            <= tables
        )

    def reset_to_real_schema(self) -> None:
        self.drop_everything()
        db.apply_migrations(self.conn)

    def drop_everything(self) -> None:
        self.conn.execute("DROP TABLE IF EXISTS alpha, beta, gamma CASCADE")
        self.drop_schema()

    def test_only_pending_migrations_run_in_order(self) -> None:
        self.addCleanup(self.reset_to_real_schema)
        self.drop_everything()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "0001_first.sql").write_text(
                "CREATE TABLE alpha (id TEXT PRIMARY KEY);", encoding="utf-8"
            )
            (folder / "0002_second.sql").write_text(
                "CREATE TABLE beta (id TEXT PRIMARY KEY);", encoding="utf-8"
            )

            first = db.apply_migrations(self.conn, folder)
            self.assertEqual(first, ["0001_first", "0002_second"])

            # A new migration appears later: only it runs.
            (folder / "0003_third.sql").write_text(
                "CREATE TABLE gamma (id TEXT PRIMARY KEY);", encoding="utf-8"
            )
            second = db.apply_migrations(self.conn, folder)
            self.assertEqual(second, ["0003_third"])

            versions = [
                row["version"]
                for row in self.conn.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                ).fetchall()
            ]
            self.assertEqual(versions, ["0001_first", "0002_second", "0003_third"])

        # Leave the real schema applied for whatever runs next.
        self.reset_to_real_schema()
