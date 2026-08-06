"""GET /me — the single routing call (F-APP-09).

Each test here corresponds to one branch of the route guard. If a branch is not
expressible from this response, the frontend will invent a second source of truth.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg
import pytest


def _add_application(db: psycopg.Connection, user_id: uuid.UUID, status: str) -> None:
    db.execute(
        "INSERT INTO membership_application (user_id, name_en, email, status, consent_version)"
        " VALUES (%s, 'Test Applicant', %s, %s::application_status, 'v1')",
        (user_id, f"app-{user_id}@example.com", status),
    )
    db.execute(
        "UPDATE users SET roles = '{applicant}'::user_role[] WHERE id = %s",
        (user_id,),
    )
    db.commit()


def _add_member(db: psycopg.Connection, user_id: uuid.UUID, status: str) -> None:
    db.execute(
        "INSERT INTO member (user_id, membership_id, join_date, term_expiry, status)"
        " VALUES (%s, %s, '2026-01-01', '2027-01-01', %s::member_status)",
        (user_id, f"M-{user_id.hex[:8]}", status),
    )
    db.execute("UPDATE users SET roles = '{member}'::user_role[] WHERE id = %s", (user_id,))
    db.commit()


class TestRoutingStates:
    async def test_unauthenticated_is_401(self, app_client: httpx.AsyncClient) -> None:
        assert (await app_client.get("/me")).status_code == 401

    async def test_fresh_signup_routes_to_apply(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up()
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert body["role"] == "prospect"
        assert body["application_status"] is None  # → /apply
        assert body["member_status"] is None

    async def test_pending_application_routes_to_status(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        _add_application(db, user.user_id, "pending")
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert (body["role"], body["application_status"]) == ("applicant", "pending")

    async def test_rejected_application_routes_to_status(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        _add_application(db, user.user_id, "rejected")
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert body["application_status"] == "rejected"

    async def test_approved_member_routes_to_portal(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        user = sign_up()
        _add_application(db, user.user_id, "approved")
        _add_member(db, user.user_id, "active")
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert (body["role"], body["application_status"], body["member_status"]) == (
            "member",
            "approved",
            "active",
        )

    async def test_expired_member_is_distinguishable(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection
    ) -> None:
        # → read-only /portal. application_status alone cannot express this.
        user = sign_up()
        _add_application(db, user.user_id, "approved")
        _add_member(db, user.user_id, "expired")
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert body["member_status"] == "expired"


class TestRoleReporting:
    async def test_role_is_the_highest_held(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        user = sign_up(["member", "exec"])
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert body["role"] == "exec"
        assert sorted(body["roles"]) == ["exec", "member"]

    async def test_both_hats_are_visible(self, app_client: httpx.AsyncClient, sign_up: Any) -> None:
        # F-AUTH-08: the UI needs to know the finance hat is held, not just the top role.
        user = sign_up(["exec", "finance_officer"])
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert body["role"] == "finance_officer"
        assert set(body["roles"]) == {"exec", "finance_officer"}

    async def test_roles_serialize_as_values_not_enum_reprs(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # str() on a str-mixin Enum yields "UserRole.MEMBER"; the wire must carry "member".
        user = sign_up(["member"])
        raw = (await app_client.get("/me", headers=user.headers)).text
        assert "UserRole." not in raw

    async def test_me_reports_no_photo_without_one(
        self, app_client: httpx.AsyncClient, sign_up: Any
    ) -> None:
        # Membership photos are optional; a null here is normal, not a missing field.
        user = sign_up()
        body = (await app_client.get("/me", headers=user.headers)).json()
        assert body["photo_ref"] is None


class TestSingleSourceOfTruth:
    @pytest.mark.parametrize(
        "field", ["role", "roles", "application_status", "member_status", "id", "email"]
    )
    async def test_response_carries_every_routing_field(
        self, app_client: httpx.AsyncClient, sign_up: Any, field: str
    ) -> None:
        user = sign_up()
        assert field in (await app_client.get("/me", headers=user.headers)).json()
