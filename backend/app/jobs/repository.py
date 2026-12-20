import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.documents.chunker import Chunk
from app.documents.models import Document, DocumentChunk, DocumentStatus
from app.jobs.models import IngestionJob


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    document_id: UUID
    user_id: UUID
    storage_key: UUID
    content_type: str
    token: UUID


async def database_time(db: AsyncSession) -> datetime:
    timestamp: datetime = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    return timestamp.astimezone(UTC)


def terminal(job: IngestionJob, document: Document, code: str, *, retryable: bool) -> None:
    job.status = "failed"
    job.error_code = document.error_code = code
    job.retryable = retryable
    job.lease_token = job.lease_expires_at = None
    document.status = DocumentStatus.failed


async def claim_next(db: AsyncSession, lease_seconds: int) -> Claim | None:
    async with db.begin():
        job = await db.scalar(
            select(IngestionJob)
            .where(
                or_(
                    and_(
                        IngestionJob.status == "pending",
                        IngestionJob.next_run_at <= func.clock_timestamp(),
                    ),
                    and_(
                        IngestionJob.status == "running",
                        IngestionJob.lease_expires_at <= func.clock_timestamp(),
                    ),
                )
            )
            .order_by(IngestionJob.next_run_at, IngestionJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        document = await db.get_one(Document, job.document_id)
        if job.attempts >= job.max_attempts:
            terminal(job, document, "retry_exhausted", retryable=True)
            return None
        token = uuid4()
        expires_at = await database_time(db) + timedelta(seconds=lease_seconds)
        job.attempts += 1
        job.status = "running"
        job.lease_token = token
        job.lease_expires_at = expires_at
        document.status = DocumentStatus.processing
        document.error_code = job.error_code = None
        return Claim(
            job.id,
            document.id,
            document.user_id,
            document.storage_key,
            document.content_type,
            token,
        )


def matching_lease(claim: Claim) -> tuple[ColumnElement[bool], ...]:
    return (
        IngestionJob.id == claim.job_id,
        IngestionJob.status == "running",
        IngestionJob.lease_token == claim.token,
        IngestionJob.lease_expires_at > func.clock_timestamp(),
    )


async def renew(db: AsyncSession, claim: Claim, lease_seconds: int) -> bool:
    async with db.begin():
        result = await db.execute(
            update(IngestionJob)
            .where(*matching_lease(claim))
            .values(lease_expires_at=func.clock_timestamp() + timedelta(seconds=lease_seconds))
            .returning(IngestionJob.id)
        )
        return result.scalar_one_or_none() is not None


async def locked_claim(db: AsyncSession, claim: Claim) -> IngestionJob | None:
    job = await db.scalar(
        select(IngestionJob).where(IngestionJob.id == claim.job_id).with_for_update()
    )
    if (
        job is None
        or job.status != "running"
        or job.lease_token != claim.token
        or job.lease_expires_at is None
        or job.lease_expires_at <= await database_time(db)
    ):
        return None
    return job


async def publish(
    db: AsyncSession,
    claim: Claim,
    chunks: Sequence[Chunk],
    vectors: Sequence[list[float]],
    page_count: int | None,
    model: str,
    revision: str,
) -> bool:
    if not chunks or len(chunks) != len(vectors):
        raise ValueError("Publication requires the complete chunk and vector set")
    async with db.begin():
        job = await locked_claim(db, claim)
        if job is None:
            return False
        document = await db.get_one(Document, job.document_id)
        await db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.document_id == job.document_id, DocumentChunk.user_id == job.user_id
            )
        )
        db.add_all(
            [
                DocumentChunk(
                    document_id=job.document_id,
                    user_id=job.user_id,
                    chunk_index=chunk.index,
                    page_number=chunk.page_number,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    embedding=vector,
                    embedding_model=model,
                    embedding_revision=revision,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
        )
        document.chunk_count = len(chunks)
        document.page_count = page_count
        document.status = DocumentStatus.ready
        document.error_code = job.error_code = None
        job.status = "succeeded"
        job.retryable = False
        job.lease_token = job.lease_expires_at = None
        return True


async def record_failure(db: AsyncSession, claim: Claim, code: str, *, transient: bool) -> bool:
    async with db.begin():
        job = await locked_claim(db, claim)
        if job is None:
            return False
        document = await db.get_one(Document, job.document_id)
        if transient and job.attempts < job.max_attempts:
            delay = min(120, 2**job.attempts) + random.uniform(0, 1)
            job.next_run_at = await database_time(db) + timedelta(seconds=delay)
            job.status = "pending"
            job.error_code = code
            job.lease_token = job.lease_expires_at = None
            document.status = DocumentStatus.pending
        else:
            terminal(job, document, code, retryable=transient)
        return True
