import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.repository import find_session_for_update, find_user_by_email, revoke_family
from app.auth.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.core.config import Settings
from app.db.models import EmailVerification, RefreshSession, User, UserPreference
from app.rag.errors import ChatError


async def create_account(db: AsyncSession, email: str, name: str, password_hash: str) -> User:
    user = await db.scalar(
        insert(User)
        .values(email=email, full_name=name, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User)
    )
    if user is None:
        raise ChatError("email_already_registered", 409)
    db.add(UserPreference(user_id=user.id, timezone="UTC"))
    return user


async def register(db: AsyncSession, email: str, name: str, password: str) -> None:
    email = email.strip().lower()
    password_hash = await asyncio.to_thread(hash_password, password)
    async with db.begin():
        await db.execute(
            delete(EmailVerification).where(
                EmailVerification.email == email, EmailVerification.user_id.is_(None)
            )
        )
        await create_account(db, email, name, password_hash)


async def recover_pending_signup(db: AsyncSession, email: str, password: str) -> User:
    pending = await db.get(EmailVerification, email)
    password_hash = (
        pending.registration_password_hash if pending and pending.user_id is None else None
    )
    if password_hash is None or not await asyncio.to_thread(
        verify_password, password_hash, password
    ):
        raise HTTPException(401, "Invalid credentials")

    # Lock the legacy record after checking the password and confirm it has not changed.
    pending = await db.scalar(
        select(EmailVerification)
        .where(EmailVerification.email == email)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        pending is None
        or pending.user_id is not None
        or not pending.registration_name
        or pending.registration_password_hash != password_hash
    ):
        raise HTTPException(401, "Invalid credentials")
    user = await create_account(db, email, pending.registration_name, password_hash)
    await db.delete(pending)
    return user


async def issue_session(
    db: AsyncSession, user: User, settings: Settings, family_id: UUID | None = None
) -> tuple[str, str]:
    refresh = new_refresh_token()
    db.add(
        RefreshSession(
            user_id=user.id,
            token_hash=hash_refresh_token(refresh),
            family_id=family_id or uuid4(),
            expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
        )
    )
    await db.commit()
    return create_access_token(user.id, settings), refresh


async def login(db: AsyncSession, email: str, password: str, settings: Settings) -> tuple[str, str]:
    normalized = email.strip().lower()
    user = await find_user_by_email(db, normalized)
    if user is None:
        user = await recover_pending_signup(db, normalized, password)
    elif not user.is_active or not await asyncio.to_thread(
        verify_password, user.password_hash, password
    ):
        raise HTTPException(401, "Invalid credentials")
    return await issue_session(db, user, settings)


async def rotate(db: AsyncSession, token: str, settings: Settings) -> tuple[str, str]:
    session = await find_session_for_update(db, hash_refresh_token(token))
    if session is None:
        raise HTTPException(401, "Invalid credentials")
    if session.revoked_at is not None:
        await revoke_family(db, session.family_id)
        await db.commit()
        raise HTTPException(401, "Invalid credentials")
    if session.expires_at <= datetime.now(UTC):
        raise HTTPException(401, "Invalid credentials")
    user = await db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Invalid credentials")
    session.revoked_at = datetime.now(UTC)
    return await issue_session(db, user, settings, session.family_id)


async def logout(db: AsyncSession, token: str) -> None:
    session = await find_session_for_update(db, hash_refresh_token(token))
    if session is not None:
        await revoke_family(db, session.family_id)
        await db.commit()
