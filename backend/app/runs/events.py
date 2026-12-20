import json
from dataclasses import dataclass
from typing import Any, Literal

EventName = Literal[
    "start",
    "retrieval",
    "delta",
    "sources",
    "error",
    "cancelled",
    "done",
    "tool_start",
    "tool_result",
    "approval_required",
    "approval_resolved",
    "approval_finished",
    "action_started",
    "action_succeeded",
    "action_failed",
    "action_uncertain",
    "action_cancelled",
]


@dataclass(frozen=True)
class Event:
    name: EventName
    data: dict[str, Any]

    def encode(self) -> bytes:
        return f"event: {self.name}\ndata: {json.dumps(self.data, ensure_ascii=False)}\n\n".encode()
