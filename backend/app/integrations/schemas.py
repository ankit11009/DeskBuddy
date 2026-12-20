from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.integrations.google.scopes import Capability

Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")]
Header = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1F\x7F]+$")]
Pagination = Annotated[str, Field(max_length=1024, pattern=r"^[a-zA-Z0-9_.=/-]+$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)


class Connect(Strict):
    capabilities: list[Capability] = Field(min_length=1, max_length=5)


class GoogleRead(Strict):
    operation: Literal["search_emails", "read_email", "list_calendar_events", "check_availability"]
    query: str | None = Field(default=None, min_length=1, max_length=300)
    message_id: Identifier | None = None
    page_token: Pagination | None = None
    limit: int = Field(default=5, ge=1, le=20)
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_operation(self) -> "GoogleRead":
        if self.operation == "search_emails":
            valid = bool(self.query) and not (self.message_id or self.start or self.end)
        elif self.operation == "read_email":
            valid = bool(self.message_id) and not (
                self.query or self.page_token or self.start or self.end
            )
        else:
            valid = bool(self.start and self.end and self.start < self.end) and not (
                self.query or self.message_id
            )
            if self.operation == "check_availability" and self.page_token:
                valid = False
        if not valid:
            raise ValueError("Invalid arguments for the selected Google operation")
        return self


class EmailAction(Strict):
    operation: Literal["prepare_email_reply", "send_email"]
    recipient: EmailStr | None = None
    subject: Header | None = None
    body: str = Field(min_length=1, max_length=10000)
    reply_to: Identifier | None = None

    @model_validator(mode="after")
    def check_action(self) -> "EmailAction":
        if "\0" in self.body or (self.operation == "prepare_email_reply" and not self.reply_to):
            raise ValueError("Invalid reply or body")
        if self.operation == "send_email" and (
            not self.recipient or not self.subject or self.reply_to
        ):
            raise ValueError("Provide a recipient and subject")
        return self


ClockTime = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class RelativeCalendarTime(Strict):
    day: Literal["today", "tomorrow"]
    start: ClockTime
    end: ClockTime


class CalendarAction(Strict):
    operation: Literal["prepare_calendar_event", "create_calendar_event"]
    title: Header
    description: str = Field(default="", max_length=4000)
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    relative: RelativeCalendarTime | None = None

    @model_validator(mode="after")
    def check_time(self) -> "CalendarAction":
        if "\0" in self.description:
            raise ValueError("Invalid event description")
        if self.relative:
            if self.start or self.end or self.timezone or self.relative.start >= self.relative.end:
                raise ValueError("Provide one relative date and an increasing time range")
            return self
        if not (self.start and self.end and self.timezone):
            raise ValueError("Provide an exact date range and timezone")
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown timezone") from exc
        if self.start.astimezone(UTC) >= self.end.astimezone(UTC):
            raise ValueError("Event end must follow start")
        for value in (self.start, self.end):
            if value.utcoffset() != value.astimezone(zone).utcoffset():
                raise ValueError("Datetime offsets must match the selected timezone")
        return self


type Action = Annotated[EmailAction | CalendarAction, Field(discriminator="operation")]


class GoogleRequest(Strict):
    integration_id: UUID
    read: GoogleRead | None = None
    actions: list[Action] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def check_request(self) -> "GoogleRequest":
        if bool(self.read) == bool(self.actions):
            raise ValueError("Request one read or up to three proposals")
        return self


class DecisionInput(Strict):
    version: int = Field(ge=1, le=1000, strict=True)


class RevisionInput(DecisionInput):
    action: Action
    integration_id: UUID | None = None
