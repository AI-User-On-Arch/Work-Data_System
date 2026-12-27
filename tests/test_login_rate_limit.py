"""Login rate limiting: per email+IP failures, 429 Retry-After, reset/expiry."""

from __future__ import annotations

import os
import time
from unittest import mock

from fastapi.testclient import TestClient

from backend.app import auth
from backend.app.main import create_app

from .support import TEST_DATABASE_URL, DBTestCase

DETAIL_429 = "Too many login attempts — try again later"


class LoginRateLimitTests(DBTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = create_app(database_url=TEST_DATABASE_URL)
        self.client = TestClient(self.app)
        self.user1 = self.add_user("worker1", role="member", name="Worker 1")
        self.user2 = self.add_user("worker2", role="member", name="Worker 2")

    def _fail(self, client: TestClient, user: dict, attempts: int) -> None:
        for _ in range(attempts):
            response = client.post(
                "/api/auth/login",
                json={"email": user["email"], "password": "wrong-password"},
            )
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(
                response.json(), {"detail": "Invalid email or password"}
            )

    def test_five_failures_then_429_and_email_ip_isolation(self) -> None:
        self._fail(self.client, self.user1, 5)
        blocked = self.client.post(
            "/api/auth/login",
            json={"email": self.user1["email"], "password": self.user1["password"]},
        )
        self.assertEqual(blocked.status_code, 429, blocked.text)
        self.assertEqual(blocked.json(), {"detail": DETAIL_429})
        retry = int(blocked.headers["Retry-After"])
        self.assertGreaterEqual(retry, 1)
        self.assertLessEqual(retry, 900)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

        # Another normalized email from the same IP is unaffected.
        other = self.client.post(
            "/api/auth/login",
            json={"email": self.user2["email"], "password": self.user2["password"]},
        )
        self.assertEqual(other.status_code, 200, other.text)

        # The blocked email from a different IP is unaffected.
        other_ip = TestClient(self.app, client=("10.0.0.2", 50001))
        ok = other_ip.post(
            "/api/auth/login",
            json={"email": "  WORKER1@Example.COM ", "password": self.user1["password"]},
        )
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_success_clears_counter_and_disabled_stays_generic(self) -> None:
        self._fail(self.client, self.user1, 4)
        ok = self.client.post(
            "/api/auth/login",
            json={"email": self.user1["email"], "password": self.user1["password"]},
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        self._fail(self.client, self.user1, 4)
        again = self.client.post(
            "/api/auth/login",
            json={"email": self.user1["email"], "password": self.user1["password"]},
        )
        self.assertEqual(again.status_code, 200, again.text)

        disabled = self.add_user(
            "off", role="member", name="Disabled", active=False
        )
        wrong = self.client.post(
            "/api/auth/login",
            json={"email": disabled["email"], "password": "wrong-password"},
        )
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.json(), {"detail": "Invalid email or password"})
        right = self.client.post(
            "/api/auth/login",
            json={"email": disabled["email"], "password": disabled["password"]},
        )
        self.assertEqual(right.status_code, 403)
        self.assertEqual(right.json(), {"detail": "account disabled"})

    def test_expiry_resets_with_env_overrides(self) -> None:
        env = {"WD_LOGIN_MAX_FAILS": "3", "WD_LOGIN_WINDOW_S": "0.2"}
        with mock.patch.dict(os.environ, env, clear=False):
            app = create_app(database_url=TEST_DATABASE_URL)
            client = TestClient(app)
            self._fail(client, self.user1, 3)
            blocked = client.post(
                "/api/auth/login",
                json={"email": self.user1["email"], "password": self.user1["password"]},
            )
            self.assertEqual(blocked.status_code, 429, blocked.text)
            self.assertIn("Retry-After", blocked.headers)
            time.sleep(0.3)
            allowed = client.post(
                "/api/auth/login",
                json={"email": self.user1["email"], "password": self.user1["password"]},
            )
            self.assertEqual(allowed.status_code, 200, allowed.text)
        os.environ.pop("WD_LOGIN_MAX_FAILS", None)
        os.environ.pop("WD_LOGIN_WINDOW_S", None)

    def test_env_parsing_defaults_and_invalid_fallbacks(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WD_LOGIN_MAX_FAILS", None)
            os.environ.pop("WD_LOGIN_WINDOW_S", None)
            self.assertEqual(auth.login_max_fails(), 5)
            self.assertEqual(auth.login_window_s(), 900.0)
        for raw, expected in (("2", 2), ("0", 5), ("-3", 5), ("x", 5), ("", 5)):
            with mock.patch.dict(os.environ, {"WD_LOGIN_MAX_FAILS": raw}):
                self.assertEqual(auth.login_max_fails(), expected)
        for raw, expected in (("0.5", 0.5), ("10", 10.0), ("0", 900.0),
                              ("-1", 900.0), ("x", 900.0), ("", 900.0)):
            with mock.patch.dict(os.environ, {"WD_LOGIN_WINDOW_S": raw}):
                self.assertEqual(auth.login_window_s(), expected)

    def test_limiter_prunes_expired_entries_and_bounds_keys(self) -> None:
        limiter = auth.LoginRateLimiter(max_keys=3)
        key = ("a@example.com", "127.0.0.1")
        self.assertIsNone(
            limiter.retry_after(key, max_fails=2, window_s=60, now=100)
        )
        limiter.record_failure(key, window_s=60, now=100)
        self.assertIsNone(
            limiter.retry_after(key, max_fails=2, window_s=60, now=101)
        )
        limiter.record_failure(key, window_s=60, now=101)
        retry = limiter.retry_after(key, max_fails=2, window_s=60, now=102)
        self.assertIsNotNone(retry)
        self.assertGreaterEqual(retry, 1)
        self.assertLessEqual(retry, 60)
        self.assertIsNone(
            limiter.retry_after(key, max_fails=2, window_s=60, now=162)
        )
        limiter.reset(key)
        self.assertEqual(limiter.tracked_keys(), 0)
        for index in range(5):
            limiter.record_failure(
                (f"k{index}@example.com", "127.0.0.1"),
                window_s=60,
                now=200 + index,
            )
        self.assertLessEqual(limiter.tracked_keys(), 3)
        limiter.clear()
        self.assertEqual(limiter.tracked_keys(), 0)
