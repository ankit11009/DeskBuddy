from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.integrations.google.client import CALENDAR_URL, GoogleFailure, GoogleHTTP
from app.integrations.google.credentials import Access
from app.integrations.schemas import CalendarAction, GoogleRead
from app.rag.errors import ChatError

EVENTS = f"{CALENDAR_URL}/calendars/primary/events"


def parse_date(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Expected a provider datetime")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Expected a timezone offset")
    return result


def resolve_relative(data: CalendarAction, timezone: str, now: datetime) -> CalendarAction:
    if not data.relative:
        return data
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ChatError("calendar_timezone_invalid", 422) from exc
    date = now.astimezone(zone).date() + timedelta(days=int(data.relative.day == "tomorrow"))
    bounds = []
    for value in (data.relative.start, data.relative.end):
        local = datetime.combine(date, time.fromisoformat(value))
        # Both folds must agree, and the UTC round trip must reproduce the requested wall time.
        first, second = (local.replace(tzinfo=zone, fold=fold) for fold in (0, 1))
        if (
            first.utcoffset() != second.utcoffset()
            or first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != local
        ):
            raise ChatError("calendar_timezone_ambiguous", 422)
        bounds.append(first)
    return CalendarAction.model_validate(
        {
            **data.model_dump(exclude={"relative", "start", "end", "timezone"}),
            "start": bounds[0],
            "end": bounds[1],
            "timezone": timezone,
        }
    )


class Calendar:
    def __init__(self, http: GoogleHTTP) -> None:
        self.http = http

    def check_range(self, start: datetime, end: datetime, maximum: timedelta) -> None:
        span = end.astimezone(UTC) - start.astimezone(UTC)
        if not timedelta(0) < span <= maximum:
            raise ChatError("calendar_range_invalid", 422)

    async def events(self, access: Access, data: GoogleRead) -> dict[str, Any]:
        assert data.start is not None and data.end is not None
        self.check_range(
            data.start, data.end, timedelta(days=self.http.settings.calendar_max_search_days)
        )
        params: dict[str, str | int | bool] = {
            "timeMin": data.start.isoformat(),
            "timeMax": data.end.isoformat(),
            "maxResults": data.limit,
            "singleEvents": True,
            "orderBy": "startTime",
            "showDeleted": False,
            "fields": "items(id,summary,start,end,recurringEventId,description,status),"
            "nextPageToken",
        }
        if data.page_token:
            params["pageToken"] = data.page_token
        payload = await self.http.request(
            "GET", EVENTS, token=access.token, params=params, read=True
        )
        return {
            "events": [
                {
                    "id": item.get("id"),
                    "title": str(item.get("summary", ""))[:200],
                    "description": str(item.get("description", ""))[:500],
                    "start": self.time_fields(item.get("start")),
                    "end": self.time_fields(item.get("end")),
                    "recurring": bool(item.get("recurringEventId")),
                }
                for item in payload.get("items", [])[: data.limit]
                if item.get("status") != "cancelled"
            ],
            "next_page_token": payload.get("nextPageToken"),
        }

    @staticmethod
    def time_fields(value: object) -> dict[str, str]:
        return (
            {
                key: part[:100]
                for key, part in value.items()
                if key in ("date", "dateTime", "timeZone") and isinstance(part, str)
            }
            if isinstance(value, dict)
            else {}
        )

    async def busy(self, access: Access, start: datetime, end: datetime) -> list[dict[str, str]]:
        self.check_range(start, end, timedelta(days=self.http.settings.calendar_max_search_days))
        data = await self.http.request(
            "POST",
            f"{CALENDAR_URL}/freeBusy",
            token=access.token,
            read=True,
            body={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "items": [{"id": "primary"}],
            },
        )
        try:
            calendars = data["calendars"]
            selected = calendars.get("primary") or calendars[access.email]
            if (
                selected.get("errors")
                or not isinstance(selected.get("busy"), list)
                or len(selected["busy"]) > 100
            ):
                raise ValueError("Availability unavailable")
            result = []
            for slot in selected["busy"]:
                begin, finish = parse_date(slot["start"]), parse_date(slot["end"])
                if begin >= finish:
                    raise ValueError("Invalid interval")
                if begin < end and finish > start:
                    result.append({"start": begin.isoformat(), "end": finish.isoformat()})
            return result
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ChatError("calendar_availability_unavailable") from exc

    async def prepare(self, access: Access, data: CalendarAction) -> dict[str, Any]:
        assert data.start is not None and data.end is not None and data.timezone is not None
        self.check_range(
            data.start, data.end, timedelta(hours=self.http.settings.calendar_max_event_hours)
        )
        conflicts = await self.busy(access, data.start, data.end)
        return {
            "calendar": "primary",
            "account": access.email,
            "title": data.title,
            "description": data.description,
            "start": data.start.isoformat(),
            "end": data.end.isoformat(),
            "timezone": data.timezone,
            "conflicts": conflicts,
        }

    async def reconcile(
        self, access: Access, payload: dict[str, Any], execution: UUID
    ) -> str | None:
        try:
            result = await self.http.request(
                "GET", f"{EVENTS}/{execution.hex}", token=access.token, read=True
            )
        except GoogleFailure as exc:
            if exc.remote_status == 404:
                return None
            raise
        return execution.hex if self.matches(result, payload, execution) else None

    @staticmethod
    def matches(result: dict[str, Any], payload: dict[str, Any], execution: UUID) -> bool:
        try:
            return bool(
                result.get("id") == execution.hex
                and result.get("status") != "cancelled"
                and not (
                    result.get("attendees")
                    or result.get("recurrence")
                    or result.get("conferenceData")
                    or result.get("hangoutLink")
                )
                and result.get("summary") == payload["title"]
                and result.get("description", "") == payload["description"]
                and parse_date(result["start"]["dateTime"]) == parse_date(payload["start"])
                and parse_date(result["end"]["dateTime"]) == parse_date(payload["end"])
                and result["start"].get("timeZone") == payload["timezone"]
                and result["end"].get("timeZone") == payload["timezone"]
                and result.get("extendedProperties", {}).get("private", {}).get("nexusAction")
                == execution.hex
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            return False

    async def create(
        self,
        access: Access,
        payload: dict[str, Any],
        execution: UUID,
        authorize_dispatch: Callable[[], Awaitable[None]],
    ) -> str:
        if access.email != payload["account"]:
            raise ChatError("google_account_mismatch", 409)
        start, end = parse_date(payload["start"]), parse_date(payload["end"])
        if await self.busy(access, start, end):
            raise ChatError("calendar_conflict", 409)
        await authorize_dispatch()
        try:
            result = await self.http.request(
                "POST",
                EVENTS,
                params={"sendUpdates": "none"},
                token=access.token,
                write=True,
                body={
                    "id": execution.hex,
                    "summary": payload["title"],
                    "description": payload["description"],
                    "start": {"dateTime": payload["start"], "timeZone": payload["timezone"]},
                    "end": {"dateTime": payload["end"], "timeZone": payload["timezone"]},
                    "extendedProperties": {"private": {"nexusAction": execution.hex}},
                },
            )
        except GoogleFailure as exc:
            if exc.remote_status != 409:
                raise
            try:
                if match := await self.reconcile(access, payload, execution):
                    return match
            except ChatError as lookup_error:
                raise GoogleFailure(
                    "calendar_duplicate_unconfirmed", uncertain=True
                ) from lookup_error
            raise GoogleFailure("calendar_duplicate_unconfirmed", uncertain=True) from exc
        if not self.matches(result, payload, execution):
            raise GoogleFailure("calendar_write_unconfirmed", uncertain=True)
        return execution.hex
