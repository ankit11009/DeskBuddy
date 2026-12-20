import asyncio
import json
import resource
import sys
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import DependencyError, PdfReadError

from app.core.config import Settings
from app.documents.errors import ProcessingError


@dataclass(frozen=True)
class Page:
    number: int | None
    text: str


@dataclass(frozen=True)
class Extracted:
    pages: list[Page]
    page_count: int | None = None


def normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def extract(path: Path, kind: str, max_pages: int, max_text: int) -> Extracted:
    if kind != "application/pdf":
        try:
            with path.open(encoding="utf-8-sig") as source:
                text = source.read(max_text + 1)
        except UnicodeError as exc:
            raise ProcessingError("invalid_text") from exc
        if len(text) > max_text:
            raise ProcessingError("text_limit")
        text = normalize(text)
        if not text:
            raise ProcessingError("no_extractable_text")
        return Extracted([Page(None, text)])

    try:
        with path.open("rb") as source:
            reader = PdfReader(source)
            if reader.is_encrypted:
                raise ProcessingError("encrypted_pdf")
            count = len(reader.pages)
            if count > max_pages:
                raise ProcessingError("page_limit")
            pages = []
            size = 0
            for number, page in enumerate(reader.pages, 1):
                text = page.extract_text()
                size += len(text)
                if size > max_text:
                    raise ProcessingError("text_limit")
                if normalized := normalize(text):
                    pages.append(Page(number, normalized))
    except DependencyError as exc:
        # pypdf may inspect encryption while constructing the reader.
        raise ProcessingError("encrypted_pdf") from exc
    except (PdfReadError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ProcessingError("corrupt_pdf") from exc
    if not pages:
        raise ProcessingError("no_extractable_text")
    return Extracted(pages, count)


async def extract_isolated(path: Path, kind: str, settings: Settings) -> Extracted:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.documents.parser",
        str(path),
        kind,
        str(settings.max_document_pages),
        str(settings.max_extracted_text_size),
        str(settings.document_parse_timeout),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin", "PYTHONUTF8": "1"},
    )
    try:
        async with asyncio.timeout(settings.document_parse_timeout):
            output, _ = await process.communicate()
    except TimeoutError as exc:
        raise ProcessingError("parse_limit") from exc
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
    if process.returncode != 0:
        raise ProcessingError("parse_limit")
    result = json.loads(output)
    if result.get("error"):
        raise ProcessingError(result["error"], transient=result["error"] == "storage_unavailable")
    return Extracted([Page(number, text) for number, text in result["pages"]], result["page_count"])


def main() -> None:
    path, kind, max_pages, max_text, timeout = sys.argv[1:]
    resource.setrlimit(resource.RLIMIT_CPU, (int(timeout), int(timeout)))
    # Linux supports a hard address space bound for decompressed PDF streams.
    if sys.platform == "linux":
        memory = 512 * 1024**2
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    try:
        result = extract(Path(path), kind, int(max_pages), int(max_text))
        print(
            json.dumps(
                {
                    "pages": [(page.number, page.text) for page in result.pages],
                    "page_count": result.page_count,
                }
            )
        )
    except ProcessingError as exc:
        print(json.dumps({"error": exc.code}))
    except MemoryError:
        print(json.dumps({"error": "parse_limit"}))
    except OSError:
        print(json.dumps({"error": "storage_unavailable"}))
    except Exception:
        print(json.dumps({"error": "corrupt_pdf"}))


if __name__ == "__main__":
    main()
