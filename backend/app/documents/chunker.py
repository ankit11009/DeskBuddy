from dataclasses import dataclass

from app.core.config import Settings
from app.documents.errors import ProcessingError
from app.documents.parser import Extracted
from app.embeddings.provider import EmbeddingProvider


@dataclass(frozen=True)
class Chunk:
    index: int
    page_number: int | None
    content: str
    token_count: int


def split(extracted: Extracted, provider: EmbeddingProvider, settings: Settings) -> list[Chunk]:
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    budget = min(
        settings.chunk_size, provider.max_sequence_tokens - provider.token_count("", special=True)
    )
    if budget <= settings.chunk_overlap:
        raise ProcessingError("chunk_configuration")
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=budget,
        chunk_overlap=settings.chunk_overlap,
        length_function=provider.token_count,
    )
    chunks: list[Chunk] = []
    for page in extracted.pages:
        for text in splitter.split_text(page.text):
            count = provider.token_count(text)
            if not text or not count:
                continue
            if (
                count > budget
                or provider.token_count(text, special=True) > provider.max_sequence_tokens
            ):
                raise ProcessingError("chunk_token_limit")
            chunks.append(Chunk(len(chunks), page.number, text, count))
            if len(chunks) > settings.max_document_chunks:
                raise ProcessingError("chunk_limit")
    if not chunks:
        raise ProcessingError("no_extractable_text")
    return chunks
