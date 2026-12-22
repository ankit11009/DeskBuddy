from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.agent.tools.schemas import ApprovedAction
from app.integrations.schemas import GoogleRequest
from app.memory.policy import validate_content
from app.rag.context import Mode


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    client_request_id: UUID
    message: str = Field(min_length=1, max_length=12000)
    mode: Mode = "general"
    document_ids: list[UUID] = Field(default_factory=list, max_length=30)
    consent_to_external_provider: StrictBool = False
    agent_action: ApprovedAction | None = None
    action_only: StrictBool = False
    use_memory: StrictBool = False
    google: GoogleRequest | None = None

    @model_validator(mode="after")
    def check_memory_action(self) -> "ChatInput":
        if self.action_only and (
            self.mode != "agent" or not self.agent_action or self.use_memory or self.document_ids
        ):
            raise ValueError("An action-only request requires a single confirmed Agent action")
        if self.google and (
            self.mode != "agent" or self.agent_action or self.use_memory or self.document_ids
        ):
            raise ValueError("Use Google operations separately from other Agent operations")
        if self.agent_action and self.agent_action.tool == "save_memory":
            validate_content(self.agent_action.arguments)
        return self


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    conversation_id: UUID
    client_request_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID | None
    status: str
    mode: Mode | Literal["google"]
    provider: str
    model: str
    strategy: str | None
    started_at: datetime | None
    completed_at: datetime | None
    retrieval_ms: int | None
    rerank_ms: int | None
    reranker_degraded: bool | None
    generation_ms: int | None
    first_token_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float | None
    error_code: str | None


class ToolRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    run_id: UUID
    call_id: str
    name: str
    status: str
    safe_result: dict[str, Any]
    duration_ms: int
    created_at: datetime
    completed_at: datetime
