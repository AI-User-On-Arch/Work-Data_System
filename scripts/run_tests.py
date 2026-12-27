#!/usr/bin/env python3
"""Run the test suite with the standard library unittest runner.

Tests live under ``tests/`` and are discovered when that directory exists.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    tests_dir = ROOT / "tests"
    if not tests_dir.is_dir():
        print("No tests built yet (tests/ does not exist).")
        return 0
    suite = unittest.defaultTestLoader.discover(
        str(tests_dir), top_level_dir=str(ROOT)
    )
    if suite.countTestCases() == 0:
        print("No tests built yet (tests/ is empty).")
        return 0
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
