"""Audit writing (F-AUD-01..03, PRD §13.3).

Two tables, one call, and deliberately no foreign key between them:

  * `audit_log` is append-only and immutable, and stores a **bare** `actor_id` uuid —
    no name, no email, no FK to `users`.
  * `audit_actor` is mutable and deletable, and is the only place an actor's identity
    lives. Erasure deletes the snapshot; the log keeps an opaque uuid.

Adding that FK looks like a correctness fix. It is a data-loss bug and a PIPEDA
violation: it would either block a purge or destroy the governance record.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth.roles import primary_role
from api.db.models import User

# Scheduled jobs and CLI commands act under a fixed, non-human actor id.
SYSTEM_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


@dataclass(frozen=True)
class Actor:
    """Everything the audit trail needs about who acted."""

    actor_id: uuid.UUID
    name: str
    email: str
    role_at_time: str

    @classmethod
    def from_user(cls, user: User) -> Actor:
        return cls(
            actor_id=user.id,
            name=user.name_en,
            email=user.email,
            role_at_time=primary_role(user.roles).value,
        )

    @classmethod
    def system(cls, name: str = "system") -> Actor:
        return cls(SYSTEM_ACTOR_ID, name, "", "system")


async def write_audit(
    session: AsyncSession,
    actor: Actor | User,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    # F-AUD-02 names a closed set: portal | pos | system | cli, enforced by a CHECK on the
    # column. "api" was not in it — a request handler acting for a signed-in human is
    # `portal`, and `pos` is reserved for the Phase 2 till. Jobs pass `system`, the CLI
    # passes `cli`; neither may rely on this default.
    source: str = "portal",
) -> None:
    """Append one audit entry and refresh the actor's identity snapshot."""
    resolved = actor if isinstance(actor, Actor) else Actor.from_user(actor)

    # The snapshot is mutable on purpose: it is what a deletion request erases.
    await session.execute(
        text(
            "INSERT INTO audit_actor (actor_id, name, email, role_at_time)"
            " VALUES (:actor_id, :name, :email, :role_at_time)"
            " ON CONFLICT (actor_id) DO UPDATE SET"
            "   name = EXCLUDED.name, email = EXCLUDED.email,"
            "   role_at_time = EXCLUDED.role_at_time, snapshot_at = now()"
        ),
        {
            "actor_id": resolved.actor_id,
            "name": resolved.name,
            "email": resolved.email,
            "role_at_time": resolved.role_at_time,
        },
    )

    # No name, no email, no FK — see the module docstring before "fixing" this.
    await session.execute(
        text(
            "INSERT INTO audit_log (actor_id, action, entity_type, entity_id, before, after, source)"
            " VALUES (:actor_id, :action, :entity_type, :entity_id,"
            "         cast(:before AS jsonb), cast(:after AS jsonb), :source)"
        ),
        {
            "actor_id": resolved.actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "before": _as_json(before),
            "after": _as_json(after),
            "source": source,
        },
    )


def _as_json(value: dict[str, Any] | None) -> str | None:
    if value is None:
        return None
    return json.dumps(value, default=str)
