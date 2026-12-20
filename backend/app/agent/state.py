from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from operator import add
from typing import Annotated, Any, NotRequired, TypedDict
from uuid import UUID

from langchain_core.messages import BaseMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.model import Call, ToolModel
from app.approvals.service import Workflows
from app.core.config import Settings
from app.memory.service import MemoryService
from app.observability.chat import RunMetrics
from app.rag.schemas import Source
from app.rag.service import KnowledgeSearch
from app.runs.events import Event
from app.runs.models import ChatRun
from app.runs.repository import Started
from app.runs.schemas import ChatInput


class AgentState(TypedDict):
    version: int
    run_id: str
    conversation_id: str
    user_message_id: str
    model_calls: int
    tool_calls: int
    steps: int
    pending: list[str]
    receipts: Annotated[list[str], add]
    sources: list[str]
    memories: list[str]
    status: str
    error: str | None
    google_position: NotRequired[int]
    google_anchor: NotRequired[str | None]
    google_decision: NotRequired[str]
    google_summary: NotRequired[list[str]]


@dataclass
class AgentContext:
    start: Started
    input: ChatInput
    settings: Settings
    db: async_sessionmaker[AsyncSession]
    knowledge: KnowledgeSearch
    memory: MemoryService
    model: ToolModel
    emit: Callable[[Event], Awaitable[None]]
    finalize: Callable[[str, list[Source], list[Source], bool], Awaitable[None]]
    metrics: RunMetrics
    workflows: Workflows | None = None
    messages: list[BaseMessage] = field(default_factory=list)
    pending: list[Call] = field(default_factory=list)
    provider_call_ids: set[str] = field(default_factory=set)
    sources: list[Source] = field(default_factory=list)
    memory_ids: set[UUID] = field(default_factory=set)
    memory_context_bytes: int = 0
    write_results: list[dict[str, Any]] = field(default_factory=list)
    answer: str = ""
    tokens: tuple[int, int] | None = None
    knowledge_empty: bool = False

    @property
    def run(self) -> ChatRun:
        return self.start.run
