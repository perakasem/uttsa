"""Role precedence and membership checks.

Roles are a set, not a ladder: `finance_officer` is independent of `exec` and a user may
hold both (F-AUTH-08). Precedence exists only to answer "which single role does the UI
route on" (F-APP-09) — never to imply that a higher role subsumes a lower one's checks.
"""

from __future__ import annotations

from collections.abc import Iterable

from api.db.models import UserRole

ROLE_PRECEDENCE: tuple[UserRole, ...] = (
    UserRole.ADMIN,
    UserRole.FINANCE_OFFICER,
    UserRole.EXEC,
    UserRole.MEMBER,
    UserRole.APPLICANT,
    UserRole.PROSPECT,
)


def primary_role(roles: Iterable[UserRole | str]) -> UserRole:
    """The single highest-precedence role held. Defaults to `prospect`."""
    held = {UserRole(r) for r in roles}
    for role in ROLE_PRECEDENCE:
        if role in held:
            return role
    return UserRole.PROSPECT


def has_any(roles: Iterable[UserRole | str], allowed: Iterable[UserRole]) -> bool:
    return bool({UserRole(r) for r in roles} & set(allowed))
