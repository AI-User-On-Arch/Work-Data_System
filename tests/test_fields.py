"""Custom fields by type: snapshot, values, PATCH merge, completion gate."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

FIELD_DEFS = [
    {
        "key": "temp",
        "label": "Temperature",
        "kind": "number",
        "unit": "C",
        "min": -20,
        "max": 200,
        "required": True,
    },
    {
        "key": "severity",
        "label": "Severity",
        "kind": "select",
        "options": ["low", "medium", "high"],
        "required": True,
    },
    {"key": "note", "label": "Note", "kind": "text"},
    {"key": "remarks", "label": "Remarks", "kind": "textarea"},
]


class FieldsTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.actor = self.add_person("user5", "User 5", "Compliance Officer")
        self.type = self.add_type("Reading", fields=FIELD_DEFS)
        self.plain = self.add_type("Plain")

    def test_create_snapshots_fields_and_normalizes_values(self) -> None:
        item = self.make_item(
            self.type["id"],
            "Boiler check",
            field_values={"temp": "42.5", "severity": "high", "note": "  ok  "},
        )
        fields = item["fields"]
        self.assertEqual([f["key"] for f in fields], ["temp", "severity", "note", "remarks"])
        by_key = {f["key"]: f for f in fields}
        self.assertEqual(by_key["temp"]["value"], 42.5)
        self.assertEqual(by_key["temp"]["min"], -20)
        self.assertEqual(by_key["temp"]["required"], True)
        self.assertEqual(by_key["severity"]["value"], "high")
        self.assertEqual(by_key["severity"]["options"], ["low", "medium", "high"])
        self.assertEqual(by_key["note"]["value"], "  ok  ")
        self.assertIsNone(by_key["remarks"]["value"])
        self.assertFalse(by_key["note"]["required"])
        stored = self.conn.execute(
            "SELECT field_defs, field_values FROM work_items WHERE id = %s",
            (item["id"],),
        ).fetchone()
        self.assertEqual(
            [f["key"] for f in stored["field_defs"]],
            ["temp", "severity", "note", "remarks"],
        )
        self.assertEqual(
            stored["field_values"],
            {"temp": 42.5, "severity": "high", "note": "  ok  "},
        )

        bare = work.create_item(
            self.conn, {"type_id": self.type["id"], "title": "Blank reading"}
        )
        self.assertEqual(len(bare["fields"]), 4)
        self.assertTrue(all(f["value"] is None for f in bare["fields"]))

        empty = work.create_item(
            self.conn, {"type_id": self.plain["id"], "title": "No fields"}
        )
        self.assertEqual(empty["fields"], [])

    def test_type_change_does_not_alter_existing_snapshot(self) -> None:
        item = self.make_item(
            self.type["id"], "Snapshotted", field_values={"temp": 5}
        )
        self.conn.execute(
            "UPDATE work_types SET fields = %s::jsonb WHERE id = %s",
            ('[{"key":"other","label":"Other","kind":"text","required":false}]', self.type["id"]),
        )
        loaded = work.get_item(self.conn, item["id"])
        self.assertEqual(
            [f["key"] for f in loaded["fields"]],
            ["temp", "severity", "note", "remarks"],
        )
        self.assertEqual(loaded["fields"][0]["value"], 5)

    def test_create_rejects_invalid_field_values(self) -> None:
        bad_cases = [
            {"unknown": "x"},
            {"temp": "abc"},
            {"temp": True},
            {"severity": "urgent"},
            {"severity": ""},
            {"note": 123},
            {"note": "x" * 201},
            {"remarks": "x" * 2001},
        ]
        for values in bad_cases:
            with self.subTest(values=values):
                with self.assertRaises(work.WorkError) as ctx:
                    self.make_item(
                        self.type["id"], "Bad", field_values=values
                    )
                self.assertEqual(ctx.exception.status_code, 400)
        for raw in ([], "temp", 5):
            with self.subTest(raw=raw):
                with self.assertRaises(work.WorkError) as ctx:
                    self.make_item(self.type["id"], "Bad", field_values=raw)
                self.assertEqual(ctx.exception.status_code, 400)
        count = self.conn.execute(
            "SELECT count(*) AS n FROM work_items"
        ).fetchone()["n"]
        self.assertEqual(count, 0)

    def test_patch_merge_clear_and_event_changes(self) -> None:
        item = self.make_item(
            self.type["id"],
            "Merged",
            field_values={"temp": 20, "severity": "low", "note": "first"},
        )
        updated = work.update_item(
            self.conn,
            item["id"],
            {"field_values": {"temp": "21.5", "note": ""}},
            actor_id=self.actor,
        )
        by_key = {f["key"]: f["value"] for f in updated["fields"]}
        self.assertEqual(by_key, {"temp": 21.5, "severity": "low", "note": None, "remarks": None})
        event = updated["events"][0]
        self.assertEqual(event["action"], "updated")
        self.assertEqual(event["actor_id"], self.actor)
        self.assertEqual(
            event["detail"]["changes"],
            {
                "temp": {"from": 20, "to": 21.5},
                "note": {"from": "first", "to": None},
            },
        )

        cleared = work.update_item(
            self.conn,
            item["id"],
            {"field_values": {"severity": None}},
            actor_id=self.actor,
        )
        self.assertIsNone(
            {f["key"]: f["value"] for f in cleared["fields"]}["severity"]
        )
        self.assertEqual(
            cleared["events"][0]["detail"]["changes"],
            {"severity": {"from": "low", "to": None}},
        )

        events_before = len(cleared["events"])
        noop = work.update_item(
            self.conn,
            item["id"],
            {"field_values": {"temp": 21.5, "remarks": None}},
            actor_id=self.actor,
        )
        self.assertEqual(len(noop["events"]), events_before)
        self.assertEqual(noop["events"], cleared["events"])

        combined = work.update_item(
            self.conn,
            item["id"],
            {"title": "Retitled", "field_values": {"remarks": "done"}},
            actor_id=self.actor,
        )
        self.assertEqual(combined["title"], "Retitled")
        self.assertEqual(
            combined["events"][0]["detail"]["changes"],
            {
                "title": {"from": "Merged", "to": "Retitled"},
                "remarks": {"from": None, "to": "done"},
            },
        )

    def test_patch_rejects_invalid_field_values_and_leaves_item_unchanged(self) -> None:
        item = self.make_item(
            self.type["id"], "Guarded", field_values={"temp": 20}
        )
        bad_cases = [
            {"unknown": 1},
            {"temp": "warm"},
            {"temp": None, "severity": "urgent"},
            None,
            [],
        ]
        for raw in bad_cases:
            with self.subTest(raw=raw):
                with self.assertRaises(work.WorkError) as ctx:
                    work.update_item(
                        self.conn, item["id"], {"field_values": raw}
                    )
                self.assertEqual(ctx.exception.status_code, 400)
        loaded = work.get_item(self.conn, item["id"])
        self.assertEqual(
            {f["key"]: f["value"] for f in loaded["fields"]}["temp"], 20
        )
        self.assertEqual([e["action"] for e in loaded["events"]], ["created"])

    def test_complete_requires_required_fields_and_allows_out_of_range(self) -> None:
        item = self.make_item(
            self.type["id"],
            "Gate",
            field_values={"temp": 500},
        )
        with self.assertRaises(work.MissingFields) as ctx:
            work.transition(self.conn, item["id"], "complete")
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(str(ctx.exception), "Required fields are missing: Severity")
        del item

        incomplete = self.make_item(self.type["id"], "Gate two")
        with self.assertRaises(work.MissingFields) as ctx:
            work.transition(self.conn, incomplete["id"], "complete")
        self.assertEqual(
            str(ctx.exception), "Required fields are missing: Temperature, Severity"
        )

        # Out-of-range number saved fine and does not block complete.
        work.update_item(
            self.conn, incomplete["id"], {"field_values": {"temp": 999, "severity": "low"}}
        )
        done = work.transition(self.conn, incomplete["id"], "complete")
        self.assertEqual(done["state"], "done")
        self.assertEqual(
            {f["key"]: f["value"] for f in done["fields"]}["temp"], 999
        )

    def test_required_text_and_number_zero(self) -> None:
        typed = self.add_type(
            "Typed",
            fields=[
                {"key": "notes", "label": "Notes", "kind": "text", "required": True},
                {"key": "count", "label": "Count", "kind": "number", "required": True},
            ],
        )
        item = self.make_item(
            typed["id"], "Typed", field_values={"notes": "   ", "count": 0}
        )
        with self.assertRaises(work.MissingFields) as ctx:
            work.transition(self.conn, item["id"], "complete")
        self.assertEqual(str(ctx.exception), "Required fields are missing: Notes")
        work.update_item(self.conn, item["id"], {"field_values": {"notes": "ok"}})
        self.assertEqual(
            work.transition(self.conn, item["id"], "complete")["state"], "done"
        )

    def test_gate_order_checklist_photo_fields(self) -> None:
        guarded = self.add_type(
            "Guarded",
            default_checklist=["Only step"],
            require_photo=True,
            fields=[
                {"key": "part", "label": "Part number", "kind": "text", "required": True}
            ],
        )
        item = self.make_item(guarded["id"], "Ordered gates")
        with self.assertRaises(work.ChecklistIncomplete):
            work.transition(self.conn, item["id"], "complete")
        work.set_step(self.conn, item["id"], item["steps"][0]["id"], True)
        with self.assertRaises(work.PhotoRequired):
            work.transition(self.conn, item["id"], "complete")
        self.conn.execute(
            """
            INSERT INTO attachments
                (id, item_id, filename, stored_name, mime, size_bytes)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            ("att_gate", item["id"], "p.jpg", "gate.jpg", "image/jpeg", 10),
        )
        with self.assertRaises(work.MissingFields) as ctx:
            work.transition(self.conn, item["id"], "complete")
        self.assertEqual(str(ctx.exception), "Required fields are missing: Part number")

    def test_reopen_keeps_field_values_and_list_exposes_fields(self) -> None:
        item = self.make_item(
            self.type["id"],
            "Reopened",
            field_values={"temp": 12, "severity": "medium"},
        )
        done = work.transition(self.conn, item["id"], "complete")
        self.assertEqual(done["state"], "done")
        work.update_item(
            self.conn, item["id"], {"field_values": {"temp": 13}}, actor_id=self.actor
        )
        reopened = work.transition(self.conn, item["id"], "reopen")
        self.assertEqual(reopened["state"], "open")
        self.assertEqual(
            {f["key"]: f["value"] for f in reopened["fields"]},
            {"temp": 13, "severity": "medium", "note": None, "remarks": None},
        )
        listed = work.list_items(self.conn, view="all")
        row = next(r for r in listed["items"] if r["id"] == item["id"])
        self.assertEqual(
            {f["key"]: f["value"] for f in row["fields"]},
            {"temp": 13, "severity": "medium", "note": None, "remarks": None},
        )
        overview = work.overview(self.conn, today="2026-12-23")
        bucket_row = next(
            r for r in overview["buckets"]["unscheduled"] if r["id"] == item["id"]
        )
        self.assertEqual(len(bucket_row["fields"]), 4)


class ApiFieldsTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.member_person = self.add_person("user1", "User 1", "Site Manager")
        self.member = self.add_user(
            "user1", role="member", name="User 1", person_id=self.member_person
        )
        self.viewer = self.add_user("user2", role="viewer", name="Viewer")
        self.login(self.client, self.member)
        self.type = self.add_type("Reading", fields=FIELD_DEFS)

    def test_create_patch_and_complete_via_api(self) -> None:
        created = self.client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Reading",
                "field_values": {"temp": "18", "severity": "low"},
            },
        )
        self.assertEqual(created.status_code, 201)
        item = created.json()
        self.assertEqual(
            {f["key"]: f["value"] for f in item["fields"]},
            {"temp": 18, "severity": "low", "note": None, "remarks": None},
        )

        bad = self.client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Bad",
                "field_values": {"temp": "hot"},
            },
        )
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(
            bad.json(), {"detail": "field temp must be a number"}
        )

        patched = self.client.patch(
            f"/api/items/{item['id']}",
            json={"field_values": {"note": "checked", "temp": 0}},
        )
        self.assertEqual(patched.status_code, 200)
        body = patched.json()
        self.assertEqual(
            {f["key"]: f["value"] for f in body["fields"]},
            {"temp": 0, "severity": "low", "note": "checked", "remarks": None},
        )
        event = body["events"][0]
        self.assertEqual(event["action"], "updated")
        self.assertEqual(event["actor_id"], self.member_person)
        self.assertEqual(event["actor_label"], "User 1")
        self.assertEqual(
            event["detail"]["changes"],
            {
                "note": {"from": None, "to": "checked"},
                "temp": {"from": 18, "to": 0},
            },
        )

        bad_patch = self.client.patch(
            f"/api/items/{item['id']}",
            json={"field_values": {"severity": "extreme"}},
        )
        self.assertEqual(bad_patch.status_code, 400)

        detail = self.client.get(f"/api/items/{item['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(
            [f["key"] for f in detail.json()["fields"]],
            ["temp", "severity", "note", "remarks"],
        )

        cleared = self.client.patch(
            f"/api/items/{item['id']}",
            json={"field_values": {"severity": None}},
        )
        self.assertEqual(cleared.status_code, 200)
        gated = self.client.post(
            f"/api/items/{item['id']}/transition", json={"action": "complete"}
        )
        self.assertEqual(gated.status_code, 409)
        self.assertEqual(
            gated.json(), {"detail": "Required fields are missing: Severity"}
        )

    def test_viewer_cannot_write_field_values(self) -> None:
        item = self.make_item(
            self.type["id"], "Read only", field_values={"temp": 1, "severity": "low"}
        )
        viewer_client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.login(viewer_client, self.viewer)
        self.assertEqual(
            viewer_client.get(f"/api/items/{item['id']}").status_code, 200
        )
        denied_post = viewer_client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Nope",
                "field_values": {"temp": 1},
            },
        )
        self.assertEqual(denied_post.status_code, 403)
        denied_patch = viewer_client.patch(
            f"/api/items/{item['id']}",
            json={"field_values": {"temp": 2}},
        )
        self.assertEqual(denied_patch.status_code, 403)
