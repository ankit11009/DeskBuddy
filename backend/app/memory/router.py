from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import current_user
from app.core.request_body import json_body, read_input
from app.db.models import User
from app.db.session import get_db
from app.memory import service
from app.memory.models import Memory
from app.memory.policy import validate_content
from app.memory.schemas import (
    MemoryInput,
    MemoryRead,
    MemorySettings,
    MemorySettingsUpdate,
    MemoryUpdate,
)
from app.rag.errors import ChatError
from app.rag.repository import bound_sql

router = APIRouter(prefix="/memories", tags=["memory"])
Owner = Annotated[User, Depends(current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


def memory_service(request: Request) -> service.MemoryService:
    memory: service.MemoryService = request.app.state.memory
    return memory


MemoryAPI = Annotated[service.MemoryService, Depends(memory_service)]


@router.get("/settings")
async def settings(user: Owner, db: Database) -> MemorySettings:
    row = await service.preferences(db, user.id)
    return MemorySettings.model_validate(row) if row else MemorySettings()


@router.patch("/settings", openapi_extra=json_body(MemorySettingsUpdate))
async def change_settings(
    request: Request, user: Owner, db: Database, memory: MemoryAPI
) -> MemorySettings:
    user_id = user.id
    await db.rollback()
    values = await read_input(request, MemorySettingsUpdate, 100)
    await bound_sql(db, memory.settings)
    result = await service.set_preferences(db, user_id, values)
    await db.commit()
    return result


@router.get("")
async def list_memories(
    user: Owner,
    db: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> list[MemoryRead]:
    rows = await db.scalars(
        service.scope(user.id)
        .order_by(Memory.updated_at.desc(), Memory.id)
        .limit(limit)
        .offset(offset)
    )
    return [MemoryRead.model_validate(row) for row in rows]


@router.get("/{memory_id}")
async def read_memory(memory_id: UUID, user: Owner, db: Database) -> MemoryRead:
    return MemoryRead.model_validate(await service.owned(db, user.id, memory_id))


async def store(
    db: AsyncSession,
    memory: service.MemoryService,
    user: UUID,
    data: MemoryInput,
    replace_id: UUID | None = None,
) -> MemoryRead:
    validate_content(data)
    if replace_id:
        await service.owned(db, user, replace_id)
    pref = await service.preferences(db, user)
    if not pref or not pref.memory_enabled:
        raise ChatError("memory_disabled", 409)
    await db.rollback()
    vector = await memory.embed(data.content)
    async with db.begin():
        await bound_sql(db, memory.settings)
        row = await service.save(
            db, memory.settings, user, data, vector, source="manual", replace_id=replace_id
        )
        result = MemoryRead.model_validate(row)
    return result


@router.post("", status_code=201, openapi_extra=json_body(MemoryInput))
async def create(request: Request, user: Owner, db: Database, memory: MemoryAPI) -> MemoryRead:
    user_id = user.id
    await db.rollback()
    data = await read_input(request, MemoryInput, 360)
    return await store(db, memory, user_id, data)


@router.patch("/{memory_id}", openapi_extra=json_body(MemoryUpdate))
async def update(
    memory_id: UUID,
    request: Request,
    user: Owner,
    db: Database,
    memory: MemoryAPI,
) -> MemoryRead:
    user_id = user.id
    await db.rollback()
    data = await read_input(request, MemoryUpdate, 360)
    row = await service.owned(db, user_id, memory_id)
    fields = {"category": row.category, "key": row.key, "content": row.content}
    try:
        merged = MemoryInput.model_validate(fields | data.model_dump(exclude_unset=True))
    except ValidationError as exc:
        raise ChatError("memory_input_invalid", 422) from exc
    return await store(db, memory, user_id, merged, memory_id)


@router.delete("/{memory_id}", status_code=204)
async def delete(memory_id: UUID, user: Owner, db: Database, memory: MemoryAPI) -> None:
    await bound_sql(db, memory.settings)
    await service.remove(db, memory.settings, user.id, memory_id)
    await db.commit()
