"""PostgreSQL connection and migration runner.

Configuration comes from ``DATABASE_URL`` (or an explicit argument). Migrations
live in ``migrations/`` as ``NNNN_name.sql`` files and are applied in filename
order, exactly once, each in its own committed transaction.

Connections use autocommit; multi-statement work must use ``conn.transaction()``
so nothing is left open (an open transaction holds locks and breaks other
processes).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - exercised only without dependencies installed
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = ROOT / "migrations"
DEFAULT_DATABASE_URL = "postgresql://work:work@localhost:5433/work_data"

CONNECT_TIMEOUT_S = int(os.environ.get("DB_CONNECT_TIMEOUT_S", "5"))
LOCK_TIMEOUT_MS = int(os.environ.get("DB_LOCK_TIMEOUT_MS", "5000"))
STATEMENT_TIMEOUT_MS = int(os.environ.get("DB_STATEMENT_TIMEOUT_MS", "30000"))
IDLE_TX_TIMEOUT_MS = int(os.environ.get("DB_IDLE_TX_TIMEOUT_MS", "15000"))

# Serializes migrations across processes without leaving a row lock behind.
MIGRATION_LOCK_KEY = 1739284106


def database_url(url: str | None = None) -> str:
    return url or os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL


def connect(url: str | None = None) -> Any:
    """Open a PostgreSQL connection with short timeouts. Raises if psycopg is missing."""
    if psycopg is None:
        raise RuntimeError("psycopg is not installed; run 'make setup'")
    conn = psycopg.connect(
        database_url(url),
        row_factory=dict_row,
        autocommit=True,
        connect_timeout=CONNECT_TIMEOUT_S,
    )
    for setting, value in (
        ("lock_timeout", f"{LOCK_TIMEOUT_MS}ms"),
        ("statement_timeout", f"{STATEMENT_TIMEOUT_MS}ms"),
        ("idle_in_transaction_session_timeout", f"{IDLE_TX_TIMEOUT_MS}ms"),
    ):
        conn.execute("SELECT set_config(%s, %s, false)", (setting, value))
    return conn


def apply_migrations(conn: Any, migrations_dir: str | Path | None = None) -> list[str]:
    """Apply pending migrations and return the versions that ran."""
    directory = Path(migrations_dir or MIGRATIONS_DIR)
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version    TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        applied = {
            row["version"] for row in conn.execute("SELECT version FROM schema_migrations")
        }

        ran: list[str] = []
        for migration in sorted(directory.glob("*.sql")):
            version = migration.stem
            if version in applied:
                continue
            sql = migration.read_text(encoding="utf-8")
            with conn.transaction():
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
            ran.append(version)
        return ran
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
