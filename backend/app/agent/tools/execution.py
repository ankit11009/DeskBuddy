import asyncio
import hashlib
import json
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.model import Call
from app.agent.state import AgentContext
from app.agent.tools.models import ToolExecution
from app.agent.tools.registry import TOOLS, Json, Tool, write
from app.memory.policy import validate_content
from app.memory.schemas import MemoryInput
from app.rag.errors import ChatError
from app.rag.repository import bound_sql
from app.runs.events import Event
from app.runs.repository import get_owned


def validate(ctx: AgentContext, call: Call) -> tuple[Tool, BaseModel]:
    tool = TOOLS.get(call.name)
    if tool is None or tool.policy == "approval_required":
        raise ChatError("tool_denied", 403)
    try:
        if len(call.arguments.encode()) > 8192:
            raise ChatError("tool_arguments_invalid", 422)
        json.loads(call.arguments, object_pairs_hook=unique_properties)
        args = tool.schema.model_validate_json(call.arguments)
    except (ValidationError, ValueError, RecursionError) as exc:
        raise ChatError("tool_arguments_invalid", 422) from exc
    if tool.name == "retrieve_memory" and not ctx.input.use_memory:
        raise ChatError("memory_consent_required", 403)
    if tool.policy == "confirmed_write":
        approved = ctx.input.agent_action
        if (
            approved is None
            or approved.tool != tool.name
            or canonical(approved.arguments) != canonical(args)
        ):
            raise ChatError("tool_confirmation_required", 403)
    return tool, args


def unique_properties(pairs: list[tuple[str, object]]) -> dict[str, object]:
    properties = dict(pairs)
    if len(properties) != len(pairs):
        raise ValueError("Duplicate JSON property")
    return properties


def canonical(args: BaseModel) -> str:
    # Omitted and null update fields differ. Create/save defaults have the same effect.
    return json.dumps(
        args.model_dump(
            mode="json",
            exclude_unset="task_id" in type(args).model_fields,
        ),
        sort_keys=True,
        separators=(",", ":"),
    )


def key_for(ctx: AgentContext, value: str) -> str:
    return hashlib.sha256(f"{ctx.run.id}:{value}".encode()).hexdigest()


def public_call_id(ctx: AgentContext, call: Call) -> str:
    return key_for(ctx, f"call:{call.id}")


async def active(db: AsyncSession, ctx: AgentContext, *, lock: bool = False) -> None:
    run = await get_owned(db, ctx.run.user_id, ctx.run.id, lock=lock)
    if run.status != "running" or run.deadline_at <= datetime.now(UTC):
        raise ChatError("run_interrupted", 409)


async def existing(db: AsyncSession, ctx: AgentContext, key: str) -> ToolExecution | None:
    return await db.scalar(
        select(ToolExecution).where(
            ToolExecution.user_id == ctx.run.user_id,
            ToolExecution.run_id == ctx.run.id,
            ToolExecution.idempotency_key == key,
        )
    )


def record(
    ctx: AgentContext, call: Call, key: str, status: str, safe: Json, start: float
) -> ToolExecution:
    return ToolExecution(
        user_id=ctx.run.user_id,
        run_id=ctx.run.id,
        call_id=public_call_id(ctx, call),
        name=call.name if call.name in TOOLS else "unknown",
        idempotency_key=key,
        status=status,
        safe_result=safe,
        duration_ms=round((perf_counter() - start) * 1000),
        completed_at=datetime.now(UTC),
    )


async def run_write(
    ctx: AgentContext,
    call: Call,
    args: BaseModel,
    key: str,
    start: float,
) -> tuple[ToolExecution, Json]:
    async with ctx.db() as db:
        await bound_sql(db, ctx.settings)
        await active(db, ctx)
        if old := await existing(db, ctx, key):
            return old, {"status": old.status, **old.safe_result, "replayed": True}
    vector = None
    if isinstance(args, MemoryInput):
        validate_content(args)
        vector = await ctx.memory.embed(args.content)
    async with ctx.db.begin() as db:
        await bound_sql(db, ctx.settings)
        await active(db, ctx, lock=True)
        if old := await existing(db, ctx, key):
            return old, {"status": old.status, **old.safe_result, "replayed": True}
        safe = await write(ctx, db, call.name, args, vector)
        row = record(ctx, call, key, "succeeded", safe, start)
        db.add(row)
        await db.flush()
    return row, {"status": "succeeded", **safe}


async def execute(ctx: AgentContext, call: Call) -> tuple[UUID, Json]:
    start = perf_counter()
    safe_name = call.name if call.name in TOOLS else "unknown"
    call_key = public_call_id(ctx, call)
    await ctx.emit(Event("tool_start", {"name": safe_name, "call_id": call_key}))
    write_key: str | None = None
    attempted_write = safe_name in TOOLS and TOOLS[safe_name].policy == "confirmed_write"
    source_count = len(ctx.sources)
    memory_ids = ctx.memory_ids.copy()
    memory_bytes = ctx.memory_context_bytes
    knowledge_empty = ctx.knowledge_empty
    try:
        tool, args = validate(ctx, call)
        async with asyncio.timeout(min(ctx.settings.agent_tool_timeout_seconds, tool.timeout_cap)):
            if tool.policy == "confirmed_write":
                write_key = key_for(ctx, f"write:{tool.name}:{canonical(args)}")
                row, payload = await run_write(ctx, call, args, write_key, start)
            else:
                async with ctx.db() as db:
                    await bound_sql(db, ctx.settings)
                    await active(db, ctx)
                if tool.handler is None:
                    raise ChatError("tool_denied")
                payload, summary = await tool.handler(ctx, args)
                payload = {"status": "succeeded", **payload}
                if len(json.dumps(payload).encode()) > min(
                    ctx.settings.agent_max_tool_output_size, tool.output_cap
                ):
                    raise ChatError("tool_output_limit")
                async with ctx.db.begin() as db:
                    await bound_sql(db, ctx.settings)
                    await active(db, ctx, lock=True)
                    row = await existing(db, ctx, call_key) or record(
                        ctx, call, call_key, "succeeded", summary, start
                    )
                    if row.id is None:
                        db.add(row)
                        await db.flush()
    except Exception as exc:
        del ctx.sources[source_count:]
        ctx.memory_ids = memory_ids
        ctx.memory_context_bytes = memory_bytes
        ctx.knowledge_empty = knowledge_empty
        if isinstance(exc, ChatError):
            if exc.code == "run_interrupted":
                raise
            code = exc.code
        elif isinstance(exc, TimeoutError):
            code = "tool_timeout"
        elif isinstance(exc, HTTPException):
            code = "tool_resource_not_found" if exc.status_code == 404 else "tool_conflict"
        else:
            code = "tool_failed"
        # A timeout can occur while receiving the commit acknowledgement. Recover the receipt.
        async with ctx.db.begin() as db:
            await bound_sql(db, ctx.settings)
            await active(db, ctx, lock=True)
            confirmed = await existing(db, ctx, write_key) if write_key else None
            row = (
                confirmed
                or await existing(db, ctx, call_key)
                or record(ctx, call, call_key, "failed", {"code": code}, start)
            )
            if row.id is None:
                db.add(row)
                await db.flush()
        payload = {"status": row.status, **row.safe_result}
    if attempted_write:
        ctx.write_results.append({"name": row.name, "status": row.status, **row.safe_result})
    if safe_name == "search_knowledge" and "sources" in payload:
        await ctx.emit(
            Event(
                "retrieval",
                {
                    "shortlist_count": row.safe_result["count"],
                    "degraded": bool(ctx.metrics.reranker_degraded),
                },
            )
        )
    await ctx.emit(
        Event(
            "tool_result",
            {
                "name": row.name,
                "call_id": call_key,
                "status": row.status,
                "execution_id": str(row.id),
                **row.safe_result,
            },
        )
    )
    return row.id, payload
