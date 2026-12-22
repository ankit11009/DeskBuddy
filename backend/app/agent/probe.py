"""Explicitly probe a configured Groq model using one synthetic read-only tool request."""

import asyncio

import groq
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from app.agent.model import GroqToolModel
from app.agent.tools.registry import TOOLS
from app.core.config import get_settings
from app.llm.provider import GroqProvider, provider_error
from app.rag.errors import ChatError


async def main() -> None:
    try:
        settings = get_settings()
    except ValidationError:
        raise SystemExit(
            "Correct the backend environment settings before running the probe."
        ) from None
    provider = GroqProvider(settings)
    if provider.client is None:
        if provider.configuration_error != "provider_not_configured":
            raise SystemExit(provider.configuration_error)
        raise SystemExit(
            "Configure GROQ_API_KEY and a supported LLM_MODEL before running the probe."
        )
    try:
        async with asyncio.timeout(settings.llm_timeout_seconds):
            # Namespaced model IDs can return 404 when used as a single URL path segment.
            catalog = await provider.client.models.list()
            model = next((entry for entry in catalog.data if entry.id == provider.model), None)
            if model is None:
                raise SystemExit("The configured Groq model is unavailable.")
            if getattr(model, "active", True) is False:
                raise SystemExit("The configured Groq model is inactive.")
            result = await GroqToolModel(provider).decide(
                [
                    SystemMessage(content="Call get_current_datetime to answer the next question."),
                    HumanMessage(content="What time is it?"),
                ],
                [TOOLS["get_current_datetime"].declaration()],
            )
        if len(result.calls) != 1 or result.calls[0].name != "get_current_datetime":
            raise SystemExit("The configured model did not return the expected tool call.")
        TOOLS["get_current_datetime"].schema.model_validate_json(result.calls[0].arguments)
        print("Configured Groq model returned a valid synthetic tool call.")
    except ChatError as exc:
        raise SystemExit(exc.code) from None
    except groq.APIError as exc:
        raise SystemExit(provider_error(exc).code) from None
    except TimeoutError:
        raise SystemExit("provider_timeout") from None
    finally:
        await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
