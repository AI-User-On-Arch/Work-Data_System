"""Item comments: roles, validation, oldest-first order and delete rules."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

COMMENT_KEYS = {
    "id",
    "item_id",
    "author_id",
    "author_label",
    "body",
    "created_at",
}


class CommentsApiTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.manager = self.add_user("manager", role="manager", name="Manager")
        self.member = self.add_user("member", role="member", name="Member")
        self.member2 = self.add_user("member2", role="member", name="Member Two")
        self.viewer = self.add_user("viewer", role="viewer", name="Viewer")
        self.type_id = self.add_type("Task")["id"]
        self.item = self.make_item(self.type_id, "Comment target")
        self.other_item = self.make_item(self.type_id, "Other item")

    def _client(self, user: dict) -> TestClient:
        client = TestClient(self.app)
        self.login(client, user)
        return client

    def _post(self, client: TestClient, body, item_id: str | None = None):
        return client.post(
            f"/api/items/{item_id or self.item['id']}/comments",
            json={"body": body},
        )

    def test_create_list_order_validation_and_roles(self) -> None:
        events_before = self.conn.execute(
            "SELECT count(*) AS n FROM item_events WHERE item_id = %s",
            (self.item["id"],),
        ).fetchone()["n"]

        viewer = self._client(self.viewer)
        empty = viewer.get(f"/api/items/{self.item['id']}/comments")
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(empty.json(), {"comments": []})
        self.assertEqual(
            viewer.get("/api/items/wrk_missing/comments").status_code, 404
        )
        denied = self._post(viewer, "Viewer cannot post")
        self.assertEqual(denied.status_code, 403, denied.text)

        member = self._client(self.member)
        first = self._post(member, "  First comment  ")
        self.assertEqual(first.status_code, 201, first.text)
        created = first.json()["comment"]
        self.assertEqual(set(created), COMMENT_KEYS)
        self.assertEqual(created["item_id"], self.item["id"])
        self.assertEqual(created["author_id"], self.member["id"])
        self.assertEqual(created["author_label"], "Member")
        self.assertEqual(created["body"], "First comment")
        self.assertTrue(created["id"].startswith("cmt_"))

        time.sleep(0.01)
        admin = self._client(self.admin)
        second = self._post(admin, "Admin comment")
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()["comment"]["author_label"], "Admin")
        time.sleep(0.01)
        manager = self._client(self.manager)
        third = self._post(manager, "Manager comment")
        self.assertEqual(third.status_code, 201, third.text)
        self.assertEqual(third.json()["comment"]["author_label"], "Manager")

        listed = viewer.get(f"/api/items/{self.item['id']}/comments")
        self.assertEqual(listed.status_code, 200)
        comments = listed.json()["comments"]
        self.assertEqual(
            [comment["body"] for comment in comments],
            ["First comment", "Admin comment", "Manager comment"],
        )
        self.assertEqual(
            [comment["id"] for comment in comments],
            [
                created["id"],
                second.json()["comment"]["id"],
                third.json()["comment"]["id"],
            ],
        )

        # Validation: missing / empty / over 2000; exactly 2000 is allowed.
        for body in (None, 5, ["x"], "", "   ", "x" * 2001):
            with self.subTest(body=body if not isinstance(body, str) else len(body)):
                bad = self._post(member, body)
                self.assertEqual(bad.status_code, 400, bad.text)
        missing = member.post(f"/api/items/{self.item['id']}/comments", json={})
        self.assertEqual(missing.status_code, 400, missing.text)
        unknown = self._post(member, "hello", item_id="wrk_missing")
        self.assertEqual(unknown.status_code, 404, unknown.text)
        maxed = self._post(member, "y" * 2000)
        self.assertEqual(maxed.status_code, 201, maxed.text)
        self.assertEqual(len(maxed.json()["comment"]["body"]), 2000)

        # Comments never add item history events.
        events_after = self.conn.execute(
            "SELECT count(*) AS n FROM item_events WHERE item_id = %s",
            (self.item["id"],),
        ).fetchone()["n"]
        self.assertEqual(events_before, events_after)
        details = self.conn.execute(
            "SELECT detail::text AS d FROM item_events WHERE item_id = %s",
            (self.item["id"],),
        ).fetchall()
        self.assertTrue(all("First comment" not in row["d"] for row in details))

    def test_delete_author_or_admin_manager_and_alias_route(self) -> None:
        member = self._client(self.member)
        member2 = self._client(self.member2)
        admin = self._client(self.admin)
        manager = self._client(self.manager)
        viewer = self._client(self.viewer)

        c_member = self._post(member, "Member comment").json()["comment"]
        c_member2 = self._post(member2, "Member2 comment").json()["comment"]
        c_admin = self._post(admin, "Admin comment").json()["comment"]
        c_manager = self._post(manager, "Manager comment").json()["comment"]

        # Non-author member and viewer cannot delete.
        other = member2.delete(
            f"/api/items/{self.item['id']}/comments/{c_member['id']}"
        )
        self.assertEqual(other.status_code, 403, other.text)
        self.assertEqual(other.json(), {"detail": "forbidden"})
        viewer_delete = viewer.delete(f"/api/comments/{c_member['id']}")
        self.assertEqual(viewer_delete.status_code, 403, viewer_delete.text)
        wrong_item = member.delete(
            f"/api/items/{self.other_item['id']}/comments/{c_member['id']}"
        )
        self.assertEqual(wrong_item.status_code, 404, wrong_item.text)

        # Author may delete via the item-scoped route.
        own = member.delete(
            f"/api/items/{self.item['id']}/comments/{c_member['id']}"
        )
        self.assertEqual(own.status_code, 204, own.text)
        self.assertEqual(own.content, b"")
        remaining = viewer.get(f"/api/items/{self.item['id']}/comments").json()
        self.assertNotIn(
            c_member["id"], [comment["id"] for comment in remaining["comments"]]
        )

        # Manager and admin may delete others; alias route works.
        manager_delete = manager.delete(f"/api/comments/{c_member2['id']}")
        self.assertEqual(manager_delete.status_code, 204, manager_delete.text)
        admin_delete = admin.delete(f"/api/comments/{c_manager['id']}")
        self.assertEqual(admin_delete.status_code, 204, admin_delete.text)
        admin_own = admin.delete(f"/api/comments/{c_admin['id']}")
        self.assertEqual(admin_own.status_code, 204, admin_own.text)

        for path in (
            f"/api/comments/{c_member['id']}",
            f"/api/items/{self.item['id']}/comments/cmt_missing",
        ):
            with self.subTest(path=path):
                missing = member.delete(path)
                self.assertEqual(missing.status_code, 404, missing.text)
        final = viewer.get(f"/api/items/{self.item['id']}/comments").json()
        self.assertEqual(final, {"comments": []})
