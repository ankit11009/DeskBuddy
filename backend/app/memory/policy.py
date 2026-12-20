import re

from app.memory.schemas import Category, MemoryInput
from app.rag.errors import ChatError

# Explicit entries still exclude recognizable secrets and sensitive/private categories.
SENSITIVE = re.compile(
    r"password|passphrase|api[\s_-]*key|oauth|bearer|secret|token|private[\s_-]*key|"
    r"bank|routing number|credit card|account number|social security|diagnos|"
    r"medicat|medical|health|address|street|third[\s_-]*party|phone|passport|"
    r"\b(?:sk|ghp|xoxb)[_-][a-z0-9]{6,}|[a-z0-9]{24,}|\d{5,}|@",
    re.IGNORECASE,
)


def validate_content(data: MemoryInput) -> None:
    if (
        len(data.content) < 3
        or len(data.content) > 300
        or SENSITIVE.search(data.key + " " + data.content)
    ):
        raise ChatError("memory_content_ineligible", 422)


def extract_preference(message: str) -> MemoryInput | None:
    patterns: tuple[tuple[Category, str, str], ...] = (
        (
            "communication",
            "response-style",
            r"I prefer (concise|detailed|brief) (?:replies|answers|responses)",
        ),
        (
            "technical",
            "preferred-language",
            r"I prefer (?:using )?(Python|TypeScript|JavaScript|Rust|Go|Java)",
        ),
        (
            "learning",
            "learning-style",
            r"I learn best (?:with|through) (examples|diagrams|exercises)",
        ),
        (
            "career",
            "career-goal",
            r"I want to become a (backend engineer|data engineer|frontend engineer|"
            r"software engineer)",
        ),
    )
    for category, key, pattern in patterns:
        if re.fullmatch(pattern + r"[.!]?", message.strip(), re.IGNORECASE):
            data = MemoryInput(category=category, key=key, content=message.strip())
            validate_content(data)
            return data
    return None
