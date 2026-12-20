import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.security import hash_password
from app.core.config import Settings
from app.db.models import EmailVerification, User
from app.db.session import create_engine, create_session_factory
from app.main import create_app

AUTH = "/api/v1/auth"


@dataclass
class MailSession:
    api: AsyncClient
    db: async_sessionmaker[AsyncSession]
    credentials: dict[str, str]
    codes: list[str]


@pytest.fixture
async def mail_session(database_url: str) -> AsyncIterator[MailSession]:
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        google_integration_enabled=True,
        google_client_id="synthetic-client",
        google_client_secret="synthetic-client-secret",
        integration_encryption_key=Fernet.generate_key().decode(),
    )
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    credentials = {"email": f"otp-{uuid4().hex}@example.com", "password": "synthetic-test-pass"}
    codes: list[str] = []

    async def receive(email: str, code: str) -> None:
        assert email == credentials["email"]
        codes.append(code)

    app = create_app(settings, email_sender=receive)
    try:
        async with app.router.lifespan_context(app):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://deskbuddy.test"
            ) as client:
                yield MailSession(client, sessions, credentials, codes)
    finally:
        async with sessions.begin() as db:
            await db.execute(
                delete(EmailVerification).where(EmailVerification.email == credentials["email"])
            )
            await db.execute(delete(User).where(User.email == credentials["email"]))
        await engine.dispose()


async def login(fixture: MailSession) -> dict[str, str]:
    response = await fixture.api.post(AUTH + "/login", json=fixture.credentials)
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["access_token"]}


async def signup(fixture: MailSession) -> dict[str, str]:
    response = await fixture.api.post(
        AUTH + "/register", json={**fixture.credentials, "full_name": "Synthetic name"}
    )
    assert response.status_code == 201
    assert fixture.codes == []
    return await login(fixture)


async def test_signup_and_session_work_without_otp_and_google_connect_requires_it(
    mail_session: MailSession,
) -> None:
    fixture = mail_session
    headers = await signup(fixture)
    profile = await fixture.api.get("/api/v1/users/me", headers=headers)
    assert profile.status_code == 200
    refresh = await fixture.api.post(AUTH + "/refresh", headers={"Origin": "http://localhost:3000"})
    assert refresh.status_code == 200

    connect = "/api/v1/integrations/google/connect"
    capabilities = {"capabilities": ["gmail_read"]}
    blocked = await fixture.api.post(connect, headers=headers, json=capabilities)
    assert blocked.json()["error"]["code"] == "email_verification_required"
    assert (await fixture.api.post(AUTH + "/verification/resend")).status_code == 401
    sent = await fixture.api.post(AUTH + "/verification/resend", headers=headers)
    assert sent.status_code == 202
    assert sent.json() == {"delivery": "email"}
    payload = {"code": fixture.codes[0]}
    assert (await fixture.api.post(AUTH + "/verification/confirm", json=payload)).status_code == 401
    async with fixture.db() as db:
        row = await db.get(EmailVerification, fixture.credentials["email"])
        assert (
            row and row.code_digest != payload["code"] and str(row.user_id) == profile.json()["id"]
        )

    one, two = await asyncio.gather(
        fixture.api.post(AUTH + "/verification/confirm", headers=headers, json=payload),
        fixture.api.post(AUTH + "/verification/confirm", headers=headers, json=payload),
    )
    assert sorted([one.status_code, two.status_code]) == [204, 409]
    assert (await fixture.api.post(connect, headers=headers, json=capabilities)).status_code == 200
    status = await fixture.api.get("/api/v1/integrations", headers=headers)
    assert status.json()["email_verification"]["verified"] is True


async def test_resend_cooldown_expiry_attempt_limit_and_replacement(
    mail_session: MailSession,
) -> None:
    fixture = mail_session
    headers = await signup(fixture)
    resend_path = AUTH + "/verification/resend"
    confirm_path = AUTH + "/verification/confirm"
    assert (await fixture.api.post(resend_path, headers=headers)).status_code == 202
    old = fixture.codes[0]
    assert (await fixture.api.post(resend_path, headers=headers)).status_code == 429
    assert len(fixture.codes) == 1
    wrong = "111111" if old != "111111" else "222222"
    for _ in range(5):
        result = await fixture.api.post(confirm_path, headers=headers, json={"code": wrong})
        assert result.json()["error"]["code"] == "verification_code_invalid"

    current = {"code": old}
    locked = await fixture.api.post(confirm_path, headers=headers, json=current)
    assert locked.json()["error"]["code"] == "verification_attempts_exhausted"
    async with fixture.db.begin() as db:
        row = await db.get(EmailVerification, fixture.credentials["email"])
        assert row
        row.issued_at = datetime.now(UTC) - timedelta(minutes=11)
    expired = await fixture.api.post(confirm_path, headers=headers, json=current)
    assert expired.json()["error"]["code"] == "verification_code_expired"
    assert (await fixture.api.post(resend_path, headers=headers)).status_code == 202
    assert fixture.codes[-1] != old
    assert (await fixture.api.post(confirm_path, headers=headers, json=current)).status_code == 400
    latest = await fixture.api.post(confirm_path, headers=headers, json={"code": fixture.codes[-1]})
    assert latest.status_code == 204


async def test_pending_signup_can_resume_without_sending_email(mail_session: MailSession) -> None:
    fixture = mail_session
    async with fixture.db.begin() as db:
        db.add(
            EmailVerification(
                email=fixture.credentials["email"],
                registration_name="Existing pending signup",
                registration_password_hash=hash_password(fixture.credentials["password"]),
                window_started_at=datetime.now(UTC),
            )
        )
    headers = await login(fixture)
    profile = await fixture.api.get("/api/v1/users/me", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["full_name"] == "Existing pending signup"
    assert fixture.codes == []
    async with fixture.db() as db:
        user = await db.get(User, UUID(profile.json()["id"]))
        assert user and user.email_verified_at is None
        assert await db.get(EmailVerification, fixture.credentials["email"]) is None
