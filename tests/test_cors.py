"""CORS (PRD §16: a React PWA on one origin, FastAPI on another).

Without this the browser never gets past the preflight and every authenticated page load
fails, while the pytest suite — which speaks ASGI directly and never preflights — stays
green. That gap is the whole reason this file exists.
"""

from __future__ import annotations

from typing import Any

import httpx

from api.config import Settings
from api.middleware.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER


class TestPreflight:
    async def test_the_web_origin_is_allowed(
        self, app_client: httpx.AsyncClient, settings: Settings
    ) -> None:
        response = await app_client.request(
            "OPTIONS",
            "/me",
            headers={
                "Origin": settings.web_base_url,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == settings.web_base_url

    async def test_mutating_preflight_permits_the_idempotency_header(
        self, app_client: httpx.AsyncClient, settings: Settings
    ) -> None:
        # A POST the browser cannot attach Idempotency-Key to is a POST the API rejects.
        response = await app_client.request(
            "OPTIONS",
            "/invites/claim",
            headers={
                "Origin": settings.web_base_url,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": f"authorization,content-type,{IDEMPOTENCY_HEADER}",
            },
        )
        assert response.status_code == 200
        allowed = response.headers["access-control-allow-headers"].lower()
        assert IDEMPOTENCY_HEADER.lower() in allowed
        assert "authorization" in allowed

    async def test_an_unknown_origin_is_not_allowed(self, app_client: httpx.AsyncClient) -> None:
        response = await app_client.request(
            "OPTIONS",
            "/me",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in response.headers

    async def test_credentials_are_not_allowed(
        self, app_client: httpx.AsyncClient, settings: Settings, sign_up: Any
    ) -> None:
        # Bearer tokens are attached explicitly; allowing ambient cookies would put CSRF
        # back on the table for no benefit.
        user = sign_up()
        response = await app_client.get(
            "/me", headers={**user.headers, "Origin": settings.web_base_url}
        )
        assert response.status_code == 200
        assert "access-control-allow-credentials" not in response.headers

    async def test_the_replay_header_is_visible_to_the_browser(
        self, app_client: httpx.AsyncClient, settings: Settings, sign_up: Any
    ) -> None:
        user = sign_up()
        response = await app_client.get(
            "/me", headers={**user.headers, "Origin": settings.web_base_url}
        )
        assert REPLAY_HEADER in response.headers.get("access-control-expose-headers", "")


class TestOriginConfiguration:
    def test_extra_origins_are_parsed_and_deduplicated(self) -> None:
        settings = Settings(
            database_url="postgresql+asyncpg://x:y@127.0.0.1:5432/postgres",
            supabase_url="http://127.0.0.1:54321",
            web_base_url="http://127.0.0.1:3000/",
            extra_cors_origins="http://localhost:3000/, http://127.0.0.1:3000",
        )
        assert settings.cors_origins == ["http://127.0.0.1:3000", "http://localhost:3000"]

    def test_no_wildcard_origin(self) -> None:
        settings = Settings(
            database_url="postgresql+asyncpg://x:y@127.0.0.1:5432/postgres",
            supabase_url="http://127.0.0.1:54321",
        )
        assert "*" not in settings.cors_origins
