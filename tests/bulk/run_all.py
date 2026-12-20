"""Run every bulk test module and print a case count.

Usage:  cd /Users/elchanan/Downloads/rc && ~/.miri-venv/bin/python tests/bulk/run_all.py

A "case" is one unittest subTest (each table row). Plain test methods without subTests count as one case each.
"""

from __future__ import annotations

import shutil
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _env  # noqa: E402,F401  (safety guard first)

MODULES = [
    "test_router",
    "test_policy",
    "test_live_parse",
    "test_agent_helpers",
    "test_settings",
    "test_harness_recorder",
]


class CountingResult(unittest.TestResult):
    def __init__(self) -> None:
        super().__init__()
        self.passed = 0
        self.failed = 0
        self.subtest_ids: set[str] = set()
        self.failure_lines: list[str] = []

    def addSubTest(self, test, subtest, err):  # noqa: N802
        self.subtest_ids.add(test.id())
        if err is None:
            self.passed += 1
        else:
            self.failed += 1
            params = subtest._subDescription()
            self.failure_lines.append(f"{test.id()} [{params}] -> {str(err[1])[:300]}")
        super().addSubTest(test, subtest, err)

    def addSuccess(self, test):  # noqa: N802
        super().addSuccess(test)
        if test.id() not in self.subtest_ids:
            self.passed += 1

    def addError(self, test, err):  # noqa: N802
        super().addError(test, err)
        if test.id() not in self.subtest_ids:
            self.failed += 1
        self.failure_lines.append(f"{test.id()} -> ERROR {err[0].__name__}: {str(err[1])[:300]}")

    def addFailure(self, test, err):  # noqa: N802
        super().addFailure(test, err)
        if test.id() not in self.subtest_ids:
            self.failed += 1
        self.failure_lines.append(f"{test.id()} -> FAIL {str(err[1])[:300]}")


def main() -> int:
    t0 = time.time()
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name in MODULES:
        suite.addTests(loader.loadTestsFromName(name))
    result = CountingResult()
    suite.run(result)
    elapsed = time.time() - t0

    total = result.passed + result.failed
    print("\n" + "=" * 72)
    for line in result.failure_lines:
        print("FAILED:", line)
    print("-" * 72)
    print(f"TOTAL CASES: {total}  PASSED: {result.passed}  FAILED: {result.failed}  "
          f"(subtests + plain tests; {len(result.errors)} errors, {len(result.failures)} failures recorded; {elapsed:.1f}s)")
    print(f"tool calls stubbed (should be 0 unless a test explicitly expects one): {len(_env.TOOL_CALLS)}")
    shutil.rmtree(HERE / "_miri_home", ignore_errors=True)
    shutil.rmtree(HERE / "_settings_tmp", ignore_errors=True)
    shutil.rmtree(HERE / "__pycache__", ignore_errors=True)
    return 0 if result.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
