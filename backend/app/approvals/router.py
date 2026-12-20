import asyncio
from collections.abc import AsyncGenerator
from contextlib import suppress
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from anyio import CancelScope
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.models import ActionExecution, Approval
from app.approvals.service import Workflows, find
from app.audit.service import record
from app.auth.dependencies import current_user
from app.core.request_body import json_body, read_input
from app.db.models import User
from app.db.session import get_db
from app.integrations.schemas import DecisionInput, RevisionInput
from app.rag.errors import ChatError
from app.runs.events import Event, EventName
from app.runs.models import ACTIVE, ChatRun
from app.runs.service import ChatService

router = APIRouter(prefix="/approvals", tags=["approvals"])
Owner = Annotated[User, Depends(current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


def workflows(request: Request) -> Workflows:
    module: Workflows = request.app.state.workflows
    return module


async def view(
    db: AsyncSession, module: Workflows, row: Approval, *, details: bool = True
) -> dict[str, Any]:
    execution = await db.scalar(
        select(ActionExecution).where(ActionExecution.approval_id == row.id)
    )
    run = await db.get(ChatRun, row.run_id)
    return approval_view(module, row, run, execution, details=details)


def approval_view(
    module: Workflows,
    row: Approval,
    run: ChatRun | None,
    execution: ActionExecution | None,
    *,
    details: bool = True,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    run_status = run.status if run else None
    if run and run.status in ACTIVE and run.deadline_at <= now:
        run_status = "interrupted"
    status = row.status
    if status in ("pending", "approved") and not execution and row.expires_at <= now:
        status = "expired"
    payload = module.open_payload(row) if row.sealed_payload and details else None
    execution_status = execution.status if execution else None
    if execution and execution_status == "executing" and execution.lease_until <= now:
        execution_status = "uncertain"
    return {
        "id": row.id,
        "run_id": row.run_id,
        "conversation_id": run.conversation_id if run else None,
        "run_status": run_status,
        "run_error_code": run.error_code if run else None,
        "integration_id": row.integration_id,
        "kind": row.kind,
        "version": row.version,
        "status": status,
        "created_at": row.created_at,
        "expires_at": row.expires_at,
        "decided_at": row.decided_at,
        "payload": payload,
        "execution": {
            "id": execution.id,
            "status": execution_status,
            "provider_id": execution.provider_id,
            "error_code": execution.error_code,
        }
        if execution
        else None,
    }


@router.get("")
async def listing(
    user: Owner,
    db: Database,
    request: Request,
    conversation_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 30,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    status: Literal["pending", "approved", "rejected", "expired", "uncertain"] | None = None,
) -> list[dict[str, Any]]:
    statement = (
        select(Approval, ChatRun, ActionExecution)
        .join(ChatRun, ChatRun.id == Approval.run_id)
        .outerjoin(ActionExecution, ActionExecution.approval_id == Approval.id)
        .where(Approval.user_id == user.id)
    )
    if conversation_id:
        statement = statement.where(
            ChatRun.conversation_id == conversation_id,
        )
    now = datetime.now(UTC)
    expired = and_(
        Approval.status.in_(("pending", "approved")),
        ActionExecution.id.is_(None),
        Approval.expires_at <= now,
    )
    if status == "expired":
        statement = statement.where(or_(Approval.status == "expired", expired))
    elif status == "uncertain":
        statement = statement.where(
            or_(
                ActionExecution.status == "uncertain",
                and_(ActionExecution.status == "executing", ActionExecution.lease_until <= now),
            )
        )
    elif status:
        statement = statement.where(Approval.status == status, ~expired)
    rows = await db.execute(
        statement.order_by(Approval.created_at.desc(), Approval.id).limit(limit).offset(offset)
    )
    module = workflows(request)
    return [
        approval_view(module, row, run, execution, details=False) for row, run, execution in rows
    ]


@router.get("/{approval_id}")
async def detail(approval_id: UUID, user: Owner, db: Database, request: Request) -> dict[str, Any]:
    return await view(db, workflows(request), await find(db, user.id, approval_id))


async def decide(
    request: Request,
    user: User,
    db: AsyncSession,
    approval_id: UUID,
    *,
    accept: bool,
) -> dict[str, Any] | StreamingResponse:
    user_id = user.id
    await db.rollback()
    revision = await read_input(request, DecisionInput, 20)
    module = workflows(request)
    try:
        row = await module.decide(user_id, approval_id, revision.version, accept)
    except ChatError as exc:
        async with module.sessions.begin() as audit:
            record(
                audit,
                user_id,
                "approval_decision_denied",
                approval_id=approval_id,
                request_id=request.state.request_id,
                code=exc.code,
            )
        raise
    chat: ChatService = request.app.state.chat
    if "text/event-stream" in request.headers.get("accept", ""):
        return StreamingResponse(
            decision_events(module, chat, row),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    await chat.resume_google(row)
    async with module.sessions() as read:
        return await view(read, module, await find(read, user_id, row.id))


async def decision_events(
    module: Workflows,
    chat: ChatService,
    row: Approval,
) -> AsyncGenerator[bytes, None]:
    yield Event("approval_resolved", {"approval_id": str(row.id), "status": row.status}).encode()
    names: dict[str, EventName] = {
        "executing": "action_started",
        "succeeded": "action_succeeded",
        "failed": "action_failed",
        "uncertain": "action_uncertain",
        "cancelled": "action_cancelled",
    }
    job = asyncio.create_task(chat.resume_google(row))
    previous = None
    try:
        while True:
            done, _ = await asyncio.wait((job,), timeout=0.25)
            async with module.sessions() as read:
                detail = await view(
                    read, module, await find(read, row.user_id, row.id), details=False
                )
            execution = detail["execution"]
            if execution and execution["status"] != previous:
                previous = execution["status"]
                yield Event(
                    names[previous],
                    {
                        "approval_id": str(row.id),
                        "execution_id": str(execution["id"]),
                        "status": previous,
                        "provider_id": execution["provider_id"],
                        "code": execution["error_code"],
                    },
                ).encode()
            if done:
                run = job.result()
                if run.status == "approval_wait":
                    async with module.sessions() as read:
                        pending = await module.latest(read, row.run_id, row.position + 1)
                    if pending and pending.status == "pending":
                        yield Event(
                            "approval_required",
                            {
                                "run_id": str(row.run_id),
                                "approval_id": str(pending.id),
                                "version": pending.version,
                            },
                        ).encode()
                yield Event(
                    "approval_finished",
                    {"run_id": str(run.id), "status": run.status, "code": run.error_code},
                ).encode()
                return
    except ChatError as exc:
        yield Event("error", {"code": exc.code}).encode()
    finally:
        if not job.done():
            job.cancel()
        with CancelScope(shield=True):
            with suppress(Exception, asyncio.CancelledError):
                await job


@router.post("/{approval_id}/approve", openapi_extra=json_body(DecisionInput), response_model=None)
async def approve(
    approval_id: UUID, user: Owner, db: Database, request: Request
) -> dict[str, Any] | StreamingResponse:
    return await decide(request, user, db, approval_id, accept=True)


@router.post("/{approval_id}/reject", openapi_extra=json_body(DecisionInput), response_model=None)
async def reject(
    approval_id: UUID, user: Owner, db: Database, request: Request
) -> dict[str, Any] | StreamingResponse:
    return await decide(request, user, db, approval_id, accept=False)


@router.post("/{approval_id}/revise", openapi_extra=json_body(RevisionInput))
async def revise(approval_id: UUID, user: Owner, db: Database, request: Request) -> dict[str, Any]:
    user_id = user.id
    await db.rollback()
    values = await read_input(request, RevisionInput, 11000)
    module = workflows(request)
    row = await module.revise(
        user_id, approval_id, values.version, values.action, values.integration_id
    )
    async with module.sessions() as read:
        return await view(read, module, await find(read, user_id, row.id))


@router.post("/{approval_id}/reconcile")
async def reconcile(
    approval_id: UUID, user: Owner, db: Database, request: Request
) -> dict[str, Any]:
    user_id = user.id
    await db.rollback()
    module = workflows(request)
    await module.reconcile(user_id, approval_id)
    async with module.sessions() as read:
        return await view(read, module, await find(read, user_id, approval_id))
