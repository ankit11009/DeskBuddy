from time import perf_counter
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.rag import repository
from app.rag.errors import ChatError
from app.rag.local import LocalModels
from app.rag.ranking import deduplicate, fuse, reorder
from app.rag.schemas import SearchResult, Strategy


class KnowledgeSearch:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], settings: Settings, models: LocalModels
    ) -> None:
        self.sessions = sessions
        self.settings = settings
        self.models = models

    def metadata(self) -> tuple[str, str]:
        if model := self.models.embedder:
            return model.model_id, model.revision
        return self.settings.embedding_model, self.settings.embedding_revision

    async def search(
        self, user_id: UUID, query: str, document_ids: list[UUID], strategy: Strategy
    ) -> SearchResult:
        start = perf_counter()
        model, revision = self.metadata()
        async with self.sessions() as db:
            await repository.bound_sql(db, self.settings)
            await repository.validate_filter(db, user_id, document_ids)
            if not await repository.has_ready_passages(db, user_id, document_ids, model, revision):
                return SearchResult([], 0, 0, round((perf_counter() - start) * 1000))
        vector = None
        if strategy != "keyword":
            try:
                vector, model, revision = await self.models.call(
                    lambda: self.models.query_vector(query)
                )
            except Exception as exc:
                raise ChatError("query_embedding_unavailable") from exc

        async with self.sessions() as db:
            await repository.bound_sql(db, self.settings)
            common = (db, user_id, document_ids, model, revision)
            semantic = (
                await repository.semantic(
                    *common,
                    vector,
                    self.settings.rag_semantic_top_k,
                    self.settings.rag_max_cosine_distance,
                )
                if vector is not None
                else []
            )
            try:
                keyword = (
                    await repository.keyword(*common, query, self.settings.rag_keyword_top_k)
                    if strategy != "semantic"
                    else []
                )
            except SQLAlchemyError as exc:
                raise ChatError("keyword_search_unavailable") from exc
        elapsed = round((perf_counter() - start) * 1000)
        if strategy in ("semantic", "keyword"):
            ranked = semantic if strategy == "semantic" else keyword
        else:
            ranked = fuse(semantic, keyword, self.settings.rag_rrf_constant)
        ranked = deduplicate(ranked)
        rerank_ms = None
        degraded = False
        if strategy == "rerank" and ranked:
            began = perf_counter()
            shortlist = ranked[: self.settings.rag_rerank_top_n]
            try:
                scores = await self.models.call(
                    lambda: self.models.rerank(query, [item.content for item in shortlist])
                )
                ranked = reorder(shortlist, scores)
            except Exception:
                degraded = True
            rerank_ms = round((perf_counter() - began) * 1000)
        return SearchResult(
            ranked[: self.settings.rag_final_top_k],
            len(semantic),
            len(keyword),
            elapsed,
            rerank_ms,
            degraded,
        )
