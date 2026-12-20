import asyncio
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic, perf_counter
from uuid import UUID

from anyio import CancelScope, CapacityLimiter, WouldBlock
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.checkpoints import Checkpoints
from app.agent.graph import Agent
from app.agent.model import DemoToolModel, GroqToolModel, ToolModel
from app.agent.state import AgentContext
from app.approvals.models import ActionExecution, Approval, GoogleWorkflow
from app.approvals.service import Workflows
from app.core.config import Settings
from app.db.models import User
from app.llm.provider import GroqProvider, Provider, Usage
from app.memory.service import MemoryService
from app.observability.chat import RunMetrics, logger, record
from app.rag import repository as documents
from app.rag.context import ABSTAIN, build_context, followup, validate_answer
from app.rag.errors import ChatError
from app.rag.schemas import Source, Strategy
from app.rag.service import KnowledgeSearch
from app.runs import repository
from app.runs.events import Event
from app.runs.models import ACTIVE, ChatRun
from app.runs.schemas import ChatInput, RunRead


@dataclass(frozen=True)
class Terminal:
    event: Event
    sources: list[Source] | None = None


class ChatService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        provider: Provider,
        knowledge: KnowledgeSearch,
        agent_model: ToolModel | None = None,
        workflows: Workflows | None = None,
    ) -> None:
        self.sessions = sessions
        self.settings = settings
        self.workflows = workflows
        self.provider = provider
        self.knowledge = knowledge
        self.tasks: dict[UUID, asyncio.Task[Terminal]] = {}
        self.search_limits: dict[UUID, deque[float]] = {}
        self.capacity = CapacityLimiter(settings.chat_process_max_requests)
        self.memory = MemoryService(sessions, settings, knowledge.models)
        self.agent = Agent(Checkpoints(settings))
        self.agent_model = agent_model or (
            GroqToolModel(provider) if isinstance(provider, GroqProvider) else DemoToolModel()
        )

    def acquire_slot(self) -> object:
        slot = object()
        try:
            self.capacity.acquire_on_behalf_of_nowait(slot)
        except WouldBlock as exc:
            raise ChatError("chat_capacity", 429) from exc
        return slot

    def release_slot(self, slot: object) -> None:
        self.capacity.release_on_behalf_of(slot)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        async with self.sessions.begin() as db:
            await documents.bound_sql(db, self.settings)
            yield db

    def limit_search(self, user_id: UUID) -> None:
        now = monotonic()
        if user_id not in self.search_limits and len(self.search_limits) >= 2000:
            self.search_limits = {
                user: hits
                for user, hits in self.search_limits.items()
                if hits and hits[-1] > now - 60
            }
        if user_id not in self.search_limits and len(self.search_limits) >= 2000:
            raise ChatError("search_rate_limit", 429)
        times = self.search_limits.setdefault(user_id, deque())
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= self.settings.chat_requests_per_minute:
            raise ChatError("search_rate_limit", 429)
        times.append(now)

    async def update_failed(
        self, run: ChatRun, status: str, code: str, metrics: RunMetrics | None = None
    ) -> str:
        try:
            async with self.transaction() as db:
                owned = await repository.get_owned(db, run.user_id, run.id, lock=True)
                if owned.status in ACTIVE:
                    repository.mark(owned, status, code)
                if metrics and owned.status in ("failed", "cancelled", "interrupted"):
                    repository.apply_metrics(owned, metrics)
            record(owned, metrics)
            return owned.status
        except ChatError:
            return "interrupted"
        except SQLAlchemyError:
            logger.warning(
                "Could not persist terminal run state", extra={"request_id": run.request_id}
            )
            return "unknown"

    async def cancel(self, user: UUID, run_id: UUID) -> RunRead:
        async with self.transaction() as db:
            await repository.expire_stale(db, user)
            run = await repository.get_owned(db, user, run_id, lock=True)
            transitioned = run.status in (*ACTIVE, "approval_wait")
            if transitioned:
                repository.mark(run, "cancelled", "user_cancelled")
        if transitioned:
            if run.mode == "google":
                async with self.transaction() as db:
                    await db.execute(
                        update(Approval)
                        .where(
                            Approval.run_id == run.id,
                            Approval.user_id == user,
                            Approval.status.in_(("pending", "approved")),
                            Approval.id.not_in(select(ActionExecution.approval_id)),
                        )
                        .values(status="cancelled", decided_at=datetime.now(UTC))
                    )
            if task := self.tasks.get(run_id):
                task.cancel()
            record(run)
        return RunRead.model_validate(run)

    async def status(self, user: UUID, run_id: UUID) -> RunRead:
        async with self.transaction() as db:
            await repository.expire_stale(db, user)
            run = await repository.get_owned(db, user, run_id)
        return RunRead.model_validate(run)

    async def close(self) -> None:
        running = list(self.tasks.values())
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        try:
            await self.provider.close()
        finally:
            self.knowledge.models.close()
            await self.agent.checkpoints.close()

    async def generate(
        self,
        started: repository.Started,
        data: ChatInput,
        queue: asyncio.Queue[Event],
        metrics: RunMetrics,
    ) -> Terminal:
        run = started.run
        citations: list[Source] = []
        async with self.transaction() as db:
            state = await repository.begin(db, run)
        if state.status != "running":
            return outcome(state.status, state.error_code)
        record(state)
        if run.mode in ("agent", "google"):
            return await self.generate_agent(started, data, queue, metrics)
        candidates = []
        if data.mode == "knowledge":
            strategy: Strategy = "rerank" if self.settings.rag_rerank_enabled else "hybrid"
            result = await self.knowledge.search(
                run.user_id, followup(data.message, started.history), data.document_ids, strategy
            )
            metrics.retrieval_ms = result.retrieval_ms
            metrics.rerank_ms = result.rerank_ms
            metrics.reranker_degraded = result.degraded
            metrics.semantic_count = result.semantic_count
            metrics.keyword_count = result.keyword_count
            candidates = result.candidates
            await queue.put(
                Event(
                    "retrieval",
                    {
                        "semantic_count": result.semantic_count,
                        "keyword_count": result.keyword_count,
                        "shortlist_count": len(candidates),
                        "degraded": result.degraded,
                    },
                )
            )
        messages, sources = build_context(
            data.mode, data.message, started.history, candidates, self.settings
        )
        if sources:
            async with self.transaction() as db:
                if not await documents.lock_live_sources(db, run.user_id, sources):
                    sources = []
        if data.mode == "knowledge" and not sources:
            text, citations, abstained = ABSTAIN, [], True
        else:
            began = perf_counter()
            parts: list[str] = []
            finished = False
            size = 0
            try:
                async with asyncio.timeout(self.settings.llm_timeout_seconds):
                    async with aclosing(self.provider.stream(messages)) as upstream:
                        async for chunk in upstream:
                            finished |= chunk.finished
                            if chunk.usage:
                                metrics.usage(chunk.usage, self.settings)
                            if chunk.text:
                                if metrics.first_token_ms is None:
                                    metrics.first_token_ms = round((perf_counter() - began) * 1000)
                                size += len(chunk.text.encode("utf-8"))
                                if size > self.settings.llm_max_output_tokens * 32:
                                    raise ChatError("provider_output_limit")
                                parts.append(chunk.text)
                                await queue.put(
                                    Event("delta", {"text": chunk.text, "provisional": True})
                                )
            finally:
                metrics.generation_ms = round((perf_counter() - began) * 1000)
            text = "".join(parts).strip()
            if not finished:
                raise ChatError("provider_incomplete")
            if not text:
                raise ChatError("provider_empty_response")
            citations, abstained = [], False
            if data.mode == "knowledge":
                text, citations, abstained = validate_answer(text, sources)
        return await self.finish(run, text, sources, citations, metrics, abstained)

    async def finish(
        self,
        run: ChatRun,
        text: str,
        sources: list[Source],
        citations: list[Source],
        metrics: RunMetrics,
        abstained: bool,
        memory_ids: set[UUID] | None = None,
    ) -> Terminal:
        async with self.transaction() as db:
            completed, message, citations, abstained = await repository.finish(
                db, run, text, sources, citations, metrics, abstained, memory_ids
            )
        record(completed, metrics)
        if message is None:
            return outcome(completed.status, completed.error_code)
        return Terminal(
            Event(
                "done",
                {
                    "run_id": str(run.id),
                    "message_id": str(message.id),
                    "content": message.content,
                    "abstained": abstained,
                    "mode": run.mode,
                },
            ),
            citations,
        )

    async def generate_agent(
        self,
        started: repository.Started,
        data: ChatInput,
        queue: asyncio.Queue[Event],
        metrics: RunMetrics,
        approval: Approval | None = None,
    ) -> Terminal:
        result: Terminal | None = None
        began = perf_counter()

        async def finish(
            text: str, sources: list[Source], citations: list[Source], abstained: bool
        ) -> None:
            nonlocal result
            metrics.generation_ms = round((perf_counter() - began) * 1000)
            if ctx.tokens is not None:
                metrics.usage(Usage(*ctx.tokens), self.settings)
            result = await self.finish(
                started.run, text, sources, citations, metrics, abstained, ctx.memory_ids
            )
            if result.event.name != "done":
                raise ChatError("run_interrupted", 409)

        ctx = AgentContext(
            started,
            data,
            self.settings,
            self.sessions,
            self.knowledge,
            self.memory,
            self.agent_model,
            queue.put,
            finish,
            metrics,
            workflows=self.workflows,
        )
        try:
            graph_output = await (
                self.agent.resume(ctx, approval.id, approval.position)
                if approval
                else self.agent.invoke(ctx)
            )
            if graph_output.get("__interrupt__") and self.workflows:
                position = graph_output["google_position"]
                async with self.transaction() as db:
                    current = await repository.get_owned(db, ctx.run.user_id, ctx.run.id, lock=True)
                    if current.status != "running":
                        return outcome(current.status, current.error_code)
                    pending = await self.workflows.latest(db, ctx.run.id, position)
                    workflow = await db.get(GoogleWorkflow, ctx.run.id)
                    if not pending or not workflow:
                        raise ChatError("approval_not_found", 404)
                    workflow.position = position
                    current.status = "approval_wait"
                    current.deadline_at = pending.expires_at
                return Terminal(
                    Event(
                        "approval_required",
                        {
                            "run_id": str(ctx.run.id),
                            "approval_id": str(pending.id),
                            "version": pending.version,
                        },
                    )
                )
        except asyncio.CancelledError:
            if result is None or result.event.name != "done":
                raise
            return result
        except Exception:
            if result is None:
                raise
            if result.event.name == "done":
                logger.warning(
                    "Agent post-completion processing failed",
                    extra={"request_id": started.run.request_id},
                )
        if result is None:
            raise ChatError("agent_no_result")
        return result

    async def resume_google(self, approval: Approval) -> RunRead:
        slot = self.acquire_slot()
        try:
            async with self.transaction() as db:
                if not await db.scalar(
                    select(User.is_active)
                    .where(
                        User.id == approval.user_id,
                        User.is_active,
                    )
                    .with_for_update(key_share=True)
                ):
                    raise ChatError("invalid_credentials", 401)
                run = await repository.get_owned(db, approval.user_id, approval.run_id, lock=True)
                workflow = await db.get(GoogleWorkflow, run.id)
                now = datetime.now(UTC)
                stale = run.status in ("interrupted", "failed") or (
                    run.status in ACTIVE and run.deadline_at <= now
                )
                if (
                    run.mode != "google"
                    or not workflow
                    or not (
                        workflow.position == approval.position
                        or (stale and workflow.position + 1 == approval.position)
                    )
                ):
                    return RunRead.model_validate(run)
                if run.status != "approval_wait" and not stale:
                    return RunRead.model_validate(run)
                other = await db.scalar(
                    select(ChatRun.id).where(
                        ChatRun.conversation_id == run.conversation_id,
                        ChatRun.id != run.id,
                        ChatRun.status.in_(ACTIVE),
                        ChatRun.deadline_at > now,
                    )
                )
                if other:
                    raise ChatError("conversation_busy", 409, run_id=other)
                await repository.expire_stale(db, approval.user_id)
                run.status, run.completed_at, run.error_code = "running", None, None
                run.deadline_at = now + timedelta(
                    seconds=repository.total_budget(self.settings, "google") + 5
                )
            data = ChatInput(
                client_request_id=run.client_request_id, mode="agent", message="Google workflow"
            )
            try:
                async with asyncio.timeout(repository.total_budget(self.settings, "google")):
                    await self.generate_agent(
                        repository.Started(run, [], False),
                        data,
                        asyncio.Queue(16),
                        RunMetrics(),
                        approval,
                    )
            except asyncio.CancelledError:
                with CancelScope(shield=True):
                    await self.update_failed(run, "interrupted", "run_interrupted")
                raise
            except Exception as exc:
                code = exc.code if isinstance(exc, ChatError) else "google_resume_failed"
                await self.update_failed(run, "failed", code)
            return await self.status(approval.user_id, approval.run_id)
        finally:
            self.release_slot(slot)

    async def produce(
        self,
        started: repository.Started,
        data: ChatInput,
        queue: asyncio.Queue[Event],
    ) -> Terminal:
        run = started.run
        metrics = RunMetrics()
        try:
            async with asyncio.timeout(repository.total_budget(self.settings, run.mode)):
                return await self.generate(started, data, queue, metrics)
        except asyncio.CancelledError:
            status = await self.update_failed(run, "interrupted", "run_interrupted", metrics)
            return outcome(status, "run_interrupted")
        except TimeoutError:
            code = "agent_timeout" if run.mode == "agent" else "provider_timeout"
        except ChatError as exc:
            code = exc.code
        except SQLAlchemyError:
            code = "database_unavailable"
        except Exception:
            code = "chat_failed"
        status = await self.update_failed(run, "failed", code, metrics)
        return outcome(status, code)

    async def stream(
        self, started: repository.Started, data: ChatInput
    ) -> AsyncGenerator[bytes, None]:
        run = started.run
        queue: asyncio.Queue[Event] = asyncio.Queue(16)
        producer = asyncio.create_task(self.produce(started, data, queue))
        self.tasks[run.id] = producer
        incoming: asyncio.Task[Event] | None = None
        try:
            yield Event(
                "start",
                {
                    "run_id": str(run.id),
                    "user_message_id": str(run.user_message_id),
                    "mode": run.mode,
                },
            ).encode()
            while not producer.done() or not queue.empty():
                incoming = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    (incoming, producer), timeout=10, return_when=asyncio.FIRST_COMPLETED
                )
                if incoming.done() and not incoming.cancelled():
                    event = incoming.result()
                    incoming = None
                    yield event.encode()
                else:
                    incoming.cancel()
                    with suppress(asyncio.CancelledError):
                        await incoming
                    incoming = None
                    if not done:
                        yield b": keep-alive\n\n"
            try:
                terminal = producer.result()
            except asyncio.CancelledError:
                # Explicit cancellation can win before the producer starts.
                try:
                    read = await self.status(run.user_id, run.id)
                    terminal = outcome(read.status, read.error_code)
                except ChatError:
                    terminal = outcome("interrupted", "run_interrupted")
                except SQLAlchemyError:
                    terminal = outcome("failed", "database_unavailable")
            if terminal.sources is not None:
                yield Event(
                    "sources",
                    {
                        "sources": [source.model_dump(mode="json") for source in terminal.sources],
                    },
                ).encode()
            yield terminal.event.encode()
        finally:
            with CancelScope(shield=True):
                if incoming and not incoming.done():
                    incoming.cancel()
                    with suppress(asyncio.CancelledError):
                        await incoming
                if not producer.done():
                    if not producer.cancelling():
                        producer.cancel()
                    with suppress(asyncio.CancelledError):
                        await asyncio.shield(producer)
                if producer.cancelled():
                    await self.update_failed(run, "interrupted", "run_interrupted")
                self.tasks.pop(run.id, None)


def outcome(status: str, code: str | None) -> Terminal:
    if status == "cancelled":
        return Terminal(Event("cancelled", {"code": "user_cancelled"}))
    if status in ("unknown", "completed"):
        return Terminal(Event("error", {"code": "run_status_unconfirmed", "status": "unknown"}))
    return Terminal(Event("error", {"code": code or "run_interrupted", "status": status}))
