"""Payment instructions per currency (`F-PAY-04`, §10).

Shaped like `tests/test_points_config.py`, because the table is shaped like `point_value`
and for the same reason: two independent facts about two banking systems.

The instructions are global config and the test database is never reset between runs, so
every test here restores what it changed. A test that leaves THB configured would quietly
change what a later run of an unrelated file sees.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg
import pytest

from tests.test_events import ADMIN_DSN, idem


def _seed_cad_only() -> None:
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute("DELETE FROM payment_instruction")
        admin.execute(
            "INSERT INTO payment_instruction (currency, body)"
            " VALUES ('CAD', 'Interac e-Transfer to treasurer@uttsa.example')"
        )
        admin.commit()


@pytest.fixture(autouse=True)
def instructions_configured() -> Any:
    """Start from the migration's seeded state: CAD configured, THB not, and no published
    event accepting THB.

    That last clause is a precondition, not a convenience — the same one
    `tests/test_points_config.py::cad_only` establishes, for the same reason.
    `clear_payment_instruction` refuses while *any* published event accepts the currency,
    deliberately, because the check is about the state of the system rather than the state
    of one test. Earlier tests in the suite leave published THB events behind. Closing them
    is how a test sets up the situation it means to exercise; scoping the guard per-test
    would remove the protection it exists to give.
    """
    _seed_cad_only()
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "UPDATE event SET status = 'closed'"
            " WHERE status = 'published' AND 'THB' = ANY(accepted_currencies)"
        )
        admin.commit()
    yield
    _seed_cad_only()


class TestWhoMaySetThem:
    async def test_an_admin_sets_them(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        admin = sign_up(["admin"])
        response = await app_client.put(
            "/admin/payment-instructions/THB",
            json={"body": "PromptPay 000-000-0000"},
            headers=idem(admin),
        )
        assert response.status_code == 200, response.text
        assert response.json()["currency"] == "THB"
        assert response.json()["updated_by"] == str(admin.user_id)

    async def test_an_exec_may_not(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        # §10 gives this to Admin alone. It is the account the money lands in; an exec who
        # could edit it could redirect payment for an event they created.
        organizer = sign_up(["exec"])
        response = await app_client.put(
            "/admin/payment-instructions/CAD",
            json={"body": "send it to me instead"},
            headers=idem(organizer),
        )
        assert response.status_code == 403

    async def test_a_finance_officer_may_not(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        officer = sign_up(["finance_officer"])
        response = await app_client.put(
            "/admin/payment-instructions/CAD",
            json={"body": "x"},
            headers=idem(officer),
        )
        assert response.status_code == 403

    async def test_a_member_may_not_even_read_them_here(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A member sees the instructions on their own order, not through the admin surface.
        member = sign_up(["member"])
        response = await app_client.get("/admin/payment-instructions", headers=member.headers)
        assert response.status_code == 403

    async def test_an_unauthenticated_caller_gets_401(self, app_client: httpx.AsyncClient) -> None:
        assert (await app_client.get("/admin/payment-instructions")).status_code == 401


class TestOneRowPerCurrency:
    async def test_cad_is_seeded_and_thb_is_not(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THB's absence is a real state — "nobody has set up Thai banking yet".
        admin = sign_up(["admin"])
        listed = await app_client.get("/admin/payment-instructions", headers=admin.headers)
        assert [row["currency"] for row in listed.json()] == ["CAD"]

    async def test_setting_one_currency_leaves_the_other_alone(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Nothing reads both rows and nothing derives one from the other (§6.2).
        admin = sign_up(["admin"])
        before = (
            await app_client.get("/admin/payment-instructions", headers=admin.headers)
        ).json()[0]["body"]

        await app_client.put(
            "/admin/payment-instructions/THB",
            json={"body": "PromptPay 111"},
            headers=idem(admin),
        )
        after = {
            row["currency"]: row["body"]
            for row in (
                await app_client.get("/admin/payment-instructions", headers=admin.headers)
            ).json()
        }
        assert after["CAD"] == before
        assert after["THB"] == "PromptPay 111"

    async def test_setting_twice_updates_rather_than_duplicating(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        for body in ("first", "second"):
            assert (
                await app_client.put(
                    "/admin/payment-instructions/THB",
                    json={"body": body},
                    headers=idem(admin),
                )
            ).status_code == 200

        rows = (await app_client.get("/admin/payment-instructions", headers=admin.headers)).json()
        thb = [r for r in rows if r["currency"] == "THB"]
        assert len(thb) == 1
        assert thb[0]["body"] == "second"

    async def test_there_is_no_bulk_endpoint(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A call carrying several currencies invites deriving one from another.
        admin = sign_up(["admin"])
        response = await app_client.put(
            "/admin/payment-instructions",
            json={"CAD": "a", "THB": "b"},
            headers=idem(admin),
        )
        assert response.status_code in (404, 405)

    async def test_a_blank_body_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A blank instruction renders as "no payment needed".
        admin = sign_up(["admin"])
        response = await app_client.put(
            "/admin/payment-instructions/THB", json={"body": "   "}, headers=idem(admin)
        )
        assert response.status_code == 400

    async def test_an_unknown_currency_is_not_a_currency(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        response = await app_client.put(
            "/admin/payment-instructions/USD", json={"body": "x"}, headers=idem(admin)
        )
        assert response.status_code == 422


class TestClearingThem:
    async def test_clearing_an_unused_currency_works(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/payment-instructions/THB", json={"body": "x"}, headers=idem(admin)
        )
        response = await app_client.delete("/admin/payment-instructions/THB", headers=idem(admin))
        assert response.status_code == 204

    async def test_clearing_is_refused_while_a_published_event_accepts_it(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Without this an admin could clear the instructions after publish and leave a
        # member holding a reference code with no account to send it to.
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/payment-instructions/THB", json={"body": "x"}, headers=idem(admin)
        )
        with psycopg.connect(ADMIN_DSN) as db:
            db.execute(
                "INSERT INTO event (id, title_en, starts_at, ends_at, capacity,"
                "                   accepted_currencies, status)"
                " VALUES (%s, 'THB Event', now() + interval '7d', now() + interval '7d 2h',"
                "         10, '{THB}'::currency[], 'published')",
                (uuid.uuid4(),),
            )
            db.commit()

        response = await app_client.delete("/admin/payment-instructions/THB", headers=idem(admin))
        assert response.status_code == 409
        assert "THB" in response.json()["detail"]

    async def test_clearing_an_unset_currency_is_404(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        response = await app_client.delete("/admin/payment-instructions/THB", headers=idem(admin))
        assert response.status_code == 404


class TestAuditing:
    async def test_setting_is_audited_with_both_sides_labelled(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # An unlabelled body in a trail spanning two currencies records nothing (§6.2).
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/payment-instructions/CAD",
            json={"body": "new Interac address"},
            headers=idem(admin),
        )
        row = db.execute(
            "SELECT before, after FROM audit_log"
            " WHERE action = 'payment_instructions.set' AND actor_id = %s",
            (admin.user_id,),
        ).fetchone()
        assert row is not None
        before, after = row
        assert before["currency"] == "CAD"
        assert after["currency"] == "CAD"
        assert after["body"] == "new Interac address"

    async def test_clearing_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/payment-instructions/THB", json={"body": "gone soon"}, headers=idem(admin)
        )
        await app_client.delete("/admin/payment-instructions/THB", headers=idem(admin))
        row = db.execute(
            "SELECT before FROM audit_log"
            " WHERE action = 'payment_instructions.cleared' AND actor_id = %s",
            (admin.user_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == {"currency": "THB", "body": "gone soon"}
