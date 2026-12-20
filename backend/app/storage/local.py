import codecs
import hashlib
import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from app.documents.errors import DocumentError

FORMATS = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown"}


@dataclass(frozen=True)
class StoredFile:
    size: int
    checksum: str
    content_type: str


def safe_filename(value: str | None) -> str:
    name = (value or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if not unicodedata.category(char).startswith("C"))
    return name[-255:]


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def path(self, key: UUID) -> Path:
        return self.root / key.hex

    def remove(self, key: UUID) -> None:
        self.path(key).unlink(missing_ok=True)

    def write(self, source: BinaryIO, key: UUID, filename: str, max_bytes: int) -> StoredFile:
        content_type = FORMATS.get(Path(filename).suffix.lower())
        if content_type is None:
            raise DocumentError("unsupported_format", "Use a PDF, TXT, or Markdown file.", 415)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = hashlib.sha256()
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        size = 0
        has_text = False
        path = self.path(key)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as target:
                while block := source.read(64 * 1024):
                    if size == 0 and content_type == "application/pdf":
                        if not block.startswith(b"%PDF-"):
                            raise DocumentError("invalid_pdf", "The file lacks a PDF header.", 415)
                    size += len(block)
                    if size > max_bytes:
                        raise DocumentError(
                            "upload_too_large", "The file exceeds the upload limit.", 413
                        )
                    if content_type != "application/pdf":
                        data = decoder.decode(block)
                        if any(ord(char) < 32 and char not in "\n\r\t\f" for char in data):
                            raise DocumentError("invalid_text", "The file is not plain text.", 415)
                        has_text |= bool(data.strip())
                    digest.update(block)
                    target.write(block)
                if content_type != "application/pdf":
                    has_text |= bool(decoder.decode(b"", final=True).strip())
                if size == 0 or (content_type != "application/pdf" and not has_text):
                    raise DocumentError("empty_file", "The file is empty.")
                target.flush()
                os.fsync(target.fileno())
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except BaseException:
            self.remove(key)
            raise
        return StoredFile(size, digest.hexdigest(), content_type)
