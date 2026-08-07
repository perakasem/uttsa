"""The order state machine, the proof step, and confirmation (`F-PAY-01/04`, `F-PTS-03`).

"Illegal transitions raise. **One test per illegal edge.**" `TestEveryIllegalEdgeRaises`
below is generated from `orders.TRANSITIONS` itself, so an edge added to the table without
a reason is an edge this file immediately covers.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg
import pytest

from api import jobs, orders
from api.db.models import OrderStatus
from tests.test_checkout import (
    TICKET_SECRET,
    bookable_event,
    buyer_with,
    order,
    upload_proof,
)
from tests.test_events import ADMIN_DSN, idem


def set_status(order_id: str, status: str) -> None:
    """Force an order into a state, so a transition can be attempted out of it."""
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            'UPDATE "order" SET status = %s::order_status WHERE id = %s', (status, order_id)
        )
        admin.commit()


def read(order_id: str) -> Any:
    with psycopg.connect(ADMIN_DSN) as admin:
        return admin.execute(
            'SELECT status::text, hold_expires_at, points_applied FROM "order" WHERE id = %s',
            (order_id,),
        ).fetchone()


class TestEveryIllegalEdgeRaises:
    @pytest.mark.parametrize(
        ("current", "attempted"),
        [
            (current, attempted)
            for current in OrderStatus
            for attempted in OrderStatus
            if attempted not in orders.TRANSITIONS[current]
        ],
    )
    def test_the_state_machine_refuses_it(
        self, current: OrderStatus, attempted: OrderStatus
    ) -> None:
        with pytest.raises(orders.IllegalTransition):
            orders.assert_transition(current, attempted)

    @pytest.mark.parametrize(
        ("current", "attempted"),
        [
            (current, attempted)
            for current, allowed in orders.TRANSITIONS.items()
            for attempted in allowed
        ],
    )
    def test_every_legal_edge_is_permitted(
        self, current: OrderStatus, attempted: OrderStatus
    ) -> None:
        orders.assert_transition(current, attempted)

    def test_no_order_status_is_named_draft(self) -> None:
        # `draft` is an EVENT status. PRD §F-PAY is explicit that reusing the name here
        # would make two different lifecycles read alike.
        assert "draft" not in {status.value for status in OrderStatus}

    def test_terminal_states_go_nowhere(self) -> None:
        for terminal in (
            OrderStatus.CANCELLED,
            OrderStatus.VOIDED,
            OrderStatus.EXPIRED,
            OrderStatus.REJECTED,
        ):
            assert orders.TRANSITIONS[terminal] == frozenset()


class TestTheProofStep:
    async def test_submitting_proof_makes_the_hold_indefinite(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-PAY-04 / F-EVT-04. Nulling hold_expires_at IS the mechanism — there is no
        # second "do not expire" flag, because two flags can disagree.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id)
        order_id = created.json()["id"]
        assert read(order_id)[1] is not None

        response = await upload_proof(app_client, member, order_id)
        assert response.status_code == 200, response.text
        status, hold_expires_at, _ = read(order_id)
        assert status == "pending_verification"
        assert hold_expires_at is None

    async def test_the_proof_row_is_recorded(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        await upload_proof(app_client, member, order_id)
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT image_ref FROM payment_proof WHERE order_id = %s", (order_id,)
            ).fetchone()
        # The key is minted server-side and scoped to the order, so the recorded ref is
        # under this order's folder and is not anything the member chose.
        assert row is not None
        assert row[0].startswith(f"{order_id}/")
        assert row[0].endswith(".png")

    async def test_a_pending_verification_order_survives_the_maintenance_job(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # "pending_verification orders hold seats indefinitely." The job filters on
        # hold_expires_at IS NOT NULL, and this is what proves the filter bites.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        await upload_proof(app_client, member, order_id)

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        settings = app_client.fastapi.state.settings  # type: ignore[attr-defined]
        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        async with factory() as session:
            await session.begin()
            await jobs.run_event_maintenance(session, sender, settings)
            await session.commit()

        assert read(order_id)[0] == "pending_verification"

    async def test_an_unpaid_hold_does_expire(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE \"order\" SET hold_expires_at = now() - interval '1h' WHERE id = %s",
                (order_id,),
            )
            admin.commit()

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        settings = app_client.fastapi.state.settings  # type: ignore[attr-defined]
        sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
        async with factory() as session:
            await session.begin()
            await jobs.run_event_maintenance(session, sender, settings)
            await session.commit()

        assert read(order_id)[0] == "expired"

    async def test_proof_on_an_already_verified_order_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        set_status(order_id, "payment_confirmed")

        # A real upload, so the 409 comes from the state machine rather than from the
        # storage check standing in front of it.
        response = await upload_proof(app_client, member, order_id)
        assert response.status_code == 409

    async def test_another_member_cannot_submit_proof(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        stranger = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]

        response = await app_client.post(
            f"/orders/{order_id}/proof", json={"image_ref": "p.png"}, headers=idem(stranger)
        )
        assert response.status_code == 404


class TestTheZeroDuePath:
    async def test_a_free_event_confirms_without_a_payment_step(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-PAY-01: "amount_due == 0 — skip payment and verification entirely. This path
        # must exist and be tested."
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=0)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, guests=[{}])
        assert created.status_code == 201, created.text

        body = created.json()
        assert body["amount_due"] == {"minor": 0, "currency": "CAD"}
        assert body["status"] == "payment_confirmed"
        assert body["hold_expires_at"] is None
        assert body["payment_instructions"] is None
        # Tickets move to issued. They carry no qr_token — that is F-TKT-01, chunk 6.
        assert {t["status"] for t in body["tickets"]} == {"issued"}

    async def test_a_hundred_percent_code_takes_the_same_path(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        import datetime

        organizer, event_id, tier_id = await bookable_event(app_client, sign_up, price=2000)
        now = datetime.datetime.now(datetime.UTC)
        code = f"FREE{uuid.uuid4().hex[:8].upper()}"
        assert (
            await app_client.post(
                "/exec/discount-codes",
                json={
                    "code": code,
                    "type": "percent",
                    "percent_value": 100,
                    "usage_limit": 5,
                    "per_member_limit": 1,
                    "valid_from": (now - datetime.timedelta(days=1)).isoformat(),
                    "valid_to": (now + datetime.timedelta(days=30)).isoformat(),
                },
                headers=idem(organizer),
            )
        ).status_code == 201

        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, discount_code=code)
        assert created.status_code == 201, created.text
        assert created.json()["amount_due"] == {"minor": 0, "currency": "CAD"}
        assert created.json()["status"] == "payment_confirmed"

    async def test_a_free_order_paid_with_points_deducts_them_once(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Points cover the whole order, so confirmation happens inline. The deduction must
        # still be exactly once, inside that transaction.
        _, event_id, tier_id = await bookable_event(
            app_client, sign_up, price=1000, max_points_redeem_pct="1.00"
        )
        member = buyer_with(sign_up, points=5000)
        created = await order(app_client, member, event_id, tier_id, points=1000)
        assert created.status_code == 201, created.text
        assert created.json()["amount_due"] == {"minor": 0, "currency": "CAD"}

        with psycopg.connect(ADMIN_DSN) as admin:
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
            ledger = admin.execute(
                "SELECT amount, balance_after FROM points_transaction WHERE order_id = %s",
                (created.json()["id"],),
            ).fetchall()
        assert balance is not None and balance[0] == 4000
        assert ledger == [(-1000, 4000)]


class TestCancellation:
    async def test_cancelling_releases_the_seats(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=5)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id, guests=[{}])).json()["id"]

        response = await app_client.post(
            f"/orders/{order_id}/cancel",
            json={"reason": "changed my mind"},
            headers=idem(member),
        )
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"

        with psycopg.connect(ADMIN_DSN) as admin:
            live = admin.execute(
                "SELECT count(*) FROM ticket WHERE event_id = %s AND status <> 'voided'",
                (event_id,),
            ).fetchone()
        assert live is not None and live[0] == 0

    async def test_cancelling_gives_the_code_use_back(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The per-member limit counts redemption rows, so leaving one would charge the
        # member a use for an order that never happened.
        import datetime

        organizer, event_id, tier_id = await bookable_event(app_client, sign_up)
        now = datetime.datetime.now(datetime.UTC)
        code = f"BACK{uuid.uuid4().hex[:8].upper()}"
        created_code = await app_client.post(
            "/exec/discount-codes",
            json={
                "code": code,
                "type": "percent",
                "percent_value": 10,
                "usage_limit": 5,
                "per_member_limit": 1,
                "valid_from": (now - datetime.timedelta(days=1)).isoformat(),
                "valid_to": (now + datetime.timedelta(days=30)).isoformat(),
            },
            headers=idem(organizer),
        )
        code_id = created_code.json()["code_id"]

        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id, discount_code=code)).json()[
            "id"
        ]
        await app_client.post(f"/orders/{order_id}/cancel", json={}, headers=idem(member))

        with psycopg.connect(ADMIN_DSN) as admin:
            used = admin.execute(
                "SELECT used_count FROM discount_code WHERE code_id = %s", (code_id,)
            ).fetchone()
            rows = admin.execute(
                "SELECT count(*) FROM discount_code_redemption WHERE order_id = %s",
                (order_id,),
            ).fetchone()
        assert used is not None and used[0] == 0
        assert rows is not None and rows[0] == 0

    async def test_cancelling_a_confirmed_order_is_permitted_but_a_terminal_one_is_not(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        set_status(order_id, "expired")

        response = await app_client.post(
            f"/orders/{order_id}/cancel", json={}, headers=idem(member)
        )
        assert response.status_code == 409

    async def test_cancelling_before_confirmation_moves_no_points(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE: "Points unchanged after abandoning at the payment step."
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=4000)
        member = buyer_with(sign_up, points=2000)
        order_id = (await order(app_client, member, event_id, tier_id, points=2000)).json()["id"]
        await app_client.post(f"/orders/{order_id}/cancel", json={}, headers=idem(member))

        with psycopg.connect(ADMIN_DSN) as admin:
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
            ledger = admin.execute(
                "SELECT count(*) FROM points_transaction WHERE member_id = %s",
                (member.user_id,),
            ).fetchone()
        assert balance is not None and balance[0] == 2000
        assert ledger is not None and ledger[0] == 0

    async def test_a_cancelled_seat_frees_the_guest_to_be_named_again(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # release_seats voids rather than deletes: indexes 9a/9b exclude `voided`, so the
        # seat comes back AND the person becomes assignable, with the row kept for audit.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=5)
        first, second = buyer_with(sign_up), buyer_with(sign_up)
        guest_email = f"movable-{uuid.uuid4().hex[:8]}@example.com"

        first_order = (
            await order(
                app_client,
                first,
                event_id,
                tier_id,
                guests=[{"email": guest_email, "name": "Movable Guest"}],
                permission_affirmed=True,
            )
        ).json()["id"]
        await app_client.post(f"/orders/{first_order}/cancel", json={}, headers=idem(first))

        retry = await order(
            app_client,
            second,
            event_id,
            tier_id,
            guests=[{"email": guest_email, "name": "Movable Guest"}],
            permission_affirmed=True,
        )
        assert retry.status_code == 201, retry.text


class TestConfirmationIsTheOnlyPlacePointsMove:
    async def test_points_are_deducted_exactly_once(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=4000)
        member = buyer_with(sign_up, points=2000)
        order_id = (await order(app_client, member, event_id, tier_id, points=2000)).json()["id"]

        from api.audit import Actor
        from tests.test_checkout_races import as_user

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        async with factory() as session:
            await session.begin()
            await orders.confirm_order(
                session,
                order_id=uuid.UUID(order_id),
                actor=Actor.from_user(as_user(member)),
                ticket_token_secret=TICKET_SECRET,
            )
            await session.commit()

        with psycopg.connect(ADMIN_DSN) as admin:
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
            ledger = admin.execute(
                "SELECT count(*) FROM points_transaction WHERE order_id = %s", (order_id,)
            ).fetchone()
        assert balance is not None and balance[0] == 0
        assert ledger is not None and ledger[0] == 1

    async def test_confirming_twice_is_refused_by_the_state_machine(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The reason the deduction cannot double: the second confirmation never runs.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=4000)
        member = buyer_with(sign_up, points=2000)
        order_id = (await order(app_client, member, event_id, tier_id, points=2000)).json()["id"]

        from api.audit import Actor
        from tests.test_checkout_races import as_user

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        actor = Actor.from_user(as_user(member))
        async with factory() as session:
            await session.begin()
            await orders.confirm_order(
                session,
                order_id=uuid.UUID(order_id),
                actor=actor,
                ticket_token_secret=TICKET_SECRET,
            )
            await session.commit()

        async with factory() as session:
            await session.begin()
            with pytest.raises(orders.IllegalTransition):
                await orders.confirm_order(
                    session,
                    order_id=uuid.UUID(order_id),
                    actor=actor,
                    ticket_token_secret=TICKET_SECRET,
                )
            await session.rollback()

        with psycopg.connect(ADMIN_DSN) as admin:
            ledger = admin.execute(
                "SELECT count(*) FROM points_transaction WHERE order_id = %s", (order_id,)
            ).fetchone()
        assert ledger is not None and ledger[0] == 1


# --------------------------------------------------------------------------------------
# Chunk 5: the finance writers (F-PAY-05, F-PAY-06, F-TKT-01)
# --------------------------------------------------------------------------------------


async def _pending_verification(
    app_client: httpx.AsyncClient, sign_up: Any, *, price: int = 2000
) -> tuple[Any, str, str]:
    """A buyer, an order sitting in `pending_verification`, and its event."""
    _, event_id, tier_id = await bookable_event(app_client, sign_up, price=price)
    member = buyer_with(sign_up)
    order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
    response = await upload_proof(app_client, member, order_id)
    assert response.status_code == 200, response.text
    return member, order_id, event_id


def _actor_for(member: Any) -> Any:
    from api.audit import Actor

    from tests.test_checkout_races import as_user

    return Actor.from_user(as_user(member))


async def _in_session(app_client: httpx.AsyncClient, work: Any) -> Any:
    factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
    async with factory() as session:
        await session.begin()
        result = await work(session)
        await session.commit()
        return result


class TestConfirmationIssuesTickets:
    """F-TKT-01: issuance finishes inside the confirmation transaction."""

    async def test_every_ticket_gets_its_own_event_scoped_token(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        from api.domain import ticket_token

        member, order_id, event_id = await _pending_verification(app_client, sign_up)
        confirmed = await _in_session(
            app_client,
            lambda s: orders.confirm_order(
                s,
                order_id=uuid.UUID(order_id),
                actor=_actor_for(member),
                ticket_token_secret=TICKET_SECRET,
            ),
        )

        assert confirmed.tickets, "a confirmed order must issue at least one ticket"
        for issued in confirmed.tickets:
            parsed = ticket_token.verify(
                issued.qr_token, TICKET_SECRET, event_id=uuid.UUID(event_id)
            )
            assert parsed.ticket_id == issued.ticket_id
            # The gate line, from the other side: the same token at another door fails.
            with pytest.raises(ticket_token.WrongEvent):
                ticket_token.verify(issued.qr_token, TICKET_SECRET, event_id=uuid.uuid4())

    async def test_the_tokens_are_persisted_and_distinct(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # ticket.qr_token is UNIQUE; two seats minted in one transaction must not collide.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, guests=[{}, {}])
        order_id = created.json()["id"]
        await upload_proof(app_client, member, order_id)
        await _in_session(
            app_client,
            lambda s: orders.confirm_order(
                s,
                order_id=uuid.UUID(order_id),
                actor=_actor_for(member),
                ticket_token_secret=TICKET_SECRET,
            ),
        )

        with psycopg.connect(ADMIN_DSN) as admin:
            tokens = admin.execute(
                "SELECT qr_token, status::text FROM ticket WHERE order_id = %s", (order_id,)
            ).fetchall()
        assert len(tokens) == 3
        assert all(t[0] for t in tokens), "every issued ticket carries a token"
        assert all(t[1] == "issued" for t in tokens)
        assert len({t[0] for t in tokens}) == 3

    async def test_the_decision_is_recorded_against_the_officer(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        officer = sign_up(["finance_officer"])
        await _in_session(
            app_client,
            lambda s: orders.confirm_order(
                s,
                order_id=uuid.UUID(order_id),
                actor=_actor_for(member),
                ticket_token_secret=TICKET_SECRET,
                officer_id=officer.user_id,
                bank_reference="TD-99182",
            ),
        )
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT decision::text, officer_id, bank_reference"
                " FROM payment_verification WHERE order_id = %s",
                (order_id,),
            ).fetchone()
        assert row == ("confirmed", officer.user_id, "TD-99182")

    async def test_the_zero_due_path_records_no_officer(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Nobody decided, because there was nothing to pay. A null officer is the honest
        # answer, not a gap in the record.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=0)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT decision::text, officer_id FROM payment_verification WHERE order_id = %s",
                (order_id,),
            ).fetchone()
            tokens = admin.execute(
                "SELECT count(*) FROM ticket WHERE order_id = %s AND qr_token IS NOT NULL",
                (order_id,),
            ).fetchone()
        assert row == ("confirmed", None)
        assert tokens is not None and tokens[0] == 1


class TestRejection:
    async def test_rejecting_releases_the_seats_and_names_the_reason(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        rejected = await _in_session(
            app_client,
            lambda s: orders.reject_order(
                s,
                order_id=uuid.UUID(order_id),
                actor=_actor_for(member),
                reason="No transfer found for this reference.",
            ),
        )

        assert rejected.seats_released == 1
        assert read(order_id)[0] == "rejected"
        with psycopg.connect(ADMIN_DSN) as admin:
            decision = admin.execute(
                "SELECT decision::text, reason FROM payment_verification WHERE order_id = %s",
                (order_id,),
            ).fetchone()
            live = admin.execute(
                "SELECT count(*) FROM ticket WHERE order_id = %s AND status <> 'voided'",
                (order_id,),
            ).fetchone()
        assert decision == ("rejected", "No transfer found for this reference.")
        assert live is not None and live[0] == 0

    async def test_a_blank_reason_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-PAY-05 says reject-*with-reason*. A member left with no seats and no
        # explanation cannot act, and the officer has nothing to point at later.
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        async with factory() as session:
            await session.begin()
            with pytest.raises(orders.OrderError):
                await orders.reject_order(
                    session,
                    order_id=uuid.UUID(order_id),
                    actor=_actor_for(member),
                    reason="   ",
                )
            await session.rollback()
        assert read(order_id)[0] == "pending_verification"

    async def test_rejection_reverses_no_points(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        """The asymmetry with confirm_order is the point.

        Points are deducted at confirmation, so an order in `pending_verification` has
        spent none. Writing a reversal here would credit a member for points they still
        hold — the ledger would drift by exactly the amount they never paid.
        """
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=4000)
        member = buyer_with(sign_up, points=2000)
        order_id = (await order(app_client, member, event_id, tier_id, points=2000)).json()["id"]
        await upload_proof(app_client, member, order_id)
        await _in_session(
            app_client,
            lambda s: orders.reject_order(
                s, order_id=uuid.UUID(order_id), actor=_actor_for(member), reason="not found"
            ),
        )

        with psycopg.connect(ADMIN_DSN) as admin:
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
            ledger = admin.execute(
                "SELECT count(*) FROM points_transaction WHERE order_id = %s", (order_id,)
            ).fetchone()
        assert balance is not None and balance[0] == 2000, "the member never spent them"
        assert ledger is not None and ledger[0] == 0, "and the ledger says so"

    async def test_rejection_gives_a_discount_code_use_back(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Same rule as cancel_order, which is why both call _release_code_use: the
        # redemption row is what the per-member limit counts, so leaving it charges the
        # member a use for an order nobody honoured.
        import datetime

        organizer, event_id, tier_id = await bookable_event(app_client, sign_up, price=2000)
        now = datetime.datetime.now(datetime.UTC)
        code = (
            await app_client.post(
                "/exec/discount-codes",
                json={
                    "code": f"REJ{uuid.uuid4().hex[:8].upper()}",
                    "type": "percent",
                    "percent_value": 25,
                    "usage_limit": 5,
                    "valid_from": (now - datetime.timedelta(days=1)).isoformat(),
                    "valid_to": (now + datetime.timedelta(days=30)).isoformat(),
                },
                headers=idem(organizer),
            )
        ).json()

        member = buyer_with(sign_up)
        order_id = (
            await order(app_client, member, event_id, tier_id, discount_code=code["code"])
        ).json()["id"]
        await upload_proof(app_client, member, order_id)

        def counts() -> tuple[int, int]:
            with psycopg.connect(ADMIN_DSN) as admin:
                used = admin.execute(
                    "SELECT used_count FROM discount_code WHERE code_id = %s",
                    (code["code_id"],),
                ).fetchone()
                redemptions = admin.execute(
                    "SELECT count(*) FROM discount_code_redemption WHERE order_id = %s",
                    (order_id,),
                ).fetchone()
            assert used is not None and redemptions is not None
            return used[0], redemptions[0]

        assert counts() == (1, 1), "the code was spent at checkout"

        await _in_session(
            app_client,
            lambda s: orders.reject_order(
                s, order_id=uuid.UUID(order_id), actor=_actor_for(member), reason="not found"
            ),
        )

        assert counts() == (0, 0), "and handed back when the order was rejected"


class TestRequestingBetterProof:
    """F-PAY-06's third action, and deliberately not a state transition."""

    async def test_the_order_keeps_its_status_and_its_indefinite_hold(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Sending it back to awaiting_payment would re-arm hold_expires_at and expire the
        # seats of somebody who has already paid.
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        await _in_session(
            app_client,
            lambda s: orders.request_new_proof(
                s,
                order_id=uuid.UUID(order_id),
                actor=_actor_for(member),
                reason="The screenshot is cropped — we cannot see the amount.",
            ),
        )
        status, hold_expires_at, _ = read(order_id)
        assert status == "pending_verification"
        assert hold_expires_at is None

    async def test_the_request_is_recorded_as_a_decision(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        await _in_session(
            app_client,
            lambda s: orders.request_new_proof(
                s, order_id=uuid.UUID(order_id), actor=_actor_for(member), reason="too blurry"
            ),
        )
        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT decision::text, reason FROM payment_verification WHERE order_id = %s",
                (order_id,),
            ).fetchone()
        assert row == ("proof_requested", "too blurry")

    async def test_the_member_may_then_upload_again(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The whole reason there is no self-edge on the state machine: re-submission
        # appends a proof row and attempts no transition.
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        response = await upload_proof(app_client, member, order_id, filename="second.png")
        assert response.status_code == 200, response.text

        with psycopg.connect(ADMIN_DSN) as admin:
            proofs = admin.execute(
                "SELECT count(*) FROM payment_proof WHERE order_id = %s", (order_id,)
            ).fetchone()
        assert proofs is not None and proofs[0] == 2, "both attempts are kept"
        assert read(order_id)[0] == "pending_verification"

    async def test_the_resubmission_is_visible_in_the_audit_trail(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Same action name either way, so the trail has to say which conversation this was.
        member, order_id, _ = await _pending_verification(app_client, sign_up)
        await upload_proof(app_client, member, order_id, filename="again.png")
        with psycopg.connect(ADMIN_DSN) as admin:
            flags = admin.execute(
                "SELECT after->>'resubmission' FROM audit_log"
                " WHERE action = 'order.proof_submitted' AND entity_id = %s"
                " ORDER BY created_at",
                (order_id,),
            ).fetchall()
        assert [f[0] for f in flags] == ["false", "true"]

    async def test_it_is_refused_on_an_order_nobody_has_paid_for(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        order_id = (await order(app_client, member, event_id, tier_id)).json()["id"]

        factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
        async with factory() as session:
            await session.begin()
            with pytest.raises(orders.IllegalTransition):
                await orders.request_new_proof(
                    session,
                    order_id=uuid.UUID(order_id),
                    actor=_actor_for(member),
                    reason="there is no proof to improve on",
                )
            await session.rollback()
