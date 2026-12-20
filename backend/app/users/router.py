from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import current_user
from app.db.models import User, UserPreference
from app.db.session import get_db
from app.users.schemas import Profile, ProfileUpdate

router = APIRouter(prefix="/users", tags=["users"])


async def profile(db: AsyncSession, user: User) -> Profile:
    preferences = await db.get(UserPreference, user.id)
    return Profile(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        timezone=preferences.timezone if preferences else "UTC",
        created_at=user.created_at,
    )


@router.get("/me", response_model=Profile)
async def get_me(
    user: Annotated[User, Depends(current_user)], db: Annotated[AsyncSession, Depends(get_db)]
) -> Profile:
    return await profile(db, user)


@router.patch("/me", response_model=Profile)
async def update_me(
    data: ProfileUpdate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Profile:
    if data.full_name is not None:
        user.full_name = data.full_name.strip()
    if data.timezone is not None:
        preferences = await db.get(UserPreference, user.id)
        if preferences is not None:
            preferences.timezone = data.timezone
    await db.commit()
    await db.refresh(user)
    return await profile(db, user)
