"""Test setup. The app reads its settings when it is imported, so they are set here first.

The tests need a PostgreSQL database they may write to, in TEST_DATABASE_URL. A throwaway one:

    docker run -d --rm --name varsis-test-db -e POSTGRES_PASSWORD=varsis -p 127.0.0.1:55432:5432 postgres:17
    TEST_DATABASE_URL=postgresql+asyncpg://postgres:varsis@localhost:55432/postgres uv run pytest
"""

import os
import secrets
import tempfile
from pathlib import Path

import pytest

if not os.environ.get("TEST_DATABASE_URL"):
    pytest.exit("Set TEST_DATABASE_URL to a PostgreSQL database the tests may write to (see tests/conftest.py)", 4)

TMP = Path(tempfile.mkdtemp(prefix="varsis-test-"))
SECURITY_LOG = TMP / "security.log"
ADMIN = f"admin-{secrets.token_hex(4)}@example.com"  # new each run: the database isn't emptied
os.environ.update(
    DATABASE_URL=os.environ["TEST_DATABASE_URL"],
    SECRET_KEY=secrets.token_hex(32),
    APP_URL="http://localhost:8080",
    ADMIN_EMAILS=ADMIN,
    MUSIC_DIR=str(TMP / "music"),
    COVERS_DIR=str(TMP / "covers"),
    SECURITY_LOG_FILE=str(SECURITY_LOG),
    SMTP_USER="",
    SMTP_TLS="false",
)


@pytest.fixture(scope="session")
def mails():
    """Every email the app sends during the tests, in order (nothing is really sent)."""
    return []


@pytest.fixture(scope="session")
def client(mails):
    """A test client of the app, with its startup and shutdown run. Emails go to `mails` instead of SMTP."""
    import aiosmtplib
    from fastapi.testclient import TestClient

    from app.main import app

    async def send(message, **_):
        mails.append(message)

    patch = pytest.MonkeyPatch()
    patch.setattr(aiosmtplib, "send", send)
    with TestClient(app) as test_client:
        yield test_client
    patch.undo()
