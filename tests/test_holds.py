"""Seat holds (F-EVT-04, F-GST-05, F-GST-10).

The chunk 3 gate lives here: **two parallel requests for the last seat, exactly one wins**.
That test runs on two real connections against real Postgres — a mocked lock proves nothing
about a lock, and this is the one property in the system whose failure shows up at the door
rather than in CI.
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

from api.domain.errors import CapacityExceeded, EventNotBookable, HolderConflict
from api.domain.money import Currency
from api.holds import HolderSpec, release_seats, reserve_seats, seats_taken

ADMIN_DSN = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"


def make_event(
    *,
    capacity: int = 1,
    status: str = "published",
    currency: str = "CAD",
) -> dict[str, uuid.UUID]:
    """Commit a published event with one priced tier. Committed, because the racing
    sessions below are separate transactions and cannot see an uncommitted row."""
    event_id, tier_id = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO event (id, title_en, starts_at, ends_at, capacity,"
            "                   accepted_currencies, status)"
            " VALUES (%s, 'Hold Test', now() + interval '7d', now() + interval '7d 2h',"
            "         %s, %s::currency[], %s::event_status)",
            (event_id, capacity, [currency], status),
        )
        admin.execute(
            "INSERT INTO ticket_tier (id, event_id, name) VALUES (%s, %s, 'GA')",
            (tier_id, event_id),
        )
        admin.execute(
            "INSERT INTO tier_price (tier_id, currency, amount_minor) VALUES (%s, %s, 2500)",
            (tier_id, currency),
        )
        admin.commit()
    return {"event_id": event_id, "tier_id": tier_id}


def make_buyer(currency: str = "CAD") -> dict[str, Any]:
    """A member with an order to hang tickets off. No pricing — chunk 4 owns that."""
    user_id, order_id = uuid.uuid4(), uuid.uuid4()
    email = f"buyer-{user_id.hex[:10]}@example.com"
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO users (id, name_en, email, roles)"
            " VALUES (%s, %s, %s, '{member}'::user_role[])",
            (user_id, f"Buyer {user_id.hex[:4]}", email),
        )
        admin.execute(
            "INSERT INTO member (user_id, membership_id, join_date, term_expiry)"
            " VALUES (%s, %s, current_date, %s)",
            (
                user_id,
                f"UT-TEST-{uuid.uuid4().hex[:12]}",
                datetime.date.today() + datetime.timedelta(days=200),
            ),
        )
        admin.execute(
            'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
            "  gross_minor, amount_due_minor, reference_code)"
            " VALUES (%s, %s, 'event', %s::currency, 1, 2500, 2500, %s)",
            (order_id, user_id, currency, f"REF-{order_id.hex[:10]}"),
        )
        admin.commit()
    return {"user_id": user_id, "order_id": order_id, "email": email}


def sessions(app_client: httpx.AsyncClient) -> async_sessionmaker[AsyncSession]:
    """The app's own session factory — real engine, connected as `app`."""
    return app_client.fastapi.state.session_factory  # type: ignore[attr-defined,no-any-return]


class TestTheLastSeatRace:
    async def test_two_parallel_holds_on_the_last_seat_yield_exactly_one_winner(
        self, app_client: httpx.AsyncClient
    ) -> None:
        # THE GATE. capacity = 1, two buyers, genuinely concurrent.
        event = make_event(capacity=1)
        first, second = make_buyer(), make_buyer()
        factory = sessions(app_client)
        both_open = asyncio.Barrier(2)

        async def attempt(buyer: dict[str, Any]) -> str:
            async with factory() as session:
                # Both transactions are open before either reaches the event row, so the
                # second genuinely blocks on the first's FOR UPDATE rather than merely
                # running after it.
                await session.begin()
                await both_open.wait()
                try:
                    await reserve_seats(
                        session,
                        event_id=event["event_id"],
                        tier_id=event["tier_id"],
                        order_id=buyer["order_id"],
                        currency=Currency.CAD,
                        holders=[HolderSpec.linked(buyer["user_id"], buyer["email"])],
                    )
                except CapacityExceeded:
                    await session.rollback()
                    return "lost"
                await session.commit()
                return "won"

        results = await asyncio.gather(attempt(first), attempt(second))

        assert sorted(results) == ["lost", "won"], f"both attempts returned {results}"

        async with factory() as verify:
            assert await seats_taken(verify, event["event_id"]) == 1

    async def test_the_loser_is_told_how_many_seats_remain(
        self, app_client: httpx.AsyncClient
    ) -> None:
        event = make_event(capacity=1)
        winner, loser = make_buyer(), make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=winner["order_id"],
                currency=Currency.CAD,
                holders=[HolderSpec.linked(winner["user_id"], winner["email"])],
            )
            await session.commit()

        async with factory() as session:
            with pytest.raises(CapacityExceeded) as raised:
                await reserve_seats(
                    session,
                    event_id=event["event_id"],
                    tier_id=event["tier_id"],
                    order_id=loser["order_id"],
                    currency=Currency.CAD,
                    holders=[HolderSpec.linked(loser["user_id"], loser["email"])],
                )
            await session.rollback()

        assert raised.value.remaining == 0
        assert raised.value.requested == 1


class TestAnOrderHoldsTicketCountSeats:
    async def test_a_party_of_three_takes_three_seats(self, app_client: httpx.AsyncClient) -> None:
        # The other half of F-EVT-04. Not one seat at hold time and two at confirmation.
        event = make_event(capacity=10)
        buyer = make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            tickets = await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=buyer["order_id"],
                currency=Currency.CAD,
                holders=[
                    HolderSpec.linked(buyer["user_id"], buyer["email"]),
                    HolderSpec.unlinked("guest-a@example.com", "Guest A"),
                    HolderSpec.bearer(),
                ],
            )
            await session.commit()

        assert len(tickets) == 3
        async with factory() as verify:
            assert await seats_taken(verify, event["event_id"]) == 3

    async def test_a_party_larger_than_the_room_is_refused_whole(
        self, app_client: httpx.AsyncClient
    ) -> None:
        # Partially holding a party of four in a room with two seats is the worst outcome:
        # two guests are admitted and two are not, and nobody finds out until the door.
        event = make_event(capacity=2)
        buyer = make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            with pytest.raises(CapacityExceeded) as raised:
                await reserve_seats(
                    session,
                    event_id=event["event_id"],
                    tier_id=event["tier_id"],
                    order_id=buyer["order_id"],
                    currency=Currency.CAD,
                    holders=[
                        HolderSpec.linked(buyer["user_id"], buyer["email"]),
                        HolderSpec.unlinked("g1@example.com", "G1"),
                        HolderSpec.unlinked("g2@example.com", "G2"),
                        HolderSpec.bearer(),
                    ],
                )
            await session.rollback()

        assert (raised.value.requested, raised.value.remaining) == (4, 2)
        async with factory() as verify:
            assert await seats_taken(verify, event["event_id"]) == 0


class TestHolderKinds:
    async def test_bearer_tickets_do_not_collide_with_each_other(
        self, app_client: httpx.AsyncClient
    ) -> None:
        # A buyer's spare tickets are bearers. Index 9b's IS NOT NULL filter is what
        # permits any number of them; assigning them the buyer's own address would not.
        event = make_event(capacity=10)
        buyer = make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            tickets = await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=buyer["order_id"],
                currency=Currency.CAD,
                holders=[
                    HolderSpec.linked(buyer["user_id"], buyer["email"]),
                    HolderSpec.bearer(),
                    HolderSpec.bearer(),
                    HolderSpec.bearer(),
                ],
            )
            await session.commit()
        assert len(tickets) == 4

    async def test_the_same_guest_email_twice_is_refused_by_index_9b(
        self, app_client: httpx.AsyncClient
    ) -> None:
        event = make_event(capacity=10)
        first, second = make_buyer(), make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=first["order_id"],
                currency=Currency.CAD,
                holders=[HolderSpec.unlinked("shared@example.com", "Sam Chen")],
            )
            await session.commit()

        async with factory() as session:
            with pytest.raises(HolderConflict) as raised:
                await reserve_seats(
                    session,
                    event_id=event["event_id"],
                    tier_id=event["tier_id"],
                    order_id=second["order_id"],
                    currency=Currency.CAD,
                    holders=[HolderSpec.unlinked("SHARED@example.com", "Sam Chen")],
                )
            await session.rollback()

        # Named, not just refused: "that guest is taken" is unactionable in a party of six.
        assert "Sam Chen" in str(raised.value)

    async def test_a_linked_holder_without_an_email_is_rejected_at_the_call_site(self) -> None:
        # Constraint 13, caught before it reaches Postgres.
        with pytest.raises(ValueError, match="constraint 13"):
            HolderSpec(user_id=uuid.uuid4(), email=None)


class TestIllegalHolds:
    @pytest.mark.parametrize("status", ["draft", "cancelled", "closed"])
    async def test_seats_cannot_be_held_on_an_unpublished_event(
        self, app_client: httpx.AsyncClient, status: str
    ) -> None:
        event = make_event(capacity=10, status=status)
        buyer = make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            with pytest.raises(EventNotBookable) as raised:
                await reserve_seats(
                    session,
                    event_id=event["event_id"],
                    tier_id=event["tier_id"],
                    order_id=buyer["order_id"],
                    currency=Currency.CAD,
                    holders=[HolderSpec.linked(buyer["user_id"], buyer["email"])],
                )
            await session.rollback()
        assert raised.value.status == status

    async def test_a_missing_event_is_not_bookable(self, app_client: httpx.AsyncClient) -> None:
        buyer = make_buyer()
        factory = sessions(app_client)
        async with factory() as session:
            with pytest.raises(EventNotBookable):
                await reserve_seats(
                    session,
                    event_id=uuid.uuid4(),
                    tier_id=uuid.uuid4(),
                    order_id=buyer["order_id"],
                    currency=Currency.CAD,
                    holders=[HolderSpec.bearer()],
                )
            await session.rollback()

    async def test_an_empty_party_is_a_programming_error(
        self, app_client: httpx.AsyncClient
    ) -> None:
        event = make_event()
        buyer = make_buyer()
        factory = sessions(app_client)
        async with factory() as session:
            with pytest.raises(ValueError, match="at least one holder"):
                await reserve_seats(
                    session,
                    event_id=event["event_id"],
                    tier_id=event["tier_id"],
                    order_id=buyer["order_id"],
                    currency=Currency.CAD,
                    holders=[],
                )
            await session.rollback()


class TestReleasingSeats:
    async def test_release_frees_the_seat_and_the_guest(
        self, app_client: httpx.AsyncClient
    ) -> None:
        event = make_event(capacity=1)
        first, second = make_buyer(), make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=first["order_id"],
                currency=Currency.CAD,
                holders=[HolderSpec.unlinked("released@example.com", "Released Guest")],
            )
            await session.commit()

        async with factory() as session:
            assert await release_seats(session, first["order_id"]) == 1
            await session.commit()

        # The seat is back, and so is the guest's address — 9a/9b exclude `voided`.
        async with factory() as session:
            assert await seats_taken(session, event["event_id"]) == 0
            await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=second["order_id"],
                currency=Currency.CAD,
                holders=[HolderSpec.unlinked("released@example.com", "Released Guest")],
            )
            await session.commit()

    async def test_releasing_twice_releases_nothing_the_second_time(
        self, app_client: httpx.AsyncClient
    ) -> None:
        event = make_event(capacity=5)
        buyer = make_buyer()
        factory = sessions(app_client)

        async with factory() as session:
            await reserve_seats(
                session,
                event_id=event["event_id"],
                tier_id=event["tier_id"],
                order_id=buyer["order_id"],
                currency=Currency.CAD,
                holders=[HolderSpec.bearer(), HolderSpec.bearer()],
            )
            await session.commit()

        async with factory() as session:
            assert await release_seats(session, buyer["order_id"]) == 2
            await session.commit()
        async with factory() as session:
            assert await release_seats(session, buyer["order_id"]) == 0
            await session.commit()


@pytest.mark.currency
class TestTheCurrencyFKsHold:
    async def test_a_ticket_cannot_be_held_in_a_currency_the_tier_does_not_price(
        self, app_client: httpx.AsyncClient
    ) -> None:
        # Constraint 8, reached through the hold path: the tier is priced in CAD only, so
        # a THB hold has no tier_price row to reference and the composite FK refuses it.
        # Nothing converts; the row is simply unrepresentable.
        event = make_event(capacity=10, currency="CAD")
        buyer = make_buyer(currency="CAD")
        factory = sessions(app_client)

        async with factory() as session:
            with pytest.raises(Exception) as raised:
                await reserve_seats(
                    session,
                    event_id=event["event_id"],
                    tier_id=event["tier_id"],
                    order_id=buyer["order_id"],
                    currency=Currency.THB,
                    holders=[HolderSpec.bearer()],
                )
            await session.rollback()
        assert "currency" in str(raised.value).lower()
