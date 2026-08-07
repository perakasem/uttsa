"""Operator commands (`uv run python -m api.cli ...`).

`seed-admin` is the bootstrap hole in an otherwise closed system (F-AUTH-06): the first
Admin cannot be invited, because there is nobody to issue the invite. It runs from a
terminal with the service-role key, never from a request handler.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated, Any

import httpx
import typer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from api.audit import Actor, write_audit
from api.config import Settings, get_settings
from api.db.models import UserRole
from api.db.session import create_engine, create_session_factory
from api.email import LoggingEmailSender
from api.jobs import (
    run_event_maintenance,
    run_finance_notifications,
    run_membership_maintenance,
)

cli = typer.Typer(help="UTTSA portal operator commands.")


async def _create_auth_user(settings: Settings, email: str) -> None:
    """Create the auth.users row via the Admin API. Idempotent on an existing address."""
    if not settings.supabase_service_role_key:
        raise typer.BadParameter("SUPABASE_SERVICE_ROLE_KEY is required to seed an admin")

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/admin/users",
            headers={
                "apikey": settings.supabase_service_role_key,
                "Authorization": f"Bearer {settings.supabase_service_role_key}",
            },
            # No password: this stack has none. The admin signs in by magic link or Google.
            json={"email": email, "email_confirm": True},
        )
    if response.status_code in (200, 201):
        return
    if response.status_code in (400, 422) and "already" in response.text.lower():
        typer.echo(f"auth user for {email} already exists; continuing")
        return
    raise typer.Exit(code=_fail(f"admin API refused ({response.status_code}): {response.text}"))


def _fail(message: str) -> int:
    typer.echo(f"error: {message}", err=True)
    return 1


async def _seed_admin(email: str) -> None:
    settings = get_settings()
    await _create_auth_user(settings, email)

    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with factory() as session:
            # The on_auth_user_created trigger has already made the profile at `prospect`.
            row = (
                await session.execute(
                    text(
                        "UPDATE users"
                        " SET roles = ARRAY(SELECT DISTINCT unnest(roles || 'admin'::user_role))"
                        " WHERE lower(email) = lower(:email)"
                        " RETURNING id, roles::text[]"
                    ),
                    {"email": email},
                )
            ).one_or_none()
            if row is None:
                typer.echo(f"error: no users row for {email}", err=True)
                raise typer.Exit(code=1)

            user_id, roles = row
            await write_audit(
                session,
                Actor.system("seed-admin"),
                action="user.role_granted",
                entity_type="users",
                entity_id=uuid.UUID(str(user_id)),
                after={"roles": list(roles), "granted": UserRole.ADMIN.value},
                source="cli",
            )
            await session.commit()
            typer.echo(f"{email} is now admin (roles: {', '.join(roles)})")
    finally:
        await engine.dispose()


@cli.command("seed-admin")
def seed_admin(email: Annotated[str, typer.Option(..., help="Address of the first admin")]) -> None:
    """Create (or promote) the first Admin account."""
    asyncio.run(_seed_admin(email))


async def _purge() -> None:
    settings = get_settings()
    if not settings.database_admin_url:
        typer.echo(
            "error: DATABASE_ADMIN_URL is required — purge deletes auth.users rows, which "
            "the app role cannot and must not be able to do",
            err=True,
        )
        raise typer.Exit(code=1)

    engine = create_async_engine(settings.database_admin_url)
    try:
        async with engine.connect() as conn:
            result: Any = await conn.execute(text("SELECT purge_expired_accounts()"))
            await conn.commit()
            typer.echo(f"accounts purged: {result.scalar()}")
    finally:
        await engine.dispose()


@cli.command("purge")
def purge() -> None:
    """Run the retention purge on demand (normally scheduled — see F-AUTH-13)."""
    asyncio.run(_purge())


async def _membership_maintenance() -> None:
    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    sender = LoggingEmailSender()
    try:
        async with factory() as session:
            report = await run_membership_maintenance(session, sender, settings)
            await session.commit()
        typer.echo(
            f"memberships expired: {report.expired}; expiry notices sent: {report.notices_sent}"
        )
    finally:
        await engine.dispose()


@cli.command("membership-maintenance")
def membership_maintenance() -> None:
    """Expire lapsed terms and send 14-day expiry notices (F-MEM-05).

    Schedule daily, e.g. `0 4 * * *`. Not pg_cron: the second half sends email, and one
    fact should not have two writers.
    """
    asyncio.run(_membership_maintenance())


async def _event_maintenance() -> None:
    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    sender = LoggingEmailSender()
    try:
        async with factory() as session:
            report = await run_event_maintenance(session, sender, settings)
            await session.commit()
        typer.echo(
            f"holds expired: {report.holds_expired} "
            f"(seats released: {report.seats_released}); "
            f"offers lapsed: {report.offers_lapsed}; offers made: {report.offers_made}"
        )
    finally:
        await engine.dispose()


@cli.command("event-maintenance")
def event_maintenance() -> None:
    """Expire stale holds and promote waitlists (F-EVT-04, F-EVT-05).

    Schedule hourly, e.g. `10 * * * *`. Not pg_cron: promotion sends email, and one fact
    should not have two writers — the same reasoning as `membership-maintenance`.
    """
    asyncio.run(_event_maintenance())


async def _finance_notifications() -> None:
    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    sender = LoggingEmailSender()
    try:
        async with factory() as session:
            report = await run_finance_notifications(session, sender, settings)
            await session.commit()
        typer.echo(
            f"digests sent: {report.digests_sent}; "
            f"urgent orders notified: {report.urgent_sent}; "
            f"orders escalated: {report.escalations_sent}"
        )
    finally:
        await engine.dispose()


@cli.command("finance-notifications")
def finance_notifications() -> None:
    """Nudge finance and escalate stale verifications to Admin (F-PAY-08).

    Schedule on the digest cadence, which F-PAY-08 puts at every 4h in business hours —
    e.g. `0 9,13,17 * * *`. The urgent notice and the 36h escalation ride the same pass;
    both are stamped once per order, so a more frequent schedule sends them sooner without
    sending them twice.

    Not pg_cron: every one of the three passes is an email.
    """
    asyncio.run(_finance_notifications())


if __name__ == "__main__":
    cli()
