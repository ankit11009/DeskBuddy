import math
from collections.abc import Sequence
from dataclasses import replace
from typing import Protocol
from uuid import UUID

from app.core.config import Settings
from app.rag.schemas import Candidate


def fuse(semantic: list[Candidate], keyword: list[Candidate], constant: int) -> list[Candidate]:
    candidates: dict[UUID, Candidate] = {}
    scores: dict[UUID, float] = {}
    for ranking in (semantic, keyword):
        seen = set()
        for candidate in ranking:
            key = candidate.chunk_id
            if key in seen:
                continue
            seen.add(key)
            old = candidates.get(key)
            candidates[key] = (
                replace(old, keyword_rank=candidate.keyword_rank) if old else candidate
            )
            scores[key] = scores.get(key, 0.0) + 1 / (constant + len(seen))
    return [
        replace(candidates[key], fusion_score=scores[key])
        for key in sorted(candidates, key=lambda key: (-scores[key], key))
    ]


def deduplicate(candidates: list[Candidate]) -> list[Candidate]:
    """Keep the best-ranked copy of repeated evidence without folding identifier case."""
    passages: dict[str, Candidate] = {}
    for candidate in candidates:
        passages.setdefault(" ".join(candidate.content.split()), candidate)
    return list(passages.values())


class Reranker(Protocol):
    def score(self, question: str, passages: Sequence[str]) -> list[float]: ...


class CrossEncoderReranker:
    def __init__(self, settings: Settings) -> None:
        from sentence_transformers import CrossEncoder

        self.model = CrossEncoder(
            settings.rag_rerank_model,
            revision=settings.rag_rerank_revision,
            max_length=512,
            device="cpu",
            trust_remote_code=False,
            model_kwargs={"use_safetensors": True},
        )

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        scores = self.model.predict(
            [(question, passage) for passage in passages],
            batch_size=8,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return [float(score) for score in scores]


class FakeReranker:
    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        tokens = set(question.lower().split())
        return [float(len(tokens.intersection(passage.lower().split()))) for passage in passages]


def reorder(candidates: list[Candidate], scores: list[float]) -> list[Candidate]:
    if len(candidates) != len(scores) or not all(math.isfinite(score) for score in scores):
        raise ValueError("Invalid reranker scores")
    ranked = [
        replace(item, rerank_score=score) for item, score in zip(candidates, scores, strict=True)
    ]
    return [
        ranked[index]
        for index in sorted(range(len(ranked)), key=lambda index: (-scores[index], index))
    ]
