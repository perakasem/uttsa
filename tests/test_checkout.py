"""Checkout: quotes, guests, and order creation (`F-PAY-01..03`, `F-GST-01..14`, `F-PRV-05`).

Most of the chunk 4 gate lives here. The races live in `tests/test_checkout_races.py` and
the state machine in `tests/test_order_lifecycle.py`.

The thing worth stating once: **there is no request field carrying a price.** Several tests
below try to send one, and they assert a 422 from `extra="forbid"` rather than a 400 from a
validator, because the strongest version of "the client never computes money" is a wire
format with nowhere to put a number.
"""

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

# For tests that call orders.confirm_order directly. Routes read the real one from
# settings; these do not go through a route, so they need something to sign with.
TICKET_SECRET = "test-ticket-secret-not-a-real-one-and-well-over-thirty-two-bytes"

# A minimal PNG. Real bytes, because the proof route asks Storage what actually landed
# rather than trusting the key it was handed (F-PAY-11).
PROOF_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 60


async def upload_proof(
    app_client: httpx.AsyncClient, member: Any, order_id: str, **overrides: Any
) -> httpx.Response:
    """Drive the whole proof flow: mint an upload URL, PUT the file, submit the key.

    Deliberately the real path rather than a fabricated `image_ref`. The route verifies
    the object exists in the bucket, so a test that skips the upload is testing the
    refusal, not the flow.
    """
    target = await app_client.post(
        f"/orders/{order_id}/proof-upload",
        json={"filename": overrides.pop("filename", "receipt.png")},
        headers=idem(member),
    )
    assert target.status_code == 200, target.text
    body = target.json()

    async with httpx.AsyncClient(timeout=15.0) as raw:
        put = await raw.put(
            body["upload_url"], content=PROOF_BYTES, headers={"content-type": "image/png"}
        )
        assert put.status_code == 200, put.text

    return await app_client.post(
        f"/orders/{order_id}/proof",
        json={"image_ref": body["object_key"], **overrides},
        headers=idem(member),
    )


async def bookable_event(
    app_client: httpx.AsyncClient,
    sign_up: Any,
    *,
    capacity: int = 20,
    price: int = 2000,
    currencies: list[str] | None = None,
    allow_unlinked_guests: bool = True,
    max_guests_per_order: int = 3,
    visibility: str = "members_only",
    starts_in_days: int = 14,
    max_points_redeem_pct: str | None = None,
    waitlist_enabled: bool = False,
) -> tuple[Any, str, str]:
    """A published event with one priced tier. Returns (organizer, event_id, tier_id)."""
    organizer = sign_up(["exec"])
    starts = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=starts_in_days)
    event_id = await create_event(
        app_client,
        organizer,
        capacity=capacity,
        accepted_currencies=currencies or ["CAD"],
        allow_unlinked_guests=allow_unlinked_guests,
        max_guests_per_order=max_guests_per_order,
        visibility=visibility,
        waitlist_enabled=waitlist_enabled,
        starts_at=starts.isoformat(),
        ends_at=(starts + datetime.timedelta(hours=3)).isoformat(),
    )
    tier_id = await add_tier(app_client, organizer, event_id)
    for currency in currencies or ["CAD"]:
        assert (await set_price(app_client, organizer, tier_id, currency, price)).status_code == 200

    if max_points_redeem_pct is not None:
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE event SET max_points_redeem_pct = %s WHERE id = %s",
                (max_points_redeem_pct, event_id),
            )
            admin.commit()

    published = await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))
    assert published.status_code == 200, published.text
    return organizer, event_id, tier_id


def buyer_with(sign_up: Any, *, points: int = 0, roles: list[str] | None = None) -> Any:
    member = sign_up(roles or ["member"])
    make_member_row(member)
    if points:
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE member SET points_balance = %s WHERE user_id = %s",
                (points, member.user_id),
            )
            admin.commit()
    return member


async def quote(
    app_client: httpx.AsyncClient, member: Any, event_id: str, tier_id: str, **overrides: Any
) -> httpx.Response:
    body: dict[str, Any] = {"tier_id": tier_id, "currency": "CAD", **overrides}
    return await app_client.post(f"/events/{event_id}/quote", json=body, headers=idem(member))


async def order(
    app_client: httpx.AsyncClient, member: Any, event_id: str, tier_id: str, **overrides: Any
) -> httpx.Response:
    body: dict[str, Any] = {"tier_id": tier_id, "currency": "CAD", **overrides}
    return await app_client.post(f"/events/{event_id}/orders", json=body, headers=idem(member))


def order_row(order_id: str) -> Any:
    with psycopg.connect(ADMIN_DSN) as admin:
        return admin.execute(
            "SELECT gross_minor, discount_minor, amount_due_minor, points_applied,"
            ' ticket_count, status::text FROM "order" WHERE id = %s',
            (order_id,),
        ).fetchone()


class TestTheServerPricesTheOrder:
    async def test_a_quote_prices_the_whole_party(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=2500)
        member = buyer_with(sign_up)

        response = await quote(app_client, member, event_id, tier_id, guests=[{}, {}])
        assert response.status_code == 200, response.text
        body = response.json()
        # Three seats: the buyer plus two bearers. Not one (F-GST-10).
        assert body["ticket_count"] == 3
        assert body["gross"] == {"minor": 7500, "currency": "CAD"}
        assert body["amount_due"] == {"minor": 7500, "currency": "CAD"}

    async def test_a_quote_changes_nothing(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        await quote(app_client, member, event_id, tier_id, guests=[{}, {}])

        with psycopg.connect(ADMIN_DSN) as admin:
            held = admin.execute(
                "SELECT count(*) FROM ticket WHERE event_id = %s", (event_id,)
            ).fetchone()
        assert held is not None and held[0] == 0

    @pytest.mark.parametrize("field", ["gross", "discount", "amount_due", "gross_minor"])
    async def test_no_request_carries_a_price(
        self, app_client: httpx.AsyncClient, sign_up: Any, field: str
    ) -> None:
        # NFR-SEC-03. Not a validator rejecting a bad value — `extra="forbid"` means the
        # field has no place to live, so there is nothing for a client to tamper with.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        response = await order(app_client, member, event_id, tier_id, **{field: 1})
        assert response.status_code == 422, response.text

    async def test_the_order_stores_what_the_server_computed(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=2000)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, guests=[{}])
        assert created.status_code == 201, created.text

        row = order_row(created.json()["id"])
        assert row is not None
        gross, discount, due, points, count, status = row
        assert (gross, discount, due, points, count) == (4000, 0, 4000, 0, 2)
        assert status == "awaiting_payment"


class TestGuestResolution:
    async def test_a_bare_guest_is_a_bearer_ticket(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-PRV-05: bearer collects no third-party data and is the preferred default.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)

        body = (await quote(app_client, member, event_id, tier_id, guests=[{}])).json()
        assert [h["kind"] for h in body["holders"]] == ["linked", "bearer"]
        assert body["permission_required"] is False
        assert body["holders"][1]["email"] is None

    async def test_a_member_email_resolves_linked_and_earns_points(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        friend = buyer_with(sign_up)

        body = (
            await quote(
                app_client,
                member,
                event_id,
                tier_id,
                guests=[{"email": friend.email, "name": "A Friend"}],
            )
        ).json()
        assert [h["kind"] for h in body["holders"]] == ["linked", "linked"]
        assert [h["earns_points"] for h in body["holders"]] == [True, True]

    async def test_a_stranger_email_resolves_unlinked_and_earns_nothing(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)

        body = (
            await quote(
                app_client,
                member,
                event_id,
                tier_id,
                guests=[{"email": "nobody@example.com", "name": "A Stranger"}],
            )
        ).json()
        assert [h["kind"] for h in body["holders"]] == ["linked", "unlinked"]
        assert body["holders"][1]["earns_points"] is False
        assert body["permission_required"] is True

    async def test_an_email_without_a_name_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-GST-01: the door scanner has nothing else to display for an unlinked guest.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        response = await quote(
            app_client, member, event_id, tier_id, guests=[{"email": "x@example.com"}]
        )
        assert response.status_code == 400
        assert "name" in response.json()["detail"]

    async def test_a_name_without_an_email_is_refused_rather_than_silently_dropped(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        response = await quote(
            app_client, member, event_id, tier_id, guests=[{"name": "Typed A Note"}]
        )
        assert response.status_code == 400

    async def test_the_buyer_cannot_name_themselves_as_a_guest(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Index 9b would reject the second ticket; saying so beats an opaque conflict.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        response = await quote(
            app_client, member, event_id, tier_id, guests=[{"email": member.email, "name": "Me"}]
        )
        assert response.status_code == 400
        assert "twice" in response.json()["detail"]

    async def test_the_same_guest_twice_on_one_order_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        response = await quote(
            app_client,
            member,
            event_id,
            tier_id,
            guests=[
                {"email": "twin@example.com", "name": "One"},
                {"email": "TWIN@example.com", "name": "Two"},
            ],
        )
        # Case-insensitively the same person. Index 9b lowercases; so does the check.
        assert response.status_code == 400

    async def test_a_buyer_holds_their_own_ticket_plus_three_bearers(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE. Indexes 9a/9b permit it precisely because of their IS NOT NULL filters.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, max_guests_per_order=3)
        member = buyer_with(sign_up)

        created = await order(app_client, member, event_id, tier_id, guests=[{}, {}, {}])
        assert created.status_code == 201, created.text
        kinds = [t["kind"] for t in created.json()["tickets"]]
        assert kinds.count("bearer") == 3
        assert kinds.count("linked") == 1

    async def test_a_guest_already_holding_a_ticket_is_refused_by_name(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-GST-05. The friendly error names the conflict; the index catches the race.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        first = buyer_with(sign_up)
        second = buyer_with(sign_up)

        taken = await order(
            app_client,
            first,
            event_id,
            tier_id,
            guests=[{"email": "popular@example.com", "name": "Popular Person"}],
            permission_affirmed=True,
        )
        assert taken.status_code == 201, taken.text

        clash = await order(
            app_client,
            second,
            event_id,
            tier_id,
            guests=[{"email": "popular@example.com", "name": "Popular Person"}],
            permission_affirmed=True,
        )
        assert clash.status_code == 409, clash.text
        assert "Popular Person" in clash.json()["detail"]

    async def test_two_unlinked_guests_with_the_same_email_hit_index_9b(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE, at the database rather than in Python: Postgres treats NULLs as
        # distinct, so without 9b these two rows would both be accepted.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        buyer = buyer_with(sign_up)
        created = await order(
            app_client,
            buyer,
            event_id,
            tier_id,
            guests=[{"email": "dup@example.com", "name": "First"}],
            permission_affirmed=True,
        )
        assert created.status_code == 201

        with psycopg.connect(ADMIN_DSN) as admin:
            order_id = uuid.uuid4()
            admin.execute(
                'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
                " gross_minor, discount_minor, amount_due_minor, reference_code)"
                " VALUES (%s,%s,'event','CAD',1,2000,0,2000,%s)",
                (order_id, buyer.user_id, f"REF-{order_id.hex[:10]}"),
            )
            with pytest.raises(psycopg.errors.UniqueViolation):
                admin.execute(
                    "INSERT INTO ticket (order_id, event_id, tier_id, currency,"
                    "                    holder_email, holder_name)"
                    " VALUES (%s,%s,%s,'CAD','DUP@example.com','Second')",
                    (order_id, event_id, tier_id),
                )
            admin.rollback()

    async def test_more_guests_than_the_event_allows_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, max_guests_per_order=2)
        member = buyer_with(sign_up)
        response = await quote(app_client, member, event_id, tier_id, guests=[{}, {}, {}])
        assert response.status_code == 400
        assert "2 guests" in response.json()["detail"]

    async def test_an_unlinked_guest_on_a_members_only_event_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-GST-12: without this toggle, `visibility = members_only` would be a lie.
        _, event_id, tier_id = await bookable_event(
            app_client, sign_up, allow_unlinked_guests=False
        )
        member = buyer_with(sign_up)
        response = await quote(
            app_client,
            member,
            event_id,
            tier_id,
            guests=[{"email": "outsider@example.com", "name": "An Outsider"}],
        )
        assert response.status_code == 400
        assert "members only" in response.json()["detail"]

    async def test_a_bearer_is_still_allowed_when_unlinked_guests_are_not(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The toggle is about third-party data, not about bringing someone.
        _, event_id, tier_id = await bookable_event(
            app_client, sign_up, allow_unlinked_guests=False
        )
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, guests=[{}])
        assert created.status_code == 201, created.text


class TestThirdPartyPermission:
    async def test_an_unlinked_guest_requires_the_affirmation(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-PRV-05(a). The guest never consented; the buyer says they have permission.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        response = await order(
            app_client,
            member,
            event_id,
            tier_id,
            guests=[{"email": "guest@example.com", "name": "A Guest"}],
        )
        assert response.status_code == 400
        assert "permission" in response.json()["detail"]

    async def test_a_bearer_order_needs_no_affirmation(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Nothing was collected, so there is nobody to have permission from.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, guests=[{}, {}])
        assert created.status_code == 201, created.text

    async def test_a_linked_guest_needs_no_affirmation(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A member consented when they joined; their data is not third-party.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        friend = buyer_with(sign_up)
        created = await order(
            app_client,
            member,
            event_id,
            tier_id,
            guests=[{"email": friend.email, "name": "A Friend"}],
        )
        assert created.status_code == 201, created.text


@pytest.mark.currency
class TestCurrency:
    async def test_a_currency_the_event_does_not_accept_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, currencies=["CAD"])
        member = buyer_with(sign_up)
        response = await quote(app_client, member, event_id, tier_id, currency="THB")
        assert response.status_code == 400
        assert "THB" in response.json()["detail"]

    async def test_a_tier_with_no_price_in_the_chosen_currency_fails_at_step_three(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # "An order in THB against a tier with no THB price raises at step 3, not step 7."
        organizer = sign_up(["exec"])
        event_id = await create_event(
            app_client, organizer, capacity=10, accepted_currencies=["CAD", "THB"]
        )
        priced = await add_tier(app_client, organizer, event_id, "Both")
        await set_price(app_client, organizer, priced, "CAD", 2000)
        await set_price(app_client, organizer, priced, "THB", 45000)
        cad_only = await add_tier(app_client, organizer, event_id, "CAD only", excluded=["THB"])
        await set_price(app_client, organizer, cad_only, "CAD", 2500)
        assert (
            await app_client.post(f"/exec/events/{event_id}/publish", headers=idem(organizer))
        ).status_code == 200

        member = buyer_with(sign_up)
        response = await quote(app_client, member, event_id, cad_only, currency="THB")
        assert response.status_code == 400, response.text
        # Named, and never converted from the CAD price it does have.
        assert "THB" in response.json()["detail"]

    async def test_the_order_is_priced_in_the_currency_it_names(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(
            app_client, sign_up, currencies=["CAD", "THB"], price=45000
        )
        member = buyer_with(sign_up)
        body = (await quote(app_client, member, event_id, tier_id, currency="THB")).json()
        assert body["gross"] == {"minor": 45000, "currency": "THB"}
        assert body["amount_due"]["currency"] == "THB"


class TestDiscountsAtCheckout:
    async def _code(
        self, app_client: httpx.AsyncClient, organizer: Any, **overrides: Any
    ) -> dict[str, Any]:
        now = datetime.datetime.now(datetime.UTC)
        body = {
            "code": f"SAVE{uuid.uuid4().hex[:8].upper()}",
            "type": "percent",
            "percent_value": 25,
            "usage_limit": 10,
            "per_member_limit": 1,
            "valid_from": (now - datetime.timedelta(days=1)).isoformat(),
            "valid_to": (now + datetime.timedelta(days=30)).isoformat(),
            **overrides,
        }
        response = await app_client.post("/exec/discount-codes", json=body, headers=idem(organizer))
        assert response.status_code == 201, response.text
        return dict(response.json())

    async def test_a_percent_code_comes_off_the_order(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, tier_id = await bookable_event(app_client, sign_up, price=2000)
        code = await self._code(app_client, organizer)
        member = buyer_with(sign_up)

        created = await order(app_client, member, event_id, tier_id, discount_code=code["code"])
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["amount_due"] == {"minor": 1500, "currency": "CAD"}

        with psycopg.connect(ADMIN_DSN) as admin:
            row = admin.execute(
                "SELECT used_count FROM discount_code WHERE code_id = %s", (code["code_id"],)
            ).fetchone()
            redemption = admin.execute(
                "SELECT count(*) FROM discount_code_redemption WHERE order_id = %s",
                (body["id"],),
            ).fetchone()
        # F-DSC-02: the counter and the redemption row move in the same transaction.
        assert row is not None and row[0] == 1
        assert redemption is not None and redemption[0] == 1

    async def test_points_and_a_code_together_are_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Decision D6. The DB half of this gate lives in tests/test_schema.py.
        organizer, event_id, tier_id = await bookable_event(app_client, sign_up)
        code = await self._code(app_client, organizer)
        member = buyer_with(sign_up, points=5000)

        response = await order(
            app_client, member, event_id, tier_id, discount_code=code["code"], points=100
        )
        assert response.status_code == 400
        assert "do not stack" in response.json()["detail"]

    async def test_the_stacking_refusal_beats_an_unknown_code(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # The member's mistake was applying both, not mistyping the code. Reporting the
        # lookup failure first sends them to fix the wrong thing.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up, points=5000)
        response = await quote(
            app_client, member, event_id, tier_id, discount_code="NOSUCHCODE", points=100
        )
        assert response.status_code == 400
        assert "do not stack" in response.json()["detail"]

    async def test_an_expired_code_is_refused_with_a_reason(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer, event_id, tier_id = await bookable_event(app_client, sign_up)
        now = datetime.datetime.now(datetime.UTC)
        code = await self._code(
            app_client,
            organizer,
            valid_from=(now - datetime.timedelta(days=30)).isoformat(),
            valid_to=(now - datetime.timedelta(days=1)).isoformat(),
        )
        member = buyer_with(sign_up)
        response = await quote(app_client, member, event_id, tier_id, discount_code=code["code"])
        assert response.status_code == 400
        assert "expired" in response.json()["detail"]


class TestPointsAtCheckout:
    async def test_points_reduce_the_amount_due(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=4000)
        member = buyer_with(sign_up, points=1000)

        body = (await quote(app_client, member, event_id, tier_id, points=1000)).json()
        assert body["amount_due"] == {"minor": 3000, "currency": "CAD"}
        assert body["points_applied"] == 1000

    async def test_the_cap_limits_the_discount_and_the_points_spent(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=2000)
        member = buyer_with(sign_up, points=9000)

        body = (await quote(app_client, member, event_id, tier_id, points=9000)).json()
        assert body["amount_due"] == {"minor": 1000, "currency": "CAD"}
        # Only what the cap could absorb, not the 9000 offered.
        assert body["points_applied"] == 1000
        assert body["points_cap"] == {"minor": 1000, "currency": "CAD"}

    async def test_redeeming_more_than_the_balance_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up, points=100)
        response = await quote(app_client, member, event_id, tier_id, points=5000)
        assert response.status_code == 400
        assert "balance" in response.json()["detail"]

    async def test_checkout_does_not_move_the_balance(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Points are deducted on finance confirmation, never at checkout.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, price=4000)
        member = buyer_with(sign_up, points=2000)
        created = await order(app_client, member, event_id, tier_id, points=2000)
        assert created.status_code == 201, created.text

        with psycopg.connect(ADMIN_DSN) as admin:
            balance = admin.execute(
                "SELECT points_balance FROM member WHERE user_id = %s", (member.user_id,)
            ).fetchone()
            ledger = admin.execute(
                "SELECT count(*) FROM points_transaction WHERE order_id = %s",
                (created.json()["id"],),
            ).fetchone()
        assert balance is not None and balance[0] == 2000
        assert ledger is not None and ledger[0] == 0


class TestWhoMayRegister:
    async def test_a_member_registering_for_an_exec_only_event_gets_404(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-09: not 403. A 403 discloses the event exists.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, visibility="exec_only")
        member = buyer_with(sign_up)
        assert (await quote(app_client, member, event_id, tier_id)).status_code == 404
        assert (await order(app_client, member, event_id, tier_id)).status_code == 404

    async def test_an_exec_may_register_for_their_own_exec_only_event(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, visibility="exec_only")
        insider = buyer_with(sign_up, roles=["exec", "member"])
        created = await order(app_client, insider, event_id, tier_id)
        assert created.status_code == 201, created.text

    async def test_an_expired_member_cannot_register(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE member SET term_expiry = current_date - 1, status = 'expired'"
                " WHERE user_id = %s",
                (member.user_id,),
            )
            admin.commit()
        assert (await order(app_client, member, event_id, tier_id)).status_code == 403

    async def test_a_draft_event_cannot_be_registered_for(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, capacity=10)
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 2000)
        member = buyer_with(sign_up)
        # F-EVT-01: a draft is invisible to a member, so 404 rather than "not published".
        assert (await quote(app_client, member, event_id, tier_id)).status_code == 404


class TestCapacity:
    async def test_an_order_larger_than_the_remaining_seats_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=2)
        member = buyer_with(sign_up)
        response = await order(app_client, member, event_id, tier_id, guests=[{}, {}])
        assert response.status_code == 409
        assert "remaining" in response.json()["detail"]

    async def test_a_refused_order_holds_no_seats(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=2)
        member = buyer_with(sign_up)
        await order(app_client, member, event_id, tier_id, guests=[{}, {}])

        with psycopg.connect(ADMIN_DSN) as admin:
            held = admin.execute(
                "SELECT count(*) FROM ticket WHERE event_id = %s AND status <> 'voided'",
                (event_id,),
            ).fetchone()
        assert held is not None and held[0] == 0

    async def test_seats_are_held_at_hold_time_not_at_confirmation(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-GST-10 / F-EVT-04: ticket rows exist at `pending` with no qr_token.
        _, event_id, tier_id = await bookable_event(app_client, sign_up, capacity=10)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id, guests=[{}, {}])
        assert created.status_code == 201

        with psycopg.connect(ADMIN_DSN) as admin:
            rows = admin.execute(
                "SELECT status::text, qr_token FROM ticket WHERE order_id = %s",
                (created.json()["id"],),
            ).fetchall()
        assert len(rows) == 3
        assert {r[0] for r in rows} == {"pending"}
        assert all(r[1] is None for r in rows)


class TestReadingOrdersBack:
    async def test_a_buyer_sees_their_own_orders(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id)
        assert created.status_code == 201

        listed = await app_client.get("/me/orders", headers=member.headers)
        assert listed.status_code == 200
        assert [o["id"] for o in listed.json()] == [created.json()["id"]]

    async def test_another_member_cannot_read_an_order(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        stranger = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id)

        response = await app_client.get(f"/orders/{created.json()['id']}", headers=stranger.headers)
        # 404, not 403: an order that is not yours is one you have no business knowing of.
        assert response.status_code == 404

    async def test_a_finance_officer_may_read_any_order(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        officer = sign_up(["finance_officer"])
        created = await order(app_client, member, event_id, tier_id)

        response = await app_client.get(f"/orders/{created.json()['id']}", headers=officer.headers)
        assert response.status_code == 200

    async def test_the_order_carries_its_own_currencys_payment_instructions(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        created = await order(app_client, member, event_id, tier_id)
        body = created.json()
        assert body["payment_instructions"]
        assert "Interac" in body["payment_instructions"]

    async def test_the_reference_code_is_unambiguous_to_retype(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # It goes in a bank memo, typed off a phone screen.
        _, event_id, tier_id = await bookable_event(app_client, sign_up)
        member = buyer_with(sign_up)
        reference = (await order(app_client, member, event_id, tier_id)).json()["reference_code"]
        assert reference.startswith("UT-")
        assert not set(reference[3:]) & set("IO01")
