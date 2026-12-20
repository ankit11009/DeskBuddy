import asyncio
import logging
import signal
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_engine, create_session_factory
from app.documents.chunker import split
from app.documents.errors import ProcessingError
from app.documents.parser import extract_isolated
from app.embeddings.provider import EmbeddingProvider, MiniLM, validate_vectors
from app.jobs.repository import Claim, claim_next, publish, record_failure, renew
from app.storage.local import LocalStorage

logger = logging.getLogger(__name__)


class Worker:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        settings: Settings,
        provider_factory: Callable[[Settings], EmbeddingProvider] = MiniLM,
    ) -> None:
        self.sessions = sessions
        self.settings = settings
        self.provider_factory = provider_factory
        self.provider: EmbeddingProvider | None = None
        self.storage = LocalStorage(settings.document_storage_path)

    async def heartbeat(self, claim: Claim, lost: asyncio.Event) -> None:
        while True:
            await asyncio.sleep(self.settings.job_lease_seconds / 3)
            try:
                async with self.sessions() as db:
                    if not await renew(db, claim, self.settings.job_lease_seconds):
                        lost.set()
                        return
            except SQLAlchemyError:
                logger.warning("Ingestion lease renewal could not reach the database")

    async def process(self, claim: Claim, path: Path, lost: asyncio.Event) -> None:
        extracted = await extract_isolated(path, claim.content_type, self.settings)
        if lost.is_set():
            return
        if self.provider is None:
            self.provider = await asyncio.to_thread(self.provider_factory, self.settings)
        provider = self.provider
        chunks = await asyncio.to_thread(split, extracted, provider, self.settings)
        vectors: list[list[float]] = []
        batch_size = self.settings.embedding_batch_size
        for start in range(0, len(chunks), batch_size):
            if lost.is_set():
                return
            texts = [chunk.content for chunk in chunks[start : start + batch_size]]
            batch = await asyncio.to_thread(provider.embed, texts)
            validate_vectors(batch, len(texts), self.settings.embedding_dimension)
            vectors.extend(batch)
        async with self.sessions() as db:
            await publish(
                db,
                claim,
                chunks,
                vectors,
                extracted.page_count,
                provider.model_id,
                provider.revision,
            )

    async def run_one(self) -> bool:
        async with self.sessions() as db:
            claim = await claim_next(db, self.settings.job_lease_seconds)
        if claim is None:
            return False
        lost = asyncio.Event()
        heartbeat = asyncio.create_task(self.heartbeat(claim, lost))
        try:
            await self.process(claim, self.storage.path(claim.storage_key), lost)
        except ProcessingError as exc:
            await self.fail(claim, exc.code, transient=exc.transient)
        except DBAPIError as exc:
            state = getattr(exc.orig, "sqlstate", "") or ""
            transient = exc.connection_invalidated or state.startswith(("08", "40", "53", "57"))
            await self.fail(claim, "database_unavailable", transient=transient)
        except OSError:
            await self.fail(claim, "storage_unavailable", transient=True)
        except Exception:
            await self.fail(claim, "processing_failed", transient=False)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        return True

    async def fail(self, claim: Claim, code: str, *, transient: bool) -> None:
        logger.warning("Ingestion attempt failed (%s)", code)
        async with self.sessions() as db:
            await record_failure(db, claim, code, transient=transient)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if await self.run_one():
                    continue
            except SQLAlchemyError:
                logger.warning("Ingestion worker could not update the database")
            with suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self.settings.job_poll_interval)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    for client_logger in ("httpx", "httpx2"):
        logging.getLogger(client_logger).setLevel(logging.WARNING)
    engine = create_engine(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    try:
        await Worker(create_session_factory(engine), settings).run(stop)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
