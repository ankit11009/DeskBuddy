"""Expire approval waits, fence abandoned requests, and purge encrypted M5 payloads."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.models import ActionExecution, Approval, GoogleWorkflow
from app.audit.models import AuditLog
from app.audit.service import record
from app.core.config import get_settings
from app.db.session import create_engine, create_session_factory
from app.integrations.models import OAuthState
from app.runs.models import ChatRun


async def maintain(db: AsyncSession, now: datetime) -> dict[str, int]:
    expired = list(
        await db.scalars(
            select(Approval)
            .where(Approval.status == "pending", Approval.expires_at <= now)
            .limit(500)
            .with_for_update(skip_locked=True)
        )
    )
    for approval in expired:
        approval.status, approval.decided_at = "expired", now
        await db.execute(
            update(ChatRun)
            .where(
                ChatRun.id == approval.run_id,
                ChatRun.status == "approval_wait",
            )
            .values(status="interrupted", error_code="approval_expired", completed_at=now)
        )
        record(
            db,
            approval.user_id,
            "approval_expired",
            run_id=approval.run_id,
            approval_id=approval.id,
        )

    abandoned = list(
        await db.scalars(
            select(ActionExecution)
            .where(ActionExecution.status == "executing", ActionExecution.lease_until <= now)
            .limit(500)
            .with_for_update(skip_locked=True)
        )
    )
    for row in abandoned:
        row.status, row.error_code = "uncertain", "google_outcome_unknown"
        record(
            db,
            row.user_id,
            "action_uncertain",
            approval_id=row.approval_id,
            execution_id=row.id,
            code=row.error_code,
        )
    payload_cutoff = now - timedelta(days=14)
    await db.execute(
        update(Approval)
        .where(
            Approval.expires_at < payload_cutoff,
            Approval.sealed_payload.is_not(None),
        )
        .values(sealed_payload=None)
    )
    await db.execute(
        update(GoogleWorkflow)
        .where(
            GoogleWorkflow.sealed_plan.is_not(None),
            GoogleWorkflow.run_id.in_(
                select(ChatRun.id).where(
                    ChatRun.mode == "google",
                    ChatRun.status.not_in(("pending", "running")),
                    ChatRun.deadline_at < payload_cutoff,
                )
            ),
        )
        .values(sealed_plan=None)
    )
    await db.execute(delete(OAuthState).where(OAuthState.expires_at <= now))
    await db.execute(delete(AuditLog).where(AuditLog.created_at < now - timedelta(days=90)))
    return {"expired_approvals": len(expired), "uncertain_executions": len(abandoned)}


async def main() -> None:
    engine = create_engine(get_settings())
    try:
        sessions = create_session_factory(engine)
        async with sessions.begin() as db:
            print(await maintain(db, datetime.now(UTC)))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
