#!/usr/bin/env python3
"""Build daily notifications/digest and run overdue escalations.

Cron-style entrypoint: ``make digest [ARGS="--today 2026-12-23"]``.
Idempotent per day; outbound email/webhook stay disabled unless configured.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import db, notifications  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build Work Data notifications and escalations"
    )
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=None,
        help="treat this date (YYYY-MM-DD) as today (default: today)",
    )
    args = parser.parse_args(argv)
    conn = None
    try:
        conn = db.connect()
        db.apply_migrations(conn)
        summary = notifications.run_digest(conn, today=args.today)
    except Exception as exc:  # noqa: BLE001 - concise CLI failure, no secrets
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    print(
        "Digest {today}: created={created} escalations={escalations} "
        "webhook_sent={webhook_sent} emails_sent={emails_sent}".format(
            **summary
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
