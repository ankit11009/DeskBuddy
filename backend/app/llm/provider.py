import asyncio
import json
import os
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict

import groq
from groq.types.chat import ChatCompletionMessageParam

from app.core.config import Settings
from app.rag.errors import ChatError


class PromptMessage(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class GenerationChunk:
    text: str = ""
    usage: Usage | None = None
    finished: bool = False


class Provider(Protocol):
    name: str
    model: str
    external: bool

    async def generate(self, messages: list[PromptMessage]) -> GenerationChunk: ...
    def stream(self, messages: list[PromptMessage]) -> AsyncGenerator[GenerationChunk, None]: ...
    async def close(self) -> None: ...


def provider_error(exc: groq.APIError) -> ChatError:
    if isinstance(exc, groq.AuthenticationError | groq.PermissionDeniedError):
        return ChatError("provider_credentials")
    if isinstance(exc, groq.RateLimitError):
        return ChatError("provider_rate_limit", 429)
    if isinstance(exc, groq.APITimeoutError):
        return ChatError("provider_timeout", 504)
    if isinstance(exc, groq.NotFoundError):
        return ChatError("provider_model_unavailable")
    return ChatError("provider_unavailable")


def groq_messages(messages: list[PromptMessage]) -> list[ChatCompletionMessageParam]:
    formatted: list[ChatCompletionMessageParam] = []
    for entry in messages:
        if entry["role"] == "system":
            formatted.append({"role": "system", "content": entry["content"]})
        elif entry["role"] == "assistant":
            formatted.append({"role": "assistant", "content": entry["content"]})
        else:
            formatted.append({"role": "user", "content": entry["content"]})
    return formatted


class GroqProvider:
    name = "groq"
    external = True

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = settings.llm_model
        key = settings.groq_api_key
        self.client: groq.AsyncGroq | None = None
        self.configuration_error = "provider_not_configured"
        if key and key.get_secret_value().strip() and self.model:
            # Groq Compound can activate server-side tools without a request-level tools list.
            if self.model.lower().rsplit("/", 1)[-1].startswith("compound"):
                self.configuration_error = "provider_model_unsupported"
                return
            if os.environ.get("GROQ_CUSTOM_HEADERS"):
                self.configuration_error = "provider_configuration_unsafe"
                return
            self.client = groq.AsyncGroq(
                api_key=key.get_secret_value(),
                base_url="https://api.groq.com",
                http_client=groq.DefaultAsyncHttpxClient(follow_redirects=False, trust_env=False),
                timeout=settings.llm_timeout_seconds,
                max_retries=0,
            )

    async def generate(self, messages: list[PromptMessage]) -> GenerationChunk:
        if self.client is None:
            raise ChatError(self.configuration_error)
        try:
            async with asyncio.timeout(self.settings.llm_timeout_seconds):
                result = await self.client.chat.completions.create(
                    model=self.model,
                    messages=groq_messages(messages),
                    max_completion_tokens=self.settings.llm_max_output_tokens,
                    temperature=self.settings.llm_temperature,
                )
        except groq.APIError as exc:
            raise provider_error(exc) from exc
        except TimeoutError as exc:
            raise ChatError("provider_timeout", 504) from exc
        if not result.choices or result.choices[0].finish_reason != "stop":
            raise ChatError("provider_incomplete")
        message = result.choices[0].message
        if message.tool_calls or message.function_call or message.executed_tools:
            raise ChatError("provider_unexpected_tool")
        text = message.content
        if not text or not text.strip():
            raise ChatError("provider_empty_response")
        usage = result.usage
        return GenerationChunk(
            text, Usage(usage.prompt_tokens, usage.completion_tokens) if usage else None, True
        )

    async def stream(self, messages: list[PromptMessage]) -> AsyncGenerator[GenerationChunk, None]:
        if self.client is None:
            raise ChatError(self.configuration_error)
        deadline = asyncio.get_running_loop().time() + self.settings.llm_timeout_seconds
        try:
            async with asyncio.timeout_at(deadline):
                stream = await self.client.chat.completions.create(
                    model=self.model,
                    messages=groq_messages(messages),
                    stream=True,
                    max_completion_tokens=self.settings.llm_max_output_tokens,
                    temperature=self.settings.llm_temperature,
                )
            async with stream:
                stopped = False
                iterator = aiter(stream)
                while True:
                    async with asyncio.timeout_at(deadline):
                        chunk = await anext(iterator, None)
                    if chunk is None:
                        break
                    details = chunk.x_groq
                    if details and details.error:
                        raise ChatError("provider_incomplete")
                    choice = chunk.choices[0] if chunk.choices else None
                    if choice:
                        delta = choice.delta
                        if delta.tool_calls or delta.function_call or delta.executed_tools:
                            raise ChatError("provider_unexpected_tool")
                        if stopped or choice.finish_reason not in (None, "stop"):
                            raise ChatError("provider_incomplete")
                        stopped = choice.finish_reason == "stop"
                    usage = getattr(chunk, "usage", None) or (details.usage if details else None)
                    yield GenerationChunk(
                        (choice.delta.content or "") if choice else "",
                        Usage(usage.prompt_tokens, usage.completion_tokens) if usage else None,
                        stopped,
                    )
                if not stopped:
                    raise ChatError("provider_incomplete")
        except groq.APIError as exc:
            raise provider_error(exc) from exc
        except TimeoutError as exc:
            raise ChatError("provider_timeout", 504) from exc

    async def close(self) -> None:
        if self.client:
            await self.client.close()


class FakeProvider:
    name = "fake"
    model = "deterministic-test"
    external = False

    def __init__(
        self,
        answer: Callable[[list[PromptMessage]], str] | None = None,
        delay: float = 0,
    ) -> None:
        self.answer = answer or self.fixture_answer
        self.delay = delay

    @staticmethod
    def fixture_answer(messages: list[PromptMessage]) -> str:
        body = json.loads(messages[-1]["content"])
        if body.get("evidence"):
            return str(body["evidence"][0]["excerpt"]).split("\n", 1)[0] + " [S1]"
        return "This is a deterministic local demonstration response."

    async def generate(self, messages: list[PromptMessage]) -> GenerationChunk:
        return GenerationChunk(self.answer(messages), finished=True)

    async def stream(self, messages: list[PromptMessage]) -> AsyncGenerator[GenerationChunk, None]:
        text = self.answer(messages)
        for start in range(0, len(text), 20):
            await asyncio.sleep(self.delay)
            yield GenerationChunk(text[start : start + 20])
        yield GenerationChunk(finished=True)

    async def close(self) -> None:
        pass
