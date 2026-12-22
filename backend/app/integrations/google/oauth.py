import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.approvals.models import ActionExecution, Approval
from app.audit.service import record
from app.db.models import User
from app.integrations.google.client import IDENTITY_URL, REVOKE_URL, TOKEN_URL
from app.integrations.google.credentials import Credentials, owned, token_fields
from app.integrations.google.scopes import IDENTITY, SCOPES, Capability
from app.integrations.models import Integration, OAuthState
from app.rag.errors import ChatError
from app.rag.repository import bound_sql

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class OAuth:
    def __init__(self, credentials: Credentials) -> None:
        self.credentials = credentials

    def return_origin(self, origin: str | None) -> str:
        settings = self.credentials.settings
        default = settings.google_return_origin
        # Only local development can switch ports. Never redirect to a callback parameter.
        if not origin or origin not in settings.cors_origins:
            return default
        base = urlsplit(default)
        if base.scheme != "http" or base.hostname not in ("localhost", "127.0.0.1"):
            return default
        try:
            port = urlsplit(origin).port
        except ValueError:
            return default
        if port and origin == f"http://{base.hostname}:{port}":
            return origin
        return default

    async def start(
        self, user: UUID, scopes: list[Capability], request_id: str, origin: str | None = None
    ) -> tuple[str, str]:
        store = self.credentials
        if not store.settings.google_integration_enabled:
            raise ChatError("google_not_configured")
        if not store.settings.google_external_writes_enabled and any(
            scope in ("gmail_send", "calendar_write") for scope in scopes
        ):
            raise ChatError("google_writes_disabled", 403)
        state, browser, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        hashed = digest(state)
        now = datetime.now(UTC)
        async with store.sessions.begin() as db:
            await bound_sql(db, store.settings)
            if not await db.scalar(
                select(User.is_active)
                .where(User.id == user, User.email_verified_at.is_not(None))
                .with_for_update(key_share=True)
            ):
                raise ChatError("invalid_credentials", 401)
            await db.execute(delete(OAuthState).where(OAuthState.user_id == user))
            existing = await db.scalar(select(Integration).where(Integration.user_id == user))
            db.add(
                OAuthState(
                    state_hash=hashed,
                    browser_hash=digest(browser),
                    user_id=user,
                    sealed_verifier=store.vault.seal(
                        {"verifier": verifier, "return_origin": self.return_origin(origin)}, hashed
                    ),
                    redirect_uri=store.settings.google_redirect_uri,
                    integration_id=existing.id if existing else None,
                    epoch=existing.epoch if existing else None,
                    expires_at=now + timedelta(seconds=store.settings.oauth_state_ttl_seconds),
                )
            )
            record(db, user, "google_oauth_started", request_id=request_id)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        params = urlencode(
            {
                "client_id": store.settings.google_client_id,
                "redirect_uri": store.settings.google_redirect_uri,
                "response_type": "code",
                "scope": " ".join(sorted({*IDENTITY, *(SCOPES[item] for item in scopes)})),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "access_type": "offline",
                "include_granted_scopes": "true",
                "prompt": "consent",
            }
        )
        return f"{AUTHORIZE_URL}?{params}", browser

    async def callback(
        self,
        state: str,
        browser: str,
        redirect_uri: str,
        code: str | None,
        denied: bool,
        request_id: str,
    ) -> tuple[str, str]:
        store = self.credentials
        if not store.settings.google_integration_enabled:
            raise ChatError("google_not_configured")
        if redirect_uri != store.settings.google_redirect_uri or not (
            32 <= len(state) <= 128 and 32 <= len(browser) <= 128
        ):
            raise ChatError("google_oauth_state_invalid", 400)
        hashed = digest(state)
        async with store.sessions.begin() as db:
            await bound_sql(db, store.settings)
            item = await db.get(OAuthState, hashed, with_for_update=True)
            if (
                item is None
                or item.expires_at <= datetime.now(UTC)
                or item.redirect_uri != redirect_uri
                or not hmac.compare_digest(item.browser_hash, digest(browser))
                or not await db.scalar(
                    select(User.is_active).where(
                        User.id == item.user_id, User.email_verified_at.is_not(None)
                    )
                )
            ):
                raise ChatError("google_oauth_state_invalid", 400)
            await db.delete(item)
        packet = store.vault.open(item.sealed_verifier, hashed)
        origin = self.return_origin(packet.get("return_origin"))
        try:
            await self.complete(item, packet["verifier"], code, denied, request_id)
        except ChatError as exc:
            return origin, exc.code
        return origin, "connected"

    async def complete(
        self, item: OAuthState, verifier: str, code: str | None, denied: bool, request_id: str
    ) -> None:
        store = self.credentials
        if denied or not code:
            async with store.sessions.begin() as db:
                record(db, item.user_id, "google_oauth_denied", request_id=request_id)
            raise ChatError("google_oauth_denied" if denied else "google_oauth_code_missing", 400)
        tokens = await store.http.request(
            "POST",
            TOKEN_URL,
            form={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": item.redirect_uri,
                "client_id": store.settings.google_client_id,
                "client_secret": store.secret(),
                "code_verifier": str(verifier),
            },
        )
        access, refresh, expires = token_fields(tokens)
        if not isinstance(tokens.get("scope"), str):
            raise ChatError("google_scope_missing", 403)
        scopes = sorted(set(tokens["scope"].split()))
        userinfo = await store.http.request("GET", IDENTITY_URL, token=access, read=True)
        subject, email = userinfo.get("sub"), userinfo.get("email")
        if (
            not isinstance(subject, str)
            or not subject
            or len(subject) > 128
            or not isinstance(email, str)
            or userinfo.get("email_verified") is not True
        ):
            raise ChatError("google_identity_unverified", 403)
        try:
            email = validate_email(email, check_deliverability=False).normalized
        except EmailNotValidError as exc:
            raise ChatError("google_identity_unverified", 403) from exc
        try:
            async with store.sessions.begin() as db:
                await bound_sql(db, store.settings)
                if not await db.scalar(
                    select(User.is_active)
                    .where(User.id == item.user_id, User.email_verified_at.is_not(None))
                    .with_for_update(key_share=True)
                ):
                    raise ChatError("google_identity_unverified", 403)
                row = await db.scalar(
                    select(Integration).where(Integration.user_id == item.user_id).with_for_update()
                )
                if row:
                    if (
                        row.id != item.integration_id
                        or row.epoch != item.epoch
                        or row.google_subject != subject
                    ):
                        raise ChatError("google_account_mismatch", 409)
                    refresh = refresh or (
                        store.vault.open(row.credentials, str(row.id)).get("refresh")
                        if row.credentials
                        else None
                    )
                    row.epoch += 1
                    row.refresh_claim = row.refresh_until = None
                elif item.integration_id is None:
                    row = Integration(
                        id=uuid4(), user_id=item.user_id, google_subject=subject, epoch=1
                    )
                    db.add(row)
                else:
                    raise ChatError("google_account_mismatch", 409)
                if not refresh:
                    raise ChatError("google_refresh_token_missing", 409)
                row.email, row.scopes, row.status = email, scopes, "active"
                row.credentials = store.vault.seal(
                    {"access": access, "refresh": refresh}, str(row.id)
                )
                row.token_expires = expires
                record(
                    db,
                    item.user_id,
                    "google_account_connected",
                    request_id=request_id,
                    integration_id=row.id,
                )
                record(
                    db,
                    item.user_id,
                    "google_scopes_granted",
                    request_id=request_id,
                    integration_id=row.id,
                )
        except IntegrityError as exc:
            raise ChatError("google_account_already_linked", 409) from exc

    async def disconnect(self, user: UUID, integration: UUID, request_id: str) -> str:
        store = self.credentials
        revoke = None
        async with store.sessions.begin() as db:
            await bound_sql(db, store.settings)
            row = await owned(db, user, integration, lock=True)
            if row.credentials:
                try:
                    values = store.vault.open(row.credentials, str(row.id))
                    revoke = values.get("refresh") or values.get("access")
                except ChatError:
                    pass
            row.status, row.credentials, row.token_expires = "disconnected", None, None
            row.scopes, row.epoch = [], row.epoch + 1
            row.refresh_claim = row.refresh_until = None
            await db.execute(
                update(Approval)
                .where(
                    Approval.integration_id == integration,
                    Approval.user_id == user,
                    Approval.status.in_(("pending", "approved")),
                    Approval.id.not_in(select(ActionExecution.approval_id)),
                )
                .values(status="cancelled", decided_at=datetime.now(UTC))
            )
            await db.execute(delete(OAuthState).where(OAuthState.user_id == user))
            record(
                db, user, "google_disconnected", request_id=request_id, integration_id=integration
            )
        if not revoke:
            return "unavailable"
        try:
            await store.http.request("POST", REVOKE_URL, form={"token": str(revoke)}, empty=True)
        except ChatError:
            async with store.sessions.begin() as db:
                record(
                    db,
                    user,
                    "google_revocation_failed",
                    request_id=request_id,
                    integration_id=integration,
                )
            return "failed"
        return "revoked"
