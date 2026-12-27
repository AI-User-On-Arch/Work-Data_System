#!/usr/bin/env python3
"""Write the ``work-data.events`` v1 export document from the database.

Read-only: uses ``DATABASE_URL`` (same default as the app), never contacts
another service, and writes the same document as ``GET /api/export/events``.
Re-running with the same ``--since-seq`` is idempotent.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import db, work  # noqa: E402
from backend.app.config import load_config  # noqa: E402

DEFAULT_OUT = Path("data/exports/events.json")


def _fail(message: str, code: int = 2) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export Work Data item events as a work-data.events v1 JSON document"
    )
    parser.add_argument(
        "--since-seq",
        type=int,
        default=0,
        help="only export events with seq greater than this (default 0)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=work.EXPORT_DEFAULT_LIMIT,
        help=f"maximum events in this document (1..{work.EXPORT_MAX_LIMIT})",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help=f"output file path (default {DEFAULT_OUT})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.since_seq < 0:
        return _fail("--since-seq must be a non-negative integer")
    if not 1 <= args.limit <= work.EXPORT_MAX_LIMIT:
        return _fail(f"--limit must be between 1 and {work.EXPORT_MAX_LIMIT}")

    out = Path(args.out)
    if not out.is_absolute():
        out = Path.cwd() / out

    try:
        config = load_config()
    except Exception as exc:  # noqa: BLE001 - concise CLI failure, no secrets
        return _fail(str(exc))

    conn = None
    try:
        conn = db.connect()
        document = work.export_events(
            conn, config, since_seq=args.since_seq, limit=args.limit
        )
    except Exception as exc:  # noqa: BLE001 - concise CLI failure, no secrets
        return _fail(str(exc), 1)
    finally:
        if conn is not None:
            conn.close()

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as exc:
        return _fail(f"cannot write {out}: {exc}", 1)

    print(
        f"Wrote {len(document['events'])} event(s) to {out} "
        f"(last_seq={document['last_seq']}, has_more={document['has_more']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
