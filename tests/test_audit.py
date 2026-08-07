"""The audit writer and its erasure property (§13.3, constraint 11).

The invariant under test is not "auditing works" — it is that a right-to-erasure request
can be honoured *without* touching the append-only log.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from sqlalchemy import text

from api.audit import SYSTEM_ACTOR_ID, Actor, write_audit
from api.db.models import User, UserRole


def _user(**overrides: Any) -> User:
    user = User()
    user.id = overrides.get("id", uuid.uuid4())
    user.name_en = overrides.get("name_en", "Exec Person")
    user.email = overrides.get("email", "exec@example.com")
    user.roles = overrides.get("roles", [UserRole.EXEC, UserRole.MEMBER])
    return user


@pytest.fixture
async def session(app_client: Any) -> Any:
    factory = app_client.fastapi.state.session_factory
    async with factory() as sess:
        yield sess
        await sess.rollback()


class TestWriteAudit:
    async def test_writes_log_and_actor_snapshot(
        self, session: Any, db: psycopg.Connection
    ) -> None:
        actor = _user()
        await write_audit(
            session,
            actor,
            action="role_invite.issued",
            entity_type="role_invite",
            entity_id=uuid.uuid4(),
            after={"target_role": "exec"},
        )
        await session.commit()

        log = db.execute(
            "SELECT action, entity_type, after, source FROM audit_log WHERE actor_id = %s",
            (actor.id,),
        ).fetchone()
        # F-AUD-02's default: a request handler acting for a signed-in human is `portal`.
        assert log == ("role_invite.issued", "role_invite", {"target_role": "exec"}, "portal")

        snapshot = db.execute(
            "SELECT name, email, role_at_time FROM audit_actor WHERE actor_id = %s", (actor.id,)
        ).fetchone()
        # role_at_time is the highest role held when the action happened.
        assert snapshot == ("Exec Person", "exec@example.com", "exec")

    async def test_log_row_carries_no_name_or_email(
        self, session: Any, db: psycopg.Connection
    ) -> None:
        actor = _user()
        await write_audit(session, actor, action="test", entity_type="test")
        await session.commit()

        columns = {
            c[0]
            for c in db.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'audit_log'"
            ).fetchall()
        }
        assert {"name", "email", "actor_name", "actor_email"} & columns == set()

    async def test_snapshot_refreshes_on_reuse(self, session: Any, db: psycopg.Connection) -> None:
        actor_id = uuid.uuid4()
        await write_audit(session, _user(id=actor_id, name_en="Before"), "a", "test")
        await write_audit(
            session,
            _user(id=actor_id, name_en="After", roles=[UserRole.ADMIN]),
            "b",
            "test",
        )
        await session.commit()

        assert db.execute(
            "SELECT name, role_at_time FROM audit_actor WHERE actor_id = %s", (actor_id,)
        ).fetchone() == ("After", "admin")
        assert db.execute(
            "SELECT count(*) FROM audit_log WHERE actor_id = %s", (actor_id,)
        ).fetchone() == (2,)

    async def test_system_actor(self, session: Any, db: psycopg.Connection) -> None:
        # Scoped to this entity id, not to SYSTEM_ACTOR_ID alone: the log is append-only
        # and accumulates across the session, and more than one job now acts as the
        # system actor (the purge and membership maintenance). "The only system row" was
        # never a property of the schema — it was a property of there being one job.
        entity_id = uuid.uuid4()
        await write_audit(
            session,
            Actor.system("purge_job"),
            "account.purged",
            "users",
            entity_id,
            source="system",
        )
        await session.commit()
        assert db.execute(
            "SELECT actor_id, source FROM audit_log WHERE entity_id = %s", (entity_id,)
        ).fetchone() == (SYSTEM_ACTOR_ID, "system")


class TestErasure:
    async def test_deleting_the_snapshot_leaves_the_log_intact(
        self, session: Any, db: psycopg.Connection
    ) -> None:
        # A deletion request erases audit_actor. The governance record survives with an
        # opaque uuid — this is the whole reason there is no FK.
        actor = _user()
        await write_audit(session, actor, "order.confirmed", "order", uuid.uuid4())
        await session.commit()

        db.execute("DELETE FROM audit_actor WHERE actor_id = %s", (actor.id,))
        db.commit()

        rows = db.execute(
            "SELECT actor_id, action FROM audit_log WHERE actor_id = %s", (actor.id,)
        ).fetchall()
        assert rows == [(actor.id, "order.confirmed")]
        assert db.execute(
            "SELECT count(*) FROM audit_actor WHERE actor_id = %s", (actor.id,)
        ).fetchone() == (0,)

    async def test_app_cannot_mutate_what_it_wrote(self, session: Any) -> None:
        actor = _user()
        await write_audit(session, actor, "test", "test")
        await session.commit()
        with pytest.raises(Exception, match="append-only|permission denied"):
            await session.execute(
                text("UPDATE audit_log SET action = 'tampered' WHERE actor_id = :a"),
                {"a": actor.id},
            )
            await session.commit()
