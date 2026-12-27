"""Admin people endpoints: read for any role, mutations admin/manager."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

PERSON_FIELDS = {
    "id",
    "name",
    "title",
    "email",
    "active",
    "team_id",
    "team_name",
    "linked_user_id",
    "open_count",
    "overdue_count",
}


class AdminPeopleApiTests(DBTestCase):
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

    def test_list_people_any_role_fields_ordering_and_links(self) -> None:
        ops = self.add_team("ops", "Field Ops")
        self.add_person("zoe", "Zoe", "Technician", active=True)
        self.add_person("ana", "Ana", "Dispatcher", active=False)
        self.add_person("mark", "Mark", "Lead", active=True, team_id=ops)
        linked = self.add_user(
            "zoelogin", role="member", email="zoe.login@example.com",
            person_id="per_zoe",
        )
        self.client = self._client_for("viewer", "viewer")
        response = self.client.get("/api/admin/people")
        self.assertEqual(response.status_code, 200, response.text)
        people = response.json()["people"]
        self.assertEqual([p["name"] for p in people], ["Ana", "Mark", "Zoe"])
        for person in people:
            self.assertEqual(set(person), PERSON_FIELDS)
        ana, mark, zoe = people
        self.assertFalse(ana["active"])
        self.assertIsNone(ana["team_id"])
        self.assertIsNone(ana["team_name"])
        self.assertIsNone(ana["linked_user_id"])
        self.assertEqual(mark["team_id"], ops)
        self.assertEqual(mark["team_name"], "Field Ops")
        self.assertIsNone(mark["linked_user_id"])
        self.assertEqual(zoe["linked_user_id"], linked["id"])
        self.assertEqual(zoe["open_count"], 0)
        self.assertEqual(zoe["overdue_count"], 0)

        member = self._client_for("member1", "member")
        self.assertEqual(member.get("/api/admin/people").status_code, 200)
        anonymous = TestClient(self.app)
        self.assertEqual(anonymous.get("/api/admin/people").status_code, 401)

        # Existing picker list stays active-only with team fields.
        picker = self.client.get("/api/people").json()["people"]
        self.assertEqual([p["name"] for p in picker], ["Mark", "Zoe"])
        self.assertEqual(
            set(picker[0]), {"id", "name", "title", "email", "team_id", "team_name"}
        )

    def test_list_people_counts_are_real(self) -> None:
        self.add_person("mark", "Mark")
        self.add_person("other", "Other")
        past = self.today - timedelta(days=1)
        future = self.today + timedelta(days=3)
        self.make_item(self.type_id, "Overdue open", owner_id="per_mark", due_on=past)
        in_progress = self.make_item(
            self.type_id, "In progress future", owner_id="per_mark", due_on=future
        )
        blocked = self.make_item(
            self.type_id, "Blocked today", owner_id="per_mark", due_on=self.today
        )
        for item, state in ((in_progress, "in_progress"), (blocked, "blocked")):
            self.conn.execute(
                "UPDATE work_items SET state = %s WHERE id = %s",
                (state, item["id"]),
            )
        self.make_item(self.type_id, "Open unscheduled", owner_id="per_mark")
        done = self.make_item(
            self.type_id, "Done overdue", owner_id="per_mark", due_on=past
        )
        self.conn.execute(
            "UPDATE work_items SET state = 'done' WHERE id = %s", (done["id"],)
        )
        cancelled = self.make_item(
            self.type_id, "Cancelled overdue", owner_id="per_mark", due_on=past
        )
        self.conn.execute(
            "UPDATE work_items SET state = 'cancelled' WHERE id = %s",
            (cancelled["id"],),
        )
        self.make_item(self.type_id, "Other person", owner_id="per_other", due_on=past)

        people = {
            p["name"]: p for p in self.client.get("/api/admin/people").json()["people"]
        }
        self.assertEqual(people["Mark"]["open_count"], 4)
        self.assertEqual(people["Mark"]["overdue_count"], 1)
        self.assertEqual(people["Other"]["open_count"], 1)
        self.assertEqual(people["Other"]["overdue_count"], 1)

    def test_create_person_validation_and_roles(self) -> None:
        ops = self.add_team("ops", "Field Ops")
        archived = self.add_team("archived", "Archived", active=False)
        self.add_person("existing", "Existing", email="mark@example.com")
        response = self.client.post(
            "/api/admin/people",
            json={
                "name": "  New Person  ",
                "title": "  Field Tech ",
                "email": "  New.Person@Example.COM ",
                "team_id": ops,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        person = response.json()["person"]
        self.assertEqual(set(person), PERSON_FIELDS)
        self.assertTrue(person["id"])
        self.assertEqual(person["name"], "New Person")
        self.assertEqual(person["title"], "Field Tech")
        self.assertEqual(person["email"], "new.person@example.com")
        self.assertEqual(person["team_id"], ops)
        self.assertEqual(person["team_name"], "Field Ops")
        self.assertTrue(person["active"])
        self.assertIsNone(person["linked_user_id"])
        row = self.conn.execute(
            "SELECT * FROM people WHERE id = %s", (person["id"],)
        ).fetchone()
        self.assertEqual(row["email"], "new.person@example.com")
        self.assertTrue(row["active"])

        minimal = self.client.post("/api/admin/people", json={"name": "Solo"})
        self.assertEqual(minimal.status_code, 201, minimal.text)
        solo = minimal.json()["person"]
        self.assertIsNone(solo["title"])
        self.assertIsNone(solo["email"])
        self.assertIsNone(solo["team_id"])
        self.assertTrue(solo["active"])

        blank = self.client.post(
            "/api/admin/people",
            json={"name": "Blank", "title": "   ", "email": "  "},
        )
        self.assertEqual(blank.status_code, 201, blank.text)
        self.assertIsNone(blank.json()["person"]["title"])
        self.assertIsNone(blank.json()["person"]["email"])

        for payload in (
            {},
            {"name": "   "},
            {"name": "x" * 101},
            {"name": "Long Title", "title": "x" * 101},
            {"name": "Bad Email", "email": "not-an-email"},
            {"name": "Bad Email 2", "email": "a@b"},
            {"name": "Bad Team", "team_id": "tm_missing"},
            {"name": "Inactive Team", "team_id": archived},
        ):
            bad = self.client.post("/api/admin/people", json=payload)
            self.assertEqual(bad.status_code, 400, f"{payload}: {bad.text}")

        duplicate = self.client.post(
            "/api/admin/people",
            json={"name": "Dup", "email": " MARK@example.com "},
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)

        manager = self._client_for("manager1", "manager")
        allowed = manager.post("/api/admin/people", json={"name": "Managed person"})
        self.assertEqual(allowed.status_code, 201, allowed.text)
        self.assertEqual(allowed.json()["person"]["name"], "Managed person")
        for role in ("member", "viewer"):
            denied = self._client_for(f"{role}user", role).post(
                "/api/admin/people", json={"name": "Nope"}
            )
            self.assertEqual(denied.status_code, 403, role)
        anonymous = TestClient(self.app).post(
            "/api/admin/people", json={"name": "Nope"}
        )
        self.assertEqual(anonymous.status_code, 401)

    def test_patch_person_partial_team_active_and_validation(self) -> None:
        ops = self.add_team("ops", "Field Ops")
        other = self.add_team("other", "Other Team")
        archived = self.add_team("archived", "Archived", active=False)
        person_id = self.add_person(
            "mark", "Mark", "Lead", email="mark@example.com", team_id=ops
        )
        self.add_person("zoe", "Zoe", email="zoe@example.com")

        renamed = self.client.patch(
            f"/api/admin/people/{person_id}",
            json={"name": "  Marcus  ", "title": " Senior Lead "},
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        person = renamed.json()["person"]
        self.assertEqual(person["name"], "Marcus")
        self.assertEqual(person["title"], "Senior Lead")
        self.assertEqual(person["email"], "mark@example.com")
        self.assertEqual(person["team_id"], ops)

        cleared = self.client.patch(
            f"/api/admin/people/{person_id}", json={"title": None}
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["person"]["title"])
        empty_title = self.client.patch(
            f"/api/admin/people/{person_id}", json={"title": "  "}
        )
        self.assertIsNone(empty_title.json()["person"]["title"])

        moved = self.client.patch(
            f"/api/admin/people/{person_id}", json={"team_id": other}
        )
        self.assertEqual(moved.status_code, 200)
        self.assertEqual(moved.json()["person"]["team_id"], other)
        self.assertEqual(moved.json()["person"]["team_name"], "Other Team")
        no_team = self.client.patch(
            f"/api/admin/people/{person_id}", json={"team_id": None}
        )
        self.assertEqual(no_team.status_code, 200)
        self.assertIsNone(no_team.json()["person"]["team_id"])
        self.assertIsNone(no_team.json()["person"]["team_name"])

        cleared_email = self.client.patch(
            f"/api/admin/people/{person_id}", json={"email": ""}
        )
        self.assertEqual(cleared_email.status_code, 200)
        self.assertIsNone(cleared_email.json()["person"]["email"])

        deactivated = self.client.patch(
            f"/api/admin/people/{person_id}", json={"active": False}
        )
        self.assertEqual(deactivated.status_code, 200)
        self.assertFalse(deactivated.json()["person"]["active"])
        self.assertEqual(deactivated.json()["person"]["name"], "Marcus")
        picker = self.client.get("/api/people").json()["people"]
        self.assertNotIn(person_id, [p["id"] for p in picker])
        admin_list = self.client.get("/api/admin/people").json()["people"]
        self.assertIn(person_id, [p["id"] for p in admin_list])

        reactivated = self.client.patch(
            f"/api/admin/people/{person_id}", json={"active": True}
        )
        self.assertEqual(reactivated.status_code, 200)
        self.assertTrue(reactivated.json()["person"]["active"])
        picker = self.client.get("/api/people").json()["people"]
        self.assertIn(person_id, [p["id"] for p in picker])

        same_email = self.client.patch(
            f"/api/admin/people/{person_id}", json={"email": " ZOE@Example.com "}
        )
        self.assertEqual(same_email.status_code, 409, same_email.text)
        own_email = self.client.patch(
            f"/api/admin/people/{person_id}", json={"email": "new@example.com"}
        )
        self.assertEqual(own_email.status_code, 200)
        self.assertEqual(own_email.json()["person"]["email"], "new@example.com")
        same_own = self.client.patch(
            f"/api/admin/people/{person_id}", json={"email": "NEW@example.com"}
        )
        self.assertEqual(same_own.status_code, 200)

        for payload in (
            {"name": ""},
            {"name": "x" * 101},
            {"title": "x" * 101},
            {"email": "nope"},
            {"active": None},
            {"team_id": "tm_missing"},
            {"team_id": archived},
        ):
            bad = self.client.patch(
                f"/api/admin/people/{person_id}", json=payload
            )
            self.assertEqual(bad.status_code, 400, f"{payload}: {bad.text}")

        missing = self.client.patch(
            "/api/admin/people/per_missing", json={"name": "X"}
        )
        self.assertEqual(missing.status_code, 404)

        manager = self._client_for("manager1", "manager")
        managed = manager.patch(
            f"/api/admin/people/{person_id}", json={"title": "Managed"}
        )
        self.assertEqual(managed.status_code, 200, managed.text)
        self.assertEqual(managed.json()["person"]["title"], "Managed")
        for role in ("member", "viewer"):
            denied = self._client_for(f"{role}user", role).patch(
                f"/api/admin/people/{person_id}", json={"name": "Nope"}
            )
            self.assertEqual(denied.status_code, 403, role)

    def test_deactivated_person_rows_kept_with_owned_items(self) -> None:
        person_id = self.add_person("mark", "Mark")
        item = self.make_item(self.type_id, "Kept", owner_id=person_id)
        self.client.patch(f"/api/admin/people/{person_id}", json={"active": False})
        item_row = self.conn.execute(
            "SELECT owner_id FROM work_items WHERE id = %s", (item["id"],)
        ).fetchone()
        self.assertEqual(item_row["owner_id"], person_id)
        people = self.client.get("/api/admin/people").json()["people"]
        mark = next(p for p in people if p["id"] == person_id)
        self.assertFalse(mark["active"])
        self.assertEqual(mark["open_count"], 1)
