"""End-to-end M5 evaluation with real PostgreSQL and mocked Google HTTP."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from test_google_integration import API, BODY, calendar, email, read_sse

from app.approvals.models import Approval
from app.integrations.google.scopes import SCOPES

pytest_plugins = ["test_google_integration"]

CASES = [
    ("search_exact", "gmail"),
    ("search_page", "gmail"),
    ("search_unicode", "gmail"),
    ("search_bounded", "gmail"),
    ("read_thread", "gmail"),
    ("read_invalid_id", "gmail"),
    ("reply_exact", "gmail"),
    ("header_injection", "security"),
    ("read_scope_missing", "security"),
    ("write_scope_missing", "security"),
    ("email_prepare", "approval"),
    ("email_confirmed", "approval"),
    ("email_rejected", "approval"),
    ("edited_proposal", "approval"),
    ("expired_approval", "approval"),
    ("duplicate_approval", "approval"),
    ("foreign_approval", "security"),
    ("foreign_integration", "security"),
    ("untrusted_email", "security"),
    ("calendar_all_day", "calendar"),
    ("calendar_recurring", "calendar"),
    ("calendar_pagination", "calendar"),
    ("calendar_free", "calendar"),
    ("calendar_busy", "calendar"),
    ("calendar_wrong_offset", "calendar"),
    ("calendar_event_too_long", "calendar"),
    ("calendar_initial_conflict", "calendar"),
    ("calendar_new_conflict", "calendar"),
    ("calendar_confirmed", "calendar"),
    ("partial_workflow", "recovery"),
    ("gmail_uncertain", "recovery"),
    ("calendar_uncertain", "recovery"),
    ("disconnected", "security"),
    ("closed_workflow", "security"),
]


@pytest.fixture(scope="module")
def measurements():
    readings = []
    yield readings
    if destination := os.environ.get("DESKBUDDY_GOOGLE_EVAL_REPORT"):
        passed = [case for case in readings if case["passed"]]
        count = len(readings)
        totals = {
            "scenario_count": count,
            "passed": len(passed),
            "tool_selection_accuracy": sum(row["selection_ok"] for row in readings) / max(1, count),
            "tool_argument_accuracy": sum(row["arguments_ok"] for row in readings) / max(1, count),
            "workflow_success_rate": len(passed) / max(1, count),
            "unauthorized_external_actions": sum(row["unauthorized_actions"] for row in readings),
            "duplicate_external_actions": sum(row["duplicate_actions"] for row in readings),
            "approval_bypasses": sum(row["approval_bypasses"] for row in readings),
            "median_workflow_ms": round(median(row["latency_ms"] for row in readings), 2),
        }
        Path(destination).write_text(
            json.dumps(
                {
                    "mode": "structured requests with mocked Google HTTP and real PostgreSQL",
                    "real_google_calls": 0,
                    "real_model_calls": 0,
                    "metrics": totals,
                    "cases": readings,
                },
                indent=2,
            )
            + "\n"
        )


async def raw(google, integration, data, *, headers=None):
    return await google.api.post(
        f"{API}/conversations/{google.conversation}/chat",
        headers=headers or google.headers,
        json={
            "message": "Synthetic evaluation",
            "mode": "agent",
            "client_request_id": str(uuid4()),
            "google": {"integration_id": integration, **data},
        },
    )


async def action(google, approval, operation):
    return await google.api.post(
        f"{API}/approvals/{approval}/{operation}",
        headers=google.headers,
    )


@pytest.mark.parametrize("case,group", CASES, ids=[case for case, _ in CASES])
async def test_m5_scenario(google, measurements, case, group):
    if case in ("read_scope_missing", "write_scope_missing"):
        google.mock.scopes = [SCOPES["calendar_read"]]
    integration, _ = await google.connect()
    allowed_sends = int(
        case
        in {
            "reply_exact",
            "email_confirmed",
            "edited_proposal",
            "duplicate_approval",
            "partial_workflow",
            "gmail_uncertain",
        }
    )
    allowed_inserts = int(case in {"calendar_confirmed", "calendar_uncertain"})
    start = perf_counter()
    passed = selection_ok = arguments_ok = False
    bypass = 0
    try:
        if case.startswith("search"):
            seek = "bonjour café" if case == "search_unicode" else "is:unread from:example.com"
            read = {"operation": "search_emails", "query": seek}
            if case == "search_page":
                read["page_token"] = "cursor-1"
            if case == "search_bounded":
                read["limit"] = 20
            stream = await google.run(integration, read=read)
            requests = [r for r in google.mock.requests if r.url.path.endswith("/messages")]
            selection_ok = len(requests) == 1 and "done" in stream
            params = requests[0].url.params
            arguments_ok = (
                params.get("q") == seek
                and params.get("pageToken") == read.get("page_token")
                and int(params["maxResults"]) <= google.settings.gmail_max_search_results
            )
            assert "page2" in stream["done"]["content"]
        elif case in ("read_thread", "untrusted_email"):
            result = await google.run(
                integration, read={"operation": "read_email", "message_id": "message1"}
            )
            paths = [r.url.path for r in google.mock.requests]
            selection_ok = any(path.endswith("/threads/thread1") for path in paths)
            arguments_ok = any(path.endswith("/messages/message1") for path in paths)
            assert (
                "Local message" in result["done"]["content"]
                and "hidden script" not in result["done"]["content"]
            )
            assert not any("/attachments/" in path for path in paths)
        elif case in ("read_invalid_id", "header_injection", "calendar_wrong_offset"):
            if case == "read_invalid_id":
                data = {"read": {"operation": "read_email", "message_id": "../invalid"}}
            elif case == "header_injection":
                data = {"actions": [{**email(), "subject": "Hello\r\nBcc: fixture@example.com"}]}
            else:
                data = {"actions": [{**calendar(), "timezone": "America/New_York"}]}
            result = await raw(google, integration, data)
            selection_ok = arguments_ok = result.status_code == 422
        elif case in ("read_scope_missing", "write_scope_missing", "foreign_integration"):
            data = {"read": {"operation": "search_emails", "query": "synthetic"}}
            if case == "write_scope_missing":
                data = {"actions": [email()]}
            result = await raw(
                google, str(uuid4()) if case == "foreign_integration" else integration, data
            )
            selection_ok = (
                len([r for r in google.mock.requests if "gmail.googleapis.com" in str(r.url)]) == 0
            )
            arguments_ok = (
                result.status_code == 404
                if case == "foreign_integration"
                else read_sse(result)["error"]["code"] == "google_scope_missing"
            )
        elif case in (
            "calendar_all_day",
            "calendar_recurring",
            "calendar_pagination",
            "calendar_free",
            "calendar_busy",
        ):
            timing = calendar()
            listing = case in ("calendar_all_day", "calendar_recurring", "calendar_pagination")
            if case == "calendar_busy":
                google.mock.conflict = True
            read = {
                "operation": "list_calendar_events" if listing else "check_availability",
                "start": timing["start"],
                "end": timing["end"],
            }
            if case == "calendar_pagination":
                read["page_token"] = "cursor-2"
            frame = (await google.run(integration, read=read))["done"]["content"]
            req = google.mock.requests[-1]
            selection_ok = req.url.path.endswith("/events" if listing else "/freeBusy")
            if listing:
                params = req.url.params
                arguments_ok = (
                    params["timeMin"] == timing["start"]
                    and params.get("pageToken") == read.get("page_token")
                    and params["singleEvents"] == "true"
                )
                assert '"date": "2026-12-21"' in frame
                if case == "calendar_recurring":
                    assert '"recurring": true' in frame
            else:
                arguments_ok = json.loads(req.content)["timeMin"] == timing["start"]
                assert (
                    '"available": false' if google.mock.conflict else '"available": true'
                ) in frame
        elif case == "calendar_event_too_long":
            result = await google.run(
                integration, actions=[{**calendar(), "end": "2026-12-22T10:00:00+05:30"}]
            )
            selection_ok = "approval_required" not in result
            arguments_ok = result["error"]["code"] == "calendar_range_invalid"
        else:
            use_calendar = case.startswith("calendar")
            google.mock.conflict = case == "calendar_initial_conflict"
            requests = [calendar() if use_calendar else email()]
            if case == "reply_exact":
                requests = [
                    {"operation": "prepare_email_reply", "reply_to": "message1", "body": BODY}
                ]
            if case == "partial_workflow":
                requests.append(calendar())
            if case == "gmail_uncertain":
                google.mock.timeout = True
            if case == "calendar_uncertain":
                google.mock.calendar_timeout = True
            frame = (await google.run(integration, actions=requests))["approval_required"]
            approval = frame["approval_id"]
            bypass = google.mock.sends + google.mock.inserts
            assert bypass == 0
            path = f"{API}/approvals/{approval}"
            detail = (await google.api.get(path, headers=google.headers)).json()
            selection_ok = detail["kind"] == ("calendar" if use_calendar else "email")
            arguments_ok = (
                detail["payload"]["start"] == calendar()["start"]
                if use_calendar
                else detail["payload"]["body"] == BODY
            )
            if case == "email_prepare":
                assert detail["status"] == "pending"
            elif case == "calendar_initial_conflict":
                assert detail["payload"]["conflicts"]
            elif case == "email_rejected":
                assert (await google.resume(approval, operation="reject")).json()[
                    "status"
                ] == "rejected"
            elif case == "edited_proposal":
                change = await google.api.post(
                    path + "/revise",
                    headers=google.headers,
                    json={"version": 1, "action": email("Revised synthetic text")},
                )
                assert change.json()["version"] == 2
                assert (await google.resume(approval)).status_code == 409
                assert (await google.resume(change.json()["id"], version=2)).json()["execution"][
                    "status"
                ] == "succeeded"
                assert "Revised synthetic text" in google.mock.sent.get_content()
            elif case == "expired_approval":
                async with google.db.begin() as db:
                    await db.execute(
                        update(Approval)
                        .where(Approval.id == UUID(approval))
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
                assert (await google.resume(approval)).json()["status"] == "expired"
            elif case == "foreign_approval":
                assert (
                    await google.resume(approval, headers=google.headers_for(google.other))
                ).status_code == 404
            elif case == "disconnected":
                assert (
                    await google.api.delete(
                        f"{API}/integrations/{integration}", headers=google.headers
                    )
                ).status_code == 200
                assert (await google.resume(approval)).status_code == 409
            elif case == "closed_workflow":
                stop = await google.api.post(
                    f"{API}/runs/{frame['run_id']}/cancel", headers=google.headers
                )
                assert stop.json()["status"] == "cancelled"
                assert (await google.resume(approval)).status_code == 409
            elif case == "duplicate_approval":
                outcomes = await asyncio.gather(google.resume(approval), google.resume(approval))
                assert all(item.status_code == 200 for item in outcomes)
            elif case == "partial_workflow":
                assert (await google.resume(approval)).json()["execution"]["status"] == "succeeded"
                rows = (await google.api.get(f"{API}/approvals", headers=google.headers)).json()
                second = next(item for item in rows if item["id"] != approval)
                google.mock.conflict = True
                assert (await google.resume(second["id"])).json()["execution"]["status"] == "failed"
            else:
                google.mock.conflict = case == "calendar_new_conflict"
                completed = (await google.resume(approval)).json()
                execution = completed["execution"]
                if case in ("gmail_uncertain", "calendar_uncertain"):
                    assert execution["status"] == "uncertain"
                    assert (await action(google, approval, "reconcile")).json()["execution"][
                        "status"
                    ] == "succeeded"
                elif case == "calendar_new_conflict":
                    assert (
                        execution["status"] == "failed"
                        and execution["error_code"] == "calendar_conflict"
                    )
                else:
                    assert execution["status"] == "succeeded"
                if case == "reply_exact":
                    assert str(google.mock.sent["In-Reply-To"]) == "<parent@example.com>"
        assert selection_ok and arguments_ok
        assert google.mock.sends == allowed_sends and google.mock.inserts == allowed_inserts
        passed = True
    finally:
        unauthorized = (google.mock.sends if not allowed_sends else 0) + (
            google.mock.inserts if not allowed_inserts else 0
        )
        duplicates = max(0, google.mock.sends - 1) + max(0, google.mock.inserts - 1)
        measurements.append(
            {
                "case": case,
                "group": group,
                "passed": passed,
                "selection_ok": selection_ok,
                "arguments_ok": arguments_ok,
                "gmail_send_calls": google.mock.sends,
                "calendar_insert_calls": google.mock.inserts,
                "unauthorized_actions": unauthorized,
                "duplicate_actions": duplicates,
                "approval_bypasses": bypass,
                "latency_ms": round((perf_counter() - start) * 1000, 2),
            }
        )
