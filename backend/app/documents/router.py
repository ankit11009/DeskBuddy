from collections.abc import AsyncGenerator, Callable, Coroutine
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.responses import Response

from app.auth.dependencies import current_user
from app.core.config import Settings
from app.core.errors import error_response
from app.db.models import User
from app.db.session import get_db
from app.documents import service
from app.documents.errors import DocumentError
from app.documents.models import DocumentStatus
from app.documents.schemas import DocumentPage, DocumentRead


class DocumentRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handle(request)
            except DocumentError as exc:
                return error_response(request, exc.status, exc.code, str(exc))
            except SQLAlchemyError:
                return error_response(
                    request,
                    503,
                    "database_unavailable",
                    "Document data is temporarily unavailable.",
                )

        return route


router = APIRouter(prefix="/documents", tags=["documents"], route_class=DocumentRoute)
Owner = Annotated[User, Depends(current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


def settings_for(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


Configuration = Annotated[Settings, Depends(settings_for)]


class BodyTooLarge(MultiPartException):
    pass


async def bounded_body(request: Request, limit: int) -> AsyncGenerator[bytes, None]:
    received = 0
    async for part in request.stream():
        received += len(part)
        if received > limit:
            raise BodyTooLarge("Request exceeds upload limit")
        yield part


@router.post(
    "",
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    },
                }
            },
        }
    },
)
async def upload(
    request: Request, user: Owner, db: Database, settings: Configuration
) -> DocumentRead:
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "multipart/form-data":
        raise DocumentError("invalid_upload", "Send one multipart file.", 415)
    limit = settings.max_upload_size_mb * 1024**2 + 64 * 1024
    # Release the connection used for authentication before reading a slow client upload.
    user_id = user.id
    await db.rollback()
    parser = MultiPartParser(
        request.headers, bounded_body(request, limit), max_files=1, max_fields=0
    )
    try:
        form = await parser.parse()
    except BodyTooLarge as exc:
        raise DocumentError("upload_too_large", "The file exceeds the upload limit.", 413) from exc
    except MultiPartException as exc:
        raise DocumentError("invalid_upload", "Send one valid multipart file.", 400) from exc
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise DocumentError("invalid_upload", "Send one multipart file named file.", 400)
        return await service.upload(db, settings, user_id, file.file, file.filename)
    finally:
        await form.close()


@router.get("")
async def listing(
    user: Owner,
    db: Database,
    settings: Configuration,
    status: DocumentStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> DocumentPage:
    return await service.listing(db, settings, user.id, status, limit, offset, q=q)


@router.get("/{document_id}")
async def detail(document_id: UUID, user: Owner, db: Database) -> DocumentRead:
    return await service.detail(db, user.id, document_id)


@router.delete("/{document_id}", status_code=204)
async def delete(document_id: UUID, user: Owner, db: Database, settings: Configuration) -> None:
    await service.delete(db, settings, user.id, document_id)


@router.post("/{document_id}/retry", status_code=202)
async def retry(
    document_id: UUID, user: Owner, db: Database, settings: Configuration
) -> DocumentRead:
    return await service.retry(db, settings, user.id, document_id)
