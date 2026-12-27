"""Auth, sessions, roles and admin-user management coverage."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import auth, work
from backend.app.main import create_app
from scripts import create_user

from .support import DEFAULT_PASSWORD, TEST_DATABASE_URL, DBTestCase


def _cookie_line(response) -> str:
    lines = [
        line for line in response.headers.get_list("set-cookie")
        if line.startswith(auth.COOKIE_NAME + "=")
    ]
    if not lines:
        raise AssertionError(f"no {auth.COOKIE_NAME} cookie in response headers")
    return lines[-1]


def _session_count(conn, user_id: str | None = None) -> int:
    if user_id is None:
        row = conn.execute("SELECT count(*) AS n FROM sessions").fetchone()
    else:
        row = conn.execute(
            "SELECT count(*) AS n FROM sessions WHERE user_id = %s", (user_id,)
        ).fetchone()
    return row["n"]


class AuthHelpersTests(unittest.TestCase):
    def test_password_policy_and_hashing(self) -> None:
        self.assertEqual(auth.validate_password("12345678"), "12345678")
        self.assertEqual(auth.validate_password("é" * 36), "é" * 36)
        for weak in ("", "1234567", "é" * 37, "a" * 73):
            with self.subTest(password=weak[:10]):
                with self.assertRaises(auth.AuthError):
                    auth.validate_password(weak)
        encoded = auth.hash_password("correct horse")
        parts = encoded.split("$")
        self.assertEqual(parts[:4], ["scrypt", "16384", "8", "1"])
        self.assertEqual(len(parts), 6)
        self.assertNotIn("correct horse", encoded)
        self.assertTrue(auth.verify_password("correct horse", encoded))
        self.assertFalse(auth.verify_password("wrong horse", encoded))
        self.assertFalse(auth.verify_password("correct horse", "not-a-hash"))
        self.assertFalse(auth.verify_password("correct horse", "scrypt$x$y$z$q$w"))
        self.assertNotEqual(encoded, auth.hash_password("correct horse"))

    def test_field_validation_and_generated_passwords(self) -> None:
        self.assertEqual(auth.normalize_email("  User1@Example.COM "), "user1@example.com")
        for bad in ("", "nope", "a@b", "a b@example.com", "@example.com", "a@.com"):
            with self.subTest(email=bad):
                with self.assertRaises(auth.AuthError):
                    auth.normalize_email(bad)
        self.assertEqual(auth.validate_name("  User 1  "), "User 1")
        for bad_name in ("", "   ", "x" * 101):
            with self.assertRaises(auth.AuthError):
                auth.validate_name(bad_name)
        for role in ("admin", "member", "viewer", "manager"):
            self.assertEqual(auth.validate_role(f" {role} "), role)
        for bad_role in ("", "owner", "Admin"):
            with self.assertRaises(auth.AuthError):
                auth.validate_role(bad_role)
        first, second = auth.generate_password(), auth.generate_password()
        self.assertNotEqual(first, second)
        auth.validate_password(first)
        self.assertEqual(auth.validate_password(second), second)

    def test_origin_and_cookie_helpers(self) -> None:
        self.assertTrue(auth.origin_matches("http://localhost:8010", "http://localhost:8010"))
        self.assertTrue(
            auth.origin_matches("HTTP://LOCALHOST:8010", "http://localhost:8010/")
        )
        self.assertFalse(auth.origin_matches("http://evil.example", "http://localhost:8010"))
        self.assertFalse(auth.origin_matches("http://localhost:8011", "http://localhost:8010"))
        self.assertFalse(auth.origin_matches("null", "http://localhost:8010"))
        self.assertFalse(auth.origin_matches("", "http://localhost:8010"))
        self.assertFalse(auth.origin_matches("localhost:8010", "http://localhost:8010"))
        self.assertTrue(
            auth.origin_matches("https://work.example.test", "https://work.example.test/")
        )

    def test_session_ttl_env_parsing(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SESSION_TTL_HOURS", None)
            self.assertEqual(auth.session_ttl_hours(), 168)
        for raw, expected in (("1.5", 1.5), ("0", 168), ("-4", 168), ("x", 168), ("", 168)):
            with patch.dict(os.environ, {"SESSION_TTL_HOURS": raw}):
                self.assertEqual(auth.session_ttl_hours(), expected)


class AuthFlowTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.client = TestClient(self.app)
        self.person_id = self.add_person("user1", "User 1", "Site Manager")
        self.user = self.add_user(
            "user1", role="member", name="User 1", person_id=self.person_id
        )

    def test_public_routes_and_unauthenticated_401s(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        logout = self.client.post("/api/auth/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(logout.json(), {"ok": True})

        for method, path in (
            ("GET", "/api/auth/me"),
            ("GET", "/api/config"),
            ("GET", "/api/people"),
            ("GET", "/api/overview"),
            ("GET", "/api/items"),
            ("GET", "/api/types"),
            ("GET", "/api/recurrences"),
            ("GET", "/api/admin/users"),
            ("POST", "/api/admin/users"),
            ("POST", "/api/items"),
            ("POST", "/api/recurrences/run"),
            ("POST", "/api/auth/change-password"),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path)
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(response.json(), {"detail": "not authenticated"})

        self.client.cookies.set(auth.COOKIE_NAME, "bogus-token")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            self.client.get("/api/auth/me").json(), {"detail": "not authenticated"}
        )

    def test_login_success_me_and_cookie_flags(self) -> None:
        response = self.client.post(
            "/api/auth/login",
            json={"email": "  User1@Example.COM ", "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            body,
            {
                "user": {
                    "id": "usr_user1",
                    "email": "user1@example.com",
                    "name": "User 1",
                    "role": "member",
                    "person_id": "per_user1",
                    "active": True,
                    "is_tester": False,
                    "impersonating": None,
                }
            },
        )
        self.assertNotIn("password_hash", response.text)
        cookie = _cookie_line(response).lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertIn("path=/", cookie)
        self.assertNotIn("secure", cookie)
        token = response.cookies.get(auth.COOKIE_NAME)
        self.assertTrue(token and len(token) >= 40)

        stored = self.conn.execute("SELECT * FROM sessions").fetchall()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["token_hash"], auth.hash_token(token))
        self.assertNotEqual(stored[0]["token_hash"], token)
        self.assertEqual(stored[0]["user_id"], "usr_user1")

        me = self.client.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json(), body["user"])

    def test_patch_me_updates_own_name_validates_and_audits(self) -> None:
        with TestClient(self.app) as client:
            self.assertEqual(client.patch("/api/auth/me").status_code, 401)
        response = self.client.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        before = self.client.get("/api/auth/me").json()
        updated = self.client.patch("/api/auth/me", json={"name": "  New Name  "})
        self.assertEqual(updated.status_code, 200, updated.text)
        body = updated.json()
        expected = dict(before)
        expected["name"] = "New Name"
        self.assertEqual(body, expected)
        self.assertEqual(
            set(body),
            {
                "id",
                "email",
                "name",
                "role",
                "person_id",
                "active",
                "is_tester",
                "impersonating",
            },
        )
        self.assertNotIn("password_hash", updated.text)
        self.assertEqual(self.client.get("/api/auth/me").json(), expected)
        row = self.conn.execute(
            "SELECT name FROM users WHERE id = %s", (self.user["id"],)
        ).fetchone()
        self.assertEqual(row["name"], "New Name")
        audit_row = self.conn.execute(
            "SELECT action, entity_kind, entity_id, actor_user_id, details"
            " FROM audit_log"
        ).fetchone()
        self.assertEqual(audit_row["action"], "user.name_changed")
        self.assertEqual(audit_row["entity_kind"], "user")
        self.assertEqual(audit_row["entity_id"], self.user["id"])
        self.assertEqual(audit_row["actor_user_id"], self.user["id"])
        self.assertEqual(
            audit_row["details"],
            {"changes": {"name": {"from": "User 1", "to": "New Name"}}},
        )
        for bad in ({}, {"name": ""}, {"name": "   "}, {"name": "x" * 101},
                    {"name": 123}, {"name": None}, {"name": ["a"]}):
            res = self.client.patch("/api/auth/me", json=bad)
            self.assertEqual(res.status_code, 400, (bad, res.text))
        self.assertEqual(self.client.get("/api/auth/me").json()["name"], "New Name")
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"],
            1,
        )
        viewer = self.add_user("viewuser", role="viewer", name="View User")
        viewer_client = TestClient(self.app)
        self.login(viewer_client, viewer)
        res = viewer_client.patch("/api/auth/me", json={"name": "Viewer Two"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["name"], "Viewer Two")
        self.assertEqual(res.json()["role"], "viewer")

    def test_cookie_secure_flag_with_https_and_env(self) -> None:
        via_proxy = self.client.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": DEFAULT_PASSWORD},
            headers={"x-forwarded-proto": "https"},
        )
        self.assertEqual(via_proxy.status_code, 200)
        self.assertIn("secure", _cookie_line(via_proxy).lower())

        with patch.dict(os.environ, {"WD_COOKIE_SECURE": "true"}):
            forced = self.client.post(
                "/api/auth/login",
                json={"email": "user1@example.com", "password": DEFAULT_PASSWORD},
            )
            self.assertEqual(forced.status_code, 200)
            self.assertIn("secure", _cookie_line(forced).lower())

        self.assertEqual(_session_count(self.conn), 2)

    def test_login_failures_are_generic_401(self) -> None:
        wrong = self.client.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": "wrong-password"},
        )
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.json(), {"detail": "Invalid email or password"})

        unknown = self.client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(unknown.json(), {"detail": "Invalid email or password"})

        malformed = self.client.post(
            "/api/auth/login", json={"email": "not-an-email", "password": "x" * 10}
        )
        self.assertEqual(malformed.status_code, 401)
        self.assertEqual(malformed.json(), {"detail": "Invalid email or password"})

        self.assertIsNone(self.client.cookies.get(auth.COOKIE_NAME))
        self.assertEqual(_session_count(self.conn), 0)

    def test_disabled_account_login_and_existing_session(self) -> None:
        self.login(self.client, self.user)
        self.conn.execute("UPDATE users SET active = FALSE WHERE id = 'usr_user1'")
        blocked = self.client.get("/api/auth/me")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json(), {"detail": "account disabled"})
        self.assertEqual(self.client.get("/api/items").status_code, 403)

        fresh = TestClient(self.app)
        login = fresh.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(login.status_code, 403)
        self.assertEqual(login.json(), {"detail": "account disabled"})
        self.assertIsNone(fresh.cookies.get(auth.COOKIE_NAME))

        wrong = fresh.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": "wrong-password"},
        )
        self.assertEqual(wrong.status_code, 401)

    def test_expired_session_is_rejected_and_deleted(self) -> None:
        self.login(self.client, self.user)
        token = self.client.cookies.get(auth.COOKIE_NAME)
        self.conn.execute(
            "UPDATE sessions SET expires_at = now() - interval '1 minute' "
            "WHERE token_hash = %s",
            (auth.hash_token(token),),
        )
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": "not authenticated"})
        self.assertEqual(_session_count(self.conn), 0)

    def test_login_prunes_expired_sessions(self) -> None:
        _, stale_id, _ = auth.create_session(self.conn, "usr_user1", ttl_hours=-1)
        _, live_id, _ = auth.create_session(self.conn, "usr_user1", ttl_hours=24)
        self.login(self.client, self.user)
        rows = self.conn.execute("SELECT id FROM sessions").fetchall()
        ids = {row["id"] for row in rows}
        self.assertNotIn(stale_id, ids)
        self.assertIn(live_id, ids)
        self.assertEqual(len(ids), 2)

    def test_logout_deletes_session_and_clears_cookie(self) -> None:
        self.login(self.client, self.user)
        token = self.client.cookies.get(auth.COOKIE_NAME)
        self.assertEqual(_session_count(self.conn), 1)

        response = self.client.post("/api/auth/logout")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        cleared = _cookie_line(response).lower()
        self.assertTrue(
            'wd_session=""' in cleared or "wd_session=;" in cleared
            or "max-age=0" in cleared,
            cleared,
        )
        self.assertEqual(_session_count(self.conn), 0)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

        replay = TestClient(self.app)
        replay.cookies.set(auth.COOKIE_NAME, token)
        self.assertEqual(replay.get("/api/auth/me").status_code, 401)

        again = self.client.post("/api/auth/logout")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json(), {"ok": True})

    def test_change_password_flow_revokes_all_sessions(self) -> None:
        other = TestClient(self.app)
        self.login(self.client, self.user)
        self.login(other, self.user)
        self.assertEqual(_session_count(self.conn, "usr_user1"), 2)

        wrong = self.client.post(
            "/api/auth/change-password",
            json={"current_password": "nope-nope", "new_password": "new-password-456"},
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.json(), {"detail": "current password is incorrect"})

        weak = self.client.post(
            "/api/auth/change-password",
            json={"current_password": DEFAULT_PASSWORD, "new_password": "short"},
        )
        self.assertEqual(weak.status_code, 400)
        self.assertIn("password", weak.json()["detail"])
        self.assertEqual(_session_count(self.conn, "usr_user1"), 2)

        changed = self.client.post(
            "/api/auth/change-password",
            json={"current_password": DEFAULT_PASSWORD, "new_password": "new-password-456"},
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json(), {"ok": True})
        self.assertEqual(_session_count(self.conn, "usr_user1"), 0)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(other.get("/api/auth/me").status_code, 401)

        old_login = self.client.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(old_login.status_code, 401)
        new_login = self.client.post(
            "/api/auth/login",
            json={"email": "user1@example.com", "password": "new-password-456"},
        )
        self.assertEqual(new_login.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

        other_user = self.add_user("user2", role="member")
        peer = TestClient(self.app)
        self.login(peer, other_user)
        self.client.post(
            "/api/auth/change-password",
            json={
                "current_password": "new-password-456",
                "new_password": "third-password-789",
            },
        )
        self.assertEqual(peer.get("/api/auth/me").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)


class AdminUsersTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.client = TestClient(self.app)
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.login(self.client, self.admin)

    def _create(self, **fields):
        return self.client.post("/api/admin/users", json=fields)

    def test_list_users_safe_shape_and_ordering(self) -> None:
        self.add_user("zebra", role="member", email="zebra@example.com")
        self.add_user("alpha", role="member", email="alpha@example.com")
        self.add_user("later", role="viewer", email="later@example.com")
        self.conn.execute(
            "UPDATE users SET created_at = '2026-01-01T10:00:00Z' WHERE id != 'usr_later'"
        )
        self.conn.execute(
            "UPDATE users SET created_at = '2026-01-02T10:00:00Z' WHERE id = 'usr_later'"
        )
        response = self.client.get("/api/admin/users")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertNotIn("password_hash", response.text)
        self.assertNotIn("scrypt$", response.text)
        self.assertEqual(
            [u["email"] for u in body["users"]],
            ["admin@example.com", "alpha@example.com", "zebra@example.com",
             "later@example.com"],
        )
        self.assertEqual(
            set(body["users"][0]),
            {"id", "email", "name", "role", "person_id", "active",
             "created_at", "updated_at"},
        )

    def test_create_user_generates_password_and_logs_in(self) -> None:
        person = self.add_person("user2", "User 2", "Maintenance Lead")
        response = self._create(
            email="  New.User@Example.COM ",
            name=" New User ",
            person_id=person,
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        user = body["user"]
        self.assertEqual(user["email"], "new.user@example.com")
        self.assertEqual(user["name"], "New User")
        self.assertEqual(user["role"], "member")
        self.assertEqual(user["person_id"], person)
        self.assertTrue(user["active"])
        self.assertNotIn("password_hash", response.text)
        generated = body["generated_password"]
        self.assertGreaterEqual(len(generated.encode("utf-8")), 8)
        row = self.conn.execute(
            "SELECT password_hash FROM users WHERE id = %s", (user["id"],)
        ).fetchone()
        self.assertTrue(row["password_hash"].startswith("scrypt$16384$8$1$"))
        self.assertNotIn(generated, row["password_hash"])
        self.assertTrue(auth.verify_password(generated, row["password_hash"]))

        other = TestClient(self.app)
        login = other.post(
            "/api/auth/login",
            json={"email": "new.user@example.com", "password": generated},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(other.get("/api/auth/me").json()["id"], user["id"])

    def test_create_user_explicit_password_and_role(self) -> None:
        response = self._create(
            email="viewer@example.com",
            name="Viewer",
            role="viewer",
            password="viewer-pass-123",
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertNotIn("generated_password", body)
        self.assertEqual(body["user"]["role"], "viewer")
        other = TestClient(self.app)
        self.login(
            other,
            {"email": "viewer@example.com", "password": "viewer-pass-123"},
        )
        self.assertEqual(other.get("/api/auth/me").json()["role"], "viewer")

    def test_create_user_validation_and_conflicts(self) -> None:
        person = self.add_person("user2", "User 2", "Maintenance Lead")
        self.add_user("linked", role="member", person_id=person)
        self.assertEqual(
            self._create(email="ADMIN@example.com", name="Dup").status_code, 409
        )
        self.assertEqual(
            self._create(email="ADMIN@example.com", name="Dup").json(),
            {"detail": "email already exists"},
        )
        reused = self._create(
            email="other@example.com", name="Other", person_id=person
        )
        self.assertEqual(reused.status_code, 201, reused.text)
        self.assertEqual(reused.json()["user"]["person_id"], person)
        unknown_person = self._create(
            email="other2@example.com", name="Other", person_id="per_ghost"
        )
        self.assertEqual(unknown_person.status_code, 400)
        self.assertIn("unknown person", unknown_person.json()["detail"])
        for fields in (
            {"email": "bad-email", "name": "X"},
            {"email": "ok1@example.com", "name": "   "},
            {"email": "ok2@example.com", "name": "X", "role": "owner"},
            {"email": "ok3@example.com", "name": "X", "password": "short"},
        ):
            with self.subTest(fields=fields):
                bad = self._create(**fields)
                self.assertEqual(bad.status_code, 400, bad.text)
        body = self._create(email="ok4@example.com", name="Ok").json()
        self.assertEqual(body["user"]["role"], "member")
        self.assertIn("generated_password", body)

    def test_patch_user_fields_updates_role_immediately(self) -> None:
        person = self.add_person("user2", "User 2", "Maintenance Lead")
        target = self.add_user("target", role="member", name="Target")
        target_client = TestClient(self.app)
        self.login(target_client, target)

        renamed = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"name": "  Target Two  "}
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["user"]["name"], "Target Two")
        self.assertEqual(target_client.get("/api/auth/me").json()["name"], "Target Two")

        self.assertEqual(
            target_client.post(
                "/api/types", json={"name": "Member type"}
            ).status_code,
            403,
        )
        promoted = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"role": "admin"}
        )
        self.assertEqual(promoted.status_code, 200)
        self.assertEqual(promoted.json()["user"]["role"], "admin")
        self.assertEqual(target_client.get("/api/auth/me").json()["role"], "admin")
        created_type = target_client.post("/api/types", json={"name": "Promoted type"})
        self.assertEqual(created_type.status_code, 201, created_type.text)

        demoted = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"role": "viewer"}
        )
        self.assertEqual(demoted.status_code, 200)
        self.assertEqual(target_client.get("/api/auth/me").json()["role"], "viewer")
        self.assertEqual(
            target_client.post("/api/types", json={"name": "Blocked"}).status_code, 403
        )
        self.assertEqual(target_client.get("/api/admin/users").status_code, 403)

        linked = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"person_id": person}
        )
        self.assertEqual(linked.status_code, 200)
        self.assertEqual(linked.json()["user"]["person_id"], person)
        unlinked = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"person_id": None}
        )
        self.assertEqual(unlinked.status_code, 200)
        self.assertIsNone(unlinked.json()["user"]["person_id"])

        self.assertEqual(
            self.client.patch(
                "/api/admin/users/usr_missing", json={"name": "X"}
            ).status_code,
            404,
        )
        unchanged = self.client.patch(f"/api/admin/users/{target['id']}", json={})
        self.assertEqual(unchanged.status_code, 200)
        self.assertEqual(unchanged.json()["user"]["name"], "Target Two")

    def test_patch_deactivation_revokes_sessions(self) -> None:
        target = self.add_user("target", role="member", name="Target")
        target_client = TestClient(self.app)
        self.login(target_client, target)
        self.assertEqual(target_client.get("/api/auth/me").status_code, 200)

        response = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"active": False}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["user"]["active"])
        self.assertEqual(_session_count(self.conn, target["id"]), 0)
        self.assertEqual(target_client.get("/api/auth/me").status_code, 401)
        login = target_client.post(
            "/api/auth/login",
            json={"email": target["email"], "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(login.status_code, 403)

        reactivated = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"active": True}
        )
        self.assertEqual(reactivated.status_code, 200)
        self.login(target_client, target)
        self.assertEqual(target_client.get("/api/auth/me").status_code, 200)

    def test_patch_person_conflict_and_guards(self) -> None:
        person = self.add_person("user2", "User 2", "Maintenance Lead")
        other = self.add_user("other", role="member", person_id=person)
        target = self.add_user("target", role="member", name="Target")
        relinked = self.client.patch(
            f"/api/admin/users/{target['id']}", json={"person_id": person}
        )
        self.assertEqual(relinked.status_code, 200, relinked.text)
        self.assertEqual(relinked.json()["user"]["person_id"], person)
        self.assertEqual(other["id"], "usr_other")

        own_role = self.client.patch(
            f"/api/admin/users/{self.admin['id']}", json={"role": "member"}
        )
        self.assertEqual(own_role.status_code, 409)
        self.assertEqual(own_role.json(), {"detail": "cannot change your own role"})
        own_off = self.client.patch(
            f"/api/admin/users/{self.admin['id']}", json={"active": False}
        )
        self.assertEqual(own_off.status_code, 409)
        self.assertEqual(
            own_off.json(), {"detail": "cannot deactivate your own account"}
        )
        own_same_role = self.client.patch(
            f"/api/admin/users/{self.admin['id']}",
            json={"role": "admin", "active": True, "name": "Admin Prime"},
        )
        self.assertEqual(own_same_role.status_code, 200)
        self.assertEqual(own_same_role.json()["user"]["name"], "Admin Prime")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

    def test_last_active_admin_guard(self) -> None:
        solo = self.add_user("solo", role="admin", name="Solo Admin")
        self.conn.execute("UPDATE users SET active = FALSE WHERE id = 'usr_admin'")
        ghost = {
            "id": "usr_admin",
            "email": "admin@example.com",
            "name": "Admin",
            "role": "admin",
            "person_id": None,
            "active": True,
        }
        with patch(
            "backend.app.auth.lookup_session", return_value=(ghost, "ses_ghost")
        ):
            demote = self.client.patch(
                f"/api/admin/users/{solo['id']}", json={"role": "member"}
            )
            self.assertEqual(demote.status_code, 409)
            self.assertEqual(
                demote.json(),
                {"detail": "cannot demote or deactivate the last active admin"},
            )
            deactivate = self.client.patch(
                f"/api/admin/users/{solo['id']}", json={"active": False}
            )
            self.assertEqual(deactivate.status_code, 409)
            self.assertEqual(
                deactivate.json(),
                {"detail": "cannot demote or deactivate the last active admin"},
            )
            row = self.conn.execute(
                "SELECT role, active FROM users WHERE id = %s", (solo["id"],)
            ).fetchone()
            self.assertEqual((row["role"], row["active"]), ("admin", True))

            self.conn.execute("UPDATE users SET active = TRUE WHERE id = 'usr_admin'")
            allowed = self.client.patch(
                f"/api/admin/users/{solo['id']}", json={"role": "member"}
            )
            self.assertEqual(allowed.status_code, 200)
            self.assertEqual(allowed.json()["user"]["role"], "member")

    def test_reset_password_revokes_sessions(self) -> None:
        target = self.add_user("target", role="member", name="Target")
        target_client = TestClient(self.app)
        self.login(target_client, target)
        self.assertEqual(_session_count(self.conn, target["id"]), 1)

        missing = self.client.post("/api/admin/users/usr_missing/reset-password")
        self.assertEqual(missing.status_code, 404)

        response = self.client.post(
            f"/api/admin/users/{target['id']}/reset-password"
        )
        self.assertEqual(response.status_code, 200)
        generated = response.json()["generated_password"]
        self.assertGreaterEqual(len(generated.encode("utf-8")), 8)
        self.assertEqual(_session_count(self.conn, target["id"]), 0)
        self.assertEqual(target_client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        old = target_client.post(
            "/api/auth/login",
            json={"email": target["email"], "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(old.status_code, 401)
        new = target_client.post(
            "/api/auth/login",
            json={"email": target["email"], "password": generated},
        )
        self.assertEqual(new.status_code, 200)

        own = self.client.post(
            f"/api/admin/users/{self.admin['id']}/reset-password"
        )
        self.assertEqual(own.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        relogin = self.client.post(
            "/api/auth/login",
            json={
                "email": self.admin["email"],
                "password": own.json()["generated_password"],
            },
        )
        self.assertEqual(relogin.status_code, 200)


class RoleMatrixTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.p1 = self.add_person("user1", "User 1", "Site Manager")
        self.p2 = self.add_person("user2", "User 2", "Maintenance Lead")
        self.p3 = self.add_person("user3", "User 3", "Technician")
        self.viewer = self.add_user(
            "viewer", role="viewer", name="Viewer", person_id=self.p3
        )
        self.member = self.add_user(
            "member", role="member", name="User 1", person_id=self.p1
        )
        self.admin = self.add_user("admin", role="admin", name="Admin")
        self.type = self.add_type(
            "Inspection", default_checklist=["Step A", "Step B"]
        )
        self.item = self.make_item(
            self.type["id"], "Base item", owner_id=self.p1
        )
        self.steps = work.get_item(self.conn, self.item["id"])["steps"]
        self.rule = work.create_rule(
            self.conn,
            {
                "type_id": self.type["id"],
                "title": "Future rule",
                "owner_id": self.p1,
                "interval_days": 7,
                "next_due_on": "2030-01-01",
            },
        )
        self.base_events = len(
            self.conn.execute(
                "SELECT 1 FROM item_events WHERE item_id = %s", (self.item["id"],)
            ).fetchall()
        )

    def _client(self, user) -> TestClient:
        client = TestClient(self.app)
        self.login(client, user)
        return client

    def _assert_item_untouched(self) -> None:
        current = work.get_item(self.conn, self.item["id"])
        self.assertEqual(current["state"], "open")
        self.assertEqual(current["steps_done"], 0)
        events = self.conn.execute(
            "SELECT 1 FROM item_events WHERE item_id = %s", (self.item["id"],)
        ).fetchall()
        self.assertEqual(len(events), self.base_events)

    def test_viewer_can_read_but_cannot_mutate(self) -> None:
        client = self._client(self.viewer)
        for path in (
            "/api/auth/me",
            "/api/config",
            "/api/people",
            "/api/overview",
            "/api/items",
            f"/api/items/{self.item['id']}",
            "/api/types",
            "/api/recurrences",
        ):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 200, path)

        payload = {"type_id": self.type["id"], "title": "Viewer item"}
        forbidden = [
            ("POST", "/api/items", {"json": payload}),
            ("PATCH", f"/api/items/{self.item['id']}", {"json": {"title": "X"}}),
            (
                "POST",
                f"/api/items/{self.item['id']}/transition",
                {"json": {"action": "start"}},
            ),
            (
                "POST",
                f"/api/items/{self.item['id']}/steps/{self.steps[0]['id']}",
                {"json": {"done": True}},
            ),
            ("POST", "/api/recurrences/run", {"params": {"today": "2026-12-23"}}),
            ("POST", "/api/types", {"json": {"name": "Viewer type"}}),
            (
                "POST",
                "/api/recurrences",
                {
                    "json": {
                        "type_id": self.type["id"],
                        "title": "Viewer rule",
                        "interval_days": 7,
                        "next_due_on": "2026-01-01",
                    }
                },
            ),
            ("PATCH", f"/api/recurrences/{self.rule['id']}", {"json": {"active": False}}),
            ("GET", "/api/admin/users", {}),
            ("POST", "/api/admin/users", {"json": {"email": "x@example.com", "name": "X"}}),
            (
                "PATCH",
                f"/api/admin/users/{self.viewer['id']}",
                {"json": {"name": "Nope"}},
            ),
            ("POST", f"/api/admin/users/{self.viewer['id']}/reset-password", {}),
        ]
        for method, path, kwargs in forbidden:
            with self.subTest(method=method, path=path):
                response = client.request(method, path, **kwargs)
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(response.json(), {"detail": "forbidden"})
        self._assert_item_untouched()
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM work_items").fetchone()["n"], 1
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM work_types").fetchone()["n"], 1
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM recurrence_rules"
            ).fetchone()["n"],
            1,
        )
        rule = self.conn.execute(
            "SELECT active FROM recurrence_rules WHERE id = %s", (self.rule["id"],)
        ).fetchone()
        self.assertTrue(rule["active"])

    def test_member_can_edit_and_run_but_not_administer(self) -> None:
        client = self._client(self.member)
        created = client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Member item", "owner_id": self.p2},
        )
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        item_id = created.json()["id"]
        self.assertEqual(item["created_by"], self.p1)

        patched = client.patch(f"/api/items/{item_id}", json={"title": "Renamed"})
        self.assertEqual(patched.status_code, 200)
        started = client.post(
            f"/api/items/{item_id}/transition", json={"action": "start"}
        )
        self.assertEqual(started.status_code, 200)
        self.assertEqual(started.json()["state"], "in_progress")
        step_id = item["steps"][0]["id"]
        ticked = client.post(
            f"/api/items/{item_id}/steps/{step_id}", json={"done": True}
        )
        self.assertEqual(ticked.status_code, 200)
        self.assertEqual(ticked.json()["steps_done"], 1)

        run = client.post("/api/recurrences/run", params={"today": "2026-12-23"})
        self.assertEqual(run.status_code, 200)
        self.assertEqual(run.json()["created"], [])

        for method, path, kwargs in (
            ("POST", "/api/types", {"json": {"name": "Member type"}}),
            (
                "POST",
                "/api/recurrences",
                {
                    "json": {
                        "type_id": self.type["id"],
                        "title": "Member rule",
                        "interval_days": 7,
                        "next_due_on": "2026-01-01",
                    }
                },
            ),
            ("PATCH", f"/api/recurrences/{self.rule['id']}", {"json": {"active": False}}),
            ("GET", "/api/admin/users", {}),
            ("POST", "/api/admin/users", {"json": {"email": "m@example.com", "name": "M"}}),
            (
                "PATCH",
                f"/api/admin/users/{self.member['id']}",
                {"json": {"role": "admin"}},
            ),
            ("POST", f"/api/admin/users/{self.viewer['id']}/reset-password", {}),
        ):
            with self.subTest(method=method, path=path):
                response = client.request(method, path, **kwargs)
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(response.json(), {"detail": "forbidden"})
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM work_types").fetchone()["n"], 1
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM recurrence_rules"
            ).fetchone()["n"],
            1,
        )
        rule = self.conn.execute(
            "SELECT active FROM recurrence_rules WHERE id = %s", (self.rule["id"],)
        ).fetchone()
        self.assertTrue(rule["active"])

    def test_manager_work_team_actions_allowed_but_not_administer(self) -> None:
        manager = self.add_user(
            "manager", role="manager", name="Manager", person_id=self.p2
        )
        client = self._client(manager)

        for path in (
            "/api/auth/me",
            "/api/config",
            "/api/people",
            "/api/overview",
            "/api/items",
            f"/api/items/{self.item['id']}",
            "/api/types",
            "/api/recurrences",
            "/api/admin/people",
            "/api/admin/teams",
            "/api/query/items",
            f"/api/query/items/{self.item['id']}",
            "/api/query/events",
        ):
            with self.subTest(read=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, response.text)

        created = client.post("/api/admin/teams", json={"name": "Ops Team"})
        self.assertEqual(created.status_code, 201, created.text)
        team_id = created.json()["team"]["id"]
        renamed = client.patch(
            f"/api/admin/teams/{team_id}", json={"name": "Ops Team 2"}
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json()["team"]["name"], "Ops Team 2")

        # Manager creates items with manager attribution.
        item_res = client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Manager item"},
        )
        self.assertEqual(item_res.status_code, 201, item_res.text)
        self.assertEqual(item_res.json()["created_by"], self.p2)

        # Manager creates/edits work types.
        type_res = client.post(
            "/api/types",
            json={"name": "Manager type", "default_checklist": ["Check"]},
        )
        self.assertEqual(type_res.status_code, 201, type_res.text)
        type_id = type_res.json()["id"]
        patched_type = client.patch(
            f"/api/types/{type_id}",
            json={"require_signoff": True},
        )
        self.assertEqual(patched_type.status_code, 200, patched_type.text)
        self.assertTrue(patched_type.json()["require_signoff"])

        # Manager creates/pauses recurrence rules and runs the schedule.
        rule_res = client.post(
            "/api/recurrences",
            json={
                "type_id": type_id,
                "title": "Manager rule",
                "interval_days": 7,
                "next_due_on": "2030-02-01",
            },
        )
        self.assertEqual(rule_res.status_code, 201, rule_res.text)
        rule_id = rule_res.json()["id"]
        paused = client.patch(f"/api/recurrences/{rule_id}", json={"active": False})
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertFalse(paused.json()["active"])
        run = client.post("/api/recurrences/run", params={"today": "2030-01-01"})
        self.assertEqual(run.status_code, 200, run.text)
        self.assertEqual(
            [row["title"] for row in run.json()["created"]], ["Future rule"]
        )

        # Manager uploads and deletes attachments.
        item_id = self.item["id"]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"ATTACHMENTS_DIR": tmp}),
        ):
            uploaded = client.post(
                f"/api/items/{item_id}/attachments",
                files={
                    "file": (
                        "proof.png",
                        b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,
                        "image/png",
                    )
                },
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            attachment_id = uploaded.json()["id"]
            deleted = client.delete(f"/api/attachments/{attachment_id}")
            self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(
            work.get_item(self.conn, item_id)["attachments"], []
        )

        # Still admin-only: users, audit, config export, export/query routes.
        forbidden = [
            ("GET", "/api/admin/users", {}),
            (
                "POST",
                "/api/admin/users",
                {"json": {"email": "m@example.com", "name": "M"}},
            ),
            (
                "PATCH",
                f"/api/admin/users/{manager['id']}",
                {"json": {"role": "admin"}},
            ),
            ("POST", f"/api/admin/users/{self.viewer['id']}/reset-password", {}),
            ("GET", "/api/admin/audit", {}),
            ("GET", "/api/admin/config-export", {}),
            ("GET", "/api/export/events", {}),
        ]
        for method, path, kwargs in forbidden:
            with self.subTest(method=method, path=path):
                response = client.request(method, path, **kwargs)
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(response.json(), {"detail": "forbidden"})

        patched = client.patch(f"/api/items/{item_id}", json={"title": "Manager edit"})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["title"], "Manager edit")
        started = client.post(
            f"/api/items/{item_id}/transition", json={"action": "start"}
        )
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["state"], "in_progress")
        stepped = client.post(
            f"/api/items/{item_id}/steps/{self.steps[0]['id']}", json={"done": True}
        )
        self.assertEqual(stepped.status_code, 200, stepped.text)
        self.assertEqual(stepped.json()["steps_done"], 1)

        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM work_items").fetchone()["n"],
            3,
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM work_types").fetchone()["n"],
            2,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM recurrence_rules"
            ).fetchone()["n"],
            2,
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM people").fetchone()["n"],
            3,
        )
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"],
            4,
        )
        rules = {
            row["id"]: row["active"]
            for row in self.conn.execute(
                "SELECT id, active FROM recurrence_rules"
            ).fetchall()
        }
        self.assertTrue(rules[self.rule["id"]])
        self.assertFalse(rules[rule_id])
        role = self.conn.execute(
            "SELECT role FROM users WHERE id = %s", (manager["id"],)
        ).fetchone()["role"]
        self.assertEqual(role, "manager")

    def test_admin_can_do_all_role_gated_actions(self) -> None:
        client = self._client(self.admin)
        new_type = client.post(
            "/api/types",
            json={
                "name": "Audit",
                "description": "Check",
                "default_checklist": ["Look"],
                "default_recurrence_days": 30,
            },
        )
        self.assertEqual(new_type.status_code, 201, new_type.text)
        rule = client.post(
            "/api/recurrences",
            json={
                "type_id": new_type.json()["id"],
                "title": "Admin rule",
                "interval_days": 7,
                "next_due_on": "2026-12-23",
            },
        )
        self.assertEqual(rule.status_code, 201, rule.text)
        rule_id = rule.json()["id"]
        paused = client.patch(f"/api/recurrences/{rule_id}", json={"active": False})
        self.assertEqual(paused.status_code, 200)
        self.assertFalse(paused.json()["active"])
        run = client.post("/api/recurrences/run", params={"today": "2026-12-23"})
        self.assertEqual(run.status_code, 200)

        created = client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Admin item"},
        )
        self.assertEqual(created.status_code, 201)
        item_id = created.json()["id"]
        step_id = created.json()["steps"][0]["id"]
        self.assertEqual(
            client.patch(f"/api/items/{item_id}", json={"title": "Admin edit"}).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                f"/api/items/{item_id}/transition", json={"action": "start"}
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                f"/api/items/{item_id}/steps/{step_id}", json={"done": True}
            ).status_code,
            200,
        )

        listed = client.get("/api/admin/users")
        self.assertEqual(listed.status_code, 200)
        made = client.post(
            "/api/admin/users",
            json={"email": "extra@example.com", "name": "Extra", "role": "member"},
        )
        self.assertEqual(made.status_code, 201)
        new_id = made.json()["user"]["id"]
        renamed = client.patch(f"/api/admin/users/{new_id}", json={"name": "Extra 2"})
        self.assertEqual(renamed.status_code, 200)
        reset = client.post(f"/api/admin/users/{new_id}/reset-password")
        self.assertEqual(reset.status_code, 200)
        self.assertIn("generated_password", reset.json())


class ActorAttributionTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.person = self.add_person("user1", "User 1", "Site Manager")
        self.member = self.add_user(
            "member", role="member", name="Maya Login", person_id=self.person
        )
        self.admin = self.add_user("admin", role="admin", name="Admin Prime")
        self.type = self.add_type("Inspection", default_checklist=["Step A"])
        self.member_client = TestClient(self.app)
        self.login(self.member_client, self.member)
        self.admin_client = TestClient(self.app)
        self.login(self.admin_client, self.admin)

    def test_linked_user_actions_attribute_to_person_and_ignore_spoofing(self) -> None:
        created = self.member_client.post(
            "/api/items",
            json={
                "type_id": self.type["id"],
                "title": "Linked item",
                "actor_id": "per_ghost",
                "actor_label": "Spoofer",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        item_id = item["id"]
        self.assertEqual(item["created_by"], self.person)
        self.assertEqual(item["events"][0]["actor_id"], self.person)
        self.assertEqual(item["events"][0]["actor_label"], "User 1")

        patched = self.member_client.patch(
            f"/api/items/{item_id}",
            json={"title": "Edited", "actor_id": "per_ghost", "actor_label": "Spoofer"},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        event = patched.json()["events"][0]
        self.assertEqual(event["action"], "updated")
        self.assertEqual((event["actor_id"], event["actor_label"]), (self.person, "User 1"))

        started = self.member_client.post(
            f"/api/items/{item_id}/transition",
            json={"action": "start", "actor_id": "per_ghost"},
        )
        self.assertEqual(started.status_code, 200, started.text)
        event = started.json()["events"][0]
        self.assertEqual(event["action"], "started")
        self.assertEqual((event["actor_id"], event["actor_label"]), (self.person, "User 1"))

        step_id = item["steps"][0]["id"]
        ticked = self.member_client.post(
            f"/api/items/{item_id}/steps/{step_id}",
            json={"done": True, "actor_label": "Spoofer"},
        )
        self.assertEqual(ticked.status_code, 200, ticked.text)
        event = ticked.json()["events"][0]
        self.assertEqual(event["action"], "step_checked")
        self.assertEqual((event["actor_id"], event["actor_label"]), (self.person, "User 1"))
        detail = work.get_item(self.conn, item_id)
        self.assertEqual(detail["steps"][0]["done_by"], self.person)

    def test_unlinked_user_uses_label_only(self) -> None:
        created = self.admin_client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Admin item"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        self.assertIsNone(item["created_by"])
        self.assertIsNone(item["events"][0]["actor_id"])
        self.assertEqual(item["events"][0]["actor_label"], "Admin Prime")
        self.assertEqual(
            work.get_item(self.conn, item["id"])["events"][0]["actor_label"],
            "Admin Prime",
        )

    def test_unlinked_user_completion_and_step_labels_use_event_actor(self) -> None:
        created = self.admin_client.post(
            "/api/items", json={"type_id": self.type["id"], "title": "Admin item"}
        )
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        step_id = item["steps"][0]["id"]
        ticked = self.admin_client.post(
            f"/api/items/{item['id']}/steps/{step_id}", json={"done": True}
        )
        self.assertEqual(ticked.status_code, 200, ticked.text)
        self.assertIsNone(ticked.json()["steps"][0]["done_by"])
        self.assertEqual(ticked.json()["steps"][0]["done_by_name"], "Admin Prime")
        done = self.admin_client.post(
            f"/api/items/{item['id']}/transition", json={"action": "complete"}
        )
        self.assertEqual(done.status_code, 200, done.text)
        payload = done.json()
        self.assertIsNone(payload["completed_by"])
        self.assertEqual(payload["completed_by_name"], "Admin Prime")
        listed = self.admin_client.get(
            "/api/items", params={"view": "all", "state": "done"}
        ).json()["items"]
        self.assertEqual(listed[0]["completed_by_name"], "Admin Prime")

        # Linked users keep the person name.
        linked = self.member_client.post(
            "/api/items", json={"type_id": self.type["id"], "title": "Linked item"}
        ).json()
        self.member_client.post(
            f"/api/items/{linked['id']}/steps/{linked['steps'][0]['id']}",
            json={"done": True},
        )
        linked_done = self.member_client.post(
            f"/api/items/{linked['id']}/transition", json={"action": "complete"}
        ).json()
        self.assertEqual(linked_done["completed_by_name"], "User 1")
        self.assertEqual(linked_done["steps"][0]["done_by_name"], "User 1")

    def test_schedule_run_history_stays_schedule(self) -> None:
        rule = self.admin_client.post(
            "/api/recurrences",
            json={
                "type_id": self.type["id"],
                "title": "Recurring check",
                "interval_days": 7,
                "next_due_on": "2026-12-23",
            },
        )
        self.assertEqual(rule.status_code, 201, rule.text)
        run = self.member_client.post(
            "/api/recurrences/run", params={"today": "2026-12-23"}
        )
        self.assertEqual(run.status_code, 200, run.text)
        created = run.json()["created"]
        self.assertEqual(len(created), 1)
        item = work.get_item(self.conn, created[0]["id"])
        self.assertIsNone(item["events"][0]["actor_id"])
        self.assertEqual(item["events"][0]["actor_label"], "Schedule")
        self.assertIsNone(item["created_by"])


class RequestGateTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.client = TestClient(self.app)
        self.member = self.add_user("member", role="member", name="Member")
        self.type = self.add_type("Task")
        self.app_url = auth.DEFAULT_APP_URL

    def test_origin_check_on_login_and_mutations(self) -> None:
        bad = self.client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": DEFAULT_PASSWORD},
            headers={"origin": "http://evil.example"},
        )
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(bad.json(), {"detail": "invalid origin"})
        self.assertEqual(_session_count(self.conn), 0)

        wrong_port = self.client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": DEFAULT_PASSWORD},
            headers={"origin": "http://localhost:8011"},
        )
        self.assertEqual(wrong_port.status_code, 403)

        good = self.client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": DEFAULT_PASSWORD},
            headers={"origin": self.app_url},
        )
        self.assertEqual(good.status_code, 200)
        self.assertEqual(_session_count(self.conn), 1)

        created = self.client.post(
            "/api/items",
            json={"type_id": self.type["id"], "title": "Origin ok"},
            headers={"origin": self.app_url + "/"},
        )
        self.assertEqual(created.status_code, 201, created.text)

        for method, path, kwargs in (
            ("POST", "/api/items", {"json": {"type_id": self.type["id"], "title": "X"}}),
            ("PATCH", f"/api/items/{created.json()['id']}", {"json": {"title": "X"}}),
            (
                "POST",
                f"/api/items/{created.json()['id']}/transition",
                {"json": {"action": "start"}},
            ),
            ("POST", "/api/auth/logout", {}),
            ("POST", "/api/auth/change-password", {"json": {
                "current_password": DEFAULT_PASSWORD, "new_password": "new-password-456",
            }}),
            ("POST", "/api/recurrences/run", {"params": {"today": "2026-12-23"}}),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(
                    method, path, headers={"origin": "http://evil.example"}, **kwargs
                )
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(response.json(), {"detail": "invalid origin"})
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM work_items"
            ).fetchone()["n"],
            1,
        )
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        self.assertEqual(_session_count(self.conn), 1)

        read = self.client.get(
            "/api/items", headers={"origin": "http://evil.example"}
        )
        self.assertEqual(read.status_code, 200)

    def test_content_type_rule_and_bodyless_posts(self) -> None:
        bad_login = self.client.post(
            "/api/auth/login",
            content='{"email":"member@example.com","password":"x"}',
            headers={"content-type": "text/plain"},
        )
        self.assertEqual(bad_login.status_code, 403)
        self.assertEqual(bad_login.json(), {"detail": "JSON content type required"})
        form_login = self.client.post(
            "/api/auth/login",
            data={"email": "member@example.com", "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(form_login.status_code, 403)
        self.assertEqual(form_login.json(), {"detail": "JSON content type required"})

        self.login(self.client, self.member)
        plain = self.client.post(
            "/api/items",
            content='{"type_id":"x","title":"y"}',
            headers={"content-type": "text/plain"},
        )
        self.assertEqual(plain.status_code, 403)
        self.assertEqual(plain.json(), {"detail": "JSON content type required"})
        with_charset = self.client.post(
            "/api/items",
            content=json.dumps({"type_id": self.type["id"], "title": "Charset ok"}),
            headers={"content-type": "application/json; charset=utf-8"},
        )
        self.assertEqual(with_charset.status_code, 201, with_charset.text)

        bodyless_item = self.client.post("/api/items")
        self.assertEqual(bodyless_item.status_code, 422)
        self.assertNotEqual(bodyless_item.json().get("detail"), "JSON content type required")

        bodyless_action = self.client.post(
            f"/api/items/{with_charset.json()['id']}/transition"
        )
        self.assertEqual(bodyless_action.status_code, 422)

        logout = self.client.post("/api/auth/logout", headers={"content-type": ""})
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(logout.json(), {"ok": True})
        self.assertEqual(_session_count(self.conn), 0)

    def test_login_malformed_json_and_bad_payload(self) -> None:
        broken = self.client.post(
            "/api/auth/login",
            content="{not json",
            headers={"content-type": "application/json"},
        )
        self.assertEqual(broken.status_code, 422)
        missing = self.client.post("/api/auth/login", json={})
        self.assertEqual(missing.status_code, 422)
        extra = self.client.post(
            "/api/auth/login",
            json={
                "email": "member@example.com",
                "password": DEFAULT_PASSWORD,
                "role": "admin",
                "active": True,
            },
        )
        self.assertEqual(extra.status_code, 200)
        self.assertEqual(extra.json()["user"]["role"], "member")
        self.assertEqual(_session_count(self.conn), 1)


class CreateUserCliTests(DBTestCase):
    SCRIPT = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "scripts", "create_user.py")
    )

    def _run(self, *args: str, extra_env: dict[str, str] | None = None):
        env = os.environ.copy()
        env["DATABASE_URL"] = TEST_DATABASE_URL
        env.pop("WD_PASSWORD", None)
        if extra_env:
            env.update(extra_env)
        import subprocess
        import sys

        return subprocess.run(
            [sys.executable, self.SCRIPT, *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    def test_script_is_executable(self) -> None:
        self.assertTrue(os.access(self.SCRIPT, os.X_OK), self.SCRIPT)
        with open(self.SCRIPT, "rb") as handle:
            self.assertTrue(handle.readline().startswith(b"#!"))

    def test_create_user_with_explicit_password(self) -> None:
        person = self.add_person("user1", "User 1", "Site Manager")
        result = self._run(
            "--email", "  New.Person@Example.COM ",
            "--name", " New Person ",
            "--role", "viewer",
            "--person", person,
            "--password", "cli-pass-123",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("User created: new.person@example.com (viewer)", result.stdout)
        self.assertNotIn("Generated password", result.stdout)
        self.assertNotIn("cli-pass-123", result.stderr)
        row = self.conn.execute(
            "SELECT * FROM users WHERE email = 'new.person@example.com'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["name"], "New Person")
        self.assertEqual(row["role"], "viewer")
        self.assertEqual(row["person_id"], person)
        self.assertTrue(row["active"])
        self.assertTrue(row["password_hash"].startswith("scrypt$"))
        self.assertTrue(auth.verify_password("cli-pass-123", row["password_hash"]))
        self.assertFalse(row["id"].startswith("usr_user1"))

        client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        login = client.post(
            "/api/auth/login",
            json={"email": "new.person@example.com", "password": "cli-pass-123"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()["user"]["person_id"], person)

    def test_create_user_generated_password_and_env_password(self) -> None:
        result = self._run("--email", "gen@example.com", "--name", "Generated")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Generated password (shown once): ", result.stdout)
        generated = result.stdout.split("Generated password (shown once): ", 1)[1]
        generated = generated.strip().splitlines()[0]
        row = self.conn.execute(
            "SELECT password_hash, role FROM users WHERE email = 'gen@example.com'"
        ).fetchone()
        self.assertEqual(row["role"], "member")
        self.assertTrue(auth.verify_password(generated, row["password_hash"]))
        client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.assertEqual(
            client.post(
                "/api/auth/login",
                json={"email": "gen@example.com", "password": generated},
            ).status_code,
            200,
        )

        env_run = self._run(
            "--email", "env@example.com", "--name", "Env User",
            extra_env={"WD_PASSWORD": "env-pass-456"},
        )
        self.assertEqual(env_run.returncode, 0, env_run.stderr)
        self.assertNotIn("Generated password", env_run.stdout)
        env_row = self.conn.execute(
            "SELECT password_hash FROM users WHERE email = 'env@example.com'"
        ).fetchone()
        self.assertTrue(auth.verify_password("env-pass-456", env_row["password_hash"]))

    def test_reset_password_revokes_sessions(self) -> None:
        user = self.add_user("target", role="member", name="Target")
        client = TestClient(create_app(database_url=TEST_DATABASE_URL))
        self.login(client, user)
        self.assertEqual(_session_count(self.conn, user["id"]), 1)

        result = self._run("--email", "target@example.com", "--reset-password")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Password reset for target@example.com", result.stdout)
        new_password = result.stdout.split(
            "Generated password (shown once): ", 1
        )[1].strip()
        self.assertEqual(_session_count(self.conn, user["id"]), 0)
        self.assertEqual(client.get("/api/auth/me").status_code, 401)
        self.assertEqual(
            client.post(
                "/api/auth/login",
                json={"email": "target@example.com", "password": DEFAULT_PASSWORD},
            ).status_code,
            401,
        )
        self.assertEqual(
            client.post(
                "/api/auth/login",
                json={"email": "target@example.com", "password": new_password},
            ).status_code,
            200,
        )

    def test_cli_errors_and_arguments(self) -> None:
        person = self.add_person("user2", "User 2", "Maintenance Lead")
        self.add_user("existing", role="member", person_id=person)
        cases = [
            ((["--email", "existing@example.com", "--name", "Dup"],), 1,
             "user already exists: existing@example.com"),
            ((["--email", "new@example.com", "--name", "X", "--person", "per_ghost"],), 1,
             "unknown person: per_ghost"),
            ((["--email", "new@example.com"],), 2, "--name is required"),
            ((["--email", "bad-email", "--name", "X"],), 2, "invalid email"),
            ((["--email", "new@example.com", "--name", "X", "--role", "owner"],), 2,
             "invalid choice"),
            ((["--email", "new@example.com", "--name", "X", "--password", "short"],), 2,
             "8-72 UTF-8 bytes"),
            ((["--email", "nobody@example.com", "--reset-password"],), 1,
             "no user with email"),
        ]
        for (args,), code, message in cases:
            with self.subTest(args=args):
                result = self._run(*args)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS n FROM users WHERE email = 'new@example.com'"
            ).fetchone()["n"],
            0,
        )
        missing_arg = self._run("--name", "No Email")
        self.assertEqual(missing_arg.returncode, 2)
        self.assertIn("--email", missing_arg.stderr)

        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"DATABASE_URL": TEST_DATABASE_URL}):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                main_result = create_user.main(
                    ["--email", "inproc@example.com", "--name", "In Process",
                     "--password", "inproc-pass-123"]
                )
        self.assertEqual(main_result, 0, err.getvalue())
        self.assertIn("User created: inproc@example.com (member)", out.getvalue())
        self.assertIsNotNone(
            self.conn.execute(
                "SELECT id FROM users WHERE email = 'inproc@example.com'"
            ).fetchone()
        )
