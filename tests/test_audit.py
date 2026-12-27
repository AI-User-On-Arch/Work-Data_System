"""Admin audit log: logged mutations, API permissions, filters and paging."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg import Error as DatabaseError

from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class AuditApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.member = self.add_user("member", role="member", name="Member")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")

    def _client(self, user: dict | None = None) -> TestClient:
        client = TestClient(self.app)
        if user is not None:
            self.login(client, user)
        return client

    def _audit(self, client: TestClient, query: str = "") -> dict:
        response = client.get(f"/api/admin/audit{query}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_admin_mutations_logged_and_audit_is_append_only(self) -> None:
        client = self._client(self.admin)
        person = client.post(
            "/api/admin/people",
            json={
                "name": "Person One",
                "title": "Tech",
                "email": "person1@example.com",
            },
        )
        self.assertEqual(person.status_code, 201, person.text)
        person_id = person.json()["person"]["id"]
        updated_person = client.patch(
            f"/api/admin/people/{person_id}",
            json={"name": "Person Renamed", "title": "Senior Tech"},
        )
        self.assertEqual(updated_person.status_code, 200, updated_person.text)

        created_user = client.post(
            "/api/admin/users",
            json={
                "email": "new@example.com",
                "name": "New User",
                "role": "member",
                "password": "newpass1234",
                "person_id": person_id,
            },
        )
        self.assertEqual(created_user.status_code, 201, created_user.text)
        user_id = created_user.json()["user"]["id"]
        role_changed = client.patch(
            f"/api/admin/users/{user_id}", json={"role": "manager"}
        )
        self.assertEqual(role_changed.status_code, 200, role_changed.text)
        active_changed = client.patch(
            f"/api/admin/users/{user_id}", json={"active": False}
        )
        self.assertEqual(active_changed.status_code, 200, active_changed.text)
        reset = client.post(f"/api/admin/users/{user_id}/reset-password")
        self.assertEqual(reset.status_code, 200, reset.text)
        generated = reset.json()["generated_password"]

        team = client.post(
            "/api/admin/teams",
            json={
                "name": "Crew",
                "lead_id": person_id,
                "member_ids": [person_id],
            },
        )
        self.assertEqual(team.status_code, 201, team.text)
        team_id = team.json()["team"]["id"]
        team_edit = client.patch(
            f"/api/admin/teams/{team_id}",
            json={
                "name": "Crew Two",
                "lead_id": None,
                "member_ids": [],
            },
        )
        self.assertEqual(team_edit.status_code, 200, team_edit.text)
        team_assign = client.patch(
            f"/api/admin/teams/{team_id}",
            json={"lead_id": person_id, "member_ids": [person_id]},
        )
        self.assertEqual(team_assign.status_code, 200, team_assign.text)
        deactivate_person = client.patch(
            f"/api/admin/people/{person_id}", json={"active": False}
        )
        self.assertEqual(deactivate_person.status_code, 200, deactivate_person.text)

        body = self._audit(client, "?limit=200")
        self.assertEqual(body["limit"], 200)
        self.assertEqual(body["offset"], 0)
        entries = body["items"]
        self.assertEqual(body["total"], len(entries))
        actions = [entry["action"] for entry in entries]
        expected = {
            "person.created",
            "person.updated",
            "person.deactivated",
            "user.created",
            "user.role_changed",
            "user.active_changed",
            "user.password_reset",
            "team.created",
            "team.updated",
            "team.lead_changed",
            "team.members_changed",
        }
        self.assertTrue(expected.issubset(set(actions)), actions)
        expected_keys = {
            "id",
            "at",
            "actor_label",
            "action",
            "entity_kind",
            "entity_id",
            "details",
        }
        for entry in entries:
            self.assertEqual(set(entry), expected_keys)
            self.assertEqual(entry["actor_label"], "Admin")
        by_action = {}
        for entry in entries:
            by_action.setdefault(entry["action"], []).append(entry)

        role_entry = next(
            e
            for e in by_action["user.role_changed"]
            if e["entity_id"] == user_id
        )
        self.assertEqual(role_entry["entity_kind"], "user")
        self.assertEqual(role_entry["details"], {"from": "member", "to": "manager"})
        active_entry = by_action["user.active_changed"][0]
        self.assertEqual(active_entry["details"], {"from": True, "to": False})
        person_change = by_action["person.updated"][0]
        self.assertEqual(
            person_change["details"]["changes"]["name"],
            {"from": "Person One", "to": "Person Renamed"},
        )
        self.assertEqual(
            person_change["details"]["changes"]["title"],
            {"from": "Tech", "to": "Senior Tech"},
        )
        created_entry = by_action["user.created"][0]
        self.assertEqual(created_entry["details"]["email"], "new@example.com")
        self.assertEqual(created_entry["details"]["role"], "member")
        self.assertEqual(created_entry["details"]["person_id"], person_id)
        members_added = [
            e for e in by_action["team.members_changed"]
            if e["details"]["added"] == [person_id]
        ]
        self.assertTrue(members_added)
        members_removed = [
            e for e in by_action["team.members_changed"]
            if e["details"]["removed"] == [person_id]
        ]
        self.assertTrue(members_removed)
        leads = by_action["team.lead_changed"]
        self.assertTrue(
            any(e["details"] == {"from": person_id, "to": None} for e in leads)
        )
        self.assertTrue(
            any(e["details"] == {"from": None, "to": person_id} for e in leads)
        )

        serialized = json.dumps(entries)
        self.assertNotIn(generated, serialized)
        for entry in entries:
            self.assertNotIn("password_hash", json.dumps(entry))
            details = entry["details"]
            if isinstance(details, dict):
                for key in details:
                    self.assertNotIn("password", key.lower())

        # Failed mutation is not logged.
        before = body["total"]
        failed = client.post(
            "/api/admin/users",
            json={
                "email": "not-an-email",
                "name": "Bad",
                "role": "member",
                "password": "newpass1234",
            },
        )
        self.assertEqual(failed.status_code, 400, failed.text)
        self.assertEqual(self._audit(client)["total"], before)

        # Trigger keeps the table append-only.
        first_id = entries[0]["id"]
        with self.assertRaises(DatabaseError):
            self.conn.execute(
                "UPDATE audit_log SET action = 'tampered' WHERE id = %s",
                (first_id,),
            )
        with self.assertRaises(DatabaseError):
            self.conn.execute("DELETE FROM audit_log WHERE id = %s", (first_id,))
        self.assertEqual(self._audit(client)["total"], before)

    def test_impersonation_switch_and_return_logged_as_tester(self) -> None:
        target = self.add_user("target", role="member", name="Target User")
        tester = self.add_user("tester", role="viewer", name="Tester", is_tester=True)
        ctx = patch.dict(os.environ, {"WD_TEST_MODE": "true"})
        ctx.start()
        self.addCleanup(ctx.stop)
        app = create_app(database_url=TEST_DATABASE_URL)
        tester_client = TestClient(app)
        self.login(tester_client, tester)

        switched = tester_client.post(
            "/api/test/switch", json={"user_id": target["id"]}
        )
        self.assertEqual(switched.status_code, 200, switched.text)
        returned = tester_client.post("/api/test/return")
        self.assertEqual(returned.status_code, 200, returned.text)

        admin_client = self._client(self.admin)
        entries = self._audit(admin_client)["items"]
        switched_entry = next(
            e for e in entries if e["action"] == "impersonation.switched"
        )
        returned_entry = next(
            e for e in entries if e["action"] == "impersonation.returned"
        )
        for entry in (switched_entry, returned_entry):
            self.assertEqual(entry["actor_label"], "Tester")
            self.assertEqual(entry["entity_kind"], "user")
            self.assertEqual(entry["entity_id"], target["id"])
        self.assertEqual(switched_entry["details"]["email"], target["email"])
        self.assertEqual(returned_entry["details"]["returned_to"], tester["id"])
        row = self.conn.execute(
            "SELECT actor_user_id FROM audit_log WHERE action = %s",
            ("impersonation.switched",),
        ).fetchone()
        self.assertEqual(row["actor_user_id"], tester["id"])

    def test_audit_api_permissions_filters_and_pagination(self) -> None:
        base = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
        rows = [
            ("aud_t1", "user.created", "user", "u1", 0),
            ("aud_t2", "team.created", "team", "t1", 1),
            ("aud_t3", "user.role_changed", "user", "u1", 2),
            ("aud_t4", "person.updated", "person", "p1", 3),
        ]
        for audit_id, action, kind, entity_id, offset in rows:
            self.conn.execute(
                """
                INSERT INTO audit_log
                    (id, at, actor_label, action, entity_kind, entity_id, details)
                VALUES (%s, %s, 'Seeder', %s, %s, %s, %s::jsonb)
                """,
                (
                    audit_id,
                    base + timedelta(hours=offset),
                    action,
                    kind,
                    entity_id,
                    json.dumps({"n": offset}),
                ),
            )

        anon = self._client()
        self.assertEqual(anon.get("/api/admin/audit").status_code, 401)
        for user in (self.manager, self.member, self.viewer):
            with self.subTest(role=user["role"]):
                res = self._client(user).get("/api/admin/audit")
                self.assertEqual(res.status_code, 403, res.text)

        admin = self._client(self.admin)
        body = self._audit(admin)
        self.assertEqual([e["id"] for e in body["items"]], ["aud_t4", "aud_t3", "aud_t2", "aud_t1"])
        self.assertEqual(body["total"], 4)
        self.assertEqual(body["limit"], 50)
        self.assertEqual(body["offset"], 0)
        self.assertEqual(body["items"][0]["details"], {"n": 3})
        self.assertTrue(body["items"][0]["at"].startswith("2026-01-01T13:00:00"))

        page = self._audit(admin, "?limit=2&offset=0")
        self.assertEqual([e["id"] for e in page["items"]], ["aud_t4", "aud_t3"])
        self.assertEqual(page["total"], 4)
        self.assertEqual(page["limit"], 2)
        self.assertEqual(page["offset"], 0)
        page2 = self._audit(admin, "?limit=2&offset=2")
        self.assertEqual([e["id"] for e in page2["items"]], ["aud_t2", "aud_t1"])
        self.assertEqual(page2["total"], 4)
        self.assertEqual(page2["offset"], 2)
        beyond = self._audit(admin, "?offset=10")
        self.assertEqual(beyond["items"], [])
        self.assertEqual(beyond["total"], 4)

        filters = {
            "?kind=user.created": ["aud_t1"],
            "?kind=user": ["aud_t3", "aud_t1"],
            "?kind=team": ["aud_t2"],
            "?kind=person.updated": ["aud_t4"],
            "?entity_id=u1": ["aud_t3", "aud_t1"],
            "?kind=user&entity_id=u1": ["aud_t3", "aud_t1"],
            "?kind=team.created&entity_id=u1": [],
            "?kind=missing": [],
        }
        for query, expected_ids in filters.items():
            with self.subTest(query=query):
                filtered = self._audit(admin, query)
                self.assertEqual(
                    [e["id"] for e in filtered["items"]], expected_ids
                )
                self.assertEqual(filtered["total"], len(expected_ids))

        valid_max = self._audit(admin, "?limit=200")
        self.assertEqual(valid_max["limit"], 200)
        for query in (
            "?limit=0",
            "?limit=201",
            "?limit=abc",
            "?limit=1.5",
            "?offset=-1",
            "?offset=abc",
        ):
            with self.subTest(query=query):
                res = admin.get(f"/api/admin/audit{query}")
                self.assertEqual(res.status_code, 400, res.text)
