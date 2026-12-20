from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message


async def get_owned(db: AsyncSession, conversation_id: UUID, user_id: UUID) -> Conversation | None:
    return await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.user_id == user_id
        )
    )


async def list_owned(
    db: AsyncSession, user_id: UUID, limit: int, offset: int
) -> list[Conversation]:
    result = await db.scalars(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.created_at.desc(), Conversation.id)
        .limit(limit)
        .offset(offset)
    )
    return list(result)


async def list_messages(
    db: AsyncSession, conversation_id: UUID, limit: int, offset: int, *, newest: bool = False
) -> list[Message]:
    order = (
        (Message.created_at.desc(), Message.id.desc())
        if newest
        else (Message.created_at, Message.id)
    )
    result = await db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(*order)
        .limit(limit)
        .offset(offset)
    )
    return list(result)
