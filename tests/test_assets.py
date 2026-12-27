"""Assets and locations v1: tree CRUD, counts, item links and filters."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

ASSET_KEYS = {
    "id",
    "name",
    "kind",
    "parent_id",
    "active",
    "path",
    "open_count",
    "overdue_count",
}


class AssetApiTests(DBTestCase):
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

    def test_tree_crud_permissions_cycles_deactivate_and_no_delete(self) -> None:
        admin = self._client(self.admin)
        manager = self._client(self.manager)
        member = self._client(self.member)
        viewer = self._client(self.viewer)
        anon = self._client()

        plant = admin.post(
            "/api/assets", json={"name": "Plant", "kind": "Site"}
        )
        self.assertEqual(plant.status_code, 201, plant.text)
        plant_body = plant.json()
        self.assertEqual(set(plant_body), ASSET_KEYS)
        self.assertTrue(plant_body["id"].startswith("ast_"))
        self.assertEqual(plant_body["name"], "Plant")
        self.assertEqual(plant_body["kind"], "Site")
        self.assertIsNone(plant_body["parent_id"])
        self.assertTrue(plant_body["active"])
        self.assertEqual(plant_body["path"], "Plant")
        self.assertEqual(plant_body["open_count"], 0)
        self.assertEqual(plant_body["overdue_count"], 0)
        plant_id = plant_body["id"]

        wha = manager.post(
            "/api/assets",
            json={"name": "Warehouse A", "parent_id": plant_id},
        )
        self.assertEqual(wha.status_code, 201, wha.text)
        wha_id = wha.json()["id"]
        self.assertEqual(wha.json()["path"], "Plant / Warehouse A")
        self.assertEqual(wha.json()["parent_id"], plant_id)

        door = admin.post(
            "/api/assets",
            json={"name": "Door 12", "kind": "Door", "parent_id": wha_id},
        )
        self.assertEqual(door.status_code, 201, door.text)
        door_id = door.json()["id"]
        self.assertEqual(
            door.json()["path"], "Plant / Warehouse A / Door 12"
        )

        whb = admin.post(
            "/api/assets", json={"name": "Warehouse B", "parent_id": plant_id}
        )
        self.assertEqual(whb.status_code, 201, whb.text)
        whb_id = whb.json()["id"]

        for client in (admin, manager, member, viewer):
            with self.subTest(role=client):
                listed = client.get("/api/assets")
                self.assertEqual(listed.status_code, 200, listed.text)
                assets = listed.json()["assets"]
                self.assertEqual(len(assets), 4)
                for row in assets:
                    self.assertEqual(set(row), ASSET_KEYS)
                by_id = {row["id"]: row for row in assets}
                self.assertEqual(
                    by_id[door_id]["path"], "Plant / Warehouse A / Door 12"
                )
                self.assertEqual(by_id[plant_id]["name"], "Plant")

        self.assertEqual(anon.get("/api/assets").status_code, 401)
        self.assertEqual(anon.get(f"/api/assets/{plant_id}").status_code, 401)
        detail = member.get(f"/api/assets/{plant_id}")
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(set(detail.json()), ASSET_KEYS)
        self.assertEqual(detail.json()["path"], "Plant")
        missing = admin.get("/api/assets/ast_missing")
        self.assertEqual(missing.status_code, 404, missing.text)
        self.assertEqual(
            missing.json(), {"detail": "asset not found: ast_missing"}
        )

        # Permissions: admin/manager mutate; member/viewer/anon denied.
        for client in (member, viewer):
            with self.subTest(denied_role=client):
                denied_create = client.post(
                    "/api/assets", json={"name": "Hacked"}
                )
                self.assertEqual(denied_create.status_code, 403, denied_create.text)
                denied_patch = client.patch(
                    f"/api/assets/{plant_id}", json={"name": "Hacked"}
                )
                self.assertEqual(denied_patch.status_code, 403, denied_patch.text)
        self.assertEqual(
            anon.post("/api/assets", json={"name": "Hacked"}).status_code, 401
        )
        self.assertEqual(
            anon.patch(
                f"/api/assets/{plant_id}", json={"name": "Hacked"}
            ).status_code,
            401,
        )

        # Validation and duplicates.
        bad_payloads = [
            ({}, 400),
            ({"name": "   "}, 400),
            ({"name": "x" * 101}, 400),
            ({"name": 5}, 400),
            ({"name": "Bad", "kind": 5}, 400),
            ({"name": "Bad", "kind": "k" * 51}, 400),
            ({"name": "Bad", "parent_id": "ast_missing"}, 400),
            ({"name": "Bad", "parent_id": 5}, 400),
            ({"name": "Bad", "active": "yes"}, 400),
        ]
        for payload, status in bad_payloads:
            with self.subTest(payload=payload):
                response = admin.post("/api/assets", json=payload)
                self.assertEqual(response.status_code, status, response.text)
        for duplicate in ("Plant", "  Plant  "):
            with self.subTest(duplicate=duplicate):
                response = admin.post("/api/assets", json={"name": duplicate})
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(
                    response.json(), {"detail": "asset name already exists"}
                )

        # PATCH: rename/kind/path, cycle guards, conflicts, validation.
        renamed = manager.patch(
            f"/api/assets/{wha_id}",
            json={"name": "Warehouse Alpha", "kind": "Storage"},
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json()["name"], "Warehouse Alpha")
        self.assertEqual(renamed.json()["kind"], "Storage")
        self.assertEqual(renamed.json()["path"], "Plant / Warehouse Alpha")
        door_after = admin.get(f"/api/assets/{door_id}").json()
        self.assertEqual(
            door_after["path"], "Plant / Warehouse Alpha / Door 12"
        )

        cycle = admin.patch(
            f"/api/assets/{plant_id}", json={"parent_id": door_id}
        )
        self.assertEqual(cycle.status_code, 400, cycle.text)
        self.assertIn("cycle", cycle.json()["detail"].lower())
        self_parent = admin.patch(
            f"/api/assets/{plant_id}", json={"parent_id": plant_id}
        )
        self.assertEqual(self_parent.status_code, 400, self_parent.text)
        self.assertIn("cycle", self_parent.json()["detail"].lower())
        self.assertEqual(
            admin.patch(
                f"/api/assets/{whb_id}", json={"name": "Plant"}
            ).status_code,
            409,
        )
        self.assertEqual(
            admin.patch(
                "/api/assets/ast_missing", json={"name": "Nope"}
            ).status_code,
            404,
        )
        for payload in (
            {"name": "  "},
            {"kind": 5},
            {"parent_id": "ast_missing"},
            {"active": None},
            {"active": "yes"},
        ):
            with self.subTest(patch=payload):
                bad = admin.patch(f"/api/assets/{whb_id}", json=payload)
                self.assertEqual(bad.status_code, 400, bad.text)
        same = admin.patch(f"/api/assets/{whb_id}", json={})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["name"], "Warehouse B")

        # Deactivate hides from default list; include_inactive=1 admin/manager only.
        deactivated = admin.patch(
            f"/api/assets/{whb_id}", json={"active": False}
        )
        self.assertEqual(deactivated.status_code, 200, deactivated.text)
        self.assertFalse(deactivated.json()["active"])
        default_ids = {
            row["id"] for row in member.get("/api/assets").json()["assets"]
        }
        self.assertNotIn(whb_id, default_ids)
        self.assertEqual(len(default_ids), 3)
        for client in (admin, manager):
            included = client.get("/api/assets?include_inactive=1")
            self.assertEqual(included.status_code, 200, included.text)
            included_ids = {row["id"] for row in included.json()["assets"]}
            self.assertIn(whb_id, included_ids)
            by_id = {row["id"]: row for row in included.json()["assets"]}
            self.assertFalse(by_id[whb_id]["active"])
        member_included = member.get("/api/assets?include_inactive=1")
        self.assertEqual(member_included.status_code, 200)
        self.assertNotIn(
            whb_id, {row["id"] for row in member_included.json()["assets"]}
        )
        inactive_detail = admin.get(f"/api/assets/{whb_id}")
        self.assertEqual(inactive_detail.status_code, 200)
        self.assertFalse(inactive_detail.json()["active"])

        deleted = admin.delete(f"/api/assets/{plant_id}")
        self.assertEqual(deleted.status_code, 405, deleted.text)
        self.assertEqual(
            admin.get(f"/api/assets/{plant_id}").status_code, 200
        )

    def test_counts_item_links_history_filters_overview_and_recurrence(self) -> None:
        admin = self._client(self.admin)
        member = self._client(self.member)
        task = self.add_type("Task")
        plant = self.add_asset("plant", "Plant", kind="Site")
        wha = self.add_asset("wha", "Warehouse A", parent_id=plant)
        door = self.add_asset("door", "Door 12", parent_id=wha)
        whb = self.add_asset("whb", "Warehouse B", parent_id=plant)
        outside = self.add_asset("outside", "Van 12")
        inactive = self.add_asset("inactive", "Old Shed", active=False)

        def create_item(title: str, asset_id=None, **extra):
            payload = {"type_id": task["id"], "title": title}
            if asset_id is not None:
                payload["asset_id"] = asset_id
            payload.update(extra)
            return admin.post("/api/items", json=payload)

        door_item = create_item(
            "Door work", door, due_on="2026-12-22"
        )
        self.assertEqual(door_item.status_code, 201, door_item.text)
        door_body = door_item.json()
        self.assertEqual(door_body["asset_id"], door)
        self.assertEqual(door_body["asset_name"], "Door 12")
        self.assertEqual(
            door_body["asset_path"], "Plant / Warehouse A / Door 12"
        )
        created_event = next(
            e for e in door_body["events"] if e["action"] == "created"
        )
        self.assertEqual(created_event["detail"]["asset_id"], door)
        door_item_id = door_body["id"]

        wha_item = create_item("Warehouse work", wha, due_on="2026-12-25")
        self.assertEqual(wha_item.status_code, 201, wha_item.text)
        wha_item_id = wha_item.json()["id"]
        self.assertEqual(
            wha_item.json()["asset_path"], "Plant / Warehouse A"
        )

        whb_item = create_item("B work", whb)
        self.assertEqual(whb_item.status_code, 201, whb_item.text)
        whb_item_id = whb_item.json()["id"]

        plant_done = create_item("Plant done", plant)
        self.assertEqual(plant_done.status_code, 201, plant_done.text)
        plant_done_id = plant_done.json()["id"]
        completed = admin.post(
            f"/api/items/{plant_done_id}/transition",
            json={"action": "complete"},
        )
        self.assertEqual(completed.status_code, 200, completed.text)

        outside_item = create_item("Van work", outside, due_on="2026-12-24")
        self.assertEqual(outside_item.status_code, 201, outside_item.text)
        outside_item_id = outside_item.json()["id"]
        unassigned = create_item("No asset")
        self.assertEqual(unassigned.status_code, 201, unassigned.text)
        unassigned_id = unassigned.json()["id"]
        self.assertIsNone(unassigned.json()["asset_id"])
        self.assertIsNone(unassigned.json()["asset_name"])
        self.assertIsNone(unassigned.json()["asset_path"])

        for bad_asset, status, detail_part in (
            ("ast_missing", 400, "unknown asset"),
            (inactive, 400, "not active"),
            (5, 400, "asset_id must be text"),
        ):
            with self.subTest(bad_asset=bad_asset):
                bad = create_item("Bad asset", bad_asset)
                self.assertEqual(bad.status_code, status, bad.text)
                self.assertIn(detail_part, bad.json()["detail"])
        blank = create_item("Blank asset", "")
        self.assertEqual(blank.status_code, 201, blank.text)
        self.assertIsNone(blank.json()["asset_id"])
        blank_id = blank.json()["id"]

        # PATCH asset_id sets, clears, validates and notes the history change.
        patched = admin.patch(
            f"/api/items/{unassigned_id}", json={"asset_id": door}
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["asset_id"], door)
        self.assertEqual(
            patched.json()["asset_path"], "Plant / Warehouse A / Door 12"
        )
        updated_event = patched.json()["events"][0]
        self.assertEqual(updated_event["action"], "updated")
        self.assertEqual(
            updated_event["detail"]["changes"]["asset_id"],
            {"from": None, "to": door},
        )
        cleared = admin.patch(
            f"/api/items/{unassigned_id}", json={"asset_id": None}
        )
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()["asset_id"])
        self.assertIsNone(cleared.json()["asset_name"])
        self.assertIsNone(cleared.json()["asset_path"])
        self.assertEqual(
            cleared.json()["events"][0]["detail"]["changes"]["asset_id"],
            {"from": door, "to": None},
        )
        for bad_asset in ("ast_missing", inactive, 5):
            with self.subTest(patch_asset=bad_asset):
                bad_patch = admin.patch(
                    f"/api/items/{unassigned_id}", json={"asset_id": bad_asset}
                )
                self.assertEqual(bad_patch.status_code, 400, bad_patch.text)
        self.assertIsNone(
            work.get_item(self.conn, unassigned_id)["asset_id"]
        )

        # Distinct clean-up: remove extra blank-asset item from counts.
        work.transition(self.conn, blank_id, "cancel")
        work.transition(self.conn, outside_item_id, "cancel")

        # Asset list and detail counts roll up descendants.
        listed = member.get("/api/assets?today=2026-12-23")
        self.assertEqual(listed.status_code, 200, listed.text)
        by_id = {row["id"]: row for row in listed.json()["assets"]}
        self.assertEqual(by_id[plant]["open_count"], 3)
        self.assertEqual(by_id[plant]["overdue_count"], 1)
        self.assertEqual(by_id[wha]["open_count"], 2)
        self.assertEqual(by_id[wha]["overdue_count"], 1)
        self.assertEqual(by_id[door]["open_count"], 1)
        self.assertEqual(by_id[door]["overdue_count"], 1)
        self.assertEqual(by_id[whb]["open_count"], 1)
        self.assertEqual(by_id[whb]["overdue_count"], 0)
        detail = member.get(f"/api/assets/{wha}?today=2026-12-23")
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["open_count"], 2)
        self.assertEqual(detail.json()["overdue_count"], 1)
        self.assertEqual(detail.json()["path"], "Plant / Warehouse A")

        # Item list asset filter includes descendants and validates the id.
        filtered = admin.get(
            f"/api/items?asset_id={plant}&today=2026-12-23"
        )
        self.assertEqual(filtered.status_code, 200, filtered.text)
        filtered_body = filtered.json()
        self.assertEqual(filtered_body["total"], 3)
        self.assertEqual(
            {row["id"] for row in filtered_body["items"]},
            {door_item_id, wha_item_id, whb_item_id},
        )
        for row in filtered_body["items"]:
            self.assertIn("asset_id", row)
            self.assertIn("asset_name", row)
            self.assertIn("asset_path", row)
        sub = admin.get(f"/api/items?asset_id={wha}")
        self.assertEqual(
            {row["id"] for row in sub.json()["items"]},
            {door_item_id, wha_item_id},
        )
        self.assertEqual(sub.json()["total"], 2)
        bad_filter = admin.get("/api/items?asset_id=ast_missing")
        self.assertEqual(bad_filter.status_code, 400, bad_filter.text)
        self.assertIn("unknown asset", bad_filter.json()["detail"])

        # Overview asset filter includes descendants.
        overview = admin.get(
            f"/api/overview?asset_id={plant}&today=2026-12-23"
        )
        self.assertEqual(overview.status_code, 200, overview.text)
        body = overview.json()
        self.assertEqual(body["counts"]["open_total"], 3)
        self.assertEqual(body["counts"]["overdue"], 1)
        self.assertEqual(body["counts"]["next_7_days"], 1)
        self.assertEqual(body["counts"]["unscheduled"], 1)
        self.assertEqual(
            [row["id"] for row in body["buckets"]["overdue"]], [door_item_id]
        )
        self.assertEqual(
            [row["id"] for row in body["buckets"]["next_7_days"]],
            [wha_item_id],
        )
        self.assertEqual(
            [row["id"] for row in body["buckets"]["unscheduled"]],
            [whb_item_id],
        )
        self.assertNotIn(
            plant_done_id,
            [row["id"] for row in body["buckets"]["overdue"]],
        )
        sub_overview = admin.get(
            f"/api/overview?asset_id={wha}&today=2026-12-23"
        )
        self.assertEqual(sub_overview.status_code, 200, sub_overview.text)
        self.assertEqual(sub_overview.json()["counts"]["open_total"], 2)
        self.assertEqual(sub_overview.json()["counts"]["overdue"], 1)
        self.assertEqual(sub_overview.json()["counts"]["next_7_days"], 1)
        self.assertEqual(sub_overview.json()["counts"]["unscheduled"], 0)
        bad_overview = admin.get("/api/overview?asset_id=ast_missing")
        self.assertEqual(bad_overview.status_code, 400, bad_overview.text)

        # Recurrence rules accept, expose and propagate asset_id.
        rule_response = admin.post(
            "/api/recurrences",
            json={
                "type_id": task["id"],
                "title": "Inspect door",
                "interval_days": 7,
                "next_due_on": "2026-12-20",
                "asset_id": door,
            },
        )
        self.assertEqual(rule_response.status_code, 201, rule_response.text)
        rule = rule_response.json()
        self.assertEqual(rule["asset_id"], door)
        self.assertEqual(rule["asset_name"], "Door 12")
        self.assertEqual(
            rule["asset_path"], "Plant / Warehouse A / Door 12"
        )
        run = admin.post("/api/recurrences/run?today=2026-12-23")
        self.assertEqual(run.status_code, 200, run.text)
        self.assertEqual(len(run.json()["created"]), 1)
        spawned_id = run.json()["created"][0]["id"]
        spawned = admin.get(f"/api/items/{spawned_id}").json()
        self.assertEqual(spawned["asset_id"], door)
        self.assertEqual(spawned["asset_name"], "Door 12")
        self.assertEqual(
            spawned["asset_path"], "Plant / Warehouse A / Door 12"
        )
        spawned_created = next(
            event for event in spawned["events"] if event["action"] == "created"
        )
        self.assertEqual(spawned_created["detail"]["asset_id"], door)
        rules = admin.get("/api/recurrences").json()["rules"]
        listed_rule = next(row for row in rules if row["id"] == rule["id"])
        self.assertEqual(listed_rule["asset_id"], door)
        self.assertEqual(listed_rule["asset_path"], rule["asset_path"])
        for bad_asset in ("ast_missing", inactive, 5):
            with self.subTest(rule_asset=bad_asset):
                bad_rule = admin.post(
                    "/api/recurrences",
                    json={
                        "type_id": task["id"],
                        "title": "Bad asset rule",
                        "interval_days": 7,
                        "next_due_on": "2026-12-20",
                        "asset_id": bad_asset,
                    },
                )
                self.assertEqual(bad_rule.status_code, 400, bad_rule.text)
