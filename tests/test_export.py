"""Read-only event export (work-data.events v1), service token and CLI script."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.config import CompanyConfig, load_config
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = {
    "source_product": "company_integration",
    "source_kind": "decision",
    "source_id": "dec_export_1",
    "source_title": "Service the boiler before winter",
    "decided_by": "User 1",
    "decided_at": "2026-12-26T10:00:00+00:00",
    "source_url": "https://example.com/decisions/dec_export_1",
    "context_snapshot": "Decided in the monthly meeting; boiler is overdue.",
}
DOC_KEYS = {
    "format",
    "version",
    "company",
    "exported_at",
    "since_seq",
    "last_seq",
    "has_more",
    "events",
}
EVENT_KEYS = {"id", "seq", "type", "source", "occurred_at", "dedupe_key", "payload"}
PAYLOAD_KEYS = {
    "item_id",
    "action",
    "title",
    "type_id",
    "type_name",
    "state",
    "from",
    "to",
    "due_on",
    "actor",
    "actor_label",
    "detail",
    "provenance",
}


class ExportQueryTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.person = self.add_person("user1", "User 1", "Site Manager")
        self.admin = self.add_user(
            "admin", role="admin", name="Admin", person_id=self.person
        )
        self.type = self.add_type("Inspection")
        self.config = load_config()

    def make_handoff(self) -> dict:
        return work.create_item(
            self.conn,
            {
                "type_id": self.type["id"],
                "title": "Boiler service",
                "owner_id": self.person,
                "due_on": date(2026, 12, 31),
                "handoff": HANDOFF,
                "actor_id": self.person,
                "actor_label": "User 1",
            },
        )

    def test_document_and_event_shape_provenance_and_transitions(self) -> None:
        item = self.make_handoff()
        work.update_item(self.conn, item["id"], {"details": "More detail"})
        work.transition(
            self.conn,
            item["id"],
            "start",
            actor_id=self.person,
            actor_label="User 1",
        )
        work.transition(
            self.conn,
            item["id"],
            "complete",
            actor_id=self.person,
            actor_label="User 1",
            proof_note="pressure checked",
        )
        work.create_item(
            self.conn,
            {"type_id": self.type["id"], "title": "Manual task"},
        )

        doc = work.export_events(self.conn, self.config, since_seq=0, limit=500)
        self.assertEqual(set(doc), DOC_KEYS)
        self.assertEqual(doc["format"], "work-data.events")
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["company"], {"name": "Company", "slug": "company"})
        self.assertTrue(doc["exported_at"].endswith("Z"))
        self.assertEqual(doc["since_seq"], 0)
        self.assertFalse(doc["has_more"])
        events = doc["events"]
        self.assertEqual(len(events), 5)
        seqs = [e["seq"] for e in events]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(doc["last_seq"], seqs[-1])

        for event in events:
            self.assertEqual(set(event), EVENT_KEYS)
            self.assertEqual(set(event["payload"]), PAYLOAD_KEYS)
            self.assertEqual(event["source"], "work_data")
            self.assertEqual(event["dedupe_key"], f"work_data:{event['id']}")
            self.assertTrue(event["occurred_at"].endswith("Z"))
            self.assertEqual(event["type"], f"work.item.{event['payload']['action']}")
            self.assertEqual(
                set(event["payload"]["actor"]), {"user_id", "name", "person_id"}
            )

        created, updated, started, completed, manual = events
        payload = created["payload"]
        self.assertEqual(payload["item_id"], item["id"])
        self.assertEqual(payload["action"], "created")
        self.assertEqual(payload["title"], "Boiler service")
        self.assertEqual(payload["type_id"], self.type["id"])
        self.assertEqual(payload["type_name"], "Inspection")
        self.assertEqual(payload["state"], "done")
        self.assertIsNone(payload["from"])
        self.assertEqual(payload["to"], "open")
        self.assertEqual(payload["due_on"], "2026-12-31")
        self.assertEqual(
            payload["actor"],
            {"user_id": self.admin["id"], "name": "User 1", "person_id": self.person},
        )
        self.assertEqual(payload["actor_label"], "User 1")
        self.assertEqual(
            payload["provenance"],
            {**HANDOFF, "decided_at": "2026-12-26T10:00:00Z"},
        )

        self.assertEqual(updated["payload"]["action"], "updated")
        self.assertIsNone(updated["payload"]["from"])
        self.assertIsNone(updated["payload"]["to"])
        self.assertEqual(
            updated["payload"]["provenance"],
            {**HANDOFF, "decided_at": "2026-12-26T10:00:00Z"},
        )
        self.assertIn("changes", updated["payload"]["detail"])

        self.assertEqual(started["type"], "work.item.started")
        self.assertEqual(started["payload"]["from"], "open")
        self.assertEqual(started["payload"]["to"], "in_progress")
        self.assertEqual(completed["type"], "work.item.completed")
        self.assertEqual(completed["payload"]["state"], "done")
        self.assertEqual(completed["payload"]["from"], "in_progress")
        self.assertEqual(completed["payload"]["to"], "done")
        self.assertEqual(completed["payload"]["detail"]["proof_note"], "pressure checked")

        self.assertIsNone(manual["payload"]["provenance"])
        self.assertEqual(manual["payload"]["actor"]["user_id"], None)
        self.assertEqual(manual["payload"]["actor_label"], "System")

    def test_cursor_pagination_and_idempotency(self) -> None:
        for n in range(4):
            self.make_item(self.type["id"], f"Item {n}")
        full = work.export_events(self.conn, self.config, since_seq=0, limit=1000)
        self.assertEqual(len(full["events"]), 4)

        seen: list[int] = []
        cursor = 0
        pages = 0
        while True:
            page = work.export_events(
                self.conn, self.config, since_seq=cursor, limit=2
            )
            pages += 1
            self.assertEqual(page["since_seq"], cursor)
            seen.extend(e["seq"] for e in page["events"])
            cursor = page["last_seq"]
            if page["has_more"]:
                self.assertTrue(page["events"])
            else:
                break
        self.assertEqual(seen, [e["seq"] for e in full["events"]])
        self.assertEqual(pages, 2)
        self.assertEqual(cursor, full["last_seq"])

        again = work.export_events(self.conn, self.config, since_seq=cursor, limit=2)
        self.assertEqual(again["events"], [])
        self.assertEqual(again["since_seq"], cursor)
        self.assertEqual(again["last_seq"], cursor)
        self.assertFalse(again["has_more"])

        repeat = work.export_events(self.conn, self.config, since_seq=0, limit=2)
        self.assertEqual(
            [e["id"] for e in repeat["events"]],
            [e["id"] for e in full["events"][:2]],
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM item_events").fetchone()["n"],
            4,
        )

    def test_validation_errors(self) -> None:
        for kwargs in (
            {"since_seq": -1, "limit": 10},
            {"since_seq": 0, "limit": 0},
            {"since_seq": 0, "limit": 1001},
        ):
            with self.assertRaises(work.WorkError):
                work.export_events(self.conn, self.config, **kwargs)

    def test_excludes_credentials_emails_and_attachment_bytes(self) -> None:
        item = self.make_handoff()
        with tempfile.TemporaryDirectory() as tmp:
            png = (
                b"\x89PNG\r\n\x1a\n"
                b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
                b"\x00\x00\x00\nIDAT\x08\xd7c\x00\x00\x00\x02\x00\x01"
                b"\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            with mock.patch.dict(os.environ, {"ATTACHMENTS_DIR": tmp}):
                work.add_attachment(
                    self.conn,
                    item["id"],
                    filename="proof.png",
                    mime="image/png",
                    data=png,
                    caption="Boiler plate",
                    uploaded_by=self.admin["id"],
                )
        doc = work.export_events(self.conn, self.config, since_seq=0, limit=100)
        blob = json.dumps(doc)
        for forbidden in (
            "@example.com",
            "password",
            "password_hash",
            "stored_name",
            "secret-token",
        ):
            self.assertNotIn(forbidden, blob)
        added = [e for e in doc["events"] if e["payload"]["action"] == "attachment_added"]
        self.assertEqual(len(added), 1)
        detail = added[0]["payload"]["detail"]
        self.assertEqual(detail["filename"], "proof.png")
        self.assertEqual(detail["mime"], "image/png")
        self.assertEqual(detail["size_bytes"], len(png))
        self.assertNotIn("data", detail)
        self.assertEqual(added[0]["type"], "work.item.attachment_added")


class ExportApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.person = self.add_person("user1", "User 1", "Site Manager")
        self.admin = self.add_user(
            "admin", role="admin", name="Admin", person_id=self.person
        )
        self.member = self.add_user("member", role="member", name="Member")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.type = self.add_type("Inspection")
        self.config = CompanyConfig(
            name="Company", slug="company", config_version=1, export_token="conf-token"
        )
        self.client = TestClient(
            create_app(config=self.config, database_url=TEST_DATABASE_URL)
        )
        work.create_item(
            self.conn,
            {
                "type_id": self.type["id"],
                "title": "Export me",
                "handoff": HANDOFF,
                "actor_id": self.person,
                "actor_label": "User 1",
            },
        )

    def test_admin_session_exports_and_validates_params(self) -> None:
        self.login(self.client, self.admin)
        r = self.client.get("/api/export/events")
        self.assertEqual(r.status_code, 200, r.text)
        doc = r.json()
        self.assertEqual(set(doc), DOC_KEYS)
        self.assertEqual(len(doc["events"]), 1)
        self.assertEqual(doc["events"][0]["type"], "work.item.created")
        self.assertEqual(
            doc["events"][0]["payload"]["provenance"],
            {**HANDOFF, "decided_at": "2026-12-26T10:00:00Z"},
        )

        self.assertEqual(
            self.client.get("/api/export/events", params={"limit": 0}).status_code, 400
        )
        self.assertEqual(
            self.client.get("/api/export/events", params={"limit": 1001}).status_code,
            400,
        )
        self.assertEqual(
            self.client.get("/api/export/events", params={"since_seq": -1}).status_code,
            400,
        )

    def test_member_viewer_and_anonymous_are_rejected(self) -> None:
        self.assertEqual(self.client.get("/api/export/events").status_code, 401)
        for user in (self.member, self.viewer):
            self.login(self.client, user)
            r = self.client.get("/api/export/events")
            self.assertEqual(r.status_code, 403)

    def test_service_token_works_only_on_export(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WD_EXPORT_TOKEN", None)
            headers = {"Authorization": "Bearer conf-token"}
            r = self.client.get("/api/export/events", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            for event in r.json()["events"]:
                self.assertEqual(event["source"], "work_data")
            self.assertEqual(
                r.json()["events"][0]["payload"]["actor"]["user_id"], self.admin["id"]
            )

            wrong = {"Authorization": "Bearer wrong"}
            self.assertEqual(
                self.client.get("/api/export/events", headers=wrong).status_code, 401
            )
            self.assertEqual(
                self.client.get(
                    "/api/export/events", headers={"Authorization": "Basic conf-token"}
                ).status_code,
                401,
            )
            # The token never grants ordinary API, auth, admin or file routes.
            scope = {
                "/api/items",
                "/api/auth/me",
                "/api/admin/users",
                "/api/config",
                "/api/overview",
                "/api/people",
            }
            for path in sorted(scope):
                self.assertEqual(
                    self.client.get(path, headers=headers).status_code,
                    401,
                    path,
                )
            self.assertEqual(
                self.client.post(
                    "/api/items",
                    headers=headers,
                    json={"type_id": self.type["id"], "title": "nope"},
                ).status_code,
                401,
            )
            self.assertNotIn("conf-token", r.text)

    def test_token_cookie_is_not_a_session(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WD_EXPORT_TOKEN", None)
            self.client.cookies.set("wd_session", "conf-token")
            self.assertEqual(
                self.client.get(
                    "/api/export/events",
                    headers={"Authorization": "Bearer conf-token"},
                ).status_code,
                200,
            )
            self.assertEqual(
                self.client.get(
                    "/api/export/events",
                    headers={"Authorization": "Bearer conf-token"},
                    cookies={"wd_session": "conf-token"},
                ).status_code,
                200,
            )
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
            self.assertEqual(self.client.get("/api/export/events").status_code, 401)

    def test_unset_token_returns_401_while_admin_still_works(self) -> None:
        client = TestClient(
            create_app(
                config=CompanyConfig(
                    name="Company", slug="company", config_version=1, export_token=None
                ),
                database_url=TEST_DATABASE_URL,
            )
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WD_EXPORT_TOKEN", None)
            r = client.get(
                "/api/export/events", headers={"Authorization": "Bearer conf-token"}
            )
            self.assertEqual(r.status_code, 401)
        self.login(client, self.admin)
        self.assertEqual(client.get("/api/export/events").status_code, 200)

    def test_env_token_wins_over_config(self) -> None:
        with mock.patch.dict(os.environ, {"WD_EXPORT_TOKEN": "env-token"}, clear=False):
            env_headers = {"Authorization": "Bearer env-token"}
            conf_headers = {"Authorization": "Bearer conf-token"}
            self.assertEqual(
                self.client.get("/api/export/events", headers=env_headers).status_code,
                200,
            )
            self.assertEqual(
                self.client.get("/api/export/events", headers=conf_headers).status_code,
                401,
            )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WD_EXPORT_TOKEN", None)
            self.assertEqual(
                self.client.get("/api/export/events", headers=conf_headers).status_code,
                200,
            )

    def test_token_only_covers_get_export_routes(self) -> None:
        headers = {"Authorization": "Bearer conf-token"}
        self.assertEqual(
            self.client.post(
                "/api/export/events",
                headers=headers,
                json={},
            ).status_code,
            401,
        )
        self.client.cookies.set("wd_session", "conf-token")
        self.assertEqual(self.client.get("/api/items").status_code, 401)


class ExportScriptTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.person = self.add_person("user1", "User 1", "Site Manager")
        self.admin = self.add_user(
            "admin", role="admin", name="Admin", person_id=self.person
        )
        self.type = self.add_type("Inspection")
        work.create_item(
            self.conn,
            {
                "type_id": self.type["id"],
                "title": "Script item",
                "handoff": HANDOFF,
                "actor_id": self.person,
                "actor_label": "User 1",
            },
        )

    def _run(self, args: list[str], *, cwd: Path) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["DATABASE_URL"] = TEST_DATABASE_URL
        env.pop("WD_EXPORT_TOKEN", None)
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "export_events.py"), *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_script_writes_same_document_and_is_idempotent(self) -> None:
        expected = work.export_events(
            self.conn, load_config(), since_seq=0, limit=500
        )
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out = base / "nested" / "events.json"
            first = self._run(["--since-seq", "0", "--out", str(out)], cwd=base)
            self.assertEqual(first.returncode, 0, first.stderr)
            doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(set(doc), DOC_KEYS)
            self.assertEqual(doc["events"], expected["events"])
            self.assertEqual(doc["last_seq"], expected["last_seq"])
            self.assertEqual(doc["has_more"], False)
            self.assertTrue(doc["exported_at"].endswith("Z"))

            second = self._run(["--since-seq", "0", "--out", str(out)], cwd=base)
            self.assertEqual(second.returncode, 0, second.stderr)
            again = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(again["events"], doc["events"])

            default = self._run(["--since-seq", "0"], cwd=base)
            self.assertEqual(default.returncode, 0, default.stderr)
            default_path = base / "data" / "exports" / "events.json"
            self.assertTrue(default_path.exists())
            self.assertEqual(
                json.loads(default_path.read_text(encoding="utf-8"))["events"],
                expected["events"],
            )

            empty = self._run(
                ["--since-seq", str(expected["last_seq"]), "--out", str(out)],
                cwd=base,
            )
            self.assertEqual(empty.returncode, 0, empty.stderr)
            empty_doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(empty_doc["events"], [])
            self.assertFalse(empty_doc["has_more"])

            bad = self._run(["--limit", "0", "--out", str(out)], cwd=base)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("error:", bad.stderr)


if __name__ == "__main__":
    unittest.main()
