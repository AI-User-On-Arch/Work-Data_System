"""Worker visibility scoping for role=member (PLANNED #11)."""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import work
from backend.app.config import (
    CompanyConfig,
    ConfigError,
    VisibilityConfig,
    load_config,
    workers_see_all_enabled,
)
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
TOKEN = "visibility-token"


class VisibilityTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix="work-data-vis-")
        self.old_att = os.environ.get("ATTACHMENTS_DIR")
        os.environ["ATTACHMENTS_DIR"] = self.tmp
        self.today = date.today()
        self.app = create_app(
            config=CompanyConfig(
                name="Company",
                slug="company",
                config_version=1,
                export_token=TOKEN,
            ),
            database_url=TEST_DATABASE_URL,
        )
        self.ops = self.add_team("ops", "Field Ops")
        self.sales = self.add_team("sales", "Sales")
        self.ext = self.add_team("ext", "External")
        self.alice = self.add_person("alice", "Alice", team_id=self.ops)
        self.bob = self.add_person("bob", "Bob", team_id=self.ops)
        self.carol = self.add_person("carol", "Carol", team_id=self.sales)
        self.dave = self.add_person("dave", "Dave")
        self.frank = self.add_person("frank", "Frank", team_id=self.ext)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.member = self.add_user(
            "member", role="member", name="Alice", person_id=self.alice
        )
        self.teamless = self.add_user(
            "teamless", role="member", name="Dave", person_id=self.dave
        )
        self.type_id = self.add_type("Task")["id"]
        t = self.today
        self.own_ops = self._make(
            "Own ops pump", owner_id=self.alice, team_id=self.ops,
            due_on=t - timedelta(days=2),
        )
        self.team_queue = self._make(
            "Ops queue valve", team_id=self.ops, due_on=t
        )
        self.teammate_owned = self._make(
            "Bob ops filter", owner_id=self.bob, team_id=self.ops,
            due_on=t + timedelta(days=3),
        )
        self.own_other = self._make(
            "Alice sales audit", owner_id=self.alice, team_id=self.sales
        )
        self.created_by_sales = self._make(
            "Alice created sales note", owner_id=self.carol,
            team_id=self.sales, actor=self.alice,
            due_on=t - timedelta(days=1),
        )
        self.bob_sales = self._make(
            "Bob hidden sales", owner_id=self.bob, team_id=self.sales
        )
        self.other_sales = self._make(
            "Carol sales only", owner_id=self.carol, team_id=self.sales,
            due_on=t - timedelta(days=5),
        )
        self.teamless_own = self._make(
            "Dave own work", owner_id=self.dave,
            due_on=t - timedelta(days=3),
        )
        self.teamless_created = self._make(
            "Dave created sales", owner_id=self.carol, team_id=self.sales,
            actor=self.dave, due_on=t + timedelta(days=2),
        )
        self.ext_only = self._make(
            "Frank external only", owner_id=self.frank, team_id=self.ext
        )
        self.done_visible = self._make(
            "Alice done work", owner_id=self.alice, team_id=self.ops
        )
        work.transition(self.conn, self.done_visible["id"], "complete")
        self.done_hidden = self._make(
            "Carol done work", owner_id=self.carol, team_id=self.sales
        )
        work.transition(self.conn, self.done_hidden["id"], "complete")

        self.alice_visible = {
            self.own_ops["id"], self.team_queue["id"],
            self.teammate_owned["id"], self.own_other["id"],
            self.created_by_sales["id"], self.done_visible["id"],
        }
        self.all_ids = {
            *self.alice_visible,
            self.bob_sales["id"], self.other_sales["id"],
            self.teamless_own["id"], self.teamless_created["id"],
            self.ext_only["id"], self.done_hidden["id"],
        }
        self.teamless_visible = {
            self.teamless_own["id"], self.teamless_created["id"]
        }

    def tearDown(self) -> None:
        if self.old_att is None:
            os.environ.pop("ATTACHMENTS_DIR", None)
        else:
            os.environ["ATTACHMENTS_DIR"] = self.old_att
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def _make(self, title: str, *, actor: str | None = None, **fields):
        data = {"type_id": self.type_id, "title": title, **fields}
        return work.create_item(self.conn, data, actor_id=actor)

    def _client(self, user, app=None) -> TestClient:
        client = TestClient(app or self.app)
        self.login(client, user)
        return client

    def _ids(self, items) -> set[str]:
        return {item["id"] for item in items}

    def test_member_list_filters_saved_view_and_archive_scope(self) -> None:
        client = self._client(self.member)
        all_view = client.get("/api/items", params={"view": "all"})
        self.assertEqual(all_view.status_code, 200, all_view.text)
        self.assertEqual(self._ids(all_view.json()["items"]), self.alice_visible)
        self.assertEqual(all_view.json()["total"], 6)

        open_view = client.get("/api/items", params={"view": "open"})
        self.assertEqual(open_view.json()["total"], 5)
        done_view = client.get("/api/items", params={"view": "done"})
        self.assertEqual(self._ids(done_view.json()["items"]), {self.done_visible["id"]})

        # Other owner/team filters narrow the visible set (empty, not 403).
        for params in (
            {"view": "all", "team_id": self.ext},
            {"view": "all", "owner_id": self.frank},
            {"view": "all", "q": "Frank external"},
            {"view": "all", "state": "cancelled"},
        ):
            with self.subTest(params=params):
                res = client.get("/api/items", params=params)
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual(res.json()["items"], [])
                self.assertEqual(res.json()["total"], 0)

        narrowed = client.get(
            "/api/items", params={"view": "all", "team_id": self.sales}
        )
        self.assertEqual(
            self._ids(narrowed.json()["items"]),
            {self.own_other["id"], self.created_by_sales["id"]},
        )

        # Saved views keep their own filters, but list scope still applies.
        saved = client.post(
            "/api/saved-views",
            json={"name": "Frank view", "query_params": {"owner_id": self.frank, "view": "all"}},
        )
        self.assertEqual(saved.status_code, 201, saved.text)
        params = saved.json()["query_params"]
        applied = client.get("/api/items", params=params)
        self.assertEqual(applied.json()["total"], 0)

        work.archive_item(self.conn, self.done_visible["id"], archived=True)
        work.archive_item(self.conn, self.done_hidden["id"], archived=True)
        archived = client.get("/api/items", params={"archived": "1"})
        self.assertEqual(self._ids(archived.json()["items"]), {self.done_visible["id"]})
        default_after = client.get("/api/items", params={"view": "all"})
        self.assertNotIn(self.done_visible["id"], self._ids(default_after.json()["items"]))

        teamless = self._client(self.teamless)
        res = teamless.get("/api/items", params={"view": "all"})
        self.assertEqual(self._ids(res.json()["items"]), self.teamless_visible)

    def test_member_detail_attachments_and_write_rules(self) -> None:
        admin = self._client(self.admin)
        for item in (self.own_ops, self.other_sales):
            uploaded = admin.post(
                f"/api/items/{item['id']}/attachments",
                files={"file": ("proof.png", PNG_BYTES, "image/png")},
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
        visible_att = self.conn.execute(
            "SELECT id FROM attachments WHERE item_id = %s", (self.own_ops["id"],)
        ).fetchone()["id"]
        hidden_att = self.conn.execute(
            "SELECT id FROM attachments WHERE item_id = %s", (self.other_sales["id"],)
        ).fetchone()["id"]

        client = self._client(self.member)
        for item in (self.own_ops, self.team_queue, self.created_by_sales):
            with self.subTest(visible=item["id"]):
                res = client.get(f"/api/items/{item['id']}")
                self.assertEqual(res.status_code, 200, res.text)
        for item in (self.other_sales, self.ext_only, self.bob_sales):
            with self.subTest(hidden=item["id"]):
                res = client.get(f"/api/items/{item['id']}")
                self.assertEqual(res.status_code, 404, res.text)
                self.assertEqual(res.json(), {"detail": f"work item not found: {item['id']}"})

        self.assertEqual(
            client.get(f"/api/attachments/{visible_att}/file").status_code, 200
        )
        self.assertEqual(
            client.get(f"/api/attachments/{hidden_att}/file").status_code, 404
        )
        for user in (self.viewer, self.manager, self.admin):
            other = self._client(user)
            self.assertEqual(
                other.get(f"/api/attachments/{hidden_att}/file").status_code, 200
            )
            self.assertEqual(
                other.get(f"/api/items/{self.other_sales['id']}").status_code, 200
            )

        # Writes keep existing team-lead rules: created-by other-team item is read-only.
        patched = client.patch(
            f"/api/items/{self.created_by_sales['id']}", json={"title": "Nope"}
        )
        self.assertEqual(patched.status_code, 403, patched.text)
        own_ok = client.patch(
            f"/api/items/{self.own_ops['id']}", json={"title": "Own updated"}
        )
        self.assertEqual(own_ok.status_code, 200, own_ok.text)

    def test_member_and_teamless_overview_scoped(self) -> None:
        params = {"today": self.today.isoformat()}
        client = self._client(self.member)
        alice = client.get("/api/overview", params=params).json()
        self.assertEqual(
            alice["counts"],
            {
                "overdue": 2, "due_today": 1, "next_7_days": 1,
                "unscheduled": 1, "open_total": 5, "in_progress": 0,
                "blocked": 0, "done_this_week": 1,
            },
        )
        bucket_ids = {
            item["id"]
            for bucket in alice["buckets"].values()
            for item in bucket
        }
        self.assertEqual(
            bucket_ids,
            {
                self.own_ops["id"], self.team_queue["id"],
                self.teammate_owned["id"], self.own_other["id"],
                self.created_by_sales["id"],
            },
        )

        teamless = self._client(self.teamless).get(
            "/api/overview", params=params
        ).json()
        self.assertEqual(
            teamless["counts"],
            {
                "overdue": 1, "due_today": 0, "next_7_days": 1,
                "unscheduled": 0, "open_total": 2, "in_progress": 0,
                "blocked": 0, "done_this_week": 0,
            },
        )
        for user in (self.viewer, self.manager, self.admin):
            all_over = self._client(user).get(
                "/api/overview", params=params
            ).json()
            self.assertEqual(
                all_over["counts"],
                {
                    "overdue": 4, "due_today": 1, "next_7_days": 2,
                    "unscheduled": 3, "open_total": 10, "in_progress": 0,
                    "blocked": 0, "done_this_week": 2,
                },
                user["role"],
            )

    def test_member_query_and_events_scope_with_machine_token(self) -> None:
        client = self._client(self.member)
        listed = client.get("/api/query/items")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(self._ids(listed.json()["items"]), self.alice_visible)
        self.assertEqual(listed.json()["total"], 6)
        for params in (
            {"team": self.ext},
            {"owner": self.frank},
            {"q": "Carol sales only"},
        ):
            with self.subTest(params=params):
                res = client.get("/api/query/items", params=params)
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual(res.json()["total"], 0)
        self.assertEqual(
            client.get(f"/api/query/items/{self.other_sales['id']}").status_code,
            404,
        )
        self.assertEqual(
            client.get(f"/api/query/items/{self.created_by_sales['id']}").status_code,
            200,
        )

        events = client.get("/api/query/events", params={"limit": 1000})
        self.assertEqual(events.status_code, 200, events.text)
        event_item_ids = {
            ev["payload"]["item_id"] for ev in events.json()["events"]
        }
        self.assertTrue(event_item_ids <= self.alice_visible)
        self.assertIn(self.own_ops["id"], event_item_ids)
        self.assertNotIn(self.other_sales["id"], event_item_ids)
        self.assertNotIn(self.done_hidden["id"], event_item_ids)

        # Machine token query/export stays unscoped for all work.
        machine_headers = {"Authorization": f"Bearer {TOKEN}"}
        machine_items = client.get(
            "/api/query/items", headers=machine_headers
        )
        self.assertEqual(machine_items.status_code, 200, machine_items.text)
        self.assertEqual(self._ids(machine_items.json()["items"]), self.all_ids)
        machine_events = client.get(
            "/api/query/events",
            params={"limit": 1000},
            headers=machine_headers,
        )
        machine_event_items = {
            ev["payload"]["item_id"] for ev in machine_events.json()["events"]
        }
        self.assertIn(self.other_sales["id"], machine_event_items)
        self.assertIn(self.done_hidden["id"], machine_event_items)
        # Member browser sessions still cannot use the admin export route.
        self.assertEqual(
            client.get("/api/export/events").status_code, 403
        )

        teamless = self._client(self.teamless)
        teamless_items = teamless.get("/api/query/items")
        self.assertEqual(
            self._ids(teamless_items.json()["items"]), self.teamless_visible
        )
        teamless_events = teamless.get("/api/query/events", params={"limit": 1000})
        teamless_event_items = {
            ev["payload"]["item_id"]
            for ev in teamless_events.json()["events"]
        }
        self.assertTrue(teamless_event_items <= self.teamless_visible)

    def test_people_and_teams_scoped_for_members(self) -> None:
        client = self._client(self.member)
        people = client.get("/api/admin/people")
        self.assertEqual(people.status_code, 200, people.text)
        rows = people.json()["people"]
        self.assertEqual({row["name"] for row in rows}, {"Alice", "Bob"})
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["Bob"]["open_count"], 1)
        self.assertEqual(by_name["Bob"]["overdue_count"], 0)
        self.assertEqual(by_name["Alice"]["open_count"], 2)
        self.assertEqual(by_name["Alice"]["overdue_count"], 1)

        teams = client.get("/api/admin/teams")
        self.assertEqual(teams.status_code, 200, teams.text)
        team_rows = teams.json()["teams"]
        self.assertEqual([row["name"] for row in team_rows], ["Field Ops"])
        self.assertEqual(team_rows[0]["open_count"], 3)
        self.assertEqual(team_rows[0]["overdue_count"], 1)

        teamless = self._client(self.teamless)
        self.assertEqual(
            [row["name"] for row in teamless.get("/api/admin/people").json()["people"]],
            ["Dave"],
        )
        self.assertEqual(teamless.get("/api/admin/teams").json()["teams"], [])

        for user in (self.viewer, self.manager, self.admin):
            other = self._client(user)
            names = {r["name"] for r in other.get("/api/admin/people").json()["people"]}
            self.assertEqual(names, {"Alice", "Bob", "Carol", "Dave", "Frank"})
            team_names = {r["name"] for r in other.get("/api/admin/teams").json()["teams"]}
            self.assertEqual(team_names, {"Field Ops", "Sales", "External"})

    def test_workers_see_all_switch_and_config(self) -> None:
        client = self._client(self.member)
        self.assertFalse(client.get("/api/config").json()["workers_see_all"])

        # Env override switches members to see all work.
        with mock.patch.dict(os.environ, {"WD_WORKERS_SEE_ALL": "true"}):
            self.assertTrue(client.get("/api/config").json()["workers_see_all"])
            all_items = client.get("/api/items", params={"view": "all"})
            self.assertEqual(self._ids(all_items.json()["items"]), self.all_ids)
            self.assertEqual(
                client.get(f"/api/items/{self.other_sales['id']}").status_code, 200
            )
            self.assertEqual(
                client.get("/api/query/items").json()["total"], len(self.all_ids)
            )
            events = client.get("/api/query/events", params={"limit": 1000}).json()
            event_items = {ev["payload"]["item_id"] for ev in events["events"]}
            self.assertIn(self.other_sales["id"], event_items)
            self.assertEqual(
                {r["name"] for r in client.get("/api/admin/people").json()["people"]},
                {"Alice", "Bob", "Carol", "Dave", "Frank"},
            )
            self.assertEqual(
                {r["name"] for r in client.get("/api/admin/teams").json()["teams"]},
                {"Field Ops", "Sales", "External"},
            )

        # Config-level switch works too and is reflected in /api/config.
        app = create_app(
            config=CompanyConfig(
                name="Company",
                slug="company",
                config_version=1,
                visibility=VisibilityConfig(workers_see_all=True),
            ),
            database_url=TEST_DATABASE_URL,
        )
        switched = self._client(self.member, app=app)
        self.assertTrue(switched.get("/api/config").json()["workers_see_all"])
        self.assertEqual(
            self._ids(
                switched.get("/api/items", params={"view": "all"}).json()["items"]
            ),
            self.all_ids,
        )
        self.assertEqual(
            switched.get("/api/query/items").json()["total"], len(self.all_ids)
        )

    def test_visibility_config_loading_validation_and_default(self) -> None:
        config = load_config()
        self.assertFalse(config.visibility.workers_see_all)
        self.assertFalse(workers_see_all_enabled(config))

        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            handle.write('{"visibility": {"workers_see_all": true}}')
            company_path = handle.name
        self.addCleanup(os.unlink, company_path)
        overridden = load_config(company_path)
        self.assertTrue(overridden.visibility.workers_see_all)
        self.assertTrue(workers_see_all_enabled(overridden))
        with mock.patch.dict(os.environ, {"WD_WORKERS_SEE_ALL": "false"}):
            self.assertFalse(workers_see_all_enabled(overridden))

        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            handle.write('{"visibility": {"workers_see_all": "yes"}}')
            bad_path = handle.name
        self.addCleanup(os.unlink, bad_path)
        with self.assertRaises(ConfigError):
            load_config(bad_path)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as handle:
            handle.write('{"visibility": []}')
            bad_path2 = handle.name
        self.addCleanup(os.unlink, bad_path2)
        with self.assertRaises(ConfigError):
            load_config(bad_path2)
