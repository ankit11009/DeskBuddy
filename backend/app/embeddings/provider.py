import hashlib
import math
from collections.abc import Sequence
from typing import Protocol

from app.core.config import Settings
from app.documents.errors import ProcessingError


class EmbeddingProvider(Protocol):
    model_id: str
    revision: str
    max_sequence_tokens: int

    def token_count(self, text: str, *, special: bool = False) -> int: ...
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class MiniLM:
    def __init__(self, settings: Settings) -> None:
        self.model_id = settings.embedding_model
        self.revision = settings.embedding_revision
        try:
            from sentence_transformers import SentenceTransformer

            self.model = SentenceTransformer(
                self.model_id,
                revision=self.revision,
                device="cpu",
                trust_remote_code=False,
                model_kwargs={"use_safetensors": True},
            )
            self.max_sequence_tokens = self.model.max_seq_length
        except (OSError, TimeoutError, ConnectionError) as exc:
            raise ProcessingError("model_unavailable", transient=True) from exc
        except Exception as exc:
            raise ProcessingError("model_initialization") from exc
        if self.model.get_embedding_dimension() != settings.embedding_dimension:
            raise ProcessingError("embedding_dimension")

    def token_count(self, text: str, *, special: bool = False) -> int:
        return len(self.model.tokenizer.encode(text, add_special_tokens=special, truncation=False))

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if any(self.token_count(text, special=True) > self.max_sequence_tokens for text in texts):
            raise ProcessingError("chunk_token_limit")
        try:
            vectors = self.model.encode(
                list(texts),
                batch_size=len(texts),
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            return [[float(value) for value in row] for row in vectors]
        except (OSError, TimeoutError, ConnectionError) as exc:
            raise ProcessingError("embedding_unavailable", transient=True) from exc
        except Exception as exc:
            raise ProcessingError("embedding_inference") from exc


class FakeEmbeddings:
    model_id = "test-fake"
    revision = "0" * 40
    max_sequence_tokens = 256

    def token_count(self, text: str, *, special: bool = False) -> int:
        return len(text.split()) + (2 if special else 0)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            values = [float(value - 128) for value in hashlib.shake_256(text.encode()).digest(384)]
            norm = math.hypot(*values)
            vectors.append([value / norm for value in values])
        return vectors


def validate_vectors(vectors: list[list[float]], count: int, dimension: int) -> None:
    if len(vectors) != count or any(len(vector) != dimension for vector in vectors):
        raise ProcessingError("embedding_dimension")
    for vector in vectors:
        if not all(math.isfinite(value) for value in vector) or not math.isclose(
            math.hypot(*vector),
            1.0,
            rel_tol=1e-4,
        ):
            raise ProcessingError("embedding_values")
