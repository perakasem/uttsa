"""Hold expiry and waitlist promotion (F-EVT-04, F-EVT-05).

The last chunk 3 gate line lives here: **hold expiry releases seats and promotes the
waitlist head**, in one pass, in that order.

These drive `run_event_maintenance` directly against the real database rather than through
a route, because there is no route: it is a scheduled job, and the thing under test is what
one pass does to the rows.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import psycopg
import pytest

from api.email import EmailMessage
from api.jobs import run_event_maintenance
from tests.test_events import (
    ADMIN_DSN,
    add_tier,
    create_event,
    idem,
    make_member_row,
    set_price,
)


@dataclass
class Recorder:
    """An EmailSender that keeps what it was asked to send."""

    sent: list[EmailMessage]

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)

    def subjects(self) -> list[str]:
        return [m.subject for m in self.sent]


def recorder() -> Recorder:
    return Recorder(sent=[])


async def published_event(
    app_client: httpx.AsyncClient, sign_up: Any, *, capacity: int = 1, waitlist: bool = True
) -> tuple[Any, str, str]:
    organizer = sign_up(["exec"])
    event_id = await create_event(
        app_client, organizer, capacity=capacity, waitlist_enabled=waitlist
    )
    tier_id = await add_tier(app_client, organizer, event_id)
    await set_price(app_client, organizer, tier_id, "CAD", 1500)
    published = await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))
    assert published.status_code == 200, published.text
    return organizer, event_id, tier_id


def place_order(
    buyer: Any,
    event_id: str,
    tier_id: str,
    *,
    status: str = "awaiting_payment",
    hold_hours: float | None = -1,
    seats: int = 1,
) -> str:
    """An order holding `seats` seats. `hold_hours` is relative to now; negative = lapsed.

    `hold_expires_at=None` is the `pending_verification` shape: proof uploaded, seats held
    indefinitely until a finance officer decides (F-EVT-04).
    """
    order_id = uuid.uuid4()
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
            "  gross_minor, amount_due_minor, reference_code, status, hold_expires_at)"
            " VALUES (%s, %s, 'event', 'CAD', %s, 1500, 1500, %s, %s::order_status,"
            "         CASE WHEN %s::float IS NULL THEN NULL"
            "              ELSE now() + make_interval(secs => %s::float * 3600) END)",
            (
                order_id,
                buyer.user_id,
                seats,
                f"REF-{order_id.hex[:10]}",
                status,
                hold_hours,
                hold_hours,
            ),
        )
        for _ in range(seats):
            admin.execute(
                "INSERT INTO ticket (order_id, event_id, tier_id, currency)"
                " VALUES (%s, %s, %s, 'CAD')",
                (order_id, event_id, tier_id),
            )
        admin.commit()
    return str(order_id)


def join_queue(event_id: str, member: Any, position: int) -> str:
    entry_id = uuid.uuid4()
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO waitlist_entry (id, event_id, member_id, position)"
            " VALUES (%s, %s, %s, %s)",
            (entry_id, event_id, member.user_id, position),
        )
        admin.commit()
    return str(entry_id)


def entry_state(entry_id: str) -> tuple[str, datetime.datetime | None, datetime.datetime | None]:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            "SELECT status::text, claim_expires_at, notified_at FROM waitlist_entry WHERE id = %s",
            (entry_id,),
        ).fetchone()
    assert row is not None
    return row


def order_status(order_id: str) -> str:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            'SELECT status::text FROM "order" WHERE id = %s', (order_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


def seats_taken(event_id: str) -> int:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            "SELECT count(*) FROM ticket WHERE event_id = %s AND status <> 'voided'",
            (event_id,),
        ).fetchone()
    assert row is not None
    return int(row[0])


async def run_pass(app_client: httpx.AsyncClient, sender: Recorder) -> Any:
    """One maintenance pass on the app's own engine, committed."""
    application = app_client.fastapi  # type: ignore[attr-defined]
    factory = application.state.session_factory
    async with factory() as session:
        report = await run_event_maintenance(session, sender, application.state.settings)
        await session.commit()
    return report


class TestTheGate:
    async def test_hold_expiry_releases_seats_and_promotes_the_waitlist_head(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE. One pass: the lapsed hold releases its seat, and the head of the queue
        # is offered that seat and told about it.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)

        buyer = sign_up(["member"])
        make_member_row(buyer)
        order_id = place_order(buyer, event_id, tier_id, hold_hours=-1)
        assert seats_taken(event_id) == 1

        head = sign_up(["member"])
        make_member_row(head)
        entry_id = join_queue(event_id, head, position=1)

        sender = recorder()
        report = await run_pass(app_client, sender)

        assert report.holds_expired == 1
        assert report.seats_released == 1
        assert report.offers_made == 1

        assert order_status(order_id) == "expired"
        assert seats_taken(event_id) == 0

        status, claim_expires_at, notified_at = entry_state(entry_id)
        assert status == "offered"
        assert claim_expires_at is not None
        assert notified_at is not None

        assert any("A seat is available" in s for s in sender.subjects())

    async def test_the_offer_goes_to_the_head_not_to_everyone(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # One seat freed, one offer made. Offering it to the whole queue would have three
        # people racing for a seat two of them cannot have.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, hold_hours=-1)

        entries = []
        for position in (1, 2, 3):
            member = sign_up(["member"])
            make_member_row(member)
            entries.append(join_queue(event_id, member, position))

        report = await run_pass(app_client, recorder())
        assert report.offers_made == 1
        assert [entry_state(e)[0] for e in entries] == ["offered", "waiting", "waiting"]

    async def test_two_freed_seats_produce_two_offers(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up, capacity=2)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        # An order holds ticket_count seats, so releasing it frees both.
        place_order(buyer, event_id, tier_id, hold_hours=-1, seats=2)

        entries = []
        for position in (1, 2, 3):
            member = sign_up(["member"])
            make_member_row(member)
            entries.append(join_queue(event_id, member, position))

        report = await run_pass(app_client, recorder())
        assert (report.seats_released, report.offers_made) == (2, 2)
        assert [entry_state(e)[0] for e in entries] == ["offered", "offered", "waiting"]


class TestPendingVerificationIsNeverTouched:
    async def test_a_pending_verification_order_keeps_its_seats(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-04: proof uploaded means the seats are held indefinitely until a finance
        # officer decides. Expiring one would release the seats of somebody who has paid.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        order_id = place_order(
            buyer, event_id, tier_id, status="pending_verification", hold_hours=None
        )

        report = await run_pass(app_client, recorder())
        assert report.holds_expired == 0
        assert order_status(order_id) == "pending_verification"
        assert seats_taken(event_id) == 1

    async def test_it_survives_even_with_a_long_lapsed_hold_timestamp(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Belt to the null hold_expires_at's braces: the status filter alone must be enough,
        # because a stale timestamp left behind by an earlier state is exactly the kind of
        # row that outlives the assumption it was written under.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        order_id = place_order(
            buyer, event_id, tier_id, status="pending_verification", hold_hours=-500
        )

        report = await run_pass(app_client, recorder())
        assert report.holds_expired == 0
        assert order_status(order_id) == "pending_verification"

    async def test_a_hold_that_has_not_lapsed_yet_is_left_alone(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        order_id = place_order(buyer, event_id, tier_id, hold_hours=6)

        report = await run_pass(app_client, recorder())
        assert report.holds_expired == 0
        assert order_status(order_id) == "awaiting_payment"


class TestOffersLapse:
    async def test_a_lapsed_offer_passes_to_the_next_in_line(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Both halves in a single pass: the first offer expires and the second is made.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, hold_hours=-1)

        first = sign_up(["member"])
        make_member_row(first)
        first_entry = join_queue(event_id, first, position=1)
        second = sign_up(["member"])
        make_member_row(second)
        second_entry = join_queue(event_id, second, position=2)

        # Pass one: the seat is freed and offered to the head.
        await run_pass(app_client, recorder())
        assert entry_state(first_entry)[0] == "offered"

        # The head sits on it until the window closes.
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE waitlist_entry SET claim_expires_at = now() - interval '1 minute'"
                " WHERE id = %s",
                (first_entry,),
            )
            admin.commit()

        report = await run_pass(app_client, recorder())
        assert (report.offers_lapsed, report.offers_made) == (1, 1)
        assert entry_state(first_entry)[0] == "expired"
        assert entry_state(second_entry)[0] == "offered"

    async def test_a_live_offer_is_not_re_offered(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # An outstanding offer holds the seat. Without counting it, every pass would offer
        # the same seat to the next person too.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, hold_hours=-1)

        first = sign_up(["member"])
        make_member_row(first)
        join_queue(event_id, first, position=1)
        second = sign_up(["member"])
        make_member_row(second)
        second_entry = join_queue(event_id, second, position=2)

        await run_pass(app_client, recorder())
        report = await run_pass(app_client, recorder())

        assert report.offers_made == 0
        assert entry_state(second_entry)[0] == "waiting"

    async def test_a_claimed_offer_still_holds_its_seat(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A claim is on its way to becoming an order (chunk 4). Re-offering the seat under
        # them would let two people check out for one place.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, hold_hours=-1)

        first = sign_up(["member"])
        make_member_row(first)
        first_entry = join_queue(event_id, first, position=1)
        second = sign_up(["member"])
        make_member_row(second)
        second_entry = join_queue(event_id, second, position=2)

        await run_pass(app_client, recorder())
        claimed = await app_client.post(f"/waitlist/{first_entry}/claim", headers=idem(first))
        assert claimed.status_code == 200, claimed.text

        report = await run_pass(app_client, recorder())
        assert report.offers_made == 0
        assert entry_state(second_entry)[0] == "waiting"


class TestPromotionScope:
    async def test_a_full_event_promotes_nobody(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, status="pending_verification", hold_hours=None)

        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)

        report = await run_pass(app_client, recorder())
        assert report.offers_made == 0
        assert entry_state(entry_id)[0] == "waiting"

    async def test_a_cancelled_events_queue_is_not_promoted(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, tier_id = await published_event(app_client, sign_up, capacity=5)
        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)

        await app_client.post(f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer))
        report = await run_pass(app_client, recorder())
        assert report.offers_made == 0
        # Cancellation already released the queue; the job must not resurrect it.
        assert entry_state(entry_id)[0] == "released"

    async def test_a_finished_events_queue_is_not_promoted(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Offering a seat to something that already happened is worse than silence.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up, capacity=5)
        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE event SET starts_at = now() - interval '2 days',"
                "                 ends_at = now() - interval '1 day' WHERE id = %s",
                (event_id,),
            )
            admin.commit()

        report = await run_pass(app_client, recorder())
        assert report.offers_made == 0
        assert entry_state(entry_id)[0] == "waiting"

    async def test_the_per_event_claim_window_is_used(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-05's window is config, and per event: a dinner two days out cannot hold a
        # released seat for a full day.
        organizer = sign_up(["exec"])
        event_id = await create_event(
            app_client, organizer, capacity=5, waitlist_enabled=True, waitlist_claim_hours=4
        )
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)

        await run_pass(app_client, recorder())
        _status, claim_expires_at, _notified = entry_state(entry_id)
        assert claim_expires_at is not None
        remaining = claim_expires_at - datetime.datetime.now(datetime.UTC)
        assert datetime.timedelta(hours=3, minutes=50) < remaining <= datetime.timedelta(hours=4)


class TestNotificationsAndAudit:
    async def test_the_buyer_of_an_expired_hold_is_told(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, hold_hours=-1)

        sender = recorder()
        await run_pass(app_client, sender)
        expiry_notice = next(m for m in sender.sent if "has expired" in m.subject)
        assert expiry_notice.to == buyer.email

    async def test_the_expiry_notice_quotes_no_amount(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The order is gone. Naming a figure the member no longer owes invites them to pay.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        place_order(buyer, event_id, tier_id, hold_hours=-1)

        sender = recorder()
        await run_pass(app_client, sender)
        notice = next(m for m in sender.sent if "has expired" in m.subject)
        assert "$" not in notice.body
        assert "1500" not in notice.body

    async def test_the_offer_email_states_the_deadline(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up, capacity=5)
        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)

        sender = recorder()
        await run_pass(app_client, sender)
        offer = next(m for m in sender.sent if "A seat is available" in m.subject)
        assert offer.to == waiter.email
        assert "claim it by" in offer.subject.lower()
        assert entry_id in offer.body

    async def test_notified_at_is_stamped_after_the_send(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A provider outage must leave the offer visibly un-notified rather than a claim
        # window quietly burning down for someone who was never told it started.
        _organizer, event_id, tier_id = await published_event(app_client, sign_up, capacity=5)
        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)

        class Broken:
            async def send(self, message: EmailMessage) -> None:
                raise RuntimeError("provider down")

        application = app_client.fastapi  # type: ignore[attr-defined]
        factory = application.state.session_factory
        with pytest.raises(RuntimeError):
            async with factory() as session:
                await run_event_maintenance(session, Broken(), application.state.settings)  # type: ignore[arg-type]
                await session.commit()

        assert entry_state(entry_id) == ("waiting", None, None)

    async def test_every_transition_is_audited_as_a_system_action(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up)
        buyer = sign_up(["member"])
        make_member_row(buyer)
        order_id = place_order(buyer, event_id, tier_id, hold_hours=-1)
        waiter = sign_up(["member"])
        make_member_row(waiter)
        entry_id = join_queue(event_id, waiter, position=1)

        await run_pass(app_client, recorder())

        expiry = db.execute(
            "SELECT source, before, after FROM audit_log"
            " WHERE action = 'order.hold_expired' AND entity_id = %s",
            (order_id,),
        ).fetchone()
        assert expiry is not None
        assert expiry[0] == "system"
        assert (expiry[1]["status"], expiry[2]["status"]) == ("awaiting_payment", "expired")

        offer = db.execute(
            "SELECT source, before, after FROM audit_log"
            " WHERE action = 'waitlist.seat_offered' AND entity_id = %s",
            (entry_id,),
        ).fetchone()
        assert offer is not None
        assert offer[0] == "system"
        assert (offer[1]["status"], offer[2]["status"]) == ("waiting", "offered")


class TestAnEmptyPassIsQuiet:
    async def test_nothing_due_sends_nothing(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _organizer, event_id, tier_id = await published_event(app_client, sign_up, capacity=5)
        sender = recorder()
        report = await run_pass(app_client, sender)
        assert report.offers_made >= 0
        # No queue on this event, so nothing about it went out.
        assert not [m for m in sender.sent if event_id in m.body]
