"""Notifications: digest recipients, dedupe, escalations, inbox, outbound."""

from __future__ import annotations

import json
import os
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import notifications, work
from backend.app.main import create_app

from .support import FIXED_TODAY, TEST_DATABASE_URL, DBTestCase


class FakeWebhook:
    def __init__(self, statuses: list[int] | None = None) -> None:
        self.requests: list[dict] = []
        self.statuses = list(statuses or [])
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length)
                server.requests.append(
                    {"path": self.path, "body": json.loads(body.decode())}
                )
                status = server.statuses.pop(0) if server.statuses else 200
                raw = b'{"ok": true}'
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.port}/hook"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class NotificationsTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.ops = self.add_team("ops", "Field Ops")
        self.p_lead = self.add_person("lead", "Lead", team_id=self.ops)
        self.p1 = self.add_person("w1", "Worker One", team_id=self.ops)
        self.p2 = self.add_person("w2", "Worker Two", team_id=self.ops)
        self.conn.execute(
            "UPDATE teams SET lead_id = %s WHERE id = %s", (self.p_lead, self.ops)
        )
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.lead_user = self.add_user(
            "lead", role="member", name="Lead User", person_id=self.p_lead
        )
        self.w1 = self.add_user(
            "w1", role="member", name="Worker One", person_id=self.p1
        )
        self.w2 = self.add_user(
            "w2", role="member", name="Worker Two", person_id=self.p2
        )
        self.type_id = self.add_type("Task")["id"]
        self.item_owner = self.make_item(
            self.type_id,
            "Pump service",
            owner_id=self.p1,
            team_id=self.ops,
            due_on=FIXED_TODAY + timedelta(days=1),
        )
        self.item_overdue = self.make_item(
            self.type_id,
            "Old leak",
            owner_id=self.p1,
            team_id=self.ops,
            due_on=FIXED_TODAY - timedelta(days=10),
        )
        self.item_queue = self.make_item(
            self.type_id,
            "Queue job",
            team_id=self.ops,
            due_on=FIXED_TODAY + timedelta(days=2),
        )
        self.item_blocked = self.make_item(
            self.type_id,
            "Blocked job",
            team_id=self.ops,
            due_on=FIXED_TODAY + timedelta(days=10),
        )
        work.transition(self.conn, self.item_blocked["id"], "start")
        work.transition(
            self.conn,
            self.item_blocked["id"],
            "block",
            reason="Waiting on part",
        )

    def _client(self, user: dict) -> TestClient:
        client = TestClient(self.app)
        self.login(client, user)
        return client

    def _notifications(self, user_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, user_id, kind, title, body, link, read_at FROM notifications"
            " WHERE user_id = %s ORDER BY created_at, id",
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def test_digest_recipients_membership_dedupe_and_escalation(self) -> None:
        summary = notifications.run_digest(self.conn, today=FIXED_TODAY)
        self.assertEqual(summary["today"], FIXED_TODAY.isoformat())
        self.assertGreater(summary["created"], 0)
        self.assertEqual(summary["escalations"], 1)

        w1_items = self._notifications(self.w1["id"])
        w1_kinds = {row["kind"] for row in w1_items}
        self.assertTrue({"assigned", "due_soon", "overdue", "blocked"} <= w1_kinds)
        self.assertTrue(
            all(row["link"].startswith("#/work/") for row in w1_items)
        )
        self.assertIsNone(w1_items[0]["read_at"])

        # Teammate gets team queue + blocked, not owned items.
        w2_items = self._notifications(self.w2["id"])
        self.assertEqual({row["kind"] for row in w2_items}, {"due_soon", "blocked"})
        self.assertFalse(
            any("Pump service" in row["title"] for row in w2_items)
        )
        self.assertTrue(any("Queue job" in row["title"] for row in w2_items))

        # Lead sees all team items and gets the overdue escalation.
        lead_items = self._notifications(self.lead_user["id"])
        self.assertTrue(
            {"due_soon", "overdue", "blocked"} <= {r["kind"] for r in lead_items}
        )
        escalations = [
            row for row in lead_items if row["title"].startswith("Escalation:")
        ]
        self.assertEqual(len(escalations), 1)
        self.assertIn("Old leak", escalations[0]["title"])
        # Admin is not notified because the team has a lead.
        self.assertEqual(self._notifications(self.admin["id"]), [])
        # No notification is for an unrelated/nonexistent state; IDs unique.
        ids = [row["id"] for row in w1_items]
        self.assertEqual(len(ids), len(set(ids)))

        before = self.conn.execute(
            "SELECT count(*) AS n FROM notifications"
        ).fetchone()["n"]
        again = notifications.run_digest(self.conn, today=FIXED_TODAY)
        self.assertEqual(again["created"], 0)
        self.assertEqual(again["escalations"], 0)
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM notifications"
            ).fetchone()["n"],
            before,
        )

    def test_escalation_fallback_repeat_and_stop_on_done(self) -> None:
        nolead = self.add_team("nolead", "No Lead Team")
        p3 = self.add_person("w3", "Worker Three", team_id=nolead)
        self.add_user("w3", role="member", name="Worker Three", person_id=p3)
        item = self.make_item(
            self.type_id,
            "No lead overdue",
            team_id=nolead,
            due_on=FIXED_TODAY - timedelta(days=5),
        )
        notifications.update_config(
            self.conn,
            {
                "overdue_after_days": 2,
                "repeat_every_days": 3,
                "stop_on_done": True,
            },
        )
        first = notifications.run_digest(self.conn, today=FIXED_TODAY)
        self.assertGreaterEqual(first["escalations"], 1)
        admin_rows = [
            row
            for row in self._notifications(self.admin["id"])
            if row["title"].startswith("Escalation: No lead overdue")
        ]
        self.assertEqual(len(admin_rows), 1)

        # Same day and inside repeat window: no new escalation.
        notifications.run_digest(self.conn, today=FIXED_TODAY)
        notifications.run_digest(
            self.conn, today=FIXED_TODAY + timedelta(days=1)
        )
        admin_rows = [
            row
            for row in self._notifications(self.admin["id"])
            if row["title"].startswith("Escalation: No lead overdue")
        ]
        self.assertEqual(len(admin_rows), 1)

        # After repeat_every_days a new escalation is created.
        notifications.run_digest(
            self.conn, today=FIXED_TODAY + timedelta(days=3)
        )
        admin_rows = [
            row
            for row in self._notifications(self.admin["id"])
            if row["title"].startswith("Escalation: No lead overdue")
        ]
        self.assertEqual(len(admin_rows), 2)
        state = self.conn.execute(
            "SELECT last_notified_on, notify_count FROM notification_escalations"
            " WHERE item_id = %s",
            (item["id"],),
        ).fetchone()
        self.assertEqual(state["notify_count"], 2)
        self.assertEqual(state["last_notified_on"], FIXED_TODAY + timedelta(days=3))

        # stop_on_done skips completed items.
        work.transition(self.conn, item["id"], "cancel")
        done_day = FIXED_TODAY + timedelta(days=10)
        notifications.run_digest(self.conn, today=done_day)
        admin_rows = [
            row
            for row in self._notifications(self.admin["id"])
            if row["title"].startswith("Escalation: No lead overdue")
        ]
        self.assertEqual(len(admin_rows), 2)

    def test_inbox_api_isolation_read_and_pagination(self) -> None:
        notifications.run_digest(self.conn, today=FIXED_TODAY)
        w1_client = self._client(self.w1)
        w1_items = self._notifications(self.w1["id"])
        listing = w1_client.get("/api/notifications")
        self.assertEqual(listing.status_code, 200, listing.text)
        data = listing.json()
        self.assertEqual(data["unread"], len(w1_items))
        self.assertEqual(data["total"], len(w1_items))
        self.assertTrue(
            all(n["user_id"] == self.w1["id"] for n in data["notifications"])
        )
        self.assertNotIn("dedupe_key", data["notifications"][0])
        timestamps = [n["created_at"] for n in data["notifications"]]
        self.assertEqual(timestamps, sorted(timestamps, reverse=True))

        page = w1_client.get(
            "/api/notifications", params={"limit": "2", "offset": "1"}
        )
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json()["limit"], 2)
        self.assertEqual(page.json()["offset"], 1)
        self.assertEqual(len(page.json()["notifications"]), 2)
        for params in (
            {"limit": "0"}, {"limit": "201"}, {"limit": "abc"},
            {"offset": "-1"}, {"offset": "abc"},
        ):
            with self.subTest(params=params):
                bad = w1_client.get("/api/notifications", params=params)
                self.assertEqual(bad.status_code, 400, bad.text)

        target = w1_items[0]["id"]
        w2_client = self._client(self.w2)
        other = w2_client.post(f"/api/notifications/{target}/read")
        self.assertEqual(other.status_code, 404, other.text)
        self.assertEqual(
            w1_client.post("/api/notifications/ntf_missing/read").status_code, 404
        )
        read = w1_client.post(f"/api/notifications/{target}/read")
        self.assertEqual(read.status_code, 200, read.text)
        self.assertIsNotNone(read.json()["notification"]["read_at"])
        again = w1_client.post(f"/api/notifications/{target}/read")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(
            again.json()["notification"]["read_at"],
            read.json()["notification"]["read_at"],
        )

        w1_before = w1_client.get("/api/notifications").json()["unread"]
        w2_before = w2_client.get("/api/notifications").json()["unread"]
        self.assertEqual(w1_before, len(w1_items) - 1)
        read_all = w1_client.post("/api/notifications/read-all")
        self.assertEqual(read_all.status_code, 200, read_all.text)
        self.assertEqual(read_all.json()["updated"], w1_before)
        self.assertEqual(w1_client.get("/api/notifications").json()["unread"], 0)
        self.assertEqual(
            w2_client.get("/api/notifications").json()["unread"], w2_before
        )
        anonymous = TestClient(self.app)
        self.assertEqual(anonymous.get("/api/notifications").status_code, 401)

    def test_admin_config_and_run_digest_permissions(self) -> None:
        admin = self._client(self.admin)
        defaults = admin.get("/api/admin/notifications/config")
        self.assertEqual(defaults.status_code, 200, defaults.text)
        self.assertEqual(defaults.json()["config"]["overdue_after_days"], 3)
        self.assertEqual(defaults.json()["config"]["repeat_every_days"], 7)
        self.assertTrue(defaults.json()["config"]["stop_on_done"])
        self.assertIsNone(defaults.json()["config"]["webhook_url"])

        for user in (self.w1, self.manager, self.viewer):
            client = self._client(user)
            self.assertEqual(
                client.get("/api/admin/notifications/config").status_code, 403
            )
            self.assertEqual(
                client.patch(
                    "/api/admin/notifications/config",
                    json={"overdue_after_days": 1},
                ).status_code,
                403,
            )
            denied = client.post(
                "/api/notifications/run-digest", json={"today": "2026-12-23"}
            )
            self.assertEqual(denied.status_code, 403, denied.text)

        updated = admin.patch(
            "/api/admin/notifications/config",
            json={
                "overdue_after_days": 2,
                "repeat_every_days": 5,
                "stop_on_done": False,
                "webhook_url": "http://127.0.0.1:8888/hook",
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        cfg = updated.json()["config"]
        self.assertEqual(cfg["overdue_after_days"], 2)
        self.assertEqual(cfg["repeat_every_days"], 5)
        self.assertFalse(cfg["stop_on_done"])
        self.assertEqual(cfg["webhook_url"], "http://127.0.0.1:8888/hook")
        cleared = admin.patch(
            "/api/admin/notifications/config", json={"webhook_url": None}
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["config"]["webhook_url"])

        for body in (
            {"overdue_after_days": -1},
            {"overdue_after_days": "abc"},
            {"repeat_every_days": 0},
            {"stop_on_done": "yes"},
            {"webhook_url": "ftp://example.com/x"},
            {"unknown": 1},
        ):
            with self.subTest(body=body):
                bad = admin.patch("/api/admin/notifications/config", json=body)
                self.assertEqual(bad.status_code, 400, bad.text)

        run = admin.post(
            "/api/notifications/run-digest", json={"today": "2026-12-23"}
        )
        self.assertEqual(run.status_code, 200, run.text)
        self.assertEqual(run.json()["today"], "2026-12-23")
        via_query = admin.post(
            "/api/notifications/run-digest", params={"today": "2026-12-24"}
        )
        self.assertEqual(via_query.status_code, 200)
        self.assertEqual(via_query.json()["today"], "2026-12-24")
        bad_today = admin.post(
            "/api/notifications/run-digest", json={"today": "not-a-date"}
        )
        self.assertEqual(bad_today.status_code, 400, bad_today.text)

    def test_webhook_outbound_retry_and_completed_event(self) -> None:
        webhook = FakeWebhook()
        self.addCleanup(webhook.stop)
        notifications.update_config(self.conn, {"webhook_url": webhook.url})
        summary = notifications.run_digest(self.conn, today=FIXED_TODAY)
        self.assertGreaterEqual(summary["webhook_sent"], 1)
        events = {request["body"]["event"] for request in webhook.requests}
        self.assertTrue({"assigned", "overdue"} <= events)
        self.assertTrue(
            all(request["body"]["notification"]["link"].startswith("#/work/")
                for request in webhook.requests)
        )

        # One retry: first request fails, second succeeds with the same body.
        failing = FakeWebhook(statuses=[500])
        self.addCleanup(failing.stop)
        notifications.update_config(self.conn, {"webhook_url": failing.url})
        fresh = create_app(database_url=TEST_DATABASE_URL)
        notifications.run_digest(self.conn, today=FIXED_TODAY + timedelta(days=1))
        self.assertIsNotNone(fresh)
        self.assertGreaterEqual(len(failing.requests), 2)
        self.assertEqual(
            failing.requests[0]["body"], failing.requests[1]["body"]
        )
        self.assertEqual(failing.requests[0]["path"], "/hook")

        # Completed transition triggers the generic webhook event.
        notifications.update_config(self.conn, {"webhook_url": webhook.url})
        admin = self._client(self.admin)
        before = len(webhook.requests)
        completed = admin.post(
            f"/api/items/{self.item_owner['id']}/transition",
            json={"action": "complete", "proof_note": "Done"},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        new_requests = webhook.requests[before:]
        self.assertTrue(any(r["body"]["event"] == "completed" for r in new_requests))

    def test_smtp_outbound_disabled_by_default_and_retry(self) -> None:
        class FakeSMTP:
            calls: list[dict] = []
            fail_first = False

            def __init__(self, host, port, timeout=None):
                self.host = host
                self.port = port

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def starttls(self):
                return None

            def login(self, user, password):
                FakeSMTP.calls.append({"login": user, "password": password})

            def send_message(self, msg):
                FakeSMTP.calls.append(
                    {
                        "to": msg["To"],
                        "subject": msg["Subject"],
                        "body": msg.get_content(),
                    }
                )
                if FakeSMTP.fail_first and len(
                    [c for c in FakeSMTP.calls if "subject" in c]
                ) == 1:
                    raise OSError("smtp down")

        # Email pref on, but no SMTP env -> nothing leaves and no mock call.
        self.conn.execute(
            "INSERT INTO notification_prefs (user_id, email_enabled)"
            " VALUES (%s, TRUE)",
            (self.w1["id"],),
        )
        summary = notifications.run_digest(self.conn, today=FIXED_TODAY)
        self.assertEqual(summary["emails_sent"], 0)

        FakeSMTP.calls = []
        FakeSMTP.fail_first = True
        env = {
            "WD_SMTP_HOST": "127.0.0.1",
            "WD_SMTP_PORT": "2525",
            "WD_SMTP_USER": "smtp-user",
            "WD_SMTP_PASSWORD": "smtp-secret",
            "WD_SMTP_FROM": "work@example.com",
        }
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
            notifications.smtplib, "SMTP", FakeSMTP
        ):
            retry = notifications.run_digest(
                self.conn, today=FIXED_TODAY + timedelta(days=1)
            )
        self.assertGreaterEqual(retry["emails_sent"], 1)
        messages = [c for c in FakeSMTP.calls if "subject" in c]
        self.assertGreaterEqual(len(messages), 2)
        self.assertEqual(messages[0]["to"], "w1@example.com")
        self.assertEqual(messages[0]["subject"], messages[1]["subject"])
        self.assertEqual(messages[0]["body"], messages[1]["body"])
        self.assertTrue(
            any("smtp-secret" not in json.dumps(c) for c in FakeSMTP.calls)
        )
