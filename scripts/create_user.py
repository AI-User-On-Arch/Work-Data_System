#!/usr/bin/env python3
"""Create or reset a local Work Data user from the command line.

Uses ``DATABASE_URL`` (same default as the app). A generated password is
printed once and only its scrypt hash is stored; nothing is logged.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import auth, db  # noqa: E402
from backend.app.ids import new_id  # noqa: E402


def _fail(message: str, code: int = 2) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create or reset a Work Data user")
    parser.add_argument("--email", required=True, help="login email")
    parser.add_argument("--name", help="display name (required when creating)")
    parser.add_argument("--role", default="member", choices=auth.ROLES)
    parser.add_argument("--person", help="link to a people.id row")
    parser.add_argument(
        "--password",
        help="explicit password (else WD_PASSWORD, else generated)",
    )
    parser.add_argument(
        "--tester",
        action="store_true",
        help="mark the account as a tester (may switch into other accounts)",
    )
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="set a new generated password and revoke the user's sessions",
    )
    return parser


def _reset_password(conn, email: str) -> int:
    row = conn.execute(
        "SELECT id FROM users WHERE email = %s", (email,)
    ).fetchone()
    if not row:
        return _fail(f"no user with email {email}", 1)
    password = auth.generate_password()
    password_hash = auth.hash_password(password)
    with conn.transaction():
        conn.execute(
            "UPDATE users SET password_hash = %s, updated_at = now() WHERE id = %s",
            (password_hash, row["id"]),
        )
        auth.revoke_user_sessions(conn, row["id"])
    print(f"Password reset for {email}")
    print(f"Generated password (shown once): {password}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        email = auth.normalize_email(args.email)
    except auth.AuthError as exc:
        return _fail(str(exc))

    conn = db.connect()
    try:
        db.apply_migrations(conn)
        if args.reset_password:
            return _reset_password(conn, email)

        if not args.name:
            return _fail("--name is required when creating a user")
        try:
            name = auth.validate_name(args.name)
            role = auth.validate_role(args.role)
        except auth.AuthError as exc:
            return _fail(str(exc))

        person_id = args.person or None
        if person_id:
            if not conn.execute(
                "SELECT id FROM people WHERE id = %s", (person_id,)
            ).fetchone():
                return _fail(f"unknown person: {person_id}", 1)

        source = args.password
        if source is None:
            source = os.environ.get("WD_PASSWORD") or None
        generated = source is None
        password = source or auth.generate_password()
        try:
            auth.validate_password(password)
        except auth.AuthError as exc:
            return _fail(str(exc))
        password_hash = auth.hash_password(password)

        if conn.execute(
            "SELECT id FROM users WHERE email = %s", (email,)
        ).fetchone():
            return _fail(f"user already exists: {email}", 1)

        with conn.transaction():
            conn.execute(
                """
                INSERT INTO users
                    (id, email, name, password_hash, role, active, person_id,
                     is_tester)
                VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
                """,
                (
                    new_id("usr"),
                    email,
                    name,
                    password_hash,
                    role,
                    person_id,
                    bool(args.tester),
                ),
            )
    except Exception as exc:  # noqa: BLE001 - concise CLI failure, no secrets
        return _fail(str(exc), 1)
    finally:
        conn.close()

    print(f"User created: {email} ({role})")
    if generated:
        print(f"Generated password (shown once): {password}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
