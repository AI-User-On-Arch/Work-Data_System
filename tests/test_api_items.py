"""API item routes: create, get, transition, steps, patch, 404/409/400."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class ApiItemLifecycleTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.user1 = self.add_person("user1", "User 1", "Site Manager")
        self.user2 = self.add_person("user2", "User 2", "Maintenance Lead")
        self.user1_user = self.add_user(
            "user1", role="member", name="User 1", person_id=self.user1
        )
        self.user2_user = self.add_user(
            "user2", role="member", name="User 2", person_id=self.user2
        )
        self.login(self.client, self.user1_user)
        self.user2_client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.login(self.user2_client, self.user2_user)
        self.type = self.add_type(
            "Inspection", default_checklist=["Step one", "Step two"]
        )

    def test_full_item_lifecycle(self) -> None:
        created = self.client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "  Check pump  ",
                "subject": "Bay 2",
                "details": "Look for leaks",
                "owner_id": self.user1,
                "due_on": "2026-12-24",
                "priority": "high",
            },
        )
        self.assertEqual(created.status_code, 201)
        item = created.json()
        item_id = item["id"]
        self.assertTrue(item_id.startswith("wrk_"))
        self.assertEqual(item["state"], "open")
        self.assertEqual(item["title"], "Check pump")
        self.assertEqual(item["due_on"], "2026-12-24")
        self.assertEqual(item["priority"], "high")
        self.assertEqual(item["type_name"], "Inspection")
        self.assertEqual(item["owner_name"], "User 1")
        self.assertEqual(item["steps_total"], 2)
        self.assertEqual(item["steps_done"], 0)
        self.assertEqual(
            [step["label"] for step in item["steps"]], ["Step one", "Step two"]
        )
        self.assertEqual([event["action"] for event in item["events"]], ["created"])
        self.assertEqual(item["events"][0]["actor_label"], "User 1")

        detail = self.client.get(f"/api/items/{item_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["id"], item_id)
        self.assertEqual(len(detail.json()["steps"]), 2)
        self.assertEqual(len(detail.json()["events"]), 1)

        started = self.client.post(
            f"/api/items/{item_id}/transition",
            json={"action": "start"},
        )
        self.assertEqual(started.status_code, 200)
        self.assertEqual(started.json()["state"], "in_progress")
        self.assertEqual(started.json()["events"][0]["action"], "started")

        first_step = item["steps"][0]["id"]
        second_step = item["steps"][1]["id"]
        ticked = self.client.post(
            f"/api/items/{item_id}/steps/{first_step}",
            json={"done": True},
        )
        self.assertEqual(ticked.status_code, 200)
        self.assertEqual(ticked.json()["steps_done"], 1)
        self.assertEqual(ticked.json()["events"][0]["action"], "step_checked")

        blocked_complete = self.client.post(
            f"/api/items/{item_id}/transition",
            json={"action": "complete", "proof_note": "All good"},
        )
        self.assertEqual(blocked_complete.status_code, 409)
        self.assertEqual(
            blocked_complete.json(),
            {"detail": "checklist is not complete: Step two"},
        )
        self.assertEqual(
            self.client.get(f"/api/items/{item_id}").json()["state"], "in_progress"
        )

        self.client.post(
            f"/api/items/{item_id}/steps/{second_step}",
            json={"done": True},
        )
        completed = self.client.post(
            f"/api/items/{item_id}/transition",
            json={"action": "complete", "proof_note": "All good"},
        )
        self.assertEqual(completed.status_code, 200)
        done = completed.json()
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["proof_note"], "All good")
        self.assertEqual(done["completed_by"], self.user1)
        self.assertEqual(done["completed_by_name"], "User 1")
        self.assertIsNotNone(done["completed_at"])
        self.assertEqual(done["steps_done"], 2)
        self.assertEqual(
            [event["action"] for event in done["events"]],
            ["completed", "step_checked", "step_checked", "started", "created"],
        )

        # Closed item rejects checklist toggles.
        closed_toggle = self.client.post(
            f"/api/items/{item_id}/steps/{first_step}", json={"done": False}
        )
        self.assertEqual(closed_toggle.status_code, 409)

        # PATCH edits and logs updated; a pure owner change logs assigned.
        patched = self.user2_client.patch(
            f"/api/items/{item_id}",
            json={"title": "Retitled", "priority": "low"},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["title"], "Retitled")
        self.assertEqual(patched.json()["priority"], "low")
        patch_event = patched.json()["events"][0]
        self.assertEqual(patch_event["action"], "updated")
        self.assertEqual(patch_event["actor_label"], "User 2")
        self.assertEqual(
            set(patch_event["detail"]["changes"]), {"title", "priority"}
        )

        assigned = self.client.patch(
            f"/api/items/{item_id}",
            json={"owner_id": self.user2},
        )
        self.assertEqual(assigned.status_code, 200)
        self.assertEqual(assigned.json()["owner_id"], self.user2)
        self.assertEqual(assigned.json()["owner_name"], "User 2")
        self.assertEqual(assigned.json()["events"][0]["action"], "assigned")

        # Reopen clears completion fields but keeps ticks and history.
        reopened = self.client.post(
            f"/api/items/{item_id}/transition",
            json={"action": "reopen"},
        )
        self.assertEqual(reopened.status_code, 200)
        body = reopened.json()
        self.assertEqual(body["state"], "open")
        self.assertIsNone(body["completed_at"])
        self.assertIsNone(body["completed_by"])
        self.assertEqual(body["proof_note"], "")
        self.assertEqual(body["steps_done"], 2)
        actions = [event["action"] for event in body["events"]]
        self.assertEqual(actions[0], "reopened")
        self.assertEqual(actions.count("step_checked"), 2)
        self.assertEqual(actions.count("updated"), 1)
        self.assertEqual(actions.count("assigned"), 1)

    def test_404s_and_invalid_transition_conflict(self) -> None:
        missing = "wrk_missing"
        self.assertEqual(self.client.get(f"/api/items/{missing}").status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/items/{missing}").json(),
            {"detail": "work item not found: wrk_missing"},
        )
        self.assertEqual(
            self.client.patch(f"/api/items/{missing}", json={"title": "X"}).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/items/{missing}/transition", json={"action": "start"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/items/{missing}/steps/stp_x", json={"done": True}
            ).status_code,
            404,
        )

        item = self.client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Plain item",
                "checklist": [],
            },
        ).json()
        item_id = item["id"]
        self.assertEqual(item["steps"], [])
        self.assertEqual(item["events"][0]["action"], "created")

        # Missing step on a real item is 404.
        self.assertEqual(
            self.client.post(
                f"/api/items/{item_id}/steps/stp_missing", json={"done": True}
            ).status_code,
            404,
        )

        # Invalid transition (resume from open) -> 409; state unchanged.
        conflict = self.client.post(
            f"/api/items/{item_id}/transition", json={"action": "resume"}
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json(), {"detail": "cannot resume a open item"})
        self.assertEqual(
            self.client.get(f"/api/items/{item_id}").json()["state"], "open"
        )

        # Unknown action -> 400.
        unknown = self.client.post(
            f"/api/items/{item_id}/transition", json={"action": "explode"}
        )
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(unknown.json(), {"detail": "unknown action: explode"})

        # Complete from open, then start from done -> 409.
        done = self.client.post(
            f"/api/items/{item_id}/transition", json={"action": "complete"}
        )
        self.assertEqual(done.status_code, 200)
        invalid_start = self.client.post(
            f"/api/items/{item_id}/transition", json={"action": "start"}
        )
        self.assertEqual(invalid_start.status_code, 409)
        self.assertEqual(invalid_start.json(), {"detail": "cannot start a done item"})

    def test_overview_and_list_routes_pass_filters(self) -> None:
        due_today = self.client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Today task",
                "due_on": "2026-12-23",
                "owner_id": self.user1,
            },
        ).json()
        overdue = self.client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Late task",
                "due_on": "2026-12-20",
                "owner_id": self.user2,
            },
        ).json()
        self.client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Someday task"},
        )

        overview = self.client.get(
            "/api/overview", params={"today": "2026-12-23"}
        )
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.json()["today"], "2026-12-23")
        self.assertEqual(
            overview.json()["counts"]["overdue"], 1
        )
        self.assertEqual(overview.json()["counts"]["due_today"], 1)
        self.assertEqual(overview.json()["counts"]["unscheduled"], 1)
        self.assertEqual(
            overview.json()["buckets"]["overdue"][0]["id"], overdue["id"]
        )
        self.assertEqual(
            overview.json()["buckets"]["due_today"][0]["id"], due_today["id"]
        )

        filtered = self.client.get(
            "/api/overview",
            params={"today": "2026-12-23", "owner_id": self.user2},
        )
        self.assertEqual(filtered.json()["counts"]["open_total"], 1)
        self.assertEqual(filtered.json()["counts"]["overdue"], 1)

        listed = self.client.get(
            "/api/items",
            params={"view": "overdue", "today": "2026-12-23"},
        )
        self.assertEqual(listed.status_code, 200)
        body = listed.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["limit"], 50)
        self.assertEqual(body["offset"], 0)
        self.assertEqual([item["id"] for item in body["items"]], [overdue["id"]])

        page = self.client.get(
            "/api/items",
            params={"view": "all", "today": "2026-12-23", "limit": 1, "offset": 1},
        )
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json()["total"], 3)
        self.assertEqual(len(page.json()["items"]), 1)

        bad_view = self.client.get("/api/items", params={"view": "nope"})
        self.assertEqual(bad_view.status_code, 400)
        self.assertEqual(bad_view.json(), {"detail": "invalid view: nope"})
        bad_state = self.client.get("/api/items", params={"state": "frozen"})
        self.assertEqual(bad_state.status_code, 400)
        self.assertEqual(bad_state.json(), {"detail": "invalid state: frozen"})
        bad_order = self.client.get("/api/items", params={"order": "random"})
        self.assertEqual(bad_order.status_code, 400)
        self.assertEqual(bad_order.json(), {"detail": "invalid order: random"})
        bad_priority = self.client.get(
            "/api/overview",
            params={"today": "2026-12-23", "priority": "urgent"},
        )
        self.assertEqual(bad_priority.status_code, 400)
        self.assertEqual(
            bad_priority.json(), {"detail": "invalid priority: urgent"}
        )
        ordered = self.client.get(
            "/api/items",
            params={"view": "all", "today": "2026-12-23", "order": "priority"},
        )
        self.assertEqual(ordered.status_code, 200)
        overview_priority = self.client.get(
            "/api/overview",
            params={"today": "2026-12-23", "priority": "normal"},
        )
        self.assertEqual(overview_priority.status_code, 200)
        self.assertEqual(overview_priority.json()["counts"]["open_total"], 3)
