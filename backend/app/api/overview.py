from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.models import Approval
from app.auth.dependencies import current_user
from app.conversations.schemas import ConversationRead
from app.db.models import Conversation, Task, User
from app.db.session import get_db
from app.documents.models import Document
from app.runs.models import ACTIVE, ChatRun
from app.tasks.schemas import TaskRead

router = APIRouter(tags=["overview"])


class Activity(BaseModel):
    id: UUID
    conversation_id: UUID
    title: str
    mode: str
    status: str
    updated_at: datetime


class Overview(BaseModel):
    pending_tasks: int
    ready_documents: int
    processing_documents: int
    pending_approvals: int
    recent_conversations: list[ConversationRead]
    recent_tasks: list[TaskRead]
    recent_runs: list[Activity]


@router.get("/overview")
async def overview(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Overview:
    now = datetime.now(UTC)
    counts = (
        await db.execute(
            select(
                select(func.count())
                .select_from(Task)
                .where(Task.user_id == user.id, Task.status != "done")
                .scalar_subquery(),
                select(func.count())
                .select_from(Document)
                .where(Document.user_id == user.id, Document.status == "ready")
                .scalar_subquery(),
                select(func.count())
                .select_from(Document)
                .where(Document.user_id == user.id, Document.status.in_(("pending", "processing")))
                .scalar_subquery(),
                select(func.count())
                .select_from(Approval)
                .join(ChatRun, ChatRun.id == Approval.run_id)
                .where(
                    Approval.user_id == user.id,
                    Approval.status == "pending",
                    Approval.expires_at > now,
                    ChatRun.status.in_(("approval_wait", "interrupted", "running")),
                )
                .scalar_subquery(),
            )
        )
    ).one()
    conversations = await db.scalars(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(5)
    )
    tasks = await db.scalars(
        select(Task)
        .where(Task.user_id == user.id)
        .order_by(Task.updated_at.desc(), Task.id)
        .limit(5)
    )
    runs = await db.execute(
        select(ChatRun, Conversation.title)
        .join(Conversation, Conversation.id == ChatRun.conversation_id)
        .where(ChatRun.user_id == user.id, ChatRun.mode.in_(("agent", "google")))
        .order_by(ChatRun.updated_at.desc(), ChatRun.id)
        .limit(5)
    )
    return Overview(
        pending_tasks=counts[0],
        ready_documents=counts[1],
        processing_documents=counts[2],
        pending_approvals=counts[3],
        recent_conversations=[ConversationRead.model_validate(row) for row in conversations],
        recent_tasks=[TaskRead.model_validate(row) for row in tasks],
        recent_runs=[
            Activity(
                id=row.id,
                conversation_id=row.conversation_id,
                title=title,
                mode=row.mode,
                status="interrupted"
                if row.status in ACTIVE and row.deadline_at <= now
                else row.status,
                updated_at=row.updated_at,
            )
            for row, title in runs
        ],
    )
