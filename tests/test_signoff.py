"""Proof / verifier sign-off v1: type flag, completion flow, verify API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class SignoffApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")

    def _client(self, user: dict | None = None) -> TestClient:
        client = TestClient(self.app)
        if user is not None:
            self.login(client, user)
        return client

    def test_type_require_signoff_create_list_patch_and_validation(self) -> None:
        admin = self._client(self.admin)
        plain = admin.post("/api/types", json={"name": "Plain"})
        self.assertEqual(plain.status_code, 201, plain.text)
        self.assertFalse(plain.json()["require_signoff"])
        signed = admin.post(
            "/api/types", json={"name": "Signed", "require_signoff": True}
        )
        self.assertEqual(signed.status_code, 201, signed.text)
        self.assertTrue(signed.json()["require_signoff"])
        self.assertEqual(work.get_type(self.conn, plain.json()["id"])["require_signoff"], False)

        listed = {
            row["name"]: row for row in admin.get("/api/types").json()["types"]
        }
        self.assertFalse(listed["Plain"]["require_signoff"])
        self.assertTrue(listed["Signed"]["require_signoff"])

        toggled = admin.patch(
            f"/api/types/{plain.json()['id']}", json={"require_signoff": True}
        )
        self.assertEqual(toggled.status_code, 200, toggled.text)
        self.assertTrue(toggled.json()["require_signoff"])
        self.assertEqual(toggled.json()["id"], plain.json()["id"])
        untoggled = admin.patch(
            f"/api/types/{signed.json()['id']}", json={"require_signoff": False}
        )
        self.assertEqual(untoggled.status_code, 200, untoggled.text)
        self.assertFalse(untoggled.json()["require_signoff"])
        listed = {
            row["name"]: row for row in admin.get("/api/types").json()["types"]
        }
        self.assertTrue(listed["Plain"]["require_signoff"])
        self.assertFalse(listed["Signed"]["require_signoff"])

        for payload in ({}, {"require_signoff": "yes"}, {"require_signoff": 1}):
            with self.subTest(payload=payload):
                bad = admin.patch(
                    f"/api/types/{plain.json()['id']}", json=payload
                )
                self.assertEqual(bad.status_code, 400, bad.text)
        missing = admin.patch(
            "/api/types/typ_missing", json={"require_signoff": True}
        )
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(
            missing.json(), {"detail": "work type not found: typ_missing"}
        )

        manager_patched = self._client(self.manager).patch(
            f"/api/types/{plain.json()['id']}", json={"require_signoff": True}
        )
        self.assertEqual(manager_patched.status_code, 200, manager_patched.text)
        self.assertTrue(manager_patched.json()["require_signoff"])
        denied = self._client(self.viewer).patch(
            f"/api/types/{plain.json()['id']}",
            json={"require_signoff": False},
        )
        self.assertEqual(denied.status_code, 403, denied.text)
        anon = self._client()
        self.assertEqual(
            anon.patch(
                f"/api/types/{plain.json()['id']}",
                json={"require_signoff": False},
            ).status_code,
            401,
        )

    def test_complete_verify_json_events_reopen_and_validation(self) -> None:
        signed_type = self.add_type("Signed", require_signoff=True)
        self.assertTrue(signed_type["require_signoff"])
        admin = self._client(self.admin)
        item = self.make_item(signed_type["id"], "Signed work")
        item_id = item["id"]

        open_item = admin.get(f"/api/items/{item_id}").json()
        self.assertTrue(open_item["require_signoff"])
        self.assertIsNone(open_item["verified_at"])
        self.assertIsNone(open_item["verified_by"])
        self.assertIsNone(open_item["verified_by_name"])
        self.assertFalse(open_item["unverified"])
        listed = admin.get("/api/items").json()["items"]
        listed_item = next(row for row in listed if row["id"] == item_id)
        self.assertTrue(listed_item["require_signoff"])
        self.assertFalse(listed_item["unverified"])
        self.assertIsNone(listed_item["verified_at"])

        early = admin.post(f"/api/items/{item_id}/verify", json={})
        self.assertEqual(early.status_code, 409, early.text)
        self.assertIn("done", early.json()["detail"].lower())
        self.assertEqual(
            [e["action"] for e in work.get_item(self.conn, item_id)["events"]],
            ["created"],
        )

        completed = admin.post(
            f"/api/items/{item_id}/transition",
            json={"action": "complete", "proof_note": "Done proof"},
        )
        self.assertEqual(completed.status_code, 200, completed.text)
        done = completed.json()
        self.assertEqual(done["state"], "done")
        self.assertIsNone(done["verified_at"])
        self.assertIsNone(done["verified_by"])
        self.assertIsNone(done["verified_by_name"])
        self.assertTrue(done["unverified"])
        self.assertTrue(done["require_signoff"])

        done_list = admin.get("/api/items?state=done").json()["items"]
        done_summary = next(row for row in done_list if row["id"] == item_id)
        self.assertTrue(done_summary["require_signoff"])
        self.assertTrue(done_summary["unverified"])
        self.assertIsNone(done_summary["verified_at"])
        self.assertIsNone(done_summary["verified_by_name"])

        bad_note = admin.post(
            f"/api/items/{item_id}/verify", json={"note": 123}
        )
        self.assertEqual(bad_note.status_code, 400, bad_note.text)
        long_note = admin.post(
            f"/api/items/{item_id}/verify", json={"note": "x" * 2001}
        )
        self.assertEqual(long_note.status_code, 400, long_note.text)
        unchanged = work.get_item(self.conn, item_id)
        self.assertIsNone(unchanged["verified_at"])
        self.assertTrue(unchanged["unverified"])
        self.assertNotIn(
            "verified", [event["action"] for event in unchanged["events"]]
        )

        verified = admin.post(
            f"/api/items/{item_id}/verify", json={"note": "  Looks good  "}
        )
        self.assertEqual(verified.status_code, 200, verified.text)
        body = verified.json()
        self.assertEqual(body["state"], "done")
        self.assertIsNotNone(body["verified_at"])
        self.assertEqual(body["verified_by"], self.admin["id"])
        self.assertEqual(body["verified_by_name"], "Admin")
        self.assertFalse(body["unverified"])
        self.assertTrue(body["require_signoff"])
        event = body["events"][0]
        self.assertEqual(event["action"], "verified")
        self.assertEqual(event["actor_label"], "Admin")
        self.assertEqual(
            event["detail"],
            {
                "verified_by": self.admin["id"],
                "verified_by_name": "Admin",
                "note": "Looks good",
            },
        )
        self.assertEqual(
            [e["action"] for e in body["events"]],
            ["verified", "completed", "created"],
        )

        again = admin.post(f"/api/items/{item_id}/verify", json={})
        self.assertEqual(again.status_code, 409, again.text)
        self.assertIn("already", again.json()["detail"].lower())
        self.assertEqual(
            len(work.get_item(self.conn, item_id)["events"]),
            len(body["events"]),
        )
        missing = admin.post("/api/items/wrk_missing/verify", json={})
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(
            missing.json(), {"detail": "work item not found: wrk_missing"}
        )

        reopened = admin.post(
            f"/api/items/{item_id}/transition", json={"action": "reopen"}
        )
        self.assertEqual(reopened.status_code, 200, reopened.text)
        reopened_body = reopened.json()
        self.assertEqual(reopened_body["state"], "open")
        self.assertIsNone(reopened_body["verified_at"])
        self.assertIsNone(reopened_body["verified_by"])
        self.assertIsNone(reopened_body["verified_by_name"])
        self.assertFalse(reopened_body["unverified"])
        self.assertEqual(reopened_body["events"][0]["action"], "reopened")

        recompleted = admin.post(
            f"/api/items/{item_id}/transition", json={"action": "complete"}
        )
        self.assertEqual(recompleted.status_code, 200, recompleted.text)
        self.assertTrue(recompleted.json()["unverified"])
        reverified = admin.post(f"/api/items/{item_id}/verify", json={})
        self.assertEqual(reverified.status_code, 200, reverified.text)
        reverified_body = reverified.json()
        self.assertFalse(reverified_body["unverified"])
        self.assertIsNotNone(reverified_body["verified_at"])
        self.assertEqual(reverified_body["verified_by"], self.admin["id"])
        self.assertEqual(reverified_body["events"][0]["action"], "verified")
        self.assertNotIn("note", reverified_body["events"][0]["detail"])

        cancelled_item = self.make_item(signed_type["id"], "Cancelled work")
        cancelled = admin.post(
            f"/api/items/{cancelled_item['id']}/transition",
            json={"action": "cancel", "reason": "Not needed"},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["state"], "cancelled")
        self.assertIsNone(cancelled.json()["verified_at"])
        self.assertIsNone(cancelled.json()["verified_by_name"])
        late = admin.post(
            f"/api/items/{cancelled_item['id']}/verify", json={}
        )
        self.assertEqual(late.status_code, 409, late.text)

    def test_verify_permissions_team_rule_and_no_side_effects(self) -> None:
        signed_type = self.add_type("Signed", require_signoff=True)
        lead_person = self.add_person("lead", "Lead Person")
        ops = self.add_team("ops", "Ops", lead_id=lead_person)
        self.conn.execute(
            "UPDATE people SET team_id = %s WHERE id = %s", (ops, lead_person)
        )
        member_person = self.add_person("member", "Member Person", team_id=ops)
        outsider_person = self.add_person("outsider", "Outsider Person")
        nolead = self.add_team("nolead", "No Lead")
        nl_person = self.add_person("nl", "NoLead Person", team_id=nolead)
        inactive_person = self.add_person(
            "inactive", "Inactive Person", active=False, team_id=nolead
        )
        old_lead = self.add_person("old_lead", "Old Lead", active=False)
        oldlead = self.add_team("oldlead", "Old Lead Team", lead_id=old_lead)
        old_member = self.add_person("old_member", "Old Member", team_id=oldlead)

        lead_user = self.add_user(
            "lead_user", role="member", name="Lead Account", person_id=lead_person
        )
        member_user = self.add_user(
            "member_user", role="member", name="Member", person_id=member_person
        )
        outsider_user = self.add_user(
            "outsider_user", role="member", name="Outsider", person_id=outsider_person
        )
        nl_user = self.add_user(
            "nl_user", role="member", name="NoLead Account", person_id=nl_person
        )
        inactive_user = self.add_user(
            "inactive_user",
            role="member",
            name="Inactive Account",
            person_id=inactive_person,
        )
        unlinked_user = self.add_user("unlinked_user", role="member", name="Unlinked")
        old_member_user = self.add_user(
            "old_member_user",
            role="member",
            name="Old Member Account",
            person_id=old_member,
        )

        def done_item(team_id: str | None, title: str) -> dict:
            item = self.make_item(signed_type["id"], title, team_id=team_id)
            work.transition(self.conn, item["id"], "complete")
            return work.get_item(self.conn, item["id"])

        allowed = [
            (self.admin, ops, "Admin"),
            (self.manager, ops, "Manager"),
            (lead_user, ops, "Lead Account"),
            (nl_user, nolead, "NoLead Account"),
            (old_member_user, oldlead, "Old Member Account"),
        ]
        for index, (user, team_id, expected_name) in enumerate(allowed):
            item = done_item(team_id, f"Allowed {index}")
            client = self._client(user)
            response = client.post(f"/api/items/{item['id']}/verify", json={})
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["verified_by"], user["id"])
            self.assertEqual(body["verified_by_name"], expected_name)
            self.assertEqual(body["events"][0]["actor_label"], expected_name)
            self.assertFalse(body["unverified"])

        for index, user in enumerate((self.admin, self.manager)):
            item = done_item(None, f"Teamless allowed {index}")
            response = self._client(user).post(
                f"/api/items/{item['id']}/verify", json={}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["verified_by"], user["id"])

        denied = [
            (member_user, ops, "member"),
            (outsider_user, ops, "outsider"),
            (self.viewer, ops, "viewer"),
            (unlinked_user, ops, "unlinked"),
            (outsider_user, nolead, "outsider"),
            (inactive_user, nolead, "inactive"),
            (unlinked_user, nolead, "unlinked"),
            (member_user, oldlead, "outsider"),
            (member_user, None, "teamless member"),
            (lead_user, None, "teamless lead"),
            (unlinked_user, None, "teamless unlinked"),
        ]
        for index, (user, team_id, label) in enumerate(denied):
            item = done_item(team_id, f"Denied {label} {index}")
            client = self._client(user)
            response = client.post(f"/api/items/{item['id']}/verify", json={})
            self.assertEqual(response.status_code, 403, response.text)
            if label.startswith("teamless"):
                self.assertIn("team lead", response.json()["detail"].lower())
            current = work.get_item(self.conn, item["id"])
            self.assertIsNone(current["verified_at"])
            self.assertIsNone(current["verified_by"])
            self.assertIsNone(current["verified_by_name"])
            self.assertTrue(current["unverified"])
            self.assertNotIn(
                "verified", [event["action"] for event in current["events"]]
            )

        item = done_item(ops, "Anonymous denied")
        anonymous = self._client().post(
            f"/api/items/{item['id']}/verify", json={}
        )
        self.assertEqual(anonymous.status_code, 401, anonymous.text)
        self.assertIsNone(work.get_item(self.conn, item["id"])["verified_at"])
