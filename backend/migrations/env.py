from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.agent.tools.models import ToolExecution
from app.approvals.models import ActionExecution, Approval, GoogleWorkflow
from app.audit.models import AuditLog
from app.core.config import get_settings
from app.db.models import Base
from app.documents.models import Document
from app.integrations.models import Integration, OAuthState
from app.jobs.models import IngestionJob
from app.memory.models import Memory, MemoryTombstone
from app.runs.models import ChatRun

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))
target_metadata = Base.metadata
assert Document.metadata is IngestionJob.metadata is ChatRun.metadata is target_metadata
assert Memory.metadata is MemoryTombstone.metadata is ToolExecution.metadata is target_metadata
assert ActionExecution.metadata is Approval.metadata is GoogleWorkflow.metadata is target_metadata
assert AuditLog.metadata is Integration.metadata is OAuthState.metadata is target_metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:  # type: ignore[no-untyped-def]
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    import asyncio

    asyncio.run(run_migrations_online())
