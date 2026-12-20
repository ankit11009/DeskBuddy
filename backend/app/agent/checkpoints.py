import argparse
import asyncio
from typing import Any, cast
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings


def thread_config(run_id: UUID, settings: Settings) -> RunnableConfig:
    return {
        "configurable": {"thread_id": str(run_id)},
        "recursion_limit": settings.agent_recursion_limit,
    }


class Checkpoints:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.saver: AsyncPostgresSaver | None = None
        uri = make_url(settings.database_url).set(drivername="postgresql")
        self.pool = cast(
            "AsyncConnectionPool[AsyncConnection[dict[str, Any]]]",
            AsyncConnectionPool(
                conninfo=uri.render_as_string(hide_password=False),
                min_size=0,
                max_size=4,
                timeout=settings.db_pool_timeout,
                open=False,
                kwargs={
                    "autocommit": True,
                    "row_factory": dict_row,
                    "prepare_threshold": 0,
                    "options": "-c search_path=nexus_agent -c statement_timeout=5000",
                },
            ),
        )

    async def open(self) -> AsyncPostgresSaver:
        await self.pool.open()
        if self.saver is None:
            self.saver = AsyncPostgresSaver(
                self.pool, serde=JsonPlusSerializer(allowed_msgpack_modules=[])
            )
        return self.saver

    async def close(self) -> None:
        await self.pool.close()

    async def prune(self, saver: AsyncPostgresSaver) -> int:
        async with self.pool.connection() as connection:
            result = await connection.execute(
                """
                WITH threads AS (
                    SELECT thread_id FROM nexus_agent.checkpoints
                    UNION SELECT thread_id FROM nexus_agent.checkpoint_writes
                    UNION SELECT thread_id FROM nexus_agent.checkpoint_blobs
                )
                SELECT threads.thread_id FROM threads
                LEFT JOIN public.chat_runs run ON run.id = CASE
                    WHEN pg_input_is_valid(threads.thread_id, 'uuid') THEN threads.thread_id::uuid
                END
                WHERE run.id IS NULL OR
                    CASE WHEN run.status IN ('pending', 'running', 'approval_wait')
                         THEN run.deadline_at
                         ELSE run.completed_at END < now() - make_interval(days => %s)
                LIMIT 1000
                """,
                (self.settings.checkpoint_retention_days,),
            )
            rows = await result.fetchall()
        for row in rows:
            await saver.adelete_thread(row["thread_id"])
        return len(rows)


async def main(action: str) -> None:
    store = Checkpoints(get_settings())
    try:
        saver = await store.open()
        if action == "setup":
            await saver.setup()
        else:
            print(f"Pruned {await store.prune(saver)} checkpoint threads.")
    finally:
        await store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["setup", "prune"])
    asyncio.run(main(parser.parse_args().action))
