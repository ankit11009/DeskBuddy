from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.conversations.repository import get_owned
from app.db.models import Conversation, Message


async def require_owned(db: AsyncSession, conversation_id: UUID, user_id: UUID) -> Conversation:
    conversation = await get_owned(db, conversation_id, user_id)
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    return conversation


async def persist_trusted_message(
    db: AsyncSession, conversation_id: UUID, user_id: UUID, role: str, content: str
) -> Message:
    if role not in {"user", "assistant", "system"}:
        raise ValueError("Invalid internal message role")
    await require_owned(db, conversation_id, user_id)
    message = Message(conversation_id=conversation_id, role=role, content=content)
    db.add(message)
    await db.commit()
    await db.refresh(message)
    return message
