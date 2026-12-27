"""Decision → work handoff: creation fields, validation, idempotency, immutability."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

HANDOFF = {
    "source_product": "company_integration",
    "source_kind": "decision",
    "source_id": "dec_123",
    "source_title": "Service the boiler before winter",
    "decided_by": "User 1",
    "decided_at": "2026-12-26T10:00:00Z",
    "source_url": "https://example.com/decisions/dec_123",
    "context_snapshot": "Decided in the monthly meeting; boiler is overdue.",
}

HANDOFF_ITEM_KEYS = (
    "source_product",
    "source_kind",
    "source_id",
    "source_title",
    "decided_by",
    "decided_at",
    "source_url",
    "context_snapshot",
)


class HandoffTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.actor = self.add_person("user5", "User 5", "Compliance Officer")
        self.type = self.add_type("Task")

    def test_create_with_handoff_exposes_fields_and_history(self) -> None:
        item = self.make_item(self.type["id"], "Boiler service", handoff=HANDOFF)
        self.assertEqual(item["source_product"], "company_integration")
        self.assertEqual(item["source_kind"], "decision")
        self.assertEqual(item["source_id"], "dec_123")
        self.assertEqual(item["source_title"], "Service the boiler before winter")
        self.assertEqual(item["decided_by"], "User 1")
        self.assertEqual(item["decided_at"], "2026-12-26T10:00:00+00:00")
        self.assertEqual(item["source_url"], "https://example.com/decisions/dec_123")
        self.assertEqual(
            item["context_snapshot"],
            "Decided in the monthly meeting; boiler is overdue.",
        )

        created = item["events"][0]
        self.assertEqual(created["action"], "created")
        detail = created["detail"]
        self.assertEqual(detail["origin"], "company_integration decision dec_123")
        self.assertEqual(detail["handoff"]["source_id"], "dec_123")
        self.assertEqual(detail["handoff"]["source_kind"], "decision")
        self.assertEqual(detail["handoff"]["decided_at"], "2026-12-26T10:00:00+00:00")
        self.assertEqual(
            detail["handoff"]["context_snapshot"],
            "Decided in the monthly meeting; boiler is overdue.",
        )

        plain = self.make_item(self.type["id"], "Manual task")
        for key in HANDOFF_ITEM_KEYS:
            self.assertIn(key, plain)
            self.assertIsNone(plain[key])
        self.assertNotIn("origin", plain["events"][0]["detail"])
        listed = work.list_items(self.conn)["items"]
        by_id = {row["id"]: row for row in listed}
        self.assertEqual(by_id[item["id"]]["source_id"], "dec_123")
        self.assertIsNone(by_id[plain["id"]]["source_id"])

    def test_handoff_optional_fields_may_be_omitted(self) -> None:
        item = self.make_item(
            self.type["id"],
            "Minimal handoff",
            handoff={
                "source_product": "company_integration",
                "source_kind": "commitment",
                "source_id": "com_9",
                "source_title": "  Replace the filter  ",
            },
        )
        self.assertEqual(item["source_kind"], "commitment")
        self.assertEqual(item["source_title"], "Replace the filter")
        self.assertIsNone(item["decided_by"])
        self.assertIsNone(item["decided_at"])
        self.assertIsNone(item["source_url"])
        self.assertIsNone(item["context_snapshot"])
        detail = item["events"][0]["detail"]
        self.assertEqual(detail["origin"], "company_integration commitment com_9")

    def test_duplicate_source_returns_409_with_existing_id(self) -> None:
        first = self.make_item(self.type["id"], "Original", handoff=HANDOFF)
        with self.assertRaises(work.Conflict) as ctx:
            self.make_item(self.type["id"], "Duplicate", handoff=HANDOFF)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(
            str(ctx.exception), f"already handed off as {first['id']}"
        )
        count = self.conn.execute(
            "SELECT count(*) AS n FROM work_items WHERE source_id = 'dec_123'"
        ).fetchone()
        self.assertEqual(count["n"], 1)

        # The same source id under a different kind is a distinct source key.
        other = self.make_item(
            self.type["id"],
            "Other kind",
            handoff={**HANDOFF, "source_kind": "commitment"},
        )
        self.assertEqual(other["source_kind"], "commitment")

    def test_invalid_handoff_returns_400_and_creates_nothing(self) -> None:
        base = {
            "source_product": "company_integration",
            "source_kind": "decision",
            "source_id": "dec_bad",
            "source_title": "Title",
        }
        bad_cases = [
            "not-an-object",
            [],
            {**base, "extra": "x"},
            {k: v for k, v in base.items() if k != "source_product"},
            {k: v for k, v in base.items() if k != "source_kind"},
            {k: v for k, v in base.items() if k != "source_id"},
            {k: v for k, v in base.items() if k != "source_title"},
            {**base, "source_product": "other_product"},
            {**base, "source_kind": "update"},
            {**base, "source_id": "   "},
            {**base, "source_title": "   "},
            {**base, "source_title": "x" * 301},
            {**base, "decided_by": 5},
            {**base, "decided_by": "x" * 101},
            {**base, "decided_at": "not-a-timestamp"},
            {**base, "decided_at": 12345},
            {**base, "source_url": 5},
            {**base, "source_url": "ftp://example.com/x"},
            {**base, "source_url": "javascript:alert(1)"},
            {**base, "source_url": "not a url"},
            {**base, "source_url": "https://example.com/" + "x" * 490},
            {**base, "context_snapshot": 12},
            {**base, "context_snapshot": "x" * 2001},
        ]
        for handoff in bad_cases:
            with self.subTest(handoff=handoff):
                with self.assertRaises(work.WorkError) as ctx:
                    self.make_item(self.type["id"], "Bad", handoff=handoff)
                self.assertEqual(ctx.exception.status_code, 400)
        count = self.conn.execute("SELECT count(*) AS n FROM work_items").fetchone()
        self.assertEqual(count["n"], 0)

    def test_handoff_fields_are_immutable(self) -> None:
        item = self.make_item(self.type["id"], "Original", handoff=HANDOFF)
        for key in (*HANDOFF_ITEM_KEYS, "handoff"):
            with self.subTest(key=key):
                with self.assertRaises(work.WorkError) as ctx:
                    work.update_item(
                        self.conn, item["id"], {key: "changed"}
                    )
                self.assertEqual(ctx.exception.status_code, 400)
        # Nothing was logged for the rejected patches.
        events = self.conn.execute(
            "SELECT action FROM item_events WHERE item_id = %s ORDER BY seq",
            (item["id"],),
        ).fetchall()
        self.assertEqual([e["action"] for e in events], ["created"])
        # Ordinary patches still work and keep handoff intact.
        updated = work.update_item(
            self.conn, item["id"], {"title": "Retitled"}
        )
        self.assertEqual(updated["title"], "Retitled")
        self.assertEqual(updated["source_id"], "dec_123")
        self.assertEqual(updated["source_title"], "Service the boiler before winter")

    def test_handoff_does_not_break_fields(self) -> None:
        fields = [{"key": "note", "label": "Note", "kind": "text"}]
        typed = self.add_type("Typed", fields=fields)
        item = self.make_item(
            typed["id"],
            "Handed off typed item",
            handoff=HANDOFF,
            field_values={"note": "hello"},
        )
        self.assertEqual(item["fields"][0]["value"], "hello")
        self.assertEqual(item["source_kind"], "decision")

    def test_update_keeps_handoff_without_sending_it(self) -> None:
        item = self.make_item(self.type["id"], "Original", handoff=HANDOFF)
        updated = work.update_item(
            self.conn, item["id"], {"details": "More detail"}
        )
        self.assertEqual(updated["details"], "More detail")
        self.assertEqual(updated["source_url"], HANDOFF["source_url"])
        self.assertEqual(updated["context_snapshot"], HANDOFF["context_snapshot"])


class ApiHandoffTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.member_person = self.add_person("user1", "User 1", "Site Manager")
        self.member = self.add_user(
            "user1", role="member", name="User 1", person_id=self.member_person
        )
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.type = self.add_type("Task")

    def test_create_handoff_duplicate_and_immutable_via_api(self) -> None:
        self.login(self.client, self.member)
        r = self.client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Handoff item", "handoff": HANDOFF},
        )
        self.assertEqual(r.status_code, 201, r.text)
        item = r.json()
        item_id = item["id"]
        self.assertEqual(item["source_product"], "company_integration")
        self.assertEqual(item["source_id"], "dec_123")
        self.assertEqual(item["decided_at"], "2026-12-26T10:00:00+00:00")
        detail = item["events"][0]["detail"]
        self.assertEqual(detail["origin"], "company_integration decision dec_123")

        duplicate = self.client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Dup", "handoff": HANDOFF},
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(
            duplicate.json()["detail"], f"already handed off as {item_id}"
        )
        listed = self.client.get("/api/items").json()["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["source_id"], "dec_123")

        for payload in (
            {"handoff": HANDOFF},
            {"source_title": "Changed"},
            {"source_url": "https://example.com/other"},
            {"decided_by": "Someone else"},
        ):
            with self.subTest(payload=payload):
                patched = self.client.patch(f"/api/items/{item_id}", json=payload)
                self.assertEqual(patched.status_code, 400, patched.text)
        detail = self.client.get(f"/api/items/{item_id}").json()
        self.assertEqual(detail["source_title"], HANDOFF["source_title"])
        self.assertEqual(detail["source_url"], HANDOFF["source_url"])

        ok = self.client.patch(f"/api/items/{item_id}", json={"title": "Renamed"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["title"], "Renamed")
        self.assertEqual(ok.json()["source_id"], "dec_123")

    def test_invalid_handoff_and_roles_via_api(self) -> None:
        self.login(self.client, self.member)
        for handoff in (
            "not-an-object",
            {**HANDOFF, "unknown": 1},
            {**HANDOFF, "source_product": "wrong"},
            {**HANDOFF, "source_kind": "message"},
            {**HANDOFF, "source_id": ""},
            {**HANDOFF, "source_title": "x" * 301},
            {**HANDOFF, "source_url": "javascript:alert(1)"},
            {**HANDOFF, "decided_at": "yesterday"},
            {**HANDOFF, "context_snapshot": "x" * 2001},
        ):
            with self.subTest(handoff=handoff):
                r = self.client.post(
                    "/api/items",
                    json={"type_id": self.type["id"], "title": "Bad", "handoff": handoff},
                )
                self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.client.get("/api/items?view=all").json()["total"], 0)

        self.login(self.client, self.viewer)
        forbidden = self.client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Viewer", "handoff": HANDOFF},
        )
        self.assertEqual(forbidden.status_code, 403)

        self.login(self.client, self.admin)
        created = self.client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Admin handoff", "handoff": HANDOFF},
        )
        self.assertEqual(created.status_code, 201)
        item_id = created.json()["id"]
        blocked = self.client.patch(
            f"/api/items/{item_id}", json={"source_kind": "commitment"}
        )
        self.assertEqual(blocked.status_code, 400)
