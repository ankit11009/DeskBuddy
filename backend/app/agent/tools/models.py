from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, TimestampMixin


class ToolExecution(Base, TimestampMixin):
    __tablename__ = "agent_tool_executions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "user_id"],
            ["chat_runs.id", "chat_runs.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("run_id", "idempotency_key", name="uq_tool_execution_idempotency"),
        Index("ix_tool_execution_run_created", "run_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID]
    run_id: Mapped[UUID]
    call_id: Mapped[str] = mapped_column(String(96))
    name: Mapped[str] = mapped_column(String(48))
    idempotency_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    safe_result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    duration_ms: Mapped[int]
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
