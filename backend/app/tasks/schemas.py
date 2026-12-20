from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

Schedule = Literal["today", "upcoming", "overdue"]


class Priority(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class Status(StrEnum):
    todo = "todo"
    in_progress = "in_progress"
    done = "done"


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    priority: Priority = Priority.medium
    due_at: datetime | None = None

    @field_validator("due_at")
    @classmethod
    def aware_due_date(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Due date must include a timezone")
        return value


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    priority: Priority | None = None
    status: Status | None = None
    due_at: datetime | None = None

    @field_validator("due_at")
    @classmethod
    def aware_due_date(cls, value: datetime | None) -> datetime | None:
        return TaskCreate.aware_due_date(value)


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    description: str | None
    priority: Priority
    status: Status
    due_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
