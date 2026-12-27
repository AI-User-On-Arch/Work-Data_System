#!/usr/bin/env python3
"""Seed deterministic generated demo data.

Examples::

    python scripts/seed_demo.py                       # seed if empty (today = today)
    python scripts/seed_demo.py --today 2026-12-23    # fixed date
    python scripts/seed_demo.py --reset               # wipe + regenerate
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app import db, demo  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate demo data for Work Data.")
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=None,
        help="treat this date (YYYY-MM-DD) as today for due dates (default: today)",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete existing work data and regenerate it",
    )
    args = parser.parse_args(argv)

    try:
        conn = db.connect()
    except Exception as exc:  # noqa: BLE001 - readable local CLI failure
        print(f"Cannot connect to PostgreSQL: {exc}", file=sys.stderr)
        print("Set DATABASE_URL or see docs/INSTALL.md.", file=sys.stderr)
        return 1
    try:
        db.apply_migrations(conn)
        summary = demo.seed_demo(conn, today=args.today, reset=args.reset)
    finally:
        conn.close()

    if summary.get("seeded"):
        buckets = summary["buckets"]
        print(
            f"Seeded demo data for {summary['today']}: "
            f"{summary['people']} people, {summary['types']} types, "
            f"{summary['items']} items, {summary['rules']} recurring rules "
            f"(done {buckets['done']}, overdue {buckets['overdue']}, "
            f"due today {buckets['due_today']}, next 7 days {buckets['next_7_days']}, "
            f"later {buckets['later']}, unscheduled {buckets['unscheduled']}, "
            f"cancelled {buckets['cancelled']})."
        )
    else:
        counts = summary.get("counts", {})
        print(
            "Demo data not seeded: "
            + summary.get("reason", "database already has data")
            + f" (people {counts.get('people', 0)}, types {counts.get('types', 0)}, "
            f"items {counts.get('items', 0)}). Use --reset to regenerate."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
