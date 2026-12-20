from typing import Literal

Capability = Literal[
    "gmail_read", "gmail_send", "calendar_read", "calendar_availability", "calendar_write"
]

SCOPES: dict[Capability, str] = {
    "gmail_read": "https://www.googleapis.com/auth/gmail.readonly",
    "gmail_send": "https://www.googleapis.com/auth/gmail.send",
    "calendar_read": "https://www.googleapis.com/auth/calendar.events.owned.readonly",
    "calendar_availability": "https://www.googleapis.com/auth/calendar.freebusy",
    "calendar_write": "https://www.googleapis.com/auth/calendar.events.owned",
}
IDENTITY = ("openid", "email")


def capabilities(scopes: list[str]) -> list[Capability]:
    return [
        feature
        for feature, scope in SCOPES.items()
        if scope in scopes or (feature == "calendar_read" and SCOPES["calendar_write"] in scopes)
    ]
