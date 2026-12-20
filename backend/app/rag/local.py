import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from app.core.config import Settings
from app.embeddings.provider import EmbeddingProvider, MiniLM, validate_vectors
from app.rag.ranking import CrossEncoderReranker, Reranker


class LocalModels:
    def __init__(
        self,
        settings: Settings,
        embedder: EmbeddingProvider | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.reranker = reranker
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rag-model")
        self.slot = asyncio.Semaphore(1)
        self.embedding_retry_at = 0.0
        self.reranker_retry_at = 0.0

    async def call[T](self, fn: Callable[[], T]) -> T:
        async with asyncio.timeout(self.settings.rag_local_timeout_seconds):
            await self.slot.acquire()
            loop = asyncio.get_running_loop()
            try:
                work = loop.run_in_executor(self.executor, fn)
            except BaseException:
                self.slot.release()
                raise

            def release(done: asyncio.Future[T]) -> None:
                self.slot.release()
                if not done.cancelled():
                    done.exception()

            work.add_done_callback(release)
            return await asyncio.shield(work)

    def close(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)

    def query_vector(self, query: str) -> tuple[list[float], str, str]:
        if self.embedder is None:
            if monotonic() < self.embedding_retry_at:
                raise RuntimeError("Embedding model initialization is cooling down")
            try:
                self.embedder = MiniLM(self.settings)
            except Exception:
                self.embedding_retry_at = monotonic() + 30
                raise
        model = self.embedder
        # Preserve the beginning of the query when it exceeds the embedding model's input.
        size = len(query)
        while model.token_count(query[:size], special=True) > model.max_sequence_tokens:
            size = max(1, size * 3 // 4)
            if (
                size == 1
                and model.token_count(query[:size], special=True) > model.max_sequence_tokens
            ):
                raise ValueError("Query cannot fit the model")
        text = query[:size].strip()
        if not text or model.token_count(text) < 1:
            raise ValueError("Empty query embedding")
        vectors = model.embed([text])
        validate_vectors(vectors, 1, self.settings.embedding_dimension)
        return vectors[0], model.model_id, model.revision

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        if self.reranker is None:
            if monotonic() < self.reranker_retry_at:
                raise RuntimeError("Reranker initialization is cooling down")
            try:
                self.reranker = CrossEncoderReranker(self.settings)
            except Exception:
                self.reranker_retry_at = monotonic() + 30
                raise
        return self.reranker.score(query, passages)
