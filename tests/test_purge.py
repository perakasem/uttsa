"""Retention purge (F-AUTH-13, F-AUTH-14, PRD §13.2).

The dangerous failure here is not under-deleting, it is deleting the wrong thing: a
`pending` application, a provisioned exec, or an audit row. Each of those has a test.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest


def _account(
    db: psycopg.Connection,
    *,
    age_days: int = 0,
    roles: str = "{prospect}",
    application: tuple[str, int] | None = None,
) -> uuid.UUID:
    """A users row (optionally aged), optionally with an application of a given status/age."""
    user_id = uuid.uuid4()
    db.execute(
        "INSERT INTO users (id, name_en, email, roles, created_at)"
        " VALUES (%s, 'Purge Subject', %s, %s::user_role[], now() - make_interval(days => %s))",
        (user_id, f"purge-{user_id.hex[:10]}@example.com", roles, age_days),
    )
    if application is not None:
        status, decided_days_ago = application
        db.execute(
            "INSERT INTO membership_application"
            " (user_id, name_en, email, status, consent_version, submitted_at, decided_at)"
            " VALUES (%s, 'Purge Subject', %s, %s::application_status, 'v1',"
            "         now() - make_interval(days => %s),"
            "         CASE WHEN %s::application_status = 'pending' THEN NULL"
            "              ELSE now() - make_interval(days => %s) END)",
            (
                user_id,
                f"appl-{user_id.hex[:10]}@example.com",
                status,
                decided_days_ago,
                status,
                decided_days_ago,
            ),
        )
    return user_id


def _purge(db: psycopg.Connection) -> int:
    count = db.execute("SELECT purge_expired_accounts()").fetchone()
    assert count is not None
    return int(count[0])


def _exists(db: psycopg.Connection, user_id: uuid.UUID) -> bool:
    row = db.execute("SELECT count(*) FROM users WHERE id = %s", (user_id,)).fetchone()
    return bool(row and row[0])


class TestWhatIsPurged:
    def test_prospect_older_than_30_days_is_purged(self, db: psycopg.Connection) -> None:
        stale = _account(db, age_days=31)
        assert _purge(db) >= 1
        assert not _exists(db, stale)

    def test_prospect_younger_than_30_days_survives(self, db: psycopg.Connection) -> None:
        fresh = _account(db, age_days=29)
        _purge(db)
        assert _exists(db, fresh)

    def test_rejected_application_is_purged_after_14_days(self, db: psycopg.Connection) -> None:
        rejected = _account(db, roles="{applicant}", application=("rejected", 15))
        assert _purge(db) >= 1
        assert not _exists(db, rejected)

    def test_recently_rejected_application_survives(self, db: psycopg.Connection) -> None:
        rejected = _account(db, roles="{applicant}", application=("rejected", 13))
        _purge(db)
        assert _exists(db, rejected)


class TestWhatIsNeverPurged:
    @pytest.mark.parametrize("age", [31, 60, 400])
    def test_pending_application_is_never_purged(self, db: psycopg.Connection, age: int) -> None:
        # The gate item, and the rule most likely to be "optimized" away later: a slow exec
        # must not cost someone their account.
        pending = _account(db, roles="{applicant}", age_days=age, application=("pending", age))
        _purge(db)
        assert _exists(db, pending), f"a {age}-day-old pending application was purged"

    @pytest.mark.parametrize("role", ["exec", "finance_officer", "admin", "member"])
    def test_privileged_accounts_without_applications_survive(
        self, db: psycopg.Connection, role: str
    ) -> None:
        # An exec provisioned by RoleInvite has no application and never will. Purging on
        # "no application after 30 days" alone would delete the leadership team.
        privileged = _account(db, age_days=365, roles=f"{{{role}}}")
        _purge(db)
        assert _exists(db, privileged), f"a {role} with no application was purged"

    def test_approved_member_survives(self, db: psycopg.Connection) -> None:
        approved = _account(db, roles="{member}", age_days=400, application=("approved", 380))
        _purge(db)
        assert _exists(db, approved)


class TestPurgeSideEffects:
    def test_audit_rows_survive_the_account(self, db: psycopg.Connection) -> None:
        # F-AUTH-14: audit_log carries no FK to users, so nothing cascades. The history
        # outlives the person, as an opaque uuid.
        stale = _account(db, age_days=31)
        db.execute(
            "INSERT INTO audit_log (actor_id, action, entity_type, source)"
            " VALUES (%s, 'something.happened', 'test', 'system')",
            (stale,),
        )
        _purge(db)

        assert not _exists(db, stale)
        assert db.execute(
            "SELECT count(*) FROM audit_log WHERE actor_id = %s", (stale,)
        ).fetchone() == (1,)

    def test_the_rejection_tombstone_survives_the_purge(self, db: psycopg.Connection) -> None:
        """F-APP-08: the tombstone is what stops an infinite reapplication loop.

        It is written by the reject handler, not by this function — the salt lives in the
        process environment and never reaches database configuration. What the purge must
        do is leave it alone: `application_history` carries no FK to `users`, so there is
        nothing for the delete to cascade through.
        """
        rejected = _account(db, roles="{applicant}", application=("rejected", 20))
        db.execute(
            "INSERT INTO application_history (email_hash, decision, reason, decided_by)"
            " VALUES ('a-salted-hash-of-their-address', 'rejected', 'Not eligible', %s)",
            (rejected,),
        )
        _purge(db)

        assert not _exists(db, rejected)
        surviving = db.execute(
            "SELECT decision::text, reason FROM application_history"
            " WHERE email_hash = 'a-salted-hash-of-their-address'"
        ).fetchone()
        assert surviving == ("rejected", "Not eligible")

    def test_audit_rows_for_a_rejected_account_survive_and_stay_readable(
        self, db: psycopg.Connection
    ) -> None:
        # The gate line: purging a rejected user leaves their audit_log rows intact.
        rejected = _account(db, roles="{applicant}", application=("rejected", 20))
        db.execute(
            "INSERT INTO audit_log (actor_id, action, entity_type, after, source)"
            " VALUES (%s, 'application.rejected', 'membership_application',"
            "         '{\"status\": \"rejected\"}'::jsonb, 'portal')",
            (rejected,),
        )
        _purge(db)

        assert not _exists(db, rejected)
        row = db.execute(
            "SELECT action, after->>'status' FROM audit_log"
            " WHERE actor_id = %s AND action = 'application.rejected'",
            (rejected,),
        ).fetchone()
        assert row == ("application.rejected", "rejected")

    def test_purge_writes_its_own_audit_entry(self, db: psycopg.Connection) -> None:
        stale = _account(db, age_days=31)
        _purge(db)
        entry = db.execute(
            "SELECT action, before, source FROM audit_log WHERE entity_id = %s", (stale,)
        ).fetchone()
        assert entry is not None
        assert entry[0] == "account.purged"
        assert entry[1]["reason"] == "prospect_30d"
        # F-AUD-02's vocabulary is portal | pos | system | cli. 'pg_cron' named the
        # scheduler; the word for "not a human" is 'system'.
        assert entry[2] == "system"

    def test_application_and_invites_cascade(self, db: psycopg.Connection) -> None:
        rejected = _account(db, roles="{applicant}", application=("rejected", 20))
        _purge(db)
        assert db.execute(
            "SELECT count(*) FROM membership_application WHERE user_id = %s", (rejected,)
        ).fetchone() == (0,)

    def test_auth_user_is_deleted_too(self, db: psycopg.Connection) -> None:
        # The email must be freed so the person can sign up again from scratch (F-AUTH-13).
        user_id = uuid.uuid4()
        email = f"purge-auth-{user_id.hex[:8]}@example.com"
        db.execute(
            "INSERT INTO auth.users (id, instance_id, aud, role, email, created_at, updated_at)"
            " VALUES (%s, '00000000-0000-0000-0000-000000000000', 'authenticated',"
            " 'authenticated', %s, now() - interval '40 days', now())",
            (user_id, email),
        )
        db.execute(
            "UPDATE users SET created_at = now() - interval '40 days' WHERE id = %s", (user_id,)
        )
        _purge(db)
        assert db.execute(
            "SELECT count(*) FROM auth.users WHERE id = %s", (user_id,)
        ).fetchone() == (0,)
        assert not _exists(db, user_id)


class TestWhoMayRun:
    def test_app_role_cannot_execute_the_purge(self, db: psycopg.Connection) -> None:
        # F-AUTH-14: deleting an auth.users row is not something a request handler may do.
        db.execute("SET ROLE app")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute("SELECT purge_expired_accounts()")
        finally:
            db.rollback()

    def test_the_job_is_scheduled(self, db: psycopg.Connection) -> None:
        row = db.execute(
            "SELECT schedule, active FROM cron.job WHERE jobname = 'purge-expired-accounts'"
        ).fetchone()
        assert row is not None, "the purge must be scheduled, not merely callable"
        assert row[1] is True
