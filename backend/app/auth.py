"""Local accounts: password hashing, validation, session tokens and cookies.

Stdlib only (``hashlib.scrypt``, ``secrets``, ``hmac``). No raw session token
or plain-text password is ever stored in the database.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import math
import os
import re
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from .ids import new_id

COOKIE_NAME = "wd_session"
ROLES = ("admin", "member", "viewer", "manager")

SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16
MIN_PASSWORD_BYTES = 8
MAX_PASSWORD_BYTES = 72

DEFAULT_SESSION_TTL_HOURS = 168
DEFAULT_APP_URL = "http://localhost:8010"
DEFAULT_LOGIN_MAX_FAILS = 5
DEFAULT_LOGIN_WINDOW_S = 900.0
MAX_LOGIN_TRACKED_KEYS = 10000

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_TRUE_VALUES = {"1", "true", "yes", "on"}

PUBLIC_USER_FIELDS = ("id", "email", "name", "role", "person_id", "active")


class AuthError(ValueError):
    """Invalid account field or password."""


# -- validation ------------------------------------------------------------

def normalize_email(value: str) -> str:
    email = (value or "").strip().lower()
    if not email or len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        raise AuthError("invalid email address")
    return email


def validate_name(value: str) -> str:
    name = (value or "").strip()
    if not name or len(name) > 100:
        raise AuthError("name must be 1-100 characters")
    return name


def validate_role(value: str) -> str:
    role = (value or "").strip()
    if role not in ROLES:
        raise AuthError(f"invalid role: {value!r}")
    return role


def validate_password(password: str) -> str:
    if not isinstance(password, str):
        raise AuthError("password must be text")
    length = len(password.encode("utf-8"))
    if length < MIN_PASSWORD_BYTES or length > MAX_PASSWORD_BYTES:
        raise AuthError("password must be 8-72 UTF-8 bytes")
    return password


def generate_password() -> str:
    """A strong random password (24 URL-safe chars, 144 bits)."""
    return secrets.token_urlsafe(18)


# -- password hashing ------------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    validate_password(password)
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_s, digest_s = (encoded or "").split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        salt = base64.b64decode(salt_s, validate=True)
        expected = base64.b64decode(digest_s, validate=True)
        candidate = hashlib.scrypt(
            (password or "").encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError, binascii.Error):
        return False
    return hmac.compare_digest(candidate, expected)


# -- session tokens and cookies --------------------------------------------

def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# -- read-only service token -----------------------------------------------

def export_token(configured: str | None = None) -> str | None:
    """Resolve the machine service token: env ``WD_EXPORT_TOKEN`` wins."""
    raw = os.environ.get("WD_EXPORT_TOKEN")
    value = raw.strip() if isinstance(raw, str) else ""
    if not value and configured:
        value = configured.strip()
    return value or None


def verify_export_token(provided: str | None, configured: str | None = None) -> bool:
    """Constant-time check against the configured service token."""
    expected = export_token(configured)
    if not expected or not provided:
        return False
    return hmac.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    )


def parse_bearer(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, value = header.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    value = value.strip()
    return value or None


def test_mode(configured: bool | None = None) -> bool:
    """Testing features switch: env ``WD_TEST_MODE`` wins over config."""
    raw = os.environ.get("WD_TEST_MODE")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() in _TRUE_VALUES
    return bool(configured)


def session_ttl_hours() -> float:
    raw = os.environ.get("SESSION_TTL_HOURS")
    if raw is None or not raw.strip():
        return DEFAULT_SESSION_TTL_HOURS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_SESSION_TTL_HOURS
    return value if value > 0 else DEFAULT_SESSION_TTL_HOURS


def login_max_fails() -> int:
    raw = os.environ.get("WD_LOGIN_MAX_FAILS")
    if raw is None or not raw.strip():
        return DEFAULT_LOGIN_MAX_FAILS
    try:
        value = int(raw.strip())
    except ValueError:
        return DEFAULT_LOGIN_MAX_FAILS
    return value if value > 0 else DEFAULT_LOGIN_MAX_FAILS


def login_window_s() -> float:
    raw = os.environ.get("WD_LOGIN_WINDOW_S")
    if raw is None or not raw.strip():
        return DEFAULT_LOGIN_WINDOW_S
    try:
        value = float(raw.strip())
    except ValueError:
        return DEFAULT_LOGIN_WINDOW_S
    return value if value > 0 else DEFAULT_LOGIN_WINDOW_S


class LoginRateLimiter:
    """In-memory per (normalized email + client IP) failed-login limiter.

    State lives in this process only and resets on restart. Every mutation
    prunes expired timestamps so memory stays bounded to the active window.
    """

    def __init__(self, *, max_keys: int = MAX_LOGIN_TRACKED_KEYS) -> None:
        self._failures: dict[tuple[str, str], list[float]] = {}
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def _prune_key(
        self, key: tuple[str, str], *, window_s: float, now: float
    ) -> list[float]:
        events = [ts for ts in self._failures.get(key, []) if ts > now - window_s]
        if events:
            self._failures[key] = events
        else:
            self._failures.pop(key, None)
        return events

    def _prune_all(self, *, window_s: float, now: float) -> None:
        cutoff = now - window_s
        stale = [
            key
            for key, events in self._failures.items()
            if not events or max(events) <= cutoff
        ]
        for key in stale:
            self._failures.pop(key, None)
        if len(self._failures) > self._max_keys:
            ordered = sorted(
                self._failures.items(), key=lambda item: max(item[1])
            )
            for key, _ in ordered[: len(self._failures) - self._max_keys]:
                self._failures.pop(key, None)

    def retry_after(
        self,
        key: tuple[str, str],
        *,
        max_fails: int,
        window_s: float,
        now: float | None = None,
    ) -> int | None:
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._prune_key(key, window_s=window_s, now=now)
            if len(events) < max_fails:
                return None
            oldest = min(events[-max_fails:])
            return max(1, math.ceil(window_s - (now - oldest)))

    def record_failure(
        self,
        key: tuple[str, str],
        *,
        window_s: float,
        now: float | None = None,
    ) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._prune_key(key, window_s=window_s, now=now)
            events.append(now)
            self._failures[key] = events
            self._prune_all(window_s=window_s, now=now)

    def reset(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()

    def tracked_keys(self) -> int:
        with self._lock:
            return len(self._failures)


def cookie_secure(request: Any) -> bool:
    if os.environ.get("WD_COOKIE_SECURE", "").strip().lower() in _TRUE_VALUES:
        return True
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    return forwarded.split(",")[0].strip().lower() == "https"


def set_session_cookie(
    response: Any, request: Any, token: str, *, max_age: int | None = None
) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        path="/",
        secure=cookie_secure(request),
    )


def clear_session_cookie(response: Any, request: Any) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=cookie_secure(request),
    )


# -- origin check ----------------------------------------------------------

def _origin_key(value: str) -> str | None:
    try:
        parts = urlsplit((value or "").strip())
    except ValueError:
        return None
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def origin_matches(origin: str, app_url: str) -> bool:
    key = _origin_key(origin)
    return key is not None and key == _origin_key(app_url)


# -- session rows ----------------------------------------------------------

def public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {field: row.get(field) for field in PUBLIC_USER_FIELDS}


def create_session(
    conn: Any, user_id: str, *, ttl_hours: float | None = None
) -> tuple[str, str, datetime]:
    token = new_token()
    session_id = new_id("ses")
    now = datetime.now(UTC)
    ttl = session_ttl_hours() if ttl_hours is None else ttl_hours
    expires_at = now + timedelta(hours=ttl)
    conn.execute(
        """
        INSERT INTO sessions (id, user_id, token_hash, created_at, expires_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (session_id, user_id, hash_token(token), now, expires_at),
    )
    return token, session_id, expires_at


def lookup_session(conn: Any, token: str) -> tuple[dict[str, Any] | None, str | None]:
    """Return (effective user, session_id) for a live token.

    Expired sessions are deleted. A tester session with a valid active
    ``impersonate_user_id`` resolves to the target user (role checks and actor
    attribution use the target); ``is_tester`` still reflects the session
    owner. A missing/inactive/unauthorized target clears the switch.
    """
    if not token:
        return None, None
    row = conn.execute(
        """
        SELECT s.id AS session_id, s.expires_at, s.impersonate_user_id,
               u.id AS owner_id, u.email AS owner_email, u.name AS owner_name,
               u.role AS owner_role, u.person_id AS owner_person_id,
               u.active AS owner_active, u.is_tester AS owner_is_tester,
               t.id AS target_id, t.email AS target_email, t.name AS target_name,
               t.role AS target_role, t.person_id AS target_person_id,
               t.active AS target_active
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        LEFT JOIN users t ON t.id = s.impersonate_user_id
        WHERE s.token_hash = %s
        """,
        (hash_token(token),),
    ).fetchone()
    if not row:
        return None, None
    if row["expires_at"] <= datetime.now(UTC):
        conn.execute("DELETE FROM sessions WHERE id = %s", (row["session_id"],))
        return None, None
    owner = {
        "id": row["owner_id"],
        "email": row["owner_email"],
        "name": row["owner_name"],
        "role": row["owner_role"],
        "person_id": row["owner_person_id"],
        "active": row["owner_active"],
        "is_tester": bool(row["owner_is_tester"]),
    }
    owner["owner_id"] = owner["id"]
    owner["impersonating"] = None
    if not owner["active"]:
        return owner, row["session_id"]
    user = dict(owner)
    if row["impersonate_user_id"]:
        if (
            row["owner_is_tester"]
            and row["target_id"]
            and row["target_active"]
        ):
            user = {
                "id": row["target_id"],
                "email": row["target_email"],
                "name": row["target_name"],
                "role": row["target_role"],
                "person_id": row["target_person_id"],
                "active": True,
                "is_tester": bool(row["owner_is_tester"]),
                "owner_id": owner["id"],
                "impersonating": {
                    "id": row["target_id"],
                    "name": row["target_name"],
                    "email": row["target_email"],
                    "role": row["target_role"],
                },
            }
        else:
            # Target removed/deactivated (or no longer allowed): clear switch.
            conn.execute(
                "UPDATE sessions SET impersonate_user_id = NULL WHERE id = %s",
                (row["session_id"],),
            )
            user["impersonating"] = None
    return user, row["session_id"]


def delete_session_by_token(conn: Any, token: str) -> None:
    if not token:
        return
    conn.execute("DELETE FROM sessions WHERE token_hash = %s", (hash_token(token),))


def revoke_user_sessions(conn: Any, user_id: str) -> None:
    conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
