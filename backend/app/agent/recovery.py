from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from psycopg import Error
from psycopg_pool import PoolTimeout
from sqlalchemy import select

from app.agent.checkpoints import thread_config
from app.agent.nodes.workflow import audit_summary
from app.agent.tools.models import ToolExecution
from app.db.models import Conversation, Message
from app.rag.errors import ChatError
from app.runs import repository
from app.runs.schemas import RunRead

if TYPE_CHECKING:
    from app.runs.service import ChatService


async def recover(chat: "ChatService", user: UUID, run_id: UUID) -> RunRead:
    # Check ownership before using the server UUID to touch the private checkpoint schema.
    state = await chat.status(user, run_id)
    eligible_statuses = ("interrupted", "failed", "completed")
    if state.mode != "agent" or state.status not in eligible_statuses:
        raise ChatError("agent_recovery_unavailable", 409)
    if state.status != "completed":
        try:
            saver = await chat.agent.checkpoints.open()
            snapshot = await saver.aget_tuple(thread_config(run_id, chat.settings))
        except (Error, PoolTimeout) as exc:
            raise ChatError("agent_checkpoint_unavailable") from exc
        values = snapshot.checkpoint["channel_values"] if snapshot else {}
        if (
            values.get("version") != 1
            or values.get("run_id") != str(run_id)
            or values.get("conversation_id") != str(state.conversation_id)
            or values.get("user_message_id") != str(state.user_message_id)
        ):
            raise ChatError("agent_recovery_unavailable", 409)
    async with chat.transaction() as db:
        conversation = await db.scalar(
            select(Conversation.id)
            .where(
                Conversation.id == state.conversation_id,
                Conversation.user_id == user,
            )
            .with_for_update(read=True, key_share=True)
        )
        if conversation is None:
            raise ChatError("conversation_not_found", 404)
        run = await repository.get_owned(db, user, run_id, lock=True)
        if run.status not in eligible_statuses:
            raise ChatError("agent_recovery_unavailable", 409)
        receipts = await db.scalars(
            select(ToolExecution)
            .where(
                ToolExecution.user_id == user,
                ToolExecution.run_id == run_id,
                ToolExecution.status == "succeeded",
                ToolExecution.name.in_(["create_task", "update_task", "save_memory"]),
            )
            .order_by(ToolExecution.created_at)
        )
        text = audit_summary(
            [{"name": item.name, "status": item.status, **item.safe_result} for item in receipts]
        )
        if not text:
            raise ChatError("agent_recovery_unavailable", 409)
        if run.status == "completed":
            return RunRead.model_validate(run)
        message = Message(
            id=uuid4(),
            conversation_id=run.conversation_id,
            role="assistant",
            content=text,
            chat_mode="agent",
            sources=[],
        )
        db.add(message)
        run.assistant_message_id = message.id
        repository.mark(run, "completed")
        return RunRead.model_validate(run)
