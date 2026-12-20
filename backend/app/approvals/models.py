from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models import Base, TimestampMixin


class GoogleWorkflow(Base, TimestampMixin):
    __tablename__ = "google_workflows"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "user_id"], ["chat_runs.id", "chat_runs.user_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["integration_id", "user_id"],
            ["integrations.id", "integrations.user_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("step_count BETWEEN 1 AND 3", name="ck_google_workflow_size"),
    )
    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID]
    integration_id: Mapped[UUID]
    epoch: Mapped[int]
    step_count: Mapped[int]
    position: Mapped[int] = mapped_column(default=0)
    sealed_plan: Mapped[str | None] = mapped_column(Text)


class Approval(Base, TimestampMixin):
    __tablename__ = "approvals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "user_id"], ["chat_runs.id", "chat_runs.user_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["integration_id", "user_id"],
            ["integrations.id", "integrations.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "user_id", name="uq_approval_owner"),
        UniqueConstraint("run_id", "position", "version", name="uq_approval_revision"),
        Index("ix_approval_owner_created", "user_id", "created_at"),
        Index(
            "ix_approval_pending_expiry", "expires_at", postgresql_where=text("status = 'pending'")
        ),
        CheckConstraint(
            "status IN ('pending','approved','rejected','expired','superseded','cancelled')",
            name="ck_approval_status",
        ),
        CheckConstraint("kind IN ('email','calendar')", name="ck_approval_kind"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID]
    run_id: Mapped[UUID]
    integration_id: Mapped[UUID]
    epoch: Mapped[int]
    position: Mapped[int]
    version: Mapped[int]
    schema_version: Mapped[int] = mapped_column(default=1)
    kind: Mapped[str] = mapped_column(String(16))
    sealed_payload: Mapped[str | None] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ActionExecution(Base, TimestampMixin):
    __tablename__ = "action_executions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["approval_id", "user_id"], ["approvals.id", "approvals.user_id"], ondelete="CASCADE"
        ),
        Index("ix_execution_status_lease", "status", "lease_until"),
        CheckConstraint(
            "status IN ('executing','succeeded','failed','uncertain','cancelled')",
            name="ck_action_execution_status",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    approval_id: Mapped[UUID] = mapped_column(unique=True)
    user_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(16))
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider_id: Mapped[str | None] = mapped_column(String(128))
    error_code: Mapped[str | None] = mapped_column(String(64))
    provider_ms: Mapped[int | None]
