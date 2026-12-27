#!/usr/bin/env python3
"""Import a work-data.context v1 JSON file into context_items.

Validates the whole file before writing, then performs one idempotent upsert
transaction keyed by (source_product, kind, source_id). With ``--prune``,
context rows of each source_product present in the file whose ids are absent
from the file are deleted in the same transaction; ``--dry-run`` only reports
counts without writing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import ask, db  # noqa: E402


def _fail(message: str, code: int = 2) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import a work-data.context v1 JSON file"
    )
    parser.add_argument("--file", required=True, help="path to context JSON file")
    parser.add_argument(
        "--prune",
        action="store_true",
        help=(
            "delete context rows of source products in the file whose ids are "
            "absent from the file"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and report counts without writing",
    )
    args = parser.parse_args(argv)
    path = Path(args.file)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _fail(f"file not found: {path}")
    except (OSError, json.JSONDecodeError) as exc:
        return _fail(f"cannot read {path}: {exc}")

    conn = None
    try:
        conn = db.connect()
        db.apply_migrations(conn)
        summary = ask.import_context_document(
            conn,
            document,
            prune=args.prune,
            dry_run=args.dry_run,
        )
    except Exception as exc:  # noqa: BLE001 - concise CLI failure, no secrets
        return _fail(str(exc), 1)
    finally:
        if conn is not None:
            conn.close()
    prefix = "Dry run: would import" if args.dry_run else "Imported"
    message = (
        f"{prefix} {summary['total']} context record(s): "
        f"{summary['inserted']} inserted, {summary['updated']} updated"
    )
    if args.prune:
        verb = "would prune" if args.dry_run else "pruned"
        message += f", {summary['pruned']} {verb}"
    print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
