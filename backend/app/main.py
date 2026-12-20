import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from httpx import AsyncBaseTransport

from app.agent.model import ToolModel
from app.api.overview import router as overview_router
from app.api.v1 import router
from app.approvals.router import router as approval_router
from app.approvals.service import Workflows
from app.auth.mailer import CodeSender, verification_sender
from app.auth.router import router as auth_router
from app.conversations.router import router as conversations_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import RequestIdMiddleware, configure_logging
from app.db.session import create_engine, create_session_factory
from app.documents.router import router as documents_router
from app.integrations.crypto import Vault
from app.integrations.google.client import GoogleHTTP
from app.integrations.google.credentials import Credentials
from app.integrations.google.oauth import OAuth
from app.integrations.router import router as integration_router
from app.llm.provider import FakeProvider, GroqProvider, Provider
from app.memory.router import router as memory_router
from app.rag.local import LocalModels
from app.rag.service import KnowledgeSearch
from app.runs.router import router as chat_router
from app.runs.service import ChatService
from app.tasks.router import router as tasks_router
from app.users.router import router as users_router

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    chat_provider: Provider | None = None,
    local_models: LocalModels | None = None,
    agent_model: ToolModel | None = None,
    google_transport: AsyncBaseTransport | None = None,
    email_sender: CodeSender | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
        engine = create_engine(settings)
        app.state.engine = engine
        sessions = create_session_factory(engine)
        app.state.session_factory = sessions
        provider = chat_provider or (
            FakeProvider() if settings.llm_provider == "fake" else GroqProvider(settings)
        )
        models = local_models or LocalModels(settings)
        vault = Vault(settings)
        google = GoogleHTTP(settings, google_transport)
        credentials = Credentials(settings, sessions, vault, google)
        workflows = Workflows(credentials)
        app.state.google_oauth = OAuth(credentials)
        app.state.workflows = workflows
        chat = ChatService(
            sessions,
            settings,
            provider,
            KnowledgeSearch(sessions, settings, models),
            agent_model=agent_model,
            workflows=workflows,
        )
        app.state.chat = chat
        app.state.memory = chat.memory
        for client_logger in ("httpx", "httpx2", "groq"):
            logging.getLogger(client_logger).setLevel(logging.WARNING)
        try:
            yield
        finally:
            try:
                await chat.close()
            finally:
                try:
                    await google.client.aclose()
                finally:
                    await engine.dispose()
            logger.info("Database engine disposed")

    app = FastAPI(title="DeskBuddy API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.email_sender = email_sender or verification_sender(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    app.add_middleware(RequestIdMiddleware)

    register_exception_handlers(app)
    app.include_router(router)
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(users_router, prefix="/api/v1")
    app.include_router(conversations_router, prefix="/api/v1")
    app.include_router(tasks_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(memory_router, prefix="/api/v1")
    app.include_router(overview_router, prefix="/api/v1")
    app.include_router(integration_router, prefix="/api/v1")
    app.include_router(approval_router, prefix="/api/v1")
    return app


app = create_app()
