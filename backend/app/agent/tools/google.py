from dataclasses import dataclass
from typing import Literal

from app.integrations.google.scopes import Capability


@dataclass(frozen=True)
class GoogleTool:
    policy: Literal["read", "proposal", "approval_required"]
    scopes: tuple[Capability, ...]


# The local executor consumes this registry. Its entries are never declared to Groq.
GOOGLE_TOOLS = {
    "search_emails": GoogleTool("read", ("gmail_read",)),
    "read_email": GoogleTool("read", ("gmail_read",)),
    "prepare_email_reply": GoogleTool("proposal", ("gmail_read", "gmail_send")),
    "send_email": GoogleTool("approval_required", ("gmail_send",)),
    "list_calendar_events": GoogleTool("read", ("calendar_read",)),
    "check_availability": GoogleTool("read", ("calendar_availability",)),
    "prepare_calendar_event": GoogleTool("proposal", ("calendar_availability", "calendar_write")),
    "create_calendar_event": GoogleTool(
        "approval_required", ("calendar_availability", "calendar_write")
    ),
}
