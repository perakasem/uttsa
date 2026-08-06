"""Member portal: profile, points, card, renewal, expiry (F-MEM-01..05).

The gate line "an expired member cannot register for an event" is tested here against
`require_active_member`, because registration itself is chunk 4. The dependency is the
thing that has to be right; the route that uses it does not exist yet.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import Depends, FastAPI

from api.auth.dependencies import require_active_member
from api.config import Settings
from api.db.models import Member
from api.email import LoggingEmailSender
from api.jobs import run_membership_maintenance
from api.middleware.idempotency import IDEMPOTENCY_HEADER

ADMIN_DSN = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"


def _idem(user: Any) -> dict[str, str]:
    return {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}


def make_member(
    user: Any,
    *,
    term_expiry: datetime.date | None = None,
    status: str = "active",
    points: int = 0,
) -> str:
    """Insert a membership directly. The approval path is covered in test_application_review."""
    membership_id = f"UT-2026-{uuid.uuid4().int % 100000:05d}"
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO member (user_id, membership_id, join_date, term_expiry, status,"
            "                    points_balance)"
            " VALUES (%s, %s, current_date, %s, %s::member_status, %s)",
            (
                user.user_id,
                membership_id,
                term_expiry or datetime.date.today() + datetime.timedelta(days=200),
                status,
                points,
            ),
        )
        admin.execute(
            "UPDATE users SET roles = '{member}'::user_role[] WHERE id = %s", (user.user_id,)
        )
        admin.commit()
    return membership_id


class TestProfile:
    async def test_profile_carries_the_membership_block(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        membership_id = make_member(user, points=140)
        body = (await app_client.get("/me/profile", headers=user.headers)).json()

        assert body["email"] == user.email
        assert body["membership"]["membership_id"] == membership_id
        assert body["membership"]["status"] == "active"
        assert body["membership"]["points_balance"] == 140
        assert body["membership"]["renewal_available"] is False

    async def test_a_non_member_has_a_profile_and_no_membership(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        body = (await app_client.get("/me/profile", headers=user.headers)).json()
        assert body["membership"] is None

    async def test_member_updates_their_own_fields(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        make_member(user)
        response = await app_client.patch(
            "/me/profile",
            headers=_idem(user),
            json={"preferred_name": "Nok", "phone": "+66 2 123 4567"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["preferred_name"] == "Nok"

        stored = db.execute(
            "SELECT preferred_name, phone FROM users WHERE id = %s", (user.user_id,)
        ).fetchone()
        assert stored == ("Nok", "+66 2 123 4567")

    @pytest.mark.parametrize(
        "payload",
        [
            {"roles": ["admin"]},
            {"email": "someone-else@example.com"},
            {"id": str(uuid.uuid4())},
        ],
    )
    async def test_privileged_fields_are_rejected_not_ignored(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        payload: dict[str, Any],
        db: psycopg.Connection,
    ) -> None:
        # F-AUTH-03: role escalation via request body is impossible. A 422 rather than a
        # quiet drop, so a client that thinks it can do this finds out.
        user = sign_up()
        make_member(user)
        response = await app_client.patch("/me/profile", headers=_idem(user), json=payload)
        assert response.status_code == 422

        roles = db.execute(
            "SELECT roles::text[] FROM users WHERE id = %s", (user.user_id,)
        ).fetchone()[0]
        assert roles == ["member"]

    async def test_profile_updates_are_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        make_member(user)
        await app_client.patch("/me/profile", headers=_idem(user), json={"program": "Physics"})
        row = db.execute(
            "SELECT after->>'program' FROM audit_log"
            " WHERE action = 'user.profile_updated' AND entity_id = %s",
            (user.user_id,),
        ).fetchone()
        assert row[0] == "Physics"


class TestPoints:
    async def test_ledger_reads_back_the_balance_and_entries(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        make_member(user, points=50)
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "INSERT INTO points_transaction (member_id, type, amount, reason, actor_id,"
                "                                balance_after)"
                " VALUES (%s, 'earn', 50, 'attendance', %s, 50)",
                (user.user_id, user.user_id),
            )
            admin.commit()

        body = (await app_client.get("/me/points", headers=user.headers)).json()
        assert body["balance"] == 50
        assert body["entries"][0]["reason"] == "attendance"

    async def test_a_non_member_has_no_ledger(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        assert (await app_client.get("/me/points", headers=user.headers)).status_code == 403


class TestActiveMembershipGate:
    """F-MEM-05: an expired member's portal is read-only and they cannot register."""

    @pytest.fixture
    def gated_app(self, app_client: httpx.AsyncClient) -> FastAPI:
        application: FastAPI = app_client.fastapi  # type: ignore[attr-defined]

        # Module-level import, not a local one: this module uses postponed annotations and
        # FastAPI resolves hints against module globals — a locally imported dependency
        # degrades into a query parameter and 422s.
        @application.post("/probe/register")
        async def register_probe(
            member: Any = Depends(require_active_member),  # noqa: B008
        ) -> dict[str, str]:
            return {"ok": "registered"}

        return application

    async def test_active_member_passes(
        self, gated_app: FastAPI, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        make_member(user)
        assert (await app_client.post("/probe/register", headers=_idem(user))).status_code == 200

    async def test_expired_member_is_refused(
        self, gated_app: FastAPI, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        make_member(user, term_expiry=datetime.date.today() - datetime.timedelta(days=1))
        response = await app_client.post("/probe/register", headers=_idem(user))
        assert response.status_code == 403
        assert response.json()["detail"] == "membership is expired"

    async def test_a_lapsed_term_is_refused_even_before_the_job_flips_the_flag(
        self, gated_app: FastAPI, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The row still says `active` — the nightly job has not run. Authorization must
        # not wait for a cron tick.
        user = sign_up()
        make_member(
            user, term_expiry=datetime.date.today() - datetime.timedelta(days=10), status="active"
        )
        assert (await app_client.post("/probe/register", headers=_idem(user))).status_code == 403

    async def test_suspended_member_is_refused(
        self, gated_app: FastAPI, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        make_member(user, status="suspended")
        response = await app_client.post("/probe/register", headers=_idem(user))
        assert response.json()["detail"] == "membership is suspended"

    async def test_a_non_member_is_refused(
        self, gated_app: FastAPI, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        assert (await app_client.post("/probe/register", headers=_idem(user))).status_code == 403


class TestRenewal:
    async def test_outside_the_window_renewal_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        user = sign_up()
        make_member(
            user,
            term_expiry=datetime.date.today()
            + datetime.timedelta(days=settings.renewal_window_days + 1),
        )
        response = await app_client.post("/me/membership/renew", headers=_idem(user))
        assert response.status_code == 400
        assert "renewal opens" in response.json()["detail"]

    async def test_inside_the_window_the_term_extends_and_the_id_is_unchanged(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        user = sign_up()
        expiry = datetime.date.today() + datetime.timedelta(days=settings.renewal_window_days)
        membership_id = make_member(user, term_expiry=expiry)

        response = await app_client.post("/me/membership/renew", headers=_idem(user))
        assert response.status_code == 200, response.text
        body = response.json()
        # F-MEM-05: same membership_id, no re-application, no payment.
        assert body["membership_id"] == membership_id
        assert datetime.date.fromisoformat(body["term_expiry"]) > expiry
        assert body["status"] == "active"

    async def test_an_expired_member_may_still_renew(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Expiry makes the portal read-only; it does not delete the membership. Gating
        # renewal on an active membership would strand exactly the people it is for.
        user = sign_up()
        make_member(
            user, term_expiry=datetime.date.today() - datetime.timedelta(days=5), status="expired"
        )
        response = await app_client.post("/me/membership/renew", headers=_idem(user))
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "active"

    async def test_renewal_is_audited_and_records_the_unchanged_id(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up()
        expiry = datetime.date.today() + datetime.timedelta(days=1)
        membership_id = make_member(user, term_expiry=expiry)
        await app_client.post("/me/membership/renew", headers=_idem(user))

        row = db.execute(
            "SELECT before->>'term_expiry', after->>'membership_id' FROM audit_log"
            " WHERE action = 'membership.renewed' AND entity_id = %s",
            (user.user_id,),
        ).fetchone()
        assert row == (expiry.isoformat(), membership_id)

    async def test_a_replayed_renewal_extends_the_term_once(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # The double-tap case, through the idempotency key the client already mints.
        user = sign_up()
        make_member(user, term_expiry=datetime.date.today() + datetime.timedelta(days=1))
        headers = _idem(user)
        first = await app_client.post("/me/membership/renew", headers=headers)
        second = await app_client.post("/me/membership/renew", headers=headers)
        assert first.json() == second.json()

        expiry = db.execute(
            "SELECT term_expiry FROM member WHERE user_id = %s", (user.user_id,)
        ).fetchone()[0]
        assert expiry == datetime.date.fromisoformat(first.json()["term_expiry"])


class TestMaintenanceJob:
    async def test_expires_lapsed_terms_and_audits_each(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        lapsed, current = sign_up(), sign_up()
        make_member(lapsed, term_expiry=datetime.date.today() - datetime.timedelta(days=1))
        make_member(current, term_expiry=datetime.date.today() + datetime.timedelta(days=100))

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        sender = LoggingEmailSender()
        async with factory() as session:
            report = await run_membership_maintenance(session, sender, settings)
            await session.commit()

        assert report.expired >= 1
        statuses = dict(
            db.execute(
                "SELECT user_id, status::text FROM member WHERE user_id = ANY(%s)",
                ([lapsed.user_id, current.user_id],),
            ).fetchall()
        )
        assert statuses[lapsed.user_id] == "expired"
        assert statuses[current.user_id] == "active"

        audited = db.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'membership.expired'"
            "   AND entity_id = %s",
            (lapsed.user_id,),
        ).fetchone()[0]
        assert audited == 1

    async def test_a_suspended_member_is_not_quietly_expired(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up()
        make_member(
            user,
            term_expiry=datetime.date.today() - datetime.timedelta(days=30),
            status="suspended",
        )
        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        async with factory() as session:
            await run_membership_maintenance(session, LoggingEmailSender(), settings)
            await session.commit()

        status = db.execute(
            "SELECT status::text FROM member WHERE user_id = %s", (user.user_id,)
        ).fetchone()[0]
        assert status == "suspended"

    async def test_expiry_notice_fires_once_inside_the_window(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        soon, later = sign_up(), sign_up()
        make_member(
            soon,
            term_expiry=datetime.date.today()
            + datetime.timedelta(days=settings.expiry_notice_days - 1),
        )
        make_member(later, term_expiry=datetime.date.today() + datetime.timedelta(days=90))

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        sender = LoggingEmailSender()
        async with factory() as session:
            await run_membership_maintenance(session, sender, settings)
            await session.commit()

        first_run = [m.to for m in sender.sent]
        assert soon.email in first_run
        assert later.email not in first_run

        # Second run: the stamp is set, so nobody is told twice.
        async with factory() as session:
            await run_membership_maintenance(session, sender, settings)
            await session.commit()
        assert soon.email not in [m.to for m in sender.sent[len(first_run) :]]

    async def test_renewal_clears_the_stamp_so_next_years_notice_still_fires(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        make_member(user, term_expiry=datetime.date.today() + datetime.timedelta(days=1))
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE member SET expiry_notice_sent_at = now() WHERE user_id = %s",
                (user.user_id,),
            )
            admin.commit()

        await app_client.post("/me/membership/renew", headers=_idem(user))
        stamp = db.execute(
            "SELECT expiry_notice_sent_at FROM member WHERE user_id = %s", (user.user_id,)
        ).fetchone()[0]
        assert stamp is None


class TestMemberModelMirror:
    def test_the_orm_knows_about_the_notice_stamp(self) -> None:
        assert "expiry_notice_sent_at" in Member.__table__.columns
