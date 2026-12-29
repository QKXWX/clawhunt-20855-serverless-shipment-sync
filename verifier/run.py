"""Run the independent verifier against one target implementation.

Usage (from the repository root)::

    python verifier/run.py --target workspace
    python verifier/run.py --target solution
    python verifier/run.py --target verifier/alt_solution

Exit codes: 0 = all verifier tests passed, 1 = at least one test failed,
2 = the target directory does not contain ``shipment_sync/handler.py``.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

VERIFIER_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFIER_DIR.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        required=True,
        help="directory containing shipment_sync/handler.py",
    )
    args = parser.parse_args(argv)

    target = Path(args.target)
    if not target.is_absolute():
        target = REPO_ROOT / target
    target = target.resolve()
    handler_path = target / "shipment_sync" / "handler.py"
    if not handler_path.is_file():
        print(
            "verifier: target does not contain shipment_sync/handler.py: "
            f"{target}",
            file=sys.stderr,
        )
        return 2

    env = os.environ.copy()
    env["SHIPMENT_SYNC_TARGET_ROOT"] = str(target)
    env["PYTHONUTF8"] = "1"
    command = [
        sys.executable,
        "-m",
        "unittest",
        "discover",
        "-s",
        str(VERIFIER_DIR),
        "-t",
        str(VERIFIER_DIR),
        "-p",
        "test_verifier.py",
        "-v",
    ]
    print(f"[verifier] target: {target}")
    print(f"[verifier] python: {sys.executable}")
    print(f"[verifier] command: {' '.join(command)}", flush=True)

    completed = subprocess.run(command, cwd=str(VERIFIER_DIR), env=env)
    return 0 if completed.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
