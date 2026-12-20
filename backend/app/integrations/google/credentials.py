import asyncio
import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.audit.service import record
from app.core.config import Settings
from app.db.models import User
from app.integrations.crypto import Vault
from app.integrations.google.client import TOKEN_URL, GoogleFailure, GoogleHTTP
from app.integrations.google.scopes import Capability, capabilities
from app.integrations.models import Integration
from app.rag.errors import ChatError
from app.rag.repository import bound_sql


@dataclass(frozen=True)
class Access:
    integration_id: UUID
    epoch: int
    email: str
    scopes: list[str]
    token: str = field(repr=False)


def token_fields(packet: dict[str, object]) -> tuple[str, str | None, datetime]:
    access, refresh, expires = (
        packet.get("access_token"),
        packet.get("refresh_token"),
        packet.get("expires_in"),
    )
    if (
        not isinstance(access, str)
        or not 1 <= len(access) <= 8192
        or any(ord(char) < 33 or ord(char) > 126 for char in access)
        or not isinstance(expires, int)
        or isinstance(expires, bool)
        or not 1 <= expires <= 86400
        or (refresh is not None and (not isinstance(refresh, str) or not 1 <= len(refresh) <= 8192))
    ):
        raise GoogleFailure("google_credentials_invalid")
    return access, refresh, datetime.now(UTC) + timedelta(seconds=expires)


async def owned(
    db: AsyncSession, user: UUID, integration: UUID, *, lock: bool = False
) -> Integration:
    query = select(Integration).where(Integration.id == integration, Integration.user_id == user)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ChatError("integration_not_found", 404)
    return row


def check(row: Integration, epoch: int | None, required: tuple[Capability, ...]) -> None:
    if row.status != "active" or not row.credentials or (epoch is not None and row.epoch != epoch):
        raise ChatError("google_reconnect_required", 409)
    if not set(required).issubset(capabilities(row.scopes)):
        raise ChatError("google_scope_missing", 403)


class Credentials:
    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        vault: Vault,
        http: GoogleHTTP,
    ) -> None:
        self.settings, self.sessions, self.vault, self.http = settings, sessions, vault, http

    def secret(self) -> str:
        value = self.settings.google_client_secret
        if value is None:
            raise ChatError("google_not_configured")
        return value.get_secret_value()

    async def invalidate_access(self, user: UUID, access: Access) -> None:
        async with self.sessions.begin() as db:
            await bound_sql(db, self.settings)
            row = await owned(db, user, access.integration_id, lock=True)
            if row.status == "active" and row.epoch == access.epoch and row.credentials:
                packet = self.vault.open(row.credentials, str(row.id))
                token = str(packet.get("access", "")).encode()
                if hmac.compare_digest(token, access.token.encode()):
                    row.token_expires = datetime.now(UTC)

    async def read[T](
        self,
        user: UUID,
        integration: UUID,
        scopes: tuple[Capability, ...],
        epoch: int,
        operation: Callable[[Access], Awaitable[T]],
    ) -> T:
        access = await self.access(user, integration, scopes, epoch=epoch)
        try:
            return await operation(access)
        except GoogleFailure as exc:
            if exc.remote_status != 401:
                raise
            await self.invalidate_access(user, access)
        renewed = await self.access(user, integration, scopes, epoch=epoch)
        try:
            return await operation(renewed)
        except GoogleFailure as exc:
            if exc.remote_status == 401:
                await self.invalidate_access(user, renewed)
            raise

    async def access(
        self,
        user: UUID,
        integration: UUID,
        required: tuple[Capability, ...],
        *,
        epoch: int | None = None,
    ) -> Access:
        if not self.settings.google_integration_enabled:
            raise ChatError("google_not_configured")
        stop = asyncio.get_running_loop().time() + self.settings.google_api_timeout_seconds + 1
        while True:
            claim = uuid4()
            now = datetime.now(UTC)
            async with self.sessions.begin() as db:
                await bound_sql(db, self.settings)
                verified = await db.scalar(
                    select(User.email_verified_at).where(User.id == user, User.is_active)
                )
                if verified is None:
                    raise ChatError("email_verification_required", 403)
                row = await owned(db, user, integration, lock=True)
                check(row, epoch, required)
                packet = self.vault.open(row.credentials or "", str(row.id))
                if row.token_expires and row.token_expires > now + timedelta(seconds=30):
                    return Access(row.id, row.epoch, row.email, row.scopes, str(packet["access"]))
                if not row.refresh_until or row.refresh_until <= now:
                    break_revision = row.epoch
                    row.refresh_claim = claim
                    row.refresh_until = now + timedelta(
                        seconds=2 * self.settings.google_api_timeout_seconds + 5
                    )
                    break_loop = True
                else:
                    break_loop = False
            if break_loop:
                break
            if asyncio.get_running_loop().time() >= stop:
                raise ChatError("google_refresh_busy", 503)
            await asyncio.sleep(0.1)

        failure: ChatError | None = None
        refreshed: tuple[str, str | None, datetime] | None = None
        result: dict[str, Any] = {}
        try:
            if not packet.get("refresh"):
                raise GoogleFailure("google_invalid_grant")
            result = await self.http.request(
                "POST",
                TOKEN_URL,
                form={
                    "grant_type": "refresh_token",
                    "refresh_token": str(packet["refresh"]),
                    "client_id": self.settings.google_client_id,
                    "client_secret": self.secret(),
                },
            )
            refreshed = token_fields(result)
        except ChatError as exc:
            failure = exc

        async with self.sessions.begin() as db:
            await bound_sql(db, self.settings)
            row = await owned(db, user, integration, lock=True)
            if row.refresh_claim != claim or row.epoch != break_revision or row.status != "active":
                raise ChatError("google_reconnect_required", 409)
            row.refresh_claim = row.refresh_until = None
            if refreshed:
                access, refresh, expires = refreshed
                row.credentials = self.vault.seal(
                    {"access": access, "refresh": refresh or packet.get("refresh")}, str(row.id)
                )
                row.token_expires = expires
                if isinstance(result.get("scope"), str):
                    row.scopes = sorted(set(result["scope"].split()))
            elif failure and failure.code == "google_invalid_grant":
                row.status, row.credentials, row.token_expires = "reconnect_required", None, None
            record(
                db,
                user,
                "google_refresh",
                integration_id=integration,
                code=failure.code if failure else None,
            )
        if failure:
            raise failure
        check(row, epoch, required)
        return Access(row.id, row.epoch, row.email, row.scopes, access)
