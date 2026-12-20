import json

import httpx
import pytest

from app.auth.mailer import delivery_mode, verification_sender
from app.core.config import Settings
from app.rag.errors import ChatError


def api_settings() -> Settings:
    return Settings(
        _env_file=None,
        email_provider="resend",
        resend_api_key="synthetic-key",
        email_from="DeskBuddy <onboarding@resend.dev>",
        smtp_host="127.0.0.1",
        smtp_from_email="local@example.com",
        smtp_security="plain",
    )


def test_no_silent_fallback_to_local_inbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "")
    monkeypatch.setenv("EMAIL_FROM", "onboarding@resend.dev")
    settings = Settings(
        _env_file=None,
        smtp_host="localhost",
        smtp_from_email="dev@example.com",
        smtp_security="plain",
    )
    assert verification_sender(settings) is None
    assert delivery_mode(settings, None) == "unavailable"
    monkeypatch.setenv("RESEND_API_KEY", "synthetic-key")
    monkeypatch.setenv("EMAIL_FROM", "")
    assert verification_sender(Settings(_env_file=None)) is None
    monkeypatch.setenv("EMAIL_FROM", "onboarding@resend.dev")
    settings = Settings(_env_file=None)
    assert delivery_mode(settings, verification_sender(settings)) == "email"


def test_explicit_local_delivery() -> None:
    settings = Settings(
        _env_file=None,
        email_provider="smtp",
        smtp_host="127.0.0.1",
        smtp_security="plain",
        smtp_from_email="local@example.com",
    )
    assert delivery_mode(settings, verification_sender(settings)) == "local_inbox"


async def test_resend_api_sends_one_message_to_owner() -> None:
    requests: list[httpx.Request] = []

    def accept(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "synthetic-id"})

    settings = api_settings()
    send = verification_sender(settings, transport=httpx.MockTransport(accept))
    assert send and delivery_mode(settings, send) == "email"
    await send("recipient@example.com", "012345")
    (request,) = requests
    assert request.method == "POST" and str(request.url) == "https://api.resend.com/emails"
    assert request.headers["authorization"] == "Bearer synthetic-key"
    body = json.loads(request.content)
    assert body["to"] == ["recipient@example.com"]
    assert body["from"] == "DeskBuddy <onboarding@resend.dev>"
    assert "012345" in body["text"]


@pytest.mark.parametrize("status", [0, 200, 302, 401, 403, 429, 500])
async def test_resend_fails_closed_without_retries_or_private_details(status: int) -> None:
    calls = 0

    def reject(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if not status:
            raise httpx.ReadTimeout("synthetic-key", request=request)
        return httpx.Response(
            status,
            headers={"Location": "https://example.org/"},
            json={"message": "synthetic-key recipient@example.com 012345"},
        )

    send = verification_sender(api_settings(), transport=httpx.MockTransport(reject))
    assert send
    with pytest.raises(ChatError) as error:
        await send("recipient@example.com", "012345")
    assert calls == 1
    assert error.value.status == 503
    expected = "email_delivery_rejected" if status in (401, 403) else "email_delivery_failed"
    assert str(error.value) == expected
