"""Application settings and the two startup assertions that gate booting.

Both assertions exist because the failure they prevent is silent. A transaction-mode
pooler under an in-process pool produces an intermittent DuplicatePreparedStatementError
that reads exactly like a race condition; connecting as `postgres` produces a system that
works perfectly right up until a leaked key matters.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Supavisor: 5432 is session mode (what this app needs), 6543 is transaction mode.
SESSION_MODE_PORT = 5432
TRANSACTION_MODE_PORT = 6543

# Roles that must never be the session authorization of a request-serving connection.
FORBIDDEN_SESSION_USERS = frozenset(
    {"postgres", "service_role", "supabase_admin", "supabase_auth_admin"}
)


class ConfigurationError(RuntimeError):
    """Raised at boot when the process is configured in a way that must not serve traffic."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "local"

    # Supavisor session mode (port 5432 on the pooler host) — never 6543. See assert_session_mode.
    database_url: str
    # Privileged connection for operator jobs only (purge deletes auth.users, which `app`
    # cannot). Never used by a request handler.
    database_admin_url: str = ""

    supabase_url: str
    supabase_anon_key: str = ""
    # CLI and scheduled jobs only. Never imported by a route module.
    supabase_service_role_key: str = ""

    jwt_issuer: str = ""
    jwt_audience: str = "authenticated"

    application_history_salt: str = ""

    api_base_url: str = "http://127.0.0.1:8000"
    web_base_url: str = "http://127.0.0.1:3000"
    # Extra browser origins allowed to call the API, comma-separated. web_base_url is
    # always allowed; this is for preview deploys and the second localhost spelling.
    extra_cors_origins: str = ""

    @property
    def cors_origins(self) -> list[str]:
        origins = [self.web_base_url.rstrip("/")]
        origins += [o.strip().rstrip("/") for o in self.extra_cors_origins.split(",") if o.strip()]
        return list(dict.fromkeys(origins))

    jwks_cache_seconds: int = 600
    jwks_refetch_cooldown_seconds: int = 30

    idempotency_key_ttl_hours: int = Field(default=24, ge=1)

    @property
    def issuer(self) -> str:
        return self.jwt_issuer or f"{self.supabase_url.rstrip('/')}/auth/v1"

    @property
    def jwks_url(self) -> str:
        return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment


def _port_of(database_url: str) -> int | None:
    try:
        return urlsplit(database_url).port
    except ValueError:
        return None


def assert_session_mode(database_url: str, engine_kwargs: Mapping[str, Any]) -> None:
    """Refuse to build an engine against transaction mode without all four mitigations.

    Three of the four is still broken — the failure is intermittent, so a partial fix
    looks like it worked. Getting them all is possible; getting them all *by accident*
    is not, which is why this raises rather than warns.
    """
    port = _port_of(database_url)
    if port != TRANSACTION_MODE_PORT:
        return

    from sqlalchemy.pool import NullPool

    connect_args = engine_kwargs.get("connect_args") or {}
    missing: list[str] = []
    if engine_kwargs.get("poolclass") is not NullPool:
        missing.append("poolclass=NullPool")
    if connect_args.get("statement_cache_size") != 0:
        missing.append("connect_args['statement_cache_size']=0")
    if connect_args.get("prepared_statement_cache_size") != 0:
        missing.append("connect_args['prepared_statement_cache_size']=0")
    if not callable(connect_args.get("prepared_statement_name_func")):
        missing.append("connect_args['prepared_statement_name_func']=<callable>")

    if missing:
        raise ConfigurationError(
            f"DATABASE_URL points at port {TRANSACTION_MODE_PORT} (Supavisor transaction mode). "
            f"Use session mode (port {SESSION_MODE_PORT}) instead. If transaction mode is truly "
            f"unavoidable, ALL of these are required, and these are missing: {', '.join(missing)}"
        )


def assert_connection_role(current_user: str, session_user: str, is_superuser: str) -> None:
    """The request-serving connection is `app`, demoted from a NOINHERIT login role.

    `app` holds the grants; `app_login` holds the password and inherits nothing, so a
    missing `SET ROLE app` on checkout fails loudly instead of running over-privileged.
    """
    if current_user != "app":
        raise ConfigurationError(
            f"connections must run as the `app` role, got current_user={current_user!r}. "
            "The SET ROLE app checkout hook is missing or failed."
        )
    if session_user in FORBIDDEN_SESSION_USERS:
        raise ConfigurationError(
            f"session_user={session_user!r} is privileged; connect as app_login, "
            "never postgres or service_role."
        )
    if is_superuser != "off":
        raise ConfigurationError("the request-serving connection must not be a superuser")
