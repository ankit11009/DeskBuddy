from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, TimestampMixin

ACTIVE = ("pending", "running")


class ChatRun(Base, TimestampMixin):
    __tablename__ = "chat_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.id", "conversations.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("conversation_id", "client_request_id", name="uq_chat_run_client_request"),
        UniqueConstraint("id", "user_id", name="uq_chat_run_id_owner"),
        Index(
            "uq_chat_run_active_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
        Index("ix_chat_runs_owner_created", "user_id", "created_at"),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled', "
            "'interrupted', 'approval_wait')",
            name="ck_chat_run_status",
        ),
        CheckConstraint(
            "mode IN ('general', 'knowledge', 'agent', 'google')", name="ck_chat_run_mode"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    client_request_id: Mapped[UUID]
    user_message_id: Mapped[UUID]
    assistant_message_id: Mapped[UUID | None]
    request_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    mode: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(150))
    strategy: Mapped[str | None] = mapped_column(String(20))
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retrieval_ms: Mapped[int | None]
    rerank_ms: Mapped[int | None]
    reranker_degraded: Mapped[bool | None]
    semantic_count: Mapped[int | None]
    keyword_count: Mapped[int | None]
    generation_ms: Mapped[int | None]
    first_token_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    estimated_cost_usd: Mapped[float | None]
    error_code: Mapped[str | None] = mapped_column(String(64))
