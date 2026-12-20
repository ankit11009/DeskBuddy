import logging
from dataclasses import asdict, dataclass

from app.core.config import Settings
from app.llm.provider import Usage
from app.runs.models import ChatRun

logger = logging.getLogger(__name__)


@dataclass
class RunMetrics:
    retrieval_ms: int | None = None
    rerank_ms: int | None = None
    reranker_degraded: bool | None = None
    semantic_count: int | None = None
    keyword_count: int | None = None
    generation_ms: int | None = None
    first_token_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None

    def usage(self, usage: Usage, settings: Settings) -> None:
        self.input_tokens = usage.input_tokens
        self.output_tokens = usage.output_tokens
        if (
            settings.llm_cost_input_per_million is not None
            and settings.llm_cost_output_per_million is not None
        ):
            self.estimated_cost_usd = (
                usage.input_tokens * settings.llm_cost_input_per_million
                + usage.output_tokens * settings.llm_cost_output_per_million
            ) / 1_000_000


def record(run: ChatRun, metrics: RunMetrics | None = None) -> None:
    values = asdict(metrics) if metrics is not None else {}
    logger.info(
        "Chat run changed state",
        extra={
            "request_id": run.request_id,
            "chat": {
                "run_id": str(run.id),
                "provider": run.provider,
                "model": run.model,
                "strategy": run.strategy,
                "status": run.status,
                "error_code": run.error_code,
                **values,
            },
        },
    )
