"""Deterministic demo seed: counts, skip-if-exists, reset and stable ids."""

from __future__ import annotations

from backend.app import demo, work
from backend.app.ids import stable_id

from .support import FIXED_TODAY, DBTestCase

EXPECTED_BUCKETS = {
    "done": 14,
    "overdue": 7,
    "due_today": 5,
    "next_7_days": 10,
    "later": 7,
    "unscheduled": 5,
    "cancelled": 2,
}

ID_QUERIES = {
    "people": "SELECT id FROM people ORDER BY id",
    "teams": "SELECT id FROM teams ORDER BY id",
    "types": "SELECT id FROM work_types ORDER BY id",
    "items": "SELECT id FROM work_items ORDER BY id",
    "rules": "SELECT id FROM recurrence_rules ORDER BY id",
    "steps": "SELECT id FROM checklist_steps ORDER BY id",
    "events": "SELECT id FROM item_events ORDER BY id",
}


class DemoSeedTests(DBTestCase):
    def snapshot_ids(self) -> dict[str, list[str]]:
        return {
            name: [row["id"] for row in self.conn.execute(sql).fetchall()]
            for name, sql in ID_QUERIES.items()
        }

    def test_seed_summary_and_overview_counts(self) -> None:
        summary = demo.seed_demo(self.conn, today=FIXED_TODAY)
        self.assertTrue(summary["seeded"])
        self.assertEqual(summary["today"], "2026-12-23")
        self.assertEqual(summary["people"], 8)
        self.assertEqual(summary["teams"], 3)
        self.assertEqual(summary["types"], 4)
        self.assertEqual(summary["items"], 50)
        self.assertEqual(summary["rules"], 3)
        self.assertEqual(summary["team_items"], 44)
        self.assertEqual(summary["team_queue"], 7)
        self.assertEqual(summary["buckets"], EXPECTED_BUCKETS)

        teams = {row["name"]: row for row in work.list_admin_teams(
            self.conn, today=FIXED_TODAY
        )}
        self.assertEqual(set(teams), {"Compliance", "Maintenance", "Warehouse"})
        self.assertEqual(teams["Compliance"]["lead_name"], "Worker 5")
        self.assertEqual(teams["Compliance"]["id"], stable_id("tm", "compliance"))
        self.assertEqual(teams["Maintenance"]["lead_name"], "Worker 2")
        self.assertEqual(teams["Warehouse"]["lead_name"], "Worker 6")
        self.assertEqual(
            {name: row["member_count"] for name, row in teams.items()},
            {"Compliance": 3, "Maintenance": 3, "Warehouse": 2},
        )
        self.assertEqual(
            {name: row["open_count"] for name, row in teams.items()},
            {"Compliance": 9, "Maintenance": 8, "Warehouse": 13},
        )
        memberships = {
            row["name"]: row["team_name"]
            for row in self.conn.execute(
                """
                SELECT p.name, t.name AS team_name
                FROM people p LEFT JOIN teams t ON t.id = p.team_id
                ORDER BY p.name
                """
            ).fetchall()
        }
        self.assertEqual(
            memberships,
            {
                "Worker 1": "Compliance",
                "Worker 2": "Maintenance",
                "Worker 3": "Maintenance",
                "Worker 4": "Compliance",
                "Worker 5": "Compliance",
                "Worker 6": "Warehouse",
                "Worker 7": "Maintenance",
                "Worker 8": "Warehouse",
            },
        )
        team_items = self.conn.execute(
            "SELECT count(*) AS n FROM work_items WHERE team_id IS NOT NULL"
        ).fetchone()["n"]
        self.assertEqual(team_items, 44)
        queue = self.conn.execute(
            """
            SELECT wi.title, wi.state, t.name AS team_name
            FROM work_items wi JOIN teams t ON t.id = wi.team_id
            WHERE wi.owner_id IS NULL
            ORDER BY t.name, wi.title, wi.id
            """
        ).fetchall()
        self.assertEqual(len(queue), 7)
        self.assertTrue(all(item["state"] == "open" for item in queue))
        self.assertTrue(all(
            item["title"] in demo.TEAM_QUEUE_TITLES for item in queue
        ))
        self.assertEqual(
            {item["team_name"] for item in queue},
            {"Compliance", "Maintenance", "Warehouse"},
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM work_items WHERE team_id IS NULL"
            ).fetchone()["n"],
            6,
        )

        overview = work.overview(self.conn, today=FIXED_TODAY)
        self.assertEqual(
            overview["counts"],
            {
                "overdue": 7,
                "due_today": 5,
                "next_7_days": 10,
                "unscheduled": 5,
                "open_total": 34,
                "in_progress": 4,
                "blocked": 1,
                "done_this_week": 7,
            },
        )

        people = {row["name"] for row in work.list_people(self.conn)}
        self.assertEqual(len(people), 8)
        self.assertEqual(people, {f"Worker {i}" for i in range(1, 9)})
        rows = self.conn.execute(
            "SELECT name, email FROM people ORDER BY name"
        ).fetchall()
        by_name = {row["name"]: row["email"] for row in rows}
        self.assertEqual(by_name["Worker 1"], "worker1@example.com")
        self.assertEqual(by_name["Worker 8"], "worker8@example.com")
        types = {row["name"]: row for row in work.list_types(self.conn)}
        self.assertEqual(set(types), {"Inspection", "Maintenance", "Task", "Permit check"})
        self.assertEqual(types["Inspection"]["default_checklist"], [
            "Check condition",
            "Record readings",
            "Note defects",
        ])
        self.assertEqual(types["Task"]["default_checklist"], [])
        rules = {row["title"]: row for row in work.list_rules(self.conn)}
        self.assertEqual(
            set(rules),
            {"Weekly fire exit check", "Monthly generator service", "Van 12 safety check"},
        )
        self.assertEqual(
            rules["Weekly fire exit check"]["next_due_on"], "2026-12-22"
        )
        self.assertEqual(
            rules["Monthly generator service"]["next_due_on"], "2026-12-25"
        )
        self.assertEqual(rules["Van 12 safety check"]["next_due_on"], "2026-12-23")
        self.assertEqual(
            rules["Weekly fire exit check"]["id"], stable_id("rec", "weekly-fire-exit")
        )

    def test_seed_skips_when_data_exists(self) -> None:
        first = demo.seed_demo(self.conn, today=FIXED_TODAY)
        self.assertTrue(first["seeded"])
        before = self.snapshot_ids()

        second = demo.seed_demo(self.conn, today=FIXED_TODAY)
        self.assertFalse(second["seeded"])
        self.assertEqual(second["counts"], {"people": 8, "teams": 3, "types": 4, "items": 50})
        self.assertIn("already has data", second["reason"])
        self.assertEqual(self.snapshot_ids(), before)

        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM work_items").fetchone()["n"], 50
        )

    def test_reset_regenerates_same_ids(self) -> None:
        first = demo.seed_demo(self.conn, today=FIXED_TODAY)
        self.assertTrue(first["seeded"])
        before = self.snapshot_ids()

        # Add unrelated data that reset must remove.
        self.add_person("extra", "Extra Person")
        extra_type = self.add_type("Extra type")
        self.make_item(extra_type["id"], "Extra item")

        again = demo.seed_demo(self.conn, today=FIXED_TODAY, reset=True)
        self.assertTrue(again["seeded"])
        self.assertEqual(again["buckets"], EXPECTED_BUCKETS)
        self.assertEqual(again["items"], 50)
        after = self.snapshot_ids()
        self.assertEqual(after, before)
        self.assertNotIn("per_extra", after["people"])
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM work_types WHERE name = 'Extra type'"
            ).fetchone()["n"],
            0,
        )

        # Stable ids are derived from natural keys, independent of seed call.
        self.assertIn(stable_id("per", "worker1"), after["people"])
        self.assertIn(stable_id("typ", "inspection"), after["types"])
        self.assertIn(stable_id("rec", "van-12-safety"), after["rules"])
        self.assertEqual(len(after["items"]), 50)
        self.assertEqual(len(set(after["items"])), 50)
