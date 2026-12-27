"""API recurrence routes: create, list, run (idempotent), pause/activate."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class ApiRecurrenceTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.admin = self.add_user("admin", role="admin")
        self.login(self.client, self.admin)
        self.user1 = self.add_person("user1", "User 1", "Site Manager")
        self.type = self.add_type(
            "Inspection", default_checklist=["Check A", "Check B"]
        )

    def test_recurrence_create_run_and_pause(self) -> None:
        created = self.client.post(
            "/api/recurrences",
            json={
                "type_id": self.type["id"],
                "title": "Weekly check",
                "subject": "Warehouse A",
                "details": "Walk the route",
                "owner_id": self.user1,
                "interval_days": 7,
                "next_due_on": "2026-12-16",
            },
        )
        self.assertEqual(created.status_code, 201)
        rule = created.json()
        rule_id = rule["id"]
        self.assertTrue(rule_id.startswith("rec_"))
        self.assertEqual(rule["checklist"], ["Check A", "Check B"])
        self.assertEqual(rule["type_name"], "Inspection")
        self.assertEqual(rule["owner_name"], "User 1")
        self.assertTrue(rule["active"])
        self.assertEqual(rule["spawned_count"], 0)

        run = self.client.post(
            "/api/recurrences/run", params={"today": "2026-12-23"}
        )
        self.assertEqual(run.status_code, 200)
        body = run.json()
        self.assertEqual(body["today"], "2026-12-23")
        self.assertEqual(
            [item["due_on"] for item in body["created"]],
            ["2026-12-16", "2026-12-23"],
        )
        self.assertTrue(
            all(item["recurrence_id"] == rule_id for item in body["created"])
        )
        self.assertTrue(all(item["title"] == "Weekly check" for item in body["created"]))

        again = self.client.post(
            "/api/recurrences/run", params={"today": "2026-12-23"}
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json(), {"today": "2026-12-23", "created": []})

        listed = self.client.get("/api/recurrences")
        self.assertEqual(listed.status_code, 200)
        rules = {row["id"]: row for row in listed.json()["rules"]}
        self.assertEqual(rules[rule_id]["spawned_count"], 2)
        self.assertEqual(rules[rule_id]["next_due_on"], "2026-12-30")
        self.assertEqual(rules[rule_id]["last_spawned_on"], "2026-12-23")

        paused = self.client.patch(
            f"/api/recurrences/{rule_id}", json={"active": False}
        )
        self.assertEqual(paused.status_code, 200)
        self.assertFalse(paused.json()["active"])
        resumed = self.client.patch(
            f"/api/recurrences/{rule_id}", json={"active": True}
        )
        self.assertEqual(resumed.status_code, 200)
        self.assertTrue(resumed.json()["active"])

        missing = self.client.patch(
            "/api/recurrences/rec_missing", json={"active": False}
        )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(
            missing.json(), {"detail": "recurrence rule not found: rec_missing"}
        )

    def test_recurrence_validation_errors(self) -> None:
        base = {
            "type_id": self.type["id"],
            "title": "Rule",
            "owner_id": self.user1,
            "interval_days": 7,
            "next_due_on": "2026-12-23",
        }
        cases = [
            ({**base, "type_id": "typ_missing"}, 400, "unknown work type: typ_missing"),
            ({**base, "owner_id": "per_missing"}, 400, "unknown person: per_missing"),
            ({**base, "title": "   "}, 400, "title is required"),
        ]
        for payload, status, detail in cases:
            with self.subTest(detail=detail):
                response = self.client.post("/api/recurrences", json=payload)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), {"detail": detail})

        # Schema-level bounds reject out-of-range intervals before the domain.
        for interval in (0, 3651):
            response = self.client.post(
                "/api/recurrences", json={**base, "interval_days": interval}
            )
            self.assertEqual(response.status_code, 422)
        missing_due = self.client.post(
            "/api/recurrences",
            json={k: v for k, v in base.items() if k != "next_due_on"},
        )
        self.assertEqual(missing_due.status_code, 422)
        self.assertEqual(self.client.get("/api/recurrences").json()["rules"], [])
