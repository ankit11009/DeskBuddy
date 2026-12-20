from datetime import UTC, datetime, timedelta

import pytest
from test_chat_integration import PREFIX, Fixture, chat_fixture

workspace_fixture = chat_fixture


@pytest.mark.asyncio
async def test_overview_counts_only_authenticated_data(workspace_fixture: Fixture) -> None:
    fixture = workspace_fixture
    await fixture.seed("Ready owner content")
    await fixture.seed("Processing owner content", status="processing")
    await fixture.seed("Failed owner content", status="failed")
    await fixture.seed("Ready secondary content", owner=fixture.other)
    for headers, name in [
        (fixture.headers, "Owner task"),
        (fixture.other_headers, "Foreign task"),
        (fixture.headers, "Completed task"),
    ]:
        created = await fixture.api.post(PREFIX + "/tasks", headers=headers, json={"title": name})
        assert created.status_code == 201
        if name == "Completed task":
            response = await fixture.api.patch(
                PREFIX + "/tasks/" + created.json()["id"], headers=headers, json={"status": "done"}
            )
            assert response.status_code == 200
    response = await fixture.api.get(PREFIX + "/overview", headers=fixture.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["pending_tasks"] == 1
    assert body["ready_documents"] == 1
    assert body["processing_documents"] == 1
    assert body["pending_approvals"] == 0
    assert body["recent_conversations"][0]["id"] == fixture.conversation
    assert {task["title"] for task in body["recent_tasks"]} == {"Owner task", "Completed task"}
    assert body["recent_runs"] == []
    assert (await fixture.api.get(PREFIX + "/overview")).status_code == 401


@pytest.mark.asyncio
async def test_list_search_literal_and_combined_schedule(workspace_fixture: Fixture) -> None:
    fixture = workspace_fixture
    await fixture.seed("Owned content")
    await fixture.seed("Foreign content", owner=fixture.other)
    response = await fixture.api.get(
        PREFIX + "/documents", headers=fixture.headers, params={"q": "FIXTURE", "status": "ready"}
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    result = await fixture.api.get(
        PREFIX + "/documents", headers=fixture.headers, params={"q": "%"}
    )
    assert result.json()["total"] == 0

    now = datetime.now(UTC)
    for title, due, headers in [
        ("Review 90% complete", now - timedelta(days=2), fixture.headers),
        ("Review plan", now - timedelta(days=1), fixture.headers),
        ("Review 70% complete", now + timedelta(days=2), fixture.headers),
        ("Review 100% complete", now - timedelta(days=2), fixture.other_headers),
    ]:
        created = await fixture.api.post(
            PREFIX + "/tasks", headers=headers, json={"title": title, "due_at": due.isoformat()}
        )
        assert created.status_code == 201
    result = await fixture.api.get(
        PREFIX + "/tasks", headers=fixture.headers, params={"q": "%", "schedule": "overdue"}
    )
    assert result.status_code == 200
    assert [row["title"] for row in result.json()] == ["Review 90% complete"]
    result = await fixture.api.get(
        PREFIX + "/tasks", headers=fixture.headers, params={"schedule": "upcoming"}
    )
    assert [row["title"] for row in result.json()] == ["Review 70% complete"]


@pytest.mark.asyncio
async def test_memory_reference_requires_owner_and_active_record(
    workspace_fixture: Fixture,
) -> None:
    fixture = workspace_fixture
    preferences = await fixture.api.patch(
        PREFIX + "/memories/settings", headers=fixture.headers, json={"memory_enabled": True}
    )
    assert preferences.status_code == 200
    created = await fixture.api.post(
        PREFIX + "/memories",
        headers=fixture.headers,
        json={"category": "technical", "key": "answer-structure", "content": "I prefer examples."},
    )
    assert created.status_code == 201
    path = PREFIX + "/memories/" + created.json()["id"]
    owned = await fixture.api.get(path, headers=fixture.headers)
    assert owned.status_code == 200
    assert owned.json()["key"] == "answer-structure"
    assert "embedding" not in owned.json()
    assert (await fixture.api.get(path, headers=fixture.other_headers)).status_code == 404
    assert (await fixture.api.delete(path, headers=fixture.headers)).status_code == 204
    assert (await fixture.api.get(path, headers=fixture.headers)).status_code == 404
