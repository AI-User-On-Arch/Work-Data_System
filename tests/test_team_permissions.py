"""Team-owned item action permissions (PATCH item, transition, checklist step)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class TeamActionPermissionTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.type_id = self.add_type(
            "Task", default_checklist=["Step A", "Step B"]
        )["id"]

        self.lead = self.add_person("lead")
        self.ops = self.add_team("ops", "Field Ops", lead_id=self.lead)
        self.conn.execute(
            "UPDATE people SET team_id = %s WHERE id = %s", (self.ops, self.lead)
        )
        self.team_member = self.add_person("member", team_id=self.ops)
        self.outsider = self.add_person("outsider")

        self.user_lead = self.add_user(
            "lead_user", role="member", name="Lead", person_id=self.lead
        )
        self.user_member = self.add_user(
            "member_user", role="member", name="Member", person_id=self.team_member
        )
        self.user_outsider = self.add_user(
            "outsider_user", role="member", name="Outsider", person_id=self.outsider
        )

    def _client(self, user) -> TestClient:
        client = TestClient(self.app)
        self.login(client, user)
        return client

    def _new_item(self, *, team_id: str | None, title: str = "Team item"):
        return self.make_item(
            self.type_id,
            title,
            team_id=team_id,
            checklist=["Step A", "Step B"],
        )

    def _assert_allowed(self, user, *, team_id: str | None) -> None:
        item = self._new_item(team_id=team_id)
        step_id = item["steps"][0]["id"]
        client = self._client(user)
        with self.subTest(user=user["id"], action="patch"):
            patched = client.patch(
                f"/api/items/{item['id']}", json={"title": "Renamed"}
            )
            self.assertEqual(patched.status_code, 200, patched.text)
            self.assertEqual(patched.json()["title"], "Renamed")
        with self.subTest(user=user["id"], action="transition"):
            started = client.post(
                f"/api/items/{item['id']}/transition", json={"action": "start"}
            )
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(started.json()["state"], "in_progress")
        with self.subTest(user=user["id"], action="step"):
            stepped = client.post(
                f"/api/items/{item['id']}/steps/{step_id}", json={"done": True}
            )
            self.assertEqual(stepped.status_code, 200, stepped.text)
            self.assertEqual(stepped.json()["steps_done"], 1)

    def _assert_forbidden(
        self, user, *, team_id: str | None, detail_part: str = "team"
    ) -> None:
        item = self._new_item(team_id=team_id)
        step_id = item["steps"][0]["id"]
        client = self._client(user)
        requests = (
            ("PATCH", f"/api/items/{item['id']}", {"json": {"title": "Hacked"}}),
            (
                "POST",
                f"/api/items/{item['id']}/transition",
                {"json": {"action": "start"}},
            ),
            (
                "POST",
                f"/api/items/{item['id']}/steps/{step_id}",
                {"json": {"done": True}},
            ),
        )
        for method, path, kwargs in requests:
            with self.subTest(user=user["id"], path=path):
                response = client.request(method, path, **kwargs)
                self.assertEqual(response.status_code, 403, response.text)
                self.assertIn(detail_part, response.json()["detail"].lower())
        current = work.get_item(self.conn, item["id"])
        self.assertEqual(current["title"], item["title"])
        self.assertEqual(current["state"], "open")
        self.assertEqual(current["steps_done"], 0)
        self.assertEqual(len(current["events"]), len(item["events"]))

    def test_active_lead_allows_only_lead_admin_and_manager(self) -> None:
        self._assert_forbidden(
            self.user_member, team_id=self.ops, detail_part="lead"
        )
        self._assert_forbidden(
            self.user_outsider, team_id=self.ops, detail_part="lead"
        )
        self._assert_allowed(self.user_lead, team_id=self.ops)
        self._assert_allowed(self.manager, team_id=self.ops)
        self._assert_allowed(self.admin, team_id=self.ops)

    def test_no_active_lead_allows_active_team_members_only(self) -> None:
        nolead = self.add_team("nolead", "No Lead Team")
        member = self.add_person("nl_member", team_id=nolead)
        inactive = self.add_person("nl_inactive", active=False, team_id=nolead)
        user_member = self.add_user(
            "nl_member_user", role="member", person_id=member
        )
        user_inactive = self.add_user(
            "nl_inactive_user", role="member", person_id=inactive
        )
        user_unlinked = self.add_user("nl_unlinked_user", role="member")

        self._assert_allowed(user_member, team_id=nolead)
        self._assert_forbidden(
            self.user_member, team_id=nolead, detail_part="members"
        )
        self._assert_forbidden(
            self.user_outsider, team_id=nolead, detail_part="members"
        )
        self._assert_forbidden(
            user_inactive, team_id=nolead, detail_part="members"
        )
        self._assert_forbidden(
            user_unlinked, team_id=nolead, detail_part="members"
        )
        self._assert_allowed(self.manager, team_id=nolead)
        self._assert_allowed(self.admin, team_id=nolead)

    def test_inactive_lead_is_treated_as_no_lead(self) -> None:
        old_lead = self.add_person("old_lead", active=False)
        team = self.add_team("oldlead", "Old Lead Team", lead_id=old_lead)
        member = self.add_person("ol_member", team_id=team)
        user_member = self.add_user(
            "ol_member_user", role="member", person_id=member
        )
        self._assert_allowed(user_member, team_id=team)
        self._assert_forbidden(
            self.user_outsider, team_id=team, detail_part="members"
        )

    def test_teamless_items_keep_existing_member_permissions(self) -> None:
        self._assert_allowed(self.user_outsider, team_id=None)
        self._assert_allowed(self.user_member, team_id=None)
        self._assert_allowed(self.user_lead, team_id=None)

    def test_internal_calls_without_role_skip_team_rule(self) -> None:
        item = self._new_item(team_id=self.ops)
        step_id = item["steps"][0]["id"]
        updated = work.update_item(
            self.conn, item["id"], {"title": "System edit"}, actor_id=self.outsider
        )
        self.assertEqual(updated["title"], "System edit")
        started = work.transition(
            self.conn, item["id"], "start", actor_id=self.outsider
        )
        self.assertEqual(started["state"], "in_progress")
        stepped = work.set_step(
            self.conn, item["id"], step_id, True, actor_id=self.outsider
        )
        self.assertEqual(stepped["steps_done"], 1)
