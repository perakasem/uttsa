"""A waitlist claim becoming an order (`F-EVT-05`), and the seat leak that closes.

Chunk 3 left a hole it named in `api/jobs.py`: `_promote_one_event` counts `claimed`
against capacity, because a claim holds a seat that has no ticket behind it yet — but
nothing converted a claim into an order and nothing expired one. A member who clicked
"claim" and closed the tab took a seat out of circulation permanently.

Two changes close it, and both are tested here: the claim route re-stamps
`claim_expires_at` so it means "deadline to check out", and the maintenance job sweeps
`claimed` alongside `offered`.

**Open, found while writing these tests, not fixed here.** `POST /events/{id}/waitlist`
refuses to enqueue anyone while `count(non-voided tickets) < capacity`, counting tickets
only. `_promote_one_event` counts outstanding `offered`/`claimed` entries as well. So a
seat that is reserved for a member who has been offered it reads as *available* to the join
guard, which tells the next member "1 seat is still available — register instead" — and
registering would take that seat out from under the offered member. It predates chunk 4 and
is out of its plan, so the helper below simply enqueues everyone before a seat is freed.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg

from api import jobs
from tests.test_checkout import bookable_event, buyer_with, order
from tests.test_events import ADMIN_DSN, idem, make_member_row


def fill(event_id: str, tier_id: str, seats: int) -> None:
    """Take every seat with a committed order, so the event is genuinely full."""
    with psycopg.connect(ADMIN_DSN) as admin:
        user_id, order_id = uuid.uuid4(), uuid.uuid4()
        tag = uuid.uuid4().hex[:10]
        admin.execute(
            "INSERT INTO users (id, name_en, email, roles)"
            " VALUES (%s, %s, %s, '{member}'::user_role[])",
            (user_id, f"Filler {tag}", f"filler-{tag}@example.com"),
        )
        admin.execute(
            "INSERT INTO member (user_id, membership_id, join_date, term_expiry)"
            " VALUES (%s, %s, current_date, current_date + 200)",
            (user_id, f"UT-F-{tag}"),
        )
        admin.execute(
            'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
            " gross_minor, discount_minor, amount_due_minor, reference_code)"
            " VALUES (%s,%s,'event','CAD',%s,2000,0,2000,%s)",
            (order_id, user_id, seats, f"REF-{order_id.hex[:10]}"),
        )
        for _ in range(seats):
            admin.execute(
                "INSERT INTO ticket (order_id, event_id, tier_id, currency)"
                " VALUES (%s,%s,%s,'CAD')",
                (order_id, event_id, tier_id),
            )
        admin.commit()


def entry_row(entry_id: str) -> Any:
    with psycopg.connect(ADMIN_DSN) as admin:
        return admin.execute(
            "SELECT status::text, order_id, claim_expires_at FROM waitlist_entry WHERE id = %s",
            (entry_id,),
        ).fetchone()


def free_a_seat(event_id: str) -> None:
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "UPDATE ticket SET status = 'voided' WHERE id = ("
            "  SELECT id FROM ticket WHERE event_id = %s AND status <> 'voided' LIMIT 1)",
            (event_id,),
        )
        admin.commit()


async def run_maintenance(app_client: httpx.AsyncClient) -> Any:
    factory = app_client.fastapi.state.session_factory  # type: ignore[attr-defined]
    settings = app_client.fastapi.state.settings  # type: ignore[attr-defined]
    sender = app_client.fastapi.state.email_sender  # type: ignore[attr-defined]
    async with factory() as session:
        await session.begin()
        report = await jobs.run_event_maintenance(session, sender, settings)
        await session.commit()
    return report


def _second_entry_id(event_id: str, first_entry: str) -> str:
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            "SELECT id FROM waitlist_entry WHERE event_id = %s AND id <> %s ORDER BY position",
            (event_id, first_entry),
        ).fetchone()
    assert row is not None
    return str(row[0])


async def joined_and_offered(
    app_client: httpx.AsyncClient,
    sign_up: Any,
    *,
    capacity: int = 1,
    second_joiner: bool = False,
) -> tuple[str, str, Any, str]:
    """A full event with one member offered the next free seat.

    Everyone joins **before** a seat is freed. The join guard refuses a waitlist while any
    seat is un-ticketed, and it counts tickets only — so a seat reserved by an outstanding
    offer reads as available to it. See the note in this module's docstring.
    """
    _, event_id, tier_id = await bookable_event(
        app_client, sign_up, capacity=capacity, price=2000, waitlist_enabled=True
    )
    fill(event_id, tier_id, capacity)

    member = sign_up(["member"])
    make_member_row(member)
    joined = await app_client.post(f"/events/{event_id}/waitlist", headers=idem(member))
    assert joined.status_code == 201, joined.text
    entry_id = joined.json()["id"]

    if second_joiner:
        follower = sign_up(["member"])
        make_member_row(follower)
        second = await app_client.post(f"/events/{event_id}/waitlist", headers=idem(follower))
        assert second.status_code == 201, second.text

    free_a_seat(event_id)
    await run_maintenance(app_client)
    assert entry_row(entry_id)[0] == "offered"
    return event_id, tier_id, member, entry_id


class TestClaimingGivesItsOwnDeadline:
    async def test_claiming_restamps_the_window(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Before chunk 4 the claim inherited the offer's deadline and then sat there
        # forever, because nothing ever looked at a `claimed` row again.
        event_id, _, member, entry_id = await joined_and_offered(app_client, sign_up)
        before = entry_row(entry_id)[2]

        claimed = await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        assert claimed.status_code == 200, claimed.text

        status, order_id, after = entry_row(entry_id)
        assert status == "claimed"
        assert order_id is None
        # A fresh window, measured from the claim rather than from the offer.
        assert after > before

    async def test_an_abandoned_claim_lapses_and_the_seat_returns(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE hole chunk 3 left open. Claim, walk away, and the seat must come back.
        event_id, _, member, entry_id = await joined_and_offered(app_client, sign_up)
        assert (
            await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        ).status_code == 200

        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE waitlist_entry SET claim_expires_at = now() - interval '1h' WHERE id = %s",
                (entry_id,),
            )
            admin.commit()

        report = await run_maintenance(app_client)
        assert report.offers_lapsed >= 1
        assert entry_row(entry_id)[0] == "expired"

    async def test_the_lapsed_seat_is_offered_to_the_next_in_line(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Both join while the event is genuinely full — which is the only time the join
        # guard permits it, and the realistic order of events besides.
        event_id, _, first, first_entry = await joined_and_offered(
            app_client, sign_up, second_joiner=True
        )
        second_entry = _second_entry_id(event_id, first_entry)

        assert (
            await app_client.post(f"/waitlist/{first_entry}/claim", headers=idem(first))
        ).status_code == 200
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE waitlist_entry SET claim_expires_at = now() - interval '1h' WHERE id = %s",
                (first_entry,),
            )
            admin.commit()

        await run_maintenance(app_client)
        assert entry_row(first_entry)[0] == "expired"
        # The `outstanding` count excludes `expired`, so the seat is free again with no
        # change to the promotion logic itself.
        assert entry_row(second_entry)[0] == "offered"

    async def test_the_lapse_audit_records_the_status_it_came_from(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # RETURNING on an UPDATE yields the NEW row, so a naive implementation records
        # every lapse as expired -> expired and the trail says nothing.
        event_id, _, member, entry_id = await joined_and_offered(app_client, sign_up)
        assert (
            await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        ).status_code == 200
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE waitlist_entry SET claim_expires_at = now() - interval '1h' WHERE id = %s",
                (entry_id,),
            )
            admin.commit()
        await run_maintenance(app_client)

        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT before ->> 'status' FROM audit_log"
                " WHERE action = 'waitlist.offer_lapsed' AND entity_id = %s",
                (entry_id,),
            ).fetchone()
        assert row is not None and row[0] == "claimed"


class TestConvertingAClaimIntoAnOrder:
    async def test_a_claim_becomes_an_order(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        assert (
            await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        ).status_code == 200

        created = await order(app_client, member, event_id, tier_id, waitlist_entry_id=entry_id)
        assert created.status_code == 201, created.text

        status, order_id, _ = entry_row(entry_id)
        assert status == "converted"
        assert str(order_id) == created.json()["id"]

    async def test_a_converted_entry_stops_counting_against_capacity(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The ticket rows now hold the seat. Counting the entry as well would reserve it
        # twice and under-offer the rest of the queue.
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        await order(app_client, member, event_id, tier_id, waitlist_entry_id=entry_id)

        with psycopg.connect(ADMIN_DSN) as admin:
            outstanding = admin.execute(
                "SELECT count(*) FROM waitlist_entry"
                " WHERE event_id = %s AND status IN ('offered','claimed')",
                (event_id,),
            ).fetchone()
            seats = admin.execute(
                "SELECT count(*) FROM ticket WHERE event_id = %s AND status <> 'voided'",
                (event_id,),
            ).fetchone()
        assert outstanding is not None and outstanding[0] == 0
        assert seats is not None and seats[0] == 1

    async def test_the_price_is_recomputed_at_claim_time(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-05: "price, points, and discount recomputed at claim time". The quote runs
        # when the order is created, so an edit between offer and claim is picked up.
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE tier_price SET amount_minor = 3300 WHERE tier_id = %s AND currency = 'CAD'",
                (tier_id,),
            )
            admin.commit()

        created = await order(app_client, member, event_id, tier_id, waitlist_entry_id=entry_id)
        assert created.status_code == 201, created.text
        assert created.json()["amount_due"] == {"minor": 3300, "currency": "CAD"}

    async def test_someone_elses_claim_cannot_be_used(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))

        thief = buyer_with(sign_up)
        response = await order(app_client, thief, event_id, tier_id, waitlist_entry_id=entry_id)
        assert response.status_code == 400
        assert "not yours" in response.json()["detail"]

    async def test_an_unclaimed_entry_cannot_be_converted(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        # Still `offered` — the member never clicked claim.
        response = await order(app_client, member, event_id, tier_id, waitlist_entry_id=entry_id)
        assert response.status_code == 400
        assert "offered" in response.json()["detail"]

    async def test_an_expired_claim_cannot_be_converted(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE waitlist_entry SET claim_expires_at = now() - interval '1h' WHERE id = %s",
                (entry_id,),
            )
            admin.commit()

        response = await order(app_client, member, event_id, tier_id, waitlist_entry_id=entry_id)
        assert response.status_code == 400
        assert "expired" in response.json()["detail"]

    async def test_a_failed_conversion_leaves_the_claim_alone(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The claim and the order move together or not at all: a claim marked `converted`
        # with no order behind it is the original bug wearing a different name.
        event_id, tier_id, member, entry_id = await joined_and_offered(app_client, sign_up)
        await app_client.post(f"/waitlist/{entry_id}/claim", headers=idem(member))

        refused = await order(
            app_client,
            member,
            event_id,
            tier_id,
            waitlist_entry_id=entry_id,
            guests=[{"email": "nobody@example.com", "name": "A Guest"}],
        )
        assert refused.status_code == 400  # no permission affirmation

        status, order_id, _ = entry_row(entry_id)
        assert status == "claimed"
        assert order_id is None
