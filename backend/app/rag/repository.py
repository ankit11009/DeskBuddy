import re
from typing import cast
from uuid import UUID

from sqlalchemy import Select, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.documents.models import Document, DocumentChunk, DocumentStatus
from app.rag.errors import ChatError
from app.rag.schemas import Candidate, Source

type PassageRow = tuple[UUID, UUID, str, int | None, str, float]

STACK_QUERY = re.compile(r"\b(?:tools?|tech|technology|software)[\s-]*stacks?\b", re.I)
STACK_TERMS = ("technical skills", "programming languages", "technologies", "frameworks", "devops")


async def bound_sql(db: AsyncSession, settings: Settings) -> None:
    timeout = str(round(settings.rag_sql_timeout_seconds * 1000))
    await db.execute(
        select(
            func.set_config("statement_timeout", timeout, True),
            func.set_config("lock_timeout", timeout, True),
        )
    )


async def validate_filter(db: AsyncSession, user_id: UUID, document_ids: list[UUID]) -> None:
    if document_ids:
        owned = await db.scalars(
            select(Document.id).where(Document.user_id == user_id, Document.id.in_(document_ids))
        )
        if set(owned) != set(document_ids):
            raise ChatError("document_not_found", 404)


def scoped[*Columns](
    query: Select[*Columns], user_id: UUID, document_ids: list[UUID], model: str, revision: str
) -> Select[*Columns]:
    # Select individual passage fields in callers so embedding vectors never leave PostgreSQL.
    query = query.join(
        Document,
        (Document.id == DocumentChunk.document_id) & (Document.user_id == DocumentChunk.user_id),
    ).where(
        Document.user_id == user_id,
        DocumentChunk.user_id == user_id,
        Document.status == DocumentStatus.ready,
        DocumentChunk.embedding_model == model,
        DocumentChunk.embedding_revision == revision,
    )
    if document_ids:
        query = query.where(Document.id.in_(document_ids))
    return query


async def has_ready_passages(
    db: AsyncSession, user_id: UUID, document_ids: list[UUID], model: str, revision: str
) -> bool:
    query = scoped(select(DocumentChunk.id), user_id, document_ids, model, revision)
    return bool(await db.scalar(select(query.exists())))


async def semantic(
    db: AsyncSession,
    user_id: UUID,
    document_ids: list[UUID],
    model: str,
    revision: str,
    vector: list[float],
    limit: int,
    max_distance: float,
) -> list[Candidate]:
    distance = DocumentChunk.embedding.cosine_distance(vector)
    projection = select(
        DocumentChunk.id,
        DocumentChunk.document_id,
        Document.filename,
        DocumentChunk.page_number,
        DocumentChunk.content,
        distance.label("distance"),
    )
    query = scoped(projection, user_id, document_ids, model, revision)
    rows = await db.execute(
        query.where(distance <= max_distance).order_by(distance, DocumentChunk.id).limit(limit)
    )
    return [
        Candidate(chunk, doc, filename, page, content, semantic_distance=float(distance))
        for chunk, doc, filename, page, content, distance in (
            cast(PassageRow, tuple(row)) for row in rows
        )
    ]


async def keyword(
    db: AsyncSession,
    user_id: UUID,
    document_ids: list[UUID],
    model: str,
    revision: str,
    text: str,
    limit: int,
) -> list[Candidate]:
    common_words = {
        "a",
        "an",
        "and",
        "are",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "has",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "should",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
    }
    words = dict.fromkeys(
        word.rstrip(".:-")
        for word in re.findall(r"\w[\w.:-]{0,70}", text.casefold())
        if word not in common_words
    )
    if STACK_QUERY.search(text):
        words = dict.fromkeys((*STACK_TERMS, *words))
    expression = " OR ".join(f'"{word}"' for word in list(words)[:30] if word)
    if not expression:
        return []
    terms = func.websearch_to_tsquery(literal_column("'simple'::regconfig"), expression)
    relevance = func.ts_rank_cd(DocumentChunk.search_vector, terms)
    projection = select(
        DocumentChunk.id,
        DocumentChunk.document_id,
        Document.filename,
        DocumentChunk.page_number,
        DocumentChunk.content,
        relevance.label("relevance"),
    )
    query = scoped(projection, user_id, document_ids, model, revision)
    rows = await db.execute(
        query.where(DocumentChunk.search_vector.bool_op("@@")(terms))
        .order_by(relevance.desc(), DocumentChunk.id)
        .limit(limit)
    )
    return [
        Candidate(chunk, doc, filename, page, content, keyword_rank=float(relevance))
        for chunk, doc, filename, page, content, relevance in (
            cast(PassageRow, tuple(row)) for row in rows
        )
    ]


async def lock_live_sources(db: AsyncSession, user_id: UUID, sources: list[Source]) -> bool:
    if not sources:
        return True
    doc_ids = {source.document_id for source in sources}
    docs = await db.scalars(
        select(Document.id)
        .where(
            Document.user_id == user_id,
            Document.id.in_(doc_ids),
            Document.status == DocumentStatus.ready,
        )
        .order_by(Document.id)
        .with_for_update(read=True, of=Document)
    )
    if set(docs) != doc_ids:
        return False
    chunk_ids = {source.chunk_id for source in sources}
    chunks = await db.scalars(
        select(DocumentChunk.id).where(
            DocumentChunk.user_id == user_id, DocumentChunk.id.in_(chunk_ids)
        )
    )
    return set(chunks) == chunk_ids
