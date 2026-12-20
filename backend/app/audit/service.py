from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditLog


def record(
    db: AsyncSession,
    user: UUID,
    event: str,
    *,
    request_id: str | None = None,
    run_id: UUID | None = None,
    approval_id: UUID | None = None,
    execution_id: UUID | None = None,
    integration_id: UUID | None = None,
    code: str | None = None,
    duration_ms: int | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user,
            event=event,
            request_id=request_id,
            run_id=run_id,
            approval_id=approval_id,
            execution_id=execution_id,
            integration_id=integration_id,
            code=code,
            duration_ms=duration_ms,
        )
    )
