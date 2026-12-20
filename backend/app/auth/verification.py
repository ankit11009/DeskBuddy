import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.mailer import CodeSender
from app.core.config import Settings
from app.db.models import EmailVerification, User
from app.rag.errors import ChatError

CODE_TTL = timedelta(minutes=10)
SEND_COOLDOWN = timedelta(minutes=1)
SEND_WINDOW = timedelta(hours=1)
MAX_SENDS = 5
MAX_ATTEMPTS = 5


def digest(settings: Settings, email: str, challenge: UUID, code: str) -> str:
    payload = f"nexus:email-verification:v1:{email}:{challenge}:{code}".encode()
    return hmac.new(settings.jwt_secret.encode(), payload, hashlib.sha256).hexdigest()


async def unverified_owner(db: AsyncSession, user_id: UUID) -> User:
    user = await db.get(User, user_id, with_for_update=True)
    if user is None or not user.is_active:
        raise ChatError("invalid_credentials", 401)
    if user.email_verified_at is not None:
        raise ChatError("email_already_verified", 409)
    return user


async def locked(db: AsyncSession, email: str) -> EmailVerification | None:
    return await db.scalar(
        select(EmailVerification).where(EmailVerification.email == email).with_for_update()
    )


async def ensure_row(db: AsyncSession, email: str) -> EmailVerification:
    await db.execute(
        insert(EmailVerification)
        .values(email=email, window_started_at=datetime.now(UTC))
        .on_conflict_do_nothing(index_elements=[EmailVerification.email])
    )
    row = await locked(db, email)
    assert row is not None
    return row


def issue(row: EmailVerification, settings: Settings) -> str:
    now = datetime.now(UTC)
    if row.issued_at and now - row.issued_at < SEND_COOLDOWN:
        raise ChatError("verification_rate_limited", 429)
    if now - row.window_started_at >= SEND_WINDOW:
        row.window_started_at = now
        row.send_count = 0
    if row.send_count >= MAX_SENDS:
        raise ChatError("verification_rate_limited", 429)
    code = f"{secrets.randbelow(1_000_000):06d}"
    if row.challenge_id and row.code_digest:
        while hmac.compare_digest(
            row.code_digest, digest(settings, row.email, row.challenge_id, code)
        ):
            code = f"{secrets.randbelow(1_000_000):06d}"
    row.challenge_id = uuid4()
    row.code_digest = digest(settings, row.email, row.challenge_id, code)
    row.issued_at = now
    row.send_count += 1
    row.failed_attempts = 0
    return code


async def resend(db: AsyncSession, user_id: UUID, settings: Settings, sender: CodeSender) -> None:
    async with db.begin():
        user = await unverified_owner(db, user_id)
        email = user.email
        row = await ensure_row(db, email)
        if row.user_id != user_id:
            row.challenge_id = None
            row.code_digest = None
            row.issued_at = None
            row.user_id = user_id
            row.registration_name = None
            row.registration_password_hash = None
        code = issue(row, settings)
    await sender(email, code)


async def verify(db: AsyncSession, user_id: UUID, code: str, settings: Settings) -> None:
    async with db.begin():
        user = await unverified_owner(db, user_id)
        row = await locked(db, user.email)
        now = datetime.now(UTC)
        if (
            row is None
            or row.user_id != user_id
            or row.challenge_id is None
            or row.code_digest is None
            or row.issued_at is None
            or row.issued_at + CODE_TTL <= now
        ):
            raise ChatError("verification_code_expired", 400)
        if row.failed_attempts >= MAX_ATTEMPTS:
            raise ChatError("verification_attempts_exhausted", 429)
        matches = hmac.compare_digest(
            row.code_digest, digest(settings, user.email, row.challenge_id, code)
        )
        if matches:
            user.email_verified_at = now
            await db.delete(row)
        else:
            row.failed_attempts += 1
    if not matches:
        raise ChatError("verification_code_invalid", 400)
