from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.memory.schemas import MemoryInput
from app.tasks.schemas import Priority, Status, TaskCreate, TaskUpdate


class StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SearchArgs(StrictArgs):
    query: str = Field(min_length=1, max_length=450)
    document_ids: list[UUID] = Field(default_factory=list, max_length=30)


class QueryArgs(StrictArgs):
    query: str = Field(min_length=1, max_length=450)


class TaskFilter(StrictArgs):
    limit: int = Field(default=5, ge=1, le=10)
    offset: int = Field(default=0, ge=0, le=100)
    status: Status | None = None
    priority: Priority | None = None


class CreateArgs(TaskCreate, StrictArgs):
    description: str | None = Field(default=None, max_length=1000)


class UpdateArgs(TaskUpdate, StrictArgs):
    task_id: UUID
    description: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def require_changes(self) -> "UpdateArgs":
        changes = self.model_fields_set - {"task_id"}
        if not changes or any(
            name in changes and getattr(self, name) is None
            for name in ("title", "priority", "status")
        ):
            raise ValueError("Provide valid task changes")
        return self


class AuthorizedCreate(StrictArgs):
    tool: Literal["create_task"]
    arguments: CreateArgs


class AuthorizedUpdate(StrictArgs):
    tool: Literal["update_task"]
    arguments: UpdateArgs


class AuthorizedSave(StrictArgs):
    tool: Literal["save_memory"]
    arguments: MemoryInput


type ApprovedAction = Annotated[
    AuthorizedCreate | AuthorizedUpdate | AuthorizedSave, Field(discriminator="tool")
]
