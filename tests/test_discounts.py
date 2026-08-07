"""Discount code management and preview (F-DSC-01..06).

The chunk 3 gate line lives here at the API level: **a `flat` CAD-only code applied to a THB
order is rejected — not converted.**
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import httpx
import psycopg
import pytest

from tests.test_events import ADMIN_DSN, idem, make_member_row

NOW = datetime.datetime.now(datetime.UTC)


def code_body(**overrides: Any) -> dict[str, Any]:
    return {
        "code": f"SPRING{uuid.uuid4().hex[:6].upper()}",
        "type": "percent",
        "percent_value": 25,
        "usage_limit": 100,
        "valid_from": (NOW - datetime.timedelta(days=1)).isoformat(),
        "valid_to": (NOW + datetime.timedelta(days=30)).isoformat(),
        **overrides,
    }


async def create_code(
    client: httpx.AsyncClient, organizer: Any, **overrides: Any
) -> dict[str, Any]:
    response = await client.post(
        "/exec/discount-codes", json=code_body(**overrides), headers=idem(organizer)
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def make_event_row(*, accepted: list[str] | None = None) -> str:
    event_id = uuid.uuid4()
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "INSERT INTO event (id, title_en, starts_at, ends_at, capacity,"
            "                   accepted_currencies, status)"
            " VALUES (%s, 'Coded Event', now() + interval '7d', now() + interval '7d 2h',"
            "         50, %s::currency[], 'published')",
            (event_id, accepted or ["CAD"]),
        )
        admin.commit()
    return str(event_id)


@pytest.mark.currency
class TestFlatCodesAreCurrencyBound:
    async def test_a_cad_only_code_previewed_in_thb_is_rejected(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # THE GATE, at the API boundary. Rejected with an error, never a converted amount.
        organizer = sign_up(["exec"])
        created = await create_code(
            app_client,
            organizer,
            type="flat",
            percent_value=None,
            amounts_minor={"CAD": 500},
        )
        event_id = make_event_row(accepted=["CAD", "THB"])

        member = sign_up(["member"])
        make_member_row(member)
        response = await app_client.get(
            f"/discount-codes/{created['code']}/preview",
            params={"event_id": event_id, "currency": "THB"},
            headers=member.headers,
        )
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert "defines no THB amount" in detail
        assert "it defines CAD" in detail

    async def test_the_same_code_previews_fine_in_cad(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(
            app_client, organizer, type="flat", percent_value=None, amounts_minor={"CAD": 500}
        )
        event_id = make_event_row()
        member = sign_up(["member"])
        make_member_row(member)

        response = await app_client.get(
            f"/discount-codes/{created['code']}/preview",
            params={"event_id": event_id, "currency": "CAD"},
            headers=member.headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["usable"] is True
        assert body["flat_amount"] == {"minor": 500, "currency": "CAD"}

    async def test_a_flat_code_carries_one_amount_per_currency(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Two hand-entered amounts. Neither is derived from the other (§6.2).
        organizer = sign_up(["exec"])
        created = await create_code(
            app_client,
            organizer,
            type="flat",
            percent_value=None,
            amounts_minor={"CAD": 500, "THB": 12000},
        )
        assert created["amounts"] == [
            {"minor": 500, "currency": "CAD"},
            {"minor": 12000, "currency": "THB"},
        ]

    async def test_a_percent_code_previews_in_either_currency(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer)
        event_id = make_event_row(accepted=["CAD", "THB"])
        member = sign_up(["member"])
        make_member_row(member)

        for currency in ("CAD", "THB"):
            response = await app_client.get(
                f"/discount-codes/{created['code']}/preview",
                params={"event_id": event_id, "currency": currency},
                headers=member.headers,
            )
            assert response.status_code == 200, currency
            assert response.json()["percent_value"] == 25
            # Currency-agnostic: no per-currency amount to quote.
            assert response.json()["flat_amount"] is None

    async def test_a_flat_code_with_no_amounts_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A flat code usable in no currency is usable nowhere — and is the shape a later
        # "we'll fill in the other currency automatically" would grow out of.
        organizer = sign_up(["exec"])
        response = await app_client.post(
            "/exec/discount-codes",
            json=code_body(type="flat", percent_value=None, amounts_minor={}),
            headers=idem(organizer),
        )
        assert response.status_code == 422

    async def test_a_percent_code_cannot_carry_amounts(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        response = await app_client.post(
            "/exec/discount-codes",
            json=code_body(amounts_minor={"CAD": 500}),
            headers=idem(organizer),
        )
        assert response.status_code == 422

    async def test_amounts_cannot_be_added_to_a_percent_code_by_edit(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer)
        response = await app_client.patch(
            f"/exec/discount-codes/{created['code_id']}",
            json={"amounts_minor": {"CAD": 500}},
            headers=idem(organizer),
        )
        assert response.status_code == 400


class TestNormalization:
    async def test_a_lowercase_code_is_stored_upper(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        raw = f"spring{uuid.uuid4().hex[:6]}"
        created = await create_code(app_client, organizer, code=raw)
        assert created["code"] == raw.upper()

    async def test_the_same_code_in_another_case_collides(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-DSC-03: one code, whatever the caller typed.
        organizer = sign_up(["exec"])
        raw = f"spring{uuid.uuid4().hex[:6]}"
        await create_code(app_client, organizer, code=raw)
        response = await app_client.post(
            "/exec/discount-codes", json=code_body(code=raw.upper()), headers=idem(organizer)
        )
        assert response.status_code == 409

    async def test_preview_accepts_any_case(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer)
        event_id = make_event_row()
        member = sign_up(["member"])
        make_member_row(member)

        response = await app_client.get(
            f"/discount-codes/{created['code'].lower()}/preview",
            params={"event_id": event_id, "currency": "CAD"},
            headers=member.headers,
        )
        assert response.status_code == 200


class TestLimitsAndValidity:
    async def test_an_expired_code_is_not_usable(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(
            app_client,
            organizer,
            valid_from=(NOW - datetime.timedelta(days=30)).isoformat(),
            valid_to=(NOW - datetime.timedelta(days=1)).isoformat(),
        )
        event_id = make_event_row()
        member = sign_up(["member"])
        make_member_row(member)

        body = (
            await app_client.get(
                f"/discount-codes/{created['code']}/preview",
                params={"event_id": event_id, "currency": "CAD"},
                headers=member.headers,
            )
        ).json()
        assert body["usable"] is False
        assert "expired on" in body["reasons"][0]

    async def test_a_deactivated_code_is_not_usable(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer)
        await app_client.post(
            f"/exec/discount-codes/{created['code_id']}/deactivate", headers=idem(organizer)
        )
        event_id = make_event_row()
        member = sign_up(["member"])
        make_member_row(member)

        body = (
            await app_client.get(
                f"/discount-codes/{created['code']}/preview",
                params={"event_id": event_id, "currency": "CAD"},
                headers=member.headers,
            )
        ).json()
        assert body["usable"] is False
        assert "no longer active" in body["reasons"][0]

    async def test_the_per_member_limit_counts_this_members_redemptions(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-DSC-01: used_count cannot answer "how many times has THIS member used it".
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer, per_member_limit=1)
        event_id = make_event_row()
        member = sign_up(["member"])
        make_member_row(member)

        with psycopg.connect(ADMIN_DSN) as admin:
            order_id = uuid.uuid4()
            admin.execute(
                # The discount has to be stated, not implied: chunk 4's
                # order_amount_due_is_derived CHECK rejects a row whose total does not
                # follow from its parts, and 2000 - 0 is not 1500.
                'INSERT INTO "order" (id, member_id, kind, currency, ticket_count,'
                " gross_minor, discount_minor, amount_due_minor, reference_code)"
                " VALUES (%s, %s, 'event', 'CAD', 1, 2000, 500, 1500, %s)",
                (order_id, member.user_id, f"REF-{order_id.hex[:10]}"),
            )
            admin.execute(
                "INSERT INTO discount_code_redemption (code_id, order_id, member_id)"
                " VALUES (%s, %s, %s)",
                (created["code_id"], order_id, member.user_id),
            )
            admin.commit()

        body = (
            await app_client.get(
                f"/discount-codes/{created['code']}/preview",
                params={"event_id": event_id, "currency": "CAD"},
                headers=member.headers,
            )
        ).json()
        assert body["usable"] is False
        assert "already used" in body["reasons"][0]

    async def test_another_member_is_unaffected_by_that_redemption(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer, per_member_limit=1)
        event_id = make_event_row()
        other = sign_up(["member"])
        make_member_row(other)

        body = (
            await app_client.get(
                f"/discount-codes/{created['code']}/preview",
                params={"event_id": event_id, "currency": "CAD"},
                headers=other.headers,
            )
        ).json()
        assert body["usable"] is True

    async def test_a_code_scoped_to_another_event_does_not_apply(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        scoped_to = make_event_row()
        created = await create_code(app_client, organizer, applicable_event_ids=[scoped_to])
        other_event = make_event_row()
        member = sign_up(["member"])
        make_member_row(member)

        body = (
            await app_client.get(
                f"/discount-codes/{created['code']}/preview",
                params={"event_id": other_event, "currency": "CAD"},
                headers=member.headers,
            )
        ).json()
        assert body["usable"] is False
        assert "does not apply to this event" in body["reasons"][0]

    async def test_usage_limit_cannot_be_lowered_below_used_count(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Constraint 5. The redemptions already happened; the code cannot un-happen them.
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer, usage_limit=10)
        with psycopg.connect(ADMIN_DSN) as admin:
            admin.execute(
                "UPDATE discount_code SET used_count = 5 WHERE code_id = %s",
                (created["code_id"],),
            )
            admin.commit()

        response = await app_client.patch(
            f"/exec/discount-codes/{created['code_id']}",
            json={"usage_limit": 2},
            headers=idem(organizer),
        )
        assert response.status_code == 409

    async def test_valid_to_before_valid_from_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        organizer = sign_up(["exec"])
        response = await app_client.post(
            "/exec/discount-codes",
            json=code_body(
                valid_from=NOW.isoformat(),
                valid_to=(NOW - datetime.timedelta(days=1)).isoformat(),
            ),
            headers=idem(organizer),
        )
        assert response.status_code == 422


class TestAuditAndAuthorization:
    async def test_creating_a_code_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer)
        row = db.execute(
            "SELECT actor_id, after FROM audit_log"
            " WHERE action = 'discount_code.created' AND entity_id = %s",
            (created["code_id"],),
        ).fetchone()
        assert row is not None
        assert row[0] == organizer.user_id
        assert row[1]["code"] == created["code"]

    async def test_deactivating_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        organizer = sign_up(["exec"])
        created = await create_code(app_client, organizer)
        await app_client.post(
            f"/exec/discount-codes/{created['code_id']}/deactivate", headers=idem(organizer)
        )
        row = db.execute(
            "SELECT before, after FROM audit_log"
            " WHERE action = 'discount_code.deactivated' AND entity_id = %s",
            (created["code_id"],),
        ).fetchone()
        assert row is not None
        assert (row[0]["active"], row[1]["active"]) == (True, False)

    async def test_a_flat_codes_audit_entry_labels_every_amount(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # §6.2: a money figure in a record with no currency label records nothing.
        organizer = sign_up(["exec"])
        created = await create_code(
            app_client,
            organizer,
            type="flat",
            percent_value=None,
            amounts_minor={"CAD": 500, "THB": 12000},
        )
        row = db.execute(
            "SELECT after FROM audit_log WHERE action = 'discount_code.created' AND entity_id = %s",
            (created["code_id"],),
        ).fetchone()
        assert row is not None
        assert row[0]["amounts_minor"] == {"CAD": 500, "THB": 12000}

    async def test_a_finance_officer_cannot_create_a_code(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # §10: an exec sets the price and the discounts; finance confirms the money.
        officer = sign_up(["finance_officer"])
        response = await app_client.post(
            "/exec/discount-codes", json=code_body(), headers=idem(officer)
        )
        assert response.status_code == 403

    async def test_a_member_cannot_list_codes(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member = sign_up(["member"])
        assert (
            await app_client.get("/exec/discount-codes", headers=member.headers)
        ).status_code == 403

    async def test_an_unknown_code_previews_as_404(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        member = sign_up(["member"])
        make_member_row(member)
        response = await app_client.get(
            "/discount-codes/NOSUCHCODE/preview",
            params={"event_id": str(uuid.uuid4()), "currency": "CAD"},
            headers=member.headers,
        )
        assert response.status_code == 404
