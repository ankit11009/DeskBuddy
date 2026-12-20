from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import current_user
from app.conversations import repository, service
from app.conversations.schemas import (
    ConversationCreate,
    ConversationRead,
    ConversationUpdate,
    MessageRead,
)
from app.db.models import Conversation, User
from app.db.session import get_db
from app.documents.models import Document, DocumentStatus

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("", response_model=ConversationRead, status_code=201)
async def create(
    data: ConversationCreate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Conversation:
    item = Conversation(user_id=user.id, title=data.title.strip())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("", response_model=list[ConversationRead])
async def list_items(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Conversation]:
    return await repository.list_owned(db, user.id, limit, offset)


@router.get("/{conversation_id}", response_model=ConversationRead)
async def get_item(
    conversation_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Conversation:
    return await service.require_owned(db, conversation_id, user.id)


@router.patch("/{conversation_id}", response_model=ConversationRead)
async def update_item(
    conversation_id: UUID,
    data: ConversationUpdate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Conversation:
    item = await service.require_owned(db, conversation_id, user.id)
    item.title = data.title.strip()
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/{conversation_id}", status_code=204)
async def delete_item(
    conversation_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    item = await service.require_owned(db, conversation_id, user.id)
    await db.delete(item)
    await db.commit()


@router.get("/{conversation_id}/messages", response_model=list[MessageRead])
async def messages(
    conversation_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    newest: bool = False,
) -> list[MessageRead]:
    await service.require_owned(db, conversation_id, user.id)
    messages = [
        MessageRead.model_validate(item)
        for item in await repository.list_messages(
            db, conversation_id, limit, offset, newest=newest
        )
    ]
    source_docs = {source.document_id for message in messages for source in message.sources or []}
    if source_docs:
        live = set(
            await db.scalars(
                select(Document.id).where(
                    Document.id.in_(source_docs),
                    Document.user_id == user.id,
                    Document.status == DocumentStatus.ready,
                )
            )
        )
        for message in messages:
            if message.sources:
                message.sources = [
                    source for source in message.sources if source.document_id in live
                ]
    return messages
