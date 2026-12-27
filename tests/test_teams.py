"""Teams schema (0008), item team fields, team filters and people team info."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import FIXED_TODAY, TEST_DATABASE_URL, DBTestCase


class TeamsSchemaTests(DBTestCase):
    def test_teams_table_and_columns(self) -> None:
        columns = {
            row["column_name"]
            for row in self.conn.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'teams'
                """
            ).fetchall()
        }
        self.assertEqual(
            columns, {"id", "name", "lead_id", "active", "created_at"}
        )
        for table in ("people", "work_items"):
            team_col = self.conn.execute(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                  AND column_name = 'team_id'
                """,
                (table,),
            ).fetchone()
            self.assertIsNotNone(team_col, f"{table}.team_id missing")

        indexes = {
            row["indexname"]
            for row in self.conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            ).fetchall()
        }
        self.assertTrue(
            {"people_team_idx", "work_items_team_idx"} <= indexes
        )

    def test_team_name_unique(self) -> None:
        self.add_team("ops", "Field Ops")
        with self.assertRaises(Exception) as ctx:
            self.add_team("ops2", "Field Ops")
        self.assertEqual(getattr(ctx.exception, "sqlstate", None), "23505")

    def test_foreign_keys_reject_unknown_team(self) -> None:
        type_id = self.add_type("Task")["id"]
        with self.assertRaises(Exception) as ctx:
            self.conn.execute(
                "INSERT INTO people (id, name, team_id) VALUES ('per_x', 'X', 'tm_nope')"
            )
        self.assertEqual(getattr(ctx.exception, "sqlstate", None), "23503")
        with self.assertRaises(Exception) as ctx:
            self.conn.execute(
                """
                INSERT INTO work_items (id, type_id, title, team_id)
                VALUES ('wrk_x', %s, 'X', 'tm_nope')
                """,
                (type_id,),
            )
        self.assertEqual(getattr(ctx.exception, "sqlstate", None), "23503")

    def test_people_team_id_roundtrip(self) -> None:
        lead = self.add_person("lead")
        team = self.add_team("ops", "Field Ops", lead_id=lead)
        self.add_person("worker", "Worker", team_id=team)
        row = self.conn.execute(
            "SELECT team_id FROM people WHERE id = 'per_worker'"
        ).fetchone()
        self.assertEqual(row["team_id"], team)
        team_row = self.conn.execute(
            "SELECT lead_id, active FROM teams WHERE id = %s", (team,)
        ).fetchone()
        self.assertEqual(team_row["lead_id"], lead)
        self.assertTrue(team_row["active"])


class TeamItemsTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user1 = self.add_person("user1", "User 1")
        self.user2 = self.add_person("user2", "User 2")
        self.ops = self.add_team("ops", "Field Ops", lead_id=self.user1)
        self.office = self.add_team("office", "Office")
        self.archived = self.add_team("archived", "Archived", active=False)
        self.task = self.add_type("Task")["id"]

    def test_create_item_with_team_returns_team_fields(self) -> None:
        item = self.make_item(self.task, "Pump check", team_id=self.ops)
        self.assertEqual(item["team_id"], self.ops)
        self.assertEqual(item["team_name"], "Field Ops")
        self.assertEqual(item["owner_id"], None)
        plain = self.make_item(self.task, "No team")
        self.assertIsNone(plain["team_id"])
        self.assertIsNone(plain["team_name"])
        with_owner = self.make_item(
            self.task, "Team + owner", team_id=self.ops, owner_id=self.user1
        )
        self.assertEqual(with_owner["team_id"], self.ops)
        self.assertEqual(with_owner["owner_id"], self.user1)

    def test_create_item_rejects_unknown_or_inactive_team(self) -> None:
        with self.assertRaises(work.WorkError) as ctx:
            self.make_item(self.task, "Bad", team_id="tm_missing")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("unknown team", str(ctx.exception))
        with self.assertRaises(work.WorkError) as ctx:
            self.make_item(self.task, "Inactive", team_id=self.archived)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("not active", str(ctx.exception))
        count = self.conn.execute("SELECT count(*) AS n FROM work_items").fetchone()
        self.assertEqual(count["n"], 0)

    def test_update_item_team_set_change_clear_and_validation(self) -> None:
        item = self.make_item(self.task, "Task")
        updated = work.update_item(self.conn, item["id"], {"team_id": self.ops})
        self.assertEqual(updated["team_id"], self.ops)
        self.assertEqual(updated["team_name"], "Field Ops")
        moved = work.update_item(self.conn, item["id"], {"team_id": self.office})
        self.assertEqual(moved["team_id"], self.office)
        self.assertEqual(moved["team_name"], "Office")
        # Unrelated edits keep the team.
        renamed = work.update_item(self.conn, item["id"], {"title": "Renamed"})
        self.assertEqual(renamed["team_id"], self.office)
        self.assertEqual(renamed["team_name"], "Office")
        cleared = work.update_item(self.conn, item["id"], {"team_id": None})
        self.assertIsNone(cleared["team_id"])
        self.assertIsNone(cleared["team_name"])
        self.assertEqual(
            [e["action"] for e in cleared["events"]],
            ["updated", "updated", "updated", "updated", "created"],
        )
        with self.assertRaises(work.WorkError) as ctx:
            work.update_item(self.conn, item["id"], {"team_id": "tm_missing"})
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(work.WorkError) as ctx:
            work.update_item(self.conn, item["id"], {"team_id": self.archived})
        self.assertEqual(ctx.exception.status_code, 400)
        unchanged = work.get_item(self.conn, item["id"])
        self.assertIsNone(unchanged["team_id"])

    def _build(self) -> dict[str, str]:
        ids: dict[str, str] = {}
        due = FIXED_TODAY + timedelta(days=1)
        specs = [
            ("ops_u1", self.ops, self.user1, "high", due),
            ("ops_u2", self.ops, self.user2, "normal", due),
            ("office_u1", self.office, self.user1, "high", due),
            ("none_u1", None, self.user1, "low", due),
            ("ops_queue", self.ops, None, "normal", FIXED_TODAY - timedelta(days=1)),
        ]
        for key, team, owner, priority, when in specs:
            item = self.make_item(
                self.task,
                key,
                team_id=team,
                owner_id=owner,
                priority=priority,
                due_on=when,
            )
            ids[key] = item["id"]
        return ids

    def test_list_items_team_filter_combinations(self) -> None:
        ids = self._build()
        listed = work.list_items(self.conn, today=FIXED_TODAY, team_id=self.ops)
        self.assertEqual(
            {item["id"] for item in listed["items"]},
            {ids["ops_u1"], ids["ops_u2"], ids["ops_queue"]},
        )
        self.assertEqual(listed["total"], 3)
        self.assertTrue(
            all(item["team_id"] == self.ops for item in listed["items"])
        )
        combined = work.list_items(
            self.conn,
            today=FIXED_TODAY,
            team_id=self.ops,
            owner_id=self.user1,
            priority="high",
        )
        self.assertEqual([item["id"] for item in combined["items"]], [ids["ops_u1"]])
        self.assertEqual(combined["total"], 1)
        office = work.list_items(
            self.conn,
            today=FIXED_TODAY,
            team_id=self.office,
            order="priority",
        )
        self.assertEqual([item["id"] for item in office["items"]], [ids["office_u1"]])
        queue = work.list_items(self.conn, today=FIXED_TODAY, queue="team")
        self.assertEqual([item["id"] for item in queue["items"]], [ids["ops_queue"]])
        self.assertEqual(queue["total"], 1)
        self.assertEqual(
            work.list_items(
                self.conn, today=FIXED_TODAY, team_id=self.office, queue="team"
            )["total"],
            0,
        )
        self.assertEqual(
            work.list_items(
                self.conn, today=FIXED_TODAY, team_id=self.ops, queue="team"
            )["total"],
            1,
        )
        with self.assertRaises(work.WorkError) as ctx:
            work.list_items(self.conn, today=FIXED_TODAY, queue="bogus")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(
            work.list_items(self.conn, today=FIXED_TODAY, view="all")["total"], 5
        )
        with self.assertRaises(work.WorkError) as ctx:
            work.list_items(self.conn, today=FIXED_TODAY, team_id="tm_missing")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_overview_team_filter(self) -> None:
        ids = self._build()
        overview = work.overview(self.conn, today=FIXED_TODAY, team_id=self.ops)
        self.assertEqual(overview["counts"]["open_total"], 3)
        self.assertEqual(overview["counts"]["overdue"], 1)
        self.assertEqual(
            [item["id"] for item in overview["buckets"]["overdue"]],
            [ids["ops_queue"]],
        )
        self.assertEqual(
            {item["id"] for item in overview["buckets"]["next_7_days"]},
            {ids["ops_u1"], ids["ops_u2"]},
        )
        self.assertTrue(
            all(item["team_id"] == self.ops for item in overview["buckets"]["next_7_days"])
        )
        combined = work.overview(
            self.conn, today=FIXED_TODAY, team_id=self.ops, owner_id=self.user1
        )
        self.assertEqual(combined["counts"]["open_total"], 1)
        self.assertEqual(combined["counts"]["overdue"], 0)
        self.assertEqual(
            [item["id"] for item in combined["buckets"]["next_7_days"]],
            [ids["ops_u1"]],
        )
        all_teams = work.overview(self.conn, today=FIXED_TODAY)
        self.assertEqual(all_teams["counts"]["open_total"], 5)
        with self.assertRaises(work.WorkError) as ctx:
            work.overview(self.conn, today=FIXED_TODAY, team_id="tm_missing")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_people_list_includes_team_fields(self) -> None:
        self.add_person("member1", "A Member", "Site Manager", team_id=self.ops)
        self.add_person("member2", "B Member", "Tech", team_id=self.office)
        self.add_person("solo", "C Solo", "Ops")
        self.add_person("gone", "D Gone", team_id=self.ops, active=False)
        people = {row["id"]: row for row in work.list_people(self.conn)}
        expected = {
            "per_user1", "per_user2", "per_member1", "per_member2", "per_solo",
        }
        self.assertEqual(set(people), expected)
        self.assertEqual(people["per_member1"]["team_id"], self.ops)
        self.assertEqual(people["per_member1"]["team_name"], "Field Ops")
        self.assertEqual(people["per_member2"]["team_name"], "Office")
        self.assertIsNone(people["per_solo"]["team_id"])
        self.assertIsNone(people["per_solo"]["team_name"])
        self.assertEqual(
            set(people["per_member1"]),
            {"id", "name", "title", "email", "team_id", "team_name"},
        )


class TeamsApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.admin = self.add_user("admin", role="admin")
        self.login(self.client, self.admin)
        self.person = self.add_person("worker", "Worker One")
        self.ops = self.add_team("ops", "Field Ops", lead_id=self.person)
        self.archived = self.add_team("archived", "Archived", active=False)
        self.type_id = self.add_type("Task")["id"]

    def test_api_item_team_fields_and_validation(self) -> None:
        due = (FIXED_TODAY + timedelta(days=1)).isoformat()
        created = self.client.post(
            "/api/items",
            json={
                "type_id": self.type_id,
                "title": "Check pump",
                "team_id": self.ops,
                "due_on": due,
            },
        )
        self.assertEqual(created.status_code, 201)
        item_id = created.json()["id"]
        self.assertEqual(created.json()["team_id"], self.ops)
        self.assertEqual(created.json()["team_name"], "Field Ops")

        bad_create = self.client.post(
            "/api/items",
            json={"type_id": self.type_id, "title": "Bad", "team_id": "tm_missing"},
        )
        self.assertEqual(bad_create.status_code, 400)
        inactive_create = self.client.post(
            "/api/items",
            json={"type_id": self.type_id, "title": "Bad", "team_id": self.archived},
        )
        self.assertEqual(inactive_create.status_code, 400)

        patched = self.client.patch(f"/api/items/{item_id}", json={"team_id": None})
        self.assertEqual(patched.status_code, 200)
        self.assertIsNone(patched.json()["team_id"])
        self.assertIsNone(patched.json()["team_name"])
        restored = self.client.patch(
            f"/api/items/{item_id}", json={"team_id": self.ops}
        )
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["team_name"], "Field Ops")
        bad_patch = self.client.patch(
            f"/api/items/{item_id}", json={"team_id": "tm_missing"}
        )
        self.assertEqual(bad_patch.status_code, 400)
        inactive_patch = self.client.patch(
            f"/api/items/{item_id}", json={"team_id": self.archived}
        )
        self.assertEqual(inactive_patch.status_code, 400)

        self.make_item(self.type_id, "Other", team_id=self.ops)
        self.make_item(self.type_id, "Loose")
        listed = self.client.get("/api/items", params={"team_id": self.ops})
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["total"], 2)
        self.assertEqual(listed.json()["items"][0]["team_id"], self.ops)
        self.assertEqual(listed.json()["items"][0]["team_name"], "Field Ops")
        bad_list = self.client.get("/api/items", params={"team_id": "tm_missing"})
        self.assertEqual(bad_list.status_code, 400)
        overview = self.client.get(
            "/api/overview",
            params={"team_id": self.ops, "today": FIXED_TODAY.isoformat()},
        )
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.json()["counts"]["open_total"], 2)
        team_names = {
            item["team_name"] for item in overview.json()["buckets"]["next_7_days"]
        }
        self.assertEqual(team_names, {"Field Ops"})
        bad_overview = self.client.get(
            "/api/overview", params={"team_id": "tm_missing"}
        )
        self.assertEqual(bad_overview.status_code, 400)

        owned = self.make_item(
            self.type_id, "Assigned", team_id=self.ops, owner_id=self.person
        )
        self.assertIsNotNone(owned["id"])
        queue = self.client.get(
            "/api/items",
            params={"queue": "team", "team_id": self.ops},
        )
        self.assertEqual(queue.status_code, 200, queue.text)
        self.assertEqual(queue.json()["total"], 2)
        self.assertTrue(all(i["owner_id"] is None for i in queue.json()["items"]))
        bad_queue = self.client.get("/api/items", params={"queue": "bogus"})
        self.assertEqual(bad_queue.status_code, 400)

    def test_api_people_team_fields(self) -> None:
        self.add_person("member", "Team Member", "Tech", team_id=self.ops)
        response = self.client.get("/api/people")
        self.assertEqual(response.status_code, 200)
        people = {row["id"]: row for row in response.json()["people"]}
        self.assertEqual(people["per_member"]["team_id"], self.ops)
        self.assertEqual(people["per_member"]["team_name"], "Field Ops")
        self.assertIsNone(people["per_worker"]["team_id"])
        self.assertNotIn("per_admin", people)
        self.add_person("loner", "Loner")
        people = {row["id"]: row for row in self.client.get("/api/people").json()["people"]}
        self.assertIsNone(people["per_loner"]["team_id"])
        self.assertIsNone(people["per_loner"]["team_name"])
