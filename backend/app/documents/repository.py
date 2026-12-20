from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.documents.errors import DocumentError
from app.documents.models import Document
from app.jobs.models import IngestionJob


async def lock_quota(db: AsyncSession, user_id: UUID) -> None:
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())


async def lock_storage_key(db: AsyncSession, key: UUID) -> None:
    lock_id = int.from_bytes(key.bytes[:8], "big", signed=True)
    await db.execute(select(func.pg_advisory_xact_lock(lock_id)))


async def owned(db: AsyncSession, user_id: UUID, document_id: UUID) -> Document:
    document = await db.scalar(
        select(Document).where(Document.id == document_id, Document.user_id == user_id)
    )
    if document is None:
        raise DocumentError("document_not_found", "Document not found.", 404)
    return document


async def locked_job(db: AsyncSession, user_id: UUID, document_id: UUID) -> IngestionJob:
    job = await db.scalar(
        select(IngestionJob)
        .where(IngestionJob.document_id == document_id, IngestionJob.user_id == user_id)
        .with_for_update()
    )
    if job is None:
        raise DocumentError("document_not_found", "Document not found.", 404)
    return job


async def active_count(db: AsyncSession, user_id: UUID) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(IngestionJob)
            .where(IngestionJob.user_id == user_id, IngestionJob.status.in_(["pending", "running"]))
        )
    ) or 0
