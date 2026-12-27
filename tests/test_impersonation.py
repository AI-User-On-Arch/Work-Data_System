"""Tester accounts and session impersonation (testing support)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import create_app
from scripts import create_user

from .support import DEFAULT_PASSWORD, TEST_DATABASE_URL, DBTestCase


class ImpersonationTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin_person = self.add_person("adminp", "Admin Person")
        self.admin = self.add_user(
            "admin1", role="admin", name="Admin One", person_id=self.admin_person
        )
        self.viewer = self.add_user("viewer1", role="viewer", name="Viewer One")
        self.member = self.add_user("member1", role="member", name="Member One")
        self.disabled = self.add_user(
            "disabled1", role="member", name="Disabled One", active=False
        )
        self.tester = self.add_user(
            "tester1", role="viewer", name="Tester", is_tester=True
        )

    def _env(self, mode: str = "true"):
        ctx = patch.dict(os.environ, {"WD_TEST_MODE": mode})
        ctx.start()
        self.addCleanup(ctx.stop)
        return ctx

    def _client(self, mode: str = "true") -> TestClient:
        self._env(mode)
        return TestClient(create_app(database_url=TEST_DATABASE_URL))

    def _login(self, client: TestClient, user: dict) -> None:
        res = client.post(
            "/api/auth/login",
            json={"email": user["email"], "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(res.status_code, 200, res.text)

    def test_config_and_test_mode_off_returns_404(self) -> None:
        client = self._client("true")
        self._login(client, self.tester)
        self.assertTrue(client.get("/api/config").json()["test_mode"])

        off = self._client("false")
        self.assertFalse(off.cookies)
        self.assertEqual(off.get("/api/config").status_code, 401)
        self._login(off, self.tester)
        self.assertFalse(off.get("/api/config").json()["test_mode"])
        for method, path in (
            ("GET", "/api/test/users"),
            ("POST", "/api/test/switch"),
            ("POST", "/api/test/return"),
        ):
            with self.subTest(path=path):
                res = off.request(method, path, json={"user_id": self.admin["id"]})
                self.assertEqual(res.status_code, 404, res.text)

        anon = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.assertEqual(anon.get("/api/test/users").status_code, 404)

    def test_non_tester_gets_403(self) -> None:
        client = self._client()
        self._login(client, self.admin)
        me = client.get("/api/auth/me").json()
        self.assertFalse(me["is_tester"])
        self.assertIsNone(me["impersonating"])
        self.assertEqual(client.get("/api/test/users").status_code, 403)
        res = client.post(
            "/api/test/switch", json={"user_id": self.viewer["id"]}
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(client.post("/api/test/return").status_code, 403)

    def test_tester_lists_users_and_switches_roles_take_effect(self) -> None:
        client = self._client()
        self._login(client, self.tester)
        login_user = client.get("/api/auth/me").json()
        self.assertTrue(login_user["is_tester"])
        self.assertIsNone(login_user["impersonating"])
        self.assertEqual(login_user["role"], "viewer")
        self.assertTrue(client.get("/api/config").json()["test_mode"])

        listed = client.get("/api/test/users")
        self.assertEqual(listed.status_code, 200)
        users = listed.json()["users"]
        ids = {u["id"] for u in users}
        self.assertIn(self.admin["id"], ids)
        self.assertIn(self.viewer["id"], ids)
        self.assertNotIn(self.disabled["id"], ids)
        self.assertNotIn("password", json.dumps(listed.json()))
        self.assertNotIn("password_hash", json.dumps(listed.json()))

        # Switch into the viewer: read allowed, mutations forbidden.
        switched = client.post(
            "/api/test/switch", json={"user_id": self.viewer["id"]}
        )
        self.assertEqual(switched.status_code, 200, switched.text)
        self.assertEqual(switched.json()["impersonating"]["id"], self.viewer["id"])
        me = client.get("/api/auth/me").json()
        self.assertEqual(me["id"], self.viewer["id"])
        self.assertEqual(me["role"], "viewer")
        self.assertEqual(me["name"], "Viewer One")
        self.assertTrue(me["is_tester"])
        self.assertEqual(
            me["impersonating"],
            {
                "id": self.viewer["id"],
                "name": "Viewer One",
                "email": self.viewer["email"],
                "role": "viewer",
            },
        )
        self.assertEqual(client.get("/api/items").status_code, 200)
        denied = client.post(
            "/api/items", json={"type_id": "typ_missing", "title": "Nope"}
        )
        self.assertEqual(denied.status_code, 403, denied.text)

        # Switch into the admin: admin-only mutations now work.
        switched = client.post(
            "/api/test/switch", json={"user_id": self.admin["id"]}
        )
        self.assertEqual(switched.status_code, 200, switched.text)
        me = client.get("/api/auth/me").json()
        self.assertEqual(me["id"], self.admin["id"])
        self.assertEqual(me["role"], "admin")
        self.assertEqual(me["impersonating"]["id"], self.admin["id"])
        created_type = client.post("/api/types", json={"name": "Smoke Type"})
        self.assertEqual(created_type.status_code, 201, created_type.text)
        type_id = created_type.json()["id"]
        created_item = client.post(
            "/api/items", json={"type_id": type_id, "title": "Admin-created"}
        )
        self.assertEqual(created_item.status_code, 201, created_item.text)
        item_id = created_item.json()["id"]
        event = self.conn.execute(
            """
            SELECT actor_id, actor_label FROM item_events
            WHERE item_id = %s AND action = 'created'
            """,
            (item_id,),
        ).fetchone()
        self.assertEqual(event["actor_id"], self.admin_person)
        self.assertEqual(event["actor_label"], "Admin Person")

        # Return restores the tester identity.
        returned = client.post("/api/test/return")
        self.assertEqual(returned.status_code, 200)
        me = client.get("/api/auth/me").json()
        self.assertEqual(me["id"], self.tester["id"])
        self.assertEqual(me["role"], "viewer")
        self.assertIsNone(me["impersonating"])
        self.assertTrue(me["is_tester"])
        denied = client.post("/api/types", json={"name": "Denied Type"})
        self.assertEqual(denied.status_code, 403)

    def test_switch_validation_disabled_missing_self_and_origin(self) -> None:
        client = self._client()
        self._login(client, self.tester)

        missing = client.post("/api/test/switch", json={"user_id": "usr_nope"})
        self.assertEqual(missing.status_code, 404)
        disabled = client.post(
            "/api/test/switch", json={"user_id": self.disabled["id"]}
        )
        self.assertEqual(disabled.status_code, 400)
        self.assertIn("active", disabled.json()["detail"])
        own = client.post(
            "/api/test/switch", json={"user_id": self.tester["id"]}
        )
        self.assertEqual(own.status_code, 400)
        self.assertIsNone(client.get("/api/auth/me").json()["impersonating"])

        bad_origin = client.post(
            "/api/test/switch",
            json={"user_id": self.admin["id"]},
            headers={"Origin": "http://evil.example"},
        )
        self.assertEqual(bad_origin.status_code, 403)
        good_origin = client.post(
            "/api/test/switch",
            json={"user_id": self.admin["id"]},
            headers={"Origin": "http://localhost:8010"},
        )
        self.assertEqual(good_origin.status_code, 200)

        # If the target is deactivated mid-session, the switch is cleared.
        self.conn.execute(
            "UPDATE users SET active = FALSE WHERE id = %s", (self.admin["id"],)
        )
        me = client.get("/api/auth/me").json()
        self.assertEqual(me["id"], self.tester["id"])
        self.assertIsNone(me["impersonating"])
        stored = self.conn.execute(
            "SELECT impersonate_user_id FROM sessions"
        ).fetchone()
        self.assertIsNone(stored["impersonate_user_id"])

    def test_login_never_switches_and_test_mode_env_parsing(self) -> None:
        client = self._client()
        self._login(client, self.tester)
        me = client.get("/api/auth/me").json()
        self.assertIsNone(me["impersonating"])
        stored = self.conn.execute(
            "SELECT impersonate_user_id FROM sessions"
        ).fetchone()
        self.assertIsNone(stored["impersonate_user_id"])

        client2 = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self._login(client2, self.admin)
        self.assertFalse(client2.get("/api/auth/me").json()["is_tester"])
        self.assertEqual(client2.get("/api/test/users").status_code, 403)

    def test_create_user_script_tester_flag(self) -> None:
        email = "tester-cli@example.com"
        env = patch.dict(
            os.environ, {"DATABASE_URL": TEST_DATABASE_URL, "WD_PASSWORD": ""}
        )
        env.start()
        self.addCleanup(env.stop)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = create_user.main(
                [
                    "--email",
                    email,
                    "--name",
                    "CLI Tester",
                    "--role",
                    "viewer",
                    "--password",
                    "test1234",
                    "--tester",
                ]
            )
        self.assertEqual(code, 0, out.getvalue())
        row = self.conn.execute(
            "SELECT is_tester, role FROM users WHERE email = %s", (email,)
        ).fetchone()
        self.assertTrue(row["is_tester"])
        self.assertEqual(row["role"], "viewer")

        plain_email = "plain-cli@example.com"
        with contextlib.redirect_stdout(io.StringIO()):
            code = create_user.main(
                [
                    "--email",
                    plain_email,
                    "--name",
                    "CLI Plain",
                    "--password",
                    "test1234",
                ]
            )
        self.assertEqual(code, 0)
        row = self.conn.execute(
            "SELECT is_tester FROM users WHERE email = %s", (plain_email,)
        ).fetchone()
        self.assertFalse(row["is_tester"])


if __name__ == "__main__":
    unittest.main()
