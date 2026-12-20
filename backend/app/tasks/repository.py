from datetime import UTC, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Task, UserPreference
from app.tasks.schemas import Schedule


async def get_owned(
    db: AsyncSession, task_id: UUID, user_id: UUID, *, lock: bool = False
) -> Task | None:
    query = select(Task).where(Task.id == task_id, Task.user_id == user_id)
    return await db.scalar(query.with_for_update() if lock else query)


async def list_owned(
    db: AsyncSession,
    user_id: UUID,
    limit: int,
    offset: int,
    status: str | None,
    priority: str | None,
    *,
    search: str | None = None,
    schedule: Schedule | None = None,
) -> list[Task]:
    query = select(Task).where(Task.user_id == user_id)
    if status:
        query = query.where(Task.status == status)
    if priority:
        query = query.where(Task.priority == priority)
    if search and (term := search.strip()):
        query = query.where(Task.title.icontains(term, autoescape=True))
    if schedule:
        preferences = await db.get(UserPreference, user_id)
        zone = ZoneInfo(preferences.timezone if preferences else "UTC")
        now = datetime.now(UTC)
        start = datetime.combine(now.astimezone(zone).date(), time.min, zone)
        tomorrow = start + timedelta(days=1)
        query = query.where(Task.status != "done")
        if schedule == "overdue":
            query = query.where(Task.due_at < now)
        elif schedule == "today":
            query = query.where(Task.due_at >= start, Task.due_at < tomorrow)
        else:
            query = query.where(Task.due_at >= tomorrow, Task.due_at < tomorrow + timedelta(days=7))
    result = await db.scalars(
        query.order_by(Task.created_at.desc(), Task.id).limit(limit).offset(offset)
    )
    return list(result)
