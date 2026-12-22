from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.models import GoogleWorkflow
from app.approvals.service import Workflows
from app.core.config import Settings
from app.db.models import Conversation, Message, User, UserPreference
from app.llm.provider import PromptMessage, Provider
from app.memory.service import lock_live as lock_live_memories
from app.observability.chat import RunMetrics
from app.rag import repository as documents
from app.rag.context import ABSTAIN
from app.rag.errors import ChatError
from app.rag.schemas import Source
from app.runs.models import ACTIVE, ChatRun
from app.runs.schemas import ChatInput


@dataclass(frozen=True)
class Started:
    run: ChatRun
    history: list[PromptMessage]
    allow_automatic_memory: bool


async def expire_stale(db: AsyncSession, user_id: UUID) -> None:
    await db.execute(
        update(ChatRun)
        .where(
            ChatRun.user_id == user_id,
            ChatRun.status.in_(ACTIVE),
            ChatRun.deadline_at <= func.clock_timestamp(),
        )
        .values(
            status="interrupted", completed_at=func.clock_timestamp(), error_code="run_interrupted"
        )
    )


async def admit(
    db: AsyncSession,
    settings: Settings,
    provider: Provider,
    user_id: UUID,
    conversation_id: UUID,
    request_id: str,
    data: ChatInput,
    workflows: Workflows | None = None,
) -> Started:
    await documents.bound_sql(db, settings)
    user = await db.scalar(
        select(User.id).where(User.id == user_id, User.is_active).with_for_update(key_share=True)
    )
    if user is None:
        raise ChatError("invalid_credentials", 401)
    conversation = await db.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
        .with_for_update(key_share=True, read=True)
    )
    if conversation is None:
        raise ChatError("conversation_not_found", 404)
    await expire_stale(db, user_id)
    old = await db.scalar(
        select(ChatRun.id).where(
            ChatRun.conversation_id == conversation_id,
            ChatRun.client_request_id == data.client_request_id,
        )
    )
    if old:
        raise ChatError("duplicate_chat_request", 409, run_id=old)
    await documents.validate_filter(db, user_id, data.document_ids)
    active = await db.scalar(
        select(ChatRun.id).where(
            ChatRun.conversation_id == conversation_id, ChatRun.status.in_(ACTIVE)
        )
    )
    if active:
        raise ChatError("conversation_busy", 409, run_id=active)
    count = await db.scalar(
        select(func.count())
        .select_from(ChatRun)
        .where(ChatRun.user_id == user_id, ChatRun.status.in_(ACTIVE))
    )
    if (count or 0) >= settings.chat_max_concurrent_runs:
        raise ChatError("active_run_limit", 429)
    cutoff = datetime.now(UTC) - timedelta(minutes=1)
    recent = await db.scalar(
        select(func.count())
        .select_from(ChatRun)
        .where(ChatRun.user_id == user_id, ChatRun.created_at >= cutoff)
    )
    if (recent or 0) >= settings.chat_requests_per_minute:
        raise ChatError("chat_rate_limit", 429)

    local_messages = select(ChatRun.user_message_id).where(
        ChatRun.conversation_id == conversation_id,
        ChatRun.user_id == user_id,
        ChatRun.provider == "agent_local",
    )
    rows = await db.scalars(
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.role.in_(["user", "assistant"]),
            Message.chat_mode.is_distinct_from("google"),
            Message.id.not_in(local_messages),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(settings.chat_history_limit)
    )
    history: list[PromptMessage] = []
    for item in reversed(list(rows)):
        if item.role == "user":
            history.append({"role": "user", "content": item.content})
        elif item.chat_mode in (None, "general"):
            history.append({"role": "assistant", "content": item.content})

    allow_automatic_memory = (
        data.mode == "agent"
        and not data.google
        and not data.action_only
        and bool(
            await db.scalar(
                select(UserPreference.user_id).where(
                    UserPreference.user_id == user_id,
                    UserPreference.memory_enabled,
                    UserPreference.auto_memory,
                )
            )
        )
    )
    mode = "google" if data.google else data.mode
    local_provider = "google_local" if data.google else "agent_local" if data.action_only else None
    message = Message(
        id=uuid4(),
        conversation_id=conversation_id,
        role="user",
        content=data.message,
        chat_mode=mode,
    )
    now = datetime.now(UTC)
    run = ChatRun(
        id=uuid4(),
        conversation_id=conversation_id,
        user_id=user_id,
        client_request_id=data.client_request_id,
        user_message_id=message.id,
        request_id=request_id,
        status="pending",
        mode=mode,
        provider=local_provider or provider.name,
        model="" if local_provider else provider.model,
        strategy=(
            ("rerank" if settings.rag_rerank_enabled else "hybrid")
            if data.mode == "knowledge"
            else None
        ),
        deadline_at=now + timedelta(seconds=total_budget(settings, mode) + 5),
    )
    db.add_all([message, run])
    try:
        if data.google:
            if workflows is None:
                raise ChatError("google_not_configured")
            await db.flush()
            await workflows.initialize(db, run, data.google)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ChatError("conversation_busy", 409) from exc
    return Started(run, history, allow_automatic_memory)


def total_budget(settings: Settings, mode: str = "general") -> float:
    if mode in ("agent", "google"):
        return settings.agent_timeout_seconds
    return settings.llm_timeout_seconds + 2 * settings.rag_local_timeout_seconds + 10


async def get_owned(
    db: AsyncSession, user_id: UUID, run_id: UUID, *, lock: bool = False
) -> ChatRun:
    query = select(ChatRun).where(ChatRun.user_id == user_id, ChatRun.id == run_id)
    run = await db.scalar(query.with_for_update() if lock else query)
    if run is None:
        raise ChatError("run_not_found", 404)
    return run


def mark(run: ChatRun, status: str, code: str | None = None) -> None:
    run.status = status
    run.error_code = code
    run.completed_at = datetime.now(UTC)


def apply_metrics(run: ChatRun, metrics: RunMetrics) -> None:
    for field in RunMetrics.__dataclass_fields__:
        setattr(run, field, getattr(metrics, field))


async def begin(db: AsyncSession, run: ChatRun) -> ChatRun:
    owned = await get_owned(db, run.user_id, run.id, lock=True)
    if owned.status == "pending":
        now = datetime.now(UTC)
        if owned.deadline_at <= now:
            mark(owned, "interrupted", "run_interrupted")
        else:
            owned.status = "running"
            owned.started_at = now
    return owned


async def finish(
    db: AsyncSession,
    run: ChatRun,
    text: str,
    prompt_sources: list[Source],
    citations: list[Source],
    metrics: RunMetrics,
    abstained: bool,
    memory_ids: set[UUID] | None = None,
) -> tuple[ChatRun, Message | None, list[Source], bool]:
    found = await db.scalar(
        select(Conversation.id)
        .where(
            Conversation.id == run.conversation_id,
            Conversation.user_id == run.user_id,
        )
        .with_for_update(read=True, key_share=True)
    )
    if found is None:
        raise ChatError("conversation_not_found", 404)
    owned = await get_owned(db, run.user_id, run.id, lock=True)
    if owned.status != "running":
        return owned, None, [], False
    if owned.deadline_at <= datetime.now(UTC):
        mark(owned, "interrupted", "run_interrupted")
        return owned, None, [], False
    if memory_ids and not await lock_live_memories(db, run.user_id, memory_ids):
        raise ChatError("agent_memory_changed", 409)
    if not await documents.lock_live_sources(db, run.user_id, prompt_sources):
        text, citations, abstained = ABSTAIN, [], True
    message = Message(
        id=uuid4(),
        conversation_id=run.conversation_id,
        role="assistant",
        content=text,
        chat_mode=run.mode,
        sources=[source.model_dump(mode="json") for source in citations],
    )
    db.add(message)
    owned.assistant_message_id = message.id
    if run.mode == "google":
        workflow = await db.get(GoogleWorkflow, run.id)
        if workflow:
            workflow.sealed_plan = None
    apply_metrics(owned, metrics)
    mark(owned, "completed")
    return owned, message, citations, abstained
