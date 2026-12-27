#!/usr/bin/env python3
"""Apply pending PostgreSQL migrations."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app import db  # noqa: E402


def main() -> int:
    try:
        conn = db.connect()
    except Exception as exc:  # noqa: BLE001 - readable failure for a local CLI
        print(f"Cannot connect to PostgreSQL: {exc}", file=sys.stderr)
        print("Set DATABASE_URL or see docs/INSTALL.md.", file=sys.stderr)
        return 1
    try:
        applied = db.apply_migrations(conn)
    finally:
        conn.close()
    if applied:
        print("Applied migrations:", ", ".join(applied))
    else:
        print("No pending migrations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
