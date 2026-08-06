"""The exec review queue: approve, reject, tombstone (F-APP-04..08).

This queue is the only membership gate (PRD §15), so the tests treat it as a security
control: who may reach it, what a second click does, and whether a decision leaves a
record that survives the account it was about.
"""

from __future__ import annotations

import asyncio
import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from api.applications import email_hash
from api.config import Settings
from api.middleware.idempotency import IDEMPOTENCY_HEADER
from tests.test_applications import form


def _idem(user: Any) -> dict[str, str]:
    return {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}


async def apply_and_get_id(
    app_client: httpx.AsyncClient, applicant: Any, reviewer: Any, settings: Settings, **kw: Any
) -> str:
    response = await app_client.post(
        "/applications", headers=_idem(applicant), json=form(settings, **kw)
    )
    assert response.status_code == 201, response.text
    queue = (await app_client.get("/exec/applications", headers=reviewer.headers)).json()
    return next(row["id"] for row in queue if row["user_id"] == str(applicant.user_id))


class TestAccess:
    @pytest.mark.parametrize("roles", [None, ["member"], ["applicant"], ["finance_officer"]])
    async def test_only_exec_and_admin_reach_the_queue(
        self, app_client: httpx.AsyncClient, sign_up: Any, roles: list[str] | None
    ) -> None:
        # §10: a finance officer confirms money, not membership. Separation of duties.
        user = sign_up(roles)
        assert (await app_client.get("/exec/applications", headers=user.headers)).status_code == 403

    async def test_unauthenticated_is_401_not_403(self, app_client: httpx.AsyncClient) -> None:
        assert (await app_client.get("/exec/applications")).status_code == 401

    async def test_a_member_cannot_approve(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer, member = sign_up(), sign_up(["exec"]), sign_up(["member"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        response = await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(member)
        )
        assert response.status_code == 403


class TestQueue:
    async def test_filter_by_status_and_sort_by_date(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        reviewer = sign_up(["exec"])
        first, second = sign_up(), sign_up()
        await apply_and_get_id(app_client, first, reviewer, settings)
        await apply_and_get_id(app_client, second, reviewer, settings)

        pending = (
            await app_client.get("/exec/applications?status=pending", headers=reviewer.headers)
        ).json()
        assert {row["status"] for row in pending} == {"pending"}
        submitted = [row["submitted_at"] for row in pending]
        assert submitted == sorted(submitted)

        descending = (
            await app_client.get(
                "/exec/applications?status=pending&order=desc", headers=reviewer.headers
            )
        ).json()
        assert [row["submitted_at"] for row in descending] == sorted(submitted, reverse=True)

    async def test_every_form_field_is_visible_to_the_reviewer(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        await apply_and_get_id(
            app_client,
            applicant,
            reviewer,
            settings,
            name_th="สมชาย ใจดี",
            phone="+1 416 555 0100",
            heard_about="Instagram",
        )
        row = next(
            r
            for r in (await app_client.get("/exec/applications", headers=reviewer.headers)).json()
            if r["user_id"] == str(applicant.user_id)
        )
        assert row["name_th"] == "สมชาย ใจดี"
        assert row["phone"] == "+1 416 555 0100"
        assert row["heard_about"] == "Instagram"
        assert row["consent_version"] == settings.consent_version


class TestApprove:
    async def test_approve_creates_the_membership_and_the_role(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)

        response = await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(reviewer)
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["membership_id"].startswith("UT-")

        row = db.execute(
            "SELECT m.membership_id, m.status::text, m.term_expiry, m.join_date, u.roles::text[]"
            "  FROM member m JOIN users u ON u.id = m.user_id WHERE m.user_id = %s",
            (applicant.user_id,),
        ).fetchone()
        membership_id, status, term_expiry, join_date, roles = row
        assert membership_id == body["membership_id"]
        assert status == "active"  # F-APP-05: immediate activation, no fee
        assert roles == ["member"]
        assert term_expiry.year - join_date.year == 1

    async def test_welcome_email_carries_the_membership_id(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        response = await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(reviewer)
        )
        sent = app_client.fastapi.state.email_sender.sent  # type: ignore[attr-defined]
        assert sent[-1].to == applicant.email
        assert response.json()["membership_id"] in sent[-1].body

    async def test_approve_is_audited_with_before_and_after(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(reviewer)
        )
        row = db.execute(
            "SELECT before->>'status', after->>'status', after->>'membership_id'"
            "  FROM audit_log WHERE action = 'application.approved' AND entity_id = %s",
            (application_id,),
        ).fetchone()
        assert row[0] == "pending"
        assert row[1] == "approved"
        assert row[2].startswith("UT-")

    async def test_a_second_approval_is_refused_rather_than_minting_a_second_membership(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        first = await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(reviewer)
        )
        second = await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(reviewer)
        )
        assert first.status_code == 200
        assert second.status_code == 409
        assert "already approved" in second.json()["detail"]

        count = db.execute(
            "SELECT count(*) FROM member WHERE user_id = %s", (applicant.user_id,)
        ).fetchone()[0]
        assert count == 1

    async def test_two_execs_approving_at_once_produce_one_membership(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        applicant, first_exec, second_exec = sign_up(), sign_up(["exec"]), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, first_exec, settings)

        results = await asyncio.gather(
            app_client.post(
                f"/exec/applications/{application_id}/approve", headers=_idem(first_exec)
            ),
            app_client.post(
                f"/exec/applications/{application_id}/approve", headers=_idem(second_exec)
            ),
        )
        assert sorted(r.status_code for r in results) == [200, 409]
        assert (
            db.execute(
                "SELECT count(*) FROM member WHERE user_id = %s", (applicant.user_id,)
            ).fetchone()[0]
            == 1
        )

    async def test_approval_is_atomic(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        """A failure partway through leaves no membership, no role change, no decision.

        The email is sent last for exactly this reason: everything that can fail and roll
        back happens before anything leaves the building.
        """
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)

        # Occupy the membership_id the approval is about to mint, so the INSERT collides.
        with psycopg.connect("postgresql://postgres:postgres@127.0.0.1:54322/postgres") as admin:
            next_seq = admin.execute("SELECT last_value + 1 FROM membership_id_seq").fetchone()[0]
            squatter = sign_up()
            admin.execute(
                "INSERT INTO member (user_id, membership_id, join_date, term_expiry)"
                " VALUES (%s, %s, current_date, current_date + 365)",
                (
                    squatter.user_id,
                    f"UT-{datetime.date.today().year:04d}-{next_seq:05d}",
                ),
            )
            admin.commit()

        response = await app_client.post(
            f"/exec/applications/{application_id}/approve", headers=_idem(reviewer)
        )
        assert response.status_code >= 400

        state = db.execute(
            "SELECT a.status::text, u.roles::text[],"
            "       (SELECT count(*) FROM member WHERE user_id = %s)"
            "  FROM membership_application a JOIN users u ON u.id = a.user_id WHERE a.id = %s",
            (applicant.user_id, application_id),
        ).fetchone()
        assert state == ("pending", ["applicant"], 0)


class TestBatchApprove:
    async def test_batch_approves_many(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        reviewer = sign_up(["exec"])
        applicants = [sign_up() for _ in range(3)]
        ids = [
            await apply_and_get_id(app_client, applicant, reviewer, settings)
            for applicant in applicants
        ]
        response = await app_client.post(
            "/exec/applications/approve",
            headers=_idem(reviewer),
            json={"application_ids": ids},
        )
        assert response.status_code == 200, response.text
        results = response.json()["results"]
        assert all(r["ok"] for r in results)
        assert len({r["membership_id"] for r in results}) == 3

    async def test_one_bad_row_does_not_roll_back_the_rest(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        reviewer = sign_up(["exec"])
        good_a, good_b, already = sign_up(), sign_up(), sign_up()
        ids = [
            await apply_and_get_id(app_client, applicant, reviewer, settings)
            for applicant in (good_a, already, good_b)
        ]
        # Decide the middle one first, so the batch meets a row it cannot approve.
        await app_client.post(f"/exec/applications/{ids[1]}/approve", headers=_idem(reviewer))

        response = await app_client.post(
            "/exec/applications/approve",
            headers=_idem(reviewer),
            json={"application_ids": ids},
        )
        results = {r["application_id"]: r for r in response.json()["results"]}
        assert results[ids[0]]["ok"] is True
        assert results[ids[2]]["ok"] is True
        assert results[ids[1]]["ok"] is False
        assert "already approved" in results[ids[1]]["error"]

        approved = db.execute(
            "SELECT count(*) FROM member WHERE user_id = ANY(%s)",
            ([good_a.user_id, good_b.user_id, already.user_id],),
        ).fetchone()[0]
        assert approved == 3


class TestReject:
    async def test_reject_records_the_reason_and_keeps_the_applicant_role(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)

        response = await app_client.post(
            f"/exec/applications/{application_id}/reject",
            headers=_idem(reviewer),
            json={"reason": "Not a student at a partner university"},
        )
        assert response.status_code == 200, response.text

        row = db.execute(
            "SELECT a.status::text, a.review_note, u.roles::text[]"
            "  FROM membership_application a JOIN users u ON u.id = a.user_id WHERE a.id = %s",
            (application_id,),
        ).fetchone()
        # F-APP-06: the role stays `applicant`; the account is purged 14 days later.
        assert row == ("rejected", "Not a student at a partner university", ["applicant"])

    async def test_a_rejection_needs_a_reason(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        response = await app_client.post(
            f"/exec/applications/{application_id}/reject",
            headers=_idem(reviewer),
            json={"reason": ""},
        )
        assert response.status_code == 422

    async def test_the_applicant_sees_the_reason_on_their_status_page(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        await app_client.post(
            f"/exec/applications/{application_id}/reject",
            headers=_idem(reviewer),
            json={"reason": "Applications are open to students only"},
        )
        status_page = (await app_client.get("/applications/me", headers=applicant.headers)).json()
        assert status_page["status"] == "rejected"
        assert status_page["reason"] == "Applications are open to students only"

    async def test_rejection_email_carries_the_reason(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        await app_client.post(
            f"/exec/applications/{application_id}/reject",
            headers=_idem(reviewer),
            json={"reason": "Duplicate submission"},
        )
        sent = app_client.fastapi.state.email_sender.sent  # type: ignore[attr-defined]
        assert sent[-1].to == applicant.email
        assert "Duplicate submission" in sent[-1].body


class TestTombstone:
    async def test_rejection_writes_a_tombstone_with_no_pii(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        application_id = await apply_and_get_id(app_client, applicant, reviewer, settings)
        await app_client.post(
            f"/exec/applications/{application_id}/reject",
            headers=_idem(reviewer),
            json={"reason": "Not eligible"},
        )

        digest = email_hash(applicant.email, settings.application_history_salt)
        row = db.execute(
            "SELECT decision::text, reason, decided_by FROM application_history"
            " WHERE email_hash = %s",
            (digest,),
        ).fetchone()
        assert row == ("rejected", "Not eligible", reviewer.user_id)

        # F-PRV-11: the hash is the only identifier. No address, no name, anywhere.
        columns = {
            r[0]
            for r in db.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'application_history'"
            ).fetchall()
        }
        assert "email" not in columns
        assert "name_en" not in columns
        assert applicant.email not in str(row)

    async def test_a_reapplying_email_shows_the_warning_and_is_still_approvable(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        """F-APP-08: a warning, not a block. The exec may approve anyway.

        Simulates the purge having run: the rejected account is gone, the tombstone is
        not, and the same address signs up again from scratch.
        """
        rejected, reviewer = sign_up(), sign_up(["exec"])
        original_email = rejected.email
        application_id = await apply_and_get_id(app_client, rejected, reviewer, settings)
        await app_client.post(
            f"/exec/applications/{application_id}/reject",
            headers=_idem(reviewer),
            json={"reason": "Not eligible at the time"},
        )

        # The purge frees the address; the tombstone survives (F-AUTH-13, F-AUTH-14).
        with psycopg.connect("postgresql://postgres:postgres@127.0.0.1:54322/postgres") as admin:
            admin.execute("DELETE FROM auth.users WHERE id = %s", (rejected.user_id,))
            admin.execute("DELETE FROM public.users WHERE id = %s", (rejected.user_id,))
            admin.commit()

        returning = sign_up()
        with psycopg.connect("postgresql://postgres:postgres@127.0.0.1:54322/postgres") as admin:
            admin.execute(
                "UPDATE users SET email = %s WHERE id = %s", (original_email, returning.user_id)
            )
            admin.commit()

        await app_client.post("/applications", headers=_idem(returning), json=form(settings))
        row = next(
            r
            for r in (await app_client.get("/exec/applications", headers=reviewer.headers)).json()
            if r["user_id"] == str(returning.user_id)
        )
        assert row["prior_rejection"] is not None
        assert row["prior_rejection"]["reason"] == "Not eligible at the time"

        # Not a block: the exec approves anyway.
        approved = await app_client.post(
            f"/exec/applications/{row['id']}/approve", headers=_idem(reviewer)
        )
        assert approved.status_code == 200

    async def test_an_applicant_with_no_history_carries_no_warning(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        applicant, reviewer = sign_up(), sign_up(["exec"])
        await apply_and_get_id(app_client, applicant, reviewer, settings)
        row = next(
            r
            for r in (await app_client.get("/exec/applications", headers=reviewer.headers)).json()
            if r["user_id"] == str(applicant.user_id)
        )
        assert row["prior_rejection"] is None

    async def test_the_tombstone_cannot_be_deleted_by_the_app_role(
        self, as_app: psycopg.Connection
    ) -> None:
        # It exists to outlive a purged account (F-PRV-11). A row a request handler can
        # delete is not a tombstone.
        try:
            with pytest.raises(psycopg.errors.Error):
                as_app.execute("DELETE FROM application_history")
        finally:
            # The failed statement poisons the transaction; the fixture's RESET ROLE
            # would fail too and mask this test's own result.
            as_app.rollback()
