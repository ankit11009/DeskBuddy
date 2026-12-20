import asyncio
import json
from collections.abc import Mapping
from typing import Any

import httpx

from app.core.config import Settings
from app.rag.errors import ChatError

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
IDENTITY_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR_URL = "https://www.googleapis.com/calendar/v3"


class GoogleFailure(ChatError):
    def __init__(
        self, code: str, remote_status: int | None = None, *, uncertain: bool = False
    ) -> None:
        super().__init__(code, 503)
        self.remote_status = remote_status
        self.uncertain = uncertain


class GoogleHTTP:
    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self.client = httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=settings.google_api_timeout_seconds,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=8),
        )

    async def request(
        self,
        method: str,
        url: str,
        *,
        token: str | None = None,
        params: Mapping[str, str | int | bool] | None = None,
        form: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        limit: int = 65536,
        read: bool = False,
        write: bool = False,
        empty: bool = False,
    ) -> dict[str, Any]:
        attempts = 2 if read else 1
        for attempt in range(attempts):
            if attempt:
                await asyncio.sleep(0.1)
            try:
                async with asyncio.timeout(self.settings.google_api_timeout_seconds):
                    async with self.client.stream(
                        method,
                        url,
                        params=params,
                        data=form,
                        json=body,
                        headers={"Authorization": f"Bearer {token}"} if token else {},
                    ) as response:
                        status = response.status_code
                        if read and attempt == 0 and status in (429, 500, 502, 503, 504):
                            continue
                        if status >= 500 or status == 408:
                            raise GoogleFailure("google_unavailable", status, uncertain=write)
                        raw = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=8192):
                            if len(raw) + len(chunk) > limit:
                                raise GoogleFailure(
                                    "google_response_too_large",
                                    status,
                                    uncertain=write and status < 300,
                                )
                            raw.extend(chunk)
                        if 200 <= status < 300 and empty:
                            return {}
                        try:
                            result = json.loads(raw)
                        except (ValueError, RecursionError) as exc:
                            raise GoogleFailure(
                                "google_response_invalid", status, uncertain=write and status < 300
                            ) from exc
                        if not isinstance(result, dict):
                            raise GoogleFailure(
                                "google_response_invalid", status, uncertain=write and status < 300
                            )
                        if 200 <= status < 300:
                            return dict(result)
                        code = {
                            400: "google_request_rejected",
                            401: "google_reconnect_required",
                            403: "google_permission_denied",
                            404: "google_resource_not_found",
                            409: "google_resource_conflict",
                            429: "google_rate_limited",
                        }.get(status, "google_request_rejected")
                        if url == TOKEN_URL and result.get("error") == "invalid_grant":
                            code = "google_invalid_grant"
                        raise GoogleFailure(code, status)
            except (TimeoutError, httpx.TransportError) as exc:
                if attempt + 1 == attempts:
                    raise GoogleFailure("google_timeout", uncertain=write) from exc
        raise GoogleFailure("google_unavailable")
