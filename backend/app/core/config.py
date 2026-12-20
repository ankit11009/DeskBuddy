from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import EmailStr, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    database_url: str = "postgresql+psycopg://nexus:nexus@localhost:5432/nexus"
    cors_origins: list[str] = ["http://localhost:3000"]
    log_level: str = "INFO"
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=300)
    jwt_secret: str = Field(default="", min_length=32)
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=7, ge=1, le=30)
    email_provider: Literal["smtp", "resend"] = "smtp"
    resend_api_key: SecretStr | None = None
    email_from: EmailStr | None = None
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "plain"] = "starttls"
    smtp_username: str = ""
    smtp_password: SecretStr | None = None
    smtp_from_email: EmailStr | None = None
    smtp_timeout_seconds: float = Field(default=8, ge=1, le=20)

    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    max_upload_size_mb: int = Field(default=10, ge=1, le=50)
    document_storage_path: Path = Path(".private-documents")
    max_user_storage_mb: int = Field(default=100, ge=1, le=10000)
    max_user_pending_jobs: int = Field(default=5, ge=1, le=100)
    max_document_pages: int = Field(default=150, ge=1, le=1000)
    max_extracted_text_size: int = Field(default=500_000, ge=100, le=2_000_000)
    max_document_chunks: int = Field(default=1500, ge=1, le=5000)
    document_parse_timeout: int = Field(default=30, ge=1, le=120)
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str = Field(
        default="1110a243fdf4706b3f48f1d95db1a4f5529b4d41", pattern=r"^[a-f0-9]{40}$"
    )
    embedding_dimension: int = Field(default=384, ge=384, le=384)
    embedding_batch_size: int = Field(default=32, ge=1, le=128)
    chunk_size: int = Field(default=210, ge=16, le=254)
    chunk_overlap: int = Field(default=35, ge=0, le=100)
    job_poll_interval: float = Field(default=2, ge=0.1, le=60)
    job_lease_seconds: int = Field(default=90, ge=3, le=600)
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    llm_provider: Literal["groq", "fake"] = "groq"
    llm_model: str = Field(default="", pattern=r"^[a-zA-Z0-9./_-]{0,150}$")
    groq_api_key: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=45, ge=0.1, le=180)
    llm_max_output_tokens: int = Field(default=750, ge=32, le=4096)
    llm_context_window: int = Field(default=8192, ge=1024, le=262144)
    llm_temperature: float = Field(default=0.2, ge=0, le=1)
    llm_cost_input_per_million: float | None = Field(default=None, ge=0)
    llm_cost_output_per_million: float | None = Field(default=None, ge=0)
    rag_semantic_top_k: int = Field(default=20, ge=1, le=100)
    rag_keyword_top_k: int = Field(default=20, ge=1, le=100)
    rag_rrf_constant: int = Field(default=60, ge=1, le=1000)
    rag_max_cosine_distance: float = Field(default=0.72, ge=0, le=2)
    rag_rerank_enabled: bool = False
    rag_rerank_model: str = "cross-encoder/ms-marco-MiniLM-L6-v2"
    rag_rerank_revision: str = Field(
        default="233902d25c440f23af6f7d6e94d2946bac0bee0a", pattern=r"^[a-f0-9]{40}$"
    )
    rag_rerank_top_n: int = Field(default=20, ge=1, le=50)
    rag_final_top_k: int = Field(default=5, ge=1, le=12)
    rag_context_token_budget: int = Field(default=3800, ge=100, le=16000)
    rag_local_timeout_seconds: float = Field(default=12, ge=0.1, le=180)
    rag_sql_timeout_seconds: float = Field(default=5, ge=0.1, le=60)
    chat_history_limit: int = Field(default=8, ge=0, le=30)
    chat_max_message_length: int = Field(default=2000, ge=1, le=12000)
    chat_max_concurrent_runs: int = Field(default=2, ge=1, le=10)
    chat_process_max_requests: int = Field(default=16, ge=1, le=128)
    chat_requests_per_minute: int = Field(default=10, ge=1, le=120)
    langsmith_tracing: bool = False
    agent_max_tool_calls: int = Field(default=8, ge=1, le=16)
    agent_max_model_calls: int = Field(default=6, ge=1, le=12)
    agent_max_graph_steps: int = Field(default=32, ge=8, le=80)
    agent_recursion_limit: int = Field(default=40, ge=8, le=100)
    agent_timeout_seconds: float = Field(default=90, ge=1, le=240)
    agent_tool_timeout_seconds: float = Field(default=16, ge=0.1, le=60)
    agent_max_tool_output_size: int = Field(default=2800, ge=256, le=8192)
    agent_document_context_budget: int = Field(default=2800, ge=256, le=8192)
    memory_top_k: int = Field(default=4, ge=1, le=8)
    memory_context_token_budget: int = Field(default=900, ge=100, le=4000)
    memory_max_cosine_distance: float = Field(default=0.62, ge=0, le=2)
    checkpoint_retention_days: int = Field(default=14, ge=1, le=90)
    google_integration_enabled: bool = False
    google_external_writes_enabled: bool = False
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str = "http://localhost:8000/api/v1/integrations/google/callback"
    google_return_origin: str = "http://localhost:3000"
    integration_encryption_key: SecretStr | None = None
    integration_key_version: int = Field(default=1, ge=1, le=999)
    integration_previous_keys: dict[int, SecretStr] = Field(default_factory=dict)
    oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=1800)
    google_api_timeout_seconds: float = Field(default=8, ge=0.1, le=30)
    approval_ttl_seconds: int = Field(default=1800, ge=60, le=7200)
    gmail_max_search_results: int = Field(default=10, ge=1, le=20)
    gmail_max_message_size: int = Field(default=262144, ge=16384, le=1048576)
    calendar_max_search_days: int = Field(default=31, ge=1, le=90)
    calendar_max_event_hours: int = Field(default=8, ge=1, le=24)
    external_llm_google_data_enabled: bool = False

    @field_validator("smtp_from_email", "email_from", mode="before")
    @classmethod
    def empty_sender(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_chunk_overlap(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        if self.llm_max_output_tokens + 512 >= self.llm_context_window:
            raise ValueError("LLM_CONTEXT_WINDOW must leave room for system and user input")
        if self.rag_final_top_k > self.rag_rerank_top_n:
            raise ValueError("RAG_FINAL_TOP_K must not exceed RAG_RERANK_TOP_N")
        if self.langsmith_tracing:
            raise ValueError("External content tracing is unavailable")
        if self.external_llm_google_data_enabled:
            raise ValueError("Google data cannot be sent to external models")
        if self.email_provider == "smtp":
            self.validate_smtp()
        if self.google_integration_enabled:
            if (
                not self.google_client_id
                or not self.google_client_secret
                or not self.integration_encryption_key
            ):
                raise ValueError("Google integration requires OAuth and encryption configuration")
            callback, browser = (
                urlsplit(self.google_redirect_uri),
                urlsplit(self.google_return_origin),
            )
            for url in (callback, browser):
                if (
                    not url.hostname
                    or url.username
                    or url.password
                    or url.query
                    or url.fragment
                    or (
                        url.scheme != "https"
                        and (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1"))
                    )
                ):
                    raise ValueError("Invalid Google OAuth URL")
            if (
                callback.path != "/api/v1/integrations/google/callback"
                or browser.path
                or self.google_return_origin not in self.cors_origins
                or (
                    {callback.hostname, browser.hostname} <= {"localhost", "127.0.0.1"}
                    and (callback.hostname != browser.hostname or callback.scheme != browser.scheme)
                )
                or (callback.scheme == "https" and not self.cookie_secure)
            ):
                raise ValueError(
                    "Google callback must use the configured API route and cookie security"
                )
        if self.google_external_writes_enabled and not self.google_integration_enabled:
            raise ValueError("Enable Google integration before enabling writes")
        return self

    def validate_smtp(self) -> None:
        # Allow local startup while the operator provisions the Resend sender and key.
        if self.smtp_host == "smtp.resend.com":
            if self.smtp_username != "resend":
                raise ValueError("Resend requires SMTP_USERNAME=resend")
        else:
            if bool(self.smtp_host) != bool(self.smtp_from_email):
                raise ValueError("SMTP_HOST and SMTP_FROM_EMAIL must be configured together")
            if bool(self.smtp_username) != bool(self.smtp_password):
                raise ValueError("SMTP_USERNAME and SMTP_PASSWORD must be configured together")
        if (
            self.smtp_host
            and self.smtp_security == "plain"
            and (self.smtp_host not in {"localhost", "127.0.0.1", "::1"} or self.smtp_username)
        ):
            raise ValueError("Plain SMTP is limited to unauthenticated loopback development")

    @field_validator("cookie_samesite")
    @classmethod
    def validate_samesite(cls, value: str) -> str:
        if value not in {"lax", "strict", "none"}:
            raise ValueError("Invalid cookie SameSite setting")
        return value

    @field_validator("database_url")
    @classmethod
    def require_async_postgres(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must use postgresql+psycopg://")
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("Invalid LOG_LEVEL")
        return normalized


@lru_cache
def get_settings() -> Settings:
    return Settings()
