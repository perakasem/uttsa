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
            " VALUES (%s, %s, 'test', 'test', 'system')",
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
            " VALUES (%s, 'test', 'test', 'system')",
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


class TestChunk3Schema:
    """The columns and tables events, waitlists, and discount codes need (chunk 3)."""

    def test_point_value_seeds_cad_only(self) -> None:
        # F-EVT-11: THB is absent on purpose. Its absence is what the publish check reports.
        #
        # Asserted against the migration, not against the live table. "Seeds" is a property
        # of the migration, and the test database is never reset between runs — any suite
        # that has already run tests/test_events.py has committed whatever
        # `set_point_values` last wanted, so reading the table here tests run order rather
        # than the seed. That THB's absence is publishable-blocking is covered by the
        # publish-blocker tests, which set up their own state.
        migration = (
            REPO_ROOT / "supabase/migrations/20260808000000_events_and_discounts.sql"
        ).read_text()
        seeds = [line for line in migration.splitlines() if "INSERT INTO point_value" in line]
        assert len(seeds) == 1, f"expected exactly one point_value seed, found {seeds}"
        assert "'CAD'" in seeds[0]
        assert "THB" not in seeds[0]

    def test_point_value_is_not_a_conversion_rate(self, db: psycopg.Connection) -> None:
        # A guard on the shape, not the values: one row per currency, each independently
        # set. There is no column pairing two currencies, which is what a rate would need.
        columns = {
            r[0]
            for r in db.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'point_value'"
            ).fetchall()
        }
        assert columns == {"currency", "minor_per_point", "updated_at", "updated_by"}

    def test_new_tables_have_forced_rls_and_app_grants(self, db: psycopg.Connection) -> None:
        # test_rls_everywhere catches a missed RLS; nothing else catches a missed grant.
        for table in ("point_value", "discount_code_redemption"):
            forced = db.execute(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class"
                " WHERE oid = %s::regclass",
                (table,),
            ).fetchone()
            assert forced == (True,), f"{table} lacks forced RLS"

            grants = db.execute(
                "SELECT privilege_type FROM information_schema.role_table_grants"
                " WHERE grantee = 'app' AND table_name = %s",
                (table,),
            ).fetchall()
            assert {g[0] for g in grants} == {"SELECT", "INSERT", "UPDATE", "DELETE"}

            leaked = db.execute(
                "SELECT grantee, privilege_type FROM information_schema.role_table_grants"
                " WHERE table_name = %s"
                "   AND grantee IN ('anon', 'authenticated', 'service_role')",
                (table,),
            ).fetchall()
            assert leaked == [], f"{table} still grants a leaked key {leaked}"

    def test_tier_can_exclude_a_currency(self, db: psycopg.Connection) -> None:
        # F-EVT-03: "excluded" is a state a tier can be in, distinct from "price missing".
        ids = _seed_order_chain(db, "CAD")
        db.execute(
            "UPDATE ticket_tier SET excluded_currencies = '{THB}'::currency[] WHERE id = %s",
            (ids["tier_id"],),
        )
        excluded = db.execute(
            "SELECT excluded_currencies::text[] FROM ticket_tier WHERE id = %s",
            (ids["tier_id"],),
        ).fetchone()
        assert excluded == (["THB"],)

    def test_discount_code_must_be_normalized(self, db: psycopg.Connection) -> None:
        # F-DSC-03 enforced by the schema, so a handler that forgets upper() cannot mint a
        # second row for the same code.
        try:
            with pytest.raises(psycopg.errors.CheckViolation):
                db.execute(
                    "INSERT INTO discount_code"
                    " (code, type, percent_value, usage_limit, valid_from, valid_to)"
                    " VALUES ('spring25', 'percent', 25, 10, now(), now() + interval '30d')"
                )
        finally:
            db.rollback()

    def test_flat_code_carries_no_percent_value(self, db: psycopg.Connection) -> None:
        # F-DSC-05: the two types are different shapes. A flat code with a percent value is
        # the state where one of them silently wins.
        try:
            with pytest.raises(psycopg.errors.CheckViolation):
                db.execute(
                    "INSERT INTO discount_code"
                    " (code, type, percent_value, usage_limit, valid_from, valid_to)"
                    " VALUES ('FLAT5', 'flat', 25, 10, now(), now() + interval '30d')"
                )
        finally:
            db.rollback()

    def test_one_live_waitlist_entry_per_member(self, db: psycopg.Connection) -> None:
        ids = _seed_order_chain(db)
        db.execute(
            "INSERT INTO waitlist_entry (event_id, member_id, position) VALUES (%s, %s, 1)",
            (ids["event_id"], ids["user_id"]),
        )
        try:
            with pytest.raises(psycopg.errors.UniqueViolation):
                db.execute(
                    "INSERT INTO waitlist_entry (event_id, member_id, position) VALUES (%s, %s, 2)",
                    (ids["event_id"], ids["user_id"]),
                )
        finally:
            db.rollback()

    def test_a_released_entry_frees_the_member_to_rejoin(self, db: psycopg.Connection) -> None:
        # The partial filter is what permits leave-and-rejoin — at the back of the queue.
        ids = _seed_order_chain(db)
        db.execute(
            "INSERT INTO waitlist_entry (event_id, member_id, position, status)"
            " VALUES (%s, %s, 1, 'released')",
            (ids["event_id"], ids["user_id"]),
        )
        db.execute(
            "INSERT INTO waitlist_entry (event_id, member_id, position) VALUES (%s, %s, 2)",
            (ids["event_id"], ids["user_id"]),
        )


class TestChunk4Schema:
    """What checkout needs the database itself to guarantee (chunk 4).

    These are the DB half of gates whose API half lives in `tests/test_checkout.py`. Both
    halves are required: the API says *why*, the constraint says *never*. A check that
    exists only in Python is a check a future handler can forget to call.
    """

    def _order_values(self, **overrides: object) -> dict[str, object]:
        return {
            "ticket_count": 1,
            "gross_minor": 2500,
            "discount_minor": 0,
            "amount_due_minor": 2500,
            "points_applied": 0,
            "code_id": None,
            **overrides,
        }

    def _insert_order(self, db: psycopg.Connection, user_id: uuid.UUID, **overrides: object):
        values = self._order_values(**overrides)
        return db.execute(
            'INSERT INTO "order" (member_id, kind, currency, ticket_count, gross_minor,'
            " discount_code_id, points_applied, discount_minor, amount_due_minor,"
            " reference_code)"
            " VALUES (%s, 'event', 'CAD', %s, %s, %s, %s, %s, %s, %s)",
            (
                user_id,
                values["ticket_count"],
                values["gross_minor"],
                values["code_id"],
                values["points_applied"],
                values["discount_minor"],
                values["amount_due_minor"],
                f"REF-{uuid.uuid4().hex[:10]}",
            ),
        )

    def test_an_honest_order_inserts(self, db: psycopg.Connection) -> None:
        ids = _seed_order_chain(db)
        self._insert_order(
            db,
            ids["user_id"],
            gross_minor=5000,
            discount_minor=500,
            amount_due_minor=4500,
            ticket_count=2,
        )

    def test_amount_due_must_follow_from_gross_and_discount(self, db: psycopg.Connection) -> None:
        # NFR-SEC-03 in the schema. Even a handler with a bug cannot land a row whose
        # total does not follow from its parts.
        ids = _seed_order_chain(db)
        with pytest.raises(psycopg.errors.CheckViolation, match="order_amount_due_is_derived"):
            self._insert_order(db, ids["user_id"], amount_due_minor=1)

    def test_a_discount_cannot_exceed_the_gross(self, db: psycopg.Connection) -> None:
        # A discount larger than the gross is a refund nobody authorized. domain/discounts
        # clamps to gross; this is the second half of that guarantee.
        ids = _seed_order_chain(db)
        with pytest.raises(psycopg.errors.CheckViolation, match="order_discount_within_gross"):
            self._insert_order(db, ids["user_id"], discount_minor=9999, amount_due_minor=-7499)

    def test_an_order_carries_at_least_one_ticket(self, db: psycopg.Connection) -> None:
        ids = _seed_order_chain(db)
        with pytest.raises(psycopg.errors.CheckViolation, match="order_ticket_count_positive"):
            self._insert_order(db, ids["user_id"], ticket_count=0)

    def test_points_applied_cannot_be_negative(self, db: psycopg.Connection) -> None:
        ids = _seed_order_chain(db)
        with pytest.raises(psycopg.errors.CheckViolation, match="order_points_non_negative"):
            self._insert_order(db, ids["user_id"], points_applied=-1)

    def test_points_and_a_code_cannot_both_be_set(self, db: psycopg.Connection) -> None:
        # THE GATE, database half (constraint 7, decision D6). The API half is
        # tests/test_checkout.py::test_points_and_a_code_together_are_refused.
        ids = _seed_order_chain(db)
        code_id = uuid.uuid4()
        db.execute(
            "INSERT INTO discount_code (code_id, code, type, percent_value, usage_limit,"
            "                           valid_from, valid_to)"
            " VALUES (%s, %s, 'percent', 10, 5, now() - interval '1d', now() + interval '30d')",
            (code_id, f"D6{uuid.uuid4().hex[:8].upper()}"),
        )
        with pytest.raises(psycopg.errors.CheckViolation, match="order_one_discount"):
            self._insert_order(db, ids["user_id"], code_id=code_id, points_applied=100)

    def test_payment_instruction_holds_one_row_per_currency(self, db: psycopg.Connection) -> None:
        # Same shape as point_value, and for the same reason: two independent facts about
        # two banking systems. No column pairs the two currencies.
        columns = {
            r[0]
            for r in db.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'payment_instruction'"
            ).fetchall()
        }
        assert columns == {"currency", "body", "updated_at", "updated_by"}

    def test_payment_instruction_rejects_a_blank_body(self, db: psycopg.Connection) -> None:
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("INSERT INTO payment_instruction (currency, body) VALUES ('THB', '   ')")

    def test_a_waitlist_entry_can_point_at_the_order_it_became(
        self, db: psycopg.Connection
    ) -> None:
        # `converted` is terminal and distinct from `claimed`: the promotion job counts
        # `claimed` against capacity because no ticket exists for it yet, and must stop
        # once one does.
        labels = {
            r[0]
            for r in db.execute(
                "SELECT enumlabel FROM pg_enum WHERE enumtypid = 'waitlist_status'::regtype"
            ).fetchall()
        }
        assert "converted" in labels

        ids = _seed_order_chain(db)
        db.execute(
            "INSERT INTO waitlist_entry (event_id, member_id, position, status, order_id)"
            " VALUES (%s, %s, 1, 'converted', %s)",
            (ids["event_id"], ids["user_id"], ids["order_id"]),
        )


class TestFinanceQueueSchema:
    """Chunk 5's four schema changes (F-PAY-06, F-PAY-08, F-PAY-11, F-AUD-02)."""

    def test_the_proof_bucket_is_private(self, db: psycopg.Connection) -> None:
        row = db.execute(
            "SELECT public, file_size_limit, allowed_mime_types FROM storage.buckets"
            " WHERE id = 'payment-proofs'"
        ).fetchone()
        assert row is not None, "the payment-proofs bucket was not created"
        assert row[0] is False, "F-PAY-11: the proof bucket must never be public"
        assert row[1] == 10485760
        assert "image/jpeg" in row[2] and "text/html" not in row[2]

    def test_no_policy_lets_a_leaked_key_reach_a_proof(self, db: psycopg.Connection) -> None:
        # The absence of a policy IS the control: storage.objects denies by default, so
        # anon/authenticated can do nothing with these objects under any circumstances.
        # The only way in is a signed URL FastAPI mints after checking the caller's role.
        forced = db.execute(
            "SELECT relrowsecurity FROM pg_class WHERE oid = 'storage.objects'::regclass"
        ).fetchone()
        assert forced == (True,)

        policies = db.execute(
            "SELECT policyname, qual FROM pg_policies"
            " WHERE schemaname = 'storage' AND tablename = 'objects'"
        ).fetchall()
        offenders = [p[0] for p in policies if p[1] and "payment-proofs" in p[1]]
        assert offenders == [], f"a policy exposes the proof bucket: {offenders}"

    def test_the_notification_stamps_start_null(self, db: psycopg.Connection) -> None:
        # F-PAY-08: "notify once" is only checkable because these are null until a send.
        ids = _seed_order_chain(db)
        row = db.execute(
            'SELECT urgent_notified_at, escalated_at FROM "order" WHERE id = %s',
            (ids["order_id"],),
        ).fetchone()
        assert row == (None, None)

    def test_the_queue_has_an_index_on_its_slice(self, db: psycopg.Connection) -> None:
        definition = db.execute(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'order_pending_verification_idx'"
        ).fetchone()
        assert definition is not None
        assert "pending_verification" in definition[0]

    @pytest.mark.parametrize("source", ["portal", "pos", "system", "cli"])
    def test_the_vocabulary_admits_every_source_f_aud_02_names(
        self, db: psycopg.Connection, source: str
    ) -> None:
        db.execute(
            "INSERT INTO audit_log (actor_id, action, entity_type, source)"
            " VALUES (%s, 'test.source', 'test', %s)",
            (uuid.uuid4(), source),
        )

    @pytest.mark.parametrize("source", ["api", "pg_cron", "", "PORTAL"])
    def test_the_vocabulary_refuses_anything_else(
        self, db: psycopg.Connection, source: str
    ) -> None:
        # 'api' and 'pg_cron' are the two spellings the code used before chunk 5. Rows
        # already carrying them survive untouched — audit_log is append-only, which is why
        # the constraint is NOT VALID — but nothing new may join them.
        with pytest.raises(psycopg.errors.CheckViolation, match="audit_log_source_vocabulary"):
            db.execute(
                "INSERT INTO audit_log (actor_id, action, entity_type, source)"
                " VALUES (%s, 'test.source', 'test', %s)",
                (uuid.uuid4(), source),
            )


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
