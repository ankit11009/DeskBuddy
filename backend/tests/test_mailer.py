import smtplib
import ssl
from unittest.mock import patch

import pytest

from app.auth.mailer import smtp_sender
from app.core.config import Settings
from app.rag.errors import ChatError


def resend_settings(sender: str, key: str) -> Settings:
    return Settings(
        _env_file=None,
        smtp_host="smtp.resend.com",
        smtp_port=465,
        smtp_security="ssl",
        smtp_username="resend",
        smtp_from_email=sender,
        smtp_password=key,
    )


@pytest.mark.parametrize("sender,key", [("", ""), ("otp@example.com", ""), ("", "test-key")])
def test_incomplete_resend_configuration_disables_delivery(sender: str, key: str) -> None:
    assert smtp_sender(resend_settings(sender, key)) is None


async def test_resend_uses_authenticated_tls_and_closes_on_failure() -> None:
    send = smtp_sender(resend_settings("otp@example.com", "test-key"))
    assert send
    with patch("smtplib.SMTP_SSL") as smtp:
        await send("recipient@example.com", "012345")
        assert smtp.call_args.args == ("smtp.resend.com", 465)
        assert smtp.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
        client = smtp.return_value
        client.login.assert_called_once_with("resend", "test-key")
        message = client.send_message.call_args.args[0]
        assert message["From"] == "DeskBuddy <otp@example.com>"
        assert message["To"] == "recipient@example.com"
        assert "012345" in message.get_content()
        client.close.assert_called_once()
        client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"rejected")
        with pytest.raises(ChatError, match="email_delivery_failed"):
            await send("recipient@example.com", "123456")
        client.send_message.assert_called_once()
        assert client.close.call_count == 2
