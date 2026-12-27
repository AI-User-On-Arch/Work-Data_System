"""Admin teams endpoints: read any role, manage admin/manager (Teams page)."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from backend.app import auth
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

TEAM_FIELDS = {
    "id",
    "name",
    "lead_id",
    "lead_name",
    "active",
    "created_at",
    "member_count",
    "open_count",
    "overdue_count",
}


class AdminTeamsApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.client = TestClient(self.app)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.login(self.client, self.admin)
        self.type_id = self.add_type("Task")["id"]
        self.today = date.today()

    def _client_for(self, key: str, role: str) -> TestClient:
        user = self.add_user(key, role=role, name=key.title())
        client = TestClient(self.app)
        self.login(client, user)
        return client

    def _set_state(self, item_id: str, state: str) -> None:
        self.conn.execute(
            "UPDATE work_items SET state = %s WHERE id = %s", (state, item_id)
        )

    def test_list_teams_any_role_fields_ordering_and_counts(self) -> None:
        lead = self.add_person("lead", "Lee Lead")
        self.add_team("zebra", "Zebra Crew", lead_id=lead)
        ops = self.add_team("ops", "Field Ops")
        self.add_person("p1", "P One", team_id=ops)
        self.add_person("p2", "P Two", team_id=ops)
        self.add_person("p3", "P Gone", team_id=ops, active=False)

        past = self.today - timedelta(days=1)
        future = self.today + timedelta(days=3)
        self.make_item(self.type_id, "Open unscheduled", team_id=ops)
        self.make_item(self.type_id, "Due today", team_id=ops, due_on=self.today)
        in_progress = self.make_item(
            self.type_id, "Past due active", team_id=ops, due_on=past
        )
        blocked = self.make_item(
            self.type_id, "Blocked future", team_id=ops, due_on=future
        )
        for item, state in ((in_progress, "in_progress"), (blocked, "blocked")):
            self._set_state(item["id"], state)
        done = self.make_item(self.type_id, "Done past", team_id=ops, due_on=past)
        cancelled = self.make_item(
            self.type_id, "Cancelled past", team_id=ops, due_on=past
        )
        for item, state in ((done, "done"), (cancelled, "cancelled")):
            self._set_state(item["id"], state)
        self.conn.execute("UPDATE teams SET active = FALSE WHERE id = %s", (ops,))

        viewer = self._client_for("viewer", "viewer")
        response = viewer.get("/api/admin/teams")
        self.assertEqual(response.status_code, 200, response.text)
        teams = response.json()["teams"]
        self.assertEqual([t["name"] for t in teams], ["Field Ops", "Zebra Crew"])
        for team in teams:
            self.assertEqual(set(team), TEAM_FIELDS)
            self.assertIsInstance(team["created_at"], str)
        field_ops, zebra = teams
        self.assertFalse(field_ops["active"])
        self.assertIsNone(field_ops["lead_id"])
        self.assertIsNone(field_ops["lead_name"])
        self.assertEqual(field_ops["member_count"], 2)
        self.assertEqual(field_ops["open_count"], 4)
        self.assertEqual(field_ops["overdue_count"], 1)
        self.assertTrue(zebra["active"])
        self.assertEqual(zebra["lead_id"], lead)
        self.assertEqual(zebra["lead_name"], "Lee Lead")
        self.assertEqual(zebra["member_count"], 0)
        self.assertEqual(zebra["open_count"], 0)
        self.assertEqual(zebra["overdue_count"], 0)

        manager = self._client_for("mgr", "manager")
        self.assertEqual(manager.get("/api/admin/teams").status_code, 200)
        anonymous = TestClient(self.app)
        self.assertEqual(anonymous.get("/api/admin/teams").status_code, 401)

    def test_create_team_with_lead_and_members(self) -> None:
        self.assertEqual(auth.validate_role(" manager "), "manager")
        lead = self.add_person("lead", "Lee Lead")
        other = self.add_team("other", "Other Team")
        p1 = self.add_person("p1", "P One", team_id=other)
        p2 = self.add_person("p2", "P Two")
        response = self.client.post(
            "/api/admin/teams",
            json={
                "name": "  Field Ops  ",
                "lead_id": lead,
                "member_ids": [p1, p2],
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        team = response.json()["team"]
        self.assertEqual(set(team), TEAM_FIELDS)
        self.assertEqual(team["name"], "Field Ops")
        self.assertTrue(team["active"])
        self.assertEqual(team["lead_id"], lead)
        self.assertEqual(team["lead_name"], "Lee Lead")
        self.assertEqual(team["member_count"], 2)
        rows = {
            row["id"]: row["team_id"]
            for row in self.conn.execute(
                "SELECT id, team_id FROM people WHERE id = ANY(%s)", ([p1, p2],)
            ).fetchall()
        }
        self.assertEqual(rows, {p1: team["id"], p2: team["id"]})
        teams = {
            t["id"]: t for t in self.client.get("/api/admin/teams").json()["teams"]
        }
        self.assertEqual(teams[other]["member_count"], 0)

        minimal = self.client.post("/api/admin/teams", json={"name": "Solo"})
        self.assertEqual(minimal.status_code, 201, minimal.text)
        solo = minimal.json()["team"]
        self.assertTrue(solo["active"])
        self.assertIsNone(solo["lead_id"])
        self.assertIsNone(solo["lead_name"])
        self.assertEqual(solo["member_count"], 0)

        manager = self._client_for("mgr", "manager")
        by_manager = manager.post("/api/admin/teams", json={"name": "Ops Desk"})
        self.assertEqual(by_manager.status_code, 201, by_manager.text)

    def test_create_team_validation_duplicate_and_roles(self) -> None:
        self.add_team("ops", "Field Ops")
        self.add_person("lead", "Lee Lead")
        inactive = self.add_person("gone", "Gone", active=False)
        member = self.add_person("member", "Member")

        for payload in (
            {},
            {"name": "   "},
            {"name": "x" * 101},
            {"name": 42},
            {"name": "Bad Lead", "lead_id": "per_missing"},
            {"name": "Inactive Lead", "lead_id": inactive},
            {"name": "Bad Lead Type", "lead_id": 7},
            {"name": "Bad Active", "active": "yes"},
            {"name": "Bad Active Null", "active": 0},
            {"name": "Bad Members", "member_ids": member},
            {"name": "Bad Member Type", "member_ids": [123]},
            {"name": "Bad Member Blank", "member_ids": ["  "]},
            {"name": "Unknown Member", "member_ids": [member, "per_missing"]},
            {"name": "Inactive Member", "member_ids": [inactive]},
        ):
            bad = self.client.post("/api/admin/teams", json=payload)
            self.assertEqual(bad.status_code, 400, f"{payload}: {bad.text}")

        for name in ("Field Ops", "  Field Ops  "):
            duplicate = self.client.post("/api/admin/teams", json={"name": name})
            self.assertEqual(duplicate.status_code, 409, duplicate.text)

        for role in ("member", "viewer"):
            denied = self._client_for(f"{role}user", role).post(
                "/api/admin/teams", json={"name": f"Nope {role}"}
            )
            self.assertEqual(denied.status_code, 403, role)
        manager = self._client_for("mgr", "manager")
        manager_people = manager.post("/api/admin/people", json={"name": "Managed"})
        self.assertEqual(manager_people.status_code, 201, manager_people.text)
        anonymous = TestClient(self.app).post(
            "/api/admin/teams", json={"name": "Anon"}
        )
        self.assertEqual(anonymous.status_code, 401)

    def test_patch_team_partial_lead_members_active_and_validation(self) -> None:
        p1 = self.add_person("p1", "P One")
        p2 = self.add_person("p2", "P Two")
        p3 = self.add_person("p3", "P Three")
        p4 = self.add_person("p4", "P Four")
        inactive = self.add_person("gone", "Gone", active=False)
        other = self.add_team("other", "Other Team")
        team_id = self.add_team("ops", "Field Ops", lead_id=p1)
        self.conn.execute(
            "UPDATE people SET team_id = %s WHERE id = ANY(%s)",
            (team_id, [p2, p3]),
        )
        self.add_team("zebra", "Zebra Crew")

        renamed = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"name": "  Ops Renamed  "}
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        team = renamed.json()["team"]
        self.assertEqual(team["name"], "Ops Renamed")
        self.assertEqual(team["lead_id"], p1)
        self.assertEqual(team["member_count"], 2)

        cleared = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"lead_id": None}
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["team"]["lead_id"])
        self.assertIsNone(cleared.json()["team"]["lead_name"])
        lead = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"lead_id": p3}
        )
        self.assertEqual(lead.status_code, 200)
        self.assertEqual(lead.json()["team"]["lead_id"], p3)
        self.assertEqual(lead.json()["team"]["lead_name"], "P Three")

        # Full roster replacement: listed people move in, unlisted members leave.
        self.conn.execute(
            "UPDATE people SET team_id = %s WHERE id = %s", (other, p4)
        )
        moved = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"member_ids": [p4, p1]}
        )
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(moved.json()["team"]["member_count"], 2)
        owners = {
            row["id"]: row["team_id"]
            for row in self.conn.execute(
                "SELECT id, team_id FROM people WHERE id = ANY(%s)",
                ([p1, p2, p3, p4],),
            ).fetchall()
        }
        self.assertEqual(
            owners, {p1: team_id, p2: None, p3: None, p4: team_id}
        )
        teams = {
            t["id"]: t for t in self.client.get("/api/admin/teams").json()["teams"]
        }
        self.assertEqual(teams[other]["member_count"], 0)

        cleared_members = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"member_ids": []}
        )
        self.assertEqual(cleared_members.status_code, 200)
        self.assertEqual(cleared_members.json()["team"]["member_count"], 0)
        null_members = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"member_ids": None}
        )
        self.assertEqual(null_members.status_code, 200)
        self.assertEqual(null_members.json()["team"]["member_count"], 0)

        deactivated = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"active": False}
        )
        self.assertEqual(deactivated.status_code, 200)
        self.assertFalse(deactivated.json()["team"]["active"])
        listed = self.client.get("/api/admin/teams").json()["teams"]
        self.assertIn(team_id, [t["id"] for t in listed])
        blocked_item = self.client.post(
            "/api/items",
            json={"type_id": self.type_id, "title": "Nope", "team_id": team_id},
        )
        self.assertEqual(blocked_item.status_code, 400)
        reactivated = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"active": True}
        )
        self.assertEqual(reactivated.status_code, 200)
        self.assertTrue(reactivated.json()["team"]["active"])

        dup = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"name": " Zebra Crew "}
        )
        self.assertEqual(dup.status_code, 409, dup.text)
        same_name = self.client.patch(
            f"/api/admin/teams/{team_id}", json={"name": "Ops Renamed"}
        )
        self.assertEqual(same_name.status_code, 200)

        for payload in (
            {"name": ""},
            {"name": "x" * 101},
            {"lead_id": "per_missing"},
            {"lead_id": inactive},
            {"active": None},
            {"active": "no"},
            {"member_ids": "nope"},
            {"member_ids": ["per_missing"]},
            {"member_ids": [inactive]},
        ):
            bad = self.client.patch(
                f"/api/admin/teams/{team_id}", json=payload
            )
            self.assertEqual(bad.status_code, 400, f"{payload}: {bad.text}")

        missing = self.client.patch(
            "/api/admin/teams/tm_missing", json={"name": "Ghost"}
        )
        self.assertEqual(missing.status_code, 404)
        deleted = self.client.delete(f"/api/admin/teams/{team_id}")
        self.assertEqual(deleted.status_code, 405)

        manager = self._client_for("mgr", "manager")
        by_manager = manager.patch(
            f"/api/admin/teams/{team_id}", json={"name": "Manager Rename"}
        )
        self.assertEqual(by_manager.status_code, 200, by_manager.text)
        for role in ("member", "viewer"):
            denied = self._client_for(f"{role}user", role).patch(
                f"/api/admin/teams/{team_id}", json={"name": "Nope"}
            )
            self.assertEqual(denied.status_code, 403, role)
