from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated
from uuid import UUID

from anyio import CancelScope
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from app.agent.recovery import recover
from app.agent.tools.models import ToolExecution
from app.auth.dependencies import current_user
from app.core.request_body import json_body, read_input
from app.db.models import User
from app.db.session import get_db
from app.rag.errors import ChatError
from app.rag.repository import lock_live_sources
from app.rag.schemas import SearchInput, SearchResponse
from app.runs import repository
from app.runs.schemas import ChatInput, RunRead, ToolRead
from app.runs.service import ChatService

router = APIRouter(tags=["chat"])
Owner = Annotated[User, Depends(current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


def get_chat(request: Request) -> ChatService:
    service: ChatService = request.app.state.chat
    return service


Service = Annotated[ChatService, Depends(get_chat)]


class ChatStream(StreamingResponse):
    def __init__(
        self, service: ChatService, started: repository.Started, data: ChatInput, slot: object
    ) -> None:
        self.service = service
        self.started = started
        self.slot = slot
        self.opened = False
        self.events = self.iterate(data)
        super().__init__(
            self.events,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    async def iterate(self, data: ChatInput) -> AsyncGenerator[bytes, None]:
        self.opened = True
        async with aclosing(self.service.stream(self.started, data)) as stream:
            async for event in stream:
                yield event

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        except ClientDisconnect:
            pass
        finally:
            with CancelScope(shield=True):
                try:
                    await self.events.aclose()
                    if not self.opened:
                        await self.service.update_failed(
                            self.started.run, "interrupted", "run_interrupted"
                        )
                finally:
                    self.service.release_slot(self.slot)


@router.get("/chat/config")
async def configuration(user: Owner, service: Service) -> dict[str, str | bool | int]:
    return {
        "provider": service.provider.name,
        "model": service.provider.model,
        "external": service.provider.external,
        "max_message_length": service.settings.chat_max_message_length,
    }


@router.post(
    "/conversations/{conversation_id}/chat",
    openapi_extra=json_body(ChatInput),
)
async def chat(
    conversation_id: UUID,
    user: Owner,
    db: Database,
    service: Service,
    request: Request,
) -> StreamingResponse:
    user_id = user.id
    await db.rollback()
    data = await read_input(request, ChatInput, service.settings.chat_max_message_length)
    if len(data.message) > service.settings.chat_max_message_length:
        raise ChatError("message_too_long", 422)
    if data.mode == "general" and data.document_ids:
        raise ChatError("filters_require_knowledge", 422)
    if data.mode != "agent" and (data.agent_action is not None or data.use_memory):
        raise ChatError("agent_mode_required", 422)
    if (
        service.provider.external
        and not data.google
        and not data.action_only
        and not data.consent_to_external_provider
    ):
        raise ChatError("external_consent_required", 403)
    slot = service.acquire_slot()
    try:
        started = await repository.admit(
            db,
            service.settings,
            service.provider,
            user_id,
            conversation_id,
            request.state.request_id,
            data,
            service.workflows,
        )
        return ChatStream(service, started, data, slot)
    except BaseException:
        service.release_slot(slot)
        raise


@router.post(
    "/knowledge/search",
    openapi_extra=json_body(SearchInput),
)
async def search(request: Request, user: Owner, db: Database, service: Service) -> SearchResponse:
    user_id = user.id
    await db.rollback()
    data = await read_input(request, SearchInput, service.settings.chat_max_message_length)
    if len(data.query) > service.settings.chat_max_message_length:
        raise ChatError("message_too_long", 422)
    service.limit_search(user_id)
    slot = service.acquire_slot()
    try:
        result = await service.knowledge.search(
            user_id, data.query, data.document_ids, data.strategy
        )
        sources = [
            candidate.source(index, candidate.content[:1000])
            for index, candidate in enumerate(result.candidates, 1)
        ]
        async with service.transaction() as read:
            live = await lock_live_sources(read, user_id, sources)
        return SearchResponse(
            sources=sources if live else [],
            strategy=data.strategy,
            degraded=result.degraded,
        )
    finally:
        service.release_slot(slot)


@router.get("/runs/{run_id}")
async def run_status(run_id: UUID, user: Owner, db: Database, service: Service) -> RunRead:
    user_id = user.id
    await db.rollback()
    return await service.status(user_id, run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel(run_id: UUID, user: Owner, db: Database, service: Service) -> RunRead:
    user_id = user.id
    await db.rollback()
    return await service.cancel(user_id, run_id)


@router.get("/runs/{run_id}/tools")
async def tools(run_id: UUID, user: Owner, db: Database) -> list[ToolRead]:
    await repository.get_owned(db, user.id, run_id)
    rows = await db.scalars(
        select(ToolExecution)
        .where(
            ToolExecution.run_id == run_id,
            ToolExecution.user_id == user.id,
        )
        .order_by(ToolExecution.created_at, ToolExecution.id)
        .limit(32)
    )
    return [ToolRead.model_validate(row) for row in rows]


@router.post("/runs/{run_id}/resume")
async def resume(run_id: UUID, user: Owner, db: Database, service: Service) -> RunRead:
    user_id = user.id
    await db.rollback()
    return await recover(service, user_id, run_id)
