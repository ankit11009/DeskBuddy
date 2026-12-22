import asyncio
import base64
import hashlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete, select, update

from app.agent.checkpoints import Checkpoints, thread_config
from app.approvals.models import ActionExecution, Approval
from app.auth.security import create_access_token
from app.core.config import Settings
from app.db.models import User
from app.db.session import create_engine, create_session_factory
from app.integrations.google.scopes import SCOPES
from app.integrations.models import Integration, OAuthState
from app.main import create_app
from app.runs.models import ChatRun

API = "/api/v1"
REDIRECT = "http://localhost/api/v1/integrations/google/callback"
ACCOUNT = "owner@example.com"
BODY = "Please confirm the synthetic booking."
FROM = "original@example.com"
SUBJECT = "Synthetic booking"
ROOT = "/api/v1/integrations/google"


class GoogleMock:
    def __init__(self) -> None:
        self.requests = []
        self.sends = 0
        self.inserts = 0
        self.refreshes = 0
        self.subject = "stable-test-google-id"
        self.scopes = list(SCOPES.values())
        self.conflict = False
        self.timeout = False
        self.calendar_timeout = False
        self.mail_rejected = False
        self.refresh_revoked = False
        self.sent = None
        self.event = None
        self.calendar_duplicate = False
        self.revocation_fails = False
        self.busy_hook = None
        self.sent_labels = ["SENT"]
        self.original_access_rejected = False
        self.send_auth_rejected = False
        self.message_headers = []
        self.message_parts = None

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host == "oauth2.googleapis.com" and path == "/token":
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["refresh_token"]:
                self.refreshes += 1
                await asyncio.sleep(0.05)
                if self.refresh_revoked:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(
                    200, json={"access_token": "new-mock-access", "expires_in": 3600}
                )
            return httpx.Response(
                200,
                json={
                    "access_token": "mock-access",
                    "refresh_token": "mock-refresh",
                    "expires_in": 3600,
                    "scope": " ".join(["openid", *self.scopes]),
                },
            )
        if path == "/revoke":
            return httpx.Response(503 if self.revocation_fails else 200)
        if path == "/v1/userinfo":
            return httpx.Response(
                200, json={"sub": self.subject, "email": ACCOUNT, "email_verified": True}
            )
        if path.endswith("/messages/send"):
            self.sends += 1
            if self.send_auth_rejected:
                return httpx.Response(401, json={"error": "rejected access token"})
            if self.mail_rejected:
                return httpx.Response(403, json={"error": "restricted"})
            import json

            raw = json.loads(request.content)
            self.sent = BytesParser(policy=policy.default).parsebytes(
                base64.urlsafe_b64decode(raw["raw"])
            )
            if self.timeout:
                raise httpx.ReadTimeout("synthetic lost acknowledgement", request=request)
            return httpx.Response(
                200, json={"id": "sent1", "threadId": raw.get("threadId", "thread1")}
            )
        if path.endswith("/messages"):
            if (
                self.original_access_rejected
                and request.headers.get("authorization") == "Bearer mock-access"
            ):
                return httpx.Response(401, json={"error": "rejected access token"})
            if "rfc822msgid:" in request.url.params.get("q", ""):
                return httpx.Response(
                    200, json={"messages": [{"id": "sent1"}] if self.sent else []}
                )
            return httpx.Response(
                200, json={"messages": [{"id": "message1"}], "nextPageToken": "page2"}
            )
        if path.endswith("/messages/sent1") and self.sent:
            return httpx.Response(
                200,
                json={
                    "id": "sent1",
                    "threadId": "thread1",
                    "labelIds": self.sent_labels,
                    "raw": base64.urlsafe_b64encode(
                        self.sent.as_bytes(policy=policy.SMTP)
                    ).decode(),
                    "payload": {
                        "headers": [
                            {"name": key, "value": str(value)} for key, value in self.sent.items()
                        ]
                    },
                },
            )
        message = {
            "id": "message1",
            "threadId": "thread1",
            "snippet": "Synthetic booking message",
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "From", "value": FROM},
                    {"name": "Subject", "value": SUBJECT},
                    {"name": "Message-ID", "value": "<parent@example.com>"},
                    *self.message_headers,
                ],
                "parts": [
                    {
                        "mimeType": "text/html",
                        "body": {
                            "data": base64.urlsafe_b64encode(
                                b"<p>Local message</p><script>hidden script</script>"
                            ).decode()
                        },
                    },
                    {
                        "mimeType": "text/plain",
                        "filename": "attachment.txt",
                        "body": {"attachmentId": "opaque"},
                    },
                ],
            },
        }
        if self.message_parts is not None:
            message["payload"]["parts"] = self.message_parts
        if path.endswith("/messages/message1"):
            return httpx.Response(200, json=message)
        if path.endswith("/threads/thread1"):
            return httpx.Response(200, json={"messages": [message]})
        if path.endswith("/freeBusy"):
            import json

            if self.busy_hook:
                await self.busy_hook()
            payload = json.loads(request.content)
            entries = (
                [{"start": payload["timeMin"], "end": payload["timeMax"]}] if self.conflict else []
            )
            return httpx.Response(200, json={"calendars": {"primary": {"busy": entries}}})
        if path.endswith("/primary/events"):
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "calendar1",
                                "summary": "All day",
                                "start": {"date": "2026-12-21"},
                                "end": {"date": "2026-12-22"},
                                "recurringEventId": "series",
                            },
                        ]
                    },
                )
            import json

            self.inserts += 1
            self.event = {**json.loads(request.content), "status": "confirmed"}
            if self.calendar_duplicate:
                return httpx.Response(409, json={"error": "duplicate"})
            if self.calendar_timeout:
                raise httpx.ReadTimeout("synthetic lost acknowledgement", request=request)
            return httpx.Response(200, json=self.event)
        if "/primary/events/" in path:
            return (
                httpx.Response(200, json=self.event) if self.event else httpx.Response(404, json={})
            )
        raise AssertionError(f"Unexpected mock Google path {path}")


@dataclass
class Case:
    mock: GoogleMock
    app: object
    api: httpx.AsyncClient
    db: object
    settings: Settings
    owner: UUID
    other: UUID
    conversation: UUID

    @property
    def headers(self):
        return self.headers_for(self.owner)

    def headers_for(self, user):
        return {"Authorization": f"Bearer {create_access_token(user, self.settings)}"}

    async def connect(self):
        start = await self.api.post(
            ROOT + "/connect", headers=self.headers, json={"capabilities": list(SCOPES)}
        )
        assert start.status_code == 200, start.text
        params = parse_qs(urlsplit(start.json()["authorization_url"]).query)
        landed = await self.api.get(
            ROOT + "/callback", params={"state": params["state"][0], "code": "synth-code"}
        )
        assert landed.status_code == 303 and landed.headers["location"].endswith(
            "google=connected"
        ), landed.headers
        listing = await self.api.get(API + "/integrations", headers=self.headers)
        return listing.json()["items"][0]["id"], params

    async def run(self, integration, *, actions=None, read=None):
        response = await self.api.post(
            f"{API}/conversations/{self.conversation}/chat",
            headers=self.headers,
            json={
                "message": "Synthetic Google workflow",
                "mode": "agent",
                "client_request_id": str(uuid4()),
                "google": {
                    "integration_id": integration,
                    **({"actions": actions} if actions else {"read": read}),
                },
            },
        )
        assert response.status_code == 200, response.text
        return read_sse(response)

    async def resume(self, approval, *, operation="approve", version=1, headers=None):
        return await self.api.post(
            f"{API}/approvals/{approval}/{operation}",
            headers=headers or self.headers,
            json={"version": version},
        )


def read_sse(response):
    import json

    out = {}
    for frame in response.text.split("\n\n"):
        if frame.startswith("event: "):
            name, data = frame.split("\n", 1)
            out[name.removeprefix("event: ")] = json.loads(data.removeprefix("data: "))
    return out


@pytest.fixture
async def google(database_url) -> AsyncIterator[Case]:
    key = Fernet.generate_key().decode()
    settings = Settings(
        database_url=database_url,
        llm_provider="fake",
        google_integration_enabled=True,
        google_external_writes_enabled=True,
        google_client_id="test-client.apps.googleusercontent.com",
        google_client_secret="synthetic-secret",
        google_redirect_uri=REDIRECT,
        integration_encryption_key=key,
    )
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    mock = GoogleMock()
    app = create_app(settings, google_transport=httpx.MockTransport(mock))
    owner, other = uuid4(), uuid4()
    checkpoints = Checkpoints(settings)
    try:
        await (await checkpoints.open()).setup()
        async with sessions.begin() as db:
            for user in (owner, other):
                db.add(
                    User(
                        id=user,
                        email=f"{user.hex}@example.com",
                        full_name="Synthetic Tester",
                        password_hash="unused",
                        email_verified_at=datetime.now(UTC),
                    )
                )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:
                headers = {"Authorization": f"Bearer {create_access_token(owner, settings)}"}
                conversation = UUID(
                    (
                        await client.post(
                            f"{API}/conversations", headers=headers, json={"title": "Google test"}
                        )
                    ).json()["id"]
                )
                yield Case(mock, app, client, sessions, settings, owner, other, conversation)
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id.in_([owner, other])))
        await checkpoints.close()
        await engine.dispose()


def email(body=BODY):
    return {
        "operation": "send_email",
        "recipient": "recipient@example.com",
        "subject": SUBJECT,
        "body": body,
    }


def calendar():
    return {
        "operation": "prepare_calendar_event",
        "title": "Synthetic event",
        "description": "Synthetic details",
        "start": "2026-12-21T09:00:00+05:30",
        "end": "2026-12-21T10:00:00+05:30",
        "timezone": "Asia/Kolkata",
    }


@pytest.mark.parametrize(
    "origin,denied,expected",
    [
        ("http://localhost:3001", False, "http://localhost:3001"),
        ("http://localhost:3001", True, "http://localhost:3001"),
        ("http://localhost:3002", False, "http://localhost:3000"),
        ("http://localhost:3001@example.com", False, "http://localhost:3000"),
        ("https://other.example.com", False, "http://localhost:3000"),
    ],
)
async def test_callback_returns_to_bound_local_frontend(google, origin, denied, expected):
    google.settings.google_return_origin = "http://localhost:3000"
    google.settings.cors_origins = [
        "http://localhost:3000",
        "http://localhost:3001",
        "https://other.example.com",
    ]
    start = await google.api.post(
        ROOT + "/connect",
        headers={**google.headers, "Origin": origin},
        json={"capabilities": ["calendar_availability", "calendar_write"]},
    )
    params = parse_qs(urlsplit(start.json()["authorization_url"]).query)
    assert params["redirect_uri"] == [REDIRECT]
    result = {"error": "access_denied"} if denied else {"code": "synthetic"}
    landed = await google.api.get(
        ROOT + "/callback",
        headers={"Origin": "http://localhost:3000"},
        params={"state": params["state"][0], "return_origin": "https://evil.example", **result},
    )
    outcome = "google_oauth_denied" if denied else "connected"
    assert landed.status_code == 303
    assert landed.headers["location"] == f"{expected}/integrations?google={outcome}"


async def test_callback_rechecks_return_origin_after_configuration_change(google):
    google.settings.google_return_origin = "http://localhost:3000"
    google.settings.cors_origins = ["http://localhost:3000", "http://localhost:3001"]
    start = await google.api.post(
        ROOT + "/connect",
        headers={**google.headers, "Origin": "http://localhost:3001"},
        json={"capabilities": ["calendar_read"]},
    )
    params = parse_qs(urlsplit(start.json()["authorization_url"]).query)
    google.settings.cors_origins = ["http://localhost:3000"]
    response = await google.api.get(
        ROOT + "/callback", params={"state": params["state"][0], "code": "synthetic"}
    )
    assert response.headers["location"] == "http://localhost:3000/integrations?google=connected"


async def test_pkce_browser_binding_single_use_and_ciphertext(google):
    response = await google.api.post(
        ROOT + "/connect", headers=google.headers, json={"capabilities": ["gmail_read"]}
    )
    params = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["include_granted_scopes"] == ["true"]
    assert SCOPES["gmail_send"] not in params["scope"][0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=google.app), base_url="http://localhost"
    ) as other_browser:
        bad = await other_browser.get(
            ROOT + "/callback", params={"state": params["state"][0], "code": "stolen"}
        )
        assert bad.headers["location"].endswith("google=google_oauth_state_invalid")
    args = {"state": params["state"][0], "code": "synth"}
    valid = await google.api.get(ROOT + "/callback", params=args)
    assert valid.headers["location"].endswith("google=connected"), valid.headers
    assert "no-referrer" in valid.headers["referrer-policy"]
    request = next(req for req in google.mock.requests if req.url.path == "/token")
    verifier = parse_qs(request.content.decode())["code_verifier"][0]
    assert params["code_challenge"][0] == base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).decode().rstrip("=")
    replay = await google.api.get(ROOT + "/callback", params=args)
    assert replay.headers["location"].endswith("google=google_oauth_state_invalid")
    async with google.db() as db:
        row = await db.scalar(select(Integration).where(Integration.user_id == google.owner))
        assert row.credentials.startswith("1.") and "mock-refresh" not in row.credentials
        assert await db.scalar(select(OAuthState).where(OAuthState.user_id == google.owner)) is None
    listing = await google.api.get(API + "/integrations", headers=google.headers)
    assert "mock-access" not in listing.text and ACCOUNT in listing.text


async def test_google_graph_restart_concurrent_approval_never_sends_twice(google):
    integration, _ = await google.connect()
    stream = await google.run(integration, actions=[email()])
    paused = stream["approval_required"]
    assert google.mock.sends == 0
    run_id = UUID(paused["run_id"])
    saver = await google.app.state.chat.agent.checkpoints.open()
    snapshot = await saver.aget_tuple(thread_config(run_id, google.settings))
    assert BODY not in repr(snapshot.checkpoint)
    assert "mock-access" not in repr(snapshot.checkpoint)
    forbidden = await google.resume(paused["approval_id"], headers=google.headers_for(google.other))
    assert forbidden.status_code == 404
    fresh = create_app(google.settings, google_transport=httpx.MockTransport(google.mock))
    async with fresh.router.lifespan_context(fresh):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=fresh), base_url="http://localhost"
        ) as client:
            path = f"{API}/approvals/{paused['approval_id']}/approve"
            requests = await asyncio.gather(
                *[client.post(path, headers=google.headers, json={"version": 1}) for _ in range(2)]
            )
            assert all(result.status_code == 200 for result in requests), [r.text for r in requests]
            detail = await client.get(
                f"{API}/approvals/{paused['approval_id']}", headers=google.headers
            )
            assert detail.json()["execution"]["status"] == "succeeded", detail.text
            assert detail.json()["run_status"] == "completed"
    assert google.mock.sends == 1


async def test_revision_invalidates_original_and_rejection_makes_no_calls(google):
    integration, _ = await google.connect()
    original = (await google.run(integration, actions=[email()]))["approval_required"][
        "approval_id"
    ]
    revised = await google.api.post(
        f"{API}/approvals/{original}/revise",
        headers=google.headers,
        json={"version": 1, "action": email("Changed content")},
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["version"] == 2
    assert (await google.resume(original)).status_code == 409
    approval = revised.json()["id"]
    assert (await google.resume(approval, version=1)).status_code == 409
    rejected = await google.resume(approval, operation="reject", version=2)
    assert rejected.json()["status"] == "rejected", rejected.text
    assert rejected.json()["run_status"] == "completed"
    assert google.mock.sends == 0


async def test_calendar_rechecks_and_detects_new_conflict(google):
    integration, _ = await google.connect()
    approval = (await google.run(integration, actions=[calendar()]))["approval_required"][
        "approval_id"
    ]
    google.mock.conflict = True
    denied = await google.resume(approval)
    assert denied.json()["execution"]["error_code"] == "calendar_conflict", denied.text
    assert google.mock.inserts == 0


@pytest.mark.parametrize("lost,duplicate", [(False, False), (True, False), (False, True)])
async def test_calendar_confirmed_and_reconcilable_stable_ids(google, lost, duplicate):
    google.mock.calendar_timeout, google.mock.calendar_duplicate = lost, duplicate
    integration, _ = await google.connect()
    approval = (await google.run(integration, actions=[calendar()]))["approval_required"][
        "approval_id"
    ]
    result = (await google.resume(approval)).json()
    assert result["execution"]["status"] == ("uncertain" if lost else "succeeded"), result
    if lost:
        response = await google.api.post(
            f"{API}/approvals/{approval}/reconcile", headers=google.headers
        )
        result = response.json()
        assert result["execution"]["status"] == "succeeded", result
    assert result["execution"]["provider_id"] == UUID(result["execution"]["id"]).hex
    assert google.mock.inserts == 1


async def test_gmail_uncertain_never_resends_and_can_reconcile(google):
    google.mock.timeout = True
    integration, _ = await google.connect()
    approval = (await google.run(integration, actions=[email()]))["approval_required"][
        "approval_id"
    ]
    response = await google.resume(approval)
    assert response.json()["execution"]["status"] == "uncertain", response.text
    assert (await google.resume(approval)).json()["execution"]["status"] == "uncertain"
    assert google.mock.sends == 1
    result = await google.api.post(f"{API}/approvals/{approval}/reconcile", headers=google.headers)
    assert result.json()["execution"]["provider_id"] == "sent1"


async def test_google_multi_action_partial_result(google):
    integration, _ = await google.connect()
    first = (await google.run(integration, actions=[email(), calendar()]))["approval_required"][
        "approval_id"
    ]
    assert (await google.resume(first)).json()["execution"]["status"] == "succeeded"
    pending = (await google.api.get(f"{API}/approvals", headers=google.headers)).json()
    second = next(row["id"] for row in pending if row["id"] != first)
    google.mock.conflict = True
    final = await google.resume(second)
    assert final.json()["execution"]["status"] == "failed", final.text
    assert google.mock.sends == 1 and google.mock.inserts == 0
    transcript = (
        await google.api.get(
            f"{API}/conversations/{google.conversation}/messages", headers=google.headers
        )
    ).json()
    assert (
        "confirmed success" in transcript[-1]["content"]
        and "confirmed failure" in transcript[-1]["content"]
    )


async def test_refresh_concurrency_scope_and_disconnect(google):
    integration, _ = await google.connect()
    integration_id = UUID(integration)
    async with google.db.begin() as db:
        await db.execute(
            update(Integration)
            .where(Integration.id == integration_id)
            .values(token_expires=datetime.now(UTC) - timedelta(minutes=5))
        )
    credentials = google.app.state.workflows.tokens
    first, second = await asyncio.gather(
        *[credentials.access(google.owner, integration_id, ("gmail_read",)) for _ in range(2)]
    )
    assert first.token == second.token == "new-mock-access" and google.mock.refreshes == 1
    async with google.db() as db:
        row = await db.get(Integration, integration_id)
        assert credentials.vault.open(row.credentials, str(row.id))["refresh"] == "mock-refresh"
    stream = await google.run(integration, actions=[email()])
    google.mock.revocation_fails = True
    result = await google.api.delete(f"{API}/integrations/{integration}", headers=google.headers)
    assert result.json()["revocation"] == "failed"
    assert (await google.resume(stream["approval_required"]["approval_id"])).status_code == 409
    assert google.mock.sends == 0
    async with google.db() as db:
        assert (await db.get(Integration, integration_id)).credentials is None


async def test_read_and_reply_safe_local_content(google):
    integration, _ = await google.connect()
    result = await google.run(
        integration, read={"operation": "read_email", "message_id": "message1"}
    )
    assert "Local message" in result["done"]["content"]
    assert "hidden script" not in result["done"]["content"]
    assert all("attachments" not in req.url.path for req in google.mock.requests)
    saved = (
        await google.run(
            integration,
            actions=[
                {
                    "operation": "prepare_email_reply",
                    "reply_to": "message1",
                    "body": BODY,
                }
            ],
        )
    )["approval_required"]["approval_id"]
    assert (await google.resume(saved)).json()["execution"]["status"] == "succeeded"
    assert str(google.mock.sent["In-Reply-To"]) == "<parent@example.com>"
    assert str(google.mock.sent["To"]) == FROM


async def test_expired_and_tampered_approvals_cannot_send(google):
    integration, _ = await google.connect()
    first = (await google.run(integration, actions=[email()]))["approval_required"]["approval_id"]
    async with google.db.begin() as db:
        await db.execute(
            update(Approval)
            .where(Approval.id == UUID(first))
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert (await google.resume(first)).json()["status"] == "expired"
    second = (await google.run(integration, actions=[email()]))["approval_required"]["approval_id"]
    async with google.db.begin() as db:
        await db.execute(
            update(Approval).where(Approval.id == UUID(second)).values(payload_hash="0" * 64)
        )
    rejected = await google.resume(second)
    assert rejected.json()["error"]["code"] == "approval_payload_changed"
    assert google.mock.sends == 0


async def test_crash_after_action_claim_is_uncertain_and_fenced(google):
    integration, _ = await google.connect()
    paused = (await google.run(integration, actions=[email()]))["approval_required"]
    approval, run = UUID(paused["approval_id"]), UUID(paused["run_id"])
    async with google.db.begin() as db:
        await db.execute(update(Approval).where(Approval.id == approval).values(status="approved"))
        await db.execute(
            update(ChatRun)
            .where(ChatRun.id == run)
            .values(status="running", deadline_at=datetime.now(UTC) - timedelta(seconds=20))
        )
        db.add(
            ActionExecution(
                user_id=google.owner,
                approval_id=approval,
                status="executing",
                lease_until=datetime.now(UTC) - timedelta(seconds=10),
            )
        )
    result = await google.resume(str(approval))
    assert result.json()["execution"]["status"] == "uncertain", result.text
    assert google.mock.sends == 0


async def test_approval_stream_reports_persisted_execution_states(google):
    integration, _ = await google.connect()
    paused = (await google.run(integration, actions=[email()]))["approval_required"]
    response = await google.api.post(
        f"{API}/approvals/{paused['approval_id']}/approve",
        headers={**google.headers, "Accept": "text/event-stream"},
        json={"version": 1},
    )
    stream = read_sse(response)
    assert stream["approval_resolved"]["status"] == "approved"
    assert stream["action_succeeded"]["provider_id"] == "sent1"
    assert stream["approval_finished"]["status"] == "completed"
    assert BODY not in response.text


async def test_refresh_invalid_grant_requires_reconnect_and_erases_tokens(google):
    integration, _ = await google.connect()
    integration_id = UUID(integration)
    async with google.db.begin() as db:
        await db.execute(
            update(Integration)
            .where(Integration.id == integration_id)
            .values(token_expires=datetime.now(UTC) - timedelta(minutes=5))
        )
    google.mock.refresh_revoked = True
    stream = await google.run(integration, read={"operation": "search_emails", "query": "test"})
    assert stream["error"]["code"] == "google_invalid_grant"
    async with google.db() as db:
        row = await db.get(Integration, integration_id)
        assert row.status == "reconnect_required" and row.credentials is None


async def test_reconnect_rejects_substituted_google_identity(google):
    integration, _ = await google.connect()
    google.mock.subject = "different-synthetic-identity"
    start = await google.api.post(
        ROOT + "/connect",
        headers=google.headers,
        json={"capabilities": ["gmail_read"]},
    )
    state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
    redirected = await google.api.get(
        ROOT + "/callback", params={"state": state, "code": "another"}
    )
    assert redirected.headers["location"].endswith("google=google_account_mismatch")
    async with google.db() as db:
        row = await db.get(Integration, UUID(integration))
        assert row.google_subject != google.mock.subject and row.epoch == 1


async def test_relative_calendar_proposal_uses_authenticated_users_timezone(google):
    from app.db.models import UserPreference

    integration, _ = await google.connect()
    async with google.db.begin() as db:
        db.add(UserPreference(user_id=google.owner, timezone="Asia/Kolkata"))
    relative = {
        "operation": "prepare_calendar_event",
        "title": "Relative event",
        "relative": {"day": "tomorrow", "start": "09:00", "end": "10:00"},
    }
    step = (await google.run(integration, actions=[relative]))["approval_required"]
    response = await google.api.get(
        f"{API}/approvals/{step['approval_id']}", headers=google.headers
    )
    payload = response.json()["payload"]
    assert payload["timezone"] == "Asia/Kolkata"
    assert payload["start"].endswith("T09:00:00+05:30")
    assert (
        datetime.fromisoformat(payload["start"]).date()
        == (datetime.now(UTC) + timedelta(hours=5, minutes=30, days=1)).date()
    )


def test_relative_calendar_rejects_ambiguous_daylight_saving_time():
    from app.integrations.calendar.service import resolve_relative
    from app.integrations.schemas import CalendarAction
    from app.rag.errors import ChatError

    action = CalendarAction.model_validate(
        {
            "operation": "prepare_calendar_event",
            "title": "Synthetic DST check",
            "relative": {"day": "today", "start": "01:30", "end": "02:30"},
        }
    )
    with pytest.raises(ChatError, match="calendar_timezone_ambiguous"):
        resolve_relative(action, "America/New_York", datetime(2026, 11, 1, 12, tzinfo=UTC))


async def test_uncertain_matching_send_disclosed_in_fresh_approval(google):
    google.mock.timeout = True
    integration, _ = await google.connect()
    first = (await google.run(integration, actions=[email()]))["approval_required"]
    assert (await google.resume(first["approval_id"])).json()["execution"]["status"] == "uncertain"
    second = (await google.run(integration, actions=[email()]))["approval_required"]
    data = await google.api.get(f"{API}/approvals/{second['approval_id']}", headers=google.headers)
    assert data.json()["payload"]["prior_uncertain_send"] is True
    assert google.mock.sends == 1


async def test_disconnect_during_calendar_recheck_prevents_dispatch(google):
    integration, _ = await google.connect()
    approval = (await google.run(integration, actions=[calendar()]))["approval_required"]
    busy_started, disconnected = asyncio.Event(), asyncio.Event()

    async def pause_busy():
        busy_started.set()
        await disconnected.wait()

    google.mock.busy_hook = pause_busy
    decision = asyncio.create_task(google.resume(approval["approval_id"]))
    await asyncio.wait_for(busy_started.wait(), 3)
    response = await google.api.delete(f"{API}/integrations/{integration}", headers=google.headers)
    assert response.json()["status"] == "disconnected"
    disconnected.set()
    result = await decision
    assert result.json()["execution"]["error_code"] == "google_reconnect_required"
    assert google.mock.inserts == 0


async def test_google_read_and_later_model_never_share_google_content(google):
    from app.agent.model import Call, Decision

    class Recorder:
        messages = []

        async def decide(self, messages, tools):
            self.messages.append(list(messages))
            if len(self.messages) == 1:
                assert "send_email" not in str(tools)
                return Decision(calls=[Call("unexpected-google", "send_email", "{}")])
            return Decision("Safe synthetic answer")

    integration, _ = await google.connect()
    model = Recorder()
    google.app.state.chat.agent_model = model
    local = await google.run(
        integration, read={"operation": "read_email", "message_id": "message1"}
    )
    assert "Local message" in local["done"]["content"]
    assert not model.messages
    result = await google.api.post(
        f"{API}/conversations/{google.conversation}/chat",
        headers=google.headers,
        json={
            "message": "A separate agent request",
            "mode": "agent",
            "client_request_id": str(uuid4()),
        },
    )
    assert read_sse(result)["tool_result"]["code"] == "tool_denied"
    assert "Local message" not in str(model.messages)
    assert "Synthetic Google workflow" not in str(model.messages)
    assert google.mock.sends == 0


async def test_durable_interrupt_survives_crash_before_wait_status(google):
    integration, _ = await google.connect()
    paused = (await google.run(integration, actions=[email()]))["approval_required"]
    async with google.db.begin() as db:
        await db.execute(
            update(ChatRun)
            .where(ChatRun.id == UUID(paused["run_id"]))
            .values(
                status="running",
                deadline_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
    detail = await google.api.get(
        f"{API}/approvals/{paused['approval_id']}", headers=google.headers
    )
    assert detail.json()["run_status"] == "interrupted"
    result = await google.resume(paused["approval_id"])
    assert result.json()["execution"]["status"] == "succeeded", result.text
    assert google.mock.sends == 1


async def test_invalid_oauth_callback_keeps_a_valid_browser_binding(google):
    response = await google.api.post(
        ROOT + "/connect",
        headers=google.headers,
        json={"capabilities": ["gmail_read"]},
    )
    state = parse_qs(urlsplit(response.json()["authorization_url"]).query)["state"][0]
    bad = await google.api.get(ROOT + "/callback", params=[("state", state), ("state", "other")])
    assert bad.headers["location"].endswith("google=google_oauth_state_invalid")
    assert "set-cookie" not in bad.headers
    valid = await google.api.get(ROOT + "/callback", params={"state": state, "code": "fixture"})
    assert valid.headers["location"].endswith("google=connected")
    assert "max-age=0" in valid.headers["set-cookie"].lower()
    assert sum(req.url.path == "/token" for req in google.mock.requests) == 1


async def test_https_oauth_uses_and_requires_a_host_prefixed_cookie(google):
    settings = google.settings.model_copy(
        update={
            "cookie_secure": True,
            "google_redirect_uri": REDIRECT.replace("http://", "https://"),
        }
    )
    app = create_app(settings, google_transport=httpx.MockTransport(google.mock))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://localhost",
        ) as client:
            response = await client.post(
                ROOT + "/connect",
                headers=google.headers,
                json={"capabilities": ["gmail_read"]},
            )
            cookie = response.headers["set-cookie"]
            assert cookie.startswith("__Host-nexus-google-oauth=")
            assert "Path=/" in cookie and "Secure" in cookie and "Domain=" not in cookie
            state = parse_qs(urlsplit(response.json()["authorization_url"]).query)["state"][0]
            binding = client.cookies["__Host-nexus-google-oauth"]
            params = {"state": state, "code": "fixture"}
            rejected = await client.get(
                ROOT + "/callback",
                params=params,
                headers={"Cookie": f"nexus_google_oauth={binding}"},
            )
            assert rejected.headers["location"].endswith("google=google_oauth_state_invalid")
            valid = await client.get(ROOT + "/callback", params=params)
            assert valid.headers["location"].endswith("google=connected")
            assert (
                "Path=/" in valid.headers["set-cookie"] and "Secure" in valid.headers["set-cookie"]
            )


@pytest.mark.parametrize("mismatch", ["body", "label", "cc"])
async def test_gmail_reconciliation_requires_an_exact_sent_message(google, mismatch):
    google.mock.timeout = True
    integration, _ = await google.connect()
    pending = (await google.run(integration, actions=[email()]))["approval_required"]
    identifier = pending["approval_id"]
    initial = await google.resume(identifier)
    assert initial.json()["execution"]["status"] == "uncertain"
    if mismatch == "body":
        google.mock.sent.set_content("A different synthetic body.")
    elif mismatch == "label":
        google.mock.sent_labels = ["INBOX"]
    else:
        google.mock.sent["Cc"] = "fixture-copy@example.com"
    result = await google.api.post(
        f"{API}/approvals/{identifier}/reconcile", headers=google.headers
    )
    assert result.json()["execution"]["status"] == "uncertain", result.text
    assert result.json()["execution"]["provider_id"] is None
    assert google.mock.sends == 1


@pytest.mark.parametrize(
    "reply_to",
    [
        ["first@example.com", "second@example.com"],
        ["first@example.com, second@example.com"],
    ],
)
async def test_reply_rejects_ambiguous_provider_recipient_headers(google, reply_to):
    google.mock.message_headers = [{"name": "Reply-To", "value": value} for value in reply_to]
    integration, _ = await google.connect()
    result = await google.run(
        integration,
        actions=[
            {
                "operation": "prepare_email_reply",
                "body": BODY,
                "reply_to": "message1",
            }
        ],
    )
    assert result["error"]["code"] in ("gmail_reply_header_invalid", "gmail_recipient_invalid")
    assert "approval_required" not in result and google.mock.sends == 0


async def test_gmail_body_respects_charset_and_bounds_malformed_parts(google):
    integration, _ = await google.connect()
    google.mock.message_parts = [
        {
            "mimeType": "text/plain",
            "headers": [{"name": "Content-Type", "value": "text/plain; charset=iso-8859-1"}],
            "body": {"data": base64.urlsafe_b64encode("Café".encode("iso8859-1")).decode()},
        }
    ]
    results = await google.run(
        integration, read={"operation": "read_email", "message_id": "message1"}
    )
    assert "Café" in results["done"]["content"]
    google.mock.message_parts = [None]
    results = await google.run(
        integration, read={"operation": "read_email", "message_id": "message1"}
    )
    assert results["error"]["code"] == "gmail_message_invalid"


async def test_google_read_refreshes_after_401_and_write_never_retries(google):
    integration, _ = await google.connect()
    google.mock.original_access_rejected = True
    read = await google.run(integration, read={"operation": "search_emails", "query": "fixture"})
    assert "done" in read and google.mock.refreshes == 1
    google.mock.send_auth_rejected = True
    pending = (await google.run(integration, actions=[email()]))["approval_required"]
    result = await google.resume(pending["approval_id"])
    assert result.json()["execution"]["status"] == "failed"
    assert google.mock.sends == 1 and google.mock.refreshes == 1
    assert (await google.resume(pending["approval_id"])).json()["execution"]["status"] == "failed"
    assert google.mock.sends == 1
    await google.run(integration, read={"operation": "search_emails", "query": "fixture"})
    assert google.mock.refreshes == 2
    assert "new-mock-access" not in repr(
        await google.app.state.workflows.tokens.access(
            google.owner, UUID(integration), ("gmail_read",)
        )
    )


async def test_expiry_during_availability_check_persists_expired_state(google):
    integration, _ = await google.connect()
    pending = (await google.run(integration, actions=[calendar()]))["approval_required"]
    identifier = pending["approval_id"]

    async def expire():
        async with google.db.begin() as db:
            await db.execute(
                update(Approval)
                .where(Approval.id == UUID(identifier))
                .values(
                    expires_at=datetime.now(UTC) - timedelta(seconds=1),
                )
            )

    google.mock.busy_hook = expire
    result = (await google.resume(identifier)).json()
    assert result["status"] == "expired"
    assert result["execution"]["status"] == "cancelled"
    assert result["execution"]["error_code"] == "approval_expired"
    assert result["run_status"] == "completed" and google.mock.inserts == 0


async def test_saved_result_resumes_after_finalize_failure_without_second_send(google, monkeypatch):
    from app.rag.errors import ChatError

    integration, _ = await google.connect()
    pending = (await google.run(integration, actions=[email()]))["approval_required"]
    identifier = pending["approval_id"]
    chat = google.app.state.chat

    async def unavailable(*args, **kwargs):
        raise ChatError("synthetic_finalization_failure")

    with monkeypatch.context() as patch:
        patch.setattr(chat, "finish", unavailable)
        initial = (await google.resume(identifier)).json()
    assert initial["execution"]["status"] == "succeeded" and initial["run_status"] == "failed"
    assert google.mock.sends == 1
    resumed = (await google.resume(identifier)).json()
    assert resumed["execution"]["provider_id"] == "sent1" and resumed["run_status"] == "completed"
    assert google.mock.sends == 1


async def test_unsupported_google_checkpoint_version_cannot_dispatch(google):
    integration, _ = await google.connect()
    pending = (await google.run(integration, actions=[email()]))["approval_required"]
    graph = await google.app.state.chat.agent.compiled()
    await graph.aupdate_state(
        thread_config(UUID(pending["run_id"]), google.settings),
        {"version": 99},
        as_node="google_prepare",
    )
    result = (await google.resume(pending["approval_id"])).json()
    assert result["run_status"] == "failed"
    assert result["run_error_code"] == "approval_checkpoint_mismatch"
    assert google.mock.sends == 0


async def test_second_deskbuddy_owner_cannot_link_same_google_subject(google):
    first, _ = await google.connect()
    other = google.headers_for(google.other)
    start = await google.api.post(
        ROOT + "/connect", headers=other, json={"capabilities": ["gmail_read"]}
    )
    state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
    forbidden = await google.api.get(ROOT + "/callback", params={"state": state, "code": "fixture"})
    assert forbidden.headers["location"].endswith("google=google_account_already_linked")
    other_connections = await google.api.get(f"{API}/integrations", headers=other)
    own_connections = await google.api.get(f"{API}/integrations", headers=google.headers)
    assert other_connections.json()["items"] == []
    assert own_connections.json()["items"][0]["id"] == first


async def test_calendar_reconciliation_rejects_extra_attendees(google):
    google.mock.calendar_timeout = True
    integration, _ = await google.connect()
    step = (await google.run(integration, actions=[calendar()]))["approval_required"]
    first = await google.resume(step["approval_id"])
    assert first.json()["execution"]["status"] == "uncertain"
    google.mock.event["attendees"] = [{"email": "unexpected@example.com"}]
    second = await google.api.post(
        f"{API}/approvals/{step['approval_id']}/reconcile",
        headers=google.headers,
    )
    assert second.json()["execution"]["status"] == "uncertain"
    assert second.json()["execution"]["provider_id"] is None
    assert google.mock.inserts == 1
