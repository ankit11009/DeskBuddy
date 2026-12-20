import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import User
from app.db.session import create_engine, create_session_factory
from app.documents import service
from app.documents.chunker import Chunk
from app.documents.models import Document, DocumentChunk
from app.documents.service import purge_unreferenced
from app.embeddings.provider import FakeEmbeddings
from app.jobs.models import IngestionJob
from app.jobs.repository import claim_next, publish, record_failure, renew
from app.jobs.worker import Worker
from app.main import create_app
from app.storage.local import LocalStorage

URL = "/api/v1/documents"


@dataclass
class AppFixture:
    api: AsyncClient
    db: async_sessionmaker[AsyncSession]
    settings: Settings
    owner: dict[str, str]
    other: dict[str, str]

    async def upload(self, text: bytes, filename: str = "source.md") -> Response:
        return await self.api.post(
            URL,
            headers=self.owner,
            files={
                "file": (filename, text, "application/octet-stream"),
            },
        )


@pytest.fixture
async def app(database_url: str, tmp_path: Path) -> AsyncIterator[AppFixture]:
    settings = Settings(
        database_url=database_url,
        document_storage_path=tmp_path,
        max_upload_size_mb=1,
        embedding_batch_size=2,
        chunk_size=20,
        chunk_overlap=5,
    )
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    application = create_app(settings)
    users = []
    try:
        async with application.router.lifespan_context(application):
            async with AsyncClient(
                transport=ASGITransport(app=application),
                base_url="http://deskbuddy.test",
            ) as client:
                headers = []
                for _ in range(2):
                    payload = {
                        "email": f"m2-{uuid4().hex}@example.com",
                        "password": "synthetic-passphrase",
                    }
                    registered = await client.post(
                        "/api/v1/auth/register", json={**payload, "full_name": "Synthetic User"}
                    )
                    assert registered.status_code == 201
                    login = await client.post("/api/v1/auth/login", json=payload)
                    assert login.status_code == 200
                    token = login.json()["access_token"]
                    authorization = {"Authorization": "Bearer " + token}
                    me = await client.get("/api/v1/users/me", headers=authorization)
                    assert me.status_code == 200
                    users.append(UUID(me.json()["id"]))
                    headers.append(authorization)
                yield AppFixture(client, sessions, settings, *headers)
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id.in_(users)))
        await engine.dispose()


async def test_upload_validation_duplicate_race_and_isolation(app: AppFixture) -> None:
    no_auth = await app.api.post(URL, files={"file": ("a.txt", b"ignored")})
    assert no_auth.status_code == 401
    for filename, body, status in [
        ("a.exe", b"bad", 415),
        ("a.pdf", b"not a PDF", 415),
        ("a.txt", b"\xff", 415),
        ("a.md", b"", 422),
        ("a.txt", b"a" * (1024**2 + 1), 413),
        ("a.txt", b"a" * (1024**2 + 65537), 413),
    ]:
        response = await app.upload(body, filename)
        assert response.status_code == status
        assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    assert not list(app.settings.document_storage_path.iterdir())
    results = await asyncio.gather(app.upload(b"same data"), app.upload(b"same data"))
    assert sorted(response.status_code for response in results) == [202, 409]
    doc = next(response.json() for response in results if response.status_code == 202)
    assert doc["status"] == "pending"
    assert "storage_key" not in doc and "checksum" not in doc
    assert len(list(app.settings.document_storage_path.iterdir())) == 1
    for method, suffix in [("GET", ""), ("DELETE", ""), ("POST", "/retry")]:
        response = await app.api.request(method, f"{URL}/{doc['id']}{suffix}", headers=app.other)
        assert response.status_code == 404
    other_list = await app.api.get(URL, headers=app.other)
    assert other_list.json()["items"] == []
    same_other = await app.api.post(URL, headers=app.other, files={"file": ("a.txt", b"same data")})
    assert same_other.status_code == 202
    assert (await app.api.get(URL + "?limit=0", headers=app.owner)).status_code == 422
    assert (await app.api.get(URL + "?status=pending", headers=app.owner)).json()["total"] == 1


async def test_worker_readiness_batches_and_cleanup(app: AppFixture) -> None:
    class Spy(FakeEmbeddings):
        batches: list[int] = []

        def embed(self, texts: list[str]) -> list[list[float]]:
            self.batches.append(len(texts))
            return super().embed(texts)

    uploaded = await app.upload(b" ".join([b"synthetic document"] * 50))
    assert uploaded.status_code == 202
    document_id = UUID(uploaded.json()["id"])
    # A new worker can process the upload using only persisted state.
    worker = Worker(app.db, app.settings, lambda _: Spy())
    assert await worker.run_one()
    assert not await worker.run_one()
    response = await app.api.get(f"{URL}/{document_id}", headers=app.owner)
    assert response.json()["status"] == "ready"
    count = response.json()["chunk_count"]
    assert count == sum(Spy.batches) and len(Spy.batches) > 1 and max(Spy.batches) == 2
    async with app.db() as db:
        dimensions = await db.scalars(
            select(func.vector_dims(DocumentChunk.embedding)).where(
                DocumentChunk.document_id == document_id
            )
        )
        assert dimensions.all() == [384] * count
    assert (await app.api.delete(f"{URL}/{document_id}", headers=app.owner)).status_code == 204
    async with app.db() as db:
        assert (
            await db.scalar(
                select(DocumentChunk.id).where(DocumentChunk.document_id == document_id)
            )
            is None
        )
    assert not list(app.settings.document_storage_path.iterdir())


async def test_concurrent_claim_recovery_and_delete_fencing(app: AppFixture) -> None:
    assert (await app.upload(b"one synthetic source")).status_code == 202

    async def claim():
        async with app.db() as db:
            return await claim_next(db, 30)

    claims = [claim for claim in await asyncio.gather(claim(), claim()) if claim is not None]
    assert len(claims) == 1
    stale = claims[0]
    async with app.db() as db:
        assert await renew(db, stale, 60)
    async with app.db.begin() as db:
        await db.execute(
            update(IngestionJob)
            .where(IngestionJob.id == stale.job_id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    current = await claim()
    assert current is not None and current.job_id == stale.job_id and current.token != stale.token
    chunks = [Chunk(0, None, "synthetic", 1)]
    vectors = FakeEmbeddings().embed(["synthetic"])
    async with app.db() as db:
        assert not await renew(db, stale, 30)
        assert not await publish(db, stale, chunks, vectors, None, "fake", "0" * 40)
    path = f"{URL}/{current.document_id}"
    assert (await app.api.delete(path, headers=app.owner)).status_code == 204
    async with app.db() as db:
        assert not await publish(db, current, chunks, vectors, None, "fake", "0" * 40)
        assert await db.get(Document, current.document_id) is None
        assert await db.get(IngestionJob, current.job_id) is None


async def test_publication_rollback_retries_and_idempotency(app: AppFixture) -> None:
    assert (await app.upload(b"retry source")).status_code == 202
    async with app.db() as db:
        claim = await claim_next(db, 60)
        assert claim is not None
        good = Chunk(0, None, "synthetic", 1)
        vector = FakeEmbeddings().embed(["synthetic"])[0]
        with pytest.raises(IntegrityError):
            await publish(db, claim, [good, good], [vector, vector], None, "fake", "0" * 40)
        assert (
            await db.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.document_id == claim.document_id)
            )
            == 0
        )
        await db.rollback()
        assert await record_failure(db, claim, "embedding_unavailable", transient=True)
        assert await claim_next(db, 60) is None
    async with app.db.begin() as db:
        await db.execute(
            update(IngestionJob)
            .where(IngestionJob.id == claim.job_id)
            .values(next_run_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    async with app.db() as db:
        second = await claim_next(db, 60)
        assert second is not None
        assert await record_failure(db, second, "embedding_unavailable", transient=True)
    async with app.db.begin() as db:
        await db.execute(
            update(IngestionJob)
            .where(IngestionJob.id == claim.job_id)
            .values(next_run_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    async with app.db() as db:
        third = await claim_next(db, 60)
        assert third is not None
        assert await record_failure(db, third, "embedding_unavailable", transient=True)
    path = f"{URL}/{claim.document_id}"
    assert (await app.api.get(path, headers=app.owner)).json()["retryable"]
    assert (await app.api.post(path + "/retry", headers=app.owner)).status_code == 202
    async with app.db() as db:
        final = await claim_next(db, 60)
        assert final is not None
        assert await publish(db, final, [good], [vector], None, "fake", "0" * 40)
        assert not await publish(db, final, [good], [vector], None, "fake", "0" * 40)
    assert (await app.api.get(path, headers=app.owner)).json()["chunk_count"] == 1


async def test_retry_after_repairing_model_installation(app: AppFixture) -> None:
    assert (await app.upload(b"recover this document")).status_code == 202
    async with app.db() as db:
        claim = await claim_next(db, 60)
        assert claim is not None
        assert await record_failure(db, claim, "model_initialization", transient=False)
    path = f"{URL}/{claim.document_id}"
    assert (await app.api.get(path, headers=app.owner)).json()["retryable"]
    assert (await app.api.post(path + "/retry", headers=app.owner)).status_code == 202
    assert (await app.api.post(path + "/retry", headers=app.owner)).status_code == 409
    assert await Worker(app.db, app.settings, FakeEmbeddingsFactory).run_one()
    assert (await app.api.get(path, headers=app.owner)).json()["status"] == "ready"


async def test_permanent_failure_and_orphan_sweep(app: AppFixture) -> None:
    uploaded = await app.upload(b"%PDF-1.7\ncorrupt payload", "broken.pdf")
    assert uploaded.status_code == 202
    worker = Worker(app.db, app.settings, FakeEmbeddingsFactory)
    assert await worker.run_one()
    path = f"{URL}/{uploaded.json()['id']}"
    doc = (await app.api.get(path, headers=app.owner)).json()
    assert doc["status"] == "failed" and doc["error_code"] == "corrupt_pdf"
    assert (await app.api.post(path + "/retry", headers=app.owner)).status_code == 409
    storage = LocalStorage(app.settings.document_storage_path)
    orphan = uuid4()
    storage.path(orphan).write_bytes(b"synthetic orphan")
    async with app.db.begin() as db:
        assert await purge_unreferenced(db, storage, orphan)
        key = await db.scalar(
            select(Document.storage_key).where(Document.id == UUID(uploaded.json()["id"]))
        )
        assert key is not None
        assert not await purge_unreferenced(db, storage, key)
    assert not storage.path(orphan).exists()


def FakeEmbeddingsFactory(_: Settings) -> FakeEmbeddings:
    return FakeEmbeddings()


async def test_failed_upload_transaction_cleans_file(
    app: AppFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = AsyncSession.commit

    async def fail_upload_commit(db: AsyncSession) -> None:
        if any(isinstance(row, IngestionJob) for row in db.new):
            raise IntegrityError("synthetic failed commit", None, Exception())
        await commit(db)

    monkeypatch.setattr(AsyncSession, "commit", fail_upload_commit)
    response = await app.upload(b"must not leave an orphan")
    assert response.status_code == 503
    assert not list(app.settings.document_storage_path.iterdir())
    assert (await app.api.get(URL, headers=app.owner)).json()["total"] == 0


async def test_job_quota_and_distinct_concurrent_claims(app: AppFixture) -> None:
    app.settings.max_user_pending_jobs = 1
    assert (await app.upload(b"first job")).status_code == 202
    assert (await app.upload(b"over quota")).status_code == 429
    assert (
        await app.api.post(
            URL,
            headers=app.other,
            files={
                "file": ("other.txt", b"another user can still queue a job"),
            },
        )
    ).status_code == 202

    async def claim():
        async with app.db() as db:
            return await claim_next(db, 60)

    first, second = await asyncio.gather(claim(), claim())
    assert first is not None and second is not None and first.job_id != second.job_id

    async with app.db() as db:
        first_doc = await service.detail(db, first.user_id, first.document_id)
        assert first_doc.status == "processing"
        db.add(
            DocumentChunk(
                document_id=first.document_id,
                user_id=second.user_id,
                chunk_index=0,
                content="mismatched owner",
                token_count=2,
                embedding=FakeEmbeddings().embed(["x"])[0],
                embedding_model="fake",
                embedding_revision="0" * 40,
            )
        )
        with pytest.raises(IntegrityError):
            await db.commit()
