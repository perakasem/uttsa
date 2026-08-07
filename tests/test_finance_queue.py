"""The finance verification queue (`F-PAY-05`, `F-PAY-06`, `F-PAY-11`, `F-AUD-01..03`).

Most of the chunk 5 gate lives here. Two properties carry the weight:

*Finance is not Exec.* An exec who approves memberships must not be able to confirm money
or open a member's bank screenshot. `has_any([exec], [finance_officer])` is False, and the
role matrix below is what proves the routes agree with it.

*The queue sorts by event start, not submission time.* The event tomorrow outranks the
order submitted first, and the two orderings only diverge when it matters.
"""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
import pytest

from tests.test_checkout import bookable_event, buyer_with, order, upload_proof
from tests.test_events import ADMIN_DSN, idem


async def pending_order(
    app_client: httpx.AsyncClient,
    sign_up: Any,
    *,
    price: int = 2000,
    starts_in_days: int = 30,
    guests: list[dict[str, Any]] | None = None,
    currencies: list[str] | None = None,
    currency: str = "CAD",
) -> tuple[Any, str, str]:
    """A buyer and an order sitting in `pending_verification` with a real proof uploaded."""
    _, event_id, tier_id = await bookable_event(
        app_client,
        sign_up,
        price=price,
        starts_in_days=starts_in_days,
        currencies=currencies or [currency],
    )
    member = buyer_with(sign_up)
    created = await order(
        app_client,
        member,
        event_id,
        tier_id,
        currency=currency,
        guests=guests or [],
        # F-PRV-05: naming a guest requires affirming you have their permission. Bearer
        # tickets ask nothing of anyone, so this is simply ignored for them.
        permission_affirmed=True,
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]
    response = await upload_proof(app_client, member, order_id)
    assert response.status_code == 200, response.text
    return member, order_id, event_id


def status_of(order_id: str) -> str:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            'SELECT status::text FROM "order" WHERE id = %s', (order_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


class TestOnlyFinanceMayWorkTheQueue:
    """The gate line: an Exec without the finance role gets 403 and cannot read a proof."""

    @pytest.mark.parametrize(
        "path",
        [
            "/finance/verifications",
            "/finance/verifications/{order_id}/proof",
        ],
    )
    async def test_an_exec_cannot_read(
        self, app_client: httpx.AsyncClient, sign_up: Any, path: str
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        organizer = sign_up(["exec"])
        response = await app_client.get(path.format(order_id=order_id), headers=organizer.headers)
        assert response.status_code == 403, response.text

    @pytest.mark.parametrize("action", ["confirm", "reject", "request-proof"])
    async def test_an_exec_cannot_decide(
        self, app_client: httpx.AsyncClient, sign_up: Any, action: str
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        organizer = sign_up(["exec"])
        response = await app_client.post(
            f"/finance/verifications/{order_id}/{action}",
            json={"reason": "no"},
            headers=idem(organizer),
        )
        assert response.status_code == 403, response.text
        assert status_of(order_id) == "pending_verification", "and nothing moved"

    @pytest.mark.parametrize("role", ["finance_officer", "admin"])
    async def test_finance_and_admin_may(
        self, app_client: httpx.AsyncClient, sign_up: Any, role: str
    ) -> None:
        # Admin is named explicitly in the dependency: it does not inherit finance.
        await pending_order(app_client, sign_up)
        officer = sign_up([role])
        response = await app_client.get("/finance/verifications", headers=officer.headers)
        assert response.status_code == 200, response.text

    async def test_a_member_cannot_reach_the_queue(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, _, _ = await pending_order(app_client, sign_up)
        response = await app_client.get("/finance/verifications", headers=member.headers)
        assert response.status_code == 403

    async def test_an_anonymous_caller_gets_401(self, app_client: httpx.AsyncClient) -> None:
        response = await app_client.get("/finance/verifications")
        assert response.status_code == 401


class TestTheQueueSortsByEventStart:
    async def test_the_sooner_event_outranks_the_earlier_submission(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        """The gate line. Submitted first, but for an event a month out — it goes second.

        The two orderings are deliberately opposed here: sorting by submission time would
        put `far` first, which is exactly the failure this requirement names.
        """
        _, far_order, far_event = await pending_order(app_client, sign_up, starts_in_days=30)
        _, near_order, near_event = await pending_order(app_client, sign_up, starts_in_days=1)

        officer = sign_up(["finance_officer"])
        rows = (await app_client.get("/finance/verifications", headers=officer.headers)).json()
        positions = {row["order_id"]: index for index, row in enumerate(rows)}
        assert positions[near_order] < positions[far_order]

        submitted = [
            row["submitted_at"] for row in rows if row["order_id"] in (near_order, far_order)
        ]
        assert submitted[0] > submitted[1], "and it is not merely submission order reversed"

    async def test_every_row_carries_what_the_officer_needs(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-PAY-06 names them: the screenshot, expected amount, currency, reference code,
        # buyer, holders, event.
        member, order_id, event_id = await pending_order(
            app_client,
            sign_up,
            price=2500,
            guests=[{"email": "guest@example.com", "name": "Guest"}],
        )
        officer = sign_up(["finance_officer"])
        rows = (await app_client.get("/finance/verifications", headers=officer.headers)).json()
        row = next(r for r in rows if r["order_id"] == order_id)

        assert row["reference_code"].startswith("UT-")
        assert row["buyer_email"] == member.email
        assert row["event_id"] == event_id
        assert row["amount_due"] == {"minor": 5000, "currency": "CAD"}
        assert row["ticket_count"] == 2
        assert row["has_proof"] is True
        assert len(row["holders"]) == 2

    async def test_an_order_with_several_tickets_appears_once(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The LATERAL join exists for this: a plain join through ticket would multiply the
        # row by its ticket count and the officer would confirm the same order three times.
        _, order_id, _ = await pending_order(app_client, sign_up, guests=[{}, {}])
        officer = sign_up(["finance_officer"])
        rows = (await app_client.get("/finance/verifications", headers=officer.headers)).json()
        assert [r["order_id"] for r in rows].count(order_id) == 1

    async def test_only_pending_verification_appears(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        unpaid = (await order(app_client, member, event_id, tier_id)).json()["id"]

        officer = sign_up(["finance_officer"])
        rows = (await app_client.get("/finance/verifications", headers=officer.headers)).json()
        assert unpaid not in [r["order_id"] for r in rows]


class TestTheFilters:
    async def test_by_event(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        _, mine, event_id = await pending_order(app_client, sign_up)
        _, other, _ = await pending_order(app_client, sign_up)

        officer = sign_up(["finance_officer"])
        rows = (
            await app_client.get(
                "/finance/verifications",
                params={"event_id": event_id},
                headers=officer.headers,
            )
        ).json()
        ids = [r["order_id"] for r in rows]
        assert mine in ids
        assert other not in ids

    async def test_by_currency(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        _, cad_order, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        rows = (
            await app_client.get(
                "/finance/verifications",
                params={"currency": "THB"},
                headers=officer.headers,
            )
        ).json()
        assert cad_order not in [r["order_id"] for r in rows]

    async def test_by_urgency(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        # F-PAY-09: an order for an event within 48h is flagged urgent at checkout.
        _, soon, _ = await pending_order(app_client, sign_up, starts_in_days=1)
        _, later, _ = await pending_order(app_client, sign_up, starts_in_days=30)

        officer = sign_up(["finance_officer"])
        rows = (
            await app_client.get(
                "/finance/verifications", params={"urgent": "true"}, headers=officer.headers
            )
        ).json()
        ids = [r["order_id"] for r in rows]
        assert soon in ids
        assert later not in ids

    async def test_by_age(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        _, fresh, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        rows = (
            await app_client.get(
                "/finance/verifications",
                params={"min_age_hours": 24},
                headers=officer.headers,
            )
        ).json()
        assert fresh not in [r["order_id"] for r in rows]


class TestTheProofImage:
    async def test_an_officer_gets_a_short_lived_signed_url(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        response = await app_client.get(
            f"/finance/verifications/{order_id}/proof", headers=officer.headers
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["expires_in"] <= 60, "F-PAY-11 caps the TTL at 60 seconds"
        assert "token=" in body["url"]

        async with httpx.AsyncClient(timeout=15.0) as raw:
            assert (await raw.get(body["url"])).status_code == 200
            # The same path without its token reads nothing: the bucket is private and
            # carries no policy at all.
            assert (await raw.get(body["url"].split("?")[0])).status_code >= 400

    async def test_viewing_a_proof_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # §10 lists it as a sensitive action. A read of a member's bank screenshot that
        # leaves no trace is a read nobody can be asked about.
        _, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await app_client.get(f"/finance/verifications/{order_id}/proof", headers=officer.headers)
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT actor_id, source FROM audit_log"
                " WHERE action = 'payment_proof.viewed' AND entity_id = %s",
                (order_id,),
            ).fetchone()
        assert row is not None, "viewing a proof must be audited"
        assert row[0] == officer.user_id
        assert row[1] == "portal"

    async def test_an_order_with_no_proof_is_404_not_a_broken_url(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        officer = sign_up(["finance_officer"])
        response = await app_client.get(
            f"/finance/verifications/{order_id}/proof", headers=officer.headers
        )
        assert response.status_code == 404


class TestConfirming:
    async def test_it_issues_tickets_and_emails_every_holder(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await pending_order(
            app_client, sign_up, guests=[{"email": "guest@example.com", "name": "Guest"}]
        )
        officer = sign_up(["finance_officer"])
        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        before = len(sender.sent)

        response = await app_client.post(
            f"/finance/verifications/{order_id}/confirm",
            json={"bank_reference": "TD-4471"},
            headers=idem(officer),
        )
        assert response.status_code == 200, response.text
        assert response.json()["tickets_issued"] == 2
        assert status_of(order_id) == "payment_confirmed"

        recipients = [m.to for m in sender.sent[before:]]
        assert "guest@example.com" in recipients, "F-TKT-01: each holder is emailed directly"
        assert member.email in recipients

    async def test_the_bank_reference_lands_on_the_decision(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await app_client.post(
            f"/finance/verifications/{order_id}/confirm",
            json={"bank_reference": "TD-4471"},
            headers=idem(officer),
        )
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT officer_id, bank_reference FROM payment_verification WHERE order_id = %s",
                (order_id,),
            ).fetchone()
        assert row == (officer.user_id, "TD-4471")

    async def test_a_bearer_ticket_gets_no_email_of_its_own(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-GST-14: a bearer pass is shown from the buyer's portal. Addressing it to the
        # buyer as a second message would be inventing a holder the order does not have.
        member, order_id, _ = await pending_order(app_client, sign_up, guests=[{}, {}])
        officer = sign_up(["finance_officer"])
        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        before = len(sender.sent)

        await app_client.post(
            f"/finance/verifications/{order_id}/confirm", json={}, headers=idem(officer)
        )
        sent = sender.sent[before:]
        # Three tickets: the buyer's own plus two bearers. One holder mail, one receipt.
        assert len(sent) == 2
        assert [m.to for m in sent].count(member.email) == 2

    async def test_confirming_twice_is_a_409(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        first = await app_client.post(
            f"/finance/verifications/{order_id}/confirm", json={}, headers=idem(officer)
        )
        second = await app_client.post(
            f"/finance/verifications/{order_id}/confirm", json={}, headers=idem(officer)
        )
        assert first.status_code == 200
        assert second.status_code == 409, "already decided is not a malformed request"

    async def test_points_are_deducted_exactly_once(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The gate line, through the route this time rather than the service function.
        _, event_id, tier_id = await bookable_event(
            app_client, sign_up, price=4000, starts_in_days=30
        )
        member = buyer_with(sign_up, points=2000)
        order_id = (await order(app_client, member, event_id, tier_id, points=2000)).json()["id"]
        await upload_proof(app_client, member, order_id)

        officer = sign_up(["finance_officer"])
        for _ in range(2):
            await app_client.post(
                f"/finance/verifications/{order_id}/confirm", json={}, headers=idem(officer)
            )

        with psycopg.connect(ADMIN_DSN) as admin:
            ledger = admin.execute(
                "SELECT count(*), coalesce(sum(amount), 0) FROM points_transaction"
                " WHERE order_id = %s",
                (order_id,),
            ).fetchone()
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
        assert ledger == (1, -2000)
        assert balance is not None and balance[0] == 0

    async def test_the_confirmation_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await app_client.post(
            f"/finance/verifications/{order_id}/confirm",
            json={"bank_reference": "TD-1"},
            headers=idem(officer),
        )
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT actor_id, before, after, source FROM audit_log"
                " WHERE action = 'order.payment_confirmed' AND entity_id = %s",
                (order_id,),
            ).fetchone()
        assert row is not None
        # F-AUD-02: actor, before, after, source — all four, on every sensitive action.
        assert row[0] == officer.user_id
        assert row[1]["status"] == "pending_verification"
        assert row[2]["status"] == "payment_confirmed"
        assert row[3] == "portal"


class TestRejecting:
    async def test_it_releases_the_seats_and_tells_the_buyer(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        before = len(sender.sent)

        response = await app_client.post(
            f"/finance/verifications/{order_id}/reject",
            json={"reason": "No transfer found for this reference."},
            headers=idem(officer),
        )
        assert response.status_code == 200, response.text
        assert response.json()["seats_released"] == 1
        assert status_of(order_id) == "rejected"
        assert [m.to for m in sender.sent[before:]] == [member.email]

    async def test_a_blank_reason_is_refused_by_the_wire_format(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # 422 rather than 400: the field has a min_length, so there is nothing to validate.
        _, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        response = await app_client.post(
            f"/finance/verifications/{order_id}/reject",
            json={"reason": ""},
            headers=idem(officer),
        )
        assert response.status_code == 422
        assert status_of(order_id) == "pending_verification"

    async def test_rejecting_promotes_the_waitlist_head(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        """The gate line. A seat freed that nobody is told about is the failure mode."""
        organizer, event_id, tier_id = await bookable_event(
            app_client, sign_up, capacity=1, starts_in_days=30, waitlist_enabled=True
        )
        buyer = buyer_with(sign_up)
        order_id = (await order(app_client, buyer, event_id, tier_id)).json()["id"]
        await upload_proof(app_client, buyer, order_id)

        # The seat is taken, so the next member queues rather than registering.
        waiter = buyer_with(sign_up)
        joined = await app_client.post(
            f"/events/{event_id}/waitlist", json={}, headers=idem(waiter)
        )
        assert joined.status_code == 201, joined.text

        officer = sign_up(["finance_officer"])
        await app_client.post(
            f"/finance/verifications/{order_id}/reject",
            json={"reason": "nothing arrived"},
            headers=idem(officer),
        )

        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT status::text FROM waitlist_entry WHERE event_id = %s AND member_id = %s",
                (event_id, waiter.user_id),
            ).fetchone()
        assert row is not None and row[0] == "offered", "the freed seat was offered on"


class TestRequestingBetterProof:
    async def test_it_changes_nothing_and_says_so(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        before = len(sender.sent)

        response = await app_client.post(
            f"/finance/verifications/{order_id}/request-proof",
            json={"reason": "The amount is cut off."},
            headers=idem(officer),
        )
        assert response.status_code == 200, response.text
        assert status_of(order_id) == "pending_verification"

        sent = sender.sent[before:]
        assert [m.to for m in sent] == [member.email]
        assert "still held" in sent[0].body

    async def test_the_member_can_then_upload_again(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await app_client.post(
            f"/finance/verifications/{order_id}/request-proof",
            json={"reason": "too blurry"},
            headers=idem(officer),
        )
        again = await upload_proof(app_client, member, order_id, filename="better.png")
        assert again.status_code == 200, again.text

        officer_rows = (
            await app_client.get("/finance/verifications", headers=officer.headers)
        ).json()
        row = next(r for r in officer_rows if r["order_id"] == order_id)
        assert row["has_proof"] is True


class TestBatchConfirm:
    async def test_it_confirms_every_order_in_the_batch(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        ids = [(await pending_order(app_client, sign_up))[1] for _ in range(3)]
        officer = sign_up(["finance_officer"])
        response = await app_client.post(
            "/finance/verifications/confirm",
            json={"order_ids": ids, "bank_reference": "STMT-2026-08"},
            headers=idem(officer),
        )
        assert response.status_code == 200, response.text
        assert all(r["ok"] for r in response.json()["results"])
        assert all(status_of(order_id) == "payment_confirmed" for order_id in ids)

    async def test_one_bad_order_does_not_roll_back_the_rest(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        """Each order gets its own savepoint.

        Otherwise one already-decided row in a batch of twenty takes the other nineteen
        with it, and the officer has no way to tell which of their clicks took effect.
        """
        good = [(await pending_order(app_client, sign_up))[1] for _ in range(2)]
        _, already, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await app_client.post(
            f"/finance/verifications/{already}/confirm", json={}, headers=idem(officer)
        )

        response = await app_client.post(
            "/finance/verifications/confirm",
            json={"order_ids": [good[0], already, good[1]]},
            headers=idem(officer),
        )
        results = {r["order_id"]: r for r in response.json()["results"]}
        assert results[good[0]]["ok"] is True
        assert results[good[1]]["ok"] is True
        assert results[already]["ok"] is False
        assert results[already]["error"]
        assert all(status_of(order_id) == "payment_confirmed" for order_id in good)

    async def test_nobody_is_emailed_about_an_order_that_rolled_back(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, already, _ = await pending_order(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await app_client.post(
            f"/finance/verifications/{already}/confirm", json={}, headers=idem(officer)
        )

        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        before = len(sender.sent)
        await app_client.post(
            "/finance/verifications/confirm",
            json={"order_ids": [already]},
            headers=idem(officer),
        )
        assert sender.sent[before:] == [], "no tickets were issued, so nobody is told they were"

    async def test_an_exec_cannot_batch_confirm(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, order_id, _ = await pending_order(app_client, sign_up)
        organizer = sign_up(["exec"])
        response = await app_client.post(
            "/finance/verifications/confirm",
            json={"order_ids": [order_id]},
            headers=idem(organizer),
        )
        assert response.status_code == 403
        assert status_of(order_id) == "pending_verification"
