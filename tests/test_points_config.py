"""The points economy config that F-EVT-11 reads (F-PTS-08).

`point_value` is a **policy** table, not a rate table (PRD §6.2). The tests below assert the
shape that keeps it one: each currency set independently, no endpoint relating the two.
"""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
import pytest

from tests.test_events import ADMIN_DSN, add_tier, create_event, idem, set_price


def _seed_cad_point_value() -> None:
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute("DELETE FROM point_value")
        admin.execute("INSERT INTO point_value (currency, minor_per_point) VALUES ('CAD', 1)")
        admin.commit()


@pytest.fixture(autouse=True)
def cad_only() -> Any:
    """Start from the migration's seeded state: CAD configured, THB not, and no published
    event accepting THB.

    That last clause is a precondition, not a convenience. `clear_point_value` refuses
    while *any* published event accepts the currency — deliberately, since the check is
    about the state of the system rather than the state of one test — and earlier tests in
    the suite leave published THB events behind. Closing them is how a test establishes the
    situation it means to exercise; weakening the guard to scope it per-test would remove
    the protection F-EVT-11 depends on.
    """
    _seed_cad_point_value()
    with psycopg.connect(ADMIN_DSN) as admin:
        admin.execute(
            "UPDATE event SET status = 'closed'"
            " WHERE status = 'published' AND 'THB' = ANY(accepted_currencies)"
        )
        admin.commit()
    yield
    _seed_cad_point_value()


class TestAdminOnly:
    async def test_an_admin_can_read_the_config(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        response = await app_client.get("/admin/points-config", headers=admin.headers)
        assert response.status_code == 200
        assert response.json() == [
            {
                "currency": "CAD",
                "minor_per_point": 1,
                "updated_at": response.json()[0]["updated_at"],
                "updated_by": None,
            }
        ]

    async def test_an_exec_cannot(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        # §10: "configure points economy" is Admin alone. An exec who could re-tune the
        # redemption value could discount an event without touching its price.
        organizer = sign_up(["exec"])
        assert (
            await app_client.get("/admin/points-config", headers=organizer.headers)
        ).status_code == 403

    async def test_a_finance_officer_cannot(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        officer = sign_up(["finance_officer"])
        response = await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(officer)
        )
        assert response.status_code == 403

    async def test_an_unauthenticated_caller_gets_401(self, app_client: httpx.AsyncClient) -> None:
        assert (await app_client.get("/admin/points-config")).status_code == 401


class TestSettingAValue:
    async def test_thb_can_be_configured(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        admin = sign_up(["admin"])
        response = await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        assert response.status_code == 200
        assert response.json()["minor_per_point"] == 3
        assert response.json()["updated_by"] == str(admin.user_id)

    async def test_each_currency_is_set_independently(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # §6.2: setting THB says nothing about CAD, and there is no call that sets both.
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        configured = (await app_client.get("/admin/points-config", headers=admin.headers)).json()
        by_currency = {row["currency"]: row["minor_per_point"] for row in configured}
        assert by_currency == {"CAD": 1, "THB": 3}

    async def test_re_tuning_is_audited_with_before_and_after(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # PRD §6.2 expects an admin to re-tune point_value[THB] each term. That is a policy
        # decision, and the audit trail is where it is recorded.
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 4}, headers=idem(admin)
        )
        row = db.execute(
            "SELECT before, after FROM audit_log"
            " WHERE action = 'points_config.point_value_set' AND before IS NOT NULL"
            " ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        assert row is not None
        assert row[0] == {"currency": "THB", "minor_per_point": 3}
        assert row[1] == {"currency": "THB", "minor_per_point": 4}

    async def test_a_zero_value_is_refused(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # A point worth nothing is a redemption that deducts points and discounts nothing.
        admin = sign_up(["admin"])
        response = await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 0}, headers=idem(admin)
        )
        assert response.status_code == 422


class TestClearingAValue:
    async def test_an_unused_currency_can_be_cleared(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        response = await app_client.delete("/admin/points-config/THB", headers=idem(admin))
        assert response.status_code == 204

    async def test_clearing_is_refused_while_a_published_event_accepts_it(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # F-EVT-11 gates *publishing*. Without this guard an admin could clear THB
        # afterwards and leave exactly the state that rule exists to prevent.
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )

        organizer = sign_up(["exec"])
        event_id = await create_event(app_client, organizer, accepted_currencies=["CAD", "THB"])
        tier_id = await add_tier(app_client, organizer, event_id)
        await set_price(app_client, organizer, tier_id, "CAD", 1500)
        await set_price(app_client, organizer, tier_id, "THB", 35000)
        published = await app_client.post(
            f"/exec/events/{event_id}/publish", headers=idem(organizer)
        )
        assert published.status_code == 200, published.text

        response = await app_client.delete("/admin/points-config/THB", headers=idem(admin))
        assert response.status_code == 409
        assert "accept THB" in response.json()["detail"]

    async def test_clearing_an_unset_currency_is_404(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        response = await app_client.delete("/admin/points-config/THB", headers=idem(admin))
        assert response.status_code == 404

    async def test_clearing_is_audited(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        await app_client.delete("/admin/points-config/THB", headers=idem(admin))
        row = db.execute(
            "SELECT before FROM audit_log"
            " WHERE action = 'points_config.point_value_cleared'"
            " ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        assert row is not None
        assert row[0] == {"currency": "THB", "minor_per_point": 3}


@pytest.mark.currency
class TestItIsAPolicyTableNotARateTable:
    async def test_no_endpoint_relates_the_two_currencies(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Every row stands alone: a currency, its own value, and who set it. A field
        # pairing two currencies is the shape a cross-currency rate would need.
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        rows = (await app_client.get("/admin/points-config", headers=admin.headers)).json()
        for row in rows:
            assert set(row) == {"currency", "minor_per_point", "updated_at", "updated_by"}

    async def test_setting_one_currency_never_changes_the_other(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        admin = sign_up(["admin"])
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 3}, headers=idem(admin)
        )
        await app_client.put(
            "/admin/points-config/THB", json={"minor_per_point": 9}, headers=idem(admin)
        )
        rows = (await app_client.get("/admin/points-config", headers=admin.headers)).json()
        assert next(r for r in rows if r["currency"] == "CAD")["minor_per_point"] == 1
