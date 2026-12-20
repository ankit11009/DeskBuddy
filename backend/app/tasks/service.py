from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Task
from app.tasks.repository import get_owned
from app.tasks.schemas import TaskCreate, TaskUpdate


async def create_owned(db: AsyncSession, user_id: UUID, data: TaskCreate) -> Task:
    task = Task(user_id=user_id, **data.model_dump())
    db.add(task)
    await db.flush()
    return task


async def require_owned(
    db: AsyncSession, task_id: UUID, user_id: UUID, *, lock: bool = False
) -> Task:
    task = await get_owned(db, task_id, user_id, lock=lock)
    if task is None:
        raise HTTPException(404, "Task not found")
    return task


async def update_owned(db: AsyncSession, user_id: UUID, task_id: UUID, data: TaskUpdate) -> Task:
    task = await require_owned(db, task_id, user_id, lock=True)
    apply_update(task, data)
    await db.flush()
    return task


def apply_update(task: Task, data: TaskUpdate) -> None:
    changes = data.model_dump(exclude_unset=True)
    if "status" in changes:
        new_status = changes["status"]
        if task.status == "done" and new_status == "in_progress":
            raise HTTPException(409, "Invalid task state transition")
        task.status = new_status
        task.completed_at = datetime.now(UTC) if new_status == "done" else None
    for key in ("title", "description", "priority", "due_at"):
        if key in changes:
            setattr(task, key, changes[key])
