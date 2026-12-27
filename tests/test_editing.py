"""Item editing (PATCH) and work type rules."""

from __future__ import annotations

from datetime import date

from backend.app import work

from .support import DBTestCase


class EditingTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.add_person("user1", "User 1", "Site Manager")
        self.other = self.add_person("user2", "User 2", "Maintenance Lead")
        self.actor = self.add_person("user5", "User 5", "Compliance Officer")
        self.type = self.add_type("Task")
        self.item = self.make_item(
            self.type["id"],
            "Original title",
            subject="Site A",
            details="Original details",
            owner_id=self.owner,
            due_on=date(2026, 12, 30),
            priority="normal",
        )
        self.item_id = self.item["id"]

    def test_edit_fields_logs_updated_event_with_changes(self) -> None:
        updated = work.update_item(
            self.conn,
            self.item_id,
            {
                "title": "Renamed item",
                "details": "New details",
                "due_on": date(2027, 1, 5),
                "priority": "high",
            },
            actor_id=self.actor,
        )
        self.assertEqual(updated["title"], "Renamed item")
        self.assertEqual(updated["details"], "New details")
        self.assertEqual(updated["due_on"], "2027-01-05")
        self.assertEqual(updated["priority"], "high")
        event = updated["events"][0]
        self.assertEqual(event["action"], "updated")
        self.assertEqual(event["actor_id"], self.actor)
        self.assertEqual(event["actor_label"], "User 5")
        changes = event["detail"]["changes"]
        self.assertEqual(
            set(changes), {"title", "details", "due_on", "priority"}
        )
        self.assertEqual(
            changes["title"], {"from": "Original title", "to": "Renamed item"}
        )
        self.assertEqual(changes["details"]["to"], "New details")
        self.assertEqual(changes["due_on"]["from"], "2026-12-30")
        self.assertEqual(changes["due_on"]["to"], "2027-01-05")
        self.assertEqual(changes["priority"], {"from": "normal", "to": "high"})

    def test_pure_owner_change_logs_assigned_event(self) -> None:
        assigned = work.update_item(
            self.conn, self.item_id, {"owner_id": self.other}, actor_id=self.actor
        )
        self.assertEqual(assigned["owner_id"], self.other)
        self.assertEqual(assigned["owner_name"], "User 2")
        event = assigned["events"][0]
        self.assertEqual(event["action"], "assigned")
        self.assertEqual(event["detail"]["changes"]["owner_id"]["from"], self.owner)
        self.assertEqual(event["detail"]["changes"]["owner_id"]["to"], self.other)

    def test_owner_changed_with_other_field_logs_updated(self) -> None:
        updated = work.update_item(
            self.conn,
            self.item_id,
            {"owner_id": self.other, "title": "With owner change"},
            actor_id=self.actor,
        )
        self.assertEqual(updated["events"][0]["action"], "updated")
        self.assertEqual(
            set(updated["events"][0]["detail"]["changes"]), {"owner_id", "title"}
        )

    def test_no_change_logs_no_event(self) -> None:
        unchanged = work.update_item(
            self.conn,
            self.item_id,
            {"title": "Original title", "priority": "normal"},
            actor_id=self.actor,
        )
        self.assertEqual(len(unchanged["events"]), 1)
        self.assertEqual(unchanged["events"][0]["action"], "created")

    def test_clearing_due_date_and_owner(self) -> None:
        cleared = work.update_item(
            self.conn,
            self.item_id,
            {"due_on": None, "owner_id": None},
            actor_id=self.actor,
        )
        self.assertIsNone(cleared["due_on"])
        self.assertIsNone(cleared["owner_id"])
        self.assertIsNone(cleared["owner_name"])
        event = cleared["events"][0]
        self.assertEqual(event["action"], "updated")
        changes = event["detail"]["changes"]
        self.assertEqual(changes["due_on"], {"from": "2026-12-30", "to": None})
        self.assertEqual(changes["owner_id"], {"from": self.owner, "to": None})

    def test_invalid_edits_are_rejected(self) -> None:
        cases = [
            ({"title": "   "}, "title"),
            ({"priority": "urgent"}, "priority"),
            ({"owner_id": "per_missing"}, "person"),
            ({"due_on": "not-a-date"}, "date"),
        ]
        for fields, text in cases:
            with self.subTest(fields=fields):
                with self.assertRaises(work.WorkError) as ctx:
                    work.update_item(self.conn, self.item_id, fields)
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertIn(text, str(ctx.exception))

        with self.assertRaises(work.NotFound) as ctx:
            work.update_item(self.conn, "wrk_missing", {"title": "X"})
        self.assertEqual(ctx.exception.status_code, 404)

    def test_create_item_validation(self) -> None:
        cases = [
            ({"type_id": "typ_missing", "title": "X"}, "unknown work type"),
            ({"type_id": self.type["id"], "title": "   "}, "title is required"),
            ({"type_id": self.type["id"], "title": "X" * 201}, "too long"),
            ({"type_id": self.type["id"], "title": "X", "priority": "urgent"}, "priority"),
            ({"type_id": self.type["id"], "title": "X", "owner_id": "per_no"}, "person"),
            ({"type_id": self.type["id"], "title": "X", "due_on": "bad"}, "date"),
            ({"type_id": self.type["id"], "title": "X", "checklist": "nope"}, "checklist"),
        ]
        for data, text in cases:
            with self.subTest(data=data):
                with self.assertRaises(work.WorkError) as ctx:
                    work.create_item(self.conn, data)
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertIn(text, str(ctx.exception))


class TypeTests(DBTestCase):
    def test_create_type_and_duplicate_name_conflict(self) -> None:
        created = self.add_type(
            "Inspection",
            description="Checks",
            default_checklist=["Check", " Sign "],
            default_recurrence_days=14,
        )
        self.assertEqual(created["name"], "Inspection")
        self.assertEqual(created["description"], "Checks")
        self.assertEqual(created["default_checklist"], ["Check", "Sign"])
        self.assertEqual(created["default_recurrence_days"], 14)

        with self.assertRaises(work.Conflict) as ctx:
            self.add_type("Inspection")
        self.assertEqual(ctx.exception.status_code, 409)

        listed = work.list_types(self.conn)
        self.assertEqual([row["name"] for row in listed], ["Inspection"])
        self.assertEqual(listed[0]["item_count"], 0)
        self.assertEqual(listed[0]["open_count"], 0)

    def test_type_validation(self) -> None:
        with self.assertRaises(work.WorkError) as ctx:
            self.add_type("   ")
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(work.WorkError) as ctx:
            self.add_type("X" * 81)
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(work.WorkError) as ctx:
            self.add_type("Bad recurrence", default_recurrence_days=0)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_list_types_counts_items_and_open_items(self) -> None:
        inspection = self.add_type("Inspection")
        self.add_type("Task")
        open_item = self.make_item(inspection["id"], "Open one")
        work.transition(self.conn, open_item["id"], "start")
        done_item = self.make_item(inspection["id"], "Done one")
        work.transition(self.conn, done_item["id"], "complete")
        cancelled_item = self.make_item(inspection["id"], "Cancelled one")
        work.transition(self.conn, cancelled_item["id"], "cancel")

        types = {row["name"]: row for row in work.list_types(self.conn)}
        self.assertEqual(list(types), ["Inspection", "Task"])
        self.assertEqual(types["Inspection"]["item_count"], 3)
        self.assertEqual(types["Inspection"]["open_count"], 1)
        self.assertEqual(types["Task"]["item_count"], 0)
        self.assertEqual(types["Task"]["open_count"], 0)
