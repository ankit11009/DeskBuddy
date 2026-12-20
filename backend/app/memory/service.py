import asyncio
import hashlib
import hmac
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import UserPreference
from app.memory.models import Memory, MemoryTombstone
from app.memory.policy import validate_content
from app.memory.schemas import MemoryInput, MemoryRead, MemorySettings, MemorySettingsUpdate
from app.rag.errors import ChatError
from app.rag.local import LocalModels
from app.rag.repository import bound_sql

Embedding = tuple[list[float], str, str]


async def preferences(db: AsyncSession, user: UUID, *, lock: bool = False) -> UserPreference | None:
    query = select(UserPreference).where(UserPreference.user_id == user)
    return await db.scalar(query.with_for_update() if lock else query)


async def set_preferences(
    db: AsyncSession,
    user: UUID,
    changes: MemorySettingsUpdate,
) -> MemorySettings:
    await db.execute(
        insert(UserPreference).values(user_id=user, timezone="UTC").on_conflict_do_nothing()
    )
    row = await preferences(db, user, lock=True)
    if row is None:
        raise ChatError("memory_settings_unavailable")
    enabled = row.memory_enabled if changes.memory_enabled is None else changes.memory_enabled
    automatic = row.auto_memory if changes.auto_memory is None else changes.auto_memory
    if changes.memory_enabled is False and changes.auto_memory is None:
        automatic = False
    if automatic and not enabled:
        raise ChatError("enable_memory_first", 422)
    row.memory_enabled, row.auto_memory = enabled, automatic
    return MemorySettings(memory_enabled=enabled, auto_memory=automatic)


def fingerprint(settings: Settings, user: UUID, category: str, key: str) -> str:
    identity = f"nexus-memory-v1:{user}:{category}:{key}".encode()
    return hmac.new(settings.jwt_secret.encode(), identity, hashlib.sha256).hexdigest()


def scope(user: UUID) -> Select[Memory]:
    return select(Memory).where(Memory.user_id == user, Memory.status == "active")


async def owned(db: AsyncSession, user: UUID, memory_id: UUID) -> Memory:
    result = await db.scalar(scope(user).where(Memory.id == memory_id))
    if result is None:
        raise ChatError("memory_not_found", 404)
    return result


async def lock_live(db: AsyncSession, user: UUID, ids: set[UUID]) -> bool:
    # Match the preference-first order used by memory edits and deletion.
    enabled = await db.scalar(
        select(UserPreference.memory_enabled)
        .where(UserPreference.user_id == user)
        .with_for_update(read=True)
    )
    if not enabled:
        return False
    found = await db.scalars(
        scope(user)
        .with_only_columns(Memory.id)
        .where(Memory.id.in_(ids))
        .with_for_update(read=True)
    )
    return set(found) == ids


async def ensure_enabled(db: AsyncSession, user: UUID, *, automatic: bool = False) -> None:
    pref = await preferences(db, user, lock=True)
    if pref is None or not pref.memory_enabled or (automatic and not pref.auto_memory):
        raise ChatError("memory_disabled", 409)


async def save(
    db: AsyncSession,
    settings: Settings,
    user: UUID,
    data: MemoryInput,
    vector: Embedding,
    *,
    source: str,
    conversation: UUID | None = None,
    message: UUID | None = None,
    replace_id: UUID | None = None,
) -> Memory:
    validate_content(data)
    await ensure_enabled(db, user, automatic=source == "automatic")
    digest = fingerprint(settings, user, data.category, data.key)
    if source == "automatic":
        removed = await db.get(MemoryTombstone, (user, digest))
        if removed is not None:
            raise ChatError("memory_previously_deleted", 409)
    active = await db.scalar(
        scope(user).where(Memory.category == data.category, Memory.key == data.key)
    )
    replacing = await owned(db, user, replace_id) if replace_id else None
    if replacing is not None and active is not None and replacing.id != active.id:
        raise ChatError("memory_conflict", 409)
    existing = replacing or active
    if existing:
        if (existing.category, existing.key, existing.content.casefold()) == (
            data.category,
            data.key,
            data.content.casefold(),
        ):
            values, model, revision = vector
            if source != "automatic" and (
                existing.embedding_model,
                existing.embedding_revision,
            ) != (model, revision):
                existing.embedding = values
                existing.embedding_model = model
                existing.embedding_revision = revision
                await db.flush()
                await db.refresh(existing, ["updated_at"])
            return existing
        if replacing is None:
            raise ChatError("memory_conflict", 409)
        existing.status = "superseded"
        existing.superseded_at = datetime.now(UTC)
        await db.flush()
    # Keep an automatic extraction from recreating a key changed by the user.
    if replacing and (replacing.category, replacing.key) != (data.category, data.key):
        await tombstone(db, settings, user, replacing.category, replacing.key)
    values, model, revision = vector
    result = Memory(
        user_id=user,
        category=data.category,
        key=data.key,
        content=data.content,
        embedding=values,
        embedding_model=model,
        embedding_revision=revision,
        source_type=source,
        source_conversation_id=conversation,
        source_message_id=message,
    )
    if existing is not None:
        result.lineage_id = existing.lineage_id
    db.add(result)
    await db.flush()
    return result


async def tombstone(
    db: AsyncSession, settings: Settings, user: UUID, category: str, key: str
) -> None:
    await db.execute(
        insert(MemoryTombstone)
        .values(
            user_id=user,
            fingerprint=fingerprint(settings, user, category, key),
        )
        .on_conflict_do_nothing()
    )


async def remove(db: AsyncSession, settings: Settings, user: UUID, memory_id: UUID) -> None:
    await preferences(db, user, lock=True)
    item = await owned(db, user, memory_id)
    keys = await db.execute(
        select(Memory.category, Memory.key)
        .where(Memory.user_id == user, Memory.lineage_id == item.lineage_id)
        .distinct()
    )
    for category, key in keys:
        await tombstone(db, settings, user, category, key)
    await db.execute(
        delete(Memory).where(
            Memory.user_id == user,
            Memory.lineage_id == item.lineage_id,
        )
    )


class MemoryService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        models: LocalModels,
    ) -> None:
        self.sessions = sessions
        self.settings = settings
        self.models = models

    async def embed(self, text: str) -> Embedding:
        try:
            return await self.models.call(lambda: self.models.query_vector(text))
        except Exception as exc:
            raise ChatError("memory_embedding_unavailable") from exc

    async def live(self, user: UUID, ids: set[UUID]) -> bool:
        if not ids:
            return True
        async with self.sessions() as db:
            await bound_sql(db, self.settings)
            pref = await preferences(db, user)
            found = await db.scalars(
                scope(user).with_only_columns(Memory.id).where(Memory.id.in_(ids))
            )
            return bool(pref and pref.memory_enabled and set(found) == ids)

    async def retrieve(self, user: UUID, query: str) -> list[MemoryRead]:
        async with self.sessions() as db:
            await bound_sql(db, self.settings)
            pref = await preferences(db, user)
            if not pref or not pref.memory_enabled:
                return []
            if not await db.scalar(select(scope(user).exists())):
                return []
        values, model, revision = await self.embed(query)
        distance = Memory.embedding.cosine_distance(values)
        async with self.sessions() as db:
            await bound_sql(db, self.settings)
            rows = await db.scalars(
                scope(user)
                .join(UserPreference, UserPreference.user_id == Memory.user_id)
                .where(
                    UserPreference.memory_enabled,
                    Memory.embedding_model == model,
                    Memory.embedding_revision == revision,
                    distance <= self.settings.memory_max_cosine_distance,
                )
                .order_by(distance, Memory.id)
                .limit(self.settings.memory_top_k)
            )
            return [MemoryRead.model_validate(row) for row in rows]

    async def automatic(
        self,
        user: UUID,
        data: MemoryInput,
        conversation: UUID,
        message: UUID,
    ) -> UUID | None:
        async with self.sessions() as db:
            await bound_sql(db, self.settings)
            pref = await preferences(db, user)
            if not pref or not pref.memory_enabled or not pref.auto_memory:
                return None
        async with asyncio.timeout(min(2, self.settings.agent_tool_timeout_seconds)):
            vector = await self.embed(data.content)
            async with self.sessions.begin() as db:
                await bound_sql(db, self.settings)
                row = await save(
                    db,
                    self.settings,
                    user,
                    data,
                    vector,
                    source="automatic",
                    conversation=conversation,
                    message=message,
                )
                return row.id if row.source_message_id == message else None
