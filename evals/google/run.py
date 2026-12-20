"""Run the M5 provider-mocked scenario suite and write its measured report."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not (make_url(args.database_url).database or "").endswith("_test"):
        parser.error("Use an isolated PostgreSQL database named *_test")
    backend = Path(__file__).resolve().parents[2] / "backend"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_google_evaluation.py"],
        cwd=backend,
        env={
            **os.environ,
            "TEST_DATABASE_URL": args.database_url,
            "DESKBUDDY_GOOGLE_EVAL_REPORT": str(args.output.resolve()),
        },
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
