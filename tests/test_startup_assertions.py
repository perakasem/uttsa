"""Boot-time refusals (CLAUDE.md gotchas, PRD §16).

Transaction mode under an in-process pool and connecting as a privileged role are both
failures that stay invisible until they are expensive. These assertions make them loud.
"""

from __future__ import annotations

import pytest
from sqlalchemy.pool import NullPool

from api.config import (
    MIN_SECRET_BYTES,
    ConfigurationError,
    Settings,
    assert_connection_role,
    assert_session_mode,
    assert_signing_secrets,
)
from api.db.session import build_engine_kwargs

SESSION_URL = "postgresql+asyncpg://app_login:pw@db.example.com:5432/postgres"
TXN_URL = "postgresql+asyncpg://app_login:pw@db.example.com:6543/postgres"

FULL_TXN_KWARGS = {
    "poolclass": NullPool,
    "connect_args": {
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
        "prepared_statement_name_func": lambda: "stmt",
    },
}


def _settings(url: str) -> Settings:
    return Settings(database_url=url, supabase_url="http://127.0.0.1:54321")


class TestSessionMode:
    def test_session_mode_port_is_accepted(self) -> None:
        assert_session_mode(SESSION_URL, build_engine_kwargs(_settings(SESSION_URL)))

    def test_transaction_mode_refused_by_default(self) -> None:
        # The default engine kwargs are a pooled session-mode engine: all four missing.
        with pytest.raises(ConfigurationError, match="6543"):
            assert_session_mode(TXN_URL, build_engine_kwargs(_settings(TXN_URL)))

    @pytest.mark.parametrize(
        "dropped",
        [
            "poolclass",
            "statement_cache_size",
            "prepared_statement_cache_size",
            "prepared_statement_name_func",
        ],
    )
    def test_three_of_four_is_still_refused(self, dropped: str) -> None:
        # Three of four leaves an intermittent DuplicatePreparedStatementError that reads
        # exactly like a race condition. A partial fix must not look like a fix.
        kwargs: dict[str, object] = {
            "poolclass": FULL_TXN_KWARGS["poolclass"],
            "connect_args": dict(FULL_TXN_KWARGS["connect_args"]),  # type: ignore[arg-type]
        }
        if dropped == "poolclass":
            del kwargs["poolclass"]
        else:
            del kwargs["connect_args"][dropped]  # type: ignore[union-attr]

        with pytest.raises(ConfigurationError, match=dropped):
            assert_session_mode(TXN_URL, kwargs)

    def test_transaction_mode_allowed_with_all_four(self) -> None:
        assert_session_mode(TXN_URL, FULL_TXN_KWARGS)


class TestTheAppRefusesToBoot:
    async def test_lifespan_raises_on_transaction_mode(self) -> None:
        # End to end: the refusal happens while the app is starting, before it can serve
        # a single request against a pooler that breaks prepared statements.
        from asgi_lifespan import LifespanManager

        from api.main import create_app

        app = create_app(_settings(TXN_URL))
        with pytest.raises(ConfigurationError, match="6543"):
            async with LifespanManager(app):
                pass  # pragma: no cover - reaching here is the failure


class TestSigningSecrets:
    """Three secrets, each refused independently (F-MEM-02, F-TKT-01, F-PRV-11)."""

    SECRETS = ("card_token_secret", "ticket_token_secret", "application_history_salt")
    GOOD = "a-secret-long-enough-to-clear-the-hmac-sha256-block-size-limit"

    def _settings(self, **overrides: str) -> Settings:
        values = dict.fromkeys(self.SECRETS, self.GOOD)
        values.update(overrides)
        return Settings(database_url=SESSION_URL, supabase_url="http://127.0.0.1:54321", **values)

    def test_all_three_present_boots(self) -> None:
        assert_signing_secrets(self._settings())

    @pytest.mark.parametrize("secret", SECRETS)
    @pytest.mark.parametrize("bad", ["", "change-me"])
    def test_a_blank_or_placeholder_secret_refuses_to_boot(self, secret: str, bad: str) -> None:
        # A blank secret does not fail — it signs, and every artefact in the world verifies
        # against it. Parametrized per secret so adding a fourth cannot silently skip one.
        with pytest.raises(ConfigurationError, match=secret.upper()):
            assert_signing_secrets(self._settings(**{secret: bad}))

    @pytest.mark.parametrize("secret", SECRETS)
    def test_a_short_secret_refuses_to_boot(self, secret: str) -> None:
        # Below HMAC-SHA256's block size PyJWT only warns, and a warning is not a control.
        short = "x" * (MIN_SECRET_BYTES - 1)
        with pytest.raises(ConfigurationError, match=str(MIN_SECRET_BYTES)):
            assert_signing_secrets(self._settings(**{secret: short}))

    def test_the_example_env_names_every_secret_the_boot_requires(self) -> None:
        # The refusal is only useful if a new deployment can discover what to set. A secret
        # enforced at boot but absent from .env.example is a first-run failure with no fix
        # in the repo.
        from pathlib import Path

        example = (Path(__file__).resolve().parent.parent / ".env.example").read_text()
        for secret in self.SECRETS:
            assert secret.upper() in example, f"{secret.upper()} missing from .env.example"


class TestConnectionRole:
    def test_app_role_accepted(self) -> None:
        assert_connection_role("app", "app_login", "off")

    def test_missing_set_role_is_refused(self) -> None:
        # app_login is NOINHERIT: without the role switch it holds nothing at all.
        with pytest.raises(ConfigurationError, match="SET ROLE app"):
            assert_connection_role("app_login", "app_login", "off")

    def test_postgres_session_user_is_refused(self) -> None:
        with pytest.raises(ConfigurationError, match="privileged"):
            assert_connection_role("app", "postgres", "off")

    def test_superuser_is_refused(self) -> None:
        with pytest.raises(ConfigurationError, match="superuser"):
            assert_connection_role("app", "app_login", "on")
