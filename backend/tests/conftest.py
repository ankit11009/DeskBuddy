import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

os.environ.setdefault("JWT_SECRET", "test-only-secret-value-with-at-least-thirty-two-characters")


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run the PostgreSQL and pgvector integration suite")
    parsed = make_url(url)
    assert parsed.database and parsed.database.endswith("_test"), "Use a dedicated *_test database"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "DATABASE_URL": url},
    )
    return url
