import asyncio
import smtplib
import ssl
from collections.abc import Awaitable, Callable
from email.message import EmailMessage

import httpx

from app.core.config import Settings
from app.rag.errors import ChatError

CodeSender = Callable[[str, str], Awaitable[None]]


SUBJECT = "Your DeskBuddy verification code"


def verification_text(code: str) -> str:
    return (
        f"Your DeskBuddy verification code is {code}.\n\n"
        "The code expires in 10 minutes and can be used once. "
        "If you did not request it, you can ignore this message."
    )


def delivery_mode(settings: Settings, sender: CodeSender | None) -> str:
    if sender is None:
        return "unavailable"
    if settings.email_provider == "smtp" and settings.smtp_security == "plain":
        return "local_inbox"
    return "email"


def verification_sender(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
) -> CodeSender | None:
    if settings.email_provider == "smtp":
        return smtp_sender(settings)
    if not settings.resend_api_key or not settings.email_from:
        return None
    key = settings.resend_api_key.get_secret_value().strip()
    if not key or not key.isascii() or any(c.isspace() for c in key):
        return None
    sender = settings.email_from

    async def send(recipient: str, code: str) -> None:
        try:
            async with (
                asyncio.timeout(12),
                httpx.AsyncClient(transport=transport, timeout=8, follow_redirects=False) as client,
            ):
                response = await client.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "from": f"DeskBuddy <{sender}>",
                        "to": [recipient],
                        "subject": SUBJECT,
                        "text": verification_text(code),
                    },
                )
            if response.status_code in (401, 403):
                raise ChatError("email_delivery_rejected", 503)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
                raise ChatError("email_delivery_failed", 503)
            if not payload["id"].strip():
                raise ChatError("email_delivery_failed", 503)
        except (TimeoutError, httpx.HTTPError, ValueError):
            # Never surface the provider response, recipient, request headers or code.
            raise ChatError("email_delivery_failed", 503) from None

    return send


def smtp_sender(settings: Settings) -> CodeSender | None:
    if not settings.smtp_host or not settings.smtp_from_email:
        return None
    if settings.smtp_username and not settings.smtp_password:
        return None

    def deliver(recipient: str, code: str) -> None:
        message = EmailMessage()
        message["From"] = f"DeskBuddy <{settings.smtp_from_email}>"
        message["To"] = recipient
        message["Subject"] = SUBJECT
        message.set_content(verification_text(code))
        args = (settings.smtp_host, settings.smtp_port)
        timeout = settings.smtp_timeout_seconds
        tls = ssl.create_default_context()
        connection = (
            smtplib.SMTP_SSL(*args, timeout=timeout, context=tls)
            if settings.smtp_security == "ssl"
            else smtplib.SMTP(*args, timeout=timeout)
        )
        try:
            if settings.smtp_security == "starttls":
                connection.starttls(context=tls)
            if settings.smtp_username and settings.smtp_password:
                connection.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            connection.send_message(message)
        finally:
            connection.close()

    async def send(recipient: str, code: str) -> None:
        try:
            await asyncio.to_thread(deliver, recipient, code)
        except (OSError, smtplib.SMTPException):
            raise ChatError("email_delivery_failed", 503) from None

    return send
