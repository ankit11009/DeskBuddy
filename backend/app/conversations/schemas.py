from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.rag.schemas import Source


class ConversationCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ConversationUpdate(ConversationCreate):
    pass


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    role: str
    content: str
    created_at: datetime
    chat_mode: str | None = None
    sources: list[Source] | None = None
