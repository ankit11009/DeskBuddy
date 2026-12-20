import asyncio
import smtplib
import ssl
from collections.abc import Awaitable, Callable
from email.message import EmailMessage

from app.core.config import Settings
from app.rag.errors import ChatError

CodeSender = Callable[[str, str], Awaitable[None]]


def smtp_sender(settings: Settings) -> CodeSender | None:
    if not settings.smtp_host or not settings.smtp_from_email:
        return None
    if settings.smtp_username and not settings.smtp_password:
        return None

    def deliver(recipient: str, code: str) -> None:
        message = EmailMessage()
        message["From"] = f"DeskBuddy <{settings.smtp_from_email}>"
        message["To"] = recipient
        message["Subject"] = "Your DeskBuddy verification code"
        message.set_content(
            f"Your DeskBuddy verification code is {code}.\n\n"
            "The code expires in 10 minutes and can be used once. "
            "If you did not request it, you can ignore this message."
        )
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
