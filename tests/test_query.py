"""Deterministic read-only query layer: items, detail, events, service auth."""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import UTC, date, datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.config import CompanyConfig
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

HANDOFF = {
    "source_product": "company_integration",
    "source_kind": "decision",
    "source_id": "dec_query_1",
    "source_title": "Service the boiler before winter",
    "decided_by": "User 1",
    "decided_at": "2026-12-26T10:00:00+00:00",
    "source_url": "https://example.com/decisions/dec_query_1",
    "context_snapshot": "Decided in the monthly meeting.",
}
EVENT_KEYS = {"id", "seq", "type", "source", "occurred_at", "dedupe_key", "payload"}
SUMMARY_KEYS = {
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
}
TOKEN = "conf-token"


class QueryApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.today = date.today()
        self.task = self.add_type(
            "Task",
            default_checklist=["Step A", "Step B"],
            fields=[{"key": "pressure", "label": "Pressure", "kind": "number"}],
        )
        self.inspection = self.add_type("Inspection")
        self.alice = self.add_person("alice", "Alice")
        self.bob = self.add_person("bob", "Bob")
        self.ops = self.add_team("ops", "Field Ops")
        self.office = self.add_team("office", "Office")
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.member = self.add_user(
            "member", role="member", name="Member", person_id=self.alice
        )
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        config = CompanyConfig(
            name="Company", slug="company", config_version=1, export_token=TOKEN
        )
        self.tmp = tempfile.mkdtemp(prefix="work-data-query-att-")
        self._old_attachments_dir = os.environ.get("ATTACHMENTS_DIR")
        os.environ["ATTACHMENTS_DIR"] = self.tmp
        self.app = create_app(config=config, database_url=TEST_DATABASE_URL)
        self.client = TestClient(self.app)
        self._build()

    def tearDown(self) -> None:
        if self._old_attachments_dir is None:
            os.environ.pop("ATTACHMENTS_DIR", None)
        else:
            os.environ["ATTACHMENTS_DIR"] = self._old_attachments_dir
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def _build(self) -> None:
        day = self.today
        self.a = self.make_item(
            self.task["id"],
            "Alpha pump",
            subject="Bay 2",
            details="urgent drip",
            owner_id=self.alice,
            team_id=self.ops,
            priority="high",
            due_on=day + timedelta(days=1),
            field_values={"pressure": 3},
            handoff=HANDOFF,
        )
        self.b = self.make_item(
            self.inspection["id"],
            "Beta inspect",
            owner_id=self.bob,
            team_id=self.office,
            due_on=day - timedelta(days=1),
        )
        work.transition(self.conn, self.b["id"], "start")
        self.c = self.make_item(
            self.task["id"],
            "Gamma blocked",
            team_id=self.ops,
            due_on=day - timedelta(days=1),
        )
        work.transition(self.conn, self.c["id"], "start")
        work.transition(self.conn, self.c["id"], "block", reason="Waiting on parts")
        self.d = self.make_item(
            self.task["id"],
            "Delta done",
            owner_id=self.alice,
            due_on=day - timedelta(days=2),
            checklist=[],
        )
        work.transition(self.conn, self.d["id"], "complete", proof_note="Done")
        self.mark_done_at(
            self.d["id"],
            datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
            by=self.alice,
        )
        self.e = self.make_item(
            self.inspection["id"],
            "Epsilon cancelled",
            owner_id=self.bob,
            due_on=day + timedelta(days=5),
        )
        work.transition(self.conn, self.e["id"], "cancel", reason="Duplicate")
        self.f = self.make_item(
            self.task["id"],
            "Zeta no due",
            owner_id=self.alice,
            team_id=self.ops,
            handoff={**HANDOFF, "source_id": "dec_query_2"},
        )

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {TOKEN}"}

    def _list(self, **params):
        response = self.client.get("/api/query/items", params=params, headers=self._auth())
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _login(self, user) -> None:
        self.client = TestClient(self.app)
        self.login(self.client, user)

    # -- auth ---------------------------------------------------------------

    def test_service_token_and_admin_session_auth_scope(self) -> None:
        self.assertEqual(self.client.get("/api/query/items").status_code, 401)
        self.assertEqual(
            self.client.get(
                "/api/query/items", headers={"Authorization": "Bearer wrong"}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                "/api/query/events", headers={"Authorization": "Bearer wrong"}
            ).status_code,
            401,
        )
        for path in (
            "/api/query/items",
            f"/api/query/items/{self.a['id']}",
            "/api/query/events",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    self.client.get(path, headers=self._auth()).status_code, 200
                )
        # The read-only token never grants ordinary API routes.
        for path in ("/api/items", "/api/auth/me", "/api/admin/people"):
            with self.subTest(token_scope=path):
                response = self.client.get(path, headers=self._auth())
                self.assertEqual(response.status_code, 401, response.text)

        for user in (self.member, self.viewer):
            self._login(user)
            for path in (
                "/api/query/items",
                f"/api/query/items/{self.a['id']}",
                "/api/query/events",
            ):
                with self.subTest(role=user["role"], path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200, response.text)

        self._login(self.admin)
        self.assertEqual(self.client.get("/api/query/items").status_code, 200)
        self.assertEqual(self.client.get("/api/query/events").status_code, 200)

    def test_env_export_token_overrides_config_on_query(self) -> None:
        with mock.patch.dict(os.environ, {"WD_EXPORT_TOKEN": "env-token"}, clear=False):
            self.client = TestClient(self.app)
            env_headers = {"Authorization": "Bearer env-token"}
            self.assertEqual(
                self.client.get("/api/query/items", headers=env_headers).status_code, 200
            )
            self.assertEqual(
                self.client.get("/api/query/items", headers=self._auth()).status_code,
                401,
            )
        os.environ.pop("WD_EXPORT_TOKEN", None)

    # -- filters ------------------------------------------------------------

    def test_filters_and_summary_shape(self) -> None:
        day = self.today
        result = self._list()
        self.assertEqual(
            set(result), {"items", "total", "limit", "offset"}
        )
        self.assertEqual(result["total"], 6)
        self.assertEqual(result["limit"], 50)
        self.assertEqual(result["offset"], 0)
        self.assertEqual(set(result["items"][0]), SUMMARY_KEYS)
        by_id = {item["id"]: item for item in result["items"]}
        self.assertEqual(by_id[self.a["id"]]["source_product"], "company_integration")
        self.assertTrue(
            all(
                item["source_product"] == "company_integration"
                for item in result["items"]
                if item["id"] in {self.a["id"], self.f["id"]}
            )
        )
        self.assertTrue(
            all(
                item["source_product"] is None
                for item in result["items"]
                if item["id"] not in {self.a["id"], self.f["id"]}
            )
        )

        self.assertEqual(
            {i["id"] for i in self._list(state="open")["items"]},
            {self.a["id"], self.f["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(state="open,in_progress")["items"]},
            {self.a["id"], self.f["id"], self.b["id"]},
        )
        repeated = self.client.get(
            "/api/query/items",
            params=[("state", "open"), ("state", "blocked")],
            headers=self._auth(),
        )
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(
            {i["id"] for i in repeated.json()["items"]},
            {self.a["id"], self.f["id"], self.c["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(type=self.task["id"])["items"]},
            {self.a["id"], self.c["id"], self.d["id"], self.f["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(type_id=self.inspection["id"])["items"]},
            {self.b["id"], self.e["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(owner=self.alice)["items"]},
            {self.a["id"], self.d["id"], self.f["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(owner_id=self.bob)["items"]},
            {self.b["id"], self.e["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(team=self.ops)["items"]},
            {self.a["id"], self.c["id"], self.f["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(team_id=self.office)["items"]},
            {self.b["id"]},
        )
        queue = self._list(queue="team")
        self.assertEqual([i["id"] for i in queue["items"]], [self.c["id"]])
        self.assertEqual(queue["total"], 1)
        queue_ops = self._list(team=self.ops, queue="team")
        self.assertEqual([i["id"] for i in queue_ops["items"]], [self.c["id"]])
        self.assertEqual(queue_ops["total"], 1)
        self.assertEqual(self._list(team=self.office, queue="team")["total"], 0)
        self.assertEqual(
            {
                i["id"]
                for i in self._list(
                    due_before=(day - timedelta(days=1)).isoformat()
                )["items"]
            },
            {self.b["id"], self.c["id"], self.d["id"]},
        )
        self.assertEqual(
            {
                i["id"]
                for i in self._list(
                    due_after=(day + timedelta(days=1)).isoformat()
                )["items"]
            },
            {self.a["id"], self.e["id"]},
        )
        self.assertEqual(
            {
                i["id"]
                for i in self._list(
                    due_after=(day - timedelta(days=1)).isoformat(),
                    due_before=(day - timedelta(days=1)).isoformat(),
                )["items"]
            },
            {self.b["id"], self.c["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(completed_before="2026-12-20")["items"]},
            {self.d["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(completed_after="2026-12-20")["items"]},
            {self.d["id"]},
        )
        self.assertEqual(self._list(completed_after="2026-12-21")["total"], 0)
        self.assertEqual(
            {i["id"] for i in self._list(overdue="true")["items"]},
            {self.b["id"], self.c["id"]},
        )
        self.assertEqual(self._list(overdue="true")["total"], 2)
        self.assertEqual(
            {i["id"] for i in self._list(overdue="false")["items"]},
            {self.a["id"], self.d["id"], self.e["id"], self.f["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(blocked="true")["items"]},
            {self.c["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(blocked="false")["items"]},
            {self.a["id"], self.b["id"], self.d["id"], self.e["id"], self.f["id"]},
        )
        self.assertEqual(
            {i["id"] for i in self._list(handoff_source_id="dec_query_1")["items"]},
            {self.a["id"]},
        )
        self.assertEqual(self._list(handoff_source_id="missing")["total"], 0)
        self.assertEqual(
            {i["id"] for i in self._list(q="urgent")["items"]}, {self.a["id"]}
        )
        self.assertEqual(
            {i["id"] for i in self._list(q="Gamma")["items"]}, {self.c["id"]}
        )
        self.assertEqual(
            {i["id"] for i in self._list(q="Bay 2")["items"]}, {self.a["id"]}
        )
        combined = self._list(state="open", team=self.ops, overdue="false")
        self.assertEqual(
            {i["id"] for i in combined["items"]}, {self.a["id"], self.f["id"]}
        )

    def test_pagination_order_and_limits(self) -> None:
        first = self._list(limit="2", offset="0")
        second = self._list(limit="2", offset="2")
        third = self._list(limit="2", offset="4")
        self.assertEqual([first["limit"], first["offset"], first["total"]], [2, 0, 6])
        self.assertEqual(len(first["items"]), 2)
        self.assertEqual(len(second["items"]), 2)
        self.assertEqual(len(third["items"]), 2)
        ids = [i["id"] for page in (first, second, third) for i in page["items"]]
        self.assertEqual(len(set(ids)), 6)
        self.assertEqual(ids[0], self.d["id"])
        self.assertIn(ids[1], {self.b["id"], self.c["id"]})
        due_values = [i["due_on"] for i in self._list()["items"]]
        self.assertIsNone(due_values[-1])
        non_null = due_values[:-1]
        self.assertEqual(non_null, sorted(non_null))
        self.assertEqual(self._list(limit="200")["limit"], 200)
        full_ids = [i["id"] for i in self._list()["items"]]
        self.assertEqual(ids, full_ids)
        self.assertEqual([i["id"] for i in self._list()["items"]], full_ids)

    def test_invalid_params_return_400(self) -> None:
        bad_cases = [
            {"state": "bogus"},
            {"state": "open,bogus"},
            {"due_before": "not-a-date"},
            {"due_after": "2026-13-40"},
            {"completed_before": "nope"},
            {"completed_after": "nope"},
            {"overdue": "maybe"},
            {"blocked": "maybe"},
            {"team": "tm_missing"},
            {"queue": "bogus"},
            {"limit": "0"},
            {"limit": "201"},
            {"limit": "abc"},
            {"limit": ""},
            {"offset": "-1"},
            {"offset": "abc"},
            {"offset": ""},
        ]
        for params in bad_cases:
            with self.subTest(params=params):
                response = self.client.get(
                    "/api/query/items", params=params, headers=self._auth()
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertIn("detail", response.json())
        repeated_bad = self.client.get(
            "/api/query/items",
            params=[("state", "open"), ("state", "bogus")],
            headers=self._auth(),
        )
        self.assertEqual(repeated_bad.status_code, 400)
        for params in (
            {"since_seq": "-1"},
            {"since_seq": "abc"},
            {"limit": "0"},
            {"limit": "1001"},
            {"limit": "abc"},
        ):
            with self.subTest(events=params):
                response = self.client.get(
                    "/api/query/events", params=params, headers=self._auth()
                )
                self.assertEqual(response.status_code, 400, response.text)

    # -- detail and events --------------------------------------------------

    def test_item_detail_export_events_fields_steps_and_attachments(self) -> None:
        self._login(self.admin)
        uploaded = self.client.post(
            f"/api/items/{self.a['id']}/attachments",
            files={
                "file": (
                    "proof.png",
                    b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,
                    "image/png",
                )
            },
        )
        self.assertEqual(uploaded.status_code, 201, uploaded.text)

        response = self.client.get(
            f"/api/query/items/{self.a['id']}", headers=self._auth()
        )
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()
        self.assertEqual(item["id"], self.a["id"])
        self.assertEqual(item["state"], "open")
        self.assertEqual(item["type_name"], "Task")
        self.assertEqual(item["owner_name"], "Alice")
        self.assertEqual(item["team_name"], "Field Ops")
        self.assertEqual(item["priority"], "high")
        self.assertEqual(item["source_product"], "company_integration")
        self.assertEqual(item["source_kind"], "decision")
        self.assertEqual(item["source_id"], "dec_query_1")
        self.assertEqual(item["source_title"], HANDOFF["source_title"])
        self.assertEqual(item["decided_by"], "User 1")
        self.assertEqual(item["source_url"], HANDOFF["source_url"])
        self.assertEqual(
            item["context_snapshot"], HANDOFF["context_snapshot"]
        )
        self.assertEqual([s["label"] for s in item["steps"]], ["Step A", "Step B"])
        self.assertEqual(len(item["steps"]), 2)
        field = next(f for f in item["fields"] if f["key"] == "pressure")
        self.assertEqual(field["value"], 3)
        self.assertEqual(len(item["attachments"]), 1)
        attachment = item["attachments"][0]
        self.assertEqual(
            set(attachment),
            {
                "id",
                "filename",
                "mime",
                "size_bytes",
                "caption",
                "step_id",
                "uploaded_by_name",
                "created_at",
            },
        )
        self.assertEqual(attachment["filename"], "proof.png")
        self.assertEqual(attachment["mime"], "image/png")
        self.assertEqual(len(item["events"]), 2)
        for event in item["events"]:
            self.assertEqual(set(event), EVENT_KEYS)
            self.assertEqual(event["source"], "work_data")
        created = next(
            e for e in item["events"] if e["payload"]["action"] == "created"
        )
        self.assertEqual(created["type"], "work.item.created")
        self.assertEqual(created["payload"]["item_id"], self.a["id"])
        self.assertEqual(
            created["payload"]["provenance"],
            {**HANDOFF, "decided_at": "2026-12-26T10:00:00Z"},
        )
        missing = self.client.get(
            "/api/query/items/per_missing", headers=self._auth()
        )
        self.assertEqual(missing.status_code, 404)
        self.assertIn("detail", missing.json())

    def test_events_route_matches_export_document(self) -> None:
        query = self.client.get("/api/query/events", headers=self._auth())
        self.assertEqual(query.status_code, 200, query.text)
        doc = query.json()
        self._login(self.admin)
        export = self.client.get("/api/export/events")
        self.assertEqual(export.status_code, 200, export.text)
        exported = export.json()
        self.assertEqual(set(doc), set(exported))
        for key in ("format", "version", "company", "since_seq", "last_seq", "has_more"):
            self.assertEqual(doc[key], exported[key], key)
        self.assertEqual(doc["events"], exported["events"])
        self.assertGreaterEqual(len(doc["events"]), 6)

        limited = self.client.get(
            "/api/query/events", params={"limit": "2"}, headers=self._auth()
        )
        self.assertEqual(limited.status_code, 200)
        limited_doc = limited.json()
        self.assertEqual(len(limited_doc["events"]), 2)
        self.assertTrue(limited_doc["has_more"])
        after = self.client.get(
            "/api/query/events",
            params={"since_seq": str(limited_doc["last_seq"])},
            headers=self._auth(),
        )
        self.assertEqual(after.status_code, 200)
        self.assertEqual(after.json()["since_seq"], limited_doc["last_seq"])
        self.assertTrue(
            all(e["seq"] > limited_doc["last_seq"] for e in after.json()["events"])
        )
