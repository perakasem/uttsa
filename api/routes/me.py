"""GET /me — the one call every authenticated route guard reads (F-APP-09).

The routing decision (`/apply`, `/status`, `/portal`, read-only `/portal`) is made from
this response and nowhere else. Do not scatter it: a second source of truth for "where
does this user belong" is how a rejected applicant ends up looking at a member portal.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth.dependencies import current_user
from api.auth.roles import primary_role
from api.db.models import (
    ApplicationStatus,
    Member,
    MemberStatus,
    MembershipApplication,
    User,
    UserRole,
)
from api.db.session import session_dependency

router = APIRouter(tags=["me"])


class MeResponse(BaseModel):
    """No caller-supplied fields — this is a response model only (see test_rbac.py)."""

    id: str
    email: str
    name_en: str
    photo_ref: str | None
    # The single role the UI routes on. `roles` is the raw set: finance_officer is
    # independent of exec (F-AUTH-08), so a user may legitimately hold two hats.
    role: UserRole
    roles: list[UserRole]
    application_status: ApplicationStatus | None
    # Present only for approved members. `expired` routes to a read-only portal, which
    # application_status alone cannot express.
    member_status: MemberStatus | None


@router.get("/me", response_model=MeResponse)
async def read_me(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> MeResponse:
    application_status = (
        await session.execute(
            select(MembershipApplication.status).where(MembershipApplication.user_id == user.id)
        )
    ).scalar_one_or_none()

    member_status = (
        await session.execute(select(Member.status).where(Member.user_id == user.id))
    ).scalar_one_or_none()

    return MeResponse(
        id=str(user.id),
        email=user.email,
        name_en=user.name_en,
        photo_ref=user.photo_ref,
        role=primary_role(user.roles),
        roles=[UserRole(r) for r in user.roles],
        application_status=application_status,
        member_status=member_status,
    )
