"""Shared application helpers: the tombstone hash and the role transitions.

Kept out of the route modules because both `applications.py` and `application_review.py`
need them and because the hash in particular has exactly one correct construction.
"""

from __future__ import annotations

import hashlib
import hmac

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import UserRole

# A user who already holds any of these is not a "prospect who never applied", and their
# roles must survive an application transition untouched.
PRIVILEGED_ROLES = (UserRole.EXEC, UserRole.FINANCE_OFFICER, UserRole.ADMIN)


def email_hash(email: str, salt: str) -> str:
    """The rejection tombstone's identifier (F-APP-08, F-PRV-11).

    Keyed HMAC, not `sha256(salt + email)`: with a plain concatenation the hash of a known
    address is computable by anyone who ever sees the salt, and length-extension is a
    property nobody should have to reason about here. Case-folded, because `A@b.com` and
    `a@b.com` are the same person and index 9b already learned this lesson.

    Not reversible without the address, retained indefinitely, and disclosed in the privacy
    notice — that combination is what makes it lawful to keep (F-PRV-11).
    """
    if not salt:
        raise ValueError("APPLICATION_HISTORY_SALT is required to hash a tombstone")
    return hmac.new(salt.encode(), email.strip().lower().encode(), hashlib.sha256).hexdigest()


async def swap_role(
    session: AsyncSession, user_id: object, *, drop: UserRole, add: UserRole
) -> list[str]:
    """Move a user between lifecycle roles in one statement (F-AUTH-11).

    One UPDATE, so there is no window in which the user holds neither role or both.
    `cast(:x AS user_role)` rather than `:x::user_role` — text() eats the second colon and
    the bind silently never binds.
    """
    roles = (
        await session.execute(
            text(
                "UPDATE users SET roles = ARRAY("
                "  SELECT DISTINCT unnest("
                "    array_remove(roles, cast(:drop AS user_role)) || cast(:add AS user_role)"
                "  )"
                ") WHERE id = :id RETURNING roles::text[]"
            ),
            {"drop": drop.value, "add": add.value, "id": user_id},
        )
    ).scalar_one()
    return list(roles)
