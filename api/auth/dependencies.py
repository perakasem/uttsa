"""Request-scoped identity and RBAC (F-AUTH-03, F-AUTH-04, F-AUTH-08).

The token proves *who* is calling. It never says what they may do: roles are read from the
`users` row on every request, so a revoked role takes effect on the next call rather than
whenever the client happens to refresh its session.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth.jwks import JWKSClient, TokenVerificationError
from api.auth.roles import has_any
from api.db.models import User, UserRole
from api.db.session import session_dependency, set_current_actor

# auto_error=False so a missing header produces our 401 with a WWW-Authenticate header,
# not FastAPI's 403 — "who are you" and "you may not" are different answers.
_bearer = HTTPBearer(auto_error=False)

UNAUTHENTICATED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="authentication required",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_jwks_client(request: Request) -> JWKSClient:
    client: JWKSClient = request.app.state.jwks_client
    return client


async def current_claims(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    jwks: Annotated[JWKSClient, Depends(get_jwks_client)],
) -> dict[str, Any]:
    if credentials is None or not credentials.credentials:
        raise UNAUTHENTICATED
    try:
        return await jwks.verify(credentials.credentials)
    except TokenVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"invalid token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def current_user(
    claims: Annotated[dict[str, Any], Depends(current_claims)],
    session: Annotated[AsyncSession, Depends(session_dependency)],
) -> User:
    """The `users` row for the token's subject — the only source of roles."""
    try:
        user_id = UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise UNAUTHENTICATED from exc

    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        # The profile is created by the on_auth_user_created trigger, so this means the
        # account was purged (F-AUTH-13) while a token was still live.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="account no longer exists"
        )

    await set_current_actor(session, user.id)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_roles(*allowed: UserRole) -> Callable[[User], Awaitable[User]]:
    """Authorize against the roles on the row. 401 for no identity, 403 for the wrong one."""

    async def dependency(user: CurrentUser) -> User:
        if not has_any(user.roles, allowed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="insufficient role for this resource",
            )
        return user

    return dependency
