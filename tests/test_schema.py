"""Schema integration tests. Require the local Supabase stack (`supabase start`).

Verifies the Chunk 0 gate: RLS everywhere, composite currency FKs (constraint 8),
append-only ledgers (constraint 10), erasure semantics (§13.3), and model/migration
drift.
"""

import uuid
from pathlib import Path

import psycopg
import pytest
import sqlalchemy

from api.db.models import Base

REPO_ROOT = Path(__file__).resolve().parent.parent


def _seed_order_chain(db: psycopg.Connection, currency: str = "CAD") -> dict[str, uuid.UUID]:
    """Insert users → member → event → tier → tier_price → order, all in `currency`."""
    user_id = uuid.uuid4()
    event_id = uuid.uuid4()
    tier_id = uuid.uuid4()
    order_id = uuid.uuid4()
    db.execute(
        "INSERT INTO users (id, name_en, email) VALUES (%s, 'Test User', %s)",
        (user_id, f"{user_id}@example.com"),
    )
    db.execute(
        "INSERT INTO member (user_id, membership_id, join_date, term_expiry)"
        " VALUES (%s, %s, '2026-01-01', '2027-01-01')",
        (user_id, f"M-{user_id.hex[:8]}"),
    )
    db.execute(
        "INSERT INTO event (id, title_en, starts_at, ends_at, capacity, accepted_currencies)"
        " VALUES (%s, 'Test Event', now(), now() + interval '2h', 100, %s::currency[])",
        (event_id, [currency]),
    )
    db.execute(
        "INSERT INTO ticket_tier (id, event_id, name) VALUES (%s, %s, 'GA')",
        (tier_id, event_id),
    )
    db.execute(
        "INSERT INTO tier_price (tier_id, currency, amount_minor) VALUES (%s, %s, 2500)",
        (tier_id, currency),
    )
    db.execute(
        'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
        " gross_minor, amount_due_minor, reference_code)"
        " VALUES (%s, %s, 'event', %s, 1, 2500, 2500, %s)",
        (order_id, user_id, currency, f"REF-{order_id.hex[:8]}"),
    )
    return {"user_id": user_id, "event_id": event_id, "tier_id": tier_id, "order_id": order_id}


class TestRLS:
    def test_rls_everywhere(self, db: psycopg.Connection) -> None:
        rows = db.execute(
            """
            SELECT relname FROM pg_class
            JOIN pg_namespace n ON n.oid = relnamespace
            WHERE n.nspname = 'public' AND relkind = 'r'
              AND NOT (relrowsecurity AND relforcerowsecurity)
            """
        ).fetchall()
        assert rows == [], f"tables without forced RLS: {[r[0] for r in rows]}"

    # `app` was deny-all in chunk 0 because no policy existed yet. Chunk 1 gives it
    # `TO app USING (true)` policies and moves the leaked-key simulation onto the roles a
    # browser can actually hold — see tests/test_rls_app_policies.py::TestLeakedKeySeesNothing.

    def test_anon_role_sees_nothing(self, db: psycopg.Connection) -> None:
        # A leaked publishable key reads nothing. Two independent layers say so: anon holds
        # no grant on these tables, and even with one, RLS gives it no policy.
        _seed_order_chain(db)
        for table in ("users", '"order"'):
            db.execute("SET ROLE anon")
            try:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute(f"SELECT count(*) FROM {table}")
            finally:
                db.rollback()

        policies = db.execute(
            "SELECT tablename FROM pg_policies WHERE schemaname = 'public' AND 'anon' = ANY(roles)"
        ).fetchall()
        assert policies == [], f"anon must hold no policy: {policies}"

    def test_anon_role_cannot_insert(self, db: psycopg.Connection) -> None:
        db.execute("SET ROLE anon")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(
                    "INSERT INTO users (id, name_en, email)"
                    " VALUES (gen_random_uuid(), 'x', 'x@example.com')"
                )
        finally:
            db.rollback()


@pytest.mark.currency
class TestCompositeCurrencyFK:
    def test_matching_currency_accepted(self, db: psycopg.Connection) -> None:
        ids = _seed_order_chain(db, "CAD")
        db.execute(
            "INSERT INTO ticket (order_id, event_id, tier_id, currency) VALUES (%s, %s, %s, 'CAD')",
            (ids["order_id"], ids["event_id"], ids["tier_id"]),
        )

    def test_composite_currency_fk(self, db: psycopg.Connection) -> None:
        # Constraint 8: a ticket whose currency differs from its order is unrepresentable.
        ids = _seed_order_chain(db, "CAD")
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            db.execute(
                "INSERT INTO ticket (order_id, event_id, tier_id, currency)"
                " VALUES (%s, %s, %s, 'THB')",
                (ids["order_id"], ids["event_id"], ids["tier_id"]),
            )


class TestAppendOnly:
    def _insert_audit_row(self, db: psycopg.Connection) -> uuid.UUID:
        row_id = uuid.uuid4()
        db.execute(
            "INSERT INTO audit_log (id, actor_id, action, entity_type, source)"
            " VALUES (%s, %s, 'test', 'test', 'pytest')",
            (row_id, uuid.uuid4()),
        )
        return row_id

    def test_audit_log_append_only(self, db: psycopg.Connection) -> None:
        row_id = self._insert_audit_row(db)
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            db.execute("UPDATE audit_log SET action = 'x' WHERE id = %s", (row_id,))

    def test_audit_log_no_delete(self, db: psycopg.Connection) -> None:
        row_id = self._insert_audit_row(db)
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            db.execute("DELETE FROM audit_log WHERE id = %s", (row_id,))

    def test_points_transaction_append_only(self, db: psycopg.Connection) -> None:
        row_id = uuid.uuid4()
        db.execute(
            "INSERT INTO points_transaction"
            " (id, member_id, type, amount, reason, actor_id, balance_after)"
            " VALUES (%s, %s, 'earn', 10, 'test', %s, 10)",
            (row_id, uuid.uuid4(), uuid.uuid4()),
        )
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            db.execute("UPDATE points_transaction SET amount = 0 WHERE id = %s", (row_id,))

    def test_app_grants_revoked(self, db: psycopg.Connection) -> None:
        # Constraint 10, second layer: even without the trigger, app cannot mutate.
        rows = db.execute(
            """
            SELECT table_name, privilege_type FROM information_schema.role_table_grants
            WHERE grantee = 'app'
              AND table_name IN ('audit_log', 'points_transaction')
              AND privilege_type IN ('UPDATE', 'DELETE')
            """
        ).fetchall()
        assert rows == [], f"app still holds mutation grants: {rows}"


class TestErasureSemantics:
    def test_audit_actor_deletion_leaves_audit_log(self, db: psycopg.Connection) -> None:
        # §13.3: erasure deletes the snapshot; the log keeps an opaque uuid.
        actor_id = uuid.uuid4()
        db.execute(
            "INSERT INTO audit_actor (actor_id, name, email, role_at_time)"
            " VALUES (%s, 'A Name', 'a@example.com', 'exec')",
            (actor_id,),
        )
        db.execute(
            "INSERT INTO audit_log (actor_id, action, entity_type, source)"
            " VALUES (%s, 'test', 'test', 'pytest')",
            (actor_id,),
        )
        db.execute("DELETE FROM audit_actor WHERE actor_id = %s", (actor_id,))
        remaining = db.execute(
            "SELECT actor_id FROM audit_log WHERE actor_id = %s", (actor_id,)
        ).fetchall()
        assert remaining == [(actor_id,)]

    def test_ledger_tables_have_no_fk_to_users(self, db: psycopg.Connection) -> None:
        # Constraint 11: adding this FK looks like a correctness fix; it is a data-loss bug.
        rows = db.execute(
            """
            SELECT conrelid::regclass::text FROM pg_constraint
            WHERE contype = 'f'
              AND conrelid::regclass::text IN ('audit_log', 'points_transaction')
            """
        ).fetchall()
        assert rows == [], f"append-only ledgers must carry no FKs, found on: {rows}"


class TestModelMigrationDrift:
    def test_models_match_migration(self, db: psycopg.Connection) -> None:
        engine = sqlalchemy.create_engine(
            "postgresql+psycopg://postgres:postgres@127.0.0.1:54322/postgres"
        )
        reflected = sqlalchemy.MetaData()
        reflected.reflect(engine, schema="public")
        reflected_names = {t.split(".", 1)[-1] for t in reflected.tables}
        model_names = set(Base.metadata.tables.keys())
        assert model_names == reflected_names, (
            f"model-only: {model_names - reflected_names}, db-only: {reflected_names - model_names}"
        )

    def test_create_all_never_called(self) -> None:
        # Migrations are the only creation path.
        offenders = [p for p in (REPO_ROOT / "api").rglob("*.py") if "create_all(" in p.read_text()]
        assert offenders == [], f"metadata.create_all found in: {offenders}"
