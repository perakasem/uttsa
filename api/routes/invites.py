"""Role claims (F-AUTH-05).

An Admin issues a `RoleInvite`; the recipient authenticates and claims it once. The token
is stored only as a sha256 hash, so a database read cannot mint a working claim link, and
the claim itself is a single conditional UPDATE — the row either transitions or it does
not. There is no read-then-write window for a second claim to slip through.
"""

from __future__ import annotations

import datetime
import hashlib
import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.audit import write_audit
from api.auth.dependencies import current_user, require_roles
from api.config import Settings
from api.db.models import User, UserRole
from api.db.session import session_dependency
from api.email import EmailMessage

router = APIRouter(tags=["role invites"])

INVITE_TTL = datetime.timedelta(days=7)

# Members arrive through the application queue (F-APP-04), never through an invite.
# An invite exists to provision privilege, and only these three carry any.
INVITABLE_ROLES = frozenset({UserRole.EXEC, UserRole.FINANCE_OFFICER, UserRole.ADMIN})

AdminOnly = Annotated[User, Depends(require_roles(UserRole.ADMIN))]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class InviteRequest(BaseModel):
    email: EmailStr
    # Named by the *admin* for someone else, and reachable only behind require_roles(ADMIN).
    # This is not a self-service field: nothing here lets a caller name their own role.
    target_role: UserRole


class InviteResponse(BaseModel):
    id: uuid.UUID
    email: str
    target_role: UserRole
    expires_at: datetime.datetime
    # Returned exactly once, at issuance. Only the hash is stored.
    claim_url: str | None = None


class ClaimRequest(BaseModel):
    token: str


class ClaimResponse(BaseModel):
    granted_role: UserRole
    roles: list[UserRole]


@router.post("/admin/role-invites", response_model=InviteResponse, status_code=201)
async def issue_invite(
    body: InviteRequest,
    request: Request,
    admin: AdminOnly,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> InviteResponse:
    if body.target_role not in INVITABLE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{body.target_role.value} is not an invitable role; "
                "membership is granted by the application queue"
            ),
        )

    settings: Settings = request.app.state.settings
    token = secrets.token_urlsafe(32)
    expires_at = datetime.datetime.now(tz=datetime.UTC) + INVITE_TTL

    row = (
        await session.execute(
            text(
                "INSERT INTO role_invite (email, target_role, token_hash, issued_by, expires_at)"
                " VALUES (lower(:email), :target_role, :token_hash, :issued_by, :expires_at)"
                " RETURNING id, email, target_role::text, expires_at"
            ),
            {
                "email": str(body.email),
                "target_role": body.target_role.value,
                "token_hash": _hash(token),
                "issued_by": admin.id,
                "expires_at": expires_at,
            },
        )
    ).one()

    invite_id, email, target_role, stored_expiry = row
    claim_url = f"{settings.web_base_url.rstrip('/')}/claim?token={token}"

    await request.app.state.email_sender.send(
        EmailMessage(
            to=email,
            subject="You have been invited to the UTTSA portal",
            body=(
                f"An administrator has invited you as {target_role}.\n\n"
                f"Sign in and claim it here (valid for 7 days): {claim_url}\n"
            ),
        )
    )

    await write_audit(
        session,
        admin,
        action="role_invite.issued",
        entity_type="role_invite",
        entity_id=invite_id,
        after={"email": email, "target_role": target_role},
    )

    return InviteResponse(
        id=invite_id,
        email=email,
        target_role=UserRole(target_role),
        expires_at=stored_expiry,
        claim_url=claim_url,
    )


@router.get("/admin/role-invites", response_model=list[InviteResponse])
async def list_invites(
    admin: AdminOnly,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> list[InviteResponse]:
    rows = (
        await session.execute(
            text(
                "SELECT id, email, target_role::text, expires_at FROM role_invite"
                " WHERE status = 'pending' ORDER BY expires_at"
            )
        )
    ).all()
    return [
        InviteResponse(id=r[0], email=r[1], target_role=UserRole(r[2]), expires_at=r[3])
        for r in rows
    ]


@router.delete("/admin/role-invites/{invite_id}", status_code=204)
async def revoke_invite(
    invite_id: uuid.UUID,
    admin: AdminOnly,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> None:
    revoked = (
        await session.execute(
            text(
                "UPDATE role_invite SET status = 'revoked', revoked_at = now()"
                " WHERE id = :id AND status = 'pending' RETURNING id"
            ),
            {"id": invite_id},
        )
    ).one_or_none()
    if revoked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="no pending invite with that id"
        )
    await write_audit(
        session, admin, action="role_invite.revoked", entity_type="role_invite", entity_id=invite_id
    )


class RoleGrantRequest(BaseModel):
    # An admin naming a role for *someone else*, behind require_roles(ADMIN). Nothing here
    # lets a caller name their own: the subject is a path parameter, not a body field.
    target_role: UserRole


class RoleGrantResponse(BaseModel):
    user_id: uuid.UUID
    roles: list[UserRole]


@router.post("/admin/users/{user_id}/roles", response_model=RoleGrantResponse)
async def promote_in_place(
    user_id: uuid.UUID,
    body: RoleGrantRequest,
    admin: AdminOnly,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> RoleGrantResponse:
    """Promote an existing member directly, no invite round trip (F-AUTH-05)."""
    if body.target_role not in INVITABLE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{body.target_role.value} is not grantable here; "
                "membership is granted by the application queue"
            ),
        )
    return await _write_roles(session, admin, user_id, body.target_role, granting=True)


@router.delete("/admin/users/{user_id}/roles/{target_role}", response_model=RoleGrantResponse)
async def revoke_role(
    user_id: uuid.UUID,
    target_role: UserRole,
    admin: AdminOnly,
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> RoleGrantResponse:
    """Revoke a privileged role (F-AUTH-05). Takes effect on the holder's next request."""
    if target_role not in INVITABLE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{target_role.value} is not revocable here",
        )
    if target_role is UserRole.ADMIN and user_id == admin.id:
        # Removing your own last admin role locks everyone out of role management.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="an admin cannot revoke their own admin role",
        )
    return await _write_roles(session, admin, user_id, target_role, granting=False)


async def _write_roles(
    session: AsyncSession,
    admin: User,
    user_id: uuid.UUID,
    target_role: UserRole,
    *,
    granting: bool,
) -> RoleGrantResponse:
    before = (
        await session.execute(
            text("SELECT roles::text[] FROM users WHERE id = :id"), {"id": user_id}
        )
    ).scalar_one_or_none()
    if before is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such user")

    statement = (
        "UPDATE users"
        " SET roles = ARRAY(SELECT DISTINCT unnest(roles || cast(:role AS user_role)))"
        " WHERE id = :id RETURNING roles::text[]"
        if granting
        else "UPDATE users SET roles = array_remove(roles, cast(:role AS user_role))"
        " WHERE id = :id RETURNING roles::text[]"
    )
    after = (
        await session.execute(text(statement), {"role": target_role.value, "id": user_id})
    ).scalar_one()

    await write_audit(
        session,
        admin,
        action="user.role_granted" if granting else "user.role_revoked",
        entity_type="users",
        entity_id=user_id,
        before={"roles": list(before)},
        after={"roles": list(after)},
    )
    return RoleGrantResponse(user_id=user_id, roles=[UserRole(r) for r in after])


@router.post("/invites/claim", response_model=ClaimResponse)
async def claim_invite(
    body: ClaimRequest,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> ClaimResponse:
    """Claim an invite. Single-use, enforced by the UPDATE's own WHERE clause."""
    token_hash = _hash(body.token)

    # One statement decides. A second concurrent claim finds status <> 'pending' and
    # matches no row — there is no window between the check and the write.
    claimed = (
        await session.execute(
            text(
                "UPDATE role_invite SET status = 'claimed', claimed_at = now()"
                " WHERE token_hash = :token_hash AND status = 'pending'"
                "   AND expires_at > now() AND lower(email) = lower(:email)"
                " RETURNING id, target_role::text"
            ),
            {"token_hash": token_hash, "email": user.email},
        )
    ).one_or_none()

    if claimed is None:
        # Nothing changed. Classify only to word the error — the decision is already made.
        raise _claim_failure(
            await session.execute(
                text(
                    "SELECT status::text, expires_at < now(), lower(email) = lower(:email)"
                    " FROM role_invite WHERE token_hash = :token_hash"
                ),
                {"token_hash": token_hash, "email": user.email},
            )
        )

    invite_id, target_role = claimed

    # Idempotent on the array: claiming twice could never reach here, but a user who
    # already holds the role must not end up with it listed twice.
    roles = (
        await session.execute(
            text(
                # cast(...) rather than `:role::user_role`: SQLAlchemy's text() parser
                # swallows the second colon and the bind never binds.
                "UPDATE users"
                " SET roles = ARRAY(SELECT DISTINCT unnest(roles || cast(:role AS user_role)))"
                " WHERE id = :id RETURNING roles::text[]"
            ),
            {"role": target_role, "id": user.id},
        )
    ).scalar_one()

    await write_audit(
        session,
        user,
        action="role_invite.claimed",
        entity_type="role_invite",
        entity_id=invite_id,
        after={"granted_role": target_role, "roles": list(roles)},
    )

    return ClaimResponse(granted_role=UserRole(target_role), roles=[UserRole(r) for r in roles])


def _claim_failure(result: object) -> HTTPException:
    row = result.one_or_none()  # type: ignore[attr-defined]
    if row is None:
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no such invite")
    invite_status, expired, email_matches = row
    if not email_matches:
        # The invite is for someone else. Do not consume it, and do not say whose it is.
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="this invite was issued to a different email address",
        )
    if invite_status == "claimed":
        return HTTPException(status_code=status.HTTP_410_GONE, detail="invite already claimed")
    if invite_status == "revoked":
        return HTTPException(status_code=status.HTTP_410_GONE, detail="invite revoked")
    if expired:
        return HTTPException(status_code=status.HTTP_410_GONE, detail="invite expired")
    return HTTPException(status_code=status.HTTP_410_GONE, detail="invite is no longer claimable")
