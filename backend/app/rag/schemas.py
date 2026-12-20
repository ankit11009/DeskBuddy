from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Strategy = Literal["semantic", "keyword", "hybrid", "rerank"]


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=12000)
    document_ids: list[UUID] = Field(default_factory=list, max_length=30)
    strategy: Strategy = "hybrid"


class Source(BaseModel):
    source_id: str
    document_id: UUID
    chunk_id: UUID
    filename: str
    page_number: int | None
    excerpt: str


@dataclass(frozen=True)
class Candidate:
    chunk_id: UUID
    document_id: UUID
    filename: str
    page_number: int | None
    content: str
    semantic_distance: float | None = None
    keyword_rank: float | None = None
    fusion_score: float | None = None
    rerank_score: float | None = None

    def source(self, position: int, excerpt: str) -> Source:
        return Source(
            source_id=f"S{position}",
            document_id=self.document_id,
            chunk_id=self.chunk_id,
            filename=self.filename,
            page_number=self.page_number,
            excerpt=excerpt,
        )


@dataclass(frozen=True)
class SearchResult:
    candidates: list[Candidate]
    semantic_count: int
    keyword_count: int
    retrieval_ms: int
    rerank_ms: int | None = None
    degraded: bool = False


class SearchResponse(BaseModel):
    sources: list[Source]
    strategy: Strategy
    degraded: bool
