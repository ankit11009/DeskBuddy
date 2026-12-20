import logging
from datetime import UTC, datetime
from typing import BinaryIO
from uuid import UUID, uuid4

from anyio.to_thread import run_sync
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.documents import repository
from app.documents.errors import DocumentError
from app.documents.models import Document, DocumentStatus
from app.documents.schemas import DocumentPage, DocumentRead
from app.jobs.models import IngestionJob
from app.storage.local import LocalStorage, safe_filename

logger = logging.getLogger(__name__)


def can_retry(document: Document, retryable: bool) -> bool:
    # A repaired model installation can process the original file without reuploading.
    return document.status == DocumentStatus.failed and (
        retryable or document.error_code == "model_initialization"
    )


def read(document: Document, retryable: bool = False) -> DocumentRead:
    return DocumentRead.model_validate(
        {
            **{
                field: getattr(document, field)
                for field in DocumentRead.model_fields
                if field != "retryable"
            },
            "retryable": can_retry(document, retryable),
        }
    )


async def purge_unreferenced(db: AsyncSession, storage: LocalStorage, key: UUID) -> bool:
    await repository.lock_storage_key(db, key)
    exists = await db.scalar(select(Document.id).where(Document.storage_key == key))
    if exists is not None:
        return False
    await run_sync(storage.remove, key)
    return True


async def cleanup(db: AsyncSession, storage: LocalStorage, key: UUID) -> None:
    try:
        await db.rollback()
        async with db.begin():
            await purge_unreferenced(db, storage, key)
    except (OSError, SQLAlchemyError):
        logger.warning("Document storage cleanup deferred")


async def upload(
    db: AsyncSession, settings: Settings, user_id: UUID, file: BinaryIO, filename: str | None
) -> DocumentRead:
    storage = LocalStorage(settings.document_storage_path)
    key = uuid4()
    name = safe_filename(filename)
    try:
        await repository.lock_quota(db, user_id)
        if await repository.active_count(db, user_id) >= settings.max_user_pending_jobs:
            raise DocumentError("job_limit", "Your document processing queue is full.", 429)
        await repository.lock_storage_key(db, key)
        stored = await run_sync(
            storage.write, file, key, name, settings.max_upload_size_mb * 1024**2
        )
        duplicate = await db.scalar(
            select(Document.id).where(
                Document.user_id == user_id, Document.checksum == stored.checksum
            )
        )
        if duplicate:
            raise DocumentError("duplicate_document", "You already uploaded this file.", 409)
        used = await db.scalar(
            select(func.sum(Document.size_bytes)).where(Document.user_id == user_id)
        )
        if (used or 0) + stored.size > settings.max_user_storage_mb * 1024**2:
            raise DocumentError("storage_limit", "Your document storage quota is full.", 413)
        document = Document(
            id=uuid4(),
            user_id=user_id,
            storage_key=key,
            filename=name,
            content_type=stored.content_type,
            checksum=stored.checksum,
            size_bytes=stored.size,
        )
        db.add(document)
        await db.flush()
        db.add(
            IngestionJob(
                document_id=document.id, user_id=user_id, max_attempts=settings.job_max_attempts
            )
        )
        result = read(document)
        await db.commit()
        return result
    except UnicodeDecodeError as exc:
        raise DocumentError("invalid_text", "The file must contain UTF-8 text.", 415) from exc
    except OSError as exc:
        await cleanup(db, storage, key)
        raise DocumentError("storage_unavailable", "Document storage is unavailable.", 503) from exc
    except (DocumentError, SQLAlchemyError):
        await cleanup(db, storage, key)
        raise


async def detail(db: AsyncSession, user_id: UUID, document_id: UUID) -> DocumentRead:
    document = await repository.owned(db, user_id, document_id)
    retryable = await db.scalar(
        select(IngestionJob.retryable).where(
            IngestionJob.document_id == document_id, IngestionJob.user_id == user_id
        )
    )
    return read(document, bool(retryable))


async def listing(
    db: AsyncSession,
    settings: Settings,
    user_id: UUID,
    status: DocumentStatus | None,
    limit: int,
    offset: int,
    *,
    q: str | None = None,
) -> DocumentPage:
    filters = [Document.user_id == user_id]
    if status is not None:
        filters.append(Document.status == status)
    if q and (term := q.strip()):
        filters.append(Document.filename.icontains(term, autoescape=True))
    total = await db.scalar(select(func.count()).select_from(Document).where(*filters))
    rows = await db.execute(
        select(Document, IngestionJob.retryable)
        .join(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(*filters)
        .order_by(Document.created_at.desc(), Document.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return DocumentPage(
        items=[read(document, retryable) for document, retryable in rows],
        total=total or 0,
        active_count=await repository.active_count(db, user_id),
        max_upload_bytes=settings.max_upload_size_mb * 1024**2,
    )


async def delete(db: AsyncSession, settings: Settings, user_id: UUID, document_id: UUID) -> None:
    await repository.locked_job(db, user_id, document_id)
    document = await repository.owned(db, user_id, document_id)
    key = document.storage_key
    await db.delete(document)
    await db.commit()
    await cleanup(db, LocalStorage(settings.document_storage_path), key)


async def retry(
    db: AsyncSession, settings: Settings, user_id: UUID, document_id: UUID
) -> DocumentRead:
    await repository.lock_quota(db, user_id)
    job = await repository.locked_job(db, user_id, document_id)
    document = await repository.owned(db, user_id, document_id)
    if job.status != "failed" or not can_retry(document, job.retryable):
        raise DocumentError("retry_unavailable", "This document cannot be retried.", 409)
    if await repository.active_count(db, user_id) >= settings.max_user_pending_jobs:
        raise DocumentError("job_limit", "Your document processing queue is full.", 429)
    job.status = "pending"
    job.attempts = 0
    job.max_attempts = settings.job_max_attempts
    job.next_run_at = datetime.now(UTC)
    job.error_code = document.error_code = None
    job.retryable = False
    document.status = DocumentStatus.pending
    await db.flush()
    await db.refresh(document)
    result = read(document)
    await db.commit()
    return result
