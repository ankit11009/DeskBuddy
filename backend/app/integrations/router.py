from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import current_user
from app.core.request_body import json_body, read_input
from app.db.models import User
from app.db.session import get_db
from app.integrations.google.cookie import clear_oauth_cookie, oauth_cookie
from app.integrations.google.oauth import OAuth
from app.integrations.google.scopes import capabilities
from app.integrations.models import Integration
from app.integrations.schemas import Connect
from app.rag.errors import ChatError

router = APIRouter(prefix="/integrations", tags=["integrations"])
Owner = Annotated[User, Depends(current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


def oauth(request: Request) -> OAuth:
    service: OAuth = request.app.state.google_oauth
    return service


@router.get("")
async def list_integrations(user: Owner, db: Database, request: Request) -> dict[str, object]:
    rows = await db.scalars(select(Integration).where(Integration.user_id == user.id))
    settings = request.app.state.settings
    delivery = "unavailable"
    if request.app.state.email_sender is not None:
        delivery = "local_inbox" if settings.smtp_security == "plain" else "email"
    return {
        "email_verification": {
            "email": user.email,
            "verified": user.email_verified_at is not None,
            "delivery": delivery,
        },
        "enabled": settings.google_integration_enabled,
        "writes_enabled": settings.google_external_writes_enabled,
        "redirect_uri": settings.google_redirect_uri,
        "items": [
            {
                "id": row.id,
                "email": row.email,
                "status": row.status,
                "scopes": row.scopes,
                "capabilities": capabilities(row.scopes),
            }
            for row in rows
        ],
    }


@router.post("/google/connect", openapi_extra=json_body(Connect))
async def connect(
    request: Request, response: Response, user: Owner, db: Database
) -> dict[str, str]:
    if user.email_verified_at is None:
        raise ChatError("email_verification_required", 403)
    user_id = user.id
    await db.rollback()
    data = await read_input(request, Connect, 100)
    service = oauth(request)
    url, browser = await service.start(
        user_id, data.capabilities, request.state.request_id, request.headers.get("origin")
    )
    settings = service.credentials.settings
    name, path = oauth_cookie(settings.cookie_secure)
    response.set_cookie(
        name,
        browser,
        max_age=settings.oauth_state_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=path,
    )
    response.headers["Cache-Control"] = "no-store"
    return {"authorization_url": url}


@router.get("/google/callback")
async def callback(
    request: Request,
    state: Annotated[str, Query(max_length=128)] = "",
    code: Annotated[str | None, Query(max_length=2048)] = None,
    error: Annotated[str | None, Query(max_length=128)] = None,
) -> RedirectResponse:
    service = oauth(request)
    settings = service.credentials.settings
    cookie, _ = oauth_cookie(settings.cookie_secure)
    try:
        if any(
            len(request.query_params.getlist(key)) > 1 for key in ("state", "code", "error")
        ) or (error is not None and code is not None):
            raise ChatError("google_oauth_state_invalid", 400)
        origin, outcome = await service.callback(
            state,
            request.cookies.get(cookie, ""),
            str(request.url.replace(query="")),
            code,
            error is not None,
            request.state.request_id,
        )
    except ChatError as exc:
        origin = settings.google_return_origin
        outcome = exc.code
    response = RedirectResponse(
        f"{origin}/integrations?google={outcome}",
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    if outcome != "google_oauth_state_invalid":
        clear_oauth_cookie(response, settings.cookie_secure)
    return response


@router.delete("/{integration_id}")
async def disconnect(
    integration_id: UUID, user: Owner, db: Database, request: Request
) -> dict[str, str]:
    user_id = user.id
    await db.rollback()
    result = await oauth(request).disconnect(user_id, integration_id, request.state.request_id)
    return {"status": "disconnected", "revocation": result}
