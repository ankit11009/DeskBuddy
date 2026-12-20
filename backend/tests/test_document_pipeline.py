import hashlib
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.core.config import Settings
from app.documents.chunker import split
from app.documents.errors import DocumentError, ProcessingError
from app.documents.parser import Extracted, Page, extract, extract_isolated
from app.embeddings.provider import FakeEmbeddings, validate_vectors
from app.storage.local import LocalStorage, safe_filename


def synthetic_pdf(path: Path, *, text: bool = True, encrypted: bool = False) -> None:
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    if text:
        page = writer.add_blank_page(100, 100)
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 10 50 Td (Synthetic text) Tj ET")
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            }
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("testing")
    writer.write(path)


@pytest.mark.parametrize("name,kind", [("a.txt", "text/plain"), ("a.md", "text/markdown")])
def test_private_storage_and_text_parsing(tmp_path: Path, name: str, kind: str) -> None:
    storage = LocalStorage(tmp_path / "private")
    key = uuid4()
    text = b"Hello\r\n\r\nSecond paragraph."
    assert safe_filename("../../" + name) == name
    stored = storage.write(BytesIO(text), key, name, 1024)
    assert stored.content_type == kind
    assert stored.checksum == hashlib.sha256(text).hexdigest()
    assert storage.path(key).parent == storage.root
    assert storage.path(key).name == key.hex
    assert extract(storage.path(key), kind, 5, 200) == Extracted(
        [Page(None, "Hello\n\nSecond paragraph.")]
    )


@pytest.mark.parametrize(
    "body,name,code",
    [
        (b"x" * 20, "oversize.txt", "upload_too_large"),
        (b"", "empty.txt", "empty_file"),
        (b"\x00", "binary.md", "invalid_text"),
        (b"x", "bad.pdf", "invalid_pdf"),
        (b"x", "bad.exe", "unsupported_format"),
    ],
)
def test_partial_upload_removed(tmp_path: Path, body: bytes, name: str, code: str) -> None:
    storage = LocalStorage(tmp_path)
    key = uuid4()
    with pytest.raises(DocumentError, match=".+") as error:
        storage.write(BytesIO(body), key, name, 10)
    assert error.value.code == code
    assert not storage.path(key).exists()


async def test_pdf_extraction_preserves_page_numbers_and_bounds(tmp_path: Path) -> None:
    path = tmp_path / "test.pdf"
    synthetic_pdf(path)
    result = await extract_isolated(path, "application/pdf", Settings())
    assert result.page_count == 2
    assert result.pages == [Page(2, "Synthetic text")]
    for settings, code in [
        (Settings(max_document_pages=1), "page_limit"),
    ]:
        with pytest.raises(ProcessingError, match=code):
            await extract_isolated(path, "application/pdf", settings)
    synthetic_pdf(path, text=False)
    with pytest.raises(ProcessingError, match="no_extractable_text"):
        await extract_isolated(path, "application/pdf", Settings())
    synthetic_pdf(path, encrypted=True)
    with pytest.raises(ProcessingError, match="encrypted_pdf"):
        await extract_isolated(path, "application/pdf", Settings())
    path.write_bytes(b"%PDF-1.7\ninvalid")
    with pytest.raises(ProcessingError, match="corrupt_pdf"):
        await extract_isolated(path, "application/pdf", Settings())


def test_chunks_are_deterministic_with_overlap_and_page_metadata() -> None:
    settings = Settings(chunk_size=20, chunk_overlap=5)
    provider = FakeEmbeddings()
    extracted = Extracted([Page(2, " ".join(f"word{i}" for i in range(55))), Page(4, "End.")], 4)
    chunks = split(extracted, provider, settings)
    assert chunks == split(extracted, provider, settings)
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert all(chunk.token_count <= 20 for chunk in chunks)
    assert chunks[0].content.split()[-5:] == chunks[1].content.split()[:5]
    assert chunks[-1].page_number == 4
    with pytest.raises(ProcessingError, match="chunk_limit"):
        split(extracted, provider, Settings(chunk_size=20, chunk_overlap=5, max_document_chunks=1))


def test_embedding_validation() -> None:
    provider = FakeEmbeddings()
    vectors = provider.embed(["a", "b"])
    assert vectors == provider.embed(["a", "b"])
    validate_vectors(vectors, 2, 384)
    with pytest.raises(ProcessingError, match="embedding_dimension"):
        validate_vectors([[1.0]], 1, 384)
    with pytest.raises(ProcessingError, match="embedding_values"):
        validate_vectors([[float("nan")] * 384], 1, 384)
