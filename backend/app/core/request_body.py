from typing import Any

from fastapi import Request
from pydantic import BaseModel, ValidationError
from starlette.requests import ClientDisconnect

from app.rag.errors import ChatError


def json_body(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def inline(value: Any) -> Any:
        if isinstance(value, list):
            return [inline(item) for item in value]
        if isinstance(value, dict):
            ref = value.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                return inline(definitions[ref.removeprefix("#/$defs/")])
            # Each inline union branch still constrains its own tag with a constant.
            return {key: inline(item) for key, item in value.items() if key != "discriminator"}
        return value

    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": inline(schema)}},
        }
    }


async def read_input[T: BaseModel](request: Request, schema: type[T], max_chars: int) -> T:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json" and not content_type.endswith("+json"):
        raise ChatError("unsupported_media_type", 415)
    # A JSON-escaped Unicode character can take up to 12 bytes. Allow for other structured fields.
    limit = 12 * max_chars + 4096
    if (length := request.headers.get("content-length")) is not None:
        try:
            size = int(length)
        except ValueError as exc:
            raise ChatError("validation_error", 400) from exc
        if size < 0:
            raise ChatError("validation_error", 400)
        if size > limit:
            raise ChatError("request_too_large", 413)
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                raise ChatError("request_too_large", 413)
            body.extend(chunk)
    except ClientDisconnect as exc:
        raise ChatError("request_interrupted", 400) from exc
    try:
        return schema.model_validate_json(body)
    except ValidationError as exc:
        raise ChatError("validation_error", 422) from exc
