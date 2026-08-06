"""Shared fixtures. Schema tests hit the local Supabase stack (`supabase start`)."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import psycopg
import pytest
from asgi_lifespan import LifespanManager
from fastapi import Depends, FastAPI

from api.auth.dependencies import CurrentUser, require_roles
from api.config import Settings
from api.db.models import UserRole

# Local Supabase dev DB (supabase start). Tests connect as postgres for setup and
# SET ROLE app for the leaked-anon-key simulation.
TEST_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
LOCAL_SUPABASE_URL = "http://127.0.0.1:54321"


def _connect() -> psycopg.Connection:
    return psycopg.connect(TEST_DATABASE_URL)


@pytest.fixture
def db() -> Iterator[psycopg.Connection]:
    """Superuser connection, rolled back after each test."""
    try:
        conn = _connect()
    except psycopg.OperationalError:
        pytest.skip("local Supabase stack not running (supabase start)")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def as_app(db: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """The same connection demoted to the `app` role (honest leaked-key simulation)."""
    db.execute("SET ROLE app")
    yield db
    db.execute("RESET ROLE")


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Settings from .env — which carries the app_login password set by the bootstrap script."""
    try:
        loaded = Settings()  # type: ignore[call-arg]
    except Exception as exc:  # noqa: BLE001 - a missing .env is a skip, not a failure
        pytest.skip(f"no usable .env for API tests: {exc}")
    return loaded


@pytest.fixture(scope="session")
def anon_key(settings: Settings) -> str:
    if not settings.supabase_anon_key:
        pytest.skip("SUPABASE_ANON_KEY not set in .env")
    return settings.supabase_anon_key


@pytest.fixture
async def app_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """The real app: real engine as app_login → app, real JWKS, real local Postgres."""
    from api.main import create_app

    application = create_app(settings)
    # Deliberately no blanket try/except: swallowing a startup failure into a skip would
    # turn a broken connection role or a bad migration into ~150 quiet skips on a run that
    # still reads green. A stack that is not running fails at `db`/`settings` instead.
    async with LifespanManager(application) as manager:
        transport = httpx.ASGITransport(app=manager.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
            # The FastAPI instance itself, not the lifespan-wrapped ASGI callable —
            # tests reach through it for app.state (engine, jwks_client).
            client.fastapi = application  # type: ignore[attr-defined]
            yield client


class AuthedUser:
    """A real GoTrue account plus its access token."""

    def __init__(self, user_id: uuid.UUID, email: str, access_token: str, refresh_token: str):
        self.user_id = user_id
        self.email = email
        self.access_token = access_token
        self.refresh_token = refresh_token

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}


@pytest.fixture
def sign_up(anon_key: str, db: psycopg.Connection) -> Any:
    """Create a real account against the local GoTrue and return its token.

    Tokens are minted by the actual auth service, so verification is exercised end to end
    rather than against a token this test suite signed itself.
    """

    def _sign_up(roles: list[str] | None = None) -> AuthedUser:
        email = f"test-{uuid.uuid4().hex[:12]}@example.com"
        password = secrets.token_urlsafe(16)
        try:
            response = httpx.post(
                f"{LOCAL_SUPABASE_URL}/auth/v1/signup",
                headers={"apikey": anon_key, "Content-Type": "application/json"},
                json={"email": email, "password": password},
                timeout=10.0,
            )
        except httpx.HTTPError as exc:
            pytest.skip(f"local GoTrue unavailable: {exc}")
        if response.status_code != 200:
            pytest.skip(f"signup failed ({response.status_code}): {response.text}")

        payload = response.json()
        user_id = uuid.UUID(payload["user"]["id"])

        if roles is not None:
            # Roles live on the users row, never in the token. Written here as an exec would.
            with _connect() as admin:
                admin.execute(
                    "UPDATE users SET roles = %s::user_role[] WHERE id = %s", (roles, user_id)
                )
                admin.commit()

        return AuthedUser(user_id, email, payload["access_token"], payload["refresh_token"])

    return _sign_up


@pytest.fixture
def protected_app(app_client: httpx.AsyncClient) -> FastAPI:
    """Mount probe routes for the RBAC dependencies (real routes arrive in later steps).

    The dependency names must be module-level imports: this module uses postponed
    annotations, and FastAPI resolves a route's hints against module globals. A name
    imported inside the fixture resolves to nothing and the parameter silently degrades
    into a query parameter — a 422 that looks like a broken test, not a broken route.
    """
    application: FastAPI = app_client.fastapi  # type: ignore[attr-defined]

    @application.get("/exec/probe")
    async def exec_probe(
        user: Any = Depends(require_roles(UserRole.EXEC, UserRole.ADMIN)),
    ) -> dict[str, str]:  # noqa: B008
        return {"ok": "exec"}

    @application.get("/admin/probe")
    async def admin_probe(user: Any = Depends(require_roles(UserRole.ADMIN))) -> dict[str, str]:  # noqa: B008
        return {"ok": "admin"}

    @application.get("/finance/probe")
    async def finance_probe(
        user: Any = Depends(require_roles(UserRole.FINANCE_OFFICER)),  # noqa: B008
    ) -> dict[str, str]:
        return {"ok": "finance"}

    @application.get("/probe/whoami")
    async def whoami(user: CurrentUser) -> dict[str, Any]:
        # `.value`, never str(): on a str-mixin Enum, str() yields "UserRole.PROSPECT".
        return {"id": str(user.id), "roles": [r.value for r in user.roles]}

    return application
