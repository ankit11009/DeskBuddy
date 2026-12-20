from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service, verification
from app.auth.dependencies import current_user
from app.auth.mailer import CodeSender, delivery_mode
from app.auth.schemas import AccessToken, Credentials, Registration, VerifyEmail
from app.db.models import User
from app.db.session import get_db
from app.integrations.google.cookie import clear_oauth_cookie
from app.rag.errors import ChatError

router = APIRouter(prefix="/auth", tags=["auth"])


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin not in request.app.state.settings.cors_origins:
        raise HTTPException(403, "Origin not allowed")


def set_refresh_cookie(response: Response, token: str, request: Request) -> None:
    settings = request.app.state.settings
    response.set_cookie(
        "refresh_token",
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/api/v1/auth",
        max_age=settings.refresh_token_days * 86400,
    )


def code_sender(request: Request) -> CodeSender:
    sender: CodeSender | None = request.app.state.email_sender
    if sender is None:
        raise ChatError("email_delivery_unavailable", 503)
    return sender


Database = Annotated[AsyncSession, Depends(get_db)]
Sender = Annotated[CodeSender, Depends(code_sender)]
Owner = Annotated[User, Depends(current_user)]


@router.post("/register", status_code=201)
async def register(data: Registration, db: Database) -> None:
    await service.register(db, data.email, data.full_name, data.password)


@router.post("/verification/resend", status_code=202)
async def resend(
    request: Request, user: Owner, db: Database, sender: Sender
) -> dict[str, str]:
    user_id = user.id
    await db.rollback()
    settings = request.app.state.settings
    await verification.resend(db, user_id, settings, sender)
    return {"delivery": delivery_mode(settings, sender)}


@router.post("/verification/confirm", status_code=204)
async def confirm(data: VerifyEmail, request: Request, user: Owner, db: Database) -> None:
    user_id = user.id
    await db.rollback()
    await verification.verify(db, user_id, data.code, request.app.state.settings)


@router.post("/login", response_model=AccessToken)
async def login(
    data: Credentials,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AccessToken:
    access, refresh = await service.login(
        db, str(data.email), data.password, request.app.state.settings
    )
    set_refresh_cookie(response, refresh, request)
    clear_oauth_cookie(response, request.app.state.settings.cookie_secure)
    return AccessToken(access_token=access)


@router.post("/refresh", response_model=AccessToken)
async def refresh(
    request: Request, response: Response, db: Annotated[AsyncSession, Depends(get_db)]
) -> AccessToken:
    check_origin(request)
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(401, "Invalid credentials")
    access, refresh_token = await service.rotate(db, token, request.app.state.settings)
    set_refresh_cookie(response, refresh_token, request)
    return AccessToken(access_token=access)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, db: Annotated[AsyncSession, Depends(get_db)]
) -> None:
    check_origin(request)
    token = request.cookies.get("refresh_token")
    if token:
        await service.logout(db, token)
    response.delete_cookie("refresh_token", path="/api/v1/auth")
    clear_oauth_cookie(response, request.app.state.settings.cookie_secure)
