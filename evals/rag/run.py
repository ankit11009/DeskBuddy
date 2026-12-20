"""Measure RAG on isolated synthetic data. See the M3 runbook for setup."""

import argparse
import asyncio
import hashlib
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import delete
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.db.models import User
from app.db.session import create_engine, create_session_factory
from app.documents.models import Document, DocumentChunk
from app.embeddings.provider import FakeEmbeddings, MiniLM, validate_vectors
from app.llm.provider import FakeProvider, GroqProvider
from app.rag.context import ABSTAIN, build_context, followup, validate_answer
from app.rag.local import LocalModels
from app.rag.ranking import FakeReranker
from app.rag.service import KnowledgeSearch

ROOT = Path(__file__).parent
STRATEGIES = ("semantic", "keyword", "hybrid", "rerank")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--real-models", action="store_true")
    parser.add_argument("--live-groq", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    database = make_url(args.database_url).database
    if not database or not database.endswith("_test"):
        parser.error("Use a dedicated database ending in _test")
    settings = Settings(database_url=args.database_url, rag_local_timeout_seconds=120)
    provider = GroqProvider(settings) if args.live_groq else FakeProvider()
    if isinstance(provider, GroqProvider):
        if not provider.client:
            parser.error("Set GROQ_API_KEY and LLM_MODEL before enabling live evaluation")
        model = await provider.client.models.retrieve(provider.model)
        if not model.active:
            parser.error("Selected Groq model is not active")
        await provider.generate([{"role": "user", "content": "Reply with one word: ready."}])

    corpus = json.loads((ROOT / "passages.json").read_text())
    questions = json.loads((ROOT / "questions.json").read_text())[: args.limit]
    embedder = await asyncio.to_thread(MiniLM, settings) if args.real_models else FakeEmbeddings()
    models = LocalModels(settings, embedder, None if args.real_models else FakeReranker())
    engine = create_engine(settings)
    sessions = create_session_factory(engine)
    search = KnowledgeSearch(sessions, settings, models)
    user_id = uuid4()
    labels: dict[UUID, str] = {}
    rows: list[dict] = []
    try:
        vectors = await asyncio.to_thread(embedder.embed, list(corpus.values()))
        validate_vectors(vectors, len(corpus), 384)
        async with sessions.begin() as db:
            db.add(
                User(
                    id=user_id,
                    email=f"eval-{user_id.hex}@example.com",
                    full_name="Synthetic RAG evaluation",
                    password_hash="unused",
                    email_verified_at=datetime.now(UTC),
                )
            )
            await db.flush()
            for (key, text), vector in zip(corpus.items(), vectors, strict=True):
                doc_id = uuid4()
                labels[doc_id] = key
                db.add(
                    Document(
                        id=doc_id,
                        user_id=user_id,
                        filename=key + ".txt",
                        storage_key=uuid4(),
                        content_type="text/plain",
                        size_bytes=len(text.encode()),
                        checksum=hashlib.sha256(text.encode()).hexdigest(),
                        status="ready",
                        chunk_count=1,
                    )
                )
                await db.flush()
                db.add(
                    DocumentChunk(
                        id=uuid5(NAMESPACE_URL, "nexus-m3-eval/" + key),
                        document_id=doc_id,
                        user_id=user_id,
                        chunk_index=0,
                        content=text,
                        token_count=embedder.token_count(text),
                        embedding=vector,
                        embedding_model=embedder.model_id,
                        embedding_revision=embedder.revision,
                    )
                )
        # Warm both local models and the SQL pool before measuring question latency.
        warm = await search.search(user_id, questions[0]["question"], [], "rerank")
        if args.real_models and warm.degraded:
            raise RuntimeError("Real reranker could not start")
        for strategy in STRATEGIES:
            for question in questions:
                history = (
                    [{"role": "user", "content": question["history"]}]
                    if question.get("history")
                    else []
                )
                query = followup(question["question"], history)
                began = perf_counter()
                result = await search.search(user_id, query, [], strategy)
                elapsed = (perf_counter() - began) * 1000
                ordered = [labels[item.document_id] for item in result.candidates]
                wanted = set(question["relevant"])
                rr = next((1 / index for index, key in enumerate(ordered, 1) if key in wanted), 0)
                prompt, sources = build_context(
                    "knowledge", question["question"], history, result.candidates, settings
                )
                answer, citations, abstained = ABSTAIN, [], True
                raw_valid = None
                if sources:
                    raw = (await provider.generate(prompt)).text
                    answer, citations, abstained = validate_answer(raw, sources)
                    raw_valid = (
                        bool(citations)
                        if not abstained
                        else (None if raw.strip() == "INSUFFICIENT_EVIDENCE" else False)
                    )
                facts = question["facts"]
                relevance = (
                    (sum(fact.casefold() in answer.casefold() for fact in facts) / len(facts))
                    if facts
                    else None
                )
                claim = answer.rsplit(" [", 1)[0].strip()
                # Mechanical support check for complete single-excerpt answers.
                grounded = (
                    any(claim.casefold() in source.excerpt.casefold() for source in citations)
                    if not abstained
                    else None
                )
                rows.append(
                    {
                        "strategy": strategy,
                        "id": question["id"],
                        "category": question["category"],
                        "ranked": ordered,
                        "recall_at_5": len(wanted.intersection(ordered[:5])) / len(wanted)
                        if wanted
                        else None,
                        "rr": rr if wanted else None,
                        "latency_ms": round(elapsed, 2),
                        "rerank_ms": result.rerank_ms,
                        "degraded": result.degraded,
                        "citation_valid": raw_valid,
                        "answer_relevance": relevance,
                        "extractively_grounded": grounded,
                        "abstained": abstained,
                        "expected_abstention": not wanted,
                    }
                )
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(User).where(User.id == user_id))
        await engine.dispose()
        models.close()
        await provider.close()

    def avg(group, field):
        values = [item[field] for item in group if item[field] is not None]
        return round(mean(values), 4) if values else None

    aggregate = {}
    for strategy in STRATEGIES:
        group = [row for row in rows if row["strategy"] == strategy]
        latency = sorted(row["latency_ms"] for row in group)
        aggregate[strategy] = {
            "recall_at_5": avg(group, "recall_at_5"),
            "mrr": avg(group, "rr"),
            "retrieval_p50_ms": round(median(latency), 2),
            "retrieval_p95_ms": latency[math.ceil(len(latency) * 0.95) - 1],
            "rerank_mean_ms": avg(group, "rerank_ms"),
            "citation_validity": avg(group, "citation_valid"),
            "answer_relevance": avg(group, "answer_relevance"),
            "extractively_grounded": avg(group, "extractively_grounded"),
            "unanswerable_abstention": avg(
                [r for r in group if r["expected_abstention"]], "abstained"
            ),
            "reranker_fallbacks": sum(row["degraded"] for row in group),
        }
    report = {
        "cases_per_strategy": len(questions),
        "provider": provider.name,
        "generation_model": provider.model,
        "embedding_model": embedder.model_id,
        "embedding_revision": embedder.revision,
        "reranker": settings.rag_rerank_model if args.real_models else "fake",
        "reranker_revision": settings.rag_rerank_revision if args.real_models else None,
        "metrics": aggregate,
        "cases": rows,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(aggregate, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
