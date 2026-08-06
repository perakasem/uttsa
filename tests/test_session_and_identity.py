"""Chunk 1 gate items that live in the auth service rather than in our code.

Two properties: a session survives an event's worth of no connectivity (F-AUTH-04), and
two sign-in methods for one address converge on one account (F-AUTH-01, F-AUTH-10).
"""

from __future__ import annotations

import tomllib
import uuid
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from api.auth.jwks import JWKSClient

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG = tomllib.loads((REPO_ROOT / "supabase" / "config.toml").read_text())
LOCAL_SUPABASE_URL = "http://127.0.0.1:54321"

# The door: an exec refreshes before the event and then works an evening on venue wifi.
SCANNER_OFFLINE_HOURS = 6


class TestSessionLongevity:
    def test_access_tokens_are_short_lived_by_design(self) -> None:
        # Roles are re-read from the users row every request, so a short access token is
        # cheap. It is the refresh token that has to survive the evening.
        assert CONFIG["auth"]["jwt_expiry"] <= 3600

    def test_refresh_token_rotation_tolerates_a_retry(self) -> None:
        # Rotation without a reuse interval breaks on any dropped response: the client
        # retries with a token the server has already burned.
        assert CONFIG["auth"]["enable_refresh_token_rotation"] is True
        assert CONFIG["auth"]["refresh_token_reuse_interval"] >= 10

    async def test_session_refreshes_after_six_hours_idle(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection, anon_key: str
    ) -> None:
        """Backdate the session by six hours, then redeem the refresh token."""
        user = sign_up()

        # Age the stored session and its refresh token. This is what six hours in a pocket
        # looks like from the database's point of view.
        aged = db.execute(
            "UPDATE auth.refresh_tokens SET created_at = created_at - make_interval(hours => %s),"
            " updated_at = updated_at - make_interval(hours => %s)"
            " WHERE token = %s RETURNING id",
            (SCANNER_OFFLINE_HOURS, SCANNER_OFFLINE_HOURS, user.refresh_token),
        ).fetchall()
        assert aged, "no refresh token row to age"
        db.execute(
            "UPDATE auth.sessions SET created_at = created_at - make_interval(hours => %s),"
            " updated_at = updated_at - make_interval(hours => %s),"
            " refreshed_at = refreshed_at - make_interval(hours => %s) WHERE user_id = %s",
            (SCANNER_OFFLINE_HOURS, SCANNER_OFFLINE_HOURS, SCANNER_OFFLINE_HOURS, user.user_id),
        )
        db.commit()

        refreshed = httpx.post(
            f"{LOCAL_SUPABASE_URL}/auth/v1/token?grant_type=refresh_token",
            headers={"apikey": anon_key},
            json={"refresh_token": user.refresh_token},
            timeout=15.0,
        )
        assert refreshed.status_code == 200, refreshed.text

        # And the new token is one this API accepts — a refresh that yields an unusable
        # token would pass a naive check.
        jwks: JWKSClient = app_client.fastapi.state.jwks_client  # type: ignore[attr-defined]
        claims = await jwks.verify(refreshed.json()["access_token"])
        assert claims["sub"] == str(user.user_id)

        response = await app_client.get(
            "/me", headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"}
        )
        assert response.status_code == 200


class TestIdentityConvergence:
    """One address, one account — regardless of how the person signs in (F-AUTH-01)."""

    def test_manual_linking_is_enabled(self) -> None:
        # supabase.auth.linkIdentity() is a no-op without this (F-AUTH-10).
        assert CONFIG["auth"]["enable_manual_linking"] is True

    def test_google_is_configured_and_email_is_required(self) -> None:
        google = CONFIG["auth"]["external"]["google"]
        assert google["enabled"] is True
        # Automatic linking is only safe for providers returning a verified email.
        assert google["email_optional"] is False

    def test_no_provider_with_optional_email_is_enabled(self) -> None:
        offenders = [
            name
            for name, provider in CONFIG["auth"]["external"].items()
            if provider.get("enabled") and provider.get("email_optional")
        ]
        assert offenders == [], (
            f"{offenders} may return no email; with manual linking enabled that is an "
            "account-takeover vector (F-AUTH-10)"
        )

    def test_anonymous_sign_ins_stay_off(self) -> None:
        # An anonymous user has no address to converge on, and no way to be a member.
        assert CONFIG["auth"]["enable_anonymous_sign_ins"] is False

    async def test_second_email_sign_in_makes_no_second_account(
        self, app_client: httpx.AsyncClient, sign_up: Any, db: psycopg.Connection, anon_key: str
    ) -> None:
        """Two email-provider sign-ins for one address: one auth.users row, one profile.

        This does **not** establish Google↔magic-link convergence: both paths here are the
        `email` provider, so a single row is guaranteed by the address's unique index
        whatever the linking behaviour is. The cross-provider half needs real Google
        credentials and is documented as a manual check in README.md.
        """
        user = sign_up()

        again = httpx.post(
            f"{LOCAL_SUPABASE_URL}/auth/v1/otp",
            headers={"apikey": anon_key},
            json={"email": user.email, "create_user": True},
            timeout=15.0,
        )
        assert again.status_code == 200, again.text

        assert db.execute(
            "SELECT count(*) FROM auth.users WHERE lower(email) = lower(%s)", (user.email,)
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM users WHERE lower(email) = lower(%s)", (user.email,)
        ).fetchone() == (1,)

    def test_the_profile_trigger_does_not_disturb_an_existing_profile(
        self, db: psycopg.Connection
    ) -> None:
        """Fire `handle_new_user` against an address that already has a profile.

        The insert goes into auth.users so the *real* trigger runs — asserting the
        semantics of a hand-written `ON CONFLICT` statement would prove nothing about it.

        auth.users enforces one row per address itself, so the collision has to come from
        the other side: a profile that already carries the address. Signing up must then
        neither raise nor overwrite the existing row's roles.
        """
        existing_id, new_auth_id = uuid.uuid4(), uuid.uuid4()
        email = f"link-{existing_id.hex[:10]}@example.com"
        db.execute(
            "INSERT INTO users (id, name_en, email, roles)"
            " VALUES (%s, 'Existing Member', %s, '{member}'::user_role[])",
            (existing_id, email),
        )

        self._insert_auth_user(db, new_auth_id, email)  # trigger fires, hits the conflict

        rows = db.execute(
            "SELECT id, roles::text[] FROM users WHERE lower(email) = lower(%s)", (email,)
        ).fetchall()
        assert rows == [(existing_id, ["member"])], (
            "the trigger must not create a second profile or reset an existing one's roles"
        )

    def _insert_auth_user(self, db: psycopg.Connection, user_id: uuid.UUID, email: str) -> None:
        db.execute(
            "INSERT INTO auth.users (id, instance_id, aud, role, email, created_at, updated_at)"
            " VALUES (%s, '00000000-0000-0000-0000-000000000000', 'authenticated',"
            " 'authenticated', %s, now(), now())",
            (user_id, email),
        )

    def test_a_changed_credential_address_reaches_the_profile(self, db: psycopg.Connection) -> None:
        # public.users.email carries the unique index and is what a RoleInvite claim is
        # matched on (F-AUTH-05); a stale copy makes an invite unclaimable.
        user_id = uuid.uuid4()
        original = f"before-{user_id.hex[:10]}@example.com"
        updated = f"after-{user_id.hex[:10]}@example.com"
        self._insert_auth_user(db, user_id, original)

        db.execute("UPDATE auth.users SET email = %s WHERE id = %s", (updated, user_id))
        assert db.execute("SELECT email FROM users WHERE id = %s", (user_id,)).fetchone() == (
            updated,
        )


@pytest.mark.parametrize("provider", ["google"])
def test_provider_secrets_are_env_substituted(provider: str) -> None:
    # Never commit an OAuth secret (CLAUDE.md).
    secret = CONFIG["auth"]["external"][provider]["secret"]
    assert secret.startswith("env("), f"{provider} secret must come from the environment"
