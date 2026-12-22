import json

import groq
import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.provider import GroqProvider
from app.rag.errors import ChatError


async def test_agent_probe_accepts_namespaced_model_from_catalog(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.agent import probe
    from app.agent.model import Call, Decision

    model = "example/model"
    catalog = SimpleNamespace(data=[SimpleNamespace(id=model, active=True)])
    client = SimpleNamespace(models=SimpleNamespace(list=AsyncMock(return_value=catalog)))
    provider = SimpleNamespace(client=client, model=model, close=AsyncMock())
    monkeypatch.setattr(probe, "GroqProvider", lambda _: provider)
    decide = AsyncMock(return_value=Decision(calls=[Call("probe", "get_current_datetime", "{}")]))
    monkeypatch.setattr(probe.GroqToolModel, "decide", decide)
    await probe.main()
    decide.assert_awaited_once()
    provider.close.assert_awaited_once()
    catalog.data.clear()
    with pytest.raises(SystemExit, match="unavailable"):
        await probe.main()
    decide.assert_awaited_once()


async def test_groq_sdk_stream_contract_and_reported_usage() -> None:
    def respond(request):
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["max_completion_tokens"] == 750
        assert "tools" not in payload
        common = {
            "id": "fake-chunk",
            "created": 0,
            "model": "synthetic-model",
            "object": "chat.completion.chunk",
        }
        chunks = [
            {**common, "choices": [{"index": 0, "delta": {"content": "Synthetic"}}]},
            {
                **common,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "x_groq": {
                    "usage": {"prompt_tokens": 11, "completion_tokens": 2, "total_tokens": 13}
                },
            },
        ]
        wire = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=wire, headers={"Content-Type": "text/event-stream"})

    settings = Settings(llm_model="synthetic-model")
    provider = GroqProvider(settings)
    async with groq.AsyncGroq(
        api_key="synthetic-key",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    ) as client:
        provider.client = client
        chunks = [chunk async for chunk in provider.stream([{"role": "user", "content": "Ping"}])]
        assert chunks[0].text == "Synthetic"
        assert chunks[-1].finished
        assert chunks[-1].usage and chunks[-1].usage.input_tokens == 11


@pytest.mark.parametrize(
    "http_status,code", [(401, "provider_credentials"), (429, "provider_rate_limit")]
)
async def test_groq_failures_are_safe(http_status: int, code: str) -> None:
    provider = GroqProvider(Settings(llm_model="synthetic-model", groq_api_key=SecretStr("")))
    async with groq.AsyncGroq(
        api_key="synthetic-key",
        max_retries=0,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    http_status,
                    json={"error": {"message": "upstream details never exposed"}},
                )
            )
        ),
    ) as client:
        provider.client = client
        with pytest.raises(ChatError, match=code):
            await provider.generate([{"role": "user", "content": "Ping"}])


async def test_groq_consent_destination_cannot_be_overridden(monkeypatch) -> None:
    monkeypatch.setenv("GROQ_BASE_URL", "https://configured-gateway.invalid")
    settings = Settings(llm_model="synthetic-model", groq_api_key=SecretStr("synthetic-key"))
    provider = GroqProvider(settings)
    try:
        assert provider.client and provider.client.base_url.host == "api.groq.com"
        assert provider.client.base_url.scheme == "https"
    finally:
        await provider.close()
    monkeypatch.setenv("GROQ_CUSTOM_HEADERS", "Host: configured-gateway.invalid")
    provider = GroqProvider(settings)
    assert provider.client is None
    with pytest.raises(ChatError, match="provider_configuration_unsafe"):
        await provider.generate([{"role": "user", "content": "Synthetic prompt"}])
    monkeypatch.delenv("GROQ_CUSTOM_HEADERS")
    settings.llm_model = "groq/compound-mini"
    provider = GroqProvider(settings)
    assert provider.client is None
    with pytest.raises(ChatError, match="provider_model_unsupported"):
        await provider.generate([{"role": "user", "content": "Synthetic prompt"}])


async def test_groq_standalone_stream_has_deadline_and_closes_response() -> None:
    import asyncio

    closed = asyncio.Event()

    class SlowBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b": heartbeat\n\n"
            await asyncio.sleep(5)

        async def aclose(self):
            closed.set()

    provider = GroqProvider(Settings(llm_model="synthetic", llm_timeout_seconds=0.1))
    async with groq.AsyncGroq(
        api_key="synthetic-key",
        max_retries=0,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, stream=SlowBody(), headers={"Content-Type": "text/event-stream"}
                ),
            )
        ),
    ) as client:
        provider.client = client
        with pytest.raises(ChatError, match="provider_timeout"):
            async with asyncio.timeout(1):
                async for _ in provider.stream([{"role": "user", "content": "Synthetic"}]):
                    pass
        assert closed.is_set()
