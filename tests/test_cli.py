"""`seed-admin` (F-AUTH-06) — the one account nobody can invite into existence."""

from __future__ import annotations

import uuid

import httpx
import psycopg
import pytest
from typer.testing import CliRunner

from api.cli import cli
from api.config import Settings

runner = CliRunner()


@pytest.fixture
def seeded_settings(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    if not settings.supabase_service_role_key:
        pytest.skip("SUPABASE_SERVICE_ROLE_KEY not set in .env")
    monkeypatch.setattr("api.cli.get_settings", lambda: settings)
    return settings


def _roles(db: psycopg.Connection, email: str) -> list[str] | None:
    row = db.execute(
        "SELECT roles::text[] FROM users WHERE lower(email) = lower(%s)", (email,)
    ).fetchone()
    return list(row[0]) if row else None


class TestSeedAdmin:
    def test_creates_the_account_and_grants_admin(
        self, seeded_settings: Settings, db: psycopg.Connection
    ) -> None:
        email = f"seed-{uuid.uuid4().hex[:10]}@example.com"
        result = runner.invoke(cli, ["seed-admin", "--email", email])
        assert result.exit_code == 0, result.output
        assert "admin" in (_roles(db, email) or [])

    def test_is_idempotent(self, seeded_settings: Settings, db: psycopg.Connection) -> None:
        # Re-running must not fail and must not list the role twice.
        email = f"seed-{uuid.uuid4().hex[:10]}@example.com"
        runner.invoke(cli, ["seed-admin", "--email", email])
        second = runner.invoke(cli, ["seed-admin", "--email", email])
        assert second.exit_code == 0, second.output
        roles = _roles(db, email) or []
        assert roles.count("admin") == 1

    def test_promotion_is_audited_as_a_system_action(
        self, seeded_settings: Settings, db: psycopg.Connection
    ) -> None:
        from api.audit import SYSTEM_ACTOR_ID

        email = f"seed-{uuid.uuid4().hex[:10]}@example.com"
        runner.invoke(cli, ["seed-admin", "--email", email])
        user_id = db.execute(
            "SELECT id FROM users WHERE lower(email) = lower(%s)", (email,)
        ).fetchone()[0]

        entry = db.execute(
            "SELECT actor_id, source FROM audit_log"
            " WHERE entity_id = %s AND action = 'user.role_granted'",
            (user_id,),
        ).fetchone()
        assert entry == (SYSTEM_ACTOR_ID, "cli")

    async def test_the_seeded_admin_can_issue_invites(
        self,
        seeded_settings: Settings,
        app_client: httpx.AsyncClient,
        db: psycopg.Connection,
        anon_key: str,
    ) -> None:
        """End to end: seed → sign in as that address → issue an invite."""
        from api.cli import _seed_admin
        from api.middleware.idempotency import IDEMPOTENCY_HEADER

        email = f"seed-{uuid.uuid4().hex[:10]}@example.com"
        # The command's body directly: the Typer runner's asyncio.run() cannot nest inside
        # this test's running loop.
        await _seed_admin(email)

        # The seeded account has no password; sign it in with an admin-generated magic link.
        link = httpx.post(
            f"{seeded_settings.supabase_url}/auth/v1/admin/generate_link",
            headers={
                "apikey": seeded_settings.supabase_service_role_key,
                "Authorization": f"Bearer {seeded_settings.supabase_service_role_key}",
            },
            json={"type": "magiclink", "email": email},
            timeout=15.0,
        )
        assert link.status_code == 200, link.text
        verified = httpx.post(
            f"{seeded_settings.supabase_url}/auth/v1/verify",
            headers={"apikey": anon_key},
            # token_hash, not token: the token form also requires the address alongside it.
            json={"type": "magiclink", "token_hash": link.json()["hashed_token"]},
            timeout=15.0,
        )
        assert verified.status_code == 200, verified.text
        token = verified.json()["access_token"]

        response = await app_client.post(
            "/admin/role-invites",
            headers={
                "Authorization": f"Bearer {token}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"email": f"invitee-{uuid.uuid4().hex[:8]}@example.com", "target_role": "exec"},
        )
        assert response.status_code == 201, response.text


class TestPurgeCommand:
    def test_purge_refuses_without_an_admin_url(
        self, settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Purge deletes auth.users rows; the app role cannot and must not be able to.
        stripped = settings.model_copy(update={"database_admin_url": ""})
        monkeypatch.setattr("api.cli.get_settings", lambda: stripped)
        result = runner.invoke(cli, ["purge"])
        assert result.exit_code == 1
        assert "DATABASE_ADMIN_URL" in result.output
