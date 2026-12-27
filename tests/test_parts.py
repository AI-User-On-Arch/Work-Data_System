"""Task splitting v1: parts creation, permissions, JSON, events and gate."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import FIXED_TODAY, TEST_DATABASE_URL, DBTestCase


class PartsApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.ops = self.add_team("ops", "Field Ops")
        self.other = self.add_team("other", "Other Team")
        self.nolead = self.add_team("nolead", "No Lead Team")
        self.p_lead = self.add_person("lead", "Lead", team_id=self.ops)
        self.p_member = self.add_person("member", "Member", team_id=self.ops)
        self.p_outsider = self.add_person("outsider", "Outsider")
        self.p_nl = self.add_person("nl", "NoLead Member", team_id=self.nolead)
        self.conn.execute(
            "UPDATE teams SET lead_id = %s WHERE id = %s", (self.p_lead, self.ops)
        )
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.lead = self.add_user(
            "lead", role="member", name="Lead", person_id=self.p_lead
        )
        self.member = self.add_user(
            "member", role="member", name="Member", person_id=self.p_member
        )
        self.outsider = self.add_user(
            "outsider", role="member", name="Outsider", person_id=self.p_outsider
        )
        self.nl_user = self.add_user(
            "nl", role="member", name="NoLead Member", person_id=self.p_nl
        )
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.task = self.add_type("Task")
        self.other_type = self.add_type("Inspection")
        self.parent = self.make_item(
            self.task["id"],
            "Install line",
            owner_id=self.p_member,
            team_id=self.ops,
        )

    def _client(self, user: dict) -> TestClient:
        client = TestClient(self.app)
        self.login(client, user)
        return client

    def _add_part(self, client: TestClient, parent_id: str, payload=None):
        return client.post(
            f"/api/items/{parent_id}/parts",
            json=payload if payload is not None else {},
        )

    def test_split_permissions(self) -> None:
        for user in (self.viewer, self.member, self.outsider):
            with self.subTest(role=user["email"]):
                response = self._add_part(self._client(user), self.parent["id"])
                self.assertEqual(response.status_code, 403, response.text)
        for user in (self.admin, self.manager, self.lead):
            with self.subTest(allowed=user["email"]):
                response = self._add_part(self._client(user), self.parent["id"])
                self.assertEqual(response.status_code, 201, response.text)
                self.assertEqual(response.json()["item"]["parent_id"], self.parent["id"])

        # No active lead: any active team member may split.
        nolead_parent = self.make_item(
            self.task["id"], "No lead parent", team_id=self.nolead
        )
        ok = self._add_part(self._client(self.nl_user), nolead_parent["id"])
        self.assertEqual(ok.status_code, 201, ok.text)
        denied = self._add_part(self._client(self.outsider), nolead_parent["id"])
        self.assertEqual(denied.status_code, 403)

        # Teamless parent: admin/manager only.
        teamless_parent = self.make_item(self.task["id"], "Teamless parent")
        for user in (self.member, self.lead, self.outsider, self.nl_user):
            with self.subTest(teamless_denied=user["email"]):
                response = self._add_part(self._client(user), teamless_parent["id"])
                self.assertEqual(response.status_code, 403, response.text)
        for user in (self.admin, self.manager):
            with self.subTest(teamless_allowed=user["email"]):
                response = self._add_part(self._client(user), teamless_parent["id"])
                self.assertEqual(response.status_code, 201, response.text)

    def test_create_defaults_inheritance_validation_events_and_json(self) -> None:
        lead = self._client(self.lead)
        first = self._add_part(
            lead,
            self.parent["id"],
            {
                "title": "  Part A  ",
                "owner_id": self.p_member,
                "due_on": "2026-12-24",
            },
        )
        self.assertEqual(first.status_code, 201, first.text)
        child = first.json()["item"]
        self.assertEqual(child["title"], "Part A")
        self.assertEqual(child["owner_id"], self.p_member)
        self.assertEqual(child["owner_name"], "Member")
        self.assertEqual(child["team_id"], self.ops)
        self.assertEqual(child["type_id"], self.task["id"])
        self.assertEqual(child["due_on"], "2026-12-24")
        self.assertEqual(child["parent_id"], self.parent["id"])
        self.assertEqual(
            child["parent"],
            {"id": self.parent["id"], "title": "Install line", "state": "open"},
        )
        self.assertEqual(child["parts"], [])

        admin = self._client(self.admin)
        second = self._add_part(admin, self.parent["id"], {})
        self.assertEqual(second.status_code, 201, second.text)
        default_child = second.json()["item"]
        self.assertEqual(default_child["title"], "Install line — part")
        self.assertEqual(default_child["team_id"], self.ops)
        self.assertIsNone(default_child["owner_id"])
        self.assertIsNone(default_child["due_on"])

        third = self._add_part(
            admin,
            self.parent["id"],
            {"type_id": self.other_type["id"], "team_id": self.other},
        )
        self.assertEqual(third.status_code, 201, third.text)
        third_child = third.json()["item"]
        self.assertEqual(third_child["type_id"], self.other_type["id"])
        self.assertEqual(third_child["team_id"], self.other)

        detail = admin.get(f"/api/items/{self.parent['id']}").json()
        self.assertIsNone(detail["parent"])
        self.assertEqual(detail["parts_total"], 3)
        self.assertEqual(detail["parts_done"], 0)
        self.assertEqual(
            [part["title"] for part in detail["parts"]],
            ["Part A", "Install line — part", "Install line — part"],
        )
        for part in detail["parts"]:
            self.assertEqual(
                set(part), {"id", "title", "owner_name", "state", "due_on"}
            )
        self.assertEqual(detail["parts"][0]["owner_name"], "Member")
        self.assertEqual(detail["parts"][0]["state"], "open")

        listed = admin.get("/api/items").json()["items"]
        listed_parent = next(i for i in listed if i["id"] == self.parent["id"])
        self.assertNotIn("parts", listed_parent)
        self.assertNotIn("parent", listed_parent)

        # Events: child created has parent_id + origin; parent has part_added.
        child_detail = admin.get(f"/api/items/{child['id']}").json()
        created_event = next(
            e for e in child_detail["events"] if e["action"] == "created"
        )
        self.assertEqual(created_event["detail"]["parent_id"], self.parent["id"])
        self.assertEqual(created_event["detail"]["origin"], "Part: Install line")
        parent_events = admin.get(f"/api/items/{self.parent['id']}").json()["events"]
        part_events = [e for e in parent_events if e["action"] == "part_added"]
        self.assertEqual(len(part_events), 3)
        self.assertEqual(part_events[-1]["detail"]["part_id"], child["id"])
        self.assertEqual(part_events[-1]["detail"]["title"], "Part A")

        # Validation: unknown ids, bad date/type/title, one-level only.
        bad_payloads = [
            {"title": "x" * 201},
            {"title": 5},
            {"owner_id": "per_missing"},
            {"team_id": "tm_missing"},
            {"type_id": "typ_missing"},
            {"due_on": "not-a-date"},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                bad = self._add_part(admin, self.parent["id"], payload)
                self.assertEqual(bad.status_code, 400, bad.text)
        self.assertEqual(
            self._add_part(admin, "wrk_missing").status_code, 404
        )
        nested = self._add_part(admin, child["id"])
        self.assertEqual(nested.status_code, 400, nested.text)
        self.assertIn("split", nested.json()["detail"])

    def test_parent_complete_gate_children_and_independent_states(self) -> None:
        admin = self._client(self.admin)
        first = self._add_part(admin, self.parent["id"], {"title": "Part one"})
        second = self._add_part(admin, self.parent["id"], {"title": "Part two"})
        one = first.json()["item"]["id"]
        two = second.json()["item"]["id"]

        started = admin.post(
            f"/api/items/{self.parent['id']}/transition",
            json={"action": "start"},
        )
        self.assertEqual(started.status_code, 200, started.text)
        blocked = admin.post(
            f"/api/items/{self.parent['id']}/transition",
            json={"action": "block", "reason": "Wait"},
        )
        self.assertEqual(blocked.status_code, 200, blocked.text)
        resumed = admin.post(
            f"/api/items/{self.parent['id']}/transition", json={"action": "resume"}
        )
        self.assertEqual(resumed.status_code, 200, resumed.text)

        gate = admin.post(
            f"/api/items/{self.parent['id']}/transition",
            json={"action": "complete"},
        )
        self.assertEqual(gate.status_code, 409, gate.text)
        detail = gate.json()["detail"]
        self.assertIn("Part one", detail)
        self.assertIn("Part two", detail)
        self.assertEqual(
            admin.get(f"/api/items/{self.parent['id']}").json()["state"],
            "in_progress",
        )

        done_one = admin.post(f"/api/items/{one}/transition", json={"action": "complete"})
        self.assertEqual(done_one.status_code, 200, done_one.text)
        self.assertEqual(done_one.json()["state"], "done")
        self.assertEqual(
            admin.get(f"/api/items/{self.parent['id']}").json()["state"],
            "in_progress",
        )
        partial = admin.post(
            f"/api/items/{self.parent['id']}/transition",
            json={"action": "complete"},
        )
        self.assertEqual(partial.status_code, 409)
        self.assertIn("Part two", partial.json()["detail"])
        self.assertNotIn("Part one", partial.json()["detail"])

        done_two = admin.post(f"/api/items/{two}/transition", json={"action": "complete"})
        self.assertEqual(done_two.status_code, 200, done_two.text)
        parent_done = admin.post(
            f"/api/items/{self.parent['id']}/transition",
            json={"action": "complete"},
        )
        self.assertEqual(parent_done.status_code, 200, parent_done.text)
        self.assertEqual(parent_done.json()["state"], "done")
        self.assertEqual(parent_done.json()["parts_done"], 2)
        self.assertTrue(all(part["state"] == "done" for part in parent_done.json()["parts"]))

        # Reopen is independent; children stay done; complete works again.
        reopened = admin.post(
            f"/api/items/{self.parent['id']}/transition", json={"action": "reopen"}
        )
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(
            admin.get(f"/api/items/{one}").json()["state"], "done"
        )
        recompleted = admin.post(
            f"/api/items/{self.parent['id']}/transition", json={"action": "complete"}
        )
        self.assertEqual(recompleted.status_code, 200, recompleted.text)

        # Cancelling a parent leaves children untouched.
        cancel_parent = self.make_item(
            self.task["id"], "Cancel me", team_id=self.ops
        )
        cpart = self._add_part(admin, cancel_parent["id"]).json()["item"]
        cancelled = admin.post(
            f"/api/items/{cancel_parent['id']}/transition",
            json={"action": "cancel", "reason": "No longer needed"},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(
            admin.get(f"/api/items/{cpart['id']}").json()["state"], "open"
        )

    def test_bulk_split_array(self) -> None:
        lead = self._client(self.lead)
        response = lead.post(
            f"/api/items/{self.parent['id']}/parts",
            json={
                "parts": [
                    {
                        "title": "Bulk A",
                        "owner_id": self.p_member,
                        "due_on": "2026-12-24",
                    },
                    {"title": "Bulk B"},
                    {"title": "Bulk C", "owner_id": self.p_outsider},
                ]
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["item"]["id"], self.parent["id"])
        self.assertEqual(body["item"]["parent_id"], None)
        self.assertEqual(len(body["parts"]), 3)
        self.assertEqual(
            [part["title"] for part in body["parts"]],
            ["Bulk A", "Bulk B", "Bulk C"],
        )
        self.assertEqual(body["parts"][0]["owner_id"], self.p_member)
        self.assertEqual(body["parts"][0]["due_on"], "2026-12-24")
        self.assertIsNone(body["parts"][1]["owner_id"])
        self.assertIsNone(body["parts"][1]["due_on"])
        self.assertEqual(body["parts"][2]["owner_id"], self.p_outsider)
        for part in body["parts"]:
            self.assertEqual(part["parent_id"], self.parent["id"])
            self.assertEqual(part["team_id"], self.ops)

        detail = self._client(self.admin).get(f"/api/items/{self.parent['id']}").json()
        self.assertEqual(detail["parts_total"], 3)
        self.assertEqual(
            [part["title"] for part in detail["parts"]],
            ["Bulk A", "Bulk B", "Bulk C"],
        )
        part_events = [e for e in detail["events"] if e["action"] == "part_added"]
        self.assertEqual(
            [e["detail"]["part_id"] for e in part_events][::-1],
            [part["id"] for part in body["parts"]],
        )

    def test_bulk_split_validation_limit_perms_and_rollback(self) -> None:
        admin = self._client(self.admin)
        parent_id = self.parent["id"]
        bad_bodies = (
            {"parts": []},
            {"parts": "nope"},
            {"parts": {"title": "x"}},
            {"parts": [{"title": "ok"}] * 21},
            {"parts": [{"title": "ok"}, {"title": "bad", "due_on": "not-a-date"}]},
            {"parts": [{"title": "ok"}, {"title": "bad", "owner_id": "per_missing"}]},
            {"parts": [{"title": "ok"}, {"title": 5}]},
        )
        for body in bad_bodies:
            with self.subTest(body=str(body)[:60]):
                response = admin.post(f"/api/items/{parent_id}/parts", json=body)
                self.assertEqual(response.status_code, 400, response.text)
        detail = admin.get(f"/api/items/{parent_id}").json()
        self.assertEqual(detail["parts_total"], 0)
        self.assertFalse(any(e["action"] == "part_added" for e in detail["events"]))

        # Same split permissions as single part creation.
        payload = {"parts": [{"title": "Permission part"}]}
        for user in (self.viewer, self.member, self.outsider):
            with self.subTest(denied=user["email"]):
                response = self._client(user).post(
                    f"/api/items/{parent_id}/parts", json=payload
                )
                self.assertEqual(response.status_code, 403, response.text)
        for user in (self.admin, self.manager, self.lead):
            with self.subTest(allowed=user["email"]):
                response = self._client(user).post(
                    f"/api/items/{parent_id}/parts", json=payload
                )
                self.assertEqual(response.status_code, 201, response.text)
        nolead_parent = self.make_item(
            self.task["id"], "No lead bulk parent", team_id=self.nolead
        )
        ok = self._client(self.nl_user).post(
            f"/api/items/{nolead_parent['id']}/parts", json=payload
        )
        self.assertEqual(ok.status_code, 201, ok.text)
        denied = self._client(self.outsider).post(
            f"/api/items/{nolead_parent['id']}/parts", json=payload
        )
        self.assertEqual(denied.status_code, 403)

    def test_reassign_part_permissions(self) -> None:
        lead = self._client(self.lead)
        admin = self._client(self.admin)
        manager = self._client(self.manager)

        # Team lead can reassign owner, due date and team on a child part.
        part = self._add_part(
            lead, self.parent["id"], {"title": "Reassign me", "owner_id": self.p_member}
        ).json()["item"]
        patched = lead.patch(
            f"/api/items/{part['id']}",
            json={"owner_id": self.p_outsider, "due_on": "2026-12-30"},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["owner_id"], self.p_outsider)
        self.assertEqual(patched.json()["due_on"], "2026-12-30")
        moved = lead.patch(f"/api/items/{part['id']}", json={"team_id": self.other})
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(moved.json()["team_id"], self.other)

        # Non-lead member and outsider are blocked on owner/due/team edits.
        child = self._add_part(lead, self.parent["id"], {"title": "Lead-only"}).json()["item"]
        for payload in (
            {"owner_id": self.p_member},
            {"due_on": "2026-12-30"},
            {"team_id": self.other},
        ):
            for user in (self.member, self.outsider):
                with self.subTest(payload=payload, user=user["email"]):
                    denied = self._client(user).patch(
                        f"/api/items/{child['id']}", json=payload
                    )
                    self.assertEqual(denied.status_code, 403, denied.text)
        for client in (admin, manager):
            allowed = client.patch(
                f"/api/items/{child['id']}",
                json={"owner_id": self.p_member, "due_on": "2026-12-30"},
            )
            self.assertEqual(allowed.status_code, 200, allowed.text)
            self.assertEqual(allowed.json()["owner_id"], self.p_member)

        # No active lead: any active team member may reassign; outsiders denied.
        nolead_parent = self.make_item(
            self.task["id"], "No lead reassign parent", team_id=self.nolead
        )
        nl = self._client(self.nl_user)
        nl_part = self._add_part(nl, nolead_parent["id"]).json()["item"]
        updated = nl.patch(
            f"/api/items/{nl_part['id']}",
            json={"owner_id": self.p_nl, "due_on": "2026-12-30"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["owner_id"], self.p_nl)
        denied = self._client(self.outsider).patch(
            f"/api/items/{nl_part['id']}", json={"owner_id": self.p_outsider}
        )
        self.assertEqual(denied.status_code, 403)

    def test_parent_rollups_item_json_list_and_overview(self) -> None:
        admin = self._client(self.admin)
        overdue_day = FIXED_TODAY - timedelta(days=2)
        future_day = FIXED_TODAY + timedelta(days=2)

        # Parent without its own due date, one overdue part, one future part,
        # one cancelled overdue part.
        parent = self.make_item(self.task["id"], "Rollup parent", team_id=self.ops)
        overdue_part = self._add_part(
            admin,
            parent["id"],
            {"title": "Overdue part", "due_on": overdue_day.isoformat()},
        ).json()["item"]
        future_part = self._add_part(
            admin,
            parent["id"],
            {"title": "Future part", "due_on": future_day.isoformat()},
        ).json()["item"]
        cancelled_part = self._add_part(
            admin,
            parent["id"],
            {"title": "Cancelled part", "due_on": overdue_day.isoformat()},
        ).json()["item"]
        work.transition(self.conn, future_part["id"], "start")
        work.transition(
            self.conn, cancelled_part["id"], "cancel", reason="Dropped"
        )

        detail = work.get_item(self.conn, parent["id"], today=FIXED_TODAY)
        self.assertEqual(detail["parts_overdue"], 1)
        self.assertIs(detail["rollup_overdue"], True)
        overdue_detail = work.get_item(
            self.conn, overdue_part["id"], today=FIXED_TODAY
        )
        self.assertEqual(overdue_detail["parts_overdue"], 0)
        self.assertIs(overdue_detail["rollup_overdue"], True)
        future_detail = work.get_item(
            self.conn, future_part["id"], today=FIXED_TODAY
        )
        self.assertIs(future_detail["rollup_overdue"], False)
        cancelled_detail = work.get_item(
            self.conn, cancelled_part["id"], today=FIXED_TODAY
        )
        self.assertIs(cancelled_detail["rollup_overdue"], False)

        # A parent with a future due date is still overdue when a part is.
        later_parent = self.make_item(
            self.task["id"],
            "Later rollup parent",
            team_id=self.ops,
            due_on=future_day,
        )
        self._add_part(
            admin,
            later_parent["id"],
            {"title": "Late child", "due_on": overdue_day.isoformat()},
        )
        later_detail = work.get_item(self.conn, later_parent["id"], today=FIXED_TODAY)
        self.assertIs(later_detail["rollup_overdue"], True)

        # Overdue list: parent (no own due date) and its overdue child both appear.
        listed = work.list_items(
            self.conn, view="overdue", today=FIXED_TODAY, limit=200
        )["items"]
        listed_ids = {item["id"] for item in listed}
        self.assertIn(parent["id"], listed_ids)
        self.assertIn(later_parent["id"], listed_ids)
        self.assertIn(overdue_part["id"], listed_ids)
        self.assertNotIn(future_part["id"], listed_ids)
        self.assertNotIn(cancelled_part["id"], listed_ids)
        listed_parent = next(i for i in listed if i["id"] == parent["id"])
        self.assertEqual(listed_parent["parts_overdue"], 1)
        self.assertIs(listed_parent["rollup_overdue"], True)

        # Overview: parents land in overdue (not unscheduled/next_7_days) and
        # counts include both parent and child (no double hiding).
        result = work.overview(self.conn, today=FIXED_TODAY)
        buckets = result["buckets"]
        overdue_ids = {item["id"] for item in buckets["overdue"]}
        self.assertIn(parent["id"], overdue_ids)
        self.assertIn(later_parent["id"], overdue_ids)
        self.assertIn(overdue_part["id"], overdue_ids)
        unscheduled_ids = {item["id"] for item in buckets["unscheduled"]}
        next_ids = {item["id"] for item in buckets["next_7_days"]}
        self.assertNotIn(parent["id"], unscheduled_ids)
        self.assertNotIn(later_parent["id"], next_ids)
        # parent + overdue_part + later_parent + its late child
        self.assertEqual(result["counts"]["overdue"], 4)

        # Regular items keep their own overdue semantics.
        plain_overdue = self.make_item(
            self.task["id"], "Plain overdue", team_id=self.ops, due_on=overdue_day
        )
        plain_future = self.make_item(
            self.task["id"], "Plain future", team_id=self.ops, due_on=future_day
        )
        plain_overdue_detail = work.get_item(
            self.conn, plain_overdue["id"], today=FIXED_TODAY
        )
        self.assertEqual(plain_overdue_detail["parts_overdue"], 0)
        self.assertIs(plain_overdue_detail["rollup_overdue"], True)
        plain_future_detail = work.get_item(
            self.conn, plain_future["id"], today=FIXED_TODAY
        )
        self.assertIs(plain_future_detail["rollup_overdue"], False)

        # Closed parent is ignored even while its part is still open/overdue.
        work.transition(
            self.conn, parent["id"], "cancel", reason="Parent cancelled"
        )
        closed_detail = work.get_item(self.conn, parent["id"], today=FIXED_TODAY)
        self.assertIs(closed_detail["rollup_overdue"], False)
        after = work.overview(self.conn, today=FIXED_TODAY)
        self.assertNotIn(
            parent["id"], {item["id"] for item in after["buckets"]["overdue"]}
        )
