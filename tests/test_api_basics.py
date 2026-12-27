"""API basics: health, config, people, types routes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.version import app_version

from .support import TEST_DATABASE_URL, DBTestCase


class ApiBasicsTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.admin = self.add_user("admin", role="admin")
        self.login(self.client, self.admin)

    def test_health_ok(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "ok",
                "version": app_version,
                "company": "Company",
                "config_version": 1,
            },
        )

    def test_pwa_files_public_content_type_and_no_cache(self) -> None:
        anon = TestClient(create_app(database_url=TEST_DATABASE_URL))
        expected = {
            "/sw.js": "text/javascript",
            "/manifest.webmanifest": "application/manifest+json",
            "/icon.svg": "image/svg+xml",
        }
        for path, media_type in expected.items():
            with self.subTest(path=path):
                response = anon.get(path)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(
                    response.headers["content-type"].startswith(media_type),
                    response.headers["content-type"],
                )
                self.assertEqual(response.headers.get("cache-control"), "no-cache")
                self.assertGreater(len(response.content), 0)

    def test_health_503_when_database_unreachable(self) -> None:
        app = create_app(database_url="postgresql://work:work@127.0.0.1:59999/nope")
        client = TestClient(app)
        response = client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertIn("detail", body)

    def test_config(self) -> None:
        response = self.client.get("/api/config")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "company": "Company",
                "slug": "company",
                "config_version": 1,
                "states": ["open", "in_progress", "blocked", "done", "cancelled"],
                "open_states": ["open", "in_progress", "blocked"],
                "priorities": ["low", "normal", "high"],
                "attachment_max_bytes": 10 * 1024 * 1024,
                "attachment_max_per_item": 10,
                "test_mode": False,
                "ask_enabled": False,
                "stt_enabled": False,
                "workers_see_all": False,
            },
        )

    def test_people_lists_only_active_sorted_by_name(self) -> None:
        self.add_person("user2", "User 2", "Maintenance Lead", "user2@example.com")
        self.add_person("user1", "User 1", "Site Manager", "user1@example.com")
        self.add_person("old", "Old Timer", active=False)
        response = self.client.get("/api/people")
        self.assertEqual(response.status_code, 200)
        people = response.json()["people"]
        self.assertEqual([p["name"] for p in people], ["User 1", "User 2"])
        self.assertEqual(
            people[0],
            {
                "id": "per_user1",
                "name": "User 1",
                "title": "Site Manager",
                "email": "user1@example.com",
                "team_id": None,
                "team_name": None,
            },
        )

    def test_types_create_list_and_duplicate_conflict(self) -> None:
        created = self.client.post(
            "/api/types",
            json={
                "name": "Inspection",
                "description": "Scheduled checks",
                "default_checklist": ["Check", "Sign"],
                "default_recurrence_days": 14,
            },
        )
        self.assertEqual(created.status_code, 201)
        body = created.json()
        self.assertTrue(body["id"].startswith("typ_"))
        self.assertEqual(body["name"], "Inspection")
        self.assertEqual(body["default_checklist"], ["Check", "Sign"])
        self.assertEqual(body["default_recurrence_days"], 14)

        duplicate = self.client.post("/api/types", json={"name": "Inspection"})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(
            duplicate.json(), {"detail": "work type already exists: Inspection"}
        )
        spaced = self.client.post("/api/types", json={"name": "  Inspection  "})
        self.assertEqual(spaced.status_code, 409)

        blank = self.client.post("/api/types", json={"name": "   "})
        self.assertEqual(blank.status_code, 400)
        self.assertEqual(blank.json(), {"detail": "type name is required"})

        item = self.client.post(
            "/api/items", json={"type_id": body["id"], "title": "Check 1"}
        )
        self.assertEqual(item.status_code, 201)
        item_id = item.json()["id"]
        started = self.client.post(
            f"/api/items/{item_id}/transition", json={"action": "start"}
        )
        self.assertEqual(started.status_code, 200)

        listed = self.client.get("/api/types")
        self.assertEqual(listed.status_code, 200)
        types = {row["name"]: row for row in listed.json()["types"]}
        self.assertEqual(set(types), {"Inspection"})
        self.assertEqual(types["Inspection"]["item_count"], 1)
        self.assertEqual(types["Inspection"]["open_count"], 1)
        self.assertEqual(types["Inspection"]["default_checklist"], ["Check", "Sign"])
        self.assertEqual(types["Inspection"]["fields"], [])

    def test_type_fields_validation_and_exposure(self) -> None:
        defs = [
            {"key": "reading", "label": "Reading", "kind": "number", "unit": " bar "},
            {
                "key": "shift",
                "label": "Shift",
                "kind": "select",
                "required": True,
                "options": ["Day", "Night"],
            },
            {"key": "notes", "label": "Notes", "kind": "textarea"},
            {"key": "tag", "label": "Tag", "kind": "text"},
        ]
        created = self.client.post(
            "/api/types", json={"name": "Meter", "fields": defs}
        )
        self.assertEqual(created.status_code, 201)
        body = created.json()
        self.assertEqual(
            body["fields"],
            [
                {
                    "key": "reading",
                    "label": "Reading",
                    "kind": "number",
                    "required": False,
                    "unit": "bar",
                },
                {
                    "key": "shift",
                    "label": "Shift",
                    "kind": "select",
                    "required": True,
                    "options": ["Day", "Night"],
                },
                {"key": "notes", "label": "Notes", "kind": "textarea", "required": False},
                {"key": "tag", "label": "Tag", "kind": "text", "required": False},
            ],
        )
        listed = self.client.get("/api/types").json()["types"]
        self.assertEqual(listed[0]["fields"], body["fields"])

        bad_defs = [
            {"key": "Bad", "label": "X", "kind": "text"},
            {"key": "1x", "label": "X", "kind": "text"},
            {"key": "a", "label": "X", "kind": "bogus"},
            {"key": "a", "label": "", "kind": "text"},
            {"key": "a", "label": "X", "kind": "select"},
            {"key": "a", "label": "X", "kind": "select", "options": []},
            {"key": "a", "label": "X", "kind": "select", "options": ["A", "A"]},
            {"key": "a", "label": "X", "kind": "text", "unit": "bar"},
            {"key": "a", "label": "X", "kind": "number", "min": "low"},
            {"key": "a", "label": "X", "kind": "number", "min": 5, "max": 1},
            {"key": "a", "label": "X", "kind": "text", "required": "yes"},
        ]
        for bad in bad_defs:
            response = self.client.post(
                "/api/types", json={"name": "Bad", "fields": [bad]}
            )
            self.assertEqual(response.status_code, 400, bad)
        dup = self.client.post(
            "/api/types",
            json={
                "name": "Bad",
                "fields": [
                    {"key": "a", "label": "A", "kind": "text"},
                    {"key": "a", "label": "B", "kind": "text"},
                ],
            },
        )
        self.assertEqual(dup.status_code, 400)
        too_many = self.client.post(
            "/api/types",
            json={
                "name": "Bad",
                "fields": [
                    {"key": f"f{i}", "label": f"F{i}", "kind": "text"}
                    for i in range(21)
                ],
            },
        )
        self.assertEqual(too_many.status_code, 400)
        not_list = self.client.post(
            "/api/types", json={"name": "Bad", "fields": {"a": 1}}
        )
        self.assertEqual(not_list.status_code, 400)
