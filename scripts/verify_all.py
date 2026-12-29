"""Run the four expected verification outcomes in one shot.

Usage (from anywhere)::

    python scripts/verify_all.py

Expectations:

1. workspace basic tests                      -> exit 0
2. verifier against workspace (legacy)        -> exit 1 (target-related failures)
3. verifier against solution                  -> exit 0
4. verifier against verifier/alt_solution     -> exit 0

The script prints every command, the real exit code and the captured combined
stdout/stderr. Exit code is 0 only when all four expectations hold.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHECKS = [
    (
        "workspace basic tests",
        [sys.executable, "-m", "unittest", "discover", "-s", "workspace/tests", "-t", "workspace", "-v"],
        0,
        False,
    ),
    (
        "workspace verifier (legacy expected to fail)",
        [sys.executable, "verifier/run.py", "--target", "workspace"],
        1,
        True,
    ),
    (
        "solution verifier",
        [sys.executable, "verifier/run.py", "--target", "solution"],
        0,
        False,
    ),
    (
        "alt_solution verifier",
        [sys.executable, "verifier/run.py", "--target", "verifier/alt_solution"],
        0,
        False,
    ),
]


def _display_command(command: list[str]) -> str:
    return " ".join(f'"{part}"' if " " in part else part for part in command)


def _test_count(output: str) -> str:
    match = re.search(r"Ran (\d+) tests?", output)
    return match.group(1) if match else "?"


def main() -> int:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    summaries: list[tuple[str, bool, int, int, str]] = []

    for index, (name, command, expected, reject_import_error) in enumerate(CHECKS, start=1):
        print(f"=== [{index}/{len(CHECKS)}] {name} ===")
        print(f"command: {_display_command(command)}")
        print(f"expected exit code: {expected}")
        completed = subprocess.run(
            command,
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        output = completed.stdout or ""
        print(f"actual exit code: {completed.returncode}")
        passed = completed.returncode == expected
        reason = ""
        if passed and reject_import_error and (
            "ImportError" in output or "ModuleNotFoundError" in output
        ):
            passed = False
            reason = " (unexpected import error in workspace failure output)"
        print(f"result: {'PASS' if passed else 'FAIL'}{reason}")
        print("--- captured stdout+stderr ---")
        print(output.rstrip("\n"))
        print("--- end of output ---")
        print()
        summaries.append((name, passed, completed.returncode, expected, _test_count(output)))

    print("=== summary ===")
    for name, passed, actual, expected, tests in summaries:
        print(
            f"{'PASS' if passed else 'FAIL'} | tests={tests} | exit={actual} "
            f"(expected {expected}) | {name}"
        )
    all_passed = all(item[1] for item in summaries)
    print(f"overall: {'PASS' if all_passed else 'FAIL'} ({sum(1 for item in summaries if item[1])}/{len(summaries)})")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
