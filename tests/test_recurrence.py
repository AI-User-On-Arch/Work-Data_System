"""Recurrence rules: creation validation and idempotent spawning."""

from __future__ import annotations

from datetime import timedelta

from backend.app import work

from .support import FIXED_TODAY, DBTestCase


def rule_data(type_id: str, owner_id: str | None, **overrides) -> dict:
    data: dict = {
        "type_id": type_id,
        "title": "Weekly check",
        "subject": "Warehouse A",
        "details": "Walk the route",
        "owner_id": owner_id,
        "interval_days": 7,
        "next_due_on": FIXED_TODAY - timedelta(days=7),
    }
    data.update(overrides)
    return data


class RecurrenceCreateTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user1 = self.add_person("user1", "User 1", "Site Manager")
        self.type = self.add_type(
            "Inspection", default_checklist=["Check A", "Check B"]
        )

    def test_create_rule_copies_type_checklist_by_default(self) -> None:
        rule = work.create_rule(
            self.conn, rule_data(self.type["id"], self.user1)
        )
        self.assertTrue(rule["id"].startswith("rec_"))
        self.assertEqual(rule["type_id"], self.type["id"])
        self.assertEqual(rule["type_name"], "Inspection")
        self.assertEqual(rule["owner_id"], self.user1)
        self.assertEqual(rule["owner_name"], "User 1")
        self.assertEqual(rule["title"], "Weekly check")
        self.assertEqual(rule["subject"], "Warehouse A")
        self.assertEqual(rule["details"], "Walk the route")
        self.assertEqual(rule["checklist"], ["Check A", "Check B"])
        self.assertEqual(rule["interval_days"], 7)
        self.assertEqual(rule["next_due_on"], "2026-12-16")
        self.assertTrue(rule["active"])
        self.assertIsNone(rule["last_spawned_on"])
        self.assertEqual(rule["spawned_count"], 0)

        explicit = work.create_rule(
            self.conn,
            rule_data(self.type["id"], None, title="Explicit", checklist=[" Only "]),
        )
        self.assertEqual(explicit["checklist"], ["Only"])
        self.assertIsNone(explicit["owner_id"])
        empty = work.create_rule(
            self.conn,
            rule_data(self.type["id"], None, title="Empty", checklist=[]),
        )
        self.assertEqual(empty["checklist"], [])

        listed = {row["title"]: row for row in work.list_rules(self.conn)}
        self.assertEqual(set(listed), {"Weekly check", "Explicit", "Empty"})
        self.assertEqual(listed["Weekly check"]["type_name"], "Inspection")

    def test_create_rule_validation(self) -> None:
        base = rule_data(self.type["id"], self.user1)
        cases = [
            ({**base, "type_id": "typ_missing"}, "unknown work type"),
            ({**base, "title": "   "}, "title is required"),
            ({**base, "title": "X" * 201}, "too long"),
            ({**base, "interval_days": 0}, "interval_days"),
            ({**base, "interval_days": -3}, "interval_days"),
            ({**base, "interval_days": 3651}, "interval_days"),
            ({**base, "interval_days": "abc"}, "whole number"),
            ({**base, "interval_days": None}, "interval_days"),
            ({**base, "next_due_on": None}, "next_due_on is required"),
            ({**base, "next_due_on": "not-a-date"}, "invalid date"),
            ({**base, "owner_id": "per_missing"}, "unknown person"),
        ]
        for data, text in cases:
            with self.subTest(text=text, data=data):
                with self.assertRaises(work.WorkError) as ctx:
                    work.create_rule(self.conn, data)
                self.assertEqual(ctx.exception.status_code, 400)
                self.assertIn(text, str(ctx.exception))
        self.assertEqual(work.list_rules(self.conn), [])


class RunRecurrenceTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user1 = self.add_person("user1", "User 1", "Site Manager")
        self.type = self.add_type(
            "Inspection", default_checklist=["Check A", "Check B"]
        )

    def test_run_spawns_each_due_occurrence_once_and_advances(self) -> None:
        rule = work.create_rule(
            self.conn,
            rule_data(
                self.type["id"],
                self.user1,
                title="Weekly fire check",
                interval_days=7,
                next_due_on=FIXED_TODAY - timedelta(days=14),
            ),
        )
        result = work.run_recurrence(self.conn, today=FIXED_TODAY)
        self.assertEqual(result["today"], "2026-12-23")
        expected_due = [
            FIXED_TODAY - timedelta(days=14),
            FIXED_TODAY - timedelta(days=7),
            FIXED_TODAY,
        ]
        self.assertEqual(len(result["created"]), 3)
        for entry, due in zip(result["created"], expected_due, strict=True):
            self.assertEqual(entry["title"], "Weekly fire check")
            self.assertEqual(entry["due_on"], due.isoformat())
            self.assertEqual(entry["recurrence_id"], rule["id"])
            self.assertTrue(entry["id"].startswith("wrk_"))

        for entry, due in zip(result["created"], expected_due, strict=True):
            item = work.get_item(self.conn, entry["id"])
            self.assertEqual(item["state"], "open")
            self.assertEqual(item["priority"], "normal")
            self.assertEqual(item["type_id"], self.type["id"])
            self.assertEqual(item["title"], "Weekly fire check")
            self.assertEqual(item["subject"], "Warehouse A")
            self.assertEqual(item["details"], "Walk the route")
            self.assertEqual(item["owner_id"], self.user1)
            self.assertEqual(item["due_on"], due.isoformat())
            self.assertEqual(item["recurrence_id"], rule["id"])
            self.assertEqual(
                [step["label"] for step in item["steps"]], ["Check A", "Check B"]
            )
            self.assertEqual(item["steps_done"], 0)
            created_event = item["events"][0]
            self.assertEqual(created_event["action"], "created")
            self.assertEqual(created_event["actor_id"], None)
            self.assertEqual(created_event["actor_label"], "Schedule")
            self.assertEqual(
                created_event["detail"],
                {
                    "origin": "recurring rule: Weekly fire check",
                    "due_on": due.isoformat(),
                },
            )

        after = {row["id"]: row for row in work.list_rules(self.conn)}[rule["id"]]
        self.assertEqual(after["next_due_on"], (FIXED_TODAY + timedelta(days=7)).isoformat())
        self.assertEqual(after["last_spawned_on"], FIXED_TODAY.isoformat())
        self.assertEqual(after["spawned_count"], 3)

        # Same today again: nothing new, schedule unchanged.
        again = work.run_recurrence(self.conn, today=FIXED_TODAY)
        self.assertEqual(again["created"], [])
        after_again = {row["id"]: row for row in work.list_rules(self.conn)}[rule["id"]]
        self.assertEqual(after_again["next_due_on"], after["next_due_on"])
        self.assertEqual(after_again["last_spawned_on"], after["last_spawned_on"])
        self.assertEqual(after_again["spawned_count"], 3)

        # Next occurrence week creates exactly one more item.
        later = work.run_recurrence(self.conn, today=FIXED_TODAY + timedelta(days=7))
        self.assertEqual(len(later["created"]), 1)
        self.assertEqual(
            later["created"][0]["due_on"], (FIXED_TODAY + timedelta(days=7)).isoformat()
        )
        after_later = {row["id"]: row for row in work.list_rules(self.conn)}[rule["id"]]
        self.assertEqual(
            after_later["next_due_on"], (FIXED_TODAY + timedelta(days=14)).isoformat()
        )
        self.assertEqual(
            after_later["last_spawned_on"], (FIXED_TODAY + timedelta(days=7)).isoformat()
        )
        self.assertEqual(after_later["spawned_count"], 4)

    def test_future_and_inactive_rules_do_not_spawn_until_due(self) -> None:
        work.create_rule(
            self.conn,
            rule_data(
                self.type["id"],
                None,
                title="Future rule",
                interval_days=3,
                next_due_on=FIXED_TODAY + timedelta(days=1),
            ),
        )
        paused = work.create_rule(
            self.conn,
            rule_data(
                self.type["id"],
                None,
                title="Paused rule",
                interval_days=5,
                next_due_on=FIXED_TODAY - timedelta(days=1),
            ),
        )
        paused = work.set_rule_active(self.conn, paused["id"], False)
        self.assertFalse(paused["active"])

        result = work.run_recurrence(self.conn, today=FIXED_TODAY)
        self.assertEqual(result["created"], [])
        rules = {row["title"]: row for row in work.list_rules(self.conn)}
        self.assertEqual(rules["Future rule"]["spawned_count"], 0)
        self.assertEqual(
            rules["Future rule"]["next_due_on"],
            (FIXED_TODAY + timedelta(days=1)).isoformat(),
        )
        self.assertIsNone(rules["Future rule"]["last_spawned_on"])
        self.assertEqual(rules["Paused rule"]["spawned_count"], 0)
        self.assertEqual(
            rules["Paused rule"]["next_due_on"],
            (FIXED_TODAY - timedelta(days=1)).isoformat(),
        )

        # Activating the paused rule lets the next run spawn its missed occurrence.
        work.set_rule_active(self.conn, paused["id"], True)
        spawned = work.run_recurrence(self.conn, today=FIXED_TODAY)
        self.assertEqual(len(spawned["created"]), 1)
        self.assertEqual(spawned["created"][0]["recurrence_id"], paused["id"])
        self.assertEqual(
            spawned["created"][0]["due_on"], (FIXED_TODAY - timedelta(days=1)).isoformat()
        )
        rules = {row["title"]: row for row in work.list_rules(self.conn)}
        self.assertEqual(
            rules["Paused rule"]["next_due_on"], (FIXED_TODAY + timedelta(days=4)).isoformat()
        )
        self.assertEqual(rules["Paused rule"]["last_spawned_on"], FIXED_TODAY.isoformat())
        self.assertEqual(len(work.run_recurrence(self.conn, today=FIXED_TODAY)["created"]), 0)

        with self.assertRaises(work.NotFound) as ctx:
            work.set_rule_active(self.conn, "rec_missing", False)
        self.assertEqual(ctx.exception.status_code, 404)
