"""Event management and visibility (F-EVT-01..11).

Two chunk 3 gate lines live here: **publishing an event with a tier missing a THB price
fails with a clear error**, and **a member fetching an `exec_only` event by ID gets 404**.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from api.middleware.idempotency import IDEMPOTENCY_HEADER

ADMIN_DSN = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"


def idem(user: Any) -> dict[str, str]:
    return {**user.headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())}


def make_member_row(user: Any) -> None:
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO member (user_id, membership_id, join_date, term_expiry)"
            " VALUES (%s, %s, current_date, %s)",
            (
                user.user_id,
                f"UT-TEST-{uuid.uuid4().hex[:12]}",
                datetime.date.today() + datetime.timedelta(days=200),
            ),
        )
        admin.commit()


def set_point_values(*currencies: str) -> None:
    """Configure point_value for exactly these currencies (F-EVT-11)."""
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute("DELETE FROM point_value")
        for currency in currencies:
            admin.execute(
                "INSERT INTO point_value (currency, minor_per_point) VALUES (%s::currency, 1)",
                (currency,),
            )
        admin.commit()


@pytest.fixture(autouse=True)
def point_values_configured() -> Any:
    """Both currencies configured by default; individual tests narrow it.

    Restored afterwards because point_value is global config and a test that leaves THB
    unset would fail every later publish for a reason with nothing to do with itself.
    """
    set_point_values("CAD", "THB")
    yield
    set_point_values("CAD")


def event_body(**overrides: Any) -> dict[str, Any]:
    starts = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=14)
    return {
        "title_en": "Songkran Social",
        "starts_at": starts.isoformat(),
        "ends_at": (starts + datetime.timedelta(hours=3)).isoformat(),
        "capacity": 50,
        **overrides,
    }


async def create_event(client: httpx.AsyncClient, exec_user: Any, **overrides: Any) -> str:
    response = await client.post(
        "/exec/events", json=event_body(**overrides), headers=idem(exec_user)
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def add_tier(
    client: httpx.AsyncClient,
    exec_user: Any,
    event_id: str,
    name: str = "General",
    *,
    excluded: list[str] | None = None,
) -> str:
    response = await client.post(
        f"/exec/events/{event_id}/tiers",
        json={"name": name, "excluded_currencies": excluded or []},
        headers=idem(exec_user),
    )
    assert response.status_code == 201, response.text
    return str(next(t["id"] for t in response.json()["tiers"] if t["name"] == name))


async def set_price(
    client: httpx.AsyncClient, exec_user: Any, tier_id: str, currency: str, minor: int
) -> httpx.Response:
    return await client.put(
        f"/exec/tiers/{tier_id}/prices/{currency}",
        json={"amount_minor": minor},
        headers=idem(exec_user),
    )


class TestCreateAndEdit:
    async def test_an_event_is_created_as_a_draft(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        response = await app_client.post("/exec/events", json=event_body(), headers=idem(organizer))
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "draft"
        assert body["published_at"] is None
        # §6.2: CAD-only is the default; THB is a deliberate per-event opt-in.
        assert body["accepted_currencies"] == ["CAD"]

    async def test_creation_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        row = db.execute(
            "SELECT actor_id, after FROM audit_log"
            " WHERE action = 'event.created' AND entity_id = %s",
            (event_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == organizer.user_id
        assert row[1]["status"] == "draft"

    async def test_ends_before_starts_is_rejected(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        starts = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=14)
        response = await app_client.post(
            "/exec/events",
            json=event_body(
                starts_at=starts.isoformat(),
                ends_at=(starts - datetime.timedelta(hours=1)).isoformat(),
            ),
            headers=idem(organizer),
        )
        assert response.status_code == 400

    async def test_an_edit_records_before_and_after(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, capacity=50)
        response = await app_client.patch(
            f"/exec/events/{event_id}", json={"capacity": 80}, headers=idem(organizer)
        )
        assert response.status_code == 200
        assert response.json()["capacity"] == 80

        row = db.execute(
            "SELECT before, after FROM audit_log WHERE action = 'event.updated' AND entity_id = %s",
            (event_id,),
        ).fetchone()
        assert row is not None
        assert (row[0]["capacity"], row[1]["capacity"]) == (50, 80)

    async def test_capacity_is_editable_after_publish(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-02: editing price, points and capacity after publish is allowed and audited.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 2500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        response = await app_client.patch(
            f"/exec/events/{event_id}", json={"capacity": 120}, headers=idem(organizer)
        )
        assert response.status_code == 200
        assert response.json()["capacity"] == 120


class TestPublishIsGatedOnTheMatrix:
    async def test_a_tier_missing_its_thb_price_blocks_publish(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE. Event accepts CAD and THB; the tier is priced in CAD only.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        tier_id = await add_tier(app_client, organizer, event_id, "Early bird")
        await set_price(app_client, organizer, tier_id, "CAD", 1500)

        response = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert response.status_code == 400
        blockers = response.json()["detail"]["publish_blockers"]
        assert blockers == [
            "tier 'Early bird' has no THB price — enter one, or exclude THB from this tier"
        ]

    async def test_the_event_stays_a_draft_after_a_refused_publish(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        detail = (await app_client.get(f"/events/{event_id}", headers=organizer.headers)).json()
        assert detail["status"] == "draft"

    async def test_a_complete_matrix_publishes(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await set_price(app_client, organizer, tier_id, "THB", 35000)

        response = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "published"

    async def test_excluding_thb_publishes_without_a_thb_price(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # PRD §6.2's worked example: a Guest tier priced in CAD only is a valid event.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        general = await add_tier(app_client, organizer, event_id, "General")
        guest = await add_tier(app_client, organizer, event_id, "Guest", excluded=["THB"])
        await set_price(app_client, organizer, general, "CAD", 1500)
        await set_price(app_client, organizer, general, "THB", 35000)
        await set_price(app_client, organizer, guest, "CAD", 2500)

        response = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert response.status_code == 200, response.text

    async def test_enabling_thb_without_a_point_value_blocks_publish(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-11: otherwise a member picks THB, applies points, and hits a null rate.
        set_point_values("CAD")
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await set_price(app_client, organizer, tier_id, "THB", 35000)

        response = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert response.status_code == 400
        blockers = response.json()["detail"]["publish_blockers"]
        assert len(blockers) == 1
        assert "point_value[THB] is not configured" in blockers[0]

    async def test_an_event_with_no_tier_blocks_publish(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        response = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert response.status_code == 400
        assert "no ticket tier" in response.json()["detail"]["publish_blockers"][0]

    async def test_publishing_twice_is_a_conflict(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        again = await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))
        assert again.status_code == 409

    async def test_publish_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # F-EVT-01: publishing is a distinct, audited action.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        row = db.execute(
            "SELECT before, after FROM audit_log"
            " WHERE action = 'event.published' AND entity_id = %s",
            (event_id,),
        ).fetchone()
        assert row is not None
        assert (row[0]["status"], row[1]["status"]) == ("draft", "published")

    async def test_the_blocker_list_is_visible_before_clicking_publish(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The editor shows the remaining work rather than making an exec discover it.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        await add_tier(app_client, organizer, event_id, "Early bird")
        detail = (await app_client.get(f"/events/{event_id}", headers=organizer.headers)).json()
        assert len(detail["publish_blockers"]) == 2


class TestVisibility:
    async def test_a_member_fetching_an_exec_only_event_gets_404(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE. F-EVT-09: 404, never 403 — its existence is not disclosed.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, visibility="exec_only")
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        member = sign_up(["member"])
        make_member_row(member)
        response = await app_client.get(f"/events/{event_id}", headers=member.headers)
        assert response.status_code == 404
        assert response.status_code != 403

    async def test_an_exec_only_event_is_absent_from_the_member_list(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, visibility="exec_only")
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        member = sign_up(["member"])
        make_member_row(member)
        listed = (await app_client.get("/events", headers=member.headers)).json()
        assert event_id not in [e["id"] for e in listed]

    async def test_an_exec_sees_their_own_exec_only_event(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, visibility="exec_only")
        response = await app_client.get(f"/events/{event_id}", headers=organizer.headers)
        assert response.status_code == 200

    async def test_a_draft_is_invisible_to_a_member(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-01: drafts are invisible to members — also a 404, for the same reason.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        member = sign_up(["member"])
        make_member_row(member)
        assert (
            await app_client.get(f"/events/{event_id}", headers=member.headers)
        ).status_code == 404

    async def test_a_published_members_only_event_is_visible(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

        member = sign_up(["member"])
        make_member_row(member)
        response = await app_client.get(f"/events/{event_id}", headers=member.headers)
        assert response.status_code == 200
        # Blockers are exec work-in-progress; a member has no business seeing them.
        assert response.json()["publish_blockers"] == []


class TestRoleSeparation:
    async def test_a_finance_officer_cannot_create_an_event(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # §10, deliberately: an exec sets the price, a finance officer confirms the money.
        officer = sign_up(["finance_officer"])
        response = await app_client.post("/exec/events", json=event_body(), headers=idem(officer))
        assert response.status_code == 403

    async def test_a_member_cannot_create_an_event(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member = sign_up(["member"])
        response = await app_client.post("/exec/events", json=event_body(), headers=idem(member))
        assert response.status_code == 403

    async def test_an_admin_can(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        admin = sign_up(["admin"])
        response = await app_client.post("/exec/events", json=event_body(), headers=idem(admin))
        assert response.status_code == 201

    async def test_an_unauthenticated_caller_gets_401(self, app_client: httpx.AsyncClient) -> None:
        response = await app_client.post("/exec/events", json=event_body())
        assert response.status_code == 401


@pytest.mark.currency
class TestThePriceMatrixIsHandEntered:
    async def test_each_cell_is_set_independently(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Two calls, two currencies, no derivation. The endpoint takes one cell precisely
        # so no caller can hand it a list and have the second computed from the first.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        response = await set_price(app_client, organizer, tier_id, "THB", 35000)

        prices = {p["currency"]: p["minor"] for p in response.json()["tiers"][0]["prices"]}
        assert prices == {"CAD": 1500, "THB": 35000}

    async def test_a_price_is_always_returned_with_its_currency(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # §6.2: any view rendering a money figure without a currency label is a bug.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        response = await set_price(app_client, organizer, tier_id, "CAD", 1500)
        price = response.json()["tiers"][0]["prices"][0]
        assert set(price) == {"minor", "currency"}

    async def test_setting_a_price_is_audited_with_its_currency(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await set_price(app_client, organizer, tier_id, "CAD", 2000)

        row = db.execute(
            "SELECT before, after FROM audit_log"
            " WHERE action = 'event.price_set' AND entity_id = %s AND before IS NOT NULL",
            (tier_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == {"currency": "CAD", "amount_minor": 1500}
        assert row[1] == {"currency": "CAD", "amount_minor": 2000}

    async def test_clearing_a_price_a_ticket_uses_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # Constraint 8's composite FK points at this row. Removing it would orphan a
        # ticket's currency, which is the state the whole schema exists to prevent.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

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

        response = await app_client.delete(
            f"/exec/tiers/{tier_id}/prices/CAD", headers=idem(organizer)
        )
        assert response.status_code == 409


class TestCancellation:
    async def _published_event_with_a_holder(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> tuple[Any, str, Any]:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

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
                "INSERT INTO ticket (order_id, event_id, tier_id, holder_user_id,"
                "                    holder_email, currency)"
                " VALUES (%s, %s, %s, %s, %s, 'CAD')",
                (order_id, event_id, tier_id, buyer.user_id, buyer.email),
            )
            admin.commit()
        return organizer, event_id, buyer

    async def test_cancelling_voids_tickets_and_notifies_the_holder(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer, event_id, _buyer = await self._published_event_with_a_holder(app_client, sign_up)
        response = await app_client.post(
            f"/exec/events/{event_id}/cancel",
            json={"reason": "venue flooded"},
            headers=idem(organizer),
        )
        assert response.status_code == 200
        body = response.json()
        assert body["tickets_voided"] == 1
        assert body["holders_notified"] == 1

        statuses = db.execute(
            "SELECT DISTINCT status::text FROM ticket WHERE event_id = %s", (event_id,)
        ).fetchall()
        assert statuses == [("voided",)]

    async def test_cancelling_releases_the_seats(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, _ = await self._published_event_with_a_holder(app_client, sign_up)
        await app_client.post(f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer))
        detail = (await app_client.get(f"/events/{event_id}", headers=organizer.headers)).json()
        assert detail["seats_taken"] == 0

    async def test_cancelling_releases_the_waitlist(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, _ = await self._published_event_with_a_holder(app_client, sign_up)
        waiter = sign_up(["member"])
        make_member_row(waiter)
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "INSERT INTO waitlist_entry (event_id, member_id, position) VALUES (%s, %s, 1)",
                (event_id, waiter.user_id),
            )
            admin.commit()

        response = await app_client.post(
            f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer)
        )
        assert response.json()["waitlist_released"] == 1

    async def test_cancellation_is_audited_with_the_reason(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer, event_id, _ = await self._published_event_with_a_holder(app_client, sign_up)
        await app_client.post(
            f"/exec/events/{event_id}/cancel",
            json={"reason": "speaker withdrew"},
            headers=idem(organizer),
        )
        row = db.execute(
            "SELECT after FROM audit_log WHERE action = 'event.cancelled' AND entity_id = %s",
            (event_id,),
        ).fetchone()
        assert row is not None
        assert row[0]["reason"] == "speaker withdrew"
        assert row[0]["tickets_voided"] == 1

    async def test_a_bearer_ticket_notifies_the_buyer(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A bearer ticket has no holder, so the notice goes to the person holding the pass.
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))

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

        response = await app_client.post(
            f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer)
        )
        assert response.json()["holders_notified"] == 1

    async def test_cancelling_twice_is_a_conflict(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, _ = await self._published_event_with_a_holder(app_client, sign_up)
        await app_client.post(f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer))
        again = await app_client.post(
            f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer)
        )
        assert again.status_code == 409

    async def test_a_draft_cannot_be_cancelled(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        response = await app_client.post(
            f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer)
        )
        assert response.status_code == 409

    async def test_a_cancelled_event_cannot_be_edited(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, _ = await self._published_event_with_a_holder(app_client, sign_up)
        await app_client.post(f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer))
        response = await app_client.patch(
            f"/exec/events/{event_id}", json={"capacity": 10}, headers=idem(organizer)
        )
        assert response.status_code == 409


class TestDeferredCancellationWork:
    """F-EVT-06 is not finished, and this class is the record of what is missing.

    Reversing redeemed points needs the ledger writer (chunk 7); opening refunds needs
    F-PAY-10 (chunk 5); invalidating a Wallet pass needs the pass service (chunk 6). These
    xfail rather than being absent, so the chunk that builds each one finds a test already
    asserting the behaviour instead of having to remember it existed.
    """

    @pytest.mark.xfail(reason="points ledger arrives in chunk 7 (F-PTS-01..04)", strict=True)
    async def test_cancelling_reverses_redeemed_points(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))
        await app_client.post(f"/exec/events/{event_id}/cancel", json={}, headers=idem(organizer))
        reversals = db.execute(
            "SELECT count(*) FROM points_transaction WHERE event_id = %s AND type = 'reversal'",
            (event_id,),
        ).fetchone()
        assert reversals is not None and reversals[0] > 0

    @pytest.mark.xfail(reason="refunds arrive in chunk 5 (F-PAY-10)", strict=True)
    async def test_cancelling_opens_refunds(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer)
        response = await app_client.get(
            f"/exec/events/{event_id}/refunds", headers=organizer.headers
        )
        assert response.status_code == 200
