"""Checkout under concurrency (`F-GST-05`, `F-DSC-02`, `F-PTS-03`).

Three races the PRD names explicitly, each run on two real connections against real
Postgres. A mocked lock proves nothing about a lock, and every failure here shows up as a
person turned away at a door or a balance that does not reconcile — not as a test failure
in CI, which is exactly why these run against the database.

The shape is `tests/test_holds.py::TestTheLastSeatRace`: an `asyncio.Barrier(2)` so both
transactions are genuinely open before either reaches the contended row, then
`asyncio.gather`. Without the barrier the second coroutine merely runs after the first and
the test proves nothing.
"""

from __future__ import annotations

import asyncio
import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from api import orders
from api.audit import Actor
from api.db.models import User, UserRole
from api.domain.money import Currency
from tests.test_checkout import TICKET_SECRET, bookable_event, buyer_with, idem
from tests.test_events import ADMIN_DSN


def sessions(app_client: httpx.AsyncClient) -> async_sessionmaker[AsyncSession]:
    """The app's own session factory — real engine, connected as `app`."""
    return app_client.fastapi.state.session_factory  # type: ignore[attr-defined,no-any-return]


def as_user(member: Any, roles: list[UserRole] | None = None) -> User:
    """A detached `User` for the service layer. The routes build this from the token."""
    user = User()
    user.id = member.user_id
    user.email = member.email
    user.name_en = f"Buyer {member.user_id.hex[:6]}"
    user.roles = roles or [UserRole.MEMBER]
    return user


def won_and_lost(results: list[str]) -> bool:
    """Exactly one winner, exactly one loser — regardless of which coroutine got there.

    Not `sorted(results) == [...]`: the loser's label carries its exception type, so the
    two orderings are not comparable by sort and the naive form asserts the alphabet
    rather than the outcome.
    """
    return sum(r == "won" for r in results) == 1 and sum(r.startswith("lost") for r in results) == 1


async def attempt_order(
    factory: async_sessionmaker[AsyncSession],
    barrier: asyncio.Barrier,
    *,
    buyer: User,
    event_id: uuid.UUID,
    tier_id: uuid.UUID,
    guests: list[orders.HolderInput],
    code: str | None = None,
    points: int = 0,
) -> str:
    """Run one checkout in its own transaction, reporting won/lost rather than raising."""
    async with factory() as session:
        await session.begin()
        try:
            event = await orders.load_event(session, event_id, buyer)
            # Both transactions are open before either reaches the contended row.
            await barrier.wait()
            await orders.create_order(
                session,
                buyer=buyer,
                event=event,
                tier_id=tier_id,
                currency=Currency.CAD,
                guests=guests,
                code=code,
                points_requested=points,
                permission_affirmed=True,
                ticket_token_secret=TICKET_SECRET,
            )
            await session.commit()
            return "won"
        except Exception as exc:  # noqa: BLE001 - the point is which side lost, not how
            await session.rollback()
            return f"lost: {type(exc).__name__}"


class TestTwoBuyersNamingTheSameGuest:
    async def test_exactly_one_succeeds(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        # THE GATE (F-GST-05). Indexes 9a/9b are the enforcement; the friendly error in
        # `resolve_holders` is a courtesy that a race is allowed to skip past.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=10)
        first, second = buyer_with(sign_up), buyer_with(sign_up)
        guest_email = f"contested-{uuid.uuid4().hex[:10]}@example.com"
        guests = [orders.HolderInput(email=guest_email, name="Contested Guest")]

        factory = sessions(app_client)
        barrier = asyncio.Barrier(2)
        results = await asyncio.gather(
            attempt_order(
                factory,
                barrier,
                buyer=as_user(first),
                event_id=uuid.UUID(event_id),
                tier_id=uuid.UUID(tier_id),
                guests=guests,
            ),
            attempt_order(
                factory,
                barrier,
                buyer=as_user(second),
                event_id=uuid.UUID(event_id),
                tier_id=uuid.UUID(tier_id),
                guests=guests,
            ),
        )

        assert won_and_lost(results), results

        with psycopg.connect(ADMIN_DSN) as admin:
            held = admin.execute(
                "SELECT count(*) FROM ticket"
                " WHERE event_id = %s AND lower(holder_email) = %s AND status <> 'voided'",
                (event_id, guest_email),
            ).fetchone()
        assert held is not None and held[0] == 1


class TestTheLastUseOfADiscountCode:
    async def test_exactly_one_buyer_gets_it(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-DSC-02: "redemption is atomic; over-limit fails cleanly". The enforcement is
        # the `used_count <= usage_limit` CHECK meeting a single-statement increment —
        # there is no read-then-write and no advisory lock.
        organizer, event_id, tier_id = await bookable_event(
            app_client, sign_up, capacity=10, price=2000
        )
        now = datetime.datetime.now(datetime.UTC)
        code = f"RACE{uuid.uuid4().hex[:8].upper()}"
        created = await app_client.post(
            "/exec/discount-codes",
            json={
                "code": code,
                "type": "percent",
                "percent_value": 50,
                "usage_limit": 1,  # exactly one use to fight over
                "per_member_limit": 1,
                "valid_from": (now - datetime.timedelta(days=1)).isoformat(),
                "valid_to": (now + datetime.timedelta(days=30)).isoformat(),
            },
            headers=idem(organizer),
        )
        assert created.status_code == 201, created.text
        code_id = created.json()["code_id"]

        first, second = buyer_with(sign_up), buyer_with(sign_up)
        factory = sessions(app_client)
        barrier = asyncio.Barrier(2)
        results = await asyncio.gather(
            *[
                attempt_order(
                    factory,
                    barrier,
                    buyer=as_user(buyer),
                    event_id=uuid.UUID(event_id),
                    tier_id=uuid.UUID(tier_id),
                    guests=[],
                    code=code,
                )
                for buyer in (first, second)
            ]
        )

        assert won_and_lost(results), results

        with psycopg.connect(ADMIN_DSN) as admin:
            used = admin.execute(
                "SELECT used_count FROM discount_code WHERE code_id = %s", (code_id,)
            ).fetchone()
            redemptions = admin.execute(
                "SELECT count(*) FROM discount_code_redemption WHERE code_id = %s", (code_id,)
            ).fetchone()
        # The counter and the redemption rows cannot disagree: they move together.
        assert used is not None and used[0] == 1
        assert redemptions is not None and redemptions[0] == 1


class TestConcurrentPointsRedemption:
    async def test_a_balance_cannot_be_spent_twice(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Two confirmations for one member, each redeeming most of the balance. The
        # `FOR UPDATE` on the member row is the whole control; without it both read the
        # opening balance and the member spends more points than they hold.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=10, price=4000)
        member = buyer_with(sign_up, points=2000)
        buyer = as_user(member)

        factory = sessions(app_client)
        order_ids: list[uuid.UUID] = []
        for _ in range(2):
            async with factory() as session:
                await session.begin()
                event = await orders.load_event(session, uuid.UUID(event_id), buyer)
                created = await orders.create_order(
                    session,
                    buyer=buyer,
                    event=event,
                    tier_id=uuid.UUID(tier_id),
                    currency=Currency.CAD,
                    # A bearer each time: index 9a forbids the buyer holding two tickets
                    # to one event, and this test is about points, not seats.
                    guests=[],
                    points_requested=1500,
                    ticket_token_secret=TICKET_SECRET,
                )
                order_ids.append(created.order_id)
                await session.commit()
            # The second order needs the buyer's own ticket freed, so void the first
            # order's tickets between rounds rather than fighting index 9a.
            with psycopg.connect(ADMIN_DSN) as admin:
                admin.execute(
                    "UPDATE ticket SET status = 'voided' WHERE order_id = %s",
                    (order_ids[-1],),
                )
                admin.commit()

        barrier = asyncio.Barrier(2)

        async def confirm(order_id: uuid.UUID) -> str:
            async with factory() as session:
                await session.begin()
                try:
                    await barrier.wait()
                    await orders.confirm_order(
                        session,
                        order_id=order_id,
                        actor=Actor.from_user(buyer),
                        ticket_token_secret=TICKET_SECRET,
                    )
                    await session.commit()
                    return "won"
                except Exception as exc:  # noqa: BLE001
                    await session.rollback()
                    return f"lost: {type(exc).__name__}"

        results = await asyncio.gather(*(confirm(order_id) for order_id in order_ids))

        # 2 × 1500 against a balance of 2000: exactly one can succeed.
        assert won_and_lost(results), results

        with psycopg.connect(ADMIN_DSN) as admin:
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
            ledger = admin.execute(
                "SELECT coalesce(sum(amount), 0) FROM points_transaction WHERE member_id = %s",
                (member.user_id,),
            ).fetchone()
        assert balance is not None and balance[0] == 500
        # F-PTS-02: the cache and the ledger agree, and the balance never went negative.
        assert ledger is not None and 2000 + ledger[0] == 500


class TestTheLastSeatViaCheckout:
    async def test_two_checkouts_for_the_last_seat_yield_one_winner(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # `holds.reserve_seats` already carries this race (tests/test_holds.py). Repeated
        # through the checkout path because that is the caller that ships, and an order
        # that took a seat it did not get would leave a paid member with nothing.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=1)
        first, second = buyer_with(sign_up), buyer_with(sign_up)

        factory = sessions(app_client)
        barrier = asyncio.Barrier(2)
        results = await asyncio.gather(
            *[
                attempt_order(
                    factory,
                    barrier,
                    buyer=as_user(buyer),
                    event_id=uuid.UUID(event_id),
                    tier_id=uuid.UUID(tier_id),
                    guests=[],
                )
                for buyer in (first, second)
            ]
        )

        assert won_and_lost(results), results

        with psycopg.connect(ADMIN_DSN) as admin:
            taken = admin.execute(
                "SELECT count(*) FROM ticket WHERE event_id = %s AND status <> 'voided'",
                (event_id,),
            ).fetchone()
        assert taken is not None and taken[0] == 1

    async def test_the_loser_leaves_no_order_behind(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # An order row without its seats is worse than no order: it would show up in the
        # finance queue asking someone to confirm a payment for a ticket nobody holds.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=1)
        first, second = buyer_with(sign_up), buyer_with(sign_up)

        factory = sessions(app_client)
        barrier = asyncio.Barrier(2)
        await asyncio.gather(
            *[
                attempt_order(
                    factory,
                    barrier,
                    buyer=as_user(buyer),
                    event_id=uuid.UUID(event_id),
                    tier_id=uuid.UUID(tier_id),
                    guests=[],
                )
                for buyer in (first, second)
            ]
        )

        with psycopg.connect(ADMIN_DSN) as admin:
            rows = admin.execute(
                'SELECT count(*) FROM "order" WHERE member_id IN (%s, %s)',
                (first.user_id, second.user_id),
            ).fetchone()
        assert rows is not None and rows[0] == 1


@pytest.mark.currency
class TestSeatsAndMoneyStayTogether:
    async def test_a_failed_hold_rolls_back_the_code_redemption(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Ordering inside create_order: seats before the code. A code use burned on an
        # order that never got its seats is a use the member cannot get back.
        organizer, event_id, tier_id = await bookable_event(
            app_client, sign_up, capacity=1, price=2000
        )
        now = datetime.datetime.now(datetime.UTC)
        code = f"ROLL{uuid.uuid4().hex[:8].upper()}"
        created = await app_client.post(
            "/exec/discount-codes",
            json={
                "code": code,
                "type": "percent",
                "percent_value": 50,
                "usage_limit": 5,
                "per_member_limit": 5,
                "valid_from": (now - datetime.timedelta(days=1)).isoformat(),
                "valid_to": (now + datetime.timedelta(days=30)).isoformat(),
            },
            headers=idem(organizer),
        )
        code_id = created.json()["code_id"]

        winner, loser = buyer_with(sign_up), buyer_with(sign_up)
        factory = sessions(app_client)
        barrier = asyncio.Barrier(2)
        await asyncio.gather(
            *[
                attempt_order(
                    factory,
                    barrier,
                    buyer=as_user(buyer),
                    event_id=uuid.UUID(event_id),
                    tier_id=uuid.UUID(tier_id),
                    guests=[],
                    code=code,
                )
                for buyer in (winner, loser)
            ]
        )

        with psycopg.connect(ADMIN_DSN) as admin:
            used = admin.execute(
                "SELECT used_count FROM discount_code WHERE code_id = %s", (code_id,)
            ).fetchone()
        assert used is not None and used[0] == 1

    async def test_a_session_that_lost_wrote_no_ledger_row(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # points_transaction is append-only: a row written by a losing transaction could
        # not be corrected afterwards, only compensated. It must never be written.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=1, price=2000)
        first = buyer_with(sign_up, points=5000)
        second = buyer_with(sign_up, points=5000)

        factory = sessions(app_client)
        barrier = asyncio.Barrier(2)
        await asyncio.gather(
            *[
                attempt_order(
                    factory,
                    barrier,
                    buyer=as_user(buyer),
                    event_id=uuid.UUID(event_id),
                    tier_id=uuid.UUID(tier_id),
                    guests=[],
                    points=500,
                )
                for buyer in (first, second)
            ]
        )

        with psycopg.connect(ADMIN_DSN) as admin:
            rows = admin.execute(
                "SELECT count(*) FROM points_transaction WHERE member_id IN (%s, %s)",
                (first.user_id, second.user_id),
            ).fetchone()
        # Neither: checkout never deducts. Confirmation does (F-PAY-01 step 7).
        assert rows is not None and rows[0] == 0
