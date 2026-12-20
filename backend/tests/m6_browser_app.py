"""Local Playwright fixture with real DeskBuddy API, database, and ingestion."""

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs

import httpx
from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url
from test_google_integration import GoogleMock

from app.core.config import Settings, get_settings
from app.db.session import create_engine, create_session_factory
from app.embeddings.provider import FakeEmbeddings
from app.jobs.worker import Worker
from app.llm.provider import FakeProvider, PromptMessage
from app.main import create_app
from app.rag.local import LocalModels
from app.rag.ranking import FakeReranker


class BrowserGoogle(GoogleMock):
    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com" and request.url.path == "/token":
            code = parse_qs(request.content.decode()).get("code")
            if code:
                self.subject = code[0]
        if request.url.path.endswith("/messages/send"):
            raw = json.loads(request.content)["raw"]
            message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
            self.timeout = message["Subject"] == "Unconfirmed browser fixture"
        return await super().__call__(request)


original = get_settings()
database = make_url(original.database_url)
if database.host not in {"127.0.0.1", "localhost"} or not (database.database or "").endswith(
    "_test"
):
    raise RuntimeError("Use an isolated localhost database with a name ending in _test")
if original.smtp_host not in {"127.0.0.1", "localhost", "::1"} or original.smtp_security != "plain":
    raise RuntimeError("Use a local Mailpit SMTP inbox for browser verification")

settings = Settings(
    **original.model_dump(
        exclude={
            "google_integration_enabled",
            "google_external_writes_enabled",
            "google_client_id",
            "google_client_secret",
            "integration_encryption_key",
            "llm_provider",
        }
    ),
    google_integration_enabled=True,
    google_external_writes_enabled=True,
    google_client_id="deskbuddy-m6-test-only",
    google_client_secret="deskbuddy-m6-fixture-only",
    integration_encryption_key=Fernet.generate_key().decode(),
    llm_provider="fake",
)


def answer(messages: list[PromptMessage]) -> str:
    if "Preserve this interrupted draft." in messages[-1]["content"]:
        return "Synthetic cancellable response " * 100
    return FakeProvider.fixture_answer(messages)


provider = BrowserGoogle()
models = LocalModels(settings, FakeEmbeddings(), FakeReranker())
app = create_app(
    settings,
    chat_provider=FakeProvider(answer, delay=0.06),
    google_transport=httpx.MockTransport(provider),
    local_models=models,
)
original_lifespan = app.router.lifespan_context


@asynccontextmanager
async def lifespan(application):
    async with original_lifespan(application):
        engine = create_engine(settings)
        stop = asyncio.Event()
        worker = Worker(create_session_factory(engine), settings, lambda _: FakeEmbeddings())
        task = asyncio.create_task(worker.run(stop))
        try:
            yield
        finally:
            stop.set()
            await task
            await engine.dispose()


app.router.lifespan_context = lifespan
