import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import groq
from groq.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from app.llm.provider import GroqProvider, Usage, provider_error
from app.rag.errors import ChatError


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Decision:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    usage: Usage | None = None


class ToolModel(Protocol):
    async def decide(
        self, messages: list[BaseMessage], tools: list[dict[str, Any]]
    ) -> Decision: ...


def provider_messages(messages: list[BaseMessage]) -> list[ChatCompletionMessageParam]:
    result: list[ChatCompletionMessageParam] = []
    for msg in messages:
        text = msg.content if isinstance(msg.content, str) else ""
        if isinstance(msg, SystemMessage):
            result.append({"role": "system", "content": text})
        elif isinstance(msg, HumanMessage):
            result.append({"role": "user", "content": text})
        elif isinstance(msg, ToolMessage):
            result.append({"role": "tool", "content": text, "tool_call_id": msg.tool_call_id})
        elif isinstance(msg, AIMessage):
            calls = msg.additional_kwargs.get("tool_calls")
            if calls:
                result.append({"role": "assistant", "content": text, "tool_calls": calls})
            else:
                result.append({"role": "assistant", "content": text})
    return result


class GroqToolModel:
    def __init__(self, provider: GroqProvider) -> None:
        self.provider = provider

    async def decide(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> Decision:
        provider = self.provider
        if provider.client is None:
            raise ChatError(provider.configuration_error)
        specs: list[ChatCompletionToolParam] = [
            {"type": "function", "function": tool["function"]} for tool in tools
        ]
        try:
            result = await provider.client.chat.completions.create(
                model=provider.model,
                messages=provider_messages(messages),
                tools=specs,
                tool_choice="auto",
                parallel_tool_calls=False,
                max_completion_tokens=provider.settings.llm_max_output_tokens,
                temperature=provider.settings.llm_temperature,
            )
        except groq.BadRequestError as exc:
            raise ChatError("agent_model_or_tool_request_unsupported") from exc
        except groq.APIError as exc:
            raise provider_error(exc) from exc
        if not result.choices or result.choices[0].finish_reason not in ("stop", "tool_calls"):
            raise ChatError("provider_incomplete")
        choice = result.choices[0]
        answer = choice.message
        if answer.executed_tools:
            raise ChatError("provider_unexpected_tool")
        requests = []
        for item in answer.tool_calls or []:
            if (
                item.type != "function"
                or item.function is None
                or not all(
                    isinstance(value, str)
                    for value in (item.id, item.function.name, item.function.arguments)
                )
            ):
                raise ChatError("provider_invalid_tool_call")
            requests.append(Call(item.id, item.function.name, item.function.arguments))
        if choice.finish_reason == "tool_calls" and not requests:
            raise ChatError("provider_invalid_tool_call")
        usage = result.usage
        return Decision(
            answer.content or "",
            requests,
            Usage(usage.prompt_tokens, usage.completion_tokens) if usage else None,
        )


class DemoToolModel:
    async def decide(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> Decision:
        if isinstance(messages[-1], ToolMessage):
            result = json.loads(str(messages[-1].content))
            if sources := result.get("sources"):
                return Decision(f"{sources[0]['excerpt']} [{sources[0]['source_id']}]")
            if result.get("status") == "failed":
                return Decision("The requested tool action did not succeed.")
            if memories := result.get("memories"):
                return Decision("Relevant saved preference: " + memories[0])
            if datetime := result.get("datetime"):
                return Decision(f"Current time in {result['timezone']}: {datetime}.")
            if "tasks" in result:
                return Decision(f"The task query returned {len(result['tasks'])} tasks.")
            return Decision("The tool result is shown in the chat.")
        data = json.loads(str(messages[-1].content))
        if action := data.get("confirmed_action"):
            return Decision(
                calls=[Call("demo-write", action["tool"], json.dumps(action["arguments"]))]
            )
        question = data["question"]
        lower = question.lower()
        if "time" in lower or "date" in lower:
            return Decision(calls=[Call("demo-time", "get_current_datetime", "{}")])
        if "task" in lower:
            return Decision(calls=[Call("demo-tasks", "get_tasks", "{}")])
        if "memory" in lower or "saved preference" in lower:
            return Decision(
                calls=[
                    Call("demo-memory", "retrieve_memory", json.dumps({"query": question[:450]}))
                ]
            )
        if "search" in lower or "document" in lower:
            return Decision(
                calls=[
                    Call("demo-search", "search_knowledge", json.dumps({"query": question[:450]}))
                ]
            )
        return Decision(
            "The Agent demo can search documents, read tasks, and run a confirmed action."
        )
