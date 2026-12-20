import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.state import AgentContext
from app.agent.tools.schemas import (
    CreateArgs,
    QueryArgs,
    SearchArgs,
    StrictArgs,
    TaskFilter,
    UpdateArgs,
)
from app.memory import service as memories
from app.memory.schemas import MemoryInput
from app.rag.errors import ChatError
from app.rag.repository import bound_sql
from app.tasks import repository as tasks
from app.tasks import service as task_service
from app.tasks.schemas import TaskUpdate

type Json = dict[str, Any]
type ReadHandler = Callable[[AgentContext, BaseModel], Awaitable[tuple[Json, Json]]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: type[BaseModel]
    policy: Literal["read", "confirmed_write", "approval_required"]
    handler: ReadHandler | None = None
    timeout_cap: float = 45
    output_cap: int = 4096

    def declaration(self) -> dict[str, Any]:
        result = convert_to_openai_tool(
            {
                "name": self.name,
                "description": self.description,
                "parameters": self.schema.model_json_schema(),
            }
        )
        return result


async def knowledge(ctx: AgentContext, args: BaseModel) -> tuple[Json, Json]:
    data = cast(SearchArgs, args)
    selected = ctx.input.document_ids
    if selected and data.document_ids and not set(data.document_ids) <= set(selected):
        raise ChatError("document_scope_violation", 403)
    result = await ctx.knowledge.search(
        ctx.run.user_id,
        data.query,
        data.document_ids or selected,
        "rerank" if ctx.settings.rag_rerank_enabled else "hybrid",
    )
    ctx.metrics.retrieval_ms = (ctx.metrics.retrieval_ms or 0) + result.retrieval_ms
    if result.rerank_ms is not None:
        ctx.metrics.rerank_ms = (ctx.metrics.rerank_ms or 0) + result.rerank_ms
    ctx.metrics.reranker_degraded = bool(ctx.metrics.reranker_degraded or result.degraded)
    ctx.metrics.semantic_count = (ctx.metrics.semantic_count or 0) + result.semantic_count
    ctx.metrics.keyword_count = (ctx.metrics.keyword_count or 0) + result.keyword_count
    existing = {source.chunk_id: source for source in ctx.sources}
    sources: list[Json] = []
    cap = min(ctx.settings.agent_max_tool_output_size, 2700)
    for candidate in result.candidates:
        excerpt = candidate.content.encode()[:640].decode(errors="ignore")
        source = existing.get(candidate.chunk_id) or candidate.source(len(ctx.sources) + 1, excerpt)
        entry = {"source_id": source.source_id, "excerpt": source.excerpt}
        if len(json.dumps({"status": "succeeded", "sources": [*sources, entry]}).encode()) > cap:
            break
        if candidate.chunk_id not in existing:
            if sum(len(item.excerpt.encode()) for item in ctx.sources) + len(excerpt.encode()) > (
                ctx.settings.agent_document_context_budget
            ):
                continue
            ctx.sources.append(source)
            existing[source.chunk_id] = source
        sources.append(entry)
    ctx.knowledge_empty = not ctx.sources
    return {"sources": sources}, {"count": len(sources)}


async def memory(ctx: AgentContext, args: BaseModel) -> tuple[Json, Json]:
    records = await ctx.memory.retrieve(ctx.run.user_id, cast(QueryArgs, args).query)
    sent: list[str] = []
    references: list[str] = []
    cap = min(ctx.settings.memory_context_token_budget, ctx.settings.agent_max_tool_output_size)
    for record in records:
        if record.id in ctx.memory_ids:
            continue
        if len(ctx.memory_ids) >= ctx.settings.memory_top_k:
            break
        size = len(json.dumps(record.content).encode()) + 2
        if ctx.memory_context_bytes + size > ctx.settings.memory_context_token_budget:
            continue
        if (
            len(json.dumps({"status": "succeeded", "memories": [*sent, record.content]}).encode())
            > cap
        ):
            continue
        sent.append(record.content)
        references.append(str(record.id))
        ctx.memory_ids.add(record.id)
        ctx.memory_context_bytes += size
    return {"memories": sent}, {"count": len(sent), "memory_ids": references}


async def task_list(ctx: AgentContext, args: BaseModel) -> tuple[Json, Json]:
    data = cast(TaskFilter, args)
    async with ctx.db() as db:
        await bound_sql(db, ctx.settings)
        rows = await tasks.list_owned(
            db, ctx.run.user_id, data.limit, data.offset, data.status, data.priority
        )
    result: list[Json] = []
    for row in rows:
        item = {
            "id": str(row.id),
            "title": row.title,
            "status": row.status,
            "priority": row.priority,
            "due_at": row.due_at.isoformat() if row.due_at else None,
        }
        if len(json.dumps({"status": "succeeded", "tasks": [*result, item]}).encode()) > min(
            ctx.settings.agent_max_tool_output_size, TOOLS["get_tasks"].output_cap
        ):
            break
        result.append(item)
    return {"tasks": result}, {"count": len(result)}


async def current_time(ctx: AgentContext, _: BaseModel) -> tuple[Json, Json]:
    async with ctx.db() as db:
        await bound_sql(db, ctx.settings)
        pref = await memories.preferences(db, ctx.run.user_id)
        zone = pref.timezone if pref else "UTC"
    value = {"datetime": datetime.now(ZoneInfo(zone)).isoformat(), "timezone": zone}
    return value, {}


TOOLS = {
    spec.name: spec
    for spec in (
        Tool(
            "search_knowledge",
            "Find sources in the user's authorized documents.",
            SearchArgs,
            "read",
            knowledge,
        ),
        Tool(
            "retrieve_memory", "Find active, relevant saved preferences.", QueryArgs, "read", memory
        ),
        Tool("get_tasks", "List the user's personal tasks.", TaskFilter, "read", task_list),
        Tool(
            "get_current_datetime",
            "Get the current time in the user's timezone.",
            StrictArgs,
            "read",
            current_time,
        ),
        Tool(
            "create_task",
            "Create exactly the task confirmed by the user.",
            CreateArgs,
            "confirmed_write",
        ),
        Tool(
            "update_task",
            "Update exactly the task and fields confirmed by the user.",
            UpdateArgs,
            "confirmed_write",
        ),
        Tool(
            "save_memory",
            "Save exactly the preference confirmed by the user.",
            MemoryInput,
            "confirmed_write",
        ),
    )
}


async def write(
    ctx: AgentContext,
    db: AsyncSession,
    name: str,
    args: BaseModel,
    vector: memories.Embedding | None,
) -> Json:
    user = ctx.run.user_id
    if name == "create_task":
        task = await task_service.create_owned(db, user, cast(CreateArgs, args))
        return {"task_id": str(task.id)}
    if name == "update_task":
        update = cast(UpdateArgs, args)
        task = await task_service.update_owned(
            db,
            user,
            update.task_id,
            TaskUpdate.model_validate(update.model_dump(exclude={"task_id"}, exclude_unset=True)),
        )
        return {"task_id": str(task.id)}
    if name == "save_memory" and vector is not None:
        row = await memories.save(
            db,
            ctx.settings,
            user,
            cast(MemoryInput, args),
            vector,
            source="agent",
            conversation=ctx.run.conversation_id,
            message=ctx.run.user_message_id,
        )
        return {"memory_id": str(row.id)}
    raise ChatError("tool_denied", 403)
