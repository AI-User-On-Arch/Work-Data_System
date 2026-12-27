"""Tags, saved views, bulk edits and archive (v1 contract)."""

from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase


class TagsViewsBulkArchiveTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.ops = self.add_team("ops", "Ops")
        self.other = self.add_team("other", "Other")
        self.alice = self.add_person("alicep", "Alice", team_id=self.ops)
        self.bob = self.add_person("bobp", "Bob", team_id=self.ops)
        self.carol = self.add_person("carolp", "Carol", team_id=self.other)
        self.admin_person = self.add_person("adminp", "Admin Person")
        self.manager_person = self.add_person("managerp", "Manager Person")
        self.viewer_person = self.add_person("viewerp", "Viewer Person")
        self.loner_person = self.add_person("lonerp", "Loner Person")
        self.admin = self.add_user(
            "admin", role="admin", name="Admin", person_id=self.admin_person
        )
        self.manager = self.add_user(
            "manager",
            role="manager",
            name="Manager",
            person_id=self.manager_person,
        )
        self.member = self.add_user(
            "member", role="member", name="Member", person_id=self.bob
        )
        self.alice_user = self.add_user(
            "alice_user", role="member", name="Alice", person_id=self.alice
        )
        self.viewer = self.add_user(
            "viewer",
            role="viewer",
            name="Viewer",
            person_id=self.viewer_person,
        )
        self.loner_user = self.add_user(
            "loner_user",
            role="member",
            name="Loner",
            person_id=self.loner_person,
        )
        self.task = self.add_type("Task")

    def _client(self, user: dict | None = None) -> TestClient:
        client = TestClient(self.app)
        if user is not None:
            self.login(client, user)
        return client

    def _make(self, title: str, **fields) -> dict:
        data = {"type_id": self.task["id"], "title": title}
        data.update(fields)
        return work.create_item(self.conn, data)

    def _tags_map(self, client: TestClient) -> dict[str, int]:
        res = client.get("/api/tags")
        self.assertEqual(res.status_code, 200, res.text)
        rows = res.json()["tags"]
        for row in rows:
            self.assertEqual(set(row), {"id", "name", "count"})
        return {row["name"]: row["count"] for row in rows}

    # -- tags -------------------------------------------------------------

    def test_tags_normalize_limits_autocreate_counts_and_item_json(self) -> None:
        member = self._client(self.member)
        viewer = self._client(self.viewer)
        admin = self._client(self.admin)

        created = member.post(
            "/api/items",
            json={
                "type_id": self.task["id"],
                "title": "Tagged A",
                "tags": ["  Safety ", "URGENT", "safety"],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertIn("archived_at", body)
        self.assertIsNone(body["archived_at"])
        self.assertEqual(
            [tag["name"] for tag in body["tags"]], ["safety", "urgent"]
        )
        for tag in body["tags"]:
            self.assertEqual(set(tag), {"id", "name"})
            self.assertTrue(tag["id"].startswith("tag_"))
        item_id = body["id"]
        self.assertEqual(
            self._tags_map(viewer), {"safety": 1, "urgent": 1}
        )

        second = admin.post(
            "/api/items",
            json={
                "type_id": self.task["id"],
                "title": "Tagged B",
                "tags": ["safety", "Oil"],
            },
        )
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(
            [tag["name"] for tag in second.json()["tags"]],
            ["oil", "safety"],
        )
        self.assertEqual(
            self._tags_map(viewer),
            {"oil": 1, "safety": 2, "urgent": 1},
        )

        patched = member.patch(
            f"/api/items/{item_id}", json={"tags": ["Oil Leak", "URGENT"]}
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(
            [tag["name"] for tag in patched.json()["tags"]],
            ["oil leak", "urgent"],
        )
        counts = self._tags_map(viewer)
        self.assertEqual(counts["safety"], 1)
        self.assertEqual(counts["oil leak"], 1)
        self.assertEqual(counts["urgent"], 1)

        cleared = member.patch(f"/api/items/{item_id}", json={"tags": []})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(cleared.json()["tags"], [])
        self.assertEqual(self._tags_map(viewer)["oil leak"], 0)

        denied = viewer.patch(
            f"/api/items/{item_id}", json={"tags": ["nope"]}
        )
        self.assertEqual(denied.status_code, 403, denied.text)

        eleven = [f"tag{i}" for i in range(11)]
        for bad in (eleven, [""], ["x" * 25], "safety", [1], ["ok", 2]):
            with self.subTest(bad=bad):
                res = admin.post(
                    "/api/items",
                    json={
                        "type_id": self.task["id"],
                        "title": "Bad tags",
                        "tags": bad,
                    },
                )
                self.assertEqual(res.status_code, 400, res.text)
        bad_patch = admin.patch(
            f"/api/items/{item_id}", json={"tags": ["x" * 25]}
        )
        self.assertEqual(bad_patch.status_code, 400, bad_patch.text)
        untouched = self._client(self.viewer).get(
            f"/api/items/{item_id}"
        )
        self.assertEqual(untouched.json()["tags"], [])

    def test_tag_filter_items_and_query(self) -> None:
        a = self._make("Alpha", tags=["safety", "urgent"])
        b = self._make("Beta", tags=["safety"])
        c = self._make("Gamma", tags=["other"])
        self._make("Delta")
        client = self._client(self.viewer)

        def ids(response) -> set[str]:
            self.assertEqual(response.status_code, 200, response.text)
            return {item["id"] for item in response.json()["items"]}

        self.assertEqual(
            ids(client.get("/api/items", params={"view": "all", "tag": "safety"})),
            {a["id"], b["id"]},
        )
        self.assertEqual(
            ids(
                client.get(
                    "/api/items",
                    params=[
                        ("view", "all"),
                        ("tag", "safety"),
                        ("tag", "urgent"),
                    ],
                )
            ),
            {a["id"]},
        )
        self.assertEqual(
            ids(client.get("/api/items", params={"view": "all", "tag": "SAFETY"})),
            {a["id"], b["id"]},
        )
        self.assertEqual(
            ids(client.get("/api/items", params={"view": "all", "tag": "missing"})),
            set(),
        )
        self.assertEqual(
            ids(
                client.get(
                    "/api/items",
                    params={"view": "all", "tag": "other"},
                )
            ),
            {c["id"]},
        )

        admin = self._client(self.admin)
        self.assertEqual(
            ids(admin.get("/api/query/items", params={"tag": "safety"})),
            {a["id"], b["id"]},
        )
        self.assertEqual(
            ids(
                admin.get(
                    "/api/query/items",
                    params=[("tag", "safety"), ("tag", "urgent")],
                )
            ),
            {a["id"]},
        )
        self.assertEqual(
            ids(admin.get("/api/query/items", params={"tag": "OTHER"})),
            {c["id"]},
        )

    # -- saved views ------------------------------------------------------

    def test_saved_views_own_only_crud_limits_and_whitelist(self) -> None:
        alice = self._client(self.alice_user)
        viewer = self._client(self.viewer)
        params = {
            "view": "all",
            "state": "open",
            "type_id": self.task["id"],
            "owner_id": self.alice,
            "team_id": self.ops,
            "queue": "team",
            "priority": "high",
            "order": "priority",
            "q": "pump",
            "tag": "safety",
            "archived": "1",
        }
        created = alice.post(
            "/api/saved-views",
            json={"name": "  My view  ", "query_params": params},
        )
        self.assertEqual(created.status_code, 201, created.text)
        view = created.json()
        self.assertTrue(view["id"].startswith("svw_"))
        self.assertEqual(view["name"], "My view")
        self.assertEqual(view["user_id"], self.alice_user["id"])
        self.assertEqual(view["query_params"], params)
        self.assertIsNotNone(view["created_at"])

        listed = alice.get("/api/saved-views")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(
            [row["id"] for row in listed.json()["views"]], [view["id"]]
        )
        self.assertEqual(viewer.get("/api/saved-views").json(), {"views": []})

        other_delete = viewer.delete(f"/api/saved-views/{view['id']}")
        self.assertEqual(other_delete.status_code, 404, other_delete.text)
        still = alice.get("/api/saved-views").json()["views"]
        self.assertEqual(len(still), 1)

        duplicate = alice.post(
            "/api/saved-views",
            json={"name": "My view", "query_params": {"view": "open"}},
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)

        for bad in (
            {"name": "Bad key", "query_params": {"bogus": "1"}},
            {"name": "Bad params", "query_params": "open"},
            {"name": "x" * 61, "query_params": {}},
            {"name": "   ", "query_params": {}},
            {"name": "Bad value", "query_params": {"tag": ["a"]}},
        ):
            with self.subTest(bad=bad):
                res = alice.post("/api/saved-views", json=bad)
                self.assertEqual(res.status_code, 400, res.text)

        minimal = alice.post("/api/saved-views", json={"name": "Minimal"})
        self.assertEqual(minimal.status_code, 201, minimal.text)
        self.assertEqual(minimal.json()["query_params"], {})
        gone = alice.delete(f"/api/saved-views/{minimal.json()['id']}")
        self.assertEqual(gone.status_code, 204, gone.text)
        again = alice.delete(f"/api/saved-views/{minimal.json()['id']}")
        self.assertEqual(again.status_code, 404, again.text)

        viewer_created = viewer.post(
            "/api/saved-views",
            json={"name": "Viewer view", "query_params": {"view": "open"}},
        )
        self.assertEqual(viewer_created.status_code, 201, viewer_created.text)
        self.assertEqual(len(viewer.get("/api/saved-views").json()["views"]), 1)
        self.assertEqual(len(alice.get("/api/saved-views").json()["views"]), 1)

        loner = self._client(self.loner_user)
        for index in range(20):
            res = loner.post(
                "/api/saved-views",
                json={"name": f"View {index}", "query_params": {"view": "open"}},
            )
            self.assertEqual(res.status_code, 201, res.text)
        capped = loner.post(
            "/api/saved-views",
            json={"name": "Over limit", "query_params": {"view": "open"}},
        )
        self.assertEqual(capped.status_code, 409, capped.text)
        self.assertEqual(len(loner.get("/api/saved-views").json()["views"]), 20)

    # -- bulk -------------------------------------------------------------

    def test_bulk_permissions_partial_errors_and_no_state_changes(self) -> None:
        loner_item = self._make("Loner item")
        ops_item = self._make("Ops item", team_id=self.ops, tags=["safety"])
        other_item = self._make(
            "Other item", team_id=self.other, tags=["safety"]
        )
        lead_team = self.add_team("lead_team", "Lead Team", lead_id=self.alice)
        lead_item = self._make("Lead item", team_id=lead_team)
        member = self._client(self.member)
        admin = self._client(self.admin)
        manager = self._client(self.manager)
        viewer = self._client(self.viewer)

        first = member.post(
            "/api/items/bulk",
            json={
                "ids": [loner_item["id"], other_item["id"], "itm_missing"],
                "changes": {
                    "owner_id": self.alice,
                    "due_on": "2026-12-31",
                    "add_tags": ["Bulk", " safety "],
                },
            },
        )
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(body["updated"], 1)
        by_id = {row["id"]: row for row in body["results"]}
        self.assertEqual(
            [row["id"] for row in body["results"]],
            [loner_item["id"], other_item["id"], "itm_missing"],
        )
        self.assertTrue(by_id[loner_item["id"]]["ok"])
        self.assertNotIn("error", by_id[loner_item["id"]])
        self.assertFalse(by_id[other_item["id"]]["ok"])
        self.assertIn("only active members", by_id[other_item["id"]]["error"])
        self.assertFalse(by_id["itm_missing"]["ok"])
        self.assertIn("not found", by_id["itm_missing"]["error"])

        updated_loner = admin.get(f"/api/items/{loner_item['id']}").json()
        self.assertEqual(updated_loner["owner_id"], self.alice)
        self.assertEqual(updated_loner["due_on"], "2026-12-31")
        self.assertEqual(updated_loner["state"], "open")
        self.assertEqual(
            [tag["name"] for tag in updated_loner["tags"]],
            ["bulk", "safety"],
        )
        actions = [event["action"] for event in updated_loner["events"]]
        self.assertIn("updated", actions)

        unchanged_other = admin.get(f"/api/items/{other_item['id']}").json()
        self.assertIsNone(unchanged_other["owner_id"])
        self.assertEqual(
            [tag["name"] for tag in unchanged_other["tags"]], ["safety"]
        )

        lead_check = member.post(
            "/api/items/bulk",
            json={
                "ids": [lead_item["id"], ops_item["id"]],
                "changes": {"owner_id": self.alice},
            },
        )
        self.assertEqual(lead_check.status_code, 200, lead_check.text)
        lead_body = lead_check.json()
        self.assertEqual(lead_body["updated"], 1)
        lead_rows = {row["id"]: row for row in lead_body["results"]}
        self.assertFalse(lead_rows[lead_item["id"]]["ok"])
        self.assertIn(
            "only the team lead", lead_rows[lead_item["id"]]["error"]
        )
        self.assertTrue(lead_rows[ops_item["id"]]["ok"])

        lead_user = self._client(self.alice_user)
        allowed = lead_user.post(
            "/api/items/bulk",
            json={
                "ids": [lead_item["id"]],
                "changes": {"owner_id": self.alice},
            },
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json()["updated"], 1)

        moved = admin.post(
            "/api/items/bulk",
            json={
                "ids": [
                    ops_item["id"],
                    other_item["id"],
                    lead_item["id"],
                    "itm_nope",
                ],
                "changes": {
                    "team_id": self.ops,
                    "owner_id": None,
                    "due_on": None,
                    "remove_tags": [" safety "],
                    "add_tags": ["Final"],
                },
            },
        )
        self.assertEqual(moved.status_code, 200, moved.text)
        moved_body = moved.json()
        self.assertEqual(moved_body["updated"], 3)
        moved_rows = {row["id"]: row for row in moved_body["results"]}
        self.assertFalse(moved_rows["itm_nope"]["ok"])
        for item in (ops_item, other_item, lead_item):
            self.assertTrue(moved_rows[item["id"]]["ok"])
            detail = admin.get(f"/api/items/{item['id']}").json()
            self.assertEqual(detail["team_id"], self.ops)
            self.assertIsNone(detail["owner_id"])
            self.assertIsNone(detail["due_on"])
            self.assertEqual(
                [tag["name"] for tag in detail["tags"]], ["final"]
            )

        full = self._make(
            "Full tags", tags=[f"t{index}" for index in range(10)]
        )
        spare = self._make("Spare tags")
        partial = admin.post(
            "/api/items/bulk",
            json={
                "ids": [full["id"], spare["id"]],
                "changes": {"add_tags": ["extra"]},
            },
        )
        self.assertEqual(partial.status_code, 200, partial.text)
        partial_body = partial.json()
        self.assertEqual(partial_body["updated"], 1)
        partial_rows = {row["id"]: row for row in partial_body["results"]}
        self.assertFalse(partial_rows[full["id"]]["ok"])
        self.assertIn("too many tags", partial_rows[full["id"]]["error"])
        self.assertTrue(partial_rows[spare["id"]]["ok"])
        full_after = admin.get(f"/api/items/{full['id']}").json()
        self.assertEqual(len(full_after["tags"]), 10)

        manager_res = manager.post(
            "/api/items/bulk",
            json={
                "ids": [spare["id"]],
                "changes": {"owner_id": self.alice},
            },
        )
        self.assertEqual(manager_res.status_code, 200, manager_res.text)
        self.assertEqual(manager_res.json()["updated"], 1)

        self.assertEqual(
            viewer.post(
                "/api/items/bulk",
                json={
                    "ids": [spare["id"]],
                    "changes": {"owner_id": self.alice},
                },
            ).status_code,
            403,
        )
        for payload in (
            {"ids": [spare["id"]], "changes": {"state": "done"}},
            {"ids": [spare["id"]], "changes": {"archived": True}},
            {"ids": [spare["id"]], "changes": {}},
            {"ids": [], "changes": {"owner_id": self.alice}},
            {"ids": ["x"] * 101, "changes": {"owner_id": self.alice}},
            {"ids": "nope", "changes": {"owner_id": self.alice}},
            {"ids": [spare["id"]]},
            {"ids": [spare["id"]], "changes": {"owner_id": "per_ghost"}},
        ):
            with self.subTest(payload=payload):
                res = admin.post("/api/items/bulk", json=payload)
                self.assertEqual(res.status_code, 400, res.text)
        state_after = admin.get(f"/api/items/{spare['id']}").json()
        self.assertEqual(state_after["state"], "open")
        self.assertIsNone(state_after["archived_at"])

    # -- archive ----------------------------------------------------------

    def test_archive_rules_permissions_events_filters_and_overview(self) -> None:
        open_item = self._make("Open item", checklist=[])
        done_item = self._make(
            "Done item", checklist=[], tags=["Keep"]
        )
        work.transition(self.conn, done_item["id"], "complete", proof_note="Done")
        done_at = datetime.combine(date.today(), datetime.min.time(), tzinfo=UTC)
        self.mark_done_at(done_item["id"], done_at.replace(hour=12))
        cancel_item = self._make("Cancel item", checklist=[])
        work.transition(self.conn, cancel_item["id"], "cancel", reason="dup")
        today = date.today().isoformat()

        admin = self._client(self.admin)
        manager = self._client(self.manager)
        member = self._client(self.member)
        viewer = self._client(self.viewer)

        for user in (member, viewer):
            res = user.post(f"/api/items/{done_item['id']}/archive")
            self.assertEqual(res.status_code, 403, res.text)
        self.assertEqual(
            manager.post(f"/api/items/{open_item['id']}/archive").status_code,
            409,
        )
        self.assertEqual(
            admin.post(f"/api/items/{open_item['id']}/archive").status_code,
            409,
        )
        self.assertEqual(
            admin.post("/api/items/itm_missing/archive").status_code, 404
        )

        archived = manager.post(f"/api/items/{done_item['id']}/archive")
        self.assertEqual(archived.status_code, 200, archived.text)
        archived_body = archived.json()
        self.assertIsNotNone(archived_body["archived_at"])
        self.assertEqual(
            [tag["name"] for tag in archived_body["tags"]], ["keep"]
        )
        archive_events = [
            event
            for event in archived_body["events"]
            if event["action"] == "archived"
        ]
        self.assertEqual(len(archive_events), 1)
        self.assertEqual(archive_events[0]["actor_id"], self.manager_person)

        cancel_archived = admin.post(
            f"/api/items/{cancel_item['id']}/archive"
        )
        self.assertEqual(cancel_archived.status_code, 200, cancel_archived.text)
        self.assertEqual(
            manager.post(f"/api/items/{done_item['id']}/archive").status_code,
            409,
        )

        unarchived = manager.post(f"/api/items/{done_item['id']}/unarchive")
        self.assertEqual(unarchived.status_code, 200, unarchived.text)
        self.assertIsNone(unarchived.json()["archived_at"])
        unarchive_events = [
            event
            for event in unarchived.json()["events"]
            if event["action"] == "unarchived"
        ]
        self.assertEqual(len(unarchive_events), 1)
        self.assertEqual(
            member.post(f"/api/items/{done_item['id']}/unarchive").status_code,
            403,
        )
        self.assertEqual(
            manager.post(f"/api/items/{done_item['id']}/unarchive").status_code,
            409,
        )

        overview_before = viewer.get(
            "/api/overview", params={"today": today}
        ).json()
        self.assertEqual(overview_before["counts"]["done_this_week"], 1)
        self.assertEqual(overview_before["counts"]["open_total"], 1)

        rearchived = manager.post(f"/api/items/{done_item['id']}/archive")
        self.assertEqual(rearchived.status_code, 200, rearchived.text)

        detail = viewer.get(f"/api/items/{done_item['id']}")
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertIsNotNone(detail.json()["archived_at"])
        self.assertEqual(
            [tag["name"] for tag in detail.json()["tags"]], ["keep"]
        )
        detail_actions = [event["action"] for event in detail.json()["events"]]
        self.assertGreaterEqual(detail_actions.count("archived"), 2)
        self.assertEqual(detail_actions.count("unarchived"), 1)

        def ids(response) -> set[str]:
            self.assertEqual(response.status_code, 200, response.text)
            return {item["id"] for item in response.json()["items"]}

        self.assertEqual(
            ids(viewer.get("/api/items", params={"view": "all"})),
            {open_item["id"]},
        )
        self.assertEqual(
            ids(viewer.get("/api/items", params={"view": "all", "archived": "0"})),
            {open_item["id"]},
        )
        self.assertEqual(
            ids(viewer.get("/api/items", params={"view": "done"})), set()
        )
        self.assertEqual(
            ids(viewer.get("/api/items", params={"view": "cancelled"})), set()
        )
        archived_ids = {done_item["id"], cancel_item["id"]}
        self.assertEqual(
            ids(viewer.get("/api/items", params={"archived": "1"})), archived_ids
        )
        self.assertEqual(
            ids(viewer.get("/api/items", params={"view": "archived"})),
            archived_ids,
        )
        self.assertEqual(
            ids(
                viewer.get(
                    "/api/items", params={"view": "all", "archived": "1"}
                )
            ),
            archived_ids,
        )
        self.assertEqual(
            ids(
                viewer.get(
                    "/api/items",
                    params={"view": "all", "archived": "1", "tag": "keep"},
                )
            ),
            {done_item["id"]},
        )
        bad_archived = viewer.get("/api/items", params={"archived": "maybe"})
        self.assertEqual(bad_archived.status_code, 400, bad_archived.text)

        query_default = admin.get("/api/query/items")
        self.assertEqual(query_default.status_code, 200, query_default.text)
        self.assertEqual(
            ids(query_default), {open_item["id"]}
        )
        query_archived = admin.get(
            "/api/query/items", params={"archived": "1"}
        )
        self.assertEqual(ids(query_archived), archived_ids)
        query_done = admin.get(
            "/api/query/items", params={"archived": "true", "state": "done"}
        )
        self.assertEqual(ids(query_done), {done_item["id"]})
        query_false = admin.get(
            "/api/query/items", params={"archived": "0"}
        )
        self.assertEqual(ids(query_false), {open_item["id"]})
        query_tag = admin.get(
            "/api/query/items", params={"archived": "1", "tag": "keep"}
        )
        self.assertEqual(ids(query_tag), {done_item["id"]})

        overview = viewer.get("/api/overview", params={"today": today}).json()
        self.assertEqual(overview["counts"]["done_this_week"], 0)
        self.assertEqual(overview["counts"]["open_total"], 1)
        bucket_ids = {
            item["id"]
            for bucket in overview["buckets"].values()
            for item in bucket
        }
        self.assertEqual(bucket_ids, {open_item["id"]})

        no_bulk = admin.post(
            "/api/items/bulk",
            json={
                "ids": [open_item["id"]],
                "changes": {"archived": True},
            },
        )
        self.assertEqual(no_bulk.status_code, 400, no_bulk.text)
        no_delete = admin.delete(f"/api/items/{open_item['id']}")
        self.assertIn(no_delete.status_code, (404, 405))
        self.assertIsNone(
            admin.get(f"/api/items/{open_item['id']}").json()["archived_at"]
        )

        restored = manager.post(f"/api/items/{done_item['id']}/unarchive")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(
            ids(viewer.get("/api/items", params={"view": "done"})),
            {done_item["id"]},
        )
        self.assertEqual(
            ids(viewer.get("/api/items", params={"archived": "1"})),
            {cancel_item["id"]},
        )
