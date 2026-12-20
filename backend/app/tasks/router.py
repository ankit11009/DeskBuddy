from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import current_user
from app.db.models import Task, User
from app.db.session import get_db
from app.tasks import repository, service
from app.tasks.schemas import Priority, Schedule, Status, TaskCreate, TaskRead, TaskUpdate

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("", response_model=TaskRead, status_code=201)
async def create(
    data: TaskCreate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Task:
    item = await service.create_owned(db, user.id, data)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("", response_model=list[TaskRead])
async def list_items(
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: Status | None = None,
    priority: Priority | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    schedule: Schedule | None = None,
) -> list[Task]:
    return await repository.list_owned(
        db, user.id, limit, offset, status, priority, search=q, schedule=schedule
    )


@router.get("/{task_id}", response_model=TaskRead)
async def get_item(
    task_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Task:
    return await service.require_owned(db, task_id, user.id)


@router.patch("/{task_id}", response_model=TaskRead)
async def update_item(
    task_id: UUID,
    data: TaskUpdate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Task:
    item = await service.update_owned(db, user.id, task_id, data)
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/{task_id}", status_code=204)
async def delete_item(
    task_id: UUID,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    item = await service.require_owned(db, task_id, user.id)
    await db.delete(item)
    await db.commit()
