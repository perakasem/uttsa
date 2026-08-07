"""The waitlist: FIFO, the claim window, and who may join (F-EVT-05)."""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from tests.test_events import (
    ADMIN_DSN,
    add_tier,
    create_event,
    idem,
    make_member_row,
    set_price,
)


async def full_event(
    app_client: httpx.AsyncClient, sign_up: Any, *, capacity: int = 1, waitlist: bool = True
) -> tuple[Any, str]:
    """A published, sold-out event with the waitlist enabled."""
    organizer = sign_up(["exec"])
    event_id = await create_event(
        app_client, organizer, capacity=capacity, waitlist_enabled=waitlist
    )
    tier_id = await add_tier(app_client, organizer, event_id)
    await set_price(app_client, organizer, tier_id, "CAD", 1500)
    published = await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))
    assert published.status_code == 200, published.text

    buyer = sign_up(["member"])
    make_member_row(buyer)
    with psycopg.connect(ADMIN_DSN) as admin:
        order_id = uuid.uuid4()
        admin.execute(
            'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
            " gross_minor, amount_due_minor, reference_code)"
            " VALUES (%s, %s, 'event', 'CAD', %s, 1500, 1500, %s)",
            (order_id, buyer.user_id, capacity, f"REF-{order_id.hex[:10]}"),
        )
        for _ in range(capacity):
            admin.execute(
                "INSERT INTO ticket (order_id, event_id, tier_id, currency)"
                " VALUES (%s, %s, %s, 'CAD')",
                (order_id, event_id, tier_id),
            )
        admin.commit()
    return organizer, event_id


def offer_seat(entry_id: str, *, hours: int = 24) -> None:
    """What the maintenance job will do in step 6 — done directly so the claim path can
    be tested before the job that drives it exists."""
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "UPDATE waitlist_entry SET status = 'offered', notified_at = now(),"
            "       claim_expires_at = now() + make_interval(hours => %s)"
            " WHERE id = %s",
            (hours, entry_id),
        )
        admin.commit()


async def join(app_client: httpx.AsyncClient, member: Any, event_id: str) -> httpx.Response:
    return await app_client.post(f"/events/{event_id}/waitlist", headers=idem(member))


class TestJoining:
    async def test_a_member_joins_a_full_event(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)

        response = await join(app_client, member, event_id)
        assert response.status_code == 201
        body = response.json()
        assert body["position"] == 1
        assert body["status"] == "waiting"
        assert body["ahead_of_you"] == 0

    async def test_the_queue_is_fifo(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        organizer, event_id = await full_event(app_client, sign_up)
        joiners = []
        for _ in range(3):
            member = sign_up(["member"])
            make_member_row(member)
            response = await join(app_client, member, event_id)
            assert response.status_code == 201
            joiners.append((member, response.json()["position"]))

        assert [position for _, position in joiners] == [1, 2, 3]

        queue = (
            await app_client.get(f"/exec/events/{event_id}/waitlist", headers=organizer.headers)
        ).json()
        assert [row["position"] for row in queue] == [1, 2, 3]
        assert [row["member_id"] for row in queue] == [str(m.user_id) for m, _ in joiners]

    async def test_ahead_of_you_counts_the_queue_not_the_position(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Positions are monotonic and gapped; "you are number 47" is not what a member
        # needs to know when four people are ahead of them.
        _, event_id = await full_event(app_client, sign_up)
        first = sign_up(["member"])
        make_member_row(first)
        first_entry = (await join(app_client, first, event_id)).json()

        second = sign_up(["member"])
        make_member_row(second)
        await join(app_client, second, event_id)

        # The head leaves; the position numbers do not shift.
        await app_client.delete(f"/events/{event_id}/waitlist", headers=idem(first))
        mine = (await app_client.get("/me/waitlist", headers=second.headers)).json()
        assert mine[0]["position"] == 2
        assert mine[0]["ahead_of_you"] == 0
        assert first_entry["position"] == 1

    async def test_joining_twice_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        await join(app_client, member, event_id)

        again = await join(app_client, member, event_id)
        assert again.status_code == 409
        assert "already on this waitlist" in again.json()["detail"]

    async def test_rejoining_after_leaving_goes_to_the_back(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        await join(app_client, member, event_id)
        await app_client.delete(f"/events/{event_id}/waitlist", headers=idem(member))

        rejoined = await join(app_client, member, event_id)
        assert rejoined.status_code == 201
        assert rejoined.json()["position"] == 2

    async def test_joining_an_event_with_seats_left_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A waitlist for an event you could just register for is a queue for nothing.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, capacity=10, waitlist_enabled=True)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        member = sign_up(["member"])
        make_member_row(member)
        response = await join(app_client, member, event_id)
        assert response.status_code == 409
        assert "seat(s) are still available" in response.json()["detail"]

    async def test_an_event_without_a_waitlist_refuses(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up, waitlist=False)
        member = sign_up(["member"])
        make_member_row(member)
        response = await join(app_client, member, event_id)
        assert response.status_code == 409
        assert "no waitlist" in response.json()["detail"]

    async def test_an_expired_member_cannot_join(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-MEM-05: an expired membership makes the portal read-only.
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "INSERT INTO member (user_id, membership_id, join_date, term_expiry, status)"
                " VALUES (%s, %s, current_date - 400, current_date - 30, 'expired')",
                (member.user_id, f"UT-TEST-{uuid.uuid4().hex[:12]}"),
            )
            admin.commit()

        response = await join(app_client, member, event_id)
        assert response.status_code == 403

    async def test_leaving_when_not_queued_is_404(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        response = await app_client.delete(f"/events/{event_id}/waitlist", headers=idem(member))
        assert response.status_code == 404


class TestVisibilityAppliesToTheWaitlistToo:
    async def test_an_exec_only_events_waitlist_is_404_to_a_member(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-09: joining a queue for an event you may not know exists would disclose it.
        organizer = sign_up(["exec"])
        event_id = await create_event(
            app_client, organizer, capacity=1, waitlist_enabled=True, visibility="exec_only"
        )
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        member = sign_up(["member"])
        make_member_row(member)
        response = await join(app_client, member, event_id)
        assert response.status_code == 404

    async def test_a_drafts_waitlist_is_404_to_a_member(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, waitlist_enabled=True)
        member = sign_up(["member"])
        make_member_row(member)
        assert (await join(app_client, member, event_id)).status_code == 404


class TestClaiming:
    async def test_an_offered_seat_can_be_claimed(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()
        offer_seat(entry["id"])

        response = await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))
        assert response.status_code == 200
        assert response.json()["status"] == "claimed"

    async def test_the_claim_carries_no_quoted_price(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-05 requires price, points and discount to be recomputed at claim time. The
        # way this satisfies it is by never quoting anything that could go stale.
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()
        offer_seat(entry["id"])

        body = (
            await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))
        ).json()
        assert set(body) == {"entry_id", "event_id", "status", "claimed_at"}

    async def test_claiming_twice_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()
        offer_seat(entry["id"])
        await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))

        again = await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))
        assert again.status_code == 409
        assert "already claimed" in again.json()["detail"]

    async def test_a_lapsed_claim_window_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()
        offer_seat(entry["id"], hours=-1)

        response = await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))
        assert response.status_code == 409
        assert "claim window closed" in response.json()["detail"]

    async def test_claiming_without_an_offer_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()

        response = await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))
        assert response.status_code == 409
        assert "no seat has been offered" in response.json()["detail"]

    async def test_another_members_offer_cannot_be_claimed(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        owner = sign_up(["member"])
        make_member_row(owner)
        entry = (await join(app_client, owner, event_id)).json()
        offer_seat(entry["id"])

        thief = sign_up(["member"])
        make_member_row(thief)
        response = await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(thief))
        # 404, not 403: "not yours" and "not there" must read the same, or a member can
        # enumerate other people's queue places.
        assert response.status_code == 404

    async def test_claiming_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()
        offer_seat(entry["id"])
        await app_client.post(f"/waitlist/{entry['id']}/claim", headers=idem(member))

        row = db.execute(
            "SELECT before, after FROM audit_log"
            " WHERE action = 'waitlist.claimed' AND entity_id = %s",
            (entry["id"],),
        ).fetchone()
        assert row is not None
        assert (row[0]["status"], row[1]["status"]) == ("offered", "claimed")


class TestTheExecQueueView:
    async def test_a_member_cannot_read_the_queue(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # It names every other member on the list.
        _, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        assert (
            await app_client.get(f"/exec/events/{event_id}/waitlist", headers=member.headers)
        ).status_code == 403

    async def test_released_entries_leave_the_queue(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        await join(app_client, member, event_id)
        await app_client.delete(f"/events/{event_id}/waitlist", headers=idem(member))

        queue = (
            await app_client.get(f"/exec/events/{event_id}/waitlist", headers=organizer.headers)
        ).json()
        assert queue == []

    async def test_the_queue_shows_a_running_claim_window(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id = await full_event(app_client, sign_up)
        member = sign_up(["member"])
        make_member_row(member)
        entry = (await join(app_client, member, event_id)).json()
        offer_seat(entry["id"])

        queue = (
            await app_client.get(f"/exec/events/{event_id}/waitlist", headers=organizer.headers)
        ).json()
        assert queue[0]["status"] == "offered"
        assert queue[0]["claim_expires_at"] is not None


class TestTheClaimWindowIsPerEvent:
    async def test_an_event_can_shorten_its_claim_window(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A dinner two days out cannot afford to hold a released seat for 24h (F-EVT-05).
        organizer = sign_up(["exec"])
        event_id = await create_event(
            app_client, organizer, waitlist_enabled=True, waitlist_claim_hours=4
        )
        detail = (await app_client.get(f"/events/{event_id}", headers=organizer.headers)).json()
        assert detail["waitlist_claim_hours"] == 4

    async def test_a_zero_hour_window_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        starts = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=14)
        response = await app_client.post(
            "/exec/events",
            json={
                "title_en": "No Window",
                "starts_at": starts.isoformat(),
                "ends_at": (starts + datetime.timedelta(hours=2)).isoformat(),
                "capacity": 10,
                "waitlist_claim_hours": 0,
            },
            headers=idem(organizer),
        )
        assert response.status_code == 422


@pytest.mark.currency
class TestTheWaitlistIsCurrencyAgnostic:
    async def test_joining_a_dual_currency_event_asks_for_no_currency(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A queue place is not a purchase: the buyer picks the currency at checkout
        # (decision D8), and a currency chosen days earlier would be a quote that went
        # stale — exactly what F-EVT-05 says must be recomputed at claim time.
        organizer = sign_up(["exec"])
        event_id = await create_event(
            app_client,
            organizer,
            capacity=1,
            waitlist_enabled=True,
            accepted_currencies=["CAD", "THB"],
        )
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await set_price(app_client, organizer, tier_id, "THB", 35000)
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "INSERT INTO point_value (currency, minor_per_point) VALUES ('THB', 3)"
                " ON CONFLICT (currency) DO NOTHING"
            )
            admin.commit()
        published = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert published.status_code == 200, published.text

        buyer = sign_up(["member"])
        make_member_row(buyer)
        with psycopg.connect(ADMIN_DSN) as admin:
            order_id = uuid.uuid4()
            admin.execute(
                'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
                " gross_minor, amount_due_minor, reference_code)"
                " VALUES (%s, %s, 'event', 'CAD', 1, 1500, 1500, %s)",
                (order_id, buyer.user_id, f"REF-{order_id.hex[:10]}"),
            )
            admin.execute(
                "INSERT INTO ticket (order_id, event_id, tier_id, currency)"
                " VALUES (%s, %s, %s, 'CAD')",
                (order_id, event_id, tier_id),
            )
            admin.commit()

        member = sign_up(["member"])
        make_member_row(member)
        response = await join(app_client, member, event_id)
        assert response.status_code == 201
        assert "currency" not in response.json()
