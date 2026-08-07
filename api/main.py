"""FastAPI application factory.

Boot order matters: the engine refuses to exist against transaction mode, and the app
refuses to serve traffic on a connection that is not `app`. Both raise; neither warns.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.auth.jwks import JWKSClient
from api.config import Settings, assert_signing_secrets, get_settings
from api.db.session import create_engine, create_session_factory, verify_connection_role
from api.email import EmailSender, LoggingEmailSender
from api.middleware.idempotency import (
    IDEMPOTENCY_HEADER,
    REPLAY_HEADER,
    IdempotencyMiddleware,
)
from api.routes import (
    application_review,
    applications,
    discounts,
    events,
    finance,
    invites,
    me,
    membership,
    orders,
    payment_instructions,
    points_config,
    waitlist,
)


def create_app(
    settings: Settings | None = None, email_sender: EmailSender | None = None
) -> FastAPI:
    settings = settings or get_settings()
    sender = email_sender or LoggingEmailSender()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        assert_signing_secrets(settings)
        engine = create_engine(settings)
        await verify_connection_role(engine)
        jwks_client = JWKSClient(
            jwks_url=settings.jwks_url,
            issuer=settings.issuer,
            audience=settings.jwt_audience,
            cache_seconds=settings.jwks_cache_seconds,
            refetch_cooldown_seconds=settings.jwks_refetch_cooldown_seconds,
        )
        app.state.settings = settings
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.jwks_client = jwks_client
        app.state.email_sender = sender
        try:
            yield
        finally:
            await jwks_client.aclose()
            await engine.dispose()

    app = FastAPI(title="UTTSA Membership Portal API", lifespan=lifespan)

    # The PWA is served from a different origin, so every authenticated call is a
    # cross-origin request that preflights. Credentials stay off: the browser sends a
    # bearer token it holds explicitly, never an ambient cookie, which is also what keeps
    # CSRF off the table.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", IDEMPOTENCY_HEADER],
        expose_headers=[REPLAY_HEADER],
        max_age=600,
    )
    app.add_middleware(IdempotencyMiddleware)
    app.include_router(me.router)
    app.include_router(invites.router)
    app.include_router(applications.router)
    app.include_router(application_review.router)
    app.include_router(membership.router)
    app.include_router(events.router)
    app.include_router(discounts.router)
    app.include_router(points_config.router)
    app.include_router(payment_instructions.router)
    app.include_router(waitlist.router)
    app.include_router(orders.router)
    app.include_router(finance.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
