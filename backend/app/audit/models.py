from uuid import UUID, uuid4

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, TimestampMixin


class AuditLog(Base, TimestampMixin):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_owner_created", "user_id", "created_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(48))
    request_id: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[UUID | None]
    approval_id: Mapped[UUID | None]
    execution_id: Mapped[UUID | None]
    integration_id: Mapped[UUID | None]
    code: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int | None]
