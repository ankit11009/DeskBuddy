import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from test_chat_integration import PREFIX, Fixture, events
from test_chat_integration import chat_fixture as chat_fixture

from app.agent.checkpoints import Checkpoints, thread_config
from app.agent.model import Call, Decision
from app.agent.tools.models import ToolExecution
from app.core.config import Settings
from app.db.models import Task
from app.main import create_app
from app.memory.models import Memory
from app.rag.errors import ChatError
from app.rag.local import LocalModels
from app.runs.models import ChatRun


class Script:
    def __init__(self, *decisions: Decision) -> None:
        self.decisions = iter(decisions)
        self.messages = []

    async def decide(self, messages, tools):
        self.messages.append(list(messages))
        return next(self.decisions)


@pytest.fixture
async def agent(chat_fixture: Fixture) -> AsyncIterator[Fixture]:
    checkpoints = Checkpoints(chat_fixture.settings)
    try:
        await (await checkpoints.open()).setup()
        yield chat_fixture
    finally:
        await checkpoints.close()


def call(name: str, args: dict, identifier: str = "tool1") -> Call:
    return Call(identifier, name, json.dumps(args))


def approved(title: str) -> dict:
    return {"tool": "create_task", "arguments": {"title": title}}


async def test_reviewed_action_runs_once_without_model_or_later_disclosure(agent: Fixture):
    model = Script(Decision("Read-only reply"))
    agent.application.state.chat.agent_model = model
    agent.provider.external = True
    payload = agent.payload(
        mode="agent",
        action_only=True,
        agent_action={
            "tool": "create_task",
            "arguments": {"title": "Reviewed title", "due_at": "2030-01-01T09:00:00+05:30"},
        },
        message="Private local instructions",
    )
    response = events(await agent.api.post(agent.path(), json=payload, headers=agent.headers))
    assert response[-1][0] == "done" and "Task created" in response[-1][1]["content"]
    assert [name for name, _ in response].count("tool_result") == 1
    assert not model.messages and (await agent.run()).provider == "agent_local"
    duplicate = await agent.api.post(agent.path(), json=payload, headers=agent.headers)
    assert duplicate.status_code == 409
    tasks = (await agent.api.get(PREFIX + "/tasks", headers=agent.headers)).json()
    assert len(tasks) == 1 and tasks[0]["title"] == "Reviewed title"
    assert datetime.fromisoformat(tasks[0]["due_at"]) == datetime(2030, 1, 1, 3, 30, tzinfo=UTC)
    followup = agent.payload(mode="agent", message="yes", consent_to_external_provider=True)
    await agent.api.post(agent.path(), json=followup, headers=agent.headers)
    assert len(model.messages) == 1 and "Private local" not in str(model.messages)


async def test_action_only_requires_explicit_scoped_action(agent: Fixture):
    for extra in ({}, {"use_memory": True, "agent_action": approved("No")}, {"action_only": "yes"}):
        payload = agent.payload(mode="agent", message="yes", **{"action_only": True, **extra})
        response = await agent.api.post(agent.path(), json=payload, headers=agent.headers)
        assert response.status_code == 422
    other = await agent.api.post(
        PREFIX + "/tasks", headers=agent.other_headers, json={"title": "Private"}
    )
    path = f"{PREFIX}/tasks/{other.json()['id']}"
    change = {"tool": "update_task", "arguments": {"task_id": other.json()["id"], "status": "done"}}
    payload = agent.payload(mode="agent", action_only=True, agent_action=change)
    result = events(await agent.api.post(agent.path(), json=payload, headers=agent.headers))
    assert "Check the task ID" in result[-1][1]["content"]
    assert (await agent.api.get(path, headers=agent.other_headers)).json()["status"] == "todo"


async def test_read_only_agent_hides_writes_and_denies_chat_confirmation(agent: Fixture):
    class ReadOnly(Script):
        async def decide(self, messages, tools):
            declared = {item["function"]["name"] for item in tools}
            assert declared == {"get_tasks", "get_current_datetime", "search_knowledge"}
            return await super().decide(messages, tools)

    agent.application.state.chat.agent_model = ReadOnly(
        Decision(calls=[call("create_task", {"title": "Unconfirmed"})]), Decision("Done")
    )
    response = events(
        await agent.api.post(
            agent.path(), json=agent.payload(mode="agent", message="yes"), headers=agent.headers
        )
    )
    assert "Agent permissions" in response[-1][1]["content"]
    assert (await agent.api.get(PREFIX + "/tasks", headers=agent.headers)).json() == []


async def test_agent_multistep_write_replay_and_private_checkpoint(agent: Fixture) -> None:
    script = Script(
        Decision(calls=[call("get_current_datetime", {}, "clock")]),
        Decision(calls=[call("create_task", {"title": "Book synthetic rehearsal"}, "write1")]),
        Decision(calls=[call("create_task", {"title": "Book synthetic rehearsal"}, "write2")]),
        Decision("The model text is replaced by a receipt."),
    )
    service = agent.application.state.chat
    service.agent_model = script
    payload = agent.payload(
        mode="agent",
        message="Create a task for the synthetic rehearsal",
        agent_action=approved("Book synthetic rehearsal"),
    )
    stream = events(await agent.api.post(agent.path(), json=payload, headers=agent.headers))
    assert stream[-1][0] == "done", stream
    assert stream[-1][1]["content"].count("Task created") == 1
    run = await agent.run()
    assert run.status == "completed"
    async with agent.db() as db:
        assert (
            await db.scalar(
                select(func.count()).select_from(Task).where(Task.user_id == agent.owner)
            )
            == 1
        )
    receipts = await agent.api.get(f"{PREFIX}/runs/{run.id}/tools", headers=agent.headers)
    assert [row["name"] for row in receipts.json()] == ["get_current_datetime", "create_task"]
    assert "synthetic rehearsal" not in receipts.text
    assert (
        await agent.api.get(f"{PREFIX}/runs/{run.id}/tools", headers=agent.other_headers)
    ).status_code == 404
    assert (
        await agent.api.post(agent.path(), json=payload, headers=agent.headers)
    ).status_code == 409

    # A fresh PostgreSQL saver reads state written through the application's separate pool.
    restarted = Checkpoints(agent.settings)
    try:
        snapshot = await (await restarted.open()).aget_tuple(thread_config(run.id, agent.settings))
        assert snapshot is not None
        data = snapshot.checkpoint["channel_values"]
        assert (
            data["tool_calls"] == 3 and data["model_calls"] == 4 and data["status"] == "completed"
        )
        assert "synthetic rehearsal" not in repr(snapshot)
    finally:
        await restarted.close()


async def test_agent_denies_injected_and_cross_owner_writes(agent: Fixture) -> None:
    service = agent.application.state.chat
    other_task = await agent.api.post(
        PREFIX + "/tasks", headers=agent.other_headers, json={"title": "Other owner's fixture"}
    )
    task_id = other_task.json()["id"]
    service.agent_model = Script(
        Decision(
            calls=[
                call("create_task", {"title": "Unconfirmed"}, "bad"),
                call("update_task", {"task_id": task_id, "status": "done"}, "cross"),
                call("unlisted_tool", {"user_id": str(agent.other)}, "unknown"),
            ]
        ),
        Decision("I created all the tasks."),
    )
    change = {"tool": "update_task", "arguments": {"task_id": task_id, "status": "done"}}
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(
                mode="agent", agent_action=change, message="Change the confirmed task"
            ),
            headers=agent.headers,
        )
    )
    assert stream[-1][0] == "done"
    assert "did not complete" in stream[-1][1]["content"]
    results = [value for name, value in stream if name == "tool_result"]
    assert {item["code"] for item in results} == {
        "tool_confirmation_required",
        "tool_resource_not_found",
        "tool_denied",
    }
    original = await agent.api.get(f"{PREFIX}/tasks/{task_id}", headers=agent.other_headers)
    assert original.json()["status"] == "todo"
    assert (await agent.api.get(PREFIX + "/tasks", headers=agent.headers)).json() == []


async def test_memory_settings_dedup_conflict_edit_delete_and_no_resurrection(
    agent: Fixture,
) -> None:
    memory_url = PREFIX + "/memories"
    data = {
        "category": "communication",
        "key": " response_style ",
        "content": "I prefer concise replies",
    }
    assert (await agent.api.post(memory_url, json=data, headers=agent.headers)).status_code == 409
    assert (
        await agent.api.patch(
            memory_url + "/settings",
            json={"memory_enabled": True, "auto_memory": True},
            headers=agent.headers,
        )
    ).status_code == 200
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="I prefer concise replies"),
            headers=agent.headers,
        )
    )
    assert stream[-1][0] == "done", stream
    rows = (await agent.api.get(memory_url, headers=agent.headers)).json()
    assert len(rows) == 1 and rows[0]["source_type"] == "automatic"
    item = rows[0]["id"]
    result = await agent.api.post(memory_url, json=data, headers=agent.headers)
    assert result.json()["id"] == item
    conflict = await agent.api.post(
        memory_url, json={**data, "content": "I prefer detailed replies"}, headers=agent.headers
    )
    assert conflict.status_code == 409
    secret = await agent.api.post(
        memory_url, json={**data, "content": "My password is synthetic"}, headers=agent.headers
    )
    assert secret.status_code == 422
    private = await agent.api.delete(f"{memory_url}/{item}", headers=agent.other_headers)
    assert private.status_code == 404
    edited = await agent.api.patch(
        f"{memory_url}/{item}",
        json={**data, "content": "I prefer brief replies"},
        headers=agent.headers,
    )
    assert edited.status_code == 200 and edited.json()["id"] != item
    active = edited.json()["id"]
    assert (
        await agent.api.delete(f"{memory_url}/{active}", headers=agent.headers)
    ).status_code == 204
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="I prefer concise replies"),
            headers=agent.headers,
        )
    )
    assert stream[-1][0] == "done"
    assert (await agent.api.get(memory_url, headers=agent.headers)).json() == []
    async with agent.db() as db:
        assert (
            await db.scalar(
                select(func.count()).select_from(Memory).where(Memory.user_id == agent.owner)
            )
            == 0
        )


async def test_knowledge_citations_and_tool_budget(agent: Fixture) -> None:
    source = "The synthetic warehouse opens at noon."
    doc = await agent.seed(source)
    service = agent.application.state.chat
    service.agent_model = Script(
        Decision(calls=[call("search_knowledge", {"query": source})]),
        Decision("The warehouse opens at noon. [S1]"),
    )
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="When does it open?", document_ids=[str(doc)]),
            headers=agent.headers,
        )
    )
    assert stream[-1][0] == "done", stream
    assert stream[-2][1]["sources"][0]["document_id"] == str(doc)
    service.agent_model = Script(
        Decision(
            calls=[
                call("get_current_datetime", {}, str(index))
                for index in range(agent.settings.agent_max_tool_calls + 1)
            ]
        )
    )
    stream = events(
        await agent.api.post(agent.path(), json=agent.payload(mode="agent"), headers=agent.headers)
    )
    assert stream[-1][1]["code"] == "agent_tool_limit"
    assert all(name != "tool_start" for name, _ in stream)


async def test_restart_recovers_committed_write_without_reinvocation(agent: Fixture) -> None:
    began = asyncio.Event()

    class Pause:
        async def decide(self, messages, tools):
            if len(messages) < 3:
                return Decision(
                    calls=[call("create_task", {"title": "Recoverable synthetic task"})]
                )
            began.set()
            await asyncio.Event().wait()

    agent.application.state.chat.agent_model = Pause()
    response = asyncio.create_task(
        agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", agent_action=approved("Recoverable synthetic task")),
            headers=agent.headers,
        )
    )
    await asyncio.wait_for(began.wait(), 8)
    response.cancel()
    with pytest.raises(asyncio.CancelledError):
        await response
    run = await agent.run()
    assert run.status == "interrupted"
    new_app = create_app(agent.settings, local_models=LocalModels(agent.settings))
    async with new_app.router.lifespan_context(new_app):
        async with AsyncClient(
            transport=ASGITransport(app=new_app), base_url="http://deskbuddy.test"
        ) as api:
            endpoint = f"{PREFIX}/runs/{run.id}/resume"
            assert (await api.post(endpoint, headers=agent.other_headers)).status_code == 404
            recovered, second = await asyncio.gather(
                api.post(endpoint, headers=agent.headers), api.post(endpoint, headers=agent.headers)
            )
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["status"] == "completed"
            assert second.json()["assistant_message_id"] == recovered.json()["assistant_message_id"]
    async with agent.db() as db:
        assert (
            await db.scalar(
                select(func.count()).select_from(Task).where(Task.user_id == agent.owner)
            )
            == 1
        )
        assert (
            await db.scalar(
                select(func.count())
                .select_from(ToolExecution)
                .where(ToolExecution.run_id == run.id)
            )
            == 1
        )


async def test_explicit_agent_cancellation_and_forged_thread_rejected(agent: Fixture) -> None:
    waiting = asyncio.Event()

    class Model:
        async def decide(self, messages, tools):
            waiting.set()
            await asyncio.Event().wait()

    agent.application.state.chat.agent_model = Model()
    rejected = await agent.api.post(
        agent.path(),
        json=agent.payload(mode="agent", thread_id=str(uuid4())),
        headers=agent.headers,
    )
    assert rejected.status_code == 422
    request = asyncio.create_task(
        agent.api.post(agent.path(), json=agent.payload(mode="agent"), headers=agent.headers)
    )
    await asyncio.wait_for(waiting.wait(), 8)
    run = await agent.run()
    concurrent = await agent.api.post(
        agent.path(), json=agent.payload(mode="agent"), headers=agent.headers
    )
    assert concurrent.status_code == 409
    response = await agent.api.post(f"{PREFIX}/runs/{run.id}/cancel", headers=agent.headers)
    assert response.json()["status"] == "cancelled"
    stream = events(await request)
    assert stream[-1][0] == "cancelled"
    assert (
        await agent.api.post(f"{PREFIX}/runs/{run.id}/resume", headers=agent.headers)
    ).status_code == 409
    assert [row["role"] for row in await agent.history()] == ["user"]


async def test_agent_tool_timeout_and_model_timeout(agent: Fixture, monkeypatch) -> None:
    from dataclasses import replace

    from app.agent.tools.registry import TOOLS

    async def slow_tool(ctx, args):
        await asyncio.sleep(0.3)
        return {}, {}

    agent.settings.agent_tool_timeout_seconds = 0.1
    service = agent.application.state.chat
    monkeypatch.setitem(
        TOOLS,
        "get_current_datetime",
        replace(
            TOOLS["get_current_datetime"],
            handler=slow_tool,
        ),
    )
    service.agent_model = Script(
        Decision(calls=[call("get_current_datetime", {})]),
        Decision("Time check finished."),
    )
    stream = events(
        await agent.api.post(agent.path(), json=agent.payload(mode="agent"), headers=agent.headers)
    )
    assert next(value for name, value in stream if name == "tool_result")["code"] == "tool_timeout"

    class SlowModel:
        async def decide(self, messages, tools):
            await asyncio.sleep(0.3)
            return Decision("Too late")

    agent.settings.llm_timeout_seconds = 0.1
    service.agent_model = SlowModel()
    stream = events(
        await agent.api.post(agent.path(), json=agent.payload(mode="agent"), headers=agent.headers)
    )
    assert stream[-1][1]["code"] == "provider_timeout"


@pytest.mark.parametrize(
    "setting,limit,code",
    [
        ("agent_max_model_calls", 1, "agent_model_limit"),
        ("agent_recursion_limit", 5, "agent_recursion_limit"),
        ("agent_max_graph_steps", 4, "agent_step_limit"),
    ],
)
async def test_agent_loop_limits(agent: Fixture, setting: str, limit: int, code: str) -> None:
    setattr(agent.settings, setting, limit)
    agent.application.state.chat.agent_model = Script(
        *[Decision(calls=[call("get_current_datetime", {}, f"step{index}")]) for index in range(7)]
    )
    stream = events(
        await agent.api.post(agent.path(), json=agent.payload(mode="agent"), headers=agent.headers)
    )
    assert stream[-1][1]["code"] == code, stream
    assert [row["role"] for row in await agent.history()] == ["user"]


async def test_extraction_failure_keeps_completed_response(agent: Fixture, monkeypatch) -> None:
    service = agent.application.state.chat
    await enable_memory(agent, automatic=True)

    async def unavailable(*args, **kwargs):
        raise ChatError("memory_embedding_unavailable")

    monkeypatch.setattr(service.memory, "automatic", unavailable)
    response = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="I prefer concise replies"),
            headers=agent.headers,
        )
    )
    assert response[-1][0] == "done"
    run = await agent.run()
    saver = await service.agent.checkpoints.open()
    checkpoint = await saver.aget_tuple(thread_config(run.id, agent.settings))
    assert (
        checkpoint
        and checkpoint.checkpoint["channel_values"]["error"] == "memory_extraction_failed"
    )
    assert run.status == "completed"


async def enable_memory(agent: Fixture, *, automatic: bool = False) -> None:
    response = await agent.api.patch(
        PREFIX + "/memories/settings",
        json={"memory_enabled": True, "auto_memory": automatic},
        headers=agent.headers,
    )
    assert response.status_code == 200, response.text


async def add_memory(agent: Fixture, content: str, key: str) -> str:
    response = await agent.api.post(
        PREFIX + "/memories",
        json={"category": "learning", "key": key, "content": content},
        headers=agent.headers,
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


@pytest.mark.parametrize("field", ["use_memory", "consent_to_external_provider"])
async def test_chat_consent_requires_json_boolean(agent: Fixture, field: str) -> None:
    response = await agent.api.post(
        agent.path(), json=agent.payload(mode="agent", **{field: "yes"}), headers=agent.headers
    )
    assert response.status_code == 422
    assert await agent.history() == []


async def test_reject_sensitive_confirmation_before_admission(agent: Fixture) -> None:
    response = await agent.api.post(
        agent.path(),
        json=agent.payload(
            mode="agent",
            agent_action={
                "tool": "save_memory",
                "arguments": {
                    "category": "other",
                    "key": "example",
                    "content": "My password is sample material",
                },
            },
        ),
        headers=agent.headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "memory_content_ineligible"
    assert await agent.history() == []
    await enable_memory(agent)
    response = await agent.api.post(
        PREFIX + "/memories",
        headers=agent.headers,
        json={"category": "other", "key": "example", "content": "pref\u0000erence"},
    )
    assert response.status_code == 422


async def test_chunked_memory_body_is_bounded_before_parsing(agent: Fixture) -> None:
    async def body():
        yield b'{"content":"' + b"a" * 5000
        yield b"a" * 5000 + b'"}'

    response = await agent.api.post(
        PREFIX + "/memories",
        headers={**agent.headers, "Content-Type": "application/json"},
        content=body(),
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"


async def test_duplicate_argument_fields_rejected_and_not_forwarded(agent: Fixture) -> None:
    model = Script(
        Decision(
            calls=[Call("ambiguous", "create_task", '{"title":"discarded","title":"Approved"}')]
        ),
        Decision("No write."),
    )
    agent.application.state.chat.agent_model = model
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", agent_action=approved("Approved")),
            headers=agent.headers,
        )
    )
    assert (
        next(data for name, data in stream if name == "tool_result")["code"]
        == "tool_arguments_invalid"
    )
    assert "discarded" not in str(model.messages[-1])
    assert "did not complete" in stream[-1][1]["content"]


async def test_memory_budget_is_cumulative_and_repeats_omit_disclosed_items(agent: Fixture) -> None:
    await enable_memory(agent)
    first = "I learn best with examples and written notes"
    second = "I learn best with diagrams and worked examples"
    await add_memory(agent, first, "formats-one")
    await add_memory(agent, second, "formats-two")
    agent.settings.memory_context_token_budget = 85
    agent.settings.memory_max_cosine_distance = 2
    model = Script(
        Decision(calls=[call("retrieve_memory", {"query": first}, "first")]),
        Decision(calls=[call("retrieve_memory", {"query": first}, "repeat")]),
        Decision(calls=[call("retrieve_memory", {"query": second}, "second")]),
        Decision("I have enough context."),
    )
    agent.application.state.chat.agent_model = model
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", use_memory=True),
            headers=agent.headers,
        )
    )
    assert stream[-1][0] == "done"
    assert [data["count"] for name, data in stream if name == "tool_result"] == [1, 0, 0]
    assert (
        sum(
            first in str(message.content)
            for message in model.messages[-1]
            if message.type == "tool"
        )
        == 1
    )


async def test_opt_in_after_admission_does_not_authorize_old_message(agent: Fixture) -> None:
    began = asyncio.Event()
    release = asyncio.Event()

    class Paused:
        async def decide(self, messages, tools):
            began.set()
            await release.wait()
            return Decision("Acknowledged.")

    agent.application.state.chat.agent_model = Paused()
    request = asyncio.create_task(
        agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="I prefer concise replies"),
            headers=agent.headers,
        )
    )
    await asyncio.wait_for(began.wait(), 3)
    await enable_memory(agent, automatic=True)
    release.set()
    assert events(await request)[-1][0] == "done"
    assert (await agent.api.get(PREFIX + "/memories", headers=agent.headers)).json() == []


async def test_duplicate_automatic_memory_emits_a_save_only_once(agent: Fixture) -> None:
    await enable_memory(agent, automatic=True)
    for expected in (1, 0):
        response = await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="I prefer concise replies"),
            headers=agent.headers,
        )
        stream = events(response)
        saved = [
            item
            for name, item in stream
            if name == "tool_result" and item["name"] == "automatic_memory"
        ]
        assert len(saved) == expected


async def test_explicit_resave_refreshes_an_incompatible_embedding(agent: Fixture) -> None:
    from uuid import UUID

    await enable_memory(agent)
    content = "I learn best with examples"
    memory_id = UUID(await add_memory(agent, content, "learning-style"))
    async with agent.db.begin() as db:
        await db.execute(
            update(Memory).where(Memory.id == memory_id).values(embedding_revision="1" * 40)
        )
    service = agent.application.state.chat
    assert await service.memory.retrieve(agent.owner, content) == []
    assert await add_memory(agent, content, "learning-style") == str(memory_id)
    assert [item.id for item in await service.memory.retrieve(agent.owner, content)] == [memory_id]


async def test_completed_read_only_run_has_no_recoverable_action(agent: Fixture) -> None:
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="What time is it?"),
            headers=agent.headers,
        )
    )
    assert stream[-1][0] == "done"
    run = await agent.run()
    response = await agent.api.post(f"{PREFIX}/runs/{run.id}/resume", headers=agent.headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "agent_recovery_unavailable"


async def test_deleted_memory_cannot_be_used_to_commit_an_answer(
    agent: Fixture, monkeypatch
) -> None:
    await enable_memory(agent)
    content = "I learn best with examples"
    memory_id = await add_memory(agent, content, "learning-style")
    service = agent.application.state.chat
    service.agent_model = Script(
        Decision(calls=[call("retrieve_memory", {"query": content})]),
        Decision("The remembered preference is examples."),
    )
    original = service.finish

    async def delete_then_finish(*args, **kwargs):
        result = await agent.api.delete(f"{PREFIX}/memories/{memory_id}", headers=agent.headers)
        assert result.status_code == 204
        return await original(*args, **kwargs)

    monkeypatch.setattr(service, "finish", delete_then_finish)
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", use_memory=True),
            headers=agent.headers,
        )
    )
    assert stream[-1][1]["code"] == "agent_memory_changed"
    assert [message["role"] for message in await agent.history()] == ["user"]


async def test_timeout_during_post_commit_extraction_still_reports_done(
    agent: Fixture, monkeypatch
) -> None:
    await enable_memory(agent, automatic=True)
    agent.settings.agent_timeout_seconds = 0.5
    service = agent.application.state.chat
    entered = asyncio.Event()

    async def blocked(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(service.memory, "automatic", blocked)
    stream = events(
        await agent.api.post(
            agent.path(),
            json=agent.payload(mode="agent", message="I prefer concise replies"),
            headers=agent.headers,
        )
    )
    assert entered.is_set()
    assert stream[-1][0] == "done"
    assert (await agent.run()).status == "completed"


async def test_prune_removes_abandoned_expired_checkpoints_and_preserves_recent(
    agent: Fixture,
) -> None:
    for _ in range(2):
        stream = events(
            await agent.api.post(
                agent.path(),
                json=agent.payload(mode="agent"),
                headers=agent.headers,
            )
        )
        assert stream[-1][0] == "done"
        if _ == 0:
            old = await agent.run()
    recent = await agent.run()
    async with agent.db.begin() as db:
        await db.execute(
            update(ChatRun)
            .where(ChatRun.id == old.id)
            .values(
                status="running",
                completed_at=None,
                deadline_at=datetime.now(UTC) - timedelta(days=21),
            )
        )
    store = agent.application.state.chat.agent.checkpoints
    saver = await store.open()
    assert await saver.aget_tuple(thread_config(old.id, agent.settings)) is not None
    assert await store.prune(saver) >= 1
    assert await saver.aget_tuple(thread_config(old.id, agent.settings)) is None
    assert await saver.aget_tuple(thread_config(recent.id, agent.settings)) is not None


async def test_reused_provider_call_id_isolated_and_unsourced_citation_rejected(
    agent: Fixture,
) -> None:
    model = Script(
        Decision(calls=[call("get_current_datetime", {}, "reused")]),
        Decision(calls=[call("get_tasks", {}, "reused")]),
        Decision("An unsupported claim [S1]."),
    )
    agent.application.state.chat.agent_model = model
    stream = events(
        await agent.api.post(agent.path(), json=agent.payload(mode="agent"), headers=agent.headers)
    )
    results = [data for name, data in stream if name == "tool_result"]
    assert [item["name"] for item in results] == ["get_current_datetime", "get_tasks"]
    assert all(item["status"] == "succeeded" for item in results)
    assert len({item["execution_id"] for item in results}) == 2
    assert stream[-1][0] == "done"
    assert "couldn’t find enough evidence" in (await agent.history())[-1]["content"]


async def test_groq_local_tool_message_protocol_uses_shared_client() -> None:
    import groq
    import httpx
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from app.agent.model import GroqToolModel
    from app.agent.tools.registry import TOOLS
    from app.llm.provider import GroqProvider

    provider = GroqProvider(Settings(llm_model="synthetic"))
    seen = []

    def transport(request: httpx.Request):
        body = json.loads(request.content)
        seen.append(body)
        assert body["tool_choice"] == "auto" and body["parallel_tool_calls"] is False
        assert body["tools"][0]["function"]["name"] == "get_current_datetime"
        if len(seen) == 1:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "clock_a",
                        "type": "function",
                        "function": {"name": "get_current_datetime", "arguments": "{}"},
                    }
                ],
            }
            reason = "tool_calls"
        elif len(seen) == 2:
            assert body["messages"][-1]["tool_call_id"] == "clock_a"
            assert body["messages"][-1]["role"] == "tool"
            message = {"role": "assistant", "content": "The time tool returned UTC."}
            reason = "stop"
        else:
            message = {"role": "assistant", "content": None, "tool_calls": []}
            reason = "tool_calls"
        return httpx.Response(
            200,
            json={
                "id": "synthetic",
                "created": 0,
                "model": "synthetic",
                "object": "chat.completion",
                "choices": [{"index": 0, "message": message, "finish_reason": reason}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
            },
        )

    async with groq.AsyncGroq(
        api_key="synthetic-key",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(transport),
        ),
    ) as client:
        provider.client = client
        model = GroqToolModel(provider)
        declaration = [TOOLS["get_current_datetime"].declaration()]
        question = HumanMessage(content="What time is it?")
        choice = await model.decide([question], declaration)
        assert choice.calls == [call("get_current_datetime", {}, "clock_a")]
        assert choice.usage and choice.usage.input_tokens == 12
        assistant = AIMessage(
            content="",
            additional_kwargs={
                "tool_calls": [
                    {
                        "id": "clock_a",
                        "type": "function",
                        "function": {"name": "get_current_datetime", "arguments": "{}"},
                    }
                ],
            },
        )
        final = await model.decide(
            [
                question,
                assistant,
                ToolMessage(content='{"timezone":"UTC"}', tool_call_id="clock_a"),
            ],
            declaration,
        )
        assert final.text == "The time tool returned UTC." and not final.calls
        with pytest.raises(ChatError, match="provider_invalid_tool_call"):
            await model.decide([question], declaration)
