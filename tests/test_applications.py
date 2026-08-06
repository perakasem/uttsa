"""Application submission (F-APP-01, F-APP-02, F-APP-02a, F-APP-03, F-PRV-02).

The load-bearing item is F-APP-03: a duplicate application is refused by a unique index,
not by a Python `SELECT` first. Two of these tests exist purely to prove the check is where
it claims to be — one reads the constraint name out of the failure, one races two requests.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from api.config import Settings
from api.middleware.idempotency import IDEMPOTENCY_HEADER


def _idem(user: Any) -> dict[str, str]:
    return {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}


def form(settings: Settings, **overrides: Any) -> dict[str, Any]:
    body = {
        "name_en": "Somchai Jaidee",
        "preferred_name": "Som",
        "university": "UofT",
        "program": "Computer Science",
        "year": 2,
        "consent_version": settings.consent_version,
    }
    body.update(overrides)
    return body


async def submit(
    app_client: httpx.AsyncClient, user: Any, settings: Settings, **overrides: Any
) -> httpx.Response:
    return await app_client.post(
        "/applications", headers=_idem(user), json=form(settings, **overrides)
    )


class TestSubmit:
    async def test_prospect_submits_and_becomes_an_applicant(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up()
        response = await submit(app_client, user, settings)
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "pending"

        roles = db.execute("SELECT roles::text[] FROM users WHERE id = %s", (user.user_id,))
        assert roles.fetchone()[0] == ["applicant"]

    async def test_the_email_comes_from_the_account_not_the_payload(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        # Naming an address in the body is a 422, not a silently ignored field: the whole
        # anti-impersonation property rests on the email being the account's.
        user = sign_up()
        response = await submit(app_client, user, settings, email="victim@example.com")
        assert response.status_code == 422

        assert (await submit(app_client, user, settings)).status_code == 201
        stored = db.execute(
            "SELECT email FROM membership_application WHERE user_id = %s", (user.user_id,)
        ).fetchone()[0]
        assert stored == user.email

    @pytest.mark.parametrize("field", ["status", "reviewer_id", "roles", "decided_at"])
    async def test_privileged_fields_cannot_be_named_in_the_body(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings, field: str
    ) -> None:
        # F-AUTH-03: role escalation via request body is impossible.
        user = sign_up()
        response = await submit(app_client, user, settings, **{field: "approved"})
        assert response.status_code == 422

    async def test_submission_is_audited(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        user = sign_up()
        await submit(app_client, user, settings)
        row = db.execute(
            "SELECT action, entity_type FROM audit_log WHERE actor_id = %s", (user.user_id,)
        ).fetchone()
        assert row == ("application.submitted", "membership_application")

    async def test_confirmation_email_fires(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        user = sign_up()
        await submit(app_client, user, settings)
        sent = app_client.fastapi.state.email_sender.sent  # type: ignore[attr-defined]
        assert sent[-1].to == user.email
        assert "received" in sent[-1].subject.lower()

    async def test_optional_fields_stay_optional(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        # F-PRV-03: phone, Thai name and "how you heard about us" are optional and must
        # remain so. A form that will not submit without them is a privacy regression.
        user = sign_up()
        assert (await submit(app_client, user, settings)).status_code == 201


class TestConsent:
    async def test_a_stale_consent_version_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        # F-PRV-02: changing the notice does not retroactively re-consent anyone, and it
        # must not silently record consent to a version the applicant never saw.
        user = sign_up()
        response = await submit(app_client, user, settings, consent_version="1970-01-01")
        assert response.status_code == 409
        assert settings.consent_version in response.json()["detail"]

    async def test_marketing_consent_is_separate_and_separately_stamped(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        joiner, marketer = sign_up(), sign_up()
        await submit(app_client, joiner, settings)
        await submit(app_client, marketer, settings, marketing_opt_in=True)

        rows = dict(
            db.execute(
                "SELECT user_id, (marketing_opt_in, marketing_consent_at IS NOT NULL)::text"
                "  FROM membership_application WHERE user_id = ANY(%s)",
                ([joiner.user_id, marketer.user_id],),
            ).fetchall()
        )
        assert rows[joiner.user_id] == "(f,f)"
        assert rows[marketer.user_id] == "(t,t)"


class TestDuplicatesAreTheDatabasesJob:
    async def test_second_application_is_refused_by_the_unique_index(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        user = sign_up()
        assert (await submit(app_client, user, settings)).status_code == 201
        assert (await submit(app_client, user, settings)).status_code == 409

    async def test_the_constraint_exists_in_the_schema_not_in_python(
        self, db: psycopg.Connection
    ) -> None:
        # F-APP-03 says "DB unique constraint, not app logic". Assert the constraints are
        # really there — a route that merely returns 409 would pass the test above while
        # leaving the race wide open.
        names = {
            row[0]
            for row in db.execute(
                "SELECT conname FROM pg_constraint"
                " WHERE conrelid = 'membership_application'::regclass AND contype = 'u'"
            ).fetchall()
        }
        assert "membership_application_email_key" in names
        assert "membership_application_user_id_key" in names

    async def test_two_concurrent_submissions_yield_exactly_one_application(
        self,
        app_client: httpx.AsyncClient,
        sign_up: Any,
        settings: Settings,
        db: psycopg.Connection,
    ) -> None:
        # The case a pre-check cannot survive: both requests would see "no application"
        # and both would insert.
        user = sign_up()
        first, second = await asyncio.gather(
            submit(app_client, user, settings),
            submit(app_client, user, settings),
        )
        assert sorted([first.status_code, second.status_code]) == [201, 409]

        count = db.execute(
            "SELECT count(*) FROM membership_application WHERE user_id = %s", (user.user_id,)
        ).fetchone()[0]
        assert count == 1


class TestStatus:
    async def test_applicant_sees_pending(
        self, app_client: httpx.AsyncClient, sign_up: Any, settings: Settings
    ) -> None:
        user = sign_up()
        await submit(app_client, user, settings)
        response = await app_client.get("/applications/me", headers=user.headers)
        assert response.status_code == 200
        assert response.json()["status"] == "pending"
        assert response.json()["reason"] is None

    async def test_no_application_is_a_404_not_an_empty_record(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-APP-02: there is no draft. "Not submitted" is the absence of a row.
        user = sign_up()
        assert (await app_client.get("/applications/me", headers=user.headers)).status_code == 404

    async def test_abandoning_the_form_leaves_no_server_state(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        """F-APP-02: no server-side drafts, so signing back in lands on a fresh /apply.

        The account persists at `prospect`; nothing else does. There is no `draft` status
        to find, which is the property that makes the guard's `application_status === null`
        branch mean "go fill in the form".
        """
        user = sign_up()
        rows = db.execute(
            "SELECT count(*) FROM membership_application WHERE user_id = %s", (user.user_id,)
        ).fetchone()[0]
        assert rows == 0

        me = (await app_client.get("/me", headers=user.headers)).json()
        assert me["application_status"] is None
        assert me["role"] == "prospect"

        statuses = {
            row[0]
            for row in db.execute(
                "SELECT unnest(enum_range(NULL::application_status))::text"
            ).fetchall()
        }
        assert statuses == {"pending", "approved", "rejected"}
