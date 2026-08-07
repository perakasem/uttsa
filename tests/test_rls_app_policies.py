"""RLS after chunk 1: `app` may act, a leaked key still may not (NFR-SEC-04).

Chunk 0 left every table deny-all with zero policies, which also denied `app`. Chunk 1
adds `TO app USING (true)` policies — FastAPI is the authorization boundary (PRD §16) —
while `anon` and `authenticated` keep exactly nothing. The second half of that sentence is
what these tests are here to keep true.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.test_schema import _seed_order_chain

LEAKED_KEY_ROLES = ["anon", "authenticated"]


class TestAppCanAct:
    def test_app_reads_rows(self, db: psycopg.Connection) -> None:
        _seed_order_chain(db)
        db.execute("SET ROLE app")
        try:
            assert db.execute("SELECT count(*) FROM users").fetchone() != (0,)
        finally:
            db.execute("RESET ROLE")

    def test_app_inserts_and_updates(self, db: psycopg.Connection) -> None:
        user_id = uuid.uuid4()
        db.execute("SET ROLE app")
        try:
            db.execute(
                "INSERT INTO users (id, name_en, email) VALUES (%s, 'App Written', %s)",
                (user_id, f"{user_id}@example.com"),
            )
            db.execute("UPDATE users SET name_en = 'Renamed' WHERE id = %s", (user_id,))
            assert db.execute("SELECT name_en FROM users WHERE id = %s", (user_id,)).fetchone() == (
                "Renamed",
            )
        finally:
            db.execute("RESET ROLE")

    def test_app_has_idempotency_key_grants(self, db: psycopg.Connection) -> None:
        # test_rls_everywhere catches a missed RLS; nothing catches a missed GRANT.
        granted = db.execute(
            """
            SELECT privilege_type FROM information_schema.role_table_grants
            WHERE grantee = 'app' AND table_name = 'idempotency_key'
            """
        ).fetchall()
        assert {r[0] for r in granted} == {"SELECT", "INSERT", "UPDATE", "DELETE"}


class TestAppendOnlyPoliciesStayNarrow:
    @pytest.mark.parametrize("table", ["audit_log", "points_transaction", "application_history"])
    def test_no_update_or_delete_policy(self, db: psycopg.Connection, table: str) -> None:
        cmds = db.execute(
            "SELECT cmd FROM pg_policies WHERE schemaname = 'public' AND tablename = %s",
            (table,),
        ).fetchall()
        assert {c[0] for c in cmds} == {"SELECT", "INSERT"}, (
            f"{table} must never carry an ALL/UPDATE/DELETE policy: {cmds}"
        )

    def test_app_can_append_audit_log(self, db: psycopg.Connection) -> None:
        db.execute("SET ROLE app")
        try:
            db.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, source)"
                " VALUES (%s, 'test', 'test', 'portal')",
                (uuid.uuid4(),),
            )
        finally:
            db.execute("RESET ROLE")

    def test_app_cannot_delete_the_rejection_tombstone(self, db: psycopg.Connection) -> None:
        # F-APP-08 / F-PRV-11: the tombstone exists to outlive the purged account and warn
        # an exec about a prior rejection. A row a handler can delete is not a tombstone.
        db.execute(
            "INSERT INTO application_history (email_hash, decision, decided_by)"
            " VALUES ('deadbeef', 'rejected', %s)",
            (uuid.uuid4(),),
        )
        db.execute("SET ROLE app")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute("DELETE FROM application_history")
        finally:
            db.rollback()

    def test_the_tombstone_trigger_also_refuses(self, db: psycopg.Connection) -> None:
        # Second layer, as postgres (which holds the grant): the trigger still raises.
        db.execute(
            "INSERT INTO application_history (email_hash, decision, decided_by)"
            " VALUES ('cafebabe', 'rejected', %s)",
            (uuid.uuid4(),),
        )
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            db.execute("DELETE FROM application_history WHERE email_hash = 'cafebabe'")


class TestLeakedKeySeesNothing:
    """The honest simulation: a browser holding the publishable key talks to PostgREST."""

    @pytest.mark.parametrize("role", LEAKED_KEY_ROLES)
    def test_role_reads_no_rows(self, db: psycopg.Connection, role: str) -> None:
        _seed_order_chain(db)
        for table in ("users", '"order"', "ticket", "audit_log", "idempotency_key"):
            # SET ROLE per table, because a rollback resets it — and a silently reset role
            # means the rest of the loop would run as postgres, which bypasses RLS and
            # would make this test pass for the wrong reason.
            db.execute(f"SET ROLE {role}")
            try:
                count = db.execute(f"SELECT count(*) FROM {table}").fetchone()
            except psycopg.errors.InsufficientPrivilege:
                db.rollback()  # no grant at all is also "nothing"
                continue
            assert db.execute("SELECT current_user").fetchone() == (role,)
            assert count == (0,), f"{role} read rows from {table}"
            db.execute("RESET ROLE")
        db.rollback()

    @pytest.mark.parametrize("role", LEAKED_KEY_ROLES)
    def test_role_cannot_insert(self, db: psycopg.Connection, role: str) -> None:
        db.execute(f"SET ROLE {role}")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(
                    "INSERT INTO users (id, name_en, email)"
                    " VALUES (gen_random_uuid(), 'x', 'leak@example.com')"
                )
        finally:
            db.rollback()

    @pytest.mark.parametrize("role", LEAKED_KEY_ROLES + ["service_role"])
    def test_role_holds_no_grant_of_any_kind(self, db: psycopg.Connection, role: str) -> None:
        # Not just SELECT/INSERT. Supabase's default privileges hand out REFERENCES, TRIGGER
        # and TRUNCATE as well, and TRUNCATE is the one that matters: it bypasses RLS *and*
        # skips the BEFORE DELETE trigger, so it defeats both layers guarding the ledgers.
        rows = db.execute(
            """
            SELECT table_name, privilege_type FROM information_schema.role_table_grants
            WHERE grantee = %s AND table_schema = 'public'
            ORDER BY table_name, privilege_type
            """,
            (role,),
        ).fetchall()
        assert rows == [], f"{role} must hold no grant on any public table: {rows}"

    @pytest.mark.parametrize("role", LEAKED_KEY_ROLES)
    @pytest.mark.parametrize("table", ["audit_log", "points_transaction", "users"])
    def test_role_cannot_truncate(self, db: psycopg.Connection, role: str, table: str) -> None:
        db.execute(f"SET ROLE {role}")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(f"TRUNCATE public.{table} CASCADE")
        finally:
            db.rollback()

    def test_future_tables_do_not_inherit_grants(self, db: psycopg.Connection) -> None:
        # The revoke above fixes today's tables; the default privileges are what stop the
        # next migration from silently re-granting on a brand new one.
        db.execute("CREATE TABLE probe_default_privs (id uuid PRIMARY KEY)")
        try:
            rows = db.execute(
                "SELECT grantee, privilege_type FROM information_schema.role_table_grants"
                " WHERE table_name = 'probe_default_privs'"
                "   AND grantee IN ('anon', 'authenticated', 'service_role')"
            ).fetchall()
            assert rows == [], f"a new table inherited grants for leaked-key roles: {rows}"
        finally:
            db.rollback()

    @pytest.mark.parametrize("role", LEAKED_KEY_ROLES)
    def test_role_has_no_policies(self, db: psycopg.Connection, role: str) -> None:
        rows = db.execute(
            "SELECT tablename, policyname, roles FROM pg_policies"
            " WHERE schemaname = 'public' AND %s = ANY(roles)",
            (role,),
        ).fetchall()
        assert rows == [], f"{role} must hold no policy anywhere: {rows}"


class TestNewUserTrigger:
    """F-AUTH-02: signing in creates the profile at role `prospect`, before any API call."""

    def _sign_up(self, db: psycopg.Connection, meta: str) -> tuple[uuid.UUID, str]:
        uid = uuid.uuid4()
        email = f"{uid.hex[:12]}@example.com"
        db.execute(
            "INSERT INTO auth.users (id, instance_id, aud, role, email, raw_user_meta_data,"
            " created_at, updated_at)"
            " VALUES (%s, '00000000-0000-0000-0000-000000000000', 'authenticated',"
            " 'authenticated', %s, %s::jsonb, now(), now())",
            (uid, email, meta),
        )
        return uid, email

    def test_oauth_signup_prefills_profile(self, db: psycopg.Connection) -> None:
        uid, email = self._sign_up(
            db, '{"full_name": "Ada Lovelace", "avatar_url": "https://example.com/a.png"}'
        )
        row = db.execute(
            "SELECT email, name_en, photo_ref, roles::text[] FROM users WHERE id = %s", (uid,)
        ).fetchone()
        assert row == (email, "Ada Lovelace", "https://example.com/a.png", ["prospect"])

    def test_magic_link_signup_has_no_metadata(self, db: psycopg.Connection) -> None:
        # Magic link returns nothing but the address; name_en falls back to the local part,
        # and photo_ref stays null. Membership photos are optional — never assume one exists.
        uid, email = self._sign_up(db, "{}")
        row = db.execute(
            "SELECT name_en, photo_ref, roles::text[] FROM users WHERE id = %s", (uid,)
        ).fetchone()
        assert row == (email.split("@")[0], None, ["prospect"])

    def test_signup_never_grants_a_role_beyond_prospect(self, db: psycopg.Connection) -> None:
        # Role escalation via signup metadata is impossible: the trigger hardcodes {prospect}.
        uid, _ = self._sign_up(db, '{"roles": ["admin"], "role": "admin"}')
        roles = db.execute("SELECT roles::text[] FROM users WHERE id = %s", (uid,)).fetchone()
        assert roles == (["prospect"],)
