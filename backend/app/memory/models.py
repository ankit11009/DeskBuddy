from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, TimestampMixin


class Memory(Base, TimestampMixin):
    __tablename__ = "memories"
    __table_args__ = (
        Index(
            "uq_memory_active_key",
            "user_id",
            "category",
            "key",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        CheckConstraint("status IN ('active', 'superseded')", name="ck_memory_status"),
        CheckConstraint(
            "category IN ('learning', 'technical', 'career', 'communication', 'other')",
            name="ck_memory_category",
        ),
        CheckConstraint("source_type IN ('manual', 'agent', 'automatic')", name="ck_memory_source"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    lineage_id: Mapped[UUID] = mapped_column(default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(24))
    key: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(384))
    embedding_model: Mapped[str] = mapped_column(String(255))
    embedding_revision: Mapped[str] = mapped_column(String(40))
    source_conversation_id: Mapped[UUID | None]
    source_message_id: Mapped[UUID | None]
    source_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active")
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemoryTombstone(Base):
    __tablename__ = "memory_tombstones"
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
