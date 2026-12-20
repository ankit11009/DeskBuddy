import re
import unicodedata
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

Category = Literal["learning", "technical", "career", "communication", "other"]


class MemoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: Category
    key: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=3, max_length=300)

    @field_validator("key", mode="before")
    @classmethod
    def normalize_key(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        key = re.sub(r"[\s_]+", "-", unicodedata.normalize("NFKC", value).strip().lower())
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key):
            raise ValueError("Use words separated by hyphens")
        return key

    @field_validator("content", mode="before")
    @classmethod
    def normalize_content(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        normalized = " ".join(unicodedata.normalize("NFKC", value).split())
        if any(unicodedata.category(char) in ("Cc", "Cf") for char in normalized):
            raise ValueError("Memory contains invisible control characters")
        return normalized


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    category: Category
    key: str
    content: str
    source_type: str
    source_conversation_id: UUID | None
    source_message_id: UUID | None
    created_at: datetime
    updated_at: datetime


class MemorySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    memory_enabled: bool = False
    auto_memory: bool = False


class MemorySettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_enabled: StrictBool | None = None
    auto_memory: StrictBool | None = None


class MemoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Category | None = None
    key: str | None = None
    content: str | None = None
